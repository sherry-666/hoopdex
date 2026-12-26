"""Conference standings of the season in progress, from the scores already stored in live.game.

ESPN refuses Railway's servers now and then, while scores also come from the NBA's own sources, so the table is worked out
here. Ranked like the rest of the site: win %, then wins (4-0 above 2-0), then point difference; not the league's tie-breaks.
"""

import datetime as dt

EAST = frozenset("ATL BKN BOS CHA CHI CLE DET IND MIA MIL NYK ORL PHI TOR WAS".split())
TEAMS = 30


def conference(team: str) -> str:
    return "East" if team in EAST else "West"


def cup_final(games: list[dict]) -> str | None:
    """game_id of the NBA Cup final, which feeds list as a regular-season game but which counts for no record.
    Teams of different conferences meet twice, once at each; the finalists meet a third time in mid-December."""
    meetings: dict[tuple, list[dict]] = {}
    for g in games:
        if g["home"] and conference(g["team"]) != conference(g["opp"]):
            meetings.setdefault(tuple(sorted((g["team"], g["opp"]))), []).append(g)
    for pair in meetings.values():
        hosts = [g["team"] for g in pair]
        for g in pair:
            day = g["game_date"]
            if len(pair) == 3 and hosts.count(g["team"]) == 2 and dt.date(day.year, 12, 5) <= day <= dt.date(day.year, 12, 22):
                return g["game_id"]
    return None


def table(games: list[dict]) -> list[dict]:
    """games: live.game rows of one regular season, two per game, played or not (game_id, team, opp, home, tipoff,
    game_date, completed, team_score, opp_score). One row per team; empty when the schedule does not hold every team."""
    final = cup_final(games)
    played: dict[str, list[dict]] = {g["team"]: [] for g in games}
    for g in sorted(games, key=lambda g: g["tipoff"]):
        if g["completed"] and g["team_score"] is not None and g["opp_score"] is not None and g["game_id"] != final:
            played[g["team"]].append(g)
    if len(played) != TEAMS:
        return []
    won = lambda g: g["team_score"] > g["opp_score"]

    def record(gs) -> str:
        w = sum(map(won, gs))
        return f"{w}-{len(gs) - w}"

    rows = []
    for team, gs in played.items():
        n, w, conf = len(gs), sum(map(won, gs)), conference(team)
        streak = 0
        for g in reversed(gs):
            if won(g) != won(gs[-1]):
                break
            streak += 1
        rows.append(dict(
            team=team, conf=conf, wins=w, losses=n - w, win_pct=w / n if n else None,
            home=record([g for g in gs if g["home"]]), road=record([g for g in gs if not g["home"]]),
            conf_record=record([g for g in gs if conference(g["opp"]) == conf]), last10=record(gs[-10:]),
            streak=f"{'W' if won(gs[-1]) else 'L'}{streak}" if n else None,
            pts_for=sum(g["team_score"] for g in gs) / n if n else None,
            pts_against=sum(g["opp_score"] for g in gs) / n if n else None))
    rows.sort(key=lambda r: (r["conf"], -(r["win_pct"] or 0), -r["wins"], (r["pts_against"] or 0) - (r["pts_for"] or 0), r["team"]))
    for conf in ("East", "West"):
        side = [r for r in rows if r["conf"] == conf]
        lead = max(r["wins"] - r["losses"] for r in side)
        for i, r in enumerate(side, 1):
            r.update(rank=i, games_behind=(lead - r["wins"] + r["losses"]) / 2)
    return rows
