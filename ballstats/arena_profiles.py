"""V6 player context. Only numeric measurements and structured history enter the brief."""
from collections import Counter, defaultdict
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
    data = combine_data()
    for year in sorted(data['years'], reverse=True):
        row = data['years'][year].get(str(pid))
        if not row or (int(year), 7, 1) > (day.year, day.month, day.day):
            continue
        r = dict(zip(data['fields'], row))
        def cm(key):
            return number(r[key], 2.54)
        def reach(key):
            if cm('STANDING_REACH') and cm(key):
                return number(float(r['STANDING_REACH']) + float(r[key]), 2.54)
        return [day.year-int(year), cm('WINGSPAN'), cm('STANDING_REACH'), cm('STANDING_VERTICAL_LEAP'),
                cm('MAX_VERTICAL_LEAP'), reach('STANDING_VERTICAL_LEAP'), reach('MAX_VERTICAL_LEAP'),
                number(r['LANE_AGILITY_TIME'], digits=2), number(r['MODIFIED_LANE_AGILITY_TIME'], digits=2),
                number(r['THREE_QUARTER_SPRINT'], digits=2), cm('HAND_LENGTH'), cm('HAND_WIDTH'),
                number(r['BODY_FAT_PCT']), cm('HEIGHT_WO_SHOES'), number(r['WEIGHT'], .45359237)]


def career(rows):
    # A TOT row already includes every team stint of that season.
    seasons = defaultdict(list)
    for row in rows:
        seasons[row['season'], row['season_type']].append(row)
    lines = defaultdict(list)
    for (_, kind), group in seasons.items():
        total = [r for r in group if r['team'] == 'TOT']
        lines[kind].append(Counter({k: sum(r[k] or 0 for r in total or group)
                                    for k in ('gp','pts','reb','ast','fga','fta')}))
    regular = lines['regular']
    if not regular:
        return None
    stats = sum(regular, Counter())
    shots = 2*(stats['fga'] + .44*stats['fta'])
    return [len(regular), *[round(stats[k]/stats['gp'], 1) for k in ('pts','reb','ast')],
            round(100*stats['pts']/shots, 1) if shots else None,
            max((round(r['pts']/r['gp'], 1) for r in regular if r['gp'] >= 30), default=None),
            sum(r['gp'] for r in lines['playoffs']) or None]


