"""Pregame features. Keep all cutoffs relative to game day, including for historical simulations."""
import datetime as dt
import logging
from collections import Counter, defaultdict
from statistics import mean

from ballstats import arena_context, live, names, opportunity


REGULARS = 8       # a team's players by minutes a game who are in the brief even when they are out
REGULAR_MIN = 15   # minutes a game that make a player a regular, whose absence changes the rotation


def pct(a, b):
    return round(100 * a / b, 1) if b else None


def totals(rows):
    return Counter({k: sum(r[k] or 0 for r in rows)
                    for k in "pts fgm fga fg3m fg3a fta ast oreb dreb tov".split()})


def possessions(t):
    return t["fga"] + .44 * t["fta"] - t["oreb"] + t["tov"]


def shared_possessions(a, b):
    """Possessions of each side over the same games. The two sides take turns, so theirs are the same up to a possession
    a game or so; the estimates differ by more, because the player boxes leave out team rebounds and team turnovers."""
    return (possessions(a) + possessions(b)) / 2


def efficiency(boxes):
    if not boxes:
        return {}
    a, b = (sum(group, Counter()) for group in zip(*boxes))
    n = len(boxes)
    poss = shared_possessions(a, b)
    if not poss:
        return {}
    return dict(games=n, pts_for=round(a["pts"]/n, 1), pts_against=round(b["pts"]/n, 1),
                off_rating=pct(a["pts"], poss), def_rating=pct(b["pts"], poss),
                net=round(100*(a["pts"]-b["pts"])/poss, 1), pace=round(poss/n, 1),
                ts=pct(a["pts"], 2*(a["fga"]+.44*a["fta"])), oreb=pct(a["oreb"], a["oreb"]+b["dreb"]),
                tov=pct(a["tov"], a["fga"]+.44*a["fta"]+a["tov"]),
                three=pct(a["fg3a"], a["fga"]), ft=pct(a["fta"], a["fga"]), assisted=pct(a["ast"], a["fgm"]),
                opp_three=pct(b["fg3a"], b["fga"]),
                fg3_pct=pct(a["fg3m"], a["fg3a"]), opp_fg3_pct=pct(b["fg3m"], b["fg3a"]))


def three_luck(season, recent):
    """Net points per 100 possessions a stretch of games (boxes as in efficiency) owes to threes falling above or below
    the season's rate, the team's own and those it allowed."""
    (a, b), (own, opp) = ([sum(group, Counter()) for group in zip(*boxes)] if boxes else (Counter(), Counter())
                          for boxes in (season, recent))
    if not (a["fg3a"] and b["fg3a"] and own["fg3a"] and opp["fg3a"]):
        return None
    extra = lambda part, whole: 3*(part["fg3m"] - part["fg3a"]*whole["fg3m"]/whole["fg3a"])
    return round(100*(extra(own, a) - extra(opp, b))/shared_possessions(own, opp), 1)


def schedule(conn, season, team, day):
    # Count each previous opponent once per meeting. Remove games vs this team from its record.
    rest, load, sos = conn.execute("""
        WITH games AS (
          SELECT game_date, season_type, opp FROM live.game
          WHERE season=%s AND team=%s AND completed AND game_date < %s
        ), opponents AS (
          SELECT team, avg((team_score > opp_score)::int) AS wp FROM live.game
          WHERE season=%s AND season_type=2 AND completed AND game_date < %s AND opp <> %s
          GROUP BY team
        )
        SELECT %s::date - max(game_date) - 1, count(*) FILTER (WHERE game_date >= %s::date - 7),
               avg(wp) FILTER (WHERE season_type=2)
        FROM games LEFT JOIN opponents ON games.opp=opponents.team
        """, (season, team, day, season, day, team, day, day)).fetchone()
    return dict(rest=rest, games7=load, sos=round(float(sos)*100, 1) if sos is not None else None)


