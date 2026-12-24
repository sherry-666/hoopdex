"""Extra pregame evidence, computed from existing boxes and cached NBA responses only."""
import datetime as dt
import re
from collections import Counter, defaultdict
from statistics import mean, pstdev

from nba_api.stats.static import teams

from ballstats.collector import result_rows

ABBR = {t["id"]: t["abbreviation"] for t in teams.get_teams()}


def box_context(rows, rotation, day):
    own = [r for r in rows if r["mine"]]
    games = defaultdict(list)
    for r in own:
        if r["team_score"] is not None and r["opp_score"] is not None:
            games[r["game_id"]].append(r)
    margins, threes = [], []
    for group in games.values():
        margins.append(group[0]["team_score"] - group[0]["opp_score"])
        attempts = sum(r["fg3a"] or 0 for r in group)
        if attempts:
            threes.append(100 * sum(r["fg3m"] or 0 for r in group) / attempts)
    notes = []
    if len(margins) >= 5 and len(threes) >= 5:
        notes.append(f"Game SD margin {pstdev(margins):.1f} ({len(margins)} games), "
                     f"3P% {pstdev(threes):.1f} pp ({len(threes)} games)")
    for p in rotation:
        history = [r for r in own if r["player_id"] == p["player_id"]]
        recent = [r for r in history if (day-r["game_date"]).days in range(1, 8) and r["min"]]
        if recent:
            p["load7"] = [len(recent), sum(r["min"] for r in recent)]
        if not p["status"] or p["status"] in ("Probable", "Available"):
            continue
        absent = {r["game_id"] for r in history if r["dnp_reason"] and not r["min"]}
        played = {r["game_id"] for r in history if r["min"]}
        def split(ids):
            return [g for gid, g in games.items() if gid in ids]
        out, active = split(absent), split(played)
        if len(out) < 2 or len(active) < 3:
            continue
        def margin(sample):
            return mean(g[0]["team_score"]-g[0]["opp_score"] for g in sample)
        changes = []
        for mate in rotation:
            def minutes(sample):
                return [r["min"] for g in sample for r in g if r["player_id"] == mate["player_id"] and r["min"]]
            a, b = minutes(out), minutes(active)
            if min(len(a), len(b)) >= 2:
                changes.append((mean(a)-mean(b), mate["name"], len(a), len(b)))
        delta, name, n, m = max(changes, default=(0, "", 0, 0))
        extra = f"; {name} +{delta:.1f} MPG ({n}/{m} appearances)" if delta >= 2 else ""
        notes.append(f"{p['name']} DNP/played margin {margin(out):+.1f}/{margin(active):+.1f} "
                     f"({len(out)}/{len(active)} games){extra}")
    return notes


def flow(actions, home):
    """Scores are cumulative. Use the margin BEFORE the scoring play for clutch eligibility."""
    last = clutch = 0
    high = low = 0
    close = False
    fourth = 0
    for a in actions:
        if not str(a.get("scoreHome")).isdigit() or not str(a.get("scoreAway")).isdigit():
            continue
        period = int(a["period"])
        diff = (int(a["scoreHome"]) - int(a["scoreAway"])) * (1 if home else -1)
        high, low = max(high, diff), min(low, diff)
        if period == 4:
            fourth += diff-last
        clock = re.fullmatch(r"PT(\d+)M([\d.]+)S", a.get("clock") or "")
        if period >= 4 and clock and int(clock[1])*60+float(clock[2]) <= 300 and abs(last) <= 5:
            close = True
            clutch += diff-last
        last = diff
    return last, fourth, close, clutch, high >= 10, low <= -10


def zones(body, day):
    counts = defaultdict(Counter)
    cutoff = day.strftime("%Y%m%d")
    sets = body.get("resultSets") or []
    for rs in sets:
        if rs.get("name") == "Shot_Chart_Detail":
            break
    else:
        return counts
    for row in rs["rowSet"]:
        r = dict(zip(rs["headers"], row))
        date = str(r.get("GAME_DATE", ""))
        if len(date) != 8 or not date.isdigit() or date >= cutoff:
            continue
        team = ABBR.get(r.get("TEAM_ID"))
        pair = (r.get("HTM"), r.get("VTM"))
        if not team or team not in pair or r.get("SHOT_MADE_FLAG") not in (0, 1):
            continue
        opp = pair[1] if team == pair[0] else pair[0]
        zone = r.get("SHOT_ZONE_BASIC", "")
        if zone in ("Left Corner 3", "Right Corner 3"):
            zone = "Corner3"
        for key in ((team, "attack"), (opp, "allowed")):
            counts[key]["all"] += 1
            counts[key][zone] += 1
            counts[key][zone, "made"] += r["SHOT_MADE_FLAG"]
    return counts


