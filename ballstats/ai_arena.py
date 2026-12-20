"""AI prediction arena: large language models pick each NBA game before tipoff, through OpenRouter.

Every model gets the same brief per game (both teams' records, last 10, home / road records, back-to-back, offensive and
defensive rating and pace, the rotation's per-game numbers, this season's head-to-head games, the injury report; not
Hoopedia's own prediction nor its ratings, roles or matchup tables) and answers with JSON only:
    {"winner": "<team abbreviation>", "home_win_prob": 0..1, "reason": "<2-3 sentences naming the key matchups>"}
An unparseable answer is retried once, then stored as an abstention. Picks go to live.ai_prediction, one row per game
and model, written before tipoff and never changed (sql/014_ai_arena.sql enforces both). They are graded in the API
(/api/ai-arena) against the final scores, like the stored predictions in /api/record.

The cron runs every hour (railway.ai.json, at :20, after the schedule cron's injury refresh at :00) and acts only once
the day's first game (US Eastern) is at most LEAD_HOURS away; then it picks every game of the day that has not tipped
off. A daily spending cap (AI_ARENA_DAILY_CAP_USD) stops the calls when reached and logs it in live.ai_run_log.

Test run without touching the database tables of the arena: python -m ballstats ai-predict --backtest 2026-12-17 --limit 3
(builds the briefs as of before those games, injuries from that day's prediction snapshot, and grades the answers).
"""

import datetime as dt
import json
import logging
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import requests
from nba_api.stats.static import teams as nba_teams
from psycopg.types.json import Jsonb

from ballstats import live

log = logging.getLogger("ballstats.ai_arena")

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
PROMPT_VERSION = "v2"   # v2: key players, team efficiency and pace, head-to-head; 2-3 sentence reason
LEAD_HOURS = 2.0            # start picking once the day's first game is this close
CLOSE_MINUTES = 5           # a game this close to tipoff is left alone (the insert would race the trigger)
TEMPERATURE = 0.2
MAX_TOKENS = 4000           # room for the reasoning models' thinking; the answer itself is ~60 tokens
REASONING_EFFORT = "low"    # the same effort for every model that has one
TIMEOUT_S = 120
DAILY_CAP_USD = float(os.environ.get("AI_ARENA_DAILY_CAP_USD", "1.0"))


@dataclass(frozen=True)
class Model:
    id: str                 # OpenRouter model id
    name: str               # shown on the site
    price_in: float         # USD per million tokens, from the model's OpenRouter page (Dec 19, 2026); used only
    price_out: float        # when a response carries no cost, and to reserve budget before a call
    reasoning: tuple = (("effort", REASONING_EFFORT),)   # OpenRouter reasoning settings for this model
    supports_temperature: bool = True


MODELS = (
    Model("deepseek/deepseek-v4-pro-0813", "DeepSeek V4 Pro", 0.55, 2.00),
    Model("qwen/qwen3.7-plus", "Qwen3.7 Plus", 0.32, 1.28),
    Model("anthropic/claude-haiku-5.5", "Claude Haiku 5.5", 0.10, 0.50),
    Model("google/gemini-3.8-flash", "Gemini 3.8 Flash", 1.50, 7.50),
    Model("z-ai/glm-5.3", "GLM 5.3", 0.15, 2.52),
    Model("openai/gpt-6-luna", "GPT-6 Luna", 0.10, 0.50),
    Model("x-ai/grok-4.3", "Grok 4.3", 1.25, 2.50),
    # Kimi's thinking ran past MAX_TOKENS on the longer v2 brief, leaving no answer, and ignored a cap on the thinking
    # (test runs Dec 19): it answers without thinking, in its non-reasoning mode.
    Model("moonshotai/kimi-k2.6", "Kimi K2.6", 0.57, 2.40, (("enabled", False),)),
    Model("meta-llama/llama-4-maverick", "Llama 4 Maverick", 0.35, 1.00),
    Model("openai/gpt-6.2-sol", "GPT-6.2 Sol", 2.00, 10.00, supports_temperature=False),
    Model("anthropic/claude-sonnet-5.5", "Claude Sonnet 5.5", 2.00, 10.00, supports_temperature=False),
)
MODEL_NAMES = {m.id: m.name for m in MODELS}
RESERVE_TOKENS = (2500, 2000)   # (in, out) tokens reserved per call against the cap before it is made