def rotation(rows, injuries, left=(), elsewhere=None):
    """Rows ordered by date. DNPs count only when explicitly listed, avoiding pre-trade games.
    left: players no longer on the team (opportunity.moves), never listed. elsewhere: player -> his games for other
    teams this season, for players who joined: their season lines include those games, noted as `joined`."""
    elsewhere = elsewhere or {}
    games, players = defaultdict(list), defaultdict(list)
    for r in rows:
        games[r["game_id"]].append(r)
        if r["mine"]:
            players[r["player_id"]].append(r)
    statuses = {live.norm(i["name"]): i["status"] for i in injuries}
    boxes, margins = [], {}
    for gid, group in games.items():
        own = [r for r in group if r["mine"]]
        other = [r for r in group if not r["mine"]]
        if own and other:
            boxes.append((totals(own), totals(other)))
        # Sum of player minutes approximates five times elapsed game time, including overtime.
        minutes = sum(r["min"] or 0 for r in own)
        length = 48 + 5 * max(0, round((minutes/5 - 48)/5))
        if abs(minutes-5*length) <= 10:
            margins[gid] = length

    recent = list(games)[-5:]
    candidates, lines = [], []
    for pid in [p for p in players if p not in left] + [p for p in elsewhere if p not in players and p not in left]:
        history = players.get(pid, [])
        season_rows = sorted(elsewhere[pid] + history, key=lambda r: r["game_date"]) if pid in elsewhere else history
        played = [r for r in season_rows if (r["min"] or 0) > 0]
        if not played:
            continue
        name = played[-1]["name"] or "?"
        status = statuses.get(live.norm(name))
        latest = [r for r in played if r["game_id"] in recent]
        if latest and name != "?" and (status or "").lower() not in opportunity.OUT:
            starts = sum(recent.index(r["game_id"])+1 for r in latest if r["started"])
            candidates.append((starts, sum(r["min"] for r in latest), name, status))
        if len(played) < 3:
            continue
        last = played[-5:]
        avg = lambda sample, k: round(mean(r[k] or 0 for r in sample), 1)
        t = totals(played)
        line = dict(player_id=pid, name=name, status=status, gp=len(played),
                    **{k: avg(played, k) for k in ("min", "pts", "reb", "ast", "stl", "blk", "fg3a")},
                    fg_pct=pct(t["fgm"], t["fga"]), fg3_pct=pct(t["fg3m"], t["fg3a"]),
                    ts=pct(t["pts"], 2*(t["fga"]+.44*t["fta"])),
                    last5=[len(last), *[avg(last, k) for k in ("min", "pts", "reb", "ast")]])
        eligible = [r for r in played if r["game_id"] in margins and r["plus_minus"] is not None
                    and r["team_score"] is not None and r["opp_score"] is not None]
        on = sum(r["min"] for r in eligible)
        off = sum(margins[r["game_id"]] for r in eligible) - on
        if on and off > 0:
            pm = sum(r["plus_minus"] for r in eligible)
            diff = sum(r["team_score"]-r["opp_score"] for r in eligible)
            line["on_off"] = [round(48*pm/on, 1), round(48*(diff-pm)/off, 1), on, off]
        dnp = [r for r in history if r["dnp_reason"] and r["team_score"] is not None and r["opp_score"] is not None]
        if dnp:
            wins = sum(r["team_score"] > r["opp_score"] for r in dnp)
            line["without"] = f"{wins}-{len(dnp)-wins}"
        if pid in elsewhere:
            here = [r for r in history if (r["min"] or 0) > 0]
            line["joined"] = [here[0]["game_date"].isoformat() if here else None, len(here)]
        lines.append(line)
    lines.sort(key=lambda p: (-p["min"], p["player_id"]))
    starters = [name + (f" [{status}]" if status else "") for _, _, name, status in sorted(candidates, reverse=True)[:5]]
    return dict(efficiency=efficiency(boxes), last10_eff=efficiency(boxes[-10:]), projected=starters,
                three_luck=three_luck(boxes, boxes[-10:]) if len(boxes) > 10 else None,
                # The regulars, and everyone else who can play: with five regulars out, eight places left room for three
                # of the nine who could play (Oklahoma City, Dec 27, 2026).
                rotation=lines[:REGULARS] + [p for p in lines[REGULARS:] if (p["status"] or "").lower() not in opportunity.OUT])


