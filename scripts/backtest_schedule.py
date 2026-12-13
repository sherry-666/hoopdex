"""Do rest, travel, altitude or recent form add anything to the game predictor? (leave-one-season-out, 2011-12..2023-24)

Baseline = the running team rating (predict.py RATING_GAIN / CARRY / CAP) + home edge + back-to-back. Each group of
schedule factors is added alone, then all together; coefficients are fit on the other seasons (OLS on margin, probit
with the training residual sd). Data: regular_season_totals_2010_2024.csv from github.com/NocturneBear/NBA-Data-2010-2024
(team game logs, one row per team per game); pass its path as the first argument. Bubble games (after 2020-07-01) are left out.

Result (15340 games; baseline accuracy 0.6593, Brier 0.2138; change in Brier x1e-4, - = better, +/- 1 se):
  rest      rest-day gap, 3 games in 4 nights, 4 in 5, long layoff     acc +0.20pp   Brier -0.4 +/- 0.9
  road trip trip length, last game of a trip, first game home           acc -0.03pp   Brier +0.2
  travel    km flown, km on a back-to-back, time zones crossed          acc +0.08pp   Brier +0.3
  altitude  home game at DEN or UTA                                     acc +0.02pp   Brier -1.0 +/- 0.8
  form      mean residual of the last 10 games (vs the rating)          acc +0.05pp   Brier -2.0 +/- 0.7
  all                                                                   acc +0.38pp   Brier -2.8 +/- 1.5
Fitted (all, points): altitude +1.49 +/- 0.42, form -0.05 per point (the rating already has it; a little mean reversion),
rest +0.33/day +/- 0.17, 3-in-4 +0.36 +/- 0.20, km on a back-to-back +0.54/1000km +/- 0.35, the rest within noise.
2018-19..2023-24 only (6971 games): altitude +2.07, Brier -2.8 +/- 1.5 alone; rest and travel nothing.
This season's 296 stored predictions (Oct 29..Dec 12) are too few to confirm or reject any of these.
Kept: altitude (predict.ALTITUDE = 1.5). Questionable (day-to-day) players are not tested here: that needs the stored
injury lists and who actually played."""
import sys, math
import numpy as np, pandas as pd
from scipy.stats import norm

GAIN, CARRY, CAP, HFA_R = 0.06, 0.5, 20.0, 2.0
ARENA = {  # lat, lon, standard UTC offset
 'ATL':(33.757,-84.396,-5),'BOS':(42.366,-71.062,-5),'BKN':(40.683,-73.976,-5),'NJN':(40.734,-74.171,-5),
 'CHA':(35.225,-80.839,-5),'CHI':(41.881,-87.674,-6),'CLE':(41.496,-81.688,-5),'DAL':(32.790,-96.810,-6),
 'DEN':(39.749,-105.008,-7),'DET':(42.45,-83.15,-5),'GSW':(37.76,-122.30,-8),'HOU':(29.751,-95.362,-6),
 'IND':(39.764,-86.155,-5),'LAC':(34.043,-118.267,-8),'LAL':(34.043,-118.267,-8),'MEM':(35.138,-90.051,-6),
 'MIA':(25.781,-80.188,-5),'MIL':(43.045,-87.917,-6),'MIN':(44.980,-93.276,-6),'NOH':(29.949,-90.082,-6),
 'NOP':(29.949,-90.082,-6),'NYK':(40.751,-73.993,-5),'OKC':(35.463,-97.515,-6),'ORL':(28.539,-81.384,-5),
 'PHI':(39.901,-75.172,-5),'PHX':(33.446,-112.071,-7),'POR':(45.532,-122.667,-8),'SAC':(38.580,-121.500,-8),
 'SAS':(29.427,-98.438,-6),'TOR':(43.643,-79.379,-5),'UTA':(40.768,-111.901,-7),'WAS':(38.898,-77.021,-5)}

def km(a, b):
    (la1, lo1, _), (la2, lo2, _) = ARENA[a], ARENA[b]
    p1, p2, dl = math.radians(la1), math.radians(la2), math.radians(lo2 - lo1)
    c = math.sin(p1)*math.sin(p2) + math.cos(p1)*math.cos(p2)*math.cos(dl)
    return 6371*math.acos(max(-1, min(1, c)))

