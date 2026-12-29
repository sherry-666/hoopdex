"""Video upload, metadata inspection, HTTP Range streaming, frame extraction, processing, and deletion."""
from __future__ import annotations

import json
import os
import shutil
import uuid
from pathlib import Path
from typing import Any

import cv2
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models import Game, Player, Possession, Roster, Team, Video
from app.pipeline import nba_game
from app.pipeline.orchestrator import launch_video_processing_job
from app.pipeline.video_ingest import (
    extract_frame_at_timestamp,
    generate_browser_proxy,
    generate_thumbnail,
    needs_browser_proxy,
    probe_video,
    sanitize_filename,
    validate_video_extension,
)
from app.schemas import JobOut, PossessionOut, ProcessVideoRequest, VideoOut

router = APIRouter(prefix="/api/videos", tags=["videos"])


def _video_to_out(v: Video) -> VideoOut:
    return VideoOut(
        id=v.id,
        game_id=v.game_id,
        title=v.title,
        original_filename=v.original_filename,
        file_size_bytes=v.file_size_bytes,
        source_type=v.source_type,
        coverage_notes=v.coverage_notes,
        width=v.width,
        height=v.height,
        fps=v.fps,
        is_vfr=v.is_vfr,
        duration_seconds=v.duration_seconds,
        frame_count=v.frame_count,
        codec=v.codec,
        processing_mode=v.processing_mode,
        status=v.status,
        has_proxy=bool(v.proxy_path and Path(v.proxy_path).exists()),
        created_at=v.created_at,
    )


def _get_or_create_team(db: Session, abbr: str | None, name: str | None, color: str | None, default_color: str) -> Team | None:
    if not abbr and not name:
        return None
    clean_abbr = (abbr or (name or "TEAM")[:3]).strip().upper()[:16]
    team = db.query(Team).filter(Team.abbreviation == clean_abbr).first()
    if team:
        if color:
            team.primary_color = color
            db.commit()
        return team
    team = Team(
        abbreviation=clean_abbr,
        name=(name or clean_abbr).strip(),
        primary_color=color or default_color,
    )
    db.add(team)
    db.flush()
    return team


