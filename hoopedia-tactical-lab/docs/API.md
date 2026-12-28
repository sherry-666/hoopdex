# Hoopedia Tactical Lab — REST API Reference

Base URL (local default): `http://127.0.0.1:8010`  
Interactive OpenAPI / Swagger UI: `http://127.0.0.1:8010/docs`

---

## Core Hoopedia Integration Contract Endpoints

| Method | Path | Description |
| --- | --- | --- |
| `POST` | `/api/videos/upload` | Upload basketball video (`MP4/MOV/MKV/WebM/AVI`), validate stream via `ffprobe`, create proxy if needed, create game/teams/roster & initial possession. |
| `POST` | `/api/videos/{id}/process` | Launch modular CV & tactical pipeline job (`fast` / `balanced` / `high` mode, optional stage/possession scoping). |
| `GET` | `/api/jobs/{id}` | Poll job progress, per-stage status, error details, or final result. |
| `POST` | `/api/jobs/{id}/cancel` | Gracefully request cancellation of a running pipeline job. |
| `GET` | `/api/videos/{id}/possessions` | List all possessions belonging to a video. |
| `GET` | `/api/possessions/{id}` | Retrieve possession metadata including anti-leakage timestamps (`data_generated_at`, `human_reviewed_at`, `earliest_prediction_available_at`). |
| `GET` | `/api/possessions/{id}/tracking` | Retrieve Parquet trajectories merged with active manual edits (stored separately), ball track, events, calibration status, and track identities. |
| `GET` | `/api/possessions/{id}/tactics` | Retrieve active structured tactical classification, version history, Gemini status & cost estimate, and human review log. |
| `POST` | `/api/possessions/{id}/analyze` | Run local geometric tactical rules and/or optional Gemini multimodal analysis (`confirm_cloud_upload=true` required for cloud upload). |
| `PATCH` | `/api/possessions/{id}/review` | Save Human-in-the-Loop review status (`confirmed` / `corrected` / `indeterminate`) and tactical label overrides as a new independent version. |
| `PATCH` | `/api/tracks/{id}/identity` | Bind real player name, jersey number, team side, or jersey color directly to a track WITHOUT re-running video detection. |
| `GET` | `/api/teams/{id}/tactical-dna` | Team Offensive & Defensive DNA with strict `HIGHLIGHTS` selection-bias guards, multi-label vs mutually-exclusive metrics, and replay deduplication. |
| `GET` | `/api/players/{id}/tactical-profile` | Player offensive/defensive role distributions, P&R partners, counts, and linked clips with explicit sample sizes. |
| `GET` | `/api/export/{id}?format=...` | Export `mp4_board`, `mp4_side_by_side`, `png`, `json`, `game_json`, `coords_csv`, `stats_csv`, `parquet`, or `report_md`. |

## Additional Workstation & QA Endpoints

- **Video Media & Cleanup**: `GET /api/videos`, `GET /api/videos/{id}`, `GET /api/videos/{id}/stream` (HTTP Range 206), `GET /api/videos/{id}/frame?t=...`, `GET /api/videos/{id}/thumbnail`, `DELETE /api/videos/{id}` (removes original + proxy + thumbnail + Parquet + cache + DB records).
- **Court Calibration**: `GET /api/calibration/landmarks`, `POST /api/calibration/preview`, `POST /api/calibration/save` (auto re-projects 2D coordinates without re-detecting), `POST /api/calibration/auto`, `GET /api/calibration/video/{video_id}`, `DELETE /api/calibration/{id}`.
- **Possession & Track Editing**: `POST /api/possessions`, `PATCH /api/possessions/{id}`, `DELETE /api/possessions/{id}`, `POST /api/possessions/{id}/split`, `POST /api/possessions/{id}/merge`, `POST /api/possessions/{id}/manual-edit`, `POST /api/possessions/{id}/manual-edit/undo`, `POST /api/possessions/{id}/manual-edit/redo`, `POST /api/tracks/merge`, `POST /api/tracks/{id}/split`, `POST /api/tracks/{id}/swap`, `DELETE /api/tracks/{id}`.
- **Teams, Rosters, Library & QA**: `GET/POST /api/teams`, `GET/POST /api/players`, `POST /api/rosters/import-json`, `POST /api/rosters/import-csv`, `GET /api/analytics/dashboard`, `GET /api/analytics/library`, `GET /api/analytics/tracked-players`, `GET /api/system/status`, `GET /api/taxonomy`, `POST /api/evaluation/metrics`.
- **Pure-Local Tactical ML Engine (Zero-LLM)**: `GET /api/local-ml/status` (reviewed sample readiness & CV metrics), `POST /api/local-ml/train` (on-device CPU ExtraTrees ensemble training + stratified K-fold CV + Platt calibration when N≥24), `GET /api/local-ml/features/{possession_id}` (48-dim interpretable spatiotemporal features + local ML prediction).

## Anti-Data-Leakage Fields for Future Hoopedia AI Integration

Every possession record preserves:
- `source_type` (`FULL_GAME`, `CONTINUOUS_PARTIAL_GAME`, `HIGHLIGHTS`, `SINGLE_POSSESSION`, `REPLAY`, `UNKNOWN`)
- `game_date` (via `games`)
- `coverage_notes` (via `videos`)
- `data_generated_at`
- `human_reviewed_at`
- `earliest_prediction_available_at`
- `tactical_confidence` & `review_status`

Hoopedia's existing mathematical prediction model is untouched; reviewed tactical records can be queried read-only as supplementary context for AI forecasting strictly respecting `earliest_prediction_available_at`.
