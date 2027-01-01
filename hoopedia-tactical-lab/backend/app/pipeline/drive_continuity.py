"""Conservative links from a numbered driver to an anonymous rim release.

Only the short interval after the last clear number is examined at higher
frame rate. Colour blobs are supporting evidence, never player observations.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import replace
from math import dist
from pathlib import Path

import cv2
import numpy as np

from app.pipeline.ball_tracker import BallEvent
from app.pipeline.jersey_numbers import clear_read, consistent_number
from app.pipeline.shot_flight import at_release_height, release_windows
from app.pipeline.tracker import ActiveTrack, TrackPoint, _extract_torso_features, update_kinematics
from app.pipeline.video_ingest import sample_video_frames


def _center(box):
    x, y, r, b = box
    return (x + r) / 2, (y + b) / 2


def _kit_blob(image, scale, center, height, hue):
    """Find a substantial patch of the driver's kit in the motion corridor."""
    x, y = center
    radius = .26 * height
    left, top = max(0, int((x-radius)/scale)), max(0, int((y-radius)/scale))
    crop = image[top:int((y+radius)/scale), left:int((x+radius)/scale)]
    if crop.size == 0:
        return None
    h, s, v = cv2.split(cv2.cvtColor(crop, cv2.COLOR_BGR2HSV))
    delta = np.abs(h.astype(np.int16) - hue)
    mask = ((np.minimum(delta, 180-delta) <= 13) & (s >= 65) & (v >= 40) & (v <= 220))
    opened = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    _, _, stats, centers = cv2.connectedComponentsWithStats(opened)
    blobs = [((cx+left)*scale, (cy+top)*scale) for (cx, cy), stat in zip(centers[1:], stats[1:])
             if stat[cv2.CC_STAT_AREA] >= .006 * (height / scale)**2]
    if not blobs:
        return None
    if any(dist(a, b) > .32 * height for a in blobs for b in blobs):
        # Competing patches cannot count as an occlusion by a defender.
        return ()
    return tuple(np.mean(blobs, axis=0))


def _trace(frames, start: TrackPoint, end: TrackPoint, hue: int):
    """Verify independent pictures on both sides of a short obstruction."""
    a, b = _center(start.bbox), _center(end.bbox)
    observed = {}
    last = None
    previous = None
    for ts, _, image, scale in frames:
        progress = (ts-start.timestamp)/(end.timestamp-start.timestamp)
        center = tuple(x+(y-x)*progress for x, y in zip(a, b))
        height = (1-progress)*(start.bbox[3]-start.bbox[1]) + progress*(end.bbox[3]-end.bbox[1])
        thumb = cv2.resize(image, (48, 27), interpolation=cv2.INTER_AREA)
        if previous is not None and cv2.absdiff(thumb, previous).mean() > 50:
            return {}
        previous = thumb
        blob = _kit_blob(image, scale, center, height, hue)
        if blob == ():
            return {}
        if blob is None:
            continue
        if last is not None:
            dt = ts - last
            if dt <= 0 or dt > .24 or dist(observed[last], blob) > height * (.16 + 2.5 * dt):
                return {}
        observed[ts] = blob
        last = ts
    if (len(frames) < 7 or len(observed) < .7 * len(frames)
            or start.timestamp not in observed or end.timestamp not in observed):
        return {}
    return observed


def _anchor(tracks, sides, jerseys, images, finish):
    """Require one recently lost driver with multiple clear reads of a consistent kit."""
    options = []
    for track in tracks:
        num = track.track_num
        if sides.get(num) != "offense" or not jerseys.get(num):
            continue
        start = track.points[-1]
        elapsed = finish.timestamp - start.timestamp
        if start.timestamp not in images or not .3 <= elapsed <= 1.0 or start.observation_state != "observed":
            continue
        height = start.bbox[3] - start.bbox[1]
        if height < 40 or not (.75 * height <= finish.bbox[3]-finish.bbox[1] <= 1.85 * height
                and dist(_center(start.bbox), _center(finish.bbox)) <= 1.6 * height * elapsed):
            continue
        number = clear_read(start)
        if number != jerseys[num] or consistent_number(track.points) != number:
            continue
        options.append(track)
    if len(options) != 1:
        return None
    track = options[0]
    start = track.points[-1]
    reads = [p for p in track.points if start.timestamp-1.1 <= p.timestamp <= start.timestamp
             and p.observation_state == "observed" and clear_read(p) == jerseys[track.track_num]]
    votes = Counter()
    for p in reads:
        if p.timestamp not in images:
            continue
        frame, scale = images[p.timestamp]
        hist, _ = _extract_torso_features(frame, p.bbox, scale)
        if max(hist[:18]) >= .6:
            votes[int(np.argmax(hist[:18]))] += 1
    if not votes or max(votes.values()) < max(3, .6 * len(reads)):
        return None
    return track, votes.most_common(1)[0][0] * 10 + 5


def _has_gather(detections, trace, release):
    """A second ball observation at a raised hand on the approach to the rim."""
    for ts, row in detections.items():
        if ts not in trace or not 0 < release-ts <= .25:
            continue
        for player in row:
            if player.label != "person" or player.score < .6:
                continue
            x, y, r, b = player.bbox
            if not (x <= trace[ts][0] <= r and y <= trace[ts][1] <= b):
                continue
            if any(d.label == "basketball" and d.score >= .4 and at_release_height(d, player.bbox)
                   for d in row):
                return True
    return False


