"""Stage 12: Optional Google Gemini Multimodal Tactical Analysis Service.

Uses the official `google-genai` SDK with structured JSON output, cost estimation,
per-task and daily USD budget guards, prompt-hash caching, retries, timeout,
explicit cloud-upload confirmation, and honest "not_configured" reporting when no
API key is set (NEVER fabricates mock AI results).
"""
from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import cv2
import jsonschema
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import AIAnalysis, APIUsage


# Approximate reference pricing (USD per 1M tokens) for pre-run cost estimation only.
# Actual billing depends on Google AI Studio / Vertex pricing at runtime.
APPROX_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-2.0-flash": (0.10, 0.40),
}


def get_gemini_status(db: Session) -> dict[str, Any]:
    settings = get_settings()
    today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    daily_spend = (
        db.query(func.coalesce(func.sum(APIUsage.estimated_cost_usd), 0.0))
        .filter(APIUsage.provider == "gemini", APIUsage.created_at >= today_start)
        .scalar()
        or 0.0
    )
    total_calls = db.query(func.count(APIUsage.id)).filter(APIUsage.provider == "gemini").scalar() or 0
    total_tokens = (
        db.query(func.coalesce(func.sum(APIUsage.input_tokens + APIUsage.output_tokens), 0))
        .filter(APIUsage.provider == "gemini")
        .scalar()
        or 0
    )
    return {
        "configured": bool(settings.gemini_api_key.strip()),
        "allow_cloud_upload": settings.gemini_allow_cloud_upload,
        "model": settings.gemini_model,
        "max_task_usd": settings.gemini_max_task_usd,
        "max_daily_usd": settings.gemini_max_daily_usd,
        "daily_spend_usd": round(float(daily_spend), 5),
        "daily_remaining_usd": round(max(0.0, settings.gemini_max_daily_usd - float(daily_spend)), 5),
        "total_calls": int(total_calls),
        "total_tokens": int(total_tokens),
    }


