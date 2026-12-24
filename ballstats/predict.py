"""Game prediction for the days ahead.

margin (home minus away, points) =
    HOME_EDGE + C_ROSTER * (roster rating gap on the game day) + C_RATING * (team rating gap)
              + back-to-back + altitude + matchup

  roster       each team's rotation, minutes-weighted player ratings (minutes per game played, so a star with few games
               still counts), with who can actually play on the game day (live.merged): what the team filed for that game
               in the NBA's official injury report, each status weighed by how often such players play (PLAYS); until it
               has filed, ESPN's list, where a player listed Out is left out unless his return date is on or before that
               day and day-to-day players count at teams.DAY_TO_DAY_FACTOR. The minutes an
               absence frees go to weaker teammates (teams._roster_with_injuries). A team loses more than that reshuffle
               alone predicts while the absence is new (the system has to be rebuilt): INJURY_AMP_NEW times it for a
               player who has missed at most RECENT_GAMES of the team's games, INJURY_AMP_LONG after that, because by
               then the team rating below has seen the team play without him.
  team rating  a running rating in points, over every regular-season game since 2015-16: before a game the expected
               margin is HOME_EDGE + R_home - R_away, afterwards both teams move by RATING_GAIN x (margin - expected),
               the surprise capped at RATING_CAP points. A new season starts from RATING_CARRY x last season's rating.
               It replaces the plain average of the last 20 margins: it knows who the games were against and where.
  back-to-back a team that also played the day before loses BACK_TO_BACK points (fatigue), either side.
  altitude     a road team at Denver or Utah (1,600 m and 1,300 m) loses ALTITUDE points on top of the usual home edge.
               scripts/backtest_schedule.py (2011-12..2023-24, 15340 games, leave-one-season-out): +1.5 points (se 0.4),
               the clearest of the schedule factors tried there; rest beyond back-to-back, travel distance, time zones,
               road-trip length and recent form against the rating added next to nothing.
  matchup      each side's key players (the NUM_KEY best rated able to play) against the other side's: offence
               archetype x defence archetype (feat.role_matchup, pooled seasons). Scaled down (STAR_SHARE) and capped.
  fit          shown (feat.role_synergy pairs of the key players) but not part of the margin: in the backtest it
               explains nothing.

The coefficients come from scripts/backtest_lineups.py (2016-17..2025-26, 11975 games, leave-one-season-out, rosters
from who played each game: 66.7% right, against 65.5% for the recent-form model it replaces; always picking the home
team is 56%). There "who played" is known after the fact; here the injury report stands in for it.
"""

import datetime as dt
import math

import numpy as np
import pandas as pd
import psycopg
from psycopg.rows import tuple_row
from psycopg.types.json import Jsonb

from ballstats import blend, live, teams

NUM_KEY = 5                     # the key players: the five best rated among those able to play that day
                                # (by rating, not minutes: early in a season minutes are a few games' worth)
HOME_EDGE = 1.0                 # refit on 2026-27 games (Oct 29 - Dec 12): wins say 0.5, margins say 1.4
C_ROSTER = 1.0                  # points of margin per point of rotation rating
C_RATING = 0.61                 # points of margin per point of team rating
RATING_GAIN = 0.06              # share of a game's surprise (margin minus expected) that moves both teams' ratings
RATING_CARRY = 0.5              # share of its rating a team keeps into the next season
RATING_CAP = 20.0               # a surprise counts for at most this many points
RECENT_GAMES = 5                # an absence is new until the team has played this many games without the player
INJURY_AMP_NEW = 1.55           # a new absence costs this times what moving its minutes to weaker teammates predicts
INJURY_AMP_LONG = 1.1           # a longer one this: the team rating already carries most of it
BACK_TO_BACK = 1.9              # points a team loses when it also played the day before
ALTITUDE = 1.5                  # extra home edge at altitude (ALTITUDE_HOMES), scripts/backtest_schedule.py
ALTITUDE_HOMES = ("DEN", "UTA")
SIGMA = 12.5                    # spread of a game's margin around the prediction that gives the best win probabilities
FIT_OVERLAP = 0.5               # share of a game two stars are on the floor together
MATCHUP_POSS = 4                # partial possessions of one star-pair matchup per game
STAR_SHARE = 0.25               # the pair tables explain next to nothing held out: count a quarter of them
COMPONENT_CAP = 1.5             # and never more than this many points each
# How often regulars (15+ minutes a game) with each status in the official report about an hour before tipoff played,
# Oct 20 - Dec 23, 2026 (449 games): Questionable 91 of 130, Probable 39 of 41, Doubtful 0 of 10 (3 of 33 a day before).
PLAYS = {"Available": 1.0, "Probable": 0.95, "Questionable": 0.7, "Doubtful": 0.05}


