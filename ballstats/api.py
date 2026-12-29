"""HTTP API for the web app. Read-only over the feat layer.

Run: .venv/bin/uvicorn ballstats.api:app --port 8000
"""

import datetime as dt
import json
import logging
import mimetypes
import re
import time
from collections import defaultdict, deque
from functools import lru_cache
from urllib.parse import urlencode, urlsplit
from pathlib import Path

import pandas as pd
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from ballstats import ai_arena as ai_model, compare as compare_model, config, db, indexnow, live, names as player_names, playbook, powers, predict as game_model, privacy, roles, seo, share
from ballstats import ai_models, arena_rank, athleticism, career, featured, opportunity, push, recent, review, shot_zones, teams as team_model

app = FastAPI(title="ballstats")
WEB_DIST: Path = config.WEB_DIST


@app.middleware("http")
async def canonical_host(request: Request, call_next):
    """Send pages requested on any other host (bare domain, *.railway.app) to the canonical site.

    One address per page keeps search engines from splitting it across hosts. API calls are left
    alone so health checks and the app's own requests keep working on whatever host they use.
    """
    if config.SITE_URL and not request.url.path.startswith("/api/"):
        canonical = urlsplit(config.SITE_URL).netloc
        if request.headers.get("host", canonical).lower() != canonical:
            query = f"?{request.url.query}" if request.url.query else ""
            return RedirectResponse(f"{config.SITE_URL}{request.url.path}{query}", status_code=301)
    response = await call_next(request)
    if request.url.path.startswith("/api/"):   # search engines may load it to draw a page, not list it as one
        response.headers["X-Robots-Tag"] = "noindex"
    return response


