"""Pydantic schemas for Hoopedia Tactical Lab API requests and responses."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ORMBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- Teams / Players / Games ---
class TeamCreate(BaseModel):
    nba_team_id: int | None = None
    abbreviation: str = Field(..., min_length=1, max_length=16)
    name: str = Field(..., min_length=1, max_length=128)
    name_zh: str | None = None
    primary_color: str = "#2563eb"
    secondary_color: str = "#ffffff"


class TeamOut(ORMBase):
    id: str
    nba_team_id: int | None = None
    abbreviation: str
    name: str
    name_zh: str | None = None
    primary_color: str
    secondary_color: str


class PlayerCreate(BaseModel):
    nba_player_id: int | None = None
    full_name: str
    short_name: str | None = None
    jersey_number: str | None = None
    position: str | None = None
    height_cm: float | None = None
    team_id: str | None = None
    is_starter: bool = False
    is_on_court: bool = False


class PlayerOut(ORMBase):
    id: str
    nba_player_id: int | None = None
    full_name: str
    short_name: str | None = None
    jersey_number: str | None = None
    position: str | None = None
    height_cm: float | None = None
    team_id: str | None = None


class RosterImportRequest(BaseModel):
    game_id: str
    team_id: str
    players: list[PlayerCreate]


# --- Videos ---
class VideoOut(ORMBase):
    id: str
    game_id: str | None = None
    title: str
    original_filename: str
    file_size_bytes: int
    source_type: str
    coverage_notes: str | None = None
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    is_vfr: bool = False
    duration_seconds: float | None = None
    frame_count: int | None = None
    codec: str | None = None
    processing_mode: str
    status: str
    has_proxy: bool = False
    created_at: datetime


class ProcessVideoRequest(BaseModel):
    mode: Literal["fast", "balanced", "high"] = "balanced"
    start_time: float | None = None
    end_time: float | None = None
    auto_segment: bool = True
    auto_calibrate: bool = True
    run_ocr: bool = True
    run_ball_tracking: bool = True
    run_tactical_rules: bool = True
    run_gemini: bool = False
    confirm_cloud_upload: bool = False
    possession_id: str | None = None
    sample_fps: float | None = None
    max_width: int | None = None
    stages: list[str] | None = None


# --- Possessions ---
class PossessionCreate(BaseModel):
    video_id: str
    code: str | None = None
    start_time: float = Field(..., ge=0)
    end_time: float = Field(..., gt=0)
    quarter: int | None = None
    game_clock: str | None = None
    score_home: int | None = None
    score_away: int | None = None
    offensive_team_id: str | None = None
    defensive_team_id: str | None = None
    offensive_direction: Literal["right", "left", "unknown"] = "unknown"
    possession_complete: bool | None = None
    category: str = "possession"
    is_replay: bool = False
    replay_of: str | None = None
    notes: str | None = None


class PossessionUpdate(BaseModel):
    code: str | None = None
    start_time: float | None = None
    end_time: float | None = None
    quarter: int | None = None
    game_clock: str | None = None
    score_home: int | None = None
    score_away: int | None = None
    offensive_team_id: str | None = None
    defensive_team_id: str | None = None
    offensive_direction: Literal["right", "left", "unknown"] | None = None
    possession_complete: bool | None = None
    is_replay: bool | None = None
    replay_of: str | None = None
    points_scored: int | None = None
    turnover: bool | None = None
    notes: str | None = None


class PossessionSplitRequest(BaseModel):
    split_time: float


class PossessionMergeRequest(BaseModel):
    other_possession_id: str


class PossessionOut(ORMBase):
    id: str
    code: str
    video_id: str
    game_id: str | None = None
    source_type: str
    start_time: float
    end_time: float
    quarter: int | None = None
    game_clock: str | None = None
    score_home: int | None = None
    score_away: int | None = None
    offensive_team_id: str | None = None
    defensive_team_id: str | None = None
    offensive_direction: str
    possession_complete: bool | None = None
    is_replay: bool = False
    replay_of: str | None = None
    classification_confidence: float | None = None
    status: str
    review_status: str
    points_scored: int | None = None
    turnover: bool | None = None
    notes: str | None = None
    data_generated_at: datetime | None = None
    human_reviewed_at: datetime | None = None
    earliest_prediction_available_at: datetime | None = None


# --- Calibration ---
class CalibrationPointPair(BaseModel):
    landmark_id: str | None = None
    image_x: float
    image_y: float
    court_x: float
    court_y: float


class CalibrationSaveRequest(BaseModel):
    video_id: str
    possession_id: str | None = None
    timestamp: float
    court_standard: Literal["NBA", "FIBA"] = "NBA"
    points: list[CalibrationPointPair] = Field(..., min_length=4)
    reproject_downstream: bool = True


class CalibrationOut(ORMBase):
    id: str
    video_id: str
    possession_id: str | None = None
    timestamp: float
    method: str
    court_standard: str
    image_points_json: list
    court_points_json: list
    landmark_ids_json: list
    homography_json: list | None = None
    reprojection_error_px: float | None = None
    reprojection_error_ft: float | None = None
    visible_polygon_court_json: list | None = None
    confidence: float | None = None
    is_valid: bool


# --- Tracks & Identities ---
class TrackIdentityUpdate(BaseModel):
    display_name: str | None = None
    jersey_number: str | None = None
    player_id: str | None = None
    team_id: str | None = None
    team_side: Literal["offense", "defense", "referee", "unknown"] | None = None
    team_color_hex: str | None = None
    start_time: float | None = None
    end_time: float | None = None
    apply_to_subsequent: bool = True


class TrackMergeRequest(BaseModel):
    source_track_id: str
    target_track_id: str


class TrackSplitRequest(BaseModel):
    split_time: float


class TrackSwapRequest(BaseModel):
    other_track_id: str
    from_time: float


# --- Manual Tactical Board Edits ---
class ManualPositionEdit(BaseModel):
    timestamp: float
    track_id: str | None = None
    target_type: Literal["player_position", "ball_position", "player_add", "player_delete", "drawing"] = "player_position"
    court_x: float | None = None
    court_y: float | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


# --- Tactical Analysis & Review ---
class AnalyzePossessionRequest(BaseModel):
    use_rules: bool = True
    use_gemini: bool = False
    confirm_cloud_upload: bool = False
    force_refresh: bool = False
    max_cost_usd: float | None = None


class ReviewPossessionRequest(BaseModel):
    review_status: Literal["unreviewed", "confirmed", "corrected", "indeterminate"]
    reviewer: str = "analyst"
    notes: str | None = None
    offensive_alignment: str | None = None
    offensive_system: str | None = None
    finishing_play_type: str | None = None
    base_defense: str | None = None
    defensive_formation: str | None = None
    screen_navigation: str | None = None
    screen_coverage: str | None = None
    points_scored: int | None = None
    turnover: bool | None = None
    possession_complete: bool | None = None
    shot_made: bool | None = None
    shot_type: str | None = None
    shot_zone: str | None = None
    structured_override: dict[str, Any] | None = None


class JobOut(ORMBase):
    id: str
    video_id: str | None = None
    possession_id: str | None = None
    job_type: str
    status: str
    current_stage: str | None = None
    progress: float
    message: str | None = None
    stages_state_json: dict | None = None
    result_json: dict | None = None
    error_message: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
