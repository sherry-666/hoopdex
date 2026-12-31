"""Layer 2: Basketball Action Recognition Engine (Shot Type, Shot Zone, Make/Miss, Block, Steal, Rebound, Turnover).

Operates strictly downstream of Layer 1 (2D court coordinates + calibrated player trajectories +
Shot-Flight-Locked basketball trajectory) and native 10-class basketball detections (`jump_shot`,
`layup_dunk`, `shot_block`, `rim`, `ball_in_basket`).

Design guarantees:
- Shot Type and Shot Zone are strictly independent fields (Section 12 Layer 5).
- Make/Miss is NEVER guessed when evidence is missing or clip is truncated (`shot_made = None`).
- Post-make dead-ball inbound handoffs are scrubbed so live-play pass/tactical stats stay clean.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from app.pipeline.ball_tracker import BallEvent, BallFrame
from app.pipeline.court_calibration import COURT_SPECS, standardize_offense_right
from app.pipeline.detector import Detection
from app.pipeline.tracker import ActiveTrack


LAYER2_MODEL_NAME = "Hoopedia-Layer2-ActionRecognizer"
LAYER2_MODEL_VERSION = "2.3.0"

ACTION_TYPES: tuple[str, ...] = (
    "hold_ball",
    "drive",
    "pass",
    "screen",
    "cut",
    "shot",
    "block",
    "rebound",
    "steal",
    "turnover",
)

_ACTION_SORT_ORDER: dict[str, int] = {
    "hold_ball": 1,
    "drive": 2,
    "screen": 3,
    "cut": 4,
    "pass": 5,
    "shot": 6,
    "block": 7,
    "rebound": 8,
    "steal": 9,
    "turnover": 10,
}

_SHOT_TYPE_ZH: dict[str, str] = {
    "Catch and Shoot": "接球投篮",
    "Pull-Up": "急停跳投",
    "Step Back": "后撤步投篮",
    "Fadeaway": "后仰跳投",
    "Floater": "抛投",
    "Hook Shot": "勾手",
    "Driving Layup": "突破上篮",
    "Dunk": "扣篮",
    "Putback": "补篮",
}

_SHOT_ZONE_ZH: dict[str, str] = {
    "Unknown": "区域未知",
    "Restricted Area": "合理冲撞区",
    "Paint (Non-RA)": "油漆区",
    "Mid-Range": "中距离",
    "Corner Three": "底角三分",
    "Above Break Three": "弧顶/侧翼三分",
}


@dataclass
class ActionStep:
    """Single chronological structured basketball action (e.g. X 持球 -> X 传球 Y -> Y 突破 -> Y 投篮)."""

    seq: int
    action: str  # One of ACTION_TYPES
    label_zh: str
    actor: str
    actor_track_id: str | None = None
    actor_track_num: int | None = None
    target: str | None = None
    target_track_id: str | None = None
    target_track_num: int | None = None
    start_time: float = 0.0
    end_time: float = 0.0
    start_xy: list[float] | None = None
    end_xy: list[float] | None = None
    details: dict[str, Any] = field(default_factory=dict)
    confidence: float = 0.75
    evidence: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "action": self.action,
            "label_zh": self.label_zh,
            "actor": self.actor,
            "actor_track_id": self.actor_track_id,
            "actor_track_num": self.actor_track_num,
            "target": self.target,
            "target_track_id": self.target_track_id,
            "target_track_num": self.target_track_num,
            "start_time": round(float(self.start_time), 2),
            "end_time": round(float(self.end_time), 2),
            "start_xy": [round(float(v), 2) for v in self.start_xy] if self.start_xy else None,
            "end_xy": [round(float(v), 2) for v in self.end_xy] if self.end_xy else None,
            "details": self.details,
            "confidence": round(float(self.confidence), 4),
            "evidence": self.evidence,
        }


@dataclass
class RecognizedShot:
    shooter_track_num: int | None
    timestamp: float
    end_time: float
    court_x: float | None
    court_y: float | None
    hoop_x: float
    hoop_y: float
    distance_ft: float | None
    shot_type: str  # Catch and Shoot | Pull-Up | Step Back | Fadeaway | Floater | Hook Shot | Driving Layup | Dunk | Putback
    shot_zone: str  # Restricted Area | Paint (Non-RA) | Mid-Range | Corner Three | Above Break Three
    is_three_pointer: bool | None
    shot_made: bool | None
    points: int | None
    is_blocked: bool = False
    blocked_by_track_num: int | None = None
    contested_by_track_num: int | None = None
    contest_distance_ft: float | None = None
    confidence: float = 0.70
    evidence: str = ""


@dataclass
class Layer2ActionResult:
    shots: list[RecognizedShot] = field(default_factory=list)
    cleaned_events: list[BallEvent] = field(default_factory=list)
    action_sequence: list[ActionStep] = field(default_factory=list)
    blocks: list[BallEvent] = field(default_factory=list)
    rebounds: list[BallEvent] = field(default_factory=list)
    steals: list[BallEvent] = field(default_factory=list)
    turnovers: list[BallEvent] = field(default_factory=list)
    primary_shot: RecognizedShot | None = None
    summary_banner: str = ""
    model_name: str = LAYER2_MODEL_NAME
    model_version: str = LAYER2_MODEL_VERSION


def classify_shot_zone(
    court_x: float | None,
    court_y: float | None,
    *,
    offensive_direction: str = "right",
    court_standard: str = "NBA",
) -> tuple[str, bool, float | None]:
    """Return `(shot_zone, is_three_pointer, distance_to_hoop_ft)` strictly from 2D court geometry."""
    if court_x is None or court_y is None:
        return "Unknown", False, None

    spec = COURT_SPECS.get(court_standard.upper(), COURT_SPECS["NBA"])
    L, W = float(spec["length"]), float(spec["width"])
    # Standardize attacking hoop to the right basket (x = L - hoop_offset, y = W / 2)
    sx, sy = standardize_offense_right(float(court_x), float(court_y), offensive_direction, court_standard)
    hx = L - float(spec["hoop_offset"])
    hy = W / 2.0
    d_hoop = math.hypot(sx - hx, sy - hy)

    # 1. Restricted Area (within ~4.5 ft of hoop center)
    if d_hoop <= 4.5:
        return "Restricted Area", False, round(d_hoop, 2)

    # 2. Corner Three (deep corner outside straight 3PT line; +1.2ft broadcast foot-projection tolerance)
    c3x = float(spec["corner_three_x"])
    c3y = float(spec["corner_three_y"])
    if sx >= (L - c3x - 0.8) and (sy <= c3y + 1.25 or sy >= (W - c3y - 1.25)):
        return "Corner Three", True, round(d_hoop, 2)

    # 3. Above the Break Three (outside 3PT arc radius)
    r3 = float(spec["three_arc_radius"])
    if d_hoop >= (r3 - 0.40):
        return "Above Break Three", True, round(d_hoop, 2)

    # 4. Paint (Non-RA)
    paint_l = float(spec["paint_length"])
    paint_w = float(spec["paint_width"])
    if sx >= (L - paint_l - 0.3) and (W / 2.0 - paint_w / 2.0 - 0.3) <= sy <= (W / 2.0 + paint_w / 2.0 + 0.3):
        return "Paint (Non-RA)", False, round(d_hoop, 2)

    # 5. Mid-Range
    return "Mid-Range", False, round(d_hoop, 2)


def _shooter_kinematics_before_release(
    track: ActiveTrack | None,
    t_release: float,
    hoop_xy: tuple[float, float],
    window_s: float = 0.90,
) -> dict[str, Any]:
    """Compute pre-release approach speed, radial step-back delta, and native action votes."""
    out: dict[str, Any] = {
        "speed_toward_hoop_fps": 0.0,
        "radial_move_away_ft": 0.0,
        "total_travel_ft": 0.0,
        "avg_speed_fps": 0.0,
        "has_layup_dunk_tag": False,
        "has_jump_shot_tag": False,
        "max_bbox_top_y": None,
    }
    if track is None or not track.points:
        return out

    pts = [
        p for p in track.points
        if (t_release - window_s) <= p.timestamp <= (t_release + 0.25)
        and p.court_x is not None and p.court_y is not None
    ]
    if not pts:
        return out

    for p in pts:
        if p.action_tag == "layup_dunk" and p.action_score >= 0.36:
            out["has_layup_dunk_tag"] = True
        if p.action_tag == "jump_shot" and p.action_score >= 0.42:
            out["has_jump_shot_tag"] = True
    out["max_bbox_top_y"] = min(p.bbox[1] for p in pts)

    pre = [p for p in pts if p.timestamp <= t_release + 0.05]
    if len(pre) >= 2:
        p0, p1 = pre[0], pre[-1]
        dt = max(0.10, p1.timestamp - p0.timestamp)
        d0 = math.hypot(float(p0.court_x) - hoop_xy[0], float(p0.court_y) - hoop_xy[1])  # type: ignore[arg-type]
        d1 = math.hypot(float(p1.court_x) - hoop_xy[0], float(p1.court_y) - hoop_xy[1])  # type: ignore[arg-type]
        # Positive `radial_move_away_ft` means shooter stepped BACK away from the basket before shooting
        out["radial_move_away_ft"] = round(d1 - d0, 2)
        out["speed_toward_hoop_fps"] = round((d0 - d1) / dt, 2)
        travel = 0.0
        for i in range(1, len(pre)):
            travel += math.hypot(
                float(pre[i].court_x) - float(pre[i - 1].court_x),  # type: ignore[arg-type]
                float(pre[i].court_y) - float(pre[i - 1].court_y),  # type: ignore[arg-type]
            )
        out["total_travel_ft"] = round(travel, 2)
        out["avg_speed_fps"] = round(travel / dt, 2)
    return out


def classify_shot_type(
    *,
    shot_zone: str,
    distance_ft: float | None,
    kin: dict[str, Any],
    time_since_catch_s: float | None,
    travel_since_catch_ft: float | None,
    contest_dist_ft: float | None,
    is_putback: bool,
    rim_pixel_y: float | None = None,
    is_rim_finish: bool = False,
    can_be_dunk: bool = True,
) -> str:
    """Classify independent NBA Shot Type from kinematics, native detector pose, and catch history."""
    if is_putback:
        return "Putback"

    d = distance_ft if distance_ft is not None else 15.0
    has_layup = bool(kin.get("has_layup_dunk_tag"))
    has_jumper = bool(kin.get("has_jump_shot_tag"))
    speed_to_hoop = float(kin.get("speed_toward_hoop_fps", 0.0))
    step_away = float(kin.get("radial_move_away_ft", 0.0))
    avg_spd = float(kin.get("avg_speed_fps", 0.0))
    top_y = kin.get("max_bbox_top_y")
    near_rim_elev = rim_pixel_y is not None and top_y is not None and top_y <= (rim_pixel_y + 40.0)

    # 1. Rim finishes (Alley-Oop / Dunk / Driving Layup)
    if (has_layup or is_rim_finish) and d <= 10.5:
        if time_since_catch_s is not None and time_since_catch_s <= 0.65 and d <= 8.5 and (near_rim_elev or is_rim_finish) and can_be_dunk:
            return "Alley-Oop"
        if d <= 8.8 and near_rim_elev and can_be_dunk:
            return "Dunk"
        return "Driving Layup"

    if shot_zone == "Restricted Area" or (d <= 6.8 and not has_jumper):
        if d <= 6.5 and near_rim_elev and can_be_dunk and (speed_to_hoop >= 3.0 or avg_spd >= 4.5):
            return "Dunk"
        if speed_to_hoop >= 3.5 or avg_spd >= 5.0:
            return "Driving Layup"
        return "Hook Shot"

    # 2. Paint non-RA finishes (Floater vs Hook Shot vs Pull-Up)
    if shot_zone == "Paint (Non-RA)" and d <= 12.5:
        if speed_to_hoop >= 4.5 and not has_jumper:
            return "Floater"
        if avg_spd < 4.0 and not has_jumper and (time_since_catch_s is None or time_since_catch_s > 1.2):
            return "Hook Shot"

    # 3. Perimeter / Mid-Range jumpers (Step Back / Fadeaway / Catch and Shoot / Pull-Up)
    if step_away >= 2.1:
        return "Step Back"
    if step_away >= 1.2 and contest_dist_ft is not None and contest_dist_ft <= 4.8:
        return "Fadeaway"
    if time_since_catch_s is not None and time_since_catch_s <= 1.45 and (travel_since_catch_ft is None or travel_since_catch_ft <= 5.0):
        return "Catch and Shoot"
    return "Pull-Up"


def _ball_can_be_dunked(detections_by_ts: dict[float, list[Detection]], release_ts: float) -> bool:
    """False when the ball is seen around the release, but never at the rim: then it did not leave the hands there."""
    seen = False
    for ts, dets in detections_by_ts.items():
        if not -0.15 <= ts - release_ts <= 0.35:
            continue
        if any(d.label == "ball_in_basket" for d in dets):
            return True
        rim = max((d for d in dets if d.label == "rim"), key=lambda d: d.score, default=None)
        balls = [d for d in dets if d.label == "basketball" and d.score >= 0.4]
        if rim is None or not balls:
            continue
        seen = True
        size = max(8.0, rim.bbox[2] - rim.bbox[0])
        if any(abs(b.center[0] - rim.center[0]) <= 1.4 * size and abs(b.center[1] - rim.center[1]) <= 1.4 * size for b in balls):
            return True
    return not seen


def _close_scoring_possession(frames: list[BallFrame], shot: RecognizedShot) -> None:
    """Preserve image detections but stop attributing control after release."""
    for bf in frames:
        if bf.timestamp < shot.timestamp:
            continue
        if bf.timestamp == shot.timestamp:
            bf.ball_handler_track_num = shot.shooter_track_num
            bf.ball_state = "shooting"
            continue
        bf.ball_handler_track_num = None
        if bf.timestamp > shot.end_time:
            bf.ball_state = "dead_ball"
            bf.is_airborne_estimated = False
            bf.estimated_court_x = bf.estimated_court_y = None
            continue
        bf.ball_state = "shooting"
        bf.is_airborne_estimated = True
        if shot.court_x is None or shot.court_y is None:
            bf.estimated_court_x = bf.estimated_court_y = None
            continue
        bf.observation_state = "estimated"
        fraction = (bf.timestamp - shot.timestamp) / (shot.end_time - shot.timestamp)
        bf.estimated_court_x = shot.court_x + fraction * (shot.hoop_x - shot.court_x)
        bf.estimated_court_y = shot.court_y + fraction * (shot.hoop_y - shot.court_y)


def _observed_contest(
    shot: BallEvent, shooter: ActiveTrack | None, tracks: list[ActiveTrack],
    sides: dict[int, str], length: float, width: float,
) -> tuple[int | None, float | None]:
    """Compare only observed feet in the same source frame as the release.

    Searching each track for its nearest sample can combine different moments
    or replace the missing closest defender with a more distant teammate.
    """
    if shooter is None or shot.court_x is None or shot.court_y is None:
        return None, None
    release = next((p for p in shooter.points if abs(p.timestamp - shot.start_time) < 0.001), None)
    if release is None or release.observation_state != "observed":
        return None, None
    if (release.court_x is None or release.court_y is None
            or not (0 <= release.court_x <= length and 0 <= release.court_y <= width)
            or math.hypot(release.court_x - shot.court_x, release.court_y - shot.court_y) > 0.02):
        return None, None

    candidates = []
    for tr in tracks:
        if sides.get(tr.track_num) != "defense":
            continue
        for p in tr.points:
            if p.frame_index != release.frame_index or abs(p.timestamp - release.timestamp) >= 0.001:
                continue
            if (p.observation_state == "observed" and p.court_x is not None and p.court_y is not None
                    and 0 <= p.court_x <= length and 0 <= p.court_y <= width):
                candidates.append((math.hypot(p.court_x - release.court_x, p.court_y - release.court_y), tr.track_num))
    # An incomplete or duplicated defensive lineup cannot establish a nearest defender.
    if len(candidates) != 5 or len({num for _, num in candidates}) != 5:
        return None, None
    distance, num = min(candidates)
    return num, round(distance, 2)


def recognize_layer2_actions(
    *,
    tracks: list[ActiveTrack],
    detections_by_ts: dict[float, list[Detection]],
    ball_frames: list[BallFrame],
    ball_events: list[BallEvent],
    team_side_by_num: dict[int, str],
    display_name_by_num: dict[int, str] | None = None,
    track_id_by_num: dict[int, str] | None = None,
    offensive_direction: str = "right",
    court_standard: str = "NBA",
    offensive_score_delta: int | None = None,
) -> Layer2ActionResult:
    """Run Layer-2 basketball action recognition on calibrated trajectories & shot-locked ball events."""
    track_by_num = {t.track_num: t for t in tracks}
    spec = COURT_SPECS.get(court_standard.upper(), COURT_SPECS["NBA"])
    L, W = float(spec["length"]), float(spec["width"])
    left_hoop = (float(spec["hoop_offset"]), W / 2.0)
    right_hoop = (L - float(spec["hoop_offset"]), W / 2.0)

    # Gather native `ball_in_basket` hits & median rim pixel Y
    bib_hits: list[tuple[float, float]] = []
    rim_ys: list[float] = []
    for ts, dets in detections_by_ts.items():
        for d in dets:
            if d.label == "ball_in_basket" and d.score >= 0.34:
                bib_hits.append((ts, d.score))
            elif d.label == "rim" and d.score >= 0.45:
                rim_ys.append(d.center[1])
    rim_med_y = float(sum(rim_ys) / len(rim_ys)) if rim_ys else None

    raw_shots = sorted([e for e in ball_events if e.event_type == "shot"], key=lambda e: e.start_time)
    raw_passes = sorted([e for e in ball_events if e.event_type == "pass"], key=lambda e: e.start_time)
    raw_blocks = sorted([e for e in ball_events if e.event_type == "block"], key=lambda e: e.start_time)
    raw_rebounds = sorted([e for e in ball_events if e.event_type == "rebound"], key=lambda e: e.start_time)
    raw_turnovers = sorted([e for e in ball_events if e.event_type == "turnover"], key=lambda e: e.start_time)

    # Deduplicate shots fired within 0.65s by the same track
    dedup_shots: list[BallEvent] = []
    for s in raw_shots:
        if dedup_shots and s.actor_track_num == dedup_shots[-1].actor_track_num and (s.start_time - dedup_shots[-1].start_time) <= 0.65:
            last = dedup_shots[-1]
            if ("flight traced" in s.evidence, s.confidence) > ("flight traced" in last.evidence, last.confidence):
                dedup_shots[-1] = s
            continue
        dedup_shots.append(s)

    def bib_after(se: BallEvent, dist_ft: float | None) -> list[float]:
        """Scores of the ball-in-basket sightings that this shot can have caused."""
        # a 24ft jumper takes >=0.70s; a close rim layup can drop in 0.0-0.25s!
        min_dt = -0.15 if (dist_ft is not None and dist_ft <= 7.5) else (0.55 if (dist_ft is not None and dist_ft >= 16.0) else 0.25)
        t_rel, t_end = float(se.start_time), float(se.end_time)
        return [sc for tb, sc in bib_hits if (t_rel + min_dt) <= tb <= (max(t_end, t_rel + 1.45) + 0.95)]

    def seen_going_in(se: BallEvent) -> int:
        evidence = (se.evidence or "").lower()
        if "net drop-through observed" in evidence:
            return 3
        hoop = left_hoop if offensive_direction == "left" else right_hoop
        dist = None if se.court_x is None or se.court_y is None else math.hypot(se.court_x - hoop[0], se.court_y - hoop[1])
        hits = bib_after(se, dist)
        if hits and "flight traced" in evidence:
            return 2
        return 1 if len(hits) >= 2 or max(hits, default=0.0) >= 0.5 else 0

    # The scoreboard tells that a shot went in, not which one. It is the one best seen going in, and what comes
    # after it is a dead ball. Without any sighting it is the last shot.
    if offensive_score_delta in (2, 3) and dedup_shots:
        seen = [seen_going_in(s) for s in dedup_shots]
        if max(seen) > 0:
            dedup_shots = dedup_shots[: seen.index(max(seen)) + 1]

    recognized_shots: list[RecognizedShot] = []
    first_made_end_ts: float | None = None

    for s_idx, se in enumerate(dedup_shots):
        t_rel = float(se.start_time)
        t_end = float(se.end_time)
        # Never record a dead-ball post-make inbound/catch phantom shot after a confirmed made basket!
        if first_made_end_ts is not None:
            break
        shooter_num = se.actor_track_num
        shooter_tr = track_by_num.get(shooter_num) if shooter_num is not None else None
        hoop_xy = (
            (float(se.end_court_x), float(se.end_court_y))
            if (se.end_court_x is not None and se.end_court_y is not None)
            else (left_hoop if offensive_direction == "left" else right_hoop)
        )
        eff_dir = "left" if hoop_xy[0] < L / 2.0 else "right"

        # 1. Independent Shot Zone & 3PT status
        shot_zone, is_3pt, dist_ft = classify_shot_zone(
            se.court_x,
            se.court_y,
            offensive_direction=eff_dir,
            court_standard=court_standard,
        )

        if dist_ft is None:
            shot_zone, is_3pt = "Unknown", None

        # 2. Require comparable, complete release-frame observations.
        contest_num, contest_dist = _observed_contest(se, shooter_tr, tracks, team_side_by_num, L, W)

        # 3. Check recent pass reception -> Catch and Shoot vs Pull-Up
        time_since_catch: float | None = None
        travel_since_catch: float | None = None
        if shooter_num is not None:
            prior_passes = [
                pe for pe in raw_passes
                if pe.target_track_num == shooter_num and 0.0 <= (t_rel - pe.end_time) <= 2.5
            ]
            if prior_passes:
                lp = prior_passes[-1]
                time_since_catch = round(t_rel - lp.end_time, 2)
                if lp.end_court_x is not None and lp.end_court_y is not None and se.court_x is not None and se.court_y is not None:
                    travel_since_catch = round(
                        math.hypot(float(se.court_x) - float(lp.end_court_x), float(se.court_y) - float(lp.end_court_y)),
                        2,
                    )

        # 4. Check whether this shot is a Putback after an earlier missed shot / offensive rebound
        is_putback = False
        if s_idx > 0 and dist_ft is not None and dist_ft <= 6.8:
            prev_s = recognized_shots[-1]
            if prev_s.shot_made is not True and 0.35 <= (t_rel - prev_s.end_time) <= 2.2:
                is_putback = True

        # 5. Classify independent Shot Type
        kin = _shooter_kinematics_before_release(shooter_tr, t_rel, hoop_xy)
        is_rim_fin = "rim finish" in (se.evidence or "").lower()
        shot_type = classify_shot_type(
            shot_zone=shot_zone,
            distance_ft=dist_ft,
            kin=kin,
            time_since_catch_s=time_since_catch,
            travel_since_catch_ft=travel_since_catch,
            contest_dist_ft=contest_dist,
            is_putback=is_putback,
            rim_pixel_y=rim_med_y,
            is_rim_finish=is_rim_fin,
            can_be_dunk="flight traced" not in (se.evidence or "") and _ball_can_be_dunked(detections_by_ts, t_rel),
        )
        if dist_ft is None:
            shot_type = "Shot"
        # Reconcile slight broadcast foot-projection overshoot on rim-attacking layups/dunks
        # (e.g. Driving Layup takeoff at y=33.4ft, 0.4ft outside paint box, is Paint (Non-RA), not Mid-Range!)
        if shot_type in ("Driving Layup", "Dunk", "Alley-Oop", "Putback") and shot_zone == "Mid-Range" and dist_ft is not None and dist_ft <= 10.5:
            shot_zone = "Restricted Area" if dist_ft <= 4.8 else "Paint (Non-RA)"

        # 6. Check if blocked
        matching_blk = next(
            (b for b in raw_blocks if b.target_track_num == shooter_num and -0.15 <= (b.start_time - t_rel) <= 0.65),
            None,
        )
        is_blocked = matching_blk is not None
        blocked_by = matching_blk.actor_track_num if matching_blk else None

        # 7. Honest Make / Miss Inference (scorebug delta + physically plausible ball-in-basket + post-shot rebound)
        shot_made: bool | None = None
        points: int | None = None
        outcome_ev = "outcome unverified"
        bib_window = bib_after(se, dist_ft)
        reb_after = next(
            (r for r in raw_rebounds if (t_end - 0.10) <= r.start_time <= (t_end + 2.4)),
            None,
        )
        is_last_shot = s_idx == len(dedup_shots) - 1

        if is_last_shot and offensive_score_delta in (2, 3):
            # Official broadcast scorebug +2/+3 is ground truth: a contested closeout (`shot_block` pose)
            # cannot override a confirmed made basket!
            is_blocked = False
            blocked_by = None
            shot_made = True
            points = int(offensive_score_delta)
            outcome_ev = f"scorebug confirmed +{points}"
            # Reconcile broadcast foot-projection tolerance ONLY for genuine perimeter attempts (>=18ft);
            # a rim-zone layup/dunk with scorebug +3 is an And-One (2pt FG + 1 FT), NEVER a 3-pointer!
            if points == 3 and not is_3pt and se.court_x is not None and se.court_y is not None:
                if dist_ft is not None and dist_ft < 18.0:
                    points = 2
                    outcome_ev = "scorebug confirmed +3 (And-One 2pt FG + 1 FT)"
                else:
                    sx_std, sy_std = standardize_offense_right(float(se.court_x), float(se.court_y), eff_dir, court_standard)
                    is_3pt = True
                    if sx_std >= (L - 15.5) and (sy_std <= 7.5 or sy_std >= (W - 7.5)):
                        shot_zone = "Corner Three"
                    else:
                        shot_zone = "Above Break Three"
            elif points == 2 and is_3pt:
                is_3pt = False
                shot_zone = "Mid-Range"
        elif is_blocked:
            shot_made = False
            points = 0
            outcome_ev = f"blocked by defender #{blocked_by}"
        elif offensive_score_delta in (2, 3):
            shot_made = False
            points = 0
            outcome_ev = "missed -> the points came from a later shot"
        elif bib_window and (reb_after is None or max(bib_window) >= 0.54 or len(bib_window) >= 3):
            shot_made = True
            points = None if is_3pt is None else (3 if is_3pt else 2)
            outcome_ev = f"ball-in-basket confirmed ({len(bib_window)}x, max={max(bib_window):.2f})"
        elif reb_after is not None:
            shot_made = False
            points = 0
            outcome_ev = f"missed -> rebound by #{reb_after.actor_track_num}"
        elif "net drop-through observed" in (se.evidence or "").lower():
            shot_made = True
            points = None if is_3pt is None else (3 if is_3pt else 2)
            outcome_ev = "net drop-through trajectory confirmed"
        elif not is_last_shot:
            shot_made = False
            points = 0
            outcome_ev = "missed -> second-chance offensive shot in same possession"

        if shot_made is True and first_made_end_ts is None:
            first_made_end_ts = t_end

        conf_out = float(se.confidence)
        if shot_made is True:
            conf_out = min(0.95, max(conf_out, 0.88 if (offensive_score_delta in (2, 3) or len(bib_window) >= 2) else 0.80))

        ev_str = (
            f"{shot_type} ({shot_zone}, ~{dist_ft:.1f}ft) by track #{shooter_num} at t={t_rel:.2f}s"
            if dist_ft is not None
            else f"{shot_type} ({shot_zone}) by track #{shooter_num} at t={t_rel:.2f}s"
        )
        if shooter_num is None:
            ev_str = se.evidence or f"Unassigned shot at t={t_rel:.2f}s"
        if contest_dist is not None and contest_dist <= 6.0:
            ev_str += f", contested ({contest_dist:.1f}ft)"
        ev_str += f" — {outcome_ev}."

        recognized_shots.append(
            RecognizedShot(
                shooter_track_num=shooter_num,
                timestamp=t_rel,
                end_time=t_end,
                court_x=se.court_x,
                court_y=se.court_y,
                hoop_x=round(hoop_xy[0], 2),
                hoop_y=round(hoop_xy[1], 2),
                distance_ft=dist_ft,
                shot_type=shot_type,
                shot_zone=shot_zone,
                is_three_pointer=is_3pt,
                shot_made=shot_made,
                points=points,
                is_blocked=is_blocked,
                blocked_by_track_num=blocked_by,
                contested_by_track_num=contest_num,
                contest_distance_ft=contest_dist,
                confidence=round(conf_out, 4),
                evidence=ev_str,
            )
        )

    if first_made_end_ts is not None:
        made = recognized_shots[-1]
        _close_scoring_possession(ball_frames, made)
        # The final flight cannot also be a pass, rebound or change of possession.
        raw_turnovers = [e for e in raw_turnovers if e.end_time <= made.timestamp]
        raw_passes = [e for e in raw_passes if e.end_time <= made.timestamp]
        raw_blocks = [e for e in raw_blocks if e.start_time < made.timestamp]
        raw_rebounds = [e for e in raw_rebounds if e.start_time < made.timestamp]

    # 8. Distinguish Live-Ball Steals from generic Turnovers
    steals: list[BallEvent] = []
    turnovers_clean: list[BallEvent] = []
    for to in raw_turnovers:
        dist_to = (
            math.hypot(float(to.end_court_x) - float(to.court_x), float(to.end_court_y) - float(to.court_y))
            if (to.court_x is not None and to.end_court_x is not None and to.court_y is not None and to.end_court_y is not None)
            else 99.0
        )
        if dist_to <= 8.0 and (to.end_time - to.start_time) <= 0.90:
            steal_ev = BallEvent(
                event_type="steal",
                start_time=to.start_time,
                end_time=to.end_time,
                actor_track_num=to.target_track_num,
                target_track_num=to.actor_track_num,
                court_x=to.end_court_x,
                court_y=to.end_court_y,
                end_court_x=to.court_x,
                end_court_y=to.court_y,
                is_estimated=True,
                confidence=round(max(0.65, to.confidence), 4),
                evidence=f"Live-ball steal by defender #{to.target_track_num} off #{to.actor_track_num} at t={to.end_time:.2f}s (~{dist_to:.1f}ft).",
            )
            steals.append(steal_ev)
        turnovers_clean.append(to)

    # 9. Scrub fake passes occurring during shot flights OR after a confirmed made basket (dead-ball inbound)
    cleaned_passes: list[BallEvent] = []
    for pe in raw_passes:
        overlaps_shot = any(
            (rs.timestamp - 0.20) <= pe.start_time <= (rs.end_time + 0.45)
            for rs in recognized_shots
        )
        if overlaps_shot:
            continue
        cleaned_passes.append(pe)

    cleaned_rebounds = raw_rebounds

    # Rebuild enriched shot BallEvents so downstream DB & Exporter immediately carry Shot Type / Zone / Outcome
    enriched_shot_events: list[BallEvent] = []
    for rs in recognized_shots:
        enriched_shot_events.append(
            BallEvent(
                event_type="shot",
                start_time=rs.timestamp,
                end_time=rs.end_time,
                actor_track_num=rs.shooter_track_num,
                target_track_num=rs.blocked_by_track_num,
                court_x=rs.court_x,
                court_y=rs.court_y,
                end_court_x=rs.hoop_x,
                end_court_y=rs.hoop_y,
                is_estimated=True,
                confidence=rs.confidence,
                evidence=rs.evidence,
            )
        )

    # Drop false closeout block events on shots that were confirmed MADE (e.g. scorebug +2/+3!)
    cleaned_blocks = [
        b for b in raw_blocks
        if not any(
            rs.shot_made is True and rs.shooter_track_num == b.target_track_num and abs(b.start_time - rs.timestamp) <= 0.70
            for rs in recognized_shots
        )
    ]

    cleaned_all = sorted(
        cleaned_passes + enriched_shot_events + cleaned_blocks + cleaned_rebounds + steals + turnovers_clean,
        key=lambda e: e.start_time,
    )

    primary_shot = recognized_shots[-1] if recognized_shots else None
    banner = ""
    if primary_shot is not None:
        res_txt = (
            ("MADE" if primary_shot.points is None else f"MADE +{primary_shot.points}")
            if primary_shot.shot_made is True
            else ("BLOCKED" if primary_shot.is_blocked else ("MISS" if primary_shot.shot_made is False else "ATTEMPT"))
        )
        banner = f"{primary_shot.shot_type} | {primary_shot.shot_zone} ({res_txt})"

    # Build chronological structured basketball action sequence (hold_ball -> pass -> drive -> cut -> shot -> ...)
    traj_by_key: dict[Any, list[tuple[float, float, float]]] = {}
    for tr in tracks:
        pts_tr = [
            (float(p.timestamp), float(p.court_x), float(p.court_y))
            for p in tr.points
            if p.court_x is not None and p.court_y is not None
        ]
        if pts_tr:
            traj_by_key[tr.track_num] = pts_tr

    ball_tl = [
        {
            "timestamp": float(bf.timestamp),
            "handler_key": bf.ball_handler_track_num,
            "court_x": bf.estimated_court_x,
            "court_y": bf.estimated_court_y,
            "ball_state": bf.ball_state,
            "confidence": float(bf.confidence),
        }
        for bf in ball_frames
    ]
    ev_dicts: list[dict[str, Any]] = []
    for be in cleaned_all:
        d_ev: dict[str, Any] = {
            "event_type": be.event_type,
            "start_time": float(be.start_time),
            "end_time": float(be.end_time),
            "actor_key": be.actor_track_num,
            "target_key": be.target_track_num,
            "court_x": be.court_x,
            "court_y": be.court_y,
            "end_court_x": be.end_court_x,
            "end_court_y": be.end_court_y,
            "confidence": float(be.confidence),
            "evidence": be.evidence,
        }
        if be.event_type == "shot":
            rs_m = next(
                (rs for rs in recognized_shots if abs(rs.timestamp - be.start_time) <= 0.15 and rs.shooter_track_num == be.actor_track_num),
                None,
            )
            if rs_m is not None:
                d_ev.update(
                    {
                        "shot_type": rs_m.shot_type,
                        "shot_zone": rs_m.shot_zone,
                        "shot_made": rs_m.shot_made,
                        "points": rs_m.points,
                        "distance_ft": rs_m.distance_ft,
                        "is_blocked": rs_m.is_blocked,
                        "contested_by_key": rs_m.contested_by_track_num,
                        "contest_distance_ft": rs_m.contest_distance_ft,
                    }
                )
        ev_dicts.append(d_ev)

    name_map: dict[Any, str] = {
        tr.track_num: (display_name_by_num or {}).get(tr.track_num, f"Player #{tr.track_num}")
        for tr in tracks
    }
    action_seq = build_action_sequence(
        trajectories_by_key=traj_by_key,
        display_name_by_key=name_map,
        team_side_by_key=dict(team_side_by_num),
        ball_timeline=ball_tl,
        events=ev_dicts,
        track_id_by_key=dict(track_id_by_num) if track_id_by_num else None,
        track_num_by_key={tr.track_num: tr.track_num for tr in tracks},
        offensive_direction=offensive_direction,
        court_standard=court_standard,
    )

    return Layer2ActionResult(
        shots=recognized_shots,
        cleaned_events=cleaned_all,
        action_sequence=action_seq,
        blocks=cleaned_blocks,
        rebounds=cleaned_rebounds,
        steals=steals,
        turnovers=turnovers_clean,
        primary_shot=primary_shot,
        summary_banner=banner,
    )


def _find_best_attacking_burst(
    pts: list[tuple[float, float, float]],
    hoop_xy: tuple[float, float],
    *,
    min_dt: float = 0.35,
    max_dt: float = 2.60,
    min_approach_ft: float = 4.8,
    min_speed_fps: float = 5.2,
    max_end_dist_ft: float = 19.0,
    min_start_dist_ft: float = 7.5,
) -> tuple[int, int, float, float, float] | None:
    """Locate the strongest monotonic toward-the-hoop burst `(i0, i1, approach_ft, speed_fps, end_dist_ft)`."""
    if len(pts) < 3:
        return None
    dists = [math.hypot(x - hoop_xy[0], y - hoop_xy[1]) for _t, x, y in pts]
    best: tuple[int, int, float, float, float] | None = None
    best_score = 0.0
    n = len(pts)
    for i in range(n - 1):
        if dists[i] < min_start_dist_ft:
            continue
        for j in range(i + 1, n):
            dt = pts[j][0] - pts[i][0]
            if dt < min_dt or dt > max_dt:
                continue
            approach = dists[i] - dists[j]
            if approach < min_approach_ft or dists[j] > max_end_dist_ft:
                continue
            spd = approach / dt
            if spd < min_speed_fps:
                continue
            # Prefer larger rim penetration and higher speed
            sc = approach + 0.25 * spd
            if sc > best_score:
                best_score = sc
                best = (i, j, round(approach, 2), round(spd, 2), round(dists[j], 2))
    return best


def build_action_sequence(
    *,
    trajectories_by_key: dict[Any, list[tuple[float, float, float]]],
    display_name_by_key: dict[Any, str],
    team_side_by_key: dict[Any, str],
    ball_timeline: list[dict[str, Any]],
    events: list[dict[str, Any]],
    track_id_by_key: dict[Any, str] | None = None,
    track_num_by_key: dict[Any, int] | None = None,
    offensive_direction: str = "right",
    court_standard: str = "NBA",
) -> list[ActionStep]:
    """Assemble a clean, strictly chronological, unit-testable sequence of basketball actions:
    `hold_ball` (持球) -> `pass` (传球/突破分球/手递手) -> `drive` (突破) -> `cut` (空切) ->
    `screen` (掩护) -> `shot` (投篮/上篮/扣篮/补篮) -> `block` / `rebound` / `steal` / `turnover`.
    """
    spec = COURT_SPECS.get(court_standard.upper(), COURT_SPECS["NBA"])
    L, W = float(spec["length"]), float(spec["width"])
    left_hoop = (float(spec["hoop_offset"]), W / 2.0)
    right_hoop = (L - float(spec["hoop_offset"]), W / 2.0)
    hoop_xy = left_hoop if offensive_direction == "left" else right_hoop

    def _name(k: Any) -> str:
        if k is None:
            return "Unknown"
        return str(display_name_by_key.get(k) or f"Player {k}")

    def _tid(k: Any) -> str | None:
        if k is None:
            return None
        if track_id_by_key and k in track_id_by_key:
            return track_id_by_key[k]
        return str(k) if isinstance(k, str) else None

    def _tnum(k: Any) -> int | None:
        if k is None:
            return None
        if track_num_by_key and k in track_num_by_key:
            return int(track_num_by_key[k])
        return int(k) if isinstance(k, int) else None

    def _in_paint(x: float, y: float) -> bool:
        sx, sy = standardize_offense_right(x, y, offensive_direction, court_standard)
        return sx >= (L - float(spec["paint_length"])) and (W / 2.0 - float(spec["paint_width"]) / 2.0) <= sy <= (W / 2.0 + float(spec["paint_width"]) / 2.0)

    # A made shot ends offensive control at release. This also applies
    # when rebuilding a sequence from older, untrimmed tracking payloads.
    scored_at = min((float(e["start_time"]) for e in events
                     if e.get("event_type") == "shot" and e.get("shot_made") is True), default=None)

    steps: list[ActionStep] = []
    drive_windows_by_actor: dict[Any, list[tuple[float, float]]] = {}

    # 1. Extract continuous handler touches -> `hold_ball` & `drive`
    sorted_ball = sorted(ball_timeline, key=lambda b: float(b["timestamp"]))
    runs: list[tuple[Any, list[dict[str, Any]]]] = []
    for bf in sorted_ball:
        ts = float(bf["timestamp"])
        if scored_at is not None and ts > scored_at:
            break
        hk = bf.get("handler_key")
        if hk is None:
            continue
        if runs and runs[-1][0] == hk and (ts - float(runs[-1][1][-1]["timestamp"])) <= 0.45:
            runs[-1][1].append(bf)
        else:
            runs.append((hk, [bf]))

    for hk, run_bfs in runs:
        t0 = float(run_bfs[0]["timestamp"])
        t1 = float(run_bfs[-1]["timestamp"])
        dur = t1 - t0
        if len(run_bfs) < 2 and dur < 0.15:
            continue
        # Exclude movement before the catch or after the pass.
        h_pts = [
            pt for pt in trajectories_by_key.get(hk, [])
            if t0 - 1e-5 <= pt[0] <= t1 + 1e-5
        ]
        if not h_pts:
            h_pts = [
                (float(b["timestamp"]), float(b["court_x"]), float(b["court_y"]))
                for b in run_bfs
                if b.get("court_x") is not None and b.get("court_y") is not None
            ]
        if not h_pts:
            continue

        avg_conf = float(sum(float(b.get("confidence") or 0.5) for b in run_bfs) / max(1, len(run_bfs)))
        burst = _find_best_attacking_burst(h_pts, hoop_xy) if team_side_by_key.get(hk) == "offense" else None

        if burst is not None:
            bi0, bi1, appr_ft, spd_fps, end_d = burst
            dt_pre = h_pts[bi0][0] - h_pts[0][0]
            if dt_pre >= 0.45:
                steps.append(
                    ActionStep(
                        seq=0,
                        action="hold_ball",
                        label_zh="持球",
                        actor=_name(hk),
                        actor_track_id=_tid(hk),
                        actor_track_num=_tnum(hk),
                        start_time=h_pts[0][0],
                        end_time=h_pts[bi0][0],
                        start_xy=[h_pts[0][1], h_pts[0][2]],
                        end_xy=[h_pts[bi0][1], h_pts[bi0][2]],
                        details={"duration_s": round(dt_pre, 2)},
                        confidence=round(min(0.92, max(0.55, avg_conf + 0.15)), 4),
                        evidence=f"{_name(hk)} held/dribbled the ball ({h_pts[0][0]:.2f}-{h_pts[bi0][0]:.2f}s).",
                    )
                )
            entered_paint = _in_paint(h_pts[bi1][1], h_pts[bi1][2])
            drive_lbl = "突破进禁区" if entered_paint else "突破"
            steps.append(
                ActionStep(
                    seq=0,
                    action="drive",
                    label_zh=drive_lbl,
                    actor=_name(hk),
                    actor_track_id=_tid(hk),
                    actor_track_num=_tnum(hk),
                    start_time=h_pts[bi0][0],
                    end_time=h_pts[bi1][0],
                    start_xy=[h_pts[bi0][1], h_pts[bi0][2]],
                    end_xy=[h_pts[bi1][1], h_pts[bi1][2]],
                    details={
                        "rim_approach_ft": appr_ft,
                        "avg_speed_fps": spd_fps,
                        "end_dist_to_hoop_ft": end_d,
                        "entered_paint": entered_paint,
                    },
                    confidence=round(min(0.92, 0.66 + 0.02 * min(10.0, appr_ft)), 4),
                    evidence=f"{_name(hk)} drove {appr_ft:.1f}ft toward the basket ({spd_fps:.1f} ft/s, ending {end_d:.1f}ft from rim).",
                )
            )
            drive_windows_by_actor.setdefault(hk, []).append((h_pts[bi0][0], h_pts[bi1][0]))
            dt_post = h_pts[-1][0] - h_pts[bi1][0]
            if dt_post >= 0.65:
                steps.append(
                    ActionStep(
                        seq=0,
                        action="hold_ball",
                        label_zh="持球",
                        actor=_name(hk),
                        actor_track_id=_tid(hk),
                        actor_track_num=_tnum(hk),
                        start_time=h_pts[bi1][0],
                        end_time=h_pts[-1][0],
                        start_xy=[h_pts[bi1][1], h_pts[bi1][2]],
                        end_xy=[h_pts[-1][1], h_pts[-1][2]],
                        details={"duration_s": round(dt_post, 2)},
                        confidence=round(min(0.90, max(0.55, avg_conf + 0.12)), 4),
                        evidence=f"{_name(hk)} controlled ball after drive ({h_pts[bi1][0]:.2f}-{h_pts[-1][0]:.2f}s).",
                    )
                )
        else:
            travel = sum(
                math.hypot(h_pts[k][1] - h_pts[k - 1][1], h_pts[k][2] - h_pts[k - 1][2])
                for k in range(1, len(h_pts))
            )
            hold_lbl = "持球运球" if dur >= 0.25 and travel >= 4.0 else "持球"
            steps.append(
                ActionStep(
                    seq=0,
                    action="hold_ball",
                    label_zh=hold_lbl,
                    actor=_name(hk),
                    actor_track_id=_tid(hk),
                    actor_track_num=_tnum(hk),
                    start_time=t0,
                    end_time=t1,
                    start_xy=[h_pts[0][1], h_pts[0][2]],
                    end_xy=[h_pts[-1][1], h_pts[-1][2]],
                    details={"duration_s": round(dur, 2), "travel_ft": round(travel, 2)},
                    confidence=round(min(0.92, max(0.55, avg_conf + 0.15)), 4),
                    evidence=f"{_name(hk)} held the ball for {dur:.2f}s (moved {travel:.1f}ft).",
                )
            )

    # 2. Off-ball sharp cuts toward the rim (`cut` = 空切)
    handler_times_by_key: dict[Any, list[tuple[float, float]]] = {}
    for hk, run_bfs in runs:
        handler_times_by_key.setdefault(hk, []).append((float(run_bfs[0]["timestamp"]), float(run_bfs[-1]["timestamp"])))

    for pk, pts_all in trajectories_by_key.items():
        if team_side_by_key.get(pk) != "offense" or len(pts_all) < 5:
            continue
        # Only inspect frames before a confirmed made basket
        pts_live = [p for p in pts_all if scored_at is None or p[0] <= scored_at]
        cut_burst = _find_best_attacking_burst(
            pts_live,
            hoop_xy,
            min_dt=0.45,
            max_dt=2.20,
            min_approach_ft=8.0,
            min_speed_fps=9.0,
            max_end_dist_ft=12.5,
            min_start_dist_ft=13.0,
        )
        if cut_burst is None:
            continue
        ci0, ci1, cappr, cspd, cend_d = cut_burst
        ct0, ct1 = pts_live[ci0][0], pts_live[ci1][0]
        # Verify player was OFF-BALL during this cut (not already holding/driving the ball!)
        is_on_ball = any(
            min(ct1, ht1) - max(ct0, ht0) > 0.25
            for ht0, ht1 in handler_times_by_key.get(pk, [])
        )
        if not is_on_ball:
            steps.append(
                ActionStep(
                    seq=0,
                    action="cut",
                    label_zh="空切篮下",
                    actor=_name(pk),
                    actor_track_id=_tid(pk),
                    actor_track_num=_tnum(pk),
                    start_time=ct0,
                    end_time=ct1,
                    start_xy=[pts_live[ci0][1], pts_live[ci0][2]],
                    end_xy=[pts_live[ci1][1], pts_live[ci1][2]],
                    details={"rim_approach_ft": cappr, "avg_speed_fps": cspd, "end_dist_to_hoop_ft": cend_d},
                    confidence=round(min(0.86, 0.62 + 0.02 * min(10.0, cappr)), 4),
                    evidence=f"{_name(pk)} made an off-ball basket cut ({cappr:.1f}ft toward rim at {cspd:.1f} ft/s).",
                )
            )

    # 3. Events: pass, screen, shot, block, rebound, steal, turnover
    for ev in events:
        etype = str(ev.get("event_type") or "")
        st = float(ev.get("start_time") or 0.0)
        et = float(ev.get("end_time") or st)
        ak = ev.get("actor_key")
        tk = ev.get("target_key")
        sxy = [float(ev["court_x"]), float(ev["court_y"])] if (ev.get("court_x") is not None and ev.get("court_y") is not None) else None
        exy = [float(ev["end_court_x"]), float(ev["end_court_y"])] if (ev.get("end_court_x") is not None and ev.get("end_court_y") is not None) else None
        conf_e = float(ev.get("confidence") or 0.72)
        ev_txt = str(ev.get("evidence") or "")

        if etype == "pass":
            p_dist = round(math.hypot(exy[0] - sxy[0], exy[1] - sxy[1]), 2) if (sxy and exy) else None
            # Check if preceded by a drive from the same passer -> Drive & Kick (`突破分球`)
            after_drive = any(
                abs(st - dw_end) <= 0.70 or (dw_start <= st <= dw_end + 0.35)
                for dw_start, dw_end in drive_windows_by_actor.get(ak, [])
            )
            recv_dist_hoop = math.hypot(exy[0] - hoop_xy[0], exy[1] - hoop_xy[1]) if exy else 0.0
            is_kickout = bool(after_drive and recv_dist_hoop >= 15.0)
            is_handoff = bool(p_dist is not None and p_dist <= 5.5)
            lbl = "突破分球" if is_kickout else ("手递手传球" if is_handoff else "传球")
            steps.append(
                ActionStep(
                    seq=0,
                    action="pass",
                    label_zh=lbl,
                    actor=_name(ak),
                    actor_track_id=_tid(ak),
                    actor_track_num=_tnum(ak),
                    target=_name(tk) if tk is not None else None,
                    target_track_id=_tid(tk),
                    target_track_num=_tnum(tk),
                    start_time=st,
                    end_time=et,
                    start_xy=sxy,
                    end_xy=exy,
                    details={"distance_ft": p_dist, "is_kickout": is_kickout, "is_handoff": is_handoff},
                    confidence=conf_e,
                    evidence=ev_txt,
                )
            )
        elif etype == "screen":
            steps.append(
                ActionStep(
                    seq=0,
                    action="screen",
                    label_zh="掩护",
                    actor=_name(ak),
                    actor_track_id=_tid(ak),
                    actor_track_num=_tnum(ak),
                    target=_name(tk) if tk is not None else None,
                    target_track_id=_tid(tk),
                    target_track_num=_tnum(tk),
                    start_time=st,
                    end_time=et,
                    start_xy=sxy,
                    end_xy=exy,
                    details={},
                    confidence=conf_e,
                    evidence=ev_txt,
                )
            )
        elif etype == "shot":
            st_en = str(ev.get("shot_type") or "Shot")
            sz_en = str(ev.get("shot_zone") or "Unknown")
            made = ev.get("shot_made")
            pts_val = ev.get("points")
            res_zh = "投失" if made is False else "待确认"
            if made is True:
                res_zh = "命中" if pts_val is None else f"命中 +{pts_val}"
            st_zh = _SHOT_TYPE_ZH.get(st_en, "投篮")
            sz_zh = _SHOT_ZONE_ZH.get(sz_en, sz_en)
            lbl = f"{st_zh}（{sz_zh} · {res_zh}）"
            ck = ev.get("contested_by_key")
            steps.append(
                ActionStep(
                    seq=0,
                    action="shot",
                    label_zh=lbl,
                    actor=_name(ak),
                    actor_track_id=_tid(ak),
                    actor_track_num=_tnum(ak),
                    target=None,
                    start_time=st,
                    end_time=et,
                    start_xy=sxy,
                    end_xy=exy,
                    details={
                        "shot_type": st_en,
                        "shot_zone": sz_en,
                        "shot_made": made,
                        "points": pts_val,
                        "distance_ft": ev.get("distance_ft"),
                        "is_blocked": bool(ev.get("is_blocked")),
                        "contested_by": _name(ck) if ck is not None else None,
                        "contest_distance_ft": ev.get("contest_distance_ft"),
                    },
                    confidence=conf_e,
                    evidence=ev_txt,
                )
            )
        elif etype == "block":
            steps.append(
                ActionStep(
                    seq=0,
                    action="block",
                    label_zh="封盖",
                    actor=_name(ak),
                    actor_track_id=_tid(ak),
                    actor_track_num=_tnum(ak),
                    target=_name(tk) if tk is not None else None,
                    target_track_id=_tid(tk),
                    target_track_num=_tnum(tk),
                    start_time=st,
                    end_time=et,
                    start_xy=sxy,
                    end_xy=exy,
                    details={},
                    confidence=conf_e,
                    evidence=ev_txt,
                )
            )
        elif etype == "rebound":
            is_off_reb = team_side_by_key.get(ak) == "offense"
            steps.append(
                ActionStep(
                    seq=0,
                    action="rebound",
                    label_zh="前场篮板" if is_off_reb else "后场篮板",
                    actor=_name(ak),
                    actor_track_id=_tid(ak),
                    actor_track_num=_tnum(ak),
                    target=_name(tk) if tk is not None else None,
                    target_track_id=_tid(tk),
                    target_track_num=_tnum(tk),
                    start_time=st,
                    end_time=et,
                    start_xy=sxy,
                    end_xy=None,
                    details={"rebound_type": "offensive" if is_off_reb else "defensive"},
                    confidence=conf_e,
                    evidence=ev_txt,
                )
            )
        elif etype == "steal":
            steps.append(
                ActionStep(
                    seq=0,
                    action="steal",
                    label_zh="抢断",
                    actor=_name(ak),
                    actor_track_id=_tid(ak),
                    actor_track_num=_tnum(ak),
                    target=_name(tk) if tk is not None else None,
                    target_track_id=_tid(tk),
                    target_track_num=_tnum(tk),
                    start_time=st,
                    end_time=et,
                    start_xy=sxy,
                    end_xy=exy,
                    details={},
                    confidence=conf_e,
                    evidence=ev_txt,
                )
            )
        elif etype == "turnover":
            steps.append(
                ActionStep(
                    seq=0,
                    action="turnover",
                    label_zh="失误",
                    actor=_name(ak),
                    actor_track_id=_tid(ak),
                    actor_track_num=_tnum(ak),
                    target=_name(tk) if tk is not None else None,
                    target_track_id=_tid(tk),
                    target_track_num=_tnum(tk),
                    start_time=st,
                    end_time=et,
                    start_xy=sxy,
                    end_xy=exy,
                    details={},
                    confidence=conf_e,
                    evidence=ev_txt,
                )
            )

    # The play is over once the scoring shot is in the air
    if scored_at is not None:
        steps = [s for s in steps if s.start_time <= scored_at + 0.05]
    steps.sort(key=lambda s: (round(s.start_time, 3), _ACTION_SORT_ORDER.get(s.action, 99), round(s.end_time, 3)))
    for idx_s, step in enumerate(steps, start=1):
        step.seq = idx_s
    return steps


def build_action_sequence_from_tracking_payload(
    payload: dict[str, Any],
    *,
    court_standard: str = "NBA",
) -> list[ActionStep]:
    """Reconstruct the structured `ActionStep` sequence directly from a saved tracking payload
    (automatically picking up any manual player-identity name edits without re-running detection!).
    """
    tracks = payload.get("tracks") or []
    trajs_raw = payload.get("trajectories") or {}
    ball_raw = payload.get("ball") or []
    events_raw = payload.get("events") or []

    display_name_by_key: dict[str, str] = {}
    team_side_by_key: dict[str, str] = {}
    track_id_by_key: dict[str, str] = {}
    track_num_by_key: dict[str, int] = {}
    for tr in tracks:
        tid = str(tr["track_id"])
        display_name_by_key[tid] = str(tr.get("display_name") or tid)
        team_side_by_key[tid] = str(tr.get("team_side") or "unknown")
        track_id_by_key[tid] = tid
        if tr.get("track_num") is not None:
            track_num_by_key[tid] = int(tr["track_num"])

    trajectories_by_key: dict[str, list[tuple[float, float, float]]] = {}
    for tid, pts in trajs_raw.items():
        clean_pts = [
            (float(p["timestamp"]), float(p["court_x"]), float(p["court_y"]))
            for p in pts
            if p.get("court_x") is not None and p.get("court_y") is not None
        ]
        if clean_pts:
            trajectories_by_key[str(tid)] = clean_pts

    ball_tl = [
        {
            "timestamp": float(b["timestamp"]),
            "handler_key": b.get("ball_handler_track_id"),
            "court_x": b.get("estimated_court_x"),
            "court_y": b.get("estimated_court_y"),
            "ball_state": b.get("ball_state"),
            "confidence": float(b.get("confidence") or 0.5),
        }
        for b in ball_raw
    ]

    ev_dicts: list[dict[str, Any]] = []
    for e in events_raw:
        ev_dicts.append(
            {
                "event_type": e.get("event_type"),
                "start_time": e.get("start_time"),
                "end_time": e.get("end_time"),
                "actor_key": e.get("actor_track_id"),
                "target_key": e.get("target_track_id"),
                "court_x": e.get("court_x"),
                "court_y": e.get("court_y"),
                "end_court_x": e.get("end_court_x"),
                "end_court_y": e.get("end_court_y"),
                "confidence": e.get("confidence"),
                "evidence": e.get("evidence"),
                "shot_type": e.get("shot_type"),
                "shot_zone": e.get("shot_zone"),
                "shot_made": e.get("shot_made"),
                "points": e.get("points"),
            }
        )

    return build_action_sequence(
        trajectories_by_key=trajectories_by_key,
        display_name_by_key=display_name_by_key,
        team_side_by_key=team_side_by_key,
        ball_timeline=ball_tl,
        events=ev_dicts,
        track_id_by_key=track_id_by_key,
        track_num_by_key=track_num_by_key,
        offensive_direction=str(payload.get("offensive_direction") or "right"),
        court_standard=court_standard,
    )


def extract_action_tuples(steps: list[ActionStep]) -> list[tuple[str, str, str | None]]:
    """Compact `[(actor, action, target), ...]` representation designed for crisp unit-test assertions."""
    return [(s.actor, s.action, s.target) for s in steps]


def format_action_sequence(steps: list[ActionStep], *, lang: str = "zh") -> list[str]:
    """Human-readable chronological play-by-play lines (e.g. `1. [14.2-14.8s] Podziemski 传球 -> White #A2`)."""
    lines: list[str] = []
    for s in steps:
        t_str = f"[{s.start_time:.1f}-{s.end_time:.1f}s]" if abs(s.end_time - s.start_time) >= 0.05 else f"[{s.start_time:.1f}s]"
        if lang == "zh":
            tgt = f" → {s.target}" if s.target else ""
            lines.append(f"{s.seq}. {t_str} {s.actor} {s.label_zh}{tgt}")
        else:
            tgt = f" -> {s.target}" if s.target else ""
            lines.append(f"{s.seq}. {t_str} {s.actor} {s.action}{tgt}")
    return lines
