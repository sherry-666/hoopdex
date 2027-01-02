"""Modular Pipeline Orchestrator supporting full runs, single-stage reruns, recalibration
reprojection without re-detection, and interruption/cancellation recovery.
"""
from __future__ import annotations

import threading
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy.orm import Session

from app.pipeline import nba_game
from app.config import get_settings
from app.database import SessionLocal
from app.models import (
    BallTrack,
    CourtCalibration,
    DefensiveAction,
    Game,
    ManualCorrection,
    OffensiveAction,
    Player,
    PlayerIdentity,
    PlayerTacticalRole,
    PlayerTrack,
    Possession,
    PossessionEvent,
    ProcessingJob,
    Roster,
    ShotEvent,
    TacticalClassification,
    Team,
    Video,
    VideoClip,
)
from app.pipeline.action_recognizer import (
    build_action_sequence_from_tracking_payload,
    classify_shot_zone,
    format_action_sequence,
    recognize_layer2_actions,
)
from app.pipeline.ball_recovery import recover_contacts, recover_highlight_ball
from app.pipeline.highlight_crops import HighlightCrops
from app.pipeline.ball_tracker import moving_ball_candidates, track_basketball_and_events
from app.pipeline.base import PipelineCancelledError, register_model_version, update_job_progress
from app.pipeline.court_alignment import align_homographies
from app.pipeline.court_calibration import (
    COURT_SPECS,
    attempt_auto_court_calibration,
    estimate_court_visibility_ratio,
    get_court_keypoint_calibrator,
    project_point_to_court,
    propagate_homographies_with_camera_motion,
    standardize_offense_right,
)
from app.pipeline.detector import Detection, get_detector
from app.pipeline.drive_continuity import recover_drive_releases, relabel_replay_boxes
from app.pipeline.effective_tracks import effective_tracks, nearest_sample
from app.pipeline.exporter import render_board_keyframes_for_ai
from app.pipeline.formations import recognize_formations
from app.pipeline.local_matchups import local_matchups
from app.pipeline.gemini_service import analyze_possession_with_gemini
from app.pipeline.jersey_color import JerseyColorModel, chest_pixels, ground_pixels
from app.pipeline.jersey_crossings import repair_jersey_crossings, split_identity_conflicts
from app.pipeline.jersey_numbers import conflicting_jerseys, read_numbers, undo_swaps
from app.pipeline.ocr_identity import _get_rapidocr, match_unassigned_rosters, propose_player_identity
from app.pipeline.player_recovery import recover_player_detections, restore_visible_players
from app.pipeline.referee_crossings import exclude_referee_crossings
from app.pipeline.possession_context import (
    CONTEXT_CORRECTION,
    MIN_EVIDENCE,
    OTHER_SIDE,
    direction_from_parquet,
    direction_from_tracks,
    fields_set_by_person,
    offense_evidence,
    restandardize,
)
from app.pipeline.scene_detector import detect_scenes_and_possessions, parse_broadcast_scorebug
from app.pipeline.shot_flight import drop_static_balls
from app.pipeline.spatiotemporal_imputer import reconnect_and_impute_tracks
from app.pipeline.tactical_rules import analyze_possession_rules
from app.pipeline.team_classifier import classify_tracks_by_team, hex_to_rgb
from app.pipeline.play_breakdown import build_play_breakdowns
from app.pipeline.track_continuity import match_previous_tracks
from app.pipeline.tracker import ByteTrackReID, load_tracks_parquet, project_and_smooth_tracks, save_tracks_parquet
from app.pipeline.video_ingest import (
    generate_browser_proxy,
    generate_thumbnail,
    needs_browser_proxy,
    probe_video,
    sample_video_frames,
)


def _get_homographies_for_possession(
    db: Session,
    video_id: str,
    possession_id: str,
    frames: list[tuple[float, int, np.ndarray, float]] | None = None,
) -> tuple[dict[float, tuple[np.ndarray, float]], float | None]:
    """Load saved manual/auto keyframe calibrations for a possession (or video fallback) and propagate."""
    cals = (
        db.query(CourtCalibration)
        .filter(
            CourtCalibration.video_id == video_id,
            (CourtCalibration.possession_id == possession_id) | (CourtCalibration.possession_id.is_(None)),
            CourtCalibration.is_valid == True,  # noqa: E712
            CourtCalibration.homography_json.is_not(None),
        )
        .order_by(CourtCalibration.timestamp.asc())
        .all()
    )
    if not cals:
        return {}, None

    # Prefer manual calibrations over auto when both exist at similar timestamps
    manual = [c for c in cals if c.method == "manual"]
    chosen = manual if manual else cals
    kf_list = [(float(c.timestamp), np.asarray(c.homography_json, dtype=np.float64)) for c in chosen if c.homography_json]
    avg_conf = float(np.mean([float(c.confidence or 0.7) for c in chosen]))

    if frames and len(frames) > 0:
        prop = propagate_homographies_with_camera_motion(
            [(ts, img) for ts, _fi, img, _sc in frames],
            kf_list,
            scale_to_orig=float(frames[0][3]),
        )
        return prop, round(avg_conf, 4)

    return {ts: (H, avg_conf) for ts, H in kf_list}, round(avg_conf, 4)


def _align_auto_calibration(
    db: Session,
    video: Video,
    possession: Possession,
    frames: list[tuple[float, int, np.ndarray, float]],
    detections_by_ts: dict[float, list[Detection]],
    homographies_by_ts: dict[float, tuple[np.ndarray, float]],
    court_standard: str,
) -> dict[float, tuple[np.ndarray, float]]:
    """Fit an automatic calibration to all visible court lines. A manual calibration is left as the person set it."""
    cals = (
        db.query(CourtCalibration)
        .filter(
            CourtCalibration.video_id == video.id,
            (CourtCalibration.possession_id == possession.id) | (CourtCalibration.possession_id.is_(None)),
            CourtCalibration.is_valid.is_(True),
            CourtCalibration.homography_json.is_not(None),
        )
        .all()
    )
    if any(c.method == "manual" for c in cals):
        return homographies_by_ts
    aligned = align_homographies(
        frames, detections_by_ts, homographies_by_ts, [float(c.timestamp) for c in cals], court_standard
    )
    for c in cals:
        if c.possession_id == possession.id and float(c.timestamp) in aligned:
            c.homography_json = aligned[float(c.timestamp)][0].tolist()
    db.commit()
    return aligned


