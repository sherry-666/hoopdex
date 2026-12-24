"""The NBA's official injury report: reading the PDF (nba_injury.py), putting it together with ESPN's list (live.merged)
and what the predictor and the AI arena's brief make of it."""
import datetime as dt
from unittest.mock import Mock

import pandas as pd
import pytest

from ballstats import ai_arena, arena_stats, live, nba_injury, opportunity, predict

DAY = dt.date(2026, 12, 25)
NAMES = {"Boston Celtics": "BOS", "Miami Heat": "MIA", "Los Angeles Lakers": "LAL", "LA Clippers": "LAC"}
X = {"date": 24, "time": 121, "matchup": 201, "team": 265, "player": 426, "status": 587, "reason": 667}


def pdf(pages):
    """A report as the league sets it: each page a list of table rows, a row a list of (column, y offset, text), rules
    between the rows, words 1.8 points apart. The header row is on the first page only."""
    objects, kids = [], []
    for n, rows in enumerate(pages):
        ops, y = ["0.5 w", "BT /F1 11 Tf 20 560 Td (Injury Report: 12/24/26 05:00 PM) Tj ET"], 520
        def text(x, y, s):
            for word in s.split():
                ops.append(f"BT /F1 8 Tf {x:.1f} {y} Td ({word}) Tj ET")
                x += sum({"i": 1.8, "l": 1.8, "t": 2.2, "r": 2.7, "f": 2.2, "j": 1.8, "I": 2.2, "m": 6.7, "M": 6.7, "W": 7.6, "w": 5.8,
                          ".": 2.2, ",": 2.2, "/": 2.2, "-": 2.7, "(": 2.7, ")": 2.7}.get(c, 5.8 if c.isupper() else 4.45) for c in word) + 1.8
        if n == 0:
            for column, title in zip(X, ("Game Date", "Game Time", "Matchup", "Team", "Player Name", "Current Status", "Reason")):
                text(X[column], y, title)
        for cells in rows:
            ops.append(f"15 {y - 9} m 785 {y - 9} l S")
            y -= 32
            for column, up, s in cells:
                text(X[column], y + up, s)
        ops.append(f"15 {y - 9} m 785 {y - 9} l S")
        body = "\n".join(ops).encode()
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(body), body))
        kids.append(len(objects))
    first = len(objects)
    font, tree = first + len(kids) + 1, first + len(kids) + 2
    for content in kids:
        objects.append(b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 792 612] /Contents %d 0 R /Resources << /Font << /F1 %d 0 R >> >> >>"
                       % (tree, content, font))
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    objects.append(b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(b"%d 0 R" % (first + i + 1) for i in range(len(kids))), len(kids)))
    objects.append(b"<< /Type /Catalog /Pages %d 0 R >>" % tree)
    out, at = b"%PDF-1.4\n", []
    for i, o in enumerate(objects, 1):
        at.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, o)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1) + b"".join(b"%010d 00000 n \n" % a for a in at)
    return out + b"trailer << /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objects) + 1, len(objects), xref)


def test_reads_the_report():
    game = [("date", 0, "12/25/2026"), ("time", 0, "05:00 (ET)"), ("matchup", 0, "MIA@BOS"), ("team", 0, "Miami Heat")]
    report = pdf([[game + [("player", 0, "da Silva, Tristan"), ("status", 0, "Questionable"), ("reason", 0, "Injury/Illness - Left Ankle Sprain")],
                   # A reason on two lines around the player's, the upper one nearer to the row above.
                   [("player", 0, "Jackson, Jr., Jaren"), ("status", 0, "Out"), ("reason", 12, "Injury/Illness - Right Patellar Tendon"), ("reason", -7, "Repair / Surgery")],
                   [("team", 0, "Boston Celtics"), ("player", 0, "White, Derrick"), ("status", 0, "Available"), ("reason", 0, "Injury/Illness - Right Calf")]],
                  # The end of the last reason on the next page, then a team without a list.
                  [[("reason", 0, "Contusion")],
                   [("time", 0, "10:30 (ET)"), ("matchup", 0, "LAC@LAL"), ("team", 0, "LA Clippers"), ("reason", 0, "NOT YET SUBMITTED")]]])
    rows, pending = nba_injury.parse(report, NAMES)
    assert [(r["team"], r["player"], r["status"], r["reason"]) for r in rows] == [
        ("MIA", "Tristan da Silva", "Questionable", "Injury/Illness - Left Ankle Sprain"),
        ("MIA", "Jaren Jackson Jr.", "Out", "Injury/Illness - Right Patellar Tendon Repair / Surgery"),
        ("BOS", "Derrick White", "Available", "Injury/Illness - Right Calf Contusion")]
    assert [(r["team"], r["matchup"]) for r in pending] == [("LAC", "LAC@LAL")]
    lists = nba_injury.filings(rows, pending)
    # The Lakers are in a game of the report and list nobody; the Clippers have not filed.
    assert {k: len(v) for k, v in lists.items()} == {(DAY, "MIA"): 2, (DAY, "BOS"): 1, (DAY, "LAL"): 0}


