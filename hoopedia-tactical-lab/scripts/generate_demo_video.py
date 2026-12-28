#!/usr/bin/env python3
"""Generate a broadcast-perspective NBA basketball test/demo video with known exact Homography
and ground-truth 2D court trajectories (Horns -> High Pick & Roll -> Drop + Low Man Help -> Kick-Out).

Used for reproducible automated tests, quantitative evaluation benchmarks, and out-of-the-box Phase 1 verification.
"""
from __future__ import annotations

import json
import math
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import cv2
import numpy as np


def _court_to_image_homography(width: int = 1280, height: int = 720) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """Build a realistic broadcast sideline camera Homography viewing the right half-court + center logo."""
    # Source court feet (right half-court [42..94] x [0..50]) -> trapezoid in 1280x720 image
    court_pts = np.array(
        [
            [47.0, 0.0],   # half_top
            [94.0, 0.0],   # bl_top_right
            [94.0, 50.0],  # bl_bot_right
            [47.0, 50.0],  # half_bot
        ],
        dtype=np.float64,
    )
    img_pts = np.array(
        [
            [210.0, 175.0],
            [1095.0, 185.0],
            [1215.0, 625.0],
            [70.0, 610.0],
        ],
        dtype=np.float64,
    )
    H_c2i, _ = cv2.findHomography(court_pts, img_pts)
    landmarks = [
        {"landmark_id": "half_top", "image_x": 210.0, "image_y": 175.0, "court_x": 47.0, "court_y": 0.0},
        {"landmark_id": "bl_top_right", "image_x": 1095.0, "image_y": 185.0, "court_x": 94.0, "court_y": 0.0},
        {"landmark_id": "bl_bot_right", "image_x": 1215.0, "image_y": 625.0, "court_x": 94.0, "court_y": 50.0},
        {"landmark_id": "half_bot", "image_x": 70.0, "image_y": 610.0, "court_x": 47.0, "court_y": 50.0},
    ]
    return H_c2i, landmarks


def _proj(H: np.ndarray, x: float, y: float) -> tuple[int, int]:
    v = H @ np.array([x, y, 1.0], dtype=np.float64)
    return (int(round(v[0] / v[2])), int(round(v[1] / v[2])))


def _draw_court_background(width: int, height: int, H: np.ndarray) -> np.ndarray:
    img = np.full((height, width, 3), (28, 26, 30), dtype=np.uint8)
    # Dark arena stands at top
    cv2.rectangle(img, (0, 0), (width, 200), (22, 20, 26), -1)

    # Hardwood court polygon (slightly beyond halfcourt to right baseline)
    floor_poly = np.array([_proj(H, 40, 0), _proj(H, 94, 0), _proj(H, 94, 50), _proj(H, 40, 50)], dtype=np.int32)
    cv2.fillPoly(img, [floor_poly], (136, 186, 224))  # BGR warm maple hardwood

    # Subtle hardwood planks
    for y in range(2, 50, 3):
        cv2.line(img, _proj(H, 40, y), _proj(H, 94, y), (128, 178, 216), 1, cv2.LINE_AA)

    # Right paint (blue-tinted NBA key)
    paint_poly = np.array([_proj(H, 75, 17), _proj(H, 94, 17), _proj(H, 94, 33), _proj(H, 75, 33)], dtype=np.int32)
    cv2.fillPoly(img, [paint_poly], (155, 105, 62))

    # Crisp white NBA lines
    white = (242, 244, 248)
    cv2.polylines(img, [np.array([_proj(H, 47, 0), _proj(H, 94, 0), _proj(H, 94, 50), _proj(H, 47, 50)], dtype=np.int32)], True, white, 3, cv2.LINE_AA)
    cv2.polylines(img, [paint_poly], True, white, 2, cv2.LINE_AA)

    # Center circle & FT circle
    for cx, rad in ((47.0, 6.0), (75.0, 6.0)):
        cpts = np.array([_proj(H, cx + rad * math.cos(a), 25.0 + rad * math.sin(a)) for a in np.linspace(0, 2 * math.pi, 48)], dtype=np.int32)
        cv2.polylines(img, [cpts], True, white, 2, cv2.LINE_AA)

    # 3PT lines & arc
    cv2.line(img, _proj(H, 94, 3), _proj(H, 80, 3), white, 2, cv2.LINE_AA)
    cv2.line(img, _proj(H, 94, 47), _proj(H, 80, 47), white, 2, cv2.LINE_AA)
    max_ang = math.asin((25.0 - 3.0) / 23.75)
    arc_pts = np.array(
        [_proj(H, 88.75 - 23.75 * math.cos(a), 25.0 + 23.75 * math.sin(a)) for a in np.linspace(-max_ang, max_ang, 40)],
        dtype=np.int32,
    )
    cv2.polylines(img, [arc_pts], False, white, 2, cv2.LINE_AA)

    # Basket hoop projection & stanchion
    hx, hy = _proj(H, 88.75, 25.0)
    cv2.line(img, (hx + 22, hy - 5), (hx + 22, hy - 110), (70, 70, 80), 6, cv2.LINE_AA)
    cv2.rectangle(img, (hx + 8, hy - 115), (hx + 22, hy - 78), (235, 235, 240), 2)
    cv2.ellipse(img, (hx, hy - 86), (11, 5), 0, 0, 360, (25, 110, 245), 2, cv2.LINE_AA)
    return img


