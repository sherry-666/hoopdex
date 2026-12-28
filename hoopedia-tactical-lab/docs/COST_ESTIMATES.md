# Estimated Operating Cost by Phase (Local-First Design)

Hoopedia Tactical Lab is architected to run **100% locally at \$0 recurring cloud cost** for Phases 1, 2, 4, and local rule-based Phase 3.

No paid APIs, cloud GPUs, Redis servers, or background Cron Jobs are required or provisioned automatically.

| Phase | Core Capabilities | Compute / Infrastructure | Estimated Cost | Paid / Optional Upgrades (Requires Explicit User Opt-In) |
| --- | --- | --- | --- | --- |
| **Phase 1: 2D Tactical Board MVP** | Upload, FFprobe/FFmpeg proxy, manual court Homography calibration, YOLOX-S ONNX (Apache-2.0) detection, ByteTrack + Kalman tracking, jersey clustering, manual name binding, synchronized 2D tactical board, manual coordinate editor, MP4/PNG/JSON/CSV/Parquet export | Local CPU (macOS Intel/Apple Silicon, Windows, Linux) or local GPU; local SQLite + Parquet | **\$0 / month** | None required. |
| **Phase 2: Automated CV** | Scene cut detection, replay deduplication, auto hardwood court calibration attempt, RapidOCR (Apache-2.0) multi-frame jersey number voting, basketball tracking & pass/shot inference | Local CPU / MPS / CUDA | **\$0 / month** | For processing full 48-min games in High Accuracy (24 FPS) rapidly, a local RTX GPU or on-demand cloud GPU (e.g., L4/A10G ~\$0.70–\$1.10/hr) speeds up detection 8–15×; never provisioned automatically. |
| **Phase 3: Tactical Analysis** | Local geometric rule engine (5-layer Offense + 5-layer Defense + Player Roles), Human-in-the-Loop review & versioning | Local CPU | **\$0 / month** (rules-only) | **Optional Google Gemini API (`gemini-2.5-flash`)**: ~\$0.002–\$0.006 per possession (~6 original + 6 2D board keyframes + structured trajectory JSON). A 20-possession highlight analysis costs ~\$0.05–\$0.12; a full 200-possession game costs ~\$0.40–\$1.20. Protected by `GEMINI_MAX_TASK_USD` (\$0.25) and `GEMINI_MAX_DAILY_USD` (\$2.00) caps + prompt-hash cache + explicit cloud-upload confirmation. `gemini-2.5-pro` costs ~4× Flash. |
| **Phase 4: Tactical Database & Analytics** | Possession Library, Team Tactical DNA, Player Tactical Profile, sample-bias guardrails, all exports | Local SQLite + Parquet (optional migration to existing PostgreSQL) | **\$0 / month** | If hosted alongside Hoopedia in production later, reuse Hoopedia's existing PostgreSQL database (separate schema) rather than provisioning a new database. |
| **Phase 5: Evaluation & Advanced** | Quantitative benchmark metrics (mAP, IDF1, HOTA, Reprojection/p95 error, Macro-F1, Video-Board Sync), tactical reports, future Hoopedia AI read-only context | Local CPU | **\$0 / month** | Optional embedding/similarity index or fine-tuned basketball court keypoint model training (~1–4 GPU hours one-time, ~\$2–\$8 on cloud GPU) when an annotated 50–100+ possession dataset is ready. |

## Alternatives to Paid Gemini API

1. **Local Rule Engine Only (\$0)**: Always enabled; generates full 5-layer offense/defense + player roles JSON directly from calibrated 2D coordinates.
2. **Local Open-Weight Multimodal VLMs (Future Pluggable Provider, \$0)**: Because `gemini_service.py` is isolated behind a clean structured JSON interface, you can swap in a local Ollama / vLLM vision model (e.g., Qwen2.5-VL / Gemma 3) on machines with >=24 GB unified memory/VRAM with zero cloud upload.
