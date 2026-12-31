"""Experimental, local formation candidates. Coordinates are NBA-equivalent feet attacking right."""
from __future__ import annotations

from collections import Counter
from bisect import bisect_left
from dataclasses import dataclass, field, replace
from itertools import combinations
from math import dist, hypot

import numpy as np
from scipy.optimize import linear_sum_assignment

SIDES = ("offense", "defense")
MIN_CALIBRATION = 0.55
MAX_GAP = 0.32


@dataclass
class Frame:
    t: float
    offense: dict
    defense: dict
    handler: str | None
    estimated: dict = field(default_factory=dict)
    recovered: set = field(default_factory=set)


def _frames(df, meta, ball, direction, length, width, start, end):
    frames = {}
    for b in ball:
        t = round(b["timestamp"], 4)
        if start <= t <= end:
            controlled = (b.get("observation_state") in ("observed", "manual")
                          and b.get("ball_state") in ("held", "dribbling"))
            frames[t] = Frame(t, {}, {}, b.get("ball_handler_track_id") if controlled else None)
    for r in df.itertuples(index=False):
        t = round(r.timestamp, 4)
        if not start <= t <= end:
            continue
        f = frames.setdefault(t, Frame(t, {}, {}, None))
        side = meta.get(r.track_id, {}).get("team_side")
        if side not in SIDES or r.observation_state not in ("observed", "manual", "interpolated"):
            continue
        if r.court_x is None or r.court_y is None:
            continue
        x, y = r.court_x * 94 / length, r.court_y * 50 / width
        if not (0 <= x <= 94 and 0 <= y <= 50):
            continue
        if r.observation_state == "observed" and getattr(r, "reacquired", False) is True:
            f.recovered.add(r.track_id)
        group = f.estimated if r.observation_state == "interpolated" else getattr(f, side)
        if r.track_id in group:  # Ambiguous row; don't count this player twice.
            group[r.track_id] = None
        else:
            group[r.track_id] = (x, y) if direction == "right" else (94-x, 50-y)
    for t in sorted(frames):
        f = frames[t]
        for side in SIDES:
            group = getattr(f, side)
            setattr(f, side, {k: v for k, v in group.items() if v is not None})
        yield f


def _continuous(points, times):
    # Do not combine short-lived track fragments or sudden homography jumps.
    return all(dist(a[k], b[k]) <= 2 + 26 * (t2-t1)
               for a, b, t1, t2 in zip(points, points[1:], times, times[1:]) for k in a)


def _spacing(group):
    if len(group) != 5 or min(x for x, y in group.values()) < 47:
        return
    if min(dist(a, b) for a, b in combinations(group.values(), 2)) < 5:
        return
    ys = [y for x, y in group.values()]
    if min(ys) > 11 or max(ys) < 39:
        return
    high = {k for k, (x, y) in group.items() if 65 <= x <= 78 and 12 <= y <= 38}
    if len(high) == 2:
        a, b = sorted(group[k][1] for k in high)
        if a <= 21 and b >= 29:
            corners = {k for k, (x, y) in group.items() if x >= 76 and abs(y-25) >= 18}
            top = {k for k, (x, y) in group.items() if x < 65 and abs(y-25) <= 9}
            horns = (len(corners) == 2 and len(top) == 1
                     and all(abs(group[k][0]-75) <= 6 for k in high))
            return ("Horns" if horns else "Double High",
                    {k: "High post" if k in high else "Corner" if k in corners
                     else "Point" if k in top else "Wing" for k in group})
    # Allow ~1.5 feet for foot projection uncertainty around the arc.
    out = {k for k, (x, y) in group.items() if abs(y-25) >= 20.5 or
           (x <= 80 and hypot(88.75-x, y-25) >= 22.25)}
    if len(out) == 5:
        return "Five-Out", {k: "Perimeter" for k in group}
    if len(out) == 4:
        x, y = group[next(iter(group.keys()-out))]
        if x >= 73 and abs(y-25) <= 12:
            return "Four-Out One-In", {k: "Perimeter" if k in out else "Interior" for k in group}


