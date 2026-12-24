"""The NBA's official injury report: who each team lists for each of its games.

The league publishes it as a PDF (official.nba.com, files on ak-static.cms.nba.com), several times an hour on game days:
Injury-Report_2026-03-01_04_45PM.pdf (US Eastern publication time; until Dec 2025 hourly, Injury-Report_2025-11-30_01PM.pdf).
It lists every player of the teams playing that day (and the next) who is not fully available: Out, Doubtful,
Questionable, Probable, or Available after an earlier listing. Columns: Game Date, Game Time, Matchup, Team, Player Name
("Last, First"), Current Status, Reason. A blank cell repeats the one above; long cells wrap onto the next line.

The day before a game most teams have filed; on the second night of a back-to-back they do so on the day itself, and are
NOT YET SUBMITTED until then. A team that lists nobody does not appear although its game does.

Unlike ESPN's feed it is about one game, settles most of ESPN's open cases by an hour before tipoff, and gives no return
dates. live.update_official stores it per game, live.merged puts it together with ESPN's list.
"""

import bisect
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
G_LEAGUE = "G League"   # two-way and assignment listings: not hurt, and not in ESPN's feed
COLUMNS = ("date", "time", "matchup", "team", "player", "status", "reason")
WORD_GAP = 1.5   # points: words in the report stand 2.3 apart (pdfplumber's default of 3 runs them together)
SUFFIX = re.compile(r"(Jr|Sr)\.?|II|III|IV")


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
    words = sorted(page.extract_words(x_tolerance=WORD_GAP), key=lambda w: (round(w["top"]), w["x0"]))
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


def parse(pdf: bytes, team_names: dict[str, str]) -> tuple[list[dict], list[dict]]:
    """Rows of the report as dicts (date, time, matchup, team (abbreviation), player ('First Last'), status, reason),
    and one (date, time, matchup, team) for each team marked NOT YET SUBMITTED. team_names: full name -> abbreviation.

    Seen in the real report (Dec 2026): every row is one player line; a long reason wraps onto two or three lines set
    around the player line (so half of it sits above), and date, time, matchup and team are printed once, on the first
    row of their block. So each line below the header goes to the player line between the same two rules (the nearest
    one if there are no rules), and blank cells repeat the one above. What is left of a row at the top of the next page
    completes the row before it. A team that has not filed yet is a line with the team and NOT YET SUBMITTED and no player."""
    import pdfplumber

    rows: list[dict] = []
    pending: list[dict] = []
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
                elif starts is not None and not re.fullmatch(r"Page ?\d+ ?of ?\d+", text) \
                        and not re.match(r"Injury ?Report:", text):
                    body.append((line, _cells(line, starts)))
            if starts is None:
                continue
            anchors = [i for i, (_, c) in enumerate(body) if c.get("player") and c.get("status", "").strip() in STATUSES]
            pend = [i for i, (_, c) in enumerate(body)
                    if "NOT YET SUBMITTED" in c.get("reason", "").upper() and not c.get("player")]
            groups: dict[int, list[int]] = {i: [i] for i in anchors + pend}
            rules = sorted(e["top"] for e in page.edges if e["orientation"] == "h")
            top = [line[0]["top"] for line, _ in body]
            band = [bisect.bisect(rules, y) for y in top]
            for i, (_, cells) in enumerate(body):
                if i in groups:
                    continue
                same = [j for j in anchors + pend if band[j] == band[i]]
                if same or groups and not rules:
                    groups[min(same or groups, key=lambda j: abs(top[j] - top[i]))].append(i)
                elif rows and i < min(groups, default=len(body)):
                    rows[-1]["reason"] = f"{rows[-1]['reason']} {cells.get('reason', '')}".strip()
            for i in sorted(groups):
                parts = [body[j][1] for j in sorted(groups[i])]
                joined = {k: " ".join(c[k] for c in parts if c.get(k)).strip() for k in COLUMNS}
                for k in ("date", "time", "matchup", "team"):
                    if joined[k]:
                        cur[k] = joined[k]
                if i in pend:
                    pending.append(dict(cur))
                    continue
                rows.append({**cur, "player": joined["player"], "status": joined["status"], "reason": joined["reason"]})
    for r in rows + pending:
        r["team"] = resolve_team(r["team"], r["matchup"], team_names)
    for r in rows:
        r["player"] = first_last(r["player"])
    return rows, pending


