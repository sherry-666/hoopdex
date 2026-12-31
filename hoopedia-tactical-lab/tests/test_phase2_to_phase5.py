"""Additional integration tests covering Phase 2 (scene/replay detection, OCR, track merge/split/swap,
CSV roster import), Phase 3/4 (FULL_GAME official PPP eligibility vs HIGHLIGHTS blocking, Player Profile),
and real quantitative YOLOX-S + ByteTrack + Homography benchmark against demo ground truth.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))


def test_scene_cut_and_replay_detection(tmp_path):
    """Create a 3-segment video: [Play A (court)] -> [Cutaway black/crowd] -> [Replay of Play A]
    and verify scene cut & duplicate replay flagging.
    """
    from app.pipeline.scene_detector import detect_scenes_and_possessions

    mp4 = tmp_path / "multi_scene.mp4"
    fps = 10.0
    w, h = 320, 180
    writer = cv2.VideoWriter(str(mp4), cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))

    # Segment 1 (0..3s): Warm hardwood court scene
    court_frame = np.full((h, w, 3), (138, 188, 226), dtype=np.uint8)
    cv2.rectangle(court_frame, (40, 30), (280, 150), (245, 245, 245), 2)
    cv2.circle(court_frame, (160, 90), 25, (245, 245, 245), 2)
    for i in range(30):
        f = court_frame.copy()
        cv2.circle(f, (80 + i * 3, 90), 8, (220, 80, 30), -1)
        writer.write(f)

    # Segment 2 (3..6s): Dark crowd/coach dead-ball scene (no hardwood)
    dark_frame = np.full((h, w, 3), (35, 20, 140), dtype=np.uint8)
    cv2.putText(dark_frame, "TIMEOUT", (85, 95), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2)
    for _ in range(30):
        writer.write(dark_frame)

    # Segment 3 (6..9s): Replay of Segment 1
    for i in range(30):
        f = court_frame.copy()
        cv2.circle(f, (80 + i * 3, 90), 8, (220, 80, 30), -1)
        writer.write(f)
    writer.release()

    segs = detect_scenes_and_possessions(mp4, sample_fps=2.0, cut_threshold=0.35, min_segment_sec=1.5)
    assert len(segs) >= 3
    categories = [s.category for s in segs]
    assert "dead_ball" in categories
    assert any(s.is_replay for s in segs), f"Expected replay segment, got: {segs}"


def test_rapidocr_multi_frame_jersey_voting():
    """Verify RapidOCR multi-frame voting reads clear jersey digits and rejects empty noise."""
    from app.pipeline.ocr_identity import read_jersey_number_votes

    crops = []
    for _ in range(3):
        crop = np.full((90, 72, 3), (195, 85, 30), dtype=np.uint8)
        cv2.putText(crop, "15", (12, 64), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (255, 255, 255), 3, cv2.LINE_AA)
        crops.append(crop)

    num, conf, votes = read_jersey_number_votes(crops)
    # RapidOCR should identify "15" consistently across 3 clean crops
    assert num == "15", f"Expected '15', got num={num}, conf={conf}, votes={votes}"
    assert conf >= 0.5


def test_full_game_ppp_and_track_operations(tmp_path):
    """Verify FULL_GAME official PPP eligibility, CSV roster import, track merge/split/swap, and player profile."""
    db_file = tmp_path / "full_game.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_file}"
    os.environ["DATA_DIR"] = str(tmp_path / "data")
    os.environ["OCR_ENABLED"] = "false"

    from app.config import get_settings
    get_settings.cache_clear()
    from app import database
    database.engine = database._make_engine(os.environ["DATABASE_URL"])
    database.SessionLocal.configure(bind=database.engine)
    database.init_db(database.engine)

    from app.main import create_app
    from app.pipeline.orchestrator import launch_video_processing_job
    from generate_demo_video import generate_demo_video

    app = create_app()
    client = TestClient(app)

    mp4 = tmp_path / "demo_full.mp4"
    gt = generate_demo_video(mp4, None, duration=6.0, fps=20.0)

    with open(mp4, "rb") as f:
        up = client.post(
            "/api/videos/upload",
            files={"file": ("demo_full.mp4", f, "video/mp4")},
            data={
                "title": "DEN vs LAL Full Game Q4",
                "source_type": "FULL_GAME",
                "home_team_abbr": "DEN",
                "home_team_name": "Denver Nuggets",
                "home_jersey_color": "#2563eb",
                "away_team_abbr": "LAL",
                "away_team_name": "Los Angeles Lakers",
                "away_jersey_color": "#dc2626",
            },
        )
    assert up.status_code == 200
    video = up.json()
    vid = video["id"]
    detail = client.get(f"/api/videos/{vid}").json()
    game_id = detail["game"]["id"]
    den_id = detail["game"]["home_team"]["id"]
    lal_id = detail["game"]["away_team"]["id"]
    poss_id = detail["possessions"][0]["id"]

    # Import CSV roster
    csv_content = "full_name,jersey_number,position,nba_player_id,is_starter\nNikola Jokic,15,C,203999,true\nJamal Murray,27,PG,1627750,true\n"
    imp = client.post(
        "/api/rosters/import-csv",
        data={"game_id": game_id, "team_id": den_id},
        files={"file": ("den_roster.csv", csv_content.encode("utf-8"), "text/csv")},
    )
    assert imp.status_code == 200 and imp.json()["imported"] == 2

    # Save exact Homography
    cal = client.post(
        "/api/calibration/save",
        json={
            "video_id": vid,
            "possession_id": poss_id,
            "timestamp": 1.0,
            "court_standard": "NBA",
            "points": gt["calibration_landmarks"],
        },
    )
    assert cal.status_code == 200

    # Run full YOLOX-S + ByteTrack + Tactical Rules
    db = database.SessionLocal()
    job = launch_video_processing_job(
        db,
        vid,
        {
            "mode": "balanced",
            "possession_id": poss_id,
            "auto_segment": False,
            "auto_calibrate": False,
            "run_ocr": False,
            "run_ball_tracking": True,
            "run_tactical_rules": True,
            "run_gemini": False,
            "sample_fps": 10.0,
            "max_width": 960,
        },
        run_sync=True,
    )
    db.close()
    assert job.status == "completed", job.error_message

    tr = client.get(f"/api/possessions/{poss_id}/tracking").json()
    assert len(tr["tracks"]) >= 6, f"Expected >=6 tracked players on realistic 10-player clip, got {len(tr['tracks'])}"

    # Verify track split & merge & swap
    # A track can fragment before the other one's midpoint. Both tracks
    # must actually span the swap time or the API correctly rejects it.
    mid_t = 3.0  # halfway through the six-second demo
    spanning = [t for t in tr["tracks"] if t["start_time"] < mid_t < t["end_time"]]
    assert len(spanning) >= 2
    t0, t1 = spanning[:2]
    sw = client.post(f"/api/tracks/{t0['track_id']}/swap", json={"other_track_id": t1["track_id"], "from_time": mid_t})
    assert sw.status_code == 200 and sw.json()["swapped"] is True

    sp = client.post(f"/api/tracks/{t0['track_id']}/split", json={"split_time": mid_t})
    assert sp.status_code == 200 and sp.json()["split"] is True
    new_tid = sp.json()["new_track_id"]

    mg = client.post("/api/tracks/merge", json={"source_track_id": new_tid, "target_track_id": t0["track_id"]})
    assert mg.status_code == 200 and mg.json()["merged"] is True

    # The first two tracks may belong to opposing teams. Restore their actual
    # assignments before evaluating the original demo's defensive scheme.
    restore = client.post(f"/api/tracks/{t0['track_id']}/swap",
                          json={"other_track_id": t1["track_id"], "from_time": mid_t})
    assert restore.status_code == 200 and restore.json()["swapped"] is True

    # Verify tactical rule engine detected Horns / Double High / Spread + Man-to-Man
    tac = client.get(f"/api/possessions/{poss_id}/tactics").json()
    structured = tac["active"]["structured"]
    assert structured["offense"]["alignment"]["label"] in ("Horns", "Double High", "Spread", "Four-Out One-In", "Five-Out")
    assert structured["defense"]["base_defense"]["label"] in ("Man-to-Man", "Matchup Zone", "Zone Defense")

    # Confirm human review with points_scored=2, possession_complete=True -> FULL_GAME unlocks official PPP!
    rev = client.patch(
        f"/api/possessions/{poss_id}/review",
        json={
            "review_status": "confirmed",
            "points_scored": 2,
            "possession_complete": True,
            "finishing_play_type": "PRBallHandler",
        },
    )
    assert rev.status_code == 200

    dna_off = client.get(f"/api/teams/{den_id}/tactical-dna").json()
    assert dna_off["offensive_sample"]["official_efficiency_eligible"] is True
    assert dna_off["offensive_sample"]["bias_warning_zh"] is None
    pr_row = next(x for x in dna_off["offensive_dna"]["mutually_exclusive_finishing"] if x["label"] == "PRBallHandler")
    assert pr_row["official_ppp"] == 2.0

    dna_def = client.get(f"/api/teams/{lal_id}/tactical-dna").json()
    assert dna_def["defensive_dna"]["official_ppp_allowed"] == 2.0

    # Bind Jokic to first track & check Player Tactical Profile
    client.patch(f"/api/tracks/{t0['track_id']}/identity", json={"display_name": "Nikola Jokic", "jersey_number": "15"})
    prof = client.get("/api/players/Nikola Jokic/tactical-profile").json()
    assert prof["summary_counts"]["possessions_involved"] >= 1


def test_real_benchmark_accuracy_on_demo_video(tmp_path):
    """Run quantitative Section 25 evaluation on real YOLOX-S + Homography against demo ground truth."""
    from app.pipeline.court_calibration import project_point_to_court
    from app.pipeline.detector import get_detector
    from app.pipeline.evaluation import evaluate_court_coordinates, evaluate_detection
    from app.pipeline.video_ingest import extract_frame_at_timestamp
    from generate_demo_video import generate_demo_video

    mp4 = tmp_path / "bench.mp4"
    gt = generate_demo_video(mp4, None, duration=2.0, fps=10.0)
    H = np.asarray(gt["homography_img_to_court"], dtype=np.float64)
    det = get_detector()

    frame = extract_frame_at_timestamp(mp4, 1.0)
    gt_frame = min(gt["frames"], key=lambda fr: abs(fr["timestamp"] - 1.0))

    preds_raw = [d for d in det.detect(frame, person_conf=0.22) if d.label == "person"]
    preds = [{"frame": 0, "bbox": list(d.bbox), "score": d.score} for d in preds_raw]
    gts = [{"frame": 0, "bbox": p["bbox"]} for p in gt_frame["players"]]

    det_m = evaluate_detection(preds, gts, iou_threshold=0.45)
    assert det_m["precision"] >= 0.80, f"Low precision on demo clip: {det_m}"
    assert det_m["recall"] >= 0.70, f"Low recall on demo clip: {det_m}"

    # Match each detected foot point to nearest ground-truth player and measure 2D feet error
    pred_xy, gt_xy = [], []
    for d in preds_raw:
        proj = project_point_to_court(H, d.foot_point[0], d.foot_point[1])
        assert proj is not None
        nearest_gt = min(gt_frame["players"], key=lambda p: np.hypot(p["court_x"] - proj[0], p["court_y"] - proj[1]))
        pred_xy.append(proj)
        gt_xy.append((nearest_gt["court_x"], nearest_gt["court_y"]))

    court_m = evaluate_court_coordinates(pred_xy, gt_xy)
    assert court_m["median_position_error_ft"] is not None and court_m["median_position_error_ft"] < 1.5, court_m
    assert court_m["valid_frame_ratio"] == 1.0
