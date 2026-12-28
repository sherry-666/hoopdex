"""Team colors, shots, scoreboard and court lines as they look in broadcast footage. All pictures here are drawn."""
from __future__ import annotations

import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.pipeline.action_recognizer import recognize_layer2_actions  # noqa: E402
from app.pipeline.ball_tracker import BallEvent  # noqa: E402
from app.pipeline.court_alignment import _camera, _court, _project, align_homographies  # noqa: E402
from app.pipeline.detector import Detection  # noqa: E402
from app.pipeline.jersey_color import JerseyColorModel, chest_pixels, ground_pixels  # noqa: E402
from app.pipeline.scene_detector import parse_broadcast_scorebug  # noqa: E402
from app.pipeline.shot_flight import ball_near_hands, drop_static_balls, find_rim_flights  # noqa: E402
from app.pipeline.tracker import ByteTrackReID  # noqa: E402

WOOD, PAINT = (140, 185, 225), (60, 110, 40)          # BGR
WHITE, NAVY, SKIN = (235, 235, 235), (120, 50, 30), (90, 120, 170)


# ---- jersey colors -----------------------------------------------------------------------------
def _floor_with(players: list[tuple[int, tuple[int, int, int]]]) -> tuple[np.ndarray, list[Detection]]:
    frame = np.full((540, 960, 3), WOOD, np.uint8)
    dets = []
    for x, jersey in players:
        cv2.rectangle(frame, (x + 10, 200), (x + 40, 320), SKIN, -1)
        cv2.rectangle(frame, (x + 5, 220), (x + 45, 285), jersey, -1)
        dets.append(Detection((x, 200, x + 50, 320), 0.9, 1, "person"))
    return frame, dets


def _model(frame: np.ndarray, dets: list[Detection]) -> JerseyColorModel | None:
    boxes = [d.bbox for d in dets] * 10
    return JerseyColorModel.fit("#FFFFFF", "#002B5E", [chest_pixels(frame, b) for b in boxes],
                                [ground_pixels(frame, b) for b in boxes])


def test_jersey_votes_follow_the_colors_in_the_clip():
    frame, dets = _floor_with([(100, WHITE), (300, NAVY), (500, WHITE), (700, NAVY)])
    model = _model(frame, dets)
    assert model is not None
    assert [model.vote(chest_pixels(frame, d.bbox)) for d in dets] == [0, 1, 0, 1]
    assert model.vote(np.full((400, 3), cv2.cvtColor(np.uint8([[SKIN]]), cv2.COLOR_BGR2LAB)[0, 0], np.float32)) is None


def test_no_jersey_model_when_only_one_team_is_seen():
    assert _model(*_floor_with([(100, WHITE), (300, WHITE)])) is None


def test_a_track_does_not_move_to_a_player_of_the_other_team():
    frame, dets = _floor_with([(300, WHITE), (600, NAVY)])
    tracker = ByteTrackReID(jersey_colors=_model(frame, dets))
    for i in range(6):
        tracker.update(i / 10, i, *_floor_with([(300, WHITE), (600, NAVY)]))
    # The white player disappears and a navy one stands where he was
    for i in range(6, 12):
        tracker.update(i / 10, i, *_floor_with([(305, NAVY), (600, NAVY)]))
    for t in tracker.finalize(min_points=2):
        assert len({p.team_vote for p in t.points if p.team_vote is not None}) == 1


# ---- shots -------------------------------------------------------------------------------------
RIM = Detection((580, 140, 620, 160), 0.9, 6, "rim")
SHOOTER, SCREENED = 7, 8


def _shot(after: list[tuple[float, float]], holders: dict[int, list[int]]):
    """Held at (300, 250) for 0.5 s, then an arc to the rim, then `after`. Players stand around the ball by frame."""
    arc = [(300 + 30 * k, 235 - 34 * k + 2.8 * k * k) for k in range(1, 10)]
    balls = [(300, 250)] * 6 + arc + after
    dets = {i / 10: [RIM, Detection((x - 8, y - 8, x + 8, y + 8), 0.8, 2, "basketball")] for i, (x, y) in enumerate(balls)}
    box = (270.0, 240.0, 330.0, 390.0)
    away = (800.0, 240.0, 860.0, 390.0)
    players = {i / 10: [(n, box if i in at else away, 70.0 + n, 25.0, None, 0.0) for n, at in holders.items()]
               for i in range(len(balls))}
    return find_rim_flights(dets, players, set(holders))


