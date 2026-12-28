"""Combinations require linked actors and times. Re-detection requires matching boxes."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.models import (BallTrack, Base, ManualCorrection, PlayerIdentity, PlayerTrack, Possession,
                        PossessionEvent, ShotEvent, Video)
from app.pipeline.action_recognizer import ActionStep
from app.pipeline.play_breakdown import build_play_breakdowns
from app.pipeline.track_continuity import match_previous_tracks, remap_references


def step(kind, actor, start, end, target=None, **details):
    return ActionStep(0, kind, kind, "same name", actor_track_id=actor, target_track_id=target,
                      start_time=start, end_time=end, details=details)


def plays(*steps, state="observed", rotate=False):
    payload = {"tracks": [], "trajectories": {}}
    for n, tid in enumerate("ABCDX", 1):
        payload["tracks"].append(dict(track_num=n, track_id=tid, display_name="Player "+tid, team_side="offense" if n <= 3 else "defense"))
        payload["trajectories"][tid] = [dict(timestamp=i/10, observation_state=state, court_x=n*4, court_y=5)
                                         for i in range(41)]
    if rotate:
        for tid in ("D", "X"):
            for point in payload["trajectories"][tid]:
                if point["timestamp"] < 2.4:
                    point["court_x"] = 20 if tid == "D" else 16
    for n, s in enumerate(steps, 1):
        s.seq = n
    return build_play_breakdowns(payload, steps)


def test_screen_pass_roles_and_defender():
    sequence = [step("hold_ball", "A", 0, 2), step("screen", "B", 1, 1.5, "A"),
                step("pass", "A", 2, 2.3, "C"), step("shot", "C", 2.7, 3, shot_type="Catch and Shoot")]
    result, = plays(*sequence)
    assert result["kind"] == "screen_pass" and result["step_ids"] == [2, 3, 4]
    assert result["catch_to_shot_s"] == 0.4 and result["shot_made"] is None
    assert [(r["role"], r["track_id"]) for r in result["roles"]] == [
        ("screener", "B"), ("handler", "A"), ("passer", "A"), ("shooter", "C"),
        ("pass_defender", "D"), ("shot_defender", "D")]
    assert result["roles"][-1]["distance_ft"] == 4
    assert result["roles"][-1]["display_name"] == "Player D"
    assert result["roles"][-1]["other_display_name"] == "Player C"
    assert len(plays(*sequence, state="interpolated")[0]["roles"]) == 4
    rotated, = plays(*sequence, rotate=True)
    assert rotated["roles"][-1]["role"] == "shot_defender"
    assert all(item["role"] != "pass_defender" for item in rotated["roles"])
    sequence[1].actor_track_id = "C"
    assert plays(*sequence)[0]["kind"] == "screen_return"
    assert plays(*sequence[:2], step("shot", "A", 2, 3))[0]["kind"] == "screen_shot"
    assert plays(*sequence[1:])[0]["kind"] == "catch_shoot"


@pytest.mark.parametrize("flag,expected", [("is_kickout", "drive_kick"), ("is_handoff", "handoff"),
                                           ("unused", "extra_pass")])
def test_linked_passing(flag, expected):
    result, = plays(step("pass", "A", 0.1, 0.4, "B"), step("pass", "B", 0.9, 1.1, "C", **{flag: True}),
                    step("shot", "C", 1.6, 2, shot_type="Catch and Shoot"))
    assert result["kind"] == expected


@pytest.mark.parametrize("interruption", ["rebound", "shot", "turnover", "steal", "block", "hold_ball", "pass"])
def test_never_bridge_a_change_of_control(interruption):
    assert not plays(step("pass", "A", 1, 1.2, "C"), step(interruption, "B", 1.4, 1.8, "A"),
                     step("shot", "C", 2, 3, shot_type="Catch and Shoot"))


def test_ignore_late_unrelated_or_opponent_pass():
    for tid, time in [("D", 1.8), ("A", 1.8), ("C", 3.6)]:
        assert not plays(step("pass", "B", 1, 1.3, tid), step("shot", "C", time, 4, shot_type="Catch and Shoot"))


@pytest.fixture
def lab(tmp_path):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        path = tmp_path / "samples.parquet"
        db.add(Video(id="v", original_filename="v", file_path="v", title="v"))
        poss = Possession(id="p", video_id="v", start_time=0, end_time=2, tracking_parquet_path=str(path))
        db.add(poss)
        for num, tid in enumerate(("a", "b"), 1):
            db.add(PlayerTrack(id=tid, possession_id="p", video_id="v", track_num=num))
            db.add(PlayerIdentity(track_id=tid, possession_id="p", display_name=tid, player_id="p"+tid))
        db.commit()
        yield db, poss, path


def test_redetection_needs_unambiguous_bidirectional_video_overlap(lab):
    db, poss, path = lab
    pd.DataFrame([dict(timestamp=i/10, observation_state="observed", track_id="a",
                       bbox_x1=0, bbox_y1=0, bbox_x2=10, bbox_y2=30) for i in range(15)]).to_parquet(path)

    def track(num, n=15, state="observed"):
        return SimpleNamespace(track_num=num, points=[SimpleNamespace(timestamp=i/10, bbox=(0, 0, 10, 30),
                                                                      observation_state=state) for i in range(n)])
    assert match_previous_tracks(db, poss, [track(22)])[22].id == "a"
    assert not match_previous_tracks(db, poss, [track(1, n=8)])
    assert not match_previous_tracks(db, poss, [track(1), track(2)])
    assert not match_previous_tracks(db, poss, [track(1, state="interpolated")])


def test_swap_boundary_preserves_pass_start_updates_catch_shot_and_undo(lab):
    db, poss, _ = lab
    event = PossessionEvent(possession_id="p", event_type="pass", actor_track_id="a",
                            target_track_id="a", start_time=0.7, end_time=1.1)
    ball = BallTrack(possession_id="p", timestamp=1.0, ball_handler_track_id="a")
    shot = ShotEvent(possession_id="p", timestamp=1.4, shooter_track_id="a", shooter_player_id="pa")
    edit = ManualCorrection(possession_id="p", target_type="player_position", timestamp=1.2,
                            payload_json={"track_id": "b"}, is_active=False)
    db.add_all([event, ball, shot, edit])
    db.commit()
    remap_references(db, poss.id, {"a": "b", "b": "a"}, 1.0)
    db.commit()
    assert (event.actor_track_id, event.target_track_id) == ("a", "b")
    assert (ball.ball_handler_track_id, shot.shooter_track_id, shot.shooter_player_id) == ("b", "b", "pb")
    assert edit.payload_json["track_id"] == "a"
