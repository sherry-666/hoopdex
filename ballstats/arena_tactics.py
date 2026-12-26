"""Descriptive play-type evidence for the anonymous AI brief only."""
import datetime as dt
from collections import defaultdict

from ballstats import catalog
from ballstats.arena_context import ABBR
from ballstats.collector import Collector, params_hash, result_rows

PLAYS = [p for p in catalog.PLAY_TYPES if p != "Misc"]


def collect_defense(conn, season):
    """Only team defense is missing from the normal season collection."""
    collector = Collector(conn)
    for play in PLAYS:
        job = catalog.synergy_job(season, "Regular Season", "T", play, "defensive")
        if collector.fetch(job.endpoint, job.params, max_age_h=job.max_age_h,
                           retries=1, keep_on_error=True) is None:
            break


def load(conn, season, day):
    """Allow only the exact season-total requests. Synergy has no reliable historical date filter."""
    keys = [params_hash(catalog.synergy_job(season, "Regular Season", scope, play, side).params)
            for play in PLAYS for scope, side in (("T", "offensive"), ("T", "defensive"), ("P", "offensive"))]
    elbows = [params_hash(dict(season=season, season_type_all_star="Regular Season", per_mode_simple="Totals",
                               player_or_team=scope, pt_measure_type="ElbowTouch")) for scope in ("Team", "Player")]
    rows = conn.execute("""SELECT params, body, (fetched_at AT TIME ZONE 'America/New_York')::date
        FROM raw.raw_response WHERE status='ok'
        AND ((endpoint='SynergyPlayTypes' AND params_hash=ANY(%s))
          OR (endpoint='LeagueDashPtStats' AND params_hash=ANY(%s)))
        AND (fetched_at AT TIME ZONE 'America/New_York')::date BETWEEN %s AND %s
        AND fetched_at <= now()
        AND fetched_at < coalesce((SELECT min(tipoff) FROM live.game WHERE game_date=%s),
                                   %s::date::timestamp AT TIME ZONE 'America/New_York')""",
        (keys, elbows, day-dt.timedelta(days=14), day, day, day))
    return summarize(rows)


def summarize(rows):
    """Index by team as well as player. A traded player's prior possessions stay with the old team."""
    data = defaultdict(dict)
    for params, body, date in rows:
        if params.get("pt_measure_type") == "ElbowTouch":
            is_player = params["player_or_team"] == "Player"
            for r in result_rows(body):
                key = r.get("PLAYER_ID") if is_player else ABBR.get(r.get("TEAM_ID"))
                values = (r.get("GP"), r.get("ELBOW_TOUCHES"), r.get("ELBOW_TOUCH_PASSES"), r.get("ELBOW_TOUCH_AST"))
                if key and values[1] and None not in values:
                    data["elbow"][key] = (values, date)
            continue
        play = params["play_type_nullable"]
        side = params["type_grouping_nullable"]
        players = params["player_or_team_abbreviation"] == "P"
        samples = {}
        for r in result_rows(body):
            team = ABBR.get(r.get("TEAM_ID"))
            n = r.get("POSS")
            if not team or not n or n <= 0:
                continue
            if players:
                if r.get("PLAYER_ID"):
                    data[play].setdefault(("finish", team), {})[r["PLAYER_ID"]] = n
            elif r.get("POSS_PCT") is not None and r.get("PPP") is not None:
                data[play][side, team] = f"{r['POSS_PCT']:.1%}/{r['PPP']:.2f}/{n}"
                samples[team] = (n, r["PPP"])
        if len(samples) == len(ABBR) and side == "offensive":
            avg = sum(n * ppp for n, ppp in samples.values()) / sum(n for n, _ in samples.values())
            data[play]["league"] = f"{avg:.2f}"
        data[play].setdefault("dates", set()).add(date)
    return data


def elbow_line(samples, away, home):
    """NBA player tracking can span teams. Keep it separate from team possession counts."""
    parts = []
    for side, team in (("away", away), ("home", home)):
        if team["team"] in samples:
            values, date = samples[team["team"]]
            parts.append(f"{side} {'/'.join(map(str, values))} ({date})")
        players = [(samples[p["player_id"]], p["name"]) for p in team["rotation"]
                   if p["player_id"] in samples and p["name"] and p["name"] != "?"]
        if players:
            (values, date), name = max(players, key=lambda pair: pair[0][0][1])
            parts.append(f"{name} {'/'.join(map(str, values))} ({date})")
    if not parts:
        return ""
    return ("Elbow GP/touches/passes/assists (fetched ET), team and rotation touch leader "
            "(player season across teams): " + ", ".join(parts) + ". Touches can repeat within a possession. "
            "They do not identify specific sets.\n")


def render(data, away, home):
    """Use only rotation names already known to blind_test. Never quote a raw player name."""
    lines, dates = [], set()
    for play in PLAYS:
        stats = data.get(play)
        if not stats:
            continue
        cells = []
        for attack, guard in ((away, home), (home, away)):
            team = attack["team"]
            offense = stats.get(("offensive", team))
            defense = stats.get(("defensive", guard["team"]))
            if not (offense or defense):
                cells.append("-")
                continue
            counts = stats.get(("finish", team), {})
            leaders = sorted(((counts[p["player_id"]], p["name"]) for p in attack["rotation"]
                              if p["player_id"] in counts and p["name"] and p["name"] != "?"), reverse=True)
            names = ", ".join(f"{name} {n}" for n, name in leaders[:2])
            cells.append(f"{offense or '-'} vs {defense or '-'}" + (f" ({names})" if names else ""))
        if cells != ["-", "-"]:
            lines.append(f"{play} {stats.get('league', '-')} | " + " | ".join(cells))
            dates.update(stats["dates"])
    elbow = elbow_line(data.get("elbow", {}), away, home)
    if not lines:
        return elbow
    span = str(min(dates)) + (f" to {max(dates)}" if len(dates) > 1 else "")
    return (elbow + f"Synergy regular season, fetched {span} ET. These describe possession endings. "
            "Do not infer named sets or defensive schemes from these counts. "
            "Decide if any matter given availability and sample sizes. No fixed win adjustment.\n"
            "Play league PPP | away offense vs home allowed | home offense vs away allowed. "
            "Each side shows share/PPP/possessions (top rotation finishers by possessions).\n"
            + "\n".join(lines) + "\n\n")
