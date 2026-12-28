"""Local Spatiotemporal Feature Extractor & Self-Training Tactical Classifier (Zero-LLM, Commercial-Safe).

Uses scikit-learn (BSD-3-Clause) ensemble tree classifiers with stratified cross-validation
and optional Platt/sigmoid probability calibration trained directly on the analyst's own
Human-in-the-Loop reviewed possessions (`review_status in ('confirmed', 'corrected')`).

Guarantees:
- 100% local CPU training & millisecond inference ($0 API cost).
- Never trains or pretends to be calibrated when insufficient reviewed samples exist.
- Reports honest stratified CV Macro-F1, accuracy, sample counts, and `confidence_calibrated` flag.
"""
from __future__ import annotations

import math
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from scipy.spatial import ConvexHull
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import ExtraTreesClassifier, RandomForestClassifier
from sklearn.metrics import accuracy_score, f1_score
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    BallTrack,
    CourtCalibration,
    PlayerTrack,
    Possession,
    PossessionEvent,
    TacticalClassification,
)
from app.pipeline.base import register_model_version
from app.pipeline.tracker import load_tracks_parquet

RIGHT_HOOP = (88.75, 25.0)
ELBOW_L = (75.0, 17.0)
ELBOW_R = (75.0, 33.0)
NAIL = (75.0, 25.0)
TOP_KEY = (64.0, 25.0)

TARGETS = (
    "offensive_alignment",
    "offensive_system",
    "base_defense",
    "screen_coverage",
)

MIN_SAMPLES_PER_TARGET = 8
MIN_SAMPLES_FOR_CALIBRATION = 24


def _dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _is_outside_three(x: float, y: float) -> bool:
    if x >= 80.0:
        return y <= 3.8 or y >= 46.2
    return _dist((x, y), RIGHT_HOOP) >= 23.0


def _convex_hull_area(pts: list[tuple[float, float]]) -> float:
    if len(pts) < 3:
        return 0.0
    try:
        arr = np.asarray(pts, dtype=np.float64)
        # Check non-collinear
        if np.linalg.matrix_rank(arr - arr.mean(axis=0)) < 2:
            return 0.0
        hull = ConvexHull(arr)
        return float(hull.volume)  # In 2D scipy ConvexHull, `.volume` is area in sq ft!
    except Exception:
        return 0.0