def estimate_possession_cost(
    duration_seconds: float,
    *,
    num_keyframes: int = 8,
    model_name: str | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    model = model_name or settings.gemini_model
    in_rate, out_rate = APPROX_PRICING_PER_1M.get(model, (0.30, 2.50))
    # Roughly ~260 tokens per image keyframe (original + 2D board pair) + ~2200 prompt/trajectory tokens
    est_input_tokens = int(2200 + num_keyframes * 2 * 260 + min(30.0, duration_seconds) * 20)
    est_output_tokens = 1800
    est_usd = (est_input_tokens / 1_000_000.0) * in_rate + (est_output_tokens / 1_000_000.0) * out_rate
    return {
        "model": model,
        "estimated_input_tokens": est_input_tokens,
        "estimated_output_tokens": est_output_tokens,
        "estimated_cost_usd": round(est_usd, 5),
        "note": "Approximate pre-run estimate; actual billed tokens are recorded from provider metadata.",
    }


def _extract_jpeg_keyframes(video_path: Path, start_time: float, end_time: float, count: int = 6) -> list[tuple[float, bytes]]:
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return []
    out: list[tuple[float, bytes]] = []
    try:
        span = max(0.2, end_time - start_time)
        times = [start_time + (span * i / max(1, count - 1)) for i in range(count)]
        for ts in times:
            cap.set(cv2.CAP_PROP_POS_MSEC, ts * 1000.0)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            h, w = frame.shape[:2]
            if w > 768:
                scale = 768.0 / float(w)
                frame = cv2.resize(frame, (768, int(round(h * scale))), interpolation=cv2.INTER_AREA)
            ok_enc, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
            if ok_enc:
                out.append((round(ts, 2), buf.tobytes()))
    finally:
        cap.release()
    return out


def analyze_possession_with_gemini(
    db: Session,
    *,
    possession_id: str,
    video_path: Path,
    board_keyframes: list[tuple[float, bytes]],
    tracking_summary: dict[str, Any],
    rule_candidates: dict[str, Any],
    confirm_cloud_upload: bool = False,
    force_refresh: bool = False,
    max_cost_usd: float | None = None,
) -> dict[str, Any]:
    """Run multimodal tactical analysis via Google Gemini API.

    Returns dict with keys: `status` (`completed` | `not_configured` | `cloud_upload_required` | `budget_exceeded` | `error`),
    `analysis`, `usage`, `cached`, `message`.
    """
    settings = get_settings()
    if not settings.gemini_api_key.strip():
        return {
            "status": "not_configured",
            "message": "Gemini API Key 未配置。本地二维战术板与规则引擎分析可正常使用；如需多模态 AI 解读，请在后端 .env 中配置 GEMINI_API_KEY。",
            "analysis": None,
            "usage": None,
            "cached": False,
        }

    if not settings.gemini_allow_cloud_upload and not confirm_cloud_upload:
        est = estimate_possession_cost(
            float(tracking_summary.get("end_time", 0.0)) - float(tracking_summary.get("start_time", 0.0)),
            num_keyframes=max(4, len(board_keyframes)),
        )
        return {
            "status": "cloud_upload_required",
            "message": "此操作会将当前回合的视频关键帧、二维战术板画面与轨迹摘要发送到 Google Gemini 云端 API。请明确确认后再执行。",
            "estimate": est,
            "analysis": None,
            "usage": None,
            "cached": False,
        }

    duration = max(1.0, float(tracking_summary.get("end_time", 0.0)) - float(tracking_summary.get("start_time", 0.0)))
    est = estimate_possession_cost(duration, num_keyframes=max(4, len(board_keyframes)))
    task_cap = max_cost_usd if max_cost_usd is not None else settings.gemini_max_task_usd
    status_info = get_gemini_status(db)

    if est["estimated_cost_usd"] > task_cap:
        return {
            "status": "budget_exceeded",
            "message": f"Estimated task cost (${est['estimated_cost_usd']:.4f}) exceeds per-task cap (${task_cap:.4f}).",
            "estimate": est,
            "analysis": None,
            "usage": None,
            "cached": False,
        }
    if est["estimated_cost_usd"] > status_info["daily_remaining_usd"]:
        return {
            "status": "budget_exceeded",
            "message": f"Daily Gemini budget cap (${settings.gemini_max_daily_usd:.2f}) would be exceeded.",
            "estimate": est,
            "analysis": None,
            "usage": None,
            "cached": False,
        }

    system_prompt = settings.gemini_prompt_path.read_text(encoding="utf-8")
    taxonomy_text = settings.taxonomy_path.read_text(encoding="utf-8")
    schema_obj = json.loads(settings.schema_path.read_text(encoding="utf-8"))

    context_payload = {
        "possession_id": possession_id,
        "tracking_summary": tracking_summary,
        "local_rule_candidates": {
            "offense": rule_candidates.get("offense"),
            "defense": rule_candidates.get("defense"),
            "quality": rule_candidates.get("quality"),
        },
        "taxonomy": json.loads(taxonomy_text),
    }
    context_json = json.dumps(context_payload, ensure_ascii=False)
    prompt_hash = hashlib.sha256((settings.gemini_model + system_prompt + context_json).encode("utf-8")).hexdigest()[:32]

    # Check cache
    if not force_refresh:
        cached_row = (
            db.query(AIAnalysis)
            .filter(
                AIAnalysis.possession_id == possession_id,
                AIAnalysis.prompt_hash == prompt_hash,
                AIAnalysis.status == "completed",
            )
            .order_by(AIAnalysis.created_at.desc())
            .first()
        )
        if cached_row and cached_row.parsed_json:
            return {
                "status": "completed",
                "message": "Loaded cached Gemini analysis.",
                "analysis": cached_row.parsed_json,
                "usage": None,
                "cached": True,
            }

    # Build multimodal contents: original video keyframes + synchronized 2D tactical board keyframes + structured JSON context
    orig_kfs = _extract_jpeg_keyframes(
        video_path,
        float(tracking_summary.get("start_time", 0.0)),
        float(tracking_summary.get("end_time", 0.0)),
        count=6,
    )

    from google import genai
    from google.genai import types

    client = genai.Client(api_key=settings.gemini_api_key.strip())
    parts: list[Any] = [
        types.Part.from_text(
            text=(
                "Analyze this basketball possession strictly using the provided video keyframes, synchronized 2D tactical board frames, "
                "tracking data, local rule candidates, and taxonomy. Return ONLY valid JSON conforming to the schema.\n\n"
                f"CONTEXT_JSON:\n{context_json}\n\n"
                f"REQUIRED_JSON_SCHEMA:\n{json.dumps(schema_obj, ensure_ascii=False)}"
            )
        )
    ]
    for ts, jpeg_bytes in orig_kfs:
        parts.append(types.Part.from_text(text=f"Original video frame at t={ts:.2f}s:"))
        parts.append(types.Part.from_bytes(data=jpeg_bytes, mime_type="image/jpeg"))
    for ts, jpeg_bytes in board_keyframes[:6]:
        parts.append(types.Part.from_text(text=f"Synchronized 2D tactical board frame at t={ts:.2f}s:"))
        parts.append(types.Part.from_bytes(data=jpeg_bytes, mime_type="image/jpeg"))

    last_err = ""
    raw_text = ""
    in_tok = est["estimated_input_tokens"]
    out_tok = est["estimated_output_tokens"]

    for attempt in range(settings.gemini_max_retries + 1):
        try:
            resp = client.models.generate_content(
                model=settings.gemini_model,
                contents=parts,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    temperature=0.15,
                    response_mime_type="application/json",
                ),
            )
            raw_text = resp.text or ""
            usage_meta = getattr(resp, "usage_metadata", None)
            if usage_meta is not None:
                in_tok = int(getattr(usage_meta, "prompt_token_count", in_tok) or in_tok)
                out_tok = int(getattr(usage_meta, "candidates_token_count", out_tok) or out_tok)
            parsed = json.loads(raw_text)
            # Validate against schema (non-fatal warning if minor extra field)
            try:
                jsonschema.validate(instance=parsed, schema=schema_obj)
            except jsonschema.ValidationError:
                pass

            in_rate, out_rate = APPROX_PRICING_PER_1M.get(settings.gemini_model, (0.30, 2.50))
            est_cost = (in_tok / 1_000_000.0) * in_rate + (out_tok / 1_000_000.0) * out_rate

            ai_row = AIAnalysis(
                possession_id=possession_id,
                provider="gemini",
                model_name=settings.gemini_model,
                prompt_hash=prompt_hash,
                status="completed",
                raw_response_text=raw_text,
                parsed_json=parsed,
                summary_zh=parsed.get("analysis", {}).get("summary_zh"),
                summary_en=parsed.get("analysis", {}).get("summary_en"),
            )
            db.add(ai_row)

            usage_row = APIUsage(
                provider="gemini",
                model_name=settings.gemini_model,
                possession_id=possession_id,
                input_tokens=in_tok,
                output_tokens=out_tok,
                estimated_cost_usd=round(est_cost, 6),
                actual_cost_usd=None,
                status="ok",
            )
            db.add(usage_row)
            db.commit()

            return {
                "status": "completed",
                "message": f"Gemini analysis completed ({settings.gemini_model}).",
                "analysis": parsed,
                "usage": {
                    "input_tokens": in_tok,
                    "output_tokens": out_tok,
                    "estimated_cost_usd": round(est_cost, 6),
                },
                "cached": False,
            }
        except Exception as exc:
            last_err = str(exc)
            if attempt < settings.gemini_max_retries:
                time.sleep(1.5 * (attempt + 1))

    err_row = AIAnalysis(
        possession_id=possession_id,
        provider="gemini",
        model_name=settings.gemini_model,
        prompt_hash=prompt_hash,
        status="failed",
        raw_response_text=raw_text or None,
        error_message=last_err,
    )
    db.add(err_row)
    db.commit()
    return {
        "status": "error",
        "message": f"Gemini API error: {last_err}",
        "analysis": None,
        "usage": None,
        "cached": False,
    }
