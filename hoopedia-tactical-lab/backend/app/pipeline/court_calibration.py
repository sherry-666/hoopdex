"""Stage 4: NBA / FIBA court coordinate system, manual & automatic Homography calibration,
reprojection error metrics, wireframe back-projection, and dynamic camera motion compensation.
"""
from __future__ import annotations

import json
import math
import platform
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from app.config import get_settings


# Standard NBA court: x in [0, 94] ft, y in [0, 50] ft (origin = top-left baseline/sideline corner)
# FIBA court: 28m x 15m -> 91.8635 ft x 49.2126 ft
COURT_SPECS: dict[str, dict[str, float]] = {
    "NBA": {
        "length": 94.0,
        "width": 50.0,
        "hoop_offset": 5.25,
        "paint_length": 19.0,
        "paint_width": 16.0,
        "ft_circle_radius": 6.0,
        "center_circle_radius": 6.0,
        "three_arc_radius": 23.75,
        "corner_three_y": 3.0,
        "corner_three_x": 14.0,
        "ra_radius": 4.0,
    },
    "FIBA": {
        "length": 91.86,
        "width": 49.21,
        "hoop_offset": 5.17,
        "paint_length": 19.03,
        "paint_width": 16.08,
        "ft_circle_radius": 5.91,
        "center_circle_radius": 5.91,
        "three_arc_radius": 22.15,
        "corner_three_y": 2.95,
        "corner_three_x": 9.81,
        "ra_radius": 4.10,
    },
}


def get_court_landmarks(standard: str = "NBA") -> list[dict[str, Any]]:
    """Return canonical selectable court ground landmarks with world (x, y) in feet."""
    s = COURT_SPECS.get(standard.upper(), COURT_SPECS["NBA"])
    L = s["length"]
    W = s["width"]
    mid_x = L / 2.0
    mid_y = W / 2.0
    pl = s["paint_length"]
    py_top = mid_y - s["paint_width"] / 2.0
    py_bot = mid_y + s["paint_width"] / 2.0
    c3x = s["corner_three_x"]
    c3y = s["corner_three_y"]
    hoop = s["hoop_offset"]
    ccr = s["center_circle_radius"]

    return [
        # Outer corners & half-court intersections
        {"id": "bl_top_left", "label_en": "Left Baseline Top Corner", "label_zh": "左底线-上边线角", "x": 0.0, "y": 0.0, "group": "boundary"},
        {"id": "bl_bot_left", "label_en": "Left Baseline Bottom Corner", "label_zh": "左底线-下边线角", "x": 0.0, "y": W, "group": "boundary"},
        {"id": "half_top", "label_en": "Half-Court Top Sideline", "label_zh": "中线-上边线交点", "x": mid_x, "y": 0.0, "group": "halfcourt"},
        {"id": "half_center", "label_en": "Center Court", "label_zh": "中圈圆心", "x": mid_x, "y": mid_y, "group": "halfcourt"},
        {"id": "half_circle_top", "label_en": "Center Circle Top", "label_zh": "中圈上顶点", "x": mid_x, "y": mid_y - ccr, "group": "halfcourt"},
        {"id": "half_circle_bot", "label_en": "Center Circle Bottom", "label_zh": "中圈下顶点", "x": mid_x, "y": mid_y + ccr, "group": "halfcourt"},
        {"id": "half_bot", "label_en": "Half-Court Bottom Sideline", "label_zh": "中线-下边线交点", "x": mid_x, "y": W, "group": "halfcourt"},
        {"id": "bl_top_right", "label_en": "Right Baseline Top Corner", "label_zh": "右底线-上边线角", "x": L, "y": 0.0, "group": "boundary"},
        {"id": "bl_bot_right", "label_en": "Right Baseline Bottom Corner", "label_zh": "右底线-下边线角", "x": L, "y": W, "group": "boundary"},
        # Left paint & free-throw & 3pt
        {"id": "lp_bl_top", "label_en": "Left Paint Baseline Top", "label_zh": "左禁区底线上角", "x": 0.0, "y": py_top, "group": "left_paint"},
        {"id": "lp_bl_bot", "label_en": "Left Paint Baseline Bottom", "label_zh": "左禁区底线下角", "x": 0.0, "y": py_bot, "group": "left_paint"},
        {"id": "lp_ft_top", "label_en": "Left Elbow Top (FT Line)", "label_zh": "左肘区上端点(罚球线)", "x": pl, "y": py_top, "group": "left_paint"},
        {"id": "lp_ft_mid", "label_en": "Left Nail (FT Center)", "label_zh": "左罚球线中点(钉子位)", "x": pl, "y": mid_y, "group": "left_paint"},
        {"id": "lp_ft_bot", "label_en": "Left Elbow Bottom (FT Line)", "label_zh": "左肘区下端点(罚球线)", "x": pl, "y": py_bot, "group": "left_paint"},
        {"id": "l_hoop_proj", "label_en": "Left Hoop Ground Projection", "label_zh": "左篮筐地面投影", "x": hoop, "y": mid_y, "group": "left_paint"},
        {"id": "l3_top_break", "label_en": "Left 3PT Top Break", "label_zh": "左三分线上侧连接点", "x": c3x, "y": c3y, "group": "left_three"},
        {"id": "l3_bot_break", "label_en": "Left 3PT Bottom Break", "label_zh": "左三分线下侧连接点", "x": c3x, "y": W - c3y, "group": "left_three"},
        {"id": "l3_top_key", "label_en": "Left 3PT Top of Key", "label_zh": "左弧顶三分线", "x": hoop + s["three_arc_radius"], "y": mid_y, "group": "left_three"},
        # Right paint & free-throw & 3pt
        {"id": "rp_bl_top", "label_en": "Right Paint Baseline Top", "label_zh": "右禁区底线上角", "x": L, "y": py_top, "group": "right_paint"},
        {"id": "rp_bl_bot", "label_en": "Right Paint Baseline Bottom", "label_zh": "右禁区底线下角", "x": L, "y": py_bot, "group": "right_paint"},
        {"id": "rp_ft_top", "label_en": "Right Elbow Top (FT Line)", "label_zh": "右肘区上端点(罚球线)", "x": L - pl, "y": py_top, "group": "right_paint"},
        {"id": "rp_ft_mid", "label_en": "Right Nail (FT Center)", "label_zh": "右罚球线中点(钉子位)", "x": L - pl, "y": mid_y, "group": "right_paint"},
        {"id": "rp_ft_bot", "label_en": "Right Elbow Bottom (FT Line)", "label_zh": "右肘区下端点(罚球线)", "x": L - pl, "y": py_bot, "group": "right_paint"},
        {"id": "r_hoop_proj", "label_en": "Right Hoop Ground Projection", "label_zh": "右篮筐地面投影", "x": L - hoop, "y": mid_y, "group": "right_paint"},
        {"id": "r3_top_break", "label_en": "Right 3PT Top Break", "label_zh": "右三分线上侧连接点", "x": L - c3x, "y": c3y, "group": "right_three"},
        {"id": "r3_bot_break", "label_en": "Right 3PT Bottom Break", "label_zh": "右三分线下侧连接点", "x": L - c3x, "y": W - c3y, "group": "right_three"},
        {"id": "r3_top_key", "label_en": "Right 3PT Top of Key", "label_zh": "右弧顶三分线", "x": L - hoop - s["three_arc_radius"], "y": mid_y, "group": "right_three"},
    ]


def get_court_wireframe_polylines(standard: str = "NBA") -> list[list[list[float]]]:
    """Return court wireframe polylines in world feet coordinates for back-projection onto video."""
    s = COURT_SPECS.get(standard.upper(), COURT_SPECS["NBA"])
    L, W = s["length"], s["width"]
    mid_x, mid_y = L / 2.0, W / 2.0
    pl = s["paint_length"]
    py_top = mid_y - s["paint_width"] / 2.0
    py_bot = mid_y + s["paint_width"] / 2.0
    c3x, c3y = s["corner_three_x"], s["corner_three_y"]
    hoop = s["hoop_offset"]
    r3 = s["three_arc_radius"]
    ccr = s["center_circle_radius"]

    lines: list[list[list[float]]] = [
        # Outer boundary
        [[0.0, 0.0], [L, 0.0], [L, W], [0.0, W], [0.0, 0.0]],
        # Half court line
        [[mid_x, 0.0], [mid_x, W]],
        # Left paint
        [[0.0, py_top], [pl, py_top], [pl, py_bot], [0.0, py_bot]],
        # Right paint
        [[L, py_top], [L - pl, py_top], [L - pl, py_bot], [L, py_bot]],
        # Left corner 3pt straight lines
        [[0.0, c3y], [c3x, c3y]],
        [[0.0, W - c3y], [c3x, W - c3y]],
        # Right corner 3pt straight lines
        [[L, c3y], [L - c3x, c3y]],
        [[L, W - c3y], [L - c3x, W - c3y]],
    ]

    # Center circle
    angles = np.linspace(0, 2 * math.pi, 37)
    lines.append([[round(mid_x + ccr * math.cos(a), 3), round(mid_y + ccr * math.sin(a), 3)] for a in angles])

    # Left & right FT circles
    for cx in (pl, L - pl):
        lines.append([[round(cx + ccr * math.cos(a), 3), round(mid_y + ccr * math.sin(a), 3)] for a in angles])

    # Left 3PT arc
    max_ang = math.asin(min(0.999, (mid_y - c3y) / r3))
    arc_angles = np.linspace(-max_ang, max_ang, 35)
    lines.append([[round(hoop + r3 * math.cos(a), 3), round(mid_y + r3 * math.sin(a), 3)] for a in arc_angles])
    # Right 3PT arc
    lines.append([[round(L - hoop - r3 * math.cos(a), 3), round(mid_y + r3 * math.sin(a), 3)] for a in arc_angles])

    return lines


