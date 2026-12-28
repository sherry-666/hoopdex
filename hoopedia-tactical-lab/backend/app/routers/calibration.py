"""Court calibration endpoints: canonical landmarks, preview Homography & back-projected wireframe,
save keyframe calibration (auto-reprojecting coordinates without re-detecting), and auto calibration.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import CourtCalibration, Possession, Video
from app.pipeline.court_calibration import (
    COURT_SPECS,
    attempt_auto_court_calibration,
    backproject_court_wireframe,
    compute_homography,
    get_court_landmarks,
)
from app.pipeline.detector import get_detector
from app.pipeline.orchestrator import reproject_possession_coordinates
from app.pipeline.video_ingest import extract_frame_at_timestamp
from app.schemas import CalibrationOut, CalibrationSaveRequest

router = APIRouter(prefix="/api/calibration", tags=["calibration"])


@router.get("/landmarks")
def list_landmarks(standard: str = "NBA") -> dict[str, Any]:
    std = standard.upper()
    return {
        "standard": std,
        "spec": COURT_SPECS.get(std, COURT_SPECS["NBA"]),
        "landmarks": get_court_landmarks(std),
    }


@router.post("/preview")
def preview_homography(body: CalibrationSaveRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Compute Homography + reprojection error + back-projected wireframe without persisting."""
    video = db.get(Video, body.video_id)
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")
    img_pts = [[p.image_x, p.image_y] for p in body.points]
    crt_pts = [[p.court_x, p.court_y] for p in body.points]
    try:
        res = compute_homography(
            img_pts,
            crt_pts,
            frame_width=video.width or 1280,
            frame_height=video.height or 720,
            court_standard=body.court_standard,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "homography": res.H.tolist(),
        "reprojection_error_px": res.reprojection_error_px,
        "reprojection_error_ft": res.reprojection_error_ft,
        "visible_polygon_court": res.visible_polygon_court,
        "wireframe_image_polylines": res.backprojected_wireframe,
        "confidence": res.confidence,
        "is_valid": res.is_valid,
    }


@router.post("/save")
def save_calibration(body: CalibrationSaveRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Persist manual keyframe calibration and re-project existing 2D coordinates & tactical rules."""
    video = db.get(Video, body.video_id)
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")
    img_pts = [[p.image_x, p.image_y] for p in body.points]
    crt_pts = [[p.court_x, p.court_y] for p in body.points]
    lids = [p.landmark_id or f"pt_{i}" for i, p in enumerate(body.points)]

    try:
        res = compute_homography(
            img_pts,
            crt_pts,
            frame_width=video.width or 1280,
            frame_height=video.height or 720,
            court_standard=body.court_standard,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    cal = CourtCalibration(
        video_id=body.video_id,
        possession_id=body.possession_id,
        timestamp=round(float(body.timestamp), 3),
        method="manual",
        court_standard=body.court_standard,
        image_points_json=img_pts,
        court_points_json=crt_pts,
        landmark_ids_json=lids,
        homography_json=res.H.tolist(),
        reprojection_error_px=res.reprojection_error_px,
        reprojection_error_ft=res.reprojection_error_ft,
        visible_polygon_court_json=res.visible_polygon_court,
        confidence=res.confidence,
        is_valid=res.is_valid,
        model_version="manual-homography-v1",
    )
    db.add(cal)
    db.commit()
    db.refresh(cal)

    reprojected: list[dict[str, Any]] = []
    if body.reproject_downstream:
        if body.possession_id:
            reprojected.append(reproject_possession_coordinates(db, body.possession_id))
        else:
            for p in db.query(Possession).filter(Possession.video_id == body.video_id).all():
                if p.tracking_parquet_path:
                    reprojected.append(reproject_possession_coordinates(db, p.id))

    return {
        "calibration": CalibrationOut.model_validate(cal).model_dump(),
        "wireframe_image_polylines": res.backprojected_wireframe,
        "reprojected": reprojected,
    }


@router.get("/video/{video_id}")
def list_calibrations(video_id: str, possession_id: str | None = None, db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    video = db.get(Video, video_id)
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")
    q = db.query(CourtCalibration).filter(CourtCalibration.video_id == video_id)
    if possession_id:
        q = q.filter((CourtCalibration.possession_id == possession_id) | (CourtCalibration.possession_id.is_(None)))
    rows = q.order_by(CourtCalibration.timestamp.asc()).all()
    out = []
    for c in rows:
        wireframe = (
            backproject_court_wireframe(
                np.asarray(c.homography_json, dtype=np.float64),
                court_standard=c.court_standard,
                frame_width=video.width or 1280,
                frame_height=video.height or 720,
            )
            if c.homography_json
            else []
        )
        out.append({**CalibrationOut.model_validate(c).model_dump(), "wireframe_image_polylines": wireframe})
    return out


@router.delete("/{calibration_id}")
def delete_calibration(calibration_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    cal = db.get(CourtCalibration, calibration_id)
    if not cal:
        raise HTTPException(status_code=404, detail="Calibration not found")
    db.delete(cal)
    db.commit()
    return {"deleted": True, "calibration_id": calibration_id}


@router.post("/auto")
def run_auto_calibration(video_id: str, timestamp: float = 0.0, possession_id: str | None = None, court_standard: str = "NBA", db: Session = Depends(get_db)) -> dict[str, Any]:
    video = db.get(Video, video_id)
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")
    path = Path(video.proxy_path) if (video.proxy_path and Path(video.proxy_path).exists()) else Path(video.file_path)
    frame = extract_frame_at_timestamp(path, timestamp)
    rim_bbox = None
    try:
        det_svc = get_detector("balanced")
        if det_svc.has_native_basketball_classes:
            rims = [d for d in det_svc.detect(frame) if d.label == "rim"]
            if rims:
                rim_bbox = max(rims, key=lambda d: d.score).bbox
    except Exception:
        rim_bbox = None
    res = attempt_auto_court_calibration(frame, court_standard=court_standard, rim_bbox=rim_bbox)
    if not res or not res.is_valid:
        return {
            "success": False,
            "message": "自动球场标定未达到有效置信度（未生成虚假坐标）。请在左右对比界面中手动点选至少 4 组不共线的球场地面关键点，或运行 scripts/colab_train_court_keypoints.ipynb 导入商业合规的 RF-DETR 球场关键点 ONNX 模型。",
        }
    cal = CourtCalibration(
        video_id=video.id,
        possession_id=possession_id,
        timestamp=round(float(timestamp), 3),
        method="auto",
        court_standard=court_standard,
        image_points_json=res.image_points,
        court_points_json=res.court_points,
        landmark_ids_json=res.landmark_ids,
        homography_json=res.H.tolist(),
        reprojection_error_px=res.reprojection_error_px,
        reprojection_error_ft=res.reprojection_error_ft,
        visible_polygon_court_json=res.visible_polygon_court,
        confidence=res.confidence,
        is_valid=res.is_valid,
        model_version=res.method_version,
    )
    db.add(cal)
    db.commit()
    db.refresh(cal)
    if possession_id:
        reproject_possession_coordinates(db, possession_id)
    return {
        "success": True,
        "calibration": CalibrationOut.model_validate(cal).model_dump(),
        "wireframe_image_polylines": res.backprojected_wireframe,
    }
