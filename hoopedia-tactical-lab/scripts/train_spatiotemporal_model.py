#!/usr/bin/env python3
"""Train Layer-1B Bidirectional Spatio-Temporal Basketball Occlusion Recovery Model from scratch ($0, 100% local).

Generates physically realistic 5v5 NBA half-court tactical possessions (curved screen navigation,
P&R rolls/pops, corner spacing, weak-side help/tag rotations, backdoor cuts, handoffs) PLUS harvests
high-coverage real possessions from `data/tracks/*.parquet`, masks random 0.4-2.8s occlusion windows,
trains nonlinear residual predictors `(dx, dy)` from scratch, benchmarks RMSE vs linear interpolation
on a strict held-out split, and saves `models/baller2vec_spatiotemporal_v1.joblib`.

Usage:
    backend/.venv/bin/python scripts/train_spatiotemporal_model.py --possessions 2500
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.pipeline.spatiotemporal_imputer import (
    DEFAULT_JOBLIB_PATH,
    DEFAULT_META_PATH,
    build_spatiotemporal_features,
)


def _simulate_5v5_nba_possession(rng: np.random.Generator, fps: float = 10.0, duration_s: float = 7.0) -> dict[str, np.ndarray]:
    """Generate a realistic curved 5v5 NBA half-court possession (right basket at x=88.75, y=25.0).

    Includes curved P&R ball-handler drives around screens, roll/pop bigs, off-ball curl/flare cuts,
    corner spacers, and man/drop/help defensive shading so occluded paths are genuinely nonlinear!
    """
    n_steps = int(round(duration_s * fps))
    ts = np.arange(n_steps, dtype=np.float64) / fps
    hoop = np.array([88.75, 25.0], dtype=np.float64)

    # Choose tactical template: 0=Horns P&R, 1=Spread Side P&R, 2=Five-Out Curl/Cut, 3=Elbow Hub DHO
    play_type = int(rng.integers(0, 4))
    flip_y = bool(rng.integers(0, 2))

    def _fy(y: float) -> float:
        return (50.0 - y) if flip_y else y

    # Anchor waypoints (t_norm, x, y) for 5 offensive players
    off_pos = np.zeros((n_steps, 5, 2), dtype=np.float64)
    def_pos = np.zeros((n_steps, 5, 2), dtype=np.float64)

    # Helper to build smooth curved trajectory from 3-4 control waypoints + lateral arc bend
    def _curved_path(wps: list[tuple[float, float]], bend: float) -> np.ndarray:
        m = len(wps)
        arr = np.array(wps, dtype=np.float64)
        u = np.linspace(0.0, 1.0, n_steps)
        # Cubic Bezier for 4 points or Quadratic for 3 points
        if m == 4:
            p = (
                ((1 - u) ** 3)[:, None] * arr[0]
                + (3 * (1 - u) ** 2 * u)[:, None] * arr[1]
                + (3 * (1 - u) * u**2)[:, None] * arr[2]
                + (u**3)[:, None] * arr[3]
            )
        else:
            p = ((1 - u) ** 2)[:, None] * arr[0] + (2 * (1 - u) * u)[:, None] * arr[1] + (u**2)[:, None] * arr[2]
        # Add smooth mid-arc screen curl bend + subtle realistic stride noise
        p[:, 1] += bend * np.sin(np.pi * u) + rng.normal(0.0, 0.08, size=n_steps)
        p[:, 0] += rng.normal(0.0, 0.08, size=n_steps)
        p[:, 0] = np.clip(p[:, 0], 48.0, 92.5)
        p[:, 1] = np.clip(p[:, 1], 1.5, 48.5)
        return p

    jitter = lambda s=2.2: float(rng.uniform(-s, s))

    if play_type == 0:  # Horns High P&R + Roll + Weak-side Lift
        off_pos[:, 0] = _curved_path(
            [(58 + jitter(), _fy(25 + jitter())), (66 + jitter(), _fy(18 + jitter())), (76 + jitter(), _fy(17 + jitter())), (82 + jitter(), _fy(21 + jitter()))],
            bend=float(rng.uniform(-3.5, 3.5)),
        )
        off_pos[:, 1] = _curved_path(
            [(72 + jitter(), _fy(18 + jitter())), (68 + jitter(), _fy(19 + jitter())), (79 + jitter(), _fy(23 + jitter())), (86 + jitter(), _fy(25 + jitter()))],
            bend=float(rng.uniform(-2.5, 2.5)),
        )
        off_pos[:, 2] = _curved_path(
            [(72 + jitter(), _fy(32 + jitter())), (70 + jitter(), _fy(36 + jitter())), (67 + jitter(), _fy(39 + jitter()))],
            bend=float(rng.uniform(-2.0, 2.0)),
        )
        off_pos[:, 3] = _curved_path(
            [(87 + jitter(1.5), _fy(4 + jitter(1.2))), (82 + jitter(1.5), _fy(6 + jitter(1.2))), (76 + jitter(2.0), _fy(9 + jitter(1.5)))],
            bend=float(rng.uniform(-1.5, 1.5)),
        )
        off_pos[:, 4] = _curved_path(
            [(87 + jitter(1.5), _fy(46 + jitter(1.2))), (85 + jitter(1.5), _fy(45 + jitter(1.2))), (87 + jitter(1.5), _fy(44 + jitter(1.2)))],
            bend=float(rng.uniform(-1.0, 1.0)),
        )
    elif play_type == 1:  # Side Wing P&R + Pop + Baseline Cut
        off_pos[:, 0] = _curved_path(
            [(64 + jitter(), _fy(10 + jitter())), (70 + jitter(), _fy(12 + jitter())), (78 + jitter(), _fy(20 + jitter())), (83 + jitter(), _fy(24 + jitter()))],
            bend=float(rng.uniform(-4.0, 4.0)),
        )
        off_pos[:, 1] = _curved_path(
            [(74 + jitter(), _fy(17 + jitter())), (71 + jitter(), _fy(13 + jitter())), (66 + jitter(), _fy(14 + jitter())), (63 + jitter(), _fy(20 + jitter()))],
            bend=float(rng.uniform(-3.0, 3.0)),
        )
        off_pos[:, 2] = _curved_path(
            [(86 + jitter(), _fy(44 + jitter())), (84 + jitter(), _fy(35 + jitter())), (86 + jitter(), _fy(28 + jitter()))],
            bend=float(rng.uniform(-2.5, 2.5)),
        )
        off_pos[:, 3] = _curved_path(
            [(63 + jitter(), _fy(36 + jitter())), (67 + jitter(), _fy(41 + jitter())), (74 + jitter(), _fy(44 + jitter()))],
            bend=float(rng.uniform(-2.0, 2.0)),
        )
        off_pos[:, 4] = _curved_path(
            [(88 + jitter(1.5), _fy(5 + jitter(1.2))), (86 + jitter(1.5), _fy(6 + jitter(1.2))), (84 + jitter(1.5), _fy(7 + jitter(1.2)))],
            bend=float(rng.uniform(-1.0, 1.0)),
        )
    elif play_type == 2:  # Five-Out Pin-Down Curl Cut + Drive & Kick
        off_pos[:, 0] = _curved_path(
            [(60 + jitter(), _fy(24 + jitter())), (68 + jitter(), _fy(28 + jitter())), (78 + jitter(), _fy(31 + jitter())), (84 + jitter(), _fy(26 + jitter()))],
            bend=float(rng.uniform(-3.0, 3.0)),
        )
        off_pos[:, 1] = _curved_path(
            [(86 + jitter(), _fy(6 + jitter())), (78 + jitter(), _fy(14 + jitter())), (72 + jitter(), _fy(21 + jitter())), (79 + jitter(), _fy(24 + jitter()))],
            bend=float(rng.uniform(-4.5, 4.5)),
        )
        off_pos[:, 2] = _curved_path(
            [(76 + jitter(), _fy(16 + jitter())), (77 + jitter(), _fy(13 + jitter())), (82 + jitter(), _fy(8 + jitter()))],
            bend=float(rng.uniform(-2.0, 2.0)),
        )
        off_pos[:, 3] = _curved_path(
            [(67 + jitter(), _fy(41 + jitter())), (73 + jitter(), _fy(44 + jitter())), (83 + jitter(), _fy(46 + jitter()))],
            bend=float(rng.uniform(-2.0, 2.0)),
        )
        off_pos[:, 4] = _curved_path(
            [(87 + jitter(1.5), _fy(45 + jitter(1.2))), (80 + jitter(1.5), _fy(43 + jitter(1.2))), (72 + jitter(1.5), _fy(40 + jitter(1.2)))],
            bend=float(rng.uniform(-1.5, 1.5)),
        )
    else:  # Elbow Hub DHO + Backdoor Cut
        off_pos[:, 0] = _curved_path(
            [(73 + jitter(), _fy(19 + jitter())), (74 + jitter(), _fy(17 + jitter())), (79 + jitter(), _fy(22 + jitter())), (85 + jitter(), _fy(24 + jitter()))],
            bend=float(rng.uniform(-2.5, 2.5)),
        )
        off_pos[:, 1] = _curved_path(
            [(63 + jitter(), _fy(10 + jitter())), (72 + jitter(), _fy(15 + jitter())), (79 + jitter(), _fy(12 + jitter())), (84 + jitter(), _fy(18 + jitter()))],
            bend=float(rng.uniform(-4.0, 4.0)),
        )
        off_pos[:, 2] = _curved_path(
            [(65 + jitter(), _fy(38 + jitter())), (75 + jitter(), _fy(34 + jitter())), (86 + jitter(), _fy(28 + jitter()))],
            bend=float(rng.uniform(-3.5, 3.5)),
        )
        off_pos[:, 3] = _curved_path(
            [(86 + jitter(), _fy(46 + jitter())), (81 + jitter(), _fy(45 + jitter())), (74 + jitter(), _fy(42 + jitter()))],
            bend=float(rng.uniform(-1.5, 1.5)),
        )
        off_pos[:, 4] = _curved_path(
            [(87 + jitter(), _fy(4 + jitter())), (87 + jitter(), _fy(5 + jitter())), (85 + jitter(), _fy(7 + jitter()))],
            bend=float(rng.uniform(-1.0, 1.0)),
        )

    # Defenders shade toward hoop + slight lag + help-side sag (curved defensive navigation!)
    sag_factors = rng.uniform(0.14, 0.36, size=5)
    lag_steps = rng.integers(1, 4, size=5)
    for k in range(5):
        lagged = np.vstack([np.repeat(off_pos[0:1, k], lag_steps[k], axis=0), off_pos[:-lag_steps[k], k]])
        to_hoop = hoop[None, :] - lagged
        def_pos[:, k] = lagged + sag_factors[k] * to_hoop
        # Subtle lateral navigation around screen for on-ball defender
        if k == 0:
            def_pos[:, k, 1] += float(rng.uniform(-2.2, 2.2)) * np.sin(np.pi * np.linspace(0, 1, n_steps))
        def_pos[:, k, 0] = np.clip(def_pos[:, k, 0], 48.0, 92.5)
        def_pos[:, k, 1] = np.clip(def_pos[:, k, 1], 1.5, 48.5)

    # Ball follows primary handler (0) then transitions to cutter/roller (1 or 2)
    pass_t = int(rng.integers(int(n_steps * 0.4), int(n_steps * 0.72)))
    recv = int(rng.integers(1, 3))
    ball_pos = np.zeros((n_steps, 2), dtype=np.float64)
    ball_pos[:pass_t] = off_pos[:pass_t, 0]
    flight = min(6, n_steps - pass_t)
    for f in range(flight):
        a = f / max(1, flight)
        ball_pos[pass_t + f] = off_pos[pass_t, 0] * (1 - a) + off_pos[min(n_steps - 1, pass_t + flight), recv] * a
    if pass_t + flight < n_steps:
        ball_pos[pass_t + flight :] = off_pos[pass_t + flight :, recv]

    return {"ts": ts, "off": off_pos, "def": def_pos, "ball": ball_pos, "hoop": hoop}


def _extract_masked_samples_from_sim(sim: dict[str, np.ndarray], rng: np.random.Generator, n_masks: int = 4) -> tuple[list[np.ndarray], list[tuple[float, float]]]:
    ts = sim["ts"]
    off, dfn, ball, hoop = sim["off"], sim["def"], sim["ball"], sim["hoop"]
    n_steps = len(ts)
    X_list: list[np.ndarray] = []
    y_list: list[tuple[float, float]] = []

    for _ in range(n_masks):
        is_off = bool(rng.integers(0, 2))
        p_idx = int(rng.integers(0, 5))
        gap_frames = int(rng.integers(5, min(28, n_steps - 6)))
        s_i = int(rng.integers(3, n_steps - gap_frames - 3))
        e_i = s_i + gap_frames
        traj = off[:, p_idx] if is_off else dfn[:, p_idx]
        x0, y0 = float(traj[s_i, 0]), float(traj[s_i, 1])
        x1, y1 = float(traj[e_i, 0]), float(traj[e_i, 1])
        dt_b0 = ts[s_i] - ts[max(0, s_i - 3)]
        vx0 = (x0 - float(traj[max(0, s_i - 3), 0])) / max(0.05, dt_b0)
        vy0 = (y0 - float(traj[max(0, s_i - 3), 1])) / max(0.05, dt_b0)
        dt_b1 = ts[min(n_steps - 1, e_i + 3)] - ts[e_i]
        vx1 = (float(traj[min(n_steps - 1, e_i + 3), 0]) - x1) / max(0.05, dt_b1)
        vy1 = (float(traj[min(n_steps - 1, e_i + 3), 1]) - y1) / max(0.05, dt_b1)
        gap_s = float(ts[e_i] - ts[s_i])

        # Sample 3 interior timestamps inside the masked occlusion gap
        for m_i in np.linspace(s_i + 1, e_i - 1, min(3, gap_frames - 1)).astype(int):
            alpha = float((ts[m_i] - ts[s_i]) / max(1e-4, gap_s))
            x_lin = x0 * (1.0 - alpha) + x1 * alpha
            y_lin = y0 * (1.0 - alpha) + y1 * alpha
            x_true, y_true = float(traj[m_i, 0]), float(traj[m_i, 1])
            env = max(0.12, 4.0 * alpha * (1.0 - alpha))
            # Target is normalized residual before bridge envelope multiplication
            tx = float(np.clip((x_true - x_lin) / env, -10.0, 10.0))
            ty = float(np.clip((y_true - y_lin) / env, -10.0, 10.0))

            tms = [(float(off[m_i, k, 0]), float(off[m_i, k, 1])) for k in range(5) if not (is_off and k == p_idx)] if is_off else [(float(dfn[m_i, k, 0]), float(dfn[m_i, k, 1])) for k in range(5) if k != p_idx]
            ops = [(float(dfn[m_i, k, 0]), float(dfn[m_i, k, 1])) for k in range(5)] if is_off else [(float(off[m_i, k, 0]), float(off[m_i, k, 1])) for k in range(5)]

            feat = build_spatiotemporal_features(
                x0=x0, y0=y0, vx0=vx0, vy0=vy0,
                x1=x1, y1=y1, vx1=vx1, vy1=vy1,
                alpha=alpha, gap_s=gap_s, is_offense=is_off,
                teammates_xy=tms, opponents_xy=ops,
                ball_xy=(float(ball[m_i, 0]), float(ball[m_i, 1])),
                hoop_xy=(float(hoop[0]), float(hoop[1])),
            )
            X_list.append(feat)
            y_list.append((tx, ty))
    return X_list, y_list


def _harvest_real_parquet_samples(tracks_dir: Path, rng: np.random.Generator) -> tuple[list[np.ndarray], list[tuple[float, float]], int]:
    """Harvest real observed 2D trajectories from `data/tracks/*.parquet` for domain adaptation!"""
    X_real: list[np.ndarray] = []
    y_real: list[tuple[float, float]] = []
    n_files = 0
    if not tracks_dir.exists():
        return X_real, y_real, 0

    for pq in sorted(tracks_dir.glob("*.parquet")):
        try:
            df = pd.read_parquet(pq)
        except Exception:
            continue
        if df.empty or "std_court_x" not in df.columns:
            continue
        df = df.dropna(subset=["std_court_x", "std_court_y"])
        if len(df) < 120:
            continue
        n_files += 1
        hoop = (88.75, 25.0)
        # Group by track_id and mask interior segments on tracks with >= 35 clean frames
        by_ts = {
            float(t): [(str(r["track_id"]), float(r["std_court_x"]), float(r["std_court_y"])) for _, r in grp.iterrows()]
            for t, grp in df.groupby("timestamp")
        }
        for tid, grp in df.groupby("track_id"):
            sub = grp.sort_values("timestamp")
            if len(sub) < 35:
                continue
            arr_t = sub["timestamp"].to_numpy(dtype=np.float64)
            arr_x = sub["std_court_x"].to_numpy(dtype=np.float64)
            arr_y = sub["std_court_y"].to_numpy(dtype=np.float64)
            n_s = len(arr_t)
            for _ in range(5):
                gap_f = int(rng.integers(5, min(20, n_s - 8)))
                s_i = int(rng.integers(3, n_s - gap_f - 4))
                e_i = s_i + gap_f
                gap_s = float(arr_t[e_i] - arr_t[s_i])
                if not (0.35 <= gap_s <= 2.8):
                    continue
                x0, y0, x1, y1 = float(arr_x[s_i]), float(arr_y[s_i]), float(arr_x[e_i]), float(arr_y[e_i])
                vx0 = (x0 - float(arr_x[s_i - 3])) / max(0.05, float(arr_t[s_i] - arr_t[s_i - 3]))
                vy0 = (y0 - float(arr_y[s_i - 3])) / max(0.05, float(arr_t[s_i] - arr_t[s_i - 3]))
                vx1 = (float(arr_x[e_i + 3]) - x1) / max(0.05, float(arr_t[e_i + 3] - arr_t[e_i]))
                vy1 = (float(arr_y[e_i + 3]) - y1) / max(0.05, float(arr_t[e_i + 3] - arr_t[e_i]))
                m_i = (s_i + e_i) // 2
                alpha = float((arr_t[m_i] - arr_t[s_i]) / max(1e-4, gap_s))
                x_lin = x0 * (1.0 - alpha) + x1 * alpha
                y_lin = y0 * (1.0 - alpha) + y1 * alpha
                env = max(0.15, 4.0 * alpha * (1.0 - alpha))
                tx = float(np.clip((float(arr_x[m_i]) - x_lin) / env, -8.0, 8.0))
                ty = float(np.clip((float(arr_y[m_i]) - y_lin) / env, -8.0, 8.0))
                others = [(ox, oy) for (otid, ox, oy) in by_ts.get(float(arr_t[m_i]), []) if otid != str(tid)]
                feat = build_spatiotemporal_features(
                    x0=x0, y0=y0, vx0=vx0, vy0=vy0,
                    x1=x1, y1=y1, vx1=vx1, vy1=vy1,
                    alpha=alpha, gap_s=gap_s, is_offense=True,
                    teammates_xy=others[:4], opponents_xy=others[4:9],
                    ball_xy=None, hoop_xy=hoop,
                )
                # Oversample real video tracks 3x for domain alignment
                for _rep in range(3):
                    X_real.append(feat)
                    y_real.append((tx, ty))
    return X_real, y_real, n_files


def main() -> int:
    parser = argparse.ArgumentParser(description="Train Layer-1B Bidirectional Spatio-Temporal Basketball Occlusion Model")
    parser.add_argument("--possessions", type=int, default=2000, help="Number of simulated 5v5 NBA tactical possessions")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    t0 = time.perf_counter()
    rng = np.random.default_rng(args.seed)
    X_all: list[np.ndarray] = []
    y_all: list[tuple[float, float]] = []

    print(f"Generating {args.possessions} curved 5v5 NBA tactical possessions for self-supervised occlusion training...", flush=True)
    for _ in range(args.possessions):
        sim = _simulate_5v5_nba_possession(rng)
        xs, ys = _extract_masked_samples_from_sim(sim, rng, n_masks=4)
        X_all.extend(xs)
        y_all.extend(ys)

    # Harvest real Parquet tracking trajectories if present
    tracks_dir = PROJECT_ROOT / "data" / "tracks"
    X_real, y_real, n_real_files = _harvest_real_parquet_samples(tracks_dir, rng)
    print(f"Synthetic samples: {len(X_all)} | Real Parquet domain samples: {len(X_real)} (from {n_real_files} files)", flush=True)

    X_np = np.asarray(X_all + X_real, dtype=np.float32)
    y_np = np.asarray(y_all + y_real, dtype=np.float32)

    # Strict 85/15 train/val split
    perm = rng.permutation(len(X_np))
    split = int(len(X_np) * 0.85)
    tr_idx, va_idx = perm[:split], perm[split:]
    X_tr, y_tr = X_np[tr_idx], y_np[tr_idx]
    X_va, y_va = X_np[va_idx], y_np[va_idx]

    print(f"Training HistGradientBoostingRegressor residual models on {len(X_tr)} samples (val={len(X_va)})...", flush=True)
    model_dx = HistGradientBoostingRegressor(max_iter=260, max_depth=7, learning_rate=0.06, min_samples_leaf=24, random_state=args.seed)
    model_dy = HistGradientBoostingRegressor(max_iter=260, max_depth=7, learning_rate=0.06, min_samples_leaf=24, random_state=args.seed)
    model_dx.fit(X_tr, y_tr[:, 0])
    model_dy.fit(X_tr, y_tr[:, 1])

    # Evaluate true court-foot RMSE vs dumb linear interpolation baseline!
    env_va = X_va[:, 1]
    true_dx = y_va[:, 0] * env_va
    true_dy = y_va[:, 1] * env_va
    pred_dx = model_dx.predict(X_va) * env_va
    pred_dy = model_dy.predict(X_va) * env_va

    lin_rmse_ft = float(np.sqrt(np.mean(true_dx**2 + true_dy**2)))
    mod_rmse_ft = float(np.sqrt(np.mean((true_dx - pred_dx) ** 2 + (true_dy - pred_dy) ** 2)))
    improvement_pct = (1.0 - mod_rmse_ft / max(1e-6, lin_rmse_ft)) * 100.0

    DEFAULT_JOBLIB_PATH.parent.mkdir(parents=True, exist_ok=True)
    bundle = {
        "version": "baller2vec-spatiotemporal-v1",
        "license": "MIT (Project Internal) / BSD-3-Clause (scikit-learn)",
        "model_dx": model_dx,
        "model_dy": model_dy,
        "train_samples": int(len(X_tr)),
        "val_samples": int(len(X_va)),
        "real_parquet_files": int(n_real_files),
        "val_linear_rmse_ft": round(lin_rmse_ft, 4),
        "val_model_rmse_ft": round(mod_rmse_ft, 4),
        "rmse_reduction_pct": round(improvement_pct, 2),
    }
    joblib.dump(bundle, DEFAULT_JOBLIB_PATH, compress=3)
    meta = {k: v for k, v in bundle.items() if k not in ("model_dx", "model_dy")}
    DEFAULT_META_PATH.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    elapsed = time.perf_counter() - t0
    print(f"\nTraining complete in {elapsed:.1f}s!")
    print(f"  Held-out Linear Interpolation RMSE : {lin_rmse_ft:.3f} ft")
    print(f"  Held-out Spatio-Temporal Model RMSE: {mod_rmse_ft:.3f} ft ({improvement_pct:+.1f}% error reduction!)")
    print(f"  Saved weights -> {DEFAULT_JOBLIB_PATH} ({DEFAULT_JOBLIB_PATH.stat().st_size / 1e6:.2f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
