#!/usr/bin/env bash
# Hoopedia Tactical Lab — One-Command Local Launcher
# Usage:
#   ./start.sh          # Starts FastAPI backend (:8010) + Vite frontend (:5175)
#   ./start.sh single   # Builds frontend and runs single FastAPI server on :8010

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_PY="$ROOT_DIR/backend/.venv/bin/python"
UVICORN="$ROOT_DIR/backend/.venv/bin/uvicorn"

if [ ! -f "$ROOT_DIR/.env" ] && [ -f "$ROOT_DIR/.env.example" ]; then
  cp "$ROOT_DIR/.env.example" "$ROOT_DIR/.env"
  echo "[setup] Created .env from .env.example (local mode; Gemini API optional)."
fi

if [ ! -x "$BACKEND_PY" ]; then
  echo "[error] Backend virtualenv not found at backend/.venv."
  echo "Run: uv venv --python 3.12 backend/.venv && uv pip install --python backend/.venv/bin/python -r backend/requirements.txt"
  exit 1
fi

echo "[1/3] Initializing database..."
"$BACKEND_PY" "$ROOT_DIR/scripts/init_db.py"

if [ ! -f "$ROOT_DIR/models/yolox_s.onnx" ]; then
  echo "[info] YOLOX-S ONNX weights not found in models/yolox_s.onnx."
  echo "       You can download Apache-2.0 weights anytime with:"
  echo "       $BACKEND_PY scripts/download_models.py --variant yolox_s"
  echo "       (Running with OpenCV HOG+MOG2 fallback until weights are present.)"
fi

MODE="${1:-dev}"
if [ "$MODE" = "single" ]; then
  echo "[2/3] Building frontend production bundle..."
  npm --prefix "$ROOT_DIR/frontend" run build
  echo "[3/3] Starting single-server Hoopedia Tactical Lab at http://127.0.0.1:8010"
  cd "$ROOT_DIR/backend"
  exec "$UVICORN" app.main:app --host 127.0.0.1 --port 8010
else
  echo "[2/3] Starting FastAPI backend on http://127.0.0.1:8010 ..."
  (
    cd "$ROOT_DIR/backend"
    "$UVICORN" app.main:app --host 127.0.0.1 --port 8010
  ) &
  BACK_PID=$!
  trap 'kill $BACK_PID 2>/dev/null || true' EXIT INT TERM

  echo "[3/3] Starting React Vite frontend on http://127.0.0.1:5175 ..."
  npm --prefix "$ROOT_DIR/frontend" run dev
fi
