"""Contracts for raw highlight tracking. No cloud or per-game corrections."""
from pathlib import Path
import sys

import cv2
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.pipeline.ball_contact import supported_contacts
from app.pipeline.ball_tracker import track_basketball_and_events
from app.pipeline.detector import Detection
from app.pipeline.possession_context import offense_evidence
from app.pipeline.scene_detector import _splice_time
from app.pipeline.team_classifier import classify_tracks_by_team
from app.pipeline.tracker import ActiveTrack, TrackPoint, project_and_smooth_tracks
from app.pipeline.video_ingest import sample_video_frames


def track(n, xs, *, start=0., tag=None, y=50):
    points = []
    for i, x in enumerate(xs):
        p = TrackPoint(round(start + i * .1, 3), i, (x-20, y, x+20, y+100), x, y+100,
                       .95, "observed", court_x=55., court_y=20., action_tag=tag, action_score=.9)
        points.append(p)
    return ActiveTrack(n, None, np.zeros(4), None, points[-1].timestamp, points=points)


def ball(x, y=90):
    return Detection(bbox=(x-6, y-6, x+6, y+6), score=.89, class_id=1, label="basketball")


def run(players, dets, sides):
    frames = []
    for i, (ts, found) in enumerate(dets.items()):
        frame = np.zeros((240, 320, 3), dtype=np.uint8)
        for d in found:
            cv2.circle(frame, tuple(map(int, d.center)), 7, (30, 70, 180), -1)
        frames.append((ts, i, frame, 1.))
    return track_basketball_and_events(frames, dets, players, {}, team_side_by_num=sides,
                                      has_native_basketball_detector=True)[0]


def test_hand_contact_can_overlap_another_players_shoe():
    player = track(1, [90, 102, 110], tag="in_possession")
    defender = track(2, [90, 102, 110], y=-8)
    ds = {0.: [ball(90)], .1: [ball(102)], .2: [ball(110)]}
    frames = run([player, defender], ds, {1: "offense", 2: "defense"})
    assert all(b.ball_handler_track_num == 1 and b.observation_state == "observed" for b in frames)
    assert [b.pixel_y for b in frames] == [90] * 3


def test_no_contact_from_ambiguous_still_or_interpolated_detections():
    player = track(1, [90, 100], tag="in_possession")
    other = track(2, [90, 100], tag="in_possession")
    sides = {1: "offense", 2: "defense"}
    ds = {0.: [ball(90)], .1: [ball(100)]}
    assert not supported_contacts([player, other], sides, ds)
    assert not supported_contacts([player], sides, {0.: [ball(90)], .1: [ball(90)]})
    player.points[1].observation_state = "interpolated"
    assert not supported_contacts([player], sides, ds)


def test_predictions_and_pose_only_are_not_observations():
    pose = track(1, [90] * 3, tag="in_possession")
    assert all(b.observation_state != "observed" for b in run([pose], {0.: [], .1: [], .2: []}, {1: "offense"}))
    player = track(1, [90] * 15)
    ds = {p.timestamp: ([ball(90)] if p.timestamp < .2 else []) for p in player.points}
    frames = run([player], ds, {1: "offense"})
    assert frames[0].ball_handler_track_num == 1
    assert all(b.ball_handler_track_num is None for b in frames if b.timestamp >= 1.)


def test_highlight_inbound_does_not_reverse_earlier_control():
    player = track(1, [90, 100], tag="in_possession")
    inbound = track(2, [200] * 10, start=4., tag="in_possession")
    sides = {1: "offense", 2: "defense"}
    ds = {0.: [ball(90)], .1: [ball(100)], **{p.timestamp: [ball(200)] for p in inbound.points}}
    assert offense_evidence([player, inbound], sides, ds, "right", highlight=True) > 0
    assert offense_evidence([player, inbound], sides, ds, "right") < 0


def test_jersey_distributions_separate_teams_with_shared_logos():
    players = [track(n, [90]*5) for n in range(4)]
    for i, tr in enumerate(players):
        tr.player_votes = 5
        crop = np.full((50, 30, 3), 200, np.uint8)
        crop[16:32, 7:22] = (140, 40, 15) if i < 2 else (20, 45, 150)
        tr.torso_crops = [crop] * 3
    teams = classify_tracks_by_team(players, has_native_basketball_classes=True)
    assert teams[0].team_side == teams[1].team_side != teams[2].team_side == teams[3].team_side


def test_projection_repairs_a_spike_without_moving_neighbors():
    player = track(1, [30, 31, 32, 70, 34, 35, 36])
    maps = {p.timestamp: (np.diag([1., .1, 1.]), .9) for p in player.points}
    project_and_smooth_tracks([player], maps, offensive_direction="right")
    assert [p.court_x for p in player.points] == pytest.approx(list(range(30, 37)))
    assert [i for i, p in enumerate(player.points) if p.observation_state == "interpolated"] == [3]


def test_delayed_clock_jump_refines_to_first_new_frame_and_excludes_it_from_previous(tmp_path):
    path = tmp_path / "splice.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 20, (192, 108))
    assert writer.isOpened()
    for i in range(60):
        writer.write(np.full((108, 192, 3), 30 if i < 32 else 160, np.uint8))
    writer.release()
    assert _splice_time(path, 20, 0, 1.) == 1.
    t = _splice_time(path, 20, 1., 2.)
    assert t == 1.6
    before = sample_video_frames(path, start_time=0, end_time=t, sample_fps=20, max_width=192)
    after = sample_video_frames(path, start_time=t, end_time=3, sample_fps=20, max_width=192)
    assert before[-1][1] == 31 and after[0][1] == 32


