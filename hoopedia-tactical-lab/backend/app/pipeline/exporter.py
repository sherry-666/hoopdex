"""Stage 14: 2D Tactical Board Renderer & Multi-Format Exporter.

Renders REAL tracking data onto a crisp NBA/FIBA 2D court canvas using OpenCV + FFmpeg:
- 2D Tactical Board MP4 animation (with player names, jersey numbers, team colors, basketball,
  movement trails, passes, screens, clock & tactical banner)
- Side-by-Side Original Video + 2D Tactical Board MP4 comparison video
- Tactical Board PNG snapshot
- Board keyframes (JPEG bytes) for Gemini multimodal input
- Possession JSON, Game JSON, Tactical Stats CSV, Player Coordinates CSV, Parquet, Markdown Report
"""
from __future__ import annotations

import math
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pandas as pd

from app.pipeline.court_calibration import COURT_SPECS


THEMES: dict[str, dict[str, tuple[int, int, int]]] = {
    "dark": {
        "bg": (22, 18, 15),        # BGR dark slate
        "floor": (38, 30, 24),
        "paint": (55, 42, 32),
        "lines": (210, 220, 232),
        "text": (245, 248, 252),
        "muted": (150, 160, 175),
    },
    "wood": {
        "bg": (24, 24, 28),
        "floor": (146, 198, 232),  # warm hardwood BGR
        "paint": (122, 168, 206),
        "lines": (42, 42, 46),
        "text": (245, 248, 252),
        "muted": (90, 90, 95),
    },
    "whiteboard": {
        "bg": (246, 246, 248),
        "floor": (255, 255, 255),
        "paint": (235, 240, 248),
        "lines": (40, 48, 60),
        "text": (25, 32, 44),
        "muted": (105, 115, 130),
    },
}


def _hex_to_bgr(hex_str: str | None, default: tuple[int, int, int]) -> tuple[int, int, int]:
    if not hex_str:
        return default
    s = hex_str.strip().lstrip("#")
    if len(s) != 6:
        return default
    try:
        r, g, b = int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
        return (b, g, r)
    except ValueError:
        return default


def _draw_dashed_arrow(
    img: np.ndarray,
    p0: tuple[int, int],
    p1: tuple[int, int],
    color: tuple[int, int, int],
    thickness: int = 2,
    dash_px: float = 9.0,
    gap_px: float = 6.0,
    tip_px: float = 10.0,
) -> None:
    """Draw a dashed arrow (used for pass/shot trajectories per tactical board legend)."""
    dx = float(p1[0] - p0[0])
    dy = float(p1[1] - p0[1])
    dist = math.hypot(dx, dy)
    if dist < 4.0:
        return
    ux, uy = dx / dist, dy / dist
    step = dash_px + gap_px
    pos = 0.0
    body_end = max(0.0, dist - tip_px * 0.6)
    while pos < body_end:
        seg_end = min(body_end, pos + dash_px)
        a = (int(round(p0[0] + ux * pos)), int(round(p0[1] + uy * pos)))
        b = (int(round(p0[0] + ux * seg_end)), int(round(p0[1] + uy * seg_end)))
        cv2.line(img, a, b, color, thickness, cv2.LINE_AA)
        pos += step
    # Crisp arrowhead at destination
    ang = math.atan2(dy, dx)
    wing_a = (
        int(round(p1[0] - tip_px * math.cos(ang - 0.45))),
        int(round(p1[1] - tip_px * math.sin(ang - 0.45))),
    )
    wing_b = (
        int(round(p1[0] - tip_px * math.cos(ang + 0.45))),
        int(round(p1[1] - tip_px * math.sin(ang + 0.45))),
    )
    cv2.line(img, p1, wing_a, color, thickness, cv2.LINE_AA)
    cv2.line(img, p1, wing_b, color, thickness, cv2.LINE_AA)