@pytest.mark.parametrize("name, expected", [
    ("Curry, Stephen", "Stephen Curry"), ("Jackson Jr., Jaren", "Jaren Jackson Jr."), ("Porter, Jr., Michael", "Michael Porter Jr."),
    ("Washington, II, TyTy", "TyTy Washington II"), ("Nene", "Nene")])
def test_names(name, expected):
    assert nba_injury.first_last(name) == expected


@pytest.mark.parametrize("reason, short, part", [
    ("Injury/Illness - Left Ankle Sprain", "Left Ankle Sprain", ("Ankle", "Left")),
    ("Injury/Illness - Right ACL Tear", "Right ACL Tear", ("Knee", "Right")),
    ("Injury/Illness - Low Back/Sciatica Management", "Low Back/Sciatica Management", ("Back", None)),
    ("Injury/Illness - Illness", "Illness", ("Illness", None)), ("Personal Reasons", "Personal Reasons", (None, None)),
    ("G League - Two-Way", "G League", (None, None)), ("-", None, (None, None))])
def test_reasons(reason, short, part):
    assert nba_injury.short(reason) == short and nba_injury.body_part(reason) == part


def espn(pid, name, status, back=None):
    return {"player_id": pid, "name": name, "status": status, "return_date": back, "short_comment": "note", "long_comment": "note"}


def official(pid, name, status, reason="Injury/Illness - Left Ankle Sprain"):
    return {"player_id": pid, "name": name, "status": status, "reason": reason}


def test_official_list_wins_once_filed():
    later, today = dt.date(2027, 1, 10), DAY
    feed = [espn(1, "A One", "Day-To-Day", today), espn(2, "B Two", "Out", later), espn(3, "C Three", "Out", today),
            espn(4, "D Four", "Day-To-Day", today), espn(5, "E Five", "Out", later), espn(None, "F Six", "Out", None)]
    assert live.merged(feed, None, DAY) is feed                      # not filed: ESPN's list
    filed = [official(1, "A One", "Out"), official(2, "B Two", "Out"), official(3, "C Three", "Questionable"),
             official(6, "F Six", "Out"), official(7, "G Seven", "Probable")]
    got = {e["name"]: e for e in live.merged(feed, filed, DAY)}
    assert {n: (e["status"], e["return_date"], e.get("short_comment")) for n, e in got.items()} == {
        "A One": ("Out", None, None),                                # ESPN's day-to-day is settled
        "B Two": ("Out", later, "note"),                             # both say out: ESPN knows until when
        "C Three": ("Questionable", None, "note"),
        "F Six": ("Out", None, "note"),                              # ESPN's entry had no NBA id: matched by name
        "G Seven": ("Probable", None, None),
        "E Five": ("Out", later, "note")}                            # out for weeks, the team no longer lists him
    assert not got["E Five"].get("official") and got["A One"]["official"] and got["A One"]["reason"] == "Left Ankle Sprain"
    assert "D Four" not in got                                       # day-to-day on ESPN, not on his team's list: he plays
    assert [e["name"] for e in live.merged(feed, [], DAY)] == ["B Two", "E Five", "F Six"]
    assert feed[0]["status"] == "Day-To-Day"                         # the stored rows are left as they were


@pytest.mark.parametrize("status, back, chance", [
    ("Out", None, 0), ("Out", DAY, 1), ("Out", dt.date(2026, 12, 26), 0), ("Suspension", None, 0), ("Doubtful", None, .05),
    ("Questionable", None, .7), ("Probable", None, .95), ("Available", None, 1), ("Day-To-Day", None, .95), (None, None, 1)])
