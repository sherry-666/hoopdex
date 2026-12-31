"""Compare raw local action candidates to separately reviewed film, by kind and time."""
import argparse
import json
from math import isfinite
from pathlib import Path

KINDS = ("pair_path", "screen_path", "two_close")


def _index(entries):
    result = {}
    for row in entries:
        key = row["key"]
        if not key or key in result:
            raise ValueError(f"Missing or repeated segment ID {key!r}")
        result[key] = row
    return result


def _times(events, start, end):
    groups = {kind: [] for kind in KINDS}
    for event in events:
        t, kind = event["focus"], event["kind"]
        if kind not in groups or not start <= t <= end:
            raise ValueError(f"Invalid event {event}")
        groups[kind].append(t)
    return groups


def _hits(truth, guesses, tolerance):
    # Earliest compatible pair maximizes the count within a fixed time tolerance.
    guesses = sorted(guesses)
    i = hits = 0
    for t in sorted(truth):
        while i < len(guesses) and guesses[i] < t - tolerance:
            i += 1
        if i < len(guesses) and guesses[i] <= t + tolerance:
            i += 1
            hits += 1
    return hits


def score(predictions, labels, tolerance=.4):
    if not isfinite(tolerance) or tolerance < 0:
        raise ValueError("Expected a finite nonnegative tolerance")
    raw = _index(predictions["segments"])
    reviewed = _index(labels["segments"])
    if reviewed.keys() - raw.keys():
        raise ValueError("Unknown review segment")
    totals = {kind: dict(tp=0, fp=0, fn=0) for kind in KINDS}
    count = 0
    for key, row in reviewed.items():
        if row.get("reviewed") is not True:
            continue
        count += 1
        segment = raw[key]
        start, end = segment["start"], segment["end"]
        truth = _times(row["events"], start, end)
        guesses = _times(segment["local_matchups"], start, end)
        for kind, stats in totals.items():
            hits = _hits(truth[kind], guesses[kind], tolerance)
            stats["tp"] += hits
            stats["fp"] += len(guesses[kind]) - hits
            stats["fn"] += len(truth[kind]) - hits
    for stats in totals.values():
        tp = stats["tp"]
        stats["precision"] = tp / (tp + stats["fp"]) if tp + stats["fp"] else None
        stats["recall"] = tp / (tp + stats["fn"]) if tp + stats["fn"] else None
    return dict(reviewed=count, skipped=len(raw)-count, tolerance_s=tolerance, by_kind=totals)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("predictions", type=Path)
    parser.add_argument("labels", type=Path)
    parser.add_argument("--tolerance", type=float, default=.4)
    args = parser.parse_args()
    print(json.dumps(score(json.loads(args.predictions.read_text(encoding="utf8")),
                           json.loads(args.labels.read_text(encoding="utf8")), args.tolerance), indent=2))
