"""Keep track references on re-detection and when an analyst repairs a trajectory."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from sqlalchemy.orm import Session

from app.models import BallTrack, ManualCorrection, PlayerIdentity, PlayerTrack, Possession, PossessionEvent, ShotEvent
from app.pipeline.effective_tracks import nearest_sample
from app.pipeline.tracker import ActiveTrack, _bbox_iou, load_tracks_parquet


def _agreement(a, b) -> float:
    """Check both directions so a short fragment cannot inherit a whole track."""
    def coverage(samples, reference):
        times = sorted(reference)
        hits = []
        for ts, box in samples.items():
            i = nearest_sample(times, ts)
            if i is None or abs(times[i] - ts) > 0.085:
                continue
            if _bbox_iou(box, reference[times[i]]) >= 0.55:
                hits.append(ts)
        if len(hits) < 5 or max(hits) - min(hits) < 0.5:
            return 0.0
        return len(hits) / len(samples)

    return min(coverage(a, b), coverage(b, a))


def match_previous_tracks(db: Session, poss: Possession, tracks: list[ActiveTrack]) -> dict[int, PlayerTrack]:
    if not poss.tracking_parquet_path:
        return {}
    old = load_tracks_parquet(Path(poss.tracking_parquet_path))
    if old.empty:
        return {}
    previous = {t.id: t for t in db.query(PlayerTrack).filter_by(possession_id=poss.id, is_deleted=False)}
    boxes = {
        tid: {p.timestamp: (p.bbox_x1, p.bbox_y1, p.bbox_x2, p.bbox_y2) for p in group.itertuples()}
        for tid, group in old[old.observation_state == "observed"].groupby("track_id") if tid in previous
    }
    # Never use track_num as an identity: tracker numbering changes between runs.
    candidates = defaultdict(list)
    reverse = defaultdict(list)
    scores = {}
    for tr in tracks:
        new = {p.timestamp: p.bbox for p in tr.points if p.observation_state == "observed"}
        for tid, old_frames in boxes.items():
            score = _agreement(new, old_frames)
            if score >= 0.65:
                scores[tr.track_num, tid] = score
                candidates[tr.track_num].append(tid)
                reverse[tid].append(tr.track_num)
    return {num: previous[ids[0]] for num, ids in candidates.items()
            if len(ids) == 1 and len(reverse[ids[0]]) == 1
            and scores[num, ids[0]] >= 0.85}


def remap_references(db: Session, possession_id: str, mapping: dict[str, str], since: float | None = None) -> None:
    """Map each reference exactly once. A pass can cross a split or swap boundary."""
    def mapped(tid, ts):
        if since is not None and (ts is None or ts < since):
            return tid
        return mapping.get(tid, tid)

    for ball in db.query(BallTrack).filter_by(possession_id=possession_id):
        ball.ball_handler_track_id = mapped(ball.ball_handler_track_id, ball.timestamp)
    for event in db.query(PossessionEvent).filter_by(possession_id=possession_id):
        event.actor_track_id = mapped(event.actor_track_id, event.start_time)
        target_time = event.end_time if event.event_type == "pass" and event.end_time is not None else event.start_time
        event.target_track_id = mapped(event.target_track_id, target_time)
    players = {i.track_id: i.player_id for i in db.query(PlayerIdentity).filter_by(possession_id=possession_id)
               .order_by(PlayerIdentity.is_confirmed, PlayerIdentity.updated_at)}
    for shot in db.query(ShotEvent).filter_by(possession_id=possession_id):
        new_id = mapped(shot.shooter_track_id, shot.timestamp)
        if new_id != shot.shooter_track_id:
            shot.shooter_track_id = new_id
            shot.shooter_player_id = players.get(new_id)
    for edit in db.query(ManualCorrection).filter_by(possession_id=possession_id, target_type="player_position"):
        payload = edit.payload_json or {}
        if payload.get("track_id") in mapping:
            edit.payload_json = {**payload, "track_id": mapped(payload["track_id"], edit.timestamp)}