def test_flight_leads_back_to_the_shooter():
    flights = _shot([], {SHOOTER: list(range(8)), 3: []})
    assert [(f.shooter_num, f.through_net) for f in flights] == [(SHOOTER, False)]
    assert 0.4 <= flights[0].release_ts <= 0.7


def test_shooter_hidden_at_the_release_is_found_by_who_held_the_ball():
    # A teammate stands behind and is the closest box at the release only
    flights = _shot([], {SHOOTER: list(range(5)) + [5, 6, 7], SCREENED: [5, 6, 7]})
    assert flights[0].shooter_num == SHOOTER


def test_ball_below_the_rim_means_it_went_through_only_when_it_drops_straight():
    who = {SHOOTER: list(range(8))}
    assert _shot([(600, 172), (598, 190), (597, 212)], who)[0].through_net
    assert not _shot([(640, 150), (680, 175), (720, 210)], who)[0].through_net


def test_a_ball_that_bounces_on_the_rim_is_still_the_same_shot():
    who = {SHOOTER: list(range(8))}
    bounce = [(604, 128), (596, 118), (590, 126), (598, 134), (606, 124), (600, 132), (594, 126), (601, 140)]
    flights = _shot([*bounce, (600, 172), (599, 195)], who)
    assert len(flights) == 1 and flights[0].through_net
    assert flights[0].settled_ts - flights[0].arrival_ts >= 0.6


def _at(x: float, y: float, label: str = "basketball") -> Detection:
    return Detection((x - 8, y - 8, x + 8, y + 8), 0.6, 2, label)


def test_something_bright_behind_the_net_is_not_a_ball():
    clip = {i / 10: [RIM, _at(602 + i % 2, 178), _at(601, 178, "ball_in_basket"), _at(300 + 25 * i, 300)] for i in range(12)}
    left = drop_static_balls(clip)
    assert all([d.center[1] for d in dets if d.label != "rim"] == [300] for dets in left.values())


def test_a_ball_falling_through_the_net_stays():
    clip = {i / 10: [RIM, _at(600, 100 + 22 * i)] for i in range(8)}
    assert drop_static_balls(clip) == clip


def test_a_shooting_pose_needs_a_ball_nearby():
    box = (400.0, 200.0, 450.0, 340.0)
    assert ball_near_hands({1.0: [_at(430, 205)]}, 1.1, box)
    assert not ball_near_hands({1.0: [_at(700, 205)]}, 1.1, box)


def _shot_event(t: float, num: int, x: float, y: float, evidence: str = "") -> BallEvent:
    return BallEvent("shot", t, t + 0.6, num, None, x, y, 5.25, 25.0, True, 0.85, evidence)


def _recognize(shots: list[BallEvent], points: int):
    return recognize_layer2_actions(tracks=[], detections_by_ts={}, ball_frames=[], ball_events=shots, team_side_by_num={},
                                    offensive_direction="left", offensive_score_delta=points).shots


def test_the_points_go_to_the_shot_that_dropped_through_the_net():
    shots = _recognize([_shot_event(1.0, 12, 9, 22, "net drop-through observed"), _shot_event(2.6, 13, 12, 40)], 2)
    assert [(s.shooter_track_num, s.shot_made, s.points) for s in shots] == [(12, True, 2)]


def test_nothing_is_reported_after_the_scoring_shot():
    block = BallEvent("block", 3.0, 3.2, 4, 12, 9, 22, 5.25, 25.0, True, 0.7, "")
    result = recognize_layer2_actions(
        tracks=[], detections_by_ts={}, ball_frames=[], team_side_by_num={}, offensive_direction="left",
        ball_events=[_shot_event(1.0, 12, 9, 22, "net drop-through observed"), block], offensive_score_delta=2)
    assert [s.action for s in result.action_sequence] == ["shot"]


def test_a_shot_before_the_scoring_one_is_a_miss():
    shots = _recognize([_shot_event(1.0, 12, 9, 22), _shot_event(3.0, 13, 30, 25, "net drop-through observed")], 3)
    assert [(s.shooter_track_num, s.shot_made, s.points) for s in shots] == [(12, False, 0), (13, True, 3)]


