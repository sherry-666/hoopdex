"""Recover measured touches after shot and pass windows have been established."""
from __future__ import annotations

from collections import defaultdict
from contextlib import ExitStack
from dataclasses import replace
from math import hypot
from pathlib import Path

import cv2
import numpy as np

from app.pipeline.ball_contact import Contact, contact_candidate, moving_contact
from app.pipeline.ball_tracker import BallEvent, BallFrame, _is_basketball_colored_patch
from app.pipeline.detector import Detection, DetectorService, _box_iou_pair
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