FULL_NAME = {t["abbreviation"]: t["full_name"] for t in nba_teams.get_teams()}
ALIASES = {**live.TEAM_ABBR, "PHO": "PHX", "BRK": "BKN", "NOR": "NOP", "CHO": "CHA"}

SYSTEM = ("You are an NBA analyst predicting the winner of one game. Use the facts given and your own basketball "
          "knowledge. Reply with a single JSON object and nothing else.")


# ---------------------------------------------------------------- the brief

def _team_facts(conn, season: str, team: str, day: dt.date) -> dict:
    """A team's regular-season results before `day`: record, last 10, home and road records, current streak."""
    rows = conn.execute("SELECT game_date, home, team_score > opp_score FROM live.game WHERE season = %s AND team = %s"
                        " AND season_type = 2 AND completed AND team_score IS NOT NULL AND game_date < %s"
                        " ORDER BY tipoff", (season, team, day)).fetchall()
    res = [(h, w) for _, h, w in rows]
    rec = lambda xs: f"{sum(w for _, w in xs)}-{sum(not w for _, w in xs)}"
    streak = ""
    if res:
        last, n = res[-1][1], 0
        for _, w in reversed(res):
            if w != last:
                break
            n += 1
        streak = f"{'W' if last else 'L'}{n}"
    played_yesterday = conn.execute("SELECT 1 FROM live.game WHERE team = %s AND game_date = %s",
                                    (team, day - dt.timedelta(days=1))).fetchone() is not None
    return {"team": team, "name": FULL_NAME.get(team, team), "record": rec(res), "last10": rec(res[-10:]),
            "home_record": rec([x for x in res if x[0]]), "road_record": rec([x for x in res if not x[0]]),
            "streak": streak, "back_to_back": played_yesterday}


NUM_PLAYERS = 8      # the rotation shown per team: most minutes per game among players with MIN_GAMES games
MIN_GAMES = 3


def _team_efficiency(conn, season: str, team: str, day: dt.date) -> dict:
    """Offensive and defensive rating (points per 100 possessions) and pace from the box scores of the team's
    regular-season games before `day`; possessions = FGA + 0.44 FTA - OREB + TOV, from each side's own totals."""
    row = conn.execute(
        """
        WITH g AS (
            SELECT game_id, team = %(t)s AS mine, sum(pts) AS pts,
                   sum(fga) + 0.44 * sum(fta) - sum(oreb) + sum(tov) AS poss
            FROM live.player_game
            WHERE season = %(s)s AND season_type = 2 AND game_date < %(d)s
              AND game_id IN (SELECT game_id FROM live.player_game WHERE season = %(s)s AND team = %(t)s AND game_date < %(d)s)
              AND (team = %(t)s OR opp = %(t)s)
            GROUP BY game_id, team = %(t)s)
        SELECT count(*) FILTER (WHERE mine), sum(pts) FILTER (WHERE mine), sum(poss) FILTER (WHERE mine),
               sum(pts) FILTER (WHERE NOT mine), sum(poss) FILTER (WHERE NOT mine)
        FROM g
        """, {"t": team, "s": season, "d": day}).fetchone()
    games, pf, pos, pa, opp_pos = row
    if not games or not pos or not opp_pos:
        return {}
    return {"games": games, "pts_for": round(float(pf) / games, 1), "pts_against": round(float(pa) / games, 1),
            "off_rating": round(100 * float(pf) / float(pos), 1), "def_rating": round(100 * float(pa) / float(opp_pos), 1),
            "pace": round(float(pos + opp_pos) / 2 / games, 1)}