def can_play(status: str | None, return_date: dt.date | None, day: dt.date) -> float:
    """Availability on a given day: 0 when out through it (or out with no return date), PLAYS for the official report's
    statuses, DAY_TO_DAY_FACTOR when day-to-day, else 1."""
    if status in live.OUT:
        return 1.0 if return_date is not None and return_date <= day else 0.0
    return PLAYS.get(status, teams.DAY_TO_DAY_FACTOR) if status else 1.0


def _load(conn: psycopg.Connection, season: str):
    rows = conn.execute(
        """
        SELECT s.team, s.player_id, s.name, s.minutes / greatest(s.gp, 1), rt.ovr, rt.off, rt.def,
               (SELECT top_archetype_id FROM feat.player_role r WHERE r.season = s.season AND r.player_id = s.player_id AND r.side = 'offense') AS off_type,
               (SELECT top_archetype_id FROM feat.player_role r WHERE r.season = s.season AND r.player_id = s.player_id AND r.side = 'defense') AS def_type
        FROM feat.player_stats s LEFT JOIN feat.player_rating rt USING (season, player_id)
        WHERE s.season = %s AND s.team IS NOT NULL
        """, (season,)).fetchall()
    df = pd.DataFrame(rows, columns=["team", "pid", "name", "min", "ovr", "off", "def", "off_type", "def_type"])   # min: per game played
    for c in ("min", "ovr", "off", "def"):
        df[c] = df[c].astype(float)
    team_of = dict(zip(df.pid, df.team))
    espn: dict[str, list[dict]] = {}
    for pid, name, status, ret in conn.execute(
            "SELECT DISTINCT ON (player_id) player_id, name, status, return_date FROM live.injury WHERE player_id IS NOT NULL"
            " ORDER BY player_id, reported_at DESC NULLS LAST"):
        if pid in team_of:
            espn.setdefault(team_of[pid], []).append({"player_id": pid, "name": name, "status": status, "return_date": ret})
    return df, espn


def _rotation_ovr(df: pd.DataFrame, hurt: dict[int, float], replacement: pd.Series) -> float:
    off = df.sort_values("min", ascending=False)
    top = off.head(teams.NUM_ROTATION).dropna(subset=["ovr"])
    if not len(top):
        return float("nan")
    return teams._roster_with_injuries(top, off.dropna(subset=["ovr"]), hurt, replacement)["ovr"]


def _pair_effects(conn: psycopg.Connection):
    syn = {(s, a, b): e for s, a, b, e in conn.execute("SELECT side, type_a, type_b, effect FROM feat.role_synergy")}
    mat = {(o, d): e for o, d, e in conn.execute("SELECT off_type, def_type, effect FROM feat.role_matchup WHERE season = 'all'")}
    return syn, mat


def _game_days(conn: psycopg.Connection, season: str) -> dict[str, set[dt.date]]:
    """The dates each team plays this season, played or still to come (US Eastern)."""
    days: dict[str, set[dt.date]] = {}
    for team, d in conn.execute("SELECT team, game_date FROM live.game WHERE season = %s", (season,)):
        days.setdefault(team, set()).add(d)
    return days


