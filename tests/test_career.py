"""The running season on the career table (career.py)."""
from ballstats import career


def line(gp, pts, **more):
    return {**dict.fromkeys(["gs", *career.SUMS], 0), "gp": gp, "pts": pts, **more}


def answer(*regular, total=None):
    return {"player": {"name": "P", "first_season": "2025-26", "last_season": "2026-27"}, "regular": list(regular),
            "playoffs": [], "career": {"regular": total} if total else {}, "rating": None}


OLD = line(70, 2000, season="2025-26", team="DAL", age=26)
STALE = line(2, 51, season="2026-27", team="LAL", age=27)


def test_the_running_season_and_the_total_catch_up():
    out = career.freshen(answer(OLD, STALE, total=line(72, 2051)), [line(24, 876, season="2026-27", season_type="regular", team="LAL")])
    assert [(r["season"], r["gp"], r["pts"], r["age"]) for r in out["regular"]] == [("2025-26", 70, 2000, 26), ("2026-27", 24, 876, 27)]
    assert (out["career"]["regular"]["gp"], out["career"]["regular"]["pts"]) == (94, 2876)


def test_a_season_with_fewer_live_games_is_left_alone():
    out = career.freshen(answer(OLD, total=line(70, 2000)), [line(5, 100, season="2025-26", season_type="regular", team="DAL")])
    assert out["regular"] == [OLD] and out["career"]["regular"]["gp"] == 70


def test_a_trade_joins_both_teams_and_a_rookie_gets_a_line():
    out = career.freshen(answer(), [line(3, 30, season="2026-27", season_type="regular", team="DAL"),
                                    line(4, 50, season="2026-27", season_type="regular", team="LAL")])
    assert [(r["team"], r["gp"], r["pts"]) for r in out["regular"]] == [("DAL/LAL", 7, 80)]
    assert out["career"]["regular"]["pts"] == 80