def cached_context(conn, season, day, sides):
    """One pass per slate. Only dated events or pre-cutoff aggregates are eligible."""
    notes = defaultdict(list)
    if not conn.execute("SELECT to_regclass('raw.raw_response')").fetchone()[0]:
        return notes
    shots = conn.execute("""SELECT body FROM raw.raw_response WHERE status='ok'
        AND endpoint='ShotChartDetail' AND params->>'season_nullable'=%s
        AND params->>'season_type_all_star'='Regular Season' AND params->>'player_id'='0'
        AND params->>'team_id'='0' ORDER BY fetched_at DESC LIMIT 1""", (season,)).fetchone()
    if shots:
        for (team, side), c in zones(shots[0], day).items():
            parts = [f"{label} {100*c[z]/c['all']:.0f}/{100*c[z,'made']/c[z]:.0f} ({c[z]})"
                     for z, label in (("Restricted Area","rim"), ("In The Paint (Non-RA)","paint"),
                                      ("Mid-Range","mid"), ("Corner3","corner3"), ("Above the Break 3","arc3"))
                     if c[z] >= 15]
            if parts:
                notes[team].append(f"Zones {side} share%/FG% (FGA): " + ", ".join(parts))
    finder = conn.execute("""SELECT body FROM raw.raw_response WHERE status='ok' AND endpoint='LeagueGameFinder'
        AND params->>'season_nullable'=%s AND params->>'season_type_nullable'='Regular Season'
        AND params->>'player_or_team_abbreviation'='T' ORDER BY fetched_at DESC LIMIT 1""", (season,)).fetchone()
    by_game = defaultdict(list)
    if finder:
        games = defaultdict(list)
        for r in result_rows(finder[0]):
            t = r.get("TEAM_ABBREVIATION")
            date = str(r.get("GAME_DATE", ""))[:10]
            if t in sides and r.get("WL") and re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) and date < day.isoformat():
                games[t].append((r["GAME_DATE"], r["GAME_ID"], "@" not in r["MATCHUP"], r["PLUS_MINUS"]))
        for team, rows in games.items():
            for _, gid, home, margin in sorted(rows)[-10:]:
                by_game[gid].append((team, home, margin))
    flows = defaultdict(list)
    if by_game:
        for gid, actions in conn.execute("""SELECT params->>'game_id', body#>'{game,actions}' FROM raw.raw_response
                WHERE endpoint='PlayByPlayV3' AND status='ok' AND params->>'game_id'=ANY(%s)""", (list(by_game),)):
            for team, home, margin in by_game[gid]:
                f = flow(actions or [], home)
                if f[0] == margin and margin:
                    flows[team].append(f)
    for team, fs in flows.items():
        close = [f[3] for f in fs if f[2]]
        comeback = [f[0]>0 for f in fs if f[5]]
        blown = [f[0]<0 for f in fs if f[4]]
        line = f"Last 10 PBP coverage {len(fs)} games, Q4 avg margin {mean(f[1] for f in fs):+.1f}"
        if close:
            line += f", clutch total margin {sum(close):+} in {len(close)} games (last 5 min within 5 incl OT)"
        if comeback:
            line += f", wins after down 10 {sum(comeback)}/{len(comeback)}"
        if blown:
            line += f", losses after up 10 {sum(blown)}/{len(blown)}"
        notes[team].append(line)
    plays, units = defaultdict(list), defaultdict(list)
    defense, rim, space = defaultdict(list), defaultdict(list), defaultdict(Counter)
    for params, body, date in conn.execute("""SELECT params, body, (fetched_at AT TIME ZONE 'America/New_York')::date
        FROM raw.raw_response WHERE status='ok' AND params->>'season'=%s
        AND params->>'season_type_all_star'='Regular Season'
        AND (fetched_at AT TIME ZONE 'America/New_York')::date BETWEEN %s AND %s
        AND fetched_at < coalesce((SELECT min(tipoff) FROM live.game WHERE game_date=%s),
                                   %s::date::timestamp AT TIME ZONE 'America/New_York')
        AND ((endpoint='SynergyPlayTypes' AND params->>'player_or_team_abbreviation'='T'
             AND params->>'type_grouping_nullable'='offensive') OR
             (endpoint='LeagueDashLineups' AND params->>'group_quantity'='5'
             AND params->>'measure_type_detailed_defense'='Advanced')
             OR (endpoint='LeagueDashPtStats' AND params->>'player_or_team'='Team'
                 AND params->>'pt_measure_type' IN ('CatchShoot','PullUpShot'))
             OR (endpoint='LeagueDashPtDefend' AND params->>'defense_category'='Less Than 6Ft')
             OR (endpoint='LeagueDashPlayerPtShot' AND params->>'close_def_dist_range_nullable' IS NOT NULL)
             OR (endpoint='SynergyPlayTypes' AND params->>'player_or_team_abbreviation'='P'
                 AND params->>'type_grouping_nullable'='defensive'))""",
             (season, day-dt.timedelta(days=14), day, day, day)):
        for r in result_rows(body):
            team = ABBR.get(r.get("TEAM_ID")) or r.get("TEAM_ABBREVIATION") or r.get("PLAYER_LAST_TEAM_ABBREVIATION")
            if team not in sides:
                continue
            measure = params.get("pt_measure_type")
            if measure in ("CatchShoot", "PullUpShot"):
                prefix = "CATCH_SHOOT" if measure == "CatchShoot" else "PULL_UP"
                n, fg = r.get(prefix+"_FGA"), r.get(prefix+"_FG_PCT")
                if n and fg is not None:
                    notes[team].append(f"{measure} {n} FGA, {fg:.1%} FG ({date})")
            if params.get("defense_category") and (r.get("FGA_LT_06") or 0) >= 30 and r.get("LT_06_PCT") is not None:
                rim[team].append((r["FGA_LT_06"], r["PLAYER_NAME"], r["LT_06_PCT"], date))
            distance = params.get("close_def_dist_range_nullable")
            if distance and r.get("FGA") and r.get("FGM") is not None:
                group = "open" if distance.startswith(("4-", "6+")) else "tight"
                space[team, group, date].update(n=r["FGA"], made=r["FGM"])
            if params.get("type_grouping_nullable") == "defensive":
                if (r.get("POSS") or 0) >= 30 and r.get("PPP") is not None:
                    defense[team].append((r["POSS"], r["PLAYER_NAME"], params["play_type_nullable"], r["PPP"], date))
                continue
            if params.get("play_type_nullable") and r.get("PPP") is not None and r.get("POSS_PCT"):
                plays[team].append((r["POSS_PCT"], params["play_type_nullable"], r["PPP"], date))
            if r.get("GROUP_NAME") and (r.get("MIN") or 0) >= 20 and r.get("NET_RATING") is not None:
                units[team].append((r["MIN"], r["GROUP_NAME"], r["NET_RATING"], date))
    for team, rows in defense.items():
        notes[team].append("Defender play samples (PPP allowed): " + ", ".join(
            f"{name} {play} {ppp:.2f}/{n} poss ({date})" for n,name,play,ppp,date in sorted(rows, reverse=True)[:2]))
    for team, rows in rim.items():
        n, name, fg, date = max(rows)
        notes[team].append(f"Inside 6 ft defended by {name}: {fg:.1%} FG on {n} shots ({date})")
    for (team, group, date), c in space.items():
        if c["n"] >= 30:
            notes[team].append(f"Player samples {group} shots: {c['made']}/{c['n']} FG ({date})")
    for team, rows in plays.items():
        notes[team].append("Offense share/PPP as of snapshot: " + ", ".join(
            f"{play} {share:.0%}/{ppp:.2f} ({date})" for share, play, ppp, date in sorted(rows, reverse=True)[:3]))
    for team, rows in units.items():
        for minutes, names, net, date in sorted(rows, reverse=True)[:2]:
            notes[team].append(f"Five as of {date}: {names} {minutes:.0f} min net/100 {net:+.1f}")
    return notes


