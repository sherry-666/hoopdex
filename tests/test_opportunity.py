import datetime as dt

from ballstats import opportunity, blind_test

DAY = dt.date(2026, 12, 20)


def roster():
    return [dict(player_id=p+1, name=f"Player {p}", game_id=str(i), game_date=DAY-dt.timedelta(days=12-i),
                 team_score=98, opp_score=102, started=i%2==0, min=30 if i%2 else 16,
                 pts=12 if i%2 else 5, fga=8, fta=3, tov=1, reb=5, ast=4, stl=1, blk=1)
            for i in range(13) for p in range(10) if p or i%3]


def test_cutoff_and_missing_teammate():
    rows = roster()
    rows[-1]['pts'] = 1000
    team = opportunity.Team(rows, DAY, {})
    player = team.profile(9)
    assert player['base']['n'] == 12 and player['base']['pts'] == 8.5
    assert player['mates'][0]['out']['n'] == 3
    assert player['pairs']['minutes'][0]['n'] == 6
    assert 0 <= player['score'] <= 100
    assert opportunity.Team(rows[:20], DAY, {}).profile(2)['score'] is None


def test_allocation_and_scenarios():
    team = opportunity.Team(roster(), DAY, {})
    injuries = [dict(name='Player 2',status='Out'),dict(name='Player 3',status='Day-To-Day')]
    assert len(team.plan(injuries)['rows']) == 9
    plan = team.plan(injuries,[4,5])
    assert sum(round(r['min']*10) for r in plan['rows']) == 2400
    assert all(0 <= r['min'] <= 42 for r in plan['rows'])
    assert {r['id'] for r in plan['rows']} == set(range(1,11))-{3,4}
    assert not team.plan([dict(name=f'Player {p}', status='Out') for p in range(5)])['rows']


def test_deep_bench_anonymous():
    team = dict(name='Boston Celtics', team='BOS', injuries=[], record='0-0', home_record='0-0',
                road_record='0-0',last10='0-0',streak='',back_to_back=False, rest=None,games7=0,
                sos=None,efficiency={},projected=[],rotation=[])
    plan = opportunity.Team(roster(), DAY, {}).plan([dict(name='Player 0', status='Out')])
    brief = dict(home=dict(team, opportunities=plan['rows'][:2]), away=dict(team,name='Houston Rockets',team='HOU'),
                 season='2026-27',date=DAY.isoformat(),playoffs=False,head_to_head=[],matchups=[])
    named, blind, mapping = blind_test.prompts(brief)
    assert 'Player 0' in named and "Player 0" not in blind and "Player 1" not in blind and '240-min' in blind
    assert 'Player 0' in mapping.values()
