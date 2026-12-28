"""Complete SQLAlchemy ORM schema for Hoopedia Tactical Lab (23 domain tables).

Designed for SQLite locally with seamless migration to PostgreSQL, using stable IDs
compatible with Hoopedia's NBA `player_id` (bigint), `team_id` (bigint), and `game_id` (text).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return uuid.uuid4().hex[:16]


# 1. teams
class Team(Base):
    __tablename__ = "teams"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    nba_team_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    abbreviation: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    name_zh: Mapped[str | None] = mapped_column(String(128), nullable=True)
    primary_color: Mapped[str] = mapped_column(String(16), default="#2563eb")
    secondary_color: Mapped[str] = mapped_column(String(16), default="#ffffff")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


# 2. players
class Player(Base):
    __tablename__ = "players"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    nba_player_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    full_name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    short_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    jersey_number: Mapped[str | None] = mapped_column(String(8), nullable=True)
    position: Mapped[str | None] = mapped_column(String(16), nullable=True)
    height_cm: Mapped[float | None] = mapped_column(Float, nullable=True)
    team_id: Mapped[str | None] = mapped_column(ForeignKey("teams.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


# 3. games
class Game(Base):
    __tablename__ = "games"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    nba_game_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    game_date: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    season: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    home_team_id: Mapped[str | None] = mapped_column(ForeignKey("teams.id", ondelete="SET NULL"), nullable=True)
    away_team_id: Mapped[str | None] = mapped_column(ForeignKey("teams.id", ondelete="SET NULL"), nullable=True)
    home_jersey_color: Mapped[str | None] = mapped_column(String(32), nullable=True)
    away_jersey_color: Mapped[str | None] = mapped_column(String(32), nullable=True)
    court_standard: Mapped[str] = mapped_column(String(16), default="NBA")  # NBA | FIBA
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


# 4. rosters
class Roster(Base):
    __tablename__ = "rosters"
    __table_args__ = (UniqueConstraint("game_id", "team_id", "player_id", name="uq_roster_game_team_player"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    game_id: Mapped[str] = mapped_column(ForeignKey("games.id", ondelete="CASCADE"), nullable=False, index=True)
    team_id: Mapped[str] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), nullable=False, index=True)
    player_id: Mapped[str] = mapped_column(ForeignKey("players.id", ondelete="CASCADE"), nullable=False, index=True)
    jersey_number: Mapped[str | None] = mapped_column(String(8), nullable=True)
    is_starter: Mapped[bool] = mapped_column(Boolean, default=False)
    is_on_court: Mapped[bool] = mapped_column(Boolean, default=False)


# 5. videos
class Video(Base):
    __tablename__ = "videos"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    game_id: Mapped[str | None] = mapped_column(ForeignKey("games.id", ondelete="SET NULL"), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_path: Mapped[str] = mapped_column(String(512), nullable=False)
    proxy_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    thumbnail_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    source_type: Mapped[str] = mapped_column(String(32), default="HIGHLIGHTS", index=True)
    # FULL_GAME | CONTINUOUS_PARTIAL_GAME | HIGHLIGHTS | SINGLE_POSSESSION | REPLAY | UNKNOWN
    coverage_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fps: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_vfr: Mapped[bool] = mapped_column(Boolean, default=False)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    frame_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    codec: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pts_timebase: Mapped[str | None] = mapped_column(String(32), nullable=True)
    processing_mode: Mapped[str] = mapped_column(String(32), default="balanced")
    status: Mapped[str] = mapped_column(String(32), default="uploaded", index=True)
    metadata_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


# 6. video_clips
class VideoClip(Base):
    __tablename__ = "video_clips"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    video_id: Mapped[str] = mapped_column(ForeignKey("videos.id", ondelete="CASCADE"), nullable=False, index=True)
    clip_index: Mapped[int] = mapped_column(Integer, default=0)
    start_time: Mapped[float] = mapped_column(Float, nullable=False)
    end_time: Mapped[float] = mapped_column(Float, nullable=False)
    category: Mapped[str] = mapped_column(String(32), default="possession")
    # possession | offensive_action | shot_attempt | replay | dead_ball | incomplete_possession
    court_visibility_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_replay: Mapped[bool] = mapped_column(Boolean, default=False)
    replay_of_clip_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    classification_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_by: Mapped[str] = mapped_column(String(32), default="manual")  # auto | manual
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


# 7. possessions
class Possession(Base):
    __tablename__ = "possessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    code: Mapped[str] = mapped_column(String(32), default="P001", index=True)
    video_id: Mapped[str] = mapped_column(ForeignKey("videos.id", ondelete="CASCADE"), nullable=False, index=True)
    clip_id: Mapped[str | None] = mapped_column(ForeignKey("video_clips.id", ondelete="SET NULL"), nullable=True)
    game_id: Mapped[str | None] = mapped_column(ForeignKey("games.id", ondelete="SET NULL"), nullable=True, index=True)
    source_type: Mapped[str] = mapped_column(String(32), default="HIGHLIGHTS", index=True)
    start_time: Mapped[float] = mapped_column(Float, nullable=False)
    end_time: Mapped[float] = mapped_column(Float, nullable=False)
    quarter: Mapped[int | None] = mapped_column(Integer, nullable=True)
    game_clock: Mapped[str | None] = mapped_column(String(16), nullable=True)
    score_home: Mapped[int | None] = mapped_column(Integer, nullable=True)
    score_away: Mapped[int | None] = mapped_column(Integer, nullable=True)
    offensive_team_id: Mapped[str | None] = mapped_column(ForeignKey("teams.id", ondelete="SET NULL"), nullable=True, index=True)
    defensive_team_id: Mapped[str | None] = mapped_column(ForeignKey("teams.id", ondelete="SET NULL"), nullable=True, index=True)
    offensive_direction: Mapped[str] = mapped_column(String(16), default="unknown")  # right | left | unknown
    possession_complete: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    is_replay: Mapped[bool] = mapped_column(Boolean, default=False)
    replay_of: Mapped[str | None] = mapped_column(String(64), nullable=True)
    classification_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    tracking_parquet_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    review_status: Mapped[str] = mapped_column(String(32), default="unreviewed", index=True)
    # unreviewed | confirmed | corrected | indeterminate
    points_scored: Mapped[int | None] = mapped_column(Integer, nullable=True)
    turnover: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Anti-leakage & Hoopedia integration metadata
    data_generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    human_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    earliest_prediction_available_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


# 8. court_calibrations
class CourtCalibration(Base):
    __tablename__ = "court_calibrations"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    video_id: Mapped[str] = mapped_column(ForeignKey("videos.id", ondelete="CASCADE"), nullable=False, index=True)
    possession_id: Mapped[str | None] = mapped_column(ForeignKey("possessions.id", ondelete="CASCADE"), nullable=True, index=True)
    timestamp: Mapped[float] = mapped_column(Float, nullable=False, index=True)
    frame_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    method: Mapped[str] = mapped_column(String(32), default="manual")  # manual | auto | propagated
    court_standard: Mapped[str] = mapped_column(String(16), default="NBA")
    image_points_json: Mapped[list] = mapped_column(JSON, default=list)  # [[px, py], ...]
    court_points_json: Mapped[list] = mapped_column(JSON, default=list)  # [[cx_ft, cy_ft], ...]
    landmark_ids_json: Mapped[list] = mapped_column(JSON, default=list)
    homography_json: Mapped[list | None] = mapped_column(JSON, nullable=True)  # 3x3 image -> court
    reprojection_error_px: Mapped[float | None] = mapped_column(Float, nullable=True)
    reprojection_error_ft: Mapped[float | None] = mapped_column(Float, nullable=True)
    visible_polygon_court_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_valid: Mapped[bool] = mapped_column(Boolean, default=True)
    model_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


# 9. player_tracks
class PlayerTrack(Base):
    __tablename__ = "player_tracks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    possession_id: Mapped[str] = mapped_column(ForeignKey("possessions.id", ondelete="CASCADE"), nullable=False, index=True)
    video_id: Mapped[str] = mapped_column(ForeignKey("videos.id", ondelete="CASCADE"), nullable=False, index=True)
    track_num: Mapped[int] = mapped_column(Integer, nullable=False)
    team_side: Mapped[str] = mapped_column(String(24), default="unknown")  # offense | defense | referee | unknown
    team_id: Mapped[str | None] = mapped_column(ForeignKey("teams.id", ondelete="SET NULL"), nullable=True)
    team_color_hex: Mapped[str | None] = mapped_column(String(16), nullable=True)
    color_label: Mapped[str | None] = mapped_column(String(32), nullable=True)
    start_time: Mapped[float] = mapped_column(Float, default=0.0)
    end_time: Mapped[float] = mapped_column(Float, default=0.0)
    frame_count: Mapped[int] = mapped_column(Integer, default=0)
    avg_detection_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    merged_into_track_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


# 10. player_identities
class PlayerIdentity(Base):
    __tablename__ = "player_identities"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    track_id: Mapped[str] = mapped_column(ForeignKey("player_tracks.id", ondelete="CASCADE"), nullable=False, index=True)
    possession_id: Mapped[str] = mapped_column(ForeignKey("possessions.id", ondelete="CASCADE"), nullable=False, index=True)
    player_id: Mapped[str | None] = mapped_column(ForeignKey("players.id", ondelete="SET NULL"), nullable=True, index=True)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    jersey_number: Mapped[str | None] = mapped_column(String(16), nullable=True)
    team_id: Mapped[str | None] = mapped_column(ForeignKey("teams.id", ondelete="SET NULL"), nullable=True)
    start_time: Mapped[float | None] = mapped_column(Float, nullable=True)
    end_time: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(24), default="auto")  # auto | ocr | manual
    identity_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    ocr_votes_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    is_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


# 11. ball_tracks
class BallTrack(Base):
    __tablename__ = "ball_tracks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    possession_id: Mapped[str] = mapped_column(ForeignKey("possessions.id", ondelete="CASCADE"), nullable=False, index=True)
    timestamp: Mapped[float] = mapped_column(Float, nullable=False, index=True)
    pixel_x: Mapped[float | None] = mapped_column(Float, nullable=True)
    pixel_y: Mapped[float | None] = mapped_column(Float, nullable=True)
    estimated_court_x: Mapped[float | None] = mapped_column(Float, nullable=True)
    estimated_court_y: Mapped[float | None] = mapped_column(Float, nullable=True)
    ball_handler_track_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ball_state: Mapped[str] = mapped_column(String(32), default="unknown")
    # dribbling | held | passing | shooting | loose_ball | rebound | out_of_view | unknown
    is_airborne_estimated: Mapped[bool] = mapped_column(Boolean, default=False)
    observation_state: Mapped[str] = mapped_column(String(24), default="observed")  # observed | interpolated | estimated | missing
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(24), default="auto")


# 12. possession_events
class PossessionEvent(Base):
    __tablename__ = "possession_events"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    possession_id: Mapped[str] = mapped_column(ForeignKey("possessions.id", ondelete="CASCADE"), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    # pass | screen | cut | dribble_handoff | drive | shot | rebound | turnover | steal | switch | help_rotation | annotation
    start_time: Mapped[float] = mapped_column(Float, nullable=False)
    end_time: Mapped[float | None] = mapped_column(Float, nullable=True)
    actor_track_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    target_track_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    court_x: Mapped[float | None] = mapped_column(Float, nullable=True)
    court_y: Mapped[float | None] = mapped_column(Float, nullable=True)
    end_court_x: Mapped[float | None] = mapped_column(Float, nullable=True)
    end_court_y: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_estimated: Mapped[bool] = mapped_column(Boolean, default=False)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    source: Mapped[str] = mapped_column(String(24), default="rules")  # rules | gemini | manual


# 13. offensive_actions
class OffensiveAction(Base):
    __tablename__ = "offensive_actions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    possession_id: Mapped[str] = mapped_column(ForeignKey("possessions.id", ondelete="CASCADE"), nullable=False, index=True)
    action_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    start_time: Mapped[float] = mapped_column(Float, nullable=False)
    end_time: Mapped[float] = mapped_column(Float, nullable=False)
    participants_json: Mapped[list] = mapped_column(JSON, default=list)
    outcome: Mapped[str | None] = mapped_column(String(64), nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(String(24), default="rules")


# 14. defensive_actions
class DefensiveAction(Base):
    __tablename__ = "defensive_actions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    possession_id: Mapped[str] = mapped_column(ForeignKey("possessions.id", ondelete="CASCADE"), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(32), nullable=False)  # screen_nav | screen_coverage | help_defense | breakdown
    label: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    start_time: Mapped[float | None] = mapped_column(Float, nullable=True)
    end_time: Mapped[float | None] = mapped_column(Float, nullable=True)
    participants_json: Mapped[list] = mapped_column(JSON, default=list)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(String(24), default="rules")


# 15. tactical_classifications
class TacticalClassification(Base):
    __tablename__ = "tactical_classifications"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    possession_id: Mapped[str] = mapped_column(ForeignKey("possessions.id", ondelete="CASCADE"), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    source: Mapped[str] = mapped_column(String(24), default="rules")  # rules | gemini | human
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)

    offensive_alignment: Mapped[str] = mapped_column(String(64), default="Unknown", index=True)
    offensive_system: Mapped[str] = mapped_column(String(64), default="Unknown", index=True)
    offensive_system_is_candidate: Mapped[bool] = mapped_column(Boolean, default=True)
    finishing_play_type: Mapped[str] = mapped_column(String(64), default="Unknown", index=True)

    base_defense: Mapped[str] = mapped_column(String(64), default="Unknown", index=True)
    defensive_formation: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    screen_navigation: Mapped[str | None] = mapped_column(String(64), nullable=True)
    screen_coverage: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)

    structured_json: Mapped[dict] = mapped_column(JSON, default=dict)
    tactical_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    model_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


# 16. player_tactical_roles
class PlayerTacticalRole(Base):
    __tablename__ = "player_tactical_roles"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    possession_id: Mapped[str] = mapped_column(ForeignKey("possessions.id", ondelete="CASCADE"), nullable=False, index=True)
    track_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    player_id: Mapped[str | None] = mapped_column(ForeignKey("players.id", ondelete="SET NULL"), nullable=True, index=True)
    player_name: Mapped[str] = mapped_column(String(128), nullable=False)
    team_id: Mapped[str | None] = mapped_column(ForeignKey("teams.id", ondelete="SET NULL"), nullable=True)
    side: Mapped[str] = mapped_column(String(16), default="offense")  # offense | defense
    role: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    start_time: Mapped[float] = mapped_column(Float, default=0.0)
    end_time: Mapped[float] = mapped_column(Float, default=0.0)
    action: Mapped[str | None] = mapped_column(String(128), nullable=True)
    evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    review_status: Mapped[str] = mapped_column(String(24), default="unreviewed")
    source: Mapped[str] = mapped_column(String(24), default="rules")


# 17. shot_events
class ShotEvent(Base):
    __tablename__ = "shot_events"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    possession_id: Mapped[str] = mapped_column(ForeignKey("possessions.id", ondelete="CASCADE"), nullable=False, index=True)
    shooter_track_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    shooter_player_id: Mapped[str | None] = mapped_column(ForeignKey("players.id", ondelete="SET NULL"), nullable=True)
    timestamp: Mapped[float] = mapped_column(Float, nullable=False)
    court_x: Mapped[float | None] = mapped_column(Float, nullable=True)
    court_y: Mapped[float | None] = mapped_column(Float, nullable=True)
    shot_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    shot_zone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    shot_made: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    points: Mapped[int | None] = mapped_column(Integer, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(24), default="rules")


# 18. ai_analysis
class AIAnalysis(Base):
    __tablename__ = "ai_analysis"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    possession_id: Mapped[str] = mapped_column(ForeignKey("possessions.id", ondelete="CASCADE"), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(32), default="gemini")
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    prompt_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(24), default="completed")
    raw_response_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    parsed_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    summary_zh: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_en: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


# 19. manual_corrections
class ManualCorrection(Base):
    __tablename__ = "manual_corrections"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    possession_id: Mapped[str] = mapped_column(ForeignKey("possessions.id", ondelete="CASCADE"), nullable=False, index=True)
    target_type: Mapped[str] = mapped_column(String(32), nullable=False)
    # player_position | ball_position | player_add | player_delete | drawing | tactic | identity
    version: Mapped[int] = mapped_column(Integer, default=1)
    timestamp: Mapped[float | None] = mapped_column(Float, nullable=True)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[str] = mapped_column(String(64), default="analyst")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


# 20. review_history
class ReviewHistory(Base):
    __tablename__ = "review_history"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    possession_id: Mapped[str] = mapped_column(ForeignKey("possessions.id", ondelete="CASCADE"), nullable=False, index=True)
    reviewer: Mapped[str] = mapped_column(String(64), default="analyst")
    previous_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    new_status: Mapped[str] = mapped_column(String(32), nullable=False)
    diff_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


# 21. processing_jobs
class ProcessingJob(Base):
    __tablename__ = "processing_jobs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    video_id: Mapped[str | None] = mapped_column(ForeignKey("videos.id", ondelete="CASCADE"), nullable=True, index=True)
    possession_id: Mapped[str | None] = mapped_column(ForeignKey("possessions.id", ondelete="CASCADE"), nullable=True, index=True)
    job_type: Mapped[str] = mapped_column(String(64), nullable=False)
    # full_pipeline | preprocess | scene_detect | calibrate | detect_track | ocr_identity | ball_track | reproject | rules_tactics | gemini_tactics | export_video
    status: Mapped[str] = mapped_column(String(24), default="queued", index=True)
    # queued | running | completed | failed | cancelled
    current_stage: Mapped[str | None] = mapped_column(String(64), nullable=True)
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    params_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    stages_state_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    result_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


# 22. model_versions
class ModelVersion(Base):
    __tablename__ = "model_versions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    component: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    # detector | tracker | ocr | court_calibration | ball_tracker | tactical_rules | gemini
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    version: Mapped[str] = mapped_column(String(64), nullable=False)
    license_name: Mapped[str] = mapped_column(String(64), nullable=False)
    weights_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    config_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


# 23. api_usage
class APIUsage(Base):
    __tablename__ = "api_usage"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    provider: Mapped[str] = mapped_column(String(32), default="gemini")
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    possession_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    job_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    estimated_cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    actual_cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="ok")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
