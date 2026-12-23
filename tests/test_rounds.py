import datetime as dt
from unittest.mock import Mock, patch

from ballstats import ai_arena as arena, api, blind_test

NOW = dt.datetime(2026,12,23,22,tzinfo=dt.timezone.utc)


def test_windows_are_relative_to_each_tipoff():
    for minutes, expected in [(1441,None), (1440,'early'), (121,'early'), (120,None),
                              (61,None), (60,'final'), (6,'final'), (5,None), (0,None), (-1,None)]:
        assert arena.phase_for(NOW+dt.timedelta(minutes=minutes), NOW) == expected


def test_records_exclude_abstentions_and_missing_from_flips():
    rows = []
    for game, phase, winner in [('a','early','CLE'),('a','final','BOS'),
                                ('b','early',None),('b','final','CLE'),('c','early','BOS')]:
        rows.append(dict(game_id=game,model=arena.MODELS[0].id,prompt_version='v8-'+phase,
                         home='BOS', winner=winner, abstained=not winner, won=True,
                         home_win_prob=.6 if winner else None))
    r = api.round_lines(rows)[0]
    assert r['paired']==r['changes']==r['corrected']==1
    assert r['early']['games']==3 and r['early']['abstained']==1 and r['final']['games']==2


def test_blind_call_and_restore():
    aliases={'TMB':'BOS','TMA':'CLE','A01':'Test Player'}
    game=dict(aliases=aliases,home='BOS',away='CLE',tipoff=dt.datetime.now(dt.timezone.utc)+dt.timedelta(hours=1))
    reply=('{"winner":"TMA","home_win_prob":0.33,"reason":"A01帮助TMA。"}',{},'model')
    with patch.object(arena,'_call',return_value=reply):
        a=arena.ask(arena.MODELS[0],game,'blind','mock',arena.Budget(0,1))
    assert aliases[a['winner']]=='CLE'
    assert blind_test.restore(a['reason'],aliases)=='Test Player帮助CLE。'


def test_provider_limit_still_applies():
    conn=Mock()
    conn.execute.return_value.fetchone.return_value=(20,)
    with patch.object(arena.requests,'get') as get:
        get.return_value.json.return_value={'data':{'usage_monthly':25,'limit_remaining':1}}
        budget=arena.monthly_budget(conn,NOW,'mock')
    assert budget.spent==25 and not budget.reserve(1.1)
