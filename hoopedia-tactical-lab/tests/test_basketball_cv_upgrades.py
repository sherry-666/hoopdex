"""Unit tests for basketball 10-class ONNX fusion, RF-DETR Keypoint court calibrator,
HUD-masked broadcast scorebug OCR, and commercial-safe Colab training kit.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import cv2
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.pipeline.court_calibration import (
    CourtKeypointOnnxCalibrator,
    get_default_court_keypoint_schema,
)
from app.pipeline.detector import (
    BB_BALL_ID,
    BB_BALL_IN_BASKET_ID,
    BB_NUMBER_ID,
    BB_PLAYER_ID,
    BB_PLAYER_JUMPSHOT_ID,
    BB_PLAYER_POSS_ID,
    BB_REFEREE_ID,
    BB_RIM_ID,
    _merge_basketball_10class,
    get_detector,
)
from app.pipeline.ocr_identity import propose_player_identity
from app.pipeline.scene_detector import parse_broadcast_scorebug
from app.pipeline.spatiotemporal_imputer import (
    get_spatiotemporal_imputer,
    reconnect_and_impute_tracks,
)
from app.pipeline.tracker import ActiveTrack, KalmanBBoxFilter, TrackPoint


def test_basketball_10class_fusion_and_mode_selection() -> None:
    raw = [
        # Player + overlapping player-in-possession should merge into ONE person with action_tag="in_possession"
        (BB_PLAYER_ID, 0.91, (100.0, 200.0, 170.0, 380.0)),
        (BB_PLAYER_POSS_ID, 0.86, (104.0, 202.0, 168.0, 378.0)),
        # Shooter detected ONLY as jump-shot still becomes a tracked "person" with action_tag="jump_shot"
        (BB_PLAYER_JUMPSHOT_ID, 0.82, (400.0, 180.0, 465.0, 350.0)),
        # Referee overlapping weaker player box deduplicates to referee only
        (BB_REFEREE_ID, 0.90, (700.0, 220.0, 755.0, 390.0)),
        (BB_PLAYER_ID, 0.55, (702.0, 222.0, 754.0, 388.0)),
        # Core basketball objects
        (BB_BALL_ID, 0.78, (150.0, 260.0, 168.0, 278.0)),
        (BB_NUMBER_ID, 0.84, (124.0, 245.0, 148.0, 268.0)),
        (BB_RIM_ID, 0.88, (920.0, 110.0, 965.0, 130.0)),
        (BB_BALL_IN_BASKET_ID, 0.72, (932.0, 118.0, 952.0, 138.0)),
    ]
    dets = _merge_basketball_10class(
        raw, 720, 1280, person_conf=0.28, ball_conf=0.22, nms_iou=0.54, scale_to_orig=1.0
    )
    persons = [d for d in dets if d.label == "person"]
    refs = [d for d in dets if d.label == "referee"]
    assert len(persons) == 2
    assert len(refs) == 1
    tags = {p.action_tag for p in persons}
    assert tags == {"in_possession", "jump_shot"}
    assert any(d.label == "basketball" for d in dets)
    assert any(d.label == "number" for d in dets)
    assert any(d.label == "rim" for d in dets)
    assert any(d.label == "ball_in_basket" for d in dets)

    # Verify Apache-2.0 model selection by processing mode when weights are installed
    det_bal = get_detector("balanced")
    det_fast = get_detector("fast")
    if (PROJECT_ROOT / "models" / "deim_m_640.onnx").exists():
        assert det_bal.backend_name == "basketball_deim_onnx"
        assert det_bal.has_native_basketball_classes is True
        assert "Apache-2.0" in det_bal.license_name
    if (PROJECT_ROOT / "models" / "yolox_s_basketball_800.onnx").exists():
        assert det_fast.backend_name == "basketball_yolox_onnx"
        assert det_fast.has_native_basketball_classes is True


def test_court_keypoint_onnx_decoder_and_schema() -> None:
    nba_schema = get_default_court_keypoint_schema("NBA")
    fiba_schema = get_default_court_keypoint_schema("FIBA")
    assert len(nba_schema["landmarks"]) >= 24
    assert len(fiba_schema["landmarks"]) == len(nba_schema["landmarks"])

    # Layout 1: Direct normalized (1, K, 3)
    direct = np.array([[[0.1, 0.2, 0.9], [0.8, 0.2, 0.88], [0.9, 0.8, 0.92], [0.05, 0.8, 0.85]]], dtype=np.float32)
    dec1 = CourtKeypointOnnxCalibrator._decode_keypoints([direct], 1280, 720)
    assert len(dec1) == 4
    assert abs(dec1[0][1] - 128.0) < 1e-3 and abs(dec1[0][2] - 144.0) < 1e-3

    # Layout 2: RF-DETR multi-query (1, Q=3, K=4, 3) + query scores (1, Q=3)
    q_kps = np.zeros((1, 3, 4, 3), dtype=np.float32)
    q_kps[0, 1] = direct[0]
    q_scores = np.array([[0.12, 0.94, 0.20]], dtype=np.float32)
    dec2 = CourtKeypointOnnxCalibrator._decode_keypoints([q_scores, q_kps], 1280, 720)
    assert len(dec2) == 4
    assert abs(dec2[0][1] - 128.0) < 1e-3

    # Layout 3: Spatial heatmaps (1, K=4, 32, 32)
    hm = np.zeros((1, 4, 32, 32), dtype=np.float32)
    hm[0, 0, 16, 8] = 0.91
    dec3 = CourtKeypointOnnxCalibrator._decode_keypoints([hm], 1280, 720)
    assert len(dec3) == 4
    assert dec3[0][3] > 0.9


def test_broadcast_scorebug_ocr_parser() -> None:
    # 1. Clean blank court frame -> must honestly return None / False (never fabricate)
    blank = np.full((720, 1280, 3), 180, dtype=np.uint8)
    r_blank = parse_broadcast_scorebug(blank)
    assert r_blank.quarter is None
    assert r_blank.game_clock is None
    assert r_blank.score is None
    assert r_blank.has_scorebug is False

    # 2. Synthetic ESPN-style bottom scorebug bar -> verify quarter, clock, and score parsing
    frame = np.full((720, 1280, 3), 40, dtype=np.uint8)
    cv2.rectangle(frame, (220, 620), (1060, 700), (20, 24, 32), -1)
    cv2.putText(frame, "DEN", (270, 672), cv2.FONT_HERSHEY_SIMPLEX, 1.15, (255, 255, 255), 3)
    cv2.putText(frame, "104", (380, 672), cv2.FONT_HERSHEY_SIMPLEX, 1.15, (255, 255, 255), 3)
    cv2.putText(frame, "GSW", (500, 672), cv2.FONT_HERSHEY_SIMPLEX, 1.15, (255, 255, 255), 3)
    cv2.putText(frame, "98", (620, 672), cv2.FONT_HERSHEY_SIMPLEX, 1.15, (255, 255, 255), 3)
    cv2.putText(frame, "4TH", (730, 672), cv2.FONT_HERSHEY_SIMPLEX, 1.05, (240, 210, 80), 3)
    cv2.putText(frame, "2:15", (850, 672), cv2.FONT_HERSHEY_SIMPLEX, 1.15, (255, 255, 255), 3)
    r_hud = parse_broadcast_scorebug(frame)
    assert r_hud.quarter == "Q4"
    assert r_hud.game_clock == "2:15"
    assert r_hud.score == "DEN 104 - GSW 98"
    assert r_hud.has_scorebug is True


def test_colab_notebook_valid_json() -> None:
    nb_path = PROJECT_ROOT / "scripts" / "colab_train_court_keypoints.ipynb"
    assert nb_path.exists()
    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    assert nb.get("nbformat") == 4
    assert len(nb.get("cells", [])) >= 6
    src_all = "\n".join("".join(c.get("source", [])) for c in nb["cells"])
    assert "RFDETRKeypoint" in src_all
    assert "Apache-2.0" in src_all
    assert "rfdetr_court_keypoints.onnx" in src_all


def test_p0_roster_anti_bleeding_rejects_opponent_jersey(monkeypatch) -> None:
    """P0 constraint: If OCR reads opponent #24 on a white player whose team has no #24, reject bleed."""
    from app.pipeline import ocr_identity

    monkeypatch.setattr(ocr_identity, "read_jersey_number_votes", lambda *a, **k: ("24", 0.91, {"24": 1.8}))
    tr = ActiveTrack(
        track_num=1,
        kf=KalmanBBoxFilter((100, 100, 160, 260)),
        appearance=np.zeros(30, dtype=np.float32),
        jersey_lab=None,
        last_timestamp=1.0,
    )
    own_roster = [
        {"player_id": "g1", "short_name": "Curry", "jersey_number": "30"},
        {"player_id": "g2", "short_name": "Green", "jersey_number": "23"},
        {"player_id": "g3", "short_name": "Podziemski", "jersey_number": "2"},
        {"player_id": "g4", "short_name": "Santos", "jersey_number": "15"},
        {"player_id": "g5", "short_name": "Horford", "jersey_number": "20"},
    ]
    opp_roster = [{"player_id": "d1", "short_name": "Jones Jr.", "jersey_number": "24"}]
    prop = propose_player_identity(
        tr,
        team_side="defense",
        color_label="White",
        slot_index=1,
        roster_entries=own_roster,
        opponent_roster_entries=opp_roster,
        run_ocr=True,
    )
    assert prop.jersey_number is None
    assert prop.display_name == "White #B1"