def movement(r):
    if r and r.get('GP') and r['GP'] > 0:
        return [r['GP'], *[number(r.get(k), digits=2) for k in ('AVG_SPEED','AVG_SPEED_OFF','AVG_SPEED_DEF')],
                number(r.get('DIST_MILES'), 1/r['GP'], 2)]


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
    history, games = defaultdict(list), defaultdict(list)
    cursor = conn.execute("""SELECT player_id,season,season_type,team,age,gp,pts,reb,ast,fga,fta
        FROM core.player_season WHERE player_id=ANY(%s) AND season<%s AND gp>0 ORDER BY season DESC""",
                          (ids, season))
    keys = [c.name for c in cursor.description]
    for row in cursor:
        history[row[0]].append(dict(zip(keys,row)))
    for pid, date, mins, reason in conn.execute("""SELECT player_id,game_date,min,dnp_reason FROM live.player_game
            WHERE player_id=ANY(%s) AND game_date<%s AND season=%s AND season_type=2 ORDER BY game_date""",
                                               (ids, day, season)):
        games[pid].append((date,mins,reason))
    # Keep last year's physical listing separate from current movement. Never use future aggregates.
    bios, tracking = {}, {}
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
            elif yr == prior or 0 <= (day-at).days <= 14:
                tracking[pid, yr] = movement(r)
    # Use earlier games' frozen Out listings only. These are observations, not a diagnosis.
    out_games = dict(conn.execute("""SELECT (inj->>'player_id')::bigint, count(DISTINCT s.game_id)
        FROM live.prediction_snapshot s CROSS JOIN LATERAL jsonb_array_elements(s.injuries) inj
        WHERE s.season=%s AND s.game_date<%s AND s.taken_at<%s
          AND inj->>'status'='Out' AND inj->>'player_id'=ANY(%s)
        GROUP BY 1""", (season, day, cutoff, list(map(str,ids)))))
    reports, major = {}, {}
    if conn.execute("SELECT to_regclass('live.injury_history')").fetchone()[0]:
        for pid, date, part, detail in conn.execute("""SELECT player_id, observed_on,body_part,detail FROM live.injury_history WHERE player_id=ANY(%s)
            AND observed_on<%s AND status='Out' AND (body_part IS NOT NULL OR detail IS NOT NULL)
            ORDER BY player_id, observed_on DESC,espn_id DESC""", (ids,day)):
            # Only controlled medical categories, never free-form notes or identifiers.
            tags = re.findall(r'\b(?:acl|mcl|achilles|ankle|knee|hip|back|foot|hamstring|calf|shoulder|wrist|'
                              r'hand|groin|quad|elbow|finger|leg|fracture|rupture|sprain|strain|tear|surgery|concussion)\b',
                              f'{part} {detail}'.lower())
            if tags:
                observation = [(day-date).days, *dict.fromkeys(tags)]
                reports.setdefault(pid, observation)
                if {'fracture', 'tear', 'surgery', 'rupture'} & set(tags):
                    major.setdefault(pid, observation)
    # A coarse percentile limits precision while preserving a scoring baseline.
    ranks = dict(conn.execute("""WITH stints AS (
            SELECT player_id, season, team, pts, gp,
                   bool_or(team='TOT') OVER (PARTITION BY player_id, season) AS has_total
            FROM core.player_season WHERE season<%s AND season_type='regular' AND gp>0
        ), qualified AS (
            SELECT player_id, sum(pts)::float/sum(gp) AS ppg FROM stints
            WHERE NOT has_total OR team='TOT' GROUP BY player_id HAVING sum(gp)>=100
        ), ranked AS (
            SELECT player_id, percent_rank() OVER (ORDER BY ppg) AS pct FROM qualified
        ) SELECT player_id, round(pct*10)::int*10 FROM ranked WHERE player_id=ANY(%s)""", (season,ids)))
    paths = athleticism.series(conn, ids, season, cutoff) if conn.execute(
        "SELECT to_regclass('live.athleticism')").fetchone()[0] else {}
    result = {}
    for pid in ids:
        yr = season if (pid,season) in bios else prior
        bio = bios.get((pid,yr), {})
        age = number(bio.get('AGE'))
        if age:
            age = int(age) + int(yr==prior)
        else:
            age = next((r['age'] + year-int(r['season'][:4]) for r in history[pid] if r['age']),None)
        production = career(history[pid])
        if production:
            production.append(ranks.get(pid))
        health = availability(games[pid],day) or [None,None,None]
        health.append(out_games.get(pid))
        result[pid] = dict(body=[age, number(bio.get('PLAYER_HEIGHT_INCHES'),2.54),
                                 number(bio.get('PLAYER_WEIGHT'),.45359237), int(yr==prior) if bio else None],
                           test=combine(pid,day), move=tracking.get((pid,season)), prev=tracking.get((pid,prior)),
                           career=production, avail=health, out=reports.get(pid),
                           major=major.get(pid) if major.get(pid) != reports.get(pid) else None)
        path = paths.get(pid)
        if path and path[-1]['season'] == season and path[-1]['score'] is not None:
            import datetime as dt
            point = path[-1]
            if 0 <= (day-dt.date.fromisoformat(point['date'])).days <= 14:
                result[pid]['dai'] = [point['score'], *[point['parts'][k] for k in athleticism.WEIGHTS],
                                      point['retention'], point['changes'].get('5'), point['changes'].get('15')]
    return result


LEGEND = (
    "Profile after each player, slash-separated; '-' = unknown, never guess. "
    "B approx season age/cm/kg/listing seasons ago; C prior seasons/career PPG/RPG/APG/TS%/peak PPG (30+ GP)/playoff GP/prior career PPG percentile (100+ GP, rounded); "
    "M current and P prior season tracking GP/avg/off/def mph/miles per game. "
    "A listed DNPs/days since first appearance after last DNP/minutes since then/games listed Out in available pregame snapshots this season; O latest recorded prior Out days ago/body or injury. "
    "H earlier recorded Out with explicit tear/rupture/fracture/surgery, same format. History partial; DNP is not necessarily injury. "
    "T combine years ago/span/reach/standing jump/max jump/estimated standing and max jump touches (cm)/"
    "lane agility/modified lane/three-quarter sprint (s)/hand length/width (cm)/fat%/barefoot cm/kg. "
    "Old tests are not current athleticism; no direct lateral speed. Consider age, role, sample and injury uncertainty. "
    "D DAI activity index/pace of movement/burst/vertical activity/agility/work rate (0-100 vs similar players; "
    "under 500 min shrunk to 50)/personal peak retention % (three best seasons per dimension)/"
    "index change over 5/15 appearances. Proxies, not physical tests. Avoid double counting inputs. "
    "Do not identify anonymous players."
)


def render(profile):
    def series(key):
        row = profile.get(key)
        return '/'.join('-' if v is None else str(v) for v in row) if row and any(v is not None for v in row) else '-'
    keys = dict(B='body', C='career', M='move', P='prev', A='avail', O='out', T='test')
    if profile.get('dai'):
        keys['D'] = 'dai'
    if profile.get('major'):
        keys['H'] = 'major'
    return ' '.join(label+':'+series(key) for label,key in keys.items())
