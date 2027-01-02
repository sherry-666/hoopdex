"""Reconnect repeated jersey reads across a close encounter in a highlight."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import replace
from itertools import combinations
from math import dist

import numpy as np

from app.pipeline.jersey_numbers import SWITCH_COST, _switch_cost, clear_read, consistent_number
from app.pipeline.player_recovery import _kit
from app.pipeline.tracker import ActiveTrack, TrackPoint, _bbox_iou, update_kinematics


def _direct(p: TrackPoint) -> bool:
    return p.observation_state == "observed" and not p.reacquired and p.detection_confidence >= .65


def _reads(points):
    by_number = defaultdict(list)
    for p in points:
        if _direct(p) and (number := clear_read(p)):
            by_number[number].append(p.timestamp)
    return {n: ts for n, ts in by_number.items() if len(ts) >= 2 and ts[-1] - ts[0] >= .14}


def _seam(first, second, left, right):
    # Require a genuine encounter near the change. Two isolated boxes
    # passing through the same court location at different times don't count.
    mid = (left + right) / 2
    a = {p.timestamp: p for p in first.points if _direct(p)}
    b = {p.timestamp: p for p in second.points if _direct(p)}
    if not any(left - .42 <= t <= right + .42 and .15 <= _bbox_iou(a[t].bbox, b[t].bbox) < .80
               for t in a.keys() & b.keys()):
        return None
    last = max(t for t in a if t <= mid)
    start = min(t for t in b if t > mid)
    p, q = a[last], b[start]
    h, k = p.bbox[3] - p.bbox[1], q.bbox[3] - q.bbox[1]
    if (start - last > .45 or min(h, k) < .68 * max(h, k)
            or dist((p.foot_x, p.foot_y), (q.foot_x, q.foot_y)) > .58 * min(h, k)):
        return None
    if None not in (p.court_x, p.court_y, q.court_x, q.court_y):
        if dist((p.court_x, p.court_y), (q.court_x, q.court_y)) > 1 + 24 * (start - last):
            return None
    return mid


def _crossings(tracks, sides):
    groups = defaultdict(list)
    for tr in tracks:
        side = sides.get(tr.track_num)
        if side not in ("offense", "defense") or any(p.observation_state == "manual" for p in tr.points):
            continue
        for number, times in _reads(tr.points).items():
            groups[side, number].append((tr, times))

    candidates = []
    for group in groups.values():
        for (a, first), (b, second) in combinations(sorted(group, key=lambda v: v[1][0]), 2):
            left, right = first[-1], second[0]
            if not 0 < right - left <= .75 or left - first[-2] > 1. or second[1] - right > 1.:
                continue
            if max(len(first), len(second)) < 3:
                continue
            if any(other is not a and other is not b and any(left - .4 <= t <= right + .4 for t in times)
                   for other, times in group):
                continue
            mid = _seam(a, b, left, right)
            if mid is not None:
                candidates.append((a.track_num, b.track_num, mid))
    # Never resolve competing transfers by iteration order.
    degree = Counter(n for a, b, _ in candidates for n in (a, b))
    return [(a, b, t) for a, b, t in candidates if degree[a] == degree[b] == 1]


def _gap_cut(points):
    """Separate incompatible jerseys across a long loss of visual contact."""
    reads = _reads(points)
    if len(reads) < 2:
        return None
    measured = [p for p in points if _direct(p)]
    gaps = [(b.timestamp - a.timestamp, (a.timestamp + b.timestamp) / 2) for a, b in zip(measured, measured[1:])
            if b.timestamp - a.timestamp >= .65]
    candidates = []
    for gap, start in gaps:
        before = {k for k, ts in reads.items() if ts[-1] < start}
        after = {k for k, ts in reads.items() if ts[0] >= start}
        if (before and after and len(before) + len(after) == len(reads)
                and all(_switch_cost(a, b) == SWITCH_COST for a in before for b in after)):
            candidates.append((gap, start))
    return max(candidates)[1] if candidates else None


def _rebuilt(track, points, num):
    # No old torso crops, fill anchors or motion estimates may transfer
    # an identity across a corrected boundary.
    points = [replace(p, velocity_x=0., velocity_y=0., acceleration_fps2=0.,
                      speed_fps=0., direction_deg=None) for p in points]
    update_kinematics(points)
    return replace(track, track_num=num, points=points, last_timestamp=points[-1].timestamp,
                   hits=len(points), torso_crops=[], pants_crops=[])


def _parts(points, cut):
    left = [p for p in points if p.timestamp <= cut]
    right = [p for p in points if p.timestamp > cut]
    while left and left[-1].observation_state == "interpolated":
        left.pop()
    first = next((i for i, p in enumerate(right) if p.observation_state != "interpolated"), len(right))
    return left, right[first:]


def _continuation(source, pool, sides, frames):
    """Only reassign a displaced fragment with one independently anchored continuation."""
    end = source.points[-1]
    number = clear_read(end)
    reads = [p for p in source.points if _direct(p) and clear_read(p)]
    if (not number or not _direct(end) or len(reads) < 3 or end.timestamp - reads[-2].timestamp > .5
            or any(clear_read(p) != number for p in reads)):
        return None
    candidates = []
    for n, tr in pool.items():
        start = tr.points[0]
        if (sides.get(n) not in ("offense", "defense") or not 0 < start.timestamp - end.timestamp <= .25
                or not _direct(start) or clear_read(start) != number
                or consistent_number(tr.points) != number or _bbox_iou(end.bbox, start.bbox) < .55
                or any(p.observation_state == "manual" for p in tr.points)):
            continue
        candidates.append(n)
    if len(candidates) != 1:
        return None
    target = candidates[0]
    start = pool[target].points[0]
    images = {t: (im, scale, i) for t, i, im, scale in frames}
    if start.timestamp not in images or end.timestamp not in images:
        return None
    first = _kit(images, end.timestamp, end.bbox)
    second = _kit(images, start.timestamp, start.bbox)
    if first is None or second is None or np.median(np.linalg.norm((first - second) * [.75, 1., 1.], axis=2)) > 35:
        return None
    return target


def _can_join(pool, sides, n, target):
    if n not in pool or target not in pool or pool[n].points[-1].timestamp >= pool[target].points[0].timestamp:
        return False
    occupancy = Counter(p.timestamp for k, tr in pool.items()
                        if k != n and sides.get(k) == sides[target] for p in tr.points)
    return all(occupancy[p.timestamp] < 5 for p in pool[n].points)


def repair_jersey_crossings(
    tracks: list[ActiveTrack], replay_tracks: list[ActiveTrack], sides: dict[int, str], frames,
) -> tuple[list[ActiveTrack], list[ActiveTrack], dict[int, int], int, int]:
    """Apply one evidence-based permutation to action and replay tracks.

    Return the original team-assignment key for each newly split fragment.
    """
    pools = [{tr.track_num: tr for tr in group} for group in (tracks, replay_tracks)]
    protected = {tr.track_num for tr in replay_tracks if any(p.observation_state == "manual" for p in tr.points)}
    eligible = [tr for tr in tracks if tr.track_num in pools[1] and tr.track_num not in protected]
    swaps = _crossings(eligible, sides)
    next_id = max(set(sides) | set(pools[0]) | set(pools[1]), default=0) + 1
    parents = {}
    for a, b, mid in swaps:
        for pool in pools:
            x, y = pool[a], pool[b]
            head_x, tail_x = _parts(x.points, mid)
            head_y, tail_y = _parts(y.points, mid)
            pool[a] = _rebuilt(x, head_x + tail_y, a)
            if head_y or tail_x:
                pool[b] = _rebuilt(y, head_y + tail_x, b)
            else:
                del pool[b]

    for n, tr in list(pools[0].items()):
        if sides.get(n) not in ("offense", "defense") or any(p.observation_state == "manual" for p in tr.points):
            continue
        start = _gap_cut(tr.points)
        if start is None or n not in pools[1] or n in protected:
            continue
        parents[next_id] = n
        for pool in pools:
            left, right = _parts(pool[n].points, start)
            pool[n] = _rebuilt(pool[n], left, n)
            pool[next_id] = _rebuilt(tr, right, next_id)
        next_id += 1
    # A displaced player can belong to the opposite team. Only bridge into
    # the next track when both jersey, box and kit support the same handoff.
    displaced = {b for _, b, _ in swaps}
    continuations = 0
    for n in sorted(displaced & set(parents.values())):
        target = _continuation(pools[0][n], pools[0], sides, frames)
        if target is None or target in protected or target in displaced or target in parents.values():
            continue
        if any(pool and not _can_join(pool, sides, n, target) for pool in pools):
            continue
        for pool in pools:
            tr = pool[target]
            pool[target] = _rebuilt(tr, pool.pop(n).points + tr.points, target)
        continuations += 1
    return list(pools[0].values()), list(pools[1].values()), parents, len(swaps), continuations


def split_identity_conflicts(tracks, sides, parents):
    """A later number cannot name a new fragment while its owner is still visible.

    Even a single common frame matters if it has both a reliable read on the
    original player and a separate measured box on the new fragment.
    """
    blocked = set()
    for tr in tracks:
        n = tr.track_num
        if n not in parents:
            continue
        number = consistent_number(tr.points)
        if not number:
            continue
        boxes = {p.timestamp: p.bbox for p in tr.points if _direct(p)}
        for other in tracks:
            if other is tr or sides.get(n) != sides.get(other.track_num):
                continue
            if (consistent_number(other.points) == number
                    and any(_direct(p) and clear_read(p) == number and p.timestamp in boxes
                            and _bbox_iou(p.bbox, boxes[p.timestamp]) < .1 for p in other.points)):
                blocked.add(n)
                break
    return blocked