def _rotation(conn, season: str, team: str, day: dt.date) -> list[dict]:
    """The team's main players this season before `day`, by minutes per game: per-game box numbers."""
    rows = conn.execute(
        """
        SELECT coalesce(max(p.name), (SELECT max(s.name) FROM feat.player_stats s WHERE s.player_id = g.player_id)), count(*) AS gp, avg(g.min), avg(g.pts), avg(g.reb), avg(g.ast), avg(g.stl), avg(g.blk),
               sum(g.fgm)::float / nullif(sum(g.fga), 0), sum(g.fg3m)::float / nullif(sum(g.fg3a), 0), avg(g.fg3a),
               bool_or(g.started)
        FROM live.player_game g LEFT JOIN core.player p ON p.player_id = g.player_id
        WHERE g.season = %s AND g.season_type = 2 AND g.team = %s AND g.game_date < %s AND g.min > 0
        GROUP BY g.player_id HAVING count(*) >= %s ORDER BY avg(g.min) DESC LIMIT %s
        """, (season, team, day, MIN_GAMES, NUM_PLAYERS)).fetchall()
    r1 = lambda v: None if v is None else round(float(v), 1)
    return [{"name": n or "?", "gp": gp, "min": r1(mn), "pts": r1(pts), "reb": r1(reb), "ast": r1(ast), "stl": r1(stl),
             "blk": r1(blk), "fg_pct": None if fg is None else round(100 * fg), "fg3_pct": None if f3 is None else round(100 * f3),
             "fg3a": r1(f3a)} for n, gp, mn, pts, reb, ast, stl, blk, fg, f3, f3a, _ in rows]


def _head_to_head(conn, season: str, home: str, away: str, day: dt.date) -> list[dict]:
    return [{"date": d.isoformat(), "at": h, "score": f"{t} {ts}-{os_} {o}"}
            for d, h, t, o, ts, os_ in conn.execute(
                "SELECT game_date, CASE WHEN home THEN team ELSE opp END, team, opp, team_score, opp_score FROM live.game"
                " WHERE season = %s AND team = %s AND opp = %s AND completed AND team_score IS NOT NULL AND game_date < %s"
                " ORDER BY game_date", (season, home, away, day))]


def _injuries_now(conn, team: str) -> list[dict]:
    return [{"name": n, "status": s, "return_date": r.isoformat() if r else None, "note": c}
            for n, s, r, c in conn.execute("SELECT name, status, return_date, short_comment FROM live.injury"
                                           " WHERE team = %s ORDER BY status DESC, name", (team,))]


def _injuries_snapshot(conn, game_id: str, team: str) -> list[dict]:
    """The injury report stored with the game's prediction snapshot (for test runs on finished games)."""
    row = conn.execute("SELECT injuries FROM live.prediction_snapshot WHERE game_id = %s", (game_id,)).fetchone()
    return [{"name": i["name"], "status": i["status"], "return_date": i.get("return_date"), "note": None}
            for i in (row[0] if row else []) if i.get("team") == team]


def build_brief(conn, game: dict, injuries_from_snapshot: bool = False) -> dict:
    day, season = game["game_date"], game["season"]
    inj = (lambda t: _injuries_snapshot(conn, game["game_id"], t)) if injuries_from_snapshot else (lambda t: _injuries_now(conn, t))
    def side(t: str) -> dict:
        injuries, rotation = inj(t), _rotation(conn, season, t, day)
        status = {live.norm(i["name"]): i["status"] for i in injuries}
        for p in rotation:
            p["status"] = status.get(live.norm(p["name"]))
        return {**_team_facts(conn, season, t, day), "efficiency": _team_efficiency(conn, season, t, day),
                "rotation": rotation, "injuries": injuries}
    return {"date": day.isoformat(), "tipoff_utc": game["tipoff"].isoformat(), "season": season,
            "playoffs": game["season_type"] == 3, "home": side(game["home"]), "away": side(game["away"]),
            "head_to_head": _head_to_head(conn, season, game["home"], game["away"], day)}


