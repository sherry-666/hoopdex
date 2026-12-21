import datetime as dt

from ballstats import athleticism as dai


def sample(x=1, mins=600):
    return dict({k:x for keys in dai.INPUTS.values() for k in keys},height=198,usage=.2,touches=50,
                off_role=1,def_role=2,minutes=mins,gp=22)


def test_midrank_small_samples_and_gaps():
    rows = {i:sample() for i in range(30)}
    assert dai.score(rows)[2]['score']==50
    rows[0] = sample(2)
    rows[1] = sample(3,250)
    rows[2] = sample(3,249)
    rows[3]['off_speed'] = None
    result = dai.score(rows)
    assert result[0]['parts']['speed'] > result[1]['parts']['speed'] > 50
    assert 2 not in result
    assert 'speed' not in result[3]['parts'] and result[3]['score'] is None
    assert not dai.score({i:sample() for i in range(20)})


def test_normalize_pace_and_opportunities():
    r = dai.inputs(dict(drives_36=12,contests_36=10,contest3_share=.3),
                   dict(MIN=360,GP=15,DIST_MILES=30,AVG_SPEED_DEF=4),
                   dict(REB_CONTEST=30,REB_CHANCES=150),120,None)
    assert r['drives']==10 and r['contested']==.2 and r['closeouts']==2.5
    assert r['distance36']==2.5 and r['dunks'] is None


def test_peak_only_uses_qualified_seasons_through_selected_year():
    data = [(str(2019+i),dict(levels=dict.fromkeys(dai.WEIGHTS,v),minutes=mins,score=50,games=30,parts={}))
            for i,(v,mins) in enumerate([(1,600),(3,400),(2,600),(3,600),(1,600),(6,600)])]
    path = dai.history(data)
    assert path[2]['retention'] is None
    assert path[4]['retention']==50
    assert path[4]['retained']['motor']==50
    assert path[4]==dai.history(data[:-1])[-1]


def test_dnp_alone_is_not_a_return():
    day=dt.date(2026,12,1)
    assert dai.recovery([(day,None,False)]) is None
    rows = [(day+dt.timedelta(days=i),i,False) for i in range(6,0,-1)]
    result = dai.recovery(rows+[(day,0,True),(day-dt.timedelta(days=2),24,False)])
    assert result['before']==24 and result['after']=={'5':3} and result['returned']==6