def test_p2_spatiotemporal_occlusion_reconnection_and_imputation() -> None:
    """P2 Layer-1B: Reconnect same-team tracks broken across a 1.8s occlusion gap and impute interior frames."""
    imputer = get_spatiotemporal_imputer(reload=True)
    if (PROJECT_ROOT / "models" / "baller2vec_spatiotemporal_v1.joblib").exists():
        assert imputer.backend_name in ("baller2vec_spatiotemporal_local", "baller2vec_onnx")

    lab_white = np.array([220.0, 128.0, 128.0], dtype=np.float32)
    t1 = ActiveTrack(
        track_num=1,
        kf=KalmanBBoxFilter((200, 200, 260, 360)),
        appearance=np.ones(30, dtype=np.float32) / np.sqrt(30.0),
        jersey_lab=lab_white,
        last_timestamp=1.0,
        points=[
            TrackPoint(timestamp=0.8, frame_index=8, bbox=(200, 200, 260, 360), foot_x=230, foot_y=360, detection_confidence=0.9, observation_state="observed", court_x=64.0, court_y=12.0),
            TrackPoint(timestamp=0.9, frame_index=9, bbox=(205, 200, 265, 360), foot_x=235, foot_y=360, detection_confidence=0.9, observation_state="observed", court_x=65.2, court_y=12.6),
            TrackPoint(timestamp=1.0, frame_index=10, bbox=(210, 200, 270, 360), foot_x=240, foot_y=360, detection_confidence=0.9, observation_state="observed", court_x=66.5, court_y=13.3),
        ],
    )
    # Same player reappears at t=2.8s after 1.8s screen occlusion (beyond ByteTrack 1.5s limit!)
    t2 = ActiveTrack(
        track_num=2,
        kf=KalmanBBoxFilter((310, 210, 370, 370)),
        appearance=np.ones(30, dtype=np.float32) / np.sqrt(30.0),
        jersey_lab=lab_white,
        last_timestamp=3.0,
        points=[
            TrackPoint(timestamp=2.8, frame_index=28, bbox=(310, 210, 370, 370), foot_x=340, foot_y=370, detection_confidence=0.88, observation_state="observed", court_x=78.0, court_y=21.0),
            TrackPoint(timestamp=2.9, frame_index=29, bbox=(316, 212, 376, 372), foot_x=346, foot_y=372, detection_confidence=0.88, observation_state="observed", court_x=78.9, court_y=21.5),
            TrackPoint(timestamp=3.0, frame_index=30, bbox=(322, 214, 382, 374), foot_x=352, foot_y=374, detection_confidence=0.88, observation_state="observed", court_x=79.8, court_y=22.0),
        ],
    )
    avail_ts = [round(0.8 + 0.1 * k, 1) for k in range(23)]
    out_tracks, merged_map, stats = reconnect_and_impute_tracks(
        [t1, t2],
        {1: "offense", 2: "offense"},
        avail_ts,
        offensive_direction="right",
        court_standard="NBA",
    )
    assert stats.tracks_reconnected == 1
    assert merged_map == {2: 1}
    assert len(out_tracks) == 1
    assert stats.occluded_points_imputed == 17  # 1.1..2.7s filled cleanly!
    interp_pts = [p for p in out_tracks[0].points if p.observation_state == "interpolated"]
    assert len(interp_pts) == 17
    assert all(0.5 <= p.court_x <= 93.5 and 0.5 <= p.court_y <= 49.5 for p in interp_pts)


