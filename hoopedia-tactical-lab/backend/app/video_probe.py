"""Probe official event metadata, without downloading or redistributing footage."""
import argparse
import json
import time
from collections import Counter
from pathlib import Path

import httpx

from app.pipeline.nba_game import normalize, TARGETS


def check_minutes(game, box):
    """Independent checksum. Do not fill unknown stints or fit the lineup to minutes."""
    elapsed = Counter()
    period = 0
    for event in game["events"]:
        if event["period"] != period:
            period = event["period"]
            last, floor = (720 if period <= 4 else 300), event["lineup"]
            if event["kind"] == "Substitution" and event["seconds"] != last:
                return None
        dt = last - event["seconds"]
        if dt < 0 or (dt and not all(floor.values())):
            return None
        for side in floor.values():
            for player in side or []:
                elapsed[player] += dt
        last, floor = event["seconds"], event["lineup"]

    errors = []
    for side in ("homeTeam", "awayTeam"):
        for player in box[side]["players"]:
            minutes = player.get("statistics", {}).get("minutes")
            if not minutes:
                continue
            mm, ss = minutes.split(":")
            errors.append(abs(60 * int(mm) + float(ss) - elapsed[player["personId"]]))
    return {"players": len(errors), "max_error_s": round(max(errors), 3)} if errors else None


def sample(game):
    seen = set()
    for row in game["events"]:
        if not row["video"] or row["kind"] not in TARGETS:
            continue
        kind = "Block" if row["kind"] == "Missed Shot" and row.get("defense") else row["kind"]
        if kind not in seen:
            seen.add(kind)
            yield kind, row["number"]


def probe(client, gid, number):
    try:
        response = client.get("https://stats.nba.com/stats/videoeventsasset",
                              params={"GameEventID": number, "GameID": gid})
        if response.status_code != 200:
            return f"http_{response.status_code}"
        urls = response.json()["resultSets"]["Meta"]["videoUrls"]
        if any(str(url).startswith("https://") for item in urls for url in item.values()):
            return "url_returned"
        return "no_url"
    except httpx.RequestError as exc:
        return type(exc).__name__
    except (ValueError, TypeError, KeyError, AttributeError):
        return "invalid_response"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundles", nargs="+", type=Path)
    parser.add_argument("--online", action="store_true", help="One metadata call per available event type per game")
    args = parser.parse_args()
    with httpx.Client(timeout=8) as client:
        for path in args.bundles:
            bundle = json.loads(path.read_text(encoding="utf-8"))
            game = normalize(bundle)
            counts = Counter()
            for event in game["events"]:
                if event["kind"] in TARGETS:
                    counts[event["kind"]] += 1
                    counts["flagged"] += int(event["video"])
                    counts["with_lineup"] += int(all(event["lineup"].values()))
                    if event.get("defense"):
                        counts["paired_defense"] += 1
            print(game["game_id"], dict(counts), "minutes", check_minutes(game, bundle["box"]["boxScoreTraditional"]),
                  "jerseys", sum(bool(p["jersey_number"]) for p in game["roster"]), flush=True)
            if args.online:
                for kind, number in sample(game):
                    print(kind, number, probe(client, game["game_id"], number), flush=True)
                    time.sleep(1)
