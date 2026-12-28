"""How each player scores and what he allows, for the AI arena's brief: every player who can play gets the same numbers, so
the models weigh them and nobody is picked for them. On Dec 27, 2026 the brief said nothing of how Aday Mara, in for Isaiah
Hartenstein, protects the rim, and no model saw it coming."""
import datetime as dt
from collections import defaultdict

from ballstats import catalog, shot_zones
from ballstats.collector import params_hash, result_rows

# Areas of shot_zones.py put together: (what the brief calls it, the zones in it)
SHOTS = (("rim", ("rim",)), ("paint", ("paint",)), ("mid", ("mid_l", "mid_lc", "mid_c", "mid_rc", "mid_r")),
         ("corner3", ("corner_l", "corner_r")), ("arc3", ("arc_lc", "arc_c", "arc_rc")))
GUARDED = (("<6ft", ("ft6",)), ("6-10ft", ("ft10",)), ("long2", ("two",)), ("3s", ("three",)))
PLAYS = {"PRBallHandler": "PnR-handler", "PRRollman": "PnR-roller", "Isolation": "iso", "Postup": "post", "Spotup": "spot-up",
         "Handoff": "handoff", "OffScreen": "off-screen", "Cut": "cut", "OffRebound": "putback", "Transition": "transition"}
MIN_SHOTS = 10      # fewer shots from an area, or possessions of a play type, say nothing
MIN_PLAYS = 20
TOP_PLAYS = 3       # most play types of a player given for each side of the ball
MAX_AGE = 14        # days: older season totals are not this team's any more
# (label, key of feat.player_stats, factor, digits)
OFFENSE = (("usage", "usg_pct", 100, 0), ("AST%", "ast_pct", 100, 0), ("OREB%", "oreb_pct", 100, 0), ("drives", "drives_36", 1, 1),
           ("self-created%", "uast_fgm_pct", 100, 0))
DEFENSE = (("contests", "contests_36", 1, 1), ("deflections", "deflections_36", 1, 1), ("DREB%", "dreb_pct", 100, 0))


def load(conn, season: str, day: dt.date) -> dict:
    """player id -> his numbers, and under shot_zones.LEAGUE the league's, from season totals taken in the two weeks up to
    `day`. A brief is made before the games of its day, so totals taken by then hold no result of them."""
    fresh = (day - dt.timedelta(days=MAX_AGE), day)
    found = defaultdict(dict)
    for pid, offense, defense in conn.execute("""SELECT player_id, offense, defense FROM live.shot_zones
            WHERE season=%s AND version=%s AND (source_at AT TIME ZONE 'America/New_York')::date BETWEEN %s AND %s""",
                                              (season, shot_zones.VERSION, *fresh)):
        found[pid].update(shots=grouped(offense, SHOTS), guarded=grouped(defense, GUARDED))
    if found:       # both are made by the nightly refresh; feat.player_stats does not say when
        for pid, stats in conn.execute("SELECT player_id, stats FROM feat.player_stats WHERE season=%s", (season,)):
            found[pid]["stats"] = {k: stats.get(k) for _, k, *_ in OFFENSE+DEFENSE}
    keys = [params_hash(catalog.synergy_job(season, "Regular Season", "P", play, side).params)
            for play in PLAYS for side in ("offensive", "defensive")]
    totals = defaultdict(lambda: [0, 0.0])
    for params, body in conn.execute("""SELECT params, body FROM raw.raw_response WHERE status='ok' AND endpoint='SynergyPlayTypes'
            AND params_hash=ANY(%s) AND (fetched_at AT TIME ZONE 'America/New_York')::date BETWEEN %s AND %s""", (keys, *fresh)):
        for r in result_rows(body):
            if r.get("PLAYER_ID") and r.get("POSS") and r.get("PPP") is not None:    # a traded player has a row for each team
                total = totals[r["PLAYER_ID"], params["type_grouping_nullable"], params["play_type_nullable"]]
                total[0] += r["POSS"]
                total[1] += r["POSS"]*r["PPP"]
    for (pid, side, play), (n, points) in totals.items():
        found[pid].setdefault(side, []).append((n, points/n, PLAYS[play]))
    return dict(found)


def grouped(zones: dict, areas) -> dict:
    """{area: [made, attempted]}"""
    return {label: [sum(zones.get(z, (0, 0))[i] for z in parts) for i in (0, 1)] for label, parts in areas}


def lines(player: dict) -> list[str]:
    """The two lines of a player."""
    def percent(areas):
        return " ".join(f"{label} {100*made/n:.0f}%/{n}" for label, (made, n) in areas.items() if n >= MIN_SHOTS)

    def plays(side):
        rows = sorted((r for r in player.get(side, []) if r[0] >= MIN_PLAYS), reverse=True)[:TOP_PLAYS]
        return " ".join(f"{play} {ppp:.2f}/{n:.0f}" for n, ppp, play in rows)

    def rates(columns):
        stats = player.get("stats") or {}
        return " ".join(f"{label} {stats[key]*factor:.{digits}f}" for label, key, factor, digits in columns
                        if stats.get(key) is not None)
    out = []
    for name, parts in (("Offense", (percent(player.get("shots", {})), plays("offensive"), rates(OFFENSE))),
                        ("Defense", (percent(player.get("guarded", {})), plays("defensive"), rates(DEFENSE)))):
        if any(parts):
            out.append(f" {name}: " + " | ".join(p or "-" for p in parts))
    return out


def legend(league: dict | None) -> str:
    def average(areas):
        return ", ".join(f"{label} {100*made/n:.0f}%" for label, (made, n) in areas.items() if n)
    text = ("Offense/Defense after each player, this season: FG%/attempts by area | points per possession/possessions of his most "
            "frequent play types | usage%, assist%, offensive rebound%, drives per 36, % of his baskets unassisted; "
            "contested shots and deflections per 36, defensive rebound%. "
            "Defense FG% is what opponents shot with him as the nearest defender, and its play types are points allowed: lower is better. ")
    if league:
        text += f"League FG%: {average(league['shots'])}; defended {average(league['guarded'])}. "
    return text + ("Every player who can play and has 3+ games is listed, and the regulars who are out. When a regular is out, compare who takes over "
                   "his job at both ends. Small samples are noisy.\n")
