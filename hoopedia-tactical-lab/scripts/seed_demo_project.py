#!/usr/bin/env python3
"""Seed one real processed basketball demo project in the local SQLite DB using the ACTUAL
YOLOX-S ONNX + ByteTrack + Homography + Tactical Rules pipeline (zero fabricated trajectories).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))

from fastapi.testclient import TestClient

from app.config import get_settings
from app.database import SessionLocal, init_db
from app.main import create_app
from app.pipeline.orchestrator import launch_video_processing_job
from generate_demo_video import generate_demo_video


def main() -> int:
    settings = get_settings()
    settings.ensure_dirs()
    init_db()

    demo_mp4 = settings.data_dir / "demo_horns_pnr.mp4"
    demo_gt = settings.data_dir / "demo_horns_pnr_gt.json"
    gt = generate_demo_video(demo_mp4, demo_gt, duration=6.0, fps=20.0)

    app = create_app()
    client = TestClient(app)

    # Check if already seeded
    existing = client.get("/api/videos").json()
    for v in existing:
        if v["title"] == "DEN vs LAL — Q4 Horns High P&R (Demo)":
            print(f"Demo project already exists: video_id={v['id']}")
            return 0

    roster = [
        {"team": "home", "full_name": "Nikola Jokic", "jersey_number": "15", "position": "C", "nba_player_id": 203999, "is_starter": True},
        {"team": "home", "full_name": "Jamal Murray", "jersey_number": "27", "position": "PG", "nba_player_id": 1627750, "is_starter": True},
        {"team": "home", "full_name": "Aaron Gordon", "jersey_number": "32", "position": "PF", "nba_player_id": 203932, "is_starter": True},
        {"team": "home", "full_name": "Michael Porter Jr.", "jersey_number": "1", "position": "SF", "nba_player_id": 1629008, "is_starter": True},
        {"team": "home", "full_name": "Christian Braun", "jersey_number": "0", "position": "SG", "nba_player_id": 1631128, "is_starter": True},
        {"team": "away", "full_name": "LeBron James", "jersey_number": "23", "position": "SF", "nba_player_id": 2544, "is_starter": True},
        {"team": "away", "full_name": "Anthony Davis", "jersey_number": "3", "position": "C", "nba_player_id": 203076, "is_starter": True},
        {"team": "away", "full_name": "D'Angelo Russell", "jersey_number": "1", "position": "PG", "nba_player_id": 1626156, "is_starter": True},
        {"team": "away", "full_name": "Austin Reaves", "jersey_number": "15", "position": "SG", "nba_player_id": 1630559, "is_starter": True},
        {"team": "away", "full_name": "Rui Hachimura", "jersey_number": "28", "position": "PF", "nba_player_id": 1629060, "is_starter": True},
    ]

    with open(demo_mp4, "rb") as f:
        up = client.post(
            "/api/videos/upload",
            files={"file": ("demo_horns_pnr.mp4", f, "video/mp4")},
            data={
                "title": "DEN vs LAL — Q4 Horns High P&R (Demo)",
                "source_type": "HIGHLIGHTS",
                "processing_mode": "balanced",
                "game_date": "2026-04-15",
                "season": "2025-26",
                "home_team_abbr": "DEN",
                "home_team_name": "Denver Nuggets",
                "home_jersey_color": "#2563eb",
                "away_team_abbr": "LAL",
                "away_team_name": "Los Angeles Lakers",
                "away_jersey_color": "#dc2626",
                "court_standard": "NBA",
                "roster_json": json.dumps(roster),
            },
        )
    up.raise_for_status()
    video = up.json()
    vid = video["id"]
    poss = client.get(f"/api/videos/{vid}/possessions").json()[0]
    poss_id = poss["id"]

    # Save exact 4-point manual court Homography
    cal = client.post(
        "/api/calibration/save",
        json={
            "video_id": vid,
            "possession_id": poss_id,
            "timestamp": 1.0,
            "court_standard": "NBA",
            "points": gt["calibration_landmarks"],
            "reproject_downstream": False,
        },
    )
    cal.raise_for_status()

    # Run real YOLOX-S ONNX detection + ByteTrack + RapidOCR + team classification + ball tracking + tactical rules
    db = SessionLocal()
    job = launch_video_processing_job(
        db,
        vid,
        {
            "mode": "balanced",
            "possession_id": poss_id,
            "auto_segment": False,
            "auto_calibrate": False,
            "run_ocr": True,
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

    # Match each real tracked trajectory's t=1.0s foot position to ground-truth roster label (simulating analyst manual confirmation)
    tr = client.get(f"/api/possessions/{poss_id}/tracking").json()
    gt_f = min(gt["frames"], key=lambda fr: abs(fr["timestamp"] - 1.0))
    detail = client.get(f"/api/videos/{vid}").json()
    roster_by_name = {r["full_name"]: r for r in detail["roster"]}

    confirmed_n = 0
    used_gt_ids = set()
    for track in tr["tracks"]:
        pts = tr["trajectories"].get(track["track_id"], [])
        valid_pts = [p for p in pts if p["court_x"] is not None]
        if not valid_pts:
            continue
        p_ref = min(valid_pts, key=lambda p: abs(p["timestamp"] - 1.0))
        cands = [g for g in gt_f["players"] if g["id"] not in used_gt_ids]
        if not cands:
            continue
        nearest = min(cands, key=lambda g: ((g["court_x"] - p_ref["court_x"]) ** 2 + (g["court_y"] - p_ref["court_y"]) ** 2) ** 0.5)
        dist = ((nearest["court_x"] - p_ref["court_x"]) ** 2 + (nearest["court_y"] - p_ref["court_y"]) ** 2) ** 0.5
        if dist < 4.0:
            used_gt_ids.add(nearest["id"])
            r_entry = roster_by_name.get(nearest["name"], {})
            client.patch(
                f"/api/tracks/{track['track_id']}/identity",
                json={
                    "display_name": nearest["name"],
                    "jersey_number": nearest["num"],
                    "player_id": r_entry.get("player_id"),
                    "team_side": nearest["side"],
                    "team_color_hex": "#2563eb" if nearest["side"] == "offense" else "#dc2626",
                },
            )
            confirmed_n += 1

    # Re-run local tactical rules after identity confirmation so player roles display confirmed real names
    client.post(f"/api/possessions/{poss_id}/analyze", json={"use_rules": True, "use_gemini": False})
    print(f"Seeded real analyzed project: video_id={vid}, possession_id={poss_id}, tracks={len(tr['tracks'])}, confirmed_identities={confirmed_n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
