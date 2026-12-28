"""Player track identity binding, track merge/split/swap, team/player CRUD, and CSV/JSON roster import."""
from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Game, Player, PlayerIdentity, PlayerTacticalRole, PlayerTrack, Possession, Roster, ShotEvent, Team
from app.pipeline.orchestrator import refresh_geometry
from app.pipeline.track_continuity import remap_references
from app.pipeline.tracker import load_tracks_parquet
from app.schemas import (
    PlayerCreate,
    PlayerOut,
    RosterImportRequest,
    TeamCreate,
    TeamOut,
    TrackIdentityUpdate,
    TrackMergeRequest,
    TrackSplitRequest,
    TrackSwapRequest,
)

router = APIRouter(tags=["tracks_and_rosters"])


@router.patch("/api/tracks/{track_id}/identity")
def update_track_identity(track_id: str, body: TrackIdentityUpdate, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Bind or edit a tracked player's real name, jersey number, and team WITHOUT re-running video detection."""
    track = db.get(PlayerTrack, track_id)
    if not track:
        raise HTTPException(status_code=404, detail="Track not found")

    side_changed = body.team_side is not None and body.team_side != track.team_side
    if side_changed:
        track.team_side = body.team_side
        poss = db.get(Possession, track.possession_id)
        track.team_id = {"offense": poss.offensive_team_id, "defense": poss.defensive_team_id}.get(track.team_side)
    if body.team_id is not None:
        track.team_id = body.team_id
    if body.team_color_hex is not None:
        track.team_color_hex = body.team_color_hex

    ident = (
        db.query(PlayerIdentity)
        .filter(PlayerIdentity.track_id == track_id)
        .order_by(PlayerIdentity.is_confirmed.desc(), PlayerIdentity.updated_at.desc())
        .first()
    )

    old_number = ident.jersey_number if ident else None
    resolved_name = body.display_name
    resolved_jersey = body.jersey_number
    resolved_player_id = body.player_id

    if body.player_id:
        pl = db.get(Player, body.player_id)
        if pl:
            resolved_name = resolved_name or pl.short_name or pl.full_name
            resolved_jersey = resolved_jersey or pl.jersey_number

    if ident:
        if resolved_name is not None:
            ident.display_name = resolved_name
        if resolved_jersey is not None:
            ident.jersey_number = resolved_jersey
        if resolved_player_id is not None:
            ident.player_id = resolved_player_id
        ident.team_id = track.team_id
        if body.start_time is not None:
            ident.start_time = body.start_time
        if body.end_time is not None:
            ident.end_time = body.end_time
        ident.source = "manual"
        ident.identity_confidence = 1.0
        ident.is_confirmed = True
    else:
        ident = PlayerIdentity(
            track_id=track.id,
            possession_id=track.possession_id,
            player_id=resolved_player_id,
            display_name=resolved_name or f"Player #{track.track_num}",
            jersey_number=resolved_jersey,
            team_id=body.team_id or track.team_id,
            start_time=body.start_time or track.start_time,
            end_time=body.end_time or track.end_time,
            source="manual",
            identity_confidence=1.0,
            is_confirmed=True,
        )
        db.add(ident)

    if body.player_id is None and (side_changed or (
        "jersey_number" in body.model_fields_set and old_number != body.jersey_number
    )):
        ident.player_id = None
    if "jersey_number" in body.model_fields_set and not body.player_id:
        ident.jersey_number = body.jersey_number
    db.query(ShotEvent).filter_by(shooter_track_id=track.id).update({"shooter_player_id": ident.player_id})
    # Propagate updated player name/id directly into existing tactical role records for this track (no re-detection!)
    if resolved_name:
        db.query(PlayerTacticalRole).filter(PlayerTacticalRole.track_id == track.id).update(
            {"player_name": resolved_name, "player_id": ident.player_id}
        )

    if side_changed:
        refresh_geometry(db, track.possession_id, "team")
    db.commit()
    db.refresh(ident)
    return {
        "track_id": track.id,
        "display_name": ident.display_name,
        "jersey_number": ident.jersey_number,
        "player_id": ident.player_id,
        "team_side": track.team_side,
        "team_color_hex": track.team_color_hex,
        "is_confirmed": ident.is_confirmed,
        "source": ident.source,
    }


@router.post("/api/tracks/merge")
def merge_tracks(body: TrackMergeRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Merge two fragmented tracks belonging to the same player inside a possession."""
    src = db.get(PlayerTrack, body.source_track_id)
    dst = db.get(PlayerTrack, body.target_track_id)
    if not src or not dst or src.possession_id != dst.possession_id:
        raise HTTPException(status_code=404, detail="Both tracks must exist in the same possession.")

    if src.id == dst.id or src.is_deleted or dst.is_deleted:
        raise HTTPException(status_code=422, detail="Select two distinct active tracks")
    poss = db.get(Possession, dst.possession_id)
    if poss and poss.tracking_parquet_path:
        pp = Path(poss.tracking_parquet_path)
        df = load_tracks_parquet(pp)
        if not df.empty:
            df.loc[df["track_id"] == src.id, "track_id"] = dst.id
            df.loc[df["track_id"] == dst.id, "track_num"] = dst.track_num
            df = df.sort_values(["track_id", "timestamp"]).drop_duplicates(subset=["track_id", "timestamp"], keep="first")
            df.to_parquet(pp, index=False)

    dst.start_time = min(dst.start_time, src.start_time)
    dst.end_time = max(dst.end_time, src.end_time)
    dst.frame_count = dst.frame_count + src.frame_count
    src.is_deleted = True
    src.merged_into_track_id = dst.id
    remap_references(db, dst.possession_id, {src.id: dst.id})
    refresh_geometry(db, dst.possession_id, "merge")
    db.commit()
    return {"merged": True, "source_track_id": src.id, "target_track_id": dst.id}


@router.post("/api/tracks/{track_id}/split")
def split_track(track_id: str, body: TrackSplitRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Split an erroneously merged track at `split_time` into two independent tracks."""
    tr = db.get(PlayerTrack, track_id)
    if not tr:
        raise HTTPException(status_code=404, detail="Track not found")
    poss = db.get(Possession, tr.possession_id)
    if not poss or not poss.tracking_parquet_path:
        raise HTTPException(status_code=400, detail="No tracking trajectory file found")

    pp = Path(poss.tracking_parquet_path)
    df = load_tracks_parquet(pp)
    sub = df[df["track_id"] == tr.id]
    after = sub[sub["timestamp"] >= body.split_time]
    before = sub[sub["timestamp"] < body.split_time]
    if before.empty or after.empty:
        raise HTTPException(status_code=400, detail="split_time must partition existing trajectory points.")

    max_num = db.query(PlayerTrack).filter(PlayerTrack.possession_id == tr.possession_id).count() + 10
    new_tr = PlayerTrack(
        possession_id=tr.possession_id,
        video_id=tr.video_id,
        track_num=max_num,
        team_side=tr.team_side,
        team_id=tr.team_id,
        team_color_hex=tr.team_color_hex,
        color_label=tr.color_label,
        start_time=float(after["timestamp"].min()),
        end_time=float(after["timestamp"].max()),
        frame_count=len(after),
        avg_detection_confidence=tr.avg_detection_confidence,
        model_version=tr.model_version,
    )
    db.add(new_tr)
    db.flush()

    db.add(
        PlayerIdentity(
            track_id=new_tr.id,
            possession_id=tr.possession_id,
            display_name=f"{tr.color_label or 'Player'} #{max_num}",
            source="manual",
            identity_confidence=0.3,
            is_confirmed=False,
        )
    )
    tr.end_time = float(before["timestamp"].max())
    tr.frame_count = len(before)

    mask = (df["track_id"] == tr.id) & (df["timestamp"] >= body.split_time)
    df.loc[mask, "track_id"] = new_tr.id
    df.loc[mask, "track_num"] = new_tr.track_num
    df.to_parquet(pp, index=False)
    remap_references(db, tr.possession_id, {tr.id: new_tr.id}, body.split_time)
    refresh_geometry(db, tr.possession_id, "split")
    db.commit()
    return {"split": True, "original_track_id": tr.id, "new_track_id": new_tr.id}


@router.post("/api/tracks/{track_id}/swap")
def swap_tracks(track_id: str, body: TrackSwapRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Repair an ID switch by swapping two tracks' trajectory points from `from_time` onward."""
    t1 = db.get(PlayerTrack, track_id)
    t2 = db.get(PlayerTrack, body.other_track_id)
    if not t1 or not t2 or t1.possession_id != t2.possession_id:
        raise HTTPException(status_code=404, detail="Both tracks must exist in the same possession.")
    poss = db.get(Possession, t1.possession_id)
    if not poss or not poss.tracking_parquet_path:
        raise HTTPException(status_code=400, detail="No tracking file found.")

    pp = Path(poss.tracking_parquet_path)
    df = load_tracks_parquet(pp)
    m1 = (df["track_id"] == t1.id) & (df["timestamp"] >= body.from_time)
    m2 = (df["track_id"] == t2.id) & (df["timestamp"] >= body.from_time)
    if t1.id == t2.id or t1.is_deleted or t2.is_deleted or not m1.any() or not m2.any():
        raise HTTPException(status_code=422, detail="Select two active tracks with samples after the swap")
    df.loc[m1, ["track_id", "track_num"]] = [t2.id, t2.track_num]
    df.loc[m2, ["track_id", "track_num"]] = [t1.id, t1.track_num]
    for track in (t1, t2):
        times = df.loc[df["track_id"] == track.id, "timestamp"]
        track.start_time, track.end_time, track.frame_count = float(times.min()), float(times.max()), len(times)
    df.sort_values(["track_id", "timestamp"]).to_parquet(pp, index=False)
    remap_references(db, t1.possession_id, {t1.id: t2.id, t2.id: t1.id}, body.from_time)
    refresh_geometry(db, t1.possession_id, "swap")
    db.commit()
    return {"swapped": True, "track_a": t1.id, "track_b": t2.id, "from_time": body.from_time}


@router.delete("/api/tracks/{track_id}")
def delete_track(track_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    tr = db.get(PlayerTrack, track_id)
    if not tr:
        raise HTTPException(status_code=404, detail="Track not found")
    tr.is_deleted = True
    db.commit()
    return {"deleted": True, "track_id": track_id}


# --- Teams / Players / Rosters ---
@router.get("/api/teams", response_model=list[TeamOut])
def list_teams(db: Session = Depends(get_db)):
    return [TeamOut.model_validate(t) for t in db.query(Team).order_by(Team.abbreviation.asc()).all()]


@router.post("/api/teams", response_model=TeamOut)
def create_team(body: TeamCreate, db: Session = Depends(get_db)):
    t = Team(**body.model_dump())
    db.add(t)
    db.commit()
    db.refresh(t)
    return TeamOut.model_validate(t)


@router.get("/api/players", response_model=list[PlayerOut])
def list_players(team_id: str | None = None, db: Session = Depends(get_db)):
    q = db.query(Player)
    if team_id:
        q = q.filter(Player.team_id == team_id)
    return [PlayerOut.model_validate(p) for p in q.order_by(Player.full_name.asc()).all()]


@router.post("/api/players", response_model=PlayerOut)
def create_player(body: PlayerCreate, db: Session = Depends(get_db)):
    pl = Player(
        nba_player_id=body.nba_player_id,
        full_name=body.full_name,
        short_name=body.short_name or body.full_name.split()[-1],
        jersey_number=body.jersey_number,
        position=body.position,
        height_cm=body.height_cm,
        team_id=body.team_id,
    )
    db.add(pl)
    db.commit()
    db.refresh(pl)
    return PlayerOut.model_validate(pl)


@router.post("/api/rosters/import-json")
def import_roster_json(body: RosterImportRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    if not db.get(Game, body.game_id) or not db.get(Team, body.team_id):
        raise HTTPException(status_code=404, detail="Game or Team not found")
    imported = 0
    for p in body.players:
        pl = Player(
            nba_player_id=p.nba_player_id,
            full_name=p.full_name.strip(),
            short_name=p.short_name or p.full_name.strip().split()[-1],
            jersey_number=p.jersey_number,
            position=p.position,
            height_cm=p.height_cm,
            team_id=body.team_id,
        )
        db.add(pl)
        db.flush()
        db.add(
            Roster(
                game_id=body.game_id,
                team_id=body.team_id,
                player_id=pl.id,
                jersey_number=p.jersey_number,
                is_starter=p.is_starter,
                is_on_court=p.is_on_court,
            )
        )
        imported += 1
    db.commit()
    return {"imported": imported, "game_id": body.game_id, "team_id": body.team_id}


@router.post("/api/rosters/import-csv")
async def import_roster_csv(
    game_id: str = Form(...),
    team_id: str = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Import roster CSV with columns: full_name, jersey_number, position, nba_player_id, is_starter."""
    if not db.get(Game, game_id) or not db.get(Team, team_id):
        raise HTTPException(status_code=404, detail="Game or Team not found")
    raw = (await file.read()).decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(raw))
    imported = 0
    for row in reader:
        name = (row.get("full_name") or row.get("name") or "").strip()
        if not name:
            continue
        nba_id_raw = (row.get("nba_player_id") or "").strip()
        pl = Player(
            nba_player_id=int(nba_id_raw) if nba_id_raw.isdigit() else None,
            full_name=name,
            short_name=(row.get("short_name") or name.split()[-1]).strip(),
            jersey_number=(row.get("jersey_number") or row.get("number") or "").strip() or None,
            position=(row.get("position") or "").strip() or None,
            team_id=team_id,
        )
        db.add(pl)
        db.flush()
        db.add(
            Roster(
                game_id=game_id,
                team_id=team_id,
                player_id=pl.id,
                jersey_number=pl.jersey_number,
                is_starter=str(row.get("is_starter", "")).lower() in ("1", "true", "yes"),
                is_on_court=str(row.get("is_on_court", "")).lower() in ("1", "true", "yes"),
            )
        )
        imported += 1
    db.commit()
    return {"imported": imported, "game_id": game_id, "team_id": team_id}
