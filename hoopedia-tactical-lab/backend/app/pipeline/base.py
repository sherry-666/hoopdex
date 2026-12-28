"""Base helpers for pipeline stages: checkpointing, progress, cancellation, and model version logging."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import ModelVersion, ProcessingJob


class PipelineCancelledError(RuntimeError):
    """Raised when a user cancels an active processing job."""


def sha256_file(path: Path) -> str | None:
    if not path.exists():
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def register_model_version(
    db: Session,
    *,
    component: str,
    name: str,
    version: str,
    license_name: str,
    weights_path: Path | None = None,
    config: dict[str, Any] | None = None,
) -> ModelVersion:
    existing = (
        db.query(ModelVersion)
        .filter(
            ModelVersion.component == component,
            ModelVersion.name == name,
            ModelVersion.version == version,
        )
        .first()
    )
    if existing:
        return existing
    mv = ModelVersion(
        component=component,
        name=name,
        version=version,
        license_name=license_name,
        weights_sha256=sha256_file(weights_path) if weights_path else None,
        config_json=config or {},
    )
    db.add(mv)
    db.commit()
    db.refresh(mv)
    return mv


def update_job_progress(
    db: Session,
    job_id: str | None,
    *,
    stage: str | None = None,
    progress: float | None = None,
    message: str | None = None,
    stage_status: str | None = None,
) -> None:
    if not job_id:
        return
    job = db.get(ProcessingJob, job_id)
    if not job:
        return
    if job.cancel_requested:
        job.status = "cancelled"
        job.finished_at = datetime.now(timezone.utc)
        job.message = "Job cancelled by user"
        db.commit()
        raise PipelineCancelledError("Job cancelled by user")

    if stage is not None:
        job.current_stage = stage
    if progress is not None:
        job.progress = max(0.0, min(100.0, float(progress)))
    if message is not None:
        job.message = message
    if stage is not None and stage_status is not None:
        states = dict(job.stages_state_json or {})
        states[stage] = {
            "status": stage_status,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "message": message or "",
        }
        job.stages_state_json = states
    db.commit()


def stage_cache_path(video_id: str, stage: str, key: str = "default") -> Path:
    settings = get_settings()
    safe_key = hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]
    d = settings.data_dir / "cache" / video_id
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{stage}_{safe_key}.json"


def load_stage_cache(video_id: str, stage: str, key: str = "default") -> dict[str, Any] | None:
    path = stage_cache_path(video_id, stage, key)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def save_stage_cache(video_id: str, stage: str, payload: dict[str, Any], key: str = "default") -> Path:
    path = stage_cache_path(video_id, stage, key)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
    return path
