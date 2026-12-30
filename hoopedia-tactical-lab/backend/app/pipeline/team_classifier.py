"""Stage 7: Team Jersey Color Classification, Referee & Off-Court Filtering.

Extracts dominant upper-torso jersey colors in CIELAB space, clusters players into two teams
(optionally guided by user-supplied home/away jersey hex colors), flags likely referees
(dark neutral/striped shirts), and filters spectators/bench outside court boundaries.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
from sklearn.cluster import KMeans

from app.pipeline.tracker import ActiveTrack


COLOR_PALETTE_NAMES: list[tuple[str, tuple[int, int, int]]] = [
    ("White", (235, 235, 235)),
    ("Black", (32, 32, 36)),
    ("Gray", (130, 130, 135)),
    ("Blue", (37, 99, 235)),
    ("Navy", (24, 52, 110)),
    ("Red", (220, 38, 38)),
    ("Gold", (234, 179, 8)),
    ("Green", (22, 163, 74)),
    ("Purple", (126, 34, 206)),
    ("Orange", (234, 88, 12)),
    ("Teal", (13, 148, 136)),
]


def hex_to_rgb(hex_color: str | None) -> tuple[int, int, int] | None:
    if not hex_color:
        return None
    s = hex_color.strip().lstrip("#")
    if len(s) != 6:
        return None
    try:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    except ValueError:
        return None


def rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    return "#{:02x}{:02x}{:02x}".format(
        int(np.clip(rgb[0], 0, 255)),
        int(np.clip(rgb[1], 0, 255)),
        int(np.clip(rgb[2], 0, 255)),
    )


def nearest_color_name(rgb: tuple[int, int, int]) -> str:
    arr = np.array(rgb, dtype=np.float64)
    best_name = "Blue"
    best_dist = 1e9
    for name, ref in COLOR_PALETTE_NAMES:
        d = float(np.linalg.norm(arr - np.array(ref, dtype=np.float64)))
        if d < best_dist:
            best_dist = d
            best_name = name
    return best_name


def _rgb_to_lab(rgb: tuple[int, int, int]) -> np.ndarray:
    bgr = np.uint8([[[rgb[2], rgb[1], rgb[0]]]])
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)[0, 0].astype(np.float64)


def extract_dominant_jersey_rgb(
    crops: list[np.ndarray],
    pants_crops: list[np.ndarray] | None = None,
    *,
    allow_black_pants_ref_check: bool = True,
) -> tuple[tuple[int, int, int], bool]:
    """Return dominant upper-torso RGB color and a heuristic flag for NBA/FIBA referee uniform.

    Detects both:
    1. Striped gray referee jerseys (NBA high-res)
    2. Solid neutral gray/black-sleeve shirt + solid black trousers (FIBA & broadcast-resolution NBA)
    """
    pixels_bgr: list[np.ndarray] = []
    stripe_scores: list[float] = []
    torso_sats: list[float] = []
    torso_vals: list[float] = []
    for crop in crops[:8]:
        if crop is None or crop.size == 0:
            continue
        h, w = crop.shape[:2]
        inner = crop[int(h * 0.1) : max(int(h * 0.1) + 1, int(h * 0.85)), int(w * 0.15) : max(int(w * 0.15) + 1, int(w * 0.85))]
        if inner.size == 0:
            continue
        pixels_bgr.append(inner.reshape(-1, 3))
        hsv = cv2.cvtColor(inner, cv2.COLOR_BGR2HSV)
        mean_sat = float(hsv[:, :, 1].mean())
        mean_val = float(hsv[:, :, 2].mean())
        torso_sats.append(float(np.median(hsv[:, :, 1])))
        torso_vals.append(float(np.median(hsv[:, :, 2])))
        gray = cv2.cvtColor(inner, cv2.COLOR_BGR2GRAY)
        gx = float(np.abs(cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)).mean())
        if mean_sat < 38 and 55 < mean_val < 165 and gx > 22:
            stripe_scores.append(1.0)
        else:
            stripe_scores.append(0.0)

    if not pixels_bgr:
        return ((59, 130, 246), False)

    all_bgr = np.vstack(pixels_bgr)
    if len(all_bgr) > 2500:
        idx = np.linspace(0, len(all_bgr) - 1, 2500).astype(int)
        all_bgr = all_bgr[idx]

    # Filter out hardwood floor pixels (tan/brown hues) if they leaked into crop edges
    hsv_px = cv2.cvtColor(all_bgr.reshape(-1, 1, 3), cv2.COLOR_BGR2HSV).reshape(-1, 3)
    not_floor = ~((hsv_px[:, 0] >= 10) & (hsv_px[:, 0] <= 28) & (hsv_px[:, 1] >= 40) & (hsv_px[:, 1] <= 170) & (hsv_px[:, 2] >= 110))
    filtered = all_bgr[not_floor]
    if len(filtered) >= 30:
        all_bgr = filtered

    # White/light jersey protection: NBA white home jerseys (e.g. Warriors/Lakers) often have a large
    # colored chest logo, while still keeping >=39% bright low-saturation white fabric (S<40, V>170).
    hsv_filt = cv2.cvtColor(all_bgr.reshape(-1, 1, 3), cv2.COLOR_BGR2HSV).reshape(-1, 3)
    white_fabric = (hsv_filt[:, 1] < 40) & (hsv_filt[:, 2] > 170)
    white_ratio = float(np.count_nonzero(white_fabric)) / max(1, len(all_bgr))
    if white_ratio >= 0.39:
        dom_bgr = np.median(all_bgr[white_fabric], axis=0)
    elif len(all_bgr) >= 16:
        km = KMeans(n_clusters=2, n_init=3, random_state=42)
        labels = km.fit_predict(all_bgr.astype(np.float32))
        counts = np.bincount(labels)
        dom_bgr = km.cluster_centers_[int(np.argmax(counts))]
    else:
        dom_bgr = all_bgr.mean(axis=0)

    rgb = (int(dom_bgr[2]), int(dom_bgr[1]), int(dom_bgr[0]))
    has_stripe_torso = bool(stripe_scores and (sum(stripe_scores) / len(stripe_scores)) >= 0.65)

    # Check whether lower-body shorts/trousers are solid black (NBA & FIBA referees ALWAYS wear black trousers;
    # white-jersey players with bold chest graphics/logos wear white shorts and must NEVER be flagged as referees!)
    has_dark_trousers: bool | None = None
    if pants_crops:
        p_sats, p_vals_p35, p_vals_med = [], [], []
        for pc in pants_crops[:6]:
            if pc is None or pc.size == 0:
                continue
            phsv = cv2.cvtColor(pc, cv2.COLOR_BGR2HSV)
            p_sats.append(float(np.median(phsv[:, :, 1])))
            p_vals_p35.append(float(np.percentile(phsv[:, :, 2], 35)))
            p_vals_med.append(float(np.median(phsv[:, :, 2])))
        if p_vals_p35:
            has_dark_trousers = (
                float(np.median(p_vals_p35)) < 64.0
                and float(np.median(p_vals_med)) < 96.0
                and float(np.median(p_sats)) < 68.0
            )

    if has_dark_trousers is not None:
        # When pants crops are observed: REQUIRE dark trousers for BOTH striped and solid-gray referee detection
        is_ref = False
        if allow_black_pants_ref_check and has_dark_trousers and torso_sats:
            med_ts = float(np.median(torso_sats))
            med_tv = float(np.median(torso_vals))
            if has_stripe_torso or (med_ts < 46.0 and 50.0 < med_tv < 180.0):
                is_ref = True
    else:
        is_ref = has_stripe_torso

    return rgb, is_ref


@dataclass
class TeamAssignment:
    track_num: int
    team_side: str  # offense | defense | referee | bench_or_crowd
    team_color_hex: str
    color_label: str
    is_on_court: bool


def _jersey_distribution(crops: list[np.ndarray]) -> np.ndarray | None:
    """Compare jersey fabric across frames even when a logo or shadow dominates one crop."""
    histograms = []
    for crop in crops:
        h, w = crop.shape[:2]
        chest = crop[int(.1*h):int(.82*h), int(.2*w):int(.8*w)]
        if not chest.size:
            continue
        lab = cv2.cvtColor(chest, cv2.COLOR_BGR2LAB)
        lab[:, :, 1:] = np.clip(lab[:, :, 1:], 65, 192)
        hist = cv2.calcHist([lab], [0, 1, 2], None, [6, 6, 6], [0, 256, 64, 193, 64, 193])
        histograms.append(hist.ravel() / hist.sum())
    # Equal vote per frame, independent of how close the player is to camera.
    return np.sqrt(np.mean(histograms, axis=0)) if histograms else None


def classify_tracks_by_team(
    tracks: list[ActiveTrack],
    *,
    home_color_hex: str | None = None,
    away_color_hex: str | None = None,
    court_length: float = 94.0,
    court_width: float = 50.0,
    has_native_basketball_classes: bool = False,
) -> dict[int, TeamAssignment]:
    """Classify tracked people into two teams (offense/defense initial cluster), referee, or off-court."""
    if not tracks:
        return {}

    raw_features: dict[int, tuple[tuple[int, int, int], np.ndarray, bool, bool]] = {}
    on_court_nums: list[int] = []

    # Estimate median standing player pixel height among interior tracks (filters tiny/seated crowd in stands!)
    interior_heights: list[float] = []
    for tr in tracks:
        cpts = [(p.court_x, p.court_y, p.bbox[3] - p.bbox[1]) for p in tr.points if p.court_x is not None and p.court_y is not None]
        deep_in = [h for x, y, h in cpts if 4.0 <= x <= court_length - 4.0 and 6.0 <= y <= court_width - 6.0]
        if len(deep_in) >= 3:
            interior_heights.append(float(np.percentile(deep_in, 75)))
    med_player_h = float(np.median(interior_heights)) if interior_heights else 0.0

    home_rgb_prior = hex_to_rgb(home_color_hex)
    away_rgb_prior = hex_to_rgb(away_color_hex)
    # Disable black-pants referee check only if a playing team itself wears black/dark-gray jerseys
    team_wears_black = any(
        rgb is not None and max(rgb) < 75 for rgb in (home_rgb_prior, away_rgb_prior)
    )
    c0_prior = _rgb_to_lab(home_rgb_prior) if home_rgb_prior else None
    c1_prior = _rgb_to_lab(away_rgb_prior) if away_rgb_prior else None

    for tr in tracks:
        # Check whether track spends meaningful time inside playable court bounds (strict interior to exclude seated bench/crowd)
        court_pts = [(p.court_x, p.court_y) for p in tr.points if p.court_x is not None and p.court_y is not None]
        if court_pts:
            # Native basketball detector ignores arena stands; keep +/-1.5ft corner-3 shooter margin so
            # corner shooters standing inches from the baseline/sideline (e.g. P004 Santos) are NEVER dropped!
            margin_x = 1.5 if has_native_basketball_classes else -0.5
            margin_y = 1.5 if has_native_basketball_classes else -1.0
            in_bounds = sum(
                1 for x, y in court_pts
                if -margin_x <= x <= court_length + margin_x and -margin_y <= y <= court_width + margin_y
            )
            inside_ratio = in_bounds / len(court_pts)
            # Count deep-interior active-court frames: a driving layup/dunk scorer whose momentum carries
            # them past the baseline after the whistle (e.g. P004 And-One layup) spends >=8 frames deep
            # inside the court and must NEVER be classified as `bench_or_crowd`!
            deep_interior_cnt = sum(
                1 for x, y in court_pts
                if 4.0 <= x <= court_length - 4.0 and 4.0 <= y <= court_width - 4.0
            )
            xs_c = [p[0] for p in court_pts]
            ys_c = [p[1] for p in court_pts]
            med_x = float(np.median(xs_c))
            med_y = float(np.median(ys_c))
            min_y = float(min(ys_c))
            span_ft = float(np.hypot(max(xs_c) - min(xs_c), max(ys_c) - min(ys_c)))
            tr_h = float(np.percentile([p.bbox[3] - p.bbox[1] for p in tr.points], 75))
            tr_aspect = float(np.median([(p.bbox[3] - p.bbox[1]) / max(1.0, p.bbox[2] - p.bbox[0]) for p in tr.points]))
            near_perimeter = med_y < 8.5 or med_y > court_width - 8.5 or med_x < 3.5 or med_x > court_length - 3.5
            if has_native_basketball_classes:
                # Native basketball detector already ignores arena spectators; keep crouched far-wing & corner-3 players
                # while filtering clearly out-of-bounds coaches/bench bystanders standing along mid-sidelines
                # (14ft < x < L-14ft protects corner-3 shooters near both baselines!).
                obs_cnt = sum(1 for p in tr.points if p.observation_state == "observed")
                mid_sideline_bench = (
                    (14.0 < med_x < court_length - 14.0)
                    and (med_y < 3.2 or med_y > court_width - 3.2)
                    and (obs_cnt < 8 or span_ft < 2.6)
                )
                is_tiny_or_seated_crowd = (
                    (med_player_h > 40.0 and tr_h < med_player_h * 0.46 and (med_y < 5.0 or med_y > court_width - 5.0))
                    or (min_y < -4.0 and med_y < 1.5)
                    or ((med_y < -0.5 or med_y > court_width + 0.5) and span_ft < 2.5)
                    or mid_sideline_bench
                )
                is_on_court = (
                    (inside_ratio >= 0.45 or (deep_interior_cnt >= 8 and span_ft >= 6.0))
                    and (not is_tiny_or_seated_crowd)
                    and (len(tr.points) >= 4)
                )
            else:
                # Elevated spectators / seated bench projected near far/near sideline have tiny height (<0.60x)
                # or seated/stationary profile (<0.72x when seated ar<2.15 or low movement span), while real
                # standing far-wing NBA players (ar ~ 2.3-2.6, moving) stay preserved!
                is_tiny_or_seated_crowd = (
                    (med_player_h > 40.0 and tr_h < med_player_h * 0.60 and (med_y < 8.5 or med_y > court_width - 8.5))
                    or (med_player_h > 40.0 and tr_h < med_player_h * 0.72 and (med_y < 7.5 or med_y > court_width - 7.5) and tr_aspect < 2.05)
                    or (med_y < 6.0 and tr_aspect < 1.85)
                    or (min_y < -2.0 and med_y < 5.5)
                    or ((med_y < 2.2 or med_y > court_width - 2.2) and span_ft < 3.5)
                    or ((med_x < 1.2 or med_x > court_length - 1.2) and (med_y < 5.0 or span_ft < 6.0))
                )
                is_on_court = (inside_ratio >= 0.62) and (not is_tiny_or_seated_crowd) and (len(tr.points) >= 4)
        else:
            # No calibration yet: keep all tracks visible until court calibration filters bench/crowd
            is_on_court = True
            near_perimeter = False

        rgb, is_ref_heur = extract_dominant_jersey_rgb(
            tr.torso_crops,
            tr.pants_crops,
            allow_black_pants_ref_check=not team_wears_black,
        )
        total_role_votes = tr.referee_votes + tr.player_votes
        if has_native_basketball_classes and total_role_votes >= 3:
            ref_ratio = tr.referee_votes / float(total_role_votes)
            if ref_ratio >= 0.50:
                is_ref = True
            elif ref_ratio < 0.35:
                is_ref = False  # Trust native basketball model: never turn a dark-shorts player (e.g. navy DEN) into a referee
            else:
                is_ref = is_ref_heur
        else:
            is_ref = is_ref_heur
        lab = _rgb_to_lab(rgb)
        raw_features[tr.track_num] = (rgb, lab, is_ref, is_on_court, near_perimeter)

    # Estimate empirical on-court team LAB centroids from confident INTERIOR tracks first so arena lighting
    # shifts (e.g. dark navy DEN jerseys reading L=60 instead of synthetic royal blue #1d4ed8 L=99) NEVER
    # cause real corner-3 / far-sideline players to be rejected by the perimeter non-team uniform gate!
    emp_centroids: list[np.ndarray] = []
    if c0_prior is not None and c1_prior is not None:
        interior_c0: list[np.ndarray] = []
        interior_c1: list[np.ndarray] = []
        for _tn, (_rgb, _lab, _is_ref, _on_c, _near_p) in raw_features.items():
            if _on_c and not _is_ref and not _near_p:
                if float(np.linalg.norm(_lab - c0_prior)) <= float(np.linalg.norm(_lab - c1_prior)):
                    interior_c0.append(_lab)
                else:
                    interior_c1.append(_lab)
        if interior_c0:
            emp_centroids.append(np.median(np.stack(interior_c0, axis=0), axis=0))
        if interior_c1:
            emp_centroids.append(np.median(np.stack(interior_c1, axis=0), axis=0))

    # Non-team uniform gate along sideline/perimeter ONLY (filters green warm-up bench players, coaches,
    # and sideline fans while preserving real dark-jersey players standing in shadowed corners)
    final_features: dict[int, tuple[tuple[int, int, int], np.ndarray, bool, bool]] = {}
    for tnum, (rgb, lab, is_ref, is_on_court, near_perimeter) in raw_features.items():
        if is_on_court and not is_ref and near_perimeter and c0_prior is not None and c1_prior is not None:
            ref_labs = [c0_prior, c1_prior] + emp_centroids
            min_team_lab_dist = min(float(np.linalg.norm(lab - ref)) for ref in ref_labs)
            if min_team_lab_dist > 78.0:
                is_on_court = False
        final_features[tnum] = (rgb, lab, is_ref, is_on_court)
        if is_on_court and not is_ref:
            on_court_nums.append(tnum)
    raw_features = final_features  # type: ignore[assignment]

    assignments: dict[int, TeamAssignment] = {}
    # Assign referees & off-court first
    for tnum, (rgb, _lab, is_ref, is_on_court) in raw_features.items():
        if not is_on_court:
            assignments[tnum] = TeamAssignment(
                track_num=tnum,
                team_side="bench_or_crowd",
                team_color_hex=rgb_to_hex(rgb),
                color_label=nearest_color_name(rgb),
                is_on_court=False,
            )
        elif is_ref:
            assignments[tnum] = TeamAssignment(
                track_num=tnum,
                team_side="referee",
                team_color_hex="#64748b",
                color_label="Gray",
                is_on_court=True,
            )

    if len(on_court_nums) == 1:
        tnum = on_court_nums[0]
        rgb = raw_features[tnum][0]
        assignments[tnum] = TeamAssignment(
            track_num=tnum,
            team_side="offense",
            team_color_hex=home_color_hex or rgb_to_hex(rgb),
            color_label=nearest_color_name(rgb),
            is_on_court=True,
        )
        return assignments

    if len(on_court_nums) >= 2:
        labs = np.array([raw_features[n][1] for n in on_court_nums], dtype=np.float64)
        home_rgb = hex_to_rgb(home_color_hex)
        away_rgb = hex_to_rgb(away_color_hex)

        if home_rgb and away_rgb:
            c0 = _rgb_to_lab(home_rgb)
            c1 = _rgb_to_lab(away_rgb)
            d0 = np.linalg.norm(labs - c0, axis=1)
            d1 = np.linalg.norm(labs - c1, axis=1)
            labels = (d1 < d0).astype(int)
            # The votes on the chest pixels decide where there are any; the average color is only a fallback
            teams = {t.track_num: t.team for t in tracks}
            voted = [teams[n] is not None for n in on_court_nums]
            labels = np.array([teams[n] if v else int(lbl) for n, v, lbl in zip(on_court_nums, voted, labels)])
            # Physical 5-per-team CONCURRENT cap balance: basketball has at most 5 active players per team at
            # any timestamp. Evaluate true concurrent occupancy (never fooled by sequential split tracks!) and
            # only flip genuinely borderline excess tracks (small LAB margin) so clear white/dark players never flip.
            team_sep = float(np.linalg.norm(c1 - c0))
            max_flip_margin = min(38.0, max(22.0, 0.22 * team_sep))
            track_by_num = {t.track_num: t for t in tracks}
            track_spans: dict[int, tuple[float, float]] = {}
            all_ts: list[float] = []
            for idx_n, n in enumerate(on_court_nums):
                pts_n = track_by_num[n].points
                if len(pts_n) >= 15:
                    t0_n, t1_n = pts_n[0].timestamp, pts_n[-1].timestamp
                    track_spans[idx_n] = (t0_n, t1_n)
                    all_ts.extend([t0_n, 0.5 * (t0_n + t1_n), t1_n])
            if len(track_spans) >= 8 and all_ts:
                sample_ts = np.linspace(min(all_ts), max(all_ts), num=15)
                for _iter in range(2):
                    flipped_any = False
                    for over_lbl, under_lbl in ((0, 1), (1, 0)):
                        # Find timestamps where over_lbl has >5 concurrently active tracks and under_lbl has <5
                        worst_over_idxs: list[int] = []
                        for ts_q in sample_ts:
                            act_over = [i for i, (a, b) in track_spans.items() if int(labels[i]) == over_lbl and a <= ts_q <= b]
                            act_under = [i for i, (a, b) in track_spans.items() if int(labels[i]) == under_lbl and a <= ts_q <= b]
                            if len(act_over) > 5 and len(act_under) < 5 and len(act_over) > len(worst_over_idxs):
                                worst_over_idxs = act_over
                        if len(worst_over_idxs) > 5:
                            unsure = [i for i in worst_over_idxs if not voted[i]]
                            if not unsure:
                                continue
                            cand_i = min(unsure, key=lambda i: float(abs(d1[i] - d0[i])))
                            if float(abs(d1[cand_i] - d0[cand_i])) <= max_flip_margin:
                                labels[cand_i] = under_lbl
                                flipped_any = True
                    if not flipped_any:
                        break
            color0_hex = rgb_to_hex(home_rgb)
            color1_hex = rgb_to_hex(away_rgb)
            label0_name = nearest_color_name(home_rgb)
            label1_name = nearest_color_name(away_rgb)
        else:
            km = KMeans(n_clusters=2, n_init=8, random_state=42)
            features = labs
            if has_native_basketball_classes:
                crops = {t.track_num: t.torso_crops for t in tracks}
                distributions = [_jersey_distribution(crops[n]) for n in on_court_nums]
                if all(d is not None for d in distributions):
                    features = np.stack(distributions)
            labels = km.fit_predict(features)
            if len(set(labels)) < 2:
                for n in on_court_nums:
                    rgb = raw_features[n][0]
                    assignments[n] = TeamAssignment(n, "unknown", rgb_to_hex(rgb), nearest_color_name(rgb), True)
                return assignments
            # Compute mean RGB of each cluster
            rgb0 = tuple(int(v) for v in np.mean([raw_features[on_court_nums[i]][0] for i in range(len(on_court_nums)) if labels[i] == 0], axis=0))
            rgb1 = tuple(int(v) for v in np.mean([raw_features[on_court_nums[i]][0] for i in range(len(on_court_nums)) if labels[i] == 1], axis=0))
            color0_hex = rgb_to_hex(rgb0)
            color1_hex = rgb_to_hex(rgb1)
            label0_name = nearest_color_name(rgb0)
            label1_name = nearest_color_name(rgb1)

        for idx, tnum in enumerate(on_court_nums):
            is_team_a = int(labels[idx]) == 0
            assignments[tnum] = TeamAssignment(
                track_num=tnum,
                team_side="offense" if is_team_a else "defense",
                team_color_hex=color0_hex if is_team_a else color1_hex,
                color_label=label0_name if is_team_a else label1_name,
                is_on_court=True,
            )

    return assignments