def test_layer1_polish_zero_gap_reconnection_deduplicates_timestamps() -> None:
    """Layer-1 polish: Same-team track split with dt=0.0s (e.g. P003 t#11+t#15) merges cleanly."""
    lab_navy = np.array([72.0, 128.0, 108.0], dtype=np.float32)
    t1 = ActiveTrack(
        track_num=11,
        kf=KalmanBBoxFilter((100, 100, 150, 240)),
        appearance=np.ones(30, dtype=np.float32) / np.sqrt(30.0),
        jersey_lab=lab_navy,
        last_timestamp=26.0,
        points=[
            TrackPoint(timestamp=25.8, frame_index=258, bbox=(100, 100, 150, 240), foot_x=125, foot_y=240, detection_confidence=0.9, observation_state="observed", court_x=82.0, court_y=16.0),
            TrackPoint(timestamp=26.0, frame_index=260, bbox=(104, 100, 154, 240), foot_x=129, foot_y=240, detection_confidence=0.9, observation_state="observed", court_x=82.4, court_y=16.5),
        ],
    )
    t2 = ActiveTrack(
        track_num=15,
        kf=KalmanBBoxFilter((110, 102, 160, 242)),
        appearance=np.ones(30, dtype=np.float32) / np.sqrt(30.0),
        jersey_lab=lab_navy,
        last_timestamp=26.4,
        points=[
            TrackPoint(timestamp=26.0, frame_index=260, bbox=(110, 102, 160, 242), foot_x=135, foot_y=242, detection_confidence=0.88, observation_state="observed", court_x=83.8, court_y=17.4),
            TrackPoint(timestamp=26.2, frame_index=262, bbox=(114, 104, 164, 244), foot_x=139, foot_y=244, detection_confidence=0.88, observation_state="observed", court_x=84.5, court_y=18.0),
        ],
    )
    out_tracks, merged_map, stats = reconnect_and_impute_tracks(
        [t1, t2],
        {11: "offense", 15: "offense"},
        [25.8, 26.0, 26.2],
        offensive_direction="right",
        court_standard="NBA",
    )
    assert stats.tracks_reconnected == 1
    assert merged_map == {15: 11}
    assert len(out_tracks) == 1
    ts_list = [p.timestamp for p in out_tracks[0].points]
    assert len(ts_list) == len(set(ts_list)), "Duplicate timestamps should be deduplicated on zero-gap merge"


