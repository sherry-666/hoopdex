import datetime as dt
from unittest.mock import MagicMock, patch

from ballstats import ai_arena, arena_context, arena_tactics as tactics, blind_test, catalog

DAY = dt.date(2026, 12, 20)
BOS, CLE = 1610612738, 1610612739


def sample(scope, side, rows):
    params = catalog.synergy_job("2026-27", "Regular Season", scope, "Cut", side).params
    headers = ["TEAM_ID", "POSS", "POSS_PCT", "PPP", "PLAYER_ID", "PLAYER_NAME"]
    return params, {"resultSets": [dict(headers=headers, rowSet=rows)]}, DAY


def test_two_directions_with_rotation_only_and_masked_names():
    data = tactics.summarize([
        sample("T", "offensive", [[BOS, 100, .07, 1.21], [CLE, 90, .06, 1.15]]),
        sample("T", "defensive", [[BOS, 50, .04, 1.14], [CLE, 110, .08, 1.30]]),
        sample("P", "offensive", [[BOS, 33, .1, 1.1, 12345, "Raw Player"],
                                  [CLE, 44, .1, 1.1, 12345, "Old Team"],
                                  [BOS, 50, .2, 1.0, 54321, "Outside Rotation"]])])
    headers = ["TEAM_ID", "PLAYER_ID", "GP", "ELBOW_TOUCHES", "ELBOW_TOUCH_PASSES", "ELBOW_TOUCH_AST"]
    data.update(tactics.summarize([
        (dict(pt_measure_type="ElbowTouch", player_or_team=scope),
         {"resultSets": [dict(headers=headers, rowSet=[row])]}, DAY)
        for scope, row in [("Team", [BOS, None, 20, 205, 85, 17]), ("Player", [BOS, 12345, 18, 53, 27, 9])]]))
    player = dict(player_id=12345, name="First Finisher", status="Out", gp=20, min=28, pts=14, reb=5, ast=2,
                  stl=1, blk=0, fg_pct=45, fg3_pct=32, fg3a=3, ts=56, last5=[])
    away = dict(name="Boston Celtics", team="BOS", rotation=[player], injuries=[], projected=[], record="12-8",
                home_record="6-4", road_record="6-4", last10="6-4", streak="", back_to_back=False,
                rest=None, games7=0, sos=None, efficiency={})
    home = dict(away, name="Cleveland Cavaliers", team="CLE", rotation=[])
    text = tactics.render(data, away, home)
    assert "Cut - | 7.0%/1.21/100 vs 8.0%/1.30/110 (First Finisher 33) | 6.0%/1.15/90 vs 4.0%/1.14/50" in text
    brief = dict(home=home, away=away, season="2026-27", date=DAY.isoformat(),
                 playoffs=False, head_to_head=[], matchups=[], tactics=text)
    _, blind, aliases = blind_test.prompts(brief)
    assert "away 20/205/85/17" in blind and "A01 18/53/27/9" in blind
    assert "A01 [Out]" in blind and "(A01 33)" in blind and aliases["A01"] == player["name"]
    assert all(x not in blind for x in ("BOS", "CLE", "First Finisher", "Raw Player", "Old Team",
                                        "Outside Rotation", "12345", "54321", "A01 44"))


def test_missing_evidence_is_not_zero_or_a_league_average():
    away, home = dict(team="BOS", rotation=[]), dict(team="CLE", rotation=[])
    data = tactics.summarize([sample("T", "defensive", [[CLE, 10, .02, 0], [BOS, 0, 0, None]])])
    assert "Cut - | - vs 2.0%/0.00/10 | -" in tactics.render(data, away, home)
    assert tactics.render({}, away, home) == ""
    data = tactics.summarize([sample("P", "offensive", [[BOS, 30, .1, 1.1, 12345, "Raw Player"]])])
    assert tactics.render(data, away, home) == ""


def test_league_reference_weights_possessions():
    rows = [[tid, 10, .1, 1] for tid in arena_context.ABBR if tid != BOS]
    rows.append([BOS, 290, .1, 2])
    data = tactics.summarize([sample("T", "offensive", rows)])
    assert data["Cut"]["league"] == "1.50"


def test_optional_collection_only_requests_ten_team_defenses_and_stops_on_failure():
    with patch.object(tactics, "Collector") as collector:
        fetch = collector.return_value.fetch
        tactics.collect_defense(None, "2026-27")
        assert len(fetch.call_args_list) == 10
        for call, play in zip(fetch.call_args_list, tactics.PLAYS):
            assert call.args == ("SynergyPlayTypes", catalog.synergy_job("2026-27", "Regular Season",
                                                                        "T", play, "defensive").params)
            assert call.kwargs == dict(keep_on_error=True, retries=1, max_age_h=catalog.SEASON_MAX_AGE_H)
        fetch.reset_mock()
        fetch.return_value = None
        tactics.collect_defense(None, "2026-27")
        fetch.assert_called_once()


def test_tactics_failure_keeps_other_slate_evidence():
    game = dict(season="2026-27", game_date=DAY, home="BOS", away="CLE")
    with patch.object(arena_context, "cached_context", return_value={"BOS": ["zone"]}), \
            patch.object(ai_arena.guarding, "load", return_value=None), \
            patch.object(tactics, "load", side_effect=RuntimeError("missing")):
        assert ai_arena.slate(MagicMock(), [game]) == dict(context={"BOS": ["zone"]}, tracked=None, tactics={}, skills={})


def test_shot_actions_use_pre_game_attempts_and_points_in_both_directions():
    headers = ["GAME_DATE", "TEAM_ID", "HTM", "VTM", "SHOT_MADE_FLAG", "ACTION_TYPE", "SHOT_TYPE"]
    rows = [[date, BOS, "CLE", "BOS", made, "Running Pull-Up Jump Shot", "3PT Field Goal"]
            for date in ("20261219", "20261220", "20261221") for made in (0, 1)]
    body = {"resultSets": [dict(name="Shot_Chart_Detail", headers=headers, rowSet=rows)]}
    counts = arena_context.zones(body, DAY)
    for key in (("BOS", "attack"), ("CLE", "allowed")):
        assert counts[key]["run", "shots"] == 2 and counts[key]["run", "pts"] == 3
        assert not counts[key]["pull-up/stepback", "shots"]
