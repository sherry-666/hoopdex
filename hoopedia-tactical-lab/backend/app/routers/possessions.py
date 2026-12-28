"""Possession management, manual split/merge/delete, tracking read/edit, tactical analysis, and human review."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    AIAnalysis,
    Game,
    PlayerTrack,
    PlayerIdentity,
    ManualCorrection,
    Possession,
    ReviewHistory,
    ShotEvent,
    TacticalClassification,
    Video,
)
from app.pipeline.gemini_service import estimate_possession_cost, get_gemini_status
from app.pipeline.local_tactical_ml import get_local_ml_status
from app.pipeline.orchestrator import get_possession_tracking_payload, run_possession_tactical_analysis
from app.pipeline.possession_context import CONTEXT_CORRECTION, fields_set_by_person
from app.schemas import (
    AnalyzePossessionRequest,
    ManualPositionEdit,
    PossessionCreate,
    PossessionMergeRequest,
    PossessionOut,
    PossessionSplitRequest,
    PossessionUpdate,
    ReviewPossessionRequest,
)

router = APIRouter(prefix="/api/possessions", tags=["possessions"])


def _remember_sides_set_by_person(db: Session, possession_id: str, changes: dict[str, Any]) -> None:
    """Keep the pipeline from inferring over the attacking team or direction that a person has set."""
    keys = {"offensive_team_id", "offensive_direction"} & changes.keys()
    if not keys:
        return
    # One current override per field. Clearing one must not clear the other.
    rows = db.query(ManualCorrection).filter_by(
        possession_id=possession_id, target_type=CONTEXT_CORRECTION, is_active=True,
    )
    kept = {key: value for row in rows for key, value in (row.payload_json or {}).items() if key not in keys}
    rows.update({"is_active": False})
    kept.update({k: changes[k] for k in keys if changes[k] not in (None, "unknown")})
    if kept:
        db.add(ManualCorrection(possession_id=possession_id, target_type=CONTEXT_CORRECTION, version=0, payload_json=kept))


@router.post("", response_model=PossessionOut)
def create_possession(body: PossessionCreate, db: Session = Depends(get_db)):
    video = db.get(Video, body.video_id)
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")
    if body.end_time <= body.start_time:
        raise HTTPException(status_code=400, detail="end_time must be greater than start_time")
    existing_n = db.query(Possession).filter(Possession.video_id == video.id).count()
    code = body.code or f"P{existing_n + 1:03d}"
    p = Possession(
        code=code,
        video_id=video.id,
        game_id=video.game_id,
        source_type=video.source_type,
        start_time=round(body.start_time, 3),
        end_time=round(body.end_time, 3),
        quarter=body.quarter,
        game_clock=body.game_clock,
        score_home=body.score_home,
        score_away=body.score_away,
        offensive_team_id=body.offensive_team_id,
        defensive_team_id=body.defensive_team_id,
        offensive_direction=body.offensive_direction,
        possession_complete=body.possession_complete,
        is_replay=body.is_replay,
        replay_of=body.replay_of,
        notes=body.notes,
        status="pending",
    )
    db.add(p)
    db.flush()
    # The workspace always sends the home team, so only an explicit direction counts as a person's choice
    if "offensive_direction" in body.model_fields_set:
        _remember_sides_set_by_person(db, p.id, {"offensive_direction": body.offensive_direction})
    db.commit()
    db.refresh(p)
    return PossessionOut.model_validate(p)


@router.get("/{possession_id}", response_model=PossessionOut)
def get_possession(possession_id: str, db: Session = Depends(get_db)):
    p = db.get(Possession, possession_id)
    if not p:
        raise HTTPException(status_code=404, detail="Possession not found")
    return PossessionOut.model_validate(p)


def _refresh_geometry(db: Session, possession_id: str, target_type: str) -> None:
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


@router.patch("/{possession_id}", response_model=PossessionOut)
def update_possession(possession_id: str, body: PossessionUpdate, db: Session = Depends(get_db)):
    p = db.get(Possession, possession_id)
    if not p:
        raise HTTPException(status_code=404, detail="Possession not found")
    changes = body.model_dump(exclude_unset=True)
    game = db.get(Game, p.game_id) if p.game_id else None
    if changes.get("offensive_direction", "unknown") is None:
        changes["offensive_direction"] = "unknown"
    if game and ("offensive_team_id" in changes or "defensive_team_id" in changes):
        teams = (game.home_team_id, game.away_team_id)
        for key, other in (("offensive_team_id", "defensive_team_id"), ("defensive_team_id", "offensive_team_id")):
            if key not in changes:
                continue
            team = changes[key]
            if team and team not in teams:
                raise HTTPException(status_code=422, detail="Team is not in this game")
            opposite = (teams[1] if team == teams[0] else teams[0]) if team else None
            if other in changes and changes[other] != opposite:
                raise HTTPException(status_code=422, detail="Offense and defense must be opposing teams")
            changes[other] = opposite
            break
    changed = {field for field, val in changes.items() if getattr(p, field) != val}
    for field, val in changes.items():
        setattr(p, field, val)
    _remember_sides_set_by_person(db, p.id, changes)
    if "offensive_team_id" in changed:
        tracks = db.query(PlayerTrack).filter_by(possession_id=p.id).all()
        for track in tracks:
            if track.team_side == "referee" or (track.team_side == "unknown" and not track.team_id):
                continue
            if track.team_id:
                if not p.offensive_team_id:
                    track.team_side = "unknown"
                else:
                    track.team_side = "offense" if track.team_id == p.offensive_team_id else "defense"
            else:
                track.team_id = p.offensive_team_id if track.team_side == "offense" else p.defensive_team_id
                db.query(PlayerIdentity).filter_by(track_id=track.id).update({"team_id": track.team_id})
    if changed.intersection({"offensive_team_id", "defensive_team_id", "offensive_direction"}):
        _refresh_geometry(db, p.id, "context")
    db.commit()
    db.refresh(p)
    return PossessionOut.model_validate(p)


@router.delete("/{possession_id}")
def delete_possession(possession_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    p = db.get(Possession, possession_id)
    if not p:
        raise HTTPException(status_code=404, detail="Possession not found")
    if p.tracking_parquet_path:
        Path(p.tracking_parquet_path).unlink(missing_ok=True)
    db.delete(p)
    db.commit()
    return {"deleted": True, "possession_id": possession_id}


@router.post("/{possession_id}/split", response_model=list[PossessionOut])
def split_possession(possession_id: str, body: PossessionSplitRequest, db: Session = Depends(get_db)):
    p = db.get(Possession, possession_id)
    if not p:
        raise HTTPException(status_code=404, detail="Possession not found")
    st = round(body.split_time, 3)
    if not (p.start_time + 0.3 < st < p.end_time - 0.3):
        raise HTTPException(status_code=400, detail="split_time must fall inside possession bounds with >= 0.3s margin.")
    orig_end = p.end_time
    p.end_time = st
    count = db.query(Possession).filter(Possession.video_id == p.video_id).count()
    p2 = Possession(
        code=f"P{count + 1:03d}",
        video_id=p.video_id,
        game_id=p.game_id,
        source_type=p.source_type,
        start_time=st,
        end_time=orig_end,
        quarter=p.quarter,
        offensive_team_id=p.offensive_team_id,
        defensive_team_id=p.defensive_team_id,
        offensive_direction=p.offensive_direction,
        status="pending",
    )
    db.add(p2)
    db.flush()
    inherited = {f: getattr(p, f) for f in fields_set_by_person(db, p.id)}
    _remember_sides_set_by_person(db, p2.id, inherited)
    db.commit()
    db.refresh(p)
    db.refresh(p2)
    return [PossessionOut.model_validate(p), PossessionOut.model_validate(p2)]


@router.post("/{possession_id}/merge", response_model=PossessionOut)
def merge_possession(possession_id: str, body: PossessionMergeRequest, db: Session = Depends(get_db)):
    p1 = db.get(Possession, possession_id)
    p2 = db.get(Possession, body.other_possession_id)
    if not p1 or not p2 or p1.video_id != p2.video_id:
        raise HTTPException(status_code=404, detail="Both possessions must exist in the same video.")
    p1.start_time = min(p1.start_time, p2.start_time)
    p1.end_time = max(p1.end_time, p2.end_time)
    db.delete(p2)
    db.commit()
    db.refresh(p1)
    return PossessionOut.model_validate(p1)


@router.get("/{possession_id}/tracking")
def get_tracking(possession_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        return get_possession_tracking_payload(db, possession_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/{possession_id}/actions")
def get_possession_actions(possession_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Return structured chronological basketball action sequence (Layer 2 play-by-play JSON)
    suitable for automated unit tests, downstream Layer-3/4 tactical reasoning, and UI inspection.
    """
    poss = db.get(Possession, possession_id)
    if not poss:
        raise HTTPException(status_code=404, detail="Possession not found")
    payload = get_possession_tracking_payload(db, possession_id)
    seq = payload.get("action_sequence", [])
    return {
        "possession_id": poss.id,
        "code": poss.code,
        "start_time": poss.start_time,
        "end_time": poss.end_time,
        "offensive_direction": poss.offensive_direction,
        "action_count": len(seq),
        "action_sequence": seq,
        "action_lines_zh": payload.get("action_lines_zh", []),
        "action_lines_en": payload.get("action_lines_en", []),
        "shots": payload.get("shots", []),
    }


