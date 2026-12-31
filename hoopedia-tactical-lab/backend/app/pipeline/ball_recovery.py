"""Recover measured touches after shot and pass windows have been established."""
from __future__ import annotations

from collections import defaultdict
from contextlib import ExitStack
from dataclasses import replace
from math import dist, hypot
from pathlib import Path

import cv2
import numpy as np

from app.pipeline.ball_contact import Contact, contact_candidate, moving_contact
from app.pipeline.ball_tracker import BallEvent, BallFrame, _is_basketball_colored_patch
from app.pipeline.detector import Detection, DetectorService, _box_iou_pair
from app.pipeline.highlight_crops import HighlightCrops
from app.pipeline.shot_flight import SHOT_POSES
from app.pipeline.tracker import ActiveTrack, TrackPoint

Frame = tuple[float, int, np.ndarray, float]


def _zoom(frame: np.ndarray, scale: float, point: TrackPoint, detector: DetectorService) -> list[Detection]:
    """One local basketball pass. The detector returns scaled, crop-relative pixels."""
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = (a / scale for a in point.bbox)
    size = min(h, w, max(160, round(3 * (y2 - y1))))
    if size >= .8 * w or y2 - y1 < 32:
        return []
    x = max(0, min(w - size, round((x1 + x2 - size) / 2)))
    y = max(0, min(h - size, round((y1 + y2 - size) / 2)))
    crop = frame[y:y + size, x:x + size]
    result = []
    for d in detector.detect(crop, scale_to_orig=scale, ball_conf=.50):
        if d.label != "basketball" or d.score < .50:
            continue
        left, top, right, bottom = d.bbox
        if min(left, top, size * scale - right, size * scale - bottom) < scale:
            continue
        result.append(replace(d, bbox=(left + x * scale, top + y * scale,
                                       right + x * scale, bottom + y * scale)))
    return result


def _confirmed_between(
    cap: cv2.VideoCapture, detector: DetectorService, frames: list[Frame],
    i: int, j: int, contact: Contact, point: TrackPoint,
) -> bool:
    """Check a different source frame without inserting a synthetic timestamp."""
    ts, _, image, scale = frames[i]
    other = frames[j][0]
    target = ts + (other - ts) * .5
    if not cap.set(cv2.CAP_PROP_POS_MSEC, target * 1000):
        return False
    ok, sample = cap.read()
    t = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000
    if not ok or not min(ts, other) < t < max(ts, other) or abs(t - ts) > .16:
        return False
    if any(abs(a - b * scale) > scale for a, b in zip(sample.shape[:2], image.shape[:2])):
        return False
    if sample.shape[:2] != image.shape[:2]:
        sample = cv2.resize(sample, (image.shape[1], image.shape[0]), interpolation=cv2.INTER_AREA)
    dets = detector.detect(sample, scale_to_orig=scale)
    people = [(k, d) for k, d in enumerate(dets) if d.label == "person" and d.score >= .42]
    extra = contact_candidate(people, dets)
    if not extra or not (extra.pose or contact.pose):
        return False
    player = dets[extra.track]
    if not _is_basketball_colored_patch(sample, extra.ball.bbox, scale, strict=False):
        return False
    overlap = _box_iou_pair(point.bbox, player.bbox)
    if player.action_tag in SHOT_POSES or overlap < .40:
        return False
    if any(k != extra.track and _box_iou_pair(point.bbox, d.bbox) >= overlap - .10 for k, d in people):
        return False
    return moving_contact(contact, replace(extra, track=contact.track), abs(ts - t))