def test_layer1_polish_corner3_preservation_and_five_per_team_balance() -> None:
    """Layer-1 polish: Corner-3 shooter at baseline edge stays on-court & 6v4 borderline track rebalances to 5v5."""
    from app.pipeline.team_classifier import classify_tracks_by_team

    def _mk_track(num: int, cx: float, cy: float, bgr: tuple[int, int, int]) -> ActiveTrack:
        pts = [
            TrackPoint(
                timestamp=round(0.1 * k, 1),
                frame_index=k,
                bbox=(100, 100, 150, 250),
                foot_x=125,
                foot_y=250,
                detection_confidence=0.9,
                observation_state="observed",
                court_x=cx,
                court_y=cy,
            )
            for k in range(25)
        ]
        crop = np.full((40, 30, 3), bgr, dtype=np.uint8)
        return ActiveTrack(
            track_num=num,
            kf=KalmanBBoxFilter((100, 100, 150, 250)),
            appearance=np.zeros(30, dtype=np.float32),
            jersey_lab=None,
            torso_crops=[crop] * 4,
            player_votes=10,
            last_timestamp=2.4,
            points=pts,
        )

    # 5 white home players (including a corner-3 shooter right near baseline x=93.2, y=49.2)
    # + 5 dark-navy away players, where 1 white player's torso appears light slate-blue (borderline LAB margin < 38)
    white_bgr = (242, 242, 242)
    navy_bgr = (138, 66, 29)
    borderline_bgr = (178, 152, 144)  # Slightly closer to navy than white in LAB, margin ~14 <= 38
    tracks = [
        _mk_track(1, 70.0, 25.0, white_bgr),
        _mk_track(2, 76.0, 10.0, white_bgr),
        _mk_track(3, 84.0, 22.0, white_bgr),
        _mk_track(4, 93.2, 49.2, white_bgr),  # Corner-3 shooter near baseline edge!
        _mk_track(5, 80.0, 35.0, borderline_bgr),  # Borderline white jersey with navy chest graphic
        _mk_track(6, 72.0, 24.0, navy_bgr),
        _mk_track(7, 77.0, 12.0, navy_bgr),
        _mk_track(8, 85.0, 23.0, navy_bgr),
        _mk_track(9, 90.0, 44.0, navy_bgr),
        _mk_track(10, 81.0, 33.0, navy_bgr),
    ]
    res = classify_tracks_by_team(
        tracks,
        home_color_hex="#FFFFFF",
        away_color_hex="#1D428A",
        has_native_basketball_classes=True,
    )
    # Track 4 (corner-3 shooter) must NOT be dropped as bench_or_crowd
    assert res[4].team_side == "offense"
    off_cnt = sum(1 for a in res.values() if a.team_side == "offense")
    def_cnt = sum(1 for a in res.values() if a.team_side == "defense")
    assert off_cnt == 5 and def_cnt == 5, f"Expected 5v5 after physical cap rebalance, got {off_cnt}v{def_cnt}"


