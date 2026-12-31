"""Zoomed evidence never invents a track or changes a locked attempt."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.pipeline.ball_recovery import recover_highlight_ball
from app.pipeline.ball_tracker import BallFrame
from app.pipeline.detector import Detection
from app.pipeline.highlight_crops import HighlightCrops
from app.pipeline.tracker import ActiveTrack, TrackPoint


def box(x, y, label="basketball", score=.85):
    return Detection((x-6, y-6, x+6, y+6), score, 1, label)


def test_seam_shared_by_both_passes_at_source_resolution():
    frames = [(0., 0, np.zeros((360, 640, 3), np.uint8), 2.)]
    calls = []

    def detect(image, *, scale_to_orig, ball_conf):
        assert image.shape == (360, 360, 3) and scale_to_orig == 2.
        calls.append(1)
        if len(calls) == 1:
            return [box(638, 80), box(713, 90)]
        return [box(80, 80, score=.91), box(7, 90), box(100, 130, "person")]

    crops = HighlightCrops(frames, SimpleNamespace(detect=detect))
    ball, = crops.detections(0., "basketball", [20, 1000])
    assert ball.center == (640, 80) and ball.score == .91
    player, = crops.detections(0., "person", [900])
    assert player.center == (660, 130) and len(calls) == 2


def setup_clip():
    frames, points, balls = [], [], []
    for i, t in enumerate([0., .2, .4]):
        frames.append((t, i, np.full((360, 640, 3), (45, 85, 146), np.uint8), 1.))
        points.append(TrackPoint(t, i, (130, 100, 170, 200), 150, 200, .9, "observed",
                                 64., 20., action_tag="in_possession", action_score=.8))
        balls.append(BallFrame(t, 150., 145., 64., 20., 1, "dribbling", False, "observed", .81))
    balls[1] = replace(balls[1], observation_state="interpolated", confidence=.28)
    tracks = [ActiveTrack(1, None, np.zeros(4), None, .4, points=points)]
    detections = {t: [] for t, *_ in frames}
    crops = SimpleNamespace(detections=lambda *args: [box(165, 191)])
    return [frames, crops, tracks, {1: "offense"}, balls, [], detections]


def test_bounce_pixel_and_original_control_are_confirmed():
    args = setup_clip()
    assert recover_highlight_ball(*args) == {.2}
    b = args[4][1]
    assert (b.pixel_x, b.pixel_y) == (165, 191)
    assert b.ball_handler_track_num == 1 and b.observation_state == "observed"
    assert b.ball_state == "dribbling" and b.confidence == .85
    assert not recover_highlight_ball(*args)


@pytest.mark.parametrize("issue", ["shot", "cut", "manual", "ambiguous", "rim", "no_pose",
                                    "other_handler", "other_foot", "duplicate", "predicted"])
def test_never_borrow_a_bounce_across_a_boundary_or_crossing(issue):
    args = setup_clip()
    frames, crops, tracks, sides, balls, events, dets = args
    if issue == "shot":
        events.append(SimpleNamespace(event_type="shot", start_time=.25, end_time=.29))
    if issue == "cut":
        balls[-1].timestamp = .8
    if issue == "manual":
        balls[1].observation_state = "manual"
    if issue == "ambiguous":
        crops.detections = lambda *a: [box(165, 191), box(220, 122)]
    if issue == "rim":
        dets[.2] = [box(167, 190, "rim")]
    if issue == "no_pose":
        for pt in tracks[0].points:
            pt.action_tag = None
    if issue == "other_handler":
        balls[-1].ball_handler_track_num = 2
    if issue == "other_foot":
        tracks.append(replace(tracks[0], track_num=2))
        sides[2] = "defense"
    if issue == "duplicate":
        dets[.2] = [box(255, 185)]
    if issue == "predicted":
        tracks[0].points[1].reacquired = True
    before = deepcopy(balls)
    assert not recover_highlight_ball(*args)
    assert balls == before


@pytest.mark.parametrize("shoe", [False, True])
def test_unassigned_pixels_do_not_create_possession_or_a_floor_projection(shoe):
    args = setup_clip()
    frames, crops, tracks, sides, balls, events, dets = args
    tracks.clear()
    del balls[2:], frames[2:]
    del balls[0], frames[0]
    balls[0] = BallFrame(.2, None, None, None, None, None, "out_of_view", False, "missing", 0.)
    dets[.2] = [box(165, 191)]
    if shoe:
        dets[.2].append(Detection((130, 100, 170, 200), .95, 3, "person"))
    changed = recover_highlight_ball(*args)
    assert changed == (set() if shoe else {.2})
    assert balls[0].ball_handler_track_num is None and balls[0].estimated_court_x is None
    assert balls[0].pixel_x == (None if shoe else 165)