def _link(track, finish, trace, tracks, sides, jerseys):
    """Only move unique measured boxes. No missing samples are synthesized."""
    first = track.points[-1]
    moves = {}
    blocked = False
    for other in tracks:
        side = sides.get(other.track_num, "unknown")
        if side not in ("offense", "defense", "unknown"):
            continue
        for p in other.points:
            if not first.timestamp < p.timestamp <= finish.timestamp or p.observation_state != "observed":
                continue
            ts = p.timestamp
            pos = trace.get(ts)
            if pos is None:
                u = (ts-first.timestamp)/(finish.timestamp-first.timestamp)
                pos = tuple(x+(y-x)*u for x, y in zip(_center(first.bbox), _center(finish.bbox)))
            x, y, r, b = p.bbox
            if (side != "defense" and ts < finish.timestamp and ts not in trace
                    and dist(_center(p.bbox), pos) < .45 * (b-y)):
                return {}
            if not (x <= pos[0] <= r and y <= pos[1] <= b):
                continue
            if side == "defense":
                if ts not in trace:
                    blocked = True
                continue
            if (side != "offense" or ts in moves or ts not in trace
                    or other.track_num not in jerseys or jerseys[other.track_num] is not None
                    or clear_read(p) is not None or len(other.points) <= 2):
                return {}
            moves[ts] = other.track_num
    counts = Counter(moves.values())
    if any(counts[t.track_num] >= len(t.points) for t in tracks):
        return {}
    return moves if blocked and len(moves) >= 2 and finish.timestamp in moves else {}


def recover_drive_releases(
    frames, detections, tracks: list[ActiveTrack], sides: dict[int, str],
    jerseys: dict[int, str | None], events: list[BallEvent], source: Path,
    *, replay_tracks: list[ActiveTrack] | None = None,
) -> dict[tuple[int, float], int]:
    """Return replay-only box transfers, keyed by (old track, timestamp).

    jerseys contains eligible automatic identities only. Absence from the
    map protects manual labels. The ball detector and event timing stay fixed.
    """
    attempts = {e.start_time: e for e in events if e.event_type == "shot"
                and e.actor_track_num is None and e.is_estimated and e.court_x is None}
    if not attempts:
        return {}
    images = {ts: (im, s) for ts, _, im, s in frames}
    transfers = {}
    for window in release_windows(detections):
        shot = attempts.get(window.start)
        if not shot or window.kind != "rim roll" or shot.end_time != window.end:
            continue
        ball = window.path[0].det
        near = [(t, p) for t in tracks if sides.get(t.track_num, "unknown") in ("offense", "unknown")
                for p in t.points if p.timestamp == window.start and p.observation_state == "observed"
                and at_release_height(ball, p.bbox)]
        if ball.score < .5 or len(near) != 1 or near[0][1].detection_confidence < .6:
            continue
        donor, finish = near[0]
        match = _anchor(tracks, sides, jerseys, images, finish)
        if not match:
            continue
        owner, hue = match
        start = owner.points[-1]
        if owner.track_num in transfers.values():
            continue
        if any(e is not shot and e.end_time > start.timestamp and e.start_time <= finish.timestamp
               for e in events):
            continue
        try:
            dense = sample_video_frames(source, start.timestamp, finish.timestamp+.005, 60, 960)
        except (RuntimeError, cv2.error):
            continue
        trace = _trace(dense, start, finish, hue)
        if not trace or not _has_gather(detections, trace, window.start):
            continue
        # Missing video frames cannot serve as evidence of an occlusion.
        expected = {ts for ts in images if start.timestamp <= ts <= finish.timestamp}
        if not expected.issubset({ts for ts, *_ in dense}):
            continue
        moves = _link(owner, finish, trace, tracks, sides, jerseys)
        if set(moves.values()) & {n for n, _ in transfers}:
            continue
        if moves.get(window.start) != donor.track_num:
            continue
        # Position recovery may have already extended the owner on the
        # board. Never label a shot if its transfer would duplicate a time.
        if any(p.timestamp in moves for tr in replay_tracks or ()
               if tr.track_num == owner.track_num for p in tr.points):
            continue
        shot.actor_track_num = owner.track_num
        shot.evidence = (
            f"Candidate track #{owner.track_num} at t={window.start:.3f}s from jersey "
            f"#{jerseys[owner.track_num]} at {start.timestamp:.3f}s and kit motion in "
            f"{len(trace)}/{len(dense)} frames across occlusion. Rim roll with {len(window.path)} ball detections."
        )
        transfers.update({(n, ts): owner.track_num for ts, n in moves.items()})
    return transfers


def relabel_replay_boxes(tracks: list[ActiveTrack], transfers: dict[tuple[int, float], int]) -> list[ActiveTrack]:
    """Retain each source observation exactly once, without changing detector inputs."""
    changed = {n for n, _ in transfers} | set(transfers.values())
    grouped = {n: [] for n in changed}
    for tr in tracks:
        if tr.track_num in changed:
            for p in tr.points:
                owner = transfers.get((tr.track_num, p.timestamp), tr.track_num)
                grouped[owner].append(replace(p, velocity_x=0., velocity_y=0., speed_fps=0.,
                                              acceleration_fps2=0., direction_deg=None))
    for points in grouped.values():
        points.sort(key=lambda p: p.timestamp)
        update_kinematics(points)
    return [replace(tr, points=grouped[tr.track_num], last_timestamp=grouped[tr.track_num][-1].timestamp)
            if tr.track_num in changed else tr for tr in tracks]
