"""Small possession-level regressions independent of detector weights and video files."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.pipeline.action_recognizer import recognize_layer2_actions
from app.pipeline.ball_tracker import BallEvent, BallFrame, _pass_confidence, _recover_jump_pass
from app.pipeline.detector import Detection
from app.pipeline.spatiotemporal_imputer import reconnect_and_impute_tracks
from app.pipeline.tactical_rules import _post_touch
from app.pipeline.tracker import ActiveTrack, KalmanBBoxFilter, TrackPoint


def _frame(t):
    return BallFrame(t, 30, 40, 82, 20, 5, "dribbling", False, "observed", .8)


def test_superseded_shot_uses_hand_contacts_and_not_distance():
    frames = [_frame(i / 10) for i in range(5)]
    players = {b.timestamp: [(5, (20, 50, 60, 150), 72, 30, None, 0),
                              (6, (120, 50, 160, 150), 85, 22, None, 0)] for b in frames}
    observations = {}
    for b, x in zip(frames, [35, 55, 92, 125, 135]):
        b.ball_handler_track_num = None
        b.ball_state = "shooting"
        observations[b.timestamp] = Detection((x-5, 23, x+5, 33), .6, 2, "basketball")
    _recover_jump_pass(frames, observations, players, 0, 5, 6)
    assert [b.ball_handler_track_num for b in frames] == [5, 5, None, 6, 6]
    assert frames[2].ball_state == "passing"
    assert frames[3].estimated_court_x == 85
    score = _pass_confidence(frames, 1, 3)
    frames[3].observation_state = "interpolated"
    assert _pass_confidence(frames, 1, 3) < score < .85


@pytest.mark.parametrize("made", [True, False])
def test_make_closes_control_but_miss_allows_rebound(made):
    frames = [_frame(t) for t in [0, .5, .7, 1, 1.1, 1.6, 1.9]]
    events = [BallEvent("shot", .5, 1, 5, None, 82, 20, 88.75, 25, True, .85, ""),
              BallEvent("rebound", 1.1, 1.3, 6, None, 87, 22, None, None, True, .7, "")]
    result = recognize_layer2_actions(tracks=[], detections_by_ts={}, ball_frames=frames,
                                      ball_events=events, team_side_by_num={5: "offense", 6: "defense"},
                                      offensive_direction="right", offensive_score_delta=2 if made else 0)
    if made:
        assert [e.event_type for e in result.cleaned_events] == ["shot"]
        assert frames[0].ball_handler_track_num == 5
        assert frames[2].ball_state == "shooting" and frames[2].is_airborne_estimated
        assert all(f.ball_handler_track_num is None for f in frames[2:])
        assert all(f.ball_state == "dead_ball" and f.estimated_court_x is None for f in frames[4:])
    else:
        assert any(e.event_type == "rebound" for e in result.cleaned_events)
        assert not any(f.ball_state == "dead_ball" for f in frames)


def test_low_post_requires_contiguous_supported_control():
    times = [i / 10 for i in range(17)]
    group = pd.DataFrame(dict(timestamp=times, std_court_x=85, std_court_y=22))
    cfg = dict(postup_x_min=80, postup_min_duration_s=1.2)
    control = dict.fromkeys(times, "a")
    assert _post_touch(group, "a", control, set(times), cfg) == (0, 1.6)
    assert _post_touch(group, "a", control, {0, .1, 1.6}, cfg) is None
    assert _post_touch(group, "a", {.8: "a"}, set(times), cfg) is None
    control[.8] = "b"
    assert _post_touch(group, "a", control, set(times), cfg) is None
    control[.8] = "a"
    group.loc[8, "std_court_x"] = 70
    assert _post_touch(group, "a", control, set(times), cfg) is None


def _point(i, team, x, observed=True):
    return TrackPoint(i / 10, i, (x, 5, x+20, 55), x+10, 55, .9,
                      "observed" if observed else "interpolated", court_x=x, court_y=25, team_vote=team)


def _track(num, points):
    return ActiveTrack(num, KalmanBBoxFilter(points[0].bbox), np.ones(30), None,
                       points[-1].timestamp, points=points)


@pytest.mark.parametrize("ambiguous", [False, True])
def test_wrong_team_prefix_requires_unique_box_and_matching_vote(ambiguous):
    a = _track(1, [_point(i, 0, 82) for i in range(6)])
    b = _track(2, [_point(3, 1, 65)] + [_point(i, 0, 83) for i in range(11, 17)])
    host = _track(3, [_point(i, 1, 65, i != 3) for i in range(8)])
    tracks = [a, b, host]
    if ambiguous:
        tracks.append(_track(4, [_point(i, 1, 65 if i == 3 else 50, i != 3) for i in range(8)]))
    _, merged, _ = reconnect_and_impute_tracks(tracks, {1: "offense", 2: "offense", 3: "defense", 4: "defense"},
                                               [i / 10 for i in range(17)])
    if ambiguous:
        assert merged.get(2) != 1
    else:
        assert merged[2] == 1
        assert host.points[3].observation_state == "observed"
        assert a.points[8].observation_state == "interpolated"
        assert a.points[-1].timestamp == 1.6


@pytest.mark.parametrize("direction", ["left", "right", "unknown"])
def test_uncalibrated_cutaway_preserves_null_court_positions(direction):
    from app.pipeline.effective_tracks import effective_tracks

    raw = pd.DataFrame({"track_id": ["a", "a"], "timestamp": [0., .2],
                        "court_x": [None, None], "court_y": [None, None]})
    df = effective_tracks(raw, {"a": {}}, [], set(), [], direction, "NBA", 0., .4)
    assert len(df) == 2
    for column in ("court_x", "court_y", "std_court_x", "std_court_y"):
        assert pd.api.types.is_numeric_dtype(df[column])
        assert df[column].isna().all()
    assert raw.court_x.iloc[0] is None