def _attack(fs):
    groups = [f.offense for f in fs]
    first, last = groups[0], groups[-1]
    if not 3 <= len(first) <= 5:
        return
    advances = [last[k][0]-x for k, (x, y) in first.items()]
    if (sum(f.handler in first for f in fs) >= 2 and sum(d >= 5 for d in advances) >= 3 and
            any(x < 47 <= last[k][0] for k, (x, y) in first.items())):
        return "Transition", {k: "Runner" if last[k][0]-x >= 5 else "Trailer"
                              for k, (x, _) in first.items()}, {"advancing": sum(d >= 5 for d in advances)}
    shape = _spacing(first)
    if shape and all(_spacing(g) == shape for g in groups[1:]):
        if shape[0] in ("Horns", "Double High") and any(shape[1].get(f.handler) == "High post" for f in fs):
            return  # A handler beside one screener is not a pair of high posts.
        return shape[0], shape[1], {"stable_players": 5}
    h = fs[0].handler
    if h not in first or min(x for x, y in first.values()) < 47:
        return
    locations = [g[h] for g in groups]
    if max(dist(locations[0], p) for p in locations) > 5:
        return
    if (all(f.handler == h for f in fs)
            and all(81 <= x <= 90 and 4 <= abs(y-25) <= 11 for x, y in locations)):
        role = "Low Post"
    elif (all(69 <= x <= 79 and 4 <= abs(y-25) <= 11 for x, y in locations)
          and all(f.handler == h for f in fs[:-1]) and fs[-1].handler in last
          and fs[-1].handler != h and dist(last[h], last[fs[-1].handler]) >= 7):
        role = "Elbow Hub"
    else:
        return
    return role, {k: role if k == h else "Off ball" for k in first}, {"handler_frames": sum(f.handler == h for f in fs)}


def _rows(group, front):
    """Require two separated, court-spanning rows, with a central anchor in a row of three."""
    order = sorted(group, key=lambda k: group[k][0])
    if group[order[front]][0] - group[order[front-1]][0] < 5:
        return
    roles = {}
    for row, label in ((order[:front], "Front"), (order[front:], "Back")):
        xs, ys = zip(*(group[k] for k in row))
        if max(xs)-min(xs) > 8 or min(ys) > 19 or max(ys) < 31:
            return
        if len(row) == 3 and (min(ys) > 14 or max(ys) < 36 or min(abs(y-25) for y in ys) > 5):
            return
        roles.update(dict.fromkeys(row, label))
    return roles


def _defend(fs):
    defenders = [f.defense for f in fs]
    offense = [f.offense for f in fs]
    if len(defenders[0]) != 5 or not 4 <= len(offense[0]) <= 5:
        return
    if any(x < 47 for f in fs for x, y in [*f.defense.values(), *f.offense.values()]):
        return
    # Stable one-to-one assignments, not five independent nearest neighbours.
    attackers, guards = sorted(offense[0]), sorted(defenders[0])
    movers = {k for k in attackers if dist(offense[0][k], offense[-1][k]) >= 5}
    if not movers:
        return
    matches = []
    for f in fs:
        cost = np.array([[dist(f.offense[a], f.defense[d]) for d in guards] for a in attackers])
        rows, cols = linear_sum_assignment(cost)
        matches.append({(attackers[i], guards[j]) for i, j in zip(rows, cols) if cost[i, j] <= 9})
    stable = set.intersection(*matches)
    follows = {}
    for a, d in stable:
        if a not in movers:
            continue
        delta_a = np.subtract(offense[-1][a], offense[0][a])
        delta_d = np.subtract(defenders[-1][d], defenders[0][d])
        if np.linalg.norm(delta_d) >= 3 and np.linalg.norm(delta_a-delta_d) <= 3:
            follows[d] = a
    metrics = {"moving_attackers": len(movers), "stable_pairs": len(stable), "following": len(follows)}
    if len(follows) >= 2 and len(stable) == 5:
        return "Man-to-Man", {d: "Marker" for d in guards}, metrics
    if len(follows) == 1:
        chaser = next(iter(follows))
        boxes = [{k: p for k, p in group.items() if k != chaser} for group in defenders]
        roles = _rows(boxes[0], 2)
        if (roles and all(_rows(g, 2) == roles for g in boxes[1:])
                and all(dist(g[k], boxes[0][k]) <= 4 for g in boxes for k in roles)
                and dist(defenders[0][chaser], defenders[-1][chaser]) >= 6):
            return "Box-and-One", {**roles, chaser: "Chaser"}, metrics
    if follows or len(movers) < 2 or len(stable) >= 4:
        return
    for front, label in ((2, "2-3 Zone"), (3, "3-2 Zone")):
        roles = _rows(defenders[0], front)
        if roles and all(_rows(g, front) == roles for g in defenders[1:]):
            return label, roles, metrics


