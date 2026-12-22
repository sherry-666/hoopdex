import datetime as dt
import unittest

from ballstats import stats_scores


def row(gid, team, matchup, wl, pts, date="2026-12-21"):
    return {"GAME_ID": gid, "GAME_DATE": date, "TEAM_ABBREVIATION": team, "MATCHUP": matchup, "WL": wl, "PTS": pts}


class StatsScores(unittest.TestCase):
    def test_final_game_pairs_home_and_away(self):
        games = stats_scores.final_games([
            row("0022600433", "CHA", "CHA vs. PHI", "W", 112),
            row("0022600433", "PHI", "PHI @ CHA", "L", 108),
        ])
        self.assertEqual(games, [{"game_id": "0022600433", "date": dt.date(2026, 12, 21), "home": "CHA",
                                  "away": "PHI", "home_score": 112, "away_score": 108}])
        self.assertEqual(stats_scores.update_rows(games), [
            (112, 108, "CHA", "PHI", dt.date(2026, 12, 21)),
            (108, 112, "PHI", "CHA", dt.date(2026, 12, 21)),
        ])

    def test_unfinished_half_published_or_contradictory_games_are_skipped(self):
        rows = [
            row("1", "LAC", "LAC vs. DEN", None, 50), row("1", "DEN", "DEN @ LAC", None, 48),   # still playing
            row("2", "BKN", "BKN vs. POR", "W", 101),                                            # one side only
            row("3", "MIA", "MIA vs. CHI", "W", 90), row("3", "CHI", "CHI @ MIA", "L", 95),      # W with fewer points
            row("4", "NOP", "NOP vs. MEM", "W", None), row("4", "MEM", "MEM @ NOP", "L", 99),    # no score
            row("5", "SAS", "SAS vs. MIL", "W", 120, "bad"), row("5", "MIL", "MIL @ SAS", "L", 100, "bad"),
        ]
        self.assertEqual(stats_scores.final_games(rows), [])

    def test_neutral_site_listing_without_vs_is_skipped(self):
        rows = [row("6", "ORL", "ORL @ SAC", "W", 110), row("6", "SAC", "SAC @ ORL", "L", 100)]
        self.assertEqual(stats_scores.final_games(rows), [])


if __name__ == "__main__":
    unittest.main()
