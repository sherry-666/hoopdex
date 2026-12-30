"""One-off: do three added facts change what the arena's models pick? Finished games are asked again, once with the brief
frozen before tipoff and once with the same brief plus arena_stats.lineup_history: who played the games behind the season
numbers, who came or left since, and who sits on second nights of back-to-backs. Asked by the ai cron job after its
rounds. The answers are not picks: they stay in their own table and in the job's log, and never reach the site or the
models' records."""
import datetime as dt
import json
import logging
import os
from copy import deepcopy

from psycopg.types.json import Jsonb

from ballstats import ai_arena as arena, arena_stats, blind_test, opportunity

log = logging.getLogger("ballstats.what_if")

FIRST, LAST = dt.date(2026, 12, 26), dt.date(2026, 12, 29)      # US Eastern game days with briefs much like today's
UNTIL = dt.datetime(2027, 1, 1, 16, tzinfo=dt.timezone.utc)     # nothing is asked after this
TEST = "history-1"
GAMES = 40                      # the games whose lineup differed most from the usual one, as known before tipoff
GAMES_PER_RUN = 2               # both briefs, every model; keeps the job short, so the next official round is not held up
CAP_USD = 7.0                   # most the whole test may spend
KEEP_USD = 8.0                  # left untouched in the month's budget for the official rounds
MAX_TRIES = 2


def run(conn, now: dt.datetime | None = None) -> None:
    """A problem here is logged and goes no further: the official rounds share the job."""
    now = now or dt.datetime.now(dt.timezone.utc)
    if now >= UNTIL:
        return
    try:
        _ask(conn, now)
    except Exception:
        log.exception("history test failed")


def history(conn, season: str, side: dict, day: dt.date) -> dict:
    team = side["team"]
    left, joined = opportunity.moves(conn, team, season, day)
    return arena_stats.lineup_history(arena_stats.box_rows(conn, season, team, day), side["rotation"], left, joined, day,
                                      side["back_to_back"])


def plan(conn) -> list[dict]:
    """The games to ask about, with the added facts, worked out once and stored."""
    key = (f"{TEST}-plan", "")
    row = conn.execute("SELECT answer FROM live.ai_what_if WHERE case_key=%s AND model=%s", key).fetchone()
    if row:
        return row[0]["games"]
    games = []
    for gid, season, day, home, away, brief in conn.execute("""
            SELECT g.game_id, g.season, g.game_date, g.team, g.opp, coalesce(r.brief, b.brief)
            FROM live.game g JOIN live.ai_brief b ON b.game_id=g.game_id AND b.built_at < g.tipoff
            LEFT JOIN live.ai_rebrief r ON r.game_id=g.game_id AND r.built_at < g.tipoff
            WHERE g.home AND g.completed AND g.season_type=2 AND g.game_date BETWEEN %s AND %s
            ORDER BY g.game_date, g.game_id""", (FIRST, LAST)).fetchall():
        try:
            added = {side: history(conn, season, brief[side], day) for side in ("home", "away")}
            for hidden in (True, False):
                blind_test.prompts({**brief, **{side: {**brief[side], "history": added[side]} for side in added}}, hide_history=hidden)
        except Exception:
            log.exception("history test: %s left out", gid)
            continue
        if any(h["lines"] for h in added.values()):
            games.append(dict(game_id=gid, home=home, away=away, history=added, gap=sum(h["gap"] for h in added.values())))
    games = sorted(games, key=lambda g: -g["gap"])[:GAMES]
    conn.execute("INSERT INTO live.ai_what_if (case_key, model, tries, answer) VALUES (%s, %s, 1, %s)",
                 (*key, Jsonb(dict(games=games))))
    for g in games:
        print("history plan", g["game_id"], f"{g['away']}@{g['home']}", round(g["gap"], 1),
              json.dumps({side: h["lines"] for side, h in g["history"].items()}, ensure_ascii=False), flush=True)
    return games


