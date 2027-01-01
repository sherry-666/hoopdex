"""A track can temporarily switch to a referee, even with many player votes."""
from dataclasses import replace
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.pipeline.detector import Detection
from app.pipeline.referee_crossings import exclude_referee_crossings
from app.pipeline.tracker import ActiveTrack, TrackPoint


def scene():
    box = (30, 10, 80, 110)
    points = [TrackPoint(i / 5, i, box, 55, 110, .95, "observed", speed_fps=8.)
              for i in range(7)]
    points[1].observation_state = points[5].observation_state = "interpolated"
    tr = ActiveTrack(2, None, np.zeros(4), None, 1.2, points=points, player_votes=28, referee_votes=3)
    detections = {p.timestamp: [Detection(box, .91, 8, "referee")] for p in points[1:6]}
    return [tr], [replace(tr, points=list(points))], {2: "offense"}, detections


def test_mixed_track_drops_official_and_dependent_interpolations_only():
    args = scene()
    kept, pool, removed = exclude_referee_crossings(*args)
    assert removed == 3
    for tracks in (kept, pool):
        first, last = tracks[0].points
        assert (first.timestamp, last.timestamp) == (0., 1.2)
        assert first.speed_fps == 8. and last.speed_fps == 0.
    assert len(args[0][0].points) == 7
    assert args[0][0].points[-1].speed_fps == 8.


@pytest.mark.parametrize("case", ["uncertain", "player", "gap", "manual", "interpolation",
                                  "reacquired", "other_box", "official_track", "unknown"])
def test_keep_ambiguous_crossings(case):
    tracks, _, sides, detections = scene()
    p = tracks[0].points[3]
    if case == "uncertain":
        detections[.6] = [replace(detections[.6][0], score=.5)]
    elif case == "player":
        detections[.6].append(Detection(p.bbox, .83, 0, "person"))
    elif case == "gap":
        detections[.5] = []
    elif case == "manual":
        p.observation_state = "manual"
    elif case == "interpolation":
        # Two real detections and several overlapping fills are insufficient.
        tracks[0].points[4].observation_state = "interpolated"
    elif case == "reacquired":
        p.reacquired = True
    elif case == "other_box":
        p.bbox = (50, 10, 100, 110)
    elif case == "official_track":
        sides[2] = "referee"
    else:
        sides[2] = "unknown"
    kept, pool, removed = exclude_referee_crossings(tracks, [], sides, detections)
    assert not removed and not pool and kept[0] is tracks[0]


def test_full_speed_run_retains_no_tail_or_empty_tracks():
    tracks, _, sides, detections = scene()
    tr = tracks[0]
    points = [replace(tr.points[0], timestamp=i/30) for i in range(19)]
    detections = {p.timestamp: detections[.4] for p in points}
    pool = [replace(tr, points=points)]
    kept, before, removed = exclude_referee_crossings([replace(tr, points=points[::2])], pool, sides, detections)
    assert removed == 10 and not kept and not before


def test_pruned_anchors_cannot_leave_false_interpolations():
    tracks, pool, sides, detections = scene()
    tr = tracks[0]
    tracks = [replace(tr, points=tr.points[:2] + tr.points[5:])]
    kept, before, removed = exclude_referee_crossings(tracks, pool, sides, detections)
    assert removed == 0
    assert [p.timestamp for p in kept[0].points] == [0, 1.2]
    assert [p.timestamp for p in before[0].points] == [0, 1.2]
