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
NOT_INJURIES = ("G League",)   # two-way and assignment listings: not hurt, and not in ESPN's feed either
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
    words = sorted(page.extract_words(keep_blank_chars=False, use_text_flow=False), key=lambda w: (round(w["top"]), w["x0"]))
    lines: list[list[dict]] = []
    for w in words:
        if lines and abs(lines[-1][0]["top"] - w["top"]) <= 2.5:
            lines[-1].append(w)
        else:
            lines.append([w])
    return [sorted(l, key=lambda w: w["x0"]) for l in lines]


def _header(line: list[dict]) -> dict[str, float] | None:
    texts = [w["text"] for w in line]
    if not {"Matchup", "Team", "Player", "Current", "Reason"} <= set(texts):
        return None
    starts: dict[str, float] = {}
    games = [w for w in line if w["text"] == "Game"]
    if len(games) >= 2:
        starts["date"], starts["time"] = games[0]["x0"], games[1]["x0"]
    for w in line:
        if w["text"] in HEADER and HEADER[w["text"]] not in starts:
            starts[HEADER[w["text"]]] = w["x0"]
    return starts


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
    and the teams marked NOT YET SUBMITTED. team_names: full name -> abbreviation."""
    import pdfplumber

    rows: list[dict] = []
    pending: set[str] = set()
    cur = {"date": "", "time": "", "matchup": "", "team": ""}
    starts: dict[str, float] | None = None
    with pdfplumber.open(io.BytesIO(pdf)) as doc:
        for page in doc.pages:
            for line in _lines(page):
                head = _header(line)
                if head:
                    starts = head
                    continue
                if starts is None:
                    continue
                text = " ".join(w["text"] for w in line)
                if re.fullmatch(r"Page \d+ of \d+", text) or text.startswith("Injury Report:"):
                    continue
                c = _cells(line, starts)
                for k in ("date", "time", "matchup"):
                    if c.get(k):
                        if k == "time" and not re.match(r"\d", c[k]) and cur[k]:   # "(ET)" wrapped under the time
                            cur[k] += " " + c[k]
                        else:
                            cur[k] = c[k]
                if c.get("team"):
                    joined = f"{cur['team']} {c['team']}".strip()
                    if cur["team"] not in team_names and any(n.startswith(joined) for n in team_names):
                        cur["team"] = joined              # a long team name wrapped onto this line
                    else:
                        cur["team"] = c["team"]
                status = c.get("status", "").strip()
                player = c.get("player", "").strip()
                reason = c.get("reason", "").strip()
                if "NOT YET SUBMITTED" in text.upper():
                    pending.add(cur["team"])
                    continue
                if player and status in STATUSES:
                    rows.append({**cur, "player": player, "status": status, "reason": reason})
                elif rows and player and not status and rows[-1]["player"].endswith(","):
                    rows[-1]["player"] += " " + player   # "Last," / "First" wrapped
                    if reason:
                        rows[-1]["reason"] += " " + reason
                elif rows and reason and not player and not status:
                    rows[-1]["reason"] += " " + reason   # a long reason wrapped
    for r in rows:
        r["team"] = resolve_team(r["team"], r["matchup"], team_names)
        r["player"] = first_last(r["player"])
    return rows, {resolve_team(t, "", team_names) for t in pending}


def resolve_team(name: str, matchup: str, team_names: dict[str, str]) -> str | None:
    if name in team_names:
        return team_names[name]
    cands = [a for n, a in team_names.items() if n.startswith(name) or name.startswith(n)]
    in_game = [a for a in cands if a in re.split(r"[@ ]", matchup)]
    return (in_game or cands or [None])[0]


def first_last(name: str) -> str:
    """'Jackson Jr., Jaren' -> 'Jaren Jackson Jr.'"""
    if "," not in name:
        return name
    last, first = name.split(",", 1)
    return f"{first.strip()} {last.strip()}"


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
