"""Reacquisition requires a fresh, unused detection and two measured anchors."""
from dataclasses import replace
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.pipeline.detector import Detection
from app.pipeline.player_recovery import recover_player_detections
from app.pipeline.tracker import ActiveTrack, TrackPoint, load_tracks_parquet, save_tracks_parquet


def scene():
    frames = [(t, j, np.full((120, 180, 3), (150, 55, 22), np.uint8), 1.)
              for j, t in enumerate([0., .2, .4])]
    maps = {t: (np.diag([.25, .25, 1.]), .8) for t, *_ in frames}
    points = [TrackPoint(t, j, (60, 10, 90, 110), 75, 110, .8, "observed", 18.75, 27.5)
              for j, (t, *_) in enumerate(frames)]
    points[1].observation_state = "interpolated"
    tracks = [ActiveTrack(1, None, np.array([]), None, .4, points=points)]
    boxes = {.2: [Detection((64, 10, 94, 110), .91, 3, "person")]}
    return frames, boxes, tracks, maps, {1: "offense"}


def test_recovered_position_uses_new_pixels_and_preserves_action_inputs(tmp_path):
    inputs = scene()
    tracks, n = recover_player_detections(*inputs, "left", "NBA")
    p = tracks[0].points[1]
    assert n == 1 and p.observation_state == "observed" and p.reacquired
    assert p.bbox == inputs[1][.2][0].bbox
    assert (p.foot_x, p.court_x, p.court_y, p.std_court_x, p.std_court_y) == (79, 19.75, 27.5, 74.25, 22.5)
    assert p.speed_fps == 5 and tracks[0].points[2].velocity_x == -5
    assert inputs[2][0].points[1].observation_state == "interpolated"
    assert inputs[2][0].points[2].velocity_x == 0
    path = save_tracks_parquet(tmp_path/"track.parquet", {1: "a"}, tracks)
    assert load_tracks_parquet(path).reacquired.tolist() == [False, True, False]


@pytest.mark.parametrize("case", ["duplicate", "claimed", "competing", "weak", "no_box", "wrong_kit",
                                  "unknown", "bad_map", "jump", "manual", "long", "identical", "unbounded"])
def test_cannot_promote_an_unverified_interpolation(case):
    frames, boxes, tracks, maps, sides = scene()
    point = tracks[0].points[1]
    if case == "duplicate":
        boxes[.2].append(boxes[.2][0])
    if case == "claimed":
        tracks.append(replace(tracks[0], track_num=2, points=[replace(point, observation_state="observed")]))
    if case == "competing":
        tracks.append(replace(tracks[0], track_num=2))
        sides[2] = "defense"
    if case == "weak":
        boxes[.2][0].score = .15
    if case == "no_box":
        boxes.clear()
    if case == "wrong_kit":
        frames[1][2][:] = 248
    if case == "unknown":
        sides.clear()
    if case == "bad_map":
        maps.clear()
    if case == "jump":
        maps[.2][0][0, 2] = 18
    if case == "manual":
        point.observation_state = "manual"
    if case == "long":
        tracks[0].points[-1].timestamp = 2.
    if case == "identical":
        boxes[.2][0].bbox = point.bbox
    if case == "unbounded":
        tracks[0].points.pop()
    _, n = recover_player_detections(frames, boxes, tracks, maps, sides, "right", "NBA")
    assert n == 0 and not point.reacquired


@pytest.mark.parametrize("challenge", ["clear", "competing_fragment", "wrong_kit", "reacquired_anchor"])
def test_crop_cannot_steal_a_crossing_track_or_chain_a_recovery(challenge):
    from types import SimpleNamespace

    frames, detections, tracks, maps, sides = scene()
    crops = SimpleNamespace(detections=lambda *args: detections[.2])
    if challenge == "competing_fragment":
        tracks.append(replace(tracks[0], track_num=2, points=[tracks[0].points[1]]))
        sides[2] = "offense"
    elif challenge == "wrong_kit":
        frames[1][2][:] = 255
    elif challenge == "reacquired_anchor":
        tracks[0].points[0].reacquired = True
    result, count = recover_player_detections(frames, {}, tracks, maps, sides, "right", "NBA", crops=crops)
    assert count == int(challenge == "clear")
    assert result[0].points[1].reacquired == (challenge == "clear")
    assert tracks[0].points[1].observation_state == "interpolated"