def _margins(conn: psycopg.Connection, season: str) -> dict[str, list[tuple[dt.date, float]]]:
    """Each team's finished regular-season games this season in date order, as (date, margin)."""
    out: dict[str, list[tuple[dt.date, float]]] = {}
    for team, d, m in conn.execute("SELECT team, game_date, team_score - opp_score FROM live.game"
                                   " WHERE season = %s AND season_type = 2 AND completed AND team_score IS NOT NULL"
                                   " ORDER BY game_date", (season,)):
        out.setdefault(team, []).append((d, float(m)))
    return out


def _all_games(conn: psycopg.Connection) -> list[tuple[str, dt.date, str, str, float]]:
    """Every finished regular-season game stored, in date order: (season, date, home, away, home margin)."""
    return [(s, d, h, a, float(m)) for s, d, h, a, m in conn.execute(
        "SELECT season, game_date, team, opp, team_score - opp_score FROM live.game WHERE home AND completed"
        " AND season_type = 2 AND team_score IS NOT NULL ORDER BY game_date, game_id")]


def team_ratings(games: list[tuple[str, dt.date, str, str, float]], season: str, day: dt.date) -> dict[str, float]:
    """Each team's running rating (points) going into `day` of `season`, from the games before that day."""
    R: dict[str, float] = {}
    cur = None

    def new_season(R):
        mean = sum(R.values()) / len(R) if R else 0.0
        return {t: RATING_CARRY * (r - mean) for t, r in R.items()}

    for s, d, h, a, m in games:
        if d >= day:
            break
        if s != cur:
            cur, R = s, new_season(R)
        rh, ra = R.get(h, 0.0), R.get(a, 0.0)
        e = max(-RATING_CAP, min(RATING_CAP, m - (HOME_EDGE + rh - ra)))
        R[h], R[a] = rh + RATING_GAIN * e, ra - RATING_GAIN * e
    if cur is not None and cur < season:    # nothing played yet this season
        R = new_season(R)
    return R


def _last_played(conn: psycopg.Connection, season: str) -> dict[tuple[int, str], dt.date]:
    """(player, team) -> the last regular-season game day this season he was on the floor for that team."""
    return {(p, t): d for p, t, d in conn.execute(
        "SELECT player_id, team, max(game_date) FROM live.player_game WHERE season = %s AND season_type = 2 AND min > 0"
        " GROUP BY player_id, team", (season,))}


def _missed(ctx: dict, pid: int, team: str, day: dt.date) -> int:
    """The team's games before `day` since the player last played for it (all of them when he has not yet)."""
    last = ctx["last_played"].get((pid, team))
    return sum(1 for d, _ in ctx["margins"].get(team, []) if d < day and (last is None or d > last))


def _cap(v: float) -> float:
    return max(-COMPONENT_CAP, min(COMPONENT_CAP, v))


def _able(df: pd.DataFrame, team: str, inj: dict, day: dt.date) -> pd.DataFrame:
    """The team's rated players to count on that day (out, doubtful, questionable or day-to-day players are left out)."""
    t = df[(df.team == team) & df.ovr.notna()]
    sure = lambda e: e is None or e["status"] == "Probable" or can_play(e["status"], e["return_date"], day) == 1
    return t.loc[[sure(inj.get(p)) for p in t.pid]]


def _key_players(df: pd.DataFrame, team: str, inj: dict, day: dt.date) -> pd.DataFrame:
    return _able(df, team, inj, day).sort_values("ovr", ascending=False).head(NUM_KEY)


