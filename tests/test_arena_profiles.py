import datetime as dt
import unittest

from ballstats import arena_profiles as profiles, blind_test


class PlayerProfiles(unittest.TestCase):
    def test_combine_dates_units_and_missing_values(self):
        self.assertIsNone(profiles.combine(1641891, dt.date(2024, 1, 1)))
        self.assertEqual(profiles.combine(1641891, dt.date(2025, 1, 1))[0], 1)
        data = profiles.combine(1641891, dt.date(2026, 12, 21))
        self.assertEqual(data[:10], [1, 217.8, 278.1, 71.1, 86.4, 349.2, 364.5, 11.46, 2.93, 3.33])
        partial = profiles.combine(1628983, dt.date(2026, 12, 21))
        self.assertIsNone(partial[3])
        self.assertIsNone(partial[5])
        self.assertIsNone(profiles.combine(-1, dt.date.today()))

    def test_traded_player_totals_and_peak(self):
        def line(team, gp, pts, year=2024, kind='regular'):
            return dict(team=team, gp=gp, pts=pts, season=year, season_type=kind,
                        fga=gp*10, fta=0, ast=gp*4, reb=gp*5)
        rows = [line('A', 20, 400), line('B', 20, 400), line('TOT', 40, 800),
                line('B', 10, 300, 2025), line('B', 5, 140, 2025, 'playoffs')]
        self.assertEqual(profiles.career(rows), [2, 22, 5, 4, 110, 20, 5])
        self.assertIsNone(profiles.career([]))

    def test_miles_per_game_and_dnp(self):
        m = profiles.movement(dict(GP=10, AVG_SPEED=4.31, AVG_SPEED_DEF=3.98, DIST_MILES=20))
        self.assertEqual(m, [10, 4.31, None, 3.98, 2])
        self.assertIsNone(profiles.movement(dict(GP=0)))
        day = dt.date(2026,12,20)
        rows = [(dt.date(2026,12,d),mins,reason) for d,mins,reason in
                [(1,20,None),(11,0,"Coach's Decision"),(15,10,None),(16,15,None)]]
        self.assertEqual(profiles.availability(rows,day), [1,5,25])
        self.assertEqual(profiles.availability(rows[:2],day), [1,None,None])

    def test_profile_values_match_between_arms(self):
        def side(code, name):
            p = dict.fromkeys('gp min pts reb ast stl blk fg_pct fg3_pct fg3a ts'.split(), 3)
            p.update(name=name,player_id=999999,status=None,last5=[3],profile={'body':[25,190,80,0]})
            return dict(name=code,team=code,rotation=[p],injuries=[],record='2-1',home_record='1-0',
                        road_record='1-1',last10='2-1',streak='',back_to_back=False,rest=1,games7=3,
                        sos=50,efficiency={},projected=[name])
        b = dict(home=side('BOS','Home Player'),away=side('DET','Away Player'),date='2026-12-21',
                 season='2026-27',playoffs=False,head_to_head=[],matchups=[])
        named, blind, _ = blind_test.prompts(b)
        for prompt in (named,blind):
            self.assertEqual(prompt.count('B:25/190/80/0 C:- M:- P:- A:- O:- T:-'), 2)
            self.assertNotIn('999999', prompt)
        self.assertNotIn('Home Player',blind)
        self.assertIn('Home Player',named)
