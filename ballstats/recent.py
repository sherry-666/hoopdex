"""How two teams and their key players come into a game: last results, season head-to-head, recent box scores.

From the stored schedule and box scores (live.game, live.player_game). Only games before the game day count, so the
page of a finished game keeps showing what was known before it."""

import datetime as dt

from psycopg.rows import dict_row

from ballstats import names

LAST = 5
STATS = ("min", "pts", "reb", "ast")
KEY_SHOWN = 3   # key players per team


def compose(away: str, home: str, day: dt.date, games: list[dict], boxes: list[dict], players: list[int]) -> dict:
    """games: finished games of either team, one row per team; boxes: box-score rows of the asked players."""
    newest = lambda rows: sorted((r for r in rows if r["game_date"] < day), key=lambda r: (r["game_date"], r["game_id"]), reverse=True)
    games = newest(games)
    results = {t: [{"game_id": g["game_id"], "date": g["game_date"].isoformat(), "opp": g["opp"], "home": g["home"],
                    "score": g["team_score"], "opp_score": g["opp_score"], "won": g["team_score"] > g["opp_score"],
                    "has_page": g["has_page"]} for g in games if g["team"] == t][:LAST] for t in (away, home)}
    # Each meeting once, from the side of the home team of tonight's game.
    met = [{"game_id": g["game_id"], "date": g["game_date"].isoformat(), "at": home if g["home"] else away,
            "away_score": g["opp_score"], "home_score": g["team_score"], "winner": home if g["team_score"] > g["opp_score"] else away,
            "has_page": g["has_page"]} for g in games if g["team"] == home and g["opp"] == away]
    logs = {}
    for r in newest(b for b in boxes if (b["min"] or 0) > 0):
        logs.setdefault(r["player_id"], []).append(r)
    form = []
    for pid in players:
        last = logs.get(pid, [])[:LAST]
        if last:
            form.append({"player_id": pid, "name": last[0].get("name"), "games": len(last),
                         **{k: round(sum(r[k] or 0 for r in last) / len(last), 1) for k in STATS},
                         "log": [{"date": r["game_date"].isoformat(), "opp": r["opp"], "home": r["home"],
                                  **{k: r[k] or 0 for k in STATS}} for r in last]})
    return {"away": away, "home": home, "results": results,
            "head_to_head": {"games": met, "wins": {t: sum(m["winner"] == t for m in met) for t in (away, home)}},
            "players": form}


def key_ids(pred: dict) -> dict[str, list[int]]:
    """The players shown for each team: the best-rated ones the prediction expects to play."""
    return {t: [int(p["player_id"]) for p in rows[:KEY_SHOWN]] for t, rows in (pred.get("key_players") or {}).items()}


def load(conn, away: str, home: str, season: str, day: dt.date, players: list[int]) -> dict:
    with conn.cursor(row_factory=dict_row) as cur:
        games = cur.execute(
            "SELECT game_id, game_date, team, opp, home, team_score, opp_score,"
            " EXISTS (SELECT FROM live.prediction_snapshot s WHERE s.game_id = g.game_id) AS has_page FROM live.game g"
            " WHERE season = %s AND team = ANY(%s) AND completed AND team_score <> opp_score AND season_type IN (2, 3)"
            " AND game_date < %s", (season, [away, home], day)).fetchall()
        boxes = cur.execute(
            "SELECT b.player_id, p.name, b.game_id, b.game_date, b.opp, b.home, b.min, b.pts, b.reb, b.ast"
            " FROM live.player_game b LEFT JOIN core.player p USING (player_id)"
            " WHERE b.season = %s AND b.player_id = ANY(%s) AND b.season_type IN (2, 3) AND b.min > 0 AND b.game_date < %s",
            (season, players, day)).fetchall()
    out = compose(away, home, day, games, boxes, players)
    names.fill(conn, out["players"])
    return out