def render_prompt(b: dict) -> str:
    def players(t: dict) -> str:
        if not t.get("rotation"):
            return "    (no box scores yet)"
        pct = lambda v: "-" if v is None else f"{v}%"
        return "\n".join(f"    {p['name']}{' [' + p['status'] + ']' if p.get('status') else ''}: {p['gp']} g, {p['min']} min, {p['pts']} pts, {p['reb']} reb, {p['ast']} ast,"
                         f" {p['stl']} stl, {p['blk']} blk, FG {pct(p['fg_pct'])}, 3P {pct(p['fg3_pct'])} on {p['fg3a']} att"
                         for p in t["rotation"])

    def side(label: str, t: dict) -> str:
        injuries = "; ".join(f"{i['name']} ({i['status']}" + (f", expected back {i['return_date']}" if i.get("return_date") else "")
                             + (f": {i['note']}" if i.get("note") else "") + ")" for i in t["injuries"]) or "none reported"
        e = t.get("efficiency") or {}
        eff = (f"  Per game: {e['pts_for']} scored, {e['pts_against']} allowed; offensive rating {e['off_rating']},"
               f" defensive rating {e['def_rating']} (points per 100 possessions), pace {e['pace']}\n") if e else ""
        return (f"{label}: {t['name']} ({t['team']})\n"
                f"  Season record: {t['record']} (home {t['home_record']}, road {t['road_record']})\n"
                f"  Last 10 games: {t['last10']}; streak: {t['streak'] or '-'}\n"
                f"  Played yesterday (back-to-back): {'yes' if t['back_to_back'] else 'no'}\n"
                f"{eff}"
                f"  Main players this season (per game, by minutes):\n{players(t)}\n"
                f"  Injury report: {injuries}")
    h, a = b["home"]["team"], b["away"]["team"]
    h2h = "; ".join(f"{g['date']} at {g['at']}: {g['score']}" for g in b.get("head_to_head", [])) or "none yet"
    return (f"NBA {'playoff' if b['playoffs'] else 'regular-season'} game, {b['date']} (US Eastern), season {b['season']}.\n"
            f"All numbers are from games before this one.\n\n"
            f"{side('Away team', b['away'])}\n\n{side('Home team', b['home'])}\n\n"
            f"Head-to-head this season: {h2h}\n\n"
            f"Who wins? Weigh the key matchups (which players or units have the edge over the other side's, and how the "
            f"injuries change that), team efficiency, form and schedule. Answer with exactly this JSON and nothing else:\n"
            f'{{"winner": "{h} or {a}", "home_win_prob": <probability from 0 to 1 that {h} wins>, '
            f'"reason": "<2-3 sentences naming the key matchups behind the pick>"}}')


# ---------------------------------------------------------------- one call