class HeadAsGet:
    """Answer HEAD like GET. Link checkers and preview bots ask with HEAD first and take a 405 for a dead link; the
    server leaves the body out by itself."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "HEAD":
            scope = {**scope, "method": "GET"}
        await self.app(scope, receive, send)


app.add_middleware(HeadAsGet)


HEADLINE = ["pts_36", "reb_36", "ast_36", "ts_pct", "usg_pct", "fg3a_36", "stl_36", "blk_36"]
SIDES = ("offense", "defense")

# Reused connections: opening one per query is slow against a remote database.
log = logging.getLogger(__name__)
pool = ConnectionPool(config.DSN, min_size=1, max_size=8, kwargs={"row_factory": dict_row}, open=False)


@app.on_event("startup")
def _open_pool() -> None:
    pool.open()
    # The live tables are filled by the cron job, but the pages read them from the first request on.
    with pool.connection() as conn:
        db.init_schema(conn, only="007_live.sql")
        db.init_schema(conn, only="013_player_up.sql")
        db.init_schema(conn, only="014_ai_arena.sql")
        db.init_schema(conn, only="016_athleticism.sql")
        db.init_schema(conn, only="017_push.sql")
        db.init_schema(conn, only="018_shot_zones.sql")
        db.init_schema(conn, only="021_tactics.sql")


@app.on_event("shutdown")
def _close_pool() -> None:
    pool.close()


def q(sql: str, params: tuple | dict = ()) -> list[dict]:
    with pool.connection() as conn:
        return conn.execute(sql, params).fetchall()


def check_side(side: str) -> None:
    if side not in SIDES:
        raise HTTPException(404, f"unknown side {side!r}")


# A season counts as complete enough to rank players once this many have 500+ minutes.
MIN_QUALIFIED = 100


@app.get("/api/seasons")
def seasons() -> list[dict]:
    """Every season with player data, newest first. in_progress = too few players with
    500+ minutes to compare against; has_views = the role explorer has data for it."""
    rows = q(
        """
        SELECT s.season, count(*) AS players, count(*) FILTER (WHERE s.minutes >= %s) AS qualified,
               EXISTS (SELECT 1 FROM feat.player_view v WHERE v.season = s.season) AS has_views,
               EXISTS (SELECT 1 FROM feat.team_profile tp WHERE tp.season = s.season) AS has_teams
        FROM feat.player_stats s WHERE s.season <> 'career' GROUP BY s.season ORDER BY s.season DESC
        """, (roles.MIN_MINUTES,))
    for r in rows:
        r["in_progress"] = r["qualified"] < MIN_QUALIFIED
    return rows


@app.get("/api/roles/matchups")
def role_matchups() -> dict:
    """Offensive archetype x defensive archetype table, per season and pooled ('all'), or empty when not fitted."""
    if not q("SELECT to_regclass('feat.role_matchup') AS t")[0]["t"]:
        return {"cells": [], "meta": [], "offense": [], "defense": []}
    cells = q("SELECT season, off_type, def_type, effect, spread FROM feat.role_matchup ORDER BY season, off_type, def_type")
    meta = q("SELECT season, n_pairs, n_poss, mean_ppp, p_value, season_corr FROM feat.role_matchup_meta ORDER BY season")
    latest = q("SELECT max(season) AS s FROM feat.role_type WHERE level = 'archetype'")[0]["s"]
    types = {side: q("SELECT type_id, name FROM feat.role_type WHERE season = %s AND side = %s AND level = 'archetype'"
                     " ORDER BY type_id", (latest, side)) for side in SIDES}
    return {"cells": cells, "meta": meta, "offense": types["offense"], "defense": types["defense"]}


@app.get("/api/roles/synergy/{side}")
def role_synergy(side: str) -> dict:
    """Archetype pairs of one side: rating effect when two such players share the floor, or empty when not fitted."""
    check_side(side)
    if not q("SELECT to_regclass('feat.role_synergy') AS t")[0]["t"]:
        return {"cells": [], "meta": None, "types": []}
    meta = q("SELECT n_pairs, n_poss, cv_gain, seasons FROM feat.role_synergy_meta WHERE side = %s LIMIT 1", (side,))
    latest = q("SELECT max(season) AS s FROM feat.role_type WHERE level = 'archetype'")[0]["s"]
    return {"cells": q("SELECT type_a, type_b, effect, se FROM feat.role_synergy WHERE side = %s ORDER BY type_a, type_b", (side,)),
            "meta": meta[0] if meta else None,
            "types": q("SELECT type_id, name FROM feat.role_type WHERE season = %s AND side = %s"
                       " AND level = 'archetype' ORDER BY type_id", (latest, side))}


@app.get("/api/roles/{season}/{side}")
def role_view(season: str, side: str) -> dict:
    """Everything the role explorer draws for one side: families, archetypes with
    their profiles, the cluster-view axes, and every shown player."""
    check_side(side)
    types = q("SELECT level, type_id, name, n_fit, profile FROM feat.role_type"
              " WHERE season = %s AND side = %s ORDER BY level, type_id", (season, side))
    if not types:
        raise HTTPException(404, f"no role model for {season}")
    axes = q("SELECT method, axis, name, high, low FROM feat.role_axis"
             " WHERE season = %s AND side = %s ORDER BY axis", (season, side))
    players = q(
        """
        SELECT r.player_id, s.name, s.team, s.minutes, r.in_fit, r.family_id, r.family_name,
               r.top_archetype_id, r.top_weight, r.style_label, r.weights,
               v.x, v.y, v.f1, v.f2, v.f3, v.l1, v.l2, v.l3
        FROM feat.player_role r
        JOIN feat.player_view v USING (season, player_id, side)
        JOIN feat.player_stats s USING (season, player_id)
        WHERE r.season = %s AND r.side = %s
        """, (season, side))
    return {
        "families": [t for t in types if t["level"] == "family"],
        "archetypes": [t for t in types if t["level"] == "archetype"],
        "axes": axes,
        "players": players,
    }


@app.get("/api/stats/{season}")
def stats(season: str) -> list[dict]:
    return q("SELECT player_id, minutes, stats FROM feat.player_stats WHERE season = %s", (season,))


@app.get("/api/career-top")
def career_top(by: str = "career", limit: int = 6) -> list[dict]:
    """Highest career or peak-season ratings (feat.player_career_rating), shaped like a player-list row for the home page cards."""
    if by not in ("career", "peak"):
        raise HTTPException(400, "by must be career or peak")
    return q(
        """
        SELECT c.player_id, s.name, s.team, o.style_label AS off_style, o.top_archetype_id AS off_top,
               c.{by} AS ovr, c.off_{by} AS off, c.def_{by} AS def
        FROM feat.player_career_rating c
        JOIN feat.player_stats s ON s.player_id = c.player_id AND s.season = 'career'
        LEFT JOIN feat.player_role o ON o.season = 'career' AND o.player_id = c.player_id AND o.side = 'offense'
        ORDER BY c.{by} DESC, c.career DESC LIMIT %s
        """.format(by=by), (min(limit, 50),))


# Hall of Fame row on the home page: picked by hand from honors (MVPs, Finals MVPs, titles, All-NBA) and career rating.
HALL_OF_FAME = [977, 2544, 201142, 201939, 203999, 202695]   # Kobe, LeBron, Durant, Curry, Jokic, Kawhi


@app.get("/api/hall-of-fame")
def hall_of_fame() -> list[dict]:
    rows = q(
        """
        SELECT c.player_id, s.name, s.team, o.style_label AS off_style, o.top_archetype_id AS off_top,
               c.career AS ovr, c.off_career AS off, c.def_career AS def,
               (SELECT count(*) FROM core.player_award a WHERE a.player_id = c.player_id AND a.award = 'NBA Champion') AS titles,
               (SELECT count(*) FROM core.player_award a WHERE a.player_id = c.player_id AND a.award = 'NBA Most Valuable Player') AS mvps,
               (SELECT count(*) FROM core.player_award a WHERE a.player_id = c.player_id AND a.award = 'NBA All-Star') AS all_stars
        FROM feat.player_career_rating c
        -- Career views only exist for players still active; a retired one (Kobe) falls back to his latest season.
        JOIN LATERAL (SELECT name, team FROM feat.player_stats WHERE player_id = c.player_id
                      ORDER BY (season = 'career') DESC, season DESC LIMIT 1) s ON true
        LEFT JOIN LATERAL (SELECT style_label, top_archetype_id FROM feat.player_role
                           WHERE player_id = c.player_id AND side = 'offense'
                           ORDER BY (season = 'career') DESC, season DESC LIMIT 1) o ON true
        WHERE c.player_id = ANY(%s)
        """, (HALL_OF_FAME,))
    return sorted(rows, key=lambda r: HALL_OF_FAME.index(r["player_id"]))


@app.get("/api/players/{season}")
def player_list(season: str) -> list[dict]:
    return q(
        """
        SELECT s.player_id, s.name, s.team, s.gp, s.minutes,
               (s.minutes >= %(min)s) AS in_fit,
               (s.stats ->> 'pts_36')::float AS pts_36, (s.stats ->> 'ts_pct')::float AS ts_pct,
               (s.stats ->> 'usg_pct')::float AS usg_pct,
               o.family_name AS off_family, o.style_label AS off_style, o.top_archetype_id AS off_top,
               d.family_name AS def_family, d.style_label AS def_style, d.top_archetype_id AS def_top,
               oa.name AS off_top_name, da.name AS def_top_name,
               rt.ovr, rt.off, rt.def, (rt.detail->'form'->>'adj_ovr')::float AS form_adj
        FROM feat.player_stats s
        LEFT JOIN feat.player_rating rt ON rt.season = s.season AND rt.player_id = s.player_id
        LEFT JOIN feat.player_role o ON o.season = s.season AND o.player_id = s.player_id AND o.side = 'offense'
        LEFT JOIN feat.player_role d ON d.season = s.season AND d.player_id = s.player_id AND d.side = 'defense'
        LEFT JOIN feat.role_type oa ON oa.season = s.season AND oa.side = 'offense' AND oa.level = 'archetype' AND oa.type_id = o.top_archetype_id
        LEFT JOIN feat.role_type da ON da.season = s.season AND da.side = 'defense' AND da.level = 'archetype' AND da.type_id = d.top_archetype_id
        WHERE s.season = %(season)s
        ORDER BY s.minutes DESC
        """, {"season": season, "min": roles.MIN_MINUTES})


def compare_season(season: str) -> str:
    """The season players are ranked against: this one, or while it is still early,
    the newest season before it with enough players at 500+ minutes."""
    rows = q(
        """
        SELECT season FROM feat.player_stats WHERE season <= %s AND season <> 'career' GROUP BY season
        HAVING count(*) FILTER (WHERE minutes >= %s) >= %s ORDER BY season DESC LIMIT 1
        """, (season, roles.MIN_MINUTES, MIN_QUALIFIED))
    return rows[0]["season"] if rows else season


@lru_cache(maxsize=8)
def league_table(season: str) -> pd.DataFrame:
    """Stat values of players with 500+ minutes, one row per player."""
    rows = q("SELECT player_id, stats FROM feat.player_stats WHERE season = %s AND minutes >= %s",
             (season, roles.MIN_MINUTES))
    return pd.DataFrame({r["player_id"]: r["stats"] for r in rows}).T.astype(float)


def archetype_names(season: str) -> dict[tuple[str, int], str]:
    rows = q("SELECT side, type_id, name FROM feat.role_type WHERE season = %s AND level = 'archetype'", (season,))
    return {(r["side"], r["type_id"]): r["name"] for r in rows}


@app.get("/api/players/{season}/{player_id}")
def player(season: str, player_id: int) -> dict:
    rows = q("SELECT player_id, name, team, gp, minutes, stats FROM feat.player_stats"
             " WHERE season = %s AND player_id = %s", (season, player_id))
    if not rows:
        raise HTTPException(404, "player not found")
    me = rows[0]
    versus = compare_season(season)
    league = league_table(versus)
    mean, sd = league.mean(), league.std()
    values = me["stats"]
    z = {k: float((v - mean[k]) / sd[k]) for k, v in values.items()
         if v is not None and k in mean and sd[k] > 0}
    pct = {k: float((league[k].dropna() <= values[k]).mean()) for k in HEADLINE
           if values.get(k) is not None and k in league}

    names = archetype_names(season)
    role_rows = q("SELECT * FROM feat.player_role WHERE season = %s AND player_id = %s", (season, player_id))
    # Season in progress: superpowers blend with last season by the same weight as the roles (blend.py).
    blended = next((r for r in role_rows if r["blend_weight"] is not None), None)
    if blended:
        prior = q("SELECT stats FROM feat.player_stats WHERE season = %s AND player_id = %s",
                  (blended["prior_season"], player_id))
        if prior:
            p_league = league_table(blended["prior_season"])
            p_mean, p_sd = p_league.mean(), p_league.std()
            w = blended["blend_weight"]
            z = {k: w * v + (1 - w) * float((prior[0]["stats"][k] - p_mean[k]) / p_sd[k]) if prior[0]["stats"].get(k) is not None
                 and k in p_mean and p_sd[k] > 0 else v for k, v in z.items()}
    sides = {}
    for r in role_rows:
        mix = sorted(({"id": int(a), "name": names.get((r["side"], int(a))), "weight": w}
                      for a, w in r["weights"].items()), key=lambda m: -m["weight"])
        peers = q(
            """
            SELECT r.player_id, s.name, s.team, r.style_label, r.weights
            FROM feat.player_role r JOIN feat.player_stats s USING (season, player_id)
            WHERE r.season = %s AND r.side = %s AND r.family_id = %s AND (r.in_fit OR r.blend_weight IS NOT NULL) AND r.player_id <> %s
            """, (season, r["side"], r["family_id"], player_id))
        for p in peers:
            dist = sum(abs(p["weights"].get(k, 0) - w) for k, w in r["weights"].items()) / 2
            p["similarity"] = round(1 - dist, 3)
            del p["weights"]
        sides[r["side"]] = {
            "family": r["family_name"], "style": r["style_label"], "top_weight": r["top_weight"],
            "in_fit": r["in_fit"], "mix": mix, "blend_weight": r["blend_weight"], "prior_season": r["prior_season"],
            "similar": sorted(peers, key=lambda p: -p["similarity"])[:5],
        }
    return {
        "player_id": me["player_id"], "name": me["name"], "team": me["team"], "gp": me["gp"],
        "minutes": me["minutes"], "in_fit": me["minutes"] >= roles.MIN_MINUTES,
        "stats": values, "percentiles": pct, "compare_season": versus, "roles": sides,
        "powers": powers.powers_for(z, values),
        "rating": rating_for(season, player_id),
        "career_rating": career_rating_for(player_id),
        "injury": injury_for(player_id),
        "shots": shot_zones.view({r["player_id"]: r for r in q(
            "SELECT player_id, offense, defense FROM live.shot_zones WHERE season = %s AND player_id IN (%s, %s)"
            " AND version = %s", (season, player_id, shot_zones.LEAGUE, shot_zones.VERSION))}),
    }


@lru_cache(maxsize=2)
def _injuries(bucket: int) -> dict[int, dict]:
    with pool.connection() as conn:
        return live.current_injuries(conn)


def injuries_now() -> dict[int, dict]:
    """player -> his entry in the injury lists as they are now (live.current_injuries), read once a minute."""
    return _injuries(int(time.time() // 60))


def injury_for(player_id: int) -> dict | None:
    entry = injuries_now().get(player_id)
    return {k: v for k, v in entry.items() if k not in ("player_id", "name", "team")} if entry else None


@app.get("/api/player/{player_id}/opportunity")
def player_opportunity(player_id: int, season: str):
    now = dt.datetime.now(live.EASTERN)
    rows = q("""SELECT team FROM live.player_game WHERE player_id=%s AND season=%s
                AND season_type=2 AND min>0 AND game_date<=%s ORDER BY game_date DESC LIMIT 1""",
             (player_id, season, now.date()))
    if not rows:
        return None
    team = rows[0]["team"]
    with pool.connection() as conn:
        roster = opportunity.load(conn, team, season, now.date()+dt.timedelta(days=1), now)
    profile = roster.profile(player_id)
    return dict(profile, team=team) if profile else None


@app.get("/api/opportunity/{away}/{home}")
def matchup_opportunity(away: str, home: str, date: dt.date, extra: str = ""):
    ids = {int(x) for x in extra.split(",") if x.isdecimal() and len(x)<=12}
    saved = q("""SELECT s.prediction,s.taken_at,g.tipoff FROM live.prediction_snapshot s
                 JOIN live.game g ON g.game_id=s.game_id AND g.home
                 WHERE s.home=%s AND s.away=%s AND s.game_date=%s""", (home,away,date))
    if saved:
        pred = saved[0]["prediction"]
        cutoff = min(saved[0]["taken_at"], saved[0]["tipoff"])
    else:
        cutoff = dt.datetime.now(live.EASTERN)
        if date < cutoff.date():
            raise HTTPException(404, "Missing pregame snapshot")
        pred = predict_game(away,home,date.isoformat())
    with pool.connection() as conn:
        return {team: opportunity.load(conn,team,pred["season"],date,cutoff).plan(
            [i for i in pred["injuries"] if i["team"] == team], ids) for team in (away,home)}


@app.get("/api/player/{player_id}/athleticism")
def player_athleticism(player_id: int, season: str) -> dict:
    with pool.connection() as conn:
        path = athleticism.series(conn, [player_id], season, dt.datetime.now(dt.timezone.utc))
    rows = q("""SELECT g.game_date,g.min,EXISTS (
        SELECT FROM live.prediction_snapshot p, jsonb_array_elements(p.injuries) i
        WHERE p.game_id=g.game_id AND i->>'player_id'=%s AND i->>'status'='Out') AS listed
        FROM live.player_game g WHERE g.player_id=%s AND g.season=%s AND g.season_type=2
        ORDER BY g.game_date DESC""", (str(player_id),player_id,season))
    return {"history": path.get(player_id, []),
            "recovery": athleticism.recovery([(r["game_date"],r["min"],r["listed"]) for r in rows])}


@app.get("/api/player/{player_id}/recent")
def player_recent(player_id: int, limit: int = 10) -> list[dict]:
    """His latest games, newest first, including games he sat out (dnp_reason set)."""
    return q("SELECT game_id, game_date, team, opp, home, team_score, opp_score, started, dnp_reason, min, pts, reb,"
             " ast, stl, blk, tov, fgm, fga, fg3m, fg3a, ftm, fta, plus_minus FROM live.player_game"
             " WHERE player_id = %s ORDER BY game_date DESC, game_id DESC LIMIT %s", (player_id, min(limit, 30)))


def rating_for(season: str, player_id: int) -> dict | None:
    rows = q("SELECT ovr, off, def, z, qualified, baseline_season, minutes, gp, detail, model_version FROM feat.player_rating"
             " WHERE season = %s AND player_id = %s", (season, player_id))
    return rows[0] if rows else None


def career_rating_for(player_id: int) -> dict | None:
    rows = q("SELECT peak, peak_from, peak_to, avg_ovr, career, off_career, off_peak, def_career, def_peak,"
             " seasons, qualified_seasons FROM feat.player_career_rating"
             " WHERE player_id = %s", (player_id,))
    return rows[0] if rows else None


@app.get("/api/rankings/seasons")
def ranking_seasons() -> list[str]:
    """Seasons with standings, newest first."""
    return [r["season"] for r in q("SELECT DISTINCT season FROM live.standing ORDER BY season DESC")]


# Per-game stat leaders. (key, sql-free definition): rate stats need makes to qualify, the rest games played.
LEADER_COUNT = {"pts": "pts", "reb": "reb", "ast": "ast", "stl": "stl", "blk": "blk", "fg3m": "fg3m"}
LEADER_PCT = {"fg_pct": ("fgm", "fga", 3.66), "fg3_pct": ("fg3m", "fg3a", 1.0), "ft_pct": ("ftm", "fta", 1.52)}
LEADER_SIZE = 25
STAT_COLS = ("gp", "pts", "reb", "ast", "stl", "blk", "fg3m", "fg3a", "fgm", "fga", "ftm", "fta")


def season_totals(season: str) -> list[dict]:
    """Regular-season totals per player. The season the daily cron is filling comes from live.player_game
    (fresher); finished seasons from feat.player_season_box."""
    live = q("SELECT 1 FROM live.player_game WHERE season = %s AND season_type = 2 LIMIT 1", (season,))
    if live:
        rows = q(
            """
            SELECT g.player_id, p.name, string_agg(DISTINCT g.team, '/') AS team, count(*) AS gp,
                   sum(pts) AS pts, sum(reb) AS reb, sum(ast) AS ast, sum(stl) AS stl, sum(blk) AS blk,
                   sum(fg3m) AS fg3m, sum(fg3a) AS fg3a, sum(fgm) AS fgm, sum(fga) AS fga, sum(ftm) AS ftm, sum(fta) AS fta
            FROM live.player_game g LEFT JOIN core.player p USING (player_id)
            WHERE g.season = %s AND g.season_type = 2 AND g.dnp_reason IS NULL GROUP BY g.player_id, p.name
            """, (season,))
        with pool.connection() as conn:
            return player_names.fill(conn, rows)   # core.player on the server has no rookies: never drop them for it
    if not q("SELECT to_regclass('feat.player_season_box') AS t")[0]["t"]:
        return []   # feat not pushed since the box totals were added
    return q("SELECT player_id, name, team, gp, pts, reb, ast, stl, blk, fg3m, fg3a, fgm, fga, ftm, fta"
             " FROM feat.player_season_box WHERE season = %s", (season,))


def stat_leaders(season: str, team_games: int) -> dict[str, list[dict]]:
    """Top players per category: averages need 70% of the team's games played, percentages enough makes."""
    rows = [r for r in season_totals(season) if r["gp"]]
    min_gp = -(-7 * team_games // 10)
    out: dict[str, list[dict]] = {}
    for key, col in LEADER_COUNT.items():
        pool = [(r[col] / r["gp"], r) for r in rows if r[col] is not None and r["gp"] >= min_gp]
        out[key] = pool
    for key, (made, att, per_game) in LEADER_PCT.items():
        out[key] = [(r[made] / r[att], r) for r in rows if r[att] and r[made] is not None and r[made] >= per_game * team_games]
    with_page = {r["player_id"] for r in q("SELECT DISTINCT player_id FROM feat.player_stats WHERE season <> 'career'")}
    return {key: [{"player_id": r["player_id"], "name": r["name"], "team": r["team"], "gp": r["gp"], "value": round(v, 4),
                   "page": r["player_id"] in with_page}
                  for v, r in sorted(pool, key=lambda x: -x[0])[:LEADER_SIZE]]
            for key, pool in out.items()}


@app.get("/api/rankings/{season}")
def rankings(season: str, limit: int = 50) -> dict:
    """Conference standings (live.standing, refreshed daily) and the top players by rating."""
    stand = q("SELECT team, conf, rank, wins, losses, win_pct, games_behind, home, road, conf_record, last10, streak,"
              " pts_for, pts_against, clincher, updated_at FROM live.standing WHERE season = %s ORDER BY conf, rank", (season,))
    if not stand:
        raise HTTPException(404, f"no standings for {season}")
    # While nobody has qualified yet (early season) the ratings are blends: rank everyone with a few games.
    qualified = q("SELECT 1 FROM feat.player_rating WHERE season = %s AND qualified LIMIT 1", (season,))
    players = q(
        """
        SELECT player_id, name, team, gp, minutes, ovr, off, def,
               (detail->'form'->>'adj_ovr')::float AS adj_ovr, (detail->'form'->>'adj_off')::float AS adj_off,
               (detail->'form'->>'adj_def')::float AS adj_def,
               EXISTS (SELECT 1 FROM feat.player_stats s WHERE s.player_id = r.player_id AND s.season <> 'career') AS page
        FROM feat.player_rating r
        WHERE r.season = %s AND (qualified OR (%s AND minutes >= 60)) ORDER BY ovr DESC, minutes DESC LIMIT %s
        """, (season, not qualified, min(limit, 200)))
    team_games = max(r["wins"] + r["losses"] for r in stand)
    return {"season": season, "updated_at": max(r["updated_at"] for r in stand), "team_games": team_games,
            "leaders": stat_leaders(season, team_games),
            "east": [r for r in stand if r["conf"] == "East"], "west": [r for r in stand if r["conf"] == "West"],
            "players": players, "players_early": not qualified}


@app.get("/api/team/{team}/{season}/tactics")
def team_tactics(team: str, season: str) -> dict | None:
    rows = q("SELECT profile FROM live.tactics WHERE season = %s AND team = %s AND player_id = 0",
             (season, team.upper()))
    return rows[0]["profile"] if rows else None


@app.get("/api/player/{player_id}/tactics")
def player_tactics(player_id: int, season: str) -> list[dict]:
    return [r["profile"] for r in q(
        "SELECT profile FROM live.tactics WHERE season = %s AND player_id = %s AND player_id > 0 ORDER BY team",
        (season, player_id))]


@app.get("/api/teams/{season}")
def team_view(season: str) -> dict:
    """Offensive systems and every team's rotation profile for one season."""
    styles = q("SELECT style_id, name, description, centroid FROM feat.team_style ORDER BY style_id")
    teams = q("SELECT p.team, p.style_id, p.defense_tag, p.off_mix, p.def_mix, p.off_z, p.avg_ovr, p.rotation_minutes,"
              " p.core, p.ovr, p.off, p.def, p.ortg, p.drtg, s.features AS system FROM feat.team_profile p"
              " LEFT JOIN feat.team_system s USING (season, team) WHERE p.season = %s ORDER BY p.ovr DESC NULLS LAST", (season,))
    if not teams:
        raise HTTPException(404, f"no team profiles for {season}")
    arch = q("SELECT DISTINCT side, type_id, name FROM feat.role_type WHERE level = 'archetype' ORDER BY side, type_id")
    return {"styles": styles, "teams": teams,
            "archetypes": {side: [r["name"] for r in arch if r["side"] == side] for side in SIDES}}


@app.get("/api/matchups")
def matchups() -> dict:
    """Offence x defence system matchups with team quality removed (matchup.py), or empty when not fitted yet."""
    if not q("SELECT to_regclass('feat.style_matchup') AS t")[0]["t"]:
        return {"cells": [], "meta": None, "styles": []}
    meta = q("SELECT model_version, seasons, n_games, p_value, season_corr, tau FROM feat.matchup_meta"
             " ORDER BY fitted_at DESC LIMIT 1")
    if not meta:
        return {"cells": [], "meta": None, "styles": []}
    cells = q("SELECT off_style, def_tag, raw_effect, effect, se, n, off_teams FROM feat.style_matchup"
              " WHERE model_version = %s ORDER BY off_style, def_tag", (meta[0]["model_version"],))
    styles = q("SELECT style_id, name FROM feat.team_style ORDER BY style_id")
    return {"cells": cells, "meta": meta[0], "styles": styles}


@app.get("/api/schedule")
def schedule(days: int = 3, back: int = 0) -> list[dict]:
    """Games from `back` days before today (US Eastern) through the next days - 1 days, one row per game, earliest
    tipoff first. Games still to play carry the model's home win probability (predict.py); a game that has tipped off
    (finished, running, or from an earlier day with the score not in yet) keeps the one it was snapshotted with."""
    return _schedule(dt.datetime.now(live.EASTERN).date(), days, back)


def _schedule(today: dt.date, days: int, back: int, spotlight: bool = False) -> list[dict]:
    start = today - dt.timedelta(days=min(max(back, 0), 3))
    games = q("SELECT game_id, game_date, tipoff, team AS home_team, opp AS away_team, season_type, completed,"
              " team_score AS home_score, opp_score AS away_score,"
              " EXISTS (SELECT 1 FROM live.prediction_snapshot s WHERE s.game_id = live.game.game_id) AS has_snapshot,"
              " (SELECT s.home_win FROM live.prediction_snapshot s WHERE s.game_id = live.game.game_id) AS snap_win"
              " FROM live.game"
              " WHERE home AND game_date >= %s AND game_date < %s ORDER BY tipoff, game_id",
              (start, today + dt.timedelta(days=min(max(days, 1), 7))))
    if not games:
        return []
    ovr = {r["team"]: r["ovr"] for r in q(featured.OVR_SQL)}
    by_id = {g["game_id"]: g for g in games}
    for g in games:
        g["ai"] = []
    for pick in q("SELECT game_id, model, winner, home_win_prob FROM live.ai_display_picks"
                  " WHERE game_id = ANY(%s) AND NOT abstained ORDER BY model", (list(by_id),)):
        by_id[pick["game_id"]]["ai"].append({
            "model": pick["model"], "name": ai_model.MODEL_NAMES.get(pick["model"], pick["model"]),
            "winner": pick["winner"], "home_win_prob": float(pick["home_win_prob"]),
        })
    for g in games:
        g["home_ovr"], g["away_ovr"] = ovr.get(g["home_team"]), ovr.get(g["away_team"])
    now = dt.datetime.now(dt.timezone.utc)
    if spotlight:
        for g in games:
            g["players"] = {}
        for row in q("SELECT game_id, prediction->'key_players' AS players FROM live.prediction_snapshot"
                     " WHERE game_id = ANY(%s)", (list(by_id),)):
            by_id[row["game_id"]]["players"] = row["players"] or {}
    for g in games:   # started or final: show the pre-game prediction, not a fresh one
        if (spotlight or g["completed"] or g["game_date"] < today or g["tipoff"] <= now) and g["snap_win"] is not None:
            g["home_win"] = g["snap_win"]
    todo = [g for g in games if not g["completed"] and "home_win" not in g]
    if spotlight:
        todo = [g for g in todo if g["tipoff"] > now]
    if not todo:
        return games
    try:
        with pool.connection() as conn:
            preds = game_model.predict_many(conn, [(g["away_team"], g["home_team"], g["game_date"]) for g in todo])
        for g, p in zip(todo, preds):
            g["home_win"] = p["home_win"]
            if spotlight:
                g["players"] = p["key_players"]
    except Exception:   # a missing rating must not take the schedule down
        pass
    return games


# Lock only the fixture, never the score. A new process can reconstruct the choice from snapshots.
_featured_lock: tuple[dt.date, str] | None = None


@lru_cache(maxsize=2)
def _featured(day: dt.date, bucket: int) -> dict | None:
    global _featured_lock
    games = _schedule(day, 1, 0, spotlight=True)
    if not games:
        return None
    history = featured.wins(q(featured.HISTORY_SQL, (day, day - dt.timedelta(days=45))))
    locked = _featured_lock
    game = featured.select(day, games, history, locked[1] if locked and locked[0] == day else None)
    if not game:
        return None
    if any(g["completed"] or g["tipoff"] <= dt.datetime.now(dt.timezone.utc) for g in games):
        _featured_lock = (day, game["game_id"])
    portraits = WEB_DIST / "portraits"
    if not portraits.is_dir():
        portraits = WEB_DIST.parent / "public" / "portraits"
    stars = {team: featured.spotlight_player(players, portraits)
             for team, players in game["players"].items()}
    return {**game, "stars": stars}


@app.get("/api/featured-game")
def featured_game() -> dict | None:
    return _featured(dt.datetime.now(live.EASTERN).date(), int(time.time() // 600))


def _benchmarks(games: list[dict]) -> None:
    """Mark each finished game (season, game_date, home, away, winner) with how the benchmarks fared: home_pick_ok for
    always the home team, rank_pick_ok for the team higher in the standings (win% in regular-season games played
    before that day, home team on a tie)."""
    played: dict[tuple[str, str], list[tuple]] = {}
    for r in q("SELECT season, team, game_date, team_score > opp_score AS won FROM live.game"
               " WHERE completed AND season_type = 2 AND team_score IS NOT NULL AND season = ANY(%s)",
               (list({g["season"] for g in games}),)):
        played.setdefault((r["season"], r["team"]), []).append((r["game_date"], r["won"]))

    def win_pct(season: str, team: str, day) -> float:
        prior = [w for d, w in played.get((season, team), []) if d < day]
        return sum(prior) / len(prior) if prior else 0.5

    for g in games:
        g["home_pick_ok"] = g["winner"] == g["home"]
        g["rank_home"] = (win_pct(g["season"], g["home"], g["game_date"])
                          >= win_pct(g["season"], g["away"], g["game_date"]))
        g["rank_pick_ok"] = g["home_pick_ok"] == g["rank_home"]


@app.get("/api/record")
def record() -> dict:
    """How the stored predictions (live.prediction_snapshot, the last hourly snapshot before tipoff) fared against the final scores."""
    games = q("SELECT s.game_id, s.game_date, s.season, s.away, s.home, s.margin, s.home_win,"
              " g.team_score AS home_score, g.opp_score AS away_score FROM live.prediction_snapshot s"
              " JOIN live.game g ON g.game_id = s.game_id AND g.home AND g.completed AND g.team_score IS NOT NULL")
    for g in games:
        g["home_win"] = float(g["home_win"])
        g["pick"] = g["home"] if g["home_win"] >= 0.5 else g["away"]
        g["pick_win"] = max(g["home_win"], 1 - g["home_win"])
        g["winner"] = g["home"] if g["home_score"] > g["away_score"] else g["away"]
        g["correct"] = g["pick"] == g["winner"]
    games.sort(key=lambda g: (g["game_date"], g["game_id"]), reverse=True)

    _benchmarks(games)

    def stats(rows: list[dict]) -> dict:
        n = len(rows)
        return {"games": n, "correct": sum(g["correct"] for g in rows),
                "home_correct": sum(g["home_pick_ok"] for g in rows), "rank_correct": sum(g["rank_pick_ok"] for g in rows),
                "brier": round(sum((g["home_win"] - (g["winner"] == g["home"])) ** 2 for g in rows) / n, 4) if n else None}

    recent = dt.datetime.now(live.EASTERN).date() - dt.timedelta(days=7)
    bins = []
    for lo, hi in ((0.5, 0.6), (0.6, 0.7), (0.7, 0.8), (0.8, 1.01)):
        part = [g for g in games if lo <= g["pick_win"] < hi]
        bins.append({"lo": lo, "hi": min(hi, 1.0), "games": len(part),
                     "predicted": round(sum(g["pick_win"] for g in part) / len(part), 3) if part else None,
                     "actual": round(sum(g["correct"] for g in part) / len(part), 3) if part else None})
    return {"all": stats(games), "last7": stats([g for g in games if g["game_date"] > recent]),
            "calibration": bins, "games": games}


# ---------------------------------------------------------------- AI arena (ai_arena.py)

def _latest_scored_picks(rows):
    """One grading entry per model/game. Infrastructure failures are not submissions."""
    latest = {}
    for row in rows:
        if row["abstained"] and not ai_model.model_fault(row["error"]):
            continue
        key = row["game_id"], row["model"]
        if key not in latest or row["predicted_at"] > latest[key]["predicted_at"]:
            latest[key] = row
    return latest.values()


@app.get("/api/ai-arena")
def ai_arena_board(common: bool = False, full: bool = False) -> dict:
    """Leaderboard of the language models' picks against the final scores, over the season and the last 7 days, with
    Hoopedia's own model, always-home, the standings pick and the AI consensus (the models' average probability) on
    the same games. Each board's "ranking" is the leaderboard itself (arena_rank.py)."""
    today = dt.datetime.now(live.EASTERN).date()
    picks = q("SELECT p.game_id, p.model, p.winner, p.home_win_prob, p.abstained, p.error, p.predicted_at, g.season, g.game_date,"
              " g.team AS home, g.opp AS away, g.team_score AS home_score, g.opp_score AS away_score, g.completed"
              " FROM live.ai_all_picks p JOIN live.game g ON g.game_id = p.game_id AND g.home"
              " WHERE (g.completed AND g.team_score <> g.opp_score)"
              " OR (%s AND NOT g.completed AND g.tipoff <= now() AND g.game_date BETWEEN %s AND %s)",
              (full and not common, today - dt.timedelta(days=2), today))
    games: dict[str, dict] = {}
    for p in _latest_scored_picks(picks):
        g = games.setdefault(p["game_id"], {k: p[k] for k in ("game_id", "season", "game_date", "home", "away",
                                                               "home_score", "away_score")} | {"picks": {}})
        g["winner"] = (g["home"] if g["home_score"] > g["away_score"] else g["away"]) if p["completed"] else None
        # Hit rate goes by the team the model named, the Brier score by the probability it gave.
        g["picks"][p["model"]] = None if p["abstained"] else (p["winner"] == g["home"], float(p["home_win_prob"]))
    hoop = {r["game_id"]: float(r["home_win"]) for r in q(
        "SELECT game_id, home_win FROM live.prediction_snapshot WHERE game_id = ANY(%s)", (list(games),))}
    rows = sorted(games.values(), key=lambda g: (g["game_date"], g["game_id"]), reverse=True)
    _benchmarks(rows)
    season = max((g["season"] for g in rows), default=None)
    # Keep ungraded picks outside official totals. The browser can match a public
    # ESPN final while the scheduled database import is delayed.
    pending = [g for g in rows if g["winner"] is None and g["season"] == season]
    rows = [g for g in rows if g["winner"] is not None]
    recent = dt.datetime.now(live.EASTERN).date() - dt.timedelta(days=7)
    windows = {"season": [g for g in rows if g["season"] == season], "last7": [g for g in rows if g["game_date"] > recent]}
    models = ai_model.MODELS

    # The unified record can compare shared games or all submissions this season.
    # Explicit abstentions stay in the sample, missing submissions do not.
    if full:
        rows = windows["season"]
        windows["last7"] = [g for g in rows if g["game_date"] > recent]
    if common:
        ids = {m.id for m in models}
        rows = [g for g in windows["season"] if g["game_id"] in hoop and ids <= g["picks"].keys()]
        for g in rows:
            g["picks"] = {k: v for k, v in g["picks"].items() if k in ids}
        rows = [g for g in rows if any(g["picks"].values())]
        windows = {"season": rows, "last7": [g for g in rows if g["game_date"] > recent]}

    def board(gs: list[dict]) -> dict:
        won = lambda g: g["winner"] == g["home"]
        lines = {m.id: arena_rank.line([(*(g["picks"][m.id] or (None, None)), won(g)) for g in gs if m.id in g["picks"]])
                 for m in models}
        cons = []
        for g in gs:
            ps = [v[1] for v in g["picks"].values() if v is not None]
            if ps:
                p = sum(ps) / len(ps)
                cons.append((p >= 0.5, p, won(g)))
        return {"ranking": arena_rank.rank(gs, [m.id for m in models], hoop),
                "models": lines, "consensus": arena_rank.line(cons),
                "hoopedia": arena_rank.line([(hoop[g["game_id"]] >= 0.5, hoop[g["game_id"]], won(g)) for g in gs if g["game_id"] in hoop]),
                "home": arena_rank.line([(True, None, won(g)) for g in gs], brier=False),
                "standings": arena_rank.line([(g["rank_pick_ok"] == won(g), None, won(g)) for g in gs], brier=False)}

    spend = q("SELECT (predicted_at AT TIME ZONE 'America/New_York')::date AS day, sum(cost_usd)::float AS usd"
              " FROM live.ai_all_picks GROUP BY 1 ORDER BY 1 DESC LIMIT 7")
    def public_game(g: dict) -> dict:
        return {k: g[k] for k in ("game_id", "game_date", "home", "away", "home_score", "away_score", "winner", "rank_home")} | {
            "picks": {m: (None if v is None else {"home": v[0], "prob": v[1]}) for m, v in g["picks"].items()},
            "hoopedia": hoop.get(g["game_id"])}

    return {"season": season, "models": [{"id": m.id, "name": m.name} for m in models],
            "boards": {k: board(v) for k, v in windows.items()}, "spend": spend,
            "pending": [public_game(g) for g in pending],
            "games": [public_game(g) for g in (rows if common or full else rows[:60])]}


@lru_cache(maxsize=2)
def _prediction_summary(bucket: int) -> dict:
    """Reuse the record page's scoring without shipping individual games to the home page."""
    stats = record()
    arena = ai_arena_board(full=True)
    return {"all": stats["all"], "last7": stats["last7"],
            "models": arena["models"], "boards": arena["boards"], "pending": arena["pending"]}


@app.get("/api/prediction-summary")
def prediction_summary() -> dict:
    return _prediction_summary(int(time.time() // 60))


@app.get("/api/ai-arena/game/{game_id}")
def ai_arena_game(game_id: str) -> dict:
    # attempts 0: no news since the early round, so that pick stands (ai_arena.keep_early)
    fields = "model,winner,home_win_prob,reason,abstained,error,predicted_at,prompt_version,attempts=0 AS kept"
    picks = q(f"SELECT {fields} FROM live.ai_all_picks WHERE game_id=%s AND prompt_version ~ '-(early|final)$'",
              (game_id,))
    order = {m.id: i for i,m in enumerate(ai_model.MODELS)}
    def group(rows):
        rows = [p for p in rows if not p["abstained"] or ai_model.model_fault(p["error"])]
        for p in rows:
            p.pop("error",None)
        rows.sort(key=lambda p: order.get(p["model"],99))
        for p in rows:
            p["name"] = ai_model.MODEL_NAMES.get(p["model"],p["model"])
        ps = [p["home_win_prob"] for p in rows if not p["abstained"]]
        return dict(picks=rows,consensus=round(sum(ps)/len(ps),3) if ps else None)
    if not picks:
        return dict(game_id=game_id, **group(q(f"SELECT {fields} FROM live.ai_display_picks WHERE game_id=%s",(game_id,))))
    rounds = {stage: group([p for p in picks if p["prompt_version"].endswith("-"+stage)])
              for stage in ("early","final")}
    current = "final" if rounds["final"]["picks"] else "early"
    return dict(game_id=game_id,current=current,rounds=rounds,**rounds[current])


@lru_cache(maxsize=64)
def _ai_model_page(model_slug: str, bucket: int) -> dict:
    m = ai_models.BY_SLUG[model_slug]
    arena = _arena_full(bucket)
    season = arena["season"]
    # A pick without a recorded price (cost 0) would pull the average down, so only the paid ones are averaged.
    costs = q("SELECT p.model, sum(p.cost_usd)::float AS usd, count(*) FILTER (WHERE p.cost_usd > 0) AS paid,"
              " sum(p.prompt_tokens) AS tokens_in, sum(p.completion_tokens) AS tokens_out,"
              " (min(p.predicted_at) AT TIME ZONE 'America/New_York')::date AS since"
              " FROM live.ai_all_picks p JOIN live.game g ON g.game_id = p.game_id AND g.home"
              " WHERE %s::text IS NULL OR g.season = %s GROUP BY p.model", (season, season))
    picks = q("SELECT p.game_id, substring(p.prompt_version FROM '-(early|final)$') AS stage, p.winner, p.home_win_prob,"
              " p.reason, p.abstained FROM live.ai_all_picks p JOIN live.game g ON g.game_id = p.game_id AND g.home"
              " WHERE p.model = %s AND (%s::text IS NULL OR g.season = %s) ORDER BY p.predicted_at", (m.id, season, season))
    out = ai_models.build(m, arena, costs, picks)
    latest = {p["game_id"]: p for p in picks if not p["abstained"]}
    out["upcoming"] = [{**{k: g[k] for k in ("game_id", "game_date", "tipoff", "home", "away")},
                        "pick": latest[g["game_id"]]["winner"],
                        "prob": latest[g["game_id"]]["home_win_prob"] if latest[g["game_id"]]["winner"] == g["home"]
                        else 1 - latest[g["game_id"]]["home_win_prob"],
                        "reason": latest[g["game_id"]]["reason"]}
                       for g in q("SELECT game_id, game_date, tipoff, team AS home, opp AS away FROM live.game"
                                  " WHERE home AND NOT completed AND tipoff > now() AND game_id = ANY(%s) ORDER BY tipoff",
                                  (list(latest),))]
    return out


@lru_cache(maxsize=2)
def _arena_full(bucket: int) -> dict:
    return ai_arena_board(full=True)


@app.get("/api/ai-model/{model_slug}")
def ai_model_page(model_slug: str) -> dict:
    """One AI model: profile, cost, results and a look back at its picks (ai_models.py)."""
    if model_slug not in ai_models.BY_SLUG:
        raise HTTPException(404, "unknown model")
    return _ai_model_page(model_slug, int(time.time() // 60))


def _tipoff(home: str, away: str, day) -> str | None:
    rows = q("SELECT tipoff FROM live.game WHERE home AND team = %s AND opp = %s AND game_date = %s", (home, away, day))
    return rows[0]["tipoff"].isoformat() if rows else None


@app.get("/api/recent/{away}/{home}")
def recent_form(away: str, home: str, date: dt.date, players: str = "") -> dict:
    """Both teams' last results, their meetings this season and the given players' last box scores, all from before
    `date` (recent.py)."""
    ids = [int(x) for x in players.split(",") if x.isdecimal() and len(x) <= 12][:20]
    season = q("SELECT season FROM live.game WHERE team = %s AND game_date <= %s ORDER BY game_date DESC LIMIT 1", (home, date))
    with pool.connection() as conn:
        return recent.load(conn, away, home, season[0]["season"] if season else default_season(), date, ids)


@lru_cache(maxsize=256)
def _review(game_id: str, bucket: int) -> dict | None:
    with pool.connection() as conn:
        return review.load(conn, game_id)


@app.get("/api/review/{game_id}")
def game_review(game_id: str) -> dict | None:
    """How a finished game compared with its locked prediction (review.py); null until the final score is stored."""
    return _review(game_id, int(time.time() // 120))


def _saved(row: dict) -> dict:
    p = row["prediction"]
    return {**p, "game_id": row["game_id"], "snapshot_at": row["taken_at"].isoformat(),
            "tipoff": _tipoff(p["home"], p["away"], p["date"])}


@app.get("/api/predict/game/{game_id}")
def predict_saved(game_id: str) -> dict:
    """The stored prediction of one game (live.prediction_snapshot) by its game id."""
    rows = q("SELECT game_id, prediction, taken_at FROM live.prediction_snapshot WHERE game_id = %s", (game_id,))
    if not rows:
        raise HTTPException(404, f"no stored prediction for game {game_id}")
    return _saved(rows[0])


@app.get("/api/compare/{away}/{home}")
def compare_teams(away: str, home: str, date: str | None = None) -> dict:
    """Rotation height / age on the game day and the home / road scoring splits of the two teams (compare.py)."""
    try:
        day = dt.date.fromisoformat(date) if date else dt.datetime.now(live.EASTERN).date()
    except ValueError:
        raise HTTPException(400, "date must be YYYY-MM-DD")
    with pool.connection() as conn:
        return compare_model.compare(conn, away.upper(), home.upper(), day)


@app.get("/api/predict/{away}/{home}")
def predict_game(away: str, home: str, date: str | None = None) -> dict:
    """Margin and win probability for one game (predict.py); date = game day, default today (US Eastern)."""
    try:
        day = dt.date.fromisoformat(date) if date else dt.datetime.now(live.EASTERN).date()
    except ValueError:
        raise HTTPException(400, "date must be YYYY-MM-DD")
    away, home = away.upper(), home.upper()
    # A game with a stored snapshot (live.prediction_snapshot) is read back, not recomputed: a finished game keeps the
    # prediction it was made with (locked at tipoff), an upcoming one the latest hourly snapshot.
    saved = q("SELECT game_id, prediction, taken_at FROM live.prediction_snapshot"
              " WHERE home = %s AND away = %s AND game_date = %s", (home, away, day))
    if saved:
        return _saved(saved[0])
    with pool.connection() as conn:
        try:
            return {**game_model.predict(conn, away, home, day), "tipoff": _tipoff(home, away, day)}
        except KeyError:
            raise HTTPException(404, f"no rating for {away} or {home}")


@app.get("/api/team/{team}/honors")
def team_honors(team: str) -> dict:
    """Championships (with the Finals opponent), conference and division titles, retired numbers and Hall of Famers."""
    out: dict = {k: [] for k in ("champion", "conference", "division", "retired", "hof")}
    for r in q("SELECT kind, year, opponent, player_id, player, jersey, seasons FROM core.team_honor WHERE team = %s"
               " ORDER BY year DESC, player", (team.upper(),)):
        out[r.pop("kind")].append(r)
    return out


@app.get("/api/team/{team}/seasons")
def team_season_list(team: str) -> list[str]:
    """Seasons this team has a profile for, newest first."""
    return [r["season"] for r in q("SELECT season FROM feat.team_profile WHERE team = %s ORDER BY season DESC", (team.upper(),))]


@app.get("/api/team/{team}/{season}")
def team_page(team: str, season: str) -> dict:
    """One team's season: rating and systems, record, roster with ratings and per-game stats, and every game
    (played and still to play). Roster = players who finished the season with the team."""
    team = team.upper()
    prof = q("SELECT p.style_id, p.defense_tag, p.off_mix, p.def_mix, p.ovr, p.off, p.def, p.ortg, p.drtg, p.core,"
             " st.name AS style_name FROM feat.team_profile p LEFT JOIN feat.team_style st USING (style_id)"
             " WHERE p.season = %s AND p.team = %s", (season, team))
    if not prof:
        raise HTTPException(404, f"no profile for {team} {season}")
    standing = q("SELECT conf, rank, wins, losses, win_pct, games_behind, home, road, conf_record, last10, streak,"
                 " pts_for, pts_against, clincher FROM live.standing WHERE season = %s AND team = %s", (season, team))
    # Everyone who played for the team that season, however few minutes: this season's games come per team
    # stint from live.player_game; finished seasons from the season box, which lists a traded player under
    # the team he finished with. Ratings and roles join in where the player has them.
    if q("SELECT 1 FROM live.player_game WHERE season = %s AND season_type = 2 LIMIT 1", (season,)):
        played = q("SELECT g.player_id, p.name, count(*) AS gp, sum(g.min) AS min, sum(g.pts) AS pts, sum(g.reb) AS reb, sum(g.ast) AS ast"
                   " FROM live.player_game g LEFT JOIN core.player p USING (player_id)"
                   " WHERE g.season = %s AND g.team = %s AND g.season_type = 2 AND g.dnp_reason IS NULL"
                   " GROUP BY g.player_id, p.name", (season, team))
    elif q("SELECT to_regclass('feat.player_season_box') AS t")[0]["t"]:
        played = q("SELECT player_id, name, gp, min, pts, reb, ast FROM feat.player_season_box WHERE season = %s AND team = %s",
                   (season, team))
    else:
        played = []
    totals = {r["player_id"]: r for r in played}
    ids = set(totals) | {r["player_id"] for r in q("SELECT player_id FROM feat.player_stats WHERE season = %s AND team = %s", (season, team))}
    roster = q(
        """
        SELECT u.player_id,
               coalesce(s.name, p.name, (SELECT name FROM feat.player_stats WHERE player_id = u.player_id LIMIT 1)) AS name,
               s.team AS final_team, s.minutes, s.gp, (s.stats ->> 'ts_pct')::float AS ts_pct, (s.stats ->> 'pts_36')::float AS pts_36,
               o.style_label AS off_style, d.style_label AS def_style, rt.ovr, rt.off, rt.def,
               (rt.detail->'form'->>'adj_ovr')::float AS form_adj
        FROM unnest(%(ids)s::bigint[]) AS u(player_id)
        LEFT JOIN core.player p ON p.player_id = u.player_id
        LEFT JOIN feat.player_stats s ON s.season = %(season)s AND s.player_id = u.player_id
        LEFT JOIN feat.player_rating rt ON rt.season = %(season)s AND rt.player_id = u.player_id
        LEFT JOIN feat.player_role o ON o.season = %(season)s AND o.player_id = u.player_id AND o.side = 'offense'
        LEFT JOIN feat.player_role d ON d.season = %(season)s AND d.player_id = u.player_id AND d.side = 'defense'
        """, {"season": season, "ids": list(ids)})
    if any(not r["name"] for r in roster):
        with pool.connection() as conn:
            player_names.fill(conn, roster)   # still None if no table names him: the pages say "unknown player", never his id
    for r in roster:
        t = totals.get(r["player_id"])
        if t:   # his games with this team
            r["gp"], r["minutes"] = t["gp"], float(t["min"] or 0)
        final = r.pop("final_team")
        r["departed"] = final is not None and final != team   # traded away after playing for this team
        gp = r["gp"] or 0
        for k in ("pts", "reb", "ast"):
            r[k] = round(t[k] / gp, 1) if t and gp and t[k] is not None else None
    roster.sort(key=lambda r: -(r["minutes"] or 0))
    # The injury lists are a snapshot of today, so they only mean something for the season in progress.
    hurt, weights = {}, {}
    if season == default_season() and roster:
        hurt = injuries_now()
        with pool.connection() as conn:
            weights = team_model.injury_availability(conn)
    for r in roster:
        h = hurt.get(r["player_id"])
        r["injury"] = {k: h.get(k) for k in ("status", "body_part", "detail", "side", "return_date", "short_comment",
                                             "reason", "game")} if h else None
        # How much he counts toward the team's rating and rotation (teams.py, by ESPN's list); 1 = fully.
        r["avail"] = round(weights.get(r["player_id"], 1.0), 2)
    games = q("SELECT game_id, season_type, opp, home, tipoff, game_date, completed, team_score, opp_score"
              " FROM live.game WHERE season = %s AND team = %s ORDER BY tipoff", (season, team))
    return {"team": team, "season": season, "profile": prof[0], "standing": standing[0] if standing else None,
            "roster": roster, "games": games, "seasons": team_season_list(team)}


# "Up" taps are anonymous, so abuse is limited per client: at most UP_LIMIT taps per UP_WINDOW seconds.
# Kept in memory (per process), which is enough to stop a script hammering the counter.
UP_LIMIT, UP_WINDOW = 10, 10.0
_up_taps: dict[str, deque] = defaultdict(deque)


def client_ip(request: Request) -> str:
    # Behind the platform proxy the last X-Forwarded-For entry is the one it added.
    forwarded = request.headers.get("x-forwarded-for")
    return forwarded.split(",")[-1].strip() if forwarded else (request.client.host if request.client else "?")


@app.get("/api/player/{player_id}/up")
def player_up(player_id: int) -> dict:
    rows = q("SELECT ups FROM live.player_up WHERE player_id = %s", (player_id,))
    return {"ups": rows[0]["ups"] if rows else 0}


@app.post("/api/player/{player_id}/up")
def player_up_add(player_id: int, request: Request) -> dict:
    now = time.monotonic()
    taps = _up_taps[client_ip(request)]
    while taps and now - taps[0] > UP_WINDOW:
        taps.popleft()
    if len(taps) >= UP_LIMIT:
        raise HTTPException(429, "too many cheers, slow down", headers={"Retry-After": str(int(UP_WINDOW))})
    if not q("SELECT 1 FROM feat.player_stats WHERE player_id = %s LIMIT 1", (player_id,)):
        raise HTTPException(404, "player not found")
    taps.append(now)
    if len(_up_taps) > 10_000:  # forget clients with no recent taps
        for ip in [k for k, v in _up_taps.items() if not v or now - v[-1] > UP_WINDOW]:
            del _up_taps[ip]
    rows = q("INSERT INTO live.player_up AS u (player_id, ups) VALUES (%s, 1)"
             " ON CONFLICT (player_id) DO UPDATE SET ups = u.ups + 1 RETURNING ups", (player_id,))
    return {"ups": rows[0]["ups"]}


# Web push (push.py). A subscription is anonymous: its endpoint is the secret that lets a device change or end it.
PUSH_LIMIT, PUSH_WINDOW = 20, 60.0
_push_calls: dict[str, deque] = defaultdict(deque)


class PushKeys(BaseModel):
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)


class PushSubscription(BaseModel):
    endpoint: str = Field(max_length=2000)
    keys: PushKeys
    language: str = "en"


class PushEndpoint(BaseModel):
    endpoint: str = Field(max_length=2000)


def push_rate_limit(request: Request) -> None:
    now = time.monotonic()
    calls = _push_calls[client_ip(request)]
    while calls and now - calls[0] > PUSH_WINDOW:
        calls.popleft()
    if len(calls) >= PUSH_LIMIT:
        raise HTTPException(429, "too many requests, slow down", headers={"Retry-After": str(int(PUSH_WINDOW))})
    calls.append(now)
    if len(_push_calls) > 10_000:
        for ip in [k for k, v in _push_calls.items() if not v or now - v[-1] > PUSH_WINDOW]:
            del _push_calls[ip]


@app.get("/api/push/vapid-public-key")
def push_public_key() -> dict:
    """The key browsers subscribe with; null when push is not set up, and the page then offers no button."""
    return {"public_key": push.public_key()}


@app.post("/api/push/subscribe")
def push_subscribe(sub: PushSubscription, request: Request) -> dict:
    push_rate_limit(request)
    if not push.public_key():
        raise HTTPException(503, "push notifications are not set up")
    if not push.valid_endpoint(sub.endpoint) or not push.valid_keys(sub.keys.p256dh, sub.keys.auth):
        raise HTTPException(422, "not a browser push subscription")
    if sub.language not in ("en", "zh"):
        raise HTTPException(422, "unknown language")
    rows = q("INSERT INTO live.push_subscriptions (endpoint, p256dh, auth, language) VALUES (%s, %s, %s, %s)"
             " ON CONFLICT (endpoint) DO UPDATE SET p256dh = excluded.p256dh, auth = excluded.auth,"
             " language = excluded.language, failure_count = 0 RETURNING language",
             (sub.endpoint, sub.keys.p256dh, sub.keys.auth, sub.language))
    return rows[0]


@app.post("/api/push/unsubscribe")
def push_unsubscribe(sub: PushEndpoint, request: Request) -> dict:
    push_rate_limit(request)
    return {"removed": len(q("DELETE FROM live.push_subscriptions WHERE endpoint = %s RETURNING id", (sub.endpoint,)))}


@app.get("/api/privacy")
def privacy_policy(lang: str = "en") -> dict:
    """The privacy policy's text for the app; the server-rendered /privacy shows the same (privacy.py)."""
    return privacy.policy(lang)


@app.get("/api/tactics")
def tactics(lang: str = "en") -> dict:
    """The Tactics Lab's text and diagrams (playbook.py); the server-rendered /tactics pages show the same."""
    return playbook.book("zh" if lang == "zh" else "en")


@lru_cache(maxsize=2)
def _tactic_fits(hour: int) -> dict:
    season = compare_season(default_season())
    rows = q("SELECT s.player_id, s.name, s.gp, s.minutes, s.stats, r.off, r.def FROM feat.player_stats s"
             " JOIN feat.player_rating r ON r.season = s.season AND r.player_id = s.player_id"
             " WHERE s.season = %s AND s.minutes >= %s", (season, roles.MIN_MINUTES))
    return {"season": season, "fits": playbook.fits(rows)}


@app.get("/api/tactics/fits")
def tactic_fits() -> dict:
    """The players who come closest to what each position of each tactic needs, by this season's numbers."""
    return _tactic_fits(int(time.time() // 3600))


@app.get("/api/player/{player_id}/seasons")
def player_seasons(player_id: int) -> list[str]:
    """Seasons this player has style and role data for, newest first."""
    return [r["season"] for r in q("SELECT season FROM feat.player_stats WHERE player_id = %s AND season <> 'career'"
                                   " ORDER BY season DESC", (player_id,))]


@app.get("/api/player/{player_id}/honors")
def player_honors(player_id: int) -> list[dict]:
    """His awards, one entry per award (and All-NBA / All-Defensive / All-Rookie team number) with every season."""
    rows = q("SELECT award, team_number AS team, count(*) AS n, array_agg(season ORDER BY season) AS seasons"
             " FROM core.player_award WHERE player_id = %s GROUP BY award, team_number ORDER BY award, team_number", (player_id,))
    return [{**r, "seasons": [s for s in r["seasons"] if s]} for r in rows]


@app.get("/api/player/{player_id}/career")
def player_career(player_id: int) -> dict:
    """Box-score totals for every season of his career plus career totals, regular season
    and playoffs. A traded player's season shows his combined line, with the teams listed."""
    players = q("SELECT name, first_season, last_season FROM core.player WHERE player_id = %s", (player_id,))
    rows = q("SELECT * FROM core.player_season WHERE player_id = %s ORDER BY season, season_type, team", (player_id,))
    ovr = {r["season"]: r for r in q("SELECT season, ovr, off, def, qualified FROM feat.player_rating WHERE player_id = %s",
                                     (player_id,))}
    out: dict = {"player": players[0] if players else None, "regular": [], "playoffs": [], "career": {},
                 "rating": career_rating_for(player_id)}
    for stype in ("regular", "playoffs"):
        by_season: dict[str, list[dict]] = {}
        for r in rows:
            if r["season_type"] == stype:
                by_season.setdefault(r["season"], []).append(r)
        for season, stints in by_season.items():
            line = next((r for r in stints if r["team"] == "TOT"), stints[0])
            teams = [r["team"] for r in stints if r["team"] != "TOT"]
            out[stype].append({**{k: v for k, v in line.items() if k not in ("player_id", "season_type", "team_id")},
                               "team": "/".join(teams) or line["team"],
                               **{k: ovr[season][k] if stype == "regular" and season in ovr else None
                                  for k in ("ovr", "off", "def")},
                               "ovr_qualified": ovr[season]["qualified"] if stype == "regular" and season in ovr else None})
    for r in q("SELECT * FROM core.player_career WHERE player_id = %s", (player_id,)):
        out["career"][r["season_type"]] = {k: v for k, v in r.items() if k not in ("player_id", "season_type")}
    career.freshen(out, q(career.SQL, (player_id,)))
    for line in out["regular"]:   # a season only the live games have
        if "ovr" not in line:
            r = ovr.get(line["season"], {})
            line.update(ovr=r.get("ovr"), off=r.get("off"), ovr_qualified=r.get("qualified"), **{"def": r.get("def")})
    return out


def site_base(request: Request) -> str:
    """Absolute site origin for canonical URLs: BALLSTATS_SITE_URL, else the request's own."""
    return config.SITE_URL or str(request.base_url).rstrip("/")


def default_season() -> str:
    """The newest season, even while in progress: its numbers blend with last season (blend.py)."""
    return seasons()[0]["season"]


def with_image(page: seo.Page, image: str) -> seo.Page:
    """Use a built asset as the page's share image, when it exists (only some players have a portrait)."""
    if (WEB_DIST / image.lstrip("/")).is_file():
        page.image = image
    return page


def page_for(path: str, params: dict, lang: str) -> seo.Page:
    """The SEO page for a client-side route; unknown routes and players get a 404."""
    explicit = params.get("season")
    known = {r["season"] for r in seasons()}
    if explicit and explicit not in known and not (path == "/roles" and explicit == "career") and path != "/rankings":
        return seo.not_found(lang, path)
    season = explicit or default_season()
    if path == "/":
        games, rec = [], None
        try:   # today's games and the record are a bonus on the home page; never let them take it down
            games = _schedule(dt.datetime.now(live.EASTERN).date(), 1, 0)
            rec = _prediction_summary(int(time.time() // 60))["all"]
        except Exception:
            pass
        return seo.home(lang, season, player_list(season), games, rec)
    if path == "/privacy":
        return seo.privacy_page(lang)
    if path == "/roles":
        return seo.roles_lab(lang, explicit)
    if path == "/tactics":
        return seo.tactics(lang, playbook.book(lang))
    if path == f"/tactics/{playbook.COUNTERS}":
        return seo.tactic_counters(lang, playbook.book(lang))
    if m := re.fullmatch(r"/tactics/([a-z0-9-]+)", path):
        if m.group(1) not in playbook.BY_ID:
            return seo.not_found(lang, path)
        try:
            found = tactic_fits()
        except Exception:
            log.exception("No player fits for %s", path)
            found = {"season": None, "fits": {}}
        return seo.tactic(lang, m.group(1), playbook.book(lang), found["season"], found["fits"].get(m.group(1)))
    if path == "/players":
        return seo.roster(lang, season, player_list(season), bool(explicit))
    if path == "/teams":
        team_seasons = [r["season"] for r in seasons() if r["has_teams"]]
        if explicit and explicit not in team_seasons:
            return seo.not_found(lang, path)
        if not explicit and season not in team_seasons:
            season = team_seasons[0]
        return seo.teams(lang, season, bool(explicit), team_view(season))
    if m := re.fullmatch(r"/teams/([A-Za-z]{3})", path):
        team = m.group(1).upper()
        played = team_season_list(team)
        if not played or (explicit and explicit not in played):
            return seo.not_found(lang, path)
        season = explicit if explicit else (season if season in played else played[0])
        page = seo.team(lang, season, bool(explicit), team_page(team, season))
        return with_image(page, f"/team-logos/{team}.webp")
    if path == "/rankings":
        rank_seasons = ranking_seasons()
        if not rank_seasons or (explicit and explicit not in rank_seasons):
            return seo.not_found(lang, path)
        season = explicit or rank_seasons[0]
        return seo.rankings(lang, season, bool(explicit), rankings(season))
    if m := re.fullmatch(r"/players/(\d+)", path):
        pid = int(m.group(1))
        played = player_seasons(pid)
        if not played or (explicit and explicit not in played):
            return seo.not_found(lang, path)
        season = explicit or (season if season in played else played[0])
        try:
            line = next((r for r in player_career(pid)["regular"] if r["season"] == season), None)
        except Exception:
            log.exception("No season line for player %s", pid)
            line = None
        page = seo.player(lang, season, bool(explicit), player(season, pid), line)
        return with_image(page, f"/portraits/{pid}.webp")
    if m := re.fullmatch(r"/ai/([a-z0-9-]+)", path):
        return seo.model_page(lang, ai_model_page(m.group(1))) if m.group(1) in ai_models.BY_SLUG else seo.not_found(lang, path)
    if path == seo.AI_RANKING:
        latest = q("SELECT max(p.predicted_at) AS t FROM live.ai_all_picks p JOIN live.game g"
                   " ON g.game_id = p.game_id AND g.home AND g.completed")[0]["t"]
        return seo.ai_ranking(lang, _arena_full(int(time.time() // 60)), latest.isoformat() if latest else None)
    if path == "/predict/record":
        rec = record()
        latest = q("SELECT max(taken_at) AS t FROM live.prediction_snapshot s JOIN live.game g"
                   " ON g.game_id = s.game_id AND g.home AND g.completed")[0]["t"]
        return seo.record_page(lang, rec, ai_arena_board(full=True), latest.isoformat() if latest else None)
    if path == "/predict":
        today = dt.datetime.now(live.EASTERN).date()
        games = _schedule(today, 1, 0)
        latest = q("SELECT max(taken_at) AS t FROM live.prediction_snapshot WHERE game_date = %s", (today,))[0]["t"]
        return seo.predict_index(lang, today, games, _prediction_summary(int(time.time() // 60))["all"],
                                 latest.isoformat() if latest else None)
    if m := re.fullmatch(r"/predict/([0-9]+)", path):
        return game_page_seo(lang, m.group(1)) or seo.not_found(lang, path)
    if m := re.fullmatch(r"/predict/([A-Z]{3})/([A-Z]{3})", path):
        # Before a game has a stored prediction the app computes one live; the stored one, once there, is the page.
        try:
            day = dt.date.fromisoformat(params["date"]) if params.get("date") else dt.datetime.now(live.EASTERN).date()
        except ValueError:
            return seo.not_found(lang, path)
        found = q("SELECT game_id FROM live.prediction_snapshot WHERE away = %s AND home = %s AND game_date = %s",
                  (m.group(1), m.group(2), day))
        page = game_page_seo(lang, found[0]["game_id"]) if found else None
        return page or seo.coming_soon(lang, path, "比赛预测", "Prediction")
    return seo.not_found(lang, path)


def game_page_seo(lang: str, game_id: str) -> seo.Page | None:
    """The SEO page of one game with a stored prediction; None when there is none."""
    games = q("SELECT game_id, game_date, tipoff, season, team AS home_team, opp AS away_team, completed,"
              " team_score AS home_score, opp_score AS away_score FROM live.game WHERE game_id = %s AND home", (game_id,))
    snap = q("SELECT prediction, taken_at FROM live.prediction_snapshot WHERE game_id = %s", (game_id,))
    if not games or not snap:
        return None
    try:
        ai = ai_arena_game(game_id)
    except Exception:
        ai = None
    try:
        after = game_review(game_id) if games[0]["completed"] else None
    except Exception:
        log.exception("No review for game %s", game_id)
        after = None
    g, pred = games[0], snap[0]["prediction"]
    try:
        with pool.connection() as conn:
            form = recent.load(conn, g["away_team"], g["home_team"], g["season"], g["game_date"],
                               [i for ids in recent.key_ids(pred).values() for i in ids])
    except Exception:
        log.exception("No recent form for game %s", game_id)
        form = None
    page = seo.game(lang, g, pred, ai, snap[0]["taken_at"].isoformat(), after, form)
    try:
        page.image = share.game_path(game_id, lang, share.facts(g, pred, ai))
    except Exception:   # the page matters more than its picture
        log.exception("No share picture for game %s", game_id)
    return page


@lru_cache(maxsize=64)
def _share_game(facts: str, lang: str) -> bytes:
    return share.game(lang, json.loads(facts), WEB_DIST / "team-logos")


@lru_cache(maxsize=2)
def _share_home(lang: str) -> bytes:
    return share.home(lang, tuple(m.id for m in ai_model.MODELS))


def _picture(data: bytes) -> Response:
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=3600"})


@app.get("/share/home.jpg", include_in_schema=False)
def share_home(lang: str = "en") -> Response:
    """The picture of a shared link to a page that has none of its own."""
    return _picture(_share_home("zh" if lang == "zh" else "en"))


@app.get("/share/game-{game_id}.jpg", include_in_schema=False)
def share_game(game_id: str, lang: str = "en") -> Response:
    """The picture of a shared game link: the prediction locked before tipoff, the AI models' picks and, later, the score."""
    if not (game_id.isascii() and game_id.isdigit()):
        raise HTTPException(404, "unknown game")
    games = q("SELECT game_date, team AS home_team, opp AS away_team, completed, team_score AS home_score,"
              " opp_score AS away_score FROM live.game WHERE game_id = %s AND home", (game_id,))
    snap = q("SELECT prediction FROM live.prediction_snapshot WHERE game_id = %s", (game_id,))
    if not games or not snap:
        raise HTTPException(404, "no prediction for this game")
    facts = share.facts(games[0], snap[0]["prediction"], ai_arena_game(game_id))
    return _picture(_share_game(json.dumps(facts, sort_keys=True), "zh" if lang == "zh" else "en"))


@app.get("/llms.txt", include_in_schema=False)
def llms_txt(request: Request) -> PlainTextResponse:
    try:
        rec = _prediction_summary(int(time.time() // 60))["all"]
    except Exception:
        rec = None
    return PlainTextResponse(seo.llms_txt(site_base(request), rec), media_type="text/markdown; charset=utf-8")


@app.get("/robots.txt", include_in_schema=False)
def robots(request: Request) -> PlainTextResponse:
    return PlainTextResponse(seo.robots(site_base(request)))


@app.get(f"/{indexnow.KEY}.txt", include_in_schema=False)
def indexnow_key() -> PlainTextResponse:
    """Shows the search engines that the page addresses sent to them (indexnow.py) come from this site."""
    return PlainTextResponse(indexnow.KEY)


def sitemap_pages(part: str) -> list[tuple]:
    """The pages of one part of the sitemap (seo.SITEMAP_PARTS)."""
    today = dt.datetime.now(live.EASTERN).date().isoformat()
    if part == "games":
        # Every game of the newest season with a stored prediction, last change first.
        return [(f"/predict/{r['game_id']}", {}, r["taken_at"].date().isoformat()) for r in q(
            "SELECT game_id, taken_at FROM live.prediction_snapshot"
            " WHERE season = (SELECT max(season) FROM live.prediction_snapshot) ORDER BY taken_at DESC")]
    if part == "players":
        # A player's page last changed with their newest game.
        last = {r["player_id"]: r["day"].isoformat() for r in q("SELECT player_id, max(game_date) AS day FROM live.player_game GROUP BY player_id")}
        ids = q("SELECT DISTINCT player_id FROM feat.player_stats WHERE season <> 'career' ORDER BY player_id")
        return [(f"/players/{r['player_id']}", {}, last.get(r["player_id"])) for r in ids]
    # "pages": the site's fixed pages and teams. A new fixed page goes in this list.
    played = {r["team"]: r["day"].isoformat() for r in q("SELECT team, max(game_date) AS day FROM live.game WHERE completed GROUP BY team")}
    newest = max(played.values(), default=None)
    pages = [("/", {}, newest), ("/roles", {}), ("/players", {}, newest), ("/teams", {}, newest), ("/rankings", {}, newest)]
    pages += [(path, {}) for path in ("/tactics", f"/tactics/{playbook.COUNTERS}", *(f"/tactics/{t}" for t in playbook.BY_ID))]
    pages += [(f"/teams/{r['team']}", {}, played.get(r["team"])) for r in q("SELECT DISTINCT team FROM feat.team_profile ORDER BY team")]
    pages += [("/predict", {}, today), (seo.AI_RANKING, {}, today), ("/predict/record", {}, today)]
    pages += [(f"/ai/{slug}", {}, today) for slug in ai_models.BY_SLUG]
    pages.append(("/privacy", {}, privacy.EFFECTIVE.isoformat()))
    return pages


XML = "application/xml; charset=utf-8"


@app.get("/sitemap.xml", include_in_schema=False)
@app.get("/sitemap_index.xml", include_in_schema=False)
def sitemap(request: Request) -> Response:
    """A sitemap index pointing at one small sitemap per kind of page. /sitemap_index.xml is the same, a fresh
    address to submit to Search Console."""
    today = dt.datetime.now(live.EASTERN).date().isoformat()
    return Response(seo.sitemap_index(site_base(request), [(f"/sitemaps/{p}.xml", today) for p in seo.SITEMAP_PARTS]),
                    media_type=XML)


@app.get("/sitemaps/{part}.xml", include_in_schema=False)
def sitemap_part(part: str, request: Request) -> Response:
    if part not in seo.SITEMAP_PARTS:
        raise HTTPException(404, "unknown sitemap")
    return Response(seo.sitemap(site_base(request), sitemap_pages(part)), media_type=XML)


# The built frontend, when present (npm run build in web/). Client-side routes get
# index.html with that page's meta tags and a text summary filled in (see seo.py).
mimetypes.add_type("application/manifest+json", ".webmanifest")    # not in every system's list
if WEB_DIST.is_dir():
    app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

    @lru_cache(maxsize=1)
    def _index_html(mtime: float) -> str:
        return (WEB_DIST / "index.html").read_text()

    def index_html() -> str:
        # Re-read after a rebuild: the asset file names in it change with every build.
        return _index_html((WEB_DIST / "index.html").stat().st_mtime)

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str, request: Request) -> Response:
        if path.rstrip("/") == "predict/ai":
            return RedirectResponse("/ai-ranking" + ("?" + request.url.query if request.url.query else ""), status_code=301)
        if path.startswith("api/"):
            raise HTTPException(404, "unknown API route")
        target = WEB_DIST / path
        if path and target.is_file():
            return FileResponse(target)
        params = dict(request.query_params)
        if path.rstrip("/") == "players" and params.get("tab") == "teams":
            # Teams used to be a tab on the roster.
            keep = {k: v for k, v in params.items() if k in ("season", "lang")}
            return RedirectResponse("/teams" + (f"?{urlencode(keep)}" if keep else ""), status_code=301)
        if "lang" in params and params["lang"] != "zh":
            # English is the default and has no param; ?lang=en was the English URL before.
            keep = {k: v for k, v in params.items() if k != "lang"}
            return RedirectResponse("/" + path + (f"?{urlencode(keep)}" if keep else ""), status_code=301)
        lang = "zh" if params.get("lang") == "zh" else "en"
        try:
            page = page_for("/" + path.rstrip("/"), params, lang) if path else page_for("/", params, lang)
        except Exception:
            # The server-rendered summary is for crawlers; if building it fails, still serve the app to the visitor.
            log.exception("SEO page for /%s failed", path)
            page = seo.coming_soon(lang, "/" + path.rstrip("/"), "Hoopedia", "Hoopedia")
        return HTMLResponse(seo.render(index_html(), page, lang, site_base(request), share.home_path(lang)), status_code=page.status)