def role_pairs(conn, season, day, home, away):
    """Prior season only. Keep the effect tied to its observed role pair, never prescribe an assignment."""
    year = int(season[:4])
    prior = f"{year-1}-{year%100:02d}"
    if not home or not away:
        return []
    sides = [{p["player_id"]: p["name"] for p in group
              if (p["status"] or "").lower() not in ("out", "suspended", "suspension", "doubtful")} for group in (home, away)]
    ids = list(sides[0]) + list(sides[1])
    rows = conn.execute("""
        SELECT o.player_id, d.player_id, o.top_archetype_name, d.top_archetype_name, m.effect
        FROM feat.player_role o JOIN feat.player_role d ON o.season=d.season
        JOIN feat.role_matchup m ON m.season=o.season AND m.off_type=o.top_archetype_id
            AND m.def_type=d.top_archetype_id
        JOIN feat.role_matchup_meta meta ON meta.season=m.season
        WHERE o.season=%s AND o.side='offense' AND d.side='defense'
          AND o.player_id=ANY(%s) AND d.player_id=ANY(%s)
          AND least(o.top_weight,d.top_weight)>=0.5
          AND (greatest(o.created_at,d.created_at,meta.fitted_at) AT TIME ZONE 'America/New_York')::date <= %s
        """, (prior, ids, ids, day))
    effects = {(o,d):(a,b,e) for o,d,a,b,e in rows if a and b}
    result = []
    for offense, defense in (sides, sides[::-1]):
        for o,d in [(o,d) for o in offense for d in defense if (o,d) in effects][:2]:
            a,b,e = effects[o,d]
            result.append(f"{prior} {offense[o]} ({a}) vs {defense[d]} ({b}) {e:+.1f}")
    return result
