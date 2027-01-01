"""A drive hidden behind a defender and the cases where we must abstain."""
from dataclasses import replace
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.pipeline import drive_continuity as drive
from app.pipeline.ball_tracker import BallEvent, _recover_shot_windows
from app.pipeline.detector import Detection
from app.pipeline.jersey_numbers import NUMBERS
from app.pipeline.tracker import ActiveTrack, TrackPoint


def _track(n, times, *, numbered=False):
    points = []
    for ts in times:
        x = 716 - 100 * ts
        p = TrackPoint(ts, round(ts * 20), (x-34, 155, x+34, 370), x, 370, .9, "observed")
        if numbered:
            p.number_read = np.array([.95 if j == "24" else 0. for j in NUMBERS])
        points.append(p)
    return ActiveTrack(n, None, np.zeros(4), None, times[-1], points=points)


def _scene(monkeypatch):
    images = []
    for i in range(-8, 17):
        frame = np.full((400, 850, 3), 128, np.uint8)
        x = 716 - i * 5
        if i not in (3, 4, 5):
            frame[185:310, x-28:x+28] = (50, 160, 40)
        images.append((i / 20, i, frame, 1.))
    dense = images[8:]
    monkeypatch.setattr(drive, "sample_video_frames", lambda *args: dense)
    detections = {}
    for i, (x, y) in enumerate([(670, 163), (637, 137), (616, 132), (604, 145), (598, 146), (607, 149)]):
        detections[(3+i) / 5] = [
            Detection((580, 140, 620, 160), .91, 6, "rim"),
            Detection((x-9, y-9, x+9, y+9), .82, 2, "basketball"),
        ]
    for ts in [.6, .8]:
        detections[ts].append(Detection(_track(3, [ts]).points[0].bbox, .94, 0, "person"))
    tracks = [_track(1, [-.4, -.2, 0], numbered=True), _track(2, [.2]),
              _track(3, [.4, .6, .8, 1., 1.2])]
    sides = {1: "offense", 2: "defense", 3: "offense"}
    jerseys = {1: "24", 2: None, 3: None}
    fallback = BallEvent("shot", 1.45, 1.6, 4, None, 87, 25, 88.75, 25, True, .78, "late rim")
    events = [fallback]
    _recover_shot_windows(detections, [], events, [fallback], (88.75, 25))
    assert events[0].start_time == .8 and events[0].actor_track_num is None
    return images, detections, tracks, sides, jerseys, events, Path("synthetic.mp4")


def test_recovered_board_position_blocks_conflicting_transfer(monkeypatch):
    args = _scene(monkeypatch)
    replay = [_track(1, [-.4, -.2, 0, .6]), *args[2][1:]]
    assert drive.recover_drive_releases(*args, replay_tracks=replay) == {}
    assert args[5][0].actor_track_num is None


def test_reconnect_driver_only_in_verified_frames(monkeypatch):
    args = _scene(monkeypatch)
    tracks, events = args[2], args[5]
    moves = drive.recover_drive_releases(*args)
    assert moves == {(3, .4): 1, (3, .6): 1, (3, .8): 1}
    assert events[0].actor_track_num == 1 and "Candidate" in events[0].evidence
    assert events[0].court_x is events[0].court_y is None
    assert events[0].start_time == .8 and events[0].end_time == 1.6
    replay = drive.relabel_replay_boxes(tracks, moves)
    assert [p.timestamp for p in replay[0].points] == [-.4, -.2, 0, .4, .6, .8]
    assert len(tracks[0].points) == 3 and len(tracks[2].points) == 5
    assert replay[0].points[-1].number_read is None
    assert [p.timestamp for p in replay[2].points] == [1., 1.2]


@pytest.mark.parametrize("case", [
    "cut", "long_gap", "other_kit", "crossing", "another_driver", "unprotected_gap",
    "pass", "weak_number", "manual", "new_number", "already_assigned", "no_approach", "no_source",
])
def test_ambiguous_drive_remains_unlinked(monkeypatch, case):
    args = _scene(monkeypatch)
    frames, det, tracks, sides, jerseys, events, _ = args
    if case == "cut":
        frames[15][2][:] = 255
    elif case == "long_gap":
        for _, _, im, _ in frames[12:20]:
            im[:] = 128
    elif case == "other_kit":
        frames[-1][2][180:315, 600:675] = (180, 45, 55)
    elif case == "crossing":
        tracks.append(_track(4, [.4]))
        sides[4] = "offense"
    elif case == "another_driver":
        tracks.append(_track(4, [-.4, -.2, 0], numbered=True))
        sides[4], jerseys[4] = "offense", "24"
    elif case == "unprotected_gap":
        tracks.pop(1)
    elif case == "pass":
        events.append(replace(events[0], event_type="pass", start_time=.1, end_time=.4))
    elif case == "weak_number":
        tracks[0].points[0].number_read = None
    elif case == "manual":
        del jerseys[3]
    elif case == "new_number":
        jerseys[3] = "23"
    elif case == "already_assigned":
        events[0].actor_track_num = 3
    elif case == "no_approach":
        det[.6].pop()
    elif case == "no_source":
        monkeypatch.setattr(drive, "sample_video_frames", lambda *args: [])
    before = [replace(e) for e in events]
    assert drive.recover_drive_releases(*args) == {}
    assert events == before