def _fit_items(team: str, stars: pd.DataFrame, syn: dict, names: dict) -> list[dict]:
    """Every pair of the team's key players on one side, with what the pair's kinds do together in points per game
    (before the cap)."""
    items = []
    for side, col in (("offense", "off_type"), ("defense", "def_type")):
        rows = [r for _, r in stars.dropna(subset=[col]).iterrows()]
        for i in range(len(rows)):
            for j in range(i + 1, len(rows)):
                ta, tb = int(rows[i][col]), int(rows[j][col])
                eff = syn.get((side, min(ta, tb), max(ta, tb)), 0.0)
                items.append({"team": team, "side": side, "effect": round(float(eff), 2),
                              "points": round(float(eff * FIT_OVERLAP * STAR_SHARE), 2),
                              "a": {"name": rows[i]["name"], "type": names.get((side, ta))},
                              "b": {"name": rows[j]["name"], "type": names.get((side, tb))}})
    return sorted(items, key=lambda x: -abs(x["points"]))


def _matchup_items(mine: str, attackers: pd.DataFrame, defenders: pd.DataFrame, mat: dict, names: dict) -> list[dict]:
    """My key players' offence against each of their key players' defence, in points per game for my team (before the
    cap). Each attacker's effect is the average over the defenders, so the points add up to the team's matchup."""
    a, d = attackers.dropna(subset=["off_type"]), defenders.dropna(subset=["def_type"])
    items = []
    for _, x in a.iterrows():
        for _, y in d.iterrows():
            eff = mat.get((int(x.off_type), int(y.def_type)), 0.0)
            items.append({"team": mine, "effect": round(float(eff), 2),
                          "points": round(float(eff / 100 * MATCHUP_POSS * STAR_SHARE / len(d)), 2),
                          "off": {"name": x["name"], "type": names.get(("offense", int(x.off_type)))},
                          "def": {"name": y["name"], "type": names.get(("defense", int(y.def_type)))}})
    return sorted(items, key=lambda i: -abs(i["points"]))


def _total(items: list[dict]) -> float:
    return _cap(sum(i["points"] for i in items))


def predict(conn: psycopg.Connection, away: str, home: str, day: dt.date) -> dict:
    """One game on a given day."""
    return predict_many(conn, [(away, home, day)])[0]


def predict_many(conn: psycopg.Connection, games: list[tuple[str, str, dt.date]]) -> list[dict]:
    """Several games sharing one load of the season's players; runs with tuple rows on the connection
    (the API pool hands out dict rows)."""
    saved, conn.row_factory = conn.row_factory, tuple_row
    try:
        ctx = _context(conn, games)
        return [_game(ctx, away, home, day) for away, home, day in games]
    finally:
        conn.row_factory = saved


def _context(conn: psycopg.Connection, games: list[tuple[str, str, dt.date]]) -> dict:
    season = blend.ongoing_season(conn) or conn.execute("SELECT max(season) FROM feat.team_profile").fetchone()[0]
    df, espn = _load(conn, season)
    replacement = df.drop_duplicates("pid")[["ovr", "off", "def"]].quantile(teams.REPLACEMENT_QUANTILE)
    return {
        "season": season, "df": df, "espn": espn, "replacement": replacement,
        "filed": live.official_lists(conn, [(team, day) for away, home, day in games for team in (away, home)]),
        "pairs": _pair_effects(conn),
        "game_days": _game_days(conn, season),
        "margins": _margins(conn, season),
        "games": _all_games(conn), "ratings": {},
        "last_played": _last_played(conn, season),
        "type_names": {(side, tid): name for side, tid, name in conn.execute(
            "SELECT side, type_id, name FROM feat.role_type WHERE level = 'archetype'"
            " AND season = (SELECT max(season) FROM feat.role_type WHERE level = 'archetype')")},
    }


