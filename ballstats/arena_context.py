"""Extra pregame evidence, computed from existing boxes and cached NBA responses only."""
import datetime as dt
import re
from collections import Counter, defaultdict
from functools import lru_cache
from statistics import mean, pstdev

from nba_api.stats.static import teams

from ballstats import names, opportunity, shots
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


# A shot can have several tags ("Running Pull-Up ..."). Count it once, in this order.
ACTIONS = {"putback": "Putback|Tip ", "cut": "Cutting", "run": "Running", "drive": "Driving",
           "turn/hook/fade": "Turnaround|Hook|Fadeaway", "pull-up/stepback": "Pull.?up|Step Back",
           "other rim": "Dunk|Layup|Alley"}


@lru_cache(maxsize=256)
def shot_action(action):
    return next((label for label, pattern in ACTIONS.items() if re.search(pattern, action, re.I)), "other")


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
        action = shot_action(r["ACTION_TYPE"]) if r.get("ACTION_TYPE") else None
        value = {"2PT Field Goal": 2, "3PT Field Goal": 3}.get(r.get("SHOT_TYPE"))
        for key in ((team, "attack"), (opp, "allowed")):
            counts[key]["all"] += 1
            counts[key][zone] += 1
            counts[key][zone, "made"] += r["SHOT_MADE_FLAG"]
            if action and value:
                counts[key][action, "shots"] += 1
                counts[key][action, "pts"] += value * r["SHOT_MADE_FLAG"]
    return counts


RIM_SHOTS = 30     # fewer shots defended inside 6 ft than this say nothing about a defender
RIM_DEFENDERS = 2  # a team's busiest rim defenders given in the brief, besides any of them who is out


def rim_line(rim, roster):
    """How opponents shoot at the rim against a team's busiest rim defenders who can play, and against those they would
    play behind who are out. rim: {player_id: (shots, made)} plus "league" and "date", from cached_context(); roster: the
    team's players from arena_stats.rotation(). Returns the line and the names in it."""
    rows = sorted(((*rim["players"][p["player_id"]], p["name"], p["status"]) for p in roster
                   if rim["players"].get(p["player_id"], (0,))[0] >= RIM_SHOTS and p["name"] != "?"), reverse=True,
                  key=lambda r: (r[0], r[2]))
    out = lambda r: (r[3] or "").lower() in opportunity.OUT
    can_play = [r for r in rows if not out(r)][:RIM_DEFENDERS]
    missing = [r for r in rows[:RIM_DEFENDERS] if out(r)]
    if not can_play and not missing:
        return None, []
    say = lambda group: ", ".join(f"{name}{f' [{status}]' if status else ''} {made/n:.1%} on {n} shots"
                                  for n, made, name, status in group)
    return (f"Rim defense, opponents' FG% inside 6 ft with him as the nearest defender (lower is better, league "
            f"{rim['league']:.1%}, as of {rim['date']}): " + "; ".join(
                label + (say(group) or "nobody with enough shots") for label, group in
                (("can play: ", can_play), ("missing: ", missing)) if group or label == "can play: "),
            [r[2] for r in can_play+missing])


