"""Regular-season offensive finishes and passing partners, kept separate by team."""
import logging
from collections import defaultdict

from psycopg.types.json import Jsonb

from ballstats.collector import result_rows
from ballstats.team_features import PLAY_TYPE_FEATURES

log = logging.getLogger(__name__)
TEAM = 0


def partners(body, team_id, player_id, sent):
    """Top three pass destinations or sources. No possession link to a play type."""
    out = []
    for r in result_rows(body, "PassesMade" if sent else "PassesReceived"):
        if int(r.get("TEAM_ID") or 0) != team_id or int(r.get("PLAYER_ID") or 0) != player_id:
            continue
        other = int(r.get("PASS_TEAMMATE_PLAYER_ID") or 0)
        if other <= 0 or not r.get("PASS"):
            continue
        name = r.get("PASS_TO" if sent else "PASS_FROM") or ""
        out.append(dict(player_id=other, name=" ".join(reversed(name.split(", "))),
                        passes=int(r["PASS"]), assists=r.get("AST")))
    return sorted(out, key=lambda p: (-p["passes"], p["player_id"]))[:3]


def build(answers):
    """Build both views from the same ten non-Misc categories as team_features.
    Never rank a partial collection as though it were a full mix.
    """
    plays = defaultdict(dict)
    passing = {}
    for params, body in answers:
        if "play_type_nullable" in params:
            kind = params["play_type_nullable"]
            if kind in PLAY_TYPE_FEATURES:
                plays[params["player_or_team_abbreviation"]][kind] = result_rows(body)
        else:
            team_id, pid = int(params["team_id"]), int(params["player_id"])
            passing[team_id, pid] = body

    def complete(side):
        return all(plays[side].get(kind) for kind in PLAY_TYPE_FEATURES)

    teams = {}
    names = {}
    lines = defaultdict(dict)
    finishers = defaultdict(dict)
    for side in ("T", "P"):
        if not complete(side):
            continue
        for kind, rows in plays[side].items():
            for r in rows:
                tid = int(r.get("TEAM_ID") or 0)
                poss = int(r.get("POSS") or 0)
                if tid <= 0 or poss <= 0:
                    continue
                if r.get("TEAM_ABBREVIATION"):
                    teams.setdefault(tid, r["TEAM_ABBREVIATION"])
                if side == "T":
                    pid = TEAM
                else:
                    pid = int(r.get("PLAYER_ID") or 0)
                    if pid <= 0:
                        continue
                    names[pid] = r.get("PLAYER_NAME") or ""
                    finishers[tid, kind][pid] = poss
                ppp = r.get("PPP")
                if ppp is None and r.get("PTS") is not None:
                    ppp = r["PTS"] / poss
                lines[tid, pid][kind] = dict(kind=kind, poss=poss, ppp=ppp)

    # Rank by unrounded share, with ties sharing the same place.
    frequencies = defaultdict(list)
    league_points = defaultdict(float)
    league_poss = defaultdict(int)
    for (tid, pid), mix in lines.items():
        total = sum(line["poss"] for line in mix.values())
        for kind, line in mix.items():
            line["share"] = line["poss"] / total
            if pid == TEAM:
                frequencies[kind].append(line["share"])
                if line["ppp"] is not None:
                    league_points[kind] += line["ppp"] * line["poss"]
                    league_poss[kind] += line["poss"]

    profiles = {}
    for (tid, pid), mix in lines.items():
        if tid not in teams:
            continue
        rows = sorted(mix.values(), key=lambda line: (-line["poss"], line["kind"]))
        profile = dict(team=teams[tid], plays=rows)
        profiles[teams[tid], pid] = profile
        for line in rows:
            kind = line["kind"]
            players = finishers[tid, kind]
            if pid == TEAM:
                field = frequencies[kind]
                line["rank"] = 1 + sum(f > line["share"] for f in field)
                line["of"] = len(field)
                line["league_ppp"] = league_points[kind] / league_poss[kind] if league_poss[kind] else None
                leaders = sorted(players, key=lambda p: (-players[p], p))[:3]
                line["leaders"] = [dict(player_id=p, name=names[p], poss=players[p]) for p in leaders]
            else:
                # Use only player rows on both sides of the ratio. Team and player
                # dashboards can have different cutoffs and attribution rules.
                line["team_share"] = line["poss"] / sum(players.values())
                line["team_rank"] = 1 + sum(n > line["poss"] for n in players.values())
        if pid != TEAM:
            body = passing.get((tid, pid), {})
            profile.update(sent=partners(body, tid, pid, True), received=partners(body, tid, pid, False))
    return profiles


# A failed retry can retain the last good body. Keep that coverage until it is replaced.
_SOURCE = """
    FROM raw.raw_response
    WHERE body IS NOT NULL AND params->>'season_type_all_star' = 'Regular Season'
      AND params->>'per_mode_simple' = 'Totals' AND params->>'season' >= '2015-16'
      AND NOT (params ?| array['date_from_nullable', 'date_to_nullable'])
      AND ((endpoint = 'SynergyPlayTypes' AND params->>'type_grouping_nullable' = 'offensive')
           OR endpoint = 'PlayerDashPtPass')
"""


def refresh(conn):
    """Backfill existing seasons once, then replace a changed season atomically."""
    stale = conn.execute(f"""
        WITH inputs AS (SELECT params->>'season' AS season, max(fetched_at) AS latest
                        {_SOURCE} GROUP BY 1 HAVING bool_or(endpoint = 'SynergyPlayTypes'))
        SELECT season, latest FROM inputs LEFT JOIN (
            SELECT season, max(source_at) AS stored FROM live.tactics GROUP BY season
        ) cache USING (season) WHERE stored IS NULL OR latest > stored ORDER BY season DESC
    """).fetchall()
    for season, stamp in stale:
        try:
            answers = conn.execute(f"SELECT params, body {_SOURCE} AND params->>'season' = %s ORDER BY fetched_at",
                                   (season,))
            profiles = build(answers)
            if not profiles:
                continue
            with conn.transaction(), conn.cursor() as cur:
                cur.execute("DELETE FROM live.tactics WHERE season = %s", (season,))
                cur.executemany("INSERT INTO live.tactics (season, team, player_id, source_at, profile)"
                                " VALUES (%s, %s, %s, %s, %s)",
                                [(season, team, pid, stamp, Jsonb(profile))
                                 for (team, pid), profile in profiles.items()])
            log.info("tactics %s: %d profiles", season, len(profiles))
        except Exception:
            log.exception("tactics %s: keeping prior profiles", season)
