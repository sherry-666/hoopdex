"""The players' own tracked matchups in the AI arena's brief (guarding.py)."""
import datetime as dt

import pytest

from ballstats import blind_test, guarding

DAY = dt.date(2026, 12, 1)
SMALL, WING, BIG = 74, 79, 84      # inches


def answer(home, away, scorer_first=True):
    """The NBA's answer for a game, from {side: [(scorer, defender, possessions, points, FGM, FGA, 3PM, 3PA)]}."""
    sides = {"homeTeam": home, "awayTeam": away} if scorer_first else {"homeTeam": away, "awayTeam": home}
    teams = {}
    for team, rows in sides.items():
        players = {}
        for o, d, *stats in rows:
            first, second = (o, d) if scorer_first else (d, o)
            players.setdefault(first, []).append({"personId": second, "nameI": "?", "statistics": {
                "matchupMinutes": "0:23", "matchupFieldGoalsPercentage": .5, **dict(zip(guarding.STATS, stats))}})
        teams[team] = {"teamId": 1, "players": [{"personId": p, "position": "", "matchups": m} for p, m in players.items()]}
    return {"meta": {"version": 1}, "boxScoreMatchups": {"gameId": "0022600001", **teams}}


HOME = [(1, 11, 30.26, 60, 22, 40, 6, 14), (1, 12, 0, 0, 0, 0, 0, 0), (2, 12, 40.0, 41, 15, 33, 3, 9)]
AWAY = [(11, 1, 35.0, 52, 20, 41, 5, 12), (12, 2, 20.0, None, 0, 4, 0, 2)]
POINTS = {1: 62, 2: 41, 11: 52, 12: 1, 99: 30}


@pytest.mark.parametrize("scorer_first", [True, False])
def test_the_box_score_tells_who_the_scorer_is(scorer_first):
    assert guarding.read(answer(HOME, AWAY, scorer_first), POINTS) == {
        "home": [[1, 11, 30.3, 60, 22, 40, 6, 14], [2, 12, 40.0, 41, 15, 33, 3, 9]],
        "away": [[11, 1, 35.0, 52, 20, 41, 5, 12], [12, 2, 20.0, 0, 0, 4, 0, 2]]}


@pytest.mark.parametrize("body, points", [
    (answer(HOME, AWAY), {1: 10, 2: 90, 11: 5, 12: 80}),
    (answer(HOME, AWAY), {}),                                               # no box score yet
    ({"boxScoreMatchups": {"homeTeam": None, "awayTeam": None}}, POINTS)])
def test_a_game_that_does_not_add_up_is_left_out(body, points):
    with pytest.raises(ValueError):
        guarding.read(body, points)


def season(games=10):
    """1 is the scorer both teams' defences are built for. 11 is a small defender who has him most, 12 a big one who takes over
    late, 13 a big one who only sees the other big man, 3."""
    side = [[1, 11, 20, 12, 4, 8, 1, 3], [1, 12, 5, 10, 4, 6, 0, 0], [2, 11, 20, 4, 2, 8, 0, 2], [2, 12, 10, 4, 2, 4, 0, 1],
            [3, 13, 30, 9, 4, 6, 0, 0], [3, 12, 15, 3, 1, 4, 0, 0], [4, 13, 2, 50, 9, 9, 0, 0]]
    return guarding.Season("2026-27", [(DAY+dt.timedelta(days=i), {"home": side, "away": []}) for i in range(games)],
                           {1: SMALL, 2: WING, 3: BIG, 11: SMALL, 12: BIG, 13: BIG})


def test_whom_a_defender_guards():
    s = season()
    assert s.guarding(11) == [[50, 50, 0], 80]          # 20 of the 25 possessions of 1 a game
    assert s.guarding(12) == [[17, 33, 50], 20]
    assert s.guarding(13) == [[0, 0, 100], 0]           # the height of 4 is unknown; too few possessions to be a game's top scorer
    assert season(games=2).guarding(12) is None and s.guarding(99) is None      # 60 possessions, none


def test_the_share_counts_only_the_games_he_played():
    side = [[1, 11, 20, 30, 0, 0, 0, 0], [1, 12, 20, 10, 0, 0, 0, 0], [2, 13, 40, 20, 0, 0, 0, 0]]
    without = [[1, 11, 40, 30, 0, 0, 0, 0], [2, 13, 40, 20, 0, 0, 0, 0]]
    s = guarding.Season("2026-27", [(DAY, {"home": side, "away": []}), (DAY, {"home": without, "away": []})], {})
    assert s.on_top == {11: 60/80, 12: .5, 13: 0}


def rotation(*players):
    return [dict(player_id=p, name=name, status=status, pts=pts) for p, name, status, pts in players]


