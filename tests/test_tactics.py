"""Synthetic NBA result sets exercising both sides of one trade."""
import pytest

from ballstats import tactics
from ballstats.team_features import PLAY_TYPE_FEATURES


def result(name, rows):
    return {"name": name, "headers": list(rows[0]), "rowSet": [list(r.values()) for r in rows]}


def answers():
    for kind in [*PLAY_TYPE_FEATURES, "Misc"]:
        cuts = kind == "Cut"
        teams = [dict(TEAM_ID=1, TEAM_ABBREVIATION="DEN", POSS=200 if cuts else 100, PPP=1.11),
                 dict(TEAM_ID=2, TEAM_ABBREVIATION="BOS", POSS=300, PPP=0.93)]
        players = [dict(TEAM_ID=1, TEAM_ABBREVIATION="DEN", PLAYER_ID=7, PLAYER_NAME="Lee Adams", POSS=60 if cuts else 5, PTS=72 if cuts else 6),
                   dict(TEAM_ID=1, TEAM_ABBREVIATION="DEN", PLAYER_ID=8, PLAYER_NAME="Sam Jones", POSS=20, PTS=14),
                   dict(TEAM_ID=2, TEAM_ABBREVIATION="BOS", PLAYER_ID=7, PLAYER_NAME="Lee Adams", POSS=10, PTS=0)]
        for side, rows in [("T", teams), ("P", players)]:
            yield (dict(player_or_team_abbreviation=side, play_type_nullable=kind),
                   {"resultSets": [result("SynergyPlayType", rows)]})

    sent = [dict(TEAM_ID=1, PLAYER_ID=7, PASS_TEAMMATE_PLAYER_ID=8, PASS_TO="Jones, Sam", PASS=230, AST=30)]
    received = [dict(TEAM_ID=1, PLAYER_ID=7, PASS_TEAMMATE_PLAYER_ID=8, PASS_FROM="Jones, Sam", PASS=170, AST=22)]
    yield dict(player_id=7, team_id=1), {"resultSets": [result("PassesMade", sent), result("PassesReceived", received)]}


def test_rank_by_frequency_not_volume_and_ignore_misc():
    profiles = tactics.build(answers())
    den = profiles["DEN", 0]["plays"]
    assert len(den) == 10
    assert sum(p["share"] for p in den) == pytest.approx(1)
    assert den[0]["kind"] == "Cut"
    assert den[0]["rank"] == 1 and den[0]["of"] == 2 and den[1]["rank"] == 2
    assert den[0]["share"] == pytest.approx(200 / 1100)
    assert den[0]["ppp"] == 1.11
    assert den[0]["league_ppp"] == pytest.approx((200 * 1.11 + 300 * .93) / 500)
    assert [p["player_id"] for p in den[0]["leaders"]] == [7, 8]


def test_separate_stints_and_denominators():
    profiles = tactics.build(answers())
    den = profiles["DEN", 7]["plays"]
    bos = profiles["BOS", 7]["plays"]
    assert den[0]["share"] == pytest.approx(60 / 105)
    assert den[0]["team_share"] == 0.75
    assert den[0]["ppp"] == 1.2
    assert den[0]["team_rank"] == 1 and den[1]["team_rank"] == 2
    assert all(p["ppp"] == 0 and p["share"] == .1 and p["team_share"] == 1 for p in bos)


def test_pass_directions_and_missing_history():
    profiles = tactics.build(answers())
    den, bos = profiles["DEN", 7], profiles["BOS", 7]
    assert den["sent"] == [dict(player_id=8, name="Sam Jones", passes=230, assists=30)]
    assert den["received"][0]["passes"] == 170
    assert bos["sent"] == bos["received"] == []


def test_missing_category_does_not_inflate_shares():
    src = list(answers())
    players = tactics.build(src[1:])  # first team category missing
    assert set(players) == {("DEN", 7), ("DEN", 8), ("BOS", 7)}
    del src[1]  # first player category missing
    teams = tactics.build(src)
    assert set(teams) == {("DEN", 0), ("BOS", 0)}
    assert teams["DEN", 0]["plays"][0]["leaders"] == []


def test_duplicates_do_not_count_twice_and_ties_share_rank():
    src = list(answers())
    for params, body in src:
        rows = body["resultSets"][0]["rowSet"]
        if params.get("player_or_team_abbreviation") == "T":
            rows[1][2] = rows[0][2]
        elif params.get("player_or_team_abbreviation") == "P":
            rows.append(rows[0])
    out = tactics.build(src)
    assert all(p["rank"] == 1 for team in ["BOS", "DEN"] for p in out[team, 0]["plays"])
    assert out["DEN", 7]["plays"][0]["team_share"] == 0.75
    assert len(out["DEN", 0]["plays"][0]["leaders"]) == 2