def _supported(fs, defensive):
    """Require actual observations at both endpoints. One short internal
    occlusion may be bracketed by the same player. Never infer a new track.
    """
    start, end = fs[0], fs[-1]
    times = [f.t for f in fs]
    if any(b-a > MAX_GAP for a, b in zip(times, times[1:])) or any(f.handler in f.defense for f in fs):
        return
    if defensive:
        common = set.intersection(*(set(f.offense) for f in fs))
        if len(common) < 4 or any(len(f.offense) > 5 for f in fs):
            return
        fs = [replace(f, offense={k: f.offense[k] for k in common}) for f in fs]
    elif any(not 3 <= len(f.offense) <= 5 for f in fs):
        return

    side = "defense" if defensive else "offense"
    ids = getattr(start, side).keys()
    if (defensive and len(ids) != 5) or getattr(end, side).keys() != ids:
        return
    partial = [i for i, f in enumerate(fs) if getattr(f, side).keys() != ids]
    if partial:
        # Three complete frames still required. Only spacing can use this
        # bridge on attack, never ball control, a pass or a transition.
        if len(ids) != 5 or len(partial) != 1 or len(fs) < 4:
            return
        i = partial[0]
        missing = ids - getattr(fs[i], side).keys()
        if len(missing) != 1 or len(getattr(fs[i], side)) != 4:
            return
        player = next(iter(missing))
        before, after = fs[i-1], fs[i+1]
        span = after.t - before.t
        if not 0 < span <= .45:
            return
        a, b = getattr(before, side)[player], getattr(after, side)[player]
        if dist(a, b) > min(4, 14 * span):
            return
        fraction = (fs[i].t-before.t)/span
        xy = tuple(x+(y-x)*fraction for x, y in zip(a, b))
        estimated = fs[i].estimated.get(player)
        if estimated is None or dist(xy, estimated) > 1.5:
            return
        group = getattr(fs[i], side)
        if any(dist(xy, q) < 3 for q in group.values()):
            return
        fs = list(fs)
        fs[i] = replace(fs[i], **{side: {**group, player: xy}})
    for team in SIDES if defensive else ("offense",):
        if not _continuous([getattr(f, team) for f in fs], times):
            return
    return fs, partial


def _reads(frames, defensive, checks, side):
    # Check longer defensive spans too. A player can travel too little in
    # 0.6s to distinguish following an opponent from guarding a spot.
    durations = (.59, .99, 1.39) if defensive else (.39,)
    times = [f.t for f in frames]
    for i, start in enumerate(frames):
        stops = {max(i+2, bisect_left(times, start.t+d, i)) for d in durations}
        # A single dropped sample must not lower the minimum observed count.
        extra = min(stops)+1
        stops.add(extra)
        counted = False
        for j in sorted(stops):
            if j >= len(frames):
                break
            supported = _supported(frames[i:j+1], defensive)
            if not supported:
                continue
            fs, partial = supported
            if not defensive and j == extra and not partial:
                continue
            if not counted:
                checks[side] += 1
                counted = True
            read = _defend(fs) if defensive else _attack(fs)
            if not read:
                continue
            label, roles, metrics = read
            if partial:
                if not defensive and label in ("Transition", "Low Post", "Elbow Hub"):
                    continue
                # Missing players must not supply movement or tracking evidence.
                complete = [f for k, f in enumerate(fs) if k not in partial]
                confirmed = _defend(complete) if defensive else _attack(complete)
                if not confirmed or confirmed[:2] != read[:2]:
                    continue
                metrics = confirmed[2]
            else:
                complete = fs
            yield fs, complete, label, roles, metrics, partial
            break


