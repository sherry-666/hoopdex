"""Layer 1B: Commercial-Safe Bidirectional Spatio-Temporal Basketball Occlusion Recovery & Track Reconnection.

Addresses the fundamental limitation of pixel-only trackers (ByteTrack + linear Kalman):
- When a player is occluded behind a screener, paint pileup, or brief detector dropout for 0.5-3.2s,
  this module understands in 2D court space (feet, immune to camera pan) that the same player is
  still on the court in the same possession.
- Two synergistic capabilities:
  1. `reconnect_occluded_tracks_spatiotemporal`: Global Hungarian bipartite matching across same-team
     fragments up to 3.2s apart using court-space kinematics, 5v5 spacing consistency, and jersey Lab.
  2. `impute_occluded_gaps_spatiotemporal`: Uses our from-scratch trained Bidirectional Spatio-Temporal
     Residual Model (supports both `models/baller2vec_impute.onnx` from PyTorch Baller2Vec++ AND locally
     trained `models/baller2vec_spatiotemporal_v1.joblib`) to reconstruct nonlinear basketball-aware
     curved trajectories across occlusion gaps — strictly marked `observation_state = "interpolated"`.
"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import joblib
import numpy as np
from scipy.optimize import linear_sum_assignment

from app.config import PROJECT_ROOT, get_settings
from app.pipeline.court_calibration import COURT_SPECS, standardize_offense_right
from app.pipeline.jersey_numbers import clear_read, consistent_number, number_of
from app.pipeline.tracker import ActiveTrack, TrackPoint, _bbox_iou, _lab_distance


FEATURE_DIM = 24
DEFAULT_JOBLIB_PATH = PROJECT_ROOT / "models" / "baller2vec_spatiotemporal_v1.joblib"
DEFAULT_ONNX_PATH = PROJECT_ROOT / "models" / "baller2vec_impute.onnx"
DEFAULT_META_PATH = PROJECT_ROOT / "models" / "baller2vec_spatiotemporal_v1.meta.json"


def build_spatiotemporal_features(
    *,
    x0: float,
    y0: float,
    vx0: float,
    vy0: float,
    x1: float,
    y1: float,
    vx1: float,
    vy1: float,
    alpha: float,
    gap_s: float,
    is_offense: bool,
    teammates_xy: list[tuple[float, float]],
    opponents_xy: list[tuple[float, float]],
    ball_xy: tuple[float, float] | None,
    hoop_xy: tuple[float, float],
) -> np.ndarray:
    """Extract 24-dim relational spatio-temporal features for an occluded player at phase `alpha` in (0, 1).

    All spatial vectors are expressed relative to the linear anchor `(x_lin, y_lin)` in court feet
    so the model generalizes cleanly to both left and right half-courts and both NBA & FIBA dimensions.
    """
    x_lin = x0 * (1.0 - alpha) + x1 * alpha
    y_lin = y0 * (1.0 - alpha) + y1 * alpha
    bridge_env = 4.0 * alpha * (1.0 - alpha)

    # Hermite velocity-driven curve prior (strong geometric prior for curved screen navigation / cuts)
    t_scale = min(2.5, gap_s)
    h00 = 2 * alpha**3 - 3 * alpha**2 + 1
    h10 = alpha**3 - 2 * alpha**2 + alpha
    h01 = -2 * alpha**3 + 3 * alpha**2
    h11 = alpha**3 - alpha**2
    x_herm = h00 * x0 + h10 * (vx0 * t_scale) + h01 * x1 + h11 * (vx1 * t_scale)
    y_herm = h00 * y0 + h10 * (vy0 * t_scale) + h01 * y1 + h11 * (vy1 * t_scale)
    herm_dx = float(np.clip(x_herm - x_lin, -12.0, 12.0))
    herm_dy = float(np.clip(y_herm - y_lin, -12.0, 12.0))

    # Nearest 2 teammates relative to linear anchor (5v5 spacing repulsion)
    tm_sorted = sorted(
        teammates_xy,
        key=lambda p: (p[0] - x_lin) ** 2 + (p[1] - y_lin) ** 2,
    )
    if len(tm_sorted) >= 1:
        t1_dx, t1_dy = tm_sorted[0][0] - x_lin, tm_sorted[0][1] - y_lin
        t1_d = math.hypot(t1_dx, t1_dy)
    else:
        t1_dx, t1_dy, t1_d = 0.0, 0.0, 20.0
    if len(tm_sorted) >= 2:
        t2_dx, t2_dy = tm_sorted[1][0] - x_lin, tm_sorted[1][1] - y_lin
    else:
        t2_dx, t2_dy = 0.0, 0.0

    # Nearest opponent relative to linear anchor (screen / contest avoidance)
    op_sorted = sorted(
        opponents_xy,
        key=lambda p: (p[0] - x_lin) ** 2 + (p[1] - y_lin) ** 2,
    )
    if len(op_sorted) >= 1:
        o1_dx, o1_dy = op_sorted[0][0] - x_lin, op_sorted[0][1] - y_lin
        o1_d = math.hypot(o1_dx, o1_dy)
    else:
        o1_dx, o1_dy, o1_d = 0.0, 0.0, 20.0

    # Visible team centroid & hoop & ball relative vectors
    if teammates_xy:
        tcx = float(np.mean([p[0] for p in teammates_xy])) - x_lin
        tcy = float(np.mean([p[1] for p in teammates_xy])) - y_lin
    else:
        tcx, tcy = 0.0, 0.0

    h_dx = hoop_xy[0] - x_lin
    h_dy = hoop_xy[1] - y_lin
    b_dx = (ball_xy[0] - x_lin) if ball_xy is not None else 0.0
    b_dy = (ball_xy[1] - y_lin) if ball_xy is not None else 0.0

    return np.array(
        [
            alpha,
            bridge_env,
            min(3.5, gap_s),
            1.0 if is_offense else -1.0,
            float(np.clip(vx0, -26.0, 26.0)) / 20.0,
            float(np.clip(vy0, -26.0, 26.0)) / 20.0,
            float(np.clip(vx1, -26.0, 26.0)) / 20.0,
            float(np.clip(vy1, -26.0, 26.0)) / 20.0,
            herm_dx / 10.0,
            herm_dy / 10.0,
            float(np.clip(t1_dx, -25.0, 25.0)) / 15.0,
            float(np.clip(t1_dy, -25.0, 25.0)) / 15.0,
            min(30.0, t1_d) / 15.0,
            float(np.clip(t2_dx, -25.0, 25.0)) / 15.0,
            float(np.clip(t2_dy, -25.0, 25.0)) / 15.0,
            float(np.clip(o1_dx, -25.0, 25.0)) / 15.0,
            float(np.clip(o1_dy, -25.0, 25.0)) / 15.0,
            min(30.0, o1_d) / 15.0,
            float(np.clip(tcx, -30.0, 30.0)) / 20.0,
            float(np.clip(tcy, -30.0, 30.0)) / 20.0,
            float(np.clip(h_dx, -50.0, 50.0)) / 30.0,
            float(np.clip(h_dy, -30.0, 30.0)) / 20.0,
            float(np.clip(b_dx, -40.0, 40.0)) / 25.0,
            float(np.clip(b_dy, -30.0, 30.0)) / 20.0,
        ],
        dtype=np.float32,
    )


class SpatioTemporalBasketballImputer:
    """Loaded bidirectional spatio-temporal occlusion recovery model (ONNX or local sklearn joblib)."""

    def __init__(self) -> None:
        self.backend_name = "physics_hermite_fallback"
        self.model_version = "hermite-fallback-v1"
        self.license_name = "MIT (Project Internal)"
        self.weights_path: Path | None = None
        self._onnx_session: Any = None
        self._onnx_input_name: str = "features"
        self._joblib_bundle: dict[str, Any] | None = None

        settings = get_settings()
        onnx_path = settings.models_dir / "baller2vec_impute.onnx"
        joblib_path = settings.models_dir / "baller2vec_spatiotemporal_v1.joblib"

        if onnx_path.exists():
            try:
                import onnxruntime as ort
                self._onnx_session = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
                self._onnx_input_name = self._onnx_session.get_inputs()[0].name
                self.backend_name = "baller2vec_onnx"
                self.model_version = "baller2vec-bidirectional-onnx-v1"
                self.license_name = "MIT (Project Internal / Baller2Vec++ architecture)"
                self.weights_path = onnx_path
            except Exception:
                self._onnx_session = None

        if self._onnx_session is None and joblib_path.exists():
            try:
                self._joblib_bundle = joblib.load(joblib_path)
                self.backend_name = "baller2vec_spatiotemporal_local"
                self.model_version = str(self._joblib_bundle.get("version", "spatiotemporal-v1"))
                self.license_name = "MIT (Project Internal) / BSD-3-Clause (scikit-learn)"
                self.weights_path = joblib_path
            except Exception:
                self._joblib_bundle = None

    def predict_residuals(self, feat_matrix: np.ndarray) -> np.ndarray:
        """Predict `(dx_ft, dy_ft)` nonlinear residual offsets from linear anchor for batch `(N, 24)`."""
        if len(feat_matrix) == 0:
            return np.zeros((0, 2), dtype=np.float64)
        X = np.asarray(feat_matrix, dtype=np.float32)

        if self._onnx_session is not None:
            out = self._onnx_session.run(None, {self._onnx_input_name: X})[0]
            res = np.asarray(out, dtype=np.float64)
        elif self._joblib_bundle is not None:
            dx = self._joblib_bundle["model_dx"].predict(X)
            dy = self._joblib_bundle["model_dy"].predict(X)
            res = np.stack([dx, dy], axis=1).astype(np.float64)
        else:
            # Physics Hermite velocity fallback scaled conservatively
            res = np.stack([X[:, 8] * 6.5, X[:, 9] * 6.5], axis=1).astype(np.float64)

        # Multiply by smooth bridge envelope 4*alpha*(1-alpha) so boundary continuity is mathematically exact
        env = X[:, 1:2].astype(np.float64)
        res = np.clip(res * env, -9.0, 9.0)
        return res


_IMPUTER_SINGLETON: SpatioTemporalBasketballImputer | None = None


def get_spatiotemporal_imputer(reload: bool = False) -> SpatioTemporalBasketballImputer:
    global _IMPUTER_SINGLETON
    if _IMPUTER_SINGLETON is None or reload:
        _IMPUTER_SINGLETON = SpatioTemporalBasketballImputer()
    return _IMPUTER_SINGLETON


def _estimate_boundary_velocity(points: list[TrackPoint], *, at_end: bool) -> tuple[float, float]:
    valid = [p for p in points if p.court_x is not None and p.court_y is not None]
    if len(valid) < 2:
        return (0.0, 0.0)
    if at_end:
        p_b = valid[-1]
        p_a = valid[max(0, len(valid) - 4)]
    else:
        p_a = valid[0]
        p_b = valid[min(len(valid) - 1, 3)]
    dt = p_b.timestamp - p_a.timestamp
    if dt <= 0.04:
        return (0.0, 0.0)
    vx = float(np.clip((p_b.court_x - p_a.court_x) / dt, -24.0, 24.0))  # type: ignore[operator]
    vy = float(np.clip((p_b.court_y - p_a.court_y) / dt, -24.0, 24.0))  # type: ignore[operator]
    return (vx, vy)


@dataclass
class SpatioTemporalRecoveryStats:
    tracks_reconnected: int = 0
    occluded_points_imputed: int = 0
    model_backend: str = "physics_hermite_fallback"
    model_version: str = "hermite-fallback-v1"


def _repair_occlusion_boundaries(tracks: list[ActiveTrack], sides: dict[int, str]) -> None:
    """Restore stray first detections to their unique matching opponent gap."""
    gaps = {}
    for host in tracks:
        side, team = sides.get(host.track_num), host.team
        if side not in ("offense", "defense") or team is None:
            continue
        for i, p in enumerate(host.points):
            if p.observation_state == "interpolated" and 0 < i < len(host.points) - 1:
                gaps.setdefault((p.timestamp, team, side), []).append((host, i))

    for tr in tracks:
        side = sides.get(tr.track_num)
        if side not in ("offense", "defense"):
            continue
        observed = [p for p in tr.points if p.observation_state == "observed"]
        if not observed:
            continue
        # Extrapolated tails lack a second anchor. They must not block
        # reconnection, produce ghost players, or participate in actions.
        start, end = observed[0].timestamp, observed[-1].timestamp
        while len(observed) >= 4:
            first, second = observed[:2]
            if first.team_vote is None or second.timestamp - first.timestamp < 0.4:
                break
            votes = [p.team_vote for p in observed[1:] if p.team_vote is not None]
            if len(votes) < 3 or votes.count(first.team_vote) > len(votes) * 0.25:
                break
            opposite = "defense" if side == "offense" else "offense"
            matches = [(h, i) for h, i in gaps.get((first.timestamp, first.team_vote, opposite), [])
                       if h.points[i].observation_state == "interpolated"
                       and _bbox_iou(h.points[i].bbox, first.bbox) >= 0.7]
            if len(matches) != 1:
                break
            host, idx = matches[0]
            host.points[idx] = first
            observed.pop(0)
            start = second.timestamp
        tr.points = [p for p in tr.points if start <= p.timestamp <= end]
        tr.last_timestamp = end


def _restore_numbered_observations(
    work: list[ActiveTrack], sides: dict[int, str], merged: dict[int, int],
    candidates: list[tuple[ActiveTrack, list[TrackPoint]]],
) -> None:
    """Give a pruned, repeatedly observed jersey priority over gap fills only.

    Keep the existing whole-track ranking for observed players. Plan the swaps
    before mutating either track so a rejected fragment costs no coverage.
    """
    occupied: dict[tuple[str, float], dict[int, TrackPoint]] = defaultdict(dict)
    active = {tr.track_num for tr in work}
    for tr in work:
        side = sides.get(tr.track_num)
        if side in ("offense", "defense"):
            for p in tr.points:
                occupied[side, p.timestamp][tr.track_num] = p

    # Court-space pruning cannot see unprojected detections. They still
    # occupy a slot on screen. Only remove synthetic positions here.
    for row in occupied.values():
        if len(row) <= 5:
            continue
        fills = sorted((n for n, p in row.items() if p.observation_state == "interpolated"),
                       key=lambda n: (row[n].court_x is not None, row[n].detection_confidence, n))
        for n in fills[:len(row) - 5]:
            del row[n]

    for tr, points in sorted(candidates, key=lambda pair: (-len(pair[1]), pair[0].track_num)):
        num = tr.track_num
        plan = []
        for p in points:
            row = occupied[sides[num], p.timestamp]
            if num in row or len(row) > 5:
                continue
            if any(_bbox_iou(p.bbox, q.bbox) >= .5 or clear_read(q) == clear_read(p)
                   for q in row.values() if q.observation_state == "observed"):
                continue
            victim = None
            if len(row) == 5:
                fills = [n for n, q in row.items() if q.observation_state == "interpolated"]
                if not fills:
                    continue
                victim = max(fills, key=lambda n: (_bbox_iou(p.bbox, row[n].bbox),
                                                    -row[n].detection_confidence, n))
            plan.append((row, p, victim))
        if not plan or (num not in active and len(plan) < 3):
            continue
        if num not in active:
            tr.points = []
            work.append(tr)
            merged.pop(num, None)
        for row, p, victim in plan:
            if victim is not None:
                del row[victim]
            row[num] = p
            tr.points.append(p)
        tr.points.sort(key=lambda p: p.timestamp)
    for tr in work:
        side = sides.get(tr.track_num)
        if side not in ("offense", "defense"):
            continue
        tr.points = [p for p in tr.points if tr.track_num in occupied[side, p.timestamp]]
        if tr.points:
            tr.last_timestamp = tr.points[-1].timestamp
        else:
            merged[tr.track_num] = -1
    work[:] = [tr for tr in work if tr.points]


def reconnect_and_impute_tracks(
    tracks: list[ActiveTrack],
    team_side_by_num: dict[int, str],
    available_timestamps: list[float],
    *,
    offensive_direction: str = "right",
    court_standard: str = "NBA",
    max_reconnect_gap_s: float = 2.0,
    before_cap: list[ActiveTrack] | None = None,
) -> tuple[list[ActiveTrack], dict[int, int], SpatioTemporalRecoveryStats]:
    """Run Layer 1B basketball spatio-temporal occlusion recovery in 2D court space:
    1. Reconnect same-team tracks broken across 0.05-3.2s screen/paint occlusions via Hungarian assignment.
    2. Impute missing timestamps across every occlusion gap (<=3.2s) using our trained bidirectional
       spatio-temporal basketball model, honestly labeled `observation_state = "interpolated"`.

    Returns `(updated_tracks, merged_from_to_map, stats)`.
    """
    imputer = get_spatiotemporal_imputer()
    stats = SpatioTemporalRecoveryStats(
        model_backend=imputer.backend_name,
        model_version=imputer.model_version,
    )
    if not tracks or not available_timestamps:
        return tracks, {}, stats

    spec = COURT_SPECS.get(court_standard.upper(), COURT_SPECS["NBA"])
    court_l, court_w = spec["length"], spec["width"]
    hoop_xy = (
        (court_l - spec["hoop_offset"], court_w / 2.0)
        if offensive_direction != "left"
        else (spec["hoop_offset"], court_w / 2.0)
    )

    # --- Phase 0: Same-team overlapping duplicate-track deduplication in 2D court space ---
    # Two teammates cannot occupy the same ~2.5 ft cylinder for half a possession; when a detector/tracker
    # spawns a duplicate box on the same player (e.g. Curry during a ref occlusion), merge it into the
    # longer host track while strictly preserving opposing-team players guarding each other!
    merged_map: dict[int, int] = {}  # old_track_num -> surviving_track_num
    work = list(tracks)
    _repair_occlusion_boundaries(work, team_side_by_num)
    work.sort(key=lambda t: len(t.points), reverse=True)
    deduped: list[ActiveTrack] = []
    for cand in work:
        c_side = team_side_by_num.get(cand.track_num)
        c_valid = [p for p in cand.points if p.court_x is not None and p.court_y is not None]
        merged_into_host = False
        if c_side in ("offense", "defense") and len(c_valid) >= 4:
            for host in deduped:
                if team_side_by_num.get(host.track_num) != c_side:
                    continue
                h_valid = [p for p in host.points if p.court_x is not None and p.court_y is not None]
                if len(h_valid) < len(c_valid):
                    continue
                h_by_ts = {round(p.timestamp, 2): p for p in h_valid}
                dists: list[float] = []
                for cp in c_valid:
                    hp = h_by_ts.get(round(cp.timestamp, 2))
                    if hp is None:
                        # Check +/- 0.10s neighbor
                        hp = next((p for p in h_valid if abs(p.timestamp - cp.timestamp) <= 0.11), None)
                    if hp is not None:
                        dists.append(
                            math.hypot(
                                float(cp.court_x) - float(hp.court_x),  # type: ignore[arg-type]
                                float(cp.court_y) - float(hp.court_y),  # type: ignore[arg-type]
                            )
                        )
                min_ov = max(5, int(len(c_valid) * 0.45))
                if len(dists) >= min_ov:
                    med_d = float(np.median(dists))
                    pct_close = sum(1 for d in dists if d <= 3.2) / float(len(dists))
                    if med_d <= 2.65 or (pct_close >= 0.72 and med_d <= 3.1):
                        # Merge cand into host ONLY for points spatially consistent (<= 3.5 ft) with host's
                        # trajectory so outlier drift from a duplicate box NEVER injects a 7ft mid-track hop!
                        merged_pts: dict[float, TrackPoint] = {p.timestamp: p for p in host.points}
                        h_sorted = sorted(h_valid, key=lambda p: p.timestamp)
                        h_ts_arr = [p.timestamp for p in h_sorted]
                        for cp in cand.points:
                            if cp.court_x is None or cp.court_y is None:
                                continue
                            # Interpolate host position at cp.timestamp to verify continuity
                            hi = int(np.searchsorted(h_ts_arr, cp.timestamp))
                            if hi == 0:
                                hx_ref, hy_ref = float(h_sorted[0].court_x), float(h_sorted[0].court_y)  # type: ignore[arg-type]
                            elif hi >= len(h_sorted):
                                hx_ref, hy_ref = float(h_sorted[-1].court_x), float(h_sorted[-1].court_y)  # type: ignore[arg-type]
                            else:
                                hp0, hp1 = h_sorted[hi - 1], h_sorted[hi]
                                dt_hp = max(1e-6, hp1.timestamp - hp0.timestamp)
                                a_hp = (cp.timestamp - hp0.timestamp) / dt_hp
                                hx_ref = float(hp0.court_x) * (1.0 - a_hp) + float(hp1.court_x) * a_hp  # type: ignore[arg-type]
                                hy_ref = float(hp0.court_y) * (1.0 - a_hp) + float(hp1.court_y) * a_hp  # type: ignore[arg-type]
                            if math.hypot(float(cp.court_x) - hx_ref, float(cp.court_y) - hy_ref) > 3.5:
                                continue
                            ep = merged_pts.get(cp.timestamp)
                            if ep is None:
                                merged_pts[cp.timestamp] = cp
                            elif ep.observation_state != "observed" and cp.observation_state == "observed":
                                merged_pts[cp.timestamp] = cp
                            elif ep.observation_state == cp.observation_state and cp.detection_confidence > ep.detection_confidence:
                                merged_pts[cp.timestamp] = cp
                        host.points = sorted(merged_pts.values(), key=lambda p: p.timestamp)
                        host.torso_crops.extend(cand.torso_crops[: max(0, 12 - len(host.torso_crops))])
                        host.pants_crops.extend(cand.pants_crops[: max(0, 8 - len(host.pants_crops))])
                        host.referee_votes += cand.referee_votes
                        host.player_votes += cand.player_votes
                        host.hits += cand.hits
                        host.last_timestamp = max(host.last_timestamp, cand.last_timestamp)
                        merged_map[cand.track_num] = host.track_num
                        stats.tracks_reconnected += 1
                        merged_into_host = True
                        break
        if not merged_into_host:
            deduped.append(cand)
    deduped.sort(key=lambda t: t.track_num)
    work = deduped

    # --- Phase 1: Court-space same-team occlusion reconnection (iterative Hungarian matching) ---

    for _pass in range(3):
        # Identify candidate (ended_early, started_late) pairs on the same active team side
        active_idxs = [
            i for i, t in enumerate(work)
            if team_side_by_num.get(t.track_num) in ("offense", "defense")
            and any(p.court_x is not None and p.court_y is not None for p in t.points)
        ]
        if len(active_idxs) < 2:
            break

        n = len(active_idxs)
        cost = np.full((n, n), 1e6, dtype=np.float64)
        for ii, idx_a in enumerate(active_idxs):
            ta = work[idx_a]
            side_a = team_side_by_num.get(ta.track_num)
            va = [p for p in ta.points if p.court_x is not None and p.court_y is not None]
            pa_end = va[-1]
            vxa, vya = _estimate_boundary_velocity(ta.points, at_end=True)
            for jj, idx_b in enumerate(active_idxs):
                if ii == jj:
                    continue
                tb = work[idx_b]
                if team_side_by_num.get(tb.track_num) != side_a:
                    continue
                vb = [p for p in tb.points if p.court_x is not None and p.court_y is not None]
                pb_start = vb[0]
                dt = pb_start.timestamp - pa_end.timestamp
                if not (-0.45 <= dt <= max_reconnect_gap_s):
                    continue
                number_a, number_b = number_of(work[idx_a].points)[0], number_of(tb.points)[0]
                if number_a and number_b and number_a != number_b:
                    continue
                if va[0].timestamp >= pb_start.timestamp - 0.10 or pa_end.timestamp >= vb[-1].timestamp - 0.10:
                    continue
                # Verify human court-space sprint reachability (<= 24 ft/s + 4.5 ft margin).
                # For overlapping handoff tracks (dt <= 0, e.g. t#14 -> t#17 -> t#22), compare positions at
                # their COMMON overlap timestamp(s) rather than mismatched start/end timestamps!
                if dt <= 0.05:
                    va_ts = {round(p.timestamp, 2): p for p in va}
                    ov_dists: list[float] = []
                    for pb_p in vb:
                        if pb_p.timestamp > pa_end.timestamp + 0.08:
                            break
                        pa_match = va_ts.get(round(pb_p.timestamp, 2))
                        if pa_match is None:
                            pa_match = min(va, key=lambda p: abs(p.timestamp - pb_p.timestamp))
                            if abs(pa_match.timestamp - pb_p.timestamp) > 0.12:
                                pa_match = None
                        if pa_match is not None:
                            ov_dists.append(
                                math.hypot(
                                    float(pb_p.court_x) - float(pa_match.court_x),  # type: ignore[arg-type]
                                    float(pb_p.court_y) - float(pa_match.court_y),  # type: ignore[arg-type]
                                )
                            )
                    dist_ft = (
                        float(np.median(ov_dists))
                        if ov_dists
                        else math.hypot(
                            float(pb_start.court_x) - float(pa_end.court_x),  # type: ignore[arg-type]
                            float(pb_start.court_y) - float(pa_end.court_y),  # type: ignore[arg-type]
                        )
                    )
                else:
                    dist_ft = math.hypot(
                        float(pb_start.court_x) - float(pa_end.court_x),  # type: ignore[arg-type]
                        float(pb_start.court_y) - float(pa_end.court_y),  # type: ignore[arg-type]
                    )
                eff_dt = max(0.05, dt)
                max_reach_ft = 4.5 + 23.0 * eff_dt
                if dist_ft > max_reach_ft:
                    continue
                # For zero-gap or brief overlap splits, require tight spatial continuity (<= 5.0 ft)
                if dt <= 0.05 and dist_ft > 5.0:
                    continue
                # Kinematic midpoint consistency (project forward from A & backward from B)
                if dt <= 0.05:
                    vel_err = dist_ft
                else:
                    vxb, vyb = _estimate_boundary_velocity(tb.points, at_end=False)
                    pred_x = float(pa_end.court_x) + vxa * eff_dt * 0.65  # type: ignore[arg-type]
                    pred_y = float(pa_end.court_y) + vya * eff_dt * 0.65  # type: ignore[arg-type]
                    kin_err = math.hypot(float(pb_start.court_x) - pred_x, float(pb_start.court_y) - pred_y)  # type: ignore[arg-type]
                    back_err = math.hypot(
                        float(pa_end.court_x) - (float(pb_start.court_x) - vxb * eff_dt * 0.65),  # type: ignore[arg-type]
                        float(pa_end.court_y) - (float(pb_start.court_y) - vyb * eff_dt * 0.65),  # type: ignore[arg-type]
                    )
                    vel_err = 0.5 * (kin_err + back_err)
                lab_d = _lab_distance(ta.jersey_lab, tb.jersey_lab)
                if lab_d > 58.0:
                    continue
                # Score combines court distance, velocity prediction agreement, time gap, and jersey similarity
                c_val = (dist_ft / max_reach_ft) * 0.45 + (vel_err / max(6.0, max_reach_ft)) * 0.35 + (max(0.0, dt) / max_reconnect_gap_s) * 0.12 + (lab_d / 60.0) * 0.08
                if c_val < 0.72:
                    cost[ii, jj] = c_val

        r_ind, c_ind = linear_sum_assignment(cost)
        merges_this_pass: list[tuple[int, int]] = []
        used_nodes: set[int] = set()
        for r, c in zip(r_ind, c_ind):
            if cost[r, c] < 0.72 and r not in used_nodes and c not in used_nodes:
                merges_this_pass.append((active_idxs[int(r)], active_idxs[int(c)]))
                used_nodes.add(int(r))
                used_nodes.add(int(c))

        if not merges_this_pass:
            break

        drop_idxs: set[int] = set()
        for ia, ib in merges_this_pass:
            ta, tb = work[ia], work[ib]
            # Merge and deduplicate any overlapping timestamps (prefer higher detection confidence)
            by_ts: dict[float, TrackPoint] = {p.timestamp: p for p in ta.points}
            for pt in tb.points:
                prev_pt = by_ts.get(pt.timestamp)
                if prev_pt is None or pt.detection_confidence > prev_pt.detection_confidence:
                    by_ts[pt.timestamp] = pt
            ta.points = sorted(by_ts.values(), key=lambda p: p.timestamp)
            ta.torso_crops.extend(tb.torso_crops[: max(0, 12 - len(ta.torso_crops))])
            ta.pants_crops.extend(tb.pants_crops[: max(0, 8 - len(ta.pants_crops))])
            ta.referee_votes += tb.referee_votes
            ta.player_votes += tb.player_votes
            ta.hits += tb.hits
            ta.last_timestamp = max(ta.last_timestamp, tb.last_timestamp)
            merged_map[tb.track_num] = ta.track_num
            drop_idxs.add(ib)
            stats.tracks_reconnected += 1

        work = [t for i, t in enumerate(work) if i not in drop_idxs]

    # --- Phase 2: Bidirectional Spatio-Temporal Occlusion Imputation across internal gaps (<= 3.2s) ---
    # Index visible players at each timestamp for 5v5 relational context
    pos_by_ts: dict[float, list[tuple[int, str, float, float]]] = {}
    for tr in work:
        side = team_side_by_num.get(tr.track_num, "unknown")
        if side not in ("offense", "defense"):
            continue
        for p in tr.points:
            if p.court_x is not None and p.court_y is not None:
                pos_by_ts.setdefault(p.timestamp, []).append((tr.track_num, side, float(p.court_x), float(p.court_y)))

    avail_sorted = sorted(available_timestamps)
    for tr in work:
        side = team_side_by_num.get(tr.track_num, "unknown")
        if side not in ("offense", "defense") or len(tr.points) < 2:
            continue
        tr.points.sort(key=lambda p: p.timestamp)
        obs_only_count = sum(1 for p in tr.points if p.observation_state == "observed")
        obs_ts_set = {p.timestamp for p in tr.points}
        new_points: list[TrackPoint] = []

        for idx in range(len(tr.points) - 1):
            p0 = tr.points[idx]
            p1 = tr.points[idx + 1]
            new_points.append(p0)
            gap = p1.timestamp - p0.timestamp
            # Sparse noise tracks (<6 real detections) should never fabricate long multi-second bridges
            max_gap_for_track = max_reconnect_gap_s if obs_only_count >= 6 else 0.50
            if not (0.08 < gap <= max_gap_for_track):
                continue
            if p0.court_x is None or p0.court_y is None or p1.court_x is None or p1.court_y is None:
                continue
            mid_ts_list = [t for t in avail_sorted if p0.timestamp < t < p1.timestamp and t not in obs_ts_set]
            if not mid_ts_list:
                continue

            # Boundary velocities from local observed neighbors
            vx0, vy0 = _estimate_boundary_velocity(tr.points[max(0, idx - 3) : idx + 1], at_end=True)
            vx1, vy1 = _estimate_boundary_velocity(tr.points[idx + 1 : min(len(tr.points), idx + 5)], at_end=False)

            feat_rows: list[np.ndarray] = []
            alphas: list[float] = []
            for mt in mid_ts_list:
                alpha = (mt - p0.timestamp) / gap
                alphas.append(alpha)
                others = pos_by_ts.get(mt, [])
                tms = [(ox, oy) for (onum, oside, ox, oy) in others if onum != tr.track_num and oside == side]
                ops = [(ox, oy) for (onum, oside, ox, oy) in others if oside != side]
                off_pts = [(ox, oy) for (_onum, oside, ox, oy) in others if oside == "offense"]
                ball_proxy = (
                    (float(np.mean([p[0] for p in off_pts])), float(np.mean([p[1] for p in off_pts])))
                    if off_pts
                    else None
                )
                feat_rows.append(
                    build_spatiotemporal_features(
                        x0=float(p0.court_x),
                        y0=float(p0.court_y),
                        vx0=vx0,
                        vy0=vy0,
                        x1=float(p1.court_x),
                        y1=float(p1.court_y),
                        vx1=vx1,
                        vy1=vy1,
                        alpha=alpha,
                        gap_s=gap,
                        is_offense=(side == "offense"),
                        teammates_xy=tms,
                        opponents_xy=ops,
                        ball_xy=ball_proxy,
                        hoop_xy=hoop_xy,
                    )
                )

            residuals = imputer.predict_residuals(np.asarray(feat_rows, dtype=np.float32))
            for k, mt in enumerate(mid_ts_list):
                alpha = alphas[k]
                x_lin = float(p0.court_x) * (1.0 - alpha) + float(p1.court_x) * alpha
                y_lin = float(p0.court_y) * (1.0 - alpha) + float(p1.court_y) * alpha
                cx = round(float(np.clip(x_lin + residuals[k, 0], 0.5, court_l - 0.5)), 3)
                cy = round(float(np.clip(y_lin + residuals[k, 1], 0.5, court_w - 0.5)), 3)
                scx, scy = standardize_offense_right(cx, cy, offensive_direction, court_standard)
                bbox = tuple(round(p0.bbox[b] * (1.0 - alpha) + p1.bbox[b] * alpha, 2) for b in range(4))
                fx = round(p0.foot_x * (1.0 - alpha) + p1.foot_x * alpha, 2)
                fy = round(p0.foot_y * (1.0 - alpha) + p1.foot_y * alpha, 2)
                new_points.append(
                    TrackPoint(
                        timestamp=mt,
                        frame_index=int(round(p0.frame_index * (1.0 - alpha) + p1.frame_index * alpha)),
                        bbox=bbox,  # type: ignore[arg-type]
                        foot_x=fx,
                        foot_y=fy,
                        detection_confidence=round(min(p0.detection_confidence, p1.detection_confidence) * 0.70, 4),
                        observation_state="interpolated",
                        court_x=cx,
                        court_y=cy,
                        std_court_x=scx,
                        std_court_y=scy,
                    )
                )
                stats.occluded_points_imputed += 1

        new_points.append(tr.points[-1])
        tr.points = new_points

        # Recompute smooth velocities along the reconstructed track
        for i in range(1, len(tr.points)):
            prev, curr = tr.points[i - 1], tr.points[i]
            dt = curr.timestamp - prev.timestamp
            if dt <= 1e-4 or prev.court_x is None or curr.court_x is None or prev.court_y is None or curr.court_y is None:
                continue
            vx = (curr.court_x - prev.court_x) / dt
            vy = (curr.court_y - prev.court_y) / dt
            spd = math.hypot(vx, vy)
            if spd > 34.0:
                sc = 34.0 / spd
                vx *= sc
                vy *= sc
                spd = 34.0
            curr.velocity_x = round(vx, 3)
            curr.velocity_y = round(vy, 3)
            curr.speed_fps = round(spd, 3)
            curr.acceleration_fps2 = round((spd - prev.speed_fps) / dt, 3)
            curr.direction_deg = round(math.degrees(math.atan2(vy, vx)), 1) if spd > 0.5 else prev.direction_deg

    # --- Phase 3: Hard 5-Per-Team Physical Occupancy Cap (Basketball Physics Law) ---
    # 1) Drop low-observation phantom fragments (e.g. P005 t#14 with only obs=2, imp=10).
    cleaned_work: list[ActiveTrack] = []
    for tr in work:
        side = team_side_by_num.get(tr.track_num, "unknown")
        if side in ("offense", "defense"):
            obs_c = sum(1 for p in tr.points if p.observation_state == "observed")
            if obs_c < 4 and (obs_c / max(1, len(tr.points))) < 0.45:
                merged_map[tr.track_num] = -1
                continue
        cleaned_work.append(tr)
    work = cleaned_work
    if before_cap is not None:
        # Snapshot membership before whole-track pruning. The following
        # stages change point lists, not the measurements themselves.
        before_cap.extend(replace(tr, points=list(tr.points)) for tr in work)

    candidates = []
    for tr in work:
        if team_side_by_num.get(tr.track_num) not in ("offense", "defense"):
            continue
        number = consistent_number(tr.points)
        if number is not None:
            candidates.append((tr, [p for p in tr.points if p.observation_state == "observed"
                                    and p.court_x is not None and p.court_y is not None
                                    and clear_read(p) == number]))

    # 2) Rank whole tracks first. The final pass may replace individual interpolations.
    #    Whenever >5 same-team tracks overlap in time, identify the single most redundant overlapping
    #    track (preferring a short duplicate sitting close to a stronger teammate, otherwise lowest
    #    global observed-frame count) and prune ONLY that track's points inside the over-capacity window.
    obs_count_by_num = {
        tr.track_num: sum(1 for p in tr.points if p.observation_state == "observed")
        for tr in work
    }
    tr_by_num = {tr.track_num: tr for tr in work}

    for side in ("offense", "defense"):
        for _round in range(8):
            ts_map: dict[float, list[tuple[int, float, float]]] = {}
            for tr in work:
                if team_side_by_num.get(tr.track_num) != side:
                    continue
                for pt in tr.points:
                    if pt.court_x is not None and pt.court_y is not None:
                        ts_map.setdefault(round(float(pt.timestamp), 3), []).append(
                            (tr.track_num, float(pt.court_x), float(pt.court_y))
                        )
            over_ts = sorted(t for t, items in ts_map.items() if len(items) > 5)
            if not over_ts:
                break

            # Score every track participating in over-capacity timestamps:
            # Prefer keeping spatially distinct players (NEVER kill an isolated ball-handler 18ft away from
            # everyone while a duplicate track is stacked <5.5ft on top of teammates!).
            participant_nums = sorted({num for t in over_ts for num, _x, _y in ts_map[t]})
            min_dist_to_stronger: dict[int, float] = {}
            nearest_any_med: dict[int, float] = {}
            pct_dup_any: dict[int, float] = {}
            for pnum in participant_nums:
                p_obs = obs_count_by_num.get(pnum, 0)
                ds_stronger: list[float] = []
                ds_any: list[float] = []
                for t in over_ts:
                    items = ts_map[t]
                    me = next(((x, y) for n, x, y in items if n == pnum), None)
                    if me is None:
                        continue
                    others = [(x, y) for n, x, y in items if n != pnum]
                    if others:
                        ds_any.append(min(math.hypot(me[0] - ox, me[1] - oy) for ox, oy in others))
                    stronger = [(x, y) for n, x, y in items if n != pnum and (obs_count_by_num.get(n, 0), -n) > (p_obs, -pnum)]
                    if stronger:
                        ds_stronger.append(min(math.hypot(me[0] - sx, me[1] - sy) for sx, sy in stronger))
                min_dist_to_stronger[pnum] = float(np.median(ds_stronger)) if ds_stronger else 99.0
                nearest_any_med[pnum] = float(np.median(ds_any)) if ds_any else 99.0
                pct_dup_any[pnum] = (sum(1 for d in ds_any if d < 5.5) / float(len(ds_any))) if ds_any else 0.0

            # Pick ONE victim track for this round:
            # 1st priority: a shorter duplicate sitting within < 5.5 ft of a stronger teammate during over_ts
            # 2nd priority: a pinball duplicate crowded < 6.0 ft against teammates (high pct_dup_any) — NEVER
            #               sacrifice an isolated player (>12ft from teammates) when a crowded pair exists!
            # 3rd priority: lowest global obs_count among tracks participating in over_ts
            dup_cands = [n for n in participant_nums if min_dist_to_stronger[n] < 5.5]
            crowded_cands = [n for n in participant_nums if nearest_any_med[n] < 6.0 or pct_dup_any[n] >= 0.50]
            if dup_cands:
                victim_num = min(dup_cands, key=lambda n: (-pct_dup_any[n], min_dist_to_stronger[n], obs_count_by_num.get(n, 0)))
            elif crowded_cands:
                victim_num = min(crowded_cands, key=lambda n: (-round(pct_dup_any[n], 2), obs_count_by_num.get(n, 0), nearest_any_med[n]))
            else:
                victim_num = min(participant_nums, key=lambda n: (obs_count_by_num.get(n, 0), nearest_any_med[n]))

            # Trim victim ONLY at timestamps where it actually causes >5 occupancy — OR drop the track
            # completely if fewer than 4 points remain, or if it was a duplicate/crowded track whose
            # majority (>=50%) of frames were over-capacity duplicates (prevents 1s head/tail echo stubs!).
            victim_over_ts = {t for t in over_ts if any(n == victim_num for n, _x, _y in ts_map[t])}
            v_tr = tr_by_num[victim_num]
            orig_len_v = max(1, len(v_tr.points))
            is_dup_victim = (victim_num in dup_cands) or (victim_num in crowded_cands)
            v_tr.points = [p for p in v_tr.points if round(float(p.timestamp), 3) not in victim_over_ts]
            obs_count_by_num[victim_num] = sum(1 for p in v_tr.points if p.observation_state == "observed")
            pruned_frac = 1.0 - (len(v_tr.points) / float(orig_len_v))
            if len(v_tr.points) < 4 or (is_dup_victim and pruned_frac >= 0.50):
                work = [tr for tr in work if tr.track_num != victim_num]
                merged_map[victim_num] = -1

    _restore_numbered_observations(work, team_side_by_num, merged_map, candidates)
    return work, merged_map, stats
