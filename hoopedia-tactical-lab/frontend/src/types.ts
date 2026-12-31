export type Lang = 'zh' | 'en';
export type CourtTheme = 'dark' | 'wood' | 'whiteboard';
export type TrailMode = 'off' | '1s' | '3s' | '5s' | 'full';
export type EditorTool = 'select' | 'move_player' | 'move_ball' | 'add_player' | 'delete_player' | 'draw_move' | 'draw_pass' | 'mark_screen' | 'circle_breakdown' | 'text_note';

export interface VideoItem {
  id: string;
  game_id: string | null;
  title: string;
  original_filename: string;
  file_size_bytes: number;
  source_type: string;
  coverage_notes: string | null;
  width: number | null;
  height: number | null;
  fps: number | null;
  is_vfr: boolean;
  duration_seconds: number | null;
  frame_count: number | null;
  codec: string | null;
  processing_mode: string;
  status: string;
  has_proxy: boolean;
  created_at: string;
}

export interface PossessionItem {
  id: string;
  code: string;
  video_id: string;
  game_id: string | null;
  source_type: string;
  start_time: number;
  end_time: number;
  quarter: number | null;
  game_clock: string | null;
  score_home: number | null;
  score_away: number | null;
  offensive_team_id: string | null;
  defensive_team_id: string | null;
  offensive_direction: 'right' | 'left' | 'unknown';
  possession_complete: boolean | null;
  is_replay: boolean;
  replay_of: string | null;
  classification_confidence: number | null;
  status: string;
  review_status: 'unreviewed' | 'confirmed' | 'corrected' | 'indeterminate';
  points_scored: number | null;
  turnover: boolean | null;
  notes: string | null;
}

export interface TrackMeta {
  track_id: string;
  track_num: number;
  team_side: 'offense' | 'defense' | 'referee' | 'unknown';
  team_id: string | null;
  team_color_hex: string | null;
  color_label: string | null;
  display_name: string;
  jersey_number: string | null;
  player_id: string | null;
  identity_source: string;
  identity_confidence: number | null;
  is_confirmed: boolean;
  ocr_votes: Record<string, number>;
  start_time: number;
  end_time: number;
  frame_count: number;
  avg_detection_confidence: number | null;
}

export interface TrajectoryPoint {
  reacquired?: boolean;
  timestamp: number;
  frame_index: number;
  bbox: [number, number, number, number];
  foot_x: number;
  foot_y: number;
  court_x: number | null;
  court_y: number | null;
  std_court_x: number | null;
  std_court_y: number | null;
  speed_fps: number;
  direction_deg: number | null;
  confidence: number;
  observation_state: 'observed' | 'interpolated' | 'manual' | 'missing';
}

export interface BallPoint {
  timestamp: number;
  pixel_x: number | null;
  pixel_y: number | null;
  estimated_court_x: number | null;
  estimated_court_y: number | null;
  std_court_x: number | null;
  std_court_y: number | null;
  ball_handler_track_id: string | null;
  ball_state: string;
  is_airborne_estimated: boolean;
  observation_state: string;
  confidence: number | null;
  source: string;
}

export interface OverlayEvent {
  id: string;
  event_type: string;
  start_time: number;
  end_time: number | null;
  actor_track_id: string | null;
  target_track_id: string | null;
  court_x: number | null;
  court_y: number | null;
  end_court_x: number | null;
  end_court_y: number | null;
  is_estimated: boolean;
  confidence: number | null;
  evidence: string | null;
  source: string;
}

export interface ManualDrawing {
  id: string;
  timestamp: number | null;
  tool: string;
  x1: number;
  y1: number;
  x2?: number;
  y2?: number;
  color?: string;
  text?: string;
}

export interface ManualAddedPlayer {
  id: string;
  timestamp: number | null;
  court_x: number;
  court_y: number;
  display_name: string;
  jersey_number?: string;
  team_side: 'offense' | 'defense';
  team_color_hex?: string;
}

export interface ActionStep {
  seq: number;
  action: string;
  label_zh: string;
  actor: string;
  actor_track_id: string | null;
  target: string | null;
  target_track_id: string | null;
  start_time: number;
  end_time: number;
  details: { shot_type?: string; shot_zone?: string; shot_made?: boolean | null };
  evidence: string;
}

export interface PlayBreakdown {
  kind: 'screen_pass' | 'screen_return' | 'screen_shot' | 'catch_shoot' | 'drive_kick' | 'handoff' | 'extra_pass';
  start_time: number;
  end_time: number;
  step_ids: number[];
  roles: {
    role: 'screener' | 'handler' | 'first_pass' | 'handoff' | 'passer' | 'shooter' | 'screen_defender' | 'pass_defender' | 'shot_defender';
    display_name: string;
    other_display_name: string | null;
    identity_confirmed: boolean;
    track_id: string;
    other_track_id: string | null;
    timestamp: number;
    distance_ft?: number;
    frames?: number;
  }[];
  catch_to_shot_s: number | null;
  shot_zone: string | null;
  shot_made: boolean | null;
}

export interface TrackingPayload {
  play_breakdowns?: PlayBreakdown[];
  action_sequence?: ActionStep[];
  court_length?: number;
  court_width?: number;
  possession_id: string;
  video_id: string;
  start_time: number;
  end_time: number;
  offensive_direction: 'right' | 'left' | 'unknown';
  has_calibration: boolean;
  calibration_confidence: number | null;
  visible_polygon_court: [number, number][] | null;
  tracks: TrackMeta[];
  trajectories: Record<string, TrajectoryPoint[]>;
  ball: BallPoint[];
  events: OverlayEvent[];
  manual_drawings: ManualDrawing[];
  manual_added_players: ManualAddedPlayer[];
  manual_corrections_count: number;
}