def test_chance_to_play(status, back, chance):
    assert predict.can_play(status, back, DAY) == chance


def test_key_players_leave_out_the_uncertain():
    df = pd.DataFrame({"pid": [1, 2, 3, 4, 5], "team": "BOS", "ovr": [95., 90., 85., 80., None]})
    inj = {1: official(1, "", "Questionable") | {"return_date": None}, 2: official(2, "", "Probable") | {"return_date": None}}
    assert list(predict._able(df, "BOS", inj, DAY).pid) == [2, 3, 4]


def test_only_filed_lists_are_stored(monkeypatch):
    rows = [{"date": "12/25/2026", "matchup": "MIA@BOS", "team": "MIA", "player": "Known Man", "status": "Out", "reason": "Rest"},
            {"date": "12/25/2026", "matchup": "MIA@BOS", "team": "MIA", "player": "Two Way", "status": "Out", "reason": "G League - Two-Way"},
            {"date": "12/25/2026", "matchup": "MIA@BOS", "team": "MIA", "player": "New Man", "status": "Out", "reason": "Rest"}]
    pending = [{"date": "12/25/2026", "matchup": "MIA@BOS", "team": "BOS"}]
    at = dt.datetime(2026, 12, 24, 17, tzinfo=live.EASTERN)
    monkeypatch.setattr(nba_injury, "latest", lambda session, now: (b"", at, "https://x/Injury-Report_a.pdf"))
    monkeypatch.setattr(nba_injury, "parse", lambda pdf, names: (rows, pending))
    conn = Mock()
    conn.execute.return_value.rowcount = 1
    unmatched, info = live.update_official(conn, {"known man": 7})
    assert unmatched == ["New Man"] and info == {"report": "Injury-Report_a.pdf", "teams": 1, "pending": ["BOS"]}
    (sql, params), = [c.args for c in conn.execute.call_args_list]
    assert "tipoff > now()" in sql and params[:3] == (DAY, "MIA", at)      # never after the game has begun
    assert [p["player_id"] for p in params[3].obj] == [7, None, None]
    monkeypatch.setattr(nba_injury, "parse", lambda pdf, names: ([], []))
    monkeypatch.setattr(nba_injury, "describe", lambda pdf: "")
    with pytest.raises(RuntimeError, match="keeping the stored lists"):
        live.update_official(conn, {})


def test_brief_lines():
    team = {"injuries": [{"name": "A One", "status": "Questionable", "return_date": None, "reason": "Left Ankle Sprain"},
                         {"name": "B Two", "status": "Out", "return_date": "2027-01-10", "reason": None}]}
    assert ai_arena.injury_line({**team, "injury_source": {"official": True, "at": "2026-12-24 17:15"}}) == (
        "Injury report for this game (NBA official, as of 2026-12-24 17:15 ET): "
        "A One (Questionable: Left Ankle Sprain); B Two (Out, expected back 2027-01-10)")
    assert ai_arena.injury_line({"injuries": [], "injury_source": {"official": True, "at": None}}).endswith("(NBA official): nobody listed")
    assert "not filed the official report" in ai_arena.injury_line({**team, "injury_source": {"official": False, "at": None}})


def test_statuses_in_the_rotation_scenarios():
    one = lambda status: {"status": status, "return_date": None}
    assert [arena_stats.chance(one(s), DAY) for s in ("Questionable", "Doubtful", "Out", "Probable", "Available")] == [
        "uncertain", None, None, None, None]
    assert "doubtful" in opportunity.OUT and not {"probable", "available"} & (opportunity.OUT | opportunity.UNCERTAIN)


def test_three_point_luck():
    from collections import Counter
    box = lambda made, tried=30: Counter(fg3m=made, fg3a=tried, fga=90, fta=0, oreb=0, tov=10, pts=100)
    even, hot = (box(10), box(10)), (box(16), box(10))
    season = [even] * 10 + [hot] * 10
    assert arena_stats.three_luck(season, season) == 0
    assert arena_stats.three_luck(season, [hot] * 10) == 9.0       # 3 made threes a game above the season rate, 100 possessions
    assert arena_stats.three_luck(season, [(b, a) for a, b in [hot] * 10]) < 0
    assert arena_stats.three_luck([], []) is None
