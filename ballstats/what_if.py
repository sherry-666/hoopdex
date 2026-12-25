"""One-off question to the arena's models: who wins if a coming game's injury report said something else?
Asked by the ai cron job after its rounds, with the brief, settings and key of the official final round. The answers are
not picks: they stay in their own table and in the job's log, and never reach the site or the models' records."""
import datetime as dt
import json
import logging
import os
from dataclasses import dataclass

from psycopg.types.json import Jsonb

from ballstats import ai_arena as arena, blind_test, live

log = logging.getLogger("ballstats.what_if")

CAP_USD = 0.5     # most a run may spend; one question to all the models costs about $0.15
MAX_TRIES = 3     # runs that ask a model whose provider failed; within a run arena.ask already tries twice


@dataclass(frozen=True)
class Case:
    key: str
    game_id: str
    day: dt.date        # US Eastern game day
    statuses: dict      # player -> the status to assume in place of the one listed


CASES = (
    # The early round was asked while Luka was day-to-day; he was ruled out that night. LeBron was listed as probable.
    Case("luka-out-lebron-plays", "401909099", dt.date(2026, 12, 25), {"Luka Dončić": "Out", "LeBron James": "Available"}),
)


def run(conn, now: dt.datetime | None = None) -> None:
    """Asks every open case. A problem here is logged and goes no further: the official rounds share the job."""
    for case in CASES:
        try:
            _ask(conn, case, now or dt.datetime.now(dt.timezone.utc))
        except Exception:
            log.exception("what-if %s failed", case.key)


def _ask(conn, case: Case, now: dt.datetime) -> None:
    game = next((g for g in arena._games(conn, case.day) if g["game_id"] == case.game_id), None)
    # In the last hour the official final round answers, with the real report.
    if not game or game["completed"] or game["tipoff"]-now <= dt.timedelta(hours=1):
        return
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key or not conn.execute("SELECT pg_try_advisory_lock(74210516)").fetchone()[0]:
        return
    try:
        conn.execute("""CREATE TABLE IF NOT EXISTS live.ai_what_if (
            case_key text, model text, tries integer NOT NULL, answer jsonb NOT NULL,
            asked_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (case_key, model))""")
        known = {model: (tries, answer) for model, tries, answer in conn.execute(
            "SELECT model, tries, answer FROM live.ai_what_if WHERE case_key=%s", (case.key,)).fetchall()}
        missing = [m for m in arena.MODELS
                   if m.id not in known or known[m.id][1]["unavailable"] and known[m.id][0] < MAX_TRIES]
        if not missing:
            return
        brief = arena.build_brief(conn, game, context=arena.slate_context(conn, [game]), statuses=case.statuses)
        check(brief, case)
        for side in ("away", "home"):
            print("what-if", case.key, arena.injury_line(brief[side]), flush=True)
        _, prompt, aliases = blind_test.prompts(brief)
        target = dict(game, aliases=aliases)
        budget = arena.monthly_budget(conn, now, key)
        budget.cap = min(budget.cap, budget.spent+CAP_USD)
        answers = {model: answer for model, (_, answer) in known.items()}
        for _, a in arena.iter_answers([(m, target, prompt) for m in missing], key, budget):
            if not a["abstained"]:
                a["winner"] = aliases[a["winner"]]
                a["reason"] = blind_test.restore(a["reason"], aliases) if a["reason"] else None
            answers[a["model"]] = a
            conn.execute("""INSERT INTO live.ai_what_if AS w (case_key, model, tries, answer) VALUES (%s, %s, 1, %s)
                ON CONFLICT (case_key, model) DO UPDATE SET tries=w.tries+1, answer=EXCLUDED.answer, asked_at=now()""",
                         (case.key, a["model"], Jsonb(a)))
            print("what-if", case.key, json.dumps({k: a[k] for k in ("model", "winner", "home_win_prob", "reason", "error", "cost_usd")},
                                                  ensure_ascii=False), flush=True)
        print("what-if", case.key, "so far:", json.dumps(summary(answers.values(), game)), flush=True)
    finally:
        conn.execute("SELECT pg_advisory_unlock(74210516)")


def check(brief: dict, case: Case) -> None:
    """The brief must say what the case assumes. A player who is not on the list plays."""
    listed = {live.norm(i["name"]): i["status"] for side in ("home", "away") for i in brief[side]["injuries"]}
    wrong = {name: listed.get(live.norm(name)) for name, status in case.statuses.items()
             if listed.get(live.norm(name), "Available") != status}
    if wrong:
        raise ValueError(f"the brief lists {wrong}, not {case.statuses}")


def summary(answers, game: dict) -> dict:
    picks = [a for a in answers if a["winner"]]
    return {game["home"]: sum(a["winner"] == game["home"] for a in picks), game["away"]: sum(a["winner"] == game["away"] for a in picks),
            "no answer": len(arena.MODELS)-len(picks),
            "average home_win_prob": round(sum(a["home_win_prob"] for a in picks)/len(picks), 3) if picks else None,
            "cost_usd": round(sum(a["cost_usd"] for a in answers), 4)}