@router.post("/{possession_id}/manual-edit")
def add_manual_edit(possession_id: str, body: ManualPositionEdit, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Store manual tactical board edits (drag player, move ball, add/delete player, draw arrow/screen/note)
    strictly separately from raw AI detections. Supports undo/redo.
    """
    poss = db.get(Possession, possession_id)
    if not poss:
        raise HTTPException(status_code=404, detail="Possession not found")

    version = db.query(ManualCorrection).filter(ManualCorrection.possession_id == possession_id).count() + 1
    payload = dict(body.payload)
    if body.track_id is not None:
        payload["track_id"] = body.track_id
    if body.court_x is not None:
        payload["court_x"] = round(float(body.court_x), 3)
    if body.court_y is not None:
        payload["court_y"] = round(float(body.court_y), 3)

    corr = ManualCorrection(
        possession_id=possession_id,
        target_type=body.target_type,
        version=version,
        timestamp=round(float(body.timestamp), 3),
        payload_json=payload,
        is_active=True,
    )
    if body.target_type in ("player_position", "ball_position", "player_add") and (
        payload.get("court_x") is None or payload.get("court_y") is None
    ):
        raise HTTPException(status_code=422, detail="Court coordinates required")
    db.add(corr)
    _refresh_geometry(db, possession_id, corr.target_type)
    db.commit()
    db.refresh(corr)
    return {"id": corr.id, "version": corr.version, "target_type": corr.target_type, "timestamp": corr.timestamp, "payload": payload}


@router.post("/{possession_id}/manual-edit/undo")
def undo_manual_edit(possession_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    last = (
        db.query(ManualCorrection)
        .filter(
            ManualCorrection.possession_id == possession_id,
            ManualCorrection.is_active == True,  # noqa: E712
            ManualCorrection.target_type != CONTEXT_CORRECTION,
        )
        .order_by(ManualCorrection.version.desc())
        .first()
    )
    if not last:
        return {"undone": False}
    last.is_active = False
    _refresh_geometry(db, possession_id, last.target_type)
    db.commit()
    return {"undone": True, "id": last.id, "version": last.version}


@router.post("/{possession_id}/manual-edit/redo")
def redo_manual_edit(possession_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    next_inactive = (
        db.query(ManualCorrection)
        .filter(
            ManualCorrection.possession_id == possession_id,
            ManualCorrection.is_active == False,  # noqa: E712
            ManualCorrection.target_type != CONTEXT_CORRECTION,
        )
        .order_by(ManualCorrection.version.asc())
        .first()
    )
    if not next_inactive:
        return {"redone": False}
    next_inactive.is_active = True
    _refresh_geometry(db, possession_id, next_inactive.target_type)
    db.commit()
    return {"redone": True, "id": next_inactive.id, "version": next_inactive.version}


@router.get("/{possession_id}/tactics")
def get_tactics(possession_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    poss = db.get(Possession, possession_id)
    if not poss:
        raise HTTPException(status_code=404, detail="Possession not found")
    active = (
        db.query(TacticalClassification)
        .filter(TacticalClassification.possession_id == possession_id, TacticalClassification.is_active == True)  # noqa: E712
        .order_by(TacticalClassification.version.desc())
        .first()
    )
    history = (
        db.query(TacticalClassification)
        .filter(TacticalClassification.possession_id == possession_id)
        .order_by(TacticalClassification.version.desc())
        .all()
    )
    ai_rows = db.query(AIAnalysis).filter(AIAnalysis.possession_id == possession_id).order_by(AIAnalysis.created_at.desc()).limit(5).all()
    reviews = db.query(ReviewHistory).filter(ReviewHistory.possession_id == possession_id).order_by(ReviewHistory.created_at.desc()).all()

    return {
        "possession_id": possession_id,
        "review_status": poss.review_status,
        "active": {
            "id": active.id,
            "version": active.version,
            "source": active.source,
            "model_version": active.model_version,
            "structured": active.structured_json,
            "created_at": active.created_at.isoformat(),
        } if active else None,
        "versions": [
            {"id": h.id, "version": h.version, "source": h.source, "is_active": h.is_active, "model_version": h.model_version, "created_at": h.created_at.isoformat()}
            for h in history
        ],
        "ai_runs": [
            {"id": a.id, "model_name": a.model_name, "status": a.status, "error_message": a.error_message, "created_at": a.created_at.isoformat()}
            for a in ai_rows
        ],
        "reviews": [
            {"id": r.id, "reviewer": r.reviewer, "previous_status": r.previous_status, "new_status": r.new_status, "notes": r.notes, "diff": r.diff_json, "created_at": r.created_at.isoformat()}
            for r in reviews
        ],
        "gemini_status": get_gemini_status(db),
        "gemini_cost_estimate": estimate_possession_cost(max(1.0, poss.end_time - poss.start_time)),
        "local_ml_status": get_local_ml_status(db),
    }


@router.post("/{possession_id}/analyze")
def analyze_possession(possession_id: str, body: AnalyzePossessionRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        return run_possession_tactical_analysis(
            db,
            possession_id,
            use_rules=body.use_rules,
            use_gemini=body.use_gemini,
            confirm_cloud_upload=body.confirm_cloud_upload,
            force_refresh=body.force_refresh,
            max_cost_usd=body.max_cost_usd,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/{possession_id}/review")
def review_possession(possession_id: str, body: ReviewPossessionRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Human-in-the-loop review endpoint saving corrected tactical labels as an independent version."""
    poss = db.get(Possession, possession_id)
    if not poss:
        raise HTTPException(status_code=404, detail="Possession not found")

    prev_status = poss.review_status
    poss.review_status = body.review_status
    poss.human_reviewed_at = datetime.now(timezone.utc)
    if poss.earliest_prediction_available_at is None:
        poss.earliest_prediction_available_at = poss.human_reviewed_at
    if body.points_scored is not None:
        poss.points_scored = body.points_scored
    if body.turnover is not None:
        poss.turnover = body.turnover
    if body.possession_complete is not None:
        poss.possession_complete = body.possession_complete
    if body.notes is not None:
        poss.notes = body.notes

    active = (
        db.query(TacticalClassification)
        .filter(TacticalClassification.possession_id == possession_id, TacticalClassification.is_active == True)  # noqa: E712
        .first()
    )
    diff: dict[str, Any] = {}
    base_structured = dict(active.structured_json) if (active and active.structured_json) else {}
    if body.structured_override:
        base_structured.update(body.structured_override)

    # Apply granular tactical overrides cleanly into a new human-reviewed version
    off = dict(base_structured.get("offense") or {})
    defn = dict(base_structured.get("defense") or {})
    res = dict(base_structured.get("result") or {})

    if body.offensive_alignment is not None:
        diff["offensive_alignment"] = {"from": active.offensive_alignment if active else None, "to": body.offensive_alignment}
        off["alignment"] = {**(off.get("alignment") or {}), "label": body.offensive_alignment, "confidence": 1.0, "evidence": "Human-reviewed label."}
    if body.offensive_system is not None:
        diff["offensive_system"] = {"from": active.offensive_system if active else None, "to": body.offensive_system}
        off["system"] = {**(off.get("system") or {}), "label": body.offensive_system, "is_candidate": False, "confidence": 1.0, "evidence": "Human-reviewed label."}
    if body.finishing_play_type is not None:
        diff["finishing_play_type"] = {"from": active.finishing_play_type if active else None, "to": body.finishing_play_type}
        off["finishing_play_type"] = {**(off.get("finishing_play_type") or {}), "label": body.finishing_play_type, "confidence": 1.0, "evidence": "Human-reviewed label."}
    if body.base_defense is not None:
        diff["base_defense"] = {"from": active.base_defense if active else None, "to": body.base_defense}
        defn["base_defense"] = {**(defn.get("base_defense") or {}), "label": body.base_defense, "confidence": 1.0, "evidence": "Human-reviewed label."}
    if body.defensive_formation is not None:
        diff["defensive_formation"] = {"from": active.defensive_formation if active else None, "to": body.defensive_formation}
        defn["formation"] = {**(defn.get("formation") or {}), "label": body.defensive_formation, "confidence": 1.0, "evidence": "Human-reviewed label."}
    if body.screen_navigation is not None:
        defn["screen_navigation"] = {**(defn.get("screen_navigation") or {}), "label": body.screen_navigation, "confidence": 1.0, "evidence": "Human-reviewed label."}
    if body.screen_coverage is not None:
        diff["screen_coverage"] = {"from": active.screen_coverage if active else None, "to": body.screen_coverage}
        defn["screen_coverage"] = {**(defn.get("screen_coverage") or {}), "label": body.screen_coverage, "confidence": 1.0, "evidence": "Human-reviewed label."}

    if body.shot_made is not None:
        res["shot_made"] = body.shot_made
    if body.shot_type is not None:
        res["shot_type"] = body.shot_type
    if body.shot_zone is not None:
        res["shot_zone"] = body.shot_zone
    if body.points_scored is not None:
        res["points"] = body.points_scored
    if body.turnover is not None:
        res["turnover"] = body.turnover

    base_structured["offense"] = off
    base_structured["defense"] = defn
    base_structured["result"] = res
    if "quality" in base_structured:
        base_structured["quality"]["human_review_required"] = body.review_status not in ("confirmed", "corrected")

    if diff or body.structured_override or body.review_status == "corrected":
        next_ver = db.query(TacticalClassification).filter(TacticalClassification.possession_id == possession_id).count() + 1
        db.query(TacticalClassification).filter(TacticalClassification.possession_id == possession_id).update({"is_active": False})
        new_tc = TacticalClassification(
            possession_id=possession_id,
            version=next_ver,
            source="human",
            is_active=True,
            offensive_alignment=body.offensive_alignment or (active.offensive_alignment if active else "Unknown"),
            offensive_system=body.offensive_system or (active.offensive_system if active else "Unknown"),
            offensive_system_is_candidate=False,
            finishing_play_type=body.finishing_play_type or (active.finishing_play_type if active else "Unknown"),
            base_defense=body.base_defense or (active.base_defense if active else "Unknown"),
            defensive_formation=body.defensive_formation if body.defensive_formation is not None else (active.defensive_formation if active else None),
            screen_navigation=body.screen_navigation if body.screen_navigation is not None else (active.screen_navigation if active else None),
            screen_coverage=body.screen_coverage if body.screen_coverage is not None else (active.screen_coverage if active else None),
            structured_json=base_structured,
            tactical_confidence=1.0 if body.review_status in ("confirmed", "corrected") else 0.0,
            model_version="human-review-v1",
        )
        db.add(new_tc)

    if body.shot_made is not None or body.shot_type is not None or body.shot_zone is not None:
        shot = db.query(ShotEvent).filter(ShotEvent.possession_id == possession_id).first()
        if shot:
            if body.shot_made is not None:
                shot.shot_made = body.shot_made
            if body.shot_type is not None:
                shot.shot_type = body.shot_type
            if body.shot_zone is not None:
                shot.shot_zone = body.shot_zone
            if body.points_scored is not None:
                shot.points = body.points_scored
            shot.source = "human"
        else:
            db.add(
                ShotEvent(
                    possession_id=possession_id,
                    timestamp=poss.end_time,
                    shot_type=body.shot_type,
                    shot_zone=body.shot_zone,
                    shot_made=body.shot_made,
                    points=body.points_scored,
                    confidence=1.0,
                    source="human",
                )
            )

    db.add(
        ReviewHistory(
            possession_id=possession_id,
            reviewer=body.reviewer,
            previous_status=prev_status,
            new_status=body.review_status,
            diff_json=diff,
            notes=body.notes,
        )
    )
    db.commit()
    return {"reviewed": True, "possession_id": possession_id, "review_status": poss.review_status, "diff": diff}
