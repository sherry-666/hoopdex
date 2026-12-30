"""Measured contact recovery on sparse highlights. No external models needed."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.pipeline import ball_recovery
from app.pipeline.ball_recovery import recover_contacts
from app.pipeline.ball_tracker import BallFrame
from app.pipeline.detector import Detection
from app.pipeline.tracker import ActiveTrack, TrackPoint


def ball(x, y=90):
    return Detection((x - 6, y - 6, x + 6, y + 6), .85, 1, "basketball")


def case(side="offense"):
    frames, points, balls, dets = [], [], [], {}
    for i, x in enumerate((300, 315)):
        t = i / 5
        frames.append((t, 6 * i, np.full((360, 640, 3), (30, 60, 160), np.uint8), 1.))
        points.append(TrackPoint(t, i, (x - 20, 50, x + 20, 150), x, 150, .91, "observed",
                                 action_tag="in_possession", action_score=.8))
        balls.append(BallFrame(t, None, None, None, None, None, "loose_ball", True, "missing", 0.))
        dets[t] = [ball(x)]
    tr = ActiveTrack(1, None, np.zeros(4), None, .2, points=points)
    return frames, dets, [tr], {1: side}, balls, []


def test_unknown_group_can_show_control_without_assigning_attack_or_coordinates():
    args = case("unknown")
    recover_contacts(*args)
    assert args[3] == {1: "unknown"}
    assert all(b.observation_state == "observed" and b.ball_handler_track_num == 1
               and b.estimated_court_x is None and b.estimated_court_y is None for b in args[4])


@pytest.mark.parametrize("problem", [
    "static", "predicted", "ambiguous", "defender", "referee", "shot_pose", "dead_ball",
    "distant_ball", "different_handler", "shot", "pass", "turnover", "rebound", "cool_patch",
])
def test_unsafe_pairs_cannot_establish_control(problem):
    args = case()
    frames, ds, tracks, sides, balls, events = args
    if problem == "static":
        ds[.2] = ds[0.]
    elif problem == "predicted":
        tracks[0].points[1].observation_state = "interpolated"
    elif problem == "ambiguous":
        tr = deepcopy(tracks[0])
        tr.track_num = 2
        tracks.append(tr)
        sides[2] = "offense"
    elif problem in ("defender", "referee"):
        sides[1] = "defense" if problem == "defender" else "referee"
    elif problem == "shot_pose":
        tracks[0].points[1].action_tag = "jump_shot"
    elif problem == "dead_ball":
        balls[1].ball_state = "dead_ball"
    elif problem == "distant_ball":
        balls[1].observation_state = "observed"
        balls[1].pixel_x, balls[1].pixel_y = 40., 50.
    elif problem == "different_handler":
        balls[1].ball_handler_track_num = 2
    elif problem == "cool_patch":
        frames[1][2][:] = (200, 80, 35)
    else:
        events.append(SimpleNamespace(event_type=problem, start_time=.1, end_time=.3))
    before = deepcopy(balls)
    recover_contacts(*args)
    assert balls == before


def test_interpolated_control_needs_a_new_ball_detection():
    args = case()
    _, ds, tracks, _, balls, _ = args
    for b in balls:
        b.ball_handler_track_num = 1
        b.ball_state = "dribbling"
    balls[0].observation_state = "observed"
    balls[1].observation_state = "interpolated"
    tracks[0].points[1].court_x, tracks[0].points[1].court_y = 52., 25.
    ds[0.] = ds[.2] = []
    recover_contacts(*args)
    assert balls[1].observation_state == "interpolated"
    ds[.2] = [ball(315)]
    recover_contacts(*args)
    assert balls[1].observation_state == "observed"
    assert balls[1].ball_state == "dribbling"
    assert (balls[1].estimated_court_x, balls[1].estimated_court_y) == (52., 25.)


def test_crop_uses_original_pixel_space_and_does_not_mutate_detections():
    args = case()
    frames, ds, _, _, balls, _ = args
    frames[1] = (.2, 6, frames[1][2], 2.)
    ds[.2] = []

    def detect(im, *, scale_to_orig, ball_conf):
        assert im.shape[:2] == (160, 160) and scale_to_orig == 2.
        return [ball(159)]

    recover_contacts(*args, detector=SimpleNamespace(detect=detect))
    assert ds[.2] == []
    assert balls[1].pixel_x == 315 and balls[1].observation_state == "observed"


@pytest.mark.parametrize("problem", ["none", "cut", "same_frame", "shot", "absent", "ambiguous"])
def test_intermediate_frame_confirms_contact_but_never_adds_a_timestamp(monkeypatch, problem):
    args = case("unknown")
    frames, ds, _, _, balls, _ = args
    ds[.2] = []
    frames[1] = (.2, 6, frames[1][2], 1.)
    closed = []
    cap = SimpleNamespace(set=lambda prop, v: v == 100, read=lambda: (True, frames[0][2]),
                          get=lambda prop: 0 if problem == "same_frame" else 100,
                          release=lambda: closed.append(True))
    monkeypatch.setattr(ball_recovery.cv2, "VideoCapture", lambda _: cap)

    def detect(frame, **kwargs):
        if "ball_conf" in kwargs or problem == "absent":
            return []
        x = 410 if problem == "cut" else 308
        player = Detection((x - 20, 50, x + 20, 150), .9, 3, "person",
                           "jump_shot" if problem == "shot" else "in_possession", .8)
        return [player, ball(x)] + ([player] if problem == "ambiguous" else [])

    recover_contacts(*args, detector=SimpleNamespace(detect=detect), video_path=Path("clip.mp4"))
    assert closed == [True]
    assert [b.timestamp for b in balls] == [0., .2]
    assert balls[0].ball_handler_track_num == (1 if problem == "none" else None)
    assert balls[1].observation_state == "missing"


def test_no_chain_from_newly_recovered_frames():
    frames, ds, tracks, sides, balls, events = case()
    p = deepcopy(tracks[0].points[-1])
    p.timestamp = .4
    tracks[0].points.append(p)
    frames.append((.4, 12, frames[0][2], 1.))
    balls.append(deepcopy(balls[-1]))
    balls[-1].timestamp = .4
    for i, b in enumerate(balls):
        b.observation_state = "interpolated" if i else "observed"
        b.ball_handler_track_num = 1
        b.ball_state = "dribbling"
    ds[0.] = []
    ds[.4] = [ball(315)]  # static across both weak observations
    recover_contacts(frames, ds, tracks, sides, balls, events)
    assert [b.observation_state for b in balls] == ["observed", "observed", "interpolated"]


def test_no_video_seek_across_a_recorded_pass(monkeypatch):
    args = case()
    args[1][.2] = []
    args[5].append(SimpleNamespace(event_type="pass", start_time=.06, end_time=.16))
    detector = SimpleNamespace(detect=lambda *a, **kw: [])
    monkeypatch.setattr(ball_recovery.cv2, "VideoCapture", lambda _: pytest.fail("unexpected seek"))
    recover_contacts(*args, detector=detector, video_path=Path("clip.mp4"))
    assert all(b.ball_handler_track_num is None for b in args[4])


def test_no_contact_pair_across_a_short_pass_between_frames():
    args = case()
    args[5].append(SimpleNamespace(event_type="pass", start_time=.06, end_time=.16))
    recover_contacts(*args)
    assert all(b.ball_handler_track_num is None for b in args[4])
