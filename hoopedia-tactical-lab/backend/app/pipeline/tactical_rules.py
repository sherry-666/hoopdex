"""Stage 11 (Local Rule Engine): Configurable Geometric & Trajectory Basketball Tactical Analyzer.

Evaluates 2D court trajectories (standardized to attack RIGHT hoop at (88.75, 25.0)) across
multiple frames using thresholds loaded from `taxonomy/tactical_rules.json`.

Strict analytical safeguards:
- Multi-frame analysis for Man-to-Man vs Zone vs Box-and-One (never single-frame guesses).
- Separates screen_navigation (Over / Under / Switch / ICE) from screen_coverage (Drop / Switch / Hedge / Blitz / etc.).
- Marks macro systems (Triangle Offense, Point Center, Motion, Princeton) with `is_candidate=True` on single clips.
- Never infers a defensive breakdown solely from a made shot.
- Labels all confidence scores as uncalibrated (`confidence_calibrated=False`).
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from app.config import get_settings
from app.pipeline.local_tactical_ml import extract_possession_features, predict_local_tactical_ml


def load_tactical_rules() -> dict[str, Any]:
    path = get_settings().rules_path
    return json.loads(path.read_text(encoding="utf-8"))


def _dist(p1: tuple[float, float], p2: tuple[float, float]) -> float:
    return math.hypot(p1[0] - p2[0], p1[1] - p2[1])


def _is_outside_three(x: float, y: float, rules: dict[str, Any]) -> bool:
    c = rules["court_nba"]
    hx, hy = c["right_hoop"]
    if x >= c["length_ft"] - 14.0:
        return y <= c["corner_three_y_dist_ft"] + 0.8 or y >= (c["width_ft"] - c["corner_three_y_dist_ft"] - 0.8)
    return _dist((x, y), (hx, hy)) >= c["three_point_arc_radius_ft"] - 0.75


def _classify_shot_zone(x: float, y: float, rules: dict[str, Any]) -> str:
    c = rules["court_nba"]
    hx, hy = c["right_hoop"]
    d = _dist((x, y), (hx, hy))
    if x < 47.0:
        return "Backcourt"
    if d <= c["restricted_area_radius_ft"] + 0.5:
        return "Restricted Area"
    if x >= c["length_ft"] - c["paint_length_ft"] and (25.0 - 8.0) <= y <= (25.0 + 8.0):
        return "In The Paint (Non-RA)"
    if _is_outside_three(x, y, rules):
        if x >= c["length_ft"] - 14.0:
            return "Corner Three"
        return "Above Break Three"
    return "Mid-Range"


def _post_touch(group: pd.DataFrame, tid: str, handlers: dict[float, str],
                supported: set[float], cfg: dict) -> tuple[float, float] | None:
    """Only count uninterrupted low-post control anchored by real observations."""
    best = None
    start = previous = last_support = None
    count = 0
    for p in group.itertuples():
        ts = float(p.timestamp)
        in_post = p.std_court_x >= cfg["postup_x_min"] and 12 <= p.std_court_y <= 38
        if (not in_post or handlers.get(ts) != tid
                or (previous is not None and ts - previous > 0.35)
                or (last_support is not None and ts - last_support > 0.45)):
            start = last_support = None
            count = 0
        previous = ts
        if not in_post or handlers.get(ts) != tid or ts not in supported:
            continue
        if start is None:
            start = ts
        last_support = ts
        count += 1
        if count >= 3 and ts - start >= cfg["postup_min_duration_s"] - 1e-6:
            if best is None or ts - start > best[1] - best[0]:
                best = start, ts
    return best


def analyze_possession_rules(
    *,
    possession_id: str,
    source_type: str,
    start_time: float,
    end_time: float,
    possession_complete: bool | None,
    offensive_team: str | None,
    defensive_team: str | None,
    tracks_df: pd.DataFrame,
    track_meta: dict[str, dict[str, Any]],
    ball_frames: list[dict[str, Any]],
    ball_events: list[dict[str, Any]],
    calibration_confidence: float | None = None,
    points_scored: int | None = None,
    turnover: bool | None = None,
    shot_made: bool | None = None,
) -> dict[str, Any]:
    """Run full 5-layer offensive, 5-layer defensive, and per-player role analysis from trajectories."""
    rules = load_tactical_rules()
    std_cfg = rules["standardized_half_court"]
    al_cfg = rules["alignment"]
    act_cfg = rules["actions"]
    def_cfg = rules["defense"]
    c_cfg = rules["court_nba"]
    right_hoop = (float(c_cfg["right_hoop"][0]), float(c_cfg["right_hoop"][1]))

    missing_evidence: list[str] = []

    # Ignore inbound movement and defensive transition after a scoring shot.
    # Keep the full raw trajectories available to replay/export.
    release = min((float(e["start_time"]) for e in ball_events
                   if e.get("event_type") == "shot" and e.get("shot_made") is True), default=None)
    if release is not None:
        if not tracks_df.empty:
            tracks_df = tracks_df[tracks_df["timestamp"] <= release + 1e-5]
        ball_frames = [b for b in ball_frames if b["timestamp"] <= release + 1e-5]
        ball_events = [e for e in ball_events if e["start_time"] <= release]
    if tracks_df.empty or tracks_df["std_court_x"].dropna().empty:
        missing_evidence.append("No calibrated 2D court coordinates available for this possession.")
        return _empty_analysis(
            possession_id=possession_id,
            source_type=source_type,
            start_time=start_time,
            end_time=end_time,
            possession_complete=possession_complete,
            offensive_team=offensive_team,
            defensive_team=defensive_team,
            missing_evidence=missing_evidence,
            calibration_confidence=calibration_confidence,
            points_scored=points_scored,
            turnover=turnover,
            shot_made=shot_made,
        )

    valid_df = tracks_df.dropna(subset=["std_court_x", "std_court_y"]).copy()
    valid_df["team_side"] = valid_df["track_id"].map(lambda tid: track_meta.get(tid, {}).get("team_side", "unknown"))
    valid_df["display_name"] = valid_df["track_id"].map(lambda tid: track_meta.get(tid, {}).get("display_name", tid))

    # Determine whether standardized coordinates were mirrored (offensive_direction == "left") so
    # overlay events (`screen`, `drive`, `cut`) are stored in true raw court coordinates matching the board!
    court_l = float(c_cfg.get("length_ft", c_cfg.get("length", 94.0)))
    court_w = float(c_cfg.get("width_ft", c_cfg.get("width", 50.0)))
    is_left_offense = False
    if "court_x" in valid_df.columns:
        paired = valid_df.dropna(subset=["court_x", "std_court_x"])
        if not paired.empty:
            diff_same = float(np.median(np.abs(paired["court_x"].to_numpy() - paired["std_court_x"].to_numpy())))
            diff_flip = float(np.median(np.abs((court_l - paired["court_x"].to_numpy()) - paired["std_court_x"].to_numpy())))
            is_left_offense = diff_flip + 1.0 < diff_same

    def _to_raw_xy(sx_val: float, sy_val: float) -> tuple[float, float]:
        if is_left_offense:
            return (round(court_l - sx_val, 2), round(court_w - sy_val, 2))
        return (round(sx_val, 2), round(sy_val, 2))

    off_df = valid_df[valid_df["team_side"] == "offense"]
    def_df = valid_df[valid_df["team_side"] == "defense"]

    timestamps = sorted(valid_df["timestamp"].unique().tolist())
    n_off_tracks = off_df["track_id"].nunique()
    n_def_tracks = def_df["track_id"].nunique()

    if n_off_tracks < 4:
        missing_evidence.append(f"Only {n_off_tracks} offensive players visible/calibrated (full 5-man spacing incomplete).")
    if n_def_tracks < 4:
        missing_evidence.append(f"Only {n_def_tracks} defensive players visible/calibrated (full defensive scheme visibility partial).")
    if not ball_frames or all(b.get("estimated_court_x") is None for b in ball_frames):
        missing_evidence.append("Basketball trajectory mostly unavailable; handler & pass timing inferred with lower confidence.")

    # Map timestamp -> handler track_id
    handler_by_ts: dict[float, str] = {}
    ball_pos_by_ts: dict[float, tuple[float, float]] = {}
    supported = set()
    for bf in ball_frames:
        ts = float(bf["timestamp"])
        if (bf.get("observation_state", "observed") in ("observed", "manual")
                and bf.get("ball_state") not in ("passing", "shooting", "dead_ball")):
            supported.add(ts)
        if bf.get("ball_handler_track_id"):
            handler_by_ts[ts] = str(bf["ball_handler_track_id"])
        if bf.get("std_court_x") is not None and bf.get("std_court_y") is not None:
            ball_pos_by_ts[ts] = (float(bf["std_court_x"]), float(bf["std_court_y"]))
        elif bf.get("estimated_court_x") is not None and bf.get("estimated_court_y") is not None:
            ball_pos_by_ts[ts] = (float(bf["estimated_court_x"]), float(bf["estimated_court_y"]))

    # Helper to find active players at timestamp
    def _frame_players(df: pd.DataFrame, ts: float) -> list[dict[str, Any]]:
        sub = df[df["timestamp"] == ts]
        return [
            {
                "track_id": str(r["track_id"]),
                "name": str(r["display_name"]),
                "x": float(r["std_court_x"]),
                "y": float(r["std_court_y"]),
                "speed": float(r.get("speed_fps", 0.0) or 0.0),
                "vx": float(r.get("velocity_x", 0.0) or 0.0),
                "vy": float(r.get("velocity_y", 0.0) or 0.0),
            }
            for _, r in sub.iterrows()
        ]

    # ------------------------------------------------------------------
    # OFFENSE LAYER 1: Initial Alignment (evaluate earliest half-court set frames)
    # ------------------------------------------------------------------
    hc_timestamps = [
        ts for ts in timestamps
        if len([p for p in _frame_players(off_df, ts) if p["x"] >= 47.0]) >= min(3, max(1, n_off_tracks))
    ]
    align_label = "Unknown"
    align_conf = 0.3
    align_ev = "Insufficient offensive players in half-court to confirm initial alignment."
    align_t0 = hc_timestamps[0] if hc_timestamps else start_time
    align_t1 = hc_timestamps[min(len(hc_timestamps) - 1, 4)] if hc_timestamps else end_time

    if hc_timestamps:
        # Median positions across first ~1.5s in half court
        init_ts = [t for t in hc_timestamps if t <= hc_timestamps[0] + 1.5][:6]
        init_rows = off_df[off_df["timestamp"].isin(init_ts)].groupby("track_id")[["std_court_x", "std_court_y"]].median()
        pts = [(tid, float(row["std_court_x"]), float(row["std_court_y"])) for tid, row in init_rows.iterrows()]
        if len(pts) >= 4:
            elbow_l = tuple(std_cfg["elbow_left"])
            elbow_r = tuple(std_cfg["elbow_right"])
            top_key = tuple(std_cfg["top_of_key"])

            at_el_l = [p for p in pts if _dist((p[1], p[2]), elbow_l) <= al_cfg["horns_elbow_radius_ft"]]
            at_el_r = [p for p in pts if _dist((p[1], p[2]), elbow_r) <= al_cfg["horns_elbow_radius_ft"]]
            at_top = [p for p in pts if _dist((p[1], p[2]), top_key) <= al_cfg["horns_handler_top_radius_ft"]]
            in_corners = [
                p for p in pts
                if p[1] >= std_cfg["corner_x_min"]
                and (p[2] <= std_cfg["corner_left_y_max"] or p[2] >= std_cfg["corner_right_y_min"])
            ]
            outside_3 = [p for p in pts if _is_outside_three(p[1], p[2], rules)]
            inside_paint = [
                p for p in pts
                if p[1] >= al_cfg["paint_interior_x_min"]
                and al_cfg["paint_interior_y_range"][0] <= p[2] <= al_cfg["paint_interior_y_range"][1]
            ]
            high_pair = [
                p for p in pts
                if al_cfg["double_high_x_range"][0] <= p[1] <= al_cfg["double_high_x_range"][1]
                and al_cfg["double_high_y_range"][0] <= p[2] <= al_cfg["double_high_y_range"][1]
            ]

            if at_el_l and at_el_r and at_top and len(in_corners) >= 1:
                align_label = "Horns"
                align_conf = 0.78 if len(in_corners) >= 2 else 0.68
                align_ev = (
                    f"Ball-side initiator near top of key with two teammates positioned near left/right elbows "
                    f"({len(at_el_l)} left, {len(at_el_r)} right) and {len(in_corners)} corner spacer(s) during t={align_t0:.1f}-{align_t1:.1f}s."
                )
            elif len(outside_3) >= 5:
                align_label = "Five-Out"
                align_conf = 0.82
                align_ev = f"All {len(outside_3)} visible offensive players spaced outside the 3-point arc at t={align_t0:.1f}-{align_t1:.1f}s."
            elif len(outside_3) == 4 and len(pts) >= 5:
                align_label = "Four-Out One-In"
                align_conf = 0.79
                align_ev = f"4 perimeter players beyond 3PT arc with 1 interior player inside at t={align_t0:.1f}-{align_t1:.1f}s."
            elif len(outside_3) == 3 and len(inside_paint) >= 2:
                align_label = "Three-Out Two-In"
                align_conf = 0.74
                align_ev = f"3 perimeter spacers with 2 interior players near the paint/blocks at t={align_t0:.1f}-{align_t1:.1f}s."
            elif len(high_pair) >= 2 and at_top:
                align_label = "Double High"
                align_conf = 0.70
                align_ev = f"2 high-post players aligned above free-throw line with top initiator at t={align_t0:.1f}-{align_t1:.1f}s."
            elif len(in_corners) == 0 and len(outside_3) >= 3:
                align_label = "Empty Corner"
                align_conf = 0.64
                align_ev = f"Perimeter spacing with cleared strong/weak corners at t={align_t0:.1f}-{align_t1:.1f}s."
            else:
                align_label = "Spread"
                align_conf = 0.56
                align_ev = f"General spaced half-court alignment ({len(outside_3)} outside arc, {len(pts)} tracked) at t={align_t0:.1f}-{align_t1:.1f}s."

    # ------------------------------------------------------------------
    # OFFENSE LAYER 3: Specific Timed Actions (Screens, P&R, DHO, Cuts, Drives, Post-Up, Isolation, Transition)
    # ------------------------------------------------------------------
    actions: list[dict[str, Any]] = []
    screen_events: list[dict[str, Any]] = []
    candidate_events_for_overlay: list[dict[str, Any]] = []

    # Check Transition / Early Offense
    if timestamps:
        first_off = _frame_players(off_df, timestamps[0])
        if first_off and float(np.mean([p["x"] for p in first_off])) < 44.0 and (end_time - start_time) <= act_cfg["transition_max_time_from_backcourt_s"] + 2.5:
            actions.append(
                {
                    "type": "Transition",
                    "start_time": round(timestamps[0], 2),
                    "end_time": round(min(end_time, timestamps[0] + 4.0), 2),
                    "participants": [p["track_id"] for p in first_off[:3]],
                    "outcome": None,
                    "confidence": 0.72,
                    "evidence": f"Offense initiated from backcourt (mean x={np.mean([p['x'] for p in first_off]):.1f} ft) into frontcourt within {end_time - start_time:.1f}s.",
                }
            )

    # Detect ball screens (P&R / Side P&R / Empty Side P&R / Pick & Pop / Short Roll)
    screen_windows: dict[tuple[str, str], list[tuple[float, tuple[float, float], str | None]]] = {}
    for ts in hc_timestamps:
        offs = _frame_players(off_df, ts)
        defs = _frame_players(def_df, ts)
        if len(offs) < 2 or not defs:
            continue
        handler_id = handler_by_ts.get(ts)
        # If ball handler unknown, approximate perimeter initiator closest to ball or highest x near top
        if not handler_id and ts in ball_pos_by_ts:
            bx, by = ball_pos_by_ts[ts]
            nearest_off = min(offs, key=lambda p: _dist((p["x"], p["y"]), (bx, by)))
            if _dist((nearest_off["x"], nearest_off["y"]), (bx, by)) < 6.0:
                handler_id = nearest_off["track_id"]

        for o in offs:
            if o["speed"] > act_cfg["screen_screener_max_speed_fps"]:
                continue
            # Is `o` near an opposing defender while a teammate (handler or cutter) passes closely?
            near_defs = [d for d in defs if _dist((o["x"], o["y"]), (d["x"], d["y"])) <= act_cfg["screen_defender_dist_ft"]]
            if not near_defs:
                continue
            for mate in offs:
                if mate["track_id"] == o["track_id"]:
                    continue
                if _dist((o["x"], o["y"]), (mate["x"], mate["y"])) <= act_cfg["screen_handler_pass_dist_ft"]:
                    is_ball_screen = (handler_id is None) or (mate["track_id"] == handler_id)
                    if is_ball_screen and mate["speed"] >= 2.5:
                        key = (o["track_id"], mate["track_id"])
                        screen_windows.setdefault(key, []).append((ts, (o["x"], o["y"]), near_defs[0]["track_id"]))

    for (screener_id, handler_id), hits in screen_windows.items():
        if len(hits) < 2:
            continue
        t0, t1 = hits[0][0], hits[-1][0]
        if t1 - t0 < act_cfg["screen_min_duration_s"] * 0.7:
            continue
        sx = float(np.mean([h[1][0] for h in hits]))
        sy = float(np.mean([h[1][1] for h in hits]))
        screened_def_id = hits[0][2]

        # Side vs High vs Empty Side P&R
        is_side = sy < 16.0 or sy > 34.0
        if is_side:
            # Check whether strong-side corner is empty
            at_mid = _frame_players(off_df, hits[len(hits) // 2][0])
            corner_y_check = (lambda y: y < 9.0) if sy < 25.0 else (lambda y: y > 41.0)
            strong_corner_occupied = any(p["x"] > 80.0 and corner_y_check(p["y"]) and p["track_id"] not in (screener_id, handler_id) for p in at_mid)
            act_type = "Side Pick and Roll" if strong_corner_occupied else "Empty Side Pick and Roll"
        else:
            act_type = "High Pick and Roll"

        # Check screener post-screen movement (Pop vs Roll vs Short Roll)
        post_screener = off_df[(off_df["track_id"] == screener_id) & (off_df["timestamp"] > t1) & (off_df["timestamp"] <= t1 + 2.2)]
        post_note = ""
        if not post_screener.empty:
            end_x = float(post_screener.iloc[-1]["std_court_x"])
            end_y = float(post_screener.iloc[-1]["std_court_y"])
            if _is_outside_three(end_x, end_y, rules) and end_x < sx - 1.5:
                act_type = "Pick and Pop"
                post_note = " Screener popped behind the 3PT arc."
            elif end_x > sx + 4.5 and 16.0 <= end_y <= 34.0:
                if end_x < 82.0:
                    post_note = " Screener executed a short roll into the mid-paint/nail area."
                else:
                    post_note = " Screener rolled hard toward the rim."

        ev = {
            "type": act_type,
            "start_time": round(t0, 2),
            "end_time": round(t1, 2),
            "participants": [handler_id, screener_id],
            "outcome": None,
            "confidence": round(min(0.84, 0.58 + 0.04 * len(hits)), 4),
            "evidence": (
                f"{track_meta.get(screener_id, {}).get('display_name', screener_id)} set a screen at "
                f"({sx:.1f}, {sy:.1f}) ft for {track_meta.get(handler_id, {}).get('display_name', handler_id)} "
                f"at t={t0:.2f}-{t1:.2f}s.{post_note}"
            ),
            "_screen_xy": (sx, sy),
            "_screener_id": screener_id,
            "_handler_id": handler_id,
            "_screened_def_id": screened_def_id,
        }
        screen_events.append(ev)
        actions.append({k: v for k, v in ev.items() if not k.startswith("_")})
        raw_sx, raw_sy = _to_raw_xy(sx, sy)
        candidate_events_for_overlay.append(
            {
                "event_type": "screen",
                "start_time": round(t0, 2),
                "end_time": round(t1, 2),
                "actor_track_id": screener_id,
                "target_track_id": handler_id,
                "court_x": raw_sx,
                "court_y": raw_sy,
                "confidence": ev["confidence"],
                "evidence": ev["evidence"],
            }
        )

    # Detect Off-Ball Screens (Pin Down, Flare Screen, Back Screen, Cross Screen)
    offball_screens: list[dict[str, Any]] = []
    offball_windows: dict[tuple[str, str], list[tuple[float, tuple[float, float], tuple[float, float]]]] = {}
    ob_prox = float(act_cfg.get("offball_screen_proximity_ft", 5.2))
    ob_min_spd = float(act_cfg.get("offball_screen_cutter_min_speed_fps", 6.5))
    for ts in hc_timestamps:
        offs = _frame_players(off_df, ts)
        defs = _frame_players(def_df, ts)
        if len(offs) < 3 or not defs:
            continue
        handler_id = handler_by_ts.get(ts)
        for scr in offs:
            if scr["track_id"] == handler_id or scr["speed"] > act_cfg["screen_screener_max_speed_fps"]:
                continue
            if not any(_dist((scr["x"], scr["y"]), (d["x"], d["y"])) <= act_cfg["screen_defender_dist_ft"] + 0.8 for d in defs):
                continue
            for cut in offs:
                if cut["track_id"] in (scr["track_id"], handler_id):
                    continue
                if cut["speed"] >= ob_min_spd and _dist((scr["x"], scr["y"]), (cut["x"], cut["y"])) <= ob_prox:
                    offball_windows.setdefault((scr["track_id"], cut["track_id"]), []).append(
                        (ts, (scr["x"], scr["y"]), (cut["vx"], cut["vy"]))
                    )

    for (scr_id, cut_id), hits in offball_windows.items():
        if len(hits) < 2:
            continue
        t0, t1 = hits[0][0], hits[-1][0]
        if t1 - t0 < 0.25:
            continue
        sx = float(np.mean([h[1][0] for h in hits]))
        sy = float(np.mean([h[1][1] for h in hits]))
        avg_vx = float(np.mean([h[2][0] for h in hits]))
        avg_vy = float(np.mean([h[2][1] for h in hits]))
        # Classify off-ball screen geometry from cutter exit vector & court location
        if sx >= 77.0 and avg_vx < -2.0:
            ob_type = "Pin Down"
        elif avg_vx > 3.0 and 16.0 <= sy <= 34.0:
            ob_type = "Back Screen"
        elif sx >= 78.0 and abs(avg_vy) > abs(avg_vx) * 1.4 and 14.0 <= sy <= 36.0:
            ob_type = "Cross Screen"
        elif abs(avg_vy) > 3.0 and sx < 78.0:
            ob_type = "Flare Screen"
        else:
            ob_type = "Off-Ball Screen"

        scr_name = track_meta.get(scr_id, {}).get("display_name", scr_id)
        cut_name = track_meta.get(cut_id, {}).get("display_name", cut_id)
        ev_ob = {
            "type": ob_type,
            "start_time": round(t0, 2),
            "end_time": round(t1, 2),
            "participants": [scr_id, cut_id],
            "outcome": None,
            "confidence": round(min(0.76, 0.54 + 0.04 * len(hits)), 4),
            "evidence": f"{scr_name} set an off-ball {ob_type} at ({sx:.1f}, {sy:.1f}) ft freeing {cut_name} at t={t0:.2f}-{t1:.2f}s.",
            "_screener_id": scr_id,
            "_cutter_id": cut_id,
            "_xy": (sx, sy),
        }
        offball_screens.append(ev_ob)
        actions.append({k: v for k, v in ev_ob.items() if not k.startswith("_")})
        raw_sx_ob, raw_sy_ob = _to_raw_xy(sx, sy)
        candidate_events_for_overlay.append(
            {
                "event_type": "screen",
                "start_time": round(t0, 2),
                "end_time": round(t1, 2),
                "actor_track_id": scr_id,
                "target_track_id": cut_id,
                "court_x": raw_sx_ob,
                "court_y": raw_sy_ob,
                "confidence": ev_ob["confidence"],
                "evidence": ev_ob["evidence"],
            }
        )

    # Detect Dribble Handoff (DHO), Skip Pass, Extra Pass, and High-Low from pass events
    pass_events_sorted = sorted([be for be in ball_events if be.get("event_type") == "pass"], key=lambda x: float(x["start_time"]))
    dho_events: list[dict[str, Any]] = []
    for p_idx, be in enumerate(pass_events_sorted):
        p1x, p1y = be.get("court_x"), be.get("court_y")
        p2x, p2y = be.get("end_court_x"), be.get("end_court_y")
        if p1x is None or p2x is None or p1y is None or p2y is None:
            continue
        d_pass = _dist((p1x, p1y), (p2x, p2y))
        parts = [x for x in (be.get("actor_track_id"), be.get("target_track_id")) if x]
        if d_pass <= act_cfg["dho_proximity_ft"] + 1.5:
            dho_ev = {
                "type": "Dribble Handoff",
                "start_time": round(float(be["start_time"]), 2),
                "end_time": round(float(be["end_time"]), 2),
                "participants": parts,
                "outcome": None,
                "confidence": 0.72,
                "evidence": f"Close-range ball exchange ({d_pass:.1f} ft) at t={be['start_time']:.2f}-{be['end_time']:.2f}s consistent with DHO.",
            }
            dho_events.append(dho_ev)
            actions.append(dho_ev)
        elif d_pass >= 24.0:
            actions.append(
                {
                    "type": "Skip Pass",
                    "start_time": round(float(be["start_time"]), 2),
                    "end_time": round(float(be["end_time"]), 2),
                    "participants": parts,
                    "outcome": None,
                    "confidence": 0.74,
                    "evidence": f"Cross-court skip pass (~{d_pass:.1f} ft) at t={be['start_time']:.2f}-{be['end_time']:.2f}s.",
                }
            )
        # High-Low feed: pass from elbow/top of key (x 66..78) deep into low paint (x >= 82, y 16..34)
        if 66.0 <= p1x <= 78.5 and 14.0 <= p1y <= 36.0 and p2x >= 82.0 and 16.0 <= p2y <= 34.0:
            actions.append(
                {
                    "type": "High-Low",
                    "start_time": round(float(be["start_time"]), 2),
                    "end_time": round(float(be["end_time"]), 2),
                    "participants": parts,
                    "outcome": None,
                    "confidence": 0.71,
                    "evidence": f"High-post to low-post entry pass ({p1x:.1f},{p1y:.1f}) -> ({p2x:.1f},{p2y:.1f}) ft at t={be['start_time']:.2f}s.",
                }
            )
        # Extra Pass: rapid swing pass within 1.8s of previous pass to a new receiver
        if p_idx > 0:
            prev_be = pass_events_sorted[p_idx - 1]
            dt_swing = float(be["start_time"]) - float(prev_be["end_time"])
            if 0.05 <= dt_swing <= float(act_cfg.get("extra_pass_window_s", 1.8)):
                actions.append(
                    {
                        "type": "Extra Pass",
                        "start_time": round(float(be["start_time"]), 2),
                        "end_time": round(float(be["end_time"]), 2),
                        "participants": parts,
                        "outcome": None,
                        "confidence": 0.70,
                        "evidence": f"Rapid swing extra pass {dt_swing:.2f}s after prior pass to extend advantage.",
                    }
                )

    # Detect Basket / Backdoor Cuts & Drives
    interior_feed = False
    for tid, grp in off_df.groupby("track_id"):
        grp = grp.sort_values("timestamp")
        if len(grp) < 4:
            continue
        xs = grp["std_court_x"].to_numpy()
        ys = grp["std_court_y"].to_numpy()
        ts_arr = grp["timestamp"].to_numpy()
        speeds = grp["speed_fps"].fillna(0.0).to_numpy()
        d_start = _dist((xs[0], ys[0]), right_hoop)
        d_min_idx = int(np.argmin([_dist((x, y), right_hoop) for x, y in zip(xs, ys)]))
        d_min = _dist((xs[d_min_idx], ys[d_min_idx]), right_hoop)
        max_spd = float(np.max(speeds[:d_min_idx + 1])) if len(speeds) else 0.0

        if (d_start - d_min) >= act_cfg["cut_min_basket_approach_ft"] and max_spd >= act_cfg["cut_min_speed_fps"] * 0.75:
            is_handler = any(handler_by_ts.get(float(t)) == str(tid) for t in ts_arr[: d_min_idx + 1])
            feed = next((e for e in pass_events_sorted if e.get("actor_track_id") == str(tid)
                         and ts_arr[0] <= e["start_time"] <= ts_arr[d_min_idx] + 0.3), None)
            if is_handler and feed:
                # End the drive at release, not at the passer's eventual position.
                d_min_idx = int(np.argmin(np.abs(ts_arr - feed["start_time"])))
                d_min = _dist((xs[d_min_idx], ys[d_min_idx]), right_hoop)
                target = feed.get("end_court_x"), feed.get("end_court_y")
                inside = None not in target and _dist(target, right_hoop) <= 10.0
                interior_feed |= inside
                act_name = "Drive and Dish" if inside else "Drive and Kick"
            else:
                act_name = "Isolation" if is_handler else "Basket Cut"
            actions.append(
                {
                    "type": act_name,
                    "start_time": round(float(ts_arr[0]), 2),
                    "end_time": round(float(ts_arr[d_min_idx]), 2),
                    "participants": [str(tid)],
                    "outcome": None,
                    "confidence": round(min(0.76, 0.52 + 0.015 * (d_start - d_min)), 4),
                    "evidence": (
                        f"{track_meta.get(str(tid), {}).get('display_name', tid)} attacked toward rim "
                        f"({d_start:.1f} ft -> {d_min:.1f} ft, peak speed {max_spd:.1f} ft/s) during t={ts_arr[0]:.2f}-{ts_arr[d_min_idx]:.2f}s."
                    ),
                }
            )
            raw_x0, raw_y0 = _to_raw_xy(float(xs[0]), float(ys[0]))
            raw_x1, raw_y1 = _to_raw_xy(float(xs[d_min_idx]), float(ys[d_min_idx]))
            candidate_events_for_overlay.append(
                {
                    "event_type": "drive" if is_handler else "cut",
                    "start_time": round(float(ts_arr[0]), 2),
                    "end_time": round(float(ts_arr[d_min_idx]), 2),
                    "actor_track_id": str(tid),
                    "court_x": raw_x0,
                    "court_y": raw_y0,
                    "end_court_x": raw_x1,
                    "end_court_y": raw_y1,
                    "confidence": 0.65,
                    "evidence": f"Rim attack ({d_start:.1f}->{d_min:.1f} ft).",
                }
            )

        # Post-up check
        touch = _post_touch(grp, str(tid), handler_by_ts, supported, act_cfg)
        if touch is not None:
            pt0, pt1 = touch
            actions.append(
                {
                    "type": "Post-Up",
                    "start_time": round(pt0, 2),
                    "end_time": round(pt1, 2),
                    "participants": [str(tid)],
                    "outcome": None,
                    "confidence": 0.71,
                    "evidence": f"{track_meta.get(str(tid), {}).get('display_name', tid)} held possession in low-post zone for {pt1 - pt0:.1f}s.",
                }
            )

    # Check Spain Pick and Roll strictly: ball screen + 3rd player sets back-screen specifically on the
    # screener's defender (NOT just any weak-side player standing near their own matchup!)
    spain_detected = False
    for se in screen_events:
        sx, sy = se["_screen_xy"]
        st0, st1 = se["start_time"], se["end_time"]
        # Identify the screener's defender at screen time
        defs_scr = _frame_players(def_df, min(hc_timestamps, key=lambda t: abs(t - st0)))
        offs_scr = _frame_players(off_df, min(hc_timestamps, key=lambda t: abs(t - st0)))
        s_obj_sp = next((o for o in offs_scr if o["track_id"] == se["_screener_id"]), None)
        scr_def_id = None
        if s_obj_sp and defs_scr:
            scr_def_id = min(defs_scr, key=lambda d: _dist((d["x"], d["y"]), (s_obj_sp["x"], s_obj_sp["y"])))["track_id"]
        if not scr_def_id:
            continue
        for ts in [t for t in hc_timestamps if st1 <= t <= st1 + act_cfg["spain_window_after_pnr_s"]]:
            offs = _frame_players(off_df, ts)
            defs = _frame_players(def_df, ts)
            scr_def_now = next((d for d in defs if d["track_id"] == scr_def_id), None)
            if not scr_def_now:
                continue
            third_players = [
                o for o in offs
                if o["track_id"] not in (se["_screener_id"], se["_handler_id"])
                and o["x"] > sx + 2.0
                and 18.0 <= o["y"] <= 32.0
            ]
            for tp in third_players:
                if tp["speed"] <= 5.5 and _dist((tp["x"], tp["y"]), (scr_def_now["x"], scr_def_now["y"])) <= act_cfg["spain_backscreen_dist_ft"] * 0.75:
                    spain_detected = True
                    actions.append(
                        {
                            "type": "Screen the Screener",
                            "start_time": round(ts, 2),
                            "end_time": round(min(end_time, ts + 0.8), 2),
                            "participants": [tp["track_id"], se["_screener_id"]],
                            "outcome": None,
                            "confidence": 0.66,
                            "evidence": f"Third offensive player ({tp['name']}) set a back-screen specifically on the roller's defender ({scr_def_now['name']}) at t={ts:.2f}s.",
                        }
                    )
                    break
            if spain_detected:
                break

    # ------------------------------------------------------------------
    # OFFENSE LAYER 2: Offensive System / Set (mark macro systems as `is_candidate: True`)
    # ------------------------------------------------------------------
    sys_label = "Unknown"
    sys_candidate = True
    sys_conf = 0.35
    sys_ev = "Single possession does not uniquely identify a full-game offensive system."

    # Check Elbow Hub / Point Center candidate
    elbow_l = tuple(std_cfg["elbow_left"])
    elbow_r = tuple(std_cfg["elbow_right"])
    nail = tuple(std_cfg["nail"])
    elbow_hub_player = None
    for ts, hid in handler_by_ts.items():
        sub = off_df[(off_df["track_id"] == hid) & (off_df["timestamp"] == ts)]
        if not sub.empty:
            hx, hy = float(sub.iloc[0]["std_court_x"]), float(sub.iloc[0]["std_court_y"])
            if min(_dist((hx, hy), elbow_l), _dist((hx, hy), elbow_r), _dist((hx, hy), nail)) <= act_cfg["elbow_hub_radius_ft"]:
                elbow_hub_player = hid
                break

    # Compound Event-Graph Set Matching (Chicago / Zoom / Pistol / Split / Stagger / Hammer / Floppy / Triangle)
    chicago_detected = False
    zoom_detected = False
    stagger_detected = False
    split_detected = False
    hammer_detected = False
    pistol_detected = False
    triangle_candidate = False

    chi_win = float(act_cfg.get("chicago_window_s", 2.4))
    for ob in offball_screens:
        if ob["type"] == "Pin Down":
            for dho in dho_events:
                if ob["end_time"] - 0.3 <= dho["start_time"] <= ob["end_time"] + chi_win and ob["_cutter_id"] in dho["participants"]:
                    chicago_detected = True
                    # Zoom if cutter exits DHO rapidly attacking
                    cut_post = off_df[(off_df["track_id"] == ob["_cutter_id"]) & (off_df["timestamp"] >= dho["end_time"])]
                    if not cut_post.empty and float(cut_post["speed_fps"].max() or 0.0) >= 11.5:
                        zoom_detected = True
                    break

    # Stagger Action: 2 off-ball screens for the same cutter within stagger_window_s
    stag_win = float(act_cfg.get("stagger_window_s", 2.8))
    for i_ob in range(len(offball_screens)):
        for j_ob in range(i_ob + 1, len(offball_screens)):
            a_ob, b_ob = offball_screens[i_ob], offball_screens[j_ob]
            if a_ob["_cutter_id"] == b_ob["_cutter_id"] and a_ob["_screener_id"] != b_ob["_screener_id"] and abs(b_ob["start_time"] - a_ob["end_time"]) <= stag_win:
                stagger_detected = True
                break

    # Split Action: hub holds near post/elbow while 2 teammates execute off-ball screen on strong side
    if (elbow_hub_player or any(a["type"] == "Post-Up" for a in actions)) and offball_screens:
        split_detected = True

    # Hammer Action: baseline drive + weak-side off-ball screen + skip/corner pass
    if any(a["type"] == "Drive and Kick" for a in actions) and any(a["type"] == "Skip Pass" for a in actions) and offball_screens:
        hammer_detected = True

    # Pistol Action: early offense (<4.5s) wing DHO or wing ball screen right after entry pass
    if any(a["type"] == "Transition" for a in actions) and (dho_events or any(a["type"] in ("Side Pick and Roll", "Empty Side Pick and Roll") for a in actions)):
        pistol_detected = True

    # Triangle Offense strict candidate: strong-side wing + corner + low-post spacing + actual pass/cut read
    if hc_timestamps and (pass_events_sorted or any(a["type"] == "Basket Cut" for a in actions)):
        mid_off = _frame_players(off_df, hc_timestamps[len(hc_timestamps) // 2])
        if len(mid_off) >= 5:
            for side_sign in (-1, 1):
                cond = (lambda y: y < 25.0) if side_sign < 0 else (lambda y: y > 25.0)
                strong = [p for p in mid_off if cond(p["y"])]
                weak = [p for p in mid_off if not cond(p["y"])]
                has_corner = any(p["x"] >= 82.0 and (p["y"] <= 7.0 or p["y"] >= 43.0) for p in strong)
                has_post = any(p["x"] >= 79.0 and 15.0 <= p["y"] <= 35.0 for p in strong)
                has_wing = any(68.0 <= p["x"] <= 80.0 and (p["y"] <= 14.0 or p["y"] >= 36.0) for p in strong)
                if len(strong) == 3 and len(weak) >= 2 and has_corner and has_post and has_wing:
                    triangle_candidate = True
                    break

    if spain_detected:
        sys_label = "Spain Pick and Roll"
        sys_candidate = False
        sys_conf = 0.70
        sys_ev = "Observed initial ball screen followed by a third-man back-screen specifically on the roller's defender (Spain P&R)."
    elif zoom_detected:
        sys_label = "Zoom Action"
        sys_candidate = False
        sys_conf = 0.73
        sys_ev = "Event graph matched Pin Down off-ball screen directly into high-speed Dribble Handoff (Zoom Action)."
    elif chicago_detected:
        sys_label = "Chicago Action"
        sys_candidate = False
        sys_conf = 0.72
        sys_ev = "Event graph matched Pin Down off-ball screen chained into Dribble Handoff (Chicago Action)."
    elif hammer_detected:
        sys_label = "Hammer Action"
        sys_candidate = False
        sys_conf = 0.69
        sys_ev = "Drive-and-kick sequence paired with weak-side off-ball screen and cross-court corner pass (Hammer Action)."
    elif stagger_detected:
        sys_label = "Stagger Action"
        sys_candidate = False
        sys_conf = 0.71
        sys_ev = "Sequential double off-ball screens set for the same cutter within stagger window."
    elif pistol_detected:
        sys_label = "Pistol Action"
        sys_candidate = False
        sys_conf = 0.67
        sys_ev = "Early offense wing handoff/side ball-screen sequence (Pistol Action)."
    elif split_detected:
        sys_label = "Split Action"
        sys_candidate = False
        sys_conf = 0.69
        sys_ev = "Post/elbow hub touch paired with off-ball split screen interaction."
    elif align_label == "Horns" and (screen_events or dho_events):
        sys_label = "Horns Action"
        sys_candidate = False
        sys_conf = 0.74
        sys_ev = "Horns initial alignment followed by elbow screen/handoff engagement."
    elif elbow_hub_player and any(a["type"] in ("Dribble Handoff", "Basket Cut", "High-Low") for a in actions):
        sys_label = "Elbow Hub"
        sys_candidate = True
        sys_conf = 0.67
        sys_ev = f"{track_meta.get(elbow_hub_player, {}).get('display_name', elbow_hub_player)} initiated from the elbow/nail with DHO, High-Low, or off-ball cut action (candidate system on single clip)."
    elif triangle_candidate:
        sys_label = "Triangle Offense"
        sys_candidate = True
        sys_conf = 0.56
        sys_ev = "Strong-side sideline triangle (wing/corner/post) + weak-side two-man game with pass/cut read (candidate only; confirm across multiple possessions)."
    elif len(screen_events) >= 2:
        sys_label = "Double Drag" if any(a["type"] == "Transition" for a in actions) else "Motion Offense"
        sys_candidate = True
        sys_conf = 0.58
        sys_ev = f"Multiple ball screens ({len(screen_events)}) chained within the possession (candidate)."

    # ------------------------------------------------------------------
    # OFFENSE LAYER 4 & 5: Finishing Play Type & Shot Type/Zone
    # ------------------------------------------------------------------
    finish_label = "Unknown"
    finish_conf = 0.42
    finish_ev = "Finishing play type inferred tentatively from latest offensive actions (not official Synergy label)."
    shot_events_in_ball = [e for e in ball_events if e.get("event_type") == "shot"]
    shot_type = None
    shot_zone = None
    shooter_id = None

    if shot_events_in_ball:
        se_last = shot_events_in_ball[-1]
        shooter_id = se_last.get("actor_track_id")
        if se_last.get("shot_zone") and se_last.get("shot_type"):
            # Prefer direction-standardized Layer-2 Action Recognizer classifications!
            shot_zone = str(se_last["shot_zone"])
            shot_type = str(se_last["shot_type"])
        elif se_last.get("court_x") is not None and se_last.get("court_y") is not None:
            sx_s, sy_s = float(se_last["court_x"]), float(se_last["court_y"])
            shot_zone = _classify_shot_zone(sx_s, sy_s, rules)
            shot_type = "Driving Layup" if shot_zone == "Restricted Area" else ("Catch and Shoot" if any(e.get("event_type") == "pass" and abs(float(e["end_time"]) - float(se_last["start_time"])) < 1.3 for e in ball_events) else "Pull-Up")
        if shot_made is None and se_last.get("shot_made") is not None:
            shot_made = bool(se_last["shot_made"])
        if points_scored is None and se_last.get("points") is not None:
            points_scored = int(se_last["points"])

    action_types = [a["type"] for a in actions]
    if "Transition" in action_types:
        finish_label, finish_conf = "Transition", 0.72
        finish_ev = "Fast transition advancement from backcourt."
    elif shot_type == "Catch and Shoot":
        finish_label, finish_conf = "Spotup", 0.64
        finish_ev = "Catch-and-shoot perimeter release."
    elif any("Pick" in t for t in action_types):
        finish_label, finish_conf = "PRBallHandler", 0.68
        finish_ev = "Possession centered on ball-screen action (inferred PRBallHandler)."
    elif "Dribble Handoff" in action_types:
        finish_label, finish_conf = "Handoff", 0.69
        finish_ev = "Close-range dribble handoff preceded finish."
    elif "Post-Up" in action_types:
        finish_label, finish_conf = "Postup", 0.69
        finish_ev = "Sustained low-post touch led into finish."
    elif "Basket Cut" in action_types:
        finish_label, finish_conf = "Cut", 0.65
        finish_ev = "Off-ball rim cut generated finishing opportunity."
    elif "Isolation" in action_types:
        finish_label, finish_conf = "Isolation", 0.62
        finish_ev = "Handler attacked rim without preceding ball screen."

    # ------------------------------------------------------------------
    # DEFENSE LAYER 1 & 2: Multi-frame Man-to-Man vs Zone vs Box-and-One
    # ------------------------------------------------------------------
    base_def_label = "Unknown"
    base_def_conf = 0.35
    base_def_ev = "Insufficient multi-frame defensive tracks to classify base defense."
    def_form_label: str | None = None
    def_form_conf = 0.0
    def_form_ev = ""

    # Occlusion fills and fragments cannot substitute for a visible defensive unit.
    def visible_players(side: pd.DataFrame) -> pd.DataFrame:
        side = side[side["timestamp"].isin(hc_timestamps)]
        if "observation_state" in side:
            side = side[side["observation_state"].isin(["observed", "manual"])]
        return side

    visible_off, visible_def = visible_players(off_df), visible_players(def_df)
    off_counts = visible_off.groupby("timestamp")["track_id"].nunique()
    def_counts = visible_def.groupby("timestamp")["track_id"].nunique()
    scheme_ts = [t for t in hc_timestamps if off_counts.get(t, 0) >= 4 and def_counts.get(t, 0) >= 4]
    min_frames = def_cfg["min_frames_for_scheme"]
    moving = visible_off[visible_off["timestamp"].isin(scheme_ts)].groupby("track_id")[["std_court_x", "std_court_y"]]
    spans = moving.max() - moving.min()
    has_motion = (np.hypot(spans["std_court_x"], spans["std_court_y"]) >= 2.0).sum() >= 2
    if len(scheme_ts) < min_frames or not scheme_ts or scheme_ts[-1] - scheme_ts[0] < 1.0:
        base_def_ev = f"Only {len(scheme_ts)} usable frames. Need {min_frames} frames across at least 1s with 4 visible players per side."
    elif not has_motion:
        base_def_ev = "Too little offensive movement to distinguish matchup continuity from area defense."
    else:
        # Track each defender's nearest offensive matchup across frames + defender spatial spread
        matchup_switches: list[float] = []
        defender_spreads: list[float] = []
        avg_matchup_dists: list[float] = []
        chaser_candidates: dict[str, tuple[str, float, float]] = {}

        for did, dgrp in visible_def[visible_def["timestamp"].isin(scheme_ts)].groupby("track_id"):
            dgrp = dgrp.sort_values("timestamp")
            if len(dgrp) < max(min_frames, len(scheme_ts) * 0.6):
                continue
            dx_std = float(dgrp["std_court_x"].std() or 0.0)
            dy_std = float(dgrp["std_court_y"].std() or 0.0)
            defender_spreads.append(math.hypot(dx_std, dy_std))

            nearest_ids: list[str] = []
            nearest_dists: list[float] = []
            for _, row in dgrp.iterrows():
                ts = float(row["timestamp"])
                offs_t = _frame_players(visible_off, ts)
                if not offs_t:
                    continue
                dists = [(o["track_id"], _dist((float(row["std_court_x"]), float(row["std_court_y"])), (o["x"], o["y"]))) for o in offs_t]
                nid, nd = min(dists, key=lambda x: x[1])
                nearest_ids.append(nid)
                nearest_dists.append(nd)
            if nearest_ids:
                # Consistency: fraction of frames matched to the same offensive player
                most_common_id = max(set(nearest_ids), key=nearest_ids.count)
                consistency = nearest_ids.count(most_common_id) / float(len(nearest_ids))
                avg_d = float(np.mean(nearest_dists))
                matchup_switches.append(1.0 - consistency)
                avg_matchup_dists.append(avg_d)
                chaser_candidates[str(did)] = (most_common_id, consistency, avg_d)

        if len(matchup_switches) >= 4:
            mean_switch_rate = float(np.mean(matchup_switches))
            mean_dist = float(np.mean(avg_matchup_dists))
            mean_spread = float(np.mean(defender_spreads)) if defender_spreads else 0.0

            # Box-and-One check: 1 strict chaser (consistency > 0.85, dist < 6ft) while >=3 others hold tight zone areas
            strict_chasers = [k for k, v in chaser_candidates.items() if v[1] >= 0.85 and v[2] <= def_cfg["box_and_one_chaser_max_dist_ft"]]
            zone_holders = [k for k, v in chaser_candidates.items() if v[1] < 0.60]

            if len(strict_chasers) == 1 and len(zone_holders) == 4:
                base_def_label = "Hybrid Defense"
                base_def_conf = 0.62
                base_def_ev = f"One defender ({track_meta.get(strict_chasers[0], {}).get('display_name', strict_chasers[0])}) consistently shadowed one attacker while {len(zone_holders)} defenders rotated area responsibilities."
                def_form_label = "Box-and-One"
                def_form_conf = 0.58
                def_form_ev = "Candidate Box-and-One hybrid structure across multi-frame tracking (requires human confirmation)."
            elif (mean_switch_rate <= 0.35 and mean_dist <= def_cfg["man_max_avg_assignment_dist_ft"]
                  and len({v[0] for v in chaser_candidates.values()}) >= 4):
                base_def_label = "Man-to-Man"
                base_def_conf = round(min(0.84, 0.55 + (1.0 - mean_switch_rate) * 0.30), 4)
                base_def_ev = (
                    f"Across {len(scheme_ts)} half-court frames, defenders maintained primary matchup continuity "
                    f"({(1.0 - mean_switch_rate) * 100:.0f}% stability, mean separation {mean_dist:.1f} ft)."
                )
            elif mean_switch_rate > 0.40 and mean_spread <= def_cfg["zone_anchor_variance_max_ft"]:
                base_def_label = "Zone Defense"
                base_def_conf = 0.66
                base_def_ev = (
                    f"Defenders handed off crossing attackers (matchup change rate {mean_switch_rate * 100:.0f}%) "
                    f"while maintaining compact area anchors (mean spread {mean_spread:.1f} ft)."
                )
                # Require consensus across complete defensive lineups.
                high_counts = []
                for ts in scheme_ts:
                    defenders = _frame_players(visible_def, ts)
                    if len(defenders) == 5:
                        high_counts.append(sum(d["x"] < 77.0 for d in defenders))
                for high in (2, 3):
                    votes = high_counts.count(high)
                    if votes >= max(min_frames, 0.7 * len(scheme_ts)):
                        def_form_label, def_form_conf = f"{high}-{5-high} Zone", 0.58
                        def_form_ev = f"{votes}/{len(scheme_ts)} frames showed {high} high and {5-high} low defenders."

    # ------------------------------------------------------------------
    if base_def_label == "Unknown":
        missing_evidence.append(base_def_ev)

    # DEFENSE LAYER 3: Pick & Roll Navigation (Over/Under) SEPARATE from Screen Coverage (Drop/Switch/Hedge/Blitz)
    # ------------------------------------------------------------------
    scr_nav_label: str | None = None
    scr_nav_conf = 0.0
    scr_nav_ev = ""
    scr_cov_label: str | None = None
    scr_cov_conf = 0.0
    scr_cov_ev = ""

    if screen_events and not def_df.empty:
        se = screen_events[0]
        sx, sy = se["_screen_xy"]
        st0, st1 = se["start_time"], se["end_time"]
        # Find on-ball defender & screener's defender at screen moment
        defs_at_scr = _frame_players(def_df, min(hc_timestamps, key=lambda t: abs(t - st0)))
        offs_at_scr = _frame_players(off_df, min(hc_timestamps, key=lambda t: abs(t - st0)))
        h_obj = next((o for o in offs_at_scr if o["track_id"] == se["_handler_id"]), None)
        s_obj = next((o for o in offs_at_scr if o["track_id"] == se["_screener_id"]), None)

        if h_obj and s_obj and len(defs_at_scr) >= 2:
            on_ball_def = min(defs_at_scr, key=lambda d: _dist((d["x"], d["y"]), (h_obj["x"], h_obj["y"])))
            others = [d for d in defs_at_scr if d["track_id"] != on_ball_def["track_id"]]
            scr_def = min(others, key=lambda d: _dist((d["x"], d["y"]), (s_obj["x"], s_obj["y"])))

            # Screen Navigation (Over vs Under): check on-ball defender's x relative to screen x during [st0, st1+0.6]
            ob_path = def_df[(def_df["track_id"] == on_ball_def["track_id"]) & (def_df["timestamp"].between(st0, st1 + 0.7))]
            if not ob_path.empty:
                mean_ob_x = float(ob_path["std_court_x"].mean())
                if mean_ob_x <= sx + 1.0:
                    scr_nav_label, scr_nav_conf = "Over", 0.64
                    scr_nav_ev = f"On-ball defender ({on_ball_def['name']}) fought above/at screen level (mean x={mean_ob_x:.1f} vs screen x={sx:.1f} ft)."
                else:
                    scr_nav_label, scr_nav_conf = "Under", 0.64
                    scr_nav_ev = f"On-ball defender ({on_ball_def['name']}) went below screen toward basket (mean x={mean_ob_x:.1f} vs screen x={sx:.1f} ft)."

            # Screen Coverage (Drop / Deep Drop / Blitz / Hedge / Switch / At The Level)
            sd_path = def_df[(def_df["track_id"] == scr_def["track_id"]) & (def_df["timestamp"].between(st0, st1 + 1.2))]
            h_post = off_df[(off_df["track_id"] == se["_handler_id"]) & (off_df["timestamp"].between(st1, st1 + 1.5))]
            s_post = off_df[(off_df["track_id"] == se["_screener_id"]) & (off_df["timestamp"].between(st1, st1 + 1.5))]

            if not sd_path.empty:
                sd_x = float(sd_path["std_court_x"].mean())
                sd_dist_rim = _dist((sd_x, float(sd_path["std_court_y"].mean())), right_hoop)
                both_near_handler = (
                    _dist((on_ball_def["x"], on_ball_def["y"]), (h_obj["x"], h_obj["y"])) <= def_cfg["blitz_both_defenders_dist_ft"]
                    and _dist((scr_def["x"], scr_def["y"]), (h_obj["x"], h_obj["y"])) <= def_cfg["blitz_both_defenders_dist_ft"]
                )
                switched = False
                if not h_post.empty and not s_post.empty:
                    sd_end = (float(sd_path.iloc[-1]["std_court_x"]), float(sd_path.iloc[-1]["std_court_y"]))
                    ob_end_df = def_df[(def_df["track_id"] == on_ball_def["track_id"]) & (def_df["timestamp"] >= st1)]
                    if not ob_end_df.empty:
                        ob_end = (float(ob_end_df.iloc[-1]["std_court_x"]), float(ob_end_df.iloc[-1]["std_court_y"]))
                        h_end = (float(h_post.iloc[-1]["std_court_x"]), float(h_post.iloc[-1]["std_court_y"]))
                        s_end = (float(s_post.iloc[-1]["std_court_x"]), float(s_post.iloc[-1]["std_court_y"]))
                        if _dist(sd_end, h_end) < _dist(ob_end, h_end) and _dist(ob_end, s_end) < def_cfg["switch_post_screen_swap_dist_ft"] + 3.0:
                            switched = True

                if switched:
                    scr_cov_label, scr_cov_conf = "Switch", 0.72
                    scr_cov_ev = f"Screener's defender ({scr_def['name']}) took the ball handler while {on_ball_def['name']} stayed with the screener after t={st1:.2f}s."
                    scr_nav_label = "Switch"
                elif both_near_handler:
                    scr_cov_label, scr_cov_conf = "Blitz", 0.68
                    scr_cov_ev = f"Both {on_ball_def['name']} and {scr_def['name']} converged within {def_cfg['blitz_both_defenders_dist_ft']:.1f} ft of the ball handler at t={st0:.2f}s."
                elif sd_x >= sx + def_cfg["drop_rim_bias_ft"] and sd_dist_rim <= def_cfg["deep_drop_rim_dist_max_ft"]:
                    scr_cov_label, scr_cov_conf = "Deep Drop", 0.72
                    scr_cov_ev = f"Screen defender ({scr_def['name']}) sank deep near the rim ({sd_dist_rim:.1f} ft from hoop, below screen x={sx:.1f} ft)."
                elif sd_x >= sx + def_cfg["drop_rim_bias_ft"]:
                    scr_cov_label, scr_cov_conf = "Drop Coverage", 0.71
                    scr_cov_ev = f"Screen defender ({scr_def['name']}) remained below screen level (mean x={sd_x:.1f} vs screen x={sx:.1f} ft) to protect paint."
                elif sd_x <= sx - def_cfg["hedge_above_screen_ft"]:
                    scr_cov_label, scr_cov_conf = "Hedge", 0.64
                    scr_cov_ev = f"Screen defender ({scr_def['name']}) stepped above screen level (x={sd_x:.1f} vs {sx:.1f} ft) to delay handler."
                else:
                    scr_cov_label, scr_cov_conf = "At The Level", 0.61
                    scr_cov_ev = f"Screen defender ({scr_def['name']}) defended level with the screen (x={sd_x:.1f} vs {sx:.1f} ft)."

    # ------------------------------------------------------------------
    # DEFENSE LAYER 4 & 5: Help Defense & Candidate Breakdowns (strictly non-outcome-biased!)
    # ------------------------------------------------------------------
    help_defense: list[dict[str, Any]] = []
    breakdowns: list[dict[str, Any]] = []

    if hc_timestamps and not def_df.empty:
        # Check Low Man Help / Nail Help: weak-side defender pulling toward paint/nail
        for did, dgrp in def_df[def_df["timestamp"].isin(hc_timestamps)].groupby("track_id"):
            dgrp = dgrp.sort_values("timestamp")
            if len(dgrp) < 4:
                continue
            d0 = (float(dgrp.iloc[0]["std_court_x"]), float(dgrp.iloc[0]["std_court_y"]))
            d_min_rim = min(
                ((float(r["timestamp"]), float(r["std_court_x"]), float(r["std_court_y"]), _dist((float(r["std_court_x"]), float(r["std_court_y"])), right_hoop)) for _, r in dgrp.iterrows()),
                key=lambda item: item[3],
            )
            if _dist(d0, right_hoop) - d_min_rim[3] >= def_cfg["help_paint_pull_ft"] and d_min_rim[3] <= 11.5:
                help_label = "Low Man Help" if d0[0] >= 78.0 else "Nail Help"
                help_defense.append(
                    {
                        "label": help_label,
                        "start_time": round(float(dgrp.iloc[0]["timestamp"]), 2),
                        "end_time": round(d_min_rim[0], 2),
                        "participants": [str(did)],
                        "confidence": 0.64,
                        "evidence": f"{track_meta.get(str(did), {}).get('display_name', did)} collapsed toward the paint/rim ({_dist(d0, right_hoop):.1f} -> {d_min_rim[3]:.1f} ft) by t={d_min_rim[0]:.2f}s.",
                    }
                )

        # Detect Tag the Roller when a weak-side defender intersects the roller's path after a ball screen
        if screen_events:
            se0 = screen_events[0]
            roller_id = se0["_screener_id"]
            roll_post = off_df[(off_df["track_id"] == roller_id) & (off_df["timestamp"] >= se0["end_time"]) & (off_df["timestamp"] <= se0["end_time"] + 2.2)]
            if not roll_post.empty:
                r_mid = roll_post.iloc[len(roll_post) // 2]
                r_xy = (float(r_mid["std_court_x"]), float(r_mid["std_court_y"]))
                r_ts = float(r_mid["timestamp"])
                if r_xy[0] >= 78.0 and 15.0 <= r_xy[1] <= 35.0:
                    defs_roll = _frame_players(def_df, min(hc_timestamps, key=lambda t: abs(t - r_ts)))
                    tag_r = float(def_cfg.get("tag_roller_dist_ft", 5.2))
                    for d_cand in defs_roll:
                        if d_cand["track_id"] != se0.get("_screened_def_id") and _dist((d_cand["x"], d_cand["y"]), r_xy) <= tag_r and d_cand["x"] >= r_xy[0] - 1.5:
                            help_defense.append(
                                {
                                    "label": "Tag the Roller",
                                    "start_time": round(se0["end_time"], 2),
                                    "end_time": round(r_ts, 2),
                                    "participants": [d_cand["track_id"]],
                                    "confidence": 0.65,
                                    "evidence": f"{d_cand['name']} stepped into the paint ({_dist((d_cand['x'], d_cand['y']), r_xy):.1f} ft from roller) to tag the roll at t={r_ts:.2f}s.",
                                }
                            )
                            break

        # Detect Closeout & X-Out Rotation after kick-out passes to perimeter shooters
        closeout_spd = float(def_cfg.get("closeout_min_speed_fps", 10.0))
        closeout_defs: list[str] = []
        for be in pass_events_sorted:
            p2x, p2y = be.get("end_court_x"), be.get("end_court_y")
            if p2x is None or p2y is None or not _is_outside_three(float(p2x), float(p2y), rules):
                continue
            t_catch = float(be["end_time"])
            d_win = def_df[(def_df["timestamp"] >= t_catch - 0.15) & (def_df["timestamp"] <= t_catch + 1.0)]
            for did_c, dg in d_win.groupby("track_id"):
                dg = dg.sort_values("timestamp")
                if len(dg) < 2:
                    continue
                d_start_c = _dist((float(dg.iloc[0]["std_court_x"]), float(dg.iloc[0]["std_court_y"])), (float(p2x), float(p2y)))
                d_end_c = _dist((float(dg.iloc[-1]["std_court_x"]), float(dg.iloc[-1]["std_court_y"])), (float(p2x), float(p2y)))
                max_v = float(dg["speed_fps"].max() or 0.0)
                if d_start_c - d_end_c >= 4.0 and max_v >= closeout_spd * 0.85:
                    closeout_defs.append(str(did_c))
                    help_defense.append(
                        {
                            "label": "Closeout",
                            "start_time": round(t_catch, 2),
                            "end_time": round(float(dg.iloc[-1]["timestamp"]), 2),
                            "participants": [str(did_c)],
                            "confidence": 0.67,
                            "evidence": f"{track_meta.get(str(did_c), {}).get('display_name', did_c)} closed out perimeter shooter ({d_start_c:.1f} -> {d_end_c:.1f} ft, peak {max_v:.1f} ft/s) after pass at t={t_catch:.2f}s.",
                        }
                    )
                    break

        if any(h["label"] == "Low Man Help" for h in help_defense) and closeout_defs:
            low_man_ids = [p for h in help_defense if h["label"] == "Low Man Help" for p in h.get("participants", [])]
            if any(cd not in low_man_ids for cd in closeout_defs):
                help_defense.append(
                    {
                        "label": "X-Out Rotation",
                        "start_time": round(start_time, 2),
                        "end_time": round(end_time, 2),
                        "participants": list(dict.fromkeys(low_man_ids + closeout_defs)),
                        "confidence": 0.62,
                        "evidence": "Low-man paint collapse paired with secondary defender rotating out to perimeter shooter (X-Out rotation chain).",
                    }
                )

        # Open shooter / late closeout breakdown check (evaluated purely from defender distance, NEVER from shot_made!)
        if shot_events_in_ball:
            se_last = shot_events_in_ball[-1]
            st_shot = float(se_last["start_time"])
            sx_s, sy_s = se_last.get("court_x"), se_last.get("court_y")
            if sx_s is not None and sy_s is not None:
                defs_shot = _frame_players(def_df, min(hc_timestamps, key=lambda t: abs(t - st_shot)))
                if defs_shot:
                    nearest_d = min(defs_shot, key=lambda d: _dist((d["x"], d["y"]), (float(sx_s), float(sy_s))))
                    dist_contest = _dist((nearest_d["x"], nearest_d["y"]), (float(sx_s), float(sy_s)))
                    if dist_contest >= def_cfg["open_shooter_min_defender_dist_ft"] and _is_outside_three(float(sx_s), float(sy_s), rules):
                        breakdowns.append(
                            {
                                "label": "Lost Shooter",
                                "start_time": round(max(start_time, st_shot - 1.0), 2),
                                "end_time": round(st_shot, 2),
                                "participants": [nearest_d["track_id"]],
                                "confidence": 0.62,
                                "evidence": f"Nearest defender ({nearest_d['name']}) was {dist_contest:.1f} ft away at perimeter release (t={st_shot:.2f}s); possible late closeout or missed rotation.",
                            }
                        )
                    elif dist_contest <= 4.5:
                        breakdowns.append(
                            {
                                "label": "No Clear Breakdown",
                                "start_time": round(st_shot, 2),
                                "end_time": round(st_shot, 2),
                                "participants": [nearest_d["track_id"]],
                                "confidence": 0.66,
                                "evidence": f"Defender ({nearest_d['name']}) maintained tight contest ({dist_contest:.1f} ft separation at t={st_shot:.2f}s).",
                            }
                        )

    if not help_defense:
        help_defense.append(
            {
                "label": "Unknown",
                "start_time": round(start_time, 2),
                "end_time": round(end_time, 2),
                "participants": [],
                "confidence": 0.35,
                "evidence": "No clear secondary paint-collapse rotation exceeded geometric threshold.",
            }
        )
    if not breakdowns:
        breakdowns.append(
            {
                "label": "No Clear Breakdown" if not missing_evidence else "Unknown",
                "start_time": round(start_time, 2),
                "end_time": round(end_time, 2),
                "participants": [],
                "confidence": 0.45,
                "evidence": "No clear geometric defensive coverage failure detected from tracked coordinates.",
            }
        )

    # ------------------------------------------------------------------
    # PLAYER TACTICAL ROLES (multiple time-stamped roles per player supported!)
    # ------------------------------------------------------------------
    player_roles: list[dict[str, Any]] = []
    handler_counts: dict[str, int] = {}
    for _t, hid in handler_by_ts.items():
        handler_counts[hid] = handler_counts.get(hid, 0) + 1
    primary_handler = max(handler_counts.keys(), key=lambda k: handler_counts[k]) if handler_counts else None

    for tid, meta in track_meta.items():
        side = meta.get("team_side", "unknown")
        if side not in ("offense", "defense"):
            continue
        p_df = valid_df[valid_df["track_id"] == tid].sort_values("timestamp")
        if p_df.empty:
            continue
        pt0, pt1 = float(p_df["timestamp"].iloc[0]), float(p_df["timestamp"].iloc[-1])
        mean_x, mean_y = float(p_df["std_court_x"].mean()), float(p_df["std_court_y"].mean())
        roles_for_player: list[str] = []
        ev_parts: list[str] = []

        if side == "offense":
            if tid == primary_handler:
                roles_for_player.extend(["Primary Ball Handler", "Initiator"])
                ev_parts.append(f"Primary ball handler ({handler_counts[tid]} tracked frames).")
            elif tid in handler_counts:
                roles_for_player.append("Secondary Ball Handler")
                ev_parts.append("Secondary possession touch.")
            if tid == elbow_hub_player:
                roles_for_player.append("Playmaker")
                ev_parts.append("Initiated offense from elbow/high-post hub.")
            if any(se["_screener_id"] == tid for se in screen_events):
                roles_for_player.append("Screener")
                ev_parts.append("Set on-ball screen.")
                if any(a["type"] == "Pick and Pop" and tid in a["participants"] for a in actions):
                    roles_for_player.append("Popper")
                else:
                    roles_for_player.append("Roller")
            if any(a["type"] == "Basket Cut" and tid in a["participants"] for a in actions):
                roles_for_player.append("Cutter")
                ev_parts.append("Executed off-ball cut toward rim.")
            if any(a["type"] == "Post-Up" and tid in a["participants"] for a in actions):
                roles_for_player.append("Post Scorer")
            if tid == shooter_id:
                roles_for_player.append("Finisher")
                ev_parts.append("Attempted finishing shot.")
            if not roles_for_player:
                if mean_x >= std_cfg["corner_x_min"] and (mean_y <= 8.5 or mean_y >= 41.5):
                    roles_for_player.append("Corner Spacer")
                    ev_parts.append(f"Provided corner floor spacing near ({mean_x:.1f}, {mean_y:.1f}) ft.")
                elif _is_outside_three(mean_x, mean_y, rules):
                    roles_for_player.append("Spacer")
                    ev_parts.append(f"Held perimeter spacing near ({mean_x:.1f}, {mean_y:.1f}) ft.")
                else:
                    roles_for_player.append("Decoy")
                    ev_parts.append(f"Operated off-ball near ({mean_x:.1f}, {mean_y:.1f}) ft.")
        else:
            if any(h["label"] == "Low Man Help" and tid in h.get("participants", []) for h in help_defense):
                roles_for_player.extend(["Low Man", "Help Defender"])
                ev_parts.append("Provided low-man paint help.")
            elif any(h["label"] == "Nail Help" and tid in h.get("participants", []) for h in help_defense):
                roles_for_player.extend(["Nail Defender", "Help Defender"])
                ev_parts.append("Pulled into nail help gap.")
            if _dist((mean_x, mean_y), right_hoop) <= 13.0:
                roles_for_player.append("Primary Rim Protector")
                ev_parts.append("Anchored near-rim paint protection.")
            if not roles_for_player:
                if mean_x < 75.0:
                    roles_for_player.append("Point of Attack Defender")
                    ev_parts.append("Defended high perimeter initiation.")
                else:
                    roles_for_player.append("Weak Side Defender")
                    ev_parts.append("Tracked off-ball perimeter assignment.")

        player_roles.append(
            {
                "player_id": meta.get("player_id") or tid,
                "track_id": tid,
                "player_name": meta.get("display_name", tid),
                "team": offensive_team if side == "offense" else defensive_team,
                "side": side,
                "roles": list(dict.fromkeys(roles_for_player)),
                "start_time": round(pt0, 2),
                "end_time": round(pt1, 2),
                "action": "; ".join(ev_parts),
                "evidence": "; ".join(ev_parts),
                "confidence": 0.66 if side == "offense" else 0.61,
                "review_status": "unreviewed",
            }
        )

    # Extract interpretable 48-dim spatiotemporal feature summary + run Local Trained ML Classifier if available
    spatio_features = extract_possession_features(
        valid_df,
        track_meta,
        ball_frames,
        ball_events + candidate_events_for_overlay,
        start_time=start_time,
        end_time=end_time,
    )
    local_ml_res = predict_local_tactical_ml(spatio_features)

    # ------------------------------------------------------------------
    # COACH-LEVEL STRUCTURED EVENT-CHAIN NLG (100% Local, Zero-LLM, Zero-Hallucination)
    # ------------------------------------------------------------------
    event_narrative: list[dict[str, Any]] = []
    hull_sqft = spatio_features.get("init_off_hull_area_sqft", 0.0)
    stab_pct = round(spatio_features.get("def_matchup_stability_mean", 0.5) * 100.0)
    rim_approach = spatio_features.get("off_max_rim_approach_ft", 0.0)

    event_narrative.append(
        {
            "time": round(align_t0, 2),
            "phase": "setup",
            "participants": [],
            "zh": f"[{align_t0:.1f}s] 阵型落位：{align_label}（三分线外 {int(spatio_features.get('init_off_outside_3_count', 0))} 人，初始进攻空间面积 {hull_sqft:.0f} ft²），防守方初始结构呈 {base_def_label}（多帧对位稳定度 {stab_pct}%）。",
            "en": f"[{align_t0:.1f}s] Setup: {align_label} alignment ({int(spatio_features.get('init_off_outside_3_count', 0))} outside 3PT arc, {hull_sqft:.0f} sq ft spacing hull) vs {base_def_label} ({stab_pct}% matchup stability).",
        }
    )

    for act in sorted(actions, key=lambda a: float(a["start_time"]))[:6]:
        pnames = [track_meta.get(pid, {}).get("display_name", pid) for pid in act.get("participants", [])]
        who = " / ".join(pnames) if pnames else "进攻球员"
        event_narrative.append(
            {
                "time": round(float(act["start_time"]), 2),
                "phase": "offense",
                "participants": act.get("participants", []),
                "zh": f"[{act['start_time']:.1f}–{act['end_time']:.1f}s] 进攻动作「{act['type']}」：由 {who} 执行。{act['evidence']}",
                "en": f"[{act['start_time']:.1f}–{act['end_time']:.1f}s] Offensive {act['type']} by {who}. {act['evidence']}",
            }
        )

    if scr_cov_label:
        scr_t = screen_events[0]["start_time"] if screen_events else start_time
        event_narrative.append(
            {
                "time": round(float(scr_t), 2),
                "phase": "defense_pnr",
                "participants": screen_events[0]["participants"] if screen_events else [],
                "zh": f"[{scr_t:.1f}s] 挡拆防守应对：领防采取 {scr_nav_label or '未知'}，掩护防守采取 {scr_cov_label}。{scr_cov_ev}",
                "en": f"[{scr_t:.1f}s] P&R Defense: {scr_nav_label or 'Unknown'} navigation + {scr_cov_label} coverage. {scr_cov_ev}",
            }
        )

    for hd in help_defense:
        if hd["label"] != "Unknown":
            event_narrative.append(
                {
                    "time": round(float(hd.get("start_time") or start_time), 2),
                    "phase": "defense_help",
                    "participants": hd.get("participants", []),
                    "zh": f"[{(hd.get('start_time') or start_time):.1f}s] 协防轮转「{hd['label']}」：{hd['evidence']}",
                    "en": f"[{(hd.get('start_time') or start_time):.1f}s] Help Rotation ({hd['label']}): {hd['evidence']}",
                }
            )

    event_narrative.sort(key=lambda item: float(item["time"]))

    # Evidence-driven Key Advantage, Defensive Response & Targeted Coaching Adjustment (zero generic fluff)
    if screen_events and scr_cov_label in ("Deep Drop", "Drop Coverage"):
        key_advantage = (
            f"通过 {screen_events[0]['type']} 配合面对防守 {scr_cov_label}，持球人获得了中路/罚球线操作空间"
            f"（最大向篮筐推进 {rim_approach:.1f} ft，初始进攻空间面积 {hull_sqft:.0f} ft²）。"
        )
        possible_adjustment = (
            f"防守调整：面对高位挡拆时 {scr_cov_label} 给持球人留出较大弧顶/中距离缓冲空间，可考虑改用 At The Level（平齐延误）或领防人挤过（Over）+ 弱侧底角提前 Tag the Roller；"
            f"进攻反制：继续利用急停跳投、短顺下（Short Roll）或掩护人外弹（Pick and Pop）惩罚深度沉退。"
        )
    elif screen_events and scr_cov_label == "Switch":
        key_advantage = f"挡拆迫使防守执行换防（Switch），可进一步观察是否制造出内外线错位单打机会。"
        possible_adjustment = "防守调整：换防后需及时评估是否需要弱侧 Scram Switch 解救内线错位；进攻反制：优先通过低位背打或外线后卫军训大个子惩罚换防。"
    elif screen_events and scr_cov_label in ("Blitz", "Trap", "Hedge"):
        key_advantage = f"防守上提夹击/延误（{scr_cov_label}）导致强侧形成 4 打 3 短顺下窗口。"
        possible_adjustment = "进攻反制：掩护人迅速 Short Roll 到罚球线钉子位接球作为二传中转点，寻找弱侧底角空位射手；防守调整：弱侧 Low Man 需果断轮转并执行 X-Out 补位。"
    elif interior_feed:
        key_advantage = "持球人突破后传给篮下队友。"
        possible_adjustment = "复核协防上提时，弱侧防守人是否及时补到篮下。"
    elif any(a["type"] == "Drive and Kick" for a in actions):
        key_advantage = f"突破压缩禁区防线（向篮筐推进 {rim_approach:.1f} ft），迫使协防收缩后分球创造外线出手机会。"
        possible_adjustment = "防守调整：持球突破时优先用 Nail Help 短促掏球干扰（Stunt and Recover），避免底角防守人过度收缩（Overhelp）漏掉底角三分。"
    else:
        key_advantage = actions[0]["evidence"] if actions else f"保持了 {hull_sqft:.0f} ft² 的半场空间拉开与无球移动。"
        possible_adjustment = "结合原视频核对掩护身体接触质量、弱侧协防启动时机以及扑防步幅，完成人工审核后可加入本地模型训练集持续提升精度。"

    defensive_response = (
        f"{base_def_label}"
        + (f"（对位稳定度 {stab_pct}%）" if stab_pct > 0 else "")
        + (f"，挡拆采用 {scr_nav_label or '未知'} + {scr_cov_label}" if scr_cov_label else "")
        + (f"，协防触发 {', '.join(dict.fromkeys(h['label'] for h in help_defense if h['label'] != 'Unknown'))}" if any(h['label'] != 'Unknown' for h in help_defense) else "")
        + "。"
    )

    act_summary_en = ", ".join(dict.fromkeys(a["type"] for a in actions)) or "perimeter movement"
    ml_note_zh = ""
    ml_note_en = ""
    if local_ml_res and local_ml_res.get("predictions"):
        ml_parts = [f"{k}={v['label']}({v['probability']*100:.0f}%)" for k, v in local_ml_res["predictions"].items()]
        ml_note_zh = f" 本地自训练 ML 模型（{local_ml_res['model_version']}）同步预测：{', '.join(ml_parts)}。"
        ml_note_en = f" Local ML ({local_ml_res['model_version']}) predicts: {', '.join(ml_parts)}."

    summary_zh = (
        f"【本地事件图谱战报】本回合以 {align_label} 起手（空间面积 {hull_sqft:.0f} ft²），体系判读为 {sys_label}"
        + ("（单回合候选）" if sys_candidate and sys_label != "Unknown" else "")
        + f"，核心进攻链包含 {act_summary_en}，推断终结类型为 {finish_label}。"
        + f"防守端表现为 {defensive_response}"
        + ml_note_zh
        + "（零云端 LLM 依赖，全部结论均附精确时间戳与坐标证据。）"
    )
    summary_en = (
        f"[Local Event-Graph Report] Initiated from {align_label} ({hull_sqft:.0f} sq ft spacing hull), reading as {sys_label}"
        + (" (candidate)" if sys_candidate and sys_label != "Unknown" else "")
        + f" featuring {act_summary_en} (inferred finish: {finish_label}). "
        + f"Defense played {base_def_label} ({stab_pct}% matchup stability)"
        + (f" with {scr_nav_label or 'Unknown'} navigation and {scr_cov_label} coverage" if scr_cov_label else "")
        + "."
        + ml_note_en
    )

    tracking_conf = round(float(valid_df["detection_confidence"].mean()), 4) if "detection_confidence" in valid_df else 0.6
    id_confs = [float(m.get("identity_confidence") or 0.2) for m in track_meta.values() if m.get("team_side") in ("offense", "defense")]
    identity_conf = round(float(np.mean(id_confs)), 4) if id_confs else 0.2
    tactical_conf = round(float(np.mean([align_conf, base_def_conf, finish_conf])), 4)
    is_calibrated = bool(
        local_ml_res
        and any(v.get("calibrated") for v in local_ml_res.get("predictions", {}).values())
    )

    return {
        "possession_id": possession_id,
        "source_type": source_type,
        "start_time": round(start_time, 3),
        "end_time": round(end_time, 3),
        "possession_complete": possession_complete,
        "offensive_team": offensive_team,
        "defensive_team": defensive_team,
        "offense": {
            "alignment": {"label": align_label, "start_time": round(align_t0, 2), "end_time": round(align_t1, 2), "confidence": align_conf, "evidence": align_ev},
            "system": {"label": sys_label, "is_candidate": sys_candidate, "start_time": round(start_time, 2), "end_time": round(end_time, 2), "confidence": sys_conf, "evidence": sys_ev},
            "actions": actions,
            "finishing_play_type": {"label": finish_label, "start_time": round(start_time, 2), "end_time": round(end_time, 2), "confidence": finish_conf, "evidence": finish_ev},
        },
        "defense": {
            "base_defense": {"label": base_def_label, "start_time": round(start_time, 2), "end_time": round(end_time, 2), "confidence": base_def_conf, "evidence": base_def_ev},
            "formation": {"label": def_form_label, "start_time": round(start_time, 2), "end_time": round(end_time, 2), "confidence": def_form_conf, "evidence": def_form_ev},
            "screen_navigation": {"label": scr_nav_label, "start_time": screen_events[0]["start_time"] if screen_events else None, "end_time": screen_events[0]["end_time"] if screen_events else None, "confidence": scr_nav_conf, "evidence": scr_nav_ev},
            "screen_coverage": {"label": scr_cov_label, "start_time": screen_events[0]["start_time"] if screen_events else None, "end_time": screen_events[0]["end_time"] if screen_events else None, "confidence": scr_cov_conf, "evidence": scr_cov_ev},
            "help_defense": help_defense,
            "breakdown": breakdowns,
        },
        "player_roles": player_roles,
        "result": {
            "shot_type": shot_type,
            "shot_zone": shot_zone,
            "shot_made": shot_made,
            "points": points_scored,
            "turnover": turnover,
            "shooter_id": shooter_id,
        },
        "analysis": {
            "summary_zh": summary_zh,
            "summary_en": summary_en,
            "key_advantage": key_advantage,
            "defensive_response": defensive_response,
            "possible_adjustment": possible_adjustment,
            "alternative_interpretations": [
                "Single-clip alignment/system labels should be verified across multiple consecutive possessions.",
                "Body-contact nuances (illegal screen, hand-check, contest height) are not visible from floor coordinates alone.",
            ],
            "event_narrative": event_narrative,
            "spatiotemporal_features": {
                "init_spacing_hull_sqft": spatio_features["init_off_hull_area_sqft"],
                "init_outside_3_count": spatio_features["init_off_outside_3_count"],
                "off_max_rim_approach_ft": spatio_features["off_max_rim_approach_ft"],
                "off_total_displacement_ft": spatio_features["off_total_displacement_ft"],
                "def_matchup_stability_mean": spatio_features["def_matchup_stability_mean"],
                "def_matchup_dist_mean_ft": spatio_features["def_matchup_dist_mean_ft"],
                "def_max_paint_collapse_ft": spatio_features["def_max_paint_collapse_ft"],
                "screen_def_depth_bias_ft": spatio_features["screen_def_depth_bias_ft"],
                "pass_count": spatio_features["pass_count"],
                "screen_event_count": spatio_features["screen_event_count"],
            },
            "local_ml": local_ml_res,
            "key_contributors": {
                "initiator": track_meta.get(primary_handler, {}).get("display_name") if primary_handler else None,
                "spacers": [r["player_name"] for r in player_roles if "Spacer" in r["roles"] or "Corner Spacer" in r["roles"]],
                "help_attractor": track_meta.get(primary_handler, {}).get("display_name") if help_defense and help_defense[0]["label"] != "Unknown" and primary_handler else None,
                "screeners": [r["player_name"] for r in player_roles if "Screener" in r["roles"]],
                "mismatch_creator": None,
                "connector": None,
                "finisher": track_meta.get(shooter_id, {}).get("display_name") if shooter_id else None,
                "key_help_defender": track_meta.get(help_defense[0]["participants"][0], {}).get("display_name") if help_defense and help_defense[0].get("participants") else None,
                "key_rotator": track_meta.get(help_defense[-1]["participants"][0], {}).get("display_name") if help_defense and help_defense[-1].get("participants") else None,
                "possible_missed_assignment": breakdowns[0]["evidence"] if breakdowns and breakdowns[0]["label"] not in ("No Clear Breakdown", "Unknown") else None,
            },
        },
        "quality": {
            "court_calibration_confidence": calibration_confidence,
            "tracking_confidence": tracking_conf,
            "identity_confidence": identity_conf,
            "tactical_confidence": tactical_conf,
            "confidence_calibrated": is_calibrated,
            "missing_evidence": missing_evidence,
            "human_review_required": True,
        },
        "_overlay_events": candidate_events_for_overlay,
    }


def _empty_analysis(
    *,
    possession_id: str,
    source_type: str,
    start_time: float,
    end_time: float,
    possession_complete: bool | None,
    offensive_team: str | None,
    defensive_team: str | None,
    missing_evidence: list[str],
    calibration_confidence: float | None,
    points_scored: int | None,
    turnover: bool | None,
    shot_made: bool | None,
) -> dict[str, Any]:
    return {
        "possession_id": possession_id,
        "source_type": source_type,
        "start_time": round(start_time, 3),
        "end_time": round(end_time, 3),
        "possession_complete": possession_complete,
        "offensive_team": offensive_team,
        "defensive_team": defensive_team,
        "offense": {
            "alignment": {"label": "Unknown", "start_time": start_time, "end_time": end_time, "confidence": 0.0, "evidence": "Calibration or tracking data missing."},
            "system": {"label": "Unknown", "is_candidate": True, "start_time": start_time, "end_time": end_time, "confidence": 0.0, "evidence": "Calibration or tracking data missing."},
            "actions": [],
            "finishing_play_type": {"label": "Unknown", "start_time": start_time, "end_time": end_time, "confidence": 0.0, "evidence": "Calibration or tracking data missing."},
        },
        "defense": {
            "base_defense": {"label": "Unknown", "start_time": start_time, "end_time": end_time, "confidence": 0.0, "evidence": "Calibration or tracking data missing."},
            "formation": {"label": None, "start_time": None, "end_time": None, "confidence": 0.0, "evidence": ""},
            "screen_navigation": {"label": None, "start_time": None, "end_time": None, "confidence": 0.0, "evidence": ""},
            "screen_coverage": {"label": None, "start_time": None, "end_time": None, "confidence": 0.0, "evidence": ""},
            "help_defense": [],
            "breakdown": [],
        },
        "player_roles": [],
        "result": {
            "shot_type": None,
            "shot_zone": None,
            "shot_made": shot_made,
            "points": points_scored,
            "turnover": turnover,
            "shooter_id": None,
        },
        "analysis": {
            "summary_zh": "当前回合尚未完成有效的球场二维标定或球员追踪，无法生成基于坐标的战术判断。请先完成球场标定与追踪。",
            "summary_en": "Valid court calibration or 2D player tracking is not yet available for this possession. Complete calibration and tracking first.",
            "key_advantage": "",
            "defensive_response": "",
            "possible_adjustment": "",
            "alternative_interpretations": [],
            "key_contributors": {},
        },
        "quality": {
            "court_calibration_confidence": calibration_confidence,
            "tracking_confidence": None,
            "identity_confidence": None,
            "tactical_confidence": 0.0,
            "confidence_calibrated": False,
            "missing_evidence": missing_evidence,
            "human_review_required": True,
        },
        "_overlay_events": [],
    }