def team_features(g):
    """g: games with date, season, h, a. Returns per (game index, side) features from each team's own schedule."""
    rows = []
    for side in ('h', 'a'):
        t = g[['season', 'date', side]].rename(columns={side: 'team'}).copy()
        t['idx'], t['side'], t['venue'] = g.index, side, g.h
        rows.append(t)
    s = pd.concat(rows).sort_values(['team', 'date']).reset_index(drop=True)
    out = {}
    for (season, team), x in s.groupby(['season', 'team'], sort=False):
        dates = list(x.date); venues = list(x.venue); sides = list(x.side); idxs = list(x.idx)
        n = len(dates)
        for i in range(n):
            d = dates[i]
            gap = (d - dates[i-1]).days if i else 9
            rest = gap - 1
            in4 = sum(1 for j in range(max(0, i-3), i+1) if (d - dates[j]).days <= 3)
            in5 = sum(1 for j in range(max(0, i-4), i+1) if (d - dates[j]).days <= 4)
            road = sides[i] == 'a'
            # consecutive games on the same side ending here
            k = 1
            while i-k >= 0 and sides[i-k] == sides[i]:
                k += 1
            nxt_home = (i == n-1) or sides[i+1] == 'h'
            prev_trip = 0     # length of the road trip just ended, for a team's first home game back
            if not road and i and sides[i-1] == 'a':
                j = i-1
                while j >= 0 and sides[j] == 'a':
                    j -= 1
                prev_trip = i-1-j
            prev_v = venues[i-1] if i else venues[i]
            dist = km(prev_v, venues[i]) if i else 0.0
            tz = ARENA[venues[i]][2] - ARENA[prev_v][2]   # +: moved east
            out[(idxs[i], sides[i])] = dict(rest=rest, b2b=rest == 0, g3in4=in4 >= 3, g4in5=in5 >= 4,
                trip_k=k if road else 0, trip_last=road and k >= 4 and nxt_home, home_back=prev_trip >= 4,
                dist=dist/1000, tz_east=max(tz, 0), tz_west=max(-tz, 0), first=i == 0)
    return out

def build(g):
    g = g.sort_values(['date', 'gid']).reset_index(drop=True)
    # running rating and recent form (residual vs rating over the last 10 games)
    R, cur = {}, None
    resid = {}
    rgap = np.zeros(len(g)); form_h = np.zeros(len(g)); form_a = np.zeros(len(g)); n_h = np.zeros(len(g)); n_a = np.zeros(len(g))
    for i, (y, h, a, m) in enumerate(zip(g.season, g.h, g.a, g.m)):
        if y != cur:
            cur, mean = y, (np.mean(list(R.values())) if R else 0.0)
            R = {t: CARRY*(r-mean) for t, r in R.items()}; resid = {}
        rh, ra = R.get(h, 0.0), R.get(a, 0.0)
        rgap[i] = rh - ra
        lh, la = resid.get(h, [])[-10:], resid.get(a, [])[-10:]
        form_h[i], form_a[i] = (np.mean(lh) if lh else 0.0), (np.mean(la) if la else 0.0)
        n_h[i], n_a[i] = len(lh), len(la)
        e = m - (HFA_R + rh - ra)
        resid.setdefault(h, []).append(e); resid.setdefault(a, []).append(-e)
        ec = max(-CAP, min(CAP, e))
        R[h], R[a] = rh + GAIN*ec, ra - GAIN*ec
    g['rgap'], g['form'] = rgap, form_h - form_a
    g['form_n'] = np.minimum(n_h, n_a)
    tf = team_features(g)
    for k in ['rest', 'b2b', 'g3in4', 'g4in5', 'trip_k', 'trip_last', 'home_back', 'dist', 'tz_east', 'tz_west', 'first']:
        g[k+'_h'] = [float(tf[(i, 'h')][k]) for i in g.index]
        g[k+'_a'] = [float(tf[(i, 'a')][k]) for i in g.index]
    g['b2b'] = g.b2b_a - g.b2b_h                         # + favours home
    g['rest_adv'] = np.clip(g.rest_h, 0, 3) - np.clip(g.rest_a, 0, 3)
    g['g3in4'] = g.g3in4_a - g.g3in4_h
    g['g4in5'] = g.g4in5_a - g.g4in5_h
    g['rust'] = (g.rest_h >= 4).astype(float) - (g.rest_a >= 4)   # long layoff (not season opener)
    g.loc[(g.first_h == 1) | (g.first_a == 1), 'rust'] = 0
    g['trip_last'] = g.trip_last_a
    g['trip_len'] = np.clip(g.trip_k_a - 1, 0, 5)          # away team's games already on this road trip
    g['home_back'] = g.home_back_h
    g['dist'] = g.dist_a - g.dist_h                        # thousands of km since previous game
    g['dist_b2b'] = g.dist_a*g.b2b_a - g.dist_h*g.b2b_h
    g['tz'] = (g.tz_east_a + g.tz_west_a) - (g.tz_east_h + g.tz_west_h)
    g['tz_east'] = g.tz_east_a - g.tz_east_h
    g['altitude'] = g.h.isin(['DEN', 'UTA']).astype(float)
    return g

