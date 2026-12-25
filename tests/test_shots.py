"""Every shot of a season from the answers for its months (shots.py, catalog.shot_jobs)."""
import datetime as dt
from types import SimpleNamespace

import pandas as pd
import pytest

from ballstats import catalog, features, shots
from ballstats.collector import params_hash

TODAY = dt.date(2026, 12, 25)


def months(season, today=TODAY):
    return [(j.params["date_from_nullable"], j.params["date_to_nullable"], j.max_age_h) for j in catalog.shot_jobs(season, today)]


def test_a_month_is_asked_for_daily_until_it_is_over():
    daily = catalog.SEASON_MAX_AGE_H
    assert months("2026-27") == [("10/01/2026", "10/31/2026", 53 * 24), ("11/01/2026", "11/30/2026", 23 * 24),
                                 ("12/01/2026", "12/31/2026", daily)]
    # A copy of December from January 2 or later is kept.
    assert [months("2026-27", dt.date(2027, 1, day))[2][2] for day in (1, 2, 3, 4)] == [daily, daily, 24, 48]


def test_months_of_the_two_late_seasons():
    assert [m[0] for m in months("2019-20")] == [f"{m:02d}/01/{y}" for y, m in
           ((2019, 10), (2019, 11), (2019, 12), (2020, 1), (2020, 2), (2020, 3), (2020, 7), (2020, 8))]
    assert months("2019-20")[4][1] == "02/29/2020"
    assert [m[0][:2] for m in months("2020-21")] == ["12", "01", "02", "03", "04", "05"]


def answer(*games):
    """The NBA's answer with one shot in each game."""
    return {"resultSets": [{"name": shots.SHOTS, "headers": ["GAME_ID", "GAME_EVENT_ID"], "rowSet": [[g, 7] for g in games]},
                           {"name": "LeagueAverages", "headers": ["FGA"], "rowSet": [[2]]}]}


@pytest.mark.parametrize("stored, games", [     # (one of its months, answer)
    ([(False, answer("a", "b"))], ["a", "b"]),
    ([(True, answer("a")), (False, answer("a", "b"))], ["a", "b"]),                         # not all months are here
    ([(True, answer("a", "b")), (False, answer("a", "b")), (True, answer("c"))], ["a", "b", "c"]),
    ([(True, answer("a", "b")), (True, answer("a", "b"))], ["a", "b"]),                     # the same shots twice
])
def test_the_fullest_set_of_shots(stored, games):
    assert list(shots.every_shot(SimpleNamespace(execute=lambda *_: stored), "2024-25")["GAME_ID"]) == games


def test_a_season_without_a_shot_chart():
    with pytest.raises(LookupError):
        shots.every_shot(SimpleNamespace(execute=lambda *_: []), "2024-25")


def collected(monkeypatch, answers):
    """The months asked for, from a database with three months of this season and nothing by month of the last one."""
    october, november, december = (params_hash(j.params) for j in catalog.shot_jobs("2026-27", TODAY))
    age_h = {october: 30 * 24, november: 24 * 24, december: 21}
    asked, answers = [], iter(answers)

    class Collector:
        def __init__(self, conn):
            pass

        def fetch(self, endpoint, params, **_):
            asked.append(params["date_from_nullable"])
            return next(answers)
    monkeypatch.setattr(shots, "Collector", Collector)
    shots.collect(SimpleNamespace(execute=lambda sql: SimpleNamespace(
        fetchall=lambda: [("2026-27",), ("2025-26",)] if "DISTINCT" in sql else list(age_h.items()))), TODAY)
    return asked


def test_collect_asks_for_old_and_missing_months_until_one_fails(monkeypatch):
    assert collected(monkeypatch, [{}, {}, {}, None]) == ["11/01/2026", "12/01/2026", "10/01/2025", "11/01/2025"]


def test_collect_leaves_the_rest_to_the_next_hour(monkeypatch):
    monkeypatch.setattr(shots, "PER_RUN", 3)
    assert len(collected(monkeypatch, [{}] * 9)) == 3


def test_an_error_in_collect_does_not_stop_the_update():
    shots.collect(SimpleNamespace(execute=None), TODAY)


def test_the_role_model_keeps_the_shots_it_was_fitted_on(monkeypatch):
    first = pd.DataFrame([[1, 0, 10, "2PT", "Restricted Area"]], columns=["PLAYER_ID", "LOC_X", "LOC_Y", "SHOT_TYPE", "SHOT_ZONE_BASIC"])
    monkeypatch.setattr(features, "_load", lambda *_: first)
    monkeypatch.setattr(features, "every_shot", lambda *_: pd.concat([first, first.assign(LOC_Y=100)]))
    assert features._shot_zones(None, "2025-26", all_shots=False).loc[1, "shot_rim"] == 1
    assert features._shot_zones(None, "2026-27", all_shots=True).loc[1, "shot_rim"] == .5