def _draw_player_figure(
    img: np.ndarray,
    foot_px: tuple[int, int],
    jersey_bgr: tuple[int, int, int],
    shorts_bgr: tuple[int, int, int],
    jersey_num: str,
    scale_depth: float,
    phase: float = 0.0,
) -> tuple[float, float, float, float]:
    """Draw a shaded athletic human basketball player silhouette anchored at foot_px. Returns exact bbox."""
    fx, fy = foot_px
    h = int(round(135 * scale_depth))
    w = int(round(44 * scale_depth))
    skin = (128, 162, 202)
    skin_dark = (98, 128, 165)
    j_light = tuple(min(255, int(c * 1.15)) for c in jersey_bgr)
    j_dark = tuple(max(0, int(c * 0.72)) for c in jersey_bgr)

    # Floor contact shadow
    cv2.ellipse(img, (fx, fy), (int(w * 0.48), max(4, int(h * 0.055))), 0, 0, 360, (72, 96, 118), -1, cv2.LINE_AA)

    stride = int(round(math.sin(phase) * w * 0.14))
    ankle_y = fy - int(h * 0.05)
    knee_y = fy - int(h * 0.28)
    hip_y = fy - int(h * 0.47)
    sh_y = fy - int(h * 0.79)
    neck_y = fy - int(h * 0.84)
    head_r = max(7, int(h * 0.088))
    head_cy = neck_y - head_r + 1

    # Legs (calves & thighs with slight athletic stance)
    leg_t = max(4, int(w * 0.17))
    lx_foot, rx_foot = fx - int(w * 0.20) + stride, fx + int(w * 0.20) - stride
    lx_knee, rx_knee = fx - int(w * 0.18) + stride // 2, fx + int(w * 0.18) - stride // 2
    cv2.line(img, (lx_foot, ankle_y), (lx_knee, knee_y), skin_dark, leg_t, cv2.LINE_AA)
    cv2.line(img, (lx_knee, knee_y), (fx - int(w * 0.15), hip_y), skin, leg_t + 2, cv2.LINE_AA)
    cv2.line(img, (rx_foot, ankle_y), (rx_knee, knee_y), skin_dark, leg_t, cv2.LINE_AA)
    cv2.line(img, (rx_knee, knee_y), (fx + int(w * 0.15), hip_y), skin, leg_t + 2, cv2.LINE_AA)

    # Socks & sneakers
    cv2.line(img, (lx_foot, fy - 3), (lx_foot, fy - int(h * 0.11)), (242, 244, 248), max(3, leg_t - 1), cv2.LINE_AA)
    cv2.line(img, (rx_foot, fy - 3), (rx_foot, fy - int(h * 0.11)), (242, 244, 248), max(3, leg_t - 1), cv2.LINE_AA)
    cv2.ellipse(img, (lx_foot + 3, fy - 3), (int(w * 0.17), max(3, int(h * 0.03))), 0, 0, 360, (245, 245, 250), -1, cv2.LINE_AA)
    cv2.ellipse(img, (rx_foot + 3, fy - 3), (int(w * 0.17), max(3, int(h * 0.03))), 0, 0, 360, (245, 245, 250), -1, cv2.LINE_AA)

    # Athletic shorts (two legs trapezoid)
    shorts_poly = np.array([
        [fx - int(w * 0.34), hip_y - 2],
        [fx + int(w * 0.34), hip_y - 2],
        [rx_knee + int(w * 0.16), knee_y + 3],
        [fx + 2, knee_y - 2],
        [fx - 2, knee_y - 2],
        [lx_knee - int(w * 0.16), knee_y + 3],
    ], dtype=np.int32)
    cv2.fillPoly(img, [shorts_poly], shorts_bgr, cv2.LINE_AA)

    # Back arms & forearms
    arm_t = max(4, int(w * 0.15))
    cv2.line(img, (fx - int(w * 0.36), sh_y + 4), (fx - int(w * 0.52), int((sh_y + hip_y) / 2)), skin, arm_t, cv2.LINE_AA)
    cv2.line(img, (fx - int(w * 0.52), int((sh_y + hip_y) / 2)), (fx - int(w * 0.42), hip_y + 4), skin_dark, max(3, arm_t - 1), cv2.LINE_AA)
    cv2.line(img, (fx + int(w * 0.36), sh_y + 4), (fx + int(w * 0.52), int((sh_y + hip_y) / 2)), skin, arm_t, cv2.LINE_AA)
    cv2.line(img, (fx + int(w * 0.52), int((sh_y + hip_y) / 2)), (fx + int(w * 0.44), hip_y + 2), skin_dark, max(3, arm_t - 1), cv2.LINE_AA)

    # Tapered jersey torso with left/right shading
    torso_poly = np.array([
        [fx - int(w * 0.40), sh_y],
        [fx + int(w * 0.40), sh_y],
        [fx + int(w * 0.33), hip_y + 2],
        [fx - int(w * 0.33), hip_y + 2],
    ], dtype=np.int32)
    cv2.fillPoly(img, [torso_poly], jersey_bgr, cv2.LINE_AA)
    # Left highlight & right shadow strip for 3D depth
    cv2.line(img, (fx - int(w * 0.25), sh_y + 3), (fx - int(w * 0.22), hip_y), j_light, max(2, int(w * 0.12)), cv2.LINE_AA)
    cv2.line(img, (fx + int(w * 0.27), sh_y + 3), (fx + int(w * 0.24), hip_y), j_dark, max(2, int(w * 0.10)), cv2.LINE_AA)

    # Neck & shaded head + hair
    cv2.rectangle(img, (fx - int(w * 0.12), neck_y - 2), (fx + int(w * 0.12), sh_y + 3), skin_dark, -1)
    cv2.circle(img, (fx, head_cy), head_r, skin, -1, cv2.LINE_AA)
    cv2.ellipse(img, (fx, head_cy - int(head_r * 0.32)), (head_r, int(head_r * 0.68)), 0, 180, 360, (32, 28, 26), -1, cv2.LINE_AA)

    # Crisp jersey number on chest
    font_s = max(0.42, 0.56 * scale_depth)
    (tw, th), _ = cv2.getTextSize(jersey_num, cv2.FONT_HERSHEY_SIMPLEX, font_s, 2)
    cv2.putText(img, jersey_num, (fx - tw // 2, int((sh_y + hip_y) / 2 + th / 2)), cv2.FONT_HERSHEY_SIMPLEX, font_s, (250, 250, 252), 2, cv2.LINE_AA)

    return (float(fx - w * 0.58), float(head_cy - head_r), float(fx + w * 0.58), float(fy))


def _lerp_waypoints(waypoints: list[tuple[float, float, float]], t: float) -> tuple[float, float]:
    if t <= waypoints[0][0]:
        return (waypoints[0][1], waypoints[0][2])
    if t >= waypoints[-1][0]:
        return (waypoints[-1][1], waypoints[-1][2])
    for i in range(len(waypoints) - 1):
        t0, x0, y0 = waypoints[i]
        t1, x1, y1 = waypoints[i + 1]
        if t0 <= t <= t1:
            a = (t - t0) / max(1e-6, t1 - t0)
            return (x0 * (1 - a) + x1 * a, y0 * (1 - a) + y1 * a)
    return (waypoints[-1][1], waypoints[-1][2])


def generate_demo_video(output_mp4: Path, ground_truth_json: Path | None = None, duration: float = 6.0, fps: float = 20.0) -> dict[str, Any]:
    """Generate a realistic 6s Horns High Pick-and-Roll basketball clip in H.264 MP4."""
    width, height = 1280, 720
    H, landmarks = _court_to_image_homography(width, height)
    bg = _draw_court_background(width, height, H)

    # 5 Blue Offensive players (Horns -> High P&R -> Roll + Kick-Out Corner 3) + 5 Red Defenders (Man-to-Man + Drop + Low Man Help)
    blue_jersey, blue_shorts = (210, 90, 28), (170, 68, 20)   # BGR blue
    red_jersey, red_shorts = (42, 42, 215), (30, 30, 175)      # BGR red

    actors = [
        # Offense (DEN Blue) — Authentic NBA Horns High P&R spacing (Short Roll + Dunker Spot + Corners)
        {"id": "O1", "name": "Jamal Murray", "num": "27", "side": "offense", "jersey": blue_jersey, "shorts": blue_shorts,
         "wps": [(0.0, 62.5, 25.0), (1.6, 66.5, 22.0), (2.9, 73.5, 14.5), (4.5, 79.5, 13.5), (6.0, 80.5, 14.0)]},
        {"id": "O2", "name": "Nikola Jokic", "num": "15", "side": "offense", "jersey": blue_jersey, "shorts": blue_shorts,
         "wps": [(0.0, 74.5, 17.5), (1.6, 70.5, 20.0), (2.6, 71.0, 20.5), (4.6, 80.0, 24.5), (6.0, 82.0, 25.5)]},
        {"id": "O3", "name": "Aaron Gordon", "num": "32", "side": "offense", "jersey": blue_jersey, "shorts": blue_shorts,
         "wps": [(0.0, 75.0, 33.0), (2.2, 79.5, 35.5), (4.2, 86.5, 34.5), (6.0, 88.0, 34.0)]},
        {"id": "O4", "name": "Michael Porter Jr.", "num": "1", "side": "offense", "jersey": blue_jersey, "shorts": blue_shorts,
         "wps": [(0.0, 89.0, 4.0), (3.0, 89.5, 3.8), (6.0, 89.5, 3.8)]},
        {"id": "O5", "name": "Christian Braun", "num": "0", "side": "offense", "jersey": blue_jersey, "shorts": blue_shorts,
         "wps": [(0.0, 88.0, 46.0), (3.0, 88.0, 46.0), (6.0, 87.5, 45.5)]},
        # Defense (LAL Red) — Man-to-Man + Over + Drop Coverage + Low Man Tag
        {"id": "D1", "name": "D'Angelo Russell", "num": "1", "side": "defense", "jersey": red_jersey, "shorts": red_shorts,
         "wps": [(0.0, 67.5, 25.5), (1.6, 68.5, 24.5), (2.9, 71.5, 17.5), (4.5, 76.5, 16.5), (6.0, 77.5, 17.0)]},
        {"id": "D2", "name": "Anthony Davis", "num": "3", "side": "defense", "jersey": red_jersey, "shorts": red_shorts,
         "wps": [(0.0, 78.0, 19.0), (1.8, 79.0, 20.0), (3.2, 82.5, 20.5), (4.8, 85.0, 20.5), (6.0, 85.5, 20.5)]},
        {"id": "D3", "name": "LeBron James", "num": "23", "side": "defense", "jersey": red_jersey, "shorts": red_shorts,
         "wps": [(0.0, 79.0, 32.5), (2.4, 81.5, 31.0), (4.4, 84.0, 28.5), (6.0, 85.0, 28.0)]},
        {"id": "D4", "name": "Austin Reaves", "num": "15", "side": "defense", "jersey": red_jersey, "shorts": red_shorts,
         "wps": [(0.0, 85.5, 8.5), (3.0, 84.5, 10.5), (6.0, 87.0, 6.5)]},
        {"id": "D5", "name": "Rui Hachimura", "num": "28", "side": "defense", "jersey": red_jersey, "shorts": red_shorts,
         "wps": [(0.0, 85.0, 42.5), (3.0, 83.0, 40.5), (5.0, 84.0, 40.5), (6.0, 85.5, 43.0)]},
    ]

    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    n_frames = int(round(duration * fps))
    gt_frames: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory() as tmpdir:
        raw_mp4 = Path(tmpdir) / "raw.mp4"
        writer = cv2.VideoWriter(str(raw_mp4), cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height))

        for fi in range(n_frames):
            ts = round(fi / fps, 4)
            frame = bg.copy()
            # Sort back-to-front by court y (depth order)
            positions = []
            for a in actors:
                cx, cy = _lerp_waypoints(a["wps"], ts)
                positions.append((cy, a, cx, cy))
            positions.sort(key=lambda item: item[0])

            gt_players = []
            pos_by_id: dict[str, tuple[float, float]] = {}
            for _y_order, a, cx, cy in positions:
                pos_by_id[a["id"]] = (cx, cy)
                fpx = _proj(H, cx, cy)
                depth_scale = 0.78 + 0.40 * (cy / 50.0)
                bbox = _draw_player_figure(frame, fpx, a["jersey"], a["shorts"], a["num"], depth_scale, phase=ts * 6.0 + hash(a["id"]) % 5)
                gt_players.append({"id": a["id"], "name": a["name"], "num": a["num"], "side": a["side"], "court_x": round(cx, 3), "court_y": round(cy, 3), "bbox": [round(v, 1) for v in bbox]})

            # Basketball trajectory: held by O1 (0..4.2s) -> pass to O4 corner (4.2..4.9s) -> shot toward hoop (5.1..5.9s)
            if ts < 4.2:
                bx, by = pos_by_id["O1"]
                bpx = _proj(H, bx + 1.0, by)
                b_py = bpx[1] - int(35 + 16 * abs(math.sin(ts * 8.0)))
                cv2.circle(frame, (bpx[0], b_py), 10, (18, 120, 245), -1, cv2.LINE_AA)
                cv2.circle(frame, (bpx[0], b_py), 10, (20, 40, 80), 1, cv2.LINE_AA)
            elif ts < 5.0:
                alpha = (ts - 4.2) / 0.8
                p0, p1 = pos_by_id["O1"], pos_by_id["O4"]
                bx, by = p0[0] * (1 - alpha) + p1[0] * alpha, p0[1] * (1 - alpha) + p1[1] * alpha
                bpx = _proj(H, bx, by)
                arc = int(55 * math.sin(alpha * math.pi))
                cv2.circle(frame, (bpx[0], bpx[1] - 42 - arc), 10, (18, 120, 245), -1, cv2.LINE_AA)
            else:
                alpha = min(1.0, (ts - 5.0) / 0.9)
                p0, p1 = pos_by_id["O4"], (88.75, 25.0)
                bx, by = p0[0] * (1 - alpha) + p1[0] * alpha, p0[1] * (1 - alpha) + p1[1] * alpha
                bpx = _proj(H, bx, by)
                arc = int(95 * math.sin(alpha * math.pi))
                cv2.circle(frame, (bpx[0], bpx[1] - 65 - arc), 10, (18, 120, 245), -1, cv2.LINE_AA)

            # Broadcast scoreboard HUD top-left
            cv2.rectangle(frame, (24, 18), (370, 54), (18, 22, 32), -1)
            cv2.putText(frame, f"DEN 98 - LAL 96  |  Q4  01:{max(0, 20 - int(ts)):02d}", (36, 42), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (245, 248, 252), 2, cv2.LINE_AA)

            writer.write(frame)
            gt_frames.append({"frame": fi, "timestamp": ts, "players": gt_players})
        writer.release()

        subprocess.run(
            [
                "ffmpeg", "-y", "-i", str(raw_mp4),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                str(output_mp4),
            ],
            check=True,
            capture_output=True,
        )

    gt = {
        "video": str(output_mp4),
        "width": width,
        "height": height,
        "fps": fps,
        "duration": duration,
        "calibration_landmarks": landmarks,
        "homography_img_to_court": np.linalg.inv(H).tolist(),
        "expected_alignment": "Horns",
        "expected_defense": "Man-to-Man",
        "frames": gt_frames,
    }
    if ground_truth_json:
        ground_truth_json.parent.mkdir(parents=True, exist_ok=True)
        ground_truth_json.write_text(json.dumps(gt, indent=2), encoding="utf-8")
    return gt


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    out_mp4 = root / "data" / "demo_horns_pnr.mp4"
    out_gt = root / "data" / "demo_horns_pnr_gt.json"
    info = generate_demo_video(out_mp4, out_gt)
    print(f"Generated demo basketball video: {out_mp4} ({info['duration']}s, {info['width']}x{info['height']} @ {info['fps']}fps)")
