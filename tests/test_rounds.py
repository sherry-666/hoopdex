import datetime as dt
from unittest.mock import Mock, patch

from ballstats import ai_arena as arena, api, blind_test

NOW = dt.datetime(2026,12,23,22,tzinfo=dt.timezone.utc)


def test_windows_are_relative_to_each_tipoff():
    for minutes, expected in [(1441,None), (1440,'early'), (121,'early'), (120,None),
                              (61,None), (60,'final'), (6,'final'), (5,None), (0,None), (-1,None)]:
        assert arena.phase_for(NOW+dt.timedelta(minutes=minutes), NOW) == expected


def test_grade_latest_for_each_model_and_game():
    early = dict(game_id="a", model="one", predicted_at=NOW, winner="CLE", abstained=False)
    final = dict(early, predicted_at=NOW+dt.timedelta(hours=23), winner="BOS")
    second = dict(early, model="two")
    outage = dict(final, model="two", abstained=True, error="HTTP 429")
    other = dict(early, game_id="b")
    assert list(api._latest_scored_picks([final, early, second, outage, other])) == [final, second, other]
    passed = dict(final, abstained=True, error="no JSON")
    assert list(api._latest_scored_picks([early, passed])) == [passed]


def test_blind_call_and_restore():
    aliases={'TMB':'BOS','TMA':'CLE','A01':'Test Player'}
    game=dict(aliases=aliases,home='BOS',away='CLE',tipoff=dt.datetime.now(dt.timezone.utc)+dt.timedelta(hours=1))
    reply=('{"winner":"TMA","home_win_prob":0.33,"reason":"A01 carries TMA."}',{},'model')
    with patch.object(arena,'_call',return_value=reply):
        a=arena.ask(arena.MODELS[0],game,'blind','mock',arena.Budget(0,1))
    assert aliases[a['winner']]=='CLE'
    assert blind_test.restore(a['reason'],aliases)=='Test Player carries CLE.'


def test_provider_limit_still_applies():
    conn=Mock()
    conn.execute.return_value.fetchone.return_value=(20,)
    with patch.object(arena.requests,'get') as get:
        get.return_value.json.return_value={'data':{'usage_monthly':25,'limit_remaining':1}}
        budget=arena.monthly_budget(conn,NOW,'mock')
    assert budget.spent==25 and not budget.reserve(1.1)


def test_chinese_early_round_is_redone_once():
    conn = Mock()
    conn.execute.return_value.fetchone.return_value = ("brief...\nWrite reason in Simplified Chinese in 2 short sentences.",)
    conn.execute.return_value.rowcount = 20
    assert arena.redo_chinese_early(conn, "401910172")
    sql = [c.args[0] for c in conn.execute.call_args_list]
    assert any(q.startswith("DELETE FROM live.ai_prediction") for q in sql)
    assert any(q.startswith("DELETE FROM live.ai_brief") for q in sql)
    assert not any("repick" in q or "rebrief" in q for q in sql)
    conn = Mock()
    conn.execute.return_value.fetchone.return_value = ("brief...\nWrite reason in English in 2 short sentences.",)
    assert not arena.redo_chinese_early(conn, "401910172")
    assert not any(c.args[0].startswith("DELETE") for c in conn.execute.call_args_list)
    conn.execute.return_value.fetchone.return_value = None
    assert not arena.redo_chinese_early(conn, "401910172")


def test_rounds_of_every_version_stay_visible():
    pick = lambda version, model, prob: dict(model=model, winner="BOS", home_win_prob=prob, reason="x", abstained=False,
                                             error=None, predicted_at=NOW, prompt_version=version)
    one, two = arena.MODELS[0].id, arena.MODELS[1].id
    # The day a new brief goes out, a game can have its early round from the old version.
    with patch.object(api, "q", return_value=[pick("v8-early", one, .6), pick("v8-early", two, .7), pick("v9-final", one, .8)]):
        game = api.ai_arena_game("1")
    assert game["current"] == "final" and game["consensus"] == .8
    assert len(game["rounds"]["early"]["picks"]) == 2 and game["rounds"]["early"]["consensus"] == .65
