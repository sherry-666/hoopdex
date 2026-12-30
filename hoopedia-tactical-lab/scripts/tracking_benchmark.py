"""Read-only, clock-anchored comparison with independent SportVU coordinates.

See docs/TRACKING_BENCHMARK.md. Reference touches and passes are proxies,
not human annotations. Nothing from this module is used during inference.
"""
from __future__ import annotations

import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
from contextlib import closing
import json
from math import ceil, dist, isfinite
from pathlib import Path
import sqlite3
from statistics import median

import numpy as np
import pandas as pd
from scipy.optimize import linear_sum_assignment

GATE = 8.0  # feet
PASS_TOL = .4  # seconds at each end


def _nearest(times, t, tol):
    i = bisect_left(times, t)
    choices = times[max(i - 1, 0):i + 1]
    if choices:
        best = min(choices, key=lambda k: abs(k - t))
        if abs(best - t) <= tol:
            return best
    return None


def reference(archive, row, game, shift):
    if archive["gameid"] != game:
        raise ValueError(f"SportVU game does not match {game}")
    candidates = [e for e in archive["events"] if int(e["eventId"]) == row["event"]]
    if len(candidates) != 1:
        raise ValueError("Missing or duplicate SportVU event")
    samples = {}
    for period, _, clock, _, _, points in candidates[0]["moments"]:
        t = round(row["seconds"] + row["clock"] + shift - clock, 5)
        if period != row["period"] or t < -.03 or t > row["seconds"] + .03:
            continue
        if t in samples:
            raise ValueError("Repeated clock. Split the clip at the stoppage")
        if len(points) != 11:
            continue
        players = {str(pid): (x, y) for team, pid, x, y, _ in points if team != -1}
        offense = {str(pid) for team, pid, *_ in points if team == row["team"]}
        balls = [pt[2:] for pt in points if pt[0] == -1]
        if len(offense) != 5 or len(players) != 10 or len(balls) != 1:
            raise ValueError("Expected ten players, one ball and the specified attacking team")
        x, y, z = balls[0]
        if not all(isfinite(v) for p in [*players.values(), balls[0]] for v in p):
            raise ValueError("Invalid tracking coordinates")
        near = sorted((dist(p, (x, y)), pid) for pid, p in players.items())
        d, pid = near[0]
        handler = pid if (pid in offense and z <= 7 and d <= 3.5 and near[1][0] - d >= .75) else None
        samples[t] = players, handler
    if not samples:
        raise ValueError("No matching reference times")
    return samples


def reference_passes(samples):
    """Use sustained contacts at native reference frequency, not video FPS."""
    runs = []
    prev = None
    for t, (players, pid) in sorted(samples.items()):
        if prev is not None and t - prev > .12001:
            runs.append(None)
        prev = t
        if not pid:
            continue
        if not runs or not runs[-1] or pid != runs[-1][-1][1] or t - runs[-1][-1][0] > .16001:
            runs.append([])
        runs[-1].append((t, pid, players[pid]))
    passes = []
    for left, right in zip(runs, runs[1:]):
        if not left or not right or min(len(left), len(right)) < 3:
            continue
        t, a, p = left[-1]
        u, b, q = right[0]
        if a != b and .08 <= round(u - t, 5) <= 1.25 and dist(p, q) >= 5:
            passes.append((t, u, a, b))
    return passes


