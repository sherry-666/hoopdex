"""The players' own tracked matchups in the AI arena's brief (guarding.py)."""
import datetime as dt

import pytest

from ballstats import guarding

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


def season(games=10, extra=()):
    """1 (a guard) scores .5 a possession on everyone but big men, on whom every guard makes twice as much. 2 is a guard at
    .25. 11 is a small defender, 12 a big one, 13 a small one who gives up more than the others."""
    side = [[1, 11, 20, 10, 4, 8, 1, 3], [1, 12, 10, 10, 4, 6, 0, 0], [2, 11, 20, 5, 2, 8, 0, 2], [2, 12, 10, 5, 2, 4, 0, 1]]
    return guarding.Season("2026-27", [(DAY+dt.timedelta(days=i), {"home": side+list(extra), "away": []}) for i in range(games)],
                           {1: SMALL, 2: SMALL, 11: SMALL, 12: BIG, 13: SMALL})


def test_more_points_on_big_men_are_expected_when_all_guards_make_them():
    s = season()
    small, wing, big = s.scoring(1)
    assert small[:2] == [200, 100] and big[:2] == [100, 100] and wing is None
    # He makes 1 a possession on the big man and .5 on the small one, but so does the other guard at his level.
    assert (small[2], big[2]) == (100, 100) and not small[3] and not big[3]
    assert s.defending(12) == [200, 150, 150, False, 33] and s.defending(11)[1:3] == [150, 150]


def test_a_defender_is_compared_with_the_same_scorers_on_others():
    s = season(extra=[[1, 13, 10, 12, 5, 6, 1, 2]])     # 1.2 a possession where he makes .5 on 11
    poss, points, expected, chance, top = s.defending(13)
    assert (poss, points) == (100, 120) and 45 < expected < 75
    assert chance                                       # far more than the spread of the season's pairs
    assert top == 25                                    # 10 of the 40 possessions of 1, the best scorer of these games
    assert s.defending(99) is None and s.scoring(99) is None


def test_the_share_counts_only_the_games_he_played():
    side = [[1, 11, 20, 30, 0, 0, 0, 0], [1, 12, 20, 10, 0, 0, 0, 0], [2, 13, 40, 20, 0, 0, 0, 0]]
    without = [[1, 11, 40, 30, 0, 0, 0, 0], [2, 13, 40, 20, 0, 0, 0, 0]]
    s = guarding.Season("2026-27", [(DAY, {"home": side, "away": []}), (DAY, {"home": without, "away": []})], {})
    assert s.on_top == {11: 60/80, 12: .5, 13: 0}


def rotation(*players):
    return [dict(player_id=p, name=name, status=status, pts=pts) for p, name, status, pts in players]


def test_lines_of_the_brief():
    s = season()
    home, away = rotation((1, "Star", None, 30), (2, "Guard", "Questionable", 12)), rotation((12, "Center", None, 9), (11, "Stopper", "Out", 8))
    pairs = s.between(home, away)
    assert pairs == [["2026-27", "Star", "Center", 100, 100, "40-60", "0-0"], ["2026-27", "Guard", "Center", 100, 50, "20-40", "0-10"]]
    own = s.side(away)
    assert [name for name, _ in own["defending"]] == ["Center"] and own["scoring"] == []        # Stopper is out, Center never scored
    lines = guarding.render(own)
    assert len(lines) == 1 and "Center 200/150/" in lines[0] and "(33%)" in lines[0]
    scoring, = guarding.render(s.side(home))
    assert scoring.startswith("Tracked scoring on defenders up to 193 | 196-203 | 206+ cm") and "Star 200/100/100 | - | 100/100/100; Guard " in scoring
    assert "this regular season through 2026-12-10." in guarding.legend(dict(through=s.through.isoformat(), games=s.games))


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
    assert text.startswith("10 games; 60 possessions a game; points per 100 by height of scorer/defender: 0/0 37.5, 0/2 75.0;")
    assert "0 of 2 defenders" in text and "1 11 200 poss 100 pts" in text