def lineup_changes(box, rotation, left, date):
    """Who differs between a team's earlier game on `date` and now. box: its players who played then; rotation: the
    brief's players; left: ids of players no longer on the team."""
    then = {r["player_id"] for r in box}
    absent = [p for p in rotation if p["player_id"] not in then]
    new = [p["name"] for p in absent if p.get("joined") and (p["joined"][0] or "9") > date]
    return dict(gone=[r["name"] for r in sorted(box, key=lambda r: -r["min"])
                      if r["player_id"] in left and r["min"] >= REGULAR_MIN and r["name"]],
                new=new, missed=[p["name"] for p in absent if p["name"] not in new])


def box_rows(conn, season, team, day):
    """The player boxes, both sides, of the team's regular-season games before `day`, oldest first."""
    cur = conn.execute("""
        SELECT g.game_id, g.game_date, g.team=%(team)s AS mine, g.player_id, coalesce(p.name,
            (SELECT max(s.name) FROM feat.player_stats s WHERE s.player_id=g.player_id)) AS name,
            g.started, g.dnp_reason, g.min, g.pts, g.reb, g.ast, g.stl, g.blk, g.fga, g.fgm, g.fg3a, g.fg3m,
            g.fta, g.oreb, g.dreb, g.tov, g.plus_minus, g.team_score, g.opp_score
        FROM live.player_game g LEFT JOIN core.player p USING (player_id)
        WHERE g.season=%(season)s AND g.season_type=2 AND g.game_date < %(day)s
          AND (g.team=%(team)s OR g.opp=%(team)s)
        ORDER BY g.game_date, g.game_id, g.player_id
        """, dict(team=team, season=season, day=day))
    keys = [c.name for c in cur.description]
    return names.fill(conn, [dict(zip(keys, row)) for row in cur])


def lineup_history(rows, rotation, left, joined, day, second_night):
    """Who played the games behind a team's season and last-10 numbers, where that differs from the players it has for the
    game on `day`, and who sits on second nights. Facts only: a net rating worked out from the games with a similar lineup
    predicted this season's results no better than the plain one. rows: box_rows; rotation: the brief's players; left,
    joined: opportunity.moves; second_night: the team played the day before, whose boxes may not be in yet. Returns the
    `lines`, the `names` in them and the `gap`: how far the lineup is from the usual one."""
    dates, played, minutes, label = {}, defaultdict(set), Counter(), {}
    for r in rows:
        if r["mine"]:
            dates[r["game_id"]] = r["game_date"]
            if (r["min"] or 0) > 0:
                played[r["player_id"]].add(r["game_id"])
                minutes[r["player_id"]] += r["min"]
                label[r["player_id"]] = r["name"]
    games = list(dates)
    out = dict(lines=[], names=[], gap=0)
    if len(games) < 5:
        return out
    count = lambda pid: f"{len(played[pid])}/{len(played[pid] & set(games[-10:]))}"
    groups, regulars = defaultdict(list), [p for p in rotation if p["min"] >= REGULAR_MIN]
    for p in regulars:
        pid, status, share = p["player_id"], (p["status"] or "").lower(), len(played[p["player_id"]])/len(games)
        if status in opportunity.OUT or status == "doubtful":
            group, off = status, share
        elif status in opportunity.UNCERTAIN:
            group, off = "uncertain", share/2
        elif share <= .7:
            group, off = "joined during the season" if pid in joined else "available now, missed many of them", 1-share
        else:
            continue
        groups[group].append(f"{p['name']} {count(pid)}")
        out["names"].append(p["name"])
        out["gap"] += off*p["min"]
    for pid in sorted(left, key=lambda pid: -minutes[pid]):
        n = len(played[pid])
        if n >= 3 and minutes[pid]/n >= REGULAR_MIN and label[pid]:
            groups["no longer on the team"].append(f"{label[pid]} {count(pid)} ({minutes[pid]/n:.0f} MPG)")
            out["names"].append(label[pid])
            out["gap"] += minutes[pid]/len(games)
    if groups:
        out["lines"].append(f"Games played of the {len(games)} behind the season numbers/of the last {min(10, len(games))}: "
                            + "; ".join(f"{group}: {', '.join(who)}" for group, who in groups.items()))
    nights = defaultdict(set)
    for gid, date in dates.items():
        nights[date].add(gid)
    one = dt.timedelta(days=1)
    if not second_night:
        return out
    on = lambda pid, date: bool(played[pid] & nights[date])
    sat, rested = [], []
    for p in rotation:
        pid = p["player_id"]
        if p["min"] < 10 or (p["status"] or "").lower() in opportunity.OUT:   # a big man off the bench rests too
            continue
        seconds = [on(pid, d) for d in nights if d-one in nights and on(pid, d-one)]
        if len(seconds) >= 2 and not all(seconds):
            sat.append(f"{p['name']} {sum(seconds)} of {len(seconds)}")
            out["names"].append(p["name"])
        if day-one in nights and not on(pid, day-one):
            rested.append(p["name"])
            out["names"].append(p["name"])
    if sat:
        out["lines"].append("Second nights of back-to-backs played after playing the first (a miss can be rest or injury): "
                            + ", ".join(sat) + "; the others missed none, or had fewer than two")
    if rested:
        out["lines"].append("Did not play last night: " + ", ".join(rested))
    return out


