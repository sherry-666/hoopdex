"""Tests for the Pure-Local (Zero-LLM) Tactical Interpretation Engine:
1. Compound Event-Graph Set Matching (Pin Down -> DHO = Chicago/Zoom, Stagger, High-Low, Extra Pass, Tag the Roller, Closeout/X-Out)
2. Coach-Level Structured Event-Chain NLG & JSON Schema Validation
3. 48-dim Spatiotemporal Feature Extractor & On-Device Scikit-Learn Ensemble Trainer / Predictor + API Endpoints
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import jsonschema
import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))


def _make_trajectory_df(actor_paths: dict[str, list[tuple[float, float, float]]]) -> pd.DataFrame:
    rows = []
    for tid, pts in actor_paths.items():
        for i, (t, x, y) in enumerate(pts):
            vx = vy = spd = 0.0
            if i > 0:
                dt = max(1e-4, t - pts[i - 1][0])
                vx = (x - pts[i - 1][1]) / dt
                vy = (y - pts[i - 1][2]) / dt
                spd = float(np.hypot(vx, vy))
            rows.append(
                {
                    "track_id": tid,
                    "track_num": i,
                    "timestamp": t,
                    "frame_index": i,
                    "bbox_x1": 0.0, "bbox_y1": 0.0, "bbox_x2": 10.0, "bbox_y2": 20.0,
                    "foot_x": 5.0, "foot_y": 20.0,
                    "court_x": x, "court_y": y,
                    "std_court_x": x, "std_court_y": y,
                    "velocity_x": vx, "velocity_y": vy, "speed_fps": spd,
                    "acceleration_fps2": 0.0, "direction_deg": 0.0,
                    "detection_confidence": 0.9, "observation_state": "observed",
                }
            )
    return pd.DataFrame(rows)


def test_chicago_action_event_graph_and_coach_nlg():
    """Verify Pin Down off-ball screen followed by DHO triggers Chicago/Zoom Action + Coach Narrative."""
    from app.pipeline.tactical_rules import analyze_possession_rules

    ts = [0.0, 0.4, 0.8, 1.2, 1.6, 2.0, 2.4, 2.8, 3.2]
    # O1 (Big) holds ball at top-right wing (70, 35) for DHO
    # O2 (Screener) sets Pin Down at (80, 36) from t=0.4..1.2
    # O3 (Shooter) sprints off Pin Down from corner (86, 44) -> (78, 38) -> (71, 35) receiving DHO at t=2.0 -> drives
    df = _make_trajectory_df(
        {
            "O1": [(t, 70.0, 35.0) for t in ts],
            "O2": [(t, 80.5, 37.5) for t in ts],
            "O3": [
                (0.0, 86.0, 44.0), (0.4, 83.0, 41.0), (0.8, 79.5, 38.0), (1.2, 76.0, 36.5),
                (1.6, 72.5, 35.5), (2.0, 70.8, 35.0), (2.4, 74.0, 31.0), (2.8, 79.0, 27.0), (3.2, 83.0, 25.5),
            ],
            "O4": [(t, 87.5, 4.0) for t in ts],
            "O5": [(t, 65.0, 12.0) for t in ts],
            "D1": [(t, 73.5, 34.0) for t in ts],
            "D2": [(t, 82.0, 36.0) for t in ts],
            "D3": [(t, 82.5, 39.5) if t <= 1.2 else (t, 77.0, 35.5) for t in ts],
            "D4": [(t, 85.0, 8.0) for t in ts],
            "D5": [(t, 70.0, 15.0) for t in ts],
        }
    )
    meta = {
        f"O{i}": {"track_id": f"O{i}", "team_side": "offense", "display_name": f"Off#{i}", "identity_confidence": 0.9}
        for i in range(1, 6)
    }
    meta.update(
        {
            f"D{i}": {"track_id": f"D{i}", "team_side": "defense", "display_name": f"Def#{i}", "identity_confidence": 0.9}
            for i in range(1, 6)
        }
    )
    ball_frames = [
        {"timestamp": t, "ball_handler_track_id": "O1" if t < 2.0 else "O3", "std_court_x": 70.0 if t < 2.0 else 74.0, "std_court_y": 35.0 if t < 2.0 else 31.0}
        for t in ts
    ]
    ball_events = [
        {"event_type": "pass", "start_time": 1.8, "end_time": 2.0, "actor_track_id": "O1", "target_track_id": "O3", "court_x": 70.0, "court_y": 35.0, "end_court_x": 70.8, "end_court_y": 35.0}
    ]

    res = analyze_possession_rules(
        possession_id="P_CHI",
        source_type="SINGLE_POSSESSION",
        start_time=0.0,
        end_time=3.2,
        possession_complete=True,
        offensive_team="DEN",
        defensive_team="LAL",
        tracks_df=df,
        track_meta=meta,
        ball_frames=ball_frames,
        ball_events=ball_events,
        calibration_confidence=0.95,
    )

    action_types = [a["type"] for a in res["offense"]["actions"]]
    assert "Pin Down" in action_types, f"Expected Pin Down in {action_types}"
    assert "Dribble Handoff" in action_types, f"Expected DHO in {action_types}"
    assert res["offense"]["system"]["label"] in ("Chicago Action", "Zoom Action"), res["offense"]["system"]
    assert len(res["analysis"]["event_narrative"]) >= 3
    assert res["analysis"]["spatiotemporal_features"]["init_spacing_hull_sqft"] > 100.0
    assert "本地事件图谱战报" in res["analysis"]["summary_zh"]

    schema_obj = json.loads((ROOT / "schemas" / "tactical_analysis.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(instance={k: v for k, v in res.items() if not k.startswith("_")}, schema=schema_obj)


def test_local_ml_trainer_cv_and_inference(tmp_path):
    """Verify honest small-sample guard, on-device CPU training on 12 reviewed possessions, and live inference fusion."""
    db_file = tmp_path / "ml_test.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_file}"
    os.environ["DATA_DIR"] = str(tmp_path / "data")
    os.environ["MODELS_DIR"] = str(tmp_path / "models")

    from app.config import get_settings
    get_settings.cache_clear()

    from app import database
    database.engine = database._make_engine(os.environ["DATABASE_URL"])
    database.SessionLocal.configure(bind=database.engine)
    database.init_db(database.engine)

    from app.main import create_app
    from app.models import PlayerTrack, Possession, TacticalClassification, Video

    app = create_app()
    client = TestClient(app)

    # 1. With 0 samples, trainer MUST honestly refuse
    r0 = client.post("/api/local-ml/train").json()
    assert r0["trained"] is False

    # 2. Seed 12 reviewed possessions: 6 Horns + Man-to-Man, 6 Five-Out + Zone Defense
    db = database.SessionLocal()
    vid = Video(
        title="ML Training Corpus",
        original_filename="corpus.mp4",
        file_path=str(tmp_path / "corpus.mp4"),
        source_type="FULL_GAME",
    )
    db.add(vid)
    db.flush()

    ts = [0.0, 0.5, 1.0, 1.5, 2.0, 2.5]
    sample_pid = ""
    for idx in range(12):
        is_horns = idx < 6
        rng = np.random.default_rng(100 + idx)
        j = lambda s=0.6: float(rng.normal(0.0, s))

        if is_horns:
            paths = {
                f"o1_{idx}": [(t, 63.0 + t * 2 + j(), 25.0 + j()) for t in ts],
                f"o2_{idx}": [(t, 75.0 + j(), 17.0 + j()) for t in ts],
                f"o3_{idx}": [(t, 75.0 + j(), 33.0 + j()) for t in ts],
                f"o4_{idx}": [(t, 88.0 + j(), 4.0 + j()) for t in ts],
                f"o5_{idx}": [(t, 88.0 + j(), 46.0 + j()) for t in ts],
                # Man-to-Man following tightly
                f"d1_{idx}": [(t, 67.5 + t * 2 + j(), 25.0 + j()) for t in ts],
                f"d2_{idx}": [(t, 78.0 + j(), 18.0 + j()) for t in ts],
                f"d3_{idx}": [(t, 78.0 + j(), 32.0 + j()) for t in ts],
                f"d4_{idx}": [(t, 86.0 + j(), 7.5 + j()) for t in ts],
                f"d5_{idx}": [(t, 86.0 + j(), 42.5 + j()) for t in ts],
            }
            align_lbl, sys_lbl, def_lbl, cov_lbl = "Horns", "Horns Action", "Man-to-Man", "Drop Coverage"
        else:
            # Five-Out perimeter spacing + Zone anchors (attackers cross across stationary defenders)
            paths = {
                f"o1_{idx}": [(t, 62.0 + j(), 12.0 + t * 10 + j()) for t in ts],
                f"o2_{idx}": [(t, 62.0 + j(), 38.0 - t * 10 + j()) for t in ts],
                f"o3_{idx}": [(t, 71.0 + j(), 5.0 + j()) for t in ts],
                f"o4_{idx}": [(t, 88.0 + j(), 3.0 + j()) for t in ts],
                f"o5_{idx}": [(t, 88.0 + j(), 47.0 + j()) for t in ts],
                # Compact stationary 2-3 Zone defenders
                f"d1_{idx}": [(t, 73.0 + j(0.3), 18.0 + j(0.3)) for t in ts],
                f"d2_{idx}": [(t, 73.0 + j(0.3), 32.0 + j(0.3)) for t in ts],
                f"d3_{idx}": [(t, 84.0 + j(0.3), 12.0 + j(0.3)) for t in ts],
                f"d4_{idx}": [(t, 85.0 + j(0.3), 25.0 + j(0.3)) for t in ts],
                f"d5_{idx}": [(t, 84.0 + j(0.3), 38.0 + j(0.3)) for t in ts],
            }
            align_lbl, sys_lbl, def_lbl, cov_lbl = "Five-Out", "Motion Offense", "Zone Defense", "Switch"

        df = _make_trajectory_df(paths)
        pq = tmp_path / "data" / "tracks" / f"p_{idx}.parquet"
        pq.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(pq, index=False)

        poss = Possession(
            code=f"P{idx + 1:03d}",
            video_id=vid.id,
            source_type="FULL_GAME",
            start_time=0.0,
            end_time=2.5,
            tracking_parquet_path=str(pq),
            review_status="confirmed",
            status="analyzed",
        )
        db.add(poss)
        db.flush()
        sample_pid = poss.id

        for t_i, tid in enumerate(paths.keys()):
            db.add(
                PlayerTrack(
                    id=tid,
                    possession_id=poss.id,
                    video_id=vid.id,
                    track_num=t_i + 1,
                    team_side="offense" if tid.startswith("o") else "defense",
                )
            )
        db.add(
            TacticalClassification(
                possession_id=poss.id,
                source="human",
                is_active=True,
                offensive_alignment=align_lbl,
                offensive_system=sys_lbl,
                base_defense=def_lbl,
                screen_coverage=cov_lbl,
            )
        )
    db.commit()
    db.close()

    # 3. Train local ML models via API!
    tr_resp = client.post("/api/local-ml/train")
    assert tr_resp.status_code == 200
    tr_data = tr_resp.json()
    assert tr_data["trained"] is True, tr_data
    assert "offensive_alignment" in tr_data["trained_targets"]
    assert "base_defense" in tr_data["trained_targets"]
    assert tr_data["tasks"]["offensive_alignment"]["cv_macro_f1"] >= 0.85
    assert tr_data["tasks"]["base_defense"]["cv_macro_f1"] >= 0.85

    # 4. Inspect features + live local ML prediction via API
    feat_resp = client.get(f"/api/local-ml/features/{sample_pid}")
    assert feat_resp.status_code == 200
    fdata = feat_resp.json()
    assert fdata["feature_count"] == 48
    assert fdata["local_ml_prediction"]["predictions"]["offensive_alignment"]["label"] == "Five-Out"
    assert fdata["local_ml_prediction"]["predictions"]["base_defense"]["label"] == "Zone Defense"

    # 5. Status endpoint reflects trained bundle
    st_resp = client.get("/api/local-ml/status").json()
    assert st_resp["trained_model"] is not None
    assert st_resp["reviewed_possessions_count"] == 12
