"""Scores from the NBA's own site, the backup for ESPN's scoreboard.

nba.com's schedule and scoreboard pages read two public JSON files on cdn.nba.com:
- staticData/scheduleLeagueV2.json: every game of the season, with gameStatus (1 scheduled, 2 live, 3 final),
  gameDateTimeUTC and, once played, each side's score;
- liveData/scoreboard/todaysScoreboard_00.json: today's games, updated within a minute of the final buzzer.

Games are matched to live.game (keyed by ESPN's event id) by home team, away team and US Eastern date, so this only
updates games already stored by ESPN's schedule; it never adds or removes one. A game is only ever moved to final, never
back, and its score is only written once the NBA marks it final.
"""

import datetime as dt
import logging
from zoneinfo import ZoneInfo

import requests

log = logging.getLogger("ballstats.nba_scores")

EASTERN = ZoneInfo("America/New_York")
SCHEDULE = "https://cdn.nba.com/static/json/staticData/scheduleLeagueV2.json"
TODAY = "https://cdn.nba.com/static/json/liveData/scoreboard/todaysScoreboard_00.json"
FINAL = 3


def _utc(s: str | None) -> dt.datetime | None:
    if not s:
        return None
    t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def game_row(g: dict) -> dict | None:
    """One game of either file -> {home, away, tipoff, date (US Eastern), final, home_score, away_score}."""
    home, away = g.get("homeTeam") or {}, g.get("awayTeam") or {}
    tipoff = _utc(g.get("gameDateTimeUTC") or g.get("gameTimeUTC"))
    if not (home.get("teamTricode") and away.get("teamTricode") and tipoff):
        return None   # placeholders such as playoff slots with no teams yet
    final = g.get("gameStatus") == FINAL
    hs, as_ = home.get("score"), away.get("score")
    if final and not (isinstance(hs, int) and isinstance(as_, int) and hs + as_ > 0):
        final = False   # marked final without a usable score: leave it to the next run
    return {"home": home["teamTricode"], "away": away["teamTricode"], "tipoff": tipoff,
            "date": tipoff.astimezone(EASTERN).date(), "final": final,
            "home_score": hs if final else None, "away_score": as_ if final else None}


def fetch_games(session: requests.Session, first: dt.date, last: dt.date) -> tuple[list[dict], list[str]]:
    """Games with a US Eastern date in [first, last] from both files; today's scoreboard wins where both have a game.
    Returns (games, files read). Raises only when neither file could be read."""
    games: dict[tuple, dict] = {}
    read, errors = [], []
    for url, pick in ((SCHEDULE, lambda d: [g for day in d["leagueSchedule"]["gameDates"] for g in day["games"]]),
                      (TODAY, lambda d: d["scoreboard"]["games"])):
        try:
            res = session.get(url, timeout=60)
            res.raise_for_status()
            for g in pick(res.json()):
                r = game_row(g)
                if r and first <= r["date"] <= last:
                    games[(r["home"], r["away"], r["date"])] = r
            read.append(url.rsplit("/", 1)[-1])
        except (requests.RequestException, ValueError, KeyError, TypeError) as e:
            errors.append(f"{url.rsplit('/', 1)[-1]}: {e}")
    if not read:
        raise RuntimeError(f"NBA scores unavailable: {errors}")
    if errors:
        log.warning("NBA scores: %s", errors)
    return list(games.values()), read


def update_rows(games: list[dict]) -> list[tuple]:
    """UPDATE parameters for live.game, one per team per game (see live.update_scores_nba)."""
    out = []
    for g in games:
        for team, opp, ts, os_ in ((g["home"], g["away"], g["home_score"], g["away_score"]),
                                   (g["away"], g["home"], g["away_score"], g["home_score"])):
            out.append((g["tipoff"], g["final"], g["final"], ts, g["final"], os_, team, opp, g["date"]))
    return out
