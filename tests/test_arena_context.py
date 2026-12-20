import datetime as dt
import unittest
from unittest.mock import Mock

from ballstats import arena_context as ctx

DAY = dt.date(2026, 12, 20)


class ContextTests(unittest.TestCase):
    def test_zones_reverse_and_exclude_today(self):
        body = {"resultSets": [{"name": "Shot_Chart_Detail",
                 "headers": ["GAME_DATE","TEAM_ID","HTM","VTM","SHOT_ZONE_BASIC","SHOT_MADE_FLAG"],
                 "rowSet": [[day, 1610612738, "CLE", "BOS", "Left Corner 3", 1]
                            for day in ["20261219", "20261220", "20261221"]]}]}
        c = ctx.zones(body, DAY)
        self.assertEqual(c["BOS", "attack"]["Corner3"], 1)
        self.assertEqual(c["CLE", "allowed"]["Corner3","made"], 1)
        self.assertNotIn(("BOS", "allowed"), c)

    def test_clutch_uses_prior_score(self):
        actions = [dict(period=p, scoreHome=h, scoreAway=a, clock=t)
                   for p,h,a,t in [(3,70,80,"PT00M00S"), (4,80,85,"PT06M00S"), (4,80,88,"PT05M00S"),
                                   (4,84,88,"PT04M59S"), (4,90,88,"PT00M00S")]]
        self.assertEqual(ctx.flow(actions, True), (2,12,True,3,False,True))
        self.assertEqual(ctx.flow(actions, False), (-2,-12,True,-3,True,False))

    def test_dnp_and_load(self):
        rows = [dict(mine=True, player_id=pid, game_id=i, team_score=100+i, opp_score=100,
                     game_date=DAY-dt.timedelta(days=i), fg3a=2, fg3m=1,
                     min=(30 if i<3 else 20) if pid==2 else (0 if i<3 else 32),
                     dnp_reason="injury" if i<3 and pid==1 else None)
                for i in range(1,9) for pid in [1,2]]
        rotation = [dict(player_id=1,name="A",status="Out"), dict(player_id=2,name="B",status=None)]
        context = ctx.box_context(rows, rotation, DAY)
        self.assertIn("B +10.0 MPG", context[1])
        self.assertEqual(rotation[0]["load7"], [5,160])
        self.assertIn("SD margin", context[0])

    def test_optional_sources(self):
        c = Mock()
        table = Mock()
        table.fetchone.return_value = (None,)
        c.execute.return_value = table
        self.assertFalse(ctx.cached_context(c,"2026-27", DAY, {"BOS"}))