def _game(ctx: dict, away: str, home: str, day: dt.date) -> dict:
    df, replacement = ctx["df"], ctx["replacement"]
    filed = {t: ctx["filed"].get((t, day), (None, None)) for t in (away, home)}
    inj = {e["player_id"]: e for t in (away, home) for e in live.merged(ctx["espn"].get(t, []), filed[t][0], day)
           if e["player_id"] and e["status"] != "Available"}
    hurt_day = {p: f for p, e in inj.items() if (f := can_play(e["status"], e["return_date"], day)) < 1}
    team_of = dict(zip(df.pid, df.team))
    missed = {p: _missed(ctx, p, team_of[p], day) for p in hurt_day if p in team_of}
    hurt_long = {p: f for p, f in hurt_day.items() if missed.get(p, 0) > RECENT_GAMES}
    if day not in ctx["ratings"]:
        ctx["ratings"][day] = team_ratings(ctx["games"], ctx["season"], day)
    rating = {t: ctx["ratings"][day].get(t, 0.0) for t in (away, home)}
    healthy, played, eff = {}, {}, {}
    for team in (away, home):
        g = df[df.team == team]
        healthy[team] = _rotation_ovr(g, {}, replacement)
        settled = _rotation_ovr(g, hurt_long, replacement)       # without the long absences only
        played[team] = _rotation_ovr(g, hurt_day, replacement)
        eff[team] = healthy[team] + INJURY_AMP_LONG * (settled - healthy[team]) + INJURY_AMP_NEW * (played[team] - settled)
    injury_hit = {t: C_ROSTER * (eff[t] - healthy[t]) for t in (away, home)}
    syn, mat = ctx["pairs"]
    sa, sh = _key_players(df, away, inj, day), _key_players(df, home, inj, day)
    names = ctx["type_names"]
    fit_items = {away: _fit_items(away, sa, syn, names), home: _fit_items(home, sh, syn, names)}
    match_items = {away: _matchup_items(away, sa, sh, mat, names), home: _matchup_items(home, sh, sa, mat, names)}
    fit = _total(fit_items[home]) - _total(fit_items[away])
    matchup = _total(match_items[home]) - _total(match_items[away])
    roster = C_ROSTER * (eff[home] - eff[away])
    rating_gap = C_RATING * (rating[home] - rating[away])
    tired = {team: (day - dt.timedelta(days=1)) in ctx["game_days"].get(team, ()) for team in (away, home)}
    rest = BACK_TO_BACK * (tired[away] - tired[home])
    altitude = ALTITUDE if home in ALTITUDE_HOMES else 0.0
    margin = HOME_EDGE + roster + rating_gap + rest + altitude + matchup
    key_rows = lambda s: [{"player_id": int(r.pid), "name": r["name"], "ovr": int(r.ovr)} for _, r in s.sort_values("ovr", ascending=False).iterrows()]
    best = lambda team: int(_able(df, team, inj, day).sort_values("ovr", ascending=False).pid.iloc[0]) if len(_able(df, team, inj, day)) else None
    return {
        "season": ctx["season"], "date": day.isoformat(), "away": away, "home": home,
        "home_edge": HOME_EDGE, "roster": round(float(roster), 2), "team_rating": round(float(rating_gap), 2),
        "injury_hit": {t: round(float(v), 2) for t, v in injury_hit.items()},
        "rest": round(float(rest), 2), "back_to_back": tired, "altitude": altitude, "fit": round(float(fit), 2), "matchup": round(float(matchup), 2),
        "margin": round(float(margin), 1), "home_win": round(0.5 * (1 + math.erf(margin / SIGMA / math.sqrt(2))), 3),
        "fit_items": fit_items, "matchup_items": match_items, "component_cap": COMPONENT_CAP,
        "key_players": {away: key_rows(sa), home: key_rows(sh)}, "best_player": {away: best(away), home: best(home)},
        "inputs": {
            "rotation_healthy": {t: _num(healthy[t]) for t in (away, home)},
            "rotation_on_day": {t: _num(played[t]) for t in (away, home)},
            "rotation_effective": {t: _num(eff[t]) for t in (away, home)},
            "team_rating": {t: _num(rating[t]) for t in (away, home)},
            "games_played": {t: sum(1 for d, _ in ctx["margins"].get(t, []) if d < day) for t in (away, home)},
            "constants": {"HOME_EDGE": HOME_EDGE, "C_ROSTER": C_ROSTER, "C_RATING": C_RATING, "RATING_GAIN": RATING_GAIN,
                          "RATING_CARRY": RATING_CARRY, "RATING_CAP": RATING_CAP, "RECENT_GAMES": RECENT_GAMES,
                          "INJURY_AMP_NEW": INJURY_AMP_NEW, "INJURY_AMP_LONG": INJURY_AMP_LONG, "BACK_TO_BACK": BACK_TO_BACK,
                          "ALTITUDE": ALTITUDE, "SIGMA": SIGMA, "STAR_SHARE": STAR_SHARE, "COMPONENT_CAP": COMPONENT_CAP},
        },
        "injuries": [
            {"team": r.team, "player_id": int(r.pid), "name": r["name"], "status": e["status"],
             "return_date": e["return_date"].isoformat() if e["return_date"] else None,
             "available": can_play(e["status"], e["return_date"], day), "missed": _missed(ctx, r.pid, r.team, day),
             "ovr": _num(r.ovr), "min": _num(r["min"]), "official": bool(e.get("official")), "reason": e.get("reason")}
            for _, r in df[df.team.isin((away, home)) & df.pid.isin(inj)].sort_values(["team", "min"], ascending=[True, False]).iterrows()
            for e in (inj[r.pid],)
        ],
        # When the official report behind each team's list was published, None while the list is ESPN's.
        "injury_report": {t: at.isoformat() if at else None for t, (_, at) in filed.items()},
    }