@router.post("/upload", response_model=VideoOut)
async def upload_video(
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    source_type: str = Form(default="HIGHLIGHTS"),
    processing_mode: str = Form(default="balanced"),
    game_date: str | None = Form(default=None),
    season: str | None = Form(default="2025-26"),
    home_team_abbr: str | None = Form(default=None),
    home_team_name: str | None = Form(default=None),
    home_jersey_color: str | None = Form(default="#2563eb"),
    away_team_abbr: str | None = Form(default=None),
    away_team_name: str | None = Form(default=None),
    away_jersey_color: str | None = Form(default="#dc2626"),
    court_standard: str = Form(default="NBA"),
    coverage_notes: str | None = Form(default=None),
    roster_json: str | None = Form(default=None),
    nba_bundle: UploadFile | None = File(default=None),
    segment_highlights: bool = Form(default=False),
    db: Session = Depends(get_db),
):
    """Upload a basketball video, validate format/size/stream, probe metadata, and create game/roster records."""
    settings = get_settings()
    orig_name = sanitize_filename(file.filename or "upload.mp4")
    try:
        ext = validate_video_extension(orig_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    nba = None
    if nba_bundle is not None:
        if roster_json or court_standard.upper() != "NBA":
            raise HTTPException(422, "NBA bundle supplies its own roster and requires an NBA court")
        try:
            raw = await nba_bundle.read(4_000_001)
            if len(raw) > 4_000_000:
                raise ValueError("Bundle exceeds 4 MB")
            nba = nba_game.normalize(json.loads(raw))
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError) as exc:
            raise HTTPException(422, f"Invalid NBA bundle: {exc}") from exc
        home_team_abbr = home_team_name = nba["teams"]["home"]
        away_team_abbr = away_team_name = nba["teams"]["away"]
        roster_json = json.dumps(nba["roster"])

    video_id = uuid.uuid4().hex[:16]
    dest_path = settings.data_dir / "videos" / f"{video_id}{ext}"
    dest_path.parent.mkdir(parents=True, exist_ok=True)

    max_bytes = settings.max_upload_size_mb * 1024 * 1024
    total_bytes = 0
    try:
        with open(dest_path, "wb") as out:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"File exceeds configured maximum size ({settings.max_upload_size_mb} MB).",
                    )
                out.write(chunk)
    except HTTPException:
        dest_path.unlink(missing_ok=True)
        raise

    # Probe stream with ffprobe to ensure valid video
    try:
        meta = probe_video(dest_path)
    except Exception as exc:
        dest_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=f"Invalid video file: {exc}") from exc

    proxy_path: str | None = None
    if needs_browser_proxy(meta, dest_path):
        try:
            proxy_out = settings.data_dir / "proxies" / f"{video_id}_proxy.mp4"
            generate_browser_proxy(dest_path, proxy_out)
            proxy_path = str(proxy_out)
        except Exception:
            proxy_path = None

    thumb_path: str | None = None
    try:
        thumb_out = settings.data_dir / "frames" / f"{video_id}_thumb.jpg"
        generate_thumbnail(dest_path, thumb_out, timestamp=min(1.0, (meta.duration_seconds or 1.0) * 0.25))
        thumb_path = str(thumb_out)
    except Exception:
        thumb_path = None

    home_team = _get_or_create_team(db, home_team_abbr, home_team_name, home_jersey_color, "#2563eb")
    away_team = _get_or_create_team(db, away_team_abbr, away_team_name, away_jersey_color, "#dc2626")

    game_title = title or Path(orig_name).stem
    game = Game(
        nba_game_id=nba["game_id"] if nba else None,
        title=game_title,
        game_date=game_date,
        season=season,
        home_team_id=home_team.id if home_team else None,
        away_team_id=away_team.id if away_team else None,
        home_jersey_color=home_jersey_color,
        away_jersey_color=away_jersey_color,
        court_standard=court_standard.upper() if court_standard else "NBA",
    )
    db.add(game)
    db.flush()

    # Optional roster JSON import at upload time: [{"team":"home"|"away","full_name":...,"jersey_number":...}]
    if roster_json:
        try:
            entries = json.loads(roster_json)
            if isinstance(entries, list):
                for entry in entries:
                    side = str(entry.get("team", "home")).lower()
                    t_obj = home_team if side == "home" else away_team
                    if not t_obj or not entry.get("full_name"):
                        continue
                    pl = Player(
                        nba_player_id=entry.get("nba_player_id"),
                        full_name=str(entry["full_name"]).strip(),
                        short_name=entry.get("short_name") or str(entry["full_name"]).strip().split()[-1],
                        jersey_number=str(entry["jersey_number"]) if entry.get("jersey_number") is not None else None,
                        position=entry.get("position"),
                        team_id=t_obj.id,
                    )
                    db.add(pl)
                    db.flush()
                    db.add(
                        Roster(
                            game_id=game.id,
                            team_id=t_obj.id,
                            player_id=pl.id,
                            jersey_number=pl.jersey_number,
                            is_starter=bool(entry.get("is_starter", False)),
                            is_on_court=bool(entry.get("is_on_court", False)),
                        )
                    )
        except Exception:
            if nba:
                raise

    allowed_sources = {"FULL_GAME", "CONTINUOUS_PARTIAL_GAME", "HIGHLIGHTS", "SINGLE_POSSESSION", "REPLAY", "UNKNOWN"}
    clean_source = source_type.upper() if source_type.upper() in allowed_sources else "UNKNOWN"

    video = Video(
        id=video_id,
        game_id=game.id,
        title=game_title,
        original_filename=orig_name,
        file_path=str(dest_path),
        proxy_path=proxy_path,
        thumbnail_path=thumb_path,
        file_size_bytes=total_bytes,
        source_type=clean_source,
        coverage_notes=coverage_notes,
        width=meta.width,
        height=meta.height,
        fps=meta.fps,
        is_vfr=meta.is_vfr,
        duration_seconds=meta.duration_seconds,
        frame_count=meta.frame_count,
        codec=meta.codec,
        pts_timebase=meta.pts_timebase,
        processing_mode=processing_mode,
        status="uploaded",
        metadata_json={"nba": nba} if nba else None,
    )
    db.add(video)
    db.flush()
    # Manual workflows need an immediately editable timeline. Only a fresh,
    # opted-in upload starts empty so segmentation never discards user edits.
    if not (segment_highlights and clean_source == "HIGHLIGHTS"):
        db.add(Possession(
            code="P001",
            video_id=video.id,
            game_id=game.id,
            source_type=clean_source,
            start_time=0.0,
            end_time=round(max(0.5, meta.duration_seconds or 10.0), 3),
            status="pending",
        ))
    db.commit()
    db.refresh(video)
    return _video_to_out(video)