def test_layer1_polish_dashed_arrows_and_legend_render() -> None:
    """Layer-1 polish: Exporter renders dashed pass/shot arrows & bottom-right legend across all themes."""
    from app.pipeline.exporter import render_court_board_frame

    for theme in ("dark", "wood", "whiteboard"):
        frame = render_court_board_frame(
            width=960,
            height=580,
            theme=theme,
            players=[
                {"track_id": "t1", "display_name": "Curry", "jersey_number": "30", "team_side": "offense", "team_color_hex": "#FFFFFF", "court_x": 70.0, "court_y": 25.0, "is_ball_handler": True},
                {"track_id": "t2", "display_name": "Santos", "jersey_number": "15", "team_side": "offense", "team_color_hex": "#FFFFFF", "court_x": 92.5, "court_y": 48.0, "is_ball_handler": False},
            ],
            ball={"court_x": 70.0, "court_y": 25.0, "ball_state": "dribbling"},
            pass_arrows=[
                {"event_type": "pass", "court_x": 70.0, "court_y": 25.0, "end_court_x": 92.5, "end_court_y": 48.0},
                {"event_type": "shot", "court_x": 92.5, "court_y": 48.0, "end_court_x": 88.75, "end_court_y": 25.0},
            ],
            screens=[{"court_x": 76.0, "court_y": 28.0}],
            timestamp=12.5,
            header_title="NBA Christmas 2026: DEN @ GSW | P001 [Incomplete Cut]",
            tactical_tag="Off: Four-Out One-In / Elbow Hub | Def: Man-to-Man",
        )
        assert frame.shape == (580, 960, 3)
        # Verify bottom-right legend region actually drew non-background pixels
        legend_crop = frame[555:576, 695:945]
        assert int(np.std(legend_crop)) > 5