def parse_answer(text: str, home: str, away: str) -> dict:
    """The JSON answer, checked: winner is one of the two teams, home_win_prob a number from 0 to 1. Raises ValueError."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
    m = re.search(r"\{.*\}", text, flags=re.S)
    if not m:
        raise ValueError("no JSON object in the reply")
    obj = json.loads(m.group(0))
    winner = str(obj.get("winner", "")).strip().upper()
    winner = ALIASES.get(winner, winner)
    if winner not in (home, away):
        by_name = {FULL_NAME.get(t, t).upper(): t for t in (home, away)}
        winner = by_name.get(winner, winner)
    if winner not in (home, away):
        raise ValueError(f"winner {obj.get('winner')!r} is neither {home} nor {away}")
    p = obj.get("home_win_prob")
    try:
        p = None if isinstance(p, bool) else float(p)
    except (TypeError, ValueError):
        p = None
    if p is None or not 0 <= p <= 1:
        raise ValueError(f"home_win_prob {obj.get('home_win_prob')!r} is not between 0 and 1")
    reason = " ".join(str(obj.get("reason", "")).split())[:700]
    return {"winner": winner, "home_win_prob": round(p, 4), "reason": reason}


class Budget:
    """Spending so far today (USD), shared by the worker threads; a call goes ahead only if its reserve still fits."""

    def __init__(self, spent: float, cap: float):
        self.spent, self.cap, self.reserved, self.lock = spent, cap, 0.0, threading.Lock()
        self.stopped = False

    def reserve(self, amount: float) -> bool:
        with self.lock:
            if self.spent + self.reserved + amount > self.cap:
                self.stopped = True
                return False
            self.reserved += amount
            return True

    def settle(self, reserved: float, cost: float) -> None:
        with self.lock:
            self.reserved -= reserved
            self.spent += cost


def _cost(model: Model, usage: dict) -> float:
    if usage.get("cost") is not None:
        return float(usage["cost"])
    return (usage.get("prompt_tokens", 0) * model.price_in + usage.get("completion_tokens", 0) * model.price_out) / 1e6


def _call(model: Model, prompt: str, key: str) -> tuple[str, dict, str | None]:
    """One request: (reply text, usage with cost, model that answered)."""
    res = requests.post(OPENROUTER_URL, timeout=TIMEOUT_S, headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json",
        "HTTP-Referer": "https://hoopedia.xyz", "X-Title": "Hoopedia AI arena"}, json={
        "model": model.id, "max_tokens": MAX_TOKENS,
        **({"temperature": TEMPERATURE} if model.supports_temperature else {}),
        "reasoning": dict(model.reasoning), "usage": {"include": True},
        "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]})
    body = res.json() if res.headers.get("content-type", "").startswith("application/json") else {}
    usage = body.get("usage") or {}
    if res.status_code != 200 or "error" in body:
        err = (body.get("error") or {}).get("message") if isinstance(body.get("error"), dict) else body.get("error")
        raise RuntimeError(f"HTTP {res.status_code}: {err or res.text[:200]}", usage)
    choice = (body.get("choices") or [{}])[0]
    text = (choice.get("message") or {}).get("content") or ""
    if not text.strip():
        raise ValueError(f"empty reply (finish_reason {choice.get('finish_reason')})", usage, body.get("model"))
    return text, usage, body.get("model")


def ask(model: Model, game: dict, prompt: str, key: str, budget: Budget) -> dict | None:
    """The model's pick for one game: up to two attempts, then an abstention. None if the budget stopped it before the
    first attempt."""
    out = {"model": model.id, "attempts": 0, "cost_usd": 0.0, "prompt_tokens": 0, "completion_tokens": 0,
           "served_model": None, "abstained": True, "error": None, "winner": None, "home_win_prob": None, "reason": None}
    reserve = (RESERVE_TOKENS[0] * model.price_in + RESERVE_TOKENS[1] * model.price_out) / 1e6
    for attempt in (1, 2):
        if not budget.reserve(reserve):
            if attempt == 1:
                return None
            out["error"] = (out["error"] or "") + "; retry skipped: daily cap reached"
            break
        cost = 0.0
        try:
            out["attempts"] = attempt
            text, usage, served = _call(model, prompt, key)
            cost = _cost(model, usage)
            out["prompt_tokens"] += usage.get("prompt_tokens") or 0
            out["completion_tokens"] += usage.get("completion_tokens") or 0
            out["served_model"] = served
            out.update(parse_answer(text, game["home"], game["away"]), abstained=False, error=None)
            break
        except (ValueError, json.JSONDecodeError) as e:
            if len(e.args) > 1 and isinstance(e.args[1], dict):   # empty reply from _call: it still cost tokens
                cost = _cost(model, e.args[1])
                out["completion_tokens"] += e.args[1].get("completion_tokens") or 0
            out["error"] = f"attempt {attempt}: {e.args[0] if e.args else e}"
        except RuntimeError as e:
            usage = e.args[1] if len(e.args) > 1 and isinstance(e.args[1], dict) else {}
            cost = _cost(model, usage) if usage else 0.0
            out["error"] = f"attempt {attempt}: {e.args[0]}"
        except requests.RequestException as e:
            out["error"] = f"attempt {attempt}: {type(e).__name__}: {e}"
        finally:
            budget.settle(reserve, cost)
            out["cost_usd"] += cost
    out["cost_usd"] = round(out["cost_usd"], 6)
    return out


def ask_all(jobs: list[tuple[Model, dict, str]], key: str, budget: Budget) -> list[tuple[dict, dict]]:
    """Run (model, game, prompt) jobs, a few at a time; returns (game, answer) for every job that ran."""
    def one(job):
        model, game, prompt = job
        return game, ask(model, game, prompt, key, budget)
    with ThreadPoolExecutor(max_workers=len(MODELS)) as pool:
        return [(g, a) for g, a in pool.map(one, jobs) if a is not None]


# ---------------------------------------------------------------- the daily run

def _games(conn, day: dt.date) -> list[dict]:
    rows = conn.execute("SELECT game_id, season, season_type, team, opp, tipoff, game_date, completed FROM live.game"
                        " WHERE home AND game_date = %s ORDER BY tipoff, game_id", (day,)).fetchall()
    return [dict(zip(("game_id", "season", "season_type", "home", "away", "tipoff", "game_date", "completed"), r)) for r in rows]


def day_spent(conn, day: dt.date) -> float:
    """Spent on the given US Eastern day: the runs' own tally (it also counts answers the tipoff trigger refused), or
    the stored picks' costs if those add up to more."""
    return float(conn.execute(
        "SELECT greatest((SELECT coalesce(sum(spent_usd), 0) FROM live.ai_run_log WHERE game_day = %s),"
        " (SELECT coalesce(sum(cost_usd), 0) FROM live.ai_prediction"
        "  WHERE (predicted_at AT TIME ZONE 'America/New_York')::date = %s))", (day, day)).fetchone()[0])


