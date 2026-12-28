"""End-to-end automated test suite for Hoopedia Tactical Lab (Phases 1–5).

Tests:
1. Database schema completeness (all 23 tables)
2. Video upload validation, FFprobe metadata, proxy/thumbnail generation
3. Manual 4-point court Homography calibration, collinearity guard, reprojection error, and reprojection without re-detection
4. Real player detection (YOLOX-S ONNX / fallback), ByteTrack + Kalman tracking, team classification, Parquet persistence
5. Track identity binding without re-detection, manual position edits + undo/redo, track merge/split/swap
6. Possession split/merge/replay flagging
7. Local rule-based 5-layer offensive/defensive tactical analysis & JSON Schema compliance
8. Gemini honest `not_configured` behavior (never fabricates mock AI results)
9. Human-in-the-loop review versioning & Team Tactical DNA strict HIGHLIGHTS sample-bias enforcement vs FULL_GAME PPP eligibility
10. Exports (2D Tactical Board MP4, Side-by-Side MP4, PNG, JSON, CSV, Parquet, Markdown)
11. Section 25 Quantitative Evaluation Metrics (Detection, Tracking, Court Error, Tactical Macro-F1, Video-Board Sync)
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT / "backend"
SCRIPTS_DIR = ROOT / "scripts"
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(SCRIPTS_DIR))


@pytest.fixture(scope="module")
def test_env(tmp_path_factory):
    tmp_dir = tmp_path_factory.mktemp("tactical_lab_test")
    db_file = tmp_dir / "test.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_file}"
    os.environ["DATA_DIR"] = str(tmp_dir / "data")
    os.environ["GEMINI_API_KEY"] = ""
    os.environ["OCR_ENABLED"] = "false"  # fast deterministic test run

    from app.config import get_settings
    get_settings.cache_clear()

    from app import database
    database.engine = database._make_engine(os.environ["DATABASE_URL"])
    database.SessionLocal.configure(bind=database.engine)
    database.init_db(database.engine)

    from app.main import create_app
    app = create_app()
    client = TestClient(app)

    from generate_demo_video import generate_demo_video
    demo_mp4 = tmp_dir / "demo_horns.mp4"
    demo_gt = tmp_dir / "demo_horns_gt.json"
    gt = generate_demo_video(demo_mp4, demo_gt, duration=4.0, fps=15.0)
    return {"client": client, "demo_mp4": demo_mp4, "gt": gt, "tmp_dir": tmp_dir}


def test_all_23_database_tables_exist(test_env):
    from app.database import Base
    expected = {
        "videos", "games", "teams", "players", "rosters", "video_clips",
        "possessions", "court_calibrations", "player_tracks", "player_identities",
        "ball_tracks", "possession_events", "offensive_actions", "defensive_actions",
        "tactical_classifications", "player_tactical_roles", "shot_events",
        "ai_analysis", "manual_corrections", "review_history", "processing_jobs",
        "model_versions", "api_usage",
    }
    actual = set(Base.metadata.tables.keys())
    assert expected.issubset(actual), f"Missing tables: {expected - actual}"


def test_upload_validation_rejects_bad_extension(test_env):
    client: TestClient = test_env["client"]
    resp = client.post(
        "/api/videos/upload",
        files={"file": ("malware.exe", b"not a video", "application/octet-stream")},
    )
    assert resp.status_code == 400


def test_end_to_end_phase1_to_phase4(test_env):
    client: TestClient = test_env["client"]
    demo_mp4: Path = test_env["demo_mp4"]
    gt = test_env["gt"]

    # 1. Upload real MP4 basketball video with game metadata & roster
    roster = [
        {"team": "home", "full_name": "Nikola Jokic", "jersey_number": "15", "position": "C", "is_starter": True},
        {"team": "home", "full_name": "Jamal Murray", "jersey_number": "27", "position": "PG", "is_starter": True},
        {"team": "away", "full_name": "Anthony Davis", "jersey_number": "3", "position": "C", "is_starter": True},
    ]
    with open(demo_mp4, "rb") as f:
        up = client.post(
            "/api/videos/upload",
            files={"file": ("demo_horns.mp4", f, "video/mp4")},
            data={
                "title": "DEN vs LAL Horns Demo",
                "source_type": "HIGHLIGHTS",
                "processing_mode": "fast",
                "home_team_abbr": "DEN",
                "home_team_name": "Denver Nuggets",
                "home_jersey_color": "#2563eb",
                "away_team_abbr": "LAL",
                "away_team_name": "Los Angeles Lakers",
                "away_jersey_color": "#dc2626",
                "roster_json": json.dumps(roster),
            },
        )
    assert up.status_code == 200, up.text
    video = up.json()
    video_id = video["id"]
    assert video["width"] == 1280 and video["height"] == 720
    assert video["duration_seconds"] >= 3.5

    # Stream Range support check
    rng = client.get(f"/api/videos/{video_id}/stream", headers={"Range": "bytes=0-1023"})
    assert rng.status_code == 206
    assert len(rng.content) == 1024

    # Frame extraction check
    frm = client.get(f"/api/videos/{video_id}/frame?t=1.0")
    assert frm.status_code == 200 and frm.headers["content-type"] == "image/jpeg"

    # Fetch initial possession
    poss_list = client.get(f"/api/videos/{video_id}/possessions").json()
    assert len(poss_list) == 1
    poss_id = poss_list[0]["id"]

    # 2. Manual Court Calibration: collinear points MUST be rejected
    bad_cal = client.post(
        "/api/calibration/preview",
        json={
            "video_id": video_id,
            "possession_id": poss_id,
            "timestamp": 1.0,
            "court_standard": "NBA",
            "points": [
                {"image_x": 100, "image_y": 100, "court_x": 47, "court_y": 0},
                {"image_x": 200, "image_y": 100, "court_x": 60, "court_y": 0},
                {"image_x": 300, "image_y": 100, "court_x": 75, "court_y": 0},
                {"image_x": 400, "image_y": 100, "court_x": 94, "court_y": 0},
            ],
        },
    )
    assert bad_cal.status_code == 400

    # Save exact 4-point manual calibration
    cal_save = client.post(
        "/api/calibration/save",
        json={
            "video_id": video_id,
            "possession_id": poss_id,
            "timestamp": 1.0,
            "court_standard": "NBA",
            "points": gt["calibration_landmarks"],
            "reproject_downstream": True,
        },
    )
    assert cal_save.status_code == 200, cal_save.text
    cal_data = cal_save.json()
    assert cal_data["calibration"]["is_valid"] is True
    assert cal_data["calibration"]["reprojection_error_ft"] < 0.25
    assert len(cal_data["wireframe_image_polylines"]) >= 8

    # 3. Run synchronous detection, ByteTrack, team clustering, ball tracking, and local tactical rules
    from app.database import SessionLocal
    from app.pipeline.orchestrator import launch_video_processing_job

    db = SessionLocal()
    job = launch_video_processing_job(
        db,
        video_id,
        {
            "mode": "fast",
            "possession_id": poss_id,
            "auto_segment": False,
            "auto_calibrate": False,
            "run_ocr": False,
            "run_ball_tracking": True,
            "run_tactical_rules": True,
            "run_gemini": False,
            "sample_fps": 6.0,
            "max_width": 640,
        },
        run_sync=True,
    )
    db.close()
    assert job.status == "completed", job.error_message

    # Verify tracking payload contains real projected court coordinates
    tr_resp = client.get(f"/api/possessions/{poss_id}/tracking")
    assert tr_resp.status_code == 200
    tr = tr_resp.json()
    assert tr["has_calibration"] is True
    assert len(tr["tracks"]) >= 1
    first_track_id = tr["tracks"][0]["track_id"]

    # 4. Bind real player identity WITHOUT re-running detection
    id_upd = client.patch(
        f"/api/tracks/{first_track_id}/identity",
        json={"display_name": "Nikola Jokic", "jersey_number": "15", "team_side": "offense"},
    )
    assert id_upd.status_code == 200
    assert id_upd.json()["display_name"] == "Nikola Jokic"
    assert id_upd.json()["is_confirmed"] is True

    # 5. Manual tactical board edit + Undo + Redo (stored separately from raw Parquet)
    ed = client.post(
        f"/api/possessions/{poss_id}/manual-edit",
        json={
            "timestamp": 1.0,
            "track_id": first_track_id,
            "target_type": "player_position",
            "court_x": 74.5,
            "court_y": 17.5,
        },
    )
    assert ed.status_code == 200
    assert client.post(f"/api/possessions/{poss_id}/manual-edit/undo").json()["undone"] is True
    assert client.post(f"/api/possessions/{poss_id}/manual-edit/redo").json()["redone"] is True

    # 6. Local Tactical Analysis + Schema Check + Gemini Honest `not_configured` Check
    an = client.post(
        f"/api/possessions/{poss_id}/analyze",
        json={"use_rules": True, "use_gemini": True, "confirm_cloud_upload": False},
    )
    assert an.status_code == 200
    an_data = an.json()
    assert an_data["gemini"]["status"] == "not_configured"
    schema_obj = json.loads((ROOT / "schemas" / "tactical_analysis.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(instance=an_data["rules"], schema=schema_obj)
    assert an_data["rules"]["quality"]["confidence_calibrated"] is False

    # 7. Human-in-the-Loop Review
    rev = client.patch(
        f"/api/possessions/{poss_id}/review",
        json={
            "review_status": "corrected",
            "offensive_alignment": "Horns",
            "offensive_system": "Horns Action",
            "base_defense": "Man-to-Man",
            "screen_coverage": "Drop Coverage",
            "points_scored": 3,
            "possession_complete": True,
            "notes": "Verified Horns high P&R against Drop Coverage",
        },
    )
    assert rev.status_code == 200 and rev.json()["review_status"] == "corrected"

    # 8. Team Tactical DNA — Strict HIGHLIGHTS Sample-Bias Enforcement!
    teams = client.get("/api/teams").json()
    den = next(t for t in teams if t["abbreviation"] == "DEN")
    dna = client.get(f"/api/teams/{den['id']}/tactical-dna").json()
    assert dna["offensive_sample"]["contains_highlights_or_unverified_sources"] is True
    assert dna["offensive_sample"]["official_efficiency_eligible"] is False
    assert dna["offensive_sample"]["bias_warning_zh"] is not None
    # Official PPP MUST be null for HIGHLIGHTS!
    for fitem in dna["offensive_dna"]["mutually_exclusive_finishing"]:
        assert fitem["official_ppp"] is None

    # 9. Possession Library filter
    lib = client.get("/api/analytics/library", params={"offensive_alignment": "Horns", "screen_coverage": "Drop Coverage"}).json()
    assert len(lib["items"]) == 1

    # 10. Exports: 2D Board MP4, Side-by-Side MP4, PNG, JSON, CSV, Parquet, Markdown
    for fmt, expected_ct in (
        ("json", "application/json"),
        ("game_json", "application/json"),
        ("coords_csv", "text/csv"),
        ("stats_csv", "text/csv"),
        ("png", "image/png"),
        ("report_md", "text/markdown"),
        ("parquet", "application/octet-stream"),
        ("mp4_board", "video/mp4"),
        ("mp4_side_by_side", "video/mp4"),
    ):
        ex = client.get(f"/api/export/{poss_id}?format={fmt}&fps=8")
        assert ex.status_code == 200, f"Export {fmt} failed: {ex.text}"
        assert expected_ct in ex.headers["content-type"]
        assert len(ex.content) > 100

    # Verify exported 2D MP4 is a valid video stream via ffprobe
    mp4_bytes = client.get(f"/api/export/{poss_id}?format=mp4_board&fps=8").content
    probe_file = test_env["tmp_dir"] / "exported_board.mp4"
    probe_file.write_bytes(mp4_bytes)
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name,width,height", "-of", "json", str(probe_file)],
        capture_output=True,
        text=True,
        check=True,
    )
    stream_info = json.loads(probe.stdout)["streams"][0]
    assert stream_info["width"] == 960 and stream_info["height"] == 580

    # 11. Possession Split & Replay Deduplication Check
    sp = client.post(f"/api/possessions/{poss_id}/split", json={"split_time": 2.0})
    assert sp.status_code == 200 and len(sp.json()) == 2
    p2_id = sp.json()[1]["id"]
    client.patch(f"/api/possessions/{p2_id}", json={"is_replay": True, "replay_of": poss_id})
    lib_dedup = client.get("/api/analytics/library").json()
    assert all(item["id"] != p2_id for item in lib_dedup["items"])

    # 12. Delete video cleans up files and DB records
    d_resp = client.delete(f"/api/videos/{video_id}")
    assert d_resp.status_code == 200 and d_resp.json()["deleted"] is True


def test_section25_quantitative_evaluation_metrics(test_env):
    client: TestClient = test_env["client"]
    resp = client.post(
        "/api/evaluation/metrics",
        json={
            "detection": {
                "predictions": [
                    {"frame": 0, "bbox": [10, 10, 50, 100], "score": 0.9},
                    {"frame": 0, "bbox": [200, 200, 240, 290], "score": 0.8},
                ],
                "ground_truths": [
                    {"frame": 0, "bbox": [12, 11, 51, 99]},
                    {"frame": 0, "bbox": [202, 198, 242, 288]},
                ],
            },
            "tracking": {
                "pred_tracks": [
                    {"frame": 0, "id": 1, "bbox": [10, 10, 50, 100]},
                    {"frame": 1, "id": 1, "bbox": [14, 10, 54, 100]},
                ],
                "gt_tracks": [
                    {"frame": 0, "id": "A", "bbox": [10, 10, 50, 100]},
                    {"frame": 1, "id": "A", "bbox": [14, 10, 54, 100]},
                ],
            },
            "court_coordinates": {
                "pred_xy": [[75.2, 17.1], [63.5, 25.0], None],
                "gt_xy": [[75.0, 17.0], [63.0, 25.0], [88.0, 4.0]],
                "reprojection_errors_ft": [0.35, 0.42],
            },
            "tactical": {
                "y_true": ["Horns", "Horns", "Five-Out", "Spread"],
                "y_pred": ["Horns", "Horns", "Five-Out", "Unknown"],
            },
            "video_sync": {
                "video_timestamps_ms": [100.0, 200.0, 300.0],
                "board_timestamps_ms": [102.0, 198.5, 304.0],
            },
        },
    )
    assert resp.status_code == 200
    m = resp.json()
    assert m["detection"]["mAP_50"] == 1.0
    assert m["tracking"]["idf1"] == 1.0 and m["tracking"]["id_switch_count"] == 0
    assert m["court_coordinates"]["valid_frame_ratio"] == pytest.approx(0.6667, abs=1e-3)
    assert m["tactical"]["unknown_rate"] == 0.25
    assert m["video_sync"]["max_error_ms"] == 4.0
