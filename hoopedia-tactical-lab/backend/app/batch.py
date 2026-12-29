"""Local, serial Tactical Lab worker. See docs/NBA_INTEGRATION.md."""
import argparse
import json
from contextlib import ExitStack
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import get_settings
from app.database import SessionLocal, init_db
from app.main import create_app
from app.models import ProcessingJob
from app.pipeline.orchestrator import _execute_video_job
from app.schemas import ProcessVideoRequest

KIND = "nba_batch"


def enqueue(manifest):
    client = TestClient(create_app())
    for row in json.loads(manifest.read_text(encoding="utf-8")):
        video = manifest.parent / row["video"]
        bundle = manifest.parent / row["bundle"]
        params = ProcessVideoRequest(mode=row.get("mode", "fast"), auto_segment=True, run_gemini=False)
        with ExitStack() as stack:
            files = {key: (p.name, stack.enter_context(p.open("rb"))) for key, p in
                     (("file", video), ("nba_bundle", bundle))}
            data = {k: row[k] for k in ("game_date", "season", "home_jersey_color", "away_jersey_color") if k in row}
            response = client.post("/api/videos/upload", files=files, data={
                "segment_highlights": "true", "processing_mode": params.mode, **data,
            })
            if response.status_code != 200:
                raise ValueError(f"{video.name}: {response.text}")
        with SessionLocal() as db:
            job = ProcessingJob(video_id=response.json()["id"], job_type=KIND, params_json=params.model_dump())
            db.add(job)
            db.commit()
            print(job.id, job.video_id, video.name, flush=True)


def work(recover=False):
    import fcntl  # local Linux/macOS worker, released by the OS even on crash

    with (get_settings().data_dir / "nba-worker.lock").open("a") as lock, SessionLocal() as db:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        jobs = db.query(ProcessingJob).filter_by(job_type=KIND)
        if recover:
            jobs.filter_by(status="running").update({"status": "queued"})
            db.commit()
        failed = False
        while job := jobs.filter_by(status="queued").order_by(ProcessingJob.created_at).first():
            if job.cancel_requested:
                job.status = "cancelled"
                db.commit()
                continue
            print("Processing", job.id, flush=True)
            _execute_video_job(job.id, job.video_id, job.params_json)
            db.refresh(job)
            print(job.id, job.status, job.error_message or "", flush=True)
            failed |= job.status == "failed"
        return int(failed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("enqueue").add_argument("manifest", type=Path)
    sub.add_parser("work").add_argument("--recover", action="store_true")
    sub.add_parser("status")
    sub.add_parser("retry").add_argument("job_id")
    args = parser.parse_args()
    get_settings().ensure_dirs()
    init_db()
    if args.command == "enqueue":
        enqueue(args.manifest)
    elif args.command == "work":
        return work(args.recover)
    else:
        with SessionLocal() as db:
            jobs = db.query(ProcessingJob).filter_by(job_type=KIND)
            if args.command == "retry":
                job = jobs.filter_by(id=args.job_id, status="failed").one()
                job.status, job.error_message, job.finished_at = "queued", None, None
                job.progress, job.cancel_requested, job.stages_state_json = 0, False, {}
                db.commit()
            else:
                for j in jobs.order_by(ProcessingJob.created_at):
                    print(j.id, j.video_id, j.status, j.error_message or "")


if __name__ == "__main__":
    raise SystemExit(main())