def test_tracker_never_deletes_corner_shooter_behind_defender() -> None:
    """Regression: A 78-frame white corner shooter standing 48px behind a blue defender must survive finalize()."""
    from app.pipeline.tracker import ByteTrackReID

    tr = ByteTrackReID()
    blue_def = ActiveTrack(
        track_num=3,
        kf=KalmanBBoxFilter((665, 163, 721, 293)),
        appearance=np.ones(30, dtype=np.float32) / np.sqrt(30.0),
        jersey_lab=np.array([110.7, 133.2, 132.3], dtype=np.float32),
        last_timestamp=30.9,
        points=[
            TrackPoint(
                timestamp=round(22.8 + 0.1 * k, 1),
                frame_index=k,
                bbox=(665, 163, 721, 293),
                foot_x=693.0,
                foot_y=293.0,
                detection_confidence=0.86,
                observation_state="observed",
            )
            for k in range(82)
        ],
    )
    white_corner = ActiveTrack(
        track_num=10,
        kf=KalmanBBoxFilter((716, 146, 782, 265)),
        appearance=np.ones(30, dtype=np.float32) / np.sqrt(30.0),
        jersey_lab=np.array([176.4, 132.7, 142.0], dtype=np.float32),
        last_timestamp=30.9,
        points=[
            TrackPoint(
                timestamp=round(23.0 + 0.1 * k, 1),
                frame_index=k + 2,
                bbox=(716, 146, 782, 265),
                foot_x=749.0,
                foot_y=265.0,
                detection_confidence=0.88,
                observation_state="observed",
            )
            for k in range(78)
        ],
    )
    tr.active = [blue_def, white_corner]
    kept = tr.finalize(min_points=3)
    kept_nums = {t.track_num for t in kept}
    assert {3, 10}.issubset(kept_nums), f"White corner shooter #10 was wrongly deleted as ghost: {kept_nums}"


