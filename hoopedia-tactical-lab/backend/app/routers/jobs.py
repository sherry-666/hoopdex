"""Jobs progress/cancellation, system diagnostics, taxonomy, model versions, and quality evaluation endpoints."""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models import ModelVersion, ProcessingJob
from app.pipeline.detector import get_detector
from app.pipeline.evaluation import (
    evaluate_court_coordinates,
    evaluate_detection,
    evaluate_tactical_classification,
    evaluate_tracking,
    evaluate_video_sync,
)
from app.pipeline.gemini_service import get_gemini_status
from app.schemas import JobOut

router = APIRouter(tags=["system_and_jobs"])


@router.get("/api/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: str, db: Session = Depends(get_db)):
    job = db.get(ProcessingJob, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return JobOut.model_validate(job)


@router.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    job = db.get(ProcessingJob, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    job.cancel_requested = True
    db.commit()
    return {"cancel_requested": True, "job_id": job_id}


@router.get("/api/system/status")
def get_system_status(db: Session = Depends(get_db)) -> dict[str, Any]:
    settings = get_settings()
    det = get_detector()
    versions = db.query(ModelVersion).order_by(ModelVersion.created_at.desc()).limit(20).all()
    return {
        "app": "Hoopedia Tactical Lab",
        "version": "1.0.0",
        "database_backend": "sqlite" if settings.database_url.startswith("sqlite") else "postgresql",
        "compute": settings.resolve_compute_device(),
        "active_detector": {
            "backend": det.backend_name,
            "model_name": det.model_name,
            "version": det.model_version,
            "license": det.license_name,
        },
        "gemini": get_gemini_status(db),
        "model_versions": [
            {
                "component": v.component,
                "name": v.name,
                "version": v.version,
                "license": v.license_name,
                "weights_sha256": v.weights_sha256,
            }
            for v in versions
        ],
    }


@router.get("/api/taxonomy")
def get_taxonomy() -> dict[str, Any]:
    settings = get_settings()
    return {
        "taxonomy": json.loads(settings.taxonomy_path.read_text(encoding="utf-8")),
        "rules": json.loads(settings.rules_path.read_text(encoding="utf-8")),
    }


class EvaluationRequest(BaseModel):
    detection: dict[str, Any] | None = None
    tracking: dict[str, Any] | None = None
    court_coordinates: dict[str, Any] | None = None
    tactical: dict[str, Any] | None = None
    video_sync: dict[str, Any] | None = None


@router.post("/api/evaluation/metrics")
def compute_evaluation_metrics(body: EvaluationRequest) -> dict[str, Any]:
    """Compute quantitative benchmark metrics (Section 25) on supplied ground truth vs predictions."""
    out: dict[str, Any] = {}
    if body.detection:
        out["detection"] = evaluate_detection(
            body.detection.get("predictions", []),
            body.detection.get("ground_truths", []),
            iou_threshold=float(body.detection.get("iou_threshold", 0.5)),
        )
    if body.tracking:
        out["tracking"] = evaluate_tracking(
            body.tracking.get("pred_tracks", []),
            body.tracking.get("gt_tracks", []),
            iou_threshold=float(body.tracking.get("iou_threshold", 0.5)),
        )
    if body.court_coordinates:
        out["court_coordinates"] = evaluate_court_coordinates(
            [tuple(p) if p is not None else None for p in body.court_coordinates.get("pred_xy", [])],
            [tuple(g) for g in body.court_coordinates.get("gt_xy", [])],
            body.court_coordinates.get("reprojection_errors_ft"),
        )
    if body.tactical:
        out["tactical"] = evaluate_tactical_classification(
            body.tactical.get("y_true", []),
            body.tactical.get("y_pred", []),
        )
    if body.video_sync:
        out["video_sync"] = evaluate_video_sync(
            body.video_sync.get("video_timestamps_ms", []),
            body.video_sync.get("board_timestamps_ms", []),
        )
    return out
