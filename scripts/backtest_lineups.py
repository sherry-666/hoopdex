"""Backtest two changes to the game predictor on 2016-17..2025-26 (leave-one-season-out, same games as
backtest_predictor.py):

  1. A running team rating instead of the raw recent-form average. pred = HFA + R_home - R_away;
     after each game both ratings move by GAIN x (margin - pred), the error capped at CAP points; a new season
     starts from CARRY x last season's rating. Unlike the mean of the last 20 margins it knows who the games were
     against and where, and it remembers last season.
  2. Per-game rosters from player game logs (LeagueGameFinder, players; fetched once per season and cached):
     who actually played that night, weighted by expected minutes (running average of the minutes in games played),
     quality = last season's OVR blended with the season-to-date game score per 36 (minutes / (minutes + 600)).
       recent   strength of everyone seen in the team's last RECENT_GAMES games (plus tonight's players)
       short    tonight's players minus `recent`: absences of up to RECENT_GAMES games
       long     `recent` minus everyone who has played for the team this season: longer absences

Results (11975 games):
                                             acc   logloss   rmse
  roster + b2b + shrunk form 20 (current)   .655   .6184    13.52
  roster + b2b + running rating             .658   .6156    13.46
  recent + short + b2b + running rating     .667   .6067    13.28      (+1.1 points of accuracy, se 0.3)
Margin points per rating point: recent 1.03, short 1.60, long 1.11 (season roster 1.01), running rating 0.61,
back-to-back 1.9, home 1.9. So an absence costs about 1.6x its minutes-reshuffle while it is new and about 1.1x
once the team has played five games without the player: by then the rating has seen it.
Game score alone as player quality is worse than OVR (.6084), and adds nothing next to it.
"Who played" is known only after the fact; live, the injury report stands in for it.

Run: .venv/bin/python scripts/backtest_lineups.py     (the first run fetches 11 requests from stats.nba.com)
"""

import collections
import math

import numpy as np
import pandas as pd
import psycopg

import backtest_predictor as bp
from ballstats import config, predict
from ballstats.collector import Collector, result_rows

GAIN, CARRY, CAP, HFA = predict.RATING_GAIN, predict.RATING_CARRY, predict.RATING_CAP, predict.HOME_EDGE
RECENT_GAMES = predict.RECENT_GAMES
MINUTES_GAIN = 0.25         # expected minutes move this share of the way to each game's minutes
NUM_ROTATION = 9
QUALITY_MIN = 600.0         # in-season share of a player's quality = minutes / (minutes + this)
ROOKIE_MIN = 250.0          # without a previous season: shrunk toward replacement level instead
MID, SD = 77.0, 6.5         # the OVR scale
RENAMED = {"NOH": "NOP", "NJN": "BKN"}


def running_rating(g: pd.DataFrame) -> np.ndarray:
    """Pre-game R_home - R_away for every game of g (date order, all seasons)."""
    R, cur, out = {}, None, np.zeros(len(g))
    for i, (y, h, a, m) in enumerate(zip(g.y, g.h, g.a, g.m)):
        if y != cur:
            cur, mean = y, (np.mean(list(R.values())) if R else 0.0)
            R = {t: CARRY * (r - mean) for t, r in R.items()}
        rh, ra = R.get(h, 0.0), R.get(a, 0.0)
        out[i] = rh - ra
        e = max(-CAP, min(CAP, m - (HFA + rh - ra)))
        R[h], R[a] = rh + GAIN * e, ra - GAIN * e
    return out


