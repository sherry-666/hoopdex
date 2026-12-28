"""Unit tests for Structured Basketball Action Sequence (`ActionStep` play-by-play JSON)
and P005 sideline bench-bystander filtering.

Demonstrates exact deterministic assertions such as:
  X 持球 -> X 传球 Y -> Y 突破 -> Y 投篮
plus schema invariants, Drive & Kick, Off-ball Cut, API endpoint, and real NBA DB smoke checks.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.pipeline.action_recognizer import (
    ACTION_TYPES,
    ActionStep,
    build_action_sequence,
    build_action_sequence_from_tracking_payload,
    extract_action_tuples,
    format_action_sequence,
)
from app.pipeline.team_classifier import classify_tracks_by_team
from app.pipeline.tracker import ActiveTrack, KalmanBBoxFilter, TrackPoint


def _validate_sequence_schema(steps: list[ActionStep]) -> None:
    """Assert strict structural & chronological invariants on every ActionStep."""
    assert len(steps) >= 1
    prev_t = -1e9
    for idx, s in enumerate(steps, start=1):
        assert s.seq == idx, f"Expected monotonic seq={idx}, got {s.seq}"
        assert s.action in ACTION_TYPES, f"Unknown action enum: {s.action}"
        assert isinstance(s.label_zh, str) and len(s.label_zh) > 0
        assert isinstance(s.actor, str) and len(s.actor) > 0
        assert s.start_time >= prev_t - 1e-6, f"Non-monotonic start_time at seq={idx}: {s.start_time} < {prev_t}"
        assert s.end_time >= s.start_time - 1e-6
        assert 0.0 <= s.confidence <= 1.0
        # Must round-trip cleanly to JSON
        d = s.to_dict()
        roundtrip = json.loads(json.dumps(d, ensure_ascii=False))
        assert roundtrip["seq"] == idx and roundtrip["action"] == s.action
        prev_t = s.start_time


def test_structured_sequence_hold_pass_drive_shot() -> None:
    """Exact textbook sequence: X 持球 -> X 传球 Y -> Y 突破 -> Y 投篮 (unit-testable structured output)."""
    # Player X (Curry) holds ball at top of key (62, 25) from t=0.0..1.0s, passes to Y (Podziemski) at wing (66, 12)
    # Player Y drives sharply from (66, 12) -> paint (84, 22) over t=1.4..2.4s, then finishes layup at t=2.5s!
    traj_x = [(round(0.1 * k, 1), 62.0 + 0.1 * k, 25.0) for k in range(30)]
    traj_y: list[tuple[float, float, float]] = []
    for k in range(30):
        t = round(0.1 * k, 1)
        if t < 1.4:
            traj_y.append((t, 66.0, 12.0))
        elif t <= 2.4:
            frac = (t - 1.4) / 1.0
            traj_y.append((t, round(66.0 + 18.0 * frac, 2), round(12.0 + 10.0 * frac, 2)))
        else:
            traj_y.append((t, 84.5, 22.5))

    ball_tl: list[dict] = []
    for k in range(30):
        t = round(0.1 * k, 1)
        if t <= 1.0:
            ball_tl.append({"timestamp": t, "handler_key": "X", "court_x": 62.5, "court_y": 25.0, "ball_state": "dribbling", "confidence": 0.85})
        elif 1.4 <= t <= 2.4:
            py = next(p for p in traj_y if abs(p[0] - t) < 0.05)
            ball_tl.append({"timestamp": t, "handler_key": "Y", "court_x": py[1], "court_y": py[2], "ball_state": "dribbling", "confidence": 0.84})
        else:
            ball_tl.append({"timestamp": t, "handler_key": None, "court_x": 86.0, "court_y": 24.0, "ball_state": "shooting" if t > 2.4 else "passing", "confidence": 0.78})

    events = [
        {
            "event_type": "pass",
            "start_time": 1.0,
            "end_time": 1.4,
            "actor_key": "X",
            "target_key": "Y",
            "court_x": 62.5,
            "court_y": 25.0,
            "end_court_x": 66.0,
            "end_court_y": 12.0,
            "confidence": 0.84,
            "evidence": "X passed to Y on the wing",
        },
        {
            "event_type": "shot",
            "start_time": 2.5,
            "end_time": 3.0,
            "actor_key": "Y",
            "target_key": None,
            "court_x": 84.5,
            "court_y": 22.5,
            "end_court_x": 88.75,
            "end_court_y": 25.0,
            "shot_type": "Driving Layup",
            "shot_zone": "Restricted Area",
            "shot_made": True,
            "points": 2,
            "distance_ft": 4.9,
            "confidence": 0.88,
            "evidence": "Y finished driving layup",
        },
    ]

    steps = build_action_sequence(
        trajectories_by_key={"X": traj_x, "Y": traj_y},
        display_name_by_key={"X": "Curry", "Y": "Podziemski"},
        team_side_by_key={"X": "offense", "Y": "offense"},
        ball_timeline=ball_tl,
        events=events,
        offensive_direction="right",
    )
    _validate_sequence_schema(steps)

    # Assert exact canonical play sequence: Curry hold -> Curry pass Podziemski -> Podziemski drive -> Podziemski shot!
    tuples = extract_action_tuples(steps)
    assert tuples == [
        ("Curry", "hold_ball", None),
        ("Curry", "pass", "Podziemski"),
        ("Podziemski", "drive", None),
        ("Podziemski", "shot", None),
    ], f"Unexpected structured action sequence: {tuples}"

    drive_step = steps[2]
    assert drive_step.details["entered_paint"] is True
    assert drive_step.details["rim_approach_ft"] >= 15.0

    shot_step = steps[3]
    assert shot_step.details["shot_type"] == "Driving Layup"
    assert shot_step.details["shot_zone"] == "Restricted Area"
    assert shot_step.details["shot_made"] is True
    assert shot_step.details["points"] == 2

    lines_zh = format_action_sequence(steps, lang="zh")
    assert any("Curry" in ln and "传球" in ln and "Podziemski" in ln for ln in lines_zh)
    assert any("Podziemski" in ln and "突破" in ln for ln in lines_zh)
    assert any("Podziemski" in ln and "上篮" in ln and "命中 +2" in ln for ln in lines_zh)


def test_structured_sequence_drive_and_kick_corner_three_with_offball_cut() -> None:
    """Verify Drive -> Kickout Pass (`突破分球`) -> Corner Three (`接球投篮`) + off-ball Cut (`空切`)."""
    # Y drives from (68, 25) -> (82, 26) over t=0.0..1.2s, kicks out to Z in corner (91, 47.5),
    # while off-ball teammate C cuts hard from (68, 8) -> (84, 21) over t=0.4..1.4s!
    traj_y = [(round(0.1 * k, 1), round(68.0 + min(1.2, 0.1 * k) * 11.5, 2), 25.5) for k in range(25)]
    traj_z = [(round(0.1 * k, 1), 91.2, 47.8) for k in range(25)]
    traj_c: list[tuple[float, float, float]] = []
    for k in range(25):
        t = round(0.1 * k, 1)
        if t < 0.4:
            traj_c.append((t, 68.0, 8.0))
        elif t <= 1.4:
            f = (t - 0.4) / 1.0
            traj_c.append((t, round(68.0 + 16.0 * f, 2), round(8.0 + 13.0 * f, 2)))
        else:
            traj_c.append((t, 84.0, 21.0))

    ball_tl = [
        {"timestamp": round(0.1 * k, 1), "handler_key": "Y" if k <= 12 else ("Z" if 16 <= k <= 18 else None), "court_x": 75.0, "court_y": 25.5, "ball_state": "dribbling", "confidence": 0.8}
        for k in range(25)
    ]
    events = [
        {
            "event_type": "pass",
            "start_time": 1.2,
            "end_time": 1.6,
            "actor_key": "Y",
            "target_key": "Z",
            "court_x": 81.8,
            "court_y": 25.5,
            "end_court_x": 91.2,
            "end_court_y": 47.8,
            "confidence": 0.85,
            "evidence": "kickout to corner",
        },
        {
            "event_type": "shot",
            "start_time": 1.9,
            "end_time": 3.1,
            "actor_key": "Z",
            "target_key": None,
            "court_x": 91.2,
            "court_y": 47.8,
            "end_court_x": 88.75,
            "end_court_y": 25.0,
            "shot_type": "Catch and Shoot",
            "shot_zone": "Corner Three",
            "shot_made": True,
            "points": 3,
            "distance_ft": 22.9,
            "confidence": 0.88,
            "evidence": "corner three make",
        },
    ]

    steps = build_action_sequence(
        trajectories_by_key={"Y": traj_y, "Z": traj_z, "C": traj_c},
        display_name_by_key={"Y": "Podziemski", "Z": "Santos", "C": "Kuminga"},
        team_side_by_key={"Y": "offense", "Z": "offense", "C": "offense"},
        ball_timeline=ball_tl,
        events=events,
        offensive_direction="right",
    )
    _validate_sequence_schema(steps)

    # Confirm drive, off-ball cut, kickout pass, and corner-3 shot are ALL captured cleanly
    actions = [s.action for s in steps]
    assert "drive" in actions
    assert "cut" in actions
    pass_step = next(s for s in steps if s.action == "pass")
    assert pass_step.actor == "Podziemski" and pass_step.target == "Santos"
    assert pass_step.details["is_kickout"] is True
    assert pass_step.label_zh == "突破分球"
    cut_step = next(s for s in steps if s.action == "cut")
    assert cut_step.actor == "Kuminga"


def test_tracking_payload_adapter_reflects_manual_player_rename() -> None:
    """Verify `build_action_sequence_from_tracking_payload` immediately uses renamed player names."""
    payload = {
        "offensive_direction": "right",
        "tracks": [
            {"track_id": "tid_1", "track_num": 1, "display_name": "Nikola Jokic", "team_side": "offense"},
            {"track_id": "tid_2", "track_num": 2, "display_name": "Jamal Murray", "team_side": "offense"},
        ],
        "trajectories": {
            "tid_1": [{"timestamp": round(0.1 * k, 1), "court_x": 74.0, "court_y": 19.0} for k in range(15)],
            "tid_2": [{"timestamp": round(0.1 * k, 1), "court_x": 76.0, "court_y": 17.0} for k in range(15)],
        },
        "ball": [
            {"timestamp": round(0.1 * k, 1), "ball_handler_track_id": "tid_1" if k <= 5 else ("tid_2" if k >= 8 else None), "estimated_court_x": 75.0, "estimated_court_y": 18.0, "ball_state": "held", "confidence": 0.8}
            for k in range(15)
        ],
        "events": [
            {
                "event_type": "pass",
                "start_time": 0.5,
                "end_time": 0.8,
                "actor_track_id": "tid_1",
                "target_track_id": "tid_2",
                "court_x": 74.0,
                "court_y": 19.0,
                "end_court_x": 76.0,
                "end_court_y": 17.0,
                "confidence": 0.82,
                "evidence": "DHO",
            }
        ],
    }
    steps = build_action_sequence_from_tracking_payload(payload)
    _validate_sequence_schema(steps)
    pass_step = next(s for s in steps if s.action == "pass")
    assert pass_step.actor == "Nikola Jokic" and pass_step.target == "Jamal Murray"
    assert pass_step.details["is_handoff"] is True
    assert pass_step.label_zh == "手递手传球"


def test_p005_mid_sideline_bench_bystander_filtered_while_corner3_preserved() -> None:
    """Regression (P005 White #B8): Stationary 3-frame bench/coach bystander at mid-sideline (31.9, 2.2)
    must be classified as bench_or_crowd, while corner-3 shooter at baseline (92.8, 48.2) stays on court!
    """
    white_crop = np.full((40, 30, 3), (240, 240, 240), dtype=np.uint8)
    navy_crop = np.full((40, 30, 3), (135, 65, 30), dtype=np.uint8)

    def _mk(num: int, cx: float, cy: float, n_obs: int, crop: np.ndarray, span: float = 4.0) -> ActiveTrack:
        pts = [
            TrackPoint(
                timestamp=round(0.1 * k, 1),
                frame_index=k,
                bbox=(100, 100, 150, 250),
                foot_x=125,
                foot_y=250,
                detection_confidence=0.85,
                observation_state="observed" if k < n_obs else "interpolated",
                court_x=cx + (span * k / max(1, n_obs - 1) if k < n_obs else span),
                court_y=cy,
            )
            for k in range(max(n_obs, 10))
        ]
        return ActiveTrack(
            track_num=num,
            kf=KalmanBBoxFilter((100, 100, 150, 250)),
            appearance=np.zeros(30, dtype=np.float32),
            jersey_lab=None,
            torso_crops=[crop] * 3,
            player_votes=n_obs,
            last_timestamp=1.5,
            points=pts,
        )

    t_bench = _mk(24, 31.9, 2.2, n_obs=3, crop=white_crop, span=0.4)  # P005 top-sideline bench ghost!
    t_corner = _mk(11, 92.5, 48.2, n_obs=20, crop=white_crop, span=1.5)  # Real corner-3 shooter!
    t_def = _mk(1, 75.0, 25.0, n_obs=20, crop=navy_crop, span=6.0)

    res = classify_tracks_by_team(
        [t_bench, t_corner, t_def],
        home_color_hex="#FFFFFF",
        away_color_hex="#1D428A",
        has_native_basketball_classes=True,
    )
    assert res[24].team_side == "bench_or_crowd", f"Mid-sideline bench bystander #24 should be filtered, got {res[24]}"
    assert res[11].team_side == "offense", f"Baseline corner-3 shooter #11 must stay on court, got {res[11]}"


def test_hard_five_per_team_physical_occupancy_cap() -> None:
    """Regression (P005 t=45.55s 6 white dots): Phase 3 must strictly guarantee <= 5 active players
    per team at EVERY timestamp, pruning low-observation/interpolated phantom 6th/7th tracks.
    """
    from app.pipeline.spatiotemporal_imputer import reconnect_and_impute_tracks

    times = [round(45.0 + 0.1 * k, 1) for k in range(15)]

    def _mk_tr(num: int, xy: tuple[float, float], obs_n: int) -> ActiveTrack:
        pts = [
            TrackPoint(
                timestamp=t,
                frame_index=k,
                bbox=(100, 100, 150, 250),
                foot_x=125,
                foot_y=250,
                detection_confidence=0.88 if k < obs_n else 0.50,
                observation_state="observed" if k < obs_n else "interpolated",
                court_x=xy[0],
                court_y=xy[1],
            )
            for k, t in enumerate(times)
        ]
        return ActiveTrack(
            track_num=num,
            kf=KalmanBBoxFilter((100, 100, 150, 250)),
            appearance=np.ones(30, dtype=np.float32) / np.sqrt(30.0),
            jersey_lab=np.array([210.0, 128.0, 128.0], dtype=np.float32),
            last_timestamp=times[-1],
            points=pts,
        )

    # 5 real white defenders + 2 phantom interpolated extras (t#14 obs=2, t#17 obs=6 overlapping t#5)
    tracks = [
        _mk_tr(2, (20.0, 38.0), obs_n=15),
        _mk_tr(4, (14.0, 17.0), obs_n=15),
        _mk_tr(5, (29.0, 29.0), obs_n=12),
        _mk_tr(6, (8.0, 34.0), obs_n=15),
        _mk_tr(18, (18.0, 10.0), obs_n=14),
        _mk_tr(14, (29.4, 14.6), obs_n=2),   # Phantom obs=2!
        _mk_tr(17, (30.5, 28.0), obs_n=6),   # Overlapping interpolated 6th!
    ]
    sides = {t.track_num: "defense" for t in tracks}
    out_tracks, _merged, _stats = reconnect_and_impute_tracks(
        tracks, sides, times, offensive_direction="left", court_standard="NBA"
    )

    # Verify <= 5 defense players at EVERY single timestamp AND phantom t#14 is dropped completely!
    out_nums = {t.track_num for t in out_tracks}
    assert 14 not in out_nums, f"Low-observation phantom track #14 should be dropped: {out_nums}"
    for ts in times:
        active_at_t = [
            t.track_num for t in out_tracks
            if any(abs(p.timestamp - ts) < 0.02 and p.court_x is not None for p in t.points)
        ]
        assert len(active_at_t) <= 5, f"More than 5 defense players active at t={ts}: {active_at_t}"

    # Verify continuous primary tracks (#2, #4, #6) suffered ZERO mid-track holes / blinking!
    out_by_num = {t.track_num: t for t in out_tracks}
    for primary_num in (2, 4, 6):
        assert len(out_by_num[primary_num].points) == len(times), f"Primary track #{primary_num} got mid-track hole!"
    # Overlapping duplicate #17 (1.8ft from #5) should yield instead of poking holes in #5 or #18
    assert 17 not in out_by_num or len(out_by_num[17].points) < len(times)


def test_shadowed_dark_navy_corner_player_preserved_by_empirical_centroid() -> None:
    """Regression (P005 t#8 upper-corner Blue #A4): Dark-navy Denver jersey standing in shadowed
    upper corner (7.6, 3.5) reads RGB (59,50,68) (>80 LAB from bright royal hex #1d4ed8), so the
    perimeter uniform gate MUST compare against empirical interior team centroids and keep them on court!
    """
    # OpenCV BGR format!
    shadowed_navy_bgr = np.full((40, 30, 3), (68, 50, 59), dtype=np.uint8)
    interior_navy_bgr = np.full((40, 30, 3), (83, 58, 55), dtype=np.uint8)
    white_bgr = np.full((40, 30, 3), (235, 235, 235), dtype=np.uint8)
    neon_green_bgr = np.full((40, 30, 3), (40, 230, 50), dtype=np.uint8)

    def _mk(num: int, cx: float, cy: float, crop: np.ndarray, span: float = 5.0) -> ActiveTrack:
        pts = [
            TrackPoint(
                timestamp=round(0.1 * k, 1),
                frame_index=k,
                bbox=(620, 165, 680, 290),
                foot_x=650,
                foot_y=290,
                detection_confidence=0.88,
                observation_state="observed",
                court_x=cx + span * k / 20.0,
                court_y=cy,
            )
            for k in range(20)
        ]
        return ActiveTrack(
            track_num=num,
            kf=KalmanBBoxFilter((620, 165, 680, 290)),
            appearance=np.zeros(30, dtype=np.float32),
            jersey_lab=None,
            torso_crops=[crop] * 4,
            player_votes=20,
            last_timestamp=2.0,
            points=pts,
        )

    t_corner_blue = _mk(8, 7.6, 3.5, shadowed_navy_bgr, span=4.0)
    t_interior_blue = _mk(7, 15.0, 20.0, interior_navy_bgr, span=6.0)
    t_interior_white = _mk(4, 15.0, 23.0, white_bgr, span=6.0)
    t_sideline_staff = _mk(99, 25.0, 1.5, neon_green_bgr, span=4.0)

    res = classify_tracks_by_team(
        [t_corner_blue, t_interior_blue, t_interior_white, t_sideline_staff],
        home_color_hex="#1d4ed8",
        away_color_hex="#f8fafc",
        has_native_basketball_classes=True,
    )
    assert res[8].team_side == "offense", f"Upper-corner dark-navy player #8 must stay offense, got {res[8]}"
    assert res[99].team_side == "bench_or_crowd", f"Neon-green sideline staff #99 should be filtered, got {res[99]}"


def test_left_attacking_screen_overlay_coords_unmirrored() -> None:
    """Regression (P001/P005/P006/P008): When offensive_direction == 'left', screen/drive/cut overlay
    events produced by tactical_rules must be un-mirrored back to raw left-half court coordinates (<47ft),
    NEVER floating on the empty right half (>70ft).
    """
    import pandas as pd
    from app.pipeline.tactical_rules import analyze_possession_rules

    rows = []
    # Offense attacking LEFT (raw x in [12..25], std_court_x = 94 - raw_x in [69..82])
    for k in range(15):
        t = round(0.1 * k, 1)
        # Screener stationary at raw (16, 20) -> std (78, 30)
        rows.append({"track_id": "off_scr", "timestamp": t, "court_x": 16.0, "court_y": 20.0, "std_court_x": 78.0, "std_court_y": 30.0, "speed_fps": 0.5, "velocity_x": 0.0, "velocity_y": 0.0})
        # Ball handler driving past screener at raw (19 -> 13, 21) -> std (75 -> 81, 29)
        hx = 19.0 - 0.5 * k
        rows.append({"track_id": "off_bh", "timestamp": t, "court_x": hx, "court_y": 21.0, "std_court_x": 94.0 - hx, "std_court_y": 29.0, "speed_fps": 6.0, "velocity_x": -5.0, "velocity_y": 0.0})
        # Defender right next to screener at raw (15, 20.5) -> std (79, 29.5)
        rows.append({"track_id": "def_1", "timestamp": t, "court_x": 15.0, "court_y": 20.5, "std_court_x": 79.0, "std_court_y": 29.5, "speed_fps": 3.0, "velocity_x": 0.0, "velocity_y": 0.0})

    df = pd.DataFrame(rows)
    tmeta = {
        "off_scr": {"team_side": "offense", "display_name": "Jokic"},
        "off_bh": {"team_side": "offense", "display_name": "Murray"},
        "def_1": {"team_side": "defense", "display_name": "Horford"},
    }
    ball_frames = [{"timestamp": round(0.1 * k, 1), "ball_handler_track_id": "off_bh", "estimated_court_x": 19.0 - 0.5 * k, "estimated_court_y": 21.0} for k in range(15)]
    out = analyze_possession_rules(
        possession_id="P_LEFT",
        source_type="highlights",
        start_time=0.0,
        end_time=1.5,
        possession_complete=True,
        offensive_team="DEN",
        defensive_team="GSW",
        tracks_df=df,
        track_meta=tmeta,
        ball_frames=ball_frames,
        ball_events=[],
    )
    overlays = out.get("_overlay_events", [])
    screens = [e for e in overlays if e["event_type"] == "screen"]
    assert len(screens) >= 1, f"Expected left-half screen event, got {overlays}"
    for sc in screens:
        assert sc["court_x"] < 47.0, f"Left-offense screen mirrored to right half! {sc}"
        assert abs(sc["court_x"] - 16.0) < 3.0 and abs(sc["court_y"] - 20.0) < 3.0


def test_painted_key_auto_calibrator_detects_purple_nba_key() -> None:
    """Verify multi-arena `opencv-painted-key-v3` automatically calibrates a non-yellow NBA key
    (e.g. Lakers purple key at Crypto.com Arena) using perspective 4-edge Huber corner refinement.
    """
    import cv2
    from app.pipeline.court_calibration import attempt_auto_court_calibration

    img = np.full((720, 1280, 3), (25, 22, 22), dtype=np.uint8)
    # Warm light hardwood broadcast court polygon (BGR)
    wood_poly = np.array([[220, 210], [1100, 210], [1260, 595], [40, 595]], dtype=np.int32)
    cv2.fillConvexPoly(img, wood_poly, (165, 200, 225))
    # Lakers vivid purple RIGHT painted key trapezoid (BGR ~(155, 45, 105), right baseline slants down-right)
    key_poly = np.array([[770, 315], [1030, 315], [1120, 465], [810, 465]], dtype=np.int32)
    cv2.fillConvexPoly(img, key_poly, (155, 45, 105))
    cv2.polylines(img, [key_poly], True, (240, 240, 240), 2)

    res = attempt_auto_court_calibration(img, court_standard="NBA", rim_bbox=(1040, 200, 1075, 230))
    assert res is not None and res.is_valid, "Painted-key calibrator should calibrate Lakers purple key"
    assert res.method_version == "opencv-painted-key-v3"
    assert res.landmark_ids[0].startswith("rp_")
    assert res.confidence >= 0.70


def test_painted_key_perspective_filter_rejects_occluded_skewed_quad() -> None:
    """Regression (PHI @ LAL P002 t=13.5s & t=16.2s): Occluded painted-key quads with inverted/exaggerated
    taper (`bot/top > 1.32`) or diverging baseline/FT edges must be rejected by `_attempt_painted_key_calibration`
    so bad keyframes never poison fast-break Homography propagation.
    """
    import cv2
    from app.pipeline.court_calibration import _attempt_painted_key_calibration

    img = np.full((720, 1280, 3), (25, 22, 22), dtype=np.uint8)
    wood_poly = np.array([[220, 210], [1100, 210], [1260, 595], [40, 595]], dtype=np.int32)
    cv2.fillConvexPoly(img, wood_poly, (165, 200, 225))
    # Severely skewed occluded right key (mimics P002 t=16.2s: bot_w/top_w = 1.66, left edge slants wrong way!)
    bad_key = np.array([[736, 310], [1034, 292], [1162, 386], [666, 414]], dtype=np.int32)
    cv2.fillConvexPoly(img, bad_key, (155, 45, 105))

    res = _attempt_painted_key_calibration(img, court_standard="NBA")
    assert res is None, f"Occluded skewed key with bot/top=1.66 must be rejected, got {res}"


def test_projective_fast_break_homography_bidirectional_smooth_pan() -> None:
    """Regression (PHI @ LAL P002 mid-court fast break): Projective SIFT + smoothstep bidirectional
    Homography blending must track rapid broadcast pans (>50px/frame) with zero midpoint hard-switch jump.
    """
    import cv2
    from app.pipeline.court_calibration import propagate_homographies_with_camera_motion

    rng = np.random.default_rng(42)
    # Build a rich textured wide panorama (simulating 94-ft NBA arena floor + logos) and pan 45px/frame across 17 frames
    pano_w, pano_h = 2200, 540
    pano = rng.integers(90, 210, size=(pano_h, pano_w, 3), dtype=np.uint8)
    # Draw crisp geometric court markers so SIFT has abundant repeatable keypoints
    for gx in range(80, pano_w - 80, 110):
        for gy in range(80, pano_h - 80, 90):
            cv2.rectangle(pano, (gx - 18, gy - 14), (gx + 18, gy + 14), (240, 220, 60), 2)
            cv2.circle(pano, (gx, gy), 9, (60, 40, 180), -1)

    view_w, view_h = 960, 540
    step_px = 45.0  # Faster than old 0.08*w cap when scaled, tests rapid fast-break pan
    ft_per_px = 94.0 / pano_w
    frames: list[tuple[float, np.ndarray]] = []
    for k in range(17):
        x0 = int(round(80 + k * step_px))
        crop = pano[:, x0 : x0 + view_w].copy()
        frames.append((round(k * 0.1, 2), crop))

    # True linear image->court Homographies at first (t=0.0) and last (t=1.6) keyframes,
    # with a realistic 1.5-ft endpoint disagreement to verify smooth bidirectional blending (zero midpoint jump!)
    H_start = np.array(
        [[ft_per_px, 0.0, 80.0 * ft_per_px], [0.0, 50.0 / pano_h, 0.0], [0.0, 0.0, 1.0]],
        dtype=np.float64,
    )
    H_end = np.array(
        [[ft_per_px, 0.0, (80.0 + 16 * step_px) * ft_per_px + 1.5], [0.0, 50.0 / pano_h, 0.0], [0.0, 0.0, 1.0]],
        dtype=np.float64,
    )
    h_map = propagate_homographies_with_camera_motion(frames, [(0.0, H_start), (1.6, H_end)], scale_to_orig=1.0)
    assert len(h_map) == len(frames)

    centers_x: list[float] = []
    for ts, _ in frames:
        H_t, _conf = h_map[ts]
        v = H_t @ np.array([view_w * 0.5, view_h * 0.5, 1.0], dtype=np.float64)
        centers_x.append(float(v[0] / v[2]))

    # Every frame-to-frame step must move monotonically forward ~2.0 ft with ZERO midpoint discontinuity!
    deltas = [centers_x[i] - centers_x[i - 1] for i in range(1, len(centers_x))]
    assert all(1.2 <= d <= 3.0 for d in deltas), f"Non-smooth fast-break pan deltas: {[round(d, 2) for d in deltas]}"
    assert max(deltas) - min(deltas) < 1.2, f"Midpoint jump detected in pan deltas: {[round(d, 2) for d in deltas]}"


def test_same_color_apron_baseline_cut_calibrates_green_and_blue_arenas() -> None:
    """Regression (TD Garden Green+Green & MSG Blue+Blue): When an NBA arena paints both the key and
    the baseline apron the same color, the white-baseline Hough cut must isolate the 19x16 ft key cleanly!
    """
    import cv2
    from app.pipeline.court_calibration import attempt_auto_court_calibration

    for arena_name, paint_bgr in (("TD_Garden_Green", (60, 145, 35)), ("MSG_Blue", (165, 72, 22))):
        img = np.full((720, 1280, 3), (22, 20, 20), dtype=np.uint8)
        # Warm hardwood floor
        wood_poly = np.array([[180, 175], [1050, 175], [1230, 595], [35, 595]], dtype=np.int32)
        cv2.fillConvexPoly(img, wood_poly, (165, 200, 225))
        # Same-color RIGHT baseline apron connected to right painted key across the slanted white baseline
        apron_poly = np.array([[930, 175], [1145, 175], [1275, 595], [1165, 595]], dtype=np.int32)
        cv2.fillConvexPoly(img, apron_poly, paint_bgr)
        # Right painted key trapezoid touching the baseline (930->1165 slanted at ~59 deg)
        # Baseline x at y=315 is ~1008, at y=465 is ~1092
        key_poly = np.array([[745, 315], [1008, 315], [1092, 465], [785, 465]], dtype=np.int32)
        cv2.fillConvexPoly(img, key_poly, paint_bgr)
        # Crisp white baseline separating same-color key and apron (3px wide, just like real NBA broadcasts!)
        cv2.line(img, (930, 175), (1165, 595), (248, 248, 248), 4)
        cv2.polylines(img, [key_poly], True, (245, 245, 245), 2)

        res = attempt_auto_court_calibration(img, court_standard="NBA")
        assert res is not None and res.is_valid, f"{arena_name} same-color key+apron failed auto-calibration!"
        assert res.method_version == "opencv-painted-key-v3"
        assert res.landmark_ids[0].startswith("rp_")

    # Pale bleached-maple MSG-style spotlight floor (low saturation S~7) + same-color LEFT blue key & apron
    # Regression for MSG_STEAL_SLAM t=2.0-4.4s where interior paint diluted `wood_around` below 0.20!
    img_pale = np.full((720, 1280, 3), (22, 20, 20), dtype=np.uint8)
    wood_pale = np.array([[180, 175], [1080, 175], [1245, 595], [35, 595]], dtype=np.int32)
    cv2.fillConvexPoly(img_pale, wood_pale, (212, 218, 224))  # Low-sat pale maple (HSV S ~ 7, V ~ 224)
    apron_l = np.array([[135, 175], [350, 175], [115, 595], [5, 595]], dtype=np.int32)
    cv2.fillConvexPoly(img_pale, apron_l, (165, 72, 22))
    key_l = np.array([[272, 315], [535, 315], [495, 465], [188, 465]], dtype=np.int32)
    cv2.fillConvexPoly(img_pale, key_l, (165, 72, 22))
    cv2.line(img_pale, (350, 175), (115, 595), (248, 248, 248), 4)
    cv2.polylines(img_pale, [key_l], True, (245, 245, 245), 2)
    res_pale = attempt_auto_court_calibration(img_pale, court_standard="NBA")
    assert res_pale is not None and res_pale.is_valid, "Pale bleached-maple MSG left key must calibrate cleanly!"
    assert res_pale.method_version == "opencv-painted-key-v3"
    assert res_pale.landmark_ids[0].startswith("lp_")


def test_layer2_kinematic_vertical_block_and_rim_finish_dunk() -> None:
    """Regression (MSG Wemby Block & PHI@LAL P004 / OG Slam):
    1. A paint shot deflected >=48px away from the rim while a defender is adjacent triggers a kinematic
       block even without native `shot_block` pose and marks the shot MISSED.
    2. A tight rim-entry finish with `ball_in_basket` & high-elevation attacker is classified as Dunk MADE +2.
    """
    from app.pipeline.action_recognizer import recognize_layer2_actions
    from app.pipeline.ball_tracker import track_basketball_and_events
    from app.pipeline.detector import Detection

    dummy_frame = np.full((540, 960, 3), (120, 150, 170), dtype=np.uint8)
    # Identity-like image->court scaling (960px -> 94ft, 540px -> 50ft)
    H = np.array([[94.0 / 960.0, 0.0, 0.0], [0.0, 50.0 / 540.0, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)

    # --- Case 1: Clean vertical block (Wemby denies KAT in Restricted Area, left hoop at x=5.25ft -> px~54) ---
    times_b = [round(k * 0.1, 1) for k in range(12)]
    frames_b = [(t, k, dummy_frame, 1.0) for k, t in enumerate(times_b)]
    hmap_b = {t: (H, 1.0) for t in times_b}
    rim_x, rim_y = 120.0, 170.0
    # Shooter at (190, 290) -> court (~18.6, 26.8 -> wait put shooter near left RA: x=150 -> ~14.7ft, d_hoop~9.5ft)
    sh_pts = [
        TrackPoint(timestamp=t, frame_index=k, bbox=(150, 230, 210, 360), foot_x=180, foot_y=360,
                   detection_confidence=0.9, observation_state="observed", court_x=12.0, court_y=25.0)
        for k, t in enumerate(times_b)
    ]
    def_pts = [
        TrackPoint(timestamp=t, frame_index=k, bbox=(140, 165, 200, 350), foot_x=170, foot_y=350,
                   detection_confidence=0.9, observation_state="observed", court_x=10.5, court_y=24.5)
        for k, t in enumerate(times_b)
    ]
    tr_sh = ActiveTrack(track_num=1, kf=KalmanBBoxFilter((150, 230, 210, 360)), appearance=np.zeros(30, np.float32), jersey_lab=None, last_timestamp=times_b[-1], points=sh_pts)
    tr_df = ActiveTrack(track_num=2, kf=KalmanBBoxFilter((140, 165, 200, 350)), appearance=np.zeros(30, np.float32), jersey_lab=None, last_timestamp=times_b[-1], points=def_pts)

    # Ball trajectory: held -> rises steeply above shooter toward rim -> blocked at [175,165] -> deflected right to [245,155]
    ball_seq = [
        (178, 285), (178, 280), (176, 265), (174, 218),  # t=0.3: kinematic release above head (by1=230), vy<-250 toward rim!
        (172, 175), (178, 162), (198, 152), (222, 150), (248, 160), (265, 195), (275, 240), (280, 280),
    ]
    dets_b: dict[float, list[Detection]] = {}
    for k, t in enumerate(times_b):
        bx, by = ball_seq[k]
        dets_b[t] = [
            Detection(bbox=(rim_x - 18, rim_y - 8, rim_x + 18, rim_y + 8), score=0.88, class_id=7, label="rim"),
            Detection(bbox=(bx - 9, by - 9, bx + 9, by + 9), score=0.80, class_id=0, label="basketball"),
        ]
    bf_b, bev_b = track_basketball_and_events(
        frames_b, dets_b, [tr_sh, tr_df], hmap_b,
        team_side_by_num={1: "offense", 2: "defense"}, offensive_direction="left", has_native_basketball_detector=True,
    )
    l2_b = recognize_layer2_actions(
        tracks=[tr_sh, tr_df], detections_by_ts=dets_b, ball_frames=bf_b, ball_events=bev_b,
        team_side_by_num={1: "offense", 2: "defense"}, offensive_direction="left",
    )
    assert len(l2_b.blocks) >= 1, f"Expected kinematic vertical block, got events={bev_b}"
    assert l2_b.blocks[0].actor_track_num == 2
    assert l2_b.shots and l2_b.shots[0].shot_made is False

    # --- Case 2: Tight rim-entry Dunk with ball_in_basket & high-elevation attacker (no parabolic jump_shot!) ---
    times_d = [round(k * 0.1, 1) for k in range(8)]
    frames_d = [(t, k, dummy_frame, 1.0) for k, t in enumerate(times_d)]
    hmap_d = {t: (H, 1.0) for t in times_d}
    dunk_pts = [
        TrackPoint(timestamp=t, frame_index=k, bbox=(105, 168 if k >= 3 else 220, 165, 340), foot_x=135, foot_y=340,
                   detection_confidence=0.9, observation_state="observed", court_x=max(7.0, 14.0 - 1.5 * k), court_y=25.0)
        for k, t in enumerate(times_d)
    ]
    tr_dk = ActiveTrack(track_num=10, kf=KalmanBBoxFilter((105, 220, 165, 340)), appearance=np.zeros(30, np.float32), jersey_lab=None, last_timestamp=times_d[-1], points=dunk_pts)
    ball_dk = [(195, 250), (170, 230), (148, 200), (124, 166), (122, 195), (123, 240), (125, 290), (130, 320)]
    dets_d: dict[float, list[Detection]] = {}
    for k, t in enumerate(times_d):
        bx, by = ball_dk[k]
        dlist = [
            Detection(bbox=(rim_x - 18, rim_y - 8, rim_x + 18, rim_y + 8), score=0.88, class_id=7, label="rim"),
            Detection(bbox=(bx - 9, by - 9, bx + 9, by + 9), score=0.78, class_id=0, label="basketball"),
        ]
        if k in (3, 4):
            dlist.append(Detection(bbox=(rim_x - 18, rim_y - 4, rim_x + 18, rim_y + 26), score=0.62, class_id=1, label="ball_in_basket"))
        dets_d[t] = dlist
    bf_d, bev_d = track_basketball_and_events(
        frames_d, dets_d, [tr_dk], hmap_d,
        team_side_by_num={10: "offense"}, offensive_direction="left", has_native_basketball_detector=True,
    )
    l2_d = recognize_layer2_actions(
        tracks=[tr_dk], detections_by_ts=dets_d, ball_frames=bf_d, ball_events=bev_d,
        team_side_by_num={10: "offense"}, offensive_direction="left",
    )
    assert l2_d.shots, f"Expected rim-entry Dunk shot, got events={bev_d}"
    assert l2_d.shots[0].shot_type == "Dunk", f"Expected Dunk, got {l2_d.shots[0]}"
    assert l2_d.shots[0].shot_made is True and l2_d.shots[0].points == 2