export interface LabeledJudgment {
  label: string | null;
  is_candidate?: boolean;
  start_time?: number | null;
  end_time?: number | null;
  participants?: string[];
  confidence: number;
  evidence: string;
}

export interface ScreenDiagnostics {
  handler_frames: number;
  frontcourt_frames: number;
  proximity_frames: number;
}

export interface ScreenRead {
  handoff_time?: number;
  matchup_samples?: number;
  matchup_start_time?: number;
  matchup_end_time?: number;
  rim_gap_ft?: number;
  post_samples?: number;
  post_span_s?: number;
  contact_gap_s?: number;
  contact_samples?: number;
  action: string;
  handler: string;
  screener: string;
  on_ball_defender: string | null;
  screen_defender: string | null;
  coverage: string | null;
  reason: 'unclear_before' | 'unclear_contact' | 'incomplete_after' | 'identity_jump' | 'short_window' | 'ambiguous_response' | null;
  before_time: number;
  contact_time: number;
  after_time: number;
  end_time: number;
  response_time?: number;
  duration?: number;
}

export interface FormationWindow {
  side: 'offense' | 'defense';
  label: string;
  start_time: number;
  end_time: number;
  duration: number;
  snapshot: number;
  confidence: number;
  evidence: Record<string, number>;
  players: { track_id: string; role: string; x: number; y: number; on_ball: boolean }[];
}

export interface FormationAnalysis {
  visibility?: { frames: number; full_frames: number; reacquired_full_frames: number; reacquired_positions: number };
  source: 'local_geometry_v1';
  duration: number;
  windows: FormationWindow[];
  reasons: Partial<Record<FormationWindow['side'], string>>;
  checks: Record<FormationWindow['side'], number>;
}

export interface FormationSummary {
  analyzed: number;
  unknown: number;
  seconds: number;
  unknown_seconds: number;
  coverage: number | null;
  labels: { label: string; windows: number; possessions: number; seconds: number }[];
}

export interface LocalMatchup {
  kind: 'pair_path' | 'screen_path' | 'two_close';
  handler: string;
  screener: string | null;
  defenders: string[];
  start: number;
  focus: number;
  end: number;
  samples: number;
  controls: number;
  distance_ft: number;
  coverage: string | null;
  response_time: number | null;
}

export interface TacticalStructured {
  local_matchups?: LocalMatchup[];
  formation_analysis?: FormationAnalysis;
  screen_reads?: ScreenRead[];
  screen_diagnostics?: ScreenDiagnostics;
  possession_id: string;
  source_type: string;
  start_time: number;
  end_time: number;
  possession_complete: boolean | null;
  offensive_team: string | null;
  defensive_team: string | null;
  offense: {
    alignment: LabeledJudgment;
    system: LabeledJudgment;
    actions: Array<{
      type: string;
      start_time: number;
      end_time: number;
      participants: string[];
      outcome: string | null;
      confidence: number;
      evidence: string;
    }>;
    finishing_play_type: LabeledJudgment;
  };
  defense: {
    base_defense: LabeledJudgment;
    formation: LabeledJudgment;
    screen_navigation: LabeledJudgment;
    screen_coverage: LabeledJudgment;
    help_defense: LabeledJudgment[];
    breakdown: LabeledJudgment[];
  };
  player_roles: Array<{
    player_id: string;
    track_id?: string;
    player_name: string;
    team: string | null;
    side: string;
    roles: string[];
    start_time: number;
    end_time: number;
    action: string | null;
    evidence: string;
    confidence: number;
    review_status: string;
  }>;
  result: {
    shot_type: string | null;
    shot_zone: string | null;
    shot_made: boolean | null;
    points: number | null;
    turnover: boolean | null;
    shooter_id: string | null;
  };
  analysis: {
    summary_zh: string;
    summary_en: string;
    key_advantage: string;
    defensive_response: string;
    possible_adjustment: string;
    alternative_interpretations: string[];
    event_narrative?: Array<{
      time: number;
      phase: string;
      participants: string[];
      zh: string;
      en: string;
    }>;
    spatiotemporal_features?: Record<string, number>;
    local_ml?: {
      model_version: string;
      trained_at: string;
      predictions: Record<
        string,
        {
          label: string;
          probability: number;
          calibrated: boolean;
          cv_macro_f1: number | null;
          top_3: Array<{ label: string; probability: number }>;
        }
      >;
    } | null;
    key_contributors?: Record<string, any>;
  };
  quality: {
    court_calibration_confidence: number | null;
    tracking_confidence: number | null;
    identity_confidence: number | null;
    tactical_confidence: number | null;
    confidence_calibrated?: boolean;
    missing_evidence: string[];
    human_review_required: boolean;
  };
}

export interface OverlayOptions {
  showNames: boolean;
  showNumbers: boolean;
  trailMode: TrailMode;
  showBallPath: boolean;
  showPassPaths: boolean;
  showShotPaths: boolean;
  showScreens: boolean;
  showMatchups: boolean;
  showHelpVectors: boolean;
  showOpenShooters: boolean;
  showSpacing: boolean;
  showSpacingHull: boolean;
  showDefCoverageEstimate: boolean;
  showCameraFrustum: boolean;
}

export interface CourtLandmark {
  id: string;
  label_en: string;
  label_zh: string;
  x: number;
  y: number;
  group: string;
}

export interface JobStatus {
  id: string;
  video_id: string | null;
  possession_id: string | null;
  job_type: string;
  status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled';
  current_stage: string | null;
  progress: number;
  message: string | null;
  stages_state_json: Record<string, { status: string; message: string }> | null;
  error_message: string | null;
}
