"""The final round asks again only when there is news since the early one (ai_arena.news, keep_early)."""
import copy
import datetime as dt

import psycopg
import pytest

from ballstats import ai_arena as arena, blind_test, db

UTC = dt.timezone.utc
DAY = dt.date(2026, 12, 29)


def side(team, injuries=()):
    players = [dict(name=f"{team} Star", min=34.0), dict(name=f"{team} Bench", min=6.0)]
    return dict(team=team, rotation=players, record="20-10", last_result="2026-12-27", last_box="2026-12-27", missing_boxes=0,
                injuries=[dict(name=n, status=s, return_date=back, reason=None) for n, s, back in injuries])


def brief(home=(), away=()):
    return dict(home=side("LAL", home), away=side("HOU", away))


def test_what_counts_as_news():
    news = lambda a, b: arena.news(a, b, DAY)
    assert news(brief(), brief()) == []
    # Another word for the same chance to play, or another reason or date, is no news.
    assert news(brief(home=[("LAL Star", "Day-To-Day", "2026-12-29")]), brief(home=[("LAL Star", "Questionable", None)])) == []
    assert news(brief(away=[("HOU Star", "Out", "2027-01-10")]), brief(away=[("HOU Star", "Out", None)])) == []
    assert news(brief(), brief(home=[("LAL Star", "Probable", None)])) == []
    # A main player's chance changed: out, back, or settled either way.
    assert news(brief(), brief(home=[("LAL Star", "Out", None)])) == ["LAL Star in -> out"]
    assert news(brief(away=[("HOU Star", "Questionable", None)]), brief()) == ["HOU Star uncertain -> in"]
    assert news(brief(away=[("HOU Star", "Questionable", None)]), brief(away=[("HOU Star", "Out", None)])) == ["HOU Star uncertain -> out"]
    # Someone who hardly plays, or is not among the players of the brief.
    assert news(brief(), brief(home=[("LAL Bench", "Out", None), ("Two Way", "Out", None)])) == []
    # A game that ended in between.
    later = brief()
    later["away"].update(record="21-10", last_result="2026-12-28")
    assert news(brief(), later) == ["HOU has a new result"]
    # A main player who was not on the team before, or no longer is.
    traded = brief()
    traded["home"]["rotation"][0]["name"] = "New Star"
    assert sorted(news(brief(), traded)) == ["LAL Star in -> not there", "New Star not there -> in"]


@pytest.fixture
def conn(dsn):
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute("DROP SCHEMA IF EXISTS live CASCADE")
        for f in ("007_live.sql", "014_ai_arena.sql"):
            db.init_schema(c, f)
        yield c


@pytest.fixture
def rounds(conn, monkeypatch):
    """Runs one round of a game with the given brief; returns the models that were asked."""
    asked = []
    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    monkeypatch.setattr(arena, "monthly_budget", lambda *a: arena.Budget(0.0, 100.0))
    monkeypatch.setattr(arena, "slate", lambda *a: {})
    monkeypatch.setattr(arena.live, "player_index", lambda c: {})
    monkeypatch.setattr(arena.live, "update_injuries_any", lambda *a: None)
    monkeypatch.setattr(blind_test, "prompts", lambda b: ("named", "blind", {"TMA": "HOU", "TMB": "LAL"}))
    failing = set()

    def answers(jobs, key, budget):
        for m, g, prompt in jobs:
            asked.append(m.id)
            bad = m.id in failing
            yield g, dict(model=m.id, winner=None if bad else "TMB", home_win_prob=None if bad else .6, reason=None if bad else "TMB is better.",
                          abstained=bad, error="attempt 1: no JSON" if bad else None, attempts=1, prompt_tokens=100, completion_tokens=10,
                          cost_usd=.01, served_model=m.id, unavailable=False)
    monkeypatch.setattr(arena, "iter_answers", answers)

    def go(minutes, b, fail=()):
        tip = dt.datetime.now(UTC) + dt.timedelta(minutes=minutes)
        conn.execute("DELETE FROM live.game")
        for home in (True, False):
            conn.execute("INSERT INTO live.game (season,season_type,game_id,team,opp,home,tipoff,game_date,completed)"
                         " VALUES ('2026-27',2,'g1',%s,%s,%s,%s,%s,false)",
                         (*(("LAL", "HOU") if home else ("HOU", "LAL")), home, tip, tip.astimezone(arena.live.EASTERN).date()))
        monkeypatch.setattr(arena, "build_brief", lambda *a, **k: copy.deepcopy(b))
        asked.clear(), failing.clear(), failing.update(fail)
        out = arena.run(conn)
        return list(asked), out
    return go


def finals(conn):
    return conn.execute("SELECT model, winner, home_win_prob, reason, attempts, cost_usd, prompt_version, home, away"
                        " FROM live.ai_repick ORDER BY model").fetchall()


def test_without_news_the_early_picks_stand_at_no_cost(conn, rounds):
    everyone = {m.id for m in arena.MODELS}
    asked, _ = rounds(1000, brief())
    assert set(asked) == everyone
    asked, out = rounds(50, brief())
    assert asked == [] and out["spent_usd"] == 0
    rows = finals(conn)
    assert {r[0] for r in rows} == everyone
    assert {(r[1], round(r[2], 2), r[3], r[4], float(r[5]), r[6], r[7], r[8]) for r in rows} == {
        ("LAL", .6, "LAL is better.", 0, 0.0, arena.PROMPT_VERSION + "-final", "LAL", "HOU")}
    # Graded once, as the final round, and the run says what it kept.
    assert conn.execute("SELECT count(*), count(DISTINCT model) FROM live.ai_display_picks").fetchone() == (len(everyone), len(everyone))
    assert conn.execute("SELECT detail->'kept'->>'g1' FROM live.ai_run_log ORDER BY id DESC LIMIT 1").fetchone()[0] == str(len(everyone))
    assert rounds(40, brief())[1] == {"skipped": "no rounds due"}


def test_with_news_everyone_is_asked_again(conn, rounds):
    rounds(1000, brief())
    asked, _ = rounds(50, brief(home=[("LAL Star", "Out", None)]))
    assert len(asked) == len(arena.MODELS) and all(r[4] == 1 for r in finals(conn))


def test_a_model_without_an_early_pick_is_asked(conn, rounds):
    absent = arena.MODELS[3].id
    rounds(1000, brief(), fail=[absent])
    asked, _ = rounds(50, brief())
    assert asked == [absent]
    assert [r[0] for r in finals(conn) if r[4] == 1] == [absent] and len(finals(conn)) == len(arena.MODELS)


def test_an_early_round_of_an_older_brief_or_none_is_no_final(conn, rounds, monkeypatch):
    assert len(rounds(50, brief())[0]) == len(arena.MODELS)
    conn.execute("TRUNCATE live.ai_repick, live.ai_rebrief, live.ai_prediction, live.ai_brief")
    now = arena.PROMPT_VERSION
    monkeypatch.setattr(arena, "PROMPT_VERSION", "v0")
    rounds(1000, brief())
    monkeypatch.setattr(arena, "PROMPT_VERSION", now)
    assert len(rounds(50, brief())[0]) == len(arena.MODELS)


def test_if_keeping_fails_the_models_are_asked(conn, rounds, monkeypatch):
    rounds(1000, brief())
    monkeypatch.setattr(arena, "news", lambda *a: 1 / 0)
    assert len(rounds(50, brief())[0]) == len(arena.MODELS)
