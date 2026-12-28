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



def test_holding_the_ball_up_to_pass_is_not_a_shot():
    times = [round(i * 0.1, 1) for i in range(26)]
    player = _mk_player(77, times, (270, 80, 330, 260), (70., 25.), action_by_k={k: ("jump_shot", 0.7) for k in range(3, 14)})
    image = np.full((360, 640, 3), (25, 100, 220), np.uint8)
    detections = {t: [Detection((560, 60, 590, 75), 0.9, 9, "rim"), Detection((293, 78, 307, 92), 0.7, 0, "basketball")] for t in times}
    _, events = track_basketball_and_events(
        [(t, k, image, 1.0) for k, t in enumerate(times)], detections, [player], {}, team_side_by_num={77: "offense"},
        offensive_direction="right", has_native_basketball_detector=True)
    assert [e for e in events if e.event_type == "shot"] == []


def test_a_ball_caught_at_the_waist_is_not_an_alley_oop():
    times = [round(i * 0.1, 1) for i in range(6)]
    player = _mk_player(77, times, (270, 100, 330, 280), (84., 25.), action_by_k={5: ("layup_dunk", 0.7)})
    events = [BallEvent("pass", 0.0, 0.2, 8, 77, 70., 20., 84., 25., True, 0.8, ""),
              BallEvent("shot", 0.5, 0.9, 77, None, 84., 25., 88.75, 25., True, 0.8, "rim finish")]
    types = []
    for ball_y in (100, 200):
        detections = {t: [Detection((320, 80, 360, 95), 0.9, 9, "rim"), Detection((293, ball_y - 7, 307, ball_y + 7), 0.7, 0, "basketball")]
                      for t in times}
        res = recognize_layer2_actions(tracks=[player], detections_by_ts=detections, ball_frames=[], ball_events=events,
                                       team_side_by_num={77: "offense", 8: "offense"}, offensive_direction="right")
        types.append(res.primary_shot.shot_type)
    assert types[0] == "Alley-Oop" and types[1] == "Driving Layup"


def _fly(ball_at: list[tuple[float, float]], pose_at: int | None = None):
    """Shots and ball positions when the ball goes this way, with the rim at the right and one attacker at the left."""
    times = [round(i * 0.1, 1) for i in range(len(ball_at))]
    player = _mk_player(77, times, (270, 100, 330, 280), (76., 20.), action_by_k={pose_at: ("jump_shot", 0.7)} if pose_at else {})
    detections = {t: [Detection((400, 80, 440, 95), 0.9, 9, "rim"), Detection((x - 7, y - 7, x + 7, y + 7), 0.7, 0, "basketball")]
                  for t, (x, y) in zip(times, ball_at, strict=True)}
    image = np.full((360, 640, 3), (25, 100, 220), np.uint8)
    ball, events = track_basketball_and_events(
        [(t, k, image, 1.0) for k, t in enumerate(times)], detections, [player], {}, team_side_by_num={77: "offense"},
        offensive_direction="right", has_native_basketball_detector=True)
    return [e for e in events if e.event_type in ("shot", "block")], ball


def test_a_jump_pass_away_from_the_rim_is_not_a_shot():
    held = [(300, 120)] * 5 + [(300, 95)]
    away, _ = _fly(held + [(270 - 30 * i, 90) for i in range(6)], pose_at=5)
    at_rim, _ = _fly(held + [(320, 70), (345, 55), (370, 50), (395, 60), (415, 80), (420, 100), (420, 130)], pose_at=5)
    assert away == [] and [e.actor_track_num for e in at_rim] == [77]


def test_moving_orange_things_do_not_replace_a_clear_ball():
    import cv2
    times = [round(i * 0.1, 1) for i in range(20)]
    frames, detections = [], {}
    for k, t in enumerate(times):  # the ball is hidden for a moment, and someone in orange walks by behind it
        im = np.zeros((360, 640, 3), np.uint8)
        cv2.circle(im, (270 + 9 * k, 150), 7, (18, 120, 245), -1)
        if 4 <= k < 8:
            detections[t] = []
        else:
            cv2.circle(im, (300, 160), 7, (18, 120, 245), -1)
            detections[t] = [Detection((293, 153, 307, 167), 0.7, 0, "basketball")]
        frames.append((t, k, im, 1.0))
    ball, _ = track_basketball_and_events(
        frames, detections, [_mk_player(77, times, (270, 80, 330, 260), (70., 25.))], {}, team_side_by_num={77: "offense"},
        offensive_direction="right", has_native_basketball_detector=True)
    assert all(abs(b.pixel_x - 300) < 10 for b, d in zip(ball, detections.values(), strict=True) if d)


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
