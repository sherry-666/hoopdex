"""Export endpoints: 2D Tactical Board MP4, Side-by-Side MP4, PNG snapshot, JSON, CSV, Parquet, Report."""
from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any

import cv2
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models import Possession, TacticalClassification, Video
from app.pipeline.exporter import (
    board_frame_data,
    export_tactical_board_video,
    render_court_board_frame,
)
from app.pipeline.orchestrator import get_effective_tracking

router = APIRouter(prefix="/api/export", tags=["export"])


@router.get("/{possession_id}")
def export_possession(
    possession_id: str,
    format: str = "json",
    theme: str = "dark",
    timestamp: float | None = None,
    fps: float = 20.0,
    db: Session = Depends(get_db),
):
    """Export a possession in any requested format:
    - `mp4_board`: 2D Tactical Board animation MP4
    - `mp4_side_by_side`: Original Video + 2D Tactical Board side-by-side MP4
    - `png`: Single tactical board frame PNG at `timestamp`
    - `json`: Complete structured possession JSON (tracking + tactics + metadata)
    - `game_json`: Full video/game all-possessions JSON bundle
    - `coords_csv`: Frame-level player 2D coordinates CSV
    - `stats_csv`: Tactical summary CSV for all possessions in this video
    - `parquet`: Corrected trajectory Parquet file
    - `raw_parquet`: Raw trajectory Parquet file
    - `report_md`: Bilingual Markdown tactical report
    """
    poss = db.get(Possession, possession_id)
    if not poss:
        raise HTTPException(status_code=404, detail="Possession not found")
    video = db.get(Video, poss.video_id)
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")

    settings = get_settings()
    payload, df = get_effective_tracking(db, possession_id)
    track_meta = {t["track_id"]: t for t in payload["tracks"]}
    tc = (
        db.query(TacticalClassification)
        .filter(TacticalClassification.possession_id == possession_id, TacticalClassification.is_active == True)  # noqa: E712
        .first()
    )
    tactic_tag = (
        f"Off: {tc.offensive_alignment} / {tc.offensive_system} | Def: {tc.base_defense}"
        + (f" ({tc.screen_coverage})" if tc.screen_coverage else "")
        if tc
        else f"{poss.code} ({poss.source_type})"
    )

    fmt = format.lower()
    if fmt == "actions_json":
        out_act = {
            "possession_id": poss.id,
            "code": poss.code,
            "video_id": poss.video_id,
            "start_time": poss.start_time,
            "end_time": poss.end_time,
            "offensive_direction": poss.offensive_direction,
            "action_count": len(payload.get("action_sequence", [])),
            "play_breakdowns": payload.get("play_breakdowns", []),
            "action_sequence": payload.get("action_sequence", []),
            "action_lines_zh": payload.get("action_lines_zh", []),
            "action_lines_en": payload.get("action_lines_en", []),
            "shots": payload.get("shots", []),
        }
        return Response(
            content=json.dumps(out_act, ensure_ascii=False, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{poss.code}_actions.json"'},
        )

    if fmt == "json":
        out = {
            "possession": {
                "id": poss.id,
                "code": poss.code,
                "video_id": poss.video_id,
                "source_type": poss.source_type,
                "start_time": poss.start_time,
                "end_time": poss.end_time,
                "review_status": poss.review_status,
                "points_scored": poss.points_scored,
                "turnover": poss.turnover,
                "data_generated_at": poss.data_generated_at.isoformat() if poss.data_generated_at else None,
                "human_reviewed_at": poss.human_reviewed_at.isoformat() if poss.human_reviewed_at else None,
                "earliest_prediction_available_at": poss.earliest_prediction_available_at.isoformat() if poss.earliest_prediction_available_at else None,
            },
            "play_breakdowns": payload.get("play_breakdowns", []),
            "action_sequence": payload.get("action_sequence", []),
            "tactics": tc.structured_json if tc else None,
            "tracking": payload,
        }
        return Response(
            content=json.dumps(out, ensure_ascii=False, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{poss.code}_{poss.id}.json"'},
        )

    if fmt == "game_json":
        all_p = db.query(Possession).filter(Possession.video_id == video.id).order_by(Possession.start_time.asc()).all()
        bundle = {
            "video": {"id": video.id, "title": video.title, "source_type": video.source_type, "duration_seconds": video.duration_seconds},
            "possessions": [
                {
                    "id": p.id,
                    "code": p.code,
                    "start_time": p.start_time,
                    "end_time": p.end_time,
                    "review_status": p.review_status,
                    "is_replay": p.is_replay,
                    "tactics": (
                        db.query(TacticalClassification)
                        .filter(TacticalClassification.possession_id == p.id, TacticalClassification.is_active == True)  # noqa: E712
                        .first()
                    ).structured_json
                    if db.query(TacticalClassification).filter(TacticalClassification.possession_id == p.id, TacticalClassification.is_active == True).first()  # noqa: E712
                    else None,
                }
                for p in all_p
            ],
        }
        return Response(
            content=json.dumps(bundle, ensure_ascii=False, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="game_{video.id}.json"'},
        )

    if fmt == "coords_csv":
        buf = io.StringIO()
        if not df.empty:
            df_out = df.copy()
            df_out["player_name"] = df_out["track_id"].map(lambda t: track_meta.get(str(t), {}).get("display_name", str(t)))
            df_out["jersey_number"] = df_out["track_id"].map(lambda t: track_meta.get(str(t), {}).get("jersey_number", ""))
            df_out["team_side"] = df_out["track_id"].map(lambda t: track_meta.get(str(t), {}).get("team_side", ""))
            df_out.to_csv(buf, index=False)
        else:
            buf.write("track_id,timestamp,court_x,court_y\n")
        return Response(
            content=buf.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{poss.code}_coords.csv"'},
        )

    if fmt == "stats_csv":
        all_p = db.query(Possession).filter(Possession.video_id == video.id, Possession.is_replay == False).order_by(Possession.start_time.asc()).all()  # noqa: E712
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["code", "source_type", "start_time", "end_time", "alignment", "system", "finishing_play_type", "base_defense", "screen_coverage", "points", "review_status"])
        for p in all_p:
            ptc = db.query(TacticalClassification).filter(TacticalClassification.possession_id == p.id, TacticalClassification.is_active == True).first()  # noqa: E712
            writer.writerow([
                p.code, p.source_type, p.start_time, p.end_time,
                ptc.offensive_alignment if ptc else "Unknown",
                ptc.offensive_system if ptc else "Unknown",
                ptc.finishing_play_type if ptc else "Unknown",
                ptc.base_defense if ptc else "Unknown",
                ptc.screen_coverage if ptc else "",
                p.points_scored if p.points_scored is not None else "",
                p.review_status,
            ])
        return Response(
            content=buf.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="tactical_stats_{video.id}.csv"'},
        )

    if fmt == "parquet":
        if df.empty:
            raise HTTPException(status_code=404, detail="No corrected trajectory samples available")
        return Response(content=df.to_parquet(index=False), media_type="application/octet-stream",
                        headers={"Content-Disposition": f'attachment; filename="{poss.code}_{poss.id}.parquet"'})

    if fmt == "raw_parquet":
        if not poss.tracking_parquet_path or not Path(poss.tracking_parquet_path).exists():
            raise HTTPException(status_code=404, detail="Parquet trajectory file not found")
        return FileResponse(
            path=poss.tracking_parquet_path,
            media_type="application/octet-stream",
            filename=f"{poss.code}_{poss.id}.parquet",
        )

    if fmt == "png":
        ts = timestamp if timestamp is not None else (poss.start_time + poss.end_time) / 2.0
        img = render_court_board_frame(
            theme=theme,
            court_standard=payload["court_standard"],
            **board_frame_data(df, track_meta, payload["ball"], payload["events"], ts),
            timestamp=ts,
            header_title=f"{video.title} - {poss.code}",
            tactical_tag=tactic_tag,
        )
        ok, buf = cv2.imencode(".png", img)
        if not ok:
            raise HTTPException(status_code=500, detail="PNG encode failed")
        return Response(
            content=buf.tobytes(),
            media_type="image/png",
            headers={"Content-Disposition": f'attachment; filename="{poss.code}_board.png"'},
        )

    if fmt in ("mp4_board", "mp4_side_by_side"):
        source_video = None
        if fmt == "mp4_side_by_side":
            cand = Path(video.proxy_path) if (video.proxy_path and Path(video.proxy_path).exists()) else Path(video.file_path)
            source_video = cand if cand.exists() else None
        out_path = settings.data_dir / "exports" / f"{poss.id}_{fmt}_{theme}.mp4"
        inc_tag = " [Incomplete]" if poss.possession_complete is False else ""
        export_tactical_board_video(
            output_path=out_path,
            court_standard=payload["court_standard"],
            tracks_df=df,
            track_meta=track_meta,
            ball_frames=payload["ball"],
            overlay_events=payload["events"],
            start_time=poss.start_time,
            end_time=poss.end_time,
            fps=max(5.0, min(30.0, fps)),
            theme=theme,
            header_title=f"{video.title} | {poss.code}{inc_tag}",
            tactical_tag=tactic_tag,
            side_by_side_source_video=source_video,
        )
        return FileResponse(
            path=str(out_path),
            media_type="video/mp4",
            filename=f"{poss.code}_{fmt}.mp4",
        )

    if fmt == "report_md":
        s = tc.structured_json if tc else {}
        an = s.get("analysis", {})
        md = (
            f"# Hoopedia Tactical Lab Report — {video.title} ({poss.code})\n\n"
            f"- **Source Type**: `{poss.source_type}`\n"
            f"- **Time Range**: `{poss.start_time:.2f}s` – `{poss.end_time:.2f}s`\n"
            f"- **Review Status**: `{poss.review_status}`\n"
            f"- **Offensive Alignment / System**: `{tc.offensive_alignment if tc else 'Unknown'}` / `{tc.offensive_system if tc else 'Unknown'}`\n"
            f"- **Base Defense / P&R Coverage**: `{tc.base_defense if tc else 'Unknown'}` / `{tc.screen_coverage if tc else 'N/A'}`\n\n"
            f"## 中文战术总结\n{an.get('summary_zh', '暂无分析')}\n\n"
            f"## English Summary\n{an.get('summary_en', 'Not yet analyzed')}\n\n"
            f"## Key Advantage\n{an.get('key_advantage', '-')}\n\n"
            f"## Defensive Response\n{an.get('defensive_response', '-')}\n\n"
            f"## Possible Adjustment\n{an.get('possible_adjustment', '-')}\n"
        )
        return Response(
            content=md,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{poss.code}_report.md"'},
        )

    raise HTTPException(status_code=400, detail=f"Unsupported export format: {format}")
