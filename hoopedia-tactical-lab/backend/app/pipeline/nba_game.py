"""Offline NBA V3 join. Keep observed events separate from CV predictions."""
from __future__ import annotations

import re
import unicodedata
from collections import defaultdict

SIDES = ("away", "home")
TARGETS = {"Made Shot", "Missed Shot", "Turnover"}


def seconds(clock: str) -> float:
    m = re.fullmatch(r"PT(\d+)M(\d+(?:\.\d+)?)S", clock) or re.fullmatch(r"(?:(\d+):)?(\d+(?:\.\d+)?)", clock)
    if not m or float(m[2]) >= 60:
        raise ValueError("Invalid game clock")
    return int(m[1] or 0) * 60 + float(m[2])


def _name(value):
    return re.sub("[^a-z]", "", unicodedata.normalize("NFKD", value).lower())


def _lineups(rows, side, players, period):
    """Infer each period independently. Unknown substitutions invalidate subsequent snapshots."""
    aliases = defaultdict(set)
    for pid, p in players.items():
        for name in (p["short_name"], p["full_name"], p["initial_name"], *p["aliases"]):
            if name:
                aliases[_name(name)].add(pid)
    starters = {pid for pid, p in players.items() if p["is_starter"]} if period == 1 else set()
    entered, initial = set(), set()
    subs = {}
    for row in rows:
        if row["side"] != side:
            continue
        actor = row["player_id"]
        if actor in players and actor not in entered and row["kind"] in TARGETS | {"Rebound", "Substitution", "Free Throw"}:
            initial.add(actor)
        if row["kind"] == "Substitution":
            m = re.search(r"SUB:\s*(.*?)\s+FOR\s+", row["description"], re.I)
            candidates = aliases[_name(m[1])] if m else set()
            incoming = next(iter(candidates)) if len(candidates) == 1 else None
            subs[row["number"]] = incoming
            if incoming:
                entered.add(incoming)
            else:
                # Never infer period starters using evidence from beyond an unreadable change.
                break
    floor = starters if len(starters) == 5 else initial
    valid = len(floor) == 5
    for row in rows:
        if row["side"] == side:
            actor = row["player_id"]
            if row["kind"] == "Substitution":
                incoming = subs.get(row["number"])
                if valid and actor in floor and incoming and incoming not in floor:
                    floor = (floor - {actor}) | {incoming}
                else:
                    valid = False
            elif row["kind"] in TARGETS | {"Rebound", "Free Throw"} and actor and actor not in floor:
                valid = False
        row["lineup"][side] = sorted(floor) if valid else None


def normalize(bundle: dict) -> dict:
    gid = bundle["game_id"]
    game, box = bundle["pbp"]["game"], bundle["box"]["boxScoreTraditional"]
    if not re.fullmatch("[0-9]{10}", gid) or game["gameId"] != gid or box["gameId"] != gid:
        raise ValueError("NBA game IDs do not match")
    teams, roster, by_team = {}, [], {}
    for side in SIDES:
        team = box[side + "Team"]
        teams[side] = team["teamTricode"]
        by_team[int(team["teamId"])] = side
        for p in team["players"]:
            player = dict(team=side, aliases=[], nba_player_id=int(p["personId"]),
                          full_name=f'{p["firstName"]} {p["familyName"]}'.strip(),
                          short_name=p["familyName"], initial_name=p.get("nameI"),
                          jersey_number=p.get("jerseyNum") or None, position=p.get("position"),
                          is_starter=bool((p.get("position") or "").strip()))
            roster.append(player)
    if (len(by_team) != 2 or len(set(teams.values())) != 2 or
            len({p["nba_player_id"] for p in roster}) != len(roster) or
            any(sum(p["team"] == s for p in roster) < 5 for s in SIDES)):
        raise ValueError("Invalid NBA teams or rosters")
    periods = defaultdict(list)
    score = [0, 0]
    seen = set()
    # Preserve feed order, including substitutions at a stopped clock. Event IDs can be non-monotone.
    for a in game["actions"]:
        period, number, clock = int(a["period"]), int(a["actionNumber"]), seconds(a["clock"])
        if (number, a["actionType"]) in seen or period < 1 or clock > (720 if period <= 4 else 300):
            raise ValueError("Invalid or duplicate NBA action")
        if a["actionType"]:
            seen.add((number, a["actionType"]))
        before = score
        if a.get("scoreAway") not in (None, "") and a.get("scoreHome") not in (None, ""):
            pair = [int(a["scoreAway"]), int(a["scoreHome"])]
            if pair != [0, 0] or score == [0, 0]:  # archive non-scoring placeholders
                score = pair
        periods[period].append(dict(number=number, period=period, seconds=clock, kind=a["actionType"],
                                    side=by_team.get(a.get("teamId")), player_id=a.get("personId"),
                                    description=a.get("description") or "", video=a.get("videoAvailable") == 1,
                                    before=before, after=score, lineup={}))
    # The current box score can carry a changed surname. A sub-out identifies
    # the historical name with the outgoing NBA ID (same game, same team).
    index = {(p["team"], p["nba_player_id"]): p for p in roster}
    for rows in periods.values():
        for e in rows:
            if e["kind"] == "Substitution":
                old = re.search(r"\sFOR\s+(.+)$", e["description"], re.I)
                player = index.get((e["side"], e["player_id"]))
                if old and player:
                    player["aliases"].append(old[1])
    # NBA pairs a block/steal with the shot/turnover using the same event number.
    for rows in periods.values():
        secondary = {e["number"]: e for e in rows if not e["kind"] and
                     re.search(r"\b(BLOCK|STEAL)\b", e["description"])}
        for e in rows:
            if e["kind"] in TARGETS and e["number"] in secondary:
                other = secondary[e["number"]]
                e["defense"] = {"player_id": other["player_id"], "description": other["description"]}
    if not periods:
        raise ValueError("Empty NBA play-by-play")
    for period, rows in periods.items():
        for side in SIDES:
            players = {p["nba_player_id"]: p for p in roster if p["team"] == side}
            _lineups(rows, side, players, period)
    return dict(game_id=gid, teams=teams, roster=roster, events=[e for rows in periods.values() for e in rows])


def lineup_at(game, period, clock, number=None):
    """At a stopped clock return the last state, or state through a specific ordered event."""
    t = seconds(clock)
    rows = [e for e in game["events"] if e["period"] == period]
    if not rows or t > (720 if period <= 4 else 300):
        raise ValueError("Unknown period or invalid clock")
    if number is not None:
        for row in rows:
            if row["number"] == number and row["seconds"] == t:
                return row["lineup"]
        raise ValueError("No such action at that clock")
    prior = [row for row in rows if row["seconds"] >= t]
    if not prior and rows[0]["kind"] == "Substitution":
        return dict.fromkeys(SIDES)
    return (prior[-1] if prior else rows[0])["lineup"]


def match(game, possession):
    if possession.is_replay:
        return {"status": "replay"}
    if not possession.quarter or not possession.game_clock:
        return {"status": "missing_clock"}
    try:
        start = seconds(possession.game_clock)
    except ValueError:
        return {"status": "missing_clock"}
    end = start - (possession.end_time - possession.start_time)
    score = [possession.score_away, possession.score_home]
    options = [e for e in game["events"] if e["period"] == possession.quarter and e["kind"] in TARGETS
               and end - 1 <= e["seconds"] <= start + 1
               and (None in score or score in (e["before"], e["after"]))]
    if len(options) != 1:
        return {"status": "ambiguous" if options else "unmatched", "candidates": [e["number"] for e in options]}
    return {"status": "matched", "event": options[0]}
