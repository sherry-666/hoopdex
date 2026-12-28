import datetime as dt
import unittest

from ballstats import arena_profiles as profiles, blind_test


class PlayerProfiles(unittest.TestCase):
    def test_combine_dates_units_and_missing_values(self):
        self.assertIsNone(profiles.combine(1641891, dt.date(2024, 1, 1)))
        self.assertEqual(profiles.combine(1641891, dt.date(2026, 12, 21)), [218, 278, 86])
        self.assertEqual(len(profiles.combine(1628983, dt.date(2026, 12, 21))), 3)
        self.assertIsNone(profiles.combine(-1, dt.date.today()))

    def test_only_what_is_known_is_written(self):
        p = dict(body=[25, 190.0, 80.0, 216.0, None, 86.0], speed=[4.31, 3.94], avail=[None, None, None, 4],
                 out=[210, 'ankle', 'sprain'], dai=[55])
        self.assertEqual(profiles.render(p), 'B:25/190/80/216/-/86 S:4.31/3.94 A:-/-/-/4 O:210/ankle/sprain D:55')
        self.assertEqual(profiles.render(dict(body=[25, 190, 80, None, None, None], speed=None, avail=[None]*4, out=None)),
                         'B:25/190/80/-/-/-')
        self.assertEqual(profiles.render(dict(body=[None]*6, speed=[None, None], avail=[None]*4, out=None)), '')
        for letter in profiles.KEYS:
            self.assertIn(letter + ' ', profiles.LEGEND)

    def test_dnp(self):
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
            self.assertEqual(prompt.count('B:25/190/80/0'), 2)
            self.assertNotIn('999999', prompt)
        self.assertNotIn('Home Player',blind)
        self.assertIn('Home Player',named)