def _windows(frames, side, calibration, checks):
    defensive = side == "defense"
    results = []
    previous = None
    for fs, complete, label, roles, metrics, partial in _reads(frames, defensive, checks, side):
        start, end = fs[0], fs[-1].t
        key = (label, roles, set(start.offense))
        if results and start.t <= results[-1]["end_time"]:
            if key == previous:
                if end <= results[-1]["end_time"]:
                    continue
                results[-1]["end_time"] = end
                results[-1]["duration"] = round(end-results[-1]["start_time"], 4)
                if partial and "occlusion" not in results[-1]["evidence"]:
                    results[-1]["evidence"]["occlusion"] = 1
                    results[-1]["confidence"] = round(results[-1]["confidence"]*.8, 3)
                continue
            if start.t < results[-1]["end_time"]:
                continue
        previous = key
        sample = complete[(len(complete)-1)//2]
        players = [{"track_id": k, "role": roles[k], "x": round(x, 2), "y": round(y, 2),
                    "on_ball": k == sample.handler}
                   for k, (x, y) in sorted(getattr(sample, side).items())]
        strength = 0.65 if defensive else 0.8 if len(roles) == 5 else 0.6
        if partial:
            metrics["occlusion"] = 1
            strength *= .8
        results.append(dict(side=side, label=label, start_time=start.t, end_time=end,
                            duration=round(end-start.t, 4), snapshot=sample.t, players=players,
                            confidence=round(strength*calibration, 3),
                            evidence=dict(metrics, frames=len(complete), calibration=round(calibration, 3))))
    return results


def recognize_formations(df, meta, ball, *, direction, start, end, calibration, length=94, width=50):
    result = {"source": "local_geometry_v1", "duration": round(max(0, end-start), 4),
              "windows": [], "reasons": {}, "checks": dict.fromkeys(SIDES, 0)}
    if direction not in ("left", "right"):
        reason = "unknown_direction"
    elif not calibration or not MIN_CALIBRATION <= calibration <= 1 or not (length > 0 and width > 0):
        reason = "weak_calibration"
    elif df.empty:
        reason = "missing_tracks"
    else:
        frames = list(_frames(df, meta, ball, direction, length, width, start, end))
        full = [f for f in frames if len(f.offense) == len(f.defense) == 5]
        result["visibility"] = {
            "frames": len(frames),
            "full_frames": len(full),
            "reacquired_full_frames": sum(bool(f.recovered) for f in full),
            "reacquired_positions": sum(len(f.recovered) for f in frames),
        }
        for side in SIDES:
            windows = _windows(frames, side, calibration, result["checks"])
            result["windows"].extend(windows)
            if not windows:
                needed = 5 if side == "defense" else 3
                enough = any(len(getattr(f, side)) >= needed for f in frames)
                result["reasons"][side] = ("unstable_evidence" if result["checks"][side]
                                           else "short_tracks" if enough else "missing_players")
        result["windows"].sort(key=lambda w: w["start_time"])
        return result
    result["reasons"] = dict.fromkeys(SIDES, reason)
    return result


def formation_summary(samples, side):
    """One entry per non-replay possession. Absent analyses are not negative predictions."""
    durations, counts, clips = Counter(), Counter(), Counter()
    total = analyzed = unknown = 0
    for sample in samples:
        if not sample or sample.get("source") != "local_geometry_v1":
            continue
        analyzed += 1
        total += sample["duration"]
        seen = set()
        for window in sample["windows"]:
            if window["side"] == side:
                label = window["label"]
                counts[label] += 1
                durations[label] += window["duration"]
                seen.add(label)
        clips.update(seen)
        unknown += not seen
    covered = sum(durations.values())
    return {
        "analyzed": analyzed, "unknown": unknown, "seconds": round(total, 3),
        "unknown_seconds": round(max(0, total-covered), 3),
        "coverage": round(covered/total, 4) if total else None,
        "labels": [{"label": label, "windows": counts[label], "possessions": clips[label],
                    "seconds": round(seconds, 3)} for label, seconds in durations.most_common()],
    }
