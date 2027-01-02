"""Follow a supported number through a crossing without inventing a player."""
from collections import Counter
from dataclasses import replace
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.pipeline.jersey_crossings import repair_jersey_crossings
from app.pipeline.jersey_numbers import NUMBERS, clear_read
from app.pipeline.tracker import ActiveTrack, TrackPoint


def point(i, x, number=None):
    p = TrackPoint(i / 5, i, (x - 20, 0, x + 20, 100), x, 100, .92, "observed", i, 20)
    if number:
        p.number_read = np.zeros(len(NUMBERS))
        p.number_read[NUMBERS.index(number)] = .97
    return p


def track(n, points):
    return ActiveTrack(n, None, np.zeros(4), None, points[-1].timestamp, points=points)


def scene():
    first = track(1, [point(i, 50 + i * 3, "10" if i < 3 else None) for i in range(6)])
    second = track(2, [point(i, 79 - i * 3, "10" if i >= 3 else None) for i in range(6)])
    return [first, second], {1: "defense", 2: "defense"}


def boxes(tracks):
    return Counter((p.timestamp, p.bbox) for a in tracks for p in a.points if p.observation_state == "observed")


def test_repair_keeps_original_boxes_and_separate_replay_pool():
    tracks, sides = scene()
    extra = point(6, 70)
    replay = [tracks[0], replace(tracks[1], points=tracks[1].points + [extra])]
    result, board, splits, swaps, joins = repair_jersey_crossings(tracks, replay, sides, [])
    assert (splits, swaps, joins) == ({}, 1, 0)
    assert boxes(result) == boxes(tracks) and boxes(board) == boxes(replay)
    assert all(clear_read(p) == "10" for p in result[0].points)
    assert all(clear_read(p) is None for p in result[1].points)
    assert result[0].last_timestamp == 1 and board[0].last_timestamp == 1.2
    assert result[0].points[3].speed_fps == pytest.approx(5.)
    assert tracks[0].points[3].speed_fps == 0. and clear_read(tracks[0].points[3]) is None
    assert repair_jersey_crossings(result, board, sides, [])[3] == 0


@pytest.mark.parametrize("case", [
    "single", "opponent", "unknown", "far", "no_contact", "duplicate", "manual",
    "simultaneous", "interpolation", "reacquired", "jump", "competing", "weak",
])
def test_abstain_when_crossing_is_uncertain(case):
    tracks, sides = scene()
    a, b = tracks
    if case == "single":
        for p in b.points[4:]:
            p.number_read = None
    elif case in ("opponent", "unknown"):
        sides[2] = "offense" if case == "opponent" else "unknown"
    elif case == "far":
        for p in b.points:
            p.timestamp += 2.
    elif case == "no_contact":
        for p in b.points:
            p.bbox = (200, 0, 240, 100)
    elif case == "duplicate":
        for p, q in zip(a.points, b.points):
            p.bbox = q.bbox
    elif case == "manual":
        b.points[1].observation_state = "manual"
    elif case == "simultaneous":
        b.points[2] = point(2, 72, "10")
    elif case in ("interpolation", "reacquired", "weak"):
        for p in b.points[3:5]:
            if case == "interpolation":
                p.observation_state = "interpolated"
            elif case == "reacquired":
                p.reacquired = True
            else:
                p.detection_confidence = .4
    elif case == "jump":
        b.points[3].court_x = 65
    elif case == "competing":
        tracks.append(replace(b, track_num=3))
        sides[3] = "defense"
    result, _, _, swaps, joins = repair_jersey_crossings(tracks, tracks, sides, [])
    assert not swaps and not joins
    assert all(x is y for x, y in zip(result, tracks))


@pytest.mark.parametrize("number,expected", [("36", 1), ("10", 0), ("1", 0), ("70", 0)])
def test_long_gap_requires_incompatible_repeated_digits(number, expected):
    points = [point(i, 55, "10") for i in range(3)]
    points.append(replace(point(3, 56), observation_state="interpolated"))
    points.extend(point(i, 75, number) for i in range(7, 10))
    tracks = [track(4, points)]
    result, board, parents, swaps, _ = repair_jersey_crossings(tracks, tracks, {4: "defense", 9: "offense"}, [])
    assert not swaps and len(parents) == expected
    assert boxes(result) == boxes(board) == boxes(tracks)
    if expected:
        assert parents == {10: 4}
        assert [len(a.points) for a in result] == [3, 3]


@pytest.mark.parametrize("block", ["none", "uniform", "capacity", "wrong_number", "missing_frame"])
def test_displaced_number_needs_an_independent_continuation(block):
    tracks, sides = scene()
    a, b = tracks
    for i in range(3, 6):
        a.points[i] = point(i, 50 + i * 3, "2")
    a.points.extend(point(i, 80, "36") for i in range(10, 15))
    tracks.append(track(3, [point(i, 67, "20" if block == "wrong_number" else "2") for i in range(6, 12)]))
    sides[3] = "offense"
    frames = [(i / 5, i, np.full((120, 120, 3), 120, np.uint8), 1.) for i in range(7)]
    if block == "uniform":
        frames[-1][2][:] = (250, 10, 0)
    if block == "capacity":
        for n in range(4, 9):
            tracks.append(track(n, [point(4, n * 50)]))
            sides[n] = "offense"
    if block == "missing_frame":
        frames.pop()
    result, board, parents, swaps, joins = repair_jersey_crossings(tracks, tracks, sides, frames)
    assert len(parents) == swaps == 1
    assert joins == int(block == "none")
    assert boxes(result) == boxes(board) == boxes(tracks)
    if joins:
        assert all(t.track_num != 2 for t in result)
        assert len(next(t for t in result if t.track_num == 3).points) == 12


@pytest.mark.parametrize("x,conflict", [(40, False), (110, True)])
def test_one_measured_overlap_blocks_a_second_name_after_split(x, conflict):
    from app.pipeline.jersey_crossings import split_identity_conflicts

    first = track(1, [point(i, 40, "36") for i in range(3)])
    second = track(2, [point(i, x, "36" if i > 2 else None) for i in range(2, 6)])
    blocked = split_identity_conflicts([first, second], {1: "defense", 2: "defense"}, {2: 7})
    assert blocked == ({2} if conflict else set())


def test_manual_replay_frame_also_protects_action_inputs():
    tracks, sides = scene()
    replay = [tracks[0], replace(tracks[1], points=[replace(tracks[1].points[0], observation_state="manual"),
                                                   *tracks[1].points[1:]])]
    kept, board, parents, swaps, joins = repair_jersey_crossings(tracks, replay, sides, [])
    assert not parents and not swaps and not joins
    assert kept[0] is tracks[0] and board[1] is replay[1]
