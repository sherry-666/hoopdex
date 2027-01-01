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


def crowded_scene():
    frames = [(i / 5, i, np.full((140, 600, 3), 100, np.uint8), 1.) for i in range(3)]
    maps = {t: (np.eye(3), .8) for t, *_ in frames}

    def make(n, state="observed"):
        points = []
        for t, i, im, _ in frames:
            x = n * 50 + i
            im[10:110, x-15:x+15] = 230 if n <= 6 else 25
            points.append(TrackPoint(t, i, (x-15, 10, x+15, 110), x, 110, .94, state,
                                     5*n+i, 25., 5*n+i, 25.))
        return ActiveTrack(n, None, np.array([]), None, .4, points=points)

    tracks = [make(i) for i in [1, 2, 3, 4, 7, 8]]
    tracks.append(make(5, "interpolated"))
    sides = {i: "offense" if i <= 6 else "defense" for i in range(1, 9)}
    return tracks, [*tracks, make(6)], sides, frames, maps, "NBA"


def test_restore_measured_run_only_removes_fills_and_does_not_change_action_tracks():
    from app.pipeline.player_recovery import restore_visible_players

    inputs = crowded_scene()
    tracks, count = restore_visible_players(*inputs)
    assert count == 3
    assert {a.track_num for a in tracks} == {1, 2, 3, 4, 6, 7, 8}
    recovered = next(a for a in tracks if a.track_num == 6)
    assert recovered.points[1].speed_fps == 5.
    assert all(p.observation_state == "observed" for p in recovered.points)
    assert inputs[1][-1].points[1].speed_fps == 0
    assert len(inputs[0][-1].points) == 3 and inputs[0][-1].track_num == 5
    assert restore_visible_players(tracks, *inputs[1:])[1] == 0


def test_partial_pruning_preserves_original_track_and_orders_samples():
    from app.pipeline.player_recovery import restore_visible_players

    tracks, before, sides, frames, maps, standard = crowded_scene()
    tracks[-1] = replace(tracks[-1], points=[tracks[-1].points[1]])
    tr = before[-1]
    tracks.append(replace(tr, points=[tr.points[0], tr.points[2]]))
    result, count = restore_visible_players(tracks, before, sides, frames, maps, standard)
    assert count == 1
    assert [p.timestamp for a in result if a.track_num == 6 for p in a.points] == [0., .2, .4]
    assert len(tracks[-1].points) == 2


@pytest.mark.parametrize("case", [
    "wrong_team", "sixth", "manual", "weak", "unmapped", "jump", "split", "reacquired",
    "other_track", "referee", "unknown", "no_contrast", "ambiguous", "jersey", "off_court",
])
def test_pruned_runs_require_independent_motion_kit_and_capacity_evidence(case):
    from app.pipeline.player_recovery import restore_visible_players
    from app.pipeline.jersey_numbers import NUMBERS

    tracks, before, sides, frames, maps, standard = crowded_scene()
    candidate = before[-1]
    mid = candidate.points[1]
    if case == "wrong_team":
        frames[1][2][:, 280:320] = 25
    elif case in ("sixth", "manual"):
        tracks[-1].points[1].observation_state = "manual" if case == "manual" else "observed"
    elif case == "weak":
        mid.detection_confidence = .4
    elif case == "unmapped":
        maps[.2] = (np.eye(3), .2)
    elif case == "jump":
        mid.court_x = 86.
    elif case == "split":
        candidate.points.pop(1)
    elif case == "reacquired":
        mid.reacquired = True
    elif case == "other_track":
        tracks[1].points[1].bbox = mid.bbox
    elif case == "referee":
        candidate.referee_votes = 10
    elif case == "unknown":
        sides[6] = "unknown"
    elif case == "no_contrast":
        frames[1][2][:] = 220
    elif case == "ambiguous":
        sides[9] = "offense"
        before.append(replace(candidate, track_num=9))
    elif case == "jersey":
        votes = np.zeros(len(NUMBERS))
        votes[NUMBERS.index("10")] = .97
        for p in [mid, tracks[0].points[1]]:
            p.number_read = votes
    elif case == "off_court":
        mid.court_x = 95.
    result, count = restore_visible_players(tracks, before, sides, frames, maps, standard)
    assert count == 0
    assert all(a.track_num != 6 for a in result)
