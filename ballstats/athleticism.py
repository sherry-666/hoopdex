"""DAI v1. Season-relative basketball activity proxies, never combine measurements."""
import logging
from collections import Counter, defaultdict
from statistics import mean

import numpy as np
import pandas as pd
from psycopg.types.json import Jsonb

from ballstats.collector import result_rows

log = logging.getLogger(__name__)
# Recovery is reported separately. Normalize the other five original weights by 90.
WEIGHTS = dict(speed=20, burst=20, vertical=15, agility=20, motor=15)
INPUTS = dict(speed=['off_speed', 'def_speed'], burst=['drives', 'rim', 'dunks'],
              vertical=['blocks', 'contested', 'dunks'], agility=['def_speed', 'deflections', 'closeouts'],
              motor=['distance36', 'distance_game'])
MIN_MINUTES = 250
PEAK_MINUTES = 500
MIN_PEERS = 20


def inputs(stats, tracking, rebounds, pace, dunks):
    """Input rates per 36 and at a 100 possession pace where applicable."""
    p = 100 / pace if pace and pace > 0 else None
    def rate(x):
        return x * p if p and x is not None else None
    def div(x, y):
        return x / y if y and y > 0 and x is not None else None
    contests, share = stats.get('contests_36'), stats.get('contest3_share')
    dist = tracking.get('DIST_MILES')
    return dict(off_speed=tracking.get('AVG_SPEED_OFF') or None,
                def_speed=tracking.get('AVG_SPEED_DEF') or None,
                drives=rate(stats.get('drives_36')), rim=stats.get('shot_rim'), dunks=rate(dunks),
                blocks=rate(stats.get('blk_36')),
                contested=div(rebounds.get('REB_CONTEST'), rebounds.get('REB_CHANCES')),
                deflections=rate(stats.get('deflections_36')),
                closeouts=rate(contests*share) if contests is not None and share is not None else None,
                distance36=rate(div(36*dist if dist else None, tracking.get('MIN'))),
                distance_game=rate(div(dist, tracking.get('GP'))))


def score(rows):
    """Match up to 60 peers. Use midranks for ties and shrink early samples towards 50."""
    if not rows:
        return {}
    df = pd.DataFrame.from_dict(rows, orient='index')
    df = df[(df.minutes >= MIN_MINUTES) & (df.gp >= 10)].dropna(subset=['height','usage','touches'])
    if len(df) <= MIN_PEERS:
        return {}
    x = df[['height','usage','touches']].to_numpy(float) / [6, .06, 20]
    distances = ((x[:,None,:]-x[None,:,:])**2).sum(axis=2)
    for key in ['off_role', 'def_role']:
        roles = df[key].to_numpy()
        distances += .5*(roles[:,None] != roles[None,:])
    np.fill_diagonal(distances, np.inf)
    nearest = np.argsort(distances, axis=1, kind='stable')[:,:60]
    pct, index = {}, {}
    for key in sorted({k for keys in INPUTS.values() for k in keys}):
        v = df[key].to_numpy(float)
        peers = v[nearest]
        n = np.isfinite(peers).sum(axis=1)
        mid = (peers < v[:,None]).sum(axis=1) + .5*(peers == v[:,None]).sum(axis=1)
        pct[key] = np.where(np.isfinite(v) & (n >= MIN_PEERS), 100*mid/n.clip(min=1), np.nan)
        # Preserve a ratio scale for the player's historical baseline. Percentile ratios
        # would turn a tiny change near the bottom of the league into a large decline.
        league = np.nanmean(v) if np.isfinite(v).any() else 0
        index[key] = np.clip(v/league,0,3) if league > 0 else np.full(len(v),np.nan)
    def dimensions(metrics):
        frame = pd.DataFrame(metrics, index=df.index)
        return pd.DataFrame({k:frame[cols].mean(axis=1).where(frame[cols].count(axis=1)>=2)
                             for k,cols in INPUTS.items()})
    ranks, levels = dimensions(pct), dimensions(index)
    # Always require all five dimensions for the overall score.
    weight = pd.Series(WEIGHTS)/sum(WEIGHTS.values())
    composite = ranks.dot(weight).dropna()
    league_rank = 100*(composite.rank(method='average')-.5)/len(composite) if len(composite)>=MIN_PEERS else {}
    result = {}
    for pid, row in df.iterrows():
        reliability = min(row.minutes / PEAK_MINUTES, 1)
        detail = {key:round(50 + (v-50)*reliability) for key,v in ranks.loc[pid].dropna().items()}
        level = {key:round(v,5) for key,v in levels.loc[pid].dropna().items()}
        overall = league_rank.get(pid)
        result[pid] = dict(minutes=int(row.minutes), games=int(row.gp), parts=detail, levels=level,
                           score=round(50+(overall-50)*reliability) if overall is not None else None)
    return result


