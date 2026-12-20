import datetime as dt
import unittest

from ballstats.featured import score, select


class FeaturedGameTests(unittest.TestCase):
    day = dt.date(2026, 12, 19)

    def game(self, gid, **kwargs):
        return dict(game_date=self.day, game_id=gid, home_team="DEN", away_team="LAL",
                    season_type=2, players={}, ai=[], **kwargs)

    def test_only_today(self):
        self.assertIsNone(select(self.day, [], {}))
        other_days = [dict(self.game(str(i)), game_date=self.day + dt.timedelta(days=i)) for i in (-1, 1)]
        self.assertIsNone(select(self.day, other_days, {}))

    def test_suspense_and_lock(self):
        games = [self.game("a", snap_win=.95), self.game("b", snap_win=.51)]
        self.assertEqual(select(self.day, games, {})["game_id"], "b")
        self.assertEqual(select(self.day, games, {}, "a")["game_id"], "a")

    def test_scores_do_not_influence_ranking(self):
        game = self.game("a")
        self.assertEqual(score(game, {}), score(dict(game, home_score=140, away_score=82), {}))

    def test_available_stars_and_votes(self):
        game = self.game("a")
        stars = {"DEN": [{"ovr": 96}], "LAL": [{"ovr": 94}]}
        self.assertGreater(score(dict(game, players=stars), {}), score(game, {}))
        split = [{"winner": "DEN"}, {"winner": "LAL"}]
        self.assertGreater(score(dict(game, ai=split), {}), score(dict(game, ai=split[:1]), {}))