def team_stats(conn, season, team, day, injuries, cutoff=None):
    rows = box_rows(conn, season, team, day)
    left, joined, elsewhere = set(), {}, defaultdict(list)
    try:
        with conn.transaction():
            left, joined = opportunity.moves(conn, team, season, day)
    except Exception:
        logging.exception("Roster moves unavailable for %s; using box scores as they are", team)
    if joined:
        cur = conn.execute("""
            SELECT g.game_id, g.game_date, false AS mine, g.player_id, coalesce(p.name,
                (SELECT max(s.name) FROM feat.player_stats s WHERE s.player_id=g.player_id)) AS name,
                g.started, g.dnp_reason, g.min, g.pts, g.reb, g.ast, g.stl, g.blk, g.fga, g.fgm, g.fg3a, g.fg3m,
                g.fta, g.oreb, g.dreb, g.tov, g.plus_minus, g.team_score, g.opp_score
            FROM live.player_game g LEFT JOIN core.player p USING (player_id)
            WHERE g.season=%(season)s AND g.season_type=2 AND g.game_date < %(day)s
              AND g.team<>%(team)s AND g.player_id = ANY(%(ids)s)
            ORDER BY g.game_date, g.game_id
            """, dict(team=team, season=season, day=day, ids=list(joined)))
        keys = [c.name for c in cur.description]
        for r in names.fill(conn, [dict(zip(keys, row)) for row in cur]):
            elsewhere[r["player_id"]].append(r)
    stats = rotation(rows, injuries, left, dict(elsewhere))
    dates = [r["game_date"] for r in rows if r["mine"]]
    stats["last_box"] = max(dates).isoformat() if dates else None
    stats["missing_boxes"] = conn.execute("""
        SELECT count(*) FROM live.game g WHERE g.season=%s AND g.season_type=2 AND g.team=%s
          AND g.completed AND g.game_date < %s AND NOT EXISTS (
              SELECT 1 FROM live.player_game b WHERE b.game_id=g.game_id AND b.team=g.team)
        """, (season, team, day)).fetchone()[0]
    stats["context"] = arena_context.box_context(rows, stats["rotation"], day)
    try:
        with conn.transaction():
            prior = prior_threes(conn, season, [p["player_id"] for p in stats["rotation"]])
        for p in stats["rotation"]:
            p["prior3"] = prior.get(p["player_id"])
    except Exception:
        logging.exception("Earlier three-point shooting unavailable for %s", team)
    if injuries and cutoff:
        try:
            with conn.transaction():
                own = [r for r in rows if r["mine"]]
                motor = opportunity.motors(conn, own, season, cutoff)
                stats.update(scenarios(opportunity.Team(own, day, motor, left, joined), injuries, day))
        except Exception:
            logging.exception("Optional rotation scenarios unavailable for %s", team)
    return {**schedule(conn, season, team, day), **stats}


