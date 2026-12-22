"""Final scores from stats.nba.com, the last backup for ESPN's scoreboard.

ESPN and cdn.nba.com both turn Railway away for hours at a time, while stats.nba.com (the source nba-cron already
collects from every hour) usually still answers. Its LeagueGameFinder lists every game of a season as two team rows:
GAME_ID, GAME_DATE (US Eastern, YYYY-MM-DD), TEAM_ABBREVIATION, MATCHUP ("BOS vs. NYK" at home, "NYK @ BOS" away),
WL (empty until the game is final) and PTS.

Only final games are taken, and both rows of a game must be there, so a half-published game waits for the next run.
There is no tipoff time or live score here: this only moves a stored game to final and writes its score.
"""

import datetime as dt
from collections import defaultdict


def final_games(rows: list[dict]) -> list[dict]:
    """Team rows of LeagueGameFinder -> one dict per final game: {game_id, date, home, away, home_score, away_score}."""
    by_game: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if r.get("GAME_ID"):
            by_game[str(r["GAME_ID"])].append(r)
    out = []
    for gid, pair in by_game.items():
        if len(pair) != 2 or not all(r.get("WL") in ("W", "L") and isinstance(r.get("PTS"), int) for r in pair):
            continue
        home = [r for r in pair if " vs. " in str(r.get("MATCHUP", ""))]
        away = [r for r in pair if " @ " in str(r.get("MATCHUP", ""))]
        if len(home) != 1 or len(away) != 1:
            continue
        h, a = home[0], away[0]
        if h["PTS"] == a["PTS"] or (h["WL"] == "W") != (h["PTS"] > a["PTS"]):
            continue   # scores that contradict the result: not trustworthy yet
        try:
            date = dt.date.fromisoformat(str(h.get("GAME_DATE", ""))[:10])
        except ValueError:
            continue
        out.append({"game_id": gid, "date": date, "home": h["TEAM_ABBREVIATION"], "away": a["TEAM_ABBREVIATION"],
                    "home_score": h["PTS"], "away_score": a["PTS"]})
    return out


def update_rows(games: list[dict]) -> list[tuple]:
    """UPDATE parameters for live.game (see live.update_scores_stats), one per team per game:
    (team_score, opp_score, team, opp, game_date)."""
    out = []
    for g in games:
        out.append((g["home_score"], g["away_score"], g["home"], g["away"], g["date"]))
        out.append((g["away_score"], g["home_score"], g["away"], g["home"], g["date"]))
    return out
