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


def test_trade_moves():
    d = lambda day: dt.date(2026, 12, day)
    spans = {1: {'DEN': (d(1), d(15))},                       # traded away, no game for his new team yet
             2: {'DEN': (d(1), d(15)), 'LAC': (d(19), d(21))},   # traded away, has played for the new team
             3: {'LAC': (d(1), d(15)), 'DEN': (d(19), d(21))},   # traded in
             4: {'LAC': (d(1), d(15))},                       # traded in, no game here yet
             5: {'DEN': (d(1), d(21))}}
    now = {1: 'LAC', 2: 'LAC', 3: 'DEN', 4: 'DEN', 5: 'DEN'}
    assert opportunity.changes(spans, 'DEN', now) == ({1, 2}, {3: d(19), 4: None})
    # From box scores alone (an earlier day): only what the games show.
    assert opportunity.changes(spans, 'DEN') == ({2}, {3: d(19)})
    # A listing that has not caught up yet does not undo his games here.
    assert opportunity.changes(spans, 'DEN', {3: 'LAC'}) == ({2}, {3: d(19)})
    assert opportunity.changes(spans, 'LAC', now) == ({3, 4}, {1: None, 2: d(19)})


def test_plan_after_trade():
    rows = [r for r in roster() if not (r['player_id'] == 2 and int(r['game_id']) > 8)]   # Player 1 traded away
    rows += [dict(r, player_id=99, name='New Guy', min=30) for r in roster()
             if r['player_id'] == 2 and int(r['game_id']) >= 10]                           # traded in for the last 3
    before = {r['id']: r for r in opportunity.Team(rows, DAY, {}).plan([])['rows']}
    after = {r['id']: r for r in opportunity.Team(rows, DAY, {}, {2}, {99: DAY-dt.timedelta(days=2)}).plan([])['rows']}
    assert 2 in before and 2 not in after
    assert before[99]['baseline'] < 10 and after[99]['baseline'] > 25
    assert sum(round(r['min']*10) for r in after.values()) == 2400


def test_joined_in_brief():
    team = dict(name='Denver Nuggets', team='DEN', injuries=[], record='0-0', home_record='0-0',
                road_record='0-0', last10='0-0', streak='', back_to_back=False, rest=None, games7=0,
                sos=None, efficiency={}, projected=[],
                rotation=[dict(player_id=1, name='New Guy', status=None, gp=24, min=29, pts=12, reb=4, ast=1, stl=1,
                               blk=0, fg_pct=50, fg3_pct=38, fg3a=3, ts=58, last5=[5, 28, 13, 5, 1],
                               joined=['2026-12-19', 2])])
    brief = dict(home=team, away=dict(team, name='Los Angeles Lakers', team='LAL', rotation=[]),
                 season='2026-27', date=DAY.isoformat(), playoffs=False, head_to_head=[], matchups=[])
    named, blind, _ = blind_test.prompts(brief)
    assert 'New Guy (joined this team 2026-12-19, 2 games here;' in named and 'New Guy' not in blind


def test_moves_reads_rows_as_tuples():
    from unittest.mock import MagicMock
    d = lambda day: dt.date(2026, 12, day)
    spans = [(1, 'DEN', d(1), d(15)), (3, 'LAC', d(1), d(15)), (3, 'DEN', d(19), d(21))]
    cur = MagicMock()
    cur.execute.side_effect = [iter(spans), MagicMock(fetchall=lambda: [(1, 'LAC'), (3, 'DEN')])]
    conn = MagicMock()
    conn.cursor.return_value = cur
    assert opportunity.moves(conn, 'DEN', '2026-27', d(23), current=True) == ({1}, {3: d(19)})