def prior_threes(conn, season, ids):
    """player -> [3P%, attempts] over the three seasons before this one, regular season. A better guide to how he will
    shoot than this season so far: scripts/backtest_threes.py."""
    year = int(season[:4])
    before = [f"{y}-{(y+1)%100:02d}" for y in range(year-3, year)]
    return {pid: [pct(made, tried), tried] for pid, made, tried in conn.execute("""
        SELECT player_id, sum(fg3m), sum(fg3a) FROM (
            SELECT *, bool_or(team='TOT') OVER (PARTITION BY player_id, season) AS has_total
            FROM core.player_season WHERE player_id=ANY(%s) AND season=ANY(%s) AND season_type='regular') s
        WHERE NOT has_total OR team='TOT' GROUP BY player_id HAVING sum(fg3a) >= 50""", (ids, before))}


# What scripts/backtest_threes.py found on this season's games through Dec 23, 2026.
THREES_NOTE = ("Three-point spells rarely last: this season teams' last-10 swings barely carried into the next game, "
               "and players' previous three seasons predicted their 3P% better than the season so far. "
               "Judge shooting by the longer record.\n")

# How often regulars played by their status in the NBA's official report, Oct 20 - Dec 23, 2026: the last report before
# T-24h (early round) and before T-55m (final round) of 449 games against the box scores.
_RATES = "Regulars (15+ MPG) who played, by official status {when}, Oct 20-Dec 23, 2026: {rates}. Weigh the scenarios by these rates.\n"
OFFICIAL_RATES = {
    "early": _RATES.format(when="the evening before", rates=
                           "Out 0 of 566, Doubtful 3 of 33, Questionable 192 of 328 (59%), Probable 59 of 67 (88%), Available 63 of 64, "
                           "not listed 97%"),
    "final": _RATES.format(when="an hour before tipoff", rates=
                           "Out 0 of 1071, Doubtful 0 of 10, Questionable 91 of 130 (70%; second night of a back-to-back 17 of 33), "
                           "Probable 39 of 41 (95%), Available 303 of 308, not listed 98%"),
}


def chance(injury, day):
    """What a listed player's status says about a game on `day`: "uncertain" (questionable or day-to-day, or on ESPN's
    list out but due back by then), "later" (day-to-day but due back only afterwards), else None. On ESPN's list these
    played 268 of 503, 60 of 129 and 1 of 13 times through Dec 23, 2026; players out for longer 2 of 978."""
    status, back = (injury["status"] or "").lower(), injury.get("return_date") or ""
    if status in opportunity.UNCERTAIN:
        return "later" if back > day.isoformat() else "uncertain"
    return "uncertain" if status in opportunity.OUT and back and back <= day.isoformat() else None


def scenarios(team, injuries, day):
    """Rotation estimates for the brief (team: opportunity.Team). `opportunities`: who gains from the players ruled out,
    the uncertain ones playing. `if_sit`: who gains further if every uncertain regular sits as well, `baseline` being his
    minutes if they play."""
    assumed = dict(uncertain="Questionable", later="Out")
    injuries = [dict(i, status=assumed.get(chance(i, day), i["status"])) for i in injuries]
    def top(rows):
        return sorted(rows, key=lambda r: r["min"]-r["baseline"]+6*r["shift"], reverse=True)[:3]
    plan, found = team.plan(injuries), {}
    if plan["out"]:
        found["opportunities"] = top(plan["rows"])
    active = {r["id"]: r for r in plan["rows"]}
    doubtful = {o["id"]: o["name"] for o in plan["options"] if o["id"] in active and active[o["id"]]["min"] >= REGULAR_MIN}
    rows = team.plan(injuries, doubtful)["rows"] if doubtful else []
    if rows:
        rows = top([dict(r, baseline=active[r["id"]]["min"], shift=r["shift"]-active[r["id"]]["shift"]) for r in rows])
        # His games without one of them, not without someone already ruled out.
        for r in rows:
            r["evidence"] = next((m for m in team.profile(r["id"], doubtful)["mates"] if m["id"] in doubtful), None)
        found["if_sit"] = dict(names=list(doubtful.values()), rows=rows)
    return found