def _ask(conn, now: dt.datetime) -> None:
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key or not conn.execute("SELECT pg_try_advisory_lock(74210516)").fetchone()[0]:
        return
    try:
        conn.execute("""CREATE TABLE IF NOT EXISTS live.ai_what_if (
            case_key text, model text, tries integer NOT NULL, answer jsonb NOT NULL,
            asked_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (case_key, model))""")
        games = plan(conn)
        known = {(k, m): (tries, answer) for k, m, tries, answer in conn.execute(
            "SELECT case_key, model, tries, answer FROM live.ai_what_if WHERE case_key LIKE %s", (f"{TEST}:%",)).fetchall()}
        left = CAP_USD - sum(answer["spent"] for _, answer in known.values())
        due = []
        for g in games:
            for arm in ("old", "new"):
                rows = {m.id: known.get((f"{TEST}:{arm}:{g['game_id']}", m.id)) for m in arena.MODELS}
                missing = [m for m in arena.MODELS if not rows[m.id] or rows[m.id][1]["unavailable"] and rows[m.id][0] < MAX_TRIES]
                if missing:
                    due.append((g, arm, missing))
        chosen = list(dict.fromkeys(g["game_id"] for g, _, _ in due))[:GAMES_PER_RUN]
        due = [d for d in due if d[0]["game_id"] in chosen]
        if not due or left < .4:        # not enough for one more game with both briefs
            return
        briefs = dict(conn.execute("""SELECT b.game_id, coalesce(r.brief, b.brief)
            FROM live.game g JOIN live.ai_brief b ON b.game_id=g.game_id AND b.built_at < g.tipoff
            LEFT JOIN live.ai_rebrief r ON r.game_id=g.game_id AND r.built_at < g.tipoff
            WHERE g.home AND g.game_id = ANY(%s)""", (chosen,)).fetchall())
        jobs = []
        for g, arm, missing in due:
            brief = deepcopy(briefs[g["game_id"]])
            for side in ("home", "away"):
                brief[side]["history"] = g["history"][side]     # in both arms, so that both use the same labels
            _, prompt, aliases = blind_test.prompts(brief, hide_history=arm == "old")
            # `tipoff` keeps arena.ask from refusing a game that has started.
            jobs.extend((m, dict(game_id=g["game_id"], arm=arm, home=g["home"], away=g["away"], aliases=aliases,
                                 tipoff=now+dt.timedelta(days=1)), prompt) for m in missing)
        budget = arena.monthly_budget(conn, now, key)
        budget.cap = min(budget.cap-KEEP_USD, budget.spent+left)
        for g, a in arena.iter_answers(jobs, key, budget):
            if not a["abstained"]:
                a["winner"] = g["aliases"][a["winner"]]
                a["reason"] = blind_test.restore(a["reason"], g["aliases"]) if a["reason"] else None
            case = f"{TEST}:{g['arm']}:{g['game_id']}"
            a["spent"] = a["cost_usd"] + (known[case, a["model"]][1]["spent"] if (case, a["model"]) in known else 0)
            conn.execute("""INSERT INTO live.ai_what_if AS w (case_key, model, tries, answer) VALUES (%s, %s, 1, %s)
                ON CONFLICT (case_key, model) DO UPDATE SET tries=w.tries+1, answer=EXCLUDED.answer, asked_at=now()""",
                         (case, a["model"], Jsonb(a)))
            print("history", json.dumps(dict(game=g["game_id"], arm=g["arm"], **{k: a[k] for k in (
                "model", "winner", "home_win_prob", "reason", "error", "cost_usd")}), ensure_ascii=False), flush=True)
        print("history spent", round(CAP_USD-left, 3), "before this run | month", round(budget.spent, 2), "of", round(budget.cap+KEEP_USD, 2), flush=True)
    finally:
        conn.execute("SELECT pg_advisory_unlock(74210516)")
