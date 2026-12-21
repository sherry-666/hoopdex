"""Replay a fixed, experimental role adjustment against archived picks. No model calls."""
import math
from concurrent.futures import ThreadPoolExecutor
from statistics import NormalDist, mean

import requests

API = "https://hoopedia.xyz/api"


def adjustment(team):
    # One point per 30 additional minutes at score 70 vs 50, capped at +/- 2.
    effect = sum(max(0, r['min']-r['baseline']) * (r['score']-50)
                 for r in team['rows'] if r['score'] is not None)
    return max(-2, min(2, effect/600))


def replay(g):
    url = f"{API}/opportunity/{g['away']}/{g['home']}?date={g['game_date']}"
    response = requests.get(url, timeout=20)
    response.raise_for_status()
    teams = response.json()
    if not all(t['rows'] for t in teams.values()):
        return None
    major = max(t['major'] for t in teams.values())
    home = g['home_win']
    delta = adjustment(teams[g['home']])-adjustment(teams[g['away']])
    alt = NormalDist().cdf(NormalDist().inv_cdf(home)+delta/12.5) if 0 < home < 1 else home
    return major, home, alt, int(g['home']==g['winner'])


def report(results):
    for label, rows in [('all', results), ('2+ missing 24 MPG', [r for r in results if r[0]>=2])]:
        if not rows:
            continue
        print(label, len(rows))
        for i in (1,2):
            print('base' if i==1 else 'shadow', 'wins',sum((r[i]>=.5)==r[3] for r in rows),
                  'brier', round(mean((r[i]-r[3])**2 for r in rows),6))
        diff = [(r[2]-r[3])**2-(r[1]-r[3])**2 for r in rows]
        print('paired delta',round(mean(diff),6), 'SE',round(math.sqrt(mean((d-mean(diff))**2 for d in diff)/len(diff)),6))


if __name__ == '__main__':
    games = requests.get(API+'/record', timeout=20).json()['games']
    with ThreadPoolExecutor(2) as pool:
        results = [r for r in pool.map(replay,games) if r]
    print('skipped',len(games)-len(results))
    report(results)
