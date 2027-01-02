"""Stage 9: Basketball Detection, Kalman Tracking, Possession State Inference & Pass/Shot Detection.

Key geometric honesty guarantee:
- Court Homography only accurately maps points on the court floor (z = 0).
- When the basketball is airborne (passing or shooting), its projected ground path is explicitly
  marked `is_airborne_estimated = True` and interpolated between passer/receiver or shooter/rim
  rather than pretending raw airborne pixels are exact floor coordinates.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from app.pipeline.ball_contact import (
    Contact, contact_candidate, low_ball_candidate, measured_controls, moving_contact, supported_contacts,
)
from app.pipeline.court_calibration import COURT_SPECS, project_point_to_court
from app.pipeline.detector import Detection
from app.pipeline.jersey_numbers import clear_read, consistent_number, conflicting_jerseys
from app.pipeline.shot_flight import (
    SHOT_POSES, ReleaseWindow, _in_reach, at_release_height, ball_near_hands,
    find_rim_flights, release_windows,
)
from app.pipeline.tracker import ActiveTrack, _bbox_iou


@dataclass
class BallFrame:
    timestamp: float
    pixel_x: float | None
    pixel_y: float | None
    estimated_court_x: float | None
    estimated_court_y: float | None
    ball_handler_track_num: int | None
    ball_state: str  # dribbling | held | passing | shooting | loose_ball | rebound | out_of_view | unknown
    is_airborne_estimated: bool
    observation_state: str  # observed | interpolated | estimated | missing
    confidence: float


@dataclass
class BallEvent:
    event_type: str  # pass | shot | rebound | turnover
    start_time: float
    end_time: float
    actor_track_num: int | None
    target_track_num: int | None
    court_x: float | None
    court_y: float | None
    end_court_x: float | None
    end_court_y: float | None
    is_estimated: bool
    confidence: float
    evidence: str


def _recover_jump_pass(samples, observations, players, start, passer, receiver):
    """A tentative shot was superseded by a teammate's verified release.

    Use actual hand contacts at both ends of the discarded flight. Never
    transfer possession just because a projected path crosses a player's box.
    """
    if not 0 <= start < len(samples) or samples[-1].timestamp - samples[start].timestamp > 1.25:
        return

    def contact(i, num):
        ball = observations.get(samples[i].timestamp)
        if ball is None or ball.label != "basketball" or ball.score < 0.32:
            return None
        pt = next((p for p in players.get(samples[i].timestamp, []) if p[0] == num), None)
        if pt is None or None in pt[2:4] or not _in_reach(ball, pt[1], raised=True):
            return None
        # Require the ball to be above or inside the torso width, not just
        # inside the expanded reach of an adjacent player.
        margin = (pt[1][2] - pt[1][0]) * 0.1
        if pt[1][0] - margin <= ball.center[0] <= pt[1][2] + margin:
            return pt
        return None

    release = start
    for i in range(start + 1, len(samples)):
        if not contact(i, passer) or contact(i, receiver):
            break
        release = i
    catch = len(samples)
    for i in range(len(samples) - 1, release, -1):
        if not contact(i, receiver) or contact(i, passer):
            break
        catch = i
    for i in range(start, len(samples)):
        bf = samples[i]
        if i <= release or i >= catch:
            num = passer if i <= release else receiver
            player = contact(i, num)
            if player is not None:
                bf.ball_handler_track_num = num
                bf.estimated_court_x, bf.estimated_court_y = player[2:4]
                bf.observation_state = "observed"
                bf.confidence = round(observations[bf.timestamp].score, 4)
            bf.ball_state = "held" if bf.ball_handler_track_num is not None else "unknown"
            bf.is_airborne_estimated = False
        else:
            bf.ball_handler_track_num = None
            bf.ball_state = "passing"
            bf.is_airborne_estimated = True
            bf.observation_state = "estimated"
            bf.confidence = min(bf.confidence, 0.5)


def _unsupported_touch(frames, observations, players, num, start, end):
    """A gap between color blobs alone cannot prove a quick catch and return."""
    if frames[end].timestamp - frames[start].timestamp > .30:
        return False
    interrupted = False
    for sample in frames[start:end + 1]:
        ts = sample.timestamp
        det = observations.get(ts)
        if det and det.label == "basketball":
            return False
        if any(p[0] == num and p[4] == "in_possession" and p[5] >= .5 for p in players.get(ts, [])):
            return False
        interrupted |= sample.observation_state != "observed"
    return interrupted


def _possible_track_switch(first: ActiveTrack, second: ActiveTrack, start: float, end: float) -> bool:
    """One body changing track IDs during a dribble is not evidence of a pass."""
    if end - start > .5:
        return False

    def nearby(tr: ActiveTrack):
        return {p.timestamp: p for p in tr.points if p.observation_state == "observed"
                and start - .45 <= p.timestamp <= end + .45}

    a, b = nearby(first), nearby(second)
    if not a or not b or a.keys() & b.keys():
        return False
    gap = min(b) - max(a)
    return 0 < gap <= .5 and _bbox_iou(a[max(a)].bbox, b[min(b)].bbox) >= .6


def _supported_exchange(frames, observations, players, outgoing, incoming):
    """Require evidence beyond orange blobs at either end of a native-model pass.

    One supported endpoint is enough. The other can be hidden by a screen.
    A shooting pose by the passer alone is evidence for a shot, not a pass.
    """
    for receiving, (num, start, end) in enumerate((outgoing, incoming)):
        anchor = frames[start if receiving else end].timestamp
        for frame in frames[start:end + 1]:
            ts = frame.timestamp
            if abs(ts - anchor) > .35:
                continue
            ball = observations.get(ts)
            for track, box, _, _, tag, score in players.get(ts, ()):
                if track != num:
                    continue
                if (tag == "in_possession" or (receiving and tag in SHOT_POSES)) and score >= .5:
                    return True
                if ball and ball.label == "basketball" and ball.score >= .32 and _in_reach(ball, box, raised=True):
                    return True
    return False


def _pass_confidence(frames: list[BallFrame], release: int, catch: int) -> float:
    """Score support for both touches, not the length of an inferred pass."""
    def support(i: int) -> float:
        frame = frames[i]
        return frame.confidence if frame.observation_state == "observed" else min(0.35, frame.confidence)

    weakest = min(support(release), support(catch))
    gap = frames[catch].timestamp - frames[release].timestamp
    return round(min(0.85, 0.2 + 0.8 * weakest) / max(1.0, gap / 0.75), 4)


def _detect_orange_ball_candidates(
    frame: np.ndarray,
    prev_gray: np.ndarray | None = None,
    scale_to_orig: float = 1.0,
) -> list[Detection]:
    """Supplement COCO sports-ball detector with motion-gated orange sphere candidates inside the active play band.

    Masks out broadcast HUD/scorebug strips (top 8% & bottom 16%) and suppresses static background orange blobs
    (orange rims, stanchion decals, seated fans' shirts) when `prev_gray` is available.
    """
    h_f, w_f = frame.shape[:2]
    y_min = int(h_f * 0.08)
    y_max = int(h_f * 0.84)
    roi = frame[y_min:y_max, :]
    if roi.size == 0:
        return []
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, np.array([5, 115, 85]), np.array([22, 255, 255]))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    cur_gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if prev_gray is not None else None
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    out: list[Detection] = []
    min_a = max(14.0, (h_f * w_f) * 0.00003)
    max_a = (h_f * w_f) * 0.0025
    for c in cnts:
        area = cv2.contourArea(c)
        if area < min_a or area > max_a:
            continue
        peri = cv2.arcLength(c, True)
        if peri <= 0:
            continue
        circ = 4.0 * math.pi * area / (peri * peri)
        if circ < 0.65:
            continue
        x, y_local, w, h = cv2.boundingRect(c)
        y = y_local + y_min
        if not (0.68 <= (w / max(1.0, float(h))) <= 1.45):
            continue
        # Require subtle pixel motion or score discount for stationary background blobs (rim/stanchion/crowd)
        motion_score = 1.0
        if cur_gray is not None and prev_gray is not None:
            patch_cur = cur_gray[max(0, y - 2) : min(h_f, y + h + 2), max(0, x - 2) : min(w_f, x + w + 2)]
            patch_prv = prev_gray[max(0, y - 2) : min(h_f, y + h + 2), max(0, x - 2) : min(w_f, x + w + 2)]
            if patch_cur.size > 0 and patch_cur.shape == patch_prv.shape:
                mean_diff = float(cv2.absdiff(patch_cur, patch_prv).mean())
                if mean_diff < 7.5:
                    continue  # Stationary background object (rim/logo/fan)
                motion_score = min(1.0, 0.65 + mean_diff / 40.0)
        out.append(
            Detection(
                bbox=(
                    round(x * scale_to_orig, 2),
                    round(y * scale_to_orig, 2),
                    round((x + w) * scale_to_orig, 2),
                    round((y + h) * scale_to_orig, 2),
                ),
                score=round(min(0.55, circ * 0.56 * motion_score), 4),
                class_id=32,
                label="basketball_orange",
            )
        )
    return out


def moving_ball_candidates(frames) -> dict[float, list[Detection]]:
    candidates = {}
    prev = None
    for ts, _, frame, scale in frames:
        candidates[ts] = _detect_orange_ball_candidates(frame, prev, scale) if prev is not None else []
        prev = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    return candidates


def _is_basketball_colored_patch(
    frame: np.ndarray,
    bbox: tuple[float, float, float, float],
    scale_to_orig: float = 1.0,
    *,
    strict: bool = True,
) -> bool:
    """Validate that a ball detection is NOT a neon-green sneaker or cool blue/white artifact.

    When `strict=False` (native basketball-trained DEIM/YOLOX ball detector), allows darker/motion-blurred
    brown basketballs against dark arena backgrounds while still rejecting neon-green shoes and cool artifacts.
    """
    hf, wf = frame.shape[:2]
    x1, y1, x2, y2 = [v / scale_to_orig for v in bbox]
    ix1, iy1 = max(0, int(x1)), max(0, int(y1))
    ix2, iy2 = min(wf, int(x2) + 1), min(hf, int(y2) + 1)
    patch = frame[iy1:iy2, ix1:ix2]
    if patch.size == 0 or patch.shape[0] < 3 or patch.shape[1] < 3:
        return True
    b_m, g_m, r_m = float(patch[:, :, 0].mean()), float(patch[:, :, 1].mean()), float(patch[:, :, 2].mean())
    # Reject bright lime/neon-green sneakers
    if g_m >= r_m * 0.94 and g_m > 95.0:
        return False
    if not strict:
        # Native basketball detector: reject only strongly cool-blue patches
        return b_m <= r_m * 1.15
    # Legacy COCO sports_ball: strict warm orange-brown validation
    if b_m > r_m * 0.96:
        return False
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    warm_mask = (hsv[:, :, 0] <= 26) & (hsv[:, :, 1] >= 48) & (hsv[:, :, 2] >= 45)
    warm_ratio = float(np.count_nonzero(warm_mask)) / max(1, hsv.shape[0] * hsv.shape[1])
    return warm_ratio >= 0.16 and r_m > g_m * 1.05 and r_m > b_m * 1.15


def _patch_pixel_motion(
    cur_gray: np.ndarray | None,
    prev_gray: np.ndarray | None,
    bbox: tuple[float, float, float, float],
    scale_to_orig: float = 1.0,
) -> float | None:
    if cur_gray is None or prev_gray is None:
        return None
    hf, wf = cur_gray.shape[:2]
    x1, y1, x2, y2 = [v / scale_to_orig for v in bbox]
    ix1, iy1 = max(0, int(x1) - 2), max(0, int(y1) - 2)
    ix2, iy2 = min(wf, int(x2) + 3), min(hf, int(y2) + 3)
    p1 = cur_gray[iy1:iy2, ix1:ix2]
    p0 = prev_gray[iy1:iy2, ix1:ix2]
    if p1.size == 0 or p1.shape != p0.shape:
        return None
    return float(cv2.absdiff(p1, p0).mean())


def _is_in_player_sneaker_zone(
    cx: float,
    cy: float,
    frame_players: list[tuple[int, tuple[float, float, float, float], float | None, float | None, str | None, float]],
) -> bool:
    """True if detection sits right on top of a player's feet/sneakers (bottom 15% of bbox)."""
    for _tnum, bbox, _pcx, _pcy, _atag, _asc in frame_players:
        bx1, by1, bx2, by2 = bbox
        bh = max(20.0, by2 - by1)
        if (bx1 - 8.0 <= cx <= bx2 + 8.0) and (by2 - bh * 0.15 <= cy <= by2 + 8.0):
            return True
    return False


def _protect_rim_entries(balls: list[BallFrame], events: list[BallEvent], fallbacks: list[BallEvent]) -> None:
    """A rim entry detected after its inferred release cannot also be a catch.

    Resolve after arc recovery: a fallback may be superseded by a different
    flight, and earlier handler runs are still needed for rebound detection.
    """
    for shot in fallbacks:
        if shot not in events:
            continue
        for bf in balls:
            if not shot.start_time < bf.timestamp <= shot.end_time:
                continue
            bf.ball_handler_track_num = None
            bf.ball_state = "shooting"
            bf.is_airborne_estimated = True
            bf.estimated_court_x = bf.estimated_court_y = None
        events[:] = [e for e in events if not (
            e.event_type == "pass" and e.is_estimated and e.start_time < shot.end_time
            and e.end_time > shot.start_time
        )]


def _can_bridge_control(
    balls: list[BallFrame], left: int, right: int, shots: list[dict], measured: dict[float, Contact],
) -> bool:
    """A short flight or a suppressed quick touch can fall entirely before the gap midpoint."""
    start, end = balls[left].timestamp, balls[right].timestamp
    if any(s["release_ts"] <= end + .05 and (s.get("end_ts") or s["release_ts"]) >= start - .05
           for s in shots):
        return False
    handler = balls[left].ball_handler_track_num
    for bf in balls[left + 1:right]:
        contact = measured.get(bf.timestamp)
        if bf.ball_state in ("shooting", "dead_ball", "rebound") or (contact and contact.track != handler):
            return False
    return True


def _recover_low_dribbles(frames, detections, tracks, sides, balls, events) -> None:
    """Verify the bottom of an existing dribble after releases and exchanges are locked.

    The shoe filter ignores balls near the floor. When the middle pose is
    missing, require two independent hand contacts and an actual down/up
    trajectory relative to the player. Never extend control or change events.
    """
    players = {}
    for track in tracks:
        if sides.get(track.track_num) in ("offense", "defense", "unknown"):
            for p in track.points:
                if p.observation_state == "observed" and not p.reacquired:
                    players.setdefault(p.timestamp, {})[track.track_num] = p

    def anchor(bf, n):
        if (bf.observation_state != "observed" or bf.ball_handler_track_num != n
                or bf.ball_state not in ("held", "dribbling") or bf.is_airborne_estimated
                or bf.pixel_x is None or bf.pixel_y is None):
            return None
        t = bf.timestamp
        c = contact_candidate(list(players.get(t, {}).items()), detections.get(t, []))
        if (not c or c.track != n or not c.pose or c.ball.score < .75
                or math.dist(c.ball.center, (bf.pixel_x, bf.pixel_y)) > 1.):
            return None
        return c

    changes = []
    for i in range(1, len(balls) - 1):
        before, bf, after = balls[i-1:i+2]
        n, t = bf.ball_handler_track_num, bf.timestamp
        group = players.get(t, {})
        if (bf.observation_state != "interpolated" or bf.ball_state not in ("held", "dribbling")
                or bf.is_airborne_estimated or n not in group or sides[n] != "offense"
                or group[n].action_tag is not None
                or max(t - before.timestamp, after.timestamp - t) > .25
                or any(e.start_time <= after.timestamp and e.end_time >= before.timestamp for e in events)):
            continue
        ball = low_ball_candidate(n, group, detections.get(t, []))
        if not ball or any(p.action_tag in SHOT_POSES and p.action_score >= .45 for p in group.values()):
            continue
        _, _, image, scale = frames[i]
        x, y = ball.center
        if (not 0 <= x < image.shape[1] * scale or not .10 <= y / (scale * image.shape[0]) <= .85
                or not _is_basketball_colored_patch(image, ball.bbox, scale, strict=False)):
            continue
        _, top, _, bottom = group[n].bbox
        depth = (y - top) / (bottom - top)
        for endpoint in (before, after):
            c = anchor(endpoint, n)
            if not c or not moving_contact(c, Contact(n, ball, False), abs(endpoint.timestamp - t)):
                break
            _, y1, _, y2 = players[endpoint.timestamp][n].bbox
            if y2 <= y1 or (c.ball.center[1] - y1) / (y2 - y1) > depth - .20:
                break
        else:
            changes.append((bf, ball, group[n]))

    for bf, ball, point in changes:
        bf.pixel_x, bf.pixel_y = ball.center
        bf.estimated_court_x, bf.estimated_court_y = point.court_x, point.court_y
        bf.ball_state, bf.observation_state = "dribbling", "observed"
        bf.confidence = ball.score


def _recover_projected_release(
    samples: list[BallFrame], players: dict, sides: dict[int, str],
    homographies: dict, hoop: tuple[float, float], locks: list[dict[str, Any]],
) -> None:
    """Recover a missed release when a continuous arc descends over the calibrated basket.

    A floor homography only locates the foot of the basket. Use its horizontal
    alignment and a broad height band, never the projection as proof of a make.
    """
    if not homographies or len(samples) < 7:
        return
    for peak in range(2, len(samples) - 3):
        apex = samples[peak]
        shooter = apex.ball_handler_track_num
        if shooter is None or sides.get(shooter) != "offense" or apex.pixel_y is None or apex.pixel_x is None:
            continue
        if any(-1.0 < lock["release_ts"] - apex.timestamp < 0.2 for lock in locks):
            continue
        player = next((p for p in players[apex.timestamp] if p[0] == shooter), None)
        if player is None or player[2] is None or player[3] is None or math.dist(player[2:4], hoop) < 10:
            continue
        _, top, _, bottom = player[1]
        height = bottom - top
        if height <= 0 or apex.pixel_y > top + 0.25 * height:
            continue
        # Follow a continuous rise and fall, rejecting detector jumps and dribbles.
        start = end = peak
        for step in (-1, 1):
            i = peak
            while 0 <= i + step < len(samples):
                a, b = samples[i], samples[i + step]
                if (b.pixel_y is None or b.pixel_x is None or b.observation_state == "missing"
                        or abs(b.timestamp - apex.timestamp) > 0.75 or abs(b.timestamp - a.timestamp) > 0.21
                        or b.pixel_y <= a.pixel_y or abs(b.pixel_x - a.pixel_x) > height * 0.45
                        or math.hypot(b.pixel_x - a.pixel_x, b.pixel_y - a.pixel_y) > height * 0.8):
                    break
                i += step
            if step < 0:
                start = i
            else:
                end = i
        if (peak - start < 2 or end - peak < 3 or samples[start].pixel_y - apex.pixel_y < height * 0.28
                or samples[end].pixel_y - apex.pixel_y < height * 0.90):
            continue
        if sum(b.observation_state == "observed" for b in samples[start:end+1]) < 5:
            continue
        landing = samples[end]
        H = homographies[min(homographies, key=lambda t: abs(t - landing.timestamp))][0]
        try:
            foot = np.linalg.solve(H, [*hoop, 1.0])
        except np.linalg.LinAlgError:
            continue
        if abs(foot[2]) < 1e-8:
            continue
        x, y = foot[:2] / foot[2]
        if abs(landing.pixel_x - x) > height * 0.50 or not height * 0.40 < y - landing.pixel_y < height * 1.65:
            continue
        # A catch can still be moving laterally. Use the point closest to the
        # shooter's chest at the start of the rise, before the ball lifts away.
        anchors = []
        for i in range(start, peak):
            bf = samples[i]
            if bf.ball_handler_track_num != shooter or bf.timestamp - samples[start].timestamp > 0.16:
                continue
            p = next((p for p in players[bf.timestamp] if p[0] == shooter), None)
            if p is not None and p[2] is not None and p[3] is not None:
                l, t, r, b = p[1]
                anchors.append((math.hypot(bf.pixel_x - (l+r)/2, bf.pixel_y - (t + 0.42*(b-t))), i, p[2:4]))
        if not anchors or min(anchors)[0] > 0.55 * height:
            continue
        _, release, xy = min(anchors)
        t0 = samples[release].timestamp
        # A rim-traced flight, block or confirmed make outranks this geometric fallback.
        if any(t0 <= lock["release_ts"] <= landing.timestamp + 0.2 and (
            lock.get("reaches_rim") or lock.get("blocked_by") or lock.get("bib_confirmed")
        ) for lock in locks):
            continue
        # A late pose on the descent cannot start a second shot.
        locks[:] = [lock for lock in locks if not (t0 <= lock["release_ts"] <= landing.timestamp + 0.2)]
        stop = end
        while stop + 1 < len(samples) and samples[stop + 1].timestamp <= landing.timestamp + 0.15:
            stop += 1
        locks.append(dict(release_idx=release, release_ts=t0, end_ts=samples[stop].timestamp,
                          shooter_num=shooter, shooter_xy=xy, hoop_xy=hoop,
                          confidence=0.68, action_kind="observed_arc_toward_basket"))
        for i in range(release, stop + 1):
            bf = samples[i]
            alpha = (bf.timestamp - t0) / (samples[stop].timestamp - t0)
            bf.ball_handler_track_num = shooter if i == release else None
            bf.ball_state = "shooting"
            bf.is_airborne_estimated = i > release
            bf.estimated_court_x = round(xy[0] + alpha * (hoop[0] - xy[0]), 3)
            bf.estimated_court_y = round(xy[1] + alpha * (hoop[1] - xy[1]), 3)
            if i > release:
                bf.observation_state = "estimated"


def _arc_shooter(window: ReleaseWindow, tracks: list[ActiveTrack], sides: dict[int, str]) -> int | None:
    """Only link an arc to one observed shooter with a number across release."""
    if window.kind != "arc":
        return None
    start = window.start
    near = [(tr, p) for tr in tracks if sides.get(tr.track_num, "unknown") in ("offense", "unknown")
            for p in tr.points if p.timestamp == start and p.observation_state == "observed"
            and at_release_height(window.path[0].det, p.bbox)]
    if len(near) != 1:
        return None
    tr, point = near[0]
    if sides.get(tr.track_num) != "offense" or point.detection_confidence < .55:
        return None
    number = clear_read(point)
    if number is None or consistent_number(tr.points) != number:
        return None
    offsets = [p.timestamp - start for p in tr.points
               if p.observation_state == "observed" and clear_read(p) == number]
    if not any(-.85 <= dt < 0 for dt in offsets) or not any(0 < dt <= .85 for dt in offsets):
        return None
    if tr.track_num in conflicting_jerseys(tracks, sides):
        return None
    return tr.track_num


def _recover_shot_windows(
    detections: dict[float, list[Detection]], frames: list[BallFrame],
    events: list[BallEvent], rim_fallbacks: list[BallEvent], hoop: tuple[float, float],
    tracks: list[ActiveTrack] | None = None, sides: dict[int, str] | None = None,
) -> None:
    """Rescue measured highlight arcs when the player tracker lost the shooter.

    Preserve stronger locks and contested possessions. A prolonged rim roll
    can retime a late rim fallback, but cannot create a new attempt by itself.
    """
    for window in release_windows(detections):
        start, end = window.start, window.end
        overlap = [e for e in events if e.end_time >= start - .2 and e.start_time <= end + .2]
        shots = [e for e in overlap if e.event_type == "shot"]
        if any(e not in rim_fallbacks for e in shots):
            continue
        if window.kind == "rim roll" and not any(start + .3 <= e.start_time <= end for e in shots):
            continue
        if any(e.event_type in ("block", "turnover", "steal", "rebound")
               and start <= e.start_time < end for e in overlap):
            continue
        # A pass caught before release is valid. An estimated pass to a
        # bystander halfway down the arc is not a second ball.
        events[:] = [e for e in events if e not in shots and not (
            e.event_type == "pass" and e.start_time < end and e.end_time > start
        )]
        next_shot = min((e.start_time for e in events if e.event_type == "shot"
                         and e.start_time > end), default=math.inf)
        for e in events:
            if e.event_type == "rebound" and end <= e.start_time < next_shot and any(
                e.target_track_num == s.actor_track_num for s in shots
            ):
                e.target_track_num = None
                e.evidence = f"Track #{e.actor_track_num} recovered the ball at t={e.start_time:.2f}s."
        actor = _arc_shooter(window, tracks or [], sides or {})
        label = "Unassigned" if actor is None else f"Candidate track #{actor} on"
        events.append(BallEvent(
            event_type="shot", start_time=start, end_time=end,
            actor_track_num=actor, target_track_num=None, court_x=None, court_y=None,
            end_court_x=hoop[0], end_court_y=hoop[1], is_estimated=True, confidence=.68,
            evidence=f"{label} {window.kind} at t={start:.3f}s ({len(window.path)} ball detections).",
        ))
        observed = {b.ts: b.det for b in window.path}
        for bf in frames:
            if not start <= bf.timestamp <= end:
                continue
            bf.ball_handler_track_num = None
            bf.ball_state = "shooting"
            bf.is_airborne_estimated = True
            bf.estimated_court_x = bf.estimated_court_y = None
            det = observed.get(bf.timestamp)
            if det is None:
                bf.pixel_x = bf.pixel_y = None
                bf.observation_state, bf.confidence = "missing", 0.0
            else:
                bf.pixel_x, bf.pixel_y = det.center
                bf.observation_state, bf.confidence = "observed", det.score


def track_basketball_and_events(
    frames: list[tuple[float, int, np.ndarray, float]],
    detections_by_ts: dict[float, list[Detection]],
    tracks: list[ActiveTrack],
    homographies_by_ts: dict[float, tuple[np.ndarray, float]],
    *,
    team_side_by_num: dict[int, str],
    court_standard: str = "NBA",
    offensive_direction: str | None = None,
    has_native_basketball_detector: bool = False,
    highlight: bool = False,
) -> tuple[list[BallFrame], list[BallEvent]]:
    """Track basketball in pixel & estimated court coordinates, infer handler, shot-flight lock,
    and pass/shot/block/rebound/turnover events.

    When `has_native_basketball_detector=True` (DEIM-M-640 / YOLOX-S-800 basketball models), leverages
    native `ball`, `player-in-possession`, `player-jump-shot`, `player-layup-dunk`, `player-shot-block`,
    `rim`, and `ball-in-basket` detections. Once a shot is released, a **Shot-Flight Lock** keeps the
    ball gliding smoothly from shooter -> target rim so bystanders along the 2D flight path NEVER
    hijack ball-handler status or trigger false `pass` events.

    With native highlight tracking, a color patch can extend a recent measured
    trajectory but cannot establish possession. High-confidence pose + ball
    evidence can replace weak extrapolations outside a shot flight.
    """
    if not frames:
        return [], []

    # Quick lookup: timestamp -> list of (track_num, bbox, court_x, court_y, action_tag, action_score)
    players_at_ts: dict[float, list[tuple[int, tuple[float, float, float, float], float | None, float | None, str | None, float]]] = {}
    off_xs_all: list[float] = []
    for tr in tracks:
        is_off = team_side_by_num.get(tr.track_num) == "offense"
        for pt in tr.points:
            players_at_ts.setdefault(pt.timestamp, []).append(
                (tr.track_num, pt.bbox, pt.court_x, pt.court_y, pt.action_tag, pt.action_score)
            )
            if is_off and pt.court_x is not None:
                off_xs_all.append(float(pt.court_x))

    # Collect native rim pixel center (median across frames) and ball-in-basket detections
    rim_pts: list[tuple[float, float]] = []
    ball_in_basket_hits: list[tuple[float, float]] = []
    for ts, dets in detections_by_ts.items():
        for d in dets:
            if d.label == "rim" and d.score >= 0.40:
                rim_pts.append(d.center)
            elif d.label == "ball_in_basket" and d.score >= 0.34:
                ball_in_basket_hits.append((ts, d.score))
    ball_in_basket_ts = [t for t, _s in ball_in_basket_hits]
    rim_pixel_med: tuple[float, float] | None = (
        (float(np.median([p[0] for p in rim_pts])), float(np.median([p[1] for p in rim_pts])))
        if rim_pts
        else None
    )

    spec = COURT_SPECS.get(court_standard.upper(), COURT_SPECS["NBA"])
    court_l, court_w = spec["length"], spec["width"]
    left_hoop = (spec["hoop_offset"], court_w / 2.0)
    right_hoop = (court_l - spec["hoop_offset"], court_w / 2.0)
    if offensive_direction == "left":
        default_target_hoop = left_hoop
    elif offensive_direction == "right":
        default_target_hoop = right_hoop
    elif off_xs_all and float(np.median(off_xs_all)) < court_l * 0.48:
        default_target_hoop = left_hoop
    else:
        default_target_hoop = right_hoop

    # 2D pixel Kalman state [x, y, vx, vy]
    state: np.ndarray | None = None
    last_ts: float | None = None
    last_handler_num: int | None = None
    last_handler_hold_s: float = 0.0
    missed_gap = 0.0
    prev_gray: np.ndarray | None = None
    last_obs_xy: tuple[float, float] | None = None
    last_obs_ts: float | None = None
    ball_frames: list[BallFrame] = []

    # Layer-2 Shot-Flight Lock state machine
    active_shot: dict[str, Any] | None = None
    locked_shots: list[dict[str, Any]] = []
    last_shot_end_ts: float = -10.0
    offense_nums = {num for num, side in team_side_by_num.items() if side == "offense"}
    rim_flights = find_rim_flights(detections_by_ts, players_at_ts, offense_nums)
    observations: dict[float, Detection] = {}
    flight_ball = {t: det for f in rim_flights for t, det in f.path.items()}
    contacts = supported_contacts(tracks, team_side_by_num, detections_by_ts) if has_native_basketball_detector else {}

    strict = highlight and has_native_basketball_detector
    measured = measured_controls(tracks, team_side_by_num, detections_by_ts) if strict else {}
    last_native = None
    for ts, _fidx, frame, scale_to_orig in frames:
        dt = 0.1 if last_ts is None else max(0.01, ts - last_ts)
        last_ts = ts
        if strict and active_shot is None and (dt > .45 or missed_gap > .45):
            # A velocity from before a long occlusion cannot veto reacquisition.
            state = last_obs_xy = last_obs_ts = last_native = None
            last_handler_num = None
            last_handler_hold_s = 0.
        hf_orig = frame.shape[0] * scale_to_orig
        cur_gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        frame_players = [
            p for p in players_at_ts.get(ts, [])
            if team_side_by_num.get(p[0]) in ("offense", "defense")
        ]

        # 1. Gather basketball detections (masking HUD strips, neon sneakers, & foot zones)
        #    For native basketball models, also allow high-arc airborne shots up to top 2% of frame.
        y_top_lim = hf_orig * (0.02 if has_native_basketball_detector else 0.06)
        contact = measured.get(ts) or contacts.get(ts)
        if contact and (contact.track not in offense_nums or active_shot is not None):
            contact = None
        det_balls = [
            d for d in detections_by_ts.get(ts, [])
            if d.label == "basketball"
            and (y_top_lim <= d.center[1] <= hf_orig * 0.85)
            and _is_basketball_colored_patch(frame, d.bbox, scale_to_orig, strict=not has_native_basketball_detector)
            and ((contact and d is contact.ball)
                 or not _is_in_player_sneaker_zone(d.center[0], d.center[1], frame_players))
        ]
        # Keep moving orange candidates even when a low-score neural detection is present.
        orange_dets = [
            d for d in _detect_orange_ball_candidates(frame, prev_gray, scale_to_orig)
            if not _is_in_player_sneaker_zone(d.center[0], d.center[1], frame_players)
            or (state is not None and math.hypot(d.center[0] - state[0] - state[2] * dt,
                                                d.center[1] - state[1] - state[3] * dt) < 0.05 * hf_orig)
        ]
        if strict and active_shot is None:
            # A moving patch on a jersey, face or sign cannot seed a ball
            # trajectory or keep it alive indefinitely without a real detection.
            orange_dets = [d for d in orange_dets if last_native is not None
                           and 0 < ts - last_native[0] <= .31
                           and math.dist(d.center, last_native[1]) <= hf_orig * .18]
        raw_dets = det_balls + orange_dets

        # 2. Geometrically filter candidates: near an active player OR moving airborne ball inside court/rim band
        nearest_H = None
        if homographies_by_ts:
            nearest_t = min(homographies_by_ts.keys(), key=lambda t: abs(t - ts))
            nearest_H = homographies_by_ts[nearest_t][0]

        def _candidate_player_proximity(det: Detection) -> tuple[float, bool, bool]:
            cx, cy = det.center
            best_d = 99.0
            near_off = False
            near_poss_action = False
            for tnum, bbox, _pcx, _pcy, atag, asc in frame_players:
                bx1, by1, bx2, by2 = bbox
                bw, bh = max(14.0, bx2 - bx1), max(28.0, by2 - by1)
                hx, hy = (bx1 + bx2) / 2.0, by1 + bh * 0.42
                d_norm = math.hypot((cx - hx) / max(bw * 1.1, 28.0), (cy - hy) / max(bh * 0.72, 36.0))
                if d_norm < best_d:
                    best_d = d_norm
                    near_off = team_side_by_num.get(tnum) == "offense"
                    near_poss_action = atag in ("in_possession", "jump_shot", "layup_dunk") and asc >= 0.40
            return best_d, near_off, near_poss_action

        # Per-frame rim bbox centers (suppresses static orange-rim false ball detections when no shot is live)
        frame_rim_centers = [d.center for d in detections_by_ts.get(ts, []) if d.label == "rim" and d.score >= 0.40]
        active_rim_pt = frame_rim_centers[0] if frame_rim_centers else rim_pixel_med
        prev_near_rim = (
            state is not None
            and active_rim_pt is not None
            and math.hypot(float(state[0]) - active_rim_pt[0], float(state[1]) - active_rim_pt[1]) < hf_orig * 0.32
        )
        prev_rising = state is not None and float(state[3]) < -50.0

        valid_dets: list[tuple[Detection, float, bool, bool]] = []
        for d in raw_dets:
            p_dist, near_off, near_poss_action = _candidate_player_proximity(d)
            in_court_band = True
            if nearest_H is not None:
                proj = project_point_to_court(nearest_H, d.center[0], d.center[1])
                in_court_band = proj is not None and (-5.0 <= proj[0] <= court_l + 5.0 and -4.0 <= proj[1] <= court_w + 4.0)
            dist_to_rim = (
                math.hypot(d.center[0] - active_rim_pt[0], d.center[1] - active_rim_pt[1])
                if active_rim_pt is not None
                else 1e9
            )
            near_rim = dist_to_rim < hf_orig * 0.35
            # Reject orange-rim / stanchion false ball detections (e.g. DEIM fires conf=0.23-0.52 on orange rim!)
            # when the ball wasn't approaching the rim and no shooting/rim-adjacent player is right there.
            on_rim_noise = dist_to_rim < 62.0 * scale_to_orig and d.score < 0.65
            if on_rim_noise and not prev_near_rim and not prev_rising and not (near_poss_action and p_dist < 1.2):
                continue
            # Reject upper-stands / scoreboard orange false positives (y < 11% of frame, far from players & not a live shot arc)
            if d.center[1] < hf_orig * 0.11 and p_dist > 1.8 and d.score < 0.62 and not prev_rising and not prev_near_rim:
                continue
            # Reject stationary background false positives (e.g., bald spectator head / baseline sign)
            if p_dist > 1.20 and not near_rim:
                mot = _patch_pixel_motion(cur_gray, prev_gray, d.bbox, scale_to_orig)
                if mot is not None and mot < 6.0 and d.score < 0.75:
                    continue
            if d.label == "basketball_orange":
                if p_dist > 1.85 and not in_court_band:
                    continue
                if p_dist > 2.6:
                    continue
            else:
                if not in_court_band and not near_rim and p_dist > 2.2:
                    continue
            # Reject weak jumps to a distant jersey during a dribble.
            # Strong neural detections and verified flights can reacquire.
            if (has_native_basketball_detector and last_handler_num is not None
                    and last_obs_ts is not None and ts - last_obs_ts <= 0.55
                    and state is not None and active_shot is None
                    and not near_poss_action
                    and (d.label == "basketball_orange" or d.score < 0.45)):
                jump = math.hypot(d.center[0] - state[0], d.center[1] - state[1])
                if jump > hf_orig * max(0.12, dt * 1.4):
                    continue
            valid_dets.append((d, p_dist, near_off, near_poss_action))
        prev_gray = cur_gray

        chosen: Detection | None = None
        if valid_dets:
            if state is not None:
                pred_x = state[0] + state[2] * dt * 0.75
                pred_y = state[1] + state[3] * dt * 0.75
                max_jump_px = max(195.0, 1850.0 * dt) * scale_to_orig
                reachable = [
                    item for item in valid_dets
                    if math.hypot(item[0].center[0] - pred_x, item[0].center[1] - pred_y) <= max_jump_px
                    or (item[0].label == "basketball" and item[0].score >= 0.68 and item[2] and item[1] < 1.15)
                    or (item[0].label == "basketball" and item[2] and item[3] and item[1] < 1.25)
                ]
                # Only jump across court after a real missed gap (>=0.45s) AND only onto a high-confidence / possession-confirmed ball
                if reachable:
                    pool = reachable
                elif missed_gap >= 0.45:
                    pool = [
                        item for item in valid_dets
                        if item[0].label == "basketball"
                        and (item[0].score >= 0.52 or (item[3] and item[1] < 1.1))
                    ]
                else:
                    pool = []
                if pool:
                    def _cand_score(item: tuple[Detection, float, bool, bool]) -> float:
                        d, p_dist, near_off, near_poss = item
                        neural_bonus = 0.14 if d.label == "basketball" else 0.0
                        poss_bonus = 0.20 if (near_poss and near_off and p_dist < 1.35) else (0.12 if (near_poss and p_dist < 1.4) else 0.0)
                        off_bonus = 0.16 if (near_off and p_dist < 1.6) else (0.06 if p_dist < 1.6 else -0.10)
                        k_pen = 6.0 * math.hypot(d.center[0] - pred_x, d.center[1] - pred_y) / max(1.0, hf_orig)
                        return d.score + neural_bonus + poss_bonus + off_bonus - k_pen
                    chosen = max(pool, key=_cand_score)[0]
            else:
                chosen = max(
                    valid_dets,
                    key=lambda item: (
                        item[0].score
                        + (0.34 if item[0].label == "basketball" else 0.0)
                        + (0.28 if item[3] and item[1] < 1.4 else 0.0)
                        + (0.20 if item[2] and item[1] < 1.6 else 0.0)
                    ),
                )[0]

        # Confirmed moving contact beats a color blob or an extrapolation toward
        # a bystander. It must still pass the color, HUD and rim gates above.
        if (contact and any(d is contact.ball for d, *_ in valid_dets)
                and (last_handler_num in (None, contact.track)
                     or (ts in measured and (chosen is None or chosen.label == "basketball_orange"
                                              or chosen.score < .55)))):
            chosen = contact.ball
        chosen = flight_ball.get(ts, chosen)
        if chosen is not None:
            observations[ts] = chosen
            if strict and chosen.label == "basketball" and chosen.score >= .55:
                last_native = ts, chosen.center
        px: float | None = None
        py: float | None = None
        conf = 0.0
        obs_state = "missing"

        prev_obs_xy: tuple[float, float] | None = None
        prev_obs_ts: float | None = None
        if chosen is not None:
            cx, cy = chosen.center
            if state is None:
                state = np.array([cx, cy, 0.0, 0.0], dtype=np.float64)
            else:
                if last_obs_xy is not None and last_obs_ts is not None and 0.03 <= (ts - last_obs_ts) <= 0.25:
                    prev_obs_xy = last_obs_xy
                    prev_obs_ts = last_obs_ts
                vx = 0.5 * state[2] + 0.5 * ((cx - state[0]) / dt)
                vy = 0.5 * state[3] + 0.5 * ((cy - state[1]) / dt)
                state = np.array([cx, cy, vx, vy], dtype=np.float64)
            px, py = round(cx, 2), round(cy, 2)
            conf = chosen.score
            obs_state = "observed"
            if chosen.score >= 0.45:
                last_obs_xy = (cx, cy)
                last_obs_ts = ts
            missed_gap = 0.0
        elif state is not None and missed_gap < 0.65:
            state[0] += state[2] * dt * 0.65
            state[1] += state[3] * dt * 0.65
            px, py = round(float(state[0]), 2), round(float(state[1]), 2)
            conf = 0.28
            obs_state = "interpolated"
            missed_gap += dt
        else:
            missed_gap += dt

        # ------------------------------------------------------------------
        # Layer-2 Shot-Flight Lock: while a shot is airborne toward the rim,
        # NEVER assign handler_num to bystanders standing under the flight path!
        # ------------------------------------------------------------------
        shot_flight_active_this_frame = False
        flight = next((f for f in rim_flights if f.release_ts == ts), None)
        if flight is not None:
            if active_shot is not None and active_shot["shooter_num"] == flight.shooter_num:
                active_shot["expected_flight_s"] = flight.arrival_ts - float(active_shot["release_ts"])
                active_shot["reaches_rim"] = True
                active_shot["net_drop_confirmed"] = flight.through_net
                flight = None
            else:
                if (active_shot is not None and active_shot["action_kind"] == "kinematic_shot"
                        and not active_shot["reaches_rim"]
                        and active_shot["shooter_num"] in offense_nums and flight.shooter_num in offense_nums):
                    _recover_jump_pass(ball_frames, observations, players_at_ts, active_shot["release_idx"],
                                       active_shot["shooter_num"], flight.shooter_num)
                active_shot = None
                if locked_shots and flight.release_ts - float(locked_shots[-1]["end_ts"]) < 1.0 and not (
                    locked_shots[-1]["rim_arrived"] or locked_shots[-1]["blocked_by"] is not None
                ):
                    locked_shots.pop()
        if active_shot is not None:
            elapsed = ts - float(active_shot["release_ts"])
            # 1. Early Exit: Blocked shot within 0.80s of release (native `shot_block` pose OR clean vertical block
            #    where ball reverses away from rim >= 54px while a defender is directly contesting the shooter/ball!)
            if elapsed <= 0.80 and not active_shot["rim_arrived"] and not active_shot["reaches_rim"]:
                blk_def = None
                nearest_def_px: tuple[int, float] | None = None
                for tnum, bbox, pcx, pcy, atag, asc in frame_players:
                    if team_side_by_num.get(tnum) != "defense":
                        continue
                    bx1, by1, bx2, by2 = bbox
                    if px is not None and py is not None:
                        d_blk = math.hypot(px - (bx1 + bx2) / 2.0, py - (by1 + (by2 - by1) * 0.28))
                        if nearest_def_px is None or d_blk < nearest_def_px[1]:
                            nearest_def_px = (tnum, d_blk)
                        if atag == "shot_block" and asc >= 0.52 and d_blk < max(75.0, (by2 - by1) * 0.58):
                            blk_def = (tnum, asc)
                if obs_state == "observed" and state is not None and px is not None and py is not None and active_rim_pt is not None:
                    rim_d_now = math.hypot(float(px) - active_rim_pt[0], float(py) - active_rim_pt[1])
                    min_rd = float(active_shot.get("min_rim_dist") or rim_d_now)
                    if rim_d_now < min_rd:
                        active_shot["min_rim_dist"] = rim_d_now
                        min_rd = rim_d_now
                    # Remember closest defender when ball was closest to rim/shooter apex (for vertical blocks!)
                    if nearest_def_px is not None and nearest_def_px[1] < 115.0 * scale_to_orig:
                        active_shot["apex_defender"] = nearest_def_px[0]
                    moving_away_pose = (
                        active_shot.get("prev_rim_dist") is not None
                        and rim_d_now > float(active_shot["prev_rim_dist"]) + 75.0 * scale_to_orig
                    )
                    rebounded_away_kinematic = (
                        elapsed >= 0.20
                        and float(active_shot["shot_dist_ft"]) <= 15.0
                        and min_rd >= 34.0 * scale_to_orig
                        and (rim_d_now - min_rd) >= 48.0 * scale_to_orig
                        and active_shot.get("apex_defender") is not None
                    )
                    if (blk_def is not None and float(state[3]) > 180.0 and moving_away_pose) or rebounded_away_kinematic:
                        blocker_id = blk_def[0] if blk_def is not None else int(active_shot["apex_defender"])
                        blocker_cf = blk_def[1] if blk_def is not None else 0.72
                        active_shot["blocked_by"] = blocker_id
                        active_shot["block_ts"] = ts
                        active_shot["block_conf"] = blocker_cf
                        active_shot["end_ts"] = ts
                        locked_shots.append(active_shot)
                        last_shot_end_ts = ts
                        active_shot = None

            # Track highest point (minimum pixel_y) reached on EVERY frame of flight from release onward
            if active_shot is not None and obs_state == "observed" and py is not None:
                active_shot["min_flight_py"] = min(float(active_shot["min_flight_py"]), float(py))

            # 1b. Anti-Dribble / Pump-Fake Early Abort (0.15-0.45s):
            # A real jump shot rises smoothly above release height; if the ball NEVER rose (>=20px upward)
            # and drops straight downward toward the floor (dribble) or stays inside the shooter's dribble
            # zone, abort the false shot lock immediately and restore `dribbling` (with ZERO cooldown so a
            # real shot 1-2s later locks cleanly!).
            if (
                active_shot is not None
                and not active_shot["rim_arrived"]
                and not active_shot["reaches_rim"]
                and 0.15 <= elapsed <= 0.45
            ):
                rel_py = active_shot.get("release_py")
                min_fpy = active_shot.get("min_flight_py")
                never_rose = (
                    rel_py is not None
                    and min_fpy is not None
                    and float(min_fpy) >= float(rel_py) - 20.0 * scale_to_orig
                )
                dropped_to_dribble = (
                    obs_state == "observed"
                    and py is not None
                    and rel_py is not None
                    and float(py) > float(rel_py) + 28.0 * scale_to_orig
                    and state is not None
                    and float(state[3]) > 60.0
                )
                sh_now = next(
                    (p for p in frame_players if p[0] == active_shot["shooter_num"] and p[2] is not None and p[3] is not None),
                    None,
                )
                shooter_still_dribbling = False
                if sh_now is not None and px is not None and py is not None:
                    sbx1, sby1, sbx2, sby2 = sh_now[1]
                    sbh = max(28.0, sby2 - sby1)
                    sbw = max(14.0, sbx2 - sbx1)
                    d_sh = math.hypot((px - (sbx1 + sbx2) / 2.0) / max(sbw * 1.1, 28.0), (py - (sby1 + sbh * 0.48)) / max(sbh * 0.72, 36.0))
                    if (sh_now[4] == "in_possession" and sh_now[5] >= 0.50) or (d_sh < 0.85 and py > sby1 + sbh * 0.35):
                        shooter_still_dribbling = True
                if (
                    float(active_shot["shot_dist_ft"]) >= 8.0
                    and never_rose
                    and (dropped_to_dribble or shooter_still_dribbling)
                    and active_shot.get("action_kind") in ("kinematic_shot", "jump_shot")
                ):
                    sh_num_ab = int(active_shot["shooter_num"])
                    rel_idx_ab = int(active_shot["release_idx"])
                    for k_ab in range(rel_idx_ab, len(ball_frames)):
                        bf_ab = ball_frames[k_ab]
                        bf_ab.ball_handler_track_num = sh_num_ab
                        bf_ab.ball_state = "dribbling"
                        bf_ab.is_airborne_estimated = False
                        # Anchor to shooter's court position at that frame if available
                        sh_pt_ab = next(
                            (p for p in players_at_ts.get(bf_ab.timestamp, []) if p[0] == sh_num_ab and p[2] is not None and p[3] is not None),
                            None,
                        )
                        if sh_pt_ab is not None:
                            bf_ab.estimated_court_x = round(float(sh_pt_ab[2]), 3)
                            bf_ab.estimated_court_y = round(float(sh_pt_ab[3]), 3)
                    last_handler_num = sh_num_ab
                    last_handler_hold_s = 0.0
                    active_shot = None

            # 2. Rim Arrival / Drop-through / Timeout check
            if active_shot is not None:
                rim_d_now = (
                    math.hypot(float(px) - active_rim_pt[0], float(py) - active_rim_pt[1])
                    if (px is not None and py is not None and active_rim_pt is not None and obs_state == "observed")
                    else None
                )
                if rim_d_now is not None:
                    active_shot["prev_rim_dist"] = rim_d_now
                bib_near_now = any(abs(t_b - ts) <= 0.16 for t_b in ball_in_basket_ts)
                if not active_shot["rim_arrived"] and elapsed >= 0.25:
                    if bib_near_now or (rim_d_now is not None and rim_d_now <= 38.0 * scale_to_orig):
                        active_shot["rim_arrived"] = True
                        active_shot["rim_arrival_ts"] = ts
                        if bib_near_now:
                            active_shot["bib_confirmed"] = True

                # Hold ball cleanly at rim for 0.30s drop-through after arrival, or exit on flight timeout
                if active_shot["rim_arrived"]:
                    # Check clean vertical drop-through directly inside net cylinder beneath rim center:
                    # ONLY valid if ball was previously seen AT/ABOVE the rim plane (`min_flight_py <= rim_y + 14px`)
                    # and now drops strictly vertically (vy >= 100px/s, |vx| <= 95px/s) under the hoop!
                    if (
                        obs_state == "observed"
                        and conf >= 0.48
                        and px is not None
                        and py is not None
                        and active_rim_pt is not None
                        and float(active_shot.get("min_flight_py") or 1e9) <= (active_rim_pt[1] + 14.0 * scale_to_orig)
                        and abs(float(px) - active_rim_pt[0]) <= 28.0 * scale_to_orig
                        and (active_rim_pt[1] + 18.0 * scale_to_orig) <= float(py) <= (active_rim_pt[1] + 85.0 * scale_to_orig)
                        and state is not None
                        and float(state[3]) >= 100.0
                        and abs(float(state[2])) <= 95.0
                    ):
                        active_shot["net_drop_confirmed"] = True
                    since_arr = ts - float(active_shot["rim_arrival_ts"])
                    if since_arr > 0.32:
                        active_shot["end_ts"] = float(active_shot["rim_arrival_ts"])
                        locked_shots.append(active_shot)
                        last_shot_end_ts = ts
                        active_shot = None
                    else:
                        shot_flight_active_this_frame = True
                elif elapsed > float(active_shot["expected_flight_s"]) + 0.25:
                    # Below-Rim Pass Rejection Guard: if a kinematic shot timed out WITHOUT ever reaching rim
                    # height (`min_flight_py > rim_y + 28px`) or arriving near the rim or getting blocked, it was
                    # a low chest/baseline pass (e.g. PHI@LAL P005 t=57.8s), NOT a shot at a 10-ft hoop!
                    below_rim_pass = (
                        active_shot.get("action_kind") == "kinematic_shot"
                        and not active_shot.get("bib_confirmed")
                        and active_shot.get("blocked_by") is None
                        and active_rim_pt is not None
                        and float(active_shot.get("min_flight_py") or 1e9) > (active_rim_pt[1] + 28.0 * scale_to_orig)
                    )
                    if below_rim_pass:
                        for k_rb in range(int(active_shot["release_idx"]), len(ball_frames)):
                            ball_frames[k_rb].ball_state = "passing"
                    else:
                        active_shot["end_ts"] = ts
                        locked_shots.append(active_shot)
                        last_shot_end_ts = ts
                    active_shot = None
                else:
                    shot_flight_active_this_frame = True

        # Determine nearest player in pixel space (SKIPPED completely during Shot-Flight Lock!)
        handler_num: int | None = None
        handler_court: tuple[float, float] | None = None
        handler_action: str | None = None
        ball_speed_px = math.hypot(float(state[2]), float(state[3])) if state is not None else 0.0
        ball_rising_fast = state is not None and float(state[3]) < -55.0
        if not shot_flight_active_this_frame and px is not None and py is not None:
            # First compute raw normalized distances to all players
            cands: list[tuple[int, str, float, tuple[float, float] | None, str | None, float]] = []
            for tnum, bbox, pcx, pcy, atag, asc in frame_players:
                side = team_side_by_num.get(tnum, "unknown")
                bx1, by1, bx2, by2 = bbox
                bw, bh = max(14.0, bx2 - bx1), max(28.0, by2 - by1)
                hx, hy = (bx1 + bx2) / 2.0, by1 + bh * 0.42
                raw_dist = math.hypot((px - hx) / max(bw * 1.1, 28.0), (py - hy) / max(bh * 0.72, 36.0))
                at_contact = contact and contact.track == tnum and chosen is contact.ball
                if raw_dist < 0.85 or at_contact:
                    cands.append((tnum, side, raw_dist, (pcx, pcy) if (pcx is not None and pcy is not None) else None, atag, asc))

            min_off_dist = min((c[2] for c in cands if c[1] == "offense"), default=99.0)
            has_offense_on_court = any(team_side_by_num.get(p[0]) == "offense" for p in frame_players)
            best_score = 1e9
            for tnum, side, raw_dist, p_court, atag, asc in cands:
                if strict and chosen is not None and chosen.label == "basketball_orange" and tnum != last_handler_num:
                    continue
                # A prediction can continue a dribble, never start a new touch.
                if chosen is None and (tnum != last_handler_num or missed_gap > 0.45):
                    continue
                # Basketball Domain Hard Constraint (Offensive Possession Lock):
                # During a live offensive possession, a defender NEVER gets the ball-handler halo unless
                # the ball is literally held tightly in their hands (<0.65 norm dist), moving slowly (<110px/s),
                # NOT rising on a shot, AND no offensive player is within 1.65 norm dist (true steal / def rebound).
                if side == "defense" and has_offense_on_court:
                    if ball_rising_fast or ball_speed_px > 110.0:
                        continue
                    if min_off_dist < 1.65:
                        continue
                    if raw_dist > 0.65:
                        continue
                weight = 0.72 if side == "offense" else 1.35
                if atag in ("in_possession", "jump_shot", "layup_dunk") and asc >= 0.42:
                    weight *= 0.62
                if tnum == last_handler_num:
                    # A teammate crossing the dribbler is often closer to the ball
                    # for a few frames. Retain control while it stays within reach.
                    weight *= 0.65
                    if raw_dist < 0.58:
                        raw_dist = max(0.0, raw_dist - 0.32)
                eff_dist = raw_dist * weight
                if contact and contact.track == tnum and chosen is contact.ball:
                    eff_dist = -1.0
                if eff_dist < best_score:
                    best_score = eff_dist
                    handler_num = tnum
                    handler_action = atag
                    handler_court = p_court

            # Anti-Hijack Gate: never switch ball handler >=12ft across the court onto a different player purely
            # from a weak stray detection (conf < 0.38) with NO native `in_possession` confirmation while the
            # prior handler is still active on court (fixes P002 t=15.2s stray 0.26 noise hijacking fast break!).
            if (
                handler_num is not None
                and last_handler_num is not None
                and handler_num != last_handler_num
                and last_handler_hold_s < 0.65
                and conf < 0.38
                and handler_action not in ("in_possession", "jump_shot", "layup_dunk")
                and handler_court is not None
            ):
                prev_pl = next((p for p in frame_players if p[0] == last_handler_num and p[2] is not None and p[3] is not None), None)
                if prev_pl is not None and math.hypot(handler_court[0] - float(prev_pl[2]), handler_court[1] - float(prev_pl[3])) >= 12.0:
                    handler_num = None
                    handler_court = None
                    handler_action = None

        # Pose is a fallback only during occlusion. Never move an observed ball to a distant player.
        if not shot_flight_active_this_frame and has_native_basketball_detector and chosen is None and handler_num is None:
            has_offense_on_court = any(team_side_by_num.get(p[0]) == "offense" for p in frame_players)
            min_act_sc = 0.50
            action_cands = [
                p for p in frame_players
                if p[4] in ("in_possession", "jump_shot", "layup_dunk")
                and p[5] >= min_act_sc
                and p[2] is not None and p[3] is not None
                and (not has_offense_on_court or team_side_by_num.get(p[0]) == "offense")
                and (last_handler_num in (None, p[0]) or last_handler_hold_s >= 0.45)
            ]
            if action_cands:
                best_p = max(action_cands, key=lambda p: p[5])
                handler_num = best_p[0]
                handler_court = (best_p[2], best_p[3])
                handler_action = best_p[4]
                bx1, by1, bx2, by2 = best_p[1]
                px = round((bx1 + bx2) / 2.0, 2)
                py = round(by1 + (by2 - by1) * 0.38, 2)
                conf = max(conf, round(best_p[5] * 0.85, 4))
                obs_state = "estimated"
                # Anchor Kalman position to handler chest and zero runaway velocity
                state = np.array([px, py, 0.0, 0.0], dtype=np.float64)
                missed_gap = 0.0

        # Check NEW Shot-Release Trigger (enters Shot-Flight Lock starting on the NEXT frame so bystanders
        # standing under the ball arc cannot hijack handler_num or create false pass events!)
        if flight is not None or (
            not shot_flight_active_this_frame and active_shot is None and (ts - last_shot_end_ts) >= 0.45
            and not any(f.arrival_ts <= ts <= f.settled_ts + 0.3 for f in rim_flights)  # still bouncing on the rim
        ):
            trig_shooter: tuple[int, tuple[float, float, float, float], float, float, str, float] | None = None
            if flight is not None:
                shooter = next(p for p in frame_players if p[0] == flight.shooter_num)
                kind = shooter[4] if shooter[4] in SHOT_POSES else "kinematic_shot"
                trig_shooter = (shooter[0], shooter[1], *flight.shooter_xy, kind, 0.85)
            # Trigger 1: Strong native jump_shot / layup_dunk on an offensive player
            for tnum, bbox, pcx, pcy, atag, asc in frame_players if flight is None else ():
                if team_side_by_num.get(tnum) != "offense" or pcx is None or pcy is None:
                    continue
                if atag not in ("jump_shot", "layup_dunk"):
                    continue
                d_hoop = math.hypot(pcx - default_target_hoop[0], pcy - default_target_hoop[1])
                if has_native_basketball_detector and not ball_near_hands(detections_by_ts, ts, bbox):
                    continue
                # Hard basketball court-geometry gate: a layup/dunk cannot occur >14ft from the target basket,
                # and a standard jump shot cannot occur >38ft away (prevents 75ft full-court phantom shot arrows
                # during transition clips that start before a defensive rebound!).
                if atag == "layup_dunk" and d_hoop > 14.0:
                    continue
                if atag == "jump_shot" and d_hoop > 38.0:
                    continue
                # Rim finishes (layup/dunk) enter the basket within 0.0-0.85s (NEVER 2.1s later — prevents
                # cutting bigs from triggering 2s before an alley-oop lob is even thrown!); jumpers fly up to 2.1s.
                max_bib_ahead = 0.85 if atag == "layup_dunk" else 2.10
                has_upcoming_bib = any(0.0 <= (t_b - ts) <= max_bib_ahead for t_b in ball_in_basket_ts)
                is_cur_or_recent = (tnum == handler_num) or (tnum == last_handler_num and last_handler_hold_s <= 0.45)
                # High-confidence native shot pose (>=0.54) OR rim-adjacent layup/dunk (<=11.5ft takeoff!)
                if chosen is not None and not is_cur_or_recent:
                    continue
                if (asc >= 0.54 and is_cur_or_recent) or (
                    atag == "layup_dunk" and asc >= 0.36 and d_hoop <= 10.5 and (is_cur_or_recent or has_upcoming_bib)
                ) or (
                    asc >= 0.46 and is_cur_or_recent and has_upcoming_bib
                ):
                    if trig_shooter is None or asc > trig_shooter[5]:
                        trig_shooter = (tnum, bbox, pcx, pcy, atag, asc)

            # Trigger 2: Kinematic high-arc release strictly aimed at rim (when native pose didn't fire)
            # Tightened to <=27.5ft, strictly above head, vy<-175px/s, cos_aim>=0.72 so normal chest passes
            # from near halfcourt (e.g. P002 13.7s, P005 45.3s) NEVER false-trigger as shots!
            if trig_shooter is None and obs_state == "observed" and conf >= 0.48 and state is not None and px is not None and py is not None:
                cand_h = handler_num if (handler_num is not None and team_side_by_num.get(handler_num) == "offense") else (
                    last_handler_num if (last_handler_num is not None and team_side_by_num.get(last_handler_num) == "offense" and last_handler_hold_s <= 0.25) else None
                )
                if cand_h is not None:
                    pl_h = next((p for p in frame_players if p[0] == cand_h and p[2] is not None and p[3] is not None), None)
                    if pl_h is not None:
                        bx1, by1, bx2, by2 = pl_h[1]
                        bh = max(28.0, by2 - by1)
                        d_hoop_kin = math.hypot(float(pl_h[2]) - default_target_hoop[0], float(pl_h[3]) - default_target_hoop[1])
                        above_head = py < by1 - bh * 0.04
                        inst_vx = (px - prev_obs_xy[0]) / max(0.03, ts - prev_obs_ts) if (prev_obs_xy is not None and prev_obs_ts is not None) else float(state[2])
                        inst_vy = (py - prev_obs_xy[1]) / max(0.03, ts - prev_obs_ts) if (prev_obs_xy is not None and prev_obs_ts is not None) else float(state[3])
                        rising_hard = float(state[3]) < -175.0 or inst_vy < -220.0
                        aimed_at_rim = False
                        if active_rim_pt is not None and d_hoop_kin <= 27.5:
                            to_rx, to_ry = active_rim_pt[0] - px, active_rim_pt[1] - py
                            rn = math.hypot(to_rx, to_ry)
                            best_cos = -1.0
                            for vx_c, vy_c in ((float(state[2]), float(state[3])), (inst_vx, inst_vy)):
                                vn = math.hypot(vx_c, vy_c)
                                if rn > 10.0 and vn > 10.0:
                                    best_cos = max(best_cos, (to_rx * vx_c + to_ry * vy_c) / (rn * vn))
                            # A high-arc 3pt release launches at 55-70° above horizontal (cos ~ 0.62-0.85 to rim)
                            aimed_at_rim = best_cos >= 0.60 and rn <= 540.0 * scale_to_orig
                        if d_hoop_kin <= 27.5 and above_head and rising_hard and aimed_at_rim:
                            trig_shooter = (cand_h, pl_h[1], float(pl_h[2]), float(pl_h[3]), "kinematic_shot", round(min(0.82, conf + 0.12), 4))

            # Trigger 3: Rim-Entry Dunk / Alley-Oop / Tight Layup Finish!
            # Catches high-speed rim finishes (like PHI@LAL P004 Edgecombe finish or Queta/Wemby alley-oop lobs)
            # where the ball enters the rim cylinder directly from a paint attacker without a high parabolic arc!
            # Strict height & bib guard ensures waist-high paint dribbles under the rim pixel NEVER false-trigger.
            rim_entry_immediate = False
            if trig_shooter is None and obs_state == "observed" and conf >= 0.46 and active_rim_pt is not None and px is not None and py is not None:
                d_rim_cur = math.hypot(float(px) - active_rim_pt[0], float(py) - active_rim_pt[1])
                has_bib_close = any(-0.12 <= (t_b - ts) <= 0.40 for t_b in ball_in_basket_ts)
                approached_rim = (
                    prev_obs_xy is not None
                    and math.hypot(prev_obs_xy[0] - active_rim_pt[0], prev_obs_xy[1] - active_rim_pt[1]) >= d_rim_cur + 38.0 * scale_to_orig
                )
                tight_rim_entry = (
                    d_rim_cur <= 42.0 * scale_to_orig
                    and float(py) <= active_rim_pt[1] + 14.0 * scale_to_orig
                    and (has_bib_close or approached_rim)
                )
                if tight_rim_entry or (has_bib_close and d_rim_cur <= 58.0 * scale_to_orig and float(py) <= active_rim_pt[1] + 22.0 * scale_to_orig):
                    # Identify the attacking paint finisher (current/recent offensive handler <=12ft, or closest attacker <=9.5ft for alley-oop!)
                    fin_p = None
                    for cand_id in (handler_num, last_handler_num if last_handler_hold_s <= 0.55 else None):
                        if cand_id is not None and team_side_by_num.get(cand_id) == "offense":
                            pl_f = next((p for p in frame_players if p[0] == cand_id and p[2] is not None and p[3] is not None), None)
                            if pl_f is not None and math.hypot(float(pl_f[2]) - default_target_hoop[0], float(pl_f[3]) - default_target_hoop[1]) <= 12.0:
                                fin_p = pl_f
                                break
                    if fin_p is None:
                        near_off_rim = [
                            (math.hypot(float(p[2]) - default_target_hoop[0], float(p[3]) - default_target_hoop[1]), p)
                            for p in frame_players
                            if team_side_by_num.get(p[0]) == "offense" and p[2] is not None and p[3] is not None
                        ]
                        near_off_rim = [x for x in near_off_rim if x[0] <= 9.5]
                        if near_off_rim:
                            fin_p = min(near_off_rim, key=lambda x: x[0])[1]
                    if fin_p is not None:
                        fbx1, fby1, fbx2, fby2 = fin_p[1]
                        fbh = max(28.0, fby2 - fby1)
                        # Require ball at/above finisher's shoulder/head level (never waist-height paint dribble!)
                        if has_bib_close or float(py) <= fby1 + fbh * 0.25:
                            trig_shooter = (fin_p[0], fin_p[1], float(fin_p[2]), float(fin_p[3]), "rim_finish", round(min(0.88, max(conf, 0.78)), 4))
                            rim_entry_immediate = True

            if trig_shooter is not None:
                st_num, _sbbox, sx, sy, s_kind, s_conf = trig_shooter
                d_left = math.hypot(sx - left_hoop[0], sy - left_hoop[1])
                d_right = math.hypot(sx - right_hoop[0], sy - right_hoop[1])
                # Respect offensive_direction when known; otherwise nearest hoop
                hoop_use = default_target_hoop if offensive_direction in ("left", "right") else (left_hoop if d_left < d_right else right_hoop)
                shot_dist = math.hypot(sx - hoop_use[0], sy - hoop_use[1])
                exp_flight = max(0.48, min(1.55, 0.42 + 0.042 * shot_dist)) if flight is None else flight.arrival_ts - ts
                rel_ts_eff = max(frames[0][0], ts - 0.12) if rim_entry_immediate else ts
                bib_imm = rim_entry_immediate and any(-0.15 <= (t_b - ts) <= 0.45 for t_b in ball_in_basket_ts)
                init_rim_d = (
                    math.hypot(float(px) - active_rim_pt[0], float(py) - active_rim_pt[1])
                    if (px is not None and py is not None and active_rim_pt is not None)
                    else None
                )
                active_shot = {
                    "shooter_num": st_num,
                    "release_ts": rel_ts_eff,
                    "release_idx": len(ball_frames),
                    "shooter_xy": (sx, sy),
                    "hoop_xy": hoop_use,
                    "shot_dist_ft": round(shot_dist, 2),
                    "expected_flight_s": exp_flight,
                    "action_kind": s_kind,
                    "confidence": s_conf,
                    "rim_arrived": rim_entry_immediate,
                    "reaches_rim": flight is not None,
                    "rim_arrival_ts": ts if rim_entry_immediate else None,
                    "bib_confirmed": bib_imm,
                    "net_drop_confirmed": flight is not None and flight.through_net,
                    "blocked_by": None,
                    "block_ts": None,
                    "block_conf": 0.0,
                    "release_py": float(py) if py is not None else None,
                    "min_flight_py": float(py) if py is not None else 1e9,
                    "prev_rim_dist": init_rim_d,
                    "min_rim_dist": init_rim_d,
                    "apex_defender": None,
                }
                # Anchor release frame explicitly to shooter with shooting state
                handler_num = st_num
                handler_court = (sx, sy)
                handler_action = s_kind
                last_handler_num = None
                last_handler_hold_s = 0.0

        # Age the last contact in wall time even if the player disappears or
        # the Kalman prediction stays inside the same box. Neither is a touch.
        if not shot_flight_active_this_frame and active_shot is None:
            pose_support = handler_action is not None and obs_state == "estimated"
            if handler_num is not None and (chosen is not None or pose_support):
                last_handler_num = handler_num
                last_handler_hold_s = 0.0
            else:
                last_handler_hold_s += dt
                if last_handler_hold_s >= 0.8:
                    last_handler_num = handler_num = handler_court = None
                elif handler_num is None and chosen is None and last_handler_num is not None:
                    prev_p = next((p for p in frame_players if p[0] == last_handler_num
                                   and p[2] is not None and p[3] is not None), None)
                    if prev_p is not None:
                        handler_num = last_handler_num
                        handler_court = (prev_p[2], prev_p[3])
                        obs_state = "interpolated"
                        conf = max(conf, 0.30)
                        x1, y1, x2, y2 = prev_p[1]
                        px, py = round((x1 + x2) / 2, 2), round(y1 + (y2 - y1) * .42, 2)
                        state = np.array([px, py, 0., 0.], dtype=np.float64)
        else:
            last_handler_num = None
            last_handler_hold_s = 0.0

        est_cx: float | None = None
        est_cy: float | None = None
        is_airborne = False
        ball_state = "unknown"

        if shot_flight_active_this_frame and active_shot is not None:
            # Smooth straight-line airborne flight from shooter -> target rim (ZERO bystander hijacking!)
            elapsed = max(0.0, ts - float(active_shot["release_ts"]))
            frac = 1.0 if active_shot["rim_arrived"] else min(1.0, elapsed / max(0.30, float(active_shot["expected_flight_s"])))
            sx, sy = active_shot["shooter_xy"]
            hx, hy = active_shot["hoop_xy"]
            est_cx = round(sx * (1.0 - frac) + hx * frac, 3)
            est_cy = round(sy * (1.0 - frac) + hy * frac, 3)
            handler_num = None
            is_airborne = True
            ball_state = "shooting"
            obs_state = "estimated"
            conf = max(conf, float(active_shot["confidence"]))
        elif handler_num is not None and handler_court is not None:
            est_cx = round(handler_court[0], 3)
            est_cy = round(handler_court[1], 3)
            if handler_action in ("jump_shot", "layup_dunk", "kinematic_shot"):
                ball_state = "shooting"
            else:
                ball_state = "dribbling" if (state is not None and abs(state[3]) > 45.0) else "held"
        elif (contact and handler_num == contact.track and chosen is contact.ball
              and obs_state == "observed" and not shot_flight_active_this_frame
              and handler_action not in SHOT_POSES):
            # Measured contacts with pose support are visible in
            # image space even when the floor cannot be projected.
            ball_state = "held"
        elif px is not None and py is not None:
            is_airborne = True
            ball_state = "passing" if (state is not None and math.hypot(state[2], state[3]) > 140.0) else "loose_ball"
            if nearest_H is not None:
                proj = project_point_to_court(nearest_H, px, py)
                if proj is not None and (-2.0 <= proj[0] <= court_l + 2.0 and -2.0 <= proj[1] <= court_w + 2.0):
                    est_cx, est_cy = proj
                    obs_state = "estimated"
        else:
            ball_state = "out_of_view"

        ball_frames.append(
            BallFrame(
                timestamp=ts,
                pixel_x=px,
                pixel_y=py,
                estimated_court_x=est_cx,
                estimated_court_y=est_cy,
                ball_handler_track_num=handler_num,
                ball_state=ball_state,
                is_airborne_estimated=is_airborne,
                observation_state=obs_state,
                confidence=round(conf, 4),
            )
        )

    # Flush any shot still in flight at the end of the possession clip (discard below-rim kinematic passes!)
    if active_shot is not None:
        below_rim_end = (
            active_shot.get("action_kind") == "kinematic_shot"
            and not active_shot.get("rim_arrived")
            and not active_shot.get("bib_confirmed")
            and active_shot.get("blocked_by") is None
            and rim_pixel_med is not None
            and float(active_shot.get("min_flight_py") or 1e9) > (rim_pixel_med[1] + 28.0 * float(frames[-1][3]))
        )
        if below_rim_end:
            for k_rb in range(int(active_shot["release_idx"]), len(ball_frames)):
                ball_frames[k_rb].ball_state = "passing"
        else:
            active_shot["end_ts"] = ball_frames[-1].timestamp if ball_frames else float(active_shot["release_ts"])
            locked_shots.append(active_shot)
        active_shot = None

    _recover_projected_release(ball_frames, players_at_ts, team_side_by_num, homographies_by_ts,
                               default_target_hoop, locked_shots)

    locked_shots.sort(key=lambda lock: lock["release_ts"])

    # Smooth handler timeline: suppress brief defense-flicker runs sandwiched between offense runs
    # (prevents airborne passes/shots over a defender or tight on-ball D from spawning fake turnover pairs!)
    raw_runs: list[tuple[int, int, int]] = []  # (track_num, start_idx, end_idx)
    i = 0
    while i < len(ball_frames):
        h = ball_frames[i].ball_handler_track_num
        if h is None:
            i += 1
            continue
        j = i
        while j + 1 < len(ball_frames) and ball_frames[j + 1].ball_handler_track_num == h:
            j += 1
        # Keep single-frame shot-release anchor so shooter keeps release timestamp cleanly
        is_shot_release_frame = any(ls["release_idx"] == i and ls["shooter_num"] == h for ls in locked_shots)
        if j - i + 1 >= 2 or is_shot_release_frame:
            raw_runs.append((h, i, j))
        else:
            ball_frames[i].ball_handler_track_num = None
        i = j + 1

    runs: list[tuple[int, int, int]] = []
    has_any_off_run = any(team_side_by_num.get(h) == "offense" for h, _s, _e in raw_runs)
    for r_idx, (h, s_i, e_i) in enumerate(raw_runs):
        side = team_side_by_num.get(h, "unknown")
        dur = ball_frames[e_i].timestamp - ball_frames[s_i].timestamp
        # During an offensive possession, require sustained (>=0.85s and >=8 frames) isolated control
        # before crediting a defender with possession (eliminates transient defender halos on close contests).
        if side == "defense" and has_any_off_run and (dur < 0.85 or (e_i - s_i + 1) < 8):
            for k in range(s_i, e_i + 1):
                ball_frames[k].ball_handler_track_num = None
                ball_frames[k].ball_state = "passing"
                ball_frames[k].is_airborne_estimated = True
            continue
        runs.append((h, s_i, e_i))

    # Filter transient touches, keeping supported quick relays and shot releases.
    k_r = 1
    while k_r < len(runs) - 1:
        before, (bh, bs, be), after = runs[k_r - 1][0], runs[k_r], runs[k_r + 1][0]
        held_s = ball_frames[be].timestamp - ball_frames[bs].timestamp
        released = any(ls["shooter_num"] == bh and bs <= ls["release_idx"] <= be + 1 for ls in locked_shots)
        if before == bh or after == bh or released:
            k_r += 1
            continue
        weak_relay = (
            has_native_basketball_detector and before != after
            and all(n in offense_nums for n in (before, bh, after))
            and _unsupported_touch(ball_frames, observations, players_at_ts, bh, bs, be)
        )
        if weak_relay or held_s <= (0.35 if before == after else 0.15):
            for k in range(bs, be + 1):
                ball_frames[k].ball_handler_track_num = None
            runs.pop(k_r)
            k_r = max(1, k_r - 1)
        else:
            k_r += 1

    # Suppress impossible brief ping-pong handler glitches: A -> B (<=0.45s, >=15ft away, low avg conf <0.65) -> A
    # (prevents a 0.3s stray ball detection across the court from teleporting the ball 25ft away and right back!)
    cleaned_runs: list[tuple[int, int, int]] = []
    idx_r = 0
    while idx_r < len(runs):
        if (
            0 < idx_r < len(runs) - 1
            and cleaned_runs
            and cleaned_runs[-1][0] == runs[idx_r + 1][0]
            and runs[idx_r][0] != cleaned_runs[-1][0]
        ):
            bh, bs, be = runs[idx_r]
            dur_b = ball_frames[be].timestamp - ball_frames[bs].timestamp
            avg_conf_b = float(np.mean([ball_frames[k].confidence for k in range(bs, be + 1)]))
            p_prev = ball_frames[cleaned_runs[-1][2]]
            p_mid = ball_frames[bs]
            jump_ft = (
                math.hypot(
                    float(p_mid.estimated_court_x) - float(p_prev.estimated_court_x),
                    float(p_mid.estimated_court_y) - float(p_prev.estimated_court_y),
                )
                if (p_mid.estimated_court_x is not None and p_prev.estimated_court_x is not None)
                else 0.0
            )
            if dur_b <= 0.45 and jump_ft >= 14.0 and avg_conf_b < 0.65:
                for k in range(bs, be + 1):
                    ball_frames[k].ball_handler_track_num = None
                idx_r += 1
                continue
        cleaned_runs.append(runs[idx_r])
        idx_r += 1
    runs = cleaned_runs

    # Bridge same-handler occlusion gaps (h1 == h2 within <= 1.25s): if the exact same player held
    # the ball immediately before AND after a brief flicker/body-occlusion, anchor the interior frames
    # cleanly onto that player's floor coordinates instead of leaving raw elevated Homography teleports!
    merged_runs: list[tuple[int, int, int]] = []
    for h, s_i, e_i in runs:
        if merged_runs and merged_runs[-1][0] == h:
            prev_h, prev_s, prev_e = merged_runs[-1]
            gap_s = ball_frames[s_i].timestamp - ball_frames[prev_e].timestamp
            if gap_s <= 1.25 and _can_bridge_control(
                ball_frames, prev_e, s_i, locked_shots, measured,
            ):
                p1x, p1y = ball_frames[prev_e].estimated_court_x, ball_frames[prev_e].estimated_court_y
                p2x, p2y = ball_frames[s_i].estimated_court_x, ball_frames[s_i].estimated_court_y
                span = max(1, s_i - prev_e)
                for k in range(prev_e + 1, s_i):
                    bf_k = ball_frames[k]
                    pl_k = next(
                        (p for p in players_at_ts.get(bf_k.timestamp, []) if p[0] == h and p[2] is not None and p[3] is not None),
                        None,
                    )
                    if pl_k is not None:
                        bf_k.estimated_court_x = round(float(pl_k[2]), 3)
                        bf_k.estimated_court_y = round(float(pl_k[3]), 3)
                    elif p1x is not None and p1y is not None and p2x is not None and p2y is not None:
                        alpha = (k - prev_e) / float(span)
                        bf_k.estimated_court_x = round(p1x * (1 - alpha) + p2x * alpha, 3)
                        bf_k.estimated_court_y = round(p1y * (1 - alpha) + p2y * alpha, 3)
                    bf_k.ball_handler_track_num = h
                    bf_k.ball_state = "dribbling"
                    bf_k.is_airborne_estimated = False
                    bf_k.observation_state = "interpolated"
                merged_runs[-1] = (prev_h, prev_s, e_i)
                continue
        merged_runs.append((h, s_i, e_i))
    runs = merged_runs

    events: list[BallEvent] = []

    # Infer passes, post-shot rebounds, or turnovers between consecutive handler runs
    by_num = {tr.track_num: tr for tr in tracks}
    for idx in range(len(runs) - 1):
        h1, s1, e1 = runs[idx]
        h2, s2, _e2 = runs[idx + 1]
        if h1 == h2:
            continue
        t_start_raw = ball_frames[e1].timestamp
        t_end_raw = ball_frames[s2].timestamp

        # CRITICAL LAYER-2 GUARD: Never turn a shot flight into a fake pass or turnover!
        # If a shot was released between e1 and s2, emit a rebound (if missed/secured after arrival)
        # instead of overwriting the shooter->rim flight path with a fake shooter->bystander pass!
        shot_between = next(
            (
                ls for ls in locked_shots
                if (t_start_raw - 0.25) <= float(ls["release_ts"]) <= (t_end_raw + 0.15) and ls["shooter_num"] != h2
            ),
            None,
        )
        if shot_between is not None:
            # Post-shot recovery after rim arrival (or block) -> rebound if not already confirmed made
            t_arr = float(shot_between.get("rim_arrival_ts") or shot_between.get("end_ts") or shot_between["release_ts"])
            if not shot_between.get("bib_confirmed") and t_end_raw >= t_arr + 0.10:
                reb_side = team_side_by_num.get(h2, "unknown")
                sh_side = team_side_by_num.get(shot_between["shooter_num"], "offense")
                reb_kind = "offensive rebound" if reb_side == sh_side else "defensive rebound"
                events.append(
                    BallEvent(
                        event_type="rebound",
                        start_time=t_end_raw,
                        end_time=t_end_raw + 0.25,
                        actor_track_num=h2,
                        target_track_num=shot_between["shooter_num"],
                        court_x=ball_frames[s2].estimated_court_x,
                        court_y=ball_frames[s2].estimated_court_y,
                        end_court_x=None,
                        end_court_y=None,
                        is_estimated=True,
                        confidence=0.72,
                        evidence=f"Track #{h2} secured {reb_kind} at t={t_end_raw:.2f}s after shot by #{shot_between['shooter_num']}.",
                    )
                )
            continue

        # Reject before rewriting observed positions into an artificial flight.
        side1 = team_side_by_num.get(h1, "unknown")
        side2 = team_side_by_num.get(h2, "unknown")
        if has_native_basketball_detector and side1 == side2 and side1 in ("offense", "defense"):
            if not _supported_exchange(ball_frames, observations, players_at_ts, runs[idx], runs[idx + 1]):
                continue
            if highlight and _possible_track_switch(by_num[h1], by_num[h2], t_start_raw, t_end_raw):
                continue

        p1x, p1y = ball_frames[e1].estimated_court_x, ball_frames[e1].estimated_court_y
        p2x, p2y = ball_frames[s2].estimated_court_x, ball_frames[s2].estimated_court_y
        # If handler hold carried interpolated frames right up to a distant catch (>= 9 ft away),
        # peel back those trailing interpolated frames into smooth airborne passing flight frames
        # so the basketball glides naturally across the court instead of snapping 25 ft in 1 frame!
        if p1x is not None and p1y is not None and p2x is not None and p2y is not None:
            raw_pass_dist = math.hypot(p2x - p1x, p2y - p1y)
            desired_flight_frames = min(5, max(2, int(round(raw_pass_dist / 7.5)))) if raw_pass_dist >= 9.0 else 0
            while (s2 - e1 - 1) < desired_flight_frames and e1 > s1 + 1 and ball_frames[e1].observation_state == "interpolated":
                ball_frames[e1].ball_handler_track_num = None
                e1 -= 1
            # Even if all prior frames were observed, guarantee at least 2 smooth flight frames on >=14ft cross-court passes
            if raw_pass_dist >= 14.0 and (s2 - e1 - 1) < 2 and e1 > s1 + 2:
                for _ in range(2 - (s2 - e1 - 1)):
                    if e1 > s1 + 1:
                        ball_frames[e1].ball_handler_track_num = None
                        e1 -= 1
            runs[idx] = (h1, s1, e1)
            p1x, p1y = ball_frames[e1].estimated_court_x, ball_frames[e1].estimated_court_y
        t_start = ball_frames[e1].timestamp
        t_end = ball_frames[s2].timestamp
        if t_end - t_start > 3.0:
            continue

        # Interpolate airborne ball frames cleanly between passer and receiver
        if p1x is not None and p1y is not None and p2x is not None and p2y is not None:
            span = max(1, s2 - e1)
            for k in range(e1 + 1, s2):
                alpha = (k - e1) / float(span)
                ball_frames[k].estimated_court_x = round(p1x * (1 - alpha) + p2x * alpha, 3)
                ball_frames[k].estimated_court_y = round(p1y * (1 - alpha) + p2y * alpha, 3)
                ball_frames[k].ball_state = "passing"
                ball_frames[k].is_airborne_estimated = True
                ball_frames[k].observation_state = "estimated"

        if side1 == side2 and side1 in ("offense", "defense"):
            dist_ft = math.hypot((p2x or 0) - (p1x or 0), (p2y or 0) - (p1y or 0)) if (p1x is not None and p2x is not None) else 0.0
            if dist_ft >= 4.0 or (t_end - t_start) >= 0.2:
                events.append(
                    BallEvent(
                        event_type="pass",
                        start_time=t_start,
                        end_time=t_end,
                        actor_track_num=h1,
                        target_track_num=h2,
                        court_x=p1x,
                        court_y=p1y,
                        end_court_x=p2x,
                        end_court_y=p2y,
                        is_estimated=True,
                        confidence=_pass_confidence(ball_frames, e1, s2),
                        evidence=f"Ball handler transitioned from track #{h1} to teammate #{h2} over {t_end - t_start:.2f}s (~{dist_ft:.1f} ft, airborne path estimated).",
                    )
                )
        elif side1 in ("offense", "defense") and side2 in ("offense", "defense") and side1 != side2:
            events.append(
                BallEvent(
                    event_type="turnover",
                    start_time=t_start,
                    end_time=t_end,
                    actor_track_num=h1,
                    target_track_num=h2,
                    court_x=p1x,
                    court_y=p1y,
                    end_court_x=p2x,
                    end_court_y=p2y,
                    is_estimated=True,
                    confidence=0.62,
                    evidence=f"Possession changed from track #{h1} ({side1}) to opponent #{h2} ({side2}) at t={t_end:.2f}s.",
                )
            )

    # Emit ALL Shot-Flight Lock shots (+ blocks) and fallback check for final-run rim finishes
    emitted_shot_times: list[float] = []
    rim_fallbacks = []
    for ls in locked_shots:
        t_rel = float(ls["release_ts"])
        t_end_s = float(ls.get("rim_arrival_ts") or ls.get("end_ts") or t_rel)
        sx, sy = ls["shooter_xy"]
        hx, hy = ls["hoop_xy"]
        st_num = int(ls["shooter_num"])
        bib_confirm = bool(ls.get("bib_confirmed")) or any(
            0.20 <= (t_b - t_rel) <= 2.30 for t_b in ball_in_basket_ts
        )
        shot_conf = round(min(0.95, max(float(ls["confidence"]), 0.88 if bib_confirm else 0.0)), 4)
        ev_parts = [str(ls["action_kind"]).replace("_", " ")]
        if ls.get("reaches_rim"):
            ev_parts.append("ball flight traced to the rim")
        if ls.get("rim_arrived"):
            ev_parts.append("rim arrival tracked")
        if bib_confirm:
            ev_parts.append("ball-in-basket observed")
        if ls.get("net_drop_confirmed"):
            ev_parts.append("net drop-through observed")
        if ls.get("blocked_by") is not None:
            ev_parts.append(f"blocked by track #{ls['blocked_by']}")
        events.append(
            BallEvent(
                event_type="shot",
                start_time=t_rel,
                end_time=max(t_rel + 0.15, t_end_s),
                actor_track_num=st_num,
                target_track_num=ls.get("blocked_by"),
                court_x=round(sx, 2),
                court_y=round(sy, 2),
                end_court_x=round(hx, 2),
                end_court_y=round(hy, 2),
                is_estimated=True,
                confidence=shot_conf,
                evidence=f"Shot-flight locked for track #{st_num} at t={t_rel:.2f}s -> rim ({', '.join(ev_parts)}).",
            )
        )
        if ls["action_kind"] == "rim_finish" and not ls.get("reaches_rim") and ls.get("blocked_by") is None:
            rim_fallbacks.append(events[-1])
        emitted_shot_times.append(t_rel)
        if ls.get("blocked_by") is not None:
            t_blk = float(ls.get("block_ts") or t_rel + 0.2)
            events.append(
                BallEvent(
                    event_type="block",
                    start_time=t_blk,
                    end_time=t_blk + 0.25,
                    actor_track_num=int(ls["blocked_by"]),
                    target_track_num=st_num,
                    court_x=round(sx, 2),
                    court_y=round(sy, 2),
                    end_court_x=round(hx, 2),
                    end_court_y=round(hy, 2),
                    is_estimated=True,
                    confidence=round(max(0.65, float(ls.get("block_conf") or 0.65)), 4),
                    evidence=f"Defender track #{ls['blocked_by']} blocked shot attempt by #{st_num} at t={t_blk:.2f}s.",
                )
            )

    # Fallback shot check if no locked shot covered the final handler run (e.g., non-native detector / demo clip / unposed layup)
    if runs:
        last_h, _ls, le = runs[-1]
        if le < len(ball_frames) and not any(abs(ball_frames[le].timestamp - st) <= 1.8 for st in emitted_shot_times):
            bf_start = ball_frames[le]
            post_frames = ball_frames[le + 1 : min(len(ball_frames), le + 12)]
            upward = [
                bf for bf in post_frames
                if bf.pixel_y is not None and bf_start.pixel_y is not None and (bf_start.pixel_y - bf.pixel_y) > 35.0
            ]
            native_shot_tagged = any(bf.ball_state == "shooting" for bf in ball_frames[max(0, le - 4) : le + 1])
            rim_confirm = any(0.15 <= (t_bib - bf_start.timestamp) <= 2.3 for t_bib in ball_in_basket_ts)
            if (rim_confirm or (native_shot_tagged and len(upward) >= 2)) and bf_start.estimated_court_x is not None and bf_start.estimated_court_y is not None:
                d_left = math.hypot(bf_start.estimated_court_x - left_hoop[0], bf_start.estimated_court_y - left_hoop[1])
                d_right = math.hypot(bf_start.estimated_court_x - right_hoop[0], bf_start.estimated_court_y - right_hoop[1])
                hoop = default_target_hoop if offensive_direction in ("left", "right") else (left_hoop if d_left < d_right else right_hoop)
                span_p = max(1, len(post_frames))
                for pi, bf in enumerate(post_frames):
                    frac = min(1.0, (pi + 1) / float(span_p))
                    bf.ball_handler_track_num = None
                    bf.ball_state = "shooting"
                    bf.is_airborne_estimated = True
                    bf.observation_state = "estimated"
                    bf.estimated_court_x = round(bf_start.estimated_court_x * (1.0 - frac) + hoop[0] * frac, 3)
                    bf.estimated_court_y = round(bf_start.estimated_court_y * (1.0 - frac) + hoop[1] * frac, 3)
                shot_conf = 0.86 if rim_confirm else (0.78 if native_shot_tagged else 0.64)
                ev_parts = []
                if native_shot_tagged:
                    ev_parts.append("detector shot pose")
                if upward:
                    ev_parts.append("upward ball release")
                if rim_confirm:
                    ev_parts.append("ball-in-basket observed")
                events.append(
                    BallEvent(
                        event_type="shot",
                        start_time=bf_start.timestamp,
                        end_time=post_frames[-1].timestamp if post_frames else bf_start.timestamp + 0.3,
                        actor_track_num=last_h,
                        target_track_num=None,
                        court_x=bf_start.estimated_court_x,
                        court_y=bf_start.estimated_court_y,
                        end_court_x=round(hoop[0], 2),
                        end_court_y=round(hoop[1], 2),
                        is_estimated=True,
                        confidence=shot_conf,
                        evidence=f"Shot detected for track #{last_h} at t={bf_start.timestamp:.2f}s ({', '.join(ev_parts)}; arc estimated).",
                    )
                )

    # Final court-space anti-teleportation guard on unhandled/airborne frames:
    # An elevated ball (z > 0) projected raw through floor Homography (z = 0) can spike 15-35 ft toward
    # the far sideline. Suppress any unhandled single/brief frame jumping > 8.5 ft in <= 0.18s!
    last_good_xy: tuple[float, float] | None = None
    last_good_ts: float | None = None
    for idx_bf, bf in enumerate(ball_frames):
        if bf.estimated_court_x is None or bf.estimated_court_y is None:
            continue
        cur_xy = (bf.estimated_court_x, bf.estimated_court_y)
        if bf.ball_handler_track_num is not None:
            last_good_xy = cur_xy
            last_good_ts = bf.timestamp
            continue
        if last_good_xy is not None and last_good_ts is not None:
            dt_b = max(0.05, bf.timestamp - last_good_ts)
            step_ft = math.hypot(cur_xy[0] - last_good_xy[0], cur_xy[1] - last_good_xy[1])
            # Max plausible horizontal ball flight speed on NBA court is ~55 ft/s (+ 3.5 ft margin)
            if step_ft > 3.5 + 58.0 * dt_b:
                # Look ahead up to 5 frames for the next handler/valid anchor to interpolate cleanly
                nxt = next(
                    (
                        b2 for b2 in ball_frames[idx_bf + 1 : min(len(ball_frames), idx_bf + 6)]
                        if b2.ball_handler_track_num is not None and b2.estimated_court_x is not None and b2.estimated_court_y is not None
                    ),
                    None,
                )
                if nxt is not None and (nxt.timestamp - last_good_ts) > 1e-3:
                    a = (bf.timestamp - last_good_ts) / (nxt.timestamp - last_good_ts)
                    bf.estimated_court_x = round(last_good_xy[0] * (1 - a) + float(nxt.estimated_court_x) * a, 3)
                    bf.estimated_court_y = round(last_good_xy[1] * (1 - a) + float(nxt.estimated_court_y) * a, 3)
                    bf.observation_state = "estimated"
                    last_good_xy = (bf.estimated_court_x, bf.estimated_court_y)
                    last_good_ts = bf.timestamp
                else:
                    # Drop unverified airborne floor-projection spike rather than teleporting the ball
                    bf.estimated_court_x = None
                    bf.estimated_court_y = None
                    bf.observation_state = "missing"
                continue
        last_good_xy = cur_xy
        last_good_ts = bf.timestamp

    if highlight and has_native_basketball_detector:
        _recover_shot_windows(detections_by_ts, ball_frames, events, rim_fallbacks, default_target_hoop,
                              tracks, team_side_by_num)
        _protect_rim_entries(ball_frames, events, rim_fallbacks)
        _recover_low_dribbles(frames, detections_by_ts, tracks, team_side_by_num, ball_frames, events)
    return ball_frames, events
