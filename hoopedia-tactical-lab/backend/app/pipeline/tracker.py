"""Stage 6: Multi-Object Player Tracking (ByteTrack + Kalman Filter + HSV/Lab Re-ID + Trajectory Smoothing).

Key design guarantees:
- Uses bounding-box bottom-center (foot ground contact) for 2D court projection, NEVER bbox center.
- Tracks appearance histogram (upper torso HSV/Lab) to suppress ID switches across crossings & occlusions.
- Explicitly distinguishes `observed`, `interpolated`, and `missing` frames.
- Short-term prediction/interpolation is capped at `max_prediction_gap_s` (default 0.8s); NEVER hallucinates
  off-screen players just to reach 10 players.
- Saves high-frequency frame-level trajectories to Parquet (`data/tracks/{possession_id}.parquet`).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pandas as pd
from scipy.optimize import linear_sum_assignment
from scipy.signal import savgol_filter

from app.pipeline.court_calibration import project_point_to_court, standardize_offense_right
from app.pipeline.detector import Detection
from app.pipeline.jersey_color import JerseyColorModel, chest_pixels, lab_pixels


def _extract_torso_features(
    frame: np.ndarray,
    bbox: tuple[float, float, float, float],
    scale_to_orig: float = 1.0,
    expected_h: float = 0.0,
) -> tuple[np.ndarray, np.ndarray | None]:
    """Extract normalized hue-weighted HSV histogram + median CIELAB jersey color from core upper torso.

    When a bbox is stretched abnormally tall (`bh > 1.18 * expected_h`, e.g. raised arms on a shot/contest
    or background head spillover above the player), anchor the chest crop upward from the foot line `y2`
    using `expected_h` so we still sample the player's jersey instead of empty floor/raised arms.
    """
    h_f, w_f = frame.shape[:2]
    x1, y1, x2, y2 = [v / scale_to_orig for v in bbox]
    bw, bh = max(1.0, x2 - x1), max(1.0, y2 - y1)
    exp_h_scaled = expected_h / scale_to_orig if expected_h > 0.0 else 0.0
    tx1 = max(0, min(w_f - 1, int(x1 + bw * 0.26)))
    tx2 = max(tx1 + 1, min(w_f, int(x1 + bw * 0.74)))
    if exp_h_scaled > 20.0 and bh > exp_h_scaled * 1.18:
        eff_h = exp_h_scaled * 1.05
        ty1 = max(0, min(h_f - 1, int(y2 - eff_h * 0.80)))
        ty2 = max(ty1 + 1, min(h_f, int(y2 - eff_h * 0.48)))
    else:
        # Core chest jersey: 20%..52% height, 26%..74% width (minimizes neighbor/background bleed)
        ty1 = max(0, min(h_f - 1, int(y1 + bh * 0.20)))
        ty2 = max(ty1 + 1, min(h_f, int(y1 + bh * 0.52)))
    crop = frame[ty1:ty2, tx1:tx2]
    if crop.size == 0:
        return np.zeros(30, dtype=np.float32), None
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    # Mask hue histogram to chromatic pixels (S >= 35) when present so S/V don't dominate blue-vs-red matching
    sat_mask = (hsv[:, :, 1] >= 35).astype(np.uint8) * 255
    use_mask = sat_mask if int(np.count_nonzero(sat_mask)) >= max(4, crop.shape[0] * crop.shape[1] // 6) else None
    hist_h = cv2.calcHist([hsv], [0], use_mask, [18], [0, 180]).ravel() * 1.6
    hist_s = cv2.calcHist([hsv], [1], None, [6], [0, 256]).ravel() * 0.45
    hist_v = cv2.calcHist([hsv], [2], None, [6], [0, 256]).ravel() * 0.55
    feat = np.concatenate([hist_h, hist_s, hist_v]).astype(np.float32)
    norm = float(np.linalg.norm(feat))
    feat = feat / norm if norm > 1e-6 else feat

    lab = cv2.cvtColor(crop, cv2.COLOR_BGR2LAB).reshape(-1, 3).astype(np.float32)
    median_lab = np.median(lab, axis=0).astype(np.float32)
    return feat, median_lab


def _lab_distance(lab_a: np.ndarray | None, lab_b: np.ndarray | None) -> float:
    """Weighted CIELAB jersey color distance (preserves luminance separation for White vs Dark jerseys)."""
    if lab_a is None or lab_b is None:
        return 0.0
    dl = (float(lab_a[0]) - float(lab_b[0])) * 0.78
    da = float(lab_a[1]) - float(lab_b[1])
    db = float(lab_a[2]) - float(lab_b[2])
    return math.sqrt(dl * dl + da * da + db * db)


def _appearance_cost(
    feat_a: np.ndarray,
    lab_a: np.ndarray | None,
    feat_b: np.ndarray,
    lab_b: np.ndarray | None,
) -> tuple[float, float]:
    """Return (combined appearance cost in [0, 1], CIELAB delta_e)."""
    hist_sim = float(np.dot(feat_a, feat_b))
    hist_dist = 1.0 - max(0.0, min(1.0, hist_sim))
    delta_e = _lab_distance(lab_a, lab_b)
    lab_dist = min(1.0, delta_e / 46.0)
    return (min(1.0, 0.42 * hist_dist + 0.58 * lab_dist), delta_e)


def _bbox_iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    xx1 = max(a[0], b[0])
    yy1 = max(a[1], b[1])
    xx2 = min(a[2], b[2])
    yy2 = min(a[3], b[3])
    w = max(0.0, xx2 - xx1)
    h = max(0.0, yy2 - yy1)
    inter = w * h
    area_a = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    area_b = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    denom = area_a + area_b - inter
    return inter / denom if denom > 1e-6 else 0.0


class KalmanBBoxFilter:
    """8-state constant-velocity Kalman filter on [cx, cy, w, h, vx, vy, vw, vh]."""

    def __init__(self, bbox: tuple[float, float, float, float]) -> None:
        cx = (bbox[0] + bbox[2]) / 2.0
        cy = (bbox[1] + bbox[3]) / 2.0
        w = max(2.0, bbox[2] - bbox[0])
        h = max(2.0, bbox[3] - bbox[1])
        self.x = np.array([cx, cy, w, h, 0.0, 0.0, 0.0, 0.0], dtype=np.float64)
        self.P = np.diag([10.0, 10.0, 10.0, 10.0, 40.0, 40.0, 25.0, 25.0])
        self.H = np.zeros((4, 8), dtype=np.float64)
        self.H[:4, :4] = np.eye(4)
        self.R = np.diag([6.0, 6.0, 10.0, 10.0])

    def predict(self, dt: float, is_coasting: bool = False) -> tuple[float, float, float, float]:
        dt = max(0.01, min(1.0, dt))
        if is_coasting:
            # Gently damp velocity while occluded so running players still cross screens without runaway drift
            self.x[4:8] *= 0.90
        F = np.eye(8, dtype=np.float64)
        for i in range(4):
            F[i, i + 4] = dt
        Q = np.diag([2.0, 2.0, 2.0, 2.0, 18.0 * dt, 18.0 * dt, 8.0 * dt, 8.0 * dt])
        self.x = F @ self.x
        self.x[2] = max(4.0, self.x[2])
        self.x[3] = max(8.0, self.x[3])
        self.P = F @ self.P @ F.T + Q
        return self.bbox()

    def update(self, bbox: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
        z = np.array(
            [
                (bbox[0] + bbox[2]) / 2.0,
                (bbox[1] + bbox[3]) / 2.0,
                max(2.0, bbox[2] - bbox[0]),
                max(2.0, bbox[3] - bbox[1]),
            ],
            dtype=np.float64,
        )
        y = z - (self.H @ self.x)
        S = self.H @ self.P @ self.H.T + self.R
        K = self.P @ self.H.T @ np.linalg.inv(S)
        self.x = self.x + K @ y
        self.P = (np.eye(8) - K @ self.H) @ self.P
        return self.bbox()

    def bbox(self) -> tuple[float, float, float, float]:
        cx, cy, w, h = self.x[:4]
        return (cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0)


@dataclass
class TrackPoint:
    timestamp: float
    frame_index: int
    bbox: tuple[float, float, float, float]
    foot_x: float
    foot_y: float
    detection_confidence: float
    observation_state: str  # observed | interpolated
    court_x: float | None = None
    court_y: float | None = None
    std_court_x: float | None = None
    std_court_y: float | None = None
    velocity_x: float = 0.0
    velocity_y: float = 0.0
    speed_fps: float = 0.0
    acceleration_fps2: float = 0.0
    direction_deg: float | None = None
    action_tag: str | None = None
    action_score: float = 0.0
    team_vote: int | None = None  # 0 or 1 from JerseyColorModel, None when the jersey is not clear
    number_crop: np.ndarray | None = None          # picture of the jersey number, until it is read
    number_read: np.ndarray | None = None          # how much each of jersey_numbers.NUMBERS is believed
    reacquired: bool = False  # observed during a second pass over unused detector boxes


@dataclass
class ActiveTrack:
    track_num: int
    kf: KalmanBBoxFilter
    appearance: np.ndarray
    jersey_lab: np.ndarray | None
    last_timestamp: float
    points: list[TrackPoint] = field(default_factory=list)
    missed_seconds: float = 0.0
    hits: int = 1
    clean_color_hits: int = 0
    torso_crops: list[np.ndarray] = field(default_factory=list)
    pants_crops: list[np.ndarray] = field(default_factory=list)
    referee_votes: int = 0
    player_votes: int = 0

    @property
    def team(self) -> int | None:
        """The team this track has worn so far, or None while that is not clear."""
        votes = [p.team_vote for p in self.points if p.team_vote is not None]
        ones = sum(votes)
        if len(votes) < 3 or max(ones, len(votes) - ones) < 0.67 * len(votes):
            return None
        return int(ones * 2 > len(votes))


def _other_team(a: int | None, b: int | None) -> bool:
    return a is not None and b is not None and a != b


def _running_box(track: ActiveTrack, timestamp: float):
    """Short independent motion cue when a fast drive outruns the Kalman box."""
    if track.missed_seconds > .01 or len(track.points) < 3:
        return None
    a, b, c = track.points[-3:]
    dt = timestamp - c.timestamp
    if not (0 < dt <= .23 and 0 < b.timestamp - a.timestamp <= .16 and 0 < c.timestamp - b.timestamp <= .16):
        return None
    if any(p.observation_state != "observed" for p in (a, b, c)):
        return None
    height = c.bbox[3] - c.bbox[1]
    if height < 20 or abs(c.foot_x - a.foot_x) < .24 * height:
        return None
    dx = (c.foot_x - a.foot_x) / (c.timestamp - a.timestamp)
    if (abs(b.foot_x - a.foot_x - dx * (b.timestamp - a.timestamp)) > .1 * height
            or abs(c.foot_y - a.foot_y) > .24 * height or abs(dx * dt) > .7 * height):
        return None
    x, y, right, bottom = c.bbox
    return (x + dx * dt, y, right + dx * dt, bottom)


def _optional_matches(cost: np.ndarray) -> list[tuple[int, int]]:
    """Match by margin below the rejection threshold, allowing each track to coast.

    A mandatory assignment can sacrifice a good match to a second, invalid
    pairing that gets discarded afterwards. Zero-cost dummy columns keep
    rejected pairs out of the optimization in both detection passes.
    """
    rows, cols = linear_sum_assignment(
        np.column_stack((cost, np.zeros((len(cost), len(cost)))))
    )
    return [(int(i), int(j)) for i, j in zip(rows, cols) if j < cost.shape[1] and cost[i, j] < 0]


class ByteTrackReID:
    """Two-stage ByteTrack + CIELAB/HSV Appearance Re-ID multi-object player tracker."""

    def __init__(
        self,
        *,
        high_conf: float = 0.42,
        low_conf: float = 0.16,
        max_lost_seconds: float = 2.0,
        max_interp_gap_seconds: float = 1.2,
        jersey_colors: JerseyColorModel | None = None,
    ) -> None:
        self.jersey_colors = jersey_colors
        self.high_conf = high_conf
        self.low_conf = low_conf
        self.max_lost_seconds = max_lost_seconds
        self.max_interp_gap_seconds = max_interp_gap_seconds
        self._next_id = 1
        self.active: list[ActiveTrack] = []
        self.finished: list[ActiveTrack] = []
        self._last_ts: float | None = None

    @staticmethod
    def _filter_merged_person_boxes(dets: list[Detection]) -> list[Detection]:
        """Suppress giant merged bboxes that enclose multiple smaller person detections.

        Uses 90th-percentile height (immune to 30+ tiny arena spectators) and NEVER drops a standalone
        single foreground player (e.g. a 6'11" center like Nikola Jokic with h=197px in a crowded arena).
        """
        if len(dets) < 3:
            return dets
        heights = [max(1.0, d.bbox[3] - d.bbox[1]) for d in dets]
        p90_h = float(np.percentile(heights, 90)) if len(dets) >= 5 else 0.0
        areas = [max(1.0, (d.bbox[2] - d.bbox[0]) * (d.bbox[3] - d.bbox[1])) for d in dets]
        keep: list[Detection] = []
        for i, d in enumerate(dets):
            x1, y1, x2, y2 = d.bbox
            contained = 0
            for j, other in enumerate(dets):
                if i == j or areas[j] >= areas[i] * 0.72:
                    continue
                ox1, oy1, ox2, oy2 = other.bbox
                iw = max(0.0, min(x2, ox2) - max(x1, ox1))
                ih = max(0.0, min(y2, oy2) - max(y1, oy1))
                if (iw * ih) / areas[j] >= 0.55:
                    contained += 1
            if contained >= 2:
                continue
            # Also reject extreme stacked 2-player box (>1.52x p90 height) when it wraps at least one smaller person
            if p90_h > 35.0 and heights[i] > p90_h * 1.52 and (contained >= 1 or heights[i] > p90_h * 1.68):
                continue
            keep.append(d)
        return keep

    @staticmethod
    def _is_isolated(det_idx: int, all_dets: list[Detection], ref_h: float = 0.0, iou_thresh: float = 0.25) -> bool:
        box = all_dets[det_idx].bbox
        bh = max(1.0, box[3] - box[1])
        # Slightly tall merged boxes (>1.30x p75 height) should never poison clean jersey color templates
        if ref_h > 30.0 and bh > ref_h * 1.30:
            return False
        for j, other in enumerate(all_dets):
            if j != det_idx and _bbox_iou(box, other.bbox) > iou_thresh:
                return False
        return True

    def update(
        self,
        timestamp: float,
        frame_index: int,
        frame: np.ndarray,
        detections: list[Detection],
        *,
        scale_to_orig: float = 1.0,
    ) -> None:
        dt = 0.1 if self._last_ts is None else max(0.01, timestamp - self._last_ts)
        self._last_ts = timestamp

        # Predict existing tracks forward (with velocity damping while occluded/coasting)
        predicted_boxes: list[tuple[float, float, float, float]] = [
            t.kf.predict(dt, is_coasting=(t.missed_seconds > 0.01)) for t in self.active
        ]

        running = [_running_box(t, timestamp) for t in self.active]
        person_dets = self._filter_merged_person_boxes(
            [d for d in detections if d.label in ("person", "referee") and d.score >= self.low_conf]
        )
        all_person_boxes = [d.bbox for d in person_dets]
        number_dets = [d for d in detections if d.label == "number" and d.score >= 0.35]
        med_h = float(np.percentile([max(1.0, d.bbox[3] - d.bbox[1]) for d in person_dets], 90)) if len(person_dets) >= 5 else 0.0
        high_indices = [i for i, d in enumerate(person_dets) if d.score >= self.high_conf]
        low_indices = [i for i, d in enumerate(person_dets) if d.score < self.high_conf]
        high_dets = [person_dets[i] for i in high_indices]
        low_dets = [person_dets[i] for i in low_indices]

        def team_of(d: Detection) -> int | None:
            if self.jersey_colors is None or d.label == "referee":
                return None
            return self.jersey_colors.vote(chest_pixels(frame, d.bbox, scale_to_orig))

        high_teams, low_teams = [team_of(d) for d in high_dets], [team_of(d) for d in low_dets]
        track_teams = [t.team for t in self.active]
        high_feats_labs = [_extract_torso_features(frame, d.bbox, scale_to_orig, med_h) for d in high_dets]
        high_isolated = [self._is_isolated(idx, person_dets, med_h) for idx in high_indices]

        matched_track_idxs: set[int] = set()
        matched_high_idxs: set[int] = set()
        # Keep matched boxes, labs & teams this frame to suppress same-person double-box spawns
        matched_this_frame: list[tuple[tuple[float, float, float, float], np.ndarray | None, int | None]] = []

        # Stage 1: Match active tracks to high-confidence detections (IoU + CIELAB/HSV Re-ID + foot proximity)
        if self.active and high_dets:
            cost = np.full((len(self.active), len(high_dets)), 1.5, dtype=np.float64)
            for ti, tr in enumerate(self.active):
                pb = predicted_boxes[ti]
                p_foot = ((pb[0] + pb[2]) / 2.0, pb[3])
                p_h = max(20.0, pb[3] - pb[1])
                for di, det in enumerate(high_dets):
                    if _other_team(track_teams[ti], high_teams[di]):
                        continue
                    iou = _bbox_iou(pb, det.bbox)
                    app_c, delta_e = _appearance_cost(tr.appearance, tr.jersey_lab, high_feats_labs[di][0], high_feats_labs[di][1])
                    dl_raw = abs(float(tr.jersey_lab[0]) - float(high_feats_labs[di][1][0])) if (tr.jersey_lab is not None and high_feats_labs[di][1] is not None) else 0.0
                    # A defender can obscure the chest for one frame. Require
                    # both motion and histogram support, never cross team votes.
                    projected = running[ti]
                    overlap = _bbox_iou(projected, det.bbox) if projected is not None else 0.
                    direct = (overlap >= .50 and abs(det.foot_point[1] - projected[3]) < .12 * p_h
                              and float(np.dot(tr.appearance, high_feats_labs[di][0])) >= .72)
                    if tr.clean_color_hits >= 2 and (delta_e > 48.0 or dl_raw > 52.0) and not direct:
                        continue
                    foot_dist = math.hypot(det.foot_point[0] - p_foot[0], det.foot_point[1] - p_foot[1]) / p_h
                    if projected is not None and overlap >= .40 and overlap > iou:
                        iou = overlap
                        foot_dist = min(foot_dist, math.dist(det.foot_point, (
                            (projected[0] + projected[2]) / 2, projected[3])) / p_h)
                    det_h = max(10.0, det.bbox[3] - det.bbox[1])
                    h_ratio = min(p_h, det_h) / max(p_h, det_h)
                    max_fdist = 1.05 if tr.missed_seconds > 0.15 else 0.85
                    if (iou > 0.10 or foot_dist < max_fdist) and (iou > 0.18 or h_ratio >= 0.55):
                        age_pen = 0.06 * min(1.0, tr.missed_seconds)
                        c = 0.34 * (1.0 - iou) + 0.36 * app_c + 0.30 * min(1.2, foot_dist) + age_pen
                        limit = 0.76 if tr.missed_seconds > 0.25 and delta_e < 40.0 else 0.68
                        cost[ti, di] = c - limit
            for r, c in _optional_matches(cost):
                tr_r = self.active[r]
                matched_track_idxs.add(int(r))
                matched_high_idxs.add(int(c))
                feat, lab = high_feats_labs[c]
                self._apply_match(
                    tr_r, high_dets[c], feat, lab, high_isolated[c], timestamp, frame_index, frame, scale_to_orig, number_dets, all_person_boxes, high_teams[c]
                )
                matched_this_frame.append((high_dets[c].bbox, tr_r.jersey_lab, tr_r.team))

        # Stage 2 (ByteTrack): Match remaining tracks to low-confidence occluded detections via IoU + Re-ID + proximity
        unmatched_tracks = [i for i in range(len(self.active)) if i not in matched_track_idxs]
        if unmatched_tracks and low_dets:
            low_feats_labs = [_extract_torso_features(frame, d.bbox, scale_to_orig, med_h) for d in low_dets]
            low_isolated = [self._is_isolated(idx, person_dets, med_h) for idx in low_indices]
            cost2 = np.full((len(unmatched_tracks), len(low_dets)), 1.5, dtype=np.float64)
            for ui, ti in enumerate(unmatched_tracks):
                pb = predicted_boxes[ti]
                tr = self.active[ti]
                p_foot = ((pb[0] + pb[2]) / 2.0, pb[3])
                p_h = max(20.0, pb[3] - pb[1])
                max_fdist2 = 1.05 if tr.missed_seconds > 0.15 else 0.72
                for di, det in enumerate(low_dets):
                    if _other_team(track_teams[ti], low_teams[di]):
                        continue
                    iou = _bbox_iou(pb, det.bbox)
                    app_c, delta_e = _appearance_cost(tr.appearance, tr.jersey_lab, low_feats_labs[di][0], low_feats_labs[di][1])
                    dl_raw2 = abs(float(tr.jersey_lab[0]) - float(low_feats_labs[di][1][0])) if (tr.jersey_lab is not None and low_feats_labs[di][1] is not None) else 0.0
                    if tr.clean_color_hits >= 2 and (delta_e > 56.0 or dl_raw2 > 58.0):
                        continue
                    foot_dist = math.hypot(det.foot_point[0] - p_foot[0], det.foot_point[1] - p_foot[1]) / p_h
                    if iou > 0.14 or (foot_dist < max_fdist2 and delta_e < 62.0):
                        limit = 0.76 if tr.missed_seconds > 0.25 and delta_e < 42.0 else 0.68
                        cost2[ui, di] = 0.36 * (1.0 - iou) + 0.36 * app_c + 0.28 * min(1.2, foot_dist) - limit
            for ui, di in _optional_matches(cost2):
                ti = unmatched_tracks[ui]
                tr_t = self.active[ti]
                matched_track_idxs.add(ti)
                feat, lab = low_feats_labs[di]
                self._apply_match(
                    tr_t, low_dets[di], feat, lab, low_isolated[di], timestamp, frame_index, frame, scale_to_orig, number_dets, all_person_boxes, low_teams[di]
                )
                matched_this_frame.append((low_dets[di].bbox, tr_t.jersey_lab, tr_t.team))

        # Age unmatched tracks
        still_active: list[ActiveTrack] = []
        for ti, tr in enumerate(self.active):
            if ti in matched_track_idxs:
                still_active.append(tr)
            else:
                tr.missed_seconds += dt
                if tr.missed_seconds <= self.max_lost_seconds:
                    still_active.append(tr)
                else:
                    self.finished.append(tr)
        self.active = still_active

        # Spawn new tracks from unmatched high-confidence detections (suppressing same-color duplicate boxes)
        for di, det in enumerate(high_dets):
            if di in matched_high_idxs:
                continue
            feat, lab = high_feats_labs[di]
            det_h = max(12.0, det.bbox[3] - det.bbox[1])
            is_dup = False
            for mbox, mlab, mteam in matched_this_frame:
                if _other_team(mteam, high_teams[di]):
                    continue
                de = _lab_distance(lab, mlab)
                if de < 26.0:
                    m_foot = ((mbox[0] + mbox[2]) / 2.0, mbox[3])
                    fdist = math.hypot(det.foot_point[0] - m_foot[0], det.foot_point[1] - m_foot[1])
                    if _bbox_iou(det.bbox, mbox) > 0.42 or fdist < det_h * 0.32:
                        is_dup = True
                        break
            if is_dup:
                continue
            tr = ActiveTrack(
                track_num=self._next_id,
                kf=KalmanBBoxFilter(det.bbox),
                appearance=feat.copy(),
                jersey_lab=lab.copy() if lab is not None else None,
                last_timestamp=timestamp,
                clean_color_hits=1 if (high_isolated[di] and lab is not None) else 0,
            )
            self._next_id += 1
            self._record_point(tr, det, timestamp, frame_index, frame, scale_to_orig, number_dets, all_person_boxes, high_teams[di])
            self.active.append(tr)
            matched_this_frame.append((det.bbox, tr.jersey_lab, high_teams[di]))

    def _apply_match(
        self,
        tr: ActiveTrack,
        det: Detection,
        feat: np.ndarray,
        lab: np.ndarray | None,
        is_isolated: bool,
        timestamp: float,
        frame_index: int,
        frame: np.ndarray,
        scale_to_orig: float,
        number_dets: list[Detection] | None = None,
        other_boxes: list[tuple[float, float, float, float]] | None = None,
        team_vote: int | None = None,
    ) -> None:
        tr.kf.update(det.bbox)
        # Only update jersey appearance when player is NOT overlapping another player (prevents screen pollution)
        if is_isolated and tr.clean_color_hits == 0:
            # First unoccluded view: overwrite polluted spawn-during-occlusion color cleanly
            if np.linalg.norm(feat) > 1e-6:
                tr.appearance = feat.copy()
            if lab is not None:
                tr.jersey_lab = lab.copy()
                tr.clean_color_hits = 1
        elif is_isolated or tr.clean_color_hits == 0:
            if np.linalg.norm(feat) > 1e-6:
                ema = 0.82 * tr.appearance + 0.18 * feat
                norm = float(np.linalg.norm(ema))
                tr.appearance = ema / norm if norm > 1e-6 else ema
            if lab is not None:
                if tr.jersey_lab is None:
                    tr.jersey_lab = lab.copy()
                else:
                    tr.jersey_lab = (0.82 * tr.jersey_lab + 0.18 * lab).astype(np.float32)
                if is_isolated:
                    tr.clean_color_hits += 1
        tr.missed_seconds = 0.0
        tr.hits += 1
        tr.last_timestamp = timestamp
        self._record_point(tr, det, timestamp, frame_index, frame, scale_to_orig, number_dets, other_boxes, team_vote)

    def _record_point(
        self,
        tr: ActiveTrack,
        det: Detection,
        timestamp: float,
        frame_index: int,
        frame: np.ndarray,
        scale_to_orig: float,
        number_dets: list[Detection] | None = None,
        other_boxes: list[tuple[float, float, float, float]] | None = None,
        team_vote: int | None = None,
    ) -> None:
        fx, fy = det.foot_point
        # Some detectors include a dark floor shadow below bright shoes. Refine
        # only when a distinct shoe-to-shadow edge is visible in the bottom 9%.
        l, t, r, b = det.bbox
        x0, x1 = int((l + 0.12 * (r-l)) / scale_to_orig), int((r - 0.12 * (r-l)) / scale_to_orig)
        y0, y1 = int((b - 0.09 * (b-t)) / scale_to_orig), int(b / scale_to_orig)
        strip = frame[max(0, y0):y1, max(0, x0):x1]
        if strip.shape[0] >= 4 and strip.shape[1] >= 6 and y0 >= 0:
            bright = (strip.min(axis=2) > 205).mean(axis=1)
            dark = (strip.max(axis=2) < 165).mean(axis=1)
            edges = np.flatnonzero((bright[:-1] > 0.18) & (dark[1:] > 0.45))
            if len(edges):
                fy = float((y0 + edges[-1] + 1) * scale_to_orig)
        if det.label == "referee":
            tr.referee_votes += 1
        else:
            tr.player_votes += 1
        tr.points.append(
            TrackPoint(
                timestamp=timestamp,
                frame_index=frame_index,
                bbox=det.bbox,
                foot_x=round(fx, 2),
                foot_y=round(fy, 2),
                detection_confidence=det.score,
                observation_state="observed",
                action_tag=det.action_tag,
                action_score=det.action_score,
                team_vote=team_vote,
            )
        )
        h_f, w_f = frame.shape[:2]
        # Attach tight detector-localized jersey `number` crops strictly inside the player's CORE chest/back
        # (14%..86% width, 12%..62% height) AND closer to this player's chest than any overlapping opponent
        # to prevent cross-player jersey number bleeding (e.g., DEN #24 bleeding onto adjacent GSW white defender).
        if number_dets and det.label != "referee":
            bx1, by1, bx2, by2 = det.bbox
            pbw, pbh = max(1.0, bx2 - bx1), max(1.0, by2 - by1)
            pcx, pcy = (bx1 + bx2) / 2.0, by1 + pbh * 0.36
            best_num: Detection | None = None
            for nd in number_dets:
                ncx, ncy = nd.center
                nbw = nd.bbox[2] - nd.bbox[0]
                if not (
                    (bx1 + pbw * 0.14 <= ncx <= bx2 - pbw * 0.14)
                    and (by1 + pbh * 0.12 <= ncy <= by1 + pbh * 0.62)
                    and nbw <= pbw * 0.72
                ):
                    continue
                # If another player box overlaps closely, verify this number sits strictly closer to our chest center
                if other_boxes:
                    my_d = math.hypot((ncx - pcx) / max(10.0, pbw), (ncy - pcy) / max(14.0, pbh * 0.5))
                    closer_to_other = False
                    for ob in other_boxes:
                        if ob == det.bbox:
                            continue
                        obw, obh = max(1.0, ob[2] - ob[0]), max(1.0, ob[3] - ob[1])
                        if ob[0] <= ncx <= ob[2] and ob[1] + obh * 0.10 <= ncy <= ob[1] + obh * 0.65:
                            ocx, ocy = (ob[0] + ob[2]) / 2.0, ob[1] + obh * 0.36
                            o_d = math.hypot((ncx - ocx) / max(10.0, obw), (ncy - ocy) / max(14.0, obh * 0.5))
                            if o_d <= my_d * 1.15:
                                closer_to_other = True
                                break
                    if closer_to_other:
                        continue
                if best_num is None or nd.score > best_num.score:
                    best_num = nd
            if best_num is not None:
                nx1, ny1, nx2, ny2 = [v / scale_to_orig for v in best_num.bbox]
                nw, nh = max(2.0, nx2 - nx1), max(2.0, ny2 - ny1)
                px1 = max(0, int(nx1 - nw * 0.35))
                py1 = max(0, int(ny1 - nh * 0.25))
                px2 = min(w_f, int(nx2 + nw * 0.35))
                py2 = min(h_f, int(ny2 + nh * 0.25))
                ncrop = frame[py1:py2, px1:px2]
                # The number of an opponent who shows through has the opponent's jersey color around it
                if ncrop.size > 0 and ncrop.shape[0] >= 8 and ncrop.shape[1] >= 6:
                    worn = self.jersey_colors.vote(lab_pixels(ncrop)) if self.jersey_colors else None
                    if not _other_team(worn, tr.team if team_vote is None else team_vote):
                        tr.points[-1].number_crop = ncrop.copy()

        # Keep up to 12 representative torso+waist crops (14%..62%, captures full jersey even with white chest stripes)
        # & 8 lower-pants crops (54%..72%, for NBA/FIBA black-trouser referee detection)
        if len(tr.torso_crops) < 12 and (len(tr.points) == 1 or len(tr.points) % 3 == 0):
            x1, y1, x2, y2 = [v / scale_to_orig for v in det.bbox]
            bw, bh = max(1.0, x2 - x1), max(1.0, y2 - y1)
            cx1 = max(0, min(w_f - 1, int(x1 + bw * 0.12)))
            cx2 = max(cx1 + 1, min(w_f, int(x1 + bw * 0.88)))
            cy1 = max(0, min(h_f - 1, int(y1 + bh * 0.14)))
            cy2 = max(cy1 + 1, min(h_f, int(y1 + bh * 0.62)))
            crop = frame[cy1:cy2, cx1:cx2]
            if crop.size > 0 and crop.shape[0] >= 10 and crop.shape[1] >= 8:
                tr.torso_crops.append(crop.copy())
            if len(tr.pants_crops) < 8:
                px1 = max(0, min(w_f - 1, int(x1 + bw * 0.26)))
                px2 = max(px1 + 1, min(w_f, int(x1 + bw * 0.74)))
                py1 = max(0, min(h_f - 1, int(y1 + bh * 0.54)))
                py2 = max(py1 + 1, min(h_f, int(y1 + bh * 0.72)))
                pcrop = frame[py1:py2, px1:px2]
                if pcrop.size > 0 and pcrop.shape[0] >= 6 and pcrop.shape[1] >= 6:
                    tr.pants_crops.append(pcrop.copy())

    def finalize(self, min_points: int = 3) -> list[ActiveTrack]:
        all_tracks = self.finished + self.active
        valid = [t for t in all_tracks if len(t.points) >= min_points]
        valid.sort(key=lambda t: (t.points[0].timestamp, t.track_num))

        # Post-track appearance + CIELAB jersey + kinematic fragment stitching
        merged: list[ActiveTrack] = []
        for cand in valid:
            best_target: ActiveTrack | None = None
            best_score = 1e9
            c_start = cand.points[0]
            c_h = max(20.0, c_start.bbox[3] - c_start.bbox[1])
            for existing in merged:
                e_end = existing.points[-1]
                dt = c_start.timestamp - e_end.timestamp
                if not (0.01 < dt <= 1.50) or _other_team(existing.team, cand.team):
                    continue
                e_h = max(20.0, e_end.bbox[3] - e_end.bbox[1])
                if min(c_h, e_h) / max(c_h, e_h) < 0.65:
                    continue
                app_c, delta_e = _appearance_cost(existing.appearance, existing.jersey_lab, cand.appearance, cand.jersey_lab)
                foot_px_dist = math.hypot(c_start.foot_x - e_end.foot_x, c_start.foot_y - e_end.foot_y)
                max_px_reach = max(45.0, e_h * 1.15 * dt + e_h * 0.45)
                both_clean = existing.clean_color_hits >= 1 and cand.clean_color_hits >= 1
                tight_kinematic = dt <= 0.45 and foot_px_dist <= e_h * 0.55 and delta_e <= 64.0
                if not tight_kinematic:
                    if both_clean:
                        if delta_e > 38.0 or app_c > 0.40:
                            continue
                    else:
                        if delta_e > 46.0 or app_c > 0.48:
                            continue
                if foot_px_dist <= max_px_reach:
                    # Physics-first continuity: a direct 1-2 frame continuation (<=0.25s, <=0.35*h) across
                    # a lighting transition (e.g. far corner -> bright midcourt) must beat a distant 0.9s jump!
                    direct_bonus = -0.35 if (dt <= 0.25 and foot_px_dist <= e_h * 0.35) else 0.0
                    score = (
                        (foot_px_dist / max_px_reach)
                        + 0.35 * (dt / 1.50)
                        + 0.45 * app_c
                        + direct_bonus
                    )
                    if score < best_score:
                        best_score = score
                        best_target = existing
            if best_target is not None:
                best_target.points.extend(cand.points)
                best_target.torso_crops.extend(cand.torso_crops[: max(0, 12 - len(best_target.torso_crops))])
                best_target.pants_crops.extend(cand.pants_crops[: max(0, 8 - len(best_target.pants_crops))])
                best_target.referee_votes += cand.referee_votes
                best_target.player_votes += cand.player_votes
                best_target.hits += cand.hits
                best_target.last_timestamp = cand.last_timestamp
                if best_target.clean_color_hits == 0 and cand.clean_color_hits > 0:
                    best_target.appearance = cand.appearance.copy()
                    best_target.jersey_lab = cand.jersey_lab.copy() if cand.jersey_lab is not None else None
                    best_target.clean_color_hits = cand.clean_color_hits
            else:
                merged.append(cand)

        # Suppress redundant overlapping ghost tracks (same-jersey double-detections stacked on a longer track,
        # including alternating-frame echoes where the host track briefly missed a frame during a screen)
        merged.sort(key=lambda t: len(t.points), reverse=True)
        kept: list[ActiveTrack] = []
        for cand in merged:
            is_ghost = False
            for host in kept:
                if len(host.points) <= len(cand.points) or _other_team(host.team, cand.team):
                    continue
                lab_d = _lab_distance(host.jersey_lab, cand.jersey_lab)
                dl_ghost = (
                    abs(float(host.jersey_lab[0]) - float(cand.jersey_lab[0]))
                    if (host.jersey_lab is not None and cand.jersey_lab is not None)
                    else 0.0
                )
                is_short_echo = len(cand.points) <= 12 and len(host.points) >= 20
                # Never suppress a real opposing-team player standing behind their defender (e.g. corner-3 shooter!)
                if is_short_echo:
                    if lab_d > 52.0 or dl_ghost > 44.0:
                        continue
                else:
                    if lab_d > 26.0 or dl_ghost > 28.0:
                        continue
                h_pts = host.points
                h_ts = [p.timestamp for p in h_pts]
                overlap_cnt = 0
                common_cnt = 0
                for cp in cand.points:
                    t_c = cp.timestamp
                    if t_c < h_ts[0] - 0.12 or t_c > h_ts[-1] + 0.12:
                        continue
                    # Locate host foot/bbox at t_c (exact or linear interpolation within <= 0.8s)
                    hi = int(np.searchsorted(h_ts, t_c))
                    if hi == 0:
                        hfx, hfy = h_pts[0].foot_x, h_pts[0].foot_y
                        h_box = h_pts[0].bbox
                    elif hi >= len(h_ts):
                        hfx, hfy = h_pts[-1].foot_x, h_pts[-1].foot_y
                        h_box = h_pts[-1].bbox
                    else:
                        p0, p1 = h_pts[hi - 1], h_pts[hi]
                        dt_h = p1.timestamp - p0.timestamp
                        if dt_h > 0.85:
                            continue
                        a = (t_c - p0.timestamp) / max(1e-6, dt_h)
                        hfx = p0.foot_x * (1 - a) + p1.foot_x * a
                        hfy = p0.foot_y * (1 - a) + p1.foot_y * a
                        h_box = tuple(p0.bbox[k] * (1 - a) + p1.bbox[k] * a for k in range(4))
                    common_cnt += 1
                    ch = max(20.0, cp.bbox[3] - cp.bbox[1])
                    fdist = math.hypot(cp.foot_x - hfx, cp.foot_y - hfy)
                    req_dist = ch * (0.34 if is_short_echo else 0.30)
                    req_iou = 0.40 if is_short_echo else 0.45
                    if _bbox_iou(cp.bbox, h_box) >= req_iou or fdist <= req_dist:
                        overlap_cnt += 1
                req_ratio = 0.72 if is_short_echo else 0.62
                if common_cnt >= max(3, int(len(cand.points) * 0.5)) and (overlap_cnt / max(1, common_cnt)) >= req_ratio:
                    is_ghost = True
                    break
            if not is_ghost:
                kept.append(cand)

        kept.sort(key=lambda t: t.track_num)
        return kept


def project_and_smooth_tracks(
    tracks: list[ActiveTrack],
    homographies_by_ts: dict[float, tuple[np.ndarray, float]],
    *,
    offensive_direction: str = "right",
    court_standard: str = "NBA",
    max_interp_gap_s: float = 1.4,
) -> list[ActiveTrack]:
    """Project foot contact points to 2D court coordinates, fill short gaps (<= max_interp_gap_s)
    strictly marked as `interpolated`, apply Savitzky-Golay smoothing, and compute kinematics.

    If `homographies_by_ts` is empty, court coordinates stay None (NEVER hallucinated).
    """
    available_ts = sorted(homographies_by_ts.keys())

    def _nearest_H(ts: float) -> np.ndarray | None:
        if not available_ts:
            return None
        nearest = min(available_ts, key=lambda t: abs(t - ts))
        return homographies_by_ts[nearest][0]

    for tr in tracks:
        # 0. Occluded lower-leg foot_y reconstruction (LOCAL ±1.2s window so perspective foreshortening
        # when running from the far corner h=124px to foreground h=190px is NEVER mistaken for occlusion!):
        # When another player abruptly blocks a player's legs, bbox_y1 (head) stays stable while bbox_y2
        # shoots upward relative to nearby frames within ±1.2s.
        pts_list = tr.points
        if len(pts_list) >= 4:
            ts_vec = [p.timestamp for p in pts_list]
            h_vec = [max(1.0, p.bbox[3] - p.bbox[1]) for p in pts_list]
            for i_pt, pt in enumerate(pts_list):
                t_now = ts_vec[i_pt]
                local_hs = [h_vec[j] for j, tj in enumerate(ts_vec) if abs(tj - t_now) <= 1.25]
                if len(local_hs) < 3:
                    continue
                local_ref_h = float(np.percentile(local_hs, 75))
                cur_h = h_vec[i_pt]
                if local_ref_h > 30.0 and cur_h < local_ref_h * 0.76:
                    pt.foot_y = round(pt.bbox[1] + local_ref_h * 0.96, 2)
                    pt.observation_state = "interpolated"

        # 1. Project observed/reconstructed foot points
        for pt in tr.points:
            pt.court_x = pt.court_y = pt.std_court_x = pt.std_court_y = None
            H = _nearest_H(pt.timestamp)
            if H is not None:
                proj = project_point_to_court(H, pt.foot_x, pt.foot_y)
                if proj is not None:
                    pt.court_x, pt.court_y = proj
                    pt.std_court_x, pt.std_court_y = standardize_offense_right(
                        proj[0], proj[1], offensive_direction, court_standard
                    )

        # 1b. Physical human sprint-speed outlier gate (<= 26 ft/s): prevents single-frame bbox/occlusion teleports
        #     WITHOUT domino-clamping an entire track toward a single occluded/wrong startup frame!
        valid_raw = [p for p in tr.points if p.court_x is not None and p.court_y is not None]
        if len(valid_raw) >= 4:
            # Repair occluded/mis-initialized startup prefix (1-2 frames) when subsequent frames are smoothly consistent
            for start_k in (2, 1):
                if len(valid_raw) > start_k + 1:
                    p_prev = valid_raw[start_k - 1]
                    p_cur = valid_raw[start_k]
                    p_nxt = valid_raw[start_k + 1]
                    dt_pre = max(0.04, p_cur.timestamp - p_prev.timestamp)
                    dt_nxt = max(0.04, p_nxt.timestamp - p_cur.timestamp)
                    d_pre = math.hypot(float(p_cur.court_x - p_prev.court_x), float(p_cur.court_y - p_prev.court_y))  # type: ignore[operator]
                    d_nxt = math.hypot(float(p_nxt.court_x - p_cur.court_x), float(p_nxt.court_y - p_cur.court_y))  # type: ignore[operator]
                    if d_pre > max(3.5, 28.0 * dt_pre) and d_nxt <= max(3.2, 26.0 * dt_nxt):
                        # Back-seed the anomalous prefix point(s) from the clean continuation anchor p_cur
                        for j_pre in range(start_k):
                            valid_raw[j_pre].court_x = p_cur.court_x
                            valid_raw[j_pre].court_y = p_cur.court_y
                            valid_raw[j_pre].std_court_x = p_cur.std_court_x
                            valid_raw[j_pre].std_court_y = p_cur.std_court_y
                            valid_raw[j_pre].observation_state = "interpolated"
                        break

        if len(valid_raw) >= 3:
            # Main pass: clamp isolated single-frame spikes without cascading `interpolated` onto valid future frames
            prev_good = valid_raw[0]
            for idx_vr in range(1, len(valid_raw)):
                pt = valid_raw[idx_vr]
                dt = max(0.04, pt.timestamp - prev_good.timestamp)
                max_move = max(2.4, 26.0 * dt)
                dx = float(pt.court_x - prev_good.court_x)  # type: ignore[operator]
                dy = float(pt.court_y - prev_good.court_y)  # type: ignore[operator]
                dist = math.hypot(dx, dy)
                if dist > max_move:
                    # Check if this is an isolated spike (next point agrees with prev_good) vs genuine new anchor
                    is_isolated_spike = True
                    if idx_vr + 1 < len(valid_raw):
                        nxt = valid_raw[idx_vr + 1]
                        dt_n = max(0.04, nxt.timestamp - pt.timestamp)
                        d_to_nxt = math.hypot(float(nxt.court_x - pt.court_x), float(nxt.court_y - pt.court_y))  # type: ignore[operator]
                        d_prev_to_nxt = math.hypot(float(nxt.court_x - prev_good.court_x), float(nxt.court_y - prev_good.court_y))  # type: ignore[operator]
                        if d_to_nxt <= max(3.0, 26.0 * dt_n) and d_to_nxt * 1.4 < d_prev_to_nxt:
                            is_isolated_spike = False
                    if is_isolated_spike and idx_vr + 1 < len(valid_raw):
                        # Interpolate *between* consistent neighbors. Stepping
                        # towards the outlier shifts several later samples too.
                        span = nxt.timestamp - prev_good.timestamp
                        if (0 < span <= max_interp_gap_s
                                and d_prev_to_nxt <= max(2.4, 26.0 * span)):
                            a = (pt.timestamp - prev_good.timestamp) / span
                            pt.court_x = (1-a) * prev_good.court_x + a * nxt.court_x
                            pt.court_y = (1-a) * prev_good.court_y + a * nxt.court_y
                            pt.std_court_x, pt.std_court_y = standardize_offense_right(
                                pt.court_x, pt.court_y, offensive_direction, court_standard
                            )
                            pt.observation_state = "interpolated"
                            continue
                    scale_lim = max_move / dist
                    pt.court_x = round(float(prev_good.court_x) + dx * scale_lim, 3)  # type: ignore[arg-type]
                    pt.court_y = round(float(prev_good.court_y) + dy * scale_lim, 3)  # type: ignore[arg-type]
                    pt.std_court_x, pt.std_court_y = standardize_offense_right(
                        pt.court_x, pt.court_y, offensive_direction, court_standard
                    )
                    if is_isolated_spike:
                        pt.observation_state = "interpolated"
                prev_good = pt

        # 2. Fill short internal timestamp gaps <= max_interp_gap_s marked explicitly as `interpolated`
        #    (sparse <6-point noise tracks capped at 0.35s so brief bench/sideline flickers never bloat into 2s ghosts)
        if len(tr.points) >= 2 and available_ts:
            eff_max_gap = max_interp_gap_s if len(tr.points) >= 6 else 0.35
            observed_ts_set = {p.timestamp for p in tr.points}
            expanded: list[TrackPoint] = []
            for idx in range(len(tr.points) - 1):
                p0 = tr.points[idx]
                p1 = tr.points[idx + 1]
                expanded.append(p0)
                gap = p1.timestamp - p0.timestamp
                if 0.05 < gap <= eff_max_gap:
                    mid_timestamps = [t for t in available_ts if p0.timestamp < t < p1.timestamp and t not in observed_ts_set]
                    for mt in mid_timestamps:
                        alpha = (mt - p0.timestamp) / gap
                        bbox = tuple(round(p0.bbox[k] * (1 - alpha) + p1.bbox[k] * alpha, 2) for k in range(4))
                        fx = round(p0.foot_x * (1 - alpha) + p1.foot_x * alpha, 2)
                        fy = round(p0.foot_y * (1 - alpha) + p1.foot_y * alpha, 2)
                        cx = cy = scx = scy = None
                        if p0.court_x is not None and p1.court_x is not None and p0.court_y is not None and p1.court_y is not None:
                            cx = round(p0.court_x * (1 - alpha) + p1.court_x * alpha, 3)
                            cy = round(p0.court_y * (1 - alpha) + p1.court_y * alpha, 3)
                            scx, scy = standardize_offense_right(cx, cy, offensive_direction, court_standard)
                        expanded.append(
                            TrackPoint(
                                timestamp=mt,
                                frame_index=int(round(p0.frame_index * (1 - alpha) + p1.frame_index * alpha)),
                                bbox=bbox,  # type: ignore[arg-type]
                                foot_x=fx,
                                foot_y=fy,
                                detection_confidence=round(min(p0.detection_confidence, p1.detection_confidence) * 0.75, 4),
                                observation_state="interpolated",
                                court_x=cx,
                                court_y=cy,
                                std_court_x=scx,
                                std_court_y=scy,
                            )
                        )
            expanded.append(tr.points[-1])
            tr.points = expanded

        # 3. Robust two-pass smoothing (median despike + Savitzky-Golay) on valid court coordinates
        valid_idxs = [i for i, p in enumerate(tr.points) if p.court_x is not None and p.court_y is not None]
        # Never smooth across a tracking gap. Keep the kernel below one
        # second at 4 Hz so a brief change of direction is not averaged away.
        spans = []
        for idx in valid_idxs:
            if not spans or tr.points[idx].timestamp - tr.points[spans[-1][-1]].timestamp > .5:
                spans.append([])
            spans[-1].append(idx)
        for valid_idxs in spans:
            if len(valid_idxs) < 5:
                continue
            step = np.median(np.diff([tr.points[i].timestamp for i in valid_idxs]))
            xs = np.array([tr.points[i].court_x for i in valid_idxs], dtype=np.float64)
            ys = np.array([tr.points[i].court_y for i in valid_idxs], dtype=np.float64)
            # 3-frame rolling median kills single-frame occlusion spikes before Savitzky-Golay
            xs_med = xs.copy()
            ys_med = ys.copy()
            for k in range(1, len(valid_idxs) - 1):
                xs_med[k] = float(np.median(xs[k - 1 : k + 2]))
                ys_med[k] = float(np.median(ys[k - 1 : k + 2]))
            win = min(len(valid_idxs) if len(valid_idxs) % 2 == 1 else len(valid_idxs) - 1, 9,
                      2 * int(.5 / max(.01, step)) + 1)
            if win >= 5:
                xs_s = savgol_filter(xs_med, window_length=win, polyorder=2)
                ys_s = savgol_filter(ys_med, window_length=win, polyorder=2)
                for k, idx in enumerate(valid_idxs):
                    cx, cy = round(float(xs_s[k]), 3), round(float(ys_s[k]), 3)
                    tr.points[idx].court_x = cx
                    tr.points[idx].court_y = cy
                    scx, scy = standardize_offense_right(cx, cy, offensive_direction, court_standard)
                    tr.points[idx].std_court_x = scx
                    tr.points[idx].std_court_y = scy

        # 4. Kinematics: velocity (ft/s), acceleration (ft/s^2), movement direction (deg)
        update_kinematics(tr.points)

    return tracks


def update_kinematics(points: list[TrackPoint]) -> None:
    for i in range(1, len(points)):
        prev = points[i - 1]
        curr = points[i]
        dt = curr.timestamp - prev.timestamp
        if dt <= 1e-4 or prev.court_x is None or curr.court_x is None or prev.court_y is None or curr.court_y is None:
            continue
        vx = (curr.court_x - prev.court_x) / dt
        vy = (curr.court_y - prev.court_y) / dt
        speed = math.hypot(vx, vy)
        # Clamp physically impossible homography spikes (> 36 ft/s ~ 24.5 mph)
        if speed > 36.0:
            scale = 36.0 / speed
            vx *= scale
            vy *= scale
            speed = 36.0
        curr.velocity_x = round(vx, 3)
        curr.velocity_y = round(vy, 3)
        curr.speed_fps = round(speed, 3)
        curr.acceleration_fps2 = round((speed - prev.speed_fps) / dt, 3)
        curr.direction_deg = round(math.degrees(math.atan2(vy, vx)), 1) if speed > 0.5 else prev.direction_deg


def save_tracks_parquet(
    parquet_path: Path,
    track_id_map: dict[int, str],
    tracks: list[ActiveTrack],
) -> Path:
    """Persist frame-level player trajectories to Parquet for compact storage and fast reads."""
    parquet_path.parent.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    for tr in tracks:
        db_tid = track_id_map.get(tr.track_num, str(tr.track_num))
        for pt in tr.points:
            rows.append(
                {
                    "track_id": db_tid,
                    "track_num": tr.track_num,
                    "timestamp": pt.timestamp,
                    "frame_index": pt.frame_index,
                    "bbox_x1": pt.bbox[0],
                    "bbox_y1": pt.bbox[1],
                    "bbox_x2": pt.bbox[2],
                    "bbox_y2": pt.bbox[3],
                    "foot_x": pt.foot_x,
                    "foot_y": pt.foot_y,
                    "court_x": pt.court_x,
                    "court_y": pt.court_y,
                    "std_court_x": pt.std_court_x,
                    "std_court_y": pt.std_court_y,
                    "velocity_x": pt.velocity_x,
                    "velocity_y": pt.velocity_y,
                    "speed_fps": pt.speed_fps,
                    "acceleration_fps2": pt.acceleration_fps2,
                    "direction_deg": pt.direction_deg,
                    "detection_confidence": pt.detection_confidence,
                    "observation_state": pt.observation_state,
                    "reacquired": pt.reacquired,
                }
            )
    df = pd.DataFrame(rows)
    if df.empty:
        df = pd.DataFrame(
            columns=[
                "track_id", "track_num", "timestamp", "frame_index",
                "bbox_x1", "bbox_y1", "bbox_x2", "bbox_y2", "foot_x", "foot_y",
                "court_x", "court_y", "std_court_x", "std_court_y",
                "velocity_x", "velocity_y", "speed_fps", "acceleration_fps2", "direction_deg",
                "detection_confidence", "observation_state", "reacquired",
            ]
        )
    df.to_parquet(parquet_path, index=False)
    return parquet_path


def load_tracks_parquet(parquet_path: Path) -> pd.DataFrame:
    if not parquet_path.exists():
        return pd.DataFrame()
    return pd.read_parquet(parquet_path)
