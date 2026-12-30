"""Apply non-destructive board edits to a working copy of the detector samples."""
from __future__ import annotations

from bisect import bisect_left
from typing import Any

import numpy as np
import pandas as pd

from app.pipeline.court_calibration import COURT_SPECS


def nearest_sample(times, timestamp: float) -> int | None:
    if not len(times):
        return None
    # All callers provide ordered frame times. Prefer the earlier frame on a tie.
    index = bisect_left(times, timestamp)
    if index == len(times) or (index and timestamp - times[index-1] <= times[index] - timestamp):
        index -= 1
    return index if abs(times[index] - timestamp) <= 0.25 else None


def effective_tracks(
    raw: pd.DataFrame, meta: dict[str, dict[str, Any]], added: list[dict], deleted: set[str],
    positions: list[tuple[str, float, tuple[float, float]]], direction: str, standard: str, start: float, end: float,
) -> pd.DataFrame:
    for tid in deleted:
        meta.pop(tid, None)
    df = raw[raw["track_id"].isin(meta)].copy() if not raw.empty else raw.copy()
    # Board additions are stationary until moved. Represent them on the same
    # timeline as all other tracks, without inventing video detections.
    if added:
        timeline = (raw[["timestamp", "frame_index"]].drop_duplicates("timestamp") if not raw.empty
                    else pd.DataFrame({"timestamp": [start, end], "frame_index": [0, 1]}))
        for number, player in enumerate(added, 1):
            tid = player["id"]
            if tid in deleted:
                continue
            side = player.get("team_side", "unknown")
            meta[tid] = dict(
                track_id=tid, track_num=-number, team_side=side, team_id=None,
                team_color_hex=player.get("team_color_hex") or ("#2563eb" if side == "offense" else "#dc2626"),
                display_name=player.get("display_name", "Player"), jersey_number=player.get("jersey_number"),
                player_id=None, identity_source="manual", identity_confidence=1.0, is_confirmed=True,
                start_time=start, end_time=end, frame_count=len(timeline), avg_detection_confidence=0.0,
                color_label="Manual", ocr_votes={},
            )
            extra = timeline.assign(
                track_id=tid, track_num=-number, court_x=player["court_x"], court_y=player["court_y"],
                bbox_x1=0, bbox_y1=0, bbox_x2=0, bbox_y2=0, foot_x=0, foot_y=0,
                detection_confidence=0.0, observation_state="manual", speed_fps=0.0, direction_deg=np.nan,
                velocity_x=0.0, velocity_y=0.0, acceleration_fps2=0.0,
            )
            df = pd.concat([df, extra], ignore_index=True)
    if df.empty:
        return df
    df = df.sort_values(["track_id", "timestamp"]).reset_index(drop=True)
    edited = set()
    for tid, ts, xy in positions:
        group = df[df.track_id == tid]
        idx = nearest_sample(group.timestamp.to_numpy(), ts)
        if idx is not None:
            row = group.index[idx]
            df.loc[row, ["court_x", "court_y"]] = xy
            df.at[row, "observation_state"] = "manual"
            edited.add(tid)
    spec = COURT_SPECS.get(standard.upper(), COURT_SPECS["NBA"])
    for axis, dimension in (("x", "length"), ("y", "width")):
        # Parquet can return an all-null column as object for uncalibrated
        # cutaways. Keep positions missing while allowing numeric projection.
        values = df["court_" + axis] = pd.to_numeric(df["court_" + axis])
        df["std_court_" + axis] = (spec[dimension] - values if direction == "left" else values).round(3)
    for tid in edited:
        g = df[df.track_id == tid]
        dt = g.timestamp.diff().replace(0, np.nan)
        vx, vy = g.court_x.diff() / dt, g.court_y.diff() / dt
        speed = np.hypot(vx, vy)
        ratio = 36 / speed.clip(lower=36)
        df.loc[g.index, "velocity_x"] = (vx * ratio).fillna(0).round(3)
        df.loc[g.index, "velocity_y"] = (vy * ratio).fillna(0).round(3)
        speed = speed.clip(upper=36).fillna(0)
        df.loc[g.index, "speed_fps"] = speed.round(3)
        df.loc[g.index, "direction_deg"] = np.degrees(np.arctan2(vy, vx)).where(speed > 0.5).ffill()
        df.loc[g.index, "acceleration_fps2"] = (speed.diff() / dt).fillna(0).round(3)
    return df