def run_possession_detection_and_tracking(
    db: Session,
    video: Video,
    possession: Possession,
    *,
    mode: str = "balanced",
    sample_fps: float | None = None,
    max_width: int | None = None,
    auto_calibrate: bool = True,
    run_ocr: bool = True,
    run_ball_tracking: bool = True,
    job_id: str | None = None,
) -> dict[str, Any]:
    """Run CV stages (court calibration, player detection, ByteTrack, team classification,
    OCR identity, basketball tracking, 2D projection) for a single possession.
    """
    settings = get_settings()
    preset = settings.preset_config(mode)
    fps_use = float(sample_fps or preset["sample_fps"])
    width_use = int(max_width or preset["max_width"])

    source_video = Path(video.proxy_path) if (video.proxy_path and Path(video.proxy_path).exists()) else Path(video.file_path)
    game = db.get(Game, video.game_id) if video.game_id else None
    court_standard = game.court_standard if game else "NBA"

    update_job_progress(db, job_id, stage="sample_frames", progress=22.0, message=f"Sampling frames ({fps_use:.1f} FPS, max {width_use}px)...", stage_status="running")
    frames = sample_video_frames(
        source_video,
        start_time=possession.start_time,
        end_time=possession.end_time,
        sample_fps=fps_use,
        max_width=width_use,
    )
    if not frames:
        raise RuntimeError(f"No video frames could be sampled in range [{possession.start_time}, {possession.end_time}].")
    # Trim trailing close-up reaction cutaways (vis < 0.16) if the possession has ample live court frames
    if len(frames) >= 15:
        vis_vals = [estimate_court_visibility_ratio(fr) for _ts, _fi, fr, _sc in frames]
        if sum(1 for v in vis_vals if v >= 0.22) >= 10:
            t0_live = float(frames[0][0])
            cut_idx = len(frames)
            # Detect first sustained cutaway drop after >= 2.0s of live gameplay (handles close-ups with court-colored blur!)
            for fi in range(10, len(frames) - 1):
                if float(frames[fi][0]) - t0_live >= 2.0 and vis_vals[fi] < 0.16 and vis_vals[fi + 1] < 0.16:
                    cut_idx = fi
                    break
            if cut_idx < len(frames):
                frames = frames[:cut_idx]
            else:
                last_live = len(frames) - 1
                while last_live >= 10 and vis_vals[last_live] < 0.14:
                    last_live -= 1
                if last_live < len(frames) - 1:
                    frames = frames[: last_live + 1]
    update_job_progress(db, job_id, stage="sample_frames", progress=30.0, message=f"Sampled {len(frames)} frames.", stage_status="completed")

    # Stage: Court Calibration (use existing manual calibration first; attempt auto only if none exists)
    update_job_progress(db, job_id, stage="court_calibration", progress=34.0, message="Checking/estimating court Homography calibration...", stage_status="running")
    homographies_by_ts, cal_conf = _get_homographies_for_possession(db, video.id, possession.id, frames=frames)
    if not homographies_by_ts and auto_calibrate:
        # Sample up to 14 evenly spaced candidate keyframes (~every 0.5s) across the possession so multi-arena
        # painted-key calibration (`opencv-painted-key-v3`) or RF-DETR can anchor the cleanest, least-occluded
        # keyframes on BOTH halves of full-court fast breaks (keeping the unanchored mid-court pan gap minimal!).
        if len(frames) >= 14:
            kf_idxs = sorted({int(round(i * (len(frames) - 1) / 13.0)) for i in range(14)})
        elif len(frames) >= 6:
            kf_idxs = sorted({int(round(i * (len(frames) - 1) / 5.0)) for i in range(6)})
        elif len(frames) >= 3:
            kf_idxs = [0, len(frames) // 2, len(frames) - 1]
        else:
            kf_idxs = [len(frames) // 2]

        # Run fast OpenCV/RF-DETR auto-calibration first; verify rim ground-projection on surviving painted-key hits
        det_rim = get_detector(mode=mode)
        cand_results: list[tuple[int, float, int, float, Any]] = []
        # If a player hid a corner at every keyframe, try the intervening
        # frames once. Require independent rim support on these extra probes.
        extra = [(i + j) // 2 for i, j in zip(kf_idxs, kf_idxs[1:]) if j > i + 1]
        for ki in kf_idxs + extra:
            retry = ki not in kf_idxs
            if retry and (cand_results or not det_rim.has_native_basketball_classes):
                break
            kf_ts, kf_idx, kf_frame, kf_scale = frames[ki]
            auto_res = attempt_auto_court_calibration(kf_frame, court_standard=court_standard, rim_bbox=None)
            if auto_res and auto_res.is_valid:
                painted = auto_res.method_version.startswith("opencv-painted-key-")
                if retry and not painted:
                    continue
                if painted and det_rim.has_native_basketball_classes:
                    rdets = [d for d in det_rim.detect(kf_frame, scale_to_orig=1.0) if d.label == "rim" and d.score >= 0.40]
                    if not rdets and (retry or auto_res.method_version == "opencv-painted-key-pale-v1"):
                        continue
                    if rdets:
                        rim_box = max(rdets, key=lambda d: d.score).bbox
                        verified = attempt_auto_court_calibration(kf_frame, court_standard=court_standard, rim_bbox=rim_box)
                        if not (verified and verified.is_valid and verified.method_version.startswith("opencv-painted-key-")):
                            continue
                        auto_res = verified
                cand_results.append((ki, kf_ts, kf_idx, kf_scale, auto_res))

        # Prefer high-precision landmark calibrations (`rfdetr-*` / `opencv-painted-key-v3`) over coarse broadcast hulls
        high_prec = [c for c in cand_results if c[4].method_version != "opencv-court-broadcast-v2"]
        chosen_cands = high_prec if high_prec else cand_results[:1]
        # Per court side (left vs right), pick up to 2 well-spaced clean keyframes: the highest-confidence frame
        # PLUS the boundary frame closest to the opposite half-court (minimizing any mid-court fast-break pan gap!).
        if high_prec and len(high_prec) > 2:
            by_side: dict[str, list[tuple[int, float, int, float, Any]]] = {}
            for c in high_prec:
                side_k = "left" if (c[4].landmark_ids and c[4].landmark_ids[0].startswith("lp_")) else "right"
                by_side.setdefault(side_k, []).append(c)
            chosen_cands = []
            has_both_sides = len(by_side) >= 2
            side_order = sorted(by_side.keys(), key=lambda sk: float(np.mean([x[1] for x in by_side[sk]])))
            for s_idx, side_k in enumerate(side_order):
                side_list = by_side[side_k]
                best_c = max(side_list, key=lambda item: item[4].confidence)
                picked = [best_c]
                if len(side_list) >= 2:
                    if has_both_sides:
                        # Earlier half-court: prefer the LATEST clean keyframe (closest to mid-court transition);
                        # Later half-court: prefer the EARLIEST clean keyframe (closest to mid-court transition).
                        boundary_c = max(side_list, key=lambda item: item[1]) if s_idx == 0 else min(side_list, key=lambda item: item[1])
                        if abs(boundary_c[1] - best_c[1]) >= 0.35:
                            picked.append(boundary_c)
                    if len(picked) < 2:
                        others = [x for x in side_list if abs(x[1] - best_c[1]) >= 0.8]
                        if others:
                            picked.append(max(others, key=lambda item: item[4].confidence))
                chosen_cands.extend(picked)
            chosen_cands.sort(key=lambda item: item[1])

        auto_kfs: list[tuple[float, np.ndarray]] = []
        auto_confs: list[float] = []
        for _ki, kf_ts, kf_idx, kf_scale, auto_res in chosen_cands:
            S = np.diag([1.0 / kf_scale, 1.0 / kf_scale, 1.0])
            H_orig = auto_res.H @ S
            H_orig /= H_orig[2, 2]
            cal_row = CourtCalibration(
                video_id=video.id,
                possession_id=possession.id,
                timestamp=kf_ts,
                frame_index=kf_idx,
                method="auto",
                court_standard=court_standard,
                image_points_json=[[round(pt[0] * kf_scale, 2), round(pt[1] * kf_scale, 2)] for pt in auto_res.image_points],
                court_points_json=auto_res.court_points,
                landmark_ids_json=auto_res.landmark_ids,
                homography_json=H_orig.tolist(),
                reprojection_error_px=auto_res.reprojection_error_px,
                reprojection_error_ft=auto_res.reprojection_error_ft,
                visible_polygon_court_json=auto_res.visible_polygon_court,
                confidence=auto_res.confidence,
                is_valid=auto_res.is_valid,
                model_version=auto_res.method_version,
            )
            db.add(cal_row)
            auto_kfs.append((kf_ts, H_orig))
            auto_confs.append(auto_res.confidence)
        if auto_kfs:
            db.commit()
            homographies_by_ts = propagate_homographies_with_camera_motion(
                [(ts, img) for ts, _fi, img, _sc in frames],
                auto_kfs,
                scale_to_orig=float(frames[0][3]),
            )
            cal_conf = round(float(np.mean(auto_confs)), 4)
    update_job_progress(
        db,
        job_id,
        stage="court_calibration",
        progress=42.0,
        message=f"Court calibration {'active' if homographies_by_ts else 'not set (manual 4-point calibration available)'}.",
        stage_status="completed",
    )

    away_is_offense = bool(game and possession.offensive_team_id and possession.offensive_team_id == game.away_team_id)
    off_color_hex = (game.away_jersey_color if away_is_offense else game.home_jersey_color) if game else None
    def_color_hex = (game.home_jersey_color if away_is_offense else game.away_jersey_color) if game else None

    # Stage: Player & Basketball Detection + ByteTrack
    update_job_progress(db, job_id, stage="detect_track", progress=45.0, message="Running player & basketball detection + ByteTrack...", stage_status="running")
    detector = get_detector(mode=mode)
    register_model_version(
        db,
        component="detector",
        name=detector.model_name,
        version=detector.model_version,
        license_name=detector.license_name,
        weights_path=detector.weights_path,
        config={
            "backend": detector.backend_name,
            "native_basketball_classes": detector.has_native_basketball_classes,
            "sample_fps": fps_use,
            "max_width": width_use,
        },
    )
    register_model_version(
        db,
        component="tracker",
        name="ByteTrack-Kalman-ReID",
        version="1.7.0",
        license_name="MIT (algorithm clean-room implementation)",
        config={"max_interp_gap_s": 1.2, "cielab_reid_gate": True},
    )

    detections_by_ts: dict[float, list[Detection]] = {}
    total_f = len(frames)
    chests: list[np.ndarray] = []
    grounds: list[np.ndarray] = []
    for idx, (ts, _fidx, frame, scale_to_orig) in enumerate(frames):
        dets = detector.detect(frame, scale_to_orig=scale_to_orig)
        detections_by_ts[ts] = dets
        if idx % max(1, total_f // 40) == 0:
            players = [d for d in dets if d.label == "person" and d.score >= 0.42]
            chests += [chest_pixels(frame, d.bbox, scale_to_orig) for d in players]
            grounds += [ground_pixels(frame, d.bbox, scale_to_orig) for d in players]
        if idx % max(1, total_f // 8) == 0:
            pct = 45.0 + 25.0 * (idx / max(1, total_f))
            update_job_progress(db, job_id, stage="detect_track", progress=pct, message=f"Detected frame {idx + 1}/{total_f}...")
    detections_by_ts = drop_static_balls(detections_by_ts)
    if homographies_by_ts:
        update_job_progress(db, job_id, stage="detect_track", progress=70.0, message="Fitting the camera to the court lines...")
        homographies_by_ts = _align_auto_calibration(
            db, video, possession, frames, detections_by_ts, homographies_by_ts, court_standard
        )
    jersey_colors = JerseyColorModel.fit(off_color_hex, def_color_hex, chests, grounds)
    tracker = ByteTrackReID(jersey_colors=jersey_colors)
    for ts, fidx, frame, scale_to_orig in frames:
        tracker.update(ts, fidx, frame, detections_by_ts[ts], scale_to_orig=scale_to_orig)

    tracks = tracker.finalize(min_points=2 if total_f < 10 else 3)
    if run_ocr:
        read_numbers(tracks, _get_rapidocr())
        tracks = undo_swaps(tracks, min_points=2 if total_f < 10 else 3)
    tracks = project_and_smooth_tracks(
        tracks,
        homographies_by_ts,
        offensive_direction=possession.offensive_direction,
        court_standard=court_standard,
    )
    update_job_progress(db, job_id, stage="detect_track", progress=72.0, message=f"Tracked {len(tracks)} candidate player trajectories.", stage_status="completed")

    # Stage: Team Color Classification (respects whether home or away team has possession!)
    update_job_progress(db, job_id, stage="team_classification", progress=75.0, message="Classifying teams by upper-torso jersey colors...", stage_status="running")
    spec = COURT_SPECS.get(court_standard.upper(), COURT_SPECS["NBA"])
    team_map = classify_tracks_by_team(
        tracks,
        home_color_hex=off_color_hex,
        away_color_hex=def_color_hex,
        court_length=spec["length"],
        court_width=spec["width"],
        has_native_basketball_classes=detector.has_native_basketball_classes,
    )
    # Keep the jersey cluster separate from who has the ball. A manual
    # choice takes priority over either automatic estimate.
    colors_known = (hex_to_rgb(off_color_hex) is not None and hex_to_rgb(def_color_hex) is not None
                    and hex_to_rgb(off_color_hex) != hex_to_rgb(def_color_hex))
    possession_known = bool(possession.offensive_team_id)
    set_by_person = fields_set_by_person(db, possession.id)
    sides = {tnum: a.team_side for tnum, a in team_map.items()}
    if "offensive_direction" not in set_by_person:
        direction = direction_from_tracks(tracks, sides, court_standard)
        if direction and direction != possession.offensive_direction:
            possession.offensive_direction = direction
            restandardize(tracks, direction, court_standard)
    if "offensive_team_id" not in set_by_person:
        evidence = offense_evidence(
            tracks, sides, detections_by_ts, possession.offensive_direction, court_standard,
            highlight=possession.source_type == "HIGHLIGHTS" and detector.has_native_basketball_classes,
        )
        if abs(evidence) < MIN_EVIDENCE and not detector.has_native_basketball_classes:
            # Generic COCO often misses the ball. Require a moving candidate.
            evidence = offense_evidence(tracks, sides, moving_ball_candidates(frames),
                                        possession.offensive_direction, court_standard)
        possession_known = possession_known or abs(evidence) >= MIN_EVIDENCE
        if evidence <= -MIN_EVIDENCE:
            for a in team_map.values():
                a.team_side = OTHER_SIDE.get(a.team_side, a.team_side)
            away_is_offense = not away_is_offense
        # Only the jersey colors tie a cluster of players to the home or away team
        if game and colors_known and possession_known:
            teams = (game.away_team_id, game.home_team_id) if away_is_offense else (game.home_team_id, game.away_team_id)
            possession.offensive_team_id, possession.defensive_team_id = teams
    db.commit()
    update_job_progress(db, job_id, stage="team_classification", progress=79.0, message="Team clustering complete.", stage_status="completed")

    highlight = possession.source_type == "HIGHLIGHTS" and detector.has_native_basketball_classes
    before_cap = []
    # Stage 1B: Bidirectional Spatio-Temporal Occlusion Recovery & Track Reconnection (court-space 5v5)
    if homographies_by_ts:
        pre_side_by_num = {tnum: assign.team_side for tnum, assign in team_map.items()}
        tracks, _, st_stats = reconnect_and_impute_tracks(
            tracks,
            pre_side_by_num,
            [ts for ts, _fi, _im, _sc in frames],
            offensive_direction=possession.offensive_direction,
            court_standard=court_standard,
            before_cap=before_cap if highlight and possession_known else None,
        )
        register_model_version(
            db,
            component="spatiotemporal_imputer",
            name=st_stats.model_backend,
            version=st_stats.model_version,
            license_name="MIT (Project Internal) / BSD-3-Clause (scikit-learn)",
            config={
                "tracks_reconnected": st_stats.tracks_reconnected,
                "occluded_points_imputed": st_stats.occluded_points_imputed,
            },
        )

    replay_sides = {n: "unknown" if not possession_known and a.team_side in OTHER_SIDE else a.team_side
                    for n, a in team_map.items()}
    referee_positions = 0
    if highlight:
        tracks, before_cap, referee_positions = exclude_referee_crossings(
            tracks, before_cap, replay_sides, detections_by_ts,
        )
    kept_tracks = [t for t in tracks if replay_sides.get(t.track_num) != "bench_or_crowd"]
    # Second-pass boxes are for positional analysis and replay. Keep the
    # original action/pose tracks as inputs to the ball and event models.
    replay_tracks, reacquired = recover_player_detections(
        frames, detections_by_ts, kept_tracks, homographies_by_ts,
        replay_sides, possession.offensive_direction, court_standard,
    )
    crops = None
    crop_positions = 0
    crop_ball_times = set()
    if highlight:
        crops = HighlightCrops(frames, detector)
        replay_tracks, crop_positions = recover_player_detections(
            frames, detections_by_ts, replay_tracks, homographies_by_ts,
            replay_sides, possession.offensive_direction, court_standard, crops=crops,
        )
        reacquired += crop_positions
    restored = 0
    if before_cap:
        replay_tracks, restored = restore_visible_players(
            replay_tracks, before_cap, replay_sides, frames, homographies_by_ts, court_standard,
        )

    # Use only original observations to resolve identities. Apply the same
    # changes to the replay after recovery so no detector evidence is lost.
    swaps = continuations = 0
    parents = {}
    if highlight and run_ocr and possession_known:
        kept_tracks, replay_tracks, parents, swaps, continuations = repair_jersey_crossings(
            kept_tracks, replay_tracks, replay_sides, frames,
        )
        for child, parent in parents.items():
            team_map[child] = replace(team_map[parent], track_num=child)
            replay_sides[child] = replay_sides[parent]
    tracks = list(kept_tracks)
    existing = {tr.track_num for tr in tracks}
    tracks.extend(tr for tr in replay_tracks if tr.track_num not in existing)
    replay_by_num = {tr.track_num: tr for tr in replay_tracks}
    team_map = {t.track_num: team_map[t.track_num] for t in tracks if t.track_num in team_map}

    # Load game rosters for OCR matching
    roster_by_team: dict[str, list[dict[str, Any]]] = {}
    if game:
        nba = (video.metadata_json or {}).get("nba")
        event = nba_game.match(nba, possession).get("event") if nba else None
        roster_rows = db.query(Roster).filter(Roster.game_id == game.id).all()
        for rr in roster_rows:
            pl = db.get(Player, rr.player_id)
            if pl:
                side = "home" if rr.team_id == game.home_team_id else "away"
                floor = event["lineup"][side] if event else None
                if floor and pl.nba_player_id not in floor:
                    continue
                roster_by_team.setdefault(rr.team_id, []).append(
                    {
                        "player_id": pl.id,
                        "full_name": pl.full_name,
                        "short_name": pl.short_name,
                        "jersey_number": rr.jersey_number or pl.jersey_number,
                    }
                )

    update_job_progress(db, job_id, stage="ocr_identity", progress=81.0, message="Running multi-frame jersey OCR & roster matching...", stage_status="running")
    previous = match_previous_tracks(db, possession, tracks)
    confirmed = {row.track_id: row for row in db.query(PlayerIdentity).join(PlayerTrack).filter(
        PlayerIdentity.possession_id == possession.id, PlayerIdentity.is_confirmed.is_(True),
        PlayerTrack.is_deleted.is_(False)).order_by(PlayerIdentity.updated_at)}
    reused = set()
    track_id_map: dict[int, str] = {}
    side_counters = {"offense": 0, "defense": 0, "referee": 0, "unknown": 0}

    conflicts = conflicting_jerseys(
        tracks, {num: assignment.team_side for num, assignment in team_map.items()}
    ) if run_ocr else set()
    if swaps or parents:
        conflicts.update(conflicting_jerseys(replay_tracks, replay_sides))
        conflicts.update(split_identity_conflicts(replay_tracks, replay_sides, parents))
    pending_id_rows: list[tuple[PlayerIdentity, PlayerTrack, str, int]] = []
    for tr in tracks:
        assign = team_map.get(tr.track_num)
        side = assign.team_side if assign else "unknown"
        if side == "bench_or_crowd":
            # Exclude off-court spectators / bench players from active tactical board tracks
            continue
        side_counters[side] = side_counters.get(side, 0) + 1
        slot_num = side_counters[side]
        team_id_for_track = possession.offensive_team_id if side == "offense" else (possession.defensive_team_id if side == "defense" else None)

        if not possession_known and side in OTHER_SIDE:
            # A known uniform does not tell us who has possession.
            if game and colors_known:
                team_id_for_track = game.home_team_id if side == "offense" else game.away_team_id
            side = "unknown"

        old = previous.get(tr.track_num)
        if old and (old.team_id != team_id_for_track or (not old.team_id and old.team_side != side)):
            old = None
        board_track = replay_by_num.get(tr.track_num, tr)
        values = dict(
            possession_id=possession.id,
            video_id=video.id,
            track_num=tr.track_num,
            team_side=side,
            team_id=team_id_for_track,
            team_color_hex=assign.team_color_hex if assign else "#3b82f6",
            color_label=assign.color_label if assign else "Blue",
            start_time=board_track.points[0].timestamp,
            end_time=board_track.points[-1].timestamp,
            frame_count=len(board_track.points),
            avg_detection_confidence=round(float(np.mean([p.detection_confidence for p in board_track.points])), 4),
            model_version=f"{detector.model_name}:{detector.model_version}",
        )
        if old:
            pt_row = old
            reused.add(old.id)
            for key, value in values.items():
                setattr(pt_row, key, value)
        else:
            pt_row = PlayerTrack(**values)
            db.add(pt_row)
            db.flush()
        track_id_map[tr.track_num] = pt_row.id
        if pt_row.id in confirmed:
            ident = confirmed[pt_row.id]
            pending_id_rows.append((ident, pt_row, pt_row.color_label, slot_num))
            continue

        opp_team_id_for_track = possession.defensive_team_id if side == "offense" else (possession.offensive_team_id if side == "defense" else None)
        prop = propose_player_identity(
            tr,
            team_side=side,
            color_label=assign.color_label if assign else "Blue",
            slot_index=slot_num,
            roster_entries=roster_by_team.get(team_id_for_track or "", []),
            jersey_conflict=tr.track_num in conflicts,
            opponent_roster_entries=roster_by_team.get(opp_team_id_for_track or "", []),
            run_ocr=run_ocr,
        )
        id_row = PlayerIdentity(
            track_id=pt_row.id,
            possession_id=possession.id,
            player_id=prop.player_id,
            display_name=prop.display_name,
            jersey_number=prop.jersey_number,
            team_id=team_id_for_track,
            start_time=pt_row.start_time,
            end_time=pt_row.end_time,
            source=prop.source,
            identity_confidence=prop.confidence,
            ocr_votes_json=prop.ocr_votes,
            is_confirmed=False,
        )
        pending_id_rows.append((id_row, pt_row, assign.color_label if assign else "Blue", slot_num))

    # Retain matching IDs so manual board edits still refer to the correct player.
    unmatched_names = [ident.display_name for tid, ident in confirmed.items() if tid not in reused]
    db.query(PlayerIdentity).filter(PlayerIdentity.possession_id == possession.id,
        PlayerIdentity.id.notin_([confirmed[k].id for k in reused if k in confirmed])).delete()
    db.query(PlayerTrack).filter(PlayerTrack.possession_id == possession.id,
        PlayerTrack.id.notin_(list(track_id_map.values()))).delete()
    db.query(BallTrack).filter_by(possession_id=possession.id).delete()
    db.query(PossessionEvent).filter(PossessionEvent.possession_id == possession.id, PossessionEvent.source != "manual").delete()
    db.query(ShotEvent).filter(ShotEvent.possession_id == possession.id, ShotEvent.source != "manual").delete()

    # Check both player and jersey, including every earlier non-overlapping fragment.
    claimed = {}
    for ident, pt, color, slot in sorted(pending_id_rows, key=lambda item: (
        bool(item[0].is_confirmed), item[0].identity_confidence or 0, item[1].frame_count), reverse=True):
        team = pt.team_id or pt.team_side
        keys = [(team, field, value) for field, value in (("player", ident.player_id), ("jersey", ident.jersey_number))
                if value and team not in ("unknown", "referee")]
        conflict = any(min(pt.end_time, prev.end_time) - max(pt.start_time, prev.start_time) > 0.3
                       for key in keys for prev in claimed.get(key, []))
        if conflict and not ident.is_confirmed:
            prefix = "A" if pt.team_side == "offense" else "B"
            ident.player_id = ident.jersey_number = None
            ident.display_name = f"{color} #{prefix}{slot}"
            ident.source, ident.identity_confidence = "anonymous_fallback", 0.0
        else:
            for key in keys:
                claimed.setdefault(key, []).append(pt)
        db.add(ident)

    if (run_ocr and game and not colors_known
            and not possession.offensive_team_id and not possession.defensive_team_id
            and not {"offensive_team_id", "defensive_team_id"}.intersection(set_by_person)):
        match_unassigned_rosters(
            [(identity, player) for identity, player, _, _ in pending_id_rows],
            roster_by_team, game.home_team_id, game.away_team_id,
            clusters={num: assignment.team_side for num, assignment in team_map.items()},
        )

    parquet_path = settings.data_dir / "tracks" / f"{possession.id}.parquet"
    save_tracks_parquet(parquet_path, track_id_map, replay_tracks)
    possession.tracking_parquet_path = str(parquet_path)
    possession.status = "tracked"
    db.commit()
    update_job_progress(db, job_id, stage="ocr_identity", progress=86.0, message=f"Saved {len(replay_tracks)} active on-court tracks.", stage_status="completed")

    # Stage: Basketball Tracking (Shot-Flight Lock) & Layer-2 Action Recognition
    if run_ball_tracking:
        update_job_progress(db, job_id, stage="ball_tracking", progress=88.0, message="Tracking basketball with Shot-Flight Lock & recognizing Layer-2 actions...", stage_status="running")
        team_side_by_num = {t.track_num: replay_sides.get(t.track_num, "unknown") for t in kept_tracks}
        ball_frames, ball_events = track_basketball_and_events(
            frames,
            detections_by_ts,
            kept_tracks,
            homographies_by_ts,
            team_side_by_num=team_side_by_num,
            court_standard=court_standard,
            offensive_direction=possession.offensive_direction,
            has_native_basketball_detector=detector.has_native_basketball_classes,
            highlight=possession.source_type == "HIGHLIGHTS",
        )

        if possession.source_type == "HIGHLIGHTS" and detector.has_native_basketball_classes:
            recover_contacts(
                frames, detections_by_ts, kept_tracks, team_side_by_num,
                ball_frames, ball_events, detector, source_video,
            )

            if run_ocr and any(e.event_type == "shot" and e.actor_track_num is None for e in ball_events):
                protected = {c.payload_json.get("track_id") for c in db.query(ManualCorrection).filter_by(
                    possession_id=possession.id, is_active=True,
                ) if c.payload_json}
                jerseys = {pt.track_num: ident.jersey_number for ident, pt, _, _ in pending_id_rows
                           if not ident.is_confirmed and ident.source != "manual" and pt.id not in protected}
                moves = recover_drive_releases(
                    frames, detections_by_ts, kept_tracks, team_side_by_num, jerseys, ball_events, source_video,
                    replay_tracks=replay_tracks,
                )
                if moves:
                    replay_tracks = relabel_replay_boxes(replay_tracks, moves)
                    affected = set(moves.values()) | {n for n, _ in moves}
                    changed = {t.track_num: t for t in replay_tracks if t.track_num in affected}
                    for ident, pt, _, _ in pending_id_rows:
                        if pt.track_num in changed:
                            points = changed[pt.track_num].points
                            pt.start_time = ident.start_time = points[0].timestamp
                            pt.end_time = ident.end_time = points[-1].timestamp
                            pt.frame_count = len(points)
                            pt.avg_detection_confidence = round(float(np.mean([p.detection_confidence for p in points])), 4)
                    save_tracks_parquet(parquet_path, track_id_map, replay_tracks)

        # Optional verified broadcast scorebug delta:
        # 1. Check in-clip start vs end scorebug OCR (catches makes updated inside clip, e.g. P002 0-0 -> 0-3!)
        # 2. Fallback to next chronological possession in the same quarter (catches delayed TV scorebug updates!)
        offensive_score_delta: int | None = None
        if game and possession.offensive_team_id and len(frames) >= 4:
            # Sample up to 3 frames near start and 3 frames near end so a single mid-cut/fade frame
            # never drops a genuine in-clip scorebug update (e.g. PHI 72-75 -> 72-77)!
            start_idxs = sorted({0, min(3, len(frames) - 1), min(6, len(frames) - 1)})
            end_idxs = sorted({len(frames) - 1, max(0, len(frames) - 4), max(0, len(frames) - 7)}, reverse=True)
            sb_start_cands = [parse_broadcast_scorebug(frames[i][2]) for i in start_idxs]
            sb_end_cands = [parse_broadcast_scorebug(frames[i][2]) for i in end_idxs]
            sb_start = next((s for s in sb_start_cands if s.has_scorebug and s.score_left is not None and s.score_right is not None), sb_start_cands[0])
            sb_end = next((s for s in sb_end_cands if s.has_scorebug and s.score_left is not None and s.score_right is not None), sb_end_cands[0])
            if (
                sb_start.has_scorebug
                and sb_end.has_scorebug
                and sb_start.score_left is not None
                and sb_start.score_right is not None
                and sb_end.score_left is not None
                and sb_end.score_right is not None
                and (sb_start.quarter is None or sb_end.quarter is None or sb_start.quarter == sb_end.quarter)
            ):
                if possession.offensive_team_id == game.away_team_id:
                    d_in = int(sb_end.score_left) - int(sb_start.score_left)
                else:
                    d_in = int(sb_end.score_right) - int(sb_start.score_right)
                if d_in in (2, 3):
                    offensive_score_delta = d_in

            # 1b. Same-possession delayed TV scorebug lookahead (+1.2s / +2.4s past live clip end):
            # ESPN/TNT often clicks +2/+3 on the bottom scorebug 1.5-2.5s after the make (during the player
            # reaction cutaway). Verify exact same quarter & zero opponent-score jump so we never leak across clips!
            if (
                offensive_score_delta is None
                and sb_start.has_scorebug
                and sb_start.score_left is not None
                and sb_start.score_right is not None
                and (video.duration_seconds or 0.0) > float(frames[-1][0]) + 1.0
            ):
                t_last_live = float(frames[-1][0])
                dur_v = float(video.duration_seconds or 0.0)
                for look_dt in (1.2, 2.3):
                    t_chk = min(dur_v - 0.15, t_last_live + look_dt)
                    if t_chk <= t_last_live + 0.4:
                        continue
                    post_fr = sample_video_frames(source_video, start_time=t_chk, end_time=min(dur_v, t_chk + 0.2), sample_fps=5.0, max_width=width_use)
                    if not post_fr:
                        continue
                    sb_post = parse_broadcast_scorebug(post_fr[0][2])
                    if (
                        sb_post.has_scorebug
                        and sb_post.score_left is not None
                        and sb_post.score_right is not None
                        and (sb_start.quarter is None or sb_post.quarter is None or sb_start.quarter == sb_post.quarter)
                    ):
                        if possession.offensive_team_id == game.away_team_id:
                            d_off = int(sb_post.score_left) - int(sb_start.score_left)
                            d_opp = int(sb_post.score_right) - int(sb_start.score_right)
                        else:
                            d_off = int(sb_post.score_right) - int(sb_start.score_right)
                            d_opp = int(sb_post.score_left) - int(sb_start.score_left)
                        if d_off in (2, 3) and d_opp == 0:
                            offensive_score_delta = d_off
                            break
        if offensive_score_delta is None and game and possession.offensive_team_id and possession.quarter is not None and possession.score_home is not None and possession.score_away is not None:
            next_poss = (
                db.query(Possession)
                .filter(
                    Possession.video_id == video.id,
                    Possession.start_time > possession.start_time + 0.5,
                    Possession.quarter == possession.quarter,
                )
                .order_by(Possession.start_time.asc())
                .first()
            )
            if next_poss and next_poss.score_home is not None and next_poss.score_away is not None:
                if possession.offensive_team_id == game.away_team_id:
                    delta = int(next_poss.score_away) - int(possession.score_away)
                else:
                    delta = int(next_poss.score_home) - int(possession.score_home)
                if delta in (2, 3):
                    offensive_score_delta = delta

        # Map track_id -> matched player_id / display_name so ShotEvent & ActionSequence use real player names
        ident_rows_now = db.query(PlayerIdentity).filter(PlayerIdentity.possession_id == possession.id).all()
        player_id_by_track_id = {ir.track_id: ir.player_id for ir in ident_rows_now if ir.player_id}
        display_name_by_tid = {ir.track_id: ir.display_name for ir in ident_rows_now}
        display_name_by_num = {tnum: display_name_by_tid.get(tid, f"Player #{tnum}") for tnum, tid in track_id_map.items()}

        # Layer-2 Action Recognizer (Shot Type, Shot Zone, Make/Miss, Block, Steal, Rebound, Turnover + ActionSequence)
        l2 = recognize_layer2_actions(
            tracks=kept_tracks,
            detections_by_ts=detections_by_ts,
            ball_frames=ball_frames,
            ball_events=ball_events,
            team_side_by_num=team_side_by_num,
            display_name_by_num=display_name_by_num,
            track_id_by_num=track_id_map,
            offensive_direction=possession.offensive_direction,
            court_standard=court_standard,
            offensive_score_delta=offensive_score_delta,
        )
        register_model_version(
            db,
            component="action_recognizer",
            name=l2.model_name,
            version=l2.model_version,
            license_name="MIT (Project Internal)",
            config={
                "shots_detected": len(l2.shots),
                "blocks_detected": len(l2.blocks),
                "rebounds_detected": len(l2.rebounds),
                "steals_detected": len(l2.steals),
                "action_steps": len(l2.action_sequence),
                "shot_flight_lock": True,
            },
        )

        if crops is not None:
            # Events are locked before recovery. A new observation may improve
            # replay and local geometry, never create a pass, shot or steal.
            crop_ball_times = recover_highlight_ball(
                frames, crops, kept_tracks, team_side_by_num, ball_frames,
                [*ball_events, *l2.cleaned_events], detections_by_ts,
            )
        for bf in ball_frames:
            db.add(
                BallTrack(
                    possession_id=possession.id,
                    timestamp=bf.timestamp,
                    pixel_x=bf.pixel_x,
                    pixel_y=bf.pixel_y,
                    estimated_court_x=bf.estimated_court_x,
                    estimated_court_y=bf.estimated_court_y,
                    ball_handler_track_id=track_id_map.get(bf.ball_handler_track_num) if bf.ball_handler_track_num else None,
                    ball_state=bf.ball_state,
                    is_airborne_estimated=bf.is_airborne_estimated,
                    observation_state=bf.observation_state,
                    confidence=bf.confidence,
                    source="auto_crop" if bf.timestamp in crop_ball_times else "auto",
                )
            )
        for be in l2.cleaned_events:
            db.add(
                PossessionEvent(
                    possession_id=possession.id,
                    event_type=be.event_type,
                    start_time=be.start_time,
                    end_time=be.end_time,
                    actor_track_id=track_id_map.get(be.actor_track_num) if be.actor_track_num else None,
                    target_track_id=track_id_map.get(be.target_track_num) if be.target_track_num else None,
                    court_x=be.court_x,
                    court_y=be.court_y,
                    end_court_x=be.end_court_x,
                    end_court_y=be.end_court_y,
                    is_estimated=be.is_estimated,
                    confidence=be.confidence,
                    evidence=be.evidence,
                    source="layer2",
                )
            )
        for rs in l2.shots:
            sh_tid = track_id_map.get(rs.shooter_track_num) if rs.shooter_track_num is not None else None
            db.add(
                ShotEvent(
                    possession_id=possession.id,
                    shooter_track_id=sh_tid,
                    shooter_player_id=player_id_by_track_id.get(sh_tid) if sh_tid else None,
                    timestamp=rs.timestamp,
                    court_x=rs.court_x,
                    court_y=rs.court_y,
                    shot_type=rs.shot_type,
                    shot_zone=rs.shot_zone,
                    shot_made=rs.shot_made,
                    points=rs.points,
                    confidence=rs.confidence,
                    source="layer2",
                )
            )
        # Update auto possession result only when not already human-confirmed
        if possession.review_status not in ("confirmed", "corrected"):
            if l2.primary_shot is not None and l2.primary_shot.points is not None:
                possession.points_scored = l2.primary_shot.points
            if l2.turnovers and not l2.shots:
                possession.turnover = True
        db.commit()
        update_job_progress(
            db,
            job_id,
            stage="ball_tracking",
            progress=92.0,
            message=f"Tracked {len(ball_frames)} ball frames, {len(l2.shots)} shot(s), {len(l2.cleaned_events)} cleaned Layer-2 events.",
            stage_status="completed",
        )

    return {
        "frames_sampled": len(frames),
        "tracks_count": len(replay_tracks),
        "restored_positions": restored,
        "excluded_referee_positions": referee_positions,
        "jersey_crossings": swaps,
        "jersey_splits": len(parents),
        "jersey_continuations": continuations,
        "reacquired_positions": reacquired,
        "crop_player_positions": crop_positions,
        "crop_ball_observations": len(crop_ball_times),
        "crop_inferences": len(crops.cache) if crops is not None else 0,
        "identities_preserved": len(confirmed.keys() & reused),
        "identities_to_review": unmatched_names,
        "calibrated": bool(homographies_by_ts),
        "calibration_confidence": cal_conf,
    }


def reproject_possession_coordinates(db: Session, possession_id: str) -> dict[str, Any]:
    """Recompute 2D court coordinates & kinematics from saved Parquet foot pixel positions
    whenever court calibration changes — WITHOUT re-running object detection!
    """
    poss = db.get(Possession, possession_id)
    if not poss or not poss.tracking_parquet_path:
        return {"reprojected": False, "reason": "No tracking parquet exists yet."}

    parquet_path = Path(poss.tracking_parquet_path)
    df = load_tracks_parquet(parquet_path)
    if df.empty:
        return {"reprojected": False, "reason": "Tracking parquet is empty."}

    video = db.get(Video, poss.video_id)
    game = db.get(Game, video.game_id) if (video and video.game_id) else None
    court_standard = game.court_standard if game else "NBA"

    # Load saved calibrations (and optionally propagate via camera motion if multiple frames exist)
    homographies_by_ts, cal_conf = _get_homographies_for_possession(db, poss.video_id, poss.id, frames=None)
    if not homographies_by_ts:
        return {"reprojected": False, "reason": "No valid court calibration found."}

    avail_ts = sorted(homographies_by_ts.keys())
    new_cx, new_cy = [], []
    for _, row in df.iterrows():
        ts = float(row["timestamp"])
        nearest_t = min(avail_ts, key=lambda t: abs(t - ts))
        H = homographies_by_ts[nearest_t][0]
        proj = project_point_to_court(H, float(row["foot_x"]), float(row["foot_y"]))
        if proj is None:
            new_cx.append(None)
            new_cy.append(None)
        else:
            new_cx.append(proj[0])
            new_cy.append(proj[1])

    df["court_x"] = new_cx
    df["court_y"] = new_cy
    if "offensive_direction" not in fields_set_by_person(db, poss.id):
        player_ids = {
            tid for (tid,) in db.query(PlayerTrack.id).filter(
                PlayerTrack.possession_id == poss.id, PlayerTrack.is_deleted.is_(False), PlayerTrack.team_side.in_(list(OTHER_SIDE))
            )
        }
        poss.offensive_direction = direction_from_parquet(df, player_ids, court_standard) or poss.offensive_direction
    std = [
        standardize_offense_right(x, y, poss.offensive_direction, court_standard) if x is not None else (None, None)
        for x, y in zip(new_cx, new_cy)
    ]
    df["std_court_x"] = [s[0] for s in std]
    df["std_court_y"] = [s[1] for s in std]

    # Recompute velocities per track
    df["velocity_x"] = 0.0
    df["velocity_y"] = 0.0
    df["speed_fps"] = 0.0
    for tid, idx_list in df.groupby("track_id").groups.items():
        sub = df.loc[idx_list].sort_values("timestamp")
        prev_row = None
        for ridx, row in sub.iterrows():
            if prev_row is not None and pd.notna(row["court_x"]) and pd.notna(prev_row["court_x"]):
                dt = float(row["timestamp"]) - float(prev_row["timestamp"])
                if dt > 1e-4:
                    vx = (float(row["court_x"]) - float(prev_row["court_x"])) / dt
                    vy = (float(row["court_y"]) - float(prev_row["court_y"])) / dt
                    spd = min(36.0, float(np.hypot(vx, vy)))
                    df.at[ridx, "velocity_x"] = round(vx, 3)
                    df.at[ridx, "velocity_y"] = round(vy, 3)
                    df.at[ridx, "speed_fps"] = round(spd, 3)
            prev_row = row

    df.to_parquet(parquet_path, index=False)

    # Reproject ball tracks too
    ball_rows = db.query(BallTrack).filter(BallTrack.possession_id == poss.id).all()
    for br in ball_rows:
        if br.ball_handler_track_id:
            sub = df[(df["track_id"] == br.ball_handler_track_id) & (df["timestamp"] == br.timestamp)]
            if not sub.empty and pd.notna(sub.iloc[0]["court_x"]):
                br.estimated_court_x = round(float(sub.iloc[0]["court_x"]), 3)
                br.estimated_court_y = round(float(sub.iloc[0]["court_y"]), 3)
        elif br.pixel_x is not None and br.pixel_y is not None:
            nearest_t = min(avail_ts, key=lambda t: abs(t - br.timestamp))
            proj = project_point_to_court(homographies_by_ts[nearest_t][0], br.pixel_x, br.pixel_y)
            if proj:
                br.estimated_court_x, br.estimated_court_y = proj
    db.commit()

    # Re-run downstream local rule-based tactical analysis automatically
    run_possession_tactical_analysis(db, poss.id, use_rules=True, use_gemini=False)
    return {"reprojected": True, "rows_updated": len(df), "calibration_confidence": cal_conf}


def get_possession_tracking_payload(db: Session, possession_id: str) -> dict[str, Any]:
    return get_effective_tracking(db, possession_id)[0]


def get_effective_tracking(
    db: Session, possession_id: str, *, apply_edits: bool = True,
) -> tuple[dict[str, Any], pd.DataFrame]:
    """Build the API payload and analysis table from the same corrected samples."""
    poss = db.get(Possession, possession_id)
    if not poss:
        raise ValueError(f"Possession not found: {possession_id}")

    tracks = (
        db.query(PlayerTrack)
        .filter(PlayerTrack.possession_id == possession_id, PlayerTrack.is_deleted == False)  # noqa: E712
        .order_by(PlayerTrack.track_num.asc())
        .all()
    )
    identities = db.query(PlayerIdentity).filter(PlayerIdentity.possession_id == possession_id).all()
    id_by_track: dict[str, PlayerIdentity] = {}
    for ident in identities:
        # Manual confirmed identity takes strict precedence
        existing = id_by_track.get(ident.track_id)
        if existing is None or (ident.is_confirmed and not existing.is_confirmed) or ident.source == "manual":
            id_by_track[ident.track_id] = ident

    track_meta: dict[str, dict[str, Any]] = {}
    for tr in tracks:
        ident = id_by_track.get(tr.id)
        track_meta[tr.id] = {
            "track_id": tr.id,
            "track_num": tr.track_num,
            "team_side": tr.team_side,
            "team_id": tr.team_id,
            "team_color_hex": tr.team_color_hex,
            "color_label": tr.color_label,
            "display_name": ident.display_name if ident else f"Player #{tr.track_num}",
            "jersey_number": ident.jersey_number if ident else None,
            "player_id": ident.player_id if ident else None,
            "identity_source": ident.source if ident else "auto",
            "identity_confidence": ident.identity_confidence if ident else 0.2,
            "is_confirmed": ident.is_confirmed if ident else False,
            "ocr_votes": ident.ocr_votes_json if ident else {},
            "start_time": tr.start_time,
            "end_time": tr.end_time,
            "frame_count": tr.frame_count,
            "avg_detection_confidence": tr.avg_detection_confidence,
        }

    df = load_tracks_parquet(Path(poss.tracking_parquet_path)) if poss.tracking_parquet_path else pd.DataFrame()

    # Load active manual corrections (stored separately from raw AI detections)
    corrections = (
        db.query(ManualCorrection)
        .filter(
            ManualCorrection.possession_id == possession_id,
            ManualCorrection.is_active == True,  # noqa: E712
            ManualCorrection.target_type != CONTEXT_CORRECTION,
        )
        .order_by(ManualCorrection.version.asc())
        .all()
    ) if apply_edits else []

    pos_overrides = []
    ball_overrides = []
    drawings: list[dict[str, Any]] = []
    added_players: list[dict[str, Any]] = []
    deleted_track_ids: set[str] = set()

    for corr in corrections:
        p = corr.payload_json or {}
        if corr.target_type == "player_position" and p.get("track_id") and corr.timestamp is not None:
            pos_overrides.append((str(p["track_id"]), float(corr.timestamp), (float(p["court_x"]), float(p["court_y"]))))
        elif corr.target_type == "ball_position" and corr.timestamp is not None:
            ball_overrides.append((float(corr.timestamp), (float(p["court_x"]), float(p["court_y"]))))
        elif corr.target_type == "drawing":
            drawings.append({"id": corr.id, "timestamp": corr.timestamp, **p})
        elif corr.target_type == "player_add":
            added_players.append({**p, "id": corr.id, "timestamp": corr.timestamp})
        elif corr.target_type == "player_delete" and p.get("track_id"):
            deleted_track_ids.add(str(p["track_id"]))

    game = db.get(Game, poss.game_id) if poss.game_id else None
    standard = game.court_standard if game else "NBA"
    spec = COURT_SPECS.get(standard.upper(), COURT_SPECS["NBA"])
    df = effective_tracks(df, track_meta, added_players, deleted_track_ids, pos_overrides,
                          poss.offensive_direction, standard, poss.start_time, poss.end_time)

    series_by_track: dict[str, list[dict[str, Any]]] = {}
    if not df.empty:
        for tid, grp in df.groupby("track_id"):
            tid_s = str(tid)
            if tid_s in deleted_track_ids or tid_s not in track_meta:
                continue
            pts = []
            for _, row in grp.sort_values("timestamp").iterrows():
                ts = round(float(row["timestamp"]), 4)
                cx = None if pd.isna(row["court_x"]) else float(row["court_x"])
                cy = None if pd.isna(row["court_y"]) else float(row["court_y"])
                scx = None if pd.isna(row["std_court_x"]) else float(row["std_court_x"])
                scy = None if pd.isna(row["std_court_y"]) else float(row["std_court_y"])
                pts.append(
                    {
                        "timestamp": ts,
                        "frame_index": int(row["frame_index"]),
                        "bbox": [float(row["bbox_x1"]), float(row["bbox_y1"]), float(row["bbox_x2"]), float(row["bbox_y2"])],
                        "foot_x": float(row["foot_x"]),
                        "foot_y": float(row["foot_y"]),
                        "court_x": cx,
                        "court_y": cy,
                        "std_court_x": scx,
                        "std_court_y": scy,
                        "speed_fps": float(row["speed_fps"]) if pd.notna(row["speed_fps"]) else 0.0,
                        "direction_deg": float(row["direction_deg"]) if pd.notna(row["direction_deg"]) else None,
                        "confidence": float(row["detection_confidence"]),
                        "observation_state": str(row["observation_state"]),
                        "reacquired": row["observation_state"] == "observed" and bool(row.get("reacquired", False)),
                    }
                )
            series_by_track[tid_s] = pts

    edited_times = {
        tid: [pt["timestamp"] for pt in points]
        for tid, points in series_by_track.items() if any(pt["observation_state"] == "manual" for pt in points)
    }

    def corrected_point(tid, ts):
        points = series_by_track.get(tid, [])
        if tid not in edited_times or ts is None:
            return None
        index = nearest_sample(edited_times[tid], ts)
        if index is not None and points[index]["observation_state"] == "manual":
            return points[index]
        return None

    def rejected_actor(tid):
        return tid in deleted_track_ids or (
            apply_edits and poss.offensive_team_id is not None and track_meta.get(tid, {}).get("team_side") == "defense"
        )

    ball_rows = db.query(BallTrack).filter(BallTrack.possession_id == possession_id).order_by(BallTrack.timestamp.asc()).all()
    ball_frames = []
    times = [br.timestamp for br in ball_rows]
    ball_edits = {nearest_sample(times, ts): xy for ts, xy in ball_overrides}
    for index, br in enumerate(ball_rows):
        handler = br.ball_handler_track_id
        if handler not in track_meta or (br.ball_state in ("dribbling", "held", "shooting") and rejected_actor(handler)):
            handler = None
        location = corrected_point(handler, br.timestamp)
        xy = (location["court_x"], location["court_y"]) if location else (br.estimated_court_x, br.estimated_court_y)
        cx, cy = ball_edits.get(index, xy)
        src = "manual" if index in ball_edits else br.source
        scx, scy = (standardize_offense_right(cx, cy, poss.offensive_direction, standard)
                    if cx is not None and cy is not None else (None, None))
        ball_frames.append(
            {
                "timestamp": br.timestamp,
                "pixel_x": br.pixel_x,
                "pixel_y": br.pixel_y,
                "estimated_court_x": cx,
                "estimated_court_y": cy,
                "std_court_x": scx,
                "std_court_y": scy,
                "ball_handler_track_id": handler,
                "ball_state": br.ball_state,
                "is_airborne_estimated": br.is_airborne_estimated,
                "observation_state": "manual" if src == "manual" else br.observation_state,
                "confidence": br.confidence,
                "source": src,
            }
        )

    events = db.query(PossessionEvent).filter(PossessionEvent.possession_id == possession_id).order_by(PossessionEvent.start_time.asc()).all()
    shot_rows = db.query(ShotEvent).filter(ShotEvent.possession_id == possession_id).order_by(ShotEvent.timestamp.asc()).all()
    shot_list = [
        {
            "id": sr.id,
            "shooter_track_id": sr.shooter_track_id,
            "shooter_player_id": sr.shooter_player_id,
            "timestamp": sr.timestamp,
            "court_x": sr.court_x,
            "court_y": sr.court_y,
            "shot_type": sr.shot_type,
            "shot_zone": sr.shot_zone,
            "shot_made": sr.shot_made,
            "points": sr.points,
            "confidence": sr.confidence,
            "source": sr.source,
        }
        for sr in shot_rows
    ]

    shot_list = [shot for shot in shot_list if not rejected_actor(shot["shooter_track_id"])]
    for shot in shot_list:
        if shot["source"] in ("manual", "human"):
            continue
        point = corrected_point(shot["shooter_track_id"], shot["timestamp"])
        if point:
            shot.update(court_x=point["court_x"], court_y=point["court_y"])
        changed_hoop = any(
            e.event_type == "shot" and abs(e.start_time - shot["timestamp"]) < 0.4
            and e.end_court_x is not None and poss.offensive_direction in ("left", "right")
            and (e.end_court_x < spec["length"] / 2) != (poss.offensive_direction == "left")
            for e in events
        )
        if point or (apply_edits and changed_hoop):
            shot["shot_zone"] = classify_shot_zone(
                shot["court_x"], shot["court_y"], offensive_direction=poss.offensive_direction,
                court_standard=standard,
            )[0]

    event_list = []
    for e in events:
        if e.actor_track_id in deleted_track_ids or e.target_track_id in deleted_track_ids:
            continue
        item = {
            "id": e.id,
            "event_type": e.event_type,
            "start_time": e.start_time,
            "end_time": e.end_time,
            "actor_track_id": e.actor_track_id,
            "target_track_id": e.target_track_id,
            "court_x": e.court_x,
            "court_y": e.court_y,
            "end_court_x": e.end_court_x,
            "end_court_y": e.end_court_y,
            "is_estimated": e.is_estimated,
            "confidence": e.confidence,
            "evidence": e.evidence,
            "source": e.source,
        }
        if apply_edits and e.event_type in ("shot", "pass") and e.source != "manual":
            if rejected_actor(e.actor_track_id) or (e.event_type == "pass" and rejected_actor(e.target_track_id)):
                continue
            point = corrected_point(e.actor_track_id, e.start_time)
            if point:
                item.update(court_x=point["court_x"], court_y=point["court_y"])
            if e.event_type == "pass":
                target = corrected_point(e.target_track_id, e.end_time)
                if target:
                    item.update(end_court_x=target["court_x"], end_court_y=target["court_y"])
            elif poss.offensive_direction in ("left", "right"):
                offset = spec["hoop_offset"]
                item["end_court_x"] = offset if poss.offensive_direction == "left" else spec["length"] - offset
                item["end_court_y"] = spec["width"] / 2
        if e.event_type == "shot" and shot_list:
            match = min(shot_list, key=lambda shot: abs(shot["timestamp"] - e.start_time))
            if abs(match["timestamp"] - e.start_time) <= 0.4:
                for key in ("shot_type", "shot_zone", "shot_made", "points"):
                    item[key] = match[key]
        event_list.append(item)

    calibrations = (
        db.query(CourtCalibration)
        .filter(
            CourtCalibration.video_id == poss.video_id,
            (CourtCalibration.possession_id == poss.id) | (CourtCalibration.possession_id.is_(None)),
            CourtCalibration.is_valid == True,  # noqa: E712
        )
        .order_by(CourtCalibration.timestamp.asc())
        .all()
    )

    payload_out: dict[str, Any] = {
        "possession_id": poss.id,
        "video_id": poss.video_id,
        "start_time": poss.start_time,
        "end_time": poss.end_time,
        "offensive_direction": poss.offensive_direction,
        "has_calibration": len(calibrations) > 0,
        "calibration_confidence": float(np.mean([c.confidence or 0.7 for c in calibrations])) if calibrations else None,
        "visible_polygon_court": calibrations[0].visible_polygon_court_json if calibrations else None,
        "tracks": list(track_meta.values()),
        "trajectories": series_by_track,
        "ball": ball_frames,
        "events": event_list,
        "shots": shot_list,
        "manual_drawings": drawings,
        "manual_added_players": [p for p in added_players if p["id"] not in deleted_track_ids],
        "court_standard": standard,
        "court_length": spec["length"],
        "court_width": spec["width"],
        "manual_corrections_count": len(corrections),
    }
    _annotate_actions(payload_out)
    return payload_out, df


def _annotate_actions(payload_out: dict) -> None:
    action_steps = build_action_sequence_from_tracking_payload(payload_out, court_standard=payload_out["court_standard"])
    payload_out["play_breakdowns"] = build_play_breakdowns(payload_out, action_steps)
    payload_out["action_sequence"] = [s.to_dict() for s in action_steps]
    payload_out["action_lines_zh"] = format_action_sequence(action_steps, lang="zh")
    payload_out["action_lines_en"] = format_action_sequence(action_steps, lang="en")


def _persist_tactical_result(
    db: Session,
    poss: Possession,
    structured: dict[str, Any],
    *,
    source: str,
    model_version: str,
) -> TacticalClassification:
    # Preserve prior classifications in the version history.
    existing_max_ver = (
        db.query(TacticalClassification)
        .filter(TacticalClassification.possession_id == poss.id)
        .count()
    )
    db.query(TacticalClassification).filter(TacticalClassification.possession_id == poss.id).update({"is_active": False})

    off = structured.get("offense", {})
    defn = structured.get("defense", {})
    tc = TacticalClassification(
        possession_id=poss.id,
        version=existing_max_ver + 1,
        source=source,
        is_active=True,
        offensive_alignment=(off.get("alignment") or {}).get("label", "Unknown"),
        offensive_system=(off.get("system") or {}).get("label", "Unknown"),
        offensive_system_is_candidate=bool((off.get("system") or {}).get("is_candidate", True)),
        finishing_play_type=(off.get("finishing_play_type") or {}).get("label", "Unknown"),
        base_defense=(defn.get("base_defense") or {}).get("label", "Unknown"),
        defensive_formation=(defn.get("formation") or {}).get("label"),
        screen_navigation=(defn.get("screen_navigation") or {}).get("label"),
        screen_coverage=(defn.get("screen_coverage") or {}).get("label"),
        structured_json={k: v for k, v in structured.items() if not k.startswith("_")},
        tactical_confidence=(structured.get("quality") or {}).get("tactical_confidence"),
        model_version=model_version,
    )
    db.add(tc)

    # Refresh derived action & role tables from active analysis
    db.query(OffensiveAction).filter(OffensiveAction.possession_id == poss.id, OffensiveAction.source != "human").delete()
    db.query(DefensiveAction).filter(DefensiveAction.possession_id == poss.id, DefensiveAction.source != "human").delete()
    db.query(PlayerTacticalRole).filter(PlayerTacticalRole.possession_id == poss.id, PlayerTacticalRole.source != "human").delete()
    db.query(PossessionEvent).filter(
        PossessionEvent.possession_id == poss.id, PossessionEvent.source.in_(("rules", "gemini"))
    ).delete()

    for act in off.get("actions", []):
        db.add(
            OffensiveAction(
                possession_id=poss.id,
                action_type=act.get("type", "Unknown"),
                start_time=float(act.get("start_time", poss.start_time)),
                end_time=float(act.get("end_time", poss.end_time)),
                participants_json=act.get("participants", []),
                outcome=act.get("outcome"),
                confidence=act.get("confidence"),
                evidence=act.get("evidence"),
                source=source,
            )
        )

    for hd in defn.get("help_defense", []):
        db.add(
            DefensiveAction(
                possession_id=poss.id,
                category="help_defense",
                label=hd.get("label", "Unknown"),
                start_time=hd.get("start_time"),
                end_time=hd.get("end_time"),
                participants_json=hd.get("participants", []),
                confidence=hd.get("confidence"),
                evidence=hd.get("evidence"),
                source=source,
            )
        )
    for bd in defn.get("breakdown", []):
        db.add(
            DefensiveAction(
                possession_id=poss.id,
                category="breakdown",
                label=bd.get("label", "Unknown"),
                start_time=bd.get("start_time"),
                end_time=bd.get("end_time"),
                participants_json=bd.get("participants", []),
                confidence=bd.get("confidence"),
                evidence=bd.get("evidence"),
                source=source,
            )
        )

    for pr in structured.get("player_roles", []):
        roles_list = pr.get("roles") or []
        for role_name in roles_list:
            db.add(
                PlayerTacticalRole(
                    possession_id=poss.id,
                    track_id=pr.get("track_id"),
                    player_id=pr.get("player_id") if db.get(Player, pr.get("player_id") or "") else None,
                    player_name=pr.get("player_name", "Unknown"),
                    team_id=poss.offensive_team_id if pr.get("side") == "offense" else poss.defensive_team_id,
                    side=pr.get("side", "offense"),
                    role=role_name,
                    start_time=float(pr.get("start_time", poss.start_time)),
                    end_time=float(pr.get("end_time", poss.end_time)),
                    action=pr.get("action"),
                    evidence=pr.get("evidence"),
                    confidence=pr.get("confidence"),
                    review_status=pr.get("review_status", "unreviewed"),
                    source=source,
                )
            )

    for ov_ev in structured.get("_overlay_events", []):
        db.add(
            PossessionEvent(
                possession_id=poss.id,
                event_type=ov_ev["event_type"],
                start_time=ov_ev["start_time"],
                end_time=ov_ev.get("end_time"),
                actor_track_id=ov_ev.get("actor_track_id"),
                target_track_id=ov_ev.get("target_track_id"),
                court_x=ov_ev.get("court_x"),
                court_y=ov_ev.get("court_y"),
                end_court_x=ov_ev.get("end_court_x"),
                end_court_y=ov_ev.get("end_court_y"),
                is_estimated=False,
                confidence=ov_ev.get("confidence"),
                evidence=ov_ev.get("evidence"),
                source=source,
            )
        )

    poss.status = "analyzed"
    poss.data_generated_at = datetime.now(timezone.utc)
    if poss.earliest_prediction_available_at is None:
        poss.earliest_prediction_available_at = poss.data_generated_at
    db.commit()
    db.refresh(tc)
    return tc


def refresh_geometry(db: Session, possession_id: str, target_type: str) -> None:
    if target_type == "drawing":
        return
    db.flush()
    poss = db.get(Possession, possession_id)
    if not poss or not poss.tracking_parquet_path:
        return
    # Keep reviewed versions in history. A materially different input must
    # be reviewed again before it can contribute to official efficiency.
    if poss.review_status in ("confirmed", "corrected"):
        poss.review_status = "unreviewed"
    run_possession_tactical_analysis(db, possession_id, use_rules=True, use_gemini=False)


def run_possession_tactical_analysis(
    db: Session,
    possession_id: str,
    *,
    use_rules: bool = True,
    use_gemini: bool = False,
    confirm_cloud_upload: bool = False,
    force_refresh: bool = False,
    max_cost_usd: float | None = None,
) -> dict[str, Any]:
    """Run local geometric rules and optionally Google Gemini multimodal tactical analysis."""
    poss = db.get(Possession, possession_id)
    if not poss:
        raise ValueError(f"Possession not found: {possession_id}")
    video = db.get(Video, poss.video_id)
    if not video:
        raise ValueError("Parent video not found")

    payload, df = get_effective_tracking(db, possession_id)
    track_meta = {t["track_id"]: t for t in payload["tracks"]}

    off_team = db.get(Team, poss.offensive_team_id) if poss.offensive_team_id else None
    def_team = db.get(Team, poss.defensive_team_id) if poss.defensive_team_id else None

    observed_events = [e for e in payload["events"] if e["source"] not in ("rules", "gemini")]
    rule_events = observed_events
    if poss.offensive_direction == "left":
        rule_events = [dict(e) for e in rule_events]
        for event in rule_events:
            for prefix in ("court_", "end_court_"):
                x, y = prefix + "x", prefix + "y"
                if event.get(x) is not None and event.get(y) is not None:
                    event[x], event[y] = payload["court_length"] - event[x], payload["court_width"] - event[y]
    rule_result = analyze_possession_rules(
        possession_id=poss.code or poss.id,
        source_type=poss.source_type,
        start_time=poss.start_time,
        end_time=poss.end_time,
        possession_complete=poss.possession_complete,
        offensive_team=off_team.abbreviation if off_team else None,
        defensive_team=def_team.abbreviation if def_team else None,
        tracks_df=df,
        track_meta=track_meta,
        ball_frames=payload["ball"],
        ball_events=rule_events,
        calibration_confidence=payload["calibration_confidence"],
        points_scored=poss.points_scored,
        turnover=poss.turnover,
    )

    rule_result["formation_analysis"] = recognize_formations(
        df, track_meta, payload["ball"], direction=poss.offensive_direction,
        start=poss.start_time, end=poss.end_time, calibration=payload["calibration_confidence"],
        length=payload["court_length"], width=payload["court_width"],
    )

    rule_result["local_matchups"] = local_matchups(
        df, track_meta, payload["ball"], observed_events, direction=poss.offensive_direction,
        start=poss.start_time, end=poss.end_time, calibration=payload["calibration_confidence"],
        length=payload["court_length"], width=payload["court_width"], screens=rule_result["screen_reads"],
    )

    # Use this run's screens immediately, including on the first analysis and after edits.
    payload["events"] = observed_events + rule_result.get("_overlay_events", [])
    payload["events"].sort(key=lambda e: e["start_time"])
    _annotate_actions(payload)
    rule_result["play_breakdowns"] = payload["play_breakdowns"]
    rule_result["action_sequence"] = payload.get("action_sequence", [])
    rule_result["action_lines_zh"] = payload.get("action_lines_zh", [])
    rule_result["action_lines_en"] = payload.get("action_lines_en", [])

    if use_rules:
        register_model_version(
            db,
            component="tactical_rules",
            name="Hoopedia-Geometric-Rules",
            version="1.5.0",
            license_name="Project Internal (MIT)",
        )
        _persist_tactical_result(db, poss, rule_result, source="rules", model_version="rules-v1.5.0")

    gemini_out: dict[str, Any] | None = None
    if use_gemini:
        source_video = Path(video.proxy_path) if (video.proxy_path and Path(video.proxy_path).exists()) else Path(video.file_path)
        board_kfs = render_board_keyframes_for_ai(
            df,
            track_meta,
            payload["ball"],
            payload["events"],
            poss.start_time,
            poss.end_time,
            count=6,
            court_standard=payload["court_standard"],
        )
        # Compact sampled trajectory summary for Gemini prompt
        sampled_traj = {}
        for tid, pts in payload["trajectories"].items():
            step = max(1, len(pts) // 10)
            sampled_traj[track_meta.get(tid, {}).get("display_name", tid)] = [
                {"t": p["timestamp"], "x": p["std_court_x"], "y": p["std_court_y"], "spd": p["speed_fps"], "state": p["observation_state"]}
                for i, p in enumerate(pts)
                if p["std_court_x"] is not None and (i % step == 0 or p["observation_state"] == "manual")
            ]
        tracking_summary = {
            "start_time": poss.start_time,
            "end_time": poss.end_time,
            "source_type": poss.source_type,
            "offensive_team": off_team.abbreviation if off_team else None,
            "defensive_team": def_team.abbreviation if def_team else None,
            "players": [
                {
                    "track_id": t["track_id"],
                    "name": t["display_name"],
                    "jersey_number": t["jersey_number"],
                    "team_side": t["team_side"],
                    "identity_confirmed": t["is_confirmed"],
                    "identity_confidence": t["identity_confidence"],
                }
                for t in payload["tracks"]
            ],
            "sampled_trajectories_ft": sampled_traj,
            "offensive_direction": poss.offensive_direction,
            "manual_ball_positions": [b for b in payload["ball"] if b["source"] == "manual"],
            "ball_events": payload["events"],
            "calibration_confidence": payload["calibration_confidence"],
            "visible_polygon_court": payload["visible_polygon_court"],
        }
        gemini_out = analyze_possession_with_gemini(
            db,
            possession_id=poss.id,
            video_path=source_video,
            board_keyframes=board_kfs,
            tracking_summary=tracking_summary,
            rule_candidates=rule_result,
            confirm_cloud_upload=confirm_cloud_upload,
            force_refresh=force_refresh,
            max_cost_usd=max_cost_usd,
        )
        if gemini_out.get("status") == "completed" and gemini_out.get("analysis"):
            _persist_tactical_result(
                db,
                poss,
                {**gemini_out["analysis"], "formation_analysis": rule_result["formation_analysis"],
                 "local_matchups": rule_result["local_matchups"]},
                source="gemini",
                model_version=get_settings().gemini_model,
            )

    return {
        "rules": {k: v for k, v in rule_result.items() if not k.startswith("_")},
        "gemini": gemini_out,
    }


def _execute_video_job(job_id: str, video_id: str, params: dict[str, Any]) -> None:
    db = SessionLocal()
    try:
        job = db.get(ProcessingJob, job_id)
        video = db.get(Video, video_id)
        if not job or not video:
            return
        job.status = "running"
        job.started_at = datetime.now(timezone.utc)
        db.commit()

        settings = get_settings()
        source_path = Path(video.file_path)

        # Stage 1: Video Preprocess (probe + proxy if needed + thumbnail)
        update_job_progress(db, job_id, stage="preprocess", progress=5.0, message="Inspecting video metadata & preparing browser proxy...", stage_status="running")
        meta = probe_video(source_path)
        video.width = meta.width
        video.height = meta.height
        video.fps = meta.fps
        video.is_vfr = meta.is_vfr
        video.duration_seconds = meta.duration_seconds
        video.frame_count = meta.frame_count
        video.codec = meta.codec
        video.pts_timebase = meta.pts_timebase

        if not video.proxy_path and needs_browser_proxy(meta, source_path):
            proxy_out = settings.data_dir / "proxies" / f"{video.id}_proxy.mp4"
            generate_browser_proxy(source_path, proxy_out)
            video.proxy_path = str(proxy_out)
        if not video.thumbnail_path:
            thumb_out = settings.data_dir / "frames" / f"{video.id}_thumb.jpg"
            generate_thumbnail(source_path, thumb_out, timestamp=min(1.0, (meta.duration_seconds or 1.0) * 0.25))
            video.thumbnail_path = str(thumb_out)
        video.status = "preprocessed"
        db.commit()
        update_job_progress(db, job_id, stage="preprocess", progress=12.0, message="Video preprocessing complete.", stage_status="completed")

        # Stage 2: Scene & Possession Segmentation
        target_possessions: list[Possession] = []
        if params.get("possession_id"):
            p = db.get(Possession, params["possession_id"])
            if not p or p.video_id != video.id:
                raise ValueError("Possession does not belong to video")
            target_possessions = [p]
        else:
            existing_poss = db.query(Possession).filter(Possession.video_id == video.id).order_by(Possession.start_time.asc()).all()
            if not existing_poss:
                update_job_progress(db, job_id, stage="scene_detect", progress=15.0, message="Detecting camera cuts & candidate possessions...", stage_status="running")
                start_t = float(params.get("start_time") or 0.0)
                end_t = float(params.get("end_time") or (meta.duration_seconds or 10.0))
                if params.get("auto_segment", True) and (end_t - start_t) >= 4.0:
                    nba = (video.metadata_json or {}).get("nba")
                    segs = detect_scenes_and_possessions(
                        source_path, start_time=start_t, end_time=end_t,
                        highlight=video.source_type == "HIGHLIGHTS",
                        highlight_teams=nba["teams"] if nba and video.source_type == "HIGHLIGHTS" else None,
                    )
                    if not any(seg.category != "dead_ball" for seg in segs):
                        segs = []
                else:
                    segs = []

                if not segs:
                    clip = VideoClip(
                        video_id=video.id,
                        clip_index=0,
                        start_time=round(start_t, 3),
                        end_time=round(end_t, 3),
                        category="possession",
                        created_by="manual",
                    )
                    db.add(clip)
                    db.flush()
                    p = Possession(
                        code="P001",
                        video_id=video.id,
                        clip_id=clip.id,
                        game_id=video.game_id,
                        source_type=video.source_type,
                        start_time=round(start_t, 3),
                        end_time=round(end_t, 3),
                    )
                    db.add(p)
                    db.commit()
                    target_possessions = [p]
                else:
                    clip_id_by_idx: dict[int, str] = {}
                    poss_id_by_idx: dict[int, str] = {}
                    p_counter = 1
                    for seg in segs:
                        clip = VideoClip(
                            video_id=video.id,
                            clip_index=seg.clip_index,
                            start_time=seg.start_time,
                            end_time=seg.end_time,
                            category=seg.category,
                            court_visibility_ratio=seg.court_visibility_ratio,
                            is_replay=seg.is_replay,
                            replay_of_clip_id=clip_id_by_idx.get(seg.replay_of_index) if seg.replay_of_index is not None else None,
                            classification_confidence=seg.classification_confidence,
                            created_by="auto",
                        )
                        db.add(clip)
                        db.flush()
                        clip_id_by_idx[seg.clip_index] = clip.id
                        if seg.category != "dead_ball":
                            p = Possession(
                                code=f"P{p_counter:03d}",
                                video_id=video.id,
                                clip_id=clip.id,
                                game_id=video.game_id,
                                source_type=video.source_type,
                                start_time=seg.start_time,
                                end_time=seg.end_time,
                                quarter=seg.quarter_int,
                                game_clock=seg.game_clock,
                                score_away=seg.score_away,
                                score_home=seg.score_home,
                                possession_complete=seg.possession_complete,
                                is_replay=seg.is_replay,
                                replay_of=poss_id_by_idx.get(seg.replay_of_index) if seg.replay_of_index is not None else None,
                                classification_confidence=seg.classification_confidence,
                            )
                            db.add(p)
                            db.flush()
                            poss_id_by_idx[seg.clip_index] = p.id
                            target_possessions.append(p)
                            p_counter += 1
                    db.commit()
                update_job_progress(db, job_id, stage="scene_detect", progress=20.0, message=f"Prepared {len(target_possessions)} candidate possession(s).", stage_status="completed")
            else:
                target_possessions = existing_poss

        # Run tracking & tactical analysis per target possession
        results_summary = []
        nba = (video.metadata_json or {}).get("nba")
        for idx, poss in enumerate(target_possessions):
            if poss.is_replay and not params.get("possession_id"):
                continue
            link = nba_game.match(nba, poss) if nba else None
            track_res = run_possession_detection_and_tracking(
                db,
                video,
                poss,
                mode=params.get("mode", "balanced"),
                sample_fps=params.get("sample_fps"),
                max_width=params.get("max_width"),
                auto_calibrate=params.get("auto_calibrate", True),
                run_ocr=params.get("run_ocr", True),
                run_ball_tracking=params.get("run_ball_tracking", True),
                job_id=job_id,
            )
            tactic_res = None
            if params.get("run_tactical_rules", True) or params.get("run_gemini", False):
                update_job_progress(db, job_id, stage="tactical_analysis", progress=94.0, message=f"Running tactical analysis for {poss.code}...", stage_status="running")
                tactic_res = run_possession_tactical_analysis(
                    db,
                    poss.id,
                    use_rules=params.get("run_tactical_rules", True),
                    use_gemini=params.get("run_gemini", False),
                    confirm_cloud_upload=params.get("confirm_cloud_upload", False),
                )
                update_job_progress(db, job_id, stage="tactical_analysis", progress=98.0, message=f"Tactical analysis complete for {poss.code}.", stage_status="completed")
            results_summary.append({"possession_id": poss.id, "code": poss.code, "tracking": track_res, "nba_match": link, "analyzed": tactic_res is not None})

        video.status = "ready"
        job.status = "completed"
        job.progress = 100.0
        job.current_stage = "completed"
        job.message = f"Completed processing {len(results_summary)} possession(s)."
        unmatched = [f"{row['code']} · {name}" for row in results_summary
                     for name in row["tracking"].get("identities_to_review", [])]
        if unmatched:
            job.message += f" 有 {len(unmatched)} 个已确认身份未能匹配，请重新核对 " + "、".join(unmatched[:5])
        job.result_json = {"possessions": results_summary}
        job.finished_at = datetime.now(timezone.utc)
        db.commit()
    except PipelineCancelledError:
        pass
    except Exception as exc:
        db.rollback()
        job = db.get(ProcessingJob, job_id)
        if job:
            job.status = "failed"
            job.error_message = str(exc)
            job.message = f"Pipeline failed: {exc}"
            job.finished_at = datetime.now(timezone.utc)
            db.commit()
    finally:
        db.close()


def launch_video_processing_job(
    db: Session,
    video_id: str,
    params: dict[str, Any],
    *,
    run_sync: bool = False,
) -> ProcessingJob:
    job = ProcessingJob(
        video_id=video_id,
        possession_id=params.get("possession_id"),
        job_type="possession_pipeline" if params.get("possession_id") else "full_pipeline",
        status="queued",
        progress=0.0,
        message="Queued for processing",
        params_json=params,
        stages_state_json={},
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    if run_sync:
        _execute_video_job(job.id, video_id, params)
        db.refresh(job)
    else:
        t = threading.Thread(target=_execute_video_job, args=(job.id, video_id, params), daemon=True)
        t.start()
    return job