def extract_possession_features(
    tracks_df: pd.DataFrame,
    track_meta: dict[str, dict[str, Any]],
    ball_frames: list[dict[str, Any]],
    events: list[dict[str, Any]],
    *,
    start_time: float,
    end_time: float,
) -> dict[str, float]:
    """Extract a fixed-length, interpretable 48-feature spatiotemporal vector from 2D trajectories."""
    feats: dict[str, float] = {
        "duration_s": round(max(0.0, end_time - start_time), 3),
        "n_off_tracks": 0.0,
        "n_def_tracks": 0.0,
        "valid_coord_ratio": 0.0,
        "init_off_outside_3_count": 0.0,
        "init_off_paint_count": 0.0,
        "init_off_corner_count": 0.0,
        "init_off_min_dist_elbow_l": 30.0,
        "init_off_min_dist_elbow_r": 30.0,
        "init_off_min_dist_top_key": 30.0,
        "init_off_min_dist_nail": 30.0,
        "init_off_high_post_count": 0.0,
        "init_off_hull_area_sqft": 0.0,
        "init_off_mean_pairwise_dist": 0.0,
        "init_off_mean_x": 47.0,
        "init_off_std_y": 0.0,
        "off_max_speed_fps": 0.0,
        "off_mean_speed_fps": 0.0,
        "off_total_displacement_ft": 0.0,
        "off_min_rim_dist_ft": 35.0,
        "off_max_rim_approach_ft": 0.0,
        "off_hull_area_mean_sqft": 0.0,
        "off_hull_area_delta_sqft": 0.0,
        "off_post_time_max_s": 0.0,
        "off_elbow_hold_frames": 0.0,
        "def_init_mean_x": 75.0,
        "def_init_high_count": 0.0,
        "def_init_low_count": 0.0,
        "def_matchup_stability_mean": 0.5,
        "def_matchup_stability_max": 0.5,
        "def_matchup_stability_min": 0.5,
        "def_matchup_dist_mean_ft": 10.0,
        "def_matchup_dist_min_ft": 10.0,
        "def_spatial_spread_mean_ft": 5.0,
        "def_max_paint_collapse_ft": 0.0,
        "def_min_rim_dist_ft": 25.0,
        "def_box1_chaser_count": 0.0,
        "def_zone_holder_count": 0.0,
        "def_ball_shift_corr": 0.0,
        "ball_known_ratio": 0.0,
        "pass_count": 0.0,
        "pass_max_dist_ft": 0.0,
        "pass_min_dist_ft": 30.0,
        "screen_event_count": 0.0,
        "screen_mean_x": 72.0,
        "screen_abs_y_from_center": 0.0,
        "screen_def_depth_bias_ft": 0.0,
        "shot_event_count": 0.0,
    }

    if tracks_df.empty:
        return feats

    total_rows = len(tracks_df)
    valid_df = tracks_df.dropna(subset=["std_court_x", "std_court_y"]).copy()
    feats["valid_coord_ratio"] = round(len(valid_df) / max(1, total_rows), 4)
    if valid_df.empty:
        return feats

    valid_df["team_side"] = valid_df["track_id"].map(lambda tid: track_meta.get(str(tid), {}).get("team_side", "unknown"))
    off_df = valid_df[valid_df["team_side"] == "offense"]
    def_df = valid_df[valid_df["team_side"] == "defense"]

    feats["n_off_tracks"] = float(off_df["track_id"].nunique())
    feats["n_def_tracks"] = float(def_df["track_id"].nunique())

    timestamps = sorted(valid_df["timestamp"].unique().tolist())
    hc_ts = [
        ts for ts in timestamps
        if len(off_df[(off_df["timestamp"] == ts) & (off_df["std_court_x"] >= 47.0)]) >= min(3, max(1, int(feats["n_off_tracks"])))
    ]

    # 1. Initial half-court alignment geometry
    if hc_ts and not off_df.empty:
        init_window = [t for t in hc_ts if t <= hc_ts[0] + 1.5][:6]
        init_med = off_df[off_df["timestamp"].isin(init_window)].groupby("track_id")[["std_court_x", "std_court_y"]].median()
        pts = [(float(r["std_court_x"]), float(r["std_court_y"])) for _, r in init_med.iterrows()]
        if pts:
            feats["init_off_outside_3_count"] = float(sum(1 for x, y in pts if _is_outside_three(x, y)))
            feats["init_off_paint_count"] = float(sum(1 for x, y in pts if x >= 75.0 and 17.0 <= y <= 33.0))
            feats["init_off_corner_count"] = float(sum(1 for x, y in pts if x >= 81.0 and (y <= 7.5 or y >= 42.5)))
            feats["init_off_min_dist_elbow_l"] = round(min(_dist(p, ELBOW_L) for p in pts), 3)
            feats["init_off_min_dist_elbow_r"] = round(min(_dist(p, ELBOW_R) for p in pts), 3)
            feats["init_off_min_dist_top_key"] = round(min(_dist(p, TOP_KEY) for p in pts), 3)
            feats["init_off_min_dist_nail"] = round(min(_dist(p, NAIL) for p in pts), 3)
            feats["init_off_high_post_count"] = float(sum(1 for x, y in pts if 68.0 <= x <= 78.0 and 15.0 <= y <= 35.0))
            feats["init_off_hull_area_sqft"] = round(_convex_hull_area(pts), 2)
            feats["init_off_mean_x"] = round(float(np.mean([p[0] for p in pts])), 3)
            feats["init_off_std_y"] = round(float(np.std([p[1] for p in pts])), 3)
            if len(pts) >= 2:
                pw = [_dist(pts[i], pts[j]) for i in range(len(pts)) for j in range(i + 1, len(pts))]
                feats["init_off_mean_pairwise_dist"] = round(float(np.mean(pw)), 3)

        # Hull area evolution across half-court frames
        hull_areas = []
        for ts in hc_ts[:: max(1, len(hc_ts) // 10)]:
            sub = off_df[off_df["timestamp"] == ts]
            p_t = [(float(r["std_court_x"]), float(r["std_court_y"])) for _, r in sub.iterrows()]
            if len(p_t) >= 3:
                hull_areas.append(_convex_hull_area(p_t))
        if hull_areas:
            feats["off_hull_area_mean_sqft"] = round(float(np.mean(hull_areas)), 2)
            feats["off_hull_area_delta_sqft"] = round(float(hull_areas[-1] - hull_areas[0]), 2)

    # 2. Offensive movement & rim-attack dynamics
    if not off_df.empty:
        spds = off_df["speed_fps"].fillna(0.0).to_numpy()
        feats["off_max_speed_fps"] = round(float(np.max(spds)), 3)
        feats["off_mean_speed_fps"] = round(float(np.mean(spds)), 3)
        rim_dists_all = [_dist((float(r["std_court_x"]), float(r["std_court_y"])), RIGHT_HOOP) for _, r in off_df.iterrows()]
        feats["off_min_rim_dist_ft"] = round(min(rim_dists_all), 3)

        total_disp = 0.0
        max_approach = 0.0
        max_post_dur = 0.0
        for _tid, grp in off_df.groupby("track_id"):
            grp = grp.sort_values("timestamp")
            xs, ys = grp["std_court_x"].to_numpy(), grp["std_court_y"].to_numpy()
            if len(xs) >= 2:
                total_disp += float(np.sum(np.hypot(np.diff(xs), np.diff(ys))))
                d0 = _dist((xs[0], ys[0]), RIGHT_HOOP)
                dmin = min(_dist((x, y), RIGHT_HOOP) for x, y in zip(xs, ys))
                max_approach = max(max_approach, d0 - dmin)
            post_sub = grp[(grp["std_court_x"] >= 80.0) & (grp["std_court_y"].between(12.0, 38.0))]
            if len(post_sub) >= 2:
                max_post_dur = max(max_post_dur, float(post_sub["timestamp"].iloc[-1] - post_sub["timestamp"].iloc[0]))
        feats["off_total_displacement_ft"] = round(total_disp, 2)
        feats["off_max_rim_approach_ft"] = round(max_approach, 3)
        feats["off_post_time_max_s"] = round(max_post_dur, 3)

    # 3. Defensive multi-frame scheme features (Man vs Zone vs Box-and-One vs Help)
    if hc_ts and not def_df.empty:
        mid_ts = hc_ts[len(hc_ts) // 2]
        def_mid = def_df[def_df["timestamp"] == mid_ts]
        if not def_mid.empty:
            feats["def_init_mean_x"] = round(float(def_mid["std_court_x"].mean()), 3)
            feats["def_init_high_count"] = float(int((def_mid["std_court_x"] < 77.0).sum()))
            feats["def_init_low_count"] = float(int((def_mid["std_court_x"] >= 77.0).sum()))

        stabilities, avg_dists, spreads = [], [], []
        chaser_n, zone_n = 0, 0
        max_collapse = 0.0
        min_def_rim = 35.0
        for _did, dgrp in def_df[def_df["timestamp"].isin(hc_ts)].groupby("track_id"):
            dgrp = dgrp.sort_values("timestamp")
            if len(dgrp) < 3:
                continue
            spreads.append(math.hypot(float(dgrp["std_court_x"].std() or 0.0), float(dgrp["std_court_y"].std() or 0.0)))
            d0_rim = _dist((float(dgrp.iloc[0]["std_court_x"]), float(dgrp.iloc[0]["std_court_y"])), RIGHT_HOOP)
            rim_d_seq = [_dist((float(r["std_court_x"]), float(r["std_court_y"])), RIGHT_HOOP) for _, r in dgrp.iterrows()]
            min_r = min(rim_d_seq)
            min_def_rim = min(min_def_rim, min_r)
            max_collapse = max(max_collapse, d0_rim - min_r)

            n_ids, n_ds = [], []
            for _, row in dgrp.iterrows():
                o_t = off_df[off_df["timestamp"] == float(row["timestamp"])]
                if o_t.empty:
                    continue
                dists = [
                    (str(orow["track_id"]), _dist((float(row["std_court_x"]), float(row["std_court_y"])), (float(orow["std_court_x"]), float(orow["std_court_y"]))))
                    for _, orow in o_t.iterrows()
                ]
                nid, nd = min(dists, key=lambda x: x[1])
                n_ids.append(nid)
                n_ds.append(nd)
            if n_ids:
                top_id = Counter(n_ids).most_common(1)[0][0]
                stab = n_ids.count(top_id) / float(len(n_ids))
                md = float(np.mean(n_ds))
                stabilities.append(stab)
                avg_dists.append(md)
                if stab >= 0.85 and md <= 6.2:
                    chaser_n += 1
                if stab < 0.60:
                    zone_n += 1

        if stabilities:
            feats["def_matchup_stability_mean"] = round(float(np.mean(stabilities)), 4)
            feats["def_matchup_stability_max"] = round(float(np.max(stabilities)), 4)
            feats["def_matchup_stability_min"] = round(float(np.min(stabilities)), 4)
            feats["def_matchup_dist_mean_ft"] = round(float(np.mean(avg_dists)), 3)
            feats["def_matchup_dist_min_ft"] = round(float(np.min(avg_dists)), 3)
        if spreads:
            feats["def_spatial_spread_mean_ft"] = round(float(np.mean(spreads)), 3)
        feats["def_max_paint_collapse_ft"] = round(max_collapse, 3)
        feats["def_min_rim_dist_ft"] = round(min_def_rim, 3)
        feats["def_box1_chaser_count"] = float(chaser_n)
        feats["def_zone_holder_count"] = float(zone_n)

    # 4. Ball & Events (Passes, Screens, Shots, Ball-Defense centroid shift correlation)
    if ball_frames:
        valid_ball = [b for b in ball_frames if b.get("std_court_x") is not None or b.get("estimated_court_x") is not None]
        feats["ball_known_ratio"] = round(len(valid_ball) / max(1, len(ball_frames)), 4)
        # Elbow hub hold frames
        elbow_holds = 0
        ball_ys, def_ys = [], []
        for b in valid_ball:
            bx = float(b.get("std_court_x") if b.get("std_court_x") is not None else b["estimated_court_x"])
            by = float(b.get("std_court_y") if b.get("std_court_y") is not None else b["estimated_court_y"])
            if min(_dist((bx, by), ELBOW_L), _dist((bx, by), ELBOW_R), _dist((bx, by), NAIL)) <= 6.0:
                elbow_holds += 1
            if not def_df.empty:
                ts = float(b["timestamp"])
                d_sub = def_df[(def_df["timestamp"] - ts).abs() <= 0.15]
                if not d_sub.empty:
                    ball_ys.append(by)
                    def_ys.append(float(d_sub["std_court_y"].mean()))
        feats["off_elbow_hold_frames"] = float(elbow_holds)
        if len(ball_ys) >= 5 and np.std(ball_ys) > 0.5 and np.std(def_ys) > 0.2:
            corr = float(np.corrcoef(ball_ys, def_ys)[0, 1])
            if math.isfinite(corr):
                feats["def_ball_shift_corr"] = round(corr, 4)

    pass_evs = [e for e in events if e.get("event_type") == "pass"]
    screen_evs = [e for e in events if e.get("event_type") == "screen"]
    shot_evs = [e for e in events if e.get("event_type") == "shot"]
    feats["pass_count"] = float(len(pass_evs))
    feats["shot_event_count"] = float(len(shot_evs))
    if pass_evs:
        pdists = [
            _dist((float(e["court_x"]), float(e["court_y"])), (float(e["end_court_x"]), float(e["end_court_y"])))
            for e in pass_evs
            if e.get("court_x") is not None and e.get("end_court_x") is not None
        ]
        if pdists:
            feats["pass_max_dist_ft"] = round(max(pdists), 3)
            feats["pass_min_dist_ft"] = round(min(pdists), 3)

    feats["screen_event_count"] = float(len(screen_evs))
    if screen_evs:
        sxs = [float(e["court_x"]) for e in screen_evs if e.get("court_x") is not None]
        sys_ = [float(e["court_y"]) for e in screen_evs if e.get("court_y") is not None]
        if sxs:
            feats["screen_mean_x"] = round(float(np.mean(sxs)), 3)
        if sys_:
            feats["screen_abs_y_from_center"] = round(float(np.mean([abs(y - 25.0) for y in sys_])), 3)
        # Estimate screener defender depth bias relative to screen x
        se0 = screen_evs[0]
        if se0.get("court_x") is not None and not def_df.empty:
            st0 = float(se0["start_time"])
            d_scr = def_df[(def_df["timestamp"] >= st0) & (def_df["timestamp"] <= st0 + 1.0)]
            if not d_scr.empty:
                # Deepest defender near paint/screen zone
                feats["screen_def_depth_bias_ft"] = round(float(d_scr["std_court_x"].quantile(0.75) - float(se0["court_x"])), 3)

    return feats


def _model_bundle_path() -> Path:
    return get_settings().models_dir / "local_tactical_ml.joblib"


def get_local_ml_status(db: Session) -> dict[str, Any]:
    """Report reviewed training sample counts per target and loaded local ML model metrics."""
    reviewed_poss = (
        db.query(Possession)
        .filter(
            Possession.is_replay == False,  # noqa: E712
            Possession.review_status.in_(["confirmed", "corrected"]),
        )
        .all()
    )
    pids = [p.id for p in reviewed_poss]
    tcs = (
        db.query(TacticalClassification)
        .filter(TacticalClassification.possession_id.in_(pids), TacticalClassification.is_active == True)  # noqa: E712
        .all()
        if pids
        else []
    )
    label_distributions: dict[str, dict[str, int]] = {t: {} for t in TARGETS}
    for tc in tcs:
        for tgt in TARGETS:
            val = getattr(tc, tgt, None)
            if val and val != "Unknown":
                label_distributions[tgt][val] = label_distributions[tgt].get(val, 0) + 1

    bundle_path = _model_bundle_path()
    trained_info: dict[str, Any] | None = None
    if bundle_path.exists():
        try:
            bundle = joblib.load(bundle_path)
            trained_info = {
                "version": bundle.get("version"),
                "trained_at": bundle.get("trained_at"),
                "feature_count": len(bundle.get("feature_names", [])),
                "tasks": bundle.get("metrics", {}),
            }
        except Exception:
            trained_info = None

    ready_targets = [
        tgt for tgt, dist in label_distributions.items()
        if sum(dist.values()) >= MIN_SAMPLES_PER_TARGET and len([k for k, v in dist.items() if v >= 2]) >= 2
    ]

    return {
        "engine": "Local Spatiotemporal Feature Extractor + Scikit-Learn Ensemble (BSD-3-Clause, $0)",
        "reviewed_possessions_count": len(reviewed_poss),
        "min_samples_per_target": MIN_SAMPLES_PER_TARGET,
        "min_samples_for_calibration": MIN_SAMPLES_FOR_CALIBRATION,
        "label_distributions": label_distributions,
        "ready_to_train_targets": ready_targets,
        "trained_model": trained_info,
    }


def _collect_features_for_possession(db: Session, poss: Possession) -> dict[str, float]:
    tracks = db.query(PlayerTrack).filter(PlayerTrack.possession_id == poss.id, PlayerTrack.is_deleted == False).all()  # noqa: E712
    track_meta = {tr.id: {"team_side": tr.team_side} for tr in tracks}
    df = load_tracks_parquet(Path(poss.tracking_parquet_path)) if poss.tracking_parquet_path else pd.DataFrame()
    balls = db.query(BallTrack).filter(BallTrack.possession_id == poss.id).all()
    ball_dicts = [
        {
            "timestamp": b.timestamp,
            "estimated_court_x": b.estimated_court_x,
            "estimated_court_y": b.estimated_court_y,
            "std_court_x": (94.0 - b.estimated_court_x) if (poss.offensive_direction == "left" and b.estimated_court_x is not None) else b.estimated_court_x,
            "std_court_y": (50.0 - b.estimated_court_y) if (poss.offensive_direction == "left" and b.estimated_court_y is not None) else b.estimated_court_y,
        }
        for b in balls
    ]
    evs = db.query(PossessionEvent).filter(PossessionEvent.possession_id == poss.id).all()
    ev_dicts = [
        {
            "event_type": e.event_type,
            "start_time": e.start_time,
            "end_time": e.end_time,
            "court_x": e.court_x,
            "court_y": e.court_y,
            "end_court_x": e.end_court_x,
            "end_court_y": e.end_court_y,
        }
        for e in evs
    ]
    return extract_possession_features(
        df,
        track_meta,
        ball_dicts,
        ev_dicts,
        start_time=poss.start_time,
        end_time=poss.end_time,
    )


def train_local_tactical_models(db: Session) -> dict[str, Any]:
    """Train local scikit-learn ensemble classifiers (+ probability calibration when N >= 24)
    strictly on Human-in-the-Loop reviewed possessions.
    """
    reviewed_poss = (
        db.query(Possession)
        .filter(
            Possession.is_replay == False,  # noqa: E712
            Possession.review_status.in_(["confirmed", "corrected"]),
        )
        .all()
    )
    if len(reviewed_poss) < MIN_SAMPLES_PER_TARGET:
        return {
            "trained": False,
            "message": f"当前仅有 {len(reviewed_poss)} 条人工审核回合，至少需要 {MIN_SAMPLES_PER_TARGET} 条（且至少包含 2 个不同标签、每类 ≥2 条）才能进行有意义的本地交叉验证训练。",
            "reviewed_count": len(reviewed_poss),
            "tasks": {},
        }

    rows_X: list[dict[str, float]] = []
    rows_y: list[dict[str, str | None]] = []

    for poss in reviewed_poss:
        tc = (
            db.query(TacticalClassification)
            .filter(TacticalClassification.possession_id == poss.id, TacticalClassification.is_active == True)  # noqa: E712
            .first()
        )
        if not tc:
            continue
        fdict = _collect_features_for_possession(db, poss)
        rows_X.append(fdict)
        rows_y.append({tgt: getattr(tc, tgt, None) for tgt in TARGETS})

    if len(rows_X) < MIN_SAMPLES_PER_TARGET:
        return {
            "trained": False,
            "message": f"有效特征样本不足 ({len(rows_X)}/{MIN_SAMPLES_PER_TARGET})。",
            "reviewed_count": len(rows_X),
            "tasks": {},
        }

    feature_names = sorted(rows_X[0].keys())
    X_all = np.array([[r.get(fn, 0.0) for fn in feature_names] for r in rows_X], dtype=np.float64)

    models: dict[str, Any] = {}
    metrics: dict[str, Any] = {}

    for tgt in TARGETS:
        valid_idxs = [i for i, y in enumerate(rows_y) if y.get(tgt) and y.get(tgt) != "Unknown"]
        y_vals = [str(rows_y[i][tgt]) for i in valid_idxs]
        counts = Counter(y_vals)
        # Keep only classes with >= 2 samples for stratified CV
        eligible_classes = {c for c, n in counts.items() if n >= 2}
        filt_idxs = [i for i in valid_idxs if str(rows_y[i][tgt]) in eligible_classes]
        if len(filt_idxs) < MIN_SAMPLES_PER_TARGET or len(eligible_classes) < 2:
            metrics[tgt] = {
                "trained": False,
                "reason": f"Need >= {MIN_SAMPLES_PER_TARGET} samples across >= 2 classes with >= 2 examples each (current: {dict(counts)}).",
            }
            continue

        X_t = X_all[filt_idxs]
        y_t = np.array([str(rows_y[i][tgt]) for i in filt_idxs])
        min_cls = min(Counter(y_t).values())
        n_splits = max(2, min(5, min_cls))

        base_clf = ExtraTreesClassifier(
            n_estimators=160,
            max_depth=8,
            min_samples_leaf=1,
            class_weight="balanced",
            random_state=42,
        )
        skf = StratifiedKFold(n_splits=n_splits, shuffle=True, random_state=42)
        cv_preds = cross_val_predict(base_clf, X_t, y_t, cv=skf)
        macro_f1 = float(f1_score(y_t, cv_preds, average="macro", zero_division=0))
        acc = float(accuracy_score(y_t, cv_preds))

        # Fit final model (apply Platt calibration only when enough samples per class exist)
        calibrated = False
        if len(filt_idxs) >= MIN_SAMPLES_FOR_CALIBRATION and min_cls >= 3:
            final_model: Any = CalibratedClassifierCV(base_clf, method="sigmoid", cv=min(3, min_cls))
            final_model.fit(X_t, y_t)
            calibrated = True
        else:
            final_model = base_clf
            final_model.fit(X_t, y_t)

        # Top feature importances for interpretability
        importances = {}
        if hasattr(final_model, "feature_importances_"):
            imp_pairs = sorted(zip(feature_names, final_model.feature_importances_), key=lambda kv: -kv[1])[:8]
            importances = {k: round(float(v), 4) for k, v in imp_pairs}

        models[tgt] = final_model
        metrics[tgt] = {
            "trained": True,
            "n_samples": len(filt_idxs),
            "classes": sorted(eligible_classes),
            "cv_folds": n_splits,
            "cv_macro_f1": round(macro_f1, 4),
            "cv_accuracy": round(acc, 4),
            "confidence_calibrated": calibrated,
            "top_features": importances,
        }

    if not models:
        return {
            "trained": False,
            "message": "各目标分类的已审核类别数量暂不足（每个目标需至少 2 个类别且每类 ≥2 条审核样本）。",
            "reviewed_count": len(rows_X),
            "tasks": metrics,
        }

    version_str = f"local-ml-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}"
    bundle = {
        "version": version_str,
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "feature_names": feature_names,
        "models": models,
        "metrics": metrics,
    }
    bundle_path = _model_bundle_path()
    bundle_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(bundle, bundle_path)

    register_model_version(
        db,
        component="local_tactical_ml",
        name="Hoopedia-Spatiotemporal-ExtraTrees",
        version=version_str,
        license_name="BSD-3-Clause (scikit-learn) / Project MIT",
        weights_path=bundle_path,
        config={"tasks": metrics},
    )

    return {
        "trained": True,
        "version": version_str,
        "trained_targets": list(models.keys()),
        "tasks": metrics,
        "message": f"本地时空战术模型训练完成（{len(models)} 个目标，版本 {version_str}）。",
    }


def predict_local_tactical_ml(features: dict[str, float]) -> dict[str, Any] | None:
    """Run millisecond local ML inference on a possession's spatiotemporal features if a trained bundle exists."""
    bundle_path = _model_bundle_path()
    if not bundle_path.exists():
        return None
    try:
        bundle = joblib.load(bundle_path)
    except Exception:
        return None

    feature_names: list[str] = bundle.get("feature_names", [])
    models: dict[str, Any] = bundle.get("models", {})
    metrics: dict[str, Any] = bundle.get("metrics", {})
    if not feature_names or not models:
        return None

    X = np.array([[float(features.get(fn, 0.0)) for fn in feature_names]], dtype=np.float64)
    predictions: dict[str, Any] = {}
    for tgt, mdl in models.items():
        probs = mdl.predict_proba(X)[0]
        classes = list(mdl.classes_)
        order = np.argsort(probs)[::-1]
        top_idx = int(order[0])
        predictions[tgt] = {
            "label": str(classes[top_idx]),
            "probability": round(float(probs[top_idx]), 4),
            "calibrated": bool(metrics.get(tgt, {}).get("confidence_calibrated", False)),
            "cv_macro_f1": metrics.get(tgt, {}).get("cv_macro_f1"),
            "top_3": [
                {"label": str(classes[int(i)]), "probability": round(float(probs[int(i)]), 4)}
                for i in order[:3]
            ],
        }

    return {
        "model_version": bundle.get("version"),
        "trained_at": bundle.get("trained_at"),
        "predictions": predictions,
    }
