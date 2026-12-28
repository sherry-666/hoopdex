"""Analytics endpoints: Dashboard summary, Possession Library, Team Tactical DNA, Player Tactical Profile."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Player, PlayerTacticalRole, Possession, ProcessingJob, Team, Video
from app.pipeline.analytics import (
    compute_player_tactical_profile,
    compute_team_tactical_dna,
    search_possession_library,
)
from app.pipeline.gemini_service import get_gemini_status
from app.pipeline.local_tactical_ml import get_local_ml_status

router = APIRouter(tags=["analytics"])


@router.get("/api/analytics/dashboard")
def get_dashboard(db: Session = Depends(get_db)) -> dict[str, Any]:
    videos = db.query(Video).order_by(Video.created_at.desc()).limit(20).all()
    all_poss = db.query(Possession).filter(Possession.is_replay == False).all()  # noqa: E712
    analyzed_count = sum(1 for p in all_poss if p.status == "analyzed")
    reviewed_count = sum(1 for p in all_poss if p.review_status in ("confirmed", "corrected"))
    pending_review_count = sum(1 for p in all_poss if p.review_status == "unreviewed")
    teams = db.query(Team).order_by(Team.abbreviation.asc()).all()
    jobs = db.query(ProcessingJob).order_by(ProcessingJob.created_at.desc()).limit(10).all()

    return {
        "counts": {
            "videos": db.query(Video).count(),
            "possessions_total": len(all_poss),
            "possessions_analyzed": analyzed_count,
            "possessions_reviewed": reviewed_count,
            "possessions_pending_review": pending_review_count,
            "teams": len(teams),
            "players": db.query(Player).count(),
        },
        "recent_videos": [
            {
                "id": v.id,
                "title": v.title,
                "source_type": v.source_type,
                "duration_seconds": v.duration_seconds,
                "width": v.width,
                "height": v.height,
                "fps": v.fps,
                "status": v.status,
                "created_at": v.created_at.isoformat(),
                "possession_count": db.query(Possession).filter(Possession.video_id == v.id, Possession.is_replay == False).count(),  # noqa: E712
            }
            for v in videos
        ],
        "teams": [
            {"id": t.id, "abbreviation": t.abbreviation, "name": t.name, "primary_color": t.primary_color}
            for t in teams
        ],
        "recent_jobs": [
            {
                "id": j.id,
                "video_id": j.video_id,
                "job_type": j.job_type,
                "status": j.status,
                "current_stage": j.current_stage,
                "progress": j.progress,
                "message": j.message,
                "created_at": j.created_at.isoformat(),
            }
            for j in jobs
        ],
        "api_usage": get_gemini_status(db),
        "local_ml": get_local_ml_status(db),
    }


@router.get("/api/analytics/library")
def get_possession_library(
    team_id: str | None = None,
    opponent_id: str | None = None,
    player_name: str | None = None,
    offensive_alignment: str | None = None,
    offensive_system: str | None = None,
    offensive_action: str | None = None,
    base_defense: str | None = None,
    screen_coverage: str | None = None,
    review_status: str | None = None,
    possession_complete: bool | None = None,
    shot_made: bool | None = None,
    min_confidence: float | None = None,
    include_replays: bool = False,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return search_possession_library(
        db,
        team_id=team_id,
        opponent_id=opponent_id,
        player_name=player_name,
        offensive_alignment=offensive_alignment,
        offensive_system=offensive_system,
        offensive_action=offensive_action,
        base_defense=base_defense,
        screen_coverage=screen_coverage,
        review_status=review_status,
        possession_complete=possession_complete,
        shot_made=shot_made,
        min_confidence=min_confidence,
        include_replays=include_replays,
    )


@router.get("/api/teams/{team_id}/tactical-dna")
def get_team_tactical_dna(team_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        return compute_team_tactical_dna(db, team_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/api/players/{player_id}/tactical-profile")
def get_player_tactical_profile(player_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    return compute_player_tactical_profile(db, player_id)


@router.get("/api/analytics/tracked-players")
def list_tracked_players(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    """List distinct players appearing in tactical role records or roster table for Profile picker."""
    out: dict[str, dict[str, Any]] = {}
    for p in db.query(Player).all():
        out[p.id] = {"id": p.id, "name": p.full_name, "jersey_number": p.jersey_number, "source": "roster"}
    for r in db.query(PlayerTacticalRole).all():
        key = r.player_id or r.player_name
        if key not in out:
            out[key] = {"id": key, "name": r.player_name, "jersey_number": None, "source": "tracked"}
    return list(out.values())
