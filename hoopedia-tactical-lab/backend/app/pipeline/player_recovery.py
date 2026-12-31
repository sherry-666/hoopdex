"""Recheck unused person detections inside short, bracketed track gaps.

Only an actual image detection can replace an interpolation. All matching is
against the original pass so a recovery can never become another one's anchor.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from math import dist

import cv2
import numpy as np

from app.pipeline.court_calibration import COURT_SPECS, project_point_to_court, standardize_offense_right
from app.pipeline.highlight_crops import HighlightCrops
from app.pipeline.tracker import (
    ActiveTrack, TrackPoint, _appearance_cost, _bbox_iou, _extract_torso_features, update_kinematics,
)


def _gaps(points):
    start = None
    for j, point in enumerate(points):
        if point.observation_state != "observed" or point.reacquired:
            if point.observation_state != "interpolated":
                start = None
            continue
        if start is not None and j > start + 1:
            a = points[start]
            elapsed = point.timestamp - a.timestamp
            if (0 < elapsed <= 1.05 and None not in (a.court_x, a.court_y, point.court_x, point.court_y)
                    and dist((a.court_x, a.court_y), (point.court_x, point.court_y)) <= 1 + 22 * elapsed):
                for i in range(start+1, j):
                    yield i, a, point
        start = j


def _location(det, point, a, b, matrix, spec):
    overlap = _bbox_iou(point.bbox, det.bbox)
    if not .4 <= overlap < .99:
        # An identical measured box was already rejected by the spike/leg filters.
        return
    _, y1, _, y2 = det.bbox
    expected = point.bbox[3] - point.bbox[1]
    if not .78 * expected <= y2-y1 <= 1.25 * expected:
        return
    xy = project_point_to_court(matrix, *det.foot_point)
    if not xy or not (0 <= xy[0] <= spec["length"] and 0 <= xy[1] <= spec["width"]):
        return
    if point.court_x is None or point.court_y is None or dist(xy, (point.court_x, point.court_y)) > 3:
        return
    if any(dist(xy, (q.court_x, q.court_y)) > 1 + 24 * abs(q.timestamp-point.timestamp) for q in (a, b)):
        return
    return xy


def _kit(images, time, box):
    """Compare jersey and shorts separately. A number or arm can cover the chest."""
    frame, scale, _ = images[time]
    x1, y1, x2, y2 = (v / scale for v in box)
    w, h = x2-x1, y2-y1
    crops = []
    for top, bottom in ((.19, .43), (.43, .65)):
        crop = frame[max(0, int(y1+h*top)):int(y1+h*bottom),
                     max(0, int(x1+w*.22)):int(x1+w*.78)]
        if crop.size == 0:
            return None
        lab = cv2.cvtColor(crop, cv2.COLOR_BGR2LAB).reshape(-1, 3)
        crops.append(np.percentile(lab, [25, 50, 75], axis=0))
    return np.array(crops)


def _appearance_matches(images, det, point, a, b, xy):
    def features(t, box):
        frame, scale, _ = images[t]
        return _extract_torso_features(frame, box, scale)

    feat = features(point.timestamp, det.bbox)
    costs = [_appearance_cost(*feat, *features(q.timestamp, q.bbox))[0] for q in (a, b)]
    if min(costs) <= .36 and max(costs) <= .65:
        return True
    if (_bbox_iou(det.bbox, point.bbox) < .55 or dist(xy, (point.court_x, point.court_y)) > 2
            or det.score < .7):
        return False
    return _consistent_kit(images, point.timestamp, det.bbox, a, b)


def _consistent_kit(images, t, box, a, b):
    kit = _kit(images, t, box)
    for anchor in (a, b):
        ref = _kit(images, anchor.timestamp, anchor.bbox)
        if kit is None or ref is None:
            return False
        delta = np.linalg.norm((kit-ref)*[.75, 1., 1.], axis=2)
        if np.median(delta, axis=1).max() > 38:
            return False
    return True


def recover_player_detections(frames, detections, tracks: list[ActiveTrack], homographies,
                              sides, direction, standard, *, crops: HighlightCrops | None = None) -> tuple[list[ActiveTrack], int]:
    """Return a separate replay track set, without changing ball, OCR or identity inputs."""
    spec = COURT_SPECS.get(standard.upper(), COURT_SPECS["NBA"])
    images = {t: (frame, scale, idx) for t, idx, frame, scale in frames}
    occupied = defaultdict(list)
    interpolated = defaultdict(list)
    gaps = defaultdict(list)
    for track in tracks:
        for p in track.points:
            if p.observation_state != "interpolated":
                occupied[p.timestamp].append((track.track_num, p))
            elif crops is not None:
                interpolated[p.timestamp].append((track.track_num, p))
        if sides.get(track.track_num) in ("offense", "defense"):
            for i, a, b in _gaps(track.points):
                gaps[track.points[i].timestamp].append((track.track_num, i, track.points[i], a, b))

    changes = defaultdict(dict)
    for t, missing in gaps.items():
        if t not in images or t not in homographies or homographies[t][1] < .55:
            continue
        if crops is not None:
            # This pass only sees gaps still unresolved after the original
            # detector. A reacquired box can occupy a spot but never anchor it.
            people = [d for d in crops.detections(t, "person", [p.foot_x for _, _, p, _, _ in missing])
                      if d.score >= .7]
        else:
            people = [d for d in detections.get(t, []) if d.label == "person" and d.score >= .55]
        proposed = []
        for num, i, p, a, b in missing:
            if a.timestamp not in images or b.timestamp not in images:
                continue
            candidates = []
            for d in people:
                xy = _location(d, p, a, b, homographies[t][0], spec)
                if xy is None:
                    continue
                if any(_bbox_iou(d.bbox, q.bbox) > .4 or
                       (q.court_x is not None and q.court_y is not None
                        and dist(xy, (q.court_x, q.court_y)) < 1.5) for _, q in occupied[t]):
                    continue
                if any(other != num and _bbox_iou(d.bbox, q.bbox) >= .35 for other, _, q, _, _ in missing):
                    continue
                if crops is not None:
                    # Refuse an apparent recovery when a crossing player's
                    # track also plausibly owns this box, even on the same team.
                    if any(other != num and _bbox_iou(d.bbox, q.bbox) >= .35 for other, q in interpolated[t]):
                        continue
                    if not _consistent_kit(images, t, d.bbox, a, b):
                        continue
                if _appearance_matches(images, d, p, a, b, xy):
                    candidates.append((d, xy))
            if len(candidates) == 1:
                proposed.append((num, i, *candidates[0]))
        for num, i, d, xy in proposed:
            if any(other != num and (dist(xy, pos) < 1.5 or _bbox_iou(d.bbox, det.bbox) > .4)
                   for other, _, det, pos in proposed):
                continue
            if sum(sides.get(n) == sides[num] for n, _ in occupied[t]) + sum(
                    sides[n] == sides[num] for n, *_ in proposed) > 5:
                continue
            sx, sy = standardize_offense_right(*xy, direction, standard)
            changes[num][i] = TrackPoint(
                t, images[t][2], d.bbox, *d.foot_point, d.score, "observed", *xy, sx, sy, reacquired=True,
            )

    result = []
    for track in tracks:
        replacements = changes.get(track.track_num)
        if not replacements:
            result.append(track)
            continue
        points = [replacements[i] if i in replacements else replace(p) for i, p in enumerate(track.points)]
        update_kinematics(points)
        result.append(replace(track, points=points))
    return result, sum(map(len, changes.values()))