def test_two_points_are_never_reported_as_a_three():
    (shot,) = _recognize([_shot_event(1.0, 7, 4.0, 1.5)], 2)
    assert (shot.points, shot.is_three_pointer, shot.shot_zone) == (2, False, "Mid-Range")


# ---- scoreboard --------------------------------------------------------------------------------
def test_scorebug_with_logos_instead_of_team_names():
    frame = np.full((720, 1280, 3), 40, np.uint8)

    def ocr(_img):
        words = [("27", 60), ("20", 220), ("1ST", 300), ("1:58", 360), (":12", 430)]
        return [[[[x, 20], [x + 40, 20], [x + 40, 50], [x, 50]], text, 0.95] for text, x in words], None

    read = parse_broadcast_scorebug(frame, ocr_engine=ocr)
    assert (read.quarter, read.game_clock, read.score_left, read.score_right) == ("Q1", "1:58", 27, 20)


# ---- court lines -------------------------------------------------------------------------------
SIZE, CAMERA, SPOTS = (960, 540), np.array([47.0, 135.0, 27.0]), np.array([[x, y] for x in (4, 14, 24) for y in (4, 25, 40)], float)


def _drawn_court(pose: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """What a camera sees of an empty court, and its court-to-pixel map."""
    H = _camera(CAMERA, 0.0, pose, SIZE)[:, [0, 1, 3]]
    img = np.full((SIZE[1], SIZE[0], 3), 45, np.uint8)
    court = _court("NBA")

    def fill(corners, color):
        cv2.fillPoly(img, [np.round(_project(H, np.array(corners, float))[0]).astype(int)], color, cv2.LINE_AA)

    fill([(-6, -6), (60, -6), (60, 56), (-6, 56)], (150, 60, 40))
    fill([(0, 0), (60, 0), (60, 50), (0, 50)], WOOD)
    fill(court.key, PAINT)
    # Each line point with a short piece along its line
    a, _ = _project(H, court.points - 0.55 * court.along)
    b, z = _project(H, court.points + 0.55 * court.along)
    for p, q, depth in zip(a, b, z):
        if depth > 0 and max(np.abs(p).max(), np.abs(q).max()) < 5000:
            cv2.line(img, tuple(np.round(p).astype(int).tolist()), tuple(np.round(q).astype(int).tolist()), (250, 250, 250), 2, cv2.LINE_AA)
    return img, H


@pytest.fixture(scope="module")
def panning_clip():
    frames, dets, truth, rough = [], {}, {}, {}
    for i in range(10):
        ts = i / 10
        pose = np.array([17.0 + 0.7 * i, 18.0, 20.0])
        img, H = _drawn_court(pose)
        rim = _camera(CAMERA, 0.0, pose, SIZE) @ [5.25, 25.0, 10.0, 1.0]
        x, y = rim[:2] / rim[2]
        frames.append((ts, i, img, 1.0))
        dets[ts] = [Detection((x - 15, y - 5, x + 15, y + 5), 0.9, 6, "rim")]
        truth[ts] = H
        # A key measured a few pixels off, which is what the four-corner calibration gives
        key = _court("NBA").key
        corners = _project(H, key)[0] + [[4, -3], [-4, 3], [3, 4], [-3, -4]]
        rough[ts] = (cv2.getPerspectiveTransform(corners.astype(np.float32), key.astype(np.float32)), 0.8)
    return frames, dets, truth, rough


def _worst_error_ft(maps, truth) -> float:
    return max(float(np.linalg.norm(_project(np.asarray(maps[ts][0]), _project(H, SPOTS)[0])[0] - SPOTS, axis=1).max())
               for ts, H in truth.items())


def test_court_lines_correct_a_rough_calibration(panning_clip):
    frames, dets, truth, rough = panning_clip
    assert _worst_error_ft(rough, truth) > 1.5
    assert _worst_error_ft(align_homographies(frames, dets, rough, [0.2, 0.7], "NBA"), truth) < 0.6


def test_calibration_stays_when_no_court_is_visible(panning_clip):
    frames, _dets, _truth, rough = panning_clip
    blank = [(ts, i, np.full_like(img, 90), scale) for ts, i, img, scale in frames]
    aligned = align_homographies(blank, {ts: [] for ts, *_ in blank}, rough, [0.2, 0.7], "NBA")
    assert all(np.allclose(aligned[ts][0], rough[ts][0]) for ts in rough)
