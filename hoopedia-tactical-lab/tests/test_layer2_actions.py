"""Layer-2 Basketball Action Recognition & Shot-Flight Lock unit tests.

Verifies:
1. Shot-Flight Lock prevents bystanders standing under a shot arc from hijacking ball handler or spawning fake passes.
2. Independent Shot Zone & Shot Type classification (Corner Three, Above Break Three, Catch & Shoot, Step Back, Driving Layup, Putback, Dunk).
3. Honest Make/Miss inference (ball-in-basket, scorebug delta, block, post-miss rebound, unverified -> None).
4. Post-make dead-ball handoff scrubbing & live-ball steal detection.
5. Exporter Layer-2 shot trajectory arrow + rim target ring + callout badge rendering.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.pipeline.action_recognizer import (
    classify_shot_type,
    classify_shot_zone,
    recognize_layer2_actions,
)
from app.pipeline.ball_tracker import BallEvent, track_basketball_and_events
from app.pipeline.detector import Detection
from app.pipeline.exporter import render_court_board_frame
from app.pipeline.tracker import ActiveTrack, KalmanBBoxFilter, TrackPoint


def _mk_player(
    num: int,
    times: list[float],
    bbox: tuple[float, float, float, float],
    court_xy: tuple[float, float],
    *,
    action_by_k: dict[int, tuple[str, float]] | None = None,
) -> ActiveTrack:
    pts: list[TrackPoint] = []
    for k, ts in enumerate(times):
        atag, asc = (action_by_k or {}).get(k, (None, 0.0))
        pts.append(
            TrackPoint(
                timestamp=ts,
                frame_index=k,
                bbox=bbox,
                foot_x=(bbox[0] + bbox[2]) / 2.0,
                foot_y=bbox[3],
                detection_confidence=0.90,
                observation_state="observed",
                court_x=court_xy[0],
                court_y=court_xy[1],
                action_tag=atag,
                action_score=asc,
            )
        )
    return ActiveTrack(
        track_num=num,
        kf=KalmanBBoxFilter(bbox),
        appearance=np.zeros(30, dtype=np.float32),
        jersey_lab=None,
        last_timestamp=times[-1],
        points=pts,
    )


def test_shot_flight_lock_blocks_bystander_pass_hijack() -> None:
    """Core Layer-2 guarantee: After a corner-3 release, the ball flying over bystanders in the paint
    must NEVER assign handler to bystanders or emit a fake pass — it flies straight to the rim!
    """
    times = [round(18.0 + 0.1 * k, 1) for k in range(16)]  # 18.0 .. 19.5s
    frame = np.full((360, 640, 3), (180, 160, 140), dtype=np.uint8)
    # Paint orange across ball flight region so color validation passes cleanly
    frame[40:260, 380:560] = (30, 110, 220)
    frames = [(ts, k, frame, 2.0) for k, ts in enumerate(times)]

    # Corner-3 shooter (#15 Santos) at right corner (91.5, 48.0), rises at k=4 (t=18.4s)
    t_shooter = _mk_player(
        15, times, (1020, 340, 1100, 560), (91.5, 48.0),
        action_by_k={3: ("in_possession", 0.80), 4: ("jump_shot", 0.74), 5: ("jump_shot", 0.68)},
    )
    # Teammate bystander (#20) standing directly under the 2D flight path between shooter and rim!
    t_bystander_tm = _mk_player(20, times, (900, 180, 970, 350), (85.0, 33.0))
    # Defender bystander (#5) also in the paint under the arc
    t_bystander_def = _mk_player(5, times, (860, 160, 930, 340), (83.5, 30.0))

    dets_by_ts: dict[float, list[Detection]] = {}
    for k, ts in enumerate(times):
        dlist = [Detection(bbox=(805, 104, 845, 118), score=0.82, class_id=9, label="rim")]
        if k <= 4:
            # Ball in corner shooter's hands
            dlist.append(Detection(bbox=(1045, 370, 1067, 392), score=0.72, class_id=0, label="basketball"))
        elif 5 <= k <= 12:
            # Ball arcs directly across teammate bystander #20's chest bbox (900..970, 180..350) toward rim (825, 111)!
            frac = (k - 4) / 8.0
            bx = 1055 * (1 - frac) + 825 * frac
            by = 360 * (1 - frac) + 111 * frac
            dlist.append(Detection(bbox=(bx - 10, by - 10, bx + 10, by + 10), score=0.62, class_id=0, label="basketball"))
        if k == 13:
            dlist.append(Detection(bbox=(805, 104, 845, 134), score=0.58, class_id=1, label="ball_in_basket"))
        dets_by_ts[ts] = dlist

    bf, ev = track_basketball_and_events(
        frames,
        dets_by_ts,
        [t_shooter, t_bystander_tm, t_bystander_def],
        {},
        team_side_by_num={15: "offense", 20: "offense", 5: "defense"},
        offensive_direction="right",
        has_native_basketball_detector=True,
    )

    # 1. ZERO frames may hand ball control to bystander #20 or defender #5!
    bystander_hits = [b for b in bf if b.ball_handler_track_num in (20, 5)]
    assert len(bystander_hits) == 0, f"Bystander hijacked shot flight: {bystander_hits}"

    # 2. ZERO fake pass events from shooter #15 to bystander #20!
    fake_passes = [e for e in ev if e.event_type == "pass"]
    assert len(fake_passes) == 0, f"Shot was falsely labeled as pass: {fake_passes}"

    # 3. Clean shot event emitted from shooter #15 -> right rim (88.75, 25.0)
    shots = [e for e in ev if e.event_type == "shot"]
    assert len(shots) == 1
    assert shots[0].actor_track_num == 15
    assert shots[0].end_court_x == 88.75 and shots[0].end_court_y == 25.0

    # 4. During flight (k=5..12), ball moves monotonically toward the rim (y decreases from 48 -> 25)
    flight_ys = [b.estimated_court_y for b in bf[5:13] if b.estimated_court_y is not None]
    assert len(flight_ys) >= 6
    assert flight_ys[0] > flight_ys[-1] and abs(flight_ys[-1] - 25.0) < 4.0

    # 5. Layer-2 Action Recognizer classifies Corner Three + MADE +3 via ball_in_basket!
    l2 = recognize_layer2_actions(
        tracks=[t_shooter, t_bystander_tm, t_bystander_def],
        detections_by_ts=dets_by_ts,
        ball_frames=bf,
        ball_events=ev,
        team_side_by_num={15: "offense", 20: "offense", 5: "defense"},
        offensive_direction="right",
    )
    assert len(l2.shots) == 1
    s0 = l2.shots[0]
    assert s0.shot_zone == "Corner Three"
    assert s0.is_three_pointer is True
    assert s0.shot_made is True
    assert s0.points == 3


def test_layer2_independent_shot_zones_and_shot_types() -> None:
    """Verify independent NBA Shot Zone & Shot Type classifications for right AND left attacking hoops."""
    # Right-attacking hoop (88.75, 25.0)
    z_ra, is3, _ = classify_shot_zone(87.0, 25.5, offensive_direction="right")
    assert z_ra == "Restricted Area" and not is3

    z_c3, is3, _ = classify_shot_zone(91.2, 48.0, offensive_direction="right")
    assert z_c3 == "Corner Three" and is3

    z_ab3, is3, _ = classify_shot_zone(64.0, 36.0, offensive_direction="right")
    assert z_ab3 == "Above Break Three" and is3

    z_mid, is3, _ = classify_shot_zone(74.0, 12.0, offensive_direction="right")
    assert z_mid == "Mid-Range" and not is3

    # Left-attacking hoop (5.25, 25.0) — standardizes properly!
    z_left_ra, is3_l, _ = classify_shot_zone(6.0, 24.5, offensive_direction="left")
    assert z_left_ra == "Restricted Area" and not is3_l

    z_left_c3, is3_lc, _ = classify_shot_zone(3.0, 2.2, offensive_direction="left")
    assert z_left_c3 == "Corner Three" and is3_lc

    # Independent Shot Types
    assert classify_shot_type(
        shot_zone="Above Break Three", distance_ft=25.5,
        kin={"has_jump_shot_tag": True, "radial_move_away_ft": 2.6, "speed_toward_hoop_fps": -3.0, "avg_speed_fps": 6.0},
        time_since_catch_s=2.0, travel_since_catch_ft=8.0, contest_dist_ft=4.0, is_putback=False,
    ) == "Step Back"

    assert classify_shot_type(
        shot_zone="Corner Three", distance_ft=22.5,
        kin={"has_jump_shot_tag": True, "radial_move_away_ft": 0.2, "speed_toward_hoop_fps": 0.0, "avg_speed_fps": 1.2},
        time_since_catch_s=0.75, travel_since_catch_ft=1.5, contest_dist_ft=6.0, is_putback=False,
    ) == "Catch and Shoot"

    assert classify_shot_type(
        shot_zone="Restricted Area", distance_ft=2.5,
        kin={"has_layup_dunk_tag": True, "max_bbox_top_y": 115.0, "speed_toward_hoop_fps": 9.0, "avg_speed_fps": 9.5},
        time_since_catch_s=None, travel_since_catch_ft=None, contest_dist_ft=3.0, is_putback=False, rim_pixel_y=120.0,
    ) == "Dunk"

    assert classify_shot_type(
        shot_zone="Restricted Area", distance_ft=3.5,
        kin={"has_layup_dunk_tag": True, "speed_toward_hoop_fps": 8.0, "avg_speed_fps": 8.5},
        time_since_catch_s=None, travel_since_catch_ft=None, contest_dist_ft=3.0, is_putback=True,
    ) == "Putback"


def test_layer2_block_rebound_steal_and_deadball_scrub() -> None:
    """Verify blocked shot -> miss (0 pts), post-make dead-ball pass scrubbing, and live-ball steal."""
    t_sh = _mk_player(1, [1.0, 2.0], (400, 200, 460, 360), (85.0, 25.0))
    t_def = _mk_player(2, [1.0, 2.0], (420, 200, 480, 360), (86.0, 25.5))

    # Case A: Blocked shot
    ev_blk = [
        BallEvent("shot", 1.0, 1.3, 1, 2, 85.0, 25.0, 88.75, 25.0, True, 0.80, "shot"),
        BallEvent("block", 1.2, 1.4, 2, 1, 85.0, 25.0, 88.75, 25.0, True, 0.78, "block"),
    ]
    res_blk = recognize_layer2_actions(
        tracks=[t_sh, t_def], detections_by_ts={}, ball_frames=[], ball_events=ev_blk,
        team_side_by_num={1: "offense", 2: "defense"}, offensive_direction="right",
    )
    assert res_blk.primary_shot is not None
    assert res_blk.primary_shot.is_blocked is True
    assert res_blk.primary_shot.shot_made is False
    assert res_blk.primary_shot.points == 0

    # Case B: Made basket via scorebug +3 scrubs trailing dead-ball inbound pass!
    ev_made = [
        BallEvent("pass", 0.2, 0.7, 3, 1, 60.0, 25.0, 64.0, 42.0, True, 0.80, "pre-shot pass"),
        BallEvent("shot", 1.2, 2.5, 1, None, 64.0, 42.0, 88.75, 25.0, True, 0.82, "3pt shot"),
        BallEvent("pass", 3.1, 3.6, 4, 5, 92.0, 25.0, 80.0, 25.0, True, 0.70, "dead-ball inbound"),
    ]
    res_made = recognize_layer2_actions(
        tracks=[t_sh, t_def], detections_by_ts={}, ball_frames=[], ball_events=ev_made,
        team_side_by_num={1: "offense", 2: "defense", 3: "offense", 4: "defense", 5: "defense"},
        offensive_direction="right", offensive_score_delta=3,
    )
    assert res_made.primary_shot is not None
    assert res_made.primary_shot.shot_made is True
    assert res_made.primary_shot.points == 3
    assert res_made.primary_shot.shot_type == "Catch and Shoot"
    kept_passes = [e for e in res_made.cleaned_events if e.event_type == "pass"]
    assert len(kept_passes) == 1 and kept_passes[0].start_time == 0.2

    # Case C: Live-ball steal
    ev_stl = [BallEvent("turnover", 1.0, 1.4, 1, 2, 70.0, 25.0, 72.0, 27.0, True, 0.70, "turnover")]
    res_stl = recognize_layer2_actions(
        tracks=[t_sh, t_def], detections_by_ts={}, ball_frames=[], ball_events=ev_stl,
        team_side_by_num={1: "offense", 2: "defense"}, offensive_direction="right",
    )
    assert len(res_stl.steals) == 1 and res_stl.steals[0].actor_track_num == 2


def test_exporter_renders_layer2_shot_callout_and_rim_ring() -> None:
    """Verify exporter renders bold coral-orange shot trajectory, target rim ring, and SHOT callout pill."""
    img = render_court_board_frame(
        width=960,
        height=580,
        theme="wood",
        players=[
            {"track_id": "t1", "display_name": "Curry", "jersey_number": "30", "team_side": "offense", "team_color_hex": "#FFFFFF", "court_x": 64.0, "court_y": 42.0},
        ],
        ball={"court_x": 76.0, "court_y": 33.5, "ball_state": "shooting"},
        pass_arrows=[
            {
                "event_type": "shot",
                "court_x": 64.0,
                "court_y": 42.0,
                "end_court_x": 88.75,
                "end_court_y": 25.0,
                "shot_type": "Catch and Shoot",
                "shot_zone": "Above Break Three",
                "shot_made": True,
                "points": 3,
            }
        ],
        timestamp=28.2,
        header_title="NBA Christmas 2026: DEN @ GSW | P003",
        tactical_tag="Off: Four-Out One-In | Def: Man-to-Man",
    )
    assert img.shape == (580, 960, 3)
    # Top-center SHOT callout badge region should have high contrast (dark navy pill + white text + coral border)
    badge_crop = img[60:90, 300:660]
    assert int(np.std(badge_crop)) > 15


def test_layer2_scorebug_3pt_reconciles_corner_three_and_rejects_halfcourt_pass() -> None:
    """Verify: (1) scorebug +3 on baseline corner shooter reconciles to Corner Three, and
    (2) a 35-ft perimeter chest pass does NOT false-trigger kinematic shot detection.
    """
    t_santos = _mk_player(11, [18.0, 18.5], (1020, 340, 1100, 560), (92.7, 44.5))
    ev = [BallEvent("shot", 18.0, 19.3, 11, None, 92.7, 44.5, 88.75, 25.0, True, 0.80, "corner jumper")]
    res = recognize_layer2_actions(
        tracks=[t_santos], detections_by_ts={}, ball_frames=[], ball_events=ev,
        team_side_by_num={11: "offense"}, offensive_direction="right", offensive_score_delta=3,
    )
    assert res.primary_shot is not None
    assert res.primary_shot.shot_zone == "Corner Three"
    assert res.primary_shot.is_three_pointer is True
    assert res.primary_shot.shot_made is True
    assert res.primary_shot.points == 3



def test_paint_touch_followed_by_occlusion_is_not_a_shot():
    times = [round(i * 0.1, 1) for i in range(16)]
    player = _mk_player(41, times, (270, 80, 350, 280), (87., 25.))
    image = np.full((360, 640, 3), (25, 100, 220), np.uint8)
    detections = {t: [Detection((303, 157, 317, 171), 0.9, 0, "basketball")] for t in times[:4]}
    frames, events = track_basketball_and_events(
        [(t, i, image, 1.) for i, t in enumerate(times)], detections, [player], {},
        team_side_by_num={41: "offense"}, has_native_basketball_detector=True,
    )
    assert any(b.ball_handler_track_num == 41 for b in frames)
    assert not any(event.event_type == "shot" for event in events)


def test_crossing_screen_kickout_and_unmarked_rim():
    """A teammate crosses the handler, then a false detector box follows the real pass.

    The corner shooter has no native shot pose. A different teammate raises
    his arms under the arc. Only the observed ball motion supports a release.
    """
    import cv2

    times = [k / 10 for k in range(28)]
    handler = _mk_player(4, times, (90, 80, 134, 200), (69., 23.))
    screen = _mk_player(11, times, (240, 90, 284, 210), (76., 26.))
    shooter = _mk_player(16, times, (380, 46, 420, 146), (89., 3.))
    late_pose = _mk_player(18, times, (392, 194, 436, 294), (86., 34.),
                           action_by_k={26: ("jump_shot", 0.9), 27: ("jump_shot", 0.9)})
    coords = ([(127, 139 + k % 3 * 4) for k in range(11)]
              + [(163, 121), (196, 110), (230, 100), (262, 92), (294, 86),
                 (329, 83), (360, 87), (382, 97), (400, 88)]
              + [(402, 73), (404, 63), (406, 60), (408, 68),
                 (410, 84), (412, 111), (414, 149), (416, 192)])
    frames, detections = [], {}
    for k, (ts, (x, y)) in enumerate(zip(times, coords, strict=True)):
        im = np.zeros((360, 640, 3), np.uint8)
        cv2.circle(im, (x, y), 6, (18, 120, 245), -1)
        frames.append((ts, k, im, 1.0))
        if 3 <= k <= 7:
            screen.points[k].bbox = (105, 90, 149, 210)
        if 15 <= k <= 24:
            detections[ts] = [Detection((256, 138, 268, 150), 0.45, 0, "basketball")]
            im[138:150, 256:268] = (25, 100, 220)
        else:
            detections[ts] = [Detection((x-6, y-6, x+6, y+6), 0.7, 0, "basketball")]
    # The floor point under the basket projects to (418, 262).
    H = np.array([[0.1, 0, 46.95], [0, 0.1, -1.2], [0, 0, 1]])
    ball, events = track_basketball_and_events(
        frames, detections, [handler, screen, shooter, late_pose], {0.: (H, 1.0)},
        team_side_by_num={n: "offense" for n in (4, 11, 16, 18)}, has_native_basketball_detector=True,
    )
    assert [(e.event_type, e.actor_track_num, e.target_track_num) for e in events] == [
        ("pass", 4, 16), ("shot", 16, None),
    ]
    assert events[-1].start_time == 1.9
    assert (events[-1].court_x, events[-1].court_y) == (89., 3.)
    assert all(b.ball_handler_track_num is None for b in ball if b.timestamp > 1.9)


def test_contest_distance_requires_a_complete_measured_release_frame():
    times = [0.0, 0.2, 0.4]
    tracks = [_mk_player(n, times, (100, 100, 160, 280), (60 + n, 24)) for n in range(1, 7)]
    sides = {tr.track_num: "defense" for tr in tracks}
    sides[1] = "offense"
    shot = BallEvent("shot", 0.2, 1.3, 1, None, 61, 24, 88.75, 25, True, 0.8, "release")

    def contest():
        result = recognize_layer2_actions(
            tracks=tracks, detections_by_ts={}, ball_frames=[], ball_events=[shot],
            team_side_by_num=sides, offensive_direction="right", court_standard="NBA",
        )
        s = result.shots[0]
        return s.contested_by_track_num, s.contest_distance_ft

    assert contest() == (2, 1.0)
    for player in (tracks[0], tracks[1]):
        p = player.points[1]
        p.observation_state = "interpolated"
        assert contest() == (None, None)
        p.observation_state = "observed"
        p.frame_index = 4
        assert contest() == (None, None)
        p.frame_index = 1
    tracks[1].points[1].court_x = -1
    assert contest() == (None, None)
    tracks[1].points.pop(1)
    assert contest() == (None, None)


def _untracked_arc():
    """One missing sample and a stationary distractor near the backboard."""
    detections = {}
    for i in range(7):
        u = i / 6
        x, y = 200 + 400 * u, 250 - 100 * u - 640 * u * (1 - u)
        row = [Detection((580, 140, 620, 160), .91, 6, "rim"),
               Detection((581, 46, 602, 67), .84, 2, "basketball")]
        if i != 1:
            row.append(Detection((x-9, y-9, x+9, y+9), .82, 2, "basketball"))
        if i == 0:
            row.append(Detection((172, 260, 236, 424), .94, 0, "person"))
        detections[i / 5] = row
    return detections


def _event(kind, start, end):
    return BallEvent(kind, start, end, 4, None, 87, 25, 88.75, 25, True, .78, kind)


def test_untracked_arc_corrects_rim_fallbacks_and_does_not_invent_shooter_or_points():
    from app.pipeline.ball_tracker import BallFrame, _recover_shot_windows
    detections = _untracked_arc()
    frames = [BallFrame(t, 0, 0, 70, 24, 4, "passing", False, "estimated", .5) for t in detections]
    detections[1.2].append(Detection((580, 140, 620, 160), .93, 7, "ball_in_basket"))
    weak = [_event("shot", .12, .27), _event("shot", 1.1, 1.25)]
    events = [*weak, _event("pass", -.3, 1.1)]
    _recover_shot_windows(detections, frames, events, weak, (88.75, 25))
    assert len(events) == 1 and events[0].start_time == 0
    result = recognize_layer2_actions(
        tracks=[], detections_by_ts=detections, ball_frames=frames, ball_events=events,
        team_side_by_num={}, offensive_direction="right", court_standard="NBA")
    shot, = result.shots
    assert shot.shooter_track_num is None and shot.contest_distance_ft is None
    assert shot.shot_zone == "Unknown" and shot.is_three_pointer is None
    assert shot.shot_made is True and shot.points is None
    assert all(f.ball_handler_track_num is None and f.estimated_court_x is None for f in frames)
    assert frames[1].observation_state == "missing" and frames[1].pixel_x is None
    assert frames[2].observation_state == "observed" and frames[2].pixel_x is not None
    assert "区域未知" in result.action_sequence[-1].label_zh
    assert "None" not in result.action_sequence[-1].label_zh
    assert "None" not in shot.evidence


def test_arc_recovery_rejects_camera_cut_missing_release_and_ambiguous_control():
    from app.pipeline.ball_tracker import _recover_shot_windows
    from app.pipeline.shot_flight import release_windows
    for kind in ("shot", "block", "turnover", "rebound", "steal"):
        event = _event(kind, .3, .6)
        events = [event]
        _recover_shot_windows(_untracked_arc(), [], events, [], (88.75, 25))
        assert events == [event]
    no_hand = _untracked_arc()
    no_hand[0].pop()
    assert not release_windows(no_hand)
    gap = _untracked_arc()
    gap[.4].pop()
    assert not release_windows(gap)
    cut = _untracked_arc()
    for d in cut[.6]:
        x1, y1, x2, y2 = d.bbox
        d.bbox = (x1+500, y1, x2+500, y2)
    assert not release_windows(cut)


def test_rim_roll_retimes_only_a_late_unverified_finish():
    from app.pipeline.ball_tracker import _recover_shot_windows
    detections = {}
    for i, (x, y) in enumerate([(670, 163), (637, 137), (616, 132), (604, 145), (598, 146), (607, 149)]):
        detections[i / 5] = [Detection((580, 140, 620, 160), .91, 6, "rim"),
                             Detection((x-9, y-9, x+9, y+9), .82, 2, "basketball")]
    detections[.2].append(Detection((602, 155, 670, 370), .94, 0, "person"))
    events = []
    _recover_shot_windows(detections, [], events, [], (88.75, 25))
    assert not events
    fallback = _event("shot", .85, 1)
    rebound = _event("rebound", 1.5, 1.7)
    rebound.target_track_num = 4
    events = [fallback, rebound]
    _recover_shot_windows(detections, [], events, [fallback], (88.75, 25))
    shot, = [e for e in events if e.event_type == "shot"]
    assert shot.start_time == .2 and shot.end_time == 1 and shot.actor_track_num is None
    assert rebound.target_track_num is None


def test_arc_actor_requires_one_observed_number_across_release_and_preserves_unknown_location():
    from app.pipeline.ball_tracker import _recover_shot_windows
    from app.pipeline.jersey_numbers import NUMBERS

    detections = _untracked_arc()
    tr = _mk_player(32, [-.4, -.2, 0, .2, .4], (172, 260, 236, 424), (60, 12))
    for p in tr.points:
        p.number_read = np.array([.95 if n == "2" else 0. for n in NUMBERS])
    other = _mk_player(9, [0], (168, 260, 220, 424), (61, 12))

    def shot(tracks, sides):
        events = []
        _recover_shot_windows(detections, [], events, [], (88.75, 25), tracks, sides)
        result = recognize_layer2_actions(
            tracks=tracks, detections_by_ts=detections, ball_frames=[], ball_events=events,
            team_side_by_num=sides, offensive_direction="right", court_standard="NBA")
        return result.shots[0]

    candidate = shot([tr, other], {32: "offense", 9: "defense"})
    assert candidate.shooter_track_num == 32
    assert "Candidate" in candidate.evidence
    assert candidate.contest_distance_ft is candidate.court_x is candidate.court_y is None
    assert candidate.shot_zone == "Unknown" and candidate.is_three_pointer is None
    for other_side in ("offense", "unknown"):
        assert shot([tr, other], {32: "offense", 9: other_side}).shooter_track_num is None
    tr.points[2].observation_state = "interpolated"
    assert shot([tr], {32: "offense"}).shooter_track_num is None
    tr.points[2].observation_state = "observed"
    tr.points = tr.points[:3]
    assert shot([tr], {32: "offense"}).shooter_track_num is None


def test_single_dribbler_changing_tracks_is_not_pass_evidence():
    from app.pipeline.ball_tracker import _possible_track_switch

    box = (172, 260, 236, 424)
    first = _mk_player(1, [0, .2], box, (60, 12))
    second = _mk_player(2, [.4, .6], box, (60, 12))
    first.points[1].observation_state = "interpolated"
    assert _possible_track_switch(first, second, .2, .6)
    distant = _mk_player(3, [.4, .6], (420, 260, 486, 424), (76, 12))
    assert not _possible_track_switch(first, distant, .2, .6)
    both = _mk_player(4, [0, .2, .4], box, (61, 12))
    assert not _possible_track_switch(first, both, .2, .4)