def test_lines_of_the_brief():
    s = season()
    home, away = rotation((1, "Star", None, 30), (2, "Wing", "Questionable", 12)), rotation((12, "Center", None, 9), (11, "Stopper", "Out", 8))
    assert s.between(home, away) == [["2026-27", "Wing", "Center", 100, 40, "20-40", "0-10"], ["2026-27", "Star", "Center", 50, 100, "40-60", "0-0"]]
    assert s.side(home) == [] and guarding.render([]) == []             # they never guarded anybody
    line, = guarding.render(s.side(away))                               # Stopper is out
    assert line == ("Tracked guarding, % of his possessions on scorers up to 193 | 196-203 | 206+ cm (% of the opposing top scorer's "
                    "possessions he took): Center 17|33|50 (20)")
    assert "this regular season through 2026-12-10." in guarding.legend(dict(through=s.through.isoformat(), games=s.games))


def test_the_models_see_the_lines_without_names():
    s = season()
    sides = {"home": rotation((1, "Al Star", None, 30), (2, "Bo Wing", None, 12)), "away": rotation((12, "Cy Center", None, 9), (11, "Di Stopper", None, 8))}
    team = lambda side, code: dict(
        name=code+" Team", team=code, injuries=[], record="0-0", home_record="0-0", road_record="0-0", last10="0-0", streak="", back_to_back=False,
        rest=1, games7=2, sos=None, efficiency={}, projected=[], tracked=s.side(sides[side]),
        rotation=[{**dict.fromkeys("gp min reb ast stl blk fg_pct fg3_pct fg3a ts".split(), 1), **p, "last5": [5]} for p in sides[side]])
    brief = dict(home=team("home", "BOS"), away=team("away", "DET"), season="2026-27", date="2026-12-20", playoffs=False, head_to_head=[],
                 tracked=dict(through="2026-12-10", games=10), matchups=s.between(sides["home"], sides["away"]))
    named, blind, names = blind_test.prompts(brief)
    assert "Cy Center 17|33|50 (20); Di Stopper 50|50|0 (80)" in named and "2026-27/Al Star/Di Stopper/200/120/40-80/10-30; " in named
    assert "A01 17|33|50 (20); A02 50|50|0 (80)" in blind and "2026-27/B01/A02/200/120/40-80/10-30; " in blind
    assert blind.count("Tracked guarding") == 1 and "may mean a late pickup" in blind and names["A02"] == "Di Stopper"


class Conn:
    """The statements of refresh(), answered from memory."""
    def __init__(self, bodies, stored=()):
        self.bodies, self.stored, self.saved = bodies, set(stored), {}

    def execute(self, sql, params=()):
        if "LeagueGameFinder" in sql:
            headers = ["GAME_ID", "GAME_DATE", "WL"]
            out = [({"resultSets": [{"headers": headers, "rowSet": [[g, "2026-12-01", "W"] for g in ("a", "b", "c")]}]},)]
        elif "to_regclass" in sql:
            out = [(None,)]
        elif sql.startswith("SELECT game_id FROM live.guarding"):
            out = [(g,) for g in self.stored]
        elif sql.startswith("SELECT game_date, player_id, pts"):
            out = [(DAY, p, n) for p, n in POINTS.items()]
        elif sql.startswith("SELECT params->>'game_id', body"):
            out = [(g, self.bodies[g]) for g in params[0]]
        elif sql.startswith("SELECT params->>'game_id'"):
            out = [(g,) for g in self.bodies]
        else:
            assert sql.startswith("INSERT INTO live.guarding"), sql
            game, season, day, version, pairs = params
            assert (season, day, version) == ("2026-27", DAY, guarding.VERSION)
            self.saved[game], out = pairs.obj, []
        return type("Rows", (list,), dict(fetchone=lambda r: r[0] if r else None, fetchall=lambda r: list(r)))(out)


def test_only_new_games_of_the_season_are_read(caplog):
    caplog.set_level("INFO")
    good = answer(HOME, AWAY)
    conn = Conn({"a": good, "b": good, "c": {"boxScoreMatchups": {"homeTeam": {"players": [{}]}, "awayTeam": {}}}, "preseason": good}, stored={"a"})
    guarding.refresh(conn, "2026-27")
    assert set(conn.saved) == {"b"} and conn.saved["b"]["home"][0][:2] == [1, 11]
    assert "read 1 of 2 new games, 98.1% of the points" in caplog.text and "c left out, ValueError: no box score" in caplog.text


def test_numbers_for_the_log():
    text = season().check()
    assert text.startswith("10 games; 102 possessions a game; heights unknown: 1 of 7; points per 100 by a pair's possessions in the "
                           "game, bounds (1, 4, 16): 2500 (2%), 57 (29%), 36 (69%); most possessions (scorer, defender): 3 13 300 poss 90 pts,")
    assert "3 defenders, most of the opposing top scorers: 11 80% (50/50/0), 12 20% (17/33/50), 13 0%" in text
