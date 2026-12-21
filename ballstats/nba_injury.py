"""The NBA's official injury report, the backup for ESPN's injury feed.

The league publishes it as a PDF (official.nba.com, files on ak-static.cms.nba.com), several times an hour on game days:
Injury-Report_2026-03-01_04_45PM.pdf (US Eastern publication time; until Dec 2025 hourly, Injury-Report_2025-11-30_01PM.pdf).
It lists every player of the teams playing that day (and the next) who is not fully available: Out, Doubtful,
Questionable, Probable, or Available after an earlier listing. Columns: Game Date, Game Time, Matchup, Team, Player Name
("Last, First"), Current Status, Reason. A blank cell repeats the one above; long cells wrap onto the next line.

Unlike ESPN's feed it covers only the teams with a game in the report, and gives no return dates. So it is used only when
ESPN refuses (live.update_injuries_with_fallback): the teams it covers get its list, every other team keeps ESPN's last
one, and a player still out keeps ESPN's return date and comments.
"""

import datetime as dt
import io
import logging
import re
import zlib
from zoneinfo import ZoneInfo

import requests

log = logging.getLogger("ballstats.nba_injury")

EASTERN = ZoneInfo("America/New_York")
URL = "https://ak-static.cms.nba.com/referee/injury/Injury-Report_{stamp}.pdf"
LOOK_BACK_HOURS = 6
STATUSES = {"Out", "Doubtful", "Questionable", "Probable", "Available"}
NOT_INJURIES = ("gleague",)    # two-way and assignment listings (letters only): not hurt, and not in ESPN's feed either
X_TOLERANCE = 1   # the published file has no space characters; words are told apart by the gap alone (pdfplumber's
                  # default of 3 ran them together on Railway: "GLeague-OnAssignment")
COLUMNS = ("date", "time", "matchup", "team", "player", "status", "reason")
HEADER = {"Matchup": "matchup", "Team": "team", "Player": "player", "Current": "status", "Reason": "reason"}


def stamps(now: dt.datetime) -> list[tuple[str, dt.datetime]]:
    """File name stamps to try, newest first: every quarter hour of the last LOOK_BACK_HOURS (on the hour both
    05_00PM and the older 05PM)."""
    t = now.astimezone(EASTERN).replace(second=0, microsecond=0)
    t -= dt.timedelta(minutes=t.minute % 15)
    out = []
    for _ in range(LOOK_BACK_HOURS * 4 + 1):
        day, hour, ampm = t.strftime("%Y-%m-%d"), t.strftime("%I"), t.strftime("%p")
        out.append((f"{day}_{hour}_{t.minute:02d}{ampm}", t))
        if t.minute == 0:
            out.append((f"{day}_{hour}{ampm}", t))
        t -= dt.timedelta(minutes=15)
    return out


def latest(session: requests.Session, now: dt.datetime | None = None) -> tuple[bytes, dt.datetime, str]:
    """The newest report published in the last LOOK_BACK_HOURS: (pdf bytes, publication time, url)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    statuses: dict[int, int] = {}
    for stamp, t in stamps(now):
        url = URL.format(stamp=stamp)
        res = session.get(url, timeout=30)
        if res.status_code == 200 and res.content[:4] == b"%PDF":
            return res.content, t, url
        statuses[res.status_code] = statuses.get(res.status_code, 0) + 1
    raise RuntimeError(f"no NBA injury report in the last {LOOK_BACK_HOURS} hours (HTTP status counts: {statuses})")


def _lines(page) -> list[list[dict]]:
    words = sorted(page.extract_words(x_tolerance=X_TOLERANCE, keep_blank_chars=False, use_text_flow=False), key=lambda w: (round(w["top"]), w["x0"]))
    lines: list[list[dict]] = []
    for w in words:
        if lines and abs(lines[-1][0]["top"] - w["top"]) <= 2.5:
            lines[-1].append(w)
        else:
            lines.append([w])
    return [sorted(l, key=lambda w: w["x0"]) for l in lines]


def _header(line: list[dict]) -> dict[str, float] | None:
    """Column starts from the header row. Matched loosely (case, and words run together such as 'PlayerName'), since
    the published file's text has not been checked from here."""
    starts: dict[str, float] = {}
    games = []
    for w in line:
        t = re.sub(r"[^a-z]", "", w["text"].lower())
        if t.startswith("game"):
            games.append(w["x0"])
        for key, col in (("matchup", "matchup"), ("team", "team"), ("player", "player"), ("current", "status"),
                         ("reason", "reason")):
            if t.startswith(key) and col not in starts:
                starts[col] = w["x0"]
    if len(starts) < 5:
        return None
    if len(games) >= 2:
        starts["date"], starts["time"] = games[0], games[1]
    return starts


def describe(pdf: bytes, lines: int = 30) -> str:
    """The first text lines of the first page with their x positions, for the log when parsing finds nothing."""
    import pdfplumber

    with pdfplumber.open(io.BytesIO(pdf)) as doc:
        page = doc.pages[0]
        out = [f"page {page.width:.0f}x{page.height:.0f}"]
        for line in _lines(page)[:lines]:
            out.append(f"{line[0]['top']:.0f}: " + " | ".join(f"{w['x0']:.0f}:{w['text']}" for w in line))
    return "\n".join(out)


