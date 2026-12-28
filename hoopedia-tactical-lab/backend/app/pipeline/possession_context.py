"""Work out which team is attacking, and towards which basket, from what is on the court.

New possessions start with no team or direction. Preserve previous estimates when evidence
is weak, and never overwrite an explicit choice by the analyst.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
from sqlalchemy.orm import Session

from app.models import ManualCorrection
from app.pipeline.court_calibration import COURT_SPECS, standardize_offense_right
from app.pipeline.detector import Detection
from app.pipeline.tracker import ActiveTrack

CONTEXT_CORRECTION = "possession_context"  # ManualCorrection.target_type for sides a person has set
OTHER_SIDE = {"offense": "defense", "defense": "offense"}

HOLDING_TAGS = ("in_possession", "jump_shot", "layup_dunk")  # detector poses of a player with the ball
MIN_HALFCOURT_OFFSET_FT = 5.0  # players centred closer to half-court than this do not show a direction
MIN_EVIDENCE = 0.2             # on a -1..1 scale; weaker evidence keeps the stored value


def fields_set_by_person(db: Session, possession_id: str) -> set[str]:
    """Names of the possession fields a person has set, which must not be inferred over."""
    rows = db.query(ManualCorrection).filter(
        ManualCorrection.possession_id == possession_id, ManualCorrection.target_type == CONTEXT_CORRECTION, ManualCorrection.is_active.is_(True)
    )
    return {f for r in rows for f in (r.payload_json or {})}


def infer_direction(xs_by_ts: dict[float, list[float]], court_standard: str = "NBA") -> str | None:
    """`left` or `right` from the players' court x, or None if they do not settle in one half.

    Only the second half of the clip counts, so a fast break is judged by where it ends.
    """
    ts = sorted(t for t, xs in xs_by_ts.items() if len(xs) >= 3)
    if len(ts) < 3:
        return None
    late = [float(np.median(xs_by_ts[t])) for t in ts[len(ts) // 2:]]
    offset = float(np.median(late)) - COURT_SPECS.get(court_standard.upper(), COURT_SPECS["NBA"])["length"] / 2.0
    if abs(offset) < MIN_HALFCOURT_OFFSET_FT:
        return None
    return "right" if offset > 0 else "left"


def direction_from_tracks(tracks: list[ActiveTrack], sides: dict[int, str], court_standard: str = "NBA") -> str | None:
    xs: dict[float, list[float]] = {}
    for tr in tracks:
        if sides.get(tr.track_num) in OTHER_SIDE:
            for p in tr.points:
                if p.court_x is not None:
                    xs.setdefault(p.timestamp, []).append(p.court_x)
    return infer_direction(xs, court_standard)


def direction_from_parquet(df: pd.DataFrame, player_track_ids: set[str], court_standard: str = "NBA") -> str | None:
    sub = df[df["track_id"].astype(str).isin(player_track_ids) & df["court_x"].notna()]
    return infer_direction({float(t): list(map(float, g)) for t, g in sub.groupby("timestamp")["court_x"]}, court_standard)


def restandardize(tracks: list[ActiveTrack], direction: str, court_standard: str = "NBA") -> None:
    for tr in tracks:
        for p in tr.points:
            if p.court_x is not None and p.court_y is not None:
                p.std_court_x, p.std_court_y = standardize_offense_right(p.court_x, p.court_y, direction, court_standard)


def offense_evidence(
    tracks: list[ActiveTrack],
    sides: dict[int, str],
    detections_by_ts: dict[float, list[Detection]],
    direction: str,
    court_standard: str = "NBA",
) -> float:
    """How well the current labels fit, from -1 (offense and defense are swapped) to 1 (they are right).

    Two independent signs: the attacking team has the ball, and defenders stand between their opponents
    and the basket, so the attacking team is farther from it. A sign that changes from frame to frame
    counts less: in the picture the ball is often as close to a defender as to the player who has it.
    """
    spec = COURT_SPECS.get(court_standard.upper(), COURT_SPECS["NBA"])
    hoop = (spec["hoop_offset"] if direction == "left" else spec["length"] - spec["hoop_offset"], spec["width"] / 2.0)

    dist: dict[float, dict[str, list[float]]] = {}
    boxes: dict[float, list[tuple[str, tuple[float, float, float, float], bool]]] = {}
    for tr in tracks:
        side = sides.get(tr.track_num)
        if side not in OTHER_SIDE:
            continue
        for p in tr.points:
            if p.court_x is not None and p.court_y is not None:
                dist.setdefault(p.timestamp, {}).setdefault(side, []).append(math.hypot(p.court_x - hoop[0], p.court_y - hoop[1]))
            boxes.setdefault(p.timestamp, []).append((side, p.bbox, p.action_tag in HOLDING_TAGS and p.action_score >= 0.42))

    spacing = [
        1.0 if np.mean(d["offense"]) > np.mean(d["defense"]) else -1.0
        for d in dist.values() if direction in ("left", "right")
        and len(d.get("offense", ())) >= 3 and len(d.get("defense", ())) >= 3
        and abs(np.mean(d["offense"]) - np.mean(d["defense"])) >= 0.75
    ]

    ball: list[float] = []
    for ts, players in boxes.items():
        holders = {side for side, _b, has_ball in players if has_ball}
        if len(holders) == 1:
            ball.append(1.0 if "offense" in holders else -1.0)
            continue
        found = [d for d in detections_by_ts.get(ts, []) if d.label in ("basketball", "basketball_orange") and d.score >= 0.3]
        if not found:
            continue
        bx, by = max(found, key=lambda d: d.score).center
        near: dict[str, float] = {}
        for side, (x1, y1, x2, y2), _h in players:
            # Distance from the ball to the box, in units of player height
            gap = math.hypot(max(x1 - bx, 0.0, bx - x2), max(y1 - by, 0.0, by - y2)) / max(1.0, y2 - y1)
            near[side] = min(near.get(side, 9.0), gap)
        best = min(near, key=near.__getitem__, default=None)
        # Skip a ball in the air, and one that touches players of both teams
        if best is not None and near[best] <= 0.25 and near.get(OTHER_SIDE[best], 9.0) - near[best] >= 0.05:
            ball.append(1.0 if best == "offense" else -1.0)

    signs = [float(np.mean(s)) for s in (spacing, ball) if len(s) >= 5]
    return sum(s * abs(s) for s in signs) / sum(map(abs, signs)) if any(signs) else 0.0