def render_court_board_frame(
    *,
    width: int = 960,
    height: int = 580,
    theme: str = "dark",
    court_standard: str = "NBA",
    players: list[dict[str, Any]] | None = None,
    trails: dict[str, list[tuple[float, float]]] | None = None,
    ball: dict[str, Any] | None = None,
    pass_arrows: list[dict[str, Any]] | None = None,
    screens: list[dict[str, Any]] | None = None,
    timestamp: float = 0.0,
    header_title: str = "Hoopedia Tactical Lab",
    tactical_tag: str = "",
) -> np.ndarray:
    """Render a single high-clarity 2D tactical board frame from real court coordinates."""
    pal = THEMES.get(theme, THEMES["dark"])
    spec = COURT_SPECS.get(court_standard.upper(), COURT_SPECS["NBA"])
    L, W = spec["length"], spec["width"]

    img = np.full((height, width, 3), pal["bg"], dtype=np.uint8)
    pad_x, pad_top, pad_bot = 36, 56, 36
    avail_w = width - 2 * pad_x
    avail_h = height - pad_top - pad_bot
    scale = min(avail_w / L, avail_h / W)
    court_px_w = int(round(L * scale))
    court_px_h = int(round(W * scale))
    ox = (width - court_px_w) // 2
    oy = pad_top + (avail_h - court_px_h) // 2

    def pt(cx: float, cy: float) -> tuple[int, int]:
        return (int(round(ox + cx * scale)), int(round(oy + cy * scale)))

    # Court floor & paints
    cv2.rectangle(img, pt(0, 0), pt(L, W), pal["floor"], -1)
    py0 = W / 2.0 - spec["paint_width"] / 2.0
    py1 = W / 2.0 + spec["paint_width"] / 2.0
    cv2.rectangle(img, pt(0, py0), pt(spec["paint_length"], py1), pal["paint"], -1)
    cv2.rectangle(img, pt(L - spec["paint_length"], py0), pt(L, py1), pal["paint"], -1)

    lc = pal["lines"]
    # Outer boundary & half court
    cv2.rectangle(img, pt(0, 0), pt(L, W), lc, 2, cv2.LINE_AA)
    cv2.line(img, pt(L / 2.0, 0), pt(L / 2.0, W), lc, 2, cv2.LINE_AA)
    cv2.circle(img, pt(L / 2.0, W / 2.0), int(round(spec["center_circle_radius"] * scale)), lc, 2, cv2.LINE_AA)

    # Paints & FT circles
    cv2.rectangle(img, pt(0, py0), pt(spec["paint_length"], py1), lc, 2, cv2.LINE_AA)
    cv2.rectangle(img, pt(L - spec["paint_length"], py0), pt(L, py1), lc, 2, cv2.LINE_AA)
    cv2.circle(img, pt(spec["paint_length"], W / 2.0), int(round(spec["ft_circle_radius"] * scale)), lc, 1, cv2.LINE_AA)
    cv2.circle(img, pt(L - spec["paint_length"], W / 2.0), int(round(spec["ft_circle_radius"] * scale)), lc, 1, cv2.LINE_AA)

    # 3-point lines & arcs
    c3x, c3y, hoop, r3 = spec["corner_three_x"], spec["corner_three_y"], spec["hoop_offset"], spec["three_arc_radius"]
    cv2.line(img, pt(0, c3y), pt(c3x, c3y), lc, 2, cv2.LINE_AA)
    cv2.line(img, pt(0, W - c3y), pt(c3x, W - c3y), lc, 2, cv2.LINE_AA)
    cv2.line(img, pt(L, c3y), pt(L - c3x, c3y), lc, 2, cv2.LINE_AA)
    cv2.line(img, pt(L, W - c3y), pt(L - c3x, W - c3y), lc, 2, cv2.LINE_AA)
    max_ang = math.degrees(math.asin(min(0.999, (W / 2.0 - c3y) / r3)))
    rad_px = int(round(r3 * scale))
    cv2.ellipse(img, pt(hoop, W / 2.0), (rad_px, rad_px), 0, -max_ang, max_ang, lc, 2, cv2.LINE_AA)
    cv2.ellipse(img, pt(L - hoop, W / 2.0), (rad_px, rad_px), 0, 180 - max_ang, 180 + max_ang, lc, 2, cv2.LINE_AA)

    # Hoops & backboards
    for hx, bx in ((hoop, 4.0), (L - hoop, L - 4.0)):
        cv2.line(img, pt(bx, W / 2.0 - 3.0), pt(bx, W / 2.0 + 3.0), lc, 3, cv2.LINE_AA)
        cv2.circle(img, pt(hx, W / 2.0), max(4, int(round(0.75 * scale))), (40, 128, 245), 2, cv2.LINE_AA)

    # Movement trails (clamped cleanly inside court bounds)
    if trails:
        for tid, pts_list in trails.items():
            if len(pts_list) < 2:
                continue
            p_meta = next((p for p in (players or []) if p.get("track_id") == tid), {})
            color = _hex_to_bgr(p_meta.get("team_color_hex"), (246, 130, 59) if p_meta.get("team_side") == "offense" else (68, 68, 239))
            in_pts = [(max(0.3, min(L - 0.3, x)), max(0.3, min(W - 0.3, y))) for x, y in pts_list if -2.0 <= x <= L + 2.0 and -2.0 <= y <= W + 2.0]
            for i in range(1, len(in_pts)):
                cv2.line(img, pt(*in_pts[i - 1]), pt(*in_pts[i]), color, 2, cv2.LINE_AA)

    # Pass / estimated shot arrows (dashed amber-yellow for pass, bold coral-orange + hoop ring + badge for shot)
    active_shot_callout: str | None = None
    for pa in pass_arrows or []:
        if pa.get("court_x") is None or pa.get("end_court_x") is None:
            continue
        x0 = max(0.4, min(L - 0.4, float(pa["court_x"])))
        y0 = max(0.4, min(W - 0.4, float(pa["court_y"])))
        x1 = max(0.4, min(L - 0.4, float(pa["end_court_x"])))
        y1 = max(0.4, min(W - 0.4, float(pa["end_court_y"])))
        p0 = pt(x0, y0)
        p1 = pt(x1, y1)
        is_shot = pa.get("event_type") == "shot"
        arrow_col = (40, 105, 255) if is_shot else (45, 195, 250)
        _draw_dashed_arrow(img, p0, p1, arrow_col, thickness=3 if is_shot else 2, dash_px=10.0 if is_shot else 9.0, gap_px=6.0, tip_px=12.0 if is_shot else 11.0)
        if is_shot:
            # Target hoop ring highlight during shot flight
            cv2.circle(img, p1, 13, (40, 105, 255), 2, cv2.LINE_AA)
            cv2.circle(img, p1, 18, (255, 255, 255), 1, cv2.LINE_AA)
            st_lbl = pa.get("shot_type")
            sz_lbl = pa.get("shot_zone")
            if st_lbl or sz_lbl:
                res_s = ""
                if pa.get("shot_made") is True:
                    res_s = f" [MADE +{pa.get('points') or 2}]"
                elif pa.get("shot_made") is False:
                    res_s = " [MISS]"
                active_shot_callout = f"SHOT: {st_lbl or 'Shot'} | {sz_lbl or ''}{res_s}".strip()

    if active_shot_callout:
        (stw, sth), _ = cv2.getTextSize(active_shot_callout[:52], cv2.FONT_HERSHEY_SIMPLEX, 0.46, 1)
        bx0 = max(pad_x + 8, (width - stw) // 2 - 10)
        by0 = pad_top + 6
        cv2.rectangle(img, (bx0, by0), (bx0 + stw + 20, by0 + sth + 12), (24, 34, 58), -1)
        cv2.rectangle(img, (bx0, by0), (bx0 + stw + 20, by0 + sth + 12), (40, 105, 255), 2, cv2.LINE_AA)
        cv2.putText(img, active_shot_callout[:52], (bx0 + 10, by0 + sth + 6), cv2.FONT_HERSHEY_SIMPLEX, 0.46, (255, 255, 255), 1, cv2.LINE_AA)

    # Screen T-markers
    for sc in screens or []:
        if sc.get("court_x") is None or sc.get("court_y") is None:
            continue
        sp = pt(float(sc["court_x"]), float(sc["court_y"]))
        cv2.line(img, (sp[0] - 10, sp[1] - 8), (sp[0] + 10, sp[1] - 8), (50, 220, 250), 3, cv2.LINE_AA)
        cv2.line(img, (sp[0], sp[1] - 8), (sp[0], sp[1] + 8), (50, 220, 250), 2, cv2.LINE_AA)

    # Players with label collision avoidance (never render far out-of-bounds bench/drift points onto header bar!)
    placed_labels: list[tuple[int, int, int, int]] = []
    for p in players or []:
        if p.get("court_x") is None or p.get("court_y") is None:
            continue
        raw_cx, raw_cy = float(p["court_x"]), float(p["court_y"])
        if raw_cx < -2.0 or raw_cx > L + 2.0 or raw_cy < -2.0 or raw_cy > W + 2.0:
            continue
        cx = max(0.4, min(L - 0.4, raw_cx))
        cy = max(0.4, min(W - 0.4, raw_cy))
        px, py = pt(cx, cy)
        side = p.get("team_side", "unknown")
        default_col = (246, 130, 59) if side == "offense" else ((68, 68, 239) if side == "defense" else (140, 140, 140))
        fill_col = _hex_to_bgr(p.get("team_color_hex"), default_col)
        is_est = p.get("observation_state") == "interpolated"
        radius = 14 if side in ("offense", "defense") else 10

        if p.get("is_ball_handler"):
            # High-contrast double halo so ball handler pops immediately on Light Wood, Dark, and Whiteboard themes
            cv2.circle(img, (px, py), radius + 7, (16, 115, 249), 3, cv2.LINE_AA)
            cv2.circle(img, (px, py), radius + 4, (255, 255, 255), 1, cv2.LINE_AA)

        # Luminance-aware text & border contrast (keeps white jerseys crisp on wood/whiteboard!)
        b_c, g_c, r_c = fill_col
        lum = 0.299 * r_c + 0.587 * g_c + 0.114 * b_c
        num_col = (18, 24, 38) if lum > 175 else (255, 255, 255)
        border_col = (30, 41, 59) if lum > 175 else (245, 248, 252)

        if is_est:
            overlay = img.copy()
            cv2.circle(overlay, (px, py), radius, fill_col, -1, cv2.LINE_AA)
            cv2.addWeighted(overlay, 0.5, img, 0.5, 0, img)
            cv2.circle(img, (px, py), radius, border_col, 1, cv2.LINE_AA)
        else:
            cv2.circle(img, (px, py), radius, fill_col, -1, cv2.LINE_AA)
            cv2.circle(img, (px, py), radius, border_col, 2, cv2.LINE_AA)

        # Jersey number inside circle
        jnum = str(p.get("jersey_number") or "?")
        (tw, th), _ = cv2.getTextSize(jnum, cv2.FONT_HERSHEY_SIMPLEX, 0.44, 1)
        cv2.putText(img, jnum, (px - tw // 2, py + th // 2), cv2.FONT_HERSHEY_SIMPLEX, 0.44, num_col, 1, cv2.LINE_AA)

        # Player name underneath with readable pill background & simple collision avoidance
        name = str(p.get("display_name") or "")[:18]
        if name:
            (nw, nh), _ = cv2.getTextSize(name, cv2.FONT_HERSHEY_SIMPLEX, 0.40, 1)
            lx = max(6, min(width - nw - 6, px - nw // 2))
            ly = py + radius + 15
            for _ in range(4):
                box = (lx, ly - nh, lx + nw, ly + 2)
                if not any(not (box[2] < b[0] or box[0] > b[2] or box[3] < b[1] or box[1] > b[3]) for b in placed_labels):
                    break
                ly += 14
            placed_labels.append((lx, ly - nh, lx + nw, ly + 2))
            pill_bg = (245, 248, 252) if theme == "whiteboard" else (18, 22, 34)
            pill_fg = (20, 24, 34) if theme == "whiteboard" else (245, 248, 252)
            cv2.rectangle(img, (lx - 3, ly - nh - 2), (lx + nw + 3, ly + 3), pill_bg, -1)
            cv2.putText(img, name, (lx, ly), cv2.FONT_HERSHEY_SIMPLEX, 0.40, pill_fg, 1, cv2.LINE_AA)

    # Basketball marker (offset slightly to handler's upper-right hand when held so jersey number stays 100% readable)
    if ball and ball.get("court_x") is not None and ball.get("court_y") is not None:
        handler_p = next(
            (
                p for p in (players or [])
                if p.get("is_ball_handler")
                and p.get("court_x") is not None
                and -2.0 <= float(p["court_x"]) <= L + 2.0
                and -2.0 <= float(p["court_y"]) <= W + 2.0
            ),
            None,
        )
        if handler_p is not None and ball.get("ball_state") in ("held", "dribbling"):
            hpx, hpy = pt(max(0.4, min(L - 0.4, float(handler_p["court_x"]))), max(0.4, min(W - 0.4, float(handler_p["court_y"]))))
            bx, by = hpx + 13, hpy - 11
        else:
            bcx, bcy = float(ball["court_x"]), float(ball["court_y"])
            if not (-2.0 <= bcx <= L + 2.0 and -2.0 <= bcy <= W + 2.0):
                bcx, bcy = None, None
            bx, by = pt(max(0.4, min(L - 0.4, bcx)), max(0.4, min(W - 0.4, bcy))) if bcx is not None else (-100, -100)
        if bx >= 0 and by >= 0:
            cv2.circle(img, (bx, by), 8, (18, 22, 34), -1, cv2.LINE_AA)
            cv2.circle(img, (bx, by), 7, (16, 115, 249), -1, cv2.LINE_AA)
            cv2.line(img, (bx - 6, by), (bx + 6, by), (25, 45, 95), 1, cv2.LINE_AA)
            cv2.line(img, (bx, by - 6), (bx, by + 6), (25, 45, 95), 1, cv2.LINE_AA)
            cv2.circle(img, (bx, by), 7, (255, 255, 255), 1, cv2.LINE_AA)

    # Header bar (sanitize non-ASCII dashes for OpenCV Hershey font)
    safe_title = header_title.replace("—", "-").replace("–", "-")[:64]
    cv2.putText(img, safe_title, (pad_x, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.56, pal["text"], 2, cv2.LINE_AA)
    clock_str = f"t = {timestamp:06.2f}s"
    cv2.putText(img, clock_str, (width - 170, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.60, (60, 200, 255), 2, cv2.LINE_AA)
    if tactical_tag:
        cv2.putText(img, tactical_tag[:56], (pad_x, height - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.46, pal["muted"], 1, cv2.LINE_AA)

    # Compact bottom-right visual legend (Ball / Pass / Screen) so viewers immediately decode all overlays
    ly = height - 15
    lx_ball = width - 258
    cv2.circle(img, (lx_ball, ly - 1), 5, (16, 115, 249), -1, cv2.LINE_AA)
    cv2.circle(img, (lx_ball, ly - 1), 5, (255, 255, 255), 1, cv2.LINE_AA)
    cv2.putText(img, "Ball", (lx_ball + 9, ly + 3), cv2.FONT_HERSHEY_SIMPLEX, 0.40, pal["muted"], 1, cv2.LINE_AA)

    lx_pass = width - 196
    _draw_dashed_arrow(img, (lx_pass, ly - 1), (lx_pass + 24, ly - 1), (45, 195, 250), thickness=2, dash_px=5.0, gap_px=4.0, tip_px=6.0)
    cv2.putText(img, "Pass/Shot", (lx_pass + 29, ly + 3), cv2.FONT_HERSHEY_SIMPLEX, 0.40, pal["muted"], 1, cv2.LINE_AA)

    lx_scr = width - 86
    cv2.line(img, (lx_scr - 6, ly - 5), (lx_scr + 6, ly - 5), (50, 220, 250), 2, cv2.LINE_AA)
    cv2.line(img, (lx_scr, ly - 5), (lx_scr, ly + 3), (50, 220, 250), 2, cv2.LINE_AA)
    cv2.putText(img, "Screen", (lx_scr + 10, ly + 3), cv2.FONT_HERSHEY_SIMPLEX, 0.40, pal["muted"], 1, cv2.LINE_AA)

    return img


def _interpolate_players_at_ts(
    tracks_df: pd.DataFrame,
    track_meta: dict[str, dict[str, Any]],
    ts: float,
    *,
    trail_window_s: float = 3.0,
    handler_track_id: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, list[tuple[float, float]]]]:
    players: list[dict[str, Any]] = []
    trails: dict[str, list[tuple[float, float]]] = {}
    if tracks_df.empty:
        return players, trails

    for tid, grp in tracks_df.groupby("track_id"):
        meta = track_meta.get(str(tid), {})
        if meta.get("is_deleted") or meta.get("team_side") in ("referee", "bench_or_crowd"):
            continue
        sub = grp.dropna(subset=["court_x", "court_y"]).sort_values("timestamp")
        if sub.empty:
            continue
        t_arr = sub["timestamp"].to_numpy()
        if ts < t_arr[0] - 0.15 or ts > t_arr[-1] + 0.15:
            continue
        idx = int(np.searchsorted(t_arr, ts))
        if idx <= 0:
            r = sub.iloc[0]
            cx, cy = float(r["court_x"]), float(r["court_y"])
            obs = str(r.get("observation_state", "observed"))
        elif idx >= len(t_arr):
            r = sub.iloc[-1]
            cx, cy = float(r["court_x"]), float(r["court_y"])
            obs = str(r.get("observation_state", "observed"))
        else:
            r0, r1 = sub.iloc[idx - 1], sub.iloc[idx]
            dt = float(r1["timestamp"]) - float(r0["timestamp"])
            if dt > 0.9:
                # Exceeds allowed prediction gap -> missing!
                continue
            alpha = (ts - float(r0["timestamp"])) / max(1e-6, dt)
            cx = float(r0["court_x"]) * (1 - alpha) + float(r1["court_x"]) * alpha
            cy = float(r0["court_y"]) * (1 - alpha) + float(r1["court_y"]) * alpha
            obs = "interpolated" if (str(r0.get("observation_state")) == "interpolated" or str(r1.get("observation_state")) == "interpolated") else "observed"

        players.append(
            {
                "track_id": str(tid),
                "display_name": meta.get("display_name", str(tid)),
                "jersey_number": meta.get("jersey_number"),
                "team_side": meta.get("team_side", "unknown"),
                "team_color_hex": meta.get("team_color_hex"),
                "court_x": cx,
                "court_y": cy,
                "observation_state": obs,
                "is_ball_handler": str(tid) == handler_track_id,
                "_frame_count": int(meta.get("frame_count") or len(sub)),
            }
        )
        trail_sub = sub[(sub["timestamp"] >= ts - trail_window_s) & (sub["timestamp"] <= ts)]
        if len(trail_sub) >= 2:
            trails[str(tid)] = [(float(r["court_x"]), float(r["court_y"])) for _, r in trail_sub.iterrows()]

    # Hard 5-per-team render cap ranked by STABLE track-level strength (frame_count, NOT fluctuating
    # per-frame observed/interpolated state) so tracks never blink or swap places across consecutive frames!
    kept_players: list[dict[str, Any]] = []
    for side in ("offense", "defense"):
        side_p = [p for p in players if p.get("team_side") == side]
        if len(side_p) > 5:
            side_p.sort(
                key=lambda p: (
                    1 if p.get("is_ball_handler") else 0,
                    int(p.get("_frame_count") or 0),
                    str(p.get("track_id") or ""),
                ),
                reverse=True,
            )
            side_p = side_p[:5]
        kept_players.extend(side_p)
    kept_players.extend([p for p in players if p.get("team_side") not in ("offense", "defense")])
    kept_ids = {p["track_id"] for p in kept_players}
    for p in kept_players:
        p.pop("_frame_count", None)
    trails = {tid: pts for tid, pts in trails.items() if tid in kept_ids}

    return kept_players, trails


def export_tactical_board_video(
    *,
    output_path: Path,
    tracks_df: pd.DataFrame,
    track_meta: dict[str, dict[str, Any]],
    ball_frames: list[dict[str, Any]],
    overlay_events: list[dict[str, Any]],
    start_time: float,
    end_time: float,
    fps: float = 20.0,
    theme: str = "dark",
    court_standard: str = "NBA",
    header_title: str = "Hoopedia Tactical Lab",
    tactical_tag: str = "",
    side_by_side_source_video: Path | None = None,
) -> Path:
    """Export 2D Tactical Board MP4 (or Side-by-Side Original + 2D Board MP4) encoded in H.264."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    board_w, board_h = 960, 580
    out_w = board_w * 2 if side_by_side_source_video else board_w
    out_h = board_h

    src_cap = cv2.VideoCapture(str(side_by_side_source_video)) if side_by_side_source_video else None
    duration = max(0.5, end_time - start_time)
    n_frames = max(2, int(round(duration * fps)))

    with tempfile.TemporaryDirectory() as tmpdir:
        raw_mp4 = Path(tmpdir) / "raw.mp4"
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        writer = cv2.VideoWriter(str(raw_mp4), fourcc, fps, (out_w, out_h))
        if not writer.isOpened():
            if src_cap:
                src_cap.release()
            raise RuntimeError("Failed to initialize OpenCV VideoWriter for export.")

        try:
            for fi in range(n_frames):
                ts = start_time + fi / fps
                # Find nearest ball frame
                b_obj = None
                handler_id = None
                if ball_frames:
                    nearest_b = min(ball_frames, key=lambda b: abs(float(b["timestamp"]) - ts))
                    if abs(float(nearest_b["timestamp"]) - ts) <= 0.45:
                        handler_id = nearest_b.get("ball_handler_track_id")
                        if nearest_b.get("estimated_court_x") is not None:
                            b_obj = {
                                "court_x": nearest_b["estimated_court_x"],
                                "court_y": nearest_b["estimated_court_y"],
                                "ball_state": nearest_b.get("ball_state"),
                            }

                players, trails = _interpolate_players_at_ts(
                    tracks_df, track_meta, ts, trail_window_s=3.0, handler_track_id=handler_id
                )
                active_passes = [
                    e
                    for e in overlay_events
                    if e.get("event_type") in ("pass", "shot")
                    and float(e["start_time"]) - 0.15 <= ts <= min(float(e.get("end_time") or e["start_time"]), float(e["start_time"]) + 1.8) + 1.2
                ]
                active_screens = [
                    e
                    for e in overlay_events
                    if e.get("event_type") == "screen"
                    and float(e["start_time"]) - 0.15 <= ts <= min(float(e.get("end_time") or e["start_time"]), float(e["start_time"]) + 2.0) + 1.0
                ]

                board_img = render_court_board_frame(
                    width=board_w,
                    height=board_h,
                    theme=theme,
                    court_standard=court_standard,
                    players=players,
                    trails=trails,
                    ball=b_obj,
                    pass_arrows=active_passes,
                    screens=active_screens,
                    timestamp=ts,
                    header_title=header_title,
                    tactical_tag=tactical_tag,
                )

                if src_cap is not None:
                    src_cap.set(cv2.CAP_PROP_POS_MSEC, ts * 1000.0)
                    ok, vframe = src_cap.read()
                    if ok and vframe is not None:
                        vh, vw = vframe.shape[:2]
                        scale = min(board_w / float(vw), board_h / float(vh))
                        rw, rh = int(round(vw * scale)), int(round(vh * scale))
                        resized = cv2.resize(vframe, (rw, rh), interpolation=cv2.INTER_AREA)
                        canvas_l = np.full((board_h, board_w, 3), (18, 16, 14), dtype=np.uint8)
                        ox = (board_w - rw) // 2
                        oy = (board_h - rh) // 2
                        canvas_l[oy : oy + rh, ox : ox + rw] = resized
                        combined = np.hstack([canvas_l, board_img])
                    else:
                        combined = np.hstack([np.zeros_like(board_img), board_img])
                    writer.write(combined)
                else:
                    writer.write(board_img)
        finally:
            writer.release()
            if src_cap:
                src_cap.release()

        # Re-encode to browser-universal H.264 MP4 with faststart
        cmd = [
            "ffmpeg", "-y", "-i", str(raw_mp4),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            str(output_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=300)
        if proc.returncode != 0:
            # Copy raw mp4 if libx264 unavailable
            output_path.write_bytes(raw_mp4.read_bytes())

    return output_path


def render_board_keyframes_for_ai(
    tracks_df: pd.DataFrame,
    track_meta: dict[str, dict[str, Any]],
    ball_frames: list[dict[str, Any]],
    overlay_events: list[dict[str, Any]],
    start_time: float,
    end_time: float,
    *,
    count: int = 6,
    court_standard: str = "NBA",
) -> list[tuple[float, bytes]]:
    span = max(0.2, end_time - start_time)
    times = [start_time + (span * i / max(1, count - 1)) for i in range(count)]
    out: list[tuple[float, bytes]] = []
    for ts in times:
        players, trails = _interpolate_players_at_ts(tracks_df, track_meta, ts)
        img = render_court_board_frame(
            width=768,
            height=460,
            theme="dark",
            court_standard=court_standard,
            players=players,
            trails=trails,
            timestamp=ts,
            header_title="2D Tactical Board (Real Tracking Coordinates)",
        )
        ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
        if ok:
            out.append((round(ts, 2), buf.tobytes()))
    return out
