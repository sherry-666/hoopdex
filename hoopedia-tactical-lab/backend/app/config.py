"""Application settings and runtime hardware detection."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_host: str = "127.0.0.1"
    app_port: int = 8010
    frontend_port: int = 5175
    cors_origins: str = "http://localhost:5175,http://127.0.0.1:5175,http://localhost:8010"

    database_url: str = f"sqlite:///{PROJECT_ROOT / 'data' / 'tactical_lab.db'}"
    data_dir: Path = PROJECT_ROOT / "data"
    models_dir: Path = PROJECT_ROOT / "models"
    taxonomy_path: Path = PROJECT_ROOT / "taxonomy" / "tactical_taxonomy.json"
    rules_path: Path = PROJECT_ROOT / "taxonomy" / "tactical_rules.json"
    schema_path: Path = PROJECT_ROOT / "schemas" / "tactical_analysis.schema.json"
    gemini_prompt_path: Path = PROJECT_ROOT / "prompts" / "gemini_system_prompt.md"

    max_upload_size_mb: int = 2048
    allowed_video_extensions: tuple[str, ...] = (".mp4", ".mov", ".mkv", ".webm", ".avi")

    # CV Runtime
    cv_device: Literal["auto", "cpu", "mps", "cuda"] = "auto"
    cv_detector_backend: Literal[
        "basketball_deim_onnx",
        "basketball_yolox_onnx",
        "yolox_onnx",
        "torchvision",
        "opencv_motion",
    ] = "basketball_deim_onnx"
    deim_basketball_model_path: Path = PROJECT_ROOT / "models" / "deim_m_640.onnx"
    yolox_basketball_model_path: Path = PROJECT_ROOT / "models" / "yolox_s_basketball_800.onnx"
    court_keypoint_model_path: Path = PROJECT_ROOT / "models" / "rfdetr_court_keypoints.onnx"
    court_keypoint_schema_path: Path = PROJECT_ROOT / "models" / "rfdetr_court_keypoints.schema.json"
    yolox_model_variant: str = "yolox_s"
    yolox_model_path: Path = PROJECT_ROOT / "models" / "yolox_s.onnx"
    ocr_enabled: bool = True

    # Processing Presets
    fast_sample_fps: float = 4.0
    fast_max_width: int = 640
    balanced_sample_fps: float = 10.0
    balanced_max_width: int = 960
    high_sample_fps: float = 24.0
    high_max_width: int = 1280
    ball_fps_multiplier: float = 2.0

    # Gemini API (strictly backend-only, optional)
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    gemini_timeout_seconds: int = 120
    gemini_max_retries: int = 2
    gemini_max_task_usd: float = 0.25
    gemini_max_daily_usd: float = 2.00
    gemini_allow_cloud_upload: bool = False

    # Future Hoopedia integration
    hoopedia_api_base_url: str = ""

    def ensure_dirs(self) -> None:
        for sub in (
            self.data_dir,
            self.data_dir / "videos",
            self.data_dir / "proxies",
            self.data_dir / "tracks",
            self.data_dir / "frames",
            self.data_dir / "exports",
            self.data_dir / "cache",
            self.models_dir,
        ):
            sub.mkdir(parents=True, exist_ok=True)

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def resolve_compute_device(self) -> dict[str, object]:
        """Inspect available execution providers (CUDA / Apple MPS / CoreML / CPU)."""
        providers: list[str] = ["CPUExecutionProvider"]
        try:
            import onnxruntime as ort
            providers = list(ort.get_available_providers())
        except Exception:
            pass

        torch_cuda = False
        torch_mps = False
        try:
            import torch  # type: ignore
            torch_cuda = bool(torch.cuda.is_available())
            torch_mps = bool(getattr(torch.backends, "mps", None) and torch.backends.mps.is_available())
        except Exception:
            pass

        selected = self.cv_device
        if selected == "auto":
            if "CUDAExecutionProvider" in providers or torch_cuda:
                selected = "cuda"
            elif "CoreMLExecutionProvider" in providers or torch_mps:
                selected = "mps"
            else:
                selected = "cpu"

        return {
            "requested": self.cv_device,
            "selected": selected,
            "onnx_providers": providers,
            "torch_cuda": torch_cuda,
            "torch_mps": torch_mps,
            "yolox_weights_present": self.yolox_model_path.exists(),
            "basketball_deim_weights_present": self.deim_basketball_model_path.exists(),
            "basketball_yolox_weights_present": self.yolox_basketball_model_path.exists(),
            "court_keypoint_weights_present": self.court_keypoint_model_path.exists(),
        }

    def preset_config(self, mode: str) -> dict[str, float | int]:
        m = (mode or "balanced").lower()
        if m == "fast":
            return {
                "sample_fps": self.fast_sample_fps,
                "max_width": self.fast_max_width,
                "ball_fps": self.fast_sample_fps * self.ball_fps_multiplier,
            }
        if m == "high":
            return {
                "sample_fps": self.high_sample_fps,
                "max_width": self.high_max_width,
                "ball_fps": min(30.0, self.high_sample_fps * 1.5),
            }
        return {
            "sample_fps": self.balanced_sample_fps,
            "max_width": self.balanced_max_width,
            "ball_fps": self.balanced_sample_fps * self.ball_fps_multiplier,
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    # Resolve relative paths against project root so scripts work from any CWD
    if not settings.data_dir.is_absolute():
        settings.data_dir = (PROJECT_ROOT / settings.data_dir).resolve()
    if not settings.models_dir.is_absolute():
        settings.models_dir = (PROJECT_ROOT / settings.models_dir).resolve()
    if not settings.yolox_model_path.is_absolute():
        settings.yolox_model_path = (PROJECT_ROOT / settings.yolox_model_path).resolve()
    if not settings.deim_basketball_model_path.is_absolute():
        settings.deim_basketball_model_path = (PROJECT_ROOT / settings.deim_basketball_model_path).resolve()
    if not settings.yolox_basketball_model_path.is_absolute():
        settings.yolox_basketball_model_path = (PROJECT_ROOT / settings.yolox_basketball_model_path).resolve()
    if not settings.court_keypoint_model_path.is_absolute():
        settings.court_keypoint_model_path = (PROJECT_ROOT / settings.court_keypoint_model_path).resolve()
    if not settings.court_keypoint_schema_path.is_absolute():
        settings.court_keypoint_schema_path = (PROJECT_ROOT / settings.court_keypoint_schema_path).resolve()
    if settings.database_url.startswith("sqlite:///./"):
        rel = settings.database_url.removeprefix("sqlite:///./")
        settings.database_url = f"sqlite:///{(PROJECT_ROOT / rel).resolve()}"
    settings.ensure_dirs()
    return settings