def run(conn, now: dt.datetime | None = None, force: bool = False) -> dict:
    """The cron entry: pick today's games once the first one is near (force: whatever the hour)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    day = now.astimezone(live.EASTERN).date()
    games = _games(conn, day)
    result = {"day": day.isoformat(), "games": 0, "calls": 0, "spent_usd": 0.0}
    if not games:
        return {**result, "skipped": "no games today"}
    first = min(g["tipoff"] for g in games)
    if not force and first - now > dt.timedelta(hours=LEAD_HOURS):
        return {**result, "skipped": f"first tipoff {first.isoformat()} is more than {LEAD_HOURS:g} h away"}
    open_games = [g for g in games if not g["completed"] and g["tipoff"] - now > dt.timedelta(minutes=CLOSE_MINUTES)]
    done = {(gid, m) for gid, m in conn.execute("SELECT game_id, model FROM live.ai_prediction WHERE game_date = %s", (day,))}
    jobs = []
    for g in open_games:
        missing = [m for m in MODELS if (g["game_id"], m.id) not in done]
        if not missing:
            continue
        conn.execute("INSERT INTO live.ai_brief (game_id, game_date, brief, prompt) VALUES (%s, %s, %s, %s)"
                     " ON CONFLICT (game_id) DO NOTHING", (g["game_id"], day, Jsonb(b := build_brief(conn, g)), render_prompt(b)))
        prompt = conn.execute("SELECT prompt FROM live.ai_brief WHERE game_id = %s", (g["game_id"],)).fetchone()[0]
        jobs += [(m, g, prompt) for m in missing]
    if not jobs:
        return {**result, "skipped": "every open game already picked"}
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        conn.execute("INSERT INTO live.ai_run_log (game_day, stopped) VALUES (%s, 'OPENROUTER_API_KEY is not set')", (day,))
        log.error("OPENROUTER_API_KEY is not set")
        return {**result, "stopped": "OPENROUTER_API_KEY is not set"}
    budget = Budget(day_spent(conn, day), DAILY_CAP_USD)
    start_spent = budget.spent
    answers = ask_all(jobs, key, budget)
    stored, rejected = 0, []
    for g, a in answers:
        try:
            conn.execute(
                "INSERT INTO live.ai_prediction (game_id, model, game_date, tipoff, home, away, winner, home_win_prob, reason,"
                " abstained, error, attempts, prompt_tokens, completion_tokens, cost_usd, served_model, prompt_version)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (g["game_id"], a["model"], day, g["tipoff"], g["home"], g["away"], a["winner"], a["home_win_prob"],
                 a["reason"], a["abstained"], a["error"], a["attempts"], a["prompt_tokens"], a["completion_tokens"],
                 a["cost_usd"], a["served_model"], PROMPT_VERSION))
            stored += 1
        except Exception as e:   # tipped off while the models were thinking: the trigger refuses it, as it should
            rejected.append(f"{g['game_id']} {a['model']}: {str(e).splitlines()[0]}")
    spent = round(budget.spent - start_spent, 6)
    stopped = f"daily cap ${DAILY_CAP_USD:g} reached; {len(jobs) - len(answers)} calls not made" if budget.stopped else None
    if stopped:
        log.warning("ai arena: %s (spent today $%.4f)", stopped, budget.spent)
    abstained = [f"{g['game_id']} {a['model']}: {a['error']}" for g, a in answers if a["abstained"]]
    conn.execute("INSERT INTO live.ai_run_log (game_day, games, calls, spent_usd, day_spent_usd, stopped, detail)"
                 " VALUES (%s, %s, %s, %s, %s, %s, %s)",
                 (day, len({g["game_id"] for g, _ in answers}), sum(a["attempts"] for _, a in answers), spent,
                  round(budget.spent, 6), stopped, Jsonb({"stored": stored, "rejected": rejected, "abstained": abstained})))
    return {**result, "games": len({g["game_id"] for g, _ in answers}), "calls": sum(a["attempts"] for _, a in answers),
            "stored": stored, "abstained": len(abstained), "rejected": len(rejected), "spent_usd": spent,
            "day_spent_usd": round(budget.spent, 6), "stopped": stopped}


# ---------------------------------------------------------------- test run on finished games

def backtest(conn, day: dt.date, limit: int | None = None, models: list[str] | None = None, key: str | None = None) -> dict:
    """Ask the models about finished games of `day` as if before tipoff (results before that day only, injuries from
    that day's prediction snapshot) and grade them. Writes nothing to the arena's tables."""
    key = key or os.environ.get("OPENROUTER_API_KEY")
    if not key:
        raise SystemExit("OPENROUTER_API_KEY is not set")
    games = [g for g in _games(conn, day) if g["completed"]][:limit]
    finals = {gid: (hs, as_) for gid, hs, as_ in conn.execute(
        "SELECT game_id, team_score, opp_score FROM live.game WHERE home AND game_date = %s", (day,))}
    hoop = {gid: float(p) for gid, p in conn.execute(
        "SELECT game_id, home_win FROM live.prediction_snapshot WHERE game_date = %s", (day,))}
    chosen = [m for m in MODELS if not models or m.id in models]
    briefs = {g["game_id"]: build_brief(conn, g, injuries_from_snapshot=True) for g in games}
    jobs = [(m, g, render_prompt(briefs[g["game_id"]])) for g in games for m in chosen]
    budget = Budget(0.0, DAILY_CAP_USD)
    answers = ask_all(jobs, key, budget)
    rows = []
    for g, a in answers:
        hs, as_ = finals[g["game_id"]]
        winner = g["home"] if hs > as_ else g["away"]
        rows.append({**a, "game_id": g["game_id"], "matchup": f"{g['away']} @ {g['home']}", "final": f"{as_}-{hs}",
                     "actual": winner, "correct": (not a["abstained"]) and a["winner"] == winner,
                     "brier": round(((a["home_win_prob"] if not a["abstained"] else 0.5) - (winner == g["home"])) ** 2, 4)})
    by_model = {}
    for m in chosen:
        mine = [r for r in rows if r["model"] == m.id]
        by_model[m.id] = {"name": m.name, "games": len(mine), "correct": sum(r["correct"] for r in mine),
                          "abstained": sum(r["abstained"] for r in mine),
                          "brier": round(sum(r["brier"] for r in mine) / len(mine), 4) if mine else None,
                          "cost_usd": round(sum(r["cost_usd"] for r in mine), 6)}
    consensus = []
    for g in games:
        ps = [r["home_win_prob"] for r in rows if r["game_id"] == g["game_id"] and not r["abstained"]]
        if ps:
            p = sum(ps) / len(ps)
            hs, as_ = finals[g["game_id"]]
            consensus.append({"game_id": g["game_id"], "home_win_prob": round(p, 3), "correct": (p >= 0.5) == (hs > as_)})
    return {"day": day.isoformat(), "games": len(games), "calls": sum(r["attempts"] for r in rows),
            "spent_usd": round(budget.spent, 6), "cap_hit": budget.stopped, "by_model": by_model,
            "consensus": {"correct": sum(c["correct"] for c in consensus), "games": len(consensus)},
            "hoopedia": {"correct": sum((hoop[g["game_id"]] >= 0.5) == (finals[g["game_id"]][0] > finals[g["game_id"]][1])
                                        for g in games if g["game_id"] in hoop),
                         "games": sum(g["game_id"] in hoop for g in games)},
            "briefs": {gid: render_prompt(b) for gid, b in briefs.items()}, "answers": rows}