def load(conn):
    g = pd.DataFrame(conn.execute(
        "SELECT season, game_date, team, opp, team_score - opp_score FROM live.game WHERE home AND completed"
        " AND season_type = 2 AND team_score IS NOT NULL ORDER BY game_date, game_id").fetchall(),
        columns=["season", "date", "h", "a", "m"]).astype({"m": float})
    g["y"] = g.season.str[:4].astype(int)
    c, rows = Collector(conn), []
    for y in range(bp.FIRST - 1, bp.LAST + 1):
        body = c.fetch("LeagueGameFinder", {"player_or_team_abbreviation": "P", "season_nullable": bp.season_str(y),
                                            "season_type_nullable": "Regular Season", "league_id_nullable": "00"})
        rows += result_rows(body)
    pg = pd.DataFrame(rows)
    pg["date"] = pd.to_datetime(pg.GAME_DATE).dt.date
    pg["team"] = pg.TEAM_ABBREVIATION.replace(RENAMED)
    pg["y"] = pg.SEASON_ID.astype(str).str[1:].astype(int)
    pg = pg[pg.MIN.fillna(0) > 0].sort_values(["date", "GAME_ID"]).reset_index(drop=True)
    f = lambda col: pg[col].fillna(0).astype(float)
    pg["gs"] = (f("PTS") + 0.4 * f("FGM") - 0.7 * f("FGA") - 0.4 * (f("FTA") - f("FTM")) + 0.7 * f("OREB")
                + 0.3 * f("DREB") + f("STL") + 0.7 * f("AST") + 0.7 * f("BLK") - 0.4 * f("PF") - f("TOV"))
    rating = pd.DataFrame(conn.execute("SELECT season, player_id, ovr, minutes, gp FROM feat.player_rating").fetchall(),
                          columns=["season", "pid", "ovr", "min", "gp"]).astype({"ovr": float, "min": float})
    return g, pg, rating


def rosters(pg: pd.DataFrame, rating: pd.DataFrame) -> dict:
    """(date, team) -> strength of tonight's players, of the recently seen roster and of the season's roster,
    each from what was known before the game."""
    nxt = rating.season.str[:4].astype(int) + 1                                   # keyed by the season after
    prior_ovr = dict(zip(zip(nxt, rating.pid), rating.ovr))
    prior_mpg = dict(zip(zip(nxt, rating.pid), rating["min"] / rating.gp.clip(lower=1)))
    repl = {y + 1: float(r.ovr.quantile(bp.REPLACEMENT_Q)) for y, r in rating.groupby(rating.season.str[:4].astype(int))}
    # League game score per 36 of the previous season (500+ minute players, minutes-weighted): mean and sd.
    ps = pg.groupby(["y", "PLAYER_ID"]).agg(gs=("gs", "sum"), m=("MIN", "sum")).reset_index()
    ps = ps[ps.m >= 500].assign(g36=lambda x: x.gs * 36 / x.m)
    norm = {}
    for y, x in ps.groupby("y"):
        mu = float(np.average(x.g36, weights=x.m))
        norm[y + 1] = (mu, float(np.sqrt(np.average((x.g36 - mu) ** 2, weights=x.m))))

    out, cur = {}, None
    for (y, date, team), x in pg.groupby(["y", "date", "team"], sort=False):
        if y != cur:
            cur, emin, seen, cum, played = y, {}, {}, {}, collections.Counter()
        n = played[team]

        def quality(p):
            base, (gs, m) = prior_ovr.get((y, p)), cum.get(p, (0.0, 0.0))
            if y not in norm or m < 30:
                return base if base is not None else repl[y]
            now = MID + SD * (gs * 36 / m - norm[y][0]) / norm[y][1]
            if base is None:
                return (m * now + ROOKIE_MIN * repl[y]) / (m + ROOKIE_MIN)
            return (m * now + QUALITY_MIN * base) / (m + QUALITY_MIN)

        minutes = lambda p: emin.get(p, prior_mpg.get((y, p), 12.0))

        def strength(players):
            top = sorted(players, key=minutes, reverse=True)[:NUM_ROTATION]
            w = np.array([minutes(p) for p in top])
            return float(np.dot(w, [quality(p) for p in top]) / w.sum())

        tonight = set(x.PLAYER_ID)
        mine = {p: n - k for p, (t, k) in seen.items() if t == team}      # team games since he last played for it
        out[(date, team)] = {"play": strength(tonight),
                             "recent": strength({p for p, gap in mine.items() if gap <= RECENT_GAMES} | tonight),
                             "season": strength(set(mine) | tonight)}
        for p, m, gs in zip(x.PLAYER_ID, x.MIN.astype(float), x.gs):
            emin[p] = m if p not in emin and (y, p) not in prior_mpg else minutes(p) + MINUTES_GAIN * (m - minutes(p))
            seen[p] = (team, n)
            c = cum.setdefault(p, [0.0, 0.0])
            c[0] += gs
            c[1] += m
        played[team] += 1
    return out