def load_raw(db, row):
    results = db.execute("""
        SELECT p.id, p.start_time, p.end_time, p.tracking_parquet_path, g.nba_game_id
        FROM possessions p JOIN videos v ON p.video_id=v.id JOIN games g ON p.game_id=g.id
        WHERE v.title=? AND p.code=?""", (row["video"], row["code"])).fetchall()
    if len(results) != 1:
        raise ValueError("Expected one possession per video title and code")
    pid, start, end, path, game = results[0]
    if row["seconds"] > end - start + .001 or not 0 < row["step"] <= .5 or not row["seconds"] > 0:
        raise ValueError("Invalid scoring interval or sampling step")
    if db.execute("""
        SELECT 1 FROM court_calibrations c JOIN possessions p ON c.video_id=p.video_id
        WHERE p.id=? AND (c.possession_id=p.id OR c.possession_id IS NULL)
        AND c.method LIKE 'manual%' LIMIT 1""", (pid,)).fetchone():
        raise ValueError("Reimport footage without manual court calibration")
    for table, condition in [
        ("manual_corrections", "is_active=1"),
        ("player_tracks", "is_deleted=1"),
        ("ball_tracks", "source!='auto'"), ("player_identities", "is_confirmed=1 OR source='manual'"),
        ("possession_events", "event_type='pass' AND source NOT IN ('auto','layer2')"),
    ]:
        if db.execute(f"SELECT 1 FROM {table} WHERE possession_id=? AND ({condition}) LIMIT 1", (pid,)).fetchone():
            raise ValueError(f"Reimport unedited footage. Found non-raw data in {table}")
    times = defaultdict(dict)
    ids = {tid: num for tid, num, side in db.execute(
        "SELECT id,track_num,team_side FROM player_tracks WHERE possession_id=? AND is_deleted=0", (pid,))
        if side not in ("referee", "bench_or_crowd")}
    if path:
        for p in pd.read_parquet(path).itertuples():
            if p.observation_state == "manual":
                raise ValueError("Edited track")
            if p.track_id in ids and p.observation_state == "observed" and all(map(isfinite, (p.court_x, p.court_y))):
                times[round(p.timestamp - start, 5)][ids[p.track_id]] = (p.court_x, p.court_y)
    holders = {}
    for t, track, state, obs in db.execute(
            "SELECT timestamp,ball_handler_track_id,ball_state,observation_state FROM ball_tracks WHERE possession_id=?", (pid,)):
        key = round(t - start, 5)
        times.setdefault(key, {})
        if track and obs == "observed" and state in ("held", "dribbling"):
            holders[key] = ids.get(track, -1)
    passes = [(t - start, u - start, ids.get(a), ids.get(b)) for t, u, a, b in db.execute(
        "SELECT start_time,end_time,actor_track_id,target_track_id FROM possession_events "
        "WHERE possession_id=? AND event_type='pass'", (pid,)) if u is not None and start <= t <= u <= start + row["seconds"]]
    return game, times, holders, passes


def _pairs(pred, truth):
    if not pred or not truth:
        return {}
    keys, ids = sorted(pred), sorted(truth)
    costs = np.array([[dist(pred[k], truth[i]) for i in ids] for k in keys])
    rows, cols = linear_sum_assignment(np.where(costs <= GATE, costs, 1e6))
    return {keys[i]: ids[j] for i, j in zip(rows, cols) if costs[i, j] <= GATE}


def _mapping(votes):
    # Use one correspondence per clip. Rematching the handler independently
    # each frame would reward jumping onto the nearest teammate.
    if not votes:
        return {}
    keys, ids = (sorted(set(group)) for group in zip(*votes))
    counts = np.array([[votes[k, i] for i in ids] for k in keys])
    rows, cols = linear_sum_assignment(-np.where(counts >= 2, counts, 0))
    return {keys[r]: ids[c] for r, c in zip(rows, cols) if counts[r, c] >= 2}


def match_passes(pred, truth, mapping):
    if not pred or not truth:
        return 0
    cost = np.full((len(pred), len(truth)), 1e6)
    for i, (t, u, a, b) in enumerate(pred):
        for j, (start, end, source, target) in enumerate(truth):
            if (mapping.get(a), mapping.get(b)) != (source, target):
                continue
            if max(abs(t - start), abs(u - end)) <= PASS_TOL + 1e-8:
                cost[i, j] = abs(t - start) + abs(u - end)
    return int((cost[linear_sum_assignment(cost)] < 1e6).sum())