def load_hist():
    d = pd.read_csv(sys.argv[1], usecols=['SEASON_YEAR', 'TEAM_ABBREVIATION', 'GAME_ID', 'GAME_DATE', 'MATCHUP', 'PLUS_MINUS'])
    d = d[d.MATCHUP.str.contains(' vs. ')]
    g = pd.DataFrame({'season': d.SEASON_YEAR, 'gid': d.GAME_ID, 'date': pd.to_datetime(d.GAME_DATE).dt.date,
                      'h': d.TEAM_ABBREVIATION, 'a': d.MATCHUP.str.split(' vs. ').str[1], 'm': d.PLUS_MINUS.astype(float)})
    return build(g)

FACTORS = {
 'rest': ['rest_adv', 'g3in4', 'g4in5', 'rust'],
 'road trip': ['trip_len', 'trip_last', 'home_back'],
 'travel': ['dist', 'dist_b2b', 'tz', 'tz_east'],
 'altitude': ['altitude'],
 'form': ['form'],
}

def fit_eval(tr, te, cols):
    X = lambda x: np.column_stack([np.ones(len(x))] + [x[c].values for c in cols])
    beta, *_ = np.linalg.lstsq(X(tr), tr.m.values, rcond=None)
    sig = np.std(tr.m.values - X(tr) @ beta)
    p = norm.cdf(X(te) @ beta / sig); y = (te.m.values > 0).astype(float)
    return p, y, beta, sig

def score(p, y):
    p = np.clip(p, 1e-6, 1-1e-6)
    return dict(acc=((p >= .5) == (y == 1)), brier=(p-y)**2, ll=-(y*np.log(p)+(1-y)*np.log(1-p)))

if __name__ == '__main__':
    g = load_hist()
    g = g[~((g.season == '2019-20') & (pd.to_datetime(g.date) >= '2020-07-01'))]   # Orlando bubble: no home court
    ev = g[g.season != '2010-11']
    base = ['rgap', 'b2b']
    models = {'baseline': base}
    for k, cols in FACTORS.items():
        models['+'+k] = base + cols
    models['+all'] = base + sum(FACTORS.values(), [])
    res = {}
    seasons = sorted(ev.season.unique())
    for name, cols in models.items():
        acc = []; br = []; ll = []
        for s in seasons:
            tr, te = g[(g.season != s) & (g.season != '2010-11')], ev[ev.season == s]
            p, y, *_ = fit_eval(tr, te, cols)
            sc = score(p, y); acc += list(sc['acc']); br += list(sc['brier']); ll += list(sc['ll'])
        res[name] = (np.array(acc, float), np.array(br), np.array(ll))
    b = res['baseline']
    print(f"games {len(b[0])}")
    for name, (a, br, ll) in res.items():
        da, db, dl = a-b[0], br-b[1], ll-b[2]
        se = lambda v: v.std()/math.sqrt(len(v))
        print(f"{name:12s} acc {a.mean():.4f} ({da.mean()*100:+.2f}±{se(da)*100:.2f})  brier {br.mean():.4f} ({db.mean()*1e4:+.1f}±{se(db)*1e4:.1f}e-4)  logloss {ll.mean():.4f} ({dl.mean()*1e4:+.1f}±{se(dl)*1e4:.1f}e-4)")
    # coefficients on all evaluation seasons
    for name in ['+all'] + ['+'+k for k in FACTORS]:
        cols = models[name]
        p, y, beta, sig = fit_eval(ev, ev, cols)
        X = np.column_stack([np.ones(len(ev))] + [ev[c].values for c in cols])
        r = ev.m.values - X @ beta
        cov = np.linalg.inv(X.T @ X) * r.var()
        print(name, 'sigma', round(sig, 2), {c: f"{v:.2f}±{s:.2f}" for c, v, s in zip(['const']+cols, beta, np.sqrt(np.diag(cov)))})
