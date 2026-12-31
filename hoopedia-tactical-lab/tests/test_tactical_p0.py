"""Regression cases for sparse evidence, possession context and corrected trajectories."""
from __future__ import annotations

import io
import sys
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.models import (Base, BallTrack, Game, PlayerTrack, Possession, PossessionEvent,
                        ShotEvent, TacticalClassification, Team, Video)
from app.pipeline.analytics import compute_team_tactical_dna
from app.pipeline import orchestrator
from app.pipeline.tactical_rules import analyze_possession_rules
from app.routers.exports import export_possession
from app.routers.possessions import add_manual_edit, redo_manual_edit, undo_manual_edit, update_possession
from app.schemas import ManualPositionEdit, PossessionUpdate


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all([Team(id=k, abbreviation=k, name=k) for k in ("A", "B")])
        session.add(Game(id="g", title="test", home_team_id="A", away_team_id="B"))
        session.add(Video(id="v", game_id="g", original_filename="test", file_path="test",
                          title="test", source_type="FULL_GAME"))
        session.commit()
        yield session


def test_ppp_filters_each_possession_on_both_sides(db):
    for i, (status, points) in enumerate([("confirmed", 2), ("corrected", 3), ("unreviewed", 0),
                                           ("indeterminate", 1), ("confirmed", None)]):
        db.add(Possession(id=str(i), video_id="v", start_time=i*6, end_time=i*6+6, offensive_team_id="A",
                          defensive_team_id="B", source_type="FULL_GAME", review_status=status,
                          points_scored=points, possession_complete=True))
        db.add(TacticalClassification(possession_id=str(i), finishing_play_type="Cut"))
    db.commit()
    offense = compute_team_tactical_dna(db, "A")
    assert offense["offensive_sample"]["eligible_official_possessions"] == 2
    assert offense["offensive_dna"]["mutually_exclusive_finishing"][0]["official_ppp"] == 2.5
    assert compute_team_tactical_dna(db, "B")["defensive_dna"]["official_ppp_allowed"] == 2.5