def cached_context(conn, season, day, sides):
    """One pass per slate. Only dated events or pre-cutoff aggregates are eligible. Per team: `lines` for the brief, the
    full `names` of the players in them (blind_test.prompts replaces them by labels), and `rim` for rim_line()."""
    notes = defaultdict(lambda: dict(lines=[], names=[], rim=None))
    if not conn.execute("SELECT to_regclass('raw.raw_response')").fetchone()[0]:
        return notes
    chart = shots.season_chart(conn, season)
    if chart:
        for (team, side), c in zones(chart, day).items():
            parts = [f"{label} {100*c[z]/c['all']:.0f}/{100*c[z,'made']/c[z]:.0f} ({c[z]})"
                     for z, label in (("Restricted Area","rim"), ("In The Paint (Non-RA)","paint"),
                                      ("Mid-Range","mid"), ("Corner3","corner3"), ("Above the Break 3","arc3"))
                     if c[z] >= 15]
            if parts:
                notes[team]["lines"].append(f"Zones {side} share%/FG% (FGA): " + ", ".join(parts))
            actions = [f"{a} {100*n/c['all']:.0f}/{c[a,'pts']/n:.2f} ({n})"
                       for a in (*ACTIONS, "other") if (n := c[a, "shots"]) >= 15]
            if actions:
                notes[team]["lines"].append(f"Shot actions {side} share%/points per FGA (FGA): " + ", ".join(actions))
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
        notes[team]["lines"].append(line)
    units = defaultdict(list)
    defense, rim, space = defaultdict(list), {}, defaultdict(Counter)
    for params, body, date in conn.execute("""SELECT params, body, (fetched_at AT TIME ZONE 'America/New_York')::date
        FROM raw.raw_response WHERE status='ok' AND params->>'season'=%s
        AND params->>'season_type_all_star'='Regular Season'
        AND (fetched_at AT TIME ZONE 'America/New_York')::date BETWEEN %s AND %s
        AND fetched_at < coalesce((SELECT min(tipoff) FROM live.game WHERE game_date=%s),
                                   %s::date::timestamp AT TIME ZONE 'America/New_York')
        AND ((endpoint='LeagueDashLineups' AND params->>'group_quantity'='5'
             AND params->>'measure_type_detailed_defense'='Advanced')
             OR (endpoint='LeagueDashPtStats' AND params->>'player_or_team'='Team'
                 AND params->>'pt_measure_type' IN ('CatchShoot','PullUpShot'))
             OR (endpoint='LeagueDashPtDefend' AND params->>'defense_category'='Less Than 6Ft')
             OR (endpoint='LeagueDashPlayerPtShot' AND params->>'close_def_dist_range_nullable' IS NOT NULL)
             OR (endpoint='SynergyPlayTypes' AND params->>'player_or_team_abbreviation'='P'
                 AND params->>'type_grouping_nullable'='defensive'))""",
             (season, day-dt.timedelta(days=14), day, day, day)):
        for r in result_rows(body):
            if params.get("defense_category"):    # every team's: they make the league average
                n, made = r.get("FGA_LT_06") or 0, r.get("FGM_LT_06")
                if made is not None and n > rim.get(r["CLOSE_DEF_PERSON_ID"], (0,))[0]:
                    rim[r["CLOSE_DEF_PERSON_ID"]] = (n, made, date)
                continue
            team = ABBR.get(r.get("TEAM_ID")) or r.get("TEAM_ABBREVIATION") or r.get("PLAYER_LAST_TEAM_ABBREVIATION")
            if team not in sides:
                continue
            measure = params.get("pt_measure_type")
            if measure in ("CatchShoot", "PullUpShot"):
                prefix = "CATCH_SHOOT" if measure == "CatchShoot" else "PULL_UP"
                n, fg = r.get(prefix+"_FGA"), r.get(prefix+"_FG_PCT")
                if n and fg is not None:
                    notes[team]["lines"].append(f"{measure} {n} FGA, {fg:.1%} FG ({date})")
            distance = params.get("close_def_dist_range_nullable")
            if distance and r.get("FGA") and r.get("FGM") is not None:
                group = "open" if distance.startswith(("4-", "6+")) else "tight"
                space[team, group, date].update(n=r["FGA"], made=r["FGM"])
            if params.get("type_grouping_nullable") == "defensive":
                if (r.get("POSS") or 0) >= 30 and r.get("PPP") is not None:
                    defense[team].append((r["POSS"], r["PLAYER_NAME"], params["play_type_nullable"], r["PPP"], date))
                continue
            if r.get("GROUP_NAME") and (r.get("MIN") or 0) >= 20 and r.get("NET_RATING") is not None:
                units[team].append((r["MIN"], r["GROUP_ID"], r["NET_RATING"], date))
    for team, rows in defense.items():
        rows = sorted(rows, reverse=True)[:2]
        notes[team]["lines"].append("Defender play samples (PPP allowed): " + ", ".join(
            f"{name} {play} {ppp:.2f}/{n} poss ({date})" for n,name,play,ppp,date in rows))
        notes[team]["names"] += [r[1] for r in rows]
    if rim:
        shared = dict(players={pid: r[:2] for pid, r in rim.items()}, date=max(r[2] for r in rim.values()).isoformat(),
                      league=sum(r[1] for r in rim.values())/sum(r[0] for r in rim.values()))
        for team in sides:
            notes[team]["rim"] = shared
    for (team, group, date), c in space.items():
        if c["n"] >= 30:
            notes[team]["lines"].append(f"Player samples {group} shots: {c['made']}/{c['n']} FG ({date})")
    # The NBA abbreviates the names of a five ("J. McCain"), which no label would replace: give them in full.
    fives = [(team, minutes, [int(i) for i in ids.strip("-").split("-")], net, date) for team, rows in units.items()
             for minutes, ids, net, date in sorted(rows, reverse=True)[:2]]
    known = names.lookup(conn, {i for five in fives for i in five[2]}) if fives else {}
    for team, minutes, ids, net, date in fives:
        if all(i in known for i in ids):
            five = [known[i] for i in ids]
            notes[team]["lines"].append(f"Five as of {date}: {', '.join(five)} {minutes:.0f} min net/100 {net:+.1f}")
            notes[team]["names"] += five
    return notes
