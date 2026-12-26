import datetime as dt
from unittest.mock import patch

from ballstats import ai_arena as arena, what_if

NOW = dt.datetime(2026, 12, 26, 17, 10, tzinfo=dt.timezone.utc)


def game(n, hours):
    return dict(game_id=str(n), season="2026-27", season_type=2, home="DAL", away="PHX", tipoff=NOW+dt.timedelta(hours=hours),
                game_date=what_if.DAY, completed=False)


class Table:
    """The question's own table and the job's lock; any other statement fails the test."""
    def __init__(self):
        self.rows, self.locked = {}, 0

    def execute(self, sql, params=()):
        out = []
        if "pg_try_advisory_lock" in sql:
            self.locked += 1
            out = [(True,)]
        elif "pg_advisory_unlock" in sql:
            self.locked -= 1
        elif sql.startswith("SELECT case_key"):
            out = [(*k, *row) for k, row in self.rows.items() if k[0] in params[0]]
        elif sql.startswith("INSERT INTO live.ai_what_if"):
            key, model, answer = params
            self.rows[key, model] = (self.rows.get((key, model), (0,))[0]+1, answer.obj)
        else:
            assert "CREATE TABLE IF NOT EXISTS live.ai_what_if" in sql, sql
        return type("Result", (), dict(fetchall=lambda _: out, fetchone=lambda _: out[0]))()


def ask(table, games, answer=lambda m: {}, now=NOW):
    asked = []

    def team(code, name):
        return dict(team=code, name=name, injuries=[], injury_source=dict(official=True, at=None), rotation=[], projected=[], context=[])

    def build(conn, g, phase, **shared):
        assert phase == "early" and shared == {"context": {}, "tracked": None, "tactics": {}}
        return dict(home=team("DAL", "Dallas Mavericks"), away=team("PHX", "Phoenix Suns"), tactics="Isolation 0.90")

    def reply(model, g, prompt, key, budget):
        asked.append((g["game_id"], model.id))
        assert budget.cap <= 10+what_if.CAP_USD and "Dallas" not in prompt
        return dict(dict(model=model.id, winner="TMB", home_win_prob=.6, reason="TMB is home.", abstained=False, unavailable=False,
                         error=None, cost_usd=.01), **answer(model))
    with (patch.dict("os.environ", OPENROUTER_API_KEY="mock"), patch.object(arena, "_games", return_value=games),
          patch.object(arena, "slate", return_value=dict(context={}, tracked=None, tactics={})), patch.object(arena, "build_brief", side_effect=build),
          patch.object(arena, "render_prompt", side_effect=lambda b: "Phoenix Suns at Dallas Mavericks"),
          patch.object(arena, "injury_line", return_value="none"),
          patch.object(arena, "monthly_budget", return_value=arena.Budget(10, 75)), patch.object(arena, "ask", side_effect=reply)):
        what_if.run(table, now)
    assert table.locked == 0
    return asked


def test_every_model_is_asked_once_a_few_games_at_a_time():
    table, games = Table(), [game(n, 3+n) for n in range(6)]
    first = ask(table, games)
    assert len(set(first)) == len(first) == what_if.GAMES_PER_RUN*len(arena.MODELS)
    assert len(ask(table, games)) == (6-what_if.GAMES_PER_RUN)*len(arena.MODELS)
    assert ask(table, games) == []
    answer = next(iter(table.rows.values()))[1]
    assert answer["winner"] == "DAL" and answer["reason"] == "DAL is home."


def test_the_last_hour_and_other_days_are_left_alone():
    assert ask(Table(), [game(1, 1)]) == []
    assert ask(Table(), [dict(game(1, 5), completed=True)]) == []
    assert ask(Table(), [game(1, 30)], now=NOW+dt.timedelta(days=1)) == []


def test_a_failed_provider_is_asked_once_more():
    table, down = Table(), arena.MODELS[3].id
    fail = lambda m: dict(winner=None, home_win_prob=None, reason=None, abstained=True, unavailable=True, error="HTTP 503") if m.id == down else {}
    assert len(ask(table, [game(1, 5)], fail)) == len(arena.MODELS)
    assert ask(table, [game(1, 5)], fail) == [("1", down)] and ask(table, [game(1, 5)], fail) == []
