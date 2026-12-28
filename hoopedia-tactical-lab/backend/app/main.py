"""FastAPI entry point for Hoopedia Tactical Lab."""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import PROJECT_ROOT, get_settings
from app.database import init_db
from app.routers import analytics, calibration, exports, jobs, local_ml, possessions, tracks, videos


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    settings.ensure_dirs()
    init_db()
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Hoopedia Tactical Lab API",
        version="1.0.0",
        description="Local-first basketball video tactical reconstruction, 2D tactical board, and AI tactical analytics API.",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list + ["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(videos.router)
    app.include_router(possessions.router)
    app.include_router(calibration.router)
    app.include_router(tracks.router)
    app.include_router(analytics.router)
    app.include_router(exports.router)
    app.include_router(jobs.router)
    app.include_router(local_ml.router)

    @app.get("/api/health")
    def health():
        return {"status": "ok", "service": "hoopedia-tactical-lab"}

    # Serve built frontend bundle when available (for single-server mode)
    dist_dir = PROJECT_ROOT / "frontend" / "dist"
    assets_dir = dist_dir / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    if dist_dir.exists() and (dist_dir / "index.html").exists():
        @app.get("/{full_path:path}")
        def serve_spa(full_path: str):
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="API endpoint not found")
            candidate = dist_dir / full_path
            if full_path and candidate.is_file():
                return FileResponse(str(candidate))
            return FileResponse(str(dist_dir / "index.html"))

    return app


app = create_app()