def filings(rows: list[dict], pending: list[dict]) -> dict[tuple[dt.date, str], list[dict]]:
    """What each team has filed for each of its games in the report: (game date, team) -> [{name, status, reason}].
    Empty for a team that lists nobody, no entry for one that has not submitted yet."""
    def key(r, team):
        return dt.datetime.strptime(r["date"], "%m/%d/%Y").date(), team

    out = {key(r, team): [] for r in rows + pending for team in re.sub(r"\s", "", r["matchup"]).split("@")}
    for r in rows:
        out.setdefault(key(r, r["team"]), []).append({"name": r["player"], "status": r["status"], "reason": r["reason"]})
    for r in pending:
        out.pop(key(r, r["team"]), None)
    return out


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
    """'Jackson Jr., Jaren' and 'Jackson, Jr., Jaren' -> 'Jaren Jackson Jr.'."""
    parts = [x.strip() for x in name.split(",") if x.strip()]
    suffix = [x for x in parts[1:] if SUFFIX.fullmatch(x)]
    last, first = parts[:1], [x for x in parts[1:] if not SUFFIX.fullmatch(x)]
    return " ".join(first + last + suffix)


def short(reason: str | None) -> str | None:
    """'Injury/Illness - Right Calf Contusion' -> 'Right Calf Contusion', 'G League - Two-Way' -> 'G League'."""
    if (reason or "").startswith(G_LEAGUE):
        return G_LEAGUE
    return re.sub(r"^Injury/Illness\s*-\s*", "", reason or "").strip(" -") or None


# Words of the report -> the body part as ESPN names it (web/src/labels.ts translates those), the first one found counts.
BODY = {word: part for part, words in {
    "Achilles": "achilles", "Ankle": "ankle", "Hamstring": "hamstring", "Calf": "calf soleus gastrocnemius",
    "Quadricep": "quadriceps quadricep quad", "Groin": "groin adductor pubalgia", "Shoulder": "shoulder rotator labrum",
    "Wrist": "wrist scaphoid", "Thumb": "thumb", "Finger": "finger", "Elbow": "elbow", "Toe": "toe", "Hip": "hip",
    "Knee": "knee patella patellar patellofemoral meniscus acl mcl pcl lcl", "Neck": "neck cervical",
    "Foot": "foot heel plantar metatarsal lisfranc navicular", "Back": "back lumbar", "Hand": "hand metacarpal",
    "Head": "head concussion", "Nose": "nose nasal", "Eye": "eye orbital corneal", "Face": "face facial jaw",
    "Thigh": "thigh", "Leg": "leg shin tibia fibula", "Rib": "rib ribs", "Chest": "chest pectoral",
    "Abdomen": "abdomen abdominal oblique", "Arm": "arm forearm bicep biceps tricep triceps",
    "Illness": "illness gastrointestinal", "Rest": "rest"}.items() for word in words.split()}


def body_part(reason: str | None) -> tuple[str | None, str | None]:
    """'Injury/Illness - Left Ankle Sprain' -> ('Ankle', 'Left')."""
    words = re.findall(r"[A-Za-z]+", short(reason) or "")
    part = next((BODY[w.lower()] for w in words if w.lower() in BODY), None)
    return part, next((w for w in words if w in ("Left", "Right")), None) if part else None


# The report's spelling (live.norm) of a few names -> stats.nba.com's.
SPELLING = {"christopher cenac": "chris cenac", "hansen yang": "yang hansen"}
