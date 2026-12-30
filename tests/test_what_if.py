import datetime as dt
from unittest.mock import patch

from ballstats import ai_arena as arena, blind_test, what_if

NOW = dt.datetime(2026, 12, 30, 19, 10, tzinfo=dt.timezone.utc)


def team(code, name):
    return dict(team=code, name=name, injuries=[], rotation=[], projected=[], context=[])


class Table:
    """Six finished games, the test's own table and the job's lock; any other statement fails the test."""
    def __init__(self):
        self.rows, self.locked = {}, 0
        self.brief = dict(home=team("DAL", "Dallas Mavericks"), away=team("PHX", "Phoenix Suns"))

    def execute(self, sql, params=()):
        out = []
        if "pg_try_advisory_lock" in sql:
            self.locked += 1
            out = [(True,)]
        elif "pg_advisory_unlock" in sql:
            self.locked -= 1
        elif sql.startswith("SELECT answer"):
            out = [(self.rows[params][1],)] if params in self.rows else []
        elif "g.game_date BETWEEN" in sql:
            out = [(str(n), "2026-27", what_if.LAST, "DAL", "PHX", self.brief) for n in range(6)]
        elif sql.startswith("SELECT b.game_id"):
            out = [(gid, self.brief) for gid in params[0]]
        elif sql.startswith("SELECT case_key"):
            out = [(*k, *row) for k, row in self.rows.items() if k[0].startswith(params[0][:-1])]
        elif sql.startswith("INSERT INTO live.ai_what_if"):
            key, model, answer = params
            self.rows[key, model] = (self.rows.get((key, model), (0,))[0]+1, answer.obj)
        else:
            assert "CREATE TABLE IF NOT EXISTS live.ai_what_if" in sql, sql
        return type("Result", (), dict(fetchall=lambda _: out, fetchone=lambda _: out[0] if out else None))()


def ask(table, answer=lambda m: {}, cost=.001, month=10, now=NOW):
    asked = []

    def history(conn, season, side, day):
        return dict(lines=["out: Luka Doncic 3/1"], names=["Luka Doncic"], gap=1) if side["team"] == "DAL" else dict(lines=[], names=[], gap=0)

    def reply(model, g, prompt, key, budget):
        asked.append((g["game_id"], g["arm"], model.id))
        assert budget.cap <= 75-what_if.KEEP_USD and "Doncic" not in prompt and "Dallas" not in prompt
        assert ("3/1" in prompt) == (g["arm"] == "new")
        if budget.spent + cost > budget.cap:
            return None
        budget.settle(0, cost)
        return dict(dict(model=model.id, winner="TMB", home_win_prob=.6, reason="TMB without B01.", abstained=False, unavailable=False,
                         error=None, cost_usd=cost), **answer(model))
    with (patch.dict("os.environ", OPENROUTER_API_KEY="mock"), patch.object(what_if, "history", side_effect=history),
          patch.object(arena, "render_prompt", side_effect=lambda b: "Suns at Dallas Mavericks "+str((b["home"].get("history") or {}).get("lines"))),
          patch.object(arena, "monthly_budget", return_value=arena.Budget(month, 75)), patch.object(arena, "ask", side_effect=reply)):
        what_if.run(table, now)
    assert table.locked == 0
    return asked


def test_both_briefs_go_to_every_model_a_few_games_at_a_time():
    table = Table()
    first = ask(table)
    assert len(set(first)) == len(first) == what_if.GAMES_PER_RUN*2*len(arena.MODELS)
    assert len(ask(table)) == len(ask(table)) == len(first) and ask(table) == []
    answer = table.rows["history-1:new:0", arena.MODELS[0].id][1]
    assert answer["winner"] == "DAL" and answer["reason"] == "DAL without Luka Doncic."


def test_a_brief_that_cannot_be_used_is_left_out():
    table = Table()
    good, bad = table.brief, dict(table.brief, home=dict(table.brief["home"], rotation=[dict(min=30)]))
    run = table.execute
    table.execute = lambda sql, params=(): (type("R", (), dict(fetchall=lambda _: [("0", "2026-27", what_if.LAST, "DAL", "PHX", bad),
                                                                                  ("1", "2026-27", what_if.LAST, "DAL", "PHX", good)]))()
                                            if "g.game_date BETWEEN" in sql else run(sql, params))
    assert {g for g, _, _ in ask(table)} == {"1"}


def test_the_test_stops_at_its_own_cap_the_months_reserve_and_its_last_day():
    table = Table()
    for _ in range(6):
        ask(table, cost=.05)
    assert what_if.CAP_USD-.5 < sum(a["spent"] for (k, _), (_, a) in table.rows.items() if ":" in k) <= what_if.CAP_USD+.001
    broke = Table()
    ask(broke, month=75-what_if.KEEP_USD)
    assert not any(":" in k for k, _ in broke.rows)
    assert ask(Table(), now=what_if.UNTIL) == []


def test_a_failed_provider_is_asked_once_more_and_both_costs_count():
    table, down = Table(), arena.MODELS[3].id
    fail = lambda m: dict(winner=None, home_win_prob=None, reason=None, abstained=True, unavailable=True, error="HTTP 503") if m.id == down else {}
    for _ in range(12):
        ask(table, fail)
    assert ask(table, fail) == []
    assert table.rows["history-1:old:0", down][0] == 2 and table.rows["history-1:old:0", down][1]["spent"] == .002


def test_the_brief_without_the_lines_keeps_the_same_labels():
    brief = dict(home=dict(team("DAL", "Dallas Mavericks"), history=dict(lines=["out: Luka Doncic 3/1"], names=["Luka Doncic"])),
                 away=team("PHX", "Phoenix Suns"))
    with patch.object(arena, "render_prompt", side_effect=lambda b: str((b["home"].get("history") or {}).get("lines"))):
        new, old = blind_test.prompts(brief), blind_test.prompts(brief, hide_history=True)
    assert new[1].startswith("['out: B01 3/1']") and old[1].startswith("None") and new[2] == old[2] == {"TMA": "PHX", "TMB": "DAL", "B01": "Luka Doncic"}
