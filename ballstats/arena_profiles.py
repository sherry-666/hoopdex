"""A player's body and health for the brief. Only numeric measurements and structured history enter it. Until V13 it also gave last
season's speeds, career averages and every combine and activity figure: 0.3-3% of 708 reasons cited any of them (Dec 28, 2026)."""
from collections import defaultdict
import datetime as dt
from functools import lru_cache
from importlib.resources import files
import json
import math
import re

from ballstats.collector import result_rows
from ballstats import athleticism


def number(x, scale=1, digits=1):
    try:
        n = float(x) * scale
    except (TypeError, ValueError):
        return None
    return round(n, digits) if math.isfinite(n) and n > 0 else None


@lru_cache(maxsize=1)
def combine_data():
    return json.loads(files('ballstats').joinpath('combine.json').read_text())


def combine(pid, day):
    """[wingspan, standing reach, max jump] in cm, from his latest combine before `day`."""
    data = combine_data()
    for year in sorted(data['years'], reverse=True):
        row = data['years'][year].get(str(pid))
        if row and (int(year), 7, 1) <= (day.year, day.month, day.day):
            r = dict(zip(data['fields'], row))
            return [number(r[key], 2.54, 0) for key in ('WINGSPAN', 'STANDING_REACH', 'MAX_VERTICAL_LEAP')]


def availability(rows, day):
    """A recorded DNP is not necessarily medical. Never infer a diagnosis from a gap."""
    if not rows:
        return None
    missed = [i for i, (_, mins, reason) in enumerate(rows) if reason and not mins]
    since = [(date, mins) for date, mins, _ in rows[missed[-1]+1:] if mins] if missed else []
    return [len(missed), (day-since[0][0]).days if since else None, sum(m for _,m in since) if since else None]


def load(conn, players, season, day, cutoff):
    ids = [p['player_id'] for p in players]
    if not ids:
        return {}
    year = int(season[:4])
    prior = f'{year-1}-{year%100:02}'
    games = defaultdict(list)
    # For a player the NBA's listings lack: his age in the latest earlier season.
    ages = {pid: age + year-int(before[:4]) for pid, before, age in conn.execute("""
        SELECT DISTINCT ON (player_id) player_id, season, age FROM core.player_season
        WHERE player_id=ANY(%s) AND season<%s AND gp>0 AND age>0 ORDER BY player_id, season DESC""", (ids, season))}
    for pid, date, mins, reason in conn.execute("""SELECT player_id,game_date,min,dnp_reason FROM live.player_game
            WHERE player_id=ANY(%s) AND game_date<%s AND season=%s AND season_type=2 ORDER BY game_date""",
                                               (ids, day, season)):
        games[pid].append((date,mins,reason))
    # Never use future aggregates.
    bios, speeds = {}, {}
    for kind, yr, at, body in conn.execute("""SELECT endpoint,params->>'season',
            (fetched_at AT TIME ZONE 'America/New_York')::date,body FROM raw.raw_response
        WHERE status='ok' AND params->>'season'=ANY(%s) AND params->>'season_type_all_star'='Regular Season'
          AND (endpoint='LeagueDashPlayerBioStats' OR (endpoint='LeagueDashPtStats'
              AND params->>'pt_measure_type'='SpeedDistance' AND params->>'player_or_team'='Player'
              AND params->>'per_mode_simple'='Totals'))
          AND fetched_at<%s ORDER BY fetched_at""", ([prior,season],cutoff)):
        for r in result_rows(body):
            pid = r.get('PLAYER_ID')
            if pid not in ids:
                continue
            if kind == 'LeagueDashPlayerBioStats':
                bios[pid, yr] = r
            elif yr == season and 0 <= (day-at).days <= 14:
                speeds[pid] = [number(r.get(k)) for k in ('AVG_SPEED_OFF', 'AVG_SPEED_DEF')]
    # Use earlier games' frozen Out listings only. These are observations, not a diagnosis.
    out_games = dict(conn.execute("""SELECT (inj->>'player_id')::bigint, count(DISTINCT s.game_id)
        FROM live.prediction_snapshot s CROSS JOIN LATERAL jsonb_array_elements(s.injuries) inj
        WHERE s.season=%s AND s.game_date<%s AND s.taken_at<%s
          AND inj->>'status'='Out' AND inj->>'player_id'=ANY(%s)
        GROUP BY 1""", (season, day, cutoff, list(map(str,ids)))))
    reports = {}
    if conn.execute("SELECT to_regclass('live.injury_history')").fetchone()[0]:
        for pid, date, part, detail in conn.execute("""SELECT player_id, observed_on,body_part,detail FROM live.injury_history WHERE player_id=ANY(%s)
            AND observed_on<%s AND status='Out' AND (body_part IS NOT NULL OR detail IS NOT NULL)
            ORDER BY player_id, observed_on DESC,espn_id DESC""", (ids,day)):
            # Only controlled medical categories, never free-form notes or identifiers.
            tags = re.findall(r'\b(?:acl|mcl|achilles|ankle|knee|hip|back|foot|hamstring|calf|shoulder|wrist|'
                              r'hand|groin|quad|elbow|finger|leg|fracture|rupture|sprain|strain|tear|surgery|concussion)\b',
                              f'{part} {detail}'.lower())
            if tags:
                reports.setdefault(pid, [(day-date).days, *dict.fromkeys(tags)])
    paths = athleticism.series(conn, ids, season, cutoff) if conn.execute(
        "SELECT to_regclass('live.athleticism')").fetchone()[0] else {}
    result = {}
    for pid in ids:
        yr = season if (pid,season) in bios else prior
        bio = bios.get((pid,yr), {})
        age = number(bio.get('AGE'))
        result[pid] = dict(body=[int(age)+int(yr==prior) if age else ages.get(pid), number(bio.get('PLAYER_HEIGHT_INCHES'),2.54,0),
                                 number(bio.get('PLAYER_WEIGHT'),.45359237,0), *(combine(pid,day) or [None]*3)],
                           speed=speeds.get(pid), avail=[*(availability(games[pid],day) or [None]*3), out_games.get(pid)],
                           out=reports.get(pid))
        path = paths.get(pid)
        if path and path[-1]['season'] == season and path[-1]['score'] is not None \
                and 0 <= (day-dt.date.fromisoformat(path[-1]['date'])).days <= 14:
            result[pid]['dai'] = [path[-1]['score']]
    return result


KEYS = dict(B='body', S='speed', A='avail', O='out', D='dai')
LEGEND = (
    "Body and health after each player, slash-separated; '-' or a missing letter = unknown, never guess. "
    "B age/height cm/weight kg/wingspan cm/standing reach cm/max jump cm (the last three from his draft combine, maybe years ago); "
    "S average mph on offense/defense; "
    "A listed DNPs/days since first appearance after the last DNP/minutes since then/games listed Out this season; "
    "O days since his last recorded Out before today/body part or injury. A DNP is not necessarily an injury. "
    "D activity index 0-100 against similar players, from tracking, not a physical test. "
    "Do not identify anonymous players."
)


def render(profile):
    parts = []
    for label, key in KEYS.items():
        row = profile.get(key)
        if row and any(v is not None for v in row):
            parts.append(label + ':' + '/'.join('-' if v is None else f'{v:g}' if isinstance(v, float) else str(v) for v in row))
    return ' '.join(parts)