def build() -> pd.DataFrame:
    df = bp.build().reset_index(drop=True)
    with psycopg.connect(config.DSN, autocommit=True) as conn:
        g, pg, rating = load(conn)
    r = pd.Series(running_rating(g), index=pd.MultiIndex.from_arrays([g.date, g.h]))
    df["R"] = r[~r.index.duplicated()].reindex(pd.MultiIndex.from_arrays([df.date, df.h])).to_numpy()
    feat = rosters(pg, rating)
    for k in ("play", "recent", "season"):
        df[f"d_{k}"] = [feat[(d, h)][k] - feat[(d, a)][k] if (d, h) in feat and (d, a) in feat else np.nan
                        for d, h, a in zip(df.date, df.h, df.a)]
    df["short"], df["long"] = df.d_play - df.d_recent, df.d_recent - df.d_season
    return df.dropna().reset_index(drop=True)


if __name__ == "__main__":
    df = build()
    print(f"{len(df)} games, seasons {df.season.min()}-{df.season.max()}")
    models = [
        ("roster + b2b + shrunk form 20 (current)", ["d_roster", "b2b", "sform20"]),
        ("roster + b2b + running rating", ["d_roster", "b2b", "R"]),
        ("  + shrunk form 20", ["d_roster", "b2b", "R", "sform20"]),
        ("tonight's players + b2b + rating", ["d_play", "b2b", "R"]),
        ("recent + short + b2b + rating", ["d_recent", "short", "b2b", "R"]),
        ("season + long + short + b2b + rating", ["d_season", "long", "short", "b2b", "R"]),
        ("recent + short + b2b + shrunk form 20", ["d_recent", "short", "b2b", "sform20"]),
    ]
    print(f"{'model':42s} {'acc':>6s} {'brier':>7s} {'logloss':>8s} {'rmse':>6s}")
    for name, cols in models:
        r = bp.evaluate(df, cols)
        print(f"{name:42s} {r['acc']:6.3f} {r['brier']:7.4f} {r['logloss']:8.4f} {r['rmse']:6.2f}")
    print("\ncoefficients (margin points; t-stat):")
    for cols in (["d_recent", "short", "b2b", "R"], ["d_season", "long", "short", "b2b", "R"]):
        print(" ", bp.coefs(df, cols))

    def held_out(cols):
        pred = np.zeros(len(df))
        for y in df.season.unique():
            tr, te = (df.season != y).to_numpy(), (df.season == y).to_numpy()
            b = np.linalg.lstsq(np.c_[np.ones(tr.sum()), df.loc[tr, cols]], df.m[tr], rcond=None)[0]
            pred[te] = np.c_[np.ones(te.sum()), df.loc[te, cols]] @ b
        return pred

    win = (df.m > 0).to_numpy()
    old, new = held_out(["d_roster", "b2b", "sform20"]), held_out(["d_recent", "short", "b2b", "R"])
    gain = ((new > 0) == win).astype(float) - ((old > 0) == win)
    print(f"\naccuracy gain {gain.mean():+.4f} (se {gain.std() / math.sqrt(len(df)):.4f})")
    by = pd.DataFrame({"season": df.season, "current": (old > 0) == win, "proposed": (new > 0) == win}).groupby("season").mean()
    print(by.round(3).to_string())
    sigma = float((df.m - new).std())
    p = 0.5 * (1 + np.vectorize(math.erf)(new / sigma / math.sqrt(2)))
    conf, hit = np.maximum(p, 1 - p), (new > 0) == win
    print(f"\ncalibration (sigma {sigma:.2f}): said -> happened")
    for lo, hi in ((.5, .6), (.6, .7), (.7, .8), (.8, .9), (.9, 1.01)):
        m = (conf >= lo) & (conf < hi)
        print(f"  {lo:.1f}-{min(hi, 1):.1f}  n={m.sum():5d}  {conf[m].mean():.3f} -> {hit[m].mean():.3f}")
