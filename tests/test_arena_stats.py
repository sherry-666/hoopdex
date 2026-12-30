import datetime as dt
import unittest
import unittest.mock
from unittest.mock import Mock

from ballstats import arena_stats as stats


class ArenaStatsTests(unittest.TestCase):
    def boxes(self):
        for game in range(12):
            for pid in range(1, 17):
                yield dict(game_id=str(game), player_id=pid, mine=pid<=8, name=f"Player {pid}",
                           started=pid<=5, min=30, pts=game, reb=5, ast=3, stl=1, blk=1,
                           fga=10, fgm=5, fg3a=4, fg3m=2, fta=0, oreb=1, dreb=4, tov=1,
                           plus_minus=5, team_score=100, opp_score=98, dnp_reason=None)

    def test_form_and_estimated_starters(self):
        t = stats.rotation(self.boxes(), [{"name": "Player 1", "status": "Out"}])
        self.assertEqual(t["efficiency"]["games"], 12)
        self.assertEqual(t["last10_eff"]["games"], 10)
        self.assertEqual(t["last10_eff"]["off_rating"], 65)
        self.assertEqual(t["efficiency"]["oreb"], 20)
        self.assertEqual(t["efficiency"]["ts"], 27.5)
        self.assertEqual(t["efficiency"]["three"], 40)
        self.assertEqual(len(t["projected"]), 5)
        self.assertNotIn("Player 1", t["projected"])
        p = t["rotation"][0]
        self.assertEqual(p["last5"], [5, 30, 9, 5, 3])
        self.assertEqual(p["on_off"], [8, -8, 360, 216])

    def test_net_rating_follows_the_score(self):
        from collections import Counter
        box = lambda pts, tov: Counter(pts=pts, fgm=40, fga=90, fg3m=10, fg3a=30, fta=0, oreb=0, dreb=40, ast=20, tov=tov)
        level = stats.efficiency([(box(100, 20), box(100, 10))])        # estimates of 110 and 100 possessions
        self.assertEqual((level["net"], level["off_rating"], level["def_rating"], level["pace"]), (0, 95.2, 95.2, 105))
        self.assertEqual(stats.efficiency([(box(121, 10), box(100, 20))])["net"], 20)

    def test_dnp_requires_explicit_listing(self):
        rows = list(self.boxes())
        rows[16].update(min=None, dnp_reason="injured")
        t = stats.rotation(rows[1:], [])
        self.assertEqual(t["rotation"][0]["without"], "1-0")
        self.assertNotIn("without", t["rotation"][1])

    def test_no_data(self):
        t = stats.rotation([], [])
        for key in ("rotation", "projected", "efficiency", "last10_eff"):
            self.assertFalse(t[key])

    def test_matchup_direction_and_sample(self):
        conn = Mock()
        table = Mock()
        table.fetchone.return_value = ("raw.raw_response",)
        data = {"resultSets": [{"headers": ["OFF_PLAYER_ID", "DEF_PLAYER_ID", "PARTIAL_POSS", "PLAYER_PTS"],
                                "rowSet": [[1, 2, 8, 10], [2, 1, 3, 4], [1, 3, 20, 30]]}]}
        conn.execute.side_effect = [table, [("2025-26", data)]]
        pairs = stats.matchups(conn, "2026-27", [dict(player_id=1, name="A")], [dict(player_id=2, name="B")])
        self.assertEqual(pairs, [["2025-26", "A", "B", 8, 10]])
        self.assertEqual(conn.execute.call_args.args[1][0], "2025-26")

    def test_uncertain_record_groups(self):
        conn = Mock()
        conn.execute.return_value = [(False, False, 3, 5), (False, True, 1, 4), (True, False, 0, 2), (True, True, 1, 1)]
        day = dt.date(2026, 12, 20)
        self.assertEqual(stats.uncertain_record(conn, "2026-27", day),
                         dict(rested=[3, 5], second_night=[1, 4], back_later=[1, 3]))
        # Regulars only, this season, before the day.
        self.assertEqual(conn.execute.call_args.args[1][:3], (stats.REGULAR_MIN, "2026-27", day))