def _are_points_collinear(pts: np.ndarray, tol: float = 1e-3) -> bool:
    """Check whether all 2D points are nearly collinear (degenerate for Homography)."""
    if len(pts) < 3:
        return True
    centered = pts - pts.mean(axis=0)
    _, svals, _ = np.linalg.svd(centered, full_matrices=False)
    if svals[0] < 1e-6:
        return True
    return bool((svals[1] / svals[0]) < tol)


@dataclass
class HomographyResult:
    H: np.ndarray  # 3x3 image -> court (ft)
    reprojection_error_px: float
    reprojection_error_ft: float
    visible_polygon_court: list[list[float]]
    backprojected_wireframe: list[list[list[float]]]
    confidence: float
    is_valid: bool
    method_version: str = "manual-homography-v1"
    image_points: list[list[float]] = field(default_factory=list)
    court_points: list[list[float]] = field(default_factory=list)
    landmark_ids: list[str] = field(default_factory=list)


def compute_homography(
    image_points: list[list[float]],
    court_points: list[list[float]],
    *,
    frame_width: int = 1280,
    frame_height: int = 720,
    court_standard: str = "NBA",
) -> HomographyResult:
    """Compute image->court Homography with strict degeneracy validation and reprojection error."""
    if len(image_points) < 4 or len(court_points) < 4 or len(image_points) != len(court_points):
        raise ValueError("At least 4 matching non-collinear point pairs are required.")

    src = np.asarray(image_points, dtype=np.float64)
    dst = np.asarray(court_points, dtype=np.float64)

    if _are_points_collinear(src) or _are_points_collinear(dst):
        raise ValueError("Selected calibration points are collinear or degenerate. Spread points across the court.")

    method = cv2.RANSAC if len(src) >= 5 else 0
    H, _mask = cv2.findHomography(src, dst, method=method, ransacReprojThreshold=2.5)
    if H is None or not np.all(np.isfinite(H)):
        raise ValueError("Failed to compute a valid Homography matrix from these points.")

    try:
        H_inv = np.linalg.inv(H)
    except np.linalg.LinAlgError as exc:
        raise ValueError("Computed Homography matrix is singular.") from exc

    # Reprojection error in court feet (image -> court)
    proj_court = cv2.perspectiveTransform(src.reshape(-1, 1, 2), H).reshape(-1, 2)
    err_ft = float(np.mean(np.linalg.norm(proj_court - dst, axis=1)))

    # Reprojection error in pixels (court -> image)
    proj_px = cv2.perspectiveTransform(dst.reshape(-1, 1, 2), H_inv).reshape(-1, 2)
    err_px = float(np.mean(np.linalg.norm(proj_px - src, axis=1)))

    # Sanity check: matrix condition & reprojection bounds
    is_valid = bool(err_ft < 6.0 and err_px < max(frame_width, frame_height) * 0.08)
    confidence = round(max(0.0, min(1.0, math.exp(-err_ft / 3.0) * (0.95 if len(src) >= 6 else 0.88))), 4)

    # Visible court polygon (clip image corners projected onto court)
    spec = COURT_SPECS.get(court_standard.upper(), COURT_SPECS["NBA"])
    img_corners = np.array(
        [[0, 0], [frame_width, 0], [frame_width, frame_height], [0, frame_height]],
        dtype=np.float64,
    ).reshape(-1, 1, 2)
    vis_pts = cv2.perspectiveTransform(img_corners, H).reshape(-1, 2)
    visible_polygon = [
        [
            round(float(np.clip(x, -10.0, spec["length"] + 10.0)), 2),
            round(float(np.clip(y, -10.0, spec["width"] + 10.0)), 2),
        ]
        for x, y in vis_pts
    ]

    # Back-project wireframe polylines onto video image for visual verification overlay
    wireframe_img = backproject_court_wireframe(H, court_standard=court_standard, frame_width=frame_width, frame_height=frame_height)

    return HomographyResult(
        H=H,
        reprojection_error_px=round(err_px, 3),
        reprojection_error_ft=round(err_ft, 3),
        visible_polygon_court=visible_polygon,
        backprojected_wireframe=wireframe_img,
        confidence=confidence,
        is_valid=is_valid,
    )


def backproject_court_wireframe(
    H_img_to_court: np.ndarray,
    *,
    court_standard: str = "NBA",
    frame_width: int = 1280,
    frame_height: int = 720,
) -> list[list[list[float]]]:
    """Project standard court wireframe lines into video pixel coordinates."""
    try:
        H_inv = np.linalg.inv(H_img_to_court)
    except np.linalg.LinAlgError:
        return []

    polylines_court = get_court_wireframe_polylines(court_standard)
    out: list[list[list[float]]] = []
    margin_x = frame_width * 0.5
    margin_y = frame_height * 0.5

    for line in polylines_court:
        pts = np.asarray(line, dtype=np.float64)
        # Densify straight lines for perspective accuracy
        dense: list[list[float]] = []
        for i in range(len(pts) - 1):
            for t in np.linspace(0.0, 1.0, 12, endpoint=(i == len(pts) - 2)):
                p = pts[i] * (1.0 - t) + pts[i + 1] * t
                dense.append([float(p[0]), float(p[1])])
        arr = np.asarray(dense, dtype=np.float64)
        hom = np.hstack([arr, np.ones((len(arr), 1))])
        proj = (H_inv @ hom.T).T
        # Filter points behind the camera (w <= 0)
        seg: list[list[float]] = []
        for xw, yw, w in proj:
            if w <= 1e-5:
                if len(seg) >= 2:
                    out.append(seg)
                seg = []
                continue
            px, py = xw / w, yw / w
            if -margin_x <= px <= frame_width + margin_x and -margin_y <= py <= frame_height + margin_y:
                seg.append([round(float(px), 2), round(float(py), 2)])
            else:
                if len(seg) >= 2:
                    out.append(seg)
                seg = []
        if len(seg) >= 2:
            out.append(seg)
    return out


def project_point_to_court(H: np.ndarray, px: float, py: float) -> tuple[float, float] | None:
    """Transform a single pixel ground point (foot contact) into court feet coordinates."""
    vec = H @ np.array([px, py, 1.0], dtype=np.float64)
    if abs(vec[2]) < 1e-6:
        return None
    cx, cy = float(vec[0] / vec[2]), float(vec[1] / vec[2])
    if not (math.isfinite(cx) and math.isfinite(cy)):
        return None
    # Reject wildly extrapolated garbage points far outside the arena floor
    if cx < -15.0 or cx > 109.0 or cy < -15.0 or cy > 65.0:
        return None
    return (round(cx, 3), round(cy, 3))


def standardize_offense_right(
    cx: float,
    cy: float,
    offensive_direction: str,
    court_standard: str = "NBA",
) -> tuple[float, float]:
    """Normalize coordinates so offensive team always attacks the RIGHT basket (x -> length)."""
    spec = COURT_SPECS.get(court_standard.upper(), COURT_SPECS["NBA"])
    if offensive_direction == "left":
        return (round(spec["length"] - cx, 3), round(spec["width"] - cy, 3))
    return (round(cx, 3), round(cy, 3))


