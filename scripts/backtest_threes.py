"""Is three-point shooting form or level? The numbers behind the three-point lines of the AI arena's brief.

  teams     how much of a team's last-10 swing from its season 3P% (its own and its opponents') shows in the next game
  players   what tells a shooter's 3P% from here on better: this season so far or his previous three seasons

Regular-season games only, each measured with what was known before it.

    python scripts/backtest_threes.py [season]      # default: the latest season with box scores
"""

import sys
from collections import defaultdict

import numpy as np

sys.path.insert(0, __file__.rsplit("/", 2)[0])
from ballstats import arena_stats, db   # noqa: E402

MIN_GAMES = 20      # team games before a game counts
MIN_TRIED = 60      # a player's attempts before the split, after it, and in the previous three seasons


def teams(conn, season):
    games = defaultdict(list)
    for team, *box in conn.execute(
            "SELECT a.team, a.made, a.tried, b.made, b.tried FROM"
            " (SELECT game_id, team, opp, game_date, sum(fg3m) AS made, sum(fg3a) AS tried FROM live.player_game"
            "  WHERE season = %(s)s AND season_type = 2 GROUP BY game_id, team, opp, game_date) a JOIN"
            " (SELECT game_id, team, sum(fg3m) AS made, sum(fg3a) AS tried FROM live.player_game"
            "  WHERE season = %(s)s AND season_type = 2 GROUP BY game_id, team) b ON b.game_id = a.game_id AND b.team = a.opp"
            " WHERE a.tried > 0 AND b.tried > 0 ORDER BY a.game_date", {"s": season}):
        games[team].append([float(x) for x in box])
    swings = {"own": [], "allowed": []}
    for rows in games.values():
        a = np.array(rows)
        for i in range(MIN_GAMES, len(a)):
            for side, made, tried in (("own", 0, 1), ("allowed", 2, 3)):
                level = a[:i, made].sum() / a[:i, tried].sum()
                last10 = a[i-10:i, made].sum() / a[i-10:i, tried].sum()
                swings[side].append((last10 - level, a[i, made] / a[i, tried] - level))
    for side, pairs in swings.items():
        if len(pairs) < 30:
            print(f"teams, {side}: only {len(pairs)} team games, too few")
            continue
        x, y = np.array(pairs).T
        print(f"teams, {side}: a last-10 swing is typically {100*x.std():.1f} points of 3P%; its correlation with the next "
              f"game's is {np.corrcoef(x, y)[0, 1]:+.2f} (chance alone gives +/-{1/len(x)**.5:.2f}, {len(x)} team games)")


def players(conn, season):
    shots = defaultdict(list)
    for pid, made, tried in conn.execute("SELECT player_id, fg3m, fg3a FROM live.player_game WHERE season = %s"
                                         " AND season_type = 2 AND fg3a > 0 ORDER BY game_date", (season,)):
        shots[pid].append((made or 0, tried))
    prior = arena_stats.prior_threes(conn, season, list(shots))
    rows = []
    for pid, games in shots.items():
        a = np.array(games, float)
        half = len(a) // 2
        so_far, later = a[:half].sum(0), a[half:].sum(0)
        if min(so_far[1], later[1]) >= MIN_TRIED and prior.get(pid) and prior[pid][1] >= MIN_TRIED:
            rows.append((so_far[0]/so_far[1], prior[pid][0]/100, later[0]/later[1], later[1]))
    if len(rows) < 30:
        print(f"players: only {len(rows)} shooters, too few")
        return
    so_far, before, later, weight = np.array(rows).T
    error = lambda guess: 100 * np.average((guess - later) ** 2, weights=weight) ** .5
    print(f"players: {len(rows)} shooters; 3P% in the second half of their games so far is off by {error(so_far):.1f} points "
          f"from the first half's and by {error(before):.1f} from the previous three seasons'; the first half was 5+ points "
          f"off those three seasons for {int((abs(so_far - before) >= .05).sum())}")


if __name__ == "__main__":
    conn = db.connect()
    season = sys.argv[1] if len(sys.argv) > 1 else conn.execute(
        "SELECT max(season) FROM live.player_game WHERE season_type = 2").fetchone()[0]
    print("season", season)
    teams(conn, season)
    players(conn, season)