def test_ball_tracker_rejects_rim_noise_and_cross_court_teleportation() -> None:
    """Regression: Low-conf orange rim / 629px cross-court noise must NOT steal handler from perimeter dribbler."""
    from app.pipeline.ball_tracker import track_basketball_and_events
    from app.pipeline.detector import Detection

    frame = np.full((360, 640, 3), (180, 160, 140), dtype=np.uint8)
    # Paint warm basketball orange patches at both spots so color check passes
    frame[115:135, 90:110] = (30, 110, 220)
    frame[90:105, 430:448] = (30, 110, 220)
    frames = [(round(13.6 + 0.1 * k, 1), k, frame, 2.0) for k in range(6)]
    t_podz = ActiveTrack(
        track_num=1,
        kf=KalmanBBoxFilter((140, 250, 225, 412)),
        appearance=np.zeros(30, dtype=np.float32),
        jersey_lab=None,
        last_timestamp=14.1,
        points=[
            TrackPoint(
                timestamp=round(13.6 + 0.1 * k, 1),
                frame_index=k,
                bbox=(140, 250, 225, 412),
                foot_x=182.0,
                foot_y=412.0,
                detection_confidence=0.94,
                observation_state="observed",
                court_x=58.0,
                court_y=30.0,
            )
            for k in range(6)
        ],
    )
    t_santos = ActiveTrack(
        track_num=13,
        kf=KalmanBBoxFilter((840, 220, 908, 390)),
        appearance=np.zeros(30, dtype=np.float32),
        jersey_lab=None,
        last_timestamp=14.1,
        points=[
            TrackPoint(
                timestamp=round(13.6 + 0.1 * k, 1),
                frame_index=k,
                bbox=(840, 220, 908, 390),
                foot_x=874.0,
                foot_y=390.0,
                detection_confidence=0.88,
                observation_state="observed",
                court_x=88.0,
                court_y=31.0,
            )
            for k in range(6)
        ],
    )
    dets_by_ts: dict[float, list[Detection]] = {}
    for k in range(6):
        ts = round(13.6 + 0.1 * k, 1)
        dlist = [Detection(bbox=(876, 116, 917, 129), score=0.79, class_id=9, label="rim")]
        if k <= 1:
            # High-conf real ball in Podziemski's hands
            dlist.append(Detection(bbox=(188, 236, 208, 258), score=0.75, class_id=0, label="basketball"))
        else:
            # Body-occluded at Podziemski; only low-conf false noise near Santos (629px away) & rim!
            dlist.append(Detection(bbox=(868, 182, 888, 200), score=0.38, class_id=0, label="basketball"))
            dlist.append(Detection(bbox=(898, 117, 922, 139), score=0.26, class_id=0, label="basketball"))
        dets_by_ts[ts] = dlist

    bf, _ev = track_basketball_and_events(
        frames,
        dets_by_ts,
        [t_podz, t_santos],
        {},
        team_side_by_num={1: "offense", 13: "offense"},
        has_native_basketball_detector=True,
    )
    # Handler must stay on #1 Podziemski and NEVER teleport onto off-ball #13 Santos!
    santos_frames = [b for b in bf if b.ball_handler_track_num == 13]
    podz_frames = [b for b in bf if b.ball_handler_track_num == 1]
    assert len(santos_frames) == 0, f"Ball teleported onto off-ball Santos: {santos_frames}"
    assert len(podz_frames) >= 5, f"Podziemski should keep handler across brief body occlusion: {bf}"


def test_spatiotemporal_deduplicates_same_team_overlap_but_keeps_opponents() -> None:
    """Phase 0: Same-team overlapping duplicate box (0.8ft apart) merges, while opposing defender stays separate."""
    t_curry = ActiveTrack(
        track_num=4,
        kf=KalmanBBoxFilter((800, 380, 880, 540)),
        appearance=np.ones(30, dtype=np.float32) / np.sqrt(30.0),
        jersey_lab=np.array([210.0, 128.0, 128.0], dtype=np.float32),
        last_timestamp=26.0,
        points=[
            TrackPoint(timestamp=round(24.0 + 0.1 * k, 1), frame_index=k, bbox=(800, 380, 880, 540), foot_x=840, foot_y=540, detection_confidence=0.88, observation_state="observed", court_x=73.0, court_y=42.5)
            for k in range(20)
        ],
    )
    t_dup = ActiveTrack(
        track_num=12,
        kf=KalmanBBoxFilter((808, 382, 888, 542)),
        appearance=np.ones(30, dtype=np.float32) / np.sqrt(30.0),
        jersey_lab=np.array([205.0, 128.0, 128.0], dtype=np.float32),
        last_timestamp=25.6,
        points=[
            TrackPoint(timestamp=round(24.2 + 0.1 * k, 1), frame_index=k + 2, bbox=(808, 382, 888, 542), foot_x=848, foot_y=542, detection_confidence=0.82, observation_state="observed", court_x=73.7, court_y=42.0)
            for k in range(15)
        ],
    )
    t_def = ActiveTrack(
        track_num=3,
        kf=KalmanBBoxFilter((790, 375, 870, 535)),
        appearance=np.ones(30, dtype=np.float32) / np.sqrt(30.0),
        jersey_lab=np.array([70.0, 130.0, 108.0], dtype=np.float32),
        last_timestamp=26.0,
        points=[
            TrackPoint(timestamp=round(24.0 + 0.1 * k, 1), frame_index=k, bbox=(790, 375, 870, 535), foot_x=830, foot_y=535, detection_confidence=0.86, observation_state="observed", court_x=73.5, court_y=41.2)
            for k in range(18)
        ],
    )
    out_tracks, merged_map, stats = reconnect_and_impute_tracks(
        [t_curry, t_dup, t_def],
        {4: "offense", 12: "offense", 3: "defense"},
        [round(24.0 + 0.1 * k, 1) for k in range(20)],
        offensive_direction="right",
        court_standard="NBA",
    )
    out_nums = {t.track_num for t in out_tracks}
    assert out_nums == {4, 3}, f"Expected duplicate #12 merged into #4 while defender #3 survives, got {out_nums}"
    assert merged_map == {12: 4}


