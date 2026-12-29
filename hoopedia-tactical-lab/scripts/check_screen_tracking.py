"""Offline screen smoke test on a local SportVU archive and matching Hoopedia bundle.

No expected tactic labels. Counts measure candidate yield, never accuracy.
"""
import argparse
import json
import sys
from collections import Counter
from math import dist
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.pipeline.nba_game import normalize
from app.pipeline.screen_reads import read_screens
from app.pipeline.tactical_rules import load_tactical_rules


def window(event, moments, team):
    # One observation per tenth of game clock; avoid counting stopped-clock duplicates.
    samples = {}
    for period, _, clock, _, _, points in moments:
        if period == event["period"] and event["seconds"] <= clock < event["seconds"] + 8 and len(points) == 11:
            samples.setdefault(round(event["seconds"] + 8 - clock, 1), points)
    if len(samples) < 30:
        return None
    # Infer attacking direction from the occupied half near release.
    xs = [x for t, points in samples.items() if t >= 6 for tid, _, x, _, _ in points if tid == team]
    if not xs:
        return None
    left = sum(xs) / len(xs) < 47
    rows, handlers = [], {}
    for t, points in samples.items():
        ball = next((p for p in points if p[0] == -1), None)
        if ball is None:
            continue
        close = []
        for tid, pid, x, y, _ in points:
            if tid == -1:
                continue
            if team == tid:
                close.append((dist((x, y), ball[2:4]), str(pid)))
            rows.append((t, str(pid), "offense" if tid == team else "defense",
                         94 - x if left else x, 50 - y if left else y))
        close.sort()
        if len(close) >= 2 and ball[4] <= 7 and close[0][0] < 3.5 and close[1][0] - close[0][0] > .5:
            handlers[t] = close[0][1]
    return pd.DataFrame(rows, columns=["timestamp", "track_id", "team_side", "std_court_x", "std_court_y"]), handlers


def check(bundle, archive):
    game = normalize(bundle)
    if archive["gameid"] != game["game_id"]:
        raise ValueError("Mismatched games")
    teams = bundle["box"]["boxScoreTraditional"]
    rules = load_tactical_rules()
    by_number = {int(e["eventId"]): e["moments"] for e in archive["events"]}
    counts = Counter()
    contacts = set()
    for e in game["events"]:
        if e["kind"] not in ("Made Shot", "Missed Shot") or not e["side"]:
            continue
        counts["shots"] += 1
        sample = window(e, by_number.get(e["number"], []), teams[e["side"] + "Team"]["teamId"])
        if sample is None:
            continue
        counts["windows"] += 1
        for r in read_screens(*sample, rules):
            # A miss and its putback can expose overlapping slices of the same play.
            clock = round(e["seconds"] + 8 - r["contact_time"], 2)
            key = (e["period"], r["handler"], r["screener"])
            if any(key == prior and abs(clock - at) < .6 for prior, at in contacts):
                continue
            contacts.add((key, clock))
            counts["screens"] += 1
            counts[r["coverage"] or "unknown"] += 1
            print(e["number"], e["period"], clock, json.dumps(r))
    print(dict(counts))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("tracking", type=Path)
    args = parser.parse_args()
    check(json.loads(args.bundle.read_text()), json.loads(args.tracking.read_text()))