@pytest.mark.parametrize("count,frames,moving,state", [
    (3, 4, False, "observed"), (5, 16, False, "observed"),
    (5, 6, True, "observed"), (5, 16, True, "interpolated"),
])
def test_no_scheme_without_sustained_visible_matchups(count, frames, moving, state):
    meta, rows = {}, []
    for j in range(2*count):
        tid = str(j)
        meta[tid] = dict(team_side="offense" if j < count else "defense", display_name=tid)
        for t in range(frames):
            rows.append(dict(timestamp=t/5, track_id=tid, std_court_x=68+(j//count)*2 + (t/3 if moving else 0),
                             std_court_y=6+(j % count)*8, speed_fps=0, observation_state=state))
    result = analyze_possession_rules(
        possession_id="p", source_type="HIGHLIGHTS", start_time=0, end_time=frames/5,
        offensive_team="A", defensive_team="B", possession_complete=False,
        tracks_df=pd.DataFrame(rows), track_meta=meta, ball_frames=[], ball_events=[])
    assert result["defense"]["base_defense"]["label"] == "Unknown"
    assert result["defense"]["formation"]["label"] is None


def test_corrected_view_is_shared_and_reversible(db, tmp_path, monkeypatch):
    path = tmp_path / "p.parquet"
    db.add(Possession(id="p", video_id="v", game_id="g", start_time=0, end_time=1, offensive_team_id="A",
                      defensive_team_id="B", offensive_direction="right", review_status="confirmed", tracking_parquet_path=str(path)))
    rows = []
    for i, team in enumerate(("A", "B")):
        db.add(PlayerTrack(id=team, possession_id="p", video_id="v", track_num=i+1,
                           team_side="offense" if i == 0 else "defense", team_id=team))
        for k in range(11):
            rows.append(dict(track_id=team, track_num=i+1, frame_index=k, timestamp=k/10, court_x=75.,
                             court_y=25., std_court_x=75., std_court_y=25., speed_fps=0., direction_deg=0.,
                             bbox_x1=1., bbox_x2=2., bbox_y1=1., bbox_y2=2., foot_x=1., foot_y=2.,
                             observation_state="observed", detection_confidence=0.9))
    pd.DataFrame(rows).to_parquet(path, index=False)
    original = path.read_bytes()
    db.add(BallTrack(possession_id="p", timestamp=0.5, estimated_court_x=75., estimated_court_y=25.,
                     ball_handler_track_id="A", ball_state="shooting"))
    db.add(ShotEvent(possession_id="p", timestamp=0.5, shooter_track_id="A", court_x=75., court_y=25.,
                     shot_type="Catch and Shoot", shot_zone="Mid-Range", source="layer2"))
    db.add(PossessionEvent(possession_id="p", event_type="shot", actor_track_id="A", start_time=0.5,
                           end_time=1., court_x=75., court_y=25., source="layer2"))
    db.commit()

    def view():
        return orchestrator.get_possession_tracking_payload(db, "p")

    add_manual_edit("p", ManualPositionEdit(timestamp=0.5, target_type="drawing", payload={"text": "note"}), db)
    assert db.get(Possession, "p").review_status == "confirmed"
    add_manual_edit("p", ManualPositionEdit(timestamp=0.53, track_id="A", court_x=89, court_y=2), db)
    assert db.get(Possession, "p").review_status == "unreviewed"
    assert view()["shots"][0]["shot_zone"] == "Corner Three"
    unedited, _ = orchestrator.get_effective_tracking(db, "p", apply_edits=False)
    assert unedited["shots"][0]["shot_zone"] == "Mid-Range"
    assert unedited["trajectories"]["A"][5]["court_x"] == 75
    assert view()["events"][0]["court_x"] == 89
    assert view()["ball"][0]["estimated_court_x"] == 89
    undo_manual_edit("p", db)
    assert view()["trajectories"]["A"][5]["court_x"] == 75
    redo_manual_edit("p", db)
    add_manual_edit("p", ManualPositionEdit(timestamp=0.53, target_type="ball_position", court_x=88, court_y=3), db)
    assert view()["ball"][0]["estimated_court_x"] == 88
    assert path.read_bytes() == original
    for fmt, read in (("coords_csv", pd.read_csv), ("parquet", pd.read_parquet)):
        df = read(io.BytesIO(export_possession("p", format=fmt, db=db).body))
        assert df.loc[(df.track_id == "A") & (df.timestamp == 0.5), "court_x"].item() == 89

    seen = {}
    def capture_board(df, *args, **kwargs):
        seen["board"] = df[df.observation_state == "manual"].court_x.item()
        return []
    def capture_prompt(*args, **kw):
        seen["summary"] = kw["tracking_summary"]
        return {"status": "not_configured"}
    monkeypatch.setattr(orchestrator, "render_board_keyframes_for_ai", capture_board)
    monkeypatch.setattr(orchestrator, "analyze_possession_with_gemini", capture_prompt)
    orchestrator.run_possession_tactical_analysis(db, "p", use_gemini=True)
    active = db.query(TacticalClassification).filter_by(possession_id="p", is_active=True).one()
    assert isinstance(active.structured_json["local_matchups"], list)
    assert active.structured_json["formation_analysis"]["source"] == "local_geometry_v1"
    assert seen["board"] == 89
    assert any(p["x"] == 89 for pts in seen["summary"]["sampled_trajectories_ft"].values() for p in pts)
    assert seen["summary"]["manual_ball_positions"][0]["estimated_court_y"] == 3

    updated = update_possession("p", PossessionUpdate(offensive_team_id="B", offensive_direction="left"), db)
    assert updated.defensive_team_id == "A"
    assert view()["trajectories"]["A"][5]["std_court_x"] == 5
    assert view()["ball"][0]["std_court_y"] == 47
    assert view()["ball"][0]["ball_handler_track_id"] is None
    assert not view()["shots"]
    assert {t["team_id"]: t["team_side"] for t in view()["tracks"]} == {"A": "defense", "B": "offense"}
    assert path.read_bytes() == original

    addition = add_manual_edit("p", ManualPositionEdit(
        timestamp=0.5, target_type="player_add", court_x=18, court_y=22,
        payload={"display_name": "Added player", "team_side": "offense"}), db)
    tid = addition["id"]
    assert view()["trajectories"][tid][0]["std_court_x"] == 76
    add_manual_edit("p", ManualPositionEdit(timestamp=0.5, target_type="player_delete", track_id=tid), db)
    assert tid not in view()["trajectories"]
    assert tid not in {t["track_id"] for t in view()["tracks"]}
    assert path.read_bytes() == original


def test_local_formation_stats_skip_replays_old_versions_and_unknown_teams(db):
    sample = dict(source="local_geometry_v1", duration=5, windows=[
        dict(side="offense", duration=1.2, label="Horns"),
        dict(side="defense", duration=.7, label="Man-to-Man"),
    ])
    for k in ("live", "replay", "unassigned", "old"):
        db.add(Possession(id=k, video_id="v", start_time=0, end_time=5, is_replay=k == "replay",
                          offensive_team_id="A" if k != "unassigned" else None,
                          defensive_team_id="B" if k != "unassigned" else None, source_type="HIGHLIGHTS"))
        db.add(TacticalClassification(possession_id=k, structured_json={} if k == "old" else {"formation_analysis": sample}))
    db.add(TacticalClassification(possession_id="live", is_active=False, structured_json={"formation_analysis": sample}))
    db.commit()
    a = compute_team_tactical_dna(db, "A")["formation_analysis"]
    b = compute_team_tactical_dna(db, "B")["formation_analysis"]
    assert a["offense"]["analyzed"] == b["defense"]["analyzed"] == 1
    assert a["offense"]["coverage"] == .24 and b["defense"]["coverage"] == .14
    assert a["defense"]["coverage"] is b["offense"]["coverage"] is None


def test_review_preserves_local_formation_evidence(db):
    from app.routers.possessions import review_possession
    from app.schemas import ReviewPossessionRequest
    sample = dict(source="local_geometry_v1", duration=5, windows=[], reasons={}, checks={})
    db.add(Possession(id="clip", video_id="v", start_time=0, end_time=5, source_type="HIGHLIGHTS"))
    db.add(TacticalClassification(possession_id="clip", structured_json={"formation_analysis": sample}))
    db.commit()
    review_possession("clip", ReviewPossessionRequest(
        review_status="corrected", structured_override={"formation_analysis": {"windows": ["invented"]}, "local_matchups": ["fake"]},
    ), db)
    active = db.query(TacticalClassification).filter_by(possession_id="clip", is_active=True).one()
    assert "local_matchups" not in active.structured_json
    assert active.source == "human" and active.structured_json["formation_analysis"] == sample