def propagate_homographies_with_camera_motion(
    frames: list[tuple[float, np.ndarray]],
    keyframe_homographies: list[tuple[float, np.ndarray]],
    *,
    scale_to_orig: float = 1.0,
) -> dict[float, tuple[np.ndarray, float]]:
    """Propagate keyframe Homographies across video frames using ORB + RANSAC camera motion compensation.

    Handles broadcast pan, tilt, zoom, and camera shake between keyframes.
    Masks out top/bottom broadcast HUD/scorebug strips so static ESPN/TNT/ABC graphics never pin camera motion to zero,
    and scales frame-to-frame translations back to original video pixel coordinates via `scale_to_orig`.
    Returns mapping: timestamp -> (H_t, confidence_decay).
    """
    if not frames or not keyframe_homographies:
        return {}

    keyframe_homographies = sorted(keyframe_homographies, key=lambda item: item[0])
    orb = cv2.ORB_create(nfeatures=800)
    bf = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)

    # Pre-index frame indices closest to each keyframe
    timestamps = [t for t, _ in frames]
    grays = [cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) for _, img in frames]

    # Map each keyframe to nearest sampled frame index
    kf_indices: list[tuple[int, np.ndarray]] = []
    for kt, H_k in keyframe_homographies:
        nearest = int(np.argmin([abs(t - kt) for t in timestamps]))
        kf_indices.append((nearest, H_k.astype(np.float64)))

    # Automatic Multi-Keyframe SIFT Anchor Expansion (Layer-1 Zero-Drift Guarantee):
    # When a clip spans >2.4s from any keyframe, directly match periodic frames (~every 1.8s)
    # against the nearest verified reference keyframe via projective SIFT+RANSAC (zero cumulative drift!),
    # so frame-to-frame ORB only bridges tiny <=0.9s gaps!
    if len(frames) >= 16 and kf_indices:
        orig_kfs = list(kf_indices)
        existing_kf_idx = {idx for idx, _ in kf_indices}
        anchor_step_s = 1.8
        # Build candidate anchor indices spaced ~1.8s apart across the possession
        cand_anchor_idxs: list[int] = []
        last_t = timestamps[0] - anchor_step_s
        for fi, ts in enumerate(timestamps):
            if ts - last_t >= anchor_step_s:
                cand_anchor_idxs.append(fi)
                last_t = ts
        if (len(frames) - 1) not in cand_anchor_idxs:
            cand_anchor_idxs.append(len(frames) - 1)

        sift_ext = cv2.SIFT_create(nfeatures=1200)
        flann_ext = cv2.FlannBasedMatcher(dict(algorithm=1, trees=5), dict(checks=40))
        ref_cache: dict[int, tuple[Any, Any]] = {}
        hf_s, wf_s = grays[0].shape[:2]
        hud_mask_s = np.zeros((hf_s, wf_s), dtype=np.uint8)
        hud_mask_s[int(hf_s * 0.08) : int(hf_s * 0.84), :] = 255
        S_up_a = np.diag([scale_to_orig, scale_to_orig, 1.0]).astype(np.float64)
        S_dn_a = np.diag([1.0 / max(1e-6, scale_to_orig), 1.0 / max(1e-6, scale_to_orig), 1.0]).astype(np.float64)

        for cand_i in cand_anchor_idxs:
            if any(abs(timestamps[cand_i] - timestamps[ei]) < 1.0 for ei in existing_kf_idx):
                continue
            # If cand_i already lies between two verified keyframes <= 4.5s apart (e.g. left-key -> right-key
            # full-court fast break), bidirectional step-by-step projective SIFT blending is strictly cleaner
            # than long-range direct SIFT extrapolation across low-overlap mid-court views.
            inside_tight_span = False
            sorted_orig = sorted(orig_kfs, key=lambda item: item[0])
            for ka_i, kb_i in zip(sorted_orig[:-1], sorted_orig[1:]):
                if ka_i[0] < cand_i < kb_i[0] and (timestamps[kb_i[0]] - timestamps[ka_i[0]]) <= 4.5:
                    inside_tight_span = True
                    break
            if inside_tight_span:
                continue
            ref_i, H_ref = min(orig_kfs, key=lambda item: abs(timestamps[cand_i] - timestamps[item[0]]))
            # Static-camera guard (gym tripod / fixed overhead / synthetic demo): if the active frame band
            # barely changed globally, keep exact `H_ref` rather than letting foreground players pull SIFT!
            active_diff = cv2.absdiff(grays[ref_i], grays[cand_i])[hud_mask_s > 0]
            if float(np.median(active_diff)) <= 2.0 and float(np.mean(active_diff < 8)) >= 0.78:
                kf_indices.append((cand_i, H_ref.copy()))
                existing_kf_idx.add(cand_i)
                continue
            if ref_i not in ref_cache:
                ref_cache[ref_i] = sift_ext.detectAndCompute(grays[ref_i], hud_mask_s)
            kp_r, des_r = ref_cache[ref_i]
            if des_r is None or len(kp_r) < 20:
                continue
            kp_c, des_c = sift_ext.detectAndCompute(grays[cand_i], hud_mask_s)
            if des_c is None or len(kp_c) < 20:
                continue
            try:
                raw_m = flann_ext.knnMatch(des_c, des_r, k=2)
            except cv2.error:
                continue
            good = [m for pair in raw_m if len(pair) == 2 for m, n in [pair] if m.distance < 0.72 * n.distance]
            if len(good) < 35:
                continue
            pts_c = np.float32([kp_c[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
            pts_r = np.float32([kp_r[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
            H_rel_s, inl = cv2.findHomography(pts_c, pts_r, cv2.RANSAC, 3.5)
            if H_rel_s is None or inl is None or not np.all(np.isfinite(H_rel_s)) or abs(H_rel_s[2, 2]) < 1e-8:
                continue
            H_rel_s /= H_rel_s[2, 2]
            n_inl = int(inl.sum())
            # Sanity-check scale, overlap shift & perspective stability so low-overlap extrapolation never corrupts H
            det_lin = float(np.linalg.det(H_rel_s[:2, :2]))
            c_v = H_rel_s @ np.array([wf_s * 0.5, hf_s * 0.5, 1.0], dtype=np.float64)
            shift_s = (
                math.hypot(float(c_v[0] / c_v[2]) - wf_s * 0.5, float(c_v[1] / c_v[2]) - hf_s * 0.5)
                if abs(c_v[2]) > 1e-6
                else 1e9
            )
            if n_inl >= 35 and (n_inl / float(len(good))) >= 0.55 and 0.82 <= det_lin <= 1.22 and shift_s <= wf_s * 0.25:
                H_rel_orig = S_up_a @ H_rel_s @ S_dn_a
                H_cand = H_ref @ H_rel_orig
                if abs(H_cand[2, 2]) > 1e-8 and np.all(np.isfinite(H_cand)):
                    H_cand /= H_cand[2, 2]
                    kf_indices.append((cand_i, H_cand))
                    existing_kf_idx.add(cand_i)

        kf_indices.sort(key=lambda item: item[0])

    # Propagate forward & backward with projective SIFT+RANSAC (exact for panning broadcast cameras!)
    # and smooth bidirectional blending between consecutive keyframes (ZERO midpoint hard-switch jumps!).
    result_H: list[np.ndarray | None] = [None] * len(frames)
    result_conf: list[float] = [0.0] * len(frames)

    S_up = np.diag([scale_to_orig, scale_to_orig, 1.0]).astype(np.float64)
    S_dn = np.diag([1.0 / max(1e-6, scale_to_orig), 1.0 / max(1e-6, scale_to_orig), 1.0]).astype(np.float64)

    hf0, wf0 = grays[0].shape[:2]
    hud_mask_step = np.zeros((hf0, wf0), dtype=np.uint8)
    hud_mask_step[int(hf0 * 0.08) : int(hf0 * 0.84), :] = 255

    sift_step = cv2.SIFT_create(nfeatures=900)
    flann_step = cv2.FlannBasedMatcher(dict(algorithm=1, trees=5), dict(checks=32))
    sift_cache: dict[int, tuple[Any, Any]] = {}

    def _get_sift(idx: int) -> tuple[Any, Any]:
        if idx not in sift_cache:
            sift_cache[idx] = sift_step.detectAndCompute(grays[idx], hud_mask_step)
        return sift_cache[idx]

    def _estimate_relative_H(idx_a: int, idx_b: int) -> tuple[np.ndarray | None, float]:
        """Estimate projective H mapping frame `idx_b` pixels -> frame `idx_a` pixels (orig coords)."""
        gray_a, gray_b = grays[idx_a], grays[idx_b]
        hf, wf = gray_a.shape[:2]
        # Static-camera short-circuit (avoids foreground players pulling H on fixed tripod/demo videos)
        active_diff = cv2.absdiff(gray_a, gray_b)[hud_mask_step > 0]
        if float(np.median(active_diff)) <= 1.5 and float(np.mean(active_diff < 6)) >= 0.82:
            return np.eye(3, dtype=np.float64), 1.0

        max_step_px = max(hf, wf) * 0.28  # Allows rapid NBA full-court fast-break whip-pans (~270px/0.1s)!

        # 1. Primary: Projective SIFT + FLANN + RANSAC Homography (exact 8-DOF broadcast pan/tilt/zoom!)
        kp_a, des_a = _get_sift(idx_a)
        kp_b, des_b = _get_sift(idx_b)
        if des_a is not None and des_b is not None and len(kp_a) >= 16 and len(kp_b) >= 16:
            try:
                raw_m = flann_step.knnMatch(des_b, des_a, k=2)
                good = [m for pair in raw_m if len(pair) == 2 for m, n in [pair] if m.distance < 0.74 * n.distance]
            except cv2.error:
                good = []
            if len(good) >= 16:
                pts_b = np.float32([kp_b[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
                pts_a = np.float32([kp_a[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
                H_rel_s, inl = cv2.findHomography(pts_b, pts_a, cv2.RANSAC, 3.5)
                if H_rel_s is not None and inl is not None and np.all(np.isfinite(H_rel_s)) and abs(H_rel_s[2, 2]) > 1e-8:
                    H_rel_s /= H_rel_s[2, 2]
                    n_inl = int(inl.sum())
                    ratio = n_inl / float(len(good))
                    det_lin = float(np.linalg.det(H_rel_s[:2, :2]))
                    c_vec = H_rel_s @ np.array([wf * 0.5, hf * 0.5, 1.0], dtype=np.float64)
                    shift_px = (
                        math.hypot(float(c_vec[0] / c_vec[2]) - wf * 0.5, float(c_vec[1] / c_vec[2]) - hf * 0.5)
                        if abs(c_vec[2]) > 1e-6
                        else 1e9
                    )
                    if n_inl >= 14 and ratio >= 0.38 and 0.78 <= det_lin <= 1.28 and shift_px <= max_step_px:
                        H_rel = S_up @ H_rel_s @ S_dn
                        H_rel /= H_rel[2, 2]
                        return H_rel, ratio

        # 2. Fallback: ORB + Partial Affine (for low-texture / synthetic courts)
        kp_oa, des_oa = orb.detectAndCompute(gray_a, hud_mask_step)
        kp_ob, des_ob = orb.detectAndCompute(gray_b, hud_mask_step)
        if des_oa is None or des_ob is None or len(kp_oa) < 14 or len(kp_ob) < 14:
            return None, 0.0
        matches = bf.match(des_oa, des_ob)
        if len(matches) < 12:
            return None, 0.0
        matches = sorted(matches, key=lambda m: m.distance)[:160]
        pts_oa = np.float32([kp_oa[m.queryIdx].pt for m in matches]).reshape(-1, 1, 2)
        pts_ob = np.float32([kp_ob[m.trainIdx].pt for m in matches]).reshape(-1, 1, 2)
        M_aff, inliers = cv2.estimateAffinePartial2D(pts_ob, pts_oa, method=cv2.RANSAC, ransacReprojThreshold=3.5)
        if M_aff is None or inliers is None:
            return None, 0.0
        inlier_ratio = float(inliers.sum()) / max(1, len(matches))
        scale_est = float(math.hypot(M_aff[0, 0], M_aff[0, 1]))
        shift_px = float(math.hypot(M_aff[0, 2], M_aff[1, 2]))
        if inlier_ratio < 0.28 or scale_est < 0.90 or scale_est > 1.10 or shift_px > max_step_px:
            return None, 0.0
        H_rel_small = np.vstack([M_aff, [0.0, 0.0, 1.0]]).astype(np.float64)
        H_rel = S_up @ H_rel_small @ S_dn
        return H_rel, inlier_ratio

    # Pre-compute sequential frame-to-frame projective steps once:
    # step_fwd[i] maps frame i -> frame i-1  (so H[i] = H[i-1] @ step_fwd[i])
    # step_bwd[i] maps frame i -> frame i+1  (so H[i] = H[i+1] @ step_bwd[i])
    n_f = len(frames)
    step_fwd: list[tuple[np.ndarray | None, float]] = [(None, 0.0)] * n_f
    step_bwd: list[tuple[np.ndarray | None, float]] = [(None, 0.0)] * n_f
    for i in range(1, n_f):
        H_f, r_f = _estimate_relative_H(i - 1, i)
        step_fwd[i] = (H_f, r_f)
        if H_f is not None:
            try:
                H_inv = np.linalg.inv(H_f)
                H_inv /= H_inv[2, 2]
                step_bwd[i - 1] = (H_inv, r_f)
            except np.linalg.LinAlgError:
                step_bwd[i - 1] = (None, 0.0)

    def _blend_homographies(H_a: np.ndarray, H_b: np.ndarray, w_b: float) -> np.ndarray:
        """Smoothly blend two image->court Homographies in 2D court world space via 4 interior floor anchors."""
        w_orig = wf0 * scale_to_orig
        h_orig = hf0 * scale_to_orig
        ref_px = np.array(
            [
                [w_orig * 0.22, h_orig * 0.36],
                [w_orig * 0.78, h_orig * 0.36],
                [w_orig * 0.78, h_orig * 0.72],
                [w_orig * 0.22, h_orig * 0.72],
            ],
            dtype=np.float32,
        )
        c_a: list[list[float]] = []
        c_b: list[list[float]] = []
        for px_r, py_r in ref_px:
            va = H_a @ np.array([px_r, py_r, 1.0], dtype=np.float64)
            vb = H_b @ np.array([px_r, py_r, 1.0], dtype=np.float64)
            if abs(va[2]) < 1e-6 or abs(vb[2]) < 1e-6:
                return H_a.copy() if w_b < 0.5 else H_b.copy()
            c_a.append([float(va[0] / va[2]), float(va[1] / va[2])])
            c_b.append([float(vb[0] / vb[2]), float(vb[1] / vb[2])])
        c_blend = (1.0 - w_b) * np.array(c_a, dtype=np.float32) + w_b * np.array(c_b, dtype=np.float32)
        try:
            H_out = cv2.getPerspectiveTransform(ref_px, c_blend).astype(np.float64)
            if np.all(np.isfinite(H_out)) and abs(H_out[2, 2]) > 1e-8:
                H_out /= H_out[2, 2]
                return H_out
        except cv2.error:
            pass
        return H_a.copy() if w_b < 0.5 else H_b.copy()

    # Exact keyframe anchors
    for kf_idx, H_kf in kf_indices:
        result_H[kf_idx] = H_kf.copy()
        result_conf[kf_idx] = 1.0

    # 1. Leading segment before first keyframe (backward propagation from kf_indices[0])
    first_kf, H_first = kf_indices[0]
    curr_H, curr_c = H_first.copy(), 1.0
    for i in range(first_kf - 1, -1, -1):
        H_rel, ratio = step_bwd[i]
        if H_rel is not None:
            curr_H = curr_H @ H_rel
            curr_H /= curr_H[2, 2]
            curr_c = max(0.35, curr_c * (0.985 + 0.015 * ratio))
        else:
            curr_c = max(0.30, curr_c * 0.96)
        result_H[i] = curr_H.copy()
        result_conf[i] = curr_c

    # 2. Trailing segment after last keyframe (forward propagation from kf_indices[-1])
    last_kf, H_last = kf_indices[-1]
    curr_H, curr_c = H_last.copy(), 1.0
    for i in range(last_kf + 1, n_f):
        H_rel, ratio = step_fwd[i]
        if H_rel is not None:
            curr_H = curr_H @ H_rel
            curr_H /= curr_H[2, 2]
            curr_c = max(0.35, curr_c * (0.985 + 0.015 * ratio))
        else:
            curr_c = max(0.30, curr_c * 0.96)
        result_H[i] = curr_H.copy()
        result_conf[i] = curr_c

    # 3. Every interior interval (kf_a, kf_b): propagate FULL forward & FULL backward, then smoothstep-blend!
    for k_pos in range(len(kf_indices) - 1):
        kf_a, H_a = kf_indices[k_pos]
        kf_b, H_b = kf_indices[k_pos + 1]
        span = kf_b - kf_a
        if span <= 1:
            continue
        fwd_H: dict[int, np.ndarray] = {kf_a: H_a.copy()}
        fwd_c: dict[int, float] = {kf_a: 1.0}
        cH, cc = H_a.copy(), 1.0
        for i in range(kf_a + 1, kf_b):
            H_rel, ratio = step_fwd[i]
            if H_rel is not None:
                cH = cH @ H_rel
                cH /= cH[2, 2]
                cc = max(0.35, cc * (0.988 + 0.012 * ratio))
            else:
                cc = max(0.30, cc * 0.96)
            fwd_H[i] = cH.copy()
            fwd_c[i] = cc

        bwd_H: dict[int, np.ndarray] = {kf_b: H_b.copy()}
        bwd_c: dict[int, float] = {kf_b: 1.0}
        cH, cc = H_b.copy(), 1.0
        for i in range(kf_b - 1, kf_a, -1):
            H_rel, ratio = step_bwd[i]
            if H_rel is not None:
                cH = cH @ H_rel
                cH /= cH[2, 2]
                cc = max(0.35, cc * (0.988 + 0.012 * ratio))
            else:
                cc = max(0.30, cc * 0.96)
            bwd_H[i] = cH.copy()
            bwd_c[i] = cc

        for i in range(kf_a + 1, kf_b):
            alpha = (i - kf_a) / float(span)
            # Smoothstep weight (zero derivative at both keyframes -> silky-smooth full-court pans!)
            w_smooth = alpha * alpha * (3.0 - 2.0 * alpha)
            # Confidence-weighted blend so if one direction lost tracking briefly, the stronger direction dominates
            wa = (1.0 - w_smooth) * fwd_c[i]
            wb = w_smooth * bwd_c[i]
            w_b_eff = wb / max(1e-6, wa + wb)
            result_H[i] = _blend_homographies(fwd_H[i], bwd_H[i], w_b_eff)
            result_conf[i] = max(fwd_c[i], bwd_c[i])

    # Fill any remaining uninitialized slots with nearest keyframe
    for i in range(n_f):
        if result_H[i] is None:
            nearest_kf = min(kf_indices, key=lambda x: abs(x[0] - i))
            result_H[i] = nearest_kf[1].copy()
            result_conf[i] = 0.45

    return {timestamps[i]: (result_H[i], round(result_conf[i], 4)) for i in range(n_f) if result_H[i] is not None}


def transfer_calibration_via_sift(
    ref_frame: np.ndarray,
    ref_H: np.ndarray,
    target_frame: np.ndarray,
    *,
    court_standard: str = "NBA",
    min_inliers: int = 25,
    min_inlier_ratio: float = 0.45,
) -> HomographyResult | None:
    """Transfer a verified same-arena broadcast Homography to another possession frame via HUD-masked SIFT + RANSAC.

    Ideal for multi-possession NBA/FIBA game reels shot from a fixed broadcast camera position:
    calibrate one left-half and one right-half reference keyframe, and automatically calibrate
    all remaining possessions in the same arena to sub-foot accuracy.
    """
    hf, wf = ref_frame.shape[:2]
    ht, wt = target_frame.shape[:2]
    if (hf, wf) != (ht, wt):
        target_resized = cv2.resize(target_frame, (wf, hf), interpolation=cv2.INTER_LINEAR)
        sx, sy = wf / float(wt), hf / float(ht)
    else:
        target_resized = target_frame
        sx, sy = 1.0, 1.0

    mask = np.zeros((hf, wf), dtype=np.uint8)
    mask[int(hf * 0.08) : int(hf * 0.84), :] = 255
    g_ref = cv2.cvtColor(ref_frame, cv2.COLOR_BGR2GRAY)
    g_tgt = cv2.cvtColor(target_resized, cv2.COLOR_BGR2GRAY)

    sift = cv2.SIFT_create(nfeatures=1500)
    kp1, des1 = sift.detectAndCompute(g_ref, mask)
    kp2, des2 = sift.detectAndCompute(g_tgt, mask)
    if des1 is None or des2 is None or len(kp1) < 20 or len(kp2) < 20:
        return None

    flann = cv2.FlannBasedMatcher(dict(algorithm=1, trees=5), dict(checks=50))
    raw_matches = flann.knnMatch(des2, des1, k=2)
    good = [m for pair in raw_matches if len(pair) == 2 for m, n in [pair] if m.distance < 0.72 * n.distance]
    if len(good) < min_inliers:
        return None

    pts_tgt = np.float32([kp2[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
    pts_ref = np.float32([kp1[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
    H_rel, inl = cv2.findHomography(pts_tgt, pts_ref, cv2.RANSAC, 3.5)
    if H_rel is None or inl is None or not np.all(np.isfinite(H_rel)):
        return None

    n_inl = int(inl.sum())
    ratio = float(n_inl) / max(1, len(good))
    if n_inl < min_inliers or ratio < min_inlier_ratio:
        return None

    S_scale = np.diag([sx, sy, 1.0]).astype(np.float64)
    H_tgt = ref_H.astype(np.float64) @ H_rel @ S_scale
    if abs(H_tgt[2, 2]) < 1e-8 or not np.all(np.isfinite(H_tgt)):
        return None
    H_tgt /= H_tgt[2, 2]

    # Measure reprojection consistency of inlier pairs in reference pixel space
    inl_mask = inl.ravel().astype(bool)
    proj_ref = cv2.perspectiveTransform(pts_tgt[inl_mask], H_rel).reshape(-1, 2)
    err_px = float(np.mean(np.linalg.norm(proj_ref - pts_ref[inl_mask].reshape(-1, 2), axis=1)))
    proj_crt_a = cv2.perspectiveTransform(pts_ref[inl_mask], ref_H).reshape(-1, 2)
    proj_crt_b = cv2.perspectiveTransform(pts_tgt[inl_mask], ref_H @ H_rel).reshape(-1, 2)
    err_ft = float(np.mean(np.linalg.norm(proj_crt_a - proj_crt_b, axis=1)))

    spec = COURT_SPECS.get(court_standard.upper(), COURT_SPECS["NBA"])
    img_corners = np.array([[0, 0], [wt, 0], [wt, ht], [0, ht]], dtype=np.float64).reshape(-1, 1, 2)
    vis_pts = cv2.perspectiveTransform(img_corners, H_tgt).reshape(-1, 2)
    visible_polygon = [
        [
            round(float(np.clip(x, -10.0, spec["length"] + 10.0)), 2),
            round(float(np.clip(y, -10.0, spec["width"] + 10.0)), 2),
        ]
        for x, y in vis_pts
    ]
    wireframe = backproject_court_wireframe(H_tgt, court_standard=court_standard, frame_width=wt, frame_height=ht)
    conf = round(min(0.94, 0.72 + 0.22 * ratio), 4)
    return HomographyResult(
        H=H_tgt,
        reprojection_error_px=round(err_px, 3),
        reprojection_error_ft=round(err_ft, 3),
        visible_polygon_court=visible_polygon,
        backprojected_wireframe=wireframe,
        confidence=conf,
        is_valid=bool(err_ft < 3.5),
        method_version="sift-ransac-arena-transfer-v1",
    )


def _pale_maple(roi: np.ndarray) -> np.ndarray | None:
    """Pink-tinted light hardwood straddles the HSV hue wraparound.

    Require a broad band of pale floor. A red jersey or a small patch of
    skin near the camera should not make a cutaway look like a wide shot.
    """
    pale = cv2.bitwise_or(cv2.inRange(roi, (0, 10, 145), (7, 90, 255)),
                          cv2.inRange(roi, (170, 10, 145), (179, 90, 255)))
    wide = np.count_nonzero(pale, axis=1) > .38 * roi.shape[1]
    return pale if np.count_nonzero(wide) > .10 * roi.shape[0] else None


def estimate_court_visibility_ratio(frame: np.ndarray) -> float:
    """Estimate fraction of active broadcast band showing court floor (hardwood or painted key)."""
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    h_img, w_img = frame.shape[:2]
    # Mask top broadcast bug (top 10%) and bottom scorebug strip (bottom 16%)
    y1, y2 = int(h_img * 0.14), int(h_img * 0.84)
    roi = hsv[y1:y2, :]
    if roi.size == 0:
        return 0.0
    wood_mask = cv2.inRange(roi, np.array([8, 20, 75]), np.array([34, 200, 248]))
    # Also recognize brightly painted NBA/FIBA keys inside the central floor band (yellow/blue/red/green)
    paint_mask = cv2.inRange(roi, np.array([15, 110, 120]), np.array([36, 255, 255]))
    floor_mask = cv2.bitwise_or(wood_mask, paint_mask)
    if np.count_nonzero(floor_mask) < .17 * floor_mask.size:
        pale = _pale_maple(roi)
        if pale is not None:
            floor_mask = cv2.bitwise_or(floor_mask, pale)
    floor_ratio = float(np.count_nonzero(floor_mask)) / max(1, floor_mask.size)
    return round(min(1.0, floor_ratio * 1.30), 4)


def get_default_court_keypoint_schema(standard: str = "NBA") -> dict[str, Any]:
    """Canonical landmark coordinate map used by RF-DETR Keypoint ONNX calibration.

    Keys match canonical court landmark IDs (`get_court_landmarks`) and Roboflow
    `basketball-court-detection-2` semantic keypoint names when loaded from a companion
    `rfdetr_court_keypoints.schema.json`.
    """
    lm_by_id = {lm["id"]: [float(lm["x"]), float(lm["y"])] for lm in get_court_landmarks(standard)}
    return {
        "court_standard": standard.upper(),
        "input_size": [560, 560],
        "confidence_threshold": 0.45,
        "landmarks": [
            {"index": idx, "id": lid, "court_xy_ft": xy}
            for idx, (lid, xy) in enumerate(lm_by_id.items())
        ],
    }


class CourtKeypointOnnxCalibrator:
    """Commercial-safe RF-DETR Keypoint (`Apache-2.0`) ONNX court landmark calibrator.

    Reads `models/rfdetr_court_keypoints.onnx` + companion `models/rfdetr_court_keypoints.schema.json`
    generated by `scripts/colab_train_court_keypoints.ipynb`, detects court landmarks in a single
    forward pass on CPU / CoreML / CUDA, and fits a RANSAC Homography against NBA or FIBA coordinates.
    """

    def __init__(self, model_path: Path, schema_path: Path | None = None, device: str = "auto") -> None:
        import onnxruntime as ort

        self.model_path = model_path
        avail = ort.get_available_providers()
        is_apple_silicon = platform.system() == "Darwin" and platform.machine() == "arm64"
        providers = ["CPUExecutionProvider"]
        if device in ("auto", "cuda") and "CUDAExecutionProvider" in avail:
            providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]
        elif (device == "mps" or (device == "auto" and is_apple_silicon)) and "CoreMLExecutionProvider" in avail:
            providers = ["CoreMLExecutionProvider", "CPUExecutionProvider"]

        self.session = ort.InferenceSession(str(model_path), providers=providers)
        inp = self.session.get_inputs()[0]
        self.input_name = inp.name
        shape = inp.shape
        self.input_h = int(shape[2]) if len(shape) >= 4 and isinstance(shape[2], int) else 560
        self.input_w = int(shape[3]) if len(shape) >= 4 and isinstance(shape[3], int) else 560

        if schema_path and schema_path.exists():
            self.schema = json.loads(schema_path.read_text(encoding="utf-8"))
        else:
            self.schema = get_default_court_keypoint_schema("NBA")

        self.conf_threshold = float(self.schema.get("confidence_threshold", 0.45))

    def _preprocess(self, frame: np.ndarray) -> np.ndarray:
        resized = cv2.resize(frame, (self.input_w, self.input_h), interpolation=cv2.INTER_LINEAR)
        rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB).astype(np.float32) * (1.0 / 255.0)
        # ImageNet normalization used by RF-DETR DINOv2 backbone
        mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
        std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
        norm = (rgb - mean) / std
        return np.ascontiguousarray(norm.transpose(2, 0, 1)[None, ...], dtype=np.float32)

    @staticmethod
    def _decode_keypoints(
        outputs: list[np.ndarray],
        frame_w: int,
        frame_h: int,
    ) -> list[tuple[int, float, float, float]]:
        """Decode (kp_index, px, py, conf) from either DETR keypoint tensors or heatmap tensors."""
        # Case 1: Direct (1, K, 3) or (K, 3) keypoint coordinates [x_norm_or_px, y_norm_or_px, conf]
        for arr in outputs:
            if arr.ndim == 3 and arr.shape[0] == 1 and arr.shape[2] == 3 and arr.shape[1] >= 4:
                kps = arr[0]
                is_norm = float(np.max(np.abs(kps[:, :2]))) <= 1.5
                return [
                    (
                        i,
                        float(kps[i, 0]) * (frame_w if is_norm else 1.0),
                        float(kps[i, 1]) * (frame_h if is_norm else 1.0),
                        float(kps[i, 2]),
                    )
                    for i in range(kps.shape[0])
                ]
        # Case 2: RF-DETR query outputs -> pick highest-scoring court query across (1, Q, K, 3) + (1, Q, C)
        kp_tensor = next((a for a in outputs if a.ndim == 4 and a.shape[0] == 1 and a.shape[-1] in (2, 3)), None)
        if kp_tensor is not None:
            q_scores = next((a for a in outputs if a.ndim in (2, 3) and a.shape[0] == 1 and a.shape[1] == kp_tensor.shape[1]), None)
            best_q = 0
            if q_scores is not None:
                sc_flat = q_scores[0].max(axis=-1) if q_scores.ndim == 3 else q_scores[0]
                best_q = int(np.argmax(sc_flat))
            kps = kp_tensor[0, best_q]
            is_norm = float(np.max(np.abs(kps[:, :2]))) <= 1.5
            out = []
            for i in range(kps.shape[0]):
                conf = float(kps[i, 2]) if kps.shape[1] >= 3 else 0.85
                out.append(
                    (
                        i,
                        float(kps[i, 0]) * (frame_w if is_norm else 1.0),
                        float(kps[i, 1]) * (frame_h if is_norm else 1.0),
                        conf,
                    )
                )
            return out
        # Case 3: Spatial heatmaps (1, K, H_hm, W_hm)
        hm = next((a for a in outputs if a.ndim == 4 and a.shape[0] == 1 and a.shape[2] >= 16 and a.shape[3] >= 16), None)
        if hm is not None:
            _, K, hm_h, hm_w = hm.shape
            out = []
            for i in range(K):
                plane = hm[0, i]
                flat_idx = int(np.argmax(plane))
                conf = float(plane.ravel()[flat_idx])
                gy, gx = divmod(flat_idx, hm_w)
                px = (gx + 0.5) * (frame_w / float(hm_w))
                py = (gy + 0.5) * (frame_h / float(hm_h))
                out.append((i, float(px), float(py), conf))
            return out
        return []

    def calibrate(self, frame: np.ndarray, *, court_standard: str = "NBA") -> HomographyResult | None:
        h_img, w_img = frame.shape[:2]
        blob = self._preprocess(frame)
        feed = {self.input_name: blob}
        # Support optional orig_target_sizes input if present in exported graph
        for inp in self.session.get_inputs()[1:]:
            if "size" in inp.name.lower():
                feed[inp.name] = np.array([[w_img, h_img]], dtype=np.int64)
        outputs = self.session.run(None, feed)
        decoded = self._decode_keypoints(outputs, w_img, h_img)
        if not decoded:
            return None

        src_spec = COURT_SPECS.get(str(self.schema.get("court_standard", "NBA")).upper(), COURT_SPECS["NBA"])
        dst_spec = COURT_SPECS.get(court_standard.upper(), COURT_SPECS["NBA"])
        sx = dst_spec["length"] / src_spec["length"]
        sy = dst_spec["width"] / src_spec["width"]

        lm_by_idx = {int(item["index"]): item for item in self.schema.get("landmarks", []) if "index" in item and "court_xy_ft" in item}
        img_pts: list[list[float]] = []
        crt_pts: list[list[float]] = []
        lm_ids: list[str] = []
        confs: list[float] = []

        for kp_idx, px, py, conf in decoded:
            if conf < self.conf_threshold:
                continue
            if not (0.0 <= px <= w_img and 0.0 <= py <= h_img):
                continue
            entry = lm_by_idx.get(kp_idx)
            if not entry:
                continue
            cx, cy = entry["court_xy_ft"]
            img_pts.append([round(px, 2), round(py, 2)])
            crt_pts.append([round(float(cx) * sx, 3), round(float(cy) * sy, 3)])
            lm_ids.append(str(entry.get("id", f"kp_{kp_idx}")))
            confs.append(conf)

        if len(img_pts) < 4:
            return None

        try:
            res = compute_homography(
                img_pts,
                crt_pts,
                frame_width=w_img,
                frame_height=h_img,
                court_standard=court_standard,
            )
        except ValueError:
            return None

        if not res.is_valid or res.reprojection_error_ft > 4.5:
            return None

        res.confidence = round(min(0.96, res.confidence * (0.6 + 0.4 * float(np.mean(confs)))), 4)
        res.method_version = "rfdetr-court-keypoints-onnx-v1"
        res.image_points = img_pts
        res.court_points = crt_pts
        res.landmark_ids = lm_ids
        return res


_COURT_KP_CALIBRATOR: CourtKeypointOnnxCalibrator | None = None
_COURT_KP_INIT_TRIED = False


def get_court_keypoint_calibrator() -> CourtKeypointOnnxCalibrator | None:
    global _COURT_KP_CALIBRATOR, _COURT_KP_INIT_TRIED
    if _COURT_KP_INIT_TRIED:
        return _COURT_KP_CALIBRATOR
    _COURT_KP_INIT_TRIED = True
    settings = get_settings()
    if settings.court_keypoint_model_path.exists():
        try:
            _COURT_KP_CALIBRATOR = CourtKeypointOnnxCalibrator(
                settings.court_keypoint_model_path,
                schema_path=settings.court_keypoint_schema_path,
                device=settings.cv_device,
            )
        except Exception:
            _COURT_KP_CALIBRATOR = None
    return _COURT_KP_CALIBRATOR


def _order_quad_tl_tr_br_bl(pts: np.ndarray) -> np.ndarray:
    pts = np.asarray(pts, dtype=np.float64).reshape(-1, 2)
    by_y = pts[np.argsort(pts[:, 1])]
    top2 = by_y[:2][np.argsort(by_y[:2, 0])]
    bot2 = by_y[2:][np.argsort(by_y[2:, 0])]
    return np.array([top2[0], top2[1], bot2[1], bot2[0]], dtype=np.float64)


def _line_intersection(l1: tuple[float, float, float, float], l2: tuple[float, float, float, float]) -> np.ndarray | None:
    """Intersect two lines given by OpenCV fitLine `(vx, vy, x0, y0)`."""
    vx1, vy1, x1, y1 = l1
    vx2, vy2, x2, y2 = l2
    det = vx1 * (-vy2) - vy1 * (-vx2)
    if abs(det) < 1e-6:
        return None
    dx, dy = x2 - x1, y2 - y1
    t = (dx * (-vy2) - dy * (-vx2)) / det
    return np.array([x1 + t * vx1, y1 + t * vy1], dtype=np.float64)


def _refine_quad_by_edge_lines(contour: np.ndarray, init_quad: np.ndarray) -> tuple[np.ndarray, float]:
    """Fit 4 robust Huber lines to contour boundary segments along the 4 edges of the painted key
    and intersect them so a player standing on one corner never clips the Homography corner!
    Returns `(refined_quad, edge_fit_quality)`.
    """
    pts = contour.reshape(-1, 2).astype(np.float64)
    edges = [(init_quad[i], init_quad[(i + 1) % 4]) for i in range(4)]
    fitted: list[tuple[float, float, float, float] | None] = []
    inlier_counts: list[int] = []
    for a, b in edges:
        ab = b - a
        seg_len = float(np.linalg.norm(ab))
        if seg_len < 20.0:
            fitted.append(None)
            inlier_counts.append(0)
            continue
        u = ab / seg_len
        ap = pts - a
        proj = ap @ u
        perp = np.abs(ap[:, 0] * (-u[1]) + ap[:, 1] * u[0])
        # Exclude the outer 8% near corners (where player feet often notch the corner!) & stay within 10px of edge
        mask = (proj >= seg_len * 0.08) & (proj <= seg_len * 0.92) & (perp <= 10.0)
        edge_pts = pts[mask]
        if len(edge_pts) < 12:
            fitted.append(None)
            inlier_counts.append(len(edge_pts))
            continue
        line = cv2.fitLine(edge_pts.astype(np.float32), cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
        fitted.append((float(line[0]), float(line[1]), float(line[2]), float(line[3])))
        inlier_counts.append(len(edge_pts))

    if any(l is None for l in fitted):
        return init_quad, 0.0

    # Corners are intersections: tl=(top, left)=(0,3), tr=(top, right)=(0,1), br=(bot, right)=(2,1), bl=(bot, left)=(2,3)
    pairs = [(0, 3), (0, 1), (2, 1), (2, 3)]
    ref_pts: list[np.ndarray] = []
    for i1, i2 in pairs:
        inter = _line_intersection(fitted[i1], fitted[i2])  # type: ignore[arg-type]
        if inter is None:
            return init_quad, 0.0
        ref_pts.append(inter)
    refined = np.array(ref_pts, dtype=np.float64)
    # Guard against wild line extrapolations (> 55px shift from hull corner)
    shifts = [float(np.linalg.norm(refined[k] - init_quad[k])) for k in range(4)]
    if max(shifts) > 55.0:
        return init_quad, 0.0
    fit_q = min(1.0, float(min(inlier_counts)) / 40.0)
    return refined, fit_q


def _attempt_painted_key_calibration(
    frame: np.ndarray,
    *,
    court_standard: str = "NBA",
    rim_bbox: tuple[float, float, float, float] | None = None,
) -> HomographyResult | None:
    """Multi-arena automatic court calibration via 19x16 ft painted key quadrilateral detection.

    Works across arbitrary NBA/FIBA painted key colors (Lakers purple, Warriors yellow, Celtics green,
    Knicks/76ers blue, Heat/Bulls red, etc.) with 4-edge Huber line-intersection corner refinement.
    """
    h_img, w_img = frame.shape[:2]
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    roi = np.zeros((h_img, w_img), dtype=np.uint8)
    roi[int(h_img * 0.16) : int(h_img * 0.85), :] = 255

    # Hardwood floor mask to verify candidate paint blob sits inside playable wood (includes pale bleached maple
    # like MSG under bright arena lights where S can dip to 5-10, while excluding warm wood from chromatic paint bands).
    wood = cv2.inRange(hsv, np.array([5, 5, 105]), np.array([34, 152, 252]))
    wood = cv2.bitwise_and(wood, roi)
    pale = _pale_maple(cv2.bitwise_and(hsv, hsv, mask=roi))
    if pale is not None:
        wood = cv2.bitwise_or(wood, pale)
    wood_closed = cv2.morphologyEx(wood, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (15, 15)))
    not_wood = cv2.bitwise_not(cv2.inRange(hsv, np.array([6, 8, 80]), np.array([32, 142, 255])))

    if pale is not None:
        not_wood[pale != 0] = 0

    # Bright white court line mask (baseline / sidelines) used to separate same-color painted keys from same-color
    # baseline aprons (e.g., MSG Blue+Blue, TD Garden Green+Green, Chase Center Yellow+Yellow).
    tophat = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9)))
    white_lines = cv2.bitwise_and(
        cv2.bitwise_or(
            cv2.inRange(hsv, np.array([0, 0, 165]), np.array([180, 75, 255])),
            cv2.inRange(tophat, 26, 255),
        ),
        roi,
    )

    rim_cx = ((rim_bbox[0] + rim_bbox[2]) / 2.0) if rim_bbox is not None else None
    best: tuple[float, str, np.ndarray, list[str]] | None = None

    for h_lo in range(0, 180, 12):
        h_hi = h_lo + 24
        if h_hi <= 180:
            hm = cv2.inRange(hsv, np.array([h_lo, 65, 40]), np.array([h_hi, 255, 255]))
        else:
            hm = cv2.bitwise_or(
                cv2.inRange(hsv, np.array([h_lo, 65, 40]), np.array([180, 255, 255])),
                cv2.inRange(hsv, np.array([0, 65, 40]), np.array([h_hi - 180, 255, 255])),
            )
        hm = cv2.bitwise_and(cv2.bitwise_and(hm, roi), not_wood)
        if int(np.count_nonzero(hm)) < int(w_img * h_img * 0.028):
            continue
        hm_classic = cv2.morphologyEx(hm, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (19, 19)))
        hm_classic = cv2.morphologyEx(hm_classic, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (7, 7)))
        candidate_masks: list[np.ndarray] = [hm_classic]

        # Same-color key + baseline apron separator: detect up to 2 slanted white baselines (24-72 deg) that
        # have solid paint on the outer apron side (>=55%) and paint (key) + wood (corners) on the court side,
        # then slice along that baseline so the painted key pops out cleanly as an isolated quadrilateral!
        wl_in_paint = cv2.bitwise_and(white_lines, cv2.dilate(hm_classic, np.ones((9, 9), dtype=np.uint8)))
        h_lines = cv2.HoughLinesP(wl_in_paint, 1, np.pi / 180.0, threshold=35, minLineLength=60, maxLineGap=35)
        if h_lines is not None:
            bl_cands: list[tuple[float, tuple[int, int, int, int], float]] = []
            # OpenCV 4 returns (N, 1, 4), OpenCV 5 returns (N, 4)
            for x1, y1, x2, y2 in h_lines.reshape(-1, 4):
                dx_l, dy_l = float(x2 - x1), float(y2 - y1)
                ln = math.hypot(dx_l, dy_l)
                if ln < 60.0:
                    continue
                ang_l = abs(math.degrees(math.atan2(dy_l, dx_l)))
                if not (24.0 <= ang_l <= 72.0):
                    continue
                nx, ny = -dy_l / ln, dx_l / ln
                p_pos = p_neg = w_pos = w_neg = 0
                for k_s in range(16):
                    frac = (k_s + 0.5) / 16.0
                    mx_s, my_s = x1 + dx_l * frac, y1 + dy_l * frac
                    ax1, ay1 = int(round(mx_s + nx * 18.0)), int(round(my_s + ny * 18.0))
                    ax2, ay2 = int(round(mx_s - nx * 18.0)), int(round(my_s - ny * 18.0))
                    if 0 <= ax1 < w_img and 0 <= ay1 < h_img:
                        if hm_classic[ay1, ax1] > 0:
                            p_pos += 1
                        if wood_closed[ay1, ax1] > 0:
                            w_pos += 1
                    if 0 <= ax2 < w_img and 0 <= ay2 < h_img:
                        if hm_classic[ay2, ax2] > 0:
                            p_neg += 1
                        if wood_closed[ay2, ax2] > 0:
                            w_neg += 1
                if (p_pos >= 9 and p_neg >= 3 and w_neg >= 2) or (p_neg >= 9 and p_pos >= 3 and w_pos >= 2):
                    bl_sc = ln * (1.0 + min(p_pos, p_neg) / 16.0 + max(w_pos, w_neg) / 16.0)
                    bl_cands.append((bl_sc, (int(x1), int(y1), int(x2), int(y2)), (x1 + x2) * 0.5))
            bl_cands.sort(reverse=True)
            picked_bls: list[tuple[float, tuple[int, int, int, int], float]] = []
            for item in bl_cands:
                if all(abs(item[2] - prev[2]) > 40.0 for prev in picked_bls):
                    picked_bls.append(item)
                if len(picked_bls) >= 2:
                    break
            for _scb, (x1, y1, x2, y2), _mx in picked_bls:
                dx_l, dy_l = float(x2 - x1), float(y2 - y1)
                ln = max(1.0, math.hypot(dx_l, dy_l))
                ux, uy = dx_l / ln, dy_l / ln
                hm_cut = hm_classic.copy()
                cv2.line(
                    hm_cut,
                    (int(round(x1 - ux * w_img)), int(round(y1 - uy * w_img))),
                    (int(round(x2 + ux * w_img)), int(round(y2 + uy * w_img))),
                    0,
                    7,
                )
                hm_cut = cv2.morphologyEx(hm_cut, cv2.MORPH_OPEN, np.ones((5, 5), dtype=np.uint8))
                candidate_masks.append(hm_cut)

        for hm_c in candidate_masks:
            cnts, _ = cv2.findContours(hm_c, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            for c in cnts:
                area = cv2.contourArea(c)
                area_frac = area / float(w_img * h_img)
                if not (0.025 <= area_frac <= 0.16):
                    continue
                hull = cv2.convexHull(c)
                solidity = area / max(1.0, cv2.contourArea(hull))
                if solidity < 0.62:
                    continue
                peri = cv2.arcLength(hull, True)
                init_quad: np.ndarray | None = None
                for eps in np.linspace(0.015, 0.09, 25):
                    ap = cv2.approxPolyDP(hull, float(eps) * peri, True)
                    if len(ap) == 4:
                        init_quad = _order_quad_tl_tr_br_bl(ap)
                        break
                if init_quad is None:
                    continue
                quad, fit_q = _refine_quad_by_edge_lines(c, init_quad)
                tl, tr, br, bl = quad
                top_w = float(np.linalg.norm(tr - tl))
                bot_w = float(np.linalg.norm(br - bl))
                left_h = float(np.linalg.norm(bl - tl))
                right_h = float(np.linalg.norm(br - tr))
                if min(top_w, bot_w) < w_img * 0.14 or min(left_h, right_h) < h_img * 0.10:
                    continue
                if abs(tr[1] - tl[1]) / max(1.0, abs(tr[0] - tl[0])) > 0.22:
                    continue
                if abs(br[1] - bl[1]) / max(1.0, abs(br[0] - bl[0])) > 0.22:
                    continue
                if abs(bl[1] - tl[1]) < h_img * 0.09 or abs(br[1] - tr[1]) < h_img * 0.09:
                    continue
                cx_q = float(np.mean(quad[:, 0]))
                side = ("left" if rim_cx < w_img * 0.50 else "right") if rim_cx is not None else ("left" if cx_q < w_img * 0.50 else "right")
                # Universal elevated-broadcast trapezoid perspective laws (prevents player-occluded paint edges
                # from tilting the key or pulling the vanishing line into the visible court):
                # 1. Near paint edge must be modestly wider than far paint edge (real NBA broadcast ~1.08-1.26x).
                ratio_w = bot_w / max(1.0, top_w)
                if not (1.03 <= ratio_w <= 1.32):
                    continue
                # 2. Both baseline and FT line must converge upward toward the center horizon, with baseline steeper.
                sx = w_img / 960.0
                dl_x = float(tl[0] - bl[0])
                dr_x = float(tr[0] - br[0])
                if side == "left":
                    if not (dl_x >= 14.0 * sx and dr_x >= 6.0 * sx and dl_x > dr_x + 5.0 * sx):
                        continue
                else:
                    if not (dr_x <= -14.0 * sx and dl_x <= -6.0 * sx and dr_x < dl_x - 5.0 * sx):
                        continue
                x0_r, y0_r = max(0, int(quad[:, 0].min()) - 42), max(0, int(quad[:, 1].min()) - 42)
                x1_r, y1_r = min(w_img, int(quad[:, 0].max()) + 42), min(h_img, int(quad[:, 1].max()) + 42)
                ring_wood = wood_closed[y0_r:y1_r, x0_r:x1_r]
                if ring_wood.size == 0:
                    continue
                # Measure hardwood strictly on the exterior ring OUTSIDE the painted key quad (so the painted
                # key's own interior never dilutes `wood_around` on bright bleached-maple courts like MSG!)
                ext_mask = np.ones(ring_wood.shape, dtype=np.uint8)
                q_loc = np.round(quad - np.array([x0_r, y0_r])).astype(np.int32)
                cv2.fillConvexPoly(ext_mask, q_loc, 0)
                ext_cnt = int(np.count_nonzero(ext_mask))
                wood_around = float(np.count_nonzero((ring_wood > 0) & (ext_mask > 0))) / float(max(1, ext_cnt))
                if wood_around < 0.22:
                    continue
                # 3. Verify full visible half-court homography sanity: positive projective depth (vanishing line well
                #    above far sideline) AND nearly horizontal, consistent top/bottom sidelines (<= 11 deg).
                spec_c = COURT_SPECS.get(court_standard.upper(), COURT_SPECS["NBA"])
                L_c, W_c, PL_c, PW_c = spec_c["length"], spec_c["width"], spec_c["paint_length"], spec_c["paint_width"]
                py0_c, py1_c = (W_c - PW_c) / 2.0, (W_c + PW_c) / 2.0
                crt_c = (
                    np.array([[0.0, py0_c], [PL_c, py0_c], [PL_c, py1_c], [0.0, py1_c]], dtype=np.float64)
                    if side == "left"
                    else np.array([[L_c - PL_c, py0_c], [L_c, py0_c], [L_c, py1_c], [L_c - PL_c, py1_c]], dtype=np.float64)
                )
                H_test, _ = cv2.findHomography(quad, crt_c, 0)
                if H_test is None or not np.all(np.isfinite(H_test)):
                    continue
                try:
                    H_inv_t = np.linalg.inv(H_test)
                except np.linalg.LinAlgError:
                    continue
                if abs(H_inv_t[2, 2]) < 1e-8 or not np.all(np.isfinite(H_inv_t)):
                    continue
                H_inv_t /= H_inv_t[2, 2]
                x_half = (0.0, L_c * 0.5) if side == "left" else (L_c * 0.5, L_c)
                ws_chk: list[float] = []
                top_sl: list[tuple[float, float]] = []
                bot_sl: list[tuple[float, float]] = []
                for xc in x_half:
                    vt = H_inv_t @ np.array([xc, 0.0, 1.0], dtype=np.float64)
                    vb = H_inv_t @ np.array([xc, W_c, 1.0], dtype=np.float64)
                    ws_chk.extend([float(vt[2]), float(vb[2])])
                    if vt[2] <= 0.1 or vb[2] <= 0.1:
                        break
                    top_sl.append((float(vt[0] / vt[2]), float(vt[1] / vt[2])))
                    bot_sl.append((float(vb[0] / vb[2]), float(vb[1] / vb[2])))
                if len(top_sl) != 2 or len(bot_sl) != 2 or min(ws_chk) < 0.42:
                    continue
                if not (top_sl[0][1] < bot_sl[0][1] and top_sl[1][1] < bot_sl[1][1]):
                    continue
                ang_top = math.degrees(math.atan2(top_sl[1][1] - top_sl[0][1], top_sl[1][0] - top_sl[0][0]))
                ang_bot = math.degrees(math.atan2(bot_sl[1][1] - bot_sl[0][1], bot_sl[1][0] - bot_sl[0][0]))
                if abs(ang_top) > 11.0 or abs(ang_bot) > 11.0 or abs(ang_top - ang_bot) > 10.0:
                    continue
                persp_q = max(0.0, 1.0 - (abs(ang_top) + abs(ang_bot)) / 20.0)
                score = solidity * 0.36 + fit_q * 0.24 + persp_q * 0.16 + wood_around * 0.16 + min(1.0, area_frac / 0.08) * 0.08
                if best is None or score > best[0]:
                    lm_ids = (
                        ["lp_bl_top", "lp_ft_top", "lp_ft_bot", "lp_bl_bot"]
                        if side == "left"
                        else ["rp_ft_top", "rp_bl_top", "rp_bl_bot", "rp_ft_bot"]
                    )
                    best = (score, side, quad, lm_ids)

    if best is None:
        return None

    score, side, quad, lm_ids = best
    spec = COURT_SPECS.get(court_standard.upper(), COURT_SPECS["NBA"])
    L, W, PL, PW = spec["length"], spec["width"], spec["paint_length"], spec["paint_width"]
    py0, py1 = (W - PW) / 2.0, (W + PW) / 2.0
    crt_pts = (
        [[0.0, py0], [PL, py0], [PL, py1], [0.0, py1]]
        if side == "left"
        else [[L - PL, py0], [L, py0], [L, py1], [L - PL, py1]]
    )
    try:
        res = compute_homography(
            quad.tolist(),
            crt_pts,
            frame_width=w_img,
            frame_height=h_img,
            court_standard=court_standard,
        )
    except ValueError:
        return None

    if not res.is_valid:
        return None
    # Verify rim ground-projection sanity if rim_bbox was provided
    if rim_bbox is not None:
        hoop_pt = (spec["hoop_offset"], W / 2.0) if side == "left" else (L - spec["hoop_offset"], W / 2.0)
        try:
            H_inv = np.linalg.inv(res.H)
            hp = H_inv @ np.array([hoop_pt[0], hoop_pt[1], 1.0])
            if abs(hp[2]) > 1e-6:
                hx_px = float(hp[0] / hp[2])
                if abs(hx_px - float(rim_cx)) > w_img * 0.16:
                    return None
        except np.linalg.LinAlgError:
            return None

    res.confidence = round(min(0.90, max(0.70, 0.58 + 0.35 * score)), 4)
    res.method_version = "opencv-painted-key-pale-v1" if pale is not None else "opencv-painted-key-v3"
    res.image_points = [[round(float(p[0]), 2), round(float(p[1]), 2)] for p in quad]
    res.court_points = crt_pts
    res.landmark_ids = lm_ids
    return res


def attempt_auto_court_calibration(
    frame: np.ndarray,
    *,
    court_standard: str = "NBA",
    rim_bbox: tuple[float, float, float, float] | None = None,
) -> HomographyResult | None:
    """Phase 2 automatic court detection:
    1. Commercial-safe RF-DETR Keypoint ONNX model (if `models/rfdetr_court_keypoints.onnx` is installed).
    2. Multi-arena painted-key 19x16 ft quadrilateral detector + 4-edge Huber line-intersection refiner
       (`opencv-painted-key-v3`, works on Lakers purple, Warriors yellow, Celtics green, Knicks blue, etc.).
    3. HUD-masked hardwood + white-line broadcast hull fallback (`opencv-court-broadcast-v2`).

    STRICT POLICY: Never returns a fabricated homography when court boundaries are not reliably visible.
    Returns None when confidence is insufficient so the UI prompts manual 4-point calibration.
    """
    kp_cal = get_court_keypoint_calibrator()
    if kp_cal is not None:
        kp_res = kp_cal.calibrate(frame, court_standard=court_standard)
        if kp_res is not None and kp_res.is_valid:
            return kp_res

    key_res = _attempt_painted_key_calibration(frame, court_standard=court_standard, rim_bbox=rim_bbox)
    if key_res is not None and key_res.is_valid:
        return key_res

    h_img, w_img = frame.shape[:2]
    vis = estimate_court_visibility_ratio(frame)
    if vis < 0.22:
        return None

    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    # Segment dominant court floor color (warm hardwood + bright painted NBA/FIBA keys)
    wood_mask = cv2.inRange(hsv, np.array([8, 20, 70]), np.array([35, 205, 248]))
    paint_mask = cv2.inRange(hsv, np.array([15, 105, 115]), np.array([36, 255, 255]))
    floor_mask = cv2.bitwise_or(wood_mask, paint_mask)

    # Mask out top broadcast clock/bug (top 8%) and bottom ESPN/TNT/ABC scorebug (bottom 16%)
    hud_top = int(h_img * 0.08)
    hud_bot = int(h_img * 0.84)
    floor_mask[:hud_top, :] = 0
    floor_mask[hud_bot:, :] = 0

    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (11, 11))
    mask = cv2.morphologyEx(floor_mask, cv2.MORPH_CLOSE, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)

    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    largest = max(contours, key=cv2.contourArea)
    area_ratio = cv2.contourArea(largest) / float(h_img * w_img)
    if area_ratio < 0.16:
        return None

    # Approximate court quadrilateral from convex hull
    hull = cv2.convexHull(largest)
    peri = cv2.arcLength(hull, True)
    approx = cv2.approxPolyDP(hull, 0.025 * peri, True)
    if len(approx) < 4:
        return None

    # Order 4 extreme hull corners: top-left, top-right, bottom-right, bottom-left
    pts = approx.reshape(-1, 2).astype(np.float64)
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).ravel()
    quad = np.array([pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]], dtype=np.float64)

    # Verify reasonable broadcast trapezoid geometry
    top_w = np.linalg.norm(quad[1] - quad[0])
    bot_w = np.linalg.norm(quad[2] - quad[3])
    left_h = np.linalg.norm(quad[3] - quad[0])
    right_h = np.linalg.norm(quad[2] - quad[1])
    if min(top_w, bot_w) < w_img * 0.25 or min(left_h, right_h) < h_img * 0.18:
        return None

    # Detect white court lines inside the floor region to verify painted court markings
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    white_lines = cv2.bitwise_and(cv2.inRange(gray, 180, 255), mask)
    edges = cv2.Canny(white_lines, 50, 150)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180.0, threshold=42, minLineLength=int(w_img * 0.08), maxLineGap=18)
    if lines is None or len(lines) < 3:
        return None

    spec = COURT_SPECS.get(court_standard.upper(), COURT_SPECS["NBA"])
    L, W = spec["length"], spec["width"]
    mid_x = L / 2.0

    touches_left = quad[0][0] < w_img * 0.04 and quad[3][0] < w_img * 0.04
    touches_right = quad[1][0] > w_img * 0.96 and quad[2][0] > w_img * 0.96

    # Use native rim detection side (when available) to anchor left vs right half-court unambiguously
    if rim_bbox is not None and (touches_left or touches_right):
        rim_cx = (rim_bbox[0] + rim_bbox[2]) / 2.0
        if rim_cx < w_img * 0.45:
            court_quad = [[0.0, 0.0], [mid_x, 0.0], [mid_x, W], [0.0, W]]
        elif rim_cx > w_img * 0.55:
            court_quad = [[mid_x, 0.0], [L, 0.0], [L, W], [mid_x, W]]
        else:
            court_quad = [[0.0, 0.0], [L, 0.0], [L, W], [0.0, W]]
    elif touches_left and not touches_right:
        court_quad = [[mid_x, 0.0], [L, 0.0], [L, W], [mid_x, W]]
    elif touches_right and not touches_left:
        court_quad = [[0.0, 0.0], [mid_x, 0.0], [mid_x, W], [0.0, W]]
    else:
        court_quad = [[0.0, 0.0], [L, 0.0], [L, W], [0.0, W]]

    try:
        res = compute_homography(
            quad.tolist(),
            court_quad,
            frame_width=w_img,
            frame_height=h_img,
            court_standard=court_standard,
        )
    except ValueError:
        return None

    # Cap heuristic auto-calibration confidence honestly so user knows manual/RF-DETR keypoint refines it
    res.confidence = round(min(0.68, res.confidence * 0.72), 4)
    res.method_version = "opencv-court-broadcast-v2"
    res.image_points = [[round(float(p[0]), 2), round(float(p[1]), 2)] for p in quad]
    res.court_points = court_quad
    res.landmark_ids = ["auto_tl", "auto_tr", "auto_br", "auto_bl"]
    return res