@router.get("", response_model=list[VideoOut])
def list_videos(db: Session = Depends(get_db)):
    rows = db.query(Video).order_by(Video.created_at.desc()).all()
    return [_video_to_out(v) for v in rows]


@router.get("/{video_id}")
def get_video_detail(video_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    video = db.get(Video, video_id)
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")
    game = db.get(Game, video.game_id) if video.game_id else None
    home_team = db.get(Team, game.home_team_id) if (game and game.home_team_id) else None
    away_team = db.get(Team, game.away_team_id) if (game and game.away_team_id) else None
    rosters: list[dict[str, Any]] = []
    if game:
        for rr in db.query(Roster).filter(Roster.game_id == game.id).all():
            pl = db.get(Player, rr.player_id)
            if pl:
                rosters.append(
                    {
                        "roster_id": rr.id,
                        "team_id": rr.team_id,
                        "player_id": pl.id,
                        "nba_player_id": pl.nba_player_id,
                        "full_name": pl.full_name,
                        "short_name": pl.short_name,
                        "jersey_number": rr.jersey_number or pl.jersey_number,
                        "position": pl.position,
                        "is_starter": rr.is_starter,
                        "is_on_court": rr.is_on_court,
                    }
                )
    possessions = db.query(Possession).filter(Possession.video_id == video.id).order_by(Possession.start_time.asc()).all()
    nba = (video.metadata_json or {}).get("nba")
    return {
        "nba_matches": {p.id: nba_game.match(nba, p) for p in possessions} if nba else {},
        "video": _video_to_out(video).model_dump(),
        "game": {
            "id": game.id,
            "nba_game_id": game.nba_game_id,
            "title": game.title,
            "game_date": game.game_date,
            "season": game.season,
            "court_standard": game.court_standard,
            "home_jersey_color": game.home_jersey_color,
            "away_jersey_color": game.away_jersey_color,
            "home_team": {"id": home_team.id, "abbreviation": home_team.abbreviation, "name": home_team.name, "primary_color": home_team.primary_color} if home_team else None,
            "away_team": {"id": away_team.id, "abbreviation": away_team.abbreviation, "name": away_team.name, "primary_color": away_team.primary_color} if away_team else None,
        } if game else None,
        "roster": rosters,
        "possessions": [PossessionOut.model_validate(p).model_dump() for p in possessions],
    }


@router.get("/{video_id}/lineup")
def lineup(video_id: str, period: int, clock: str, action_number: int | None = None, db: Session = Depends(get_db)):
    video = db.get(Video, video_id)
    nba = (video.metadata_json or {}).get("nba") if video else None
    if not nba:
        raise HTTPException(404, "No NBA data for video")
    try:
        floor = nba_game.lineup_at(nba, period, clock, action_number)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"game_id": nba["game_id"], "teams": nba["teams"], "lineup": floor}


@router.post("/{video_id}/process", response_model=JobOut)
def process_video(video_id: str, body: ProcessVideoRequest, db: Session = Depends(get_db)):
    video = db.get(Video, video_id)
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")
    video.processing_mode = body.mode
    db.commit()
    job = launch_video_processing_job(db, video_id, body.model_dump())
    return JobOut.model_validate(job)


@router.get("/{video_id}/possessions", response_model=list[PossessionOut])
def list_video_possessions(video_id: str, db: Session = Depends(get_db)):
    if not db.get(Video, video_id):
        raise HTTPException(status_code=404, detail="Video not found")
    rows = db.query(Possession).filter(Possession.video_id == video_id).order_by(Possession.start_time.asc()).all()
    return [PossessionOut.model_validate(r) for r in rows]


