import datetime as dt
from unittest.mock import patch

import pytest

from ballstats import ai_arena as arena, what_if

CASE = what_if.Case("star-out", "1", dt.date(2026, 12, 25), {"Luka Dončić": "Out", "LeBron James": "Available"})
TIP = dt.datetime(2026, 12, 25, 22, tzinfo=dt.timezone.utc)
GAME = dict(game_id="1", season="2026-27", season_type=2, home="LAL", away="PHI", tipoff=TIP, game_date=CASE.day, completed=False)
NOW = TIP-dt.timedelta(hours=4)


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
        elif sql.startswith("SELECT model, tries, answer FROM live.ai_what_if"):
            out = [(m, *row) for m, row in self.rows.items()]
        elif sql.startswith("INSERT INTO live.ai_what_if"):
            _, model, answer = params
            self.rows[model] = (self.rows.get(model, (0,))[0]+1, answer.obj)
        else:
            assert "CREATE TABLE IF NOT EXISTS live.ai_what_if" in sql, sql
        return type("Result", (), dict(fetchall=lambda _: out, fetchone=lambda _: out[0]))()


def team(code, name, injuries):
    return dict(team=code, name=name, injuries=injuries, injury_source=dict(official=True, at=None), rotation=[], projected=[], context=[])


def brief(luka="Out", lebron="Available"):
    return dict(home=team("LAL", "Los Angeles Lakers", [dict(name="Luka Doncic", status=luka)]),
                away=team("PHI", "Philadelphia 76ers", [dict(name="LeBron James", status=lebron)]))


def ask(table, answer, now=NOW, given=None):
    asked = []
    def reply(model, game, prompt, key, budget):
        asked.append(model.id)
        assert budget.cap <= 10+what_if.CAP_USD and "Los Angeles" not in prompt and "Luka" not in prompt
        return dict(dict(model=model.id, winner="TMB", home_win_prob=.6, reason="TMB has B01 out.", abstained=False, unavailable=False,
                         error=None, cost_usd=.01), **answer(model))
    with (patch.object(what_if, "CASES", (CASE,)), patch.dict("os.environ", OPENROUTER_API_KEY="mock"),
          patch.object(arena, "_games", return_value=[GAME]), patch.object(arena, "slate_context", return_value={}),
          patch.object(arena, "build_brief", return_value=given or brief()) as build,
          patch.object(arena, "render_prompt", side_effect=lambda b: "Philadelphia 76ers at Los Angeles Lakers without Luka Doncic"),
          patch.object(arena, "monthly_budget", return_value=arena.Budget(10, 75)), patch.object(arena, "ask", side_effect=reply)):
        what_if.run(table, now)
    if asked:
        assert build.call_args.kwargs["statuses"] == CASE.statuses
    assert table.locked == 0
    return asked


def test_every_model_is_asked_once(capsys):
    table = Table()
    assert sorted(ask(table, lambda m: {})) == sorted(m.id for m in arena.MODELS)
    tries, answer = table.rows[arena.MODELS[0].id]
    assert tries == 1 and answer["winner"] == "LAL" and answer["reason"] == "LAL has Luka Doncic out."
    assert '"LAL": 20, "PHI": 0, "no answer": 0, "average home_win_prob": 0.6, "cost_usd": 0.2' in capsys.readouterr().out
    assert ask(table, lambda m: {}) == []


def test_a_failed_provider_is_asked_again_but_not_forever():
    table, down = Table(), arena.MODELS[3].id
    fail = lambda m: dict(winner=None, home_win_prob=None, reason=None, abstained=True, unavailable=True, error="HTTP 503") if m.id == down else {}
    assert len(ask(table, fail)) == len(arena.MODELS)
    assert ask(table, fail) == [down] and ask(table, fail) == [down] and ask(table, fail) == []


def test_the_last_hour_belongs_to_the_official_round():
    assert ask(Table(), lambda m: {}, now=TIP-dt.timedelta(minutes=60)) == []
    assert len(ask(Table(), lambda m: {}, now=TIP-dt.timedelta(minutes=61))) == len(arena.MODELS)


def test_a_brief_that_says_something_else_is_not_sent(caplog):
    assert ask(Table(), lambda m: {}, given=brief(luka="Probable")) == []
    assert "luka" in caplog.text.lower() and "Probable" in caplog.text


def test_not_listed_means_he_plays():
    b = brief()
    b["away"]["injuries"] = []
    what_if.check(b, CASE)
    b["home"]["injuries"] = []
    with pytest.raises(ValueError):
        what_if.check(b, CASE)


def test_assumed_statuses_replace_the_listed_ones_only_when_given():
    listed = lambda conn, team, day: ([dict(name="Luka Doncic", status="Questionable", reason="Quad", return_date=None),
                                       dict(name="Mark Williams", status="Out", reason="Back", return_date=None)] if team == "LAL" else [],
                                      dict(official=True, at=None))
    def build(**kwargs):
        seen = {}
        def stats(conn, season, team, day, injuries, cutoff=None):
            seen[team] = {i["name"]: i["status"] for i in injuries}
            return dict(rotation=[], projected=[], context=[])
        with (patch.object(arena, "_injuries_now", side_effect=listed), patch.object(arena, "_team_facts", return_value={"team": "x"}),
              patch.object(arena.arena_stats, "team_stats", side_effect=stats), patch.object(arena.arena_profiles, "load", return_value={}),
              patch.object(arena.arena_stats, "matchups", return_value=[]), patch.object(arena.arena_context, "role_pairs", return_value=[]),
              patch.object(arena, "_head_to_head", return_value=[])):
            arena.build_brief(__import__("unittest.mock").mock.MagicMock(), GAME, context={}, **kwargs)
        return seen["LAL"]
    assert build() == {"Luka Doncic": "Questionable", "Mark Williams": "Out"}
    assert build(statuses={"Luka Dončić": "Out"}) == {"Luka Doncic": "Out", "Mark Williams": "Out"}