def test_unassigned_highlight_can_use_a_unique_visible_shot_but_not_a_contested_pose():
    shooter = track(1, [300] * 6, tag="jump_shot", y=240)
    bystander = track(2, [300] * 6, tag="shot_block", y=240)
    arc = [(300 + 30*k, 235 - 34*k + 2.8*k*k) for k in range(1, 10)]
    rim = Detection((580, 140, 620, 160), .9, 6, "rim")
    ds = {i/10: [rim, ball(x, y)] for i, (x, y) in enumerate([(300, 250)] * 6 + arc)}
    sides = {1: "defense", 2: "offense"}
    from app.pipeline.possession_context import _release_side
    assert _release_side([shooter, bystander], sides, ds) == -1.
    for point in bystander.points:
        point.action_tag = "jump_shot"
    assert _release_side([shooter, bystander], sides, ds) == 0.


def test_rejected_match_must_not_steal_another_defenders_box():
    from app.pipeline.tracker import _optional_matches
    # A forced two-way assignment prefers .66 + .72 to 1.5 + .11,
    # then rejects .72, leaving the wrong player on the first detection.
    costs = np.array([[.66, 1.5], [.11, .72]]) - .68
    assert _optional_matches(costs) == [(1, 0)]
    assert _optional_matches(costs[:, ::-1]) == [(1, 1)]
    assert _optional_matches(np.zeros((2, 1))) == []
    assert _optional_matches(np.array([[-.2, -.1], [-.5, .1]])) == [(0, 1), (1, 0)]


def test_interrupted_color_only_relay_needs_independent_evidence():
    from app.pipeline.ball_tracker import BallFrame, _unsupported_touch
    samples = [BallFrame(t, 10, 20, 70, 25, 4, "held", False, obs, .4)
               for t, obs in [(0., "observed"), (.1, "interpolated"), (.2, "observed")]]
    blobs = {t: Detection((4, 14, 16, 26), .4, 32, "basketball_orange") for t in (0., .2)}
    assert _unsupported_touch(samples, blobs, {}, 4, 0, 2)
    assert not _unsupported_touch(samples, {**blobs, .2: ball(10)}, {}, 4, 0, 2)
    pose = {0.: [(4, (0, 0, 20, 40), 70, 25, "in_possession", .6)]}
    assert not _unsupported_touch(samples, blobs, pose, 4, 0, 2)
    samples[1].observation_state = 'observed'
    assert not _unsupported_touch(samples, blobs, {}, 4, 0, 2)


def test_motion_hint_requires_continuous_observed_sprint():
    from app.pipeline.tracker import _running_box

    runner = track(1, [160, 140, 120])
    assert _running_box(runner, .3) == pytest.approx((80, 50, 120, 150))
    assert _running_box(runner, .55) is None
    runner.missed_seconds = .1
    assert _running_box(runner, .3) is None
    runner.missed_seconds = 0.
    assert _running_box(track(1, [100, 100, 101]), .3) is None
    assert _running_box(track(1, [110, 100, 145]), .3) is None
    runner.points[1].observation_state = "interpolated"
    assert _running_box(runner, .3) is None


@pytest.mark.parametrize("opposing", [True, False])
def test_drive_through_color_change_respects_team_votes(monkeypatch, opposing):
    from app.pipeline import tracker

    feature = np.array([1., 0., 0.])
    votes = iter([0, 0, 0, int(opposing)])

    class Colors:
        def vote(self, pixels):
            return next(votes)

    engine = tracker.ByteTrackReID(jersey_colors=Colors())
    frame = np.zeros((200, 240, 3), dtype=np.uint8)
    for i, x in enumerate([60, 80, 100, 120]):
        lab = np.array([80. if i < 3 else 145., 120., 120.])
        monkeypatch.setattr(tracker, "_extract_torso_features", lambda *args: (feature, lab))
        engine.update(i / 10, i, frame, [Detection((x-20, 50, x+20, 150), .95, 0, 'person')])
    first = engine.active[0]
    assert first.hits == (3 if opposing else 4)


def test_orange_blobs_and_shooting_passer_do_not_establish_exchange():
    from app.pipeline.ball_tracker import _supported_exchange

    frames = track(1, [60] * 8).points
    passer = (1, (40, 50, 80, 150), 0, 0, "jump_shot", .94)
    receiver = (2, (80, 50, 120, 150), 0, 0, None, 0)
    people = {.1: [passer], .3: [receiver], .7: [receiver]}
    orange = Detection((94, 84, 106, 96), .5, 1, "basketball_orange")

    def supported(dets):
        return _supported_exchange(frames, dets, people, (1, 0, 1), (2, 3, 7))

    assert not supported({.3: orange, .7: ball(100)})
    assert not supported({.3: ball(250)})
    assert supported({.3: ball(100)})
    people[.1] = [(*passer[:4], "in_possession", .8)]
    assert supported({.3: orange})


def test_contact_without_court_mapping_does_not_invent_coordinates():
    player = track(1, [90, 102, 110], tag="in_possession")
    for point in player.points:
        point.court_x = point.court_y = None
    frames = run([player], {0.: [ball(90)], .1: [ball(102)], .2: [ball(110)]}, {1: "offense"})
    assert all(b.ball_handler_track_num == 1 and b.ball_state == "held" for b in frames)
    assert all(b.estimated_court_x is None and b.estimated_court_y is None for b in frames)
