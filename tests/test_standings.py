import datetime as dt
import unittest
from unittest.mock import MagicMock, patch

from ballstats import live, standings

TEAMS = sorted(standings.EAST) + "DAL DEN GSW HOU LAC LAL MEM MIN NOP OKC PHX POR SAC SAS UTA".split()
DAY = dt.datetime(2026, 11, 1, 1, tzinfo=dt.timezone.utc)


def game(gid, home, away, hs, as_, day=0, done=True):
    at = DAY + dt.timedelta(days=day)
    row = lambda team, opp, is_home, a, b: dict(game_id=str(gid), team=team, opp=opp, home=is_home, tipoff=at, game_date=at.date(),
                                                completed=done, team_score=a if done else None, opp_score=b if done else None)
    return [row(home, away, True, hs, as_), row(away, home, False, as_, hs)]


def schedule(*games):
    """The given games plus one still to play for every team, so the table is complete."""
    rows = [r for g in games for r in g]
    for i in range(0, 30, 2):
        rows += game(f"later{i}", TEAMS[i], TEAMS[i + 1], 0, 0, day=100, done=False)
    return rows


def by_team(rows):
    return {r["team"]: r for r in rows}


class Table(unittest.TestCase):
    def test_records_streak_and_games_behind(self):
        t = by_team(standings.table(schedule(
            game(1, "BOS", "MIA", 110, 100, 0), game(2, "LAL", "BOS", 120, 100, 1),
            game(3, "BOS", "NYK", 90, 80, 2), game(4, "MIA", "BOS", 95, 99, 3))))
        b = t["BOS"]
        self.assertEqual((b["conf"], b["rank"], b["wins"], b["losses"], b["home"], b["road"], b["conf_record"], b["last10"], b["streak"]),
                         ("East", 1, 3, 1, "2-0", "1-1", "3-0", "3-1", "W2"))
        self.assertEqual((b["pts_for"], b["pts_against"], b["games_behind"]), (99.75, 98.75, 0))
        self.assertEqual((t["MIA"]["streak"], t["MIA"]["games_behind"]), ("L2", 2))
        self.assertEqual((t["ATL"]["win_pct"], t["ATL"]["streak"], t["ATL"]["games_behind"]), (None, None, 1))
        self.assertEqual(t["LAL"]["rank"], 1)
        for conf in ("East", "West"):
            self.assertEqual(sorted(r["rank"] for r in t.values() if r["conf"] == conf), list(range(1, 16)))

    def test_order_is_win_pct_then_wins_then_point_difference(self):
        t = by_team(standings.table(schedule(
            game(1, "BOS", "LAL", 101, 100, 0), game(2, "BOS", "LAL", 101, 100, 1),
            game(3, "NYK", "SAC", 130, 100, 0), game(4, "MIA", "SAC", 105, 100, 1))))
        self.assertEqual([t[x]["rank"] for x in ("BOS", "NYK", "MIA")], [1, 2, 3])

    def test_cup_final_counts_for_nothing(self):
        games = schedule(game(1, "BOS", "SAS", 110, 100, 10), game(2, "SAS", "BOS", 110, 100, 80), game(3, "BOS", "SAS", 94, 84, 40))
        self.assertEqual(standings.cup_final(games), "3")
        self.assertEqual((by_team(standings.table(games))["BOS"]["wins"], by_team(standings.table(games))["SAS"]["losses"]), (1, 1))

    def test_two_meetings_or_conference_rivals_hold_no_cup_final(self):
        self.assertIsNone(standings.cup_final(schedule(game(1, "BOS", "SAS", 1, 0, 40), game(2, "SAS", "BOS", 1, 0, 80))))
        self.assertIsNone(standings.cup_final(schedule(*(game(i, h, a, 1, 0, 38 + i) for i, (h, a) in enumerate(
            [("BOS", "NYK"), ("NYK", "BOS"), ("BOS", "NYK")])))))

    def test_incomplete_schedule_gives_no_table(self):
        self.assertEqual(standings.table(game(1, "BOS", "LAL", 101, 100)), [])


class WhenScoresFail(unittest.TestCase):
    def test_standings_are_left_alone(self):
        with (patch.object(live, "update_injuries_any", return_value=(1, [], "espn")), patch.object(live, "player_index", return_value={}),
              patch.object(live, "update_scores_any", side_effect=RuntimeError("refused")), patch.object(live, "update_standings") as st):
            with self.assertRaises(RuntimeError):
                live.update_light(MagicMock())
        st.assert_not_called()


if __name__ == "__main__":
    unittest.main()