def uncertain_record(conn, season, day):
    """How often players ESPN lists as uncertain before tipoff (see chance) played in this season's games before `day`:
    [played, listed], from the list stored with each game's prediction snapshot, the last one before tipoff, and the box
    score. Regulars only, since a deep bench player often stays on the bench when healthy, split by rest; day-to-day
    players due back only after the game are counted apart, whatever their role."""
    record = dict(rested=[0, 0], second_night=[0, 0], back_later=[0, 0])
    for later, second, played, listed in conn.execute("""
        WITH listed AS (
          SELECT coalesce(i.back > s.game_date, false) AS later,
                 EXISTS (SELECT FROM live.game y WHERE y.team=i.team AND y.game_date=s.game_date-1) AS second,
                 coalesce(i.min, 0) >= %s AS regular,
                 EXISTS (SELECT FROM live.player_game b WHERE b.game_id=s.game_id AND b.min > 0
                         AND b.player_id=i.player_id) AS played
          FROM live.prediction_snapshot s CROSS JOIN LATERAL (
              SELECT lower(x->>'status') AS status, (x->>'return_date')::date AS back, x->>'team' AS team,
                     (x->>'min')::float AS min, (x->>'player_id')::bigint AS player_id
              FROM jsonb_array_elements(s.injuries) x WHERE x->>'official' IS DISTINCT FROM 'true') i
          WHERE s.season=%s AND s.game_date < %s
            AND (i.status=ANY(%s) OR i.status=ANY(%s) AND i.back <= s.game_date)
            AND EXISTS (SELECT FROM live.player_game b WHERE b.game_id=s.game_id AND b.team=i.team AND b.min > 0)
        )
        SELECT later, second, count(*) FILTER (WHERE played), count(*) FROM listed WHERE later OR regular GROUP BY 1, 2
        """, (REGULAR_MIN, season, day, sorted(opportunity.UNCERTAIN), sorted(opportunity.OUT))):
        group = record["back_later" if later else "second_night" if second else "rested"]
        group[0] += played
        group[1] += listed
    return record


def matchups(conn, season, home, away):
    """Pairs of the two rotations tracked last season, from the NBA's totals where collected. This season's: guarding.py."""
    if not home or not away or not conn.execute("SELECT to_regclass('raw.raw_response')").fetchone()[0]:
        return []
    sides = [{p["player_id"]: p["name"] for p in side} for side in (home, away)]
    year = int(season[:4])
    previous = f"{year-1}-{year%100:02d}"
    data = conn.execute("""
        SELECT params->>'season', body FROM raw.raw_response WHERE endpoint='LeagueSeasonMatchups'
        AND status='ok' AND params->>'season'=%s AND params->>'off_player_id_nullable'=ANY(%s)
        """, (previous, [str(i) for side in sides for i in side]))
    pairs = defaultdict(Counter)
    for label, body in data:
        for rs in (body or {}).get("resultSets") or []:
            for row in rs.get("rowSet", []):
                r = dict(zip(rs["headers"], row))
                o, d = r.get("OFF_PLAYER_ID"), r.get("DEF_PLAYER_ID")
                for offense, defense in (sides, sides[::-1]):
                    if o in offense and d in defense and r.get("PARTIAL_POSS") and r.get("PLAYER_PTS") is not None:
                        pairs[label, offense[o], defense[d]].update(poss=r["PARTIAL_POSS"], pts=r["PLAYER_PTS"])
    return [[*key, round(v["poss"], 1), v["pts"]] for key, v in
            sorted(pairs.items(), key=lambda item: (item[0][0], item[1]["poss"], item[0]), reverse=True)
            if v["poss"] >= 5][:6]