def test_ball_tracker_bridges_same_handler_occlusion_without_teleport() -> None:
    """Regression (P002 14.61s & P003 27.11-27.31s): Brief occlusion/stray blip between same handler
    must bridge cleanly onto that handler instead of projecting an elevated pixel 15-35ft away!
    """
    from app.pipeline.ball_tracker import track_basketball_and_events
    from app.pipeline.detector import Detection

    frame = np.full((360, 640, 3), (180, 160, 140), dtype=np.uint8)
    # Paint warm orange patches at player chest & elevated stray spot
    frame[180:220, 200:240] = (30, 110, 220)
    frame[110:150, 175:215] = (30, 110, 220)
    frames = [(round(26.8 + 0.1 * k, 1), k, frame, 2.0) for k in range(7)]

    # Identity-like Homography mapping (420,400)->(64,43) and elevated (390,260)->(73,7) (far sideline spike!)
    H = np.array([[0.01, -0.06, 84.0], [0.0, 0.25, -57.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    homs = {round(26.8 + 0.1 * k, 1): (H, 0.95) for k in range(7)}

    t_curry = ActiveTrack(
        track_num=12,
        kf=KalmanBBoxFilter((380, 360, 460, 520)),
        appearance=np.zeros(30, dtype=np.float32),
        jersey_lab=None,
        last_timestamp=27.4,
        points=[
            TrackPoint(
                timestamp=round(26.8 + 0.1 * k, 1),
                frame_index=k,
                bbox=(380, 360, 460, 520),
                foot_x=420.0,
                foot_y=520.0,
                detection_confidence=0.90,
                observation_state="observed",
                court_x=64.0,
                court_y=43.0,
                action_tag="in_possession" if k in (3, 4) else None,
                action_score=0.89 if k in (3, 4) else 0.0,
            )
            for k in range(7)
        ],
    )
    dets_by_ts: dict[float, list[Detection]] = {}
    for k in range(7):
        ts = round(26.8 + 0.1 * k, 1)
        if k in (0, 1, 5, 6):
            dets_by_ts[ts] = [Detection(bbox=(410, 390, 430, 412), score=0.73, class_id=0, label="basketball")]
        elif k == 2:
            # Weak elevated stray blip 140px above Curry's hands
            dets_by_ts[ts] = [Detection(bbox=(380, 255, 400, 275), score=0.27, class_id=0, label="basketball")]
        else:
            dets_by_ts[ts] = []

    bf, _ev = track_basketball_and_events(
        frames,
        dets_by_ts,
        [t_curry],
        homs,
        team_side_by_num={12: "offense"},
        has_native_basketball_detector=True,
    )
    # Every single frame must stay right near Curry (y ~ 43), NEVER teleport to y ~ 7-12!
    for b in bf:
        assert b.estimated_court_y is not None and b.estimated_court_y >= 38.0, f"Ball teleported to far sideline: {b}"
        assert b.ball_handler_track_num == 12, f"Same-handler occlusion gap should stay locked on #12: {b}"