def _num(v) -> float | None:
    return None if v is None or pd.isna(v) else round(float(v), 3)


AHEAD_DAYS = 3   # the snapshot also covers the games of the next few days


def snapshot(conn: psycopg.Connection, day: dt.date | None = None, ahead: int = AHEAD_DAYS) -> int:
    """Store the prediction for every game from `day` (default: today, US Eastern) through `ahead` days later that has
    not tipped off yet, each as the model sees it now. A game has one row, updated by every (hourly) run until tipoff and
    then locked: a game in progress or finished is left alone, so the row that stays is the last one taken before the
    game, with the latest injury report. Returns the number of games stored."""
    day = day or dt.datetime.now(live.EASTERN).date()
    games = conn.execute("SELECT game_id, team, opp, game_date FROM live.game WHERE home AND NOT completed AND tipoff > now()"
                         " AND game_date BETWEEN %s AND %s ORDER BY game_date, tipoff, game_id",
                         (day, day + dt.timedelta(days=ahead))).fetchall()
    preds = predict_many(conn, [(away, home, gd) for _, home, away, gd in games]) if games else []
    stored = 0
    for (gid, _, _, gd), p in zip(games, preds):
        components = {k: p[k] for k in ("home_edge", "roster", "team_rating", "rest", "altitude", "matchup", "fit", "injury_hit")}
        inputs = {**p["inputs"], "back_to_back": p["back_to_back"]}
        # The tipoff check is made again at write time, so a game that starts while the run computes stays as it was.
        cur = conn.execute(
            "INSERT INTO live.prediction_snapshot (game_id, snapshot_date, game_date, season, home, away, margin, home_win,"
            " components, inputs, injuries, prediction) SELECT %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s"
            " WHERE EXISTS (SELECT 1 FROM live.game g WHERE g.game_id = %s AND g.home AND NOT g.completed AND g.tipoff > now())"
            " ON CONFLICT (game_id) DO UPDATE SET snapshot_date = excluded.snapshot_date, game_date = excluded.game_date,"
            " taken_at = now(), season = excluded.season, home = excluded.home, away = excluded.away, margin = excluded.margin,"
            " home_win = excluded.home_win, components = excluded.components, inputs = excluded.inputs,"
            " injuries = excluded.injuries, prediction = excluded.prediction",
            (gid, day, gd, p["season"], p["home"], p["away"], p["margin"], p["home_win"],
             Jsonb(components), Jsonb(inputs), Jsonb(p["injuries"]), Jsonb(p), gid))
        stored += cur.rowcount
    return stored