def history(records):
    """One player, seasons ordered oldest first. A season never borrows its future peak."""
    peaks = defaultdict(list)
    out = []
    for season, item in sorted(records):
        levels = item['levels']
        retained = {}
        for key, v in levels.items():
            if item['minutes'] >= PEAK_MINUTES:
                peaks[key] = sorted([*peaks[key],v], reverse=True)[:3]
            if len(peaks[key]) == 3 and mean(peaks[key]) > 0:
                retained[key] = round(100*v/mean(peaks[key]))
        total = None
        if item['score'] is not None and len(retained)==len(WEIGHTS):
            total = round(sum(retained[k]*w for k,w in WEIGHTS.items())/sum(WEIGHTS.values()))
        out.append(dict(season=season, score=item['score'], games=item['games'], minutes=item['minutes'],
                        parts=item['parts'], retention=total, retained=retained))
    return out


def season_inputs(conn, season):
    tracks = {}
    for endpoint, measure, body in conn.execute("""SELECT endpoint,params->>'pt_measure_type',body
        FROM raw.raw_response WHERE status='ok' AND params->>'season'=%s
        AND params->>'season_type_all_star'='Regular Season' AND NOT params ? 'date_from_nullable'
        AND ((endpoint='LeagueDashPtStats' AND params->>'player_or_team'='Player'
            AND params->>'per_mode_simple'='Totals' AND params->>'pt_measure_type' IN ('SpeedDistance','Rebounding'))
          OR (endpoint='LeagueDashPlayerStats' AND params->>'measure_type_detailed_defense'='Advanced'))
        ORDER BY fetched_at""", (season,)):
        tracks[measure or endpoint] = {r['PLAYER_ID']:r for r in result_rows(body)}
    if 'SpeedDistance' not in tracks or 'LeagueDashPlayerStats' not in tracks:
        return {}
    shot = conn.execute("""SELECT body FROM raw.raw_response WHERE status='ok' AND endpoint='ShotChartDetail'
        AND params->>'season_nullable'=%s AND params->>'season_type_all_star'='Regular Season'
        AND params->>'player_id'='0' AND params->>'team_id'='0' ORDER BY fetched_at DESC LIMIT 1""",
                        (season,)).fetchone()
    dunks, seen = Counter(), set()
    for rs in (shot[0].get('resultSets',[]) if shot else []):
        if rs['name'] != 'Shot_Chart_Detail':
            continue
        player, action = [rs['headers'].index(k) for k in ('PLAYER_ID','ACTION_TYPE')]
        for r in rs['rowSet']:
            seen.add(r[player])
            if 'dunk' in (r[action] or '').lower():
                dunks[r[player]] += 1
    rows = {}
    for pid, gp, mins, stats, off, defense in conn.execute("""SELECT s.player_id,s.gp,s.minutes,s.stats,
        o.family_id,d.family_id FROM feat.player_stats s
        JOIN feat.player_role o USING (player_id,season) JOIN feat.player_role d USING (player_id,season)
        WHERE s.season=%s AND o.side='offense' AND d.side='defense' AND s.minutes>0 ORDER BY s.player_id""", (season,)):
        speed = tracks['SpeedDistance'].get(pid,{})
        pace = tracks['LeagueDashPlayerStats'].get(pid,{}).get('PACE')
        row = inputs(stats, speed, tracks.get('Rebounding',{}).get(pid,{}), pace,
                     36*dunks[pid]/mins if pid in seen else None)
        rows[pid] = dict(row, minutes=mins, gp=gp, height=stats.get('height_cm'), usage=stats.get('usg_pct'),
                         touches=stats.get('touches_36'), off_role=off, def_role=defense)
    return rows


