"""One-off: ask the arena's models again about one day's coming games with the brief as it is now, to see what an updated
prompt changes. Asked by the ai cron job after its rounds. The answers are not picks: they stay in their own table and in
the job's log, and never reach the site or the models' records."""
import datetime as dt
import json
import logging
import os

from psycopg.types.json import Jsonb

from ballstats import ai_arena as arena, blind_test

log = logging.getLogger("ballstats.what_if")

DAY = dt.date(2026, 12, 26)     # US Eastern game day; on any other day nothing is asked
GAMES_PER_RUN = 4               # keeps the job short, so the next official round is not held up
CAP_USD = 1.0                   # most a run may spend; one game costs about $0.15
MAX_TRIES = 2


def run(conn, now: dt.datetime | None = None) -> None:
    """A problem here is logged and goes no further: the official rounds share the job."""
    now = now or dt.datetime.now(dt.timezone.utc)
    if now.astimezone(arena.live.EASTERN).date() != DAY:
        return
    try:
        _ask(conn, now)
    except Exception:
        log.exception("rerun failed")


def _ask(conn, now: dt.datetime) -> None:
    key = os.environ.get("OPENROUTER_API_KEY")
    # In the last hour the official final round answers, with the same prompt.
    games = [g for g in arena._games(conn, DAY) if not g["completed"] and g["tipoff"]-now > dt.timedelta(minutes=65)]
    if not key or not games or not conn.execute("SELECT pg_try_advisory_lock(74210516)").fetchone()[0]:
        return
    try:
        conn.execute("""CREATE TABLE IF NOT EXISTS live.ai_what_if (
            case_key text, model text, tries integer NOT NULL, answer jsonb NOT NULL,
            asked_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (case_key, model))""")
        case = {g["game_id"]: f"rerun-{arena.PROMPT_VERSION}-{g['game_id']}" for g in games}
        known = {(k, m): (tries, answer) for k, m, tries, answer in conn.execute(
            "SELECT case_key, model, tries, answer FROM live.ai_what_if WHERE case_key = ANY(%s)", (list(case.values()),)).fetchall()}
        due = []
        for g in games:
            rows = {m.id: known.get((case[g["game_id"]], m.id)) for m in arena.MODELS}
            missing = [m for m in arena.MODELS if not rows[m.id] or rows[m.id][1]["unavailable"] and rows[m.id][0] < MAX_TRIES]
            if missing:
                due.append((g, missing))
        due = due[:GAMES_PER_RUN]
        if not due:
            return
        shared, jobs = arena.slate(conn, [g for g, _ in due]), []
        for g, missing in due:
            brief = arena.build_brief(conn, g, phase="early", **shared)
            _, prompt, aliases = blind_test.prompts(brief)
            print("rerun", g["game_id"], arena.PROMPT_VERSION, f"play types {len(brief.get('tactics') or '')} characters |",
                  arena.injury_line(brief["away"]), "|", arena.injury_line(brief["home"]), flush=True)
            jobs.extend((m, dict(g, aliases=aliases), prompt) for m in missing)
        budget = arena.monthly_budget(conn, now, key)
        budget.cap = min(budget.cap, budget.spent+CAP_USD)
        for g, a in arena.iter_answers(jobs, key, budget):
            if not a["abstained"]:
                a["winner"] = g["aliases"][a["winner"]]
                a["reason"] = blind_test.restore(a["reason"], g["aliases"]) if a["reason"] else None
            conn.execute("""INSERT INTO live.ai_what_if AS w (case_key, model, tries, answer) VALUES (%s, %s, 1, %s)
                ON CONFLICT (case_key, model) DO UPDATE SET tries=w.tries+1, answer=EXCLUDED.answer, asked_at=now()""",
                         (case[g["game_id"]], a["model"], Jsonb(a)))
            print("rerun", json.dumps(dict(game=g["game_id"], **{k: a[k] for k in (
                "model", "winner", "home_win_prob", "reason", "error", "cost_usd")}), ensure_ascii=False), flush=True)
    finally:
        conn.execute("SELECT pg_advisory_unlock(74210516)")