@router.get("/{video_id}/stream")
def stream_video(video_id: str, request: Request, original: bool = False, db: Session = Depends(get_db)):
    """Stream browser-playable proxy (or original) video with full HTTP Range support for frame-accurate seeking."""
    video = db.get(Video, video_id)
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")

    path = Path(video.file_path) if (original or not video.proxy_path) else Path(video.proxy_path)
    if not path.exists():
        path = Path(video.file_path)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Video file missing on disk")

    file_size = path.stat().st_size
    ext = path.suffix.lower()
    mime = {
        ".mp4": "video/mp4",
        ".webm": "video/webm",
        ".mov": "video/quicktime",
        ".mkv": "video/x-matroska",
        ".avi": "video/x-msvideo",
    }.get(ext, "video/mp4")

    range_header = request.headers.get("range")
    if range_header:
        byte_range = range_header.replace("bytes=", "").split("-")
        start = int(byte_range[0]) if byte_range[0] else 0
        end = int(byte_range[1]) if len(byte_range) > 1 and byte_range[1] else file_size - 1
        start = max(0, min(start, file_size - 1))
        end = max(start, min(end, file_size - 1))
        chunk_len = end - start + 1

        def _iter_range():
            with open(path, "rb") as f:
                f.seek(start)
                remaining = chunk_len
                while remaining > 0:
                    data = f.read(min(1024 * 512, remaining))
                    if not data:
                        break
                    remaining -= len(data)
                    yield data

        return StreamingResponse(
            _iter_range(),
            status_code=206,
            media_type=mime,
            headers={
                "Content-Range": f"bytes {start}-{end}/{file_size}",
                "Accept-Ranges": "bytes",
                "Content-Length": str(chunk_len),
            },
        )

    def _iter_all():
        with open(path, "rb") as f:
            while True:
                data = f.read(1024 * 512)
                if not data:
                    break
                yield data

    return StreamingResponse(
        _iter_all(),
        media_type=mime,
        headers={"Accept-Ranges": "bytes", "Content-Length": str(file_size)},
    )


@router.get("/{video_id}/frame")
def get_video_frame(video_id: str, t: float = 0.0, db: Session = Depends(get_db)):
    """Extract a crisp JPEG frame at timestamp `t` (seconds) for manual court calibration UI."""
    video = db.get(Video, video_id)
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")
    path = Path(video.proxy_path) if (video.proxy_path and Path(video.proxy_path).exists()) else Path(video.file_path)
    try:
        frame = extract_frame_at_timestamp(path, t)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
    if not ok:
        raise HTTPException(status_code=500, detail="Failed to encode frame")
    return Response(content=buf.tobytes(), media_type="image/jpeg", headers={"X-Frame-Width": str(frame.shape[1]), "X-Frame-Height": str(frame.shape[0])})


@router.get("/{video_id}/thumbnail")
def get_video_thumbnail(video_id: str, db: Session = Depends(get_db)):
    video = db.get(Video, video_id)
    if not video or not video.thumbnail_path or not Path(video.thumbnail_path).exists():
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    return Response(content=Path(video.thumbnail_path).read_bytes(), media_type="image/jpeg")


@router.delete("/{video_id}")
def delete_video(video_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Delete original video, proxy, thumbnails, parquet tracks, cache, and all DB records."""
    video = db.get(Video, video_id)
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")

    settings = get_settings()
    possessions = db.query(Possession).filter(Possession.video_id == video.id).all()
    for p in possessions:
        if p.tracking_parquet_path:
            Path(p.tracking_parquet_path).unlink(missing_ok=True)
    for fpath in (video.file_path, video.proxy_path, video.thumbnail_path):
        if fpath:
            Path(fpath).unlink(missing_ok=True)
    cache_dir = settings.data_dir / "cache" / video.id
    if cache_dir.exists():
        shutil.rmtree(cache_dir, ignore_errors=True)

    db.delete(video)
    db.commit()
    return {"deleted": True, "video_id": video_id}