def refresh(conn):
    """Run only after a role rebuild or for seasons without a stored reading."""
    seasons = conn.execute("""SELECT r.season,max(r.created_at) FROM feat.player_role r
        LEFT JOIN (SELECT season,max(source_at) AS stamp FROM live.athleticism GROUP BY season) a USING (season)
        WHERE r.season BETWEEN '2015-16' AND '2099-00'
        GROUP BY r.season,a.stamp HAVING a.stamp IS NULL OR max(r.created_at)>a.stamp
        ORDER BY r.season DESC""").fetchall()
    for season, source_at in seasons:
        try:
            with conn.transaction():
                results = score(season_inputs(conn,season))
                with conn.cursor() as cur:
                    cur.executemany("""INSERT INTO live.athleticism(season,player_id,source_at,metrics)
                        VALUES (%s,%s,%s,%s) ON CONFLICT(season,player_id,observed_on) DO UPDATE
                        SET source_at=excluded.source_at,metrics=excluded.metrics,calculated_at=now()""",
                        [(season,int(pid),source_at,Jsonb(data)) for pid,data in results.items()])
            print("DAI",season,len(results),"players",sum(r['score'] is not None for r in results.values()),"complete")
        except Exception:
            log.exception("DAI refresh failed for %s",season)


def series(conn, ids, season, cutoff):
    """Every reading must actually have existed by the requested cutoff."""
    from psycopg.rows import tuple_row
    data = defaultdict(list)
    with conn.cursor(row_factory=tuple_row) as cur:
        cur.execute("""SELECT player_id,season,metrics,observed_on FROM live.athleticism
            WHERE player_id=ANY(%s) AND season<=%s AND calculated_at<%s
            ORDER BY player_id,season,calculated_at DESC""", (ids,season,cutoff))
        for pid,yr,item,day in cur:
            data[pid].append((yr,item,day))
    results = {}
    for pid, records in data.items():
        latest = {}
        for yr,item,day in records:
            latest.setdefault(yr,(item,day))
        path = history([(yr,item) for yr,(item,_) in latest.items()])
        for point in path:
            point['date'] = latest[point['season']][1].isoformat()
        current = path[-1] if path[-1]['season']==season else None
        if current and current['score'] is not None:
            # Compare cumulative readings, never pretend these are single-game scores.
            earlier = {m['games']:m['score'] for y,m,_ in reversed(records) if y==season and m['score'] is not None}
            current['changes'] = {str(gap):current['score']-earlier[current['games']-gap]
                                  for gap in (5,15,30) if current['games']-gap in earlier}
        results[pid] = path
    return results


def recovery(rows):
    """Workload around the latest documented Out listing. Never imply medical clearance."""
    out = next((i for i,(day,mins,listed) in enumerate(rows) if listed and not mins),None)
    if out is None:
        return None
    after = [m for _,m,_ in reversed(rows[:out]) if m]
    before = [m for _,m,_ in rows[out+1:] if m][:20]
    return dict(out=rows[out][0].isoformat(), before=round(mean(before),1) if before else None,
                baseline=len(before), returned=len(after),
                after={str(n):round(mean(after[:n]),1) for n in (5,15,30) if len(after)>=n})
