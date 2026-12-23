"""Rank the Eastern day's games from pregame inputs only."""
from collections import defaultdict
from itertools import takewhile

RIVALS = {
    frozenset(pair.split()): weight for pair, weight in {
        "LAL BOS": 1, "LAL GSW": .95, "LAL LAC": .9, "NYK BOS": .9,
        "GSW CLE": .85, "NYK IND": .85, "DEN MIN": .8, "LAL DEN": .8,
    }.items()
}


def scale(value, low, high):
    return .5 if value is None else max(0, min(1, (value - low) / (high - low)))


def stars(players):
    ratings = sorted((p["ovr"] for p in players if p.get("ovr") is not None), reverse=True)
    pairs = list(zip(ratings, (.60, .25, .15)))
    if not pairs:
        return .5
    return scale(sum(r*w for r, w in pairs) / sum(w for _, w in pairs), 75, 95)


def form(wins):
    # Newest first, regress short records towards .500.
    wins = wins[:10]
    streak = len(list(takewhile(bool, wins)))
    return .7 * (sum(wins) + (10-len(wins)) / 2) / 10 + .3 * min(streak/8, 1)


# Every team's results of the last 45 days, newest first; parameters: the day, the day minus 45.
HISTORY_SQL = ("SELECT team, team_score > opp_score AS won FROM live.game"
               " WHERE completed AND team_score IS NOT NULL AND opp_score IS NOT NULL"
               " AND game_date < %s AND game_date >= %s AND season_type IN (2,3)"
               " ORDER BY game_date DESC, game_id DESC")
OVR_SQL = "SELECT team, ovr FROM feat.team_profile WHERE season = (SELECT max(season) FROM feat.team_profile)"


def wins(rows):
    history = defaultdict(list)
    for row in rows:
        history[row["team"]].append(row["won"])
    return history


def score(game, history):
    teams = (game["away_team"], game["home_team"])
    star = sum(stars(game["players"].get(t, [])) for t in teams) / 2
    weak, strong = sorted(scale(game.get(side + "_ovr"), 72, 88) for side in ("away", "home"))
    strength = .6 * weak + .4 * strong
    prob = game.get("snap_win")
    if prob is None:
        prob = game.get("home_win")
    suspense = .5 if prob is None else max(0, 1 - abs(prob - .5) / .4)
    recent = sum(form(history.get(t, [])) for t in teams) / 2
    importance = .8 if game["season_type"] == 3 else .2
    rivalry = RIVALS.get(frozenset(teams), 0)
    base = 30*star + 20*strength + 15*suspense + 10*recent + 10*importance + 10*rivalry
    votes = [p["winner"] for p in game["ai"] if p["winner"] in teams]
    if not votes:
        return base * 100 / 95
    return base + 5 * (1 - abs(votes.count(teams[0]) - votes.count(teams[1])) / len(votes))


def select(day, games, history, locked_id=None):
    today = [g for g in games if g["game_date"] == day]
    if not today:
        return None
    return max(today, key=lambda g: (g["game_id"] == locked_id, score(g, history), g["game_id"]))


def spotlight_player(players, portraits):
    """Prefer a local illustrated card, then the top eligible player in snapshot order."""
    for player in players:
        if (portraits / f"{player['player_id']}.webp").is_file():
            return player
    return {**players[0], "jersey": True} if players else None