def recover_contacts(
    frames: list[Frame],
    detections: dict[float, list[Detection]],
    tracks: list[ActiveTrack],
    sides: dict[int, str],
    balls: list[BallFrame],
    events: list[BallEvent],
    detector: DetectorService | None = None,
    video_path: Path | None = None,
) -> None:
    """Recover image-space control without inferring team possession or rewriting events."""

    players = defaultdict(dict)
    for track in tracks:
        if sides.get(track.track_num) not in ("offense", "defense", "unknown"):
            continue
        for p in track.points:
            if p.observation_state == "observed":
                players[p.timestamp][track.track_num] = p

    # A loose or predicted ball alone cannot establish control. Keep every
    # existing release, airborne pass and contested exchange unchanged.
    protected = [(e.start_time, e.end_time) for e in events
                 if e.event_type in ("pass", "shot", "rebound", "turnover", "block", "steal")]

    def adjacent_frames(i: int) -> list[int]:
        result = []
        for j in (i - 1, i + 1):
            if not 0 <= j < len(balls):
                continue
            lo, hi = sorted((balls[j].timestamp, balls[i].timestamp))
            if 0 < hi - lo <= .31 and not any(a <= hi and b >= lo for a, b in protected):
                result.append(j)
        return result

    eligible = "offense" if "offense" in sides.values() else "unknown"
    contacts: dict[int, Contact] = {}
    retry = {}
    for i, (ts, _, _, _) in enumerate(frames):
        bf = balls[i]
        if (bf.ball_state in ("shooting", "dead_ball", "rebound")
                or any(start <= ts <= end for start, end in protected)):
            continue
        points = players[ts]
        if not points or any(p.action_tag in SHOT_POSES and p.action_score >= .45 for p in points.values()):
            continue
        raw = [d for d in detections.get(ts, []) if d.label == "basketball"]
        contact = contact_candidate(list(points.items()), raw)
        if contact:
            contacts[i] = contact
        elif detector and not any(d.score >= .5 for d in raw) and bf.observation_state != "observed":
            retry[i] = [n for n, p in points.items() if p.action_tag == "in_possession"
                        and p.action_score >= .45 and sides[n] == eligible]

    # Only a full-frame candidate can nominate a neighboring crop.
    for i, poses in retry.items():
        if detector is None:
            break
        ts, _, image, scale = frames[i]
        n = balls[i].ball_handler_track_num
        if n is None:
            adjacent = {contacts[j].track for j in adjacent_frames(i)
                        if j in contacts and j not in retry
                        and contacts[j].pose and sides[contacts[j].track] == eligible}
            hints = adjacent.union(poses)
            if len(hints) != 1:
                continue
            n = hints.pop()
        if n not in players[ts] or sides[n] != eligible or (poses and poses != [n]):
            continue
        found = _zoom(image, scale, players[ts][n], detector)
        contact = contact_candidate(list(players[ts].items()), found)
        if contact and contact.track == n:
            contacts[i] = contact

    valid = {}
    for i, contact in contacts.items():
        ts, _, image, scale = frames[i]
        n, ball = contact.track, contact.ball
        bf = balls[i]
        if sides[n] != eligible or bf.ball_handler_track_num not in (None, n):
            continue
        x, y = ball.center
        height = players[ts][n].bbox[3] - players[ts][n].bbox[1]
        width = ball.bbox[2] - ball.bbox[0]
        if not (.045 * height <= width <= .24 * height and .10 <= y / (scale * image.shape[0]) <= .85):
            continue
        if not _is_basketball_colored_patch(image, ball.bbox, scale, strict=False):
            continue
        if bf.observation_state == "observed" and bf.pixel_x is not None and bf.pixel_y is not None:
            if hypot(bf.pixel_x - x, bf.pixel_y - y) > width:
                continue
        valid[i] = contact

    # Take a snapshot before any changes. A recovered touch must never
    # become the evidence for recovering another one.
    observed = {i: b.ball_handler_track_num for i, b in enumerate(balls)
                if b.observation_state == "observed" and b.ball_state in ("held", "dribbling")
                and b.ball_handler_track_num is not None}
    prior_handlers = [b.ball_handler_track_num for b in balls]
    with ExitStack() as stack:
        cap = None
        for i, contact in valid.items():
            if i in observed:
                continue
            bf = balls[i]
            n = contact.track
            p = players[bf.timestamp][n]
            adjacent = adjacent_frames(i)
            pair = any(j in valid and (contact.pose or valid[j].pose)
                       and not (i in retry and j in retry)
                       and moving_contact(contact, valid[j], abs(balls[j].timestamp - bf.timestamp))
                       for j in adjacent)
            # A dribble bridged over a missed frame can be verified with
            # an actual ball at the same player's hands and adjacent control.
            bridge = (bf.ball_handler_track_num == n and contact.ball.score >= .55
                      and bf.observation_state == "interpolated"
                      and any(observed.get(j) == n for j in adjacent))
            if not (pair or bridge):
                if not video_path or not detector or contact.ball.score < .60:
                    continue
                for j in adjacent:
                    if (abs(balls[j].timestamp - bf.timestamp) < .09
                            or balls[j].ball_state in ("shooting", "dead_ball")
                            or prior_handlers[j] not in (None, n)):
                        continue
                    if cap is None:
                        cap = cv2.VideoCapture(str(video_path))
                        stack.callback(cap.release)
                    if _confirmed_between(cap, detector, frames, i, j, contact, p):
                        break
                else:
                    continue
            bf.pixel_x, bf.pixel_y = contact.ball.center
            bf.estimated_court_x, bf.estimated_court_y = p.court_x, p.court_y
            bf.ball_handler_track_num = n
            bf.ball_state = "dribbling" if bridge and bf.ball_state == "dribbling" else "held"
            bf.is_airborne_estimated = False
            bf.observation_state = "observed"
            bf.confidence = contact.ball.score