class LineupHistoryTests(unittest.TestCase):
    day = dt.date(2026, 12, 21)

    def history(self, rotation, left=(), joined=(), skip=lambda pid, n: False, day=None, second_night=False):
        # Twelve games on Dec 1, 2, 5, 6, 9, 10 ... : six back-to-backs.
        dates = [dt.date(2026, 12, 1+4*(n//2)+n % 2) for n in range(12)]
        rows = [dict(game_id=str(n), game_date=d, mine=True, player_id=pid, name=f"P{pid}", min=None if skip(pid, n) else 30)
                for n, d in enumerate(dates) for pid in range(1, 6)]
        return stats.lineup_history(rows, rotation, left, joined, day or self.day, second_night)

    def player(self, pid, status=None, minutes=30):
        return dict(player_id=pid, name=f"P{pid}", status=status, min=minutes)

    def test_usual_lineup_says_nothing(self):
        got = self.history([self.player(1), self.player(2)], day=dt.date(2026, 12, 25))
        self.assertEqual(got, dict(lines=[], names=[], gap=0))

    def test_who_played_then_and_not_now(self):
        got = self.history([self.player(1, "Out"), self.player(2, "Questionable"), self.player(3), self.player(4), self.player(6, "Out", 9)],
                           left={5}, joined={4}, skip=lambda pid, n: pid in (3, 4) and n < 9, day=dt.date(2026, 12, 25))
        self.assertEqual(got["lines"], ["Games played of the 12 behind the season numbers/of the last 10: out: P1 12/10; uncertain: P2 12/10; "
                                        "available now, missed many of them: P3 3/3; joined during the season: P4 3/3; "
                                        "no longer on the team: P5 12/10 (30 MPG)"])
        self.assertEqual(got["names"], ["P1", "P2", "P3", "P4", "P5"])

    def test_second_nights(self):
        # P1 sits every second night, P2 missed whole back-to-backs (injured), P3 is out anyway, P4 always plays.
        skip = lambda pid, n: pid == 1 and n % 2 == 1 or pid == 2 and n < 2 or pid == 3 and n % 2 == 1
        rotation = [self.player(1, minutes=12), self.player(2), self.player(3, "Out"), self.player(4)]
        got = self.history(rotation, skip=skip, day=dt.date(2026, 12, 23), second_night=True)["lines"][1:]
        self.assertEqual(len(got), 2)
        self.assertIn("after playing the first (a miss can be rest or injury): P1 0 of 6; the others", got[0])
        self.assertEqual(got[1], "Did not play last night: P1")
        # Yesterday's boxes are missing: his record still counts, who played last night is unknown.
        late = self.history(rotation, skip=skip, day=dt.date(2026, 12, 24), second_night=True)["lines"][1:]
        self.assertEqual(late, got[:1])
        # The game after a day off: nothing about second nights.
        self.assertFalse(any("Second" in x for x in self.history(rotation, skip=skip, day=dt.date(2026, 12, 25))["lines"]))


class TradeTests(unittest.TestCase):
    def test_left_and_joined(self):
        day = dt.date(2026, 12, 1)
        rows = [dict(r, game_date=day+dt.timedelta(days=int(r["game_id"])))
                for r in ArenaStatsTests.boxes(None) if r["player_id"] != 9]
        # Player 50 joined for the last game; his earlier games were for another team.
        rows += [dict(rows[-1], player_id=50, name="New Guy", mine=True, game_id="11", min=25)]
        elsewhere = {50: [dict(rows[0], player_id=50, name="New Guy", mine=False, game_id=f"x{i}", min=31,
                               game_date=day-dt.timedelta(days=20-i)) for i in range(5)]}
        t = stats.rotation(rows, [], left={1}, elsewhere=elsewhere)
        names = [p["name"] for p in t["rotation"]]
        self.assertNotIn("Player 1", names)
        self.assertNotIn("Player 1", t["projected"])
        guy = next(p for p in t["rotation"] if p["name"] == "New Guy")
        self.assertEqual(guy["gp"], 6)
        self.assertEqual(guy["joined"], [(day+dt.timedelta(days=11)).isoformat(), 1])
        self.assertEqual(guy["on_off"][2], 25)   # on/off only from his games here
        # Without the trade information he has one game here and stays out.
        self.assertNotIn("New Guy", [p["name"] for p in stats.rotation(rows, [])["rotation"]])


def test_lineup_changes_since_an_earlier_meeting():
    from ballstats import ai_arena, blind_test
    box = [dict(player_id=i, name=n, min=m) for i, n, m in ((1, "Star Man", 35), (2, "Gone Guy", 28), (3, "Gone Reserve", 4))]
    rotation = [dict(player_id=1, name="Star Man"), dict(player_id=4, name="Back Again"),
                dict(player_id=5, name="New Wing", joined=["2026-12-19", 3]), dict(player_id=6, name="Just Here", joined=[None, 0]),
                dict(player_id=7, name="Early Trade", joined=["2026-10-30", 20])]
    changes = stats.lineup_changes(box, rotation, {2, 3}, "2026-12-10")
    assert changes == dict(gone=["Gone Guy"], new=["New Wing", "Just Here"], missed=["Back Again", "Early Trade"])
    game = dict(date="2026-12-10", at="GSW", score="GSW 142-117 DEN", changes=dict(DEN=changes, GSW=dict(gone=[], new=[], missed=[])))
    line = ai_arena.meeting_line(game)
    assert line == ("2026-12-10 at GSW: GSW 142-117 DEN (DEN had since-departed Gone Guy; did not yet have New Wing, Just Here; "
                    "played without Back Again, Early Trade)")
    assert ai_arena.meeting_line(dict(date="2026-12-10", at="GSW", score="GSW 142-117 DEN")) == "2026-12-10 at GSW: GSW 142-117 DEN"
    # The models see labels: also for the player who has left and is in no other part of the brief.
    side = lambda t, n: dict(team=t, name=n, injuries=[], rotation=[], projected=[], context=[])
    with unittest.mock.patch("ballstats.ai_arena.render_prompt", side_effect=lambda b: ai_arena.meeting_line(b["head_to_head"][0])):
        _, blind, names = blind_test.prompts(dict(home=side("GSW", "Golden State Warriors"), away=side("DEN", "Denver Nuggets"), head_to_head=[game]))
    assert "Gone Guy" not in blind and "TMA had since-departed A01; did not yet have A02, A03" in blind and names["A01"] == "Gone Guy"
