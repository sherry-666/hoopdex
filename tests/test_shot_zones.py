"""Hot zones of the player page (shot_zones.py)."""
import contextlib

import pandas as pd
import pytest

from ballstats import shot_zones as sz

SHOTS = pd.DataFrame([  # player, NBA zone, feet from the hoop to his right and away from the baseline, made
    (1, "Restricted Area", 1, 1, 1), (1, "Restricted Area", 0, -2, 0), (1, "Mid-Range", -16, 2, 1), (1, "Mid-Range", -13, 11, 0),
    (1, "Mid-Range", 3, 17, 1), (1, "Above the Break 3", 12, 21, 1), (1, "Above the Break 3", 18, 18, 0),
    (1, "Above the Break 3", 2, 41, 0), (1, "Backcourt", 0, 60, 0),
    (2, "Restricted Area", 0, 2, 1), (2, "Right Corner 3", 23, 1, 0), (2, "In The Paint (Non-RA)", -5, 8, 1),
], columns=["PLAYER_ID", "SHOT_ZONE_BASIC", "LOC_X", "LOC_Y", "SHOT_MADE_FLAG"])
SHOTS[["LOC_X", "LOC_Y"]] *= 10


def categories(**players):
    """A frame per NBA category from player -> ((made, attempted) inside 6 ft, inside 10 ft, twos, threes)."""
    return {name: pd.DataFrame([{"CLOSE_DEF_PERSON_ID": int(p[1:]), "GP": 20, made: v[i][0], tried: v[i][1]}
                                for p, v in players.items() if v[i]])
            for i, (name, (made, tried)) in enumerate(sz.CATEGORIES.items())}


def test_offense_counts_by_zone_and_leaves_out_heaves():
    out = sz.offense(SHOTS)
    assert out[1] == {"rim": [1, 2], "mid_l": [1, 1], "mid_lc": [0, 1], "mid_c": [1, 1], "arc_c": [1, 1], "arc_rc": [0, 1]}
    assert out[2] == {"rim": [1, 1], "corner_r": [0, 1], "paint": [1, 1]}
    assert out[sz.LEAGUE]["rim"] == [2, 3] and out[sz.LEAGUE]["corner_r"] == [0, 1]


def test_defense_bands_do_not_overlap():
    out = sz.defense(categories(p7=((10, 20), (14, 30), (20, 45), (9, 25)), p8=((3, 4), (3, 4), (5, 9), None)))
    assert out[7] == {"ft6": [10, 20], "ft10": [4, 10], "two": [6, 15], "three": [9, 25]}
    assert out[8] == {"ft6": [3, 4], "ft10": [0, 0], "two": [2, 5], "three": [0, 0]}
    assert out[sz.LEAGUE] == {"ft6": [13, 24], "ft10": [4, 10], "two": [8, 20], "three": [9, 25]}


def test_a_defender_listed_twice_counts_once():
    frames = categories(p7=((10, 20), (14, 30), (20, 45), (9, 25)))
    for name, (made, tried) in sz.CATEGORIES.items():
        frames[name] = pd.concat([frames[name], frames[name].assign(GP=3, **{made: 1, tried: 2})])
    assert sz.defense(frames)[7]["ft6"] == [10, 20]


def test_view_puts_the_league_next_to_him():
    shots, guarded = sz.offense(SHOTS), sz.defense(categories(p1=((1, 4), (1, 4), (2, 6), (0, 1))))
    rows = {p: {"offense": shots[p], "defense": guarded[p]} for p in (sz.LEAGUE, 1)}
    seen = sz.view(rows)
    assert {"zone": "rim", "made": 1, "att": 2, "league": 0.6667} in seen["offense"]
    assert {"zone": "corner_r", "made": 0, "att": 0, "league": 0.0} in seen["offense"]     # nobody's zone is left out
    assert [z["zone"] for z in seen["defense"]] == ["ft6", "two", "three"]                 # the league took none from 6-10 ft
    assert sz.view({sz.LEAGUE: rows[sz.LEAGUE]}) is None


def test_a_broken_season_does_not_stop_the_update(monkeypatch):
    class Conn:                                             # two seasons are due
        execute = lambda self, *_: self
        fetchall = lambda self: [("2026-27", None), ("2025-26", None)]
    asked = []

    def load(conn, endpoint, season, *_, **__):
        asked.append(season)
        raise TypeError("a number is missing")
    monkeypatch.setattr(sz, "_load", load)
    sz.refresh(Conn())
    assert asked == ["2026-27", "2025-26"]


@pytest.mark.parametrize("taken, players", [(101_000, {0, 1, 2}), (219_000, {0})])
def test_a_cut_off_shot_chart_gives_no_zones(monkeypatch, taken, players):
    class Conn:                                             # one season is due, and the rows written are kept
        rows = []
        execute = lambda self, *_: self
        fetchall = lambda self: [("2024-25", None)]
        transaction = cursor = lambda self: contextlib.nullcontext(self)
        executemany = lambda self, sql, rows: self.rows.extend(rows)
    chart = pd.concat([SHOTS] * 8400)                       # 100,800 shots: where one answer of the NBA ends
    frames = categories(p1=((1, 4), (1, 4), (2, 6), (0, 1)))

    def load(conn, endpoint, season, *_, defense_category=None, **__):
        return pd.DataFrame({"FGA": [taken]}) if endpoint == "LeagueDashPlayerStats" else frames[defense_category]
    monkeypatch.setattr(sz, "_load", load)
    monkeypatch.setattr(sz, "every_shot", lambda conn, season: chart)
    conn = Conn()
    conn.rows = []
    sz.refresh(conn)
    assert {row[1] for row in conn.rows} == players
    if players == {0}:
        assert sz.view({0: {"offense": conn.rows[0][3].obj, "defense": conn.rows[0][4].obj}}) is None