def _at_shoe(ball: Detection, people: list[Detection]) -> bool:
    x, y = ball.center
    for d in people:
        if d.label != "person" or d.score < .42:
            continue
        left, top, right, bottom = d.bbox
        height = bottom - top
        if left <= x <= right and abs(y - bottom) <= .12 * height:
            return True
    return False


def _has_control_pose(point: TrackPoint) -> bool:
    return point.action_tag == "in_possession" and point.action_score >= .45


def recover_highlight_ball(
    frames: list[Frame], crops: HighlightCrops, tracks: list[ActiveTrack], sides: dict[int, str],
    balls: list[BallFrame], events: list[BallEvent], detections: dict[float, list[Detection]],
) -> set[float]:
    """Recheck gaps at a larger scale without changing events or inventing a handler.

    A crop supplies the actual ball pixels. Existing control on both sides can
    confirm a low bounce. Other touches require independent pose and motion
    support. An unassigned ball never contributes to measured control.
    """
    players = defaultdict(dict)
    eligible = "offense" if "offense" in sides.values() else "unknown"
    for track in tracks:
        if sides.get(track.track_num) not in ("offense", "defense", "unknown"):
            continue
        for p in track.points:
            if p.observation_state == "observed" and not p.reacquired:
                players[p.timestamp][track.track_num] = p

    protected = [(e.start_time, e.end_time if e.end_time is not None else e.start_time)
                 for e in events if e.event_type in ("pass", "shot", "turnover", "steal", "block", "rebound", "foul")]

    def blocked(start, end):
        return any(a <= end and b >= start for a, b in protected)

    candidates, anchors, touches = {}, {}, {}
    corroborated = set()
    for i, (t, _, image, scale) in enumerate(frames):
        bf = balls[i]
        if (bf.ball_state in ("shooting", "rebound", "dead_ball") or blocked(t, t)
                or any(p.action_tag in SHOT_POSES and p.action_score >= .45 for p in players[t].values())):
            continue
        if bf.observation_state == "manual":
            continue
        if bf.observation_state == "observed":
            if (bf.confidence >= .55 and bf.ball_state in ("held", "dribbling")
                    and bf.ball_handler_track_num in players[t]):
                anchors[i] = bf.ball_handler_track_num
            continue
        # "Missing" can mean only a rejected floor projection. The
        # original pixel sample is still available and must be preserved.
        if bf.observation_state == "missing" and bf.pixel_x is not None:
            continue
        if bf.observation_state not in ("missing", "estimated", "interpolated"):
            continue
        point = players[t].get(bf.ball_handler_track_num)
        height = image.shape[0] * scale
        native = [d for d in detections.get(t, []) if d.label == "basketball" and d.score >= .45]
        centers = [point.foot_x] if point else [d.center[0] for d in native]
        if not centers:
            centers = [p.foot_x for p in players[t].values()
                       if _has_control_pose(p)]
        if not centers:
            # Limit inference on long cutaways. Only search the region of a
            # nearby measured ball, never trust extrapolated pixels as evidence.
            centers = [other.pixel_x for other in balls[max(0, i-3):i+4]
                       if other.observation_state == "observed" and other.confidence >= .55
                       and other.pixel_x is not None and abs(t - other.timestamp) <= .65]
        if not centers:
            continue
        boxes = [d for d in crops.detections(t, "basketball", centers)
                 if d.score >= .60 and .11 * height <= d.center[1] <= .83 * height
                 and .012 * height <= d.bbox[2] - d.bbox[0] <= .07 * height
                 and _is_basketball_colored_patch(image, d.bbox, scale, strict=False)]
        if len(boxes) != 1:
            continue
        ball = boxes[0]
        if any(d.label == "rim" and dist(d.center, ball.center)
               < max(1., d.bbox[2] - d.bbox[0]) for d in detections.get(t, [])):
            continue
        if any(d.score >= .70 and dist(d.center, ball.center) > ball.bbox[2] - ball.bbox[0] for d in native):
            continue  # a strong, conflicting full-frame detection
        candidates[i] = ball
        if (bf.observation_state == "missing" and bf.pixel_x is None and ball.score >= .75
                and len(native) == 1 and native[0].score >= .60
                and _box_iou_pair(native[0].bbox, ball.bbox) >= .50):
            corroborated.add(i)
        c = contact_candidate(list(players[t].items()), boxes)
        if c and sides[c.track] == eligible and bf.ball_handler_track_num in (None, c.track):
            touches[i] = c

    def neighbors(i):
        for j in (i - 1, i + 1):
            if 0 <= j < len(balls):
                lo, hi = sorted((balls[i].timestamp, balls[j].timestamp))
                if 0 < hi - lo <= .31 and not blocked(lo, hi):
                    yield j

    # Resolve against the unmodified sequence. A new ball never becomes an anchor.
    changes = {}
    for i, ball in candidates.items():
        bf = balls[i]
        t = bf.timestamp
        group = players[t]
        adjacent = list(neighbors(i))
        width = ball.bbox[2] - ball.bbox[0]
        x, y = ball.center
        moving = []
        for j in adjacent:
            other = balls[j]
            if j in candidates:
                xy = candidates[j].center
            elif j in anchors and other.pixel_x is not None and other.pixel_y is not None:
                xy = other.pixel_x, other.pixel_y
            else:
                continue
            dt = abs(t - other.timestamp)
            if .25 * width <= hypot(x - xy[0], y - xy[1]) <= (2 + 24 * dt) * width:
                moving.append(j)
        if not moving and i not in corroborated:
            continue

        n = None
        c = touches.get(i)
        if c and any((anchors.get(j) == c.track and (c.pose or ball.score >= .75))
                     or (j in touches and touches[j].track == c.track and (c.pose or touches[j].pose))
                     for j in moving):
            n = c.track
        # At the bottom of a dribble the ball can be below hand height.
        # Exclude shoes that also fall inside a different player's silhouette.
        if len(moving) == 2 and anchors.get(i - 1) == anchors.get(i + 1):
            h = anchors.get(i - 1)
            if (h in group and sides[h] == eligible and bf.ball_handler_track_num in (None, h)
                    and ball.score >= .70 and (c is None or c.track == h)
                    and any(_has_control_pose(players[balls[j].timestamp][h]) for j in (i - 1, i, i + 1))):
                left, top, right, bottom = group[h].bbox
                size = bottom - top
                if (.055 * size <= width <= .22 * size and top + .72 * size <= y <= bottom
                        and abs(x - (left + right) / 2) <= .4 * size
                        and not any(k != h and p.bbox[0] <= x <= p.bbox[2] and p.bbox[1] <= y <= p.bbox[3]
                                    for k, p in group.items())):
                    n = h
        if n is None:
            # Pixel-only evidence needs both neighbors or agreement between
            # full frame and crop. Never erase an existing court projection.
            # Two scales of the same frame can agree on an orange sneaker.
            # Allow a low bounce only with actual movement into and out of it.
            if len(moving) != 2 and _at_shoe(ball, detections.get(t, [])):
                continue
            if (bf.estimated_court_x is not None or bf.estimated_court_y is not None
                    or bf.ball_handler_track_num is not None or ball.score < .75
                    or (len(moving) != 2 and i not in corroborated)):
                continue
        changes[i] = ball, n

    for i, (ball, n) in changes.items():
        bf = balls[i]
        p = players[bf.timestamp].get(n)
        bf.pixel_x, bf.pixel_y = ball.center
        bf.ball_handler_track_num = n
        bf.estimated_court_x = p.court_x if p else None
        bf.estimated_court_y = p.court_y if p else None
        bf.is_airborne_estimated = n is None
        if p is None:
            bf.ball_state = "unknown"
        elif bf.ball_state != "dribbling":
            bf.ball_state = "held"
        bf.observation_state = "observed"
        bf.confidence = ball.score
    return {balls[i].timestamp for i in changes}