def _cells(line: list[dict], starts: dict[str, float]) -> dict[str, str]:
    order = sorted(starts.items(), key=lambda kv: kv[1])
    cells: dict[str, list[str]] = {}
    for w in line:
        col = order[0][0]
        for name, x in order:
            if w["x0"] >= x - 4:
                col = name
        cells.setdefault(col, []).append(w["text"])
    return {k: " ".join(v) for k, v in cells.items()}


def parse(pdf: bytes, team_names: dict[str, str]) -> tuple[list[dict], set[str]]:
    """Rows of the report as dicts (date, time, matchup, team (abbreviation), player ('First Last'), status, reason),
    and the teams marked NOT YET SUBMITTED. team_names: full name -> abbreviation.

    Seen in the real report (Dec 2026): every row is one player line; a long reason wraps onto two or three lines set
    around the player line (so half of it sits above), and date, time, matchup and team are printed once, on the first
    row of their block. So each word below the header goes to the player line nearest to it, and blank cells repeat
    the one above. A team that has not filed yet is a line with the team and NOT YET SUBMITTED and no player."""
    import pdfplumber

    rows: list[dict] = []
    pending: set[str] = set()
    cur = {"date": "", "time": "", "matchup": "", "team": ""}
    starts: dict[str, float] | None = None   # the header row is printed on the first page only
    with pdfplumber.open(io.BytesIO(pdf)) as doc:
        for page in doc.pages:
            body = []
            for line in _lines(page):
                head = _header(line)
                text = " ".join(w["text"] for w in line)
                if head:
                    starts = head
                elif starts is not None and not re.fullmatch(r"page\d+of\d+", _letters(text)) \
                        and not _letters(text).startswith("injuryreport"):
                    body.append((line, _cells(line, starts)))
            if starts is None:
                continue
            anchors = [i for i, (_, c) in enumerate(body) if c.get("player") and c.get("status", "").strip() in STATUSES]
            pend = [i for i, (_, c) in enumerate(body)
                    if "notyetsubmitted" in _letters(c.get("reason", "")) and not c.get("player")]
            groups: dict[int, list[int]] = {i: [i] for i in anchors + pend}
            for i, (line, _) in enumerate(body):
                if i in groups or not groups:
                    continue
                y = line[0]["top"]
                groups[min(groups, key=lambda j: abs(body[j][0][0]["top"] - y))].append(i)
            for i in sorted(groups):
                parts = [body[j][1] for j in sorted(groups[i])]
                joined = {k: " ".join(c[k] for c in parts if c.get(k)).strip() for k in COLUMNS}
                for k in ("date", "time", "matchup", "team"):
                    if joined[k]:
                        cur[k] = joined[k]
                if i in pend:
                    pending.add(cur["team"])
                    continue
                rows.append({**cur, "player": joined["player"], "status": joined["status"], "reason": joined["reason"]})
    for r in rows:
        r["team"] = resolve_team(r["team"], r["matchup"], team_names)
        r["player"] = first_last(r["player"])
    return rows, {resolve_team(t, "", team_names) for t in pending}


def _letters(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def resolve_team(name: str, matchup: str, team_names: dict[str, str]) -> str | None:
    """Full team name -> abbreviation, compared on letters only (so 'NewYorkKnicks' or half of a wrapped name works)."""
    key = _letters(name)
    if not key:
        return None
    full = {_letters(n): a for n, a in team_names.items()}
    if key in full:
        return full[key]
    cands = [a for n, a in full.items() if key in n or n in key]
    in_game = [a for a in cands if a in re.split(r"[@ ]", matchup)]
    return (in_game or cands or [None])[0]


def first_last(name: str) -> str:
    """'Jackson Jr., Jaren' -> 'Jaren Jackson Jr.' (also 'JacksonJr.,Jaren')."""
    if "," not in name:
        return name
    last, first = (x.strip() for x in name.split(",", 1))
    last = re.sub(r"(?<=[a-z])(Jr\.?|Sr\.?|II|III|IV)$", r" \1", last)
    return f"{first} {last}"


def reason_parts(reason: str) -> tuple[str | None, str | None, str | None]:
    """'Injury/Illness - Left Ankle; Sprain' -> (body part 'Ankle', detail 'Sprain', side 'Left')."""
    m = re.match(r"Injury/Illness\s*-\s*([^;]+);?\s*(.*)", reason or "")
    if not m:
        return None, (reason or None), None
    part, detail = m.group(1).strip(), m.group(2).strip() or None
    side = None
    for s in ("Left", "Right", "Bilateral"):
        if part.startswith(s + " "):
            side, part = s, part[len(s) + 1:]
    return part or None, detail, side


def synthetic_id(player_id: int | None, name: str) -> int:
    """live.injury's key is ESPN's record id; rows from the NBA report get a negative one."""
    return -(player_id or zlib.crc32(name.encode()))


def is_not_injury(reason: str) -> bool:
    return any(_letters(reason).startswith(x) for x in NOT_INJURIES)