def score(row, samples, tracks, holders, passes):
    step, duration = row["step"], row["seconds"]
    ref_times = sorted(samples)
    times = sorted(t for t in tracks if 0 <= t <= duration)
    votes = Counter()
    counts = Counter(scheduled=0, frames=0, reference_players=0, predicted_players=0,
                     within_gate=0, reference_handlers=0, answered=0, correct=0,
                     adjacent_matches=0, id_switches=0, predicted_passes=0,
                     reference_passes=0, matched_passes=0, pass_clips_excluded=0)
    frames = []
    for k in range(ceil(duration / step)):
        t = round(k * step, 5)
        counts["scheduled"] += 1
        rt = _nearest(ref_times, t, .026)
        if rt is None:
            continue
        vt = _nearest(times, t, step * .49)
        truth, holder = samples[rt]
        pred = tracks.get(vt, {})
        pairs = _pairs(pred, truth)
        votes.update(pairs.items())
        frames.append((k, t, truth, holder, pred, pairs, holders.get(vt)))
    if not frames:
        raise ValueError("No synchronized frames")
    mapping = _mapping(votes)
    errors, misses = [], []
    previous = {}
    for k, t, truth, holder, pred, pairs, guess in frames:
        counts["frames"] += 1
        counts["reference_players"] += len(truth)
        counts["predicted_players"] += len(pred)
        for track, xy in pred.items():
            pid = mapping.get(track)
            if pid in truth:
                errors.append(dist(xy, truth[pid]))
                counts["within_gate"] += int(errors[-1] <= GATE)
        for track, pid in pairs.items():
            if pid in previous:
                last, old = previous[pid]
                if last == k - 1:
                    counts["adjacent_matches"] += 1
                    counts["id_switches"] += int(old != track)
            previous[pid] = k, track
        if holder:
            counts["reference_handlers"] += 1
            counts["answered"] += int(guess is not None)
            ok = guess in pred and mapping.get(guess) == holder and dist(pred[guess], truth[holder]) <= GATE
            counts["correct"] += int(ok)
            if not ok:
                misses.append([t, "missing" if not guess else "mismatch"])
    # A short archive window must not turn unobservable passes into false positives.
    usable = (ref_times[0] <= .05 and ref_times[-1] >= duration - .05
              and all(b - a <= .12001 for a, b in zip(ref_times, ref_times[1:])))
    if usable:
        expected = reference_passes({t: v for t, v in samples.items() if 0 <= t <= duration})
        counts.update(predicted_passes=len(passes), reference_passes=len(expected),
                      matched_passes=match_passes(passes, expected, mapping))
    else:
        counts["pass_clips_excluded"] += 1
    pass_windows = None
    if usable:
        pass_windows = dict(reference=[[t, u] for t, u, _, _ in expected],
                            predictions=sorted([round(t, 5), round(u, 5)] for t, u, _, _ in passes))
    return counts, errors, misses, pass_windows


def metrics(c, errors):
    def ratio(n, d):
        return round(n / d, 4) if d else None
    return dict(counts=dict(c), synchronization=ratio(c["frames"], c["scheduled"]),
                position_median_ft=round(median(errors), 3) if errors else None,
                mapped_positions=len(errors), position_coverage=ratio(c["within_gate"], c["reference_players"]),
                handler_agreement=ratio(c["correct"], c["answered"]),
                handler_coverage=ratio(c["answered"], c["reference_handlers"]),
                handler_recall=ratio(c["correct"], c["reference_handlers"]),
                switch_rate=ratio(c["id_switches"], c["adjacent_matches"]),
                pass_unmatched_predictions=c["predicted_passes"] - c["matched_passes"],
                pass_misses=c["reference_passes"] - c["matched_passes"],
                pass_precision=ratio(c["matched_passes"], c["predicted_passes"]),
                pass_recall=ratio(c["matched_passes"], c["reference_passes"]),
                pass_f1=ratio(2 * c["matched_passes"], c["reference_passes"] + c["predicted_passes"]))


def run(manifest, shift=0.):
    rows = json.loads(manifest.read_text())
    if not rows:
        raise ValueError("Empty benchmark")
    grouped = defaultdict(list)
    for row in rows:
        grouped[manifest.parent / row["archive"]].append(row)
    clips, seen, possessions = [], set(), set()
    total, distances = Counter(), []
    for path, group in grouped.items():
        archive = json.loads(path.read_bytes())
        for row in group:
            db_path = (manifest.parent / row["database"]).resolve()
            with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db:
                game, *raw = load_raw(db, row)
            key = (game, row["event"])
            possession = db_path, row["video"], row["code"]
            if possession in possessions:
                raise ValueError("Duplicate possession")
            possessions.add(possession)
            if key in seen:
                raise ValueError(f"Duplicate game/event {key}")
            seen.add(key)
            samples = reference(archive, row, game, shift)
            counts, errors, misses, windows = score(row, samples, *raw)
            total.update(counts)
            distances.extend(errors)
            clips.append(dict(video=row["video"], code=row["code"], game=game, event=row["event"],
                              **metrics(counts, errors), handler_errors=misses, pass_windows=windows))
        del archive
    return dict(reference="SportVU proxies", clock_shift=shift, games=len({g for g, _ in seen}),
                total=metrics(total, distances), clips=clips)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--shift", type=float, default=0., help="Reference clock offset in seconds")
    parser.add_argument("--output", type=Path, help="New JSON file (refuses overwrite)")
    args = parser.parse_args()
    result = run(args.manifest, args.shift)
    if args.output:
        with args.output.open("x") as out:
            json.dump(result, out, indent=2, allow_nan=False)
    print(json.dumps(result["total"], indent=2, allow_nan=False))
