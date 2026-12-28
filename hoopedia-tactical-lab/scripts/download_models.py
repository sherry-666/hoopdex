#!/usr/bin/env python3
"""Download commercial-friendly (Apache-2.0 / MIT / CC BY 4.0) CV ONNX weights for Hoopedia Tactical Lab.

Default (`--variant basketball`): downloads BOTH basketball-specific ONNX models from `ortizeg`:
  1. `deim_m_640.onnx` (`Apache-2.0`, Balanced/High default): 10 basketball classes
     (ball, ball-in-basket, number, player, player-in-possession, jump-shot, layup-dunk, block, referee, rim).
  2. `yolox_s_basketball_800.onnx` (`Apache-2.0`, Fast mode default): fast 800x800 basketball YOLOX-S.
Both trained on Roboflow `basketball-player-detection-3` (`CC BY 4.0`, attribution required for commercial use).

Legacy COCO YOLOX weights (`yolox_s`, `yolox_m`, `yolox_tiny`, `yolox_nano`, `Apache-2.0`) are also supported.

Usage:
    python scripts/download_models.py                     # downloads both basketball models (recommended)
    python scripts/download_models.py --variant deim_m_640
    python scripts/download_models.py --variant yolox_s_basketball_800
    python scripts/download_models.py --variant yolox_s
"""
from __future__ import annotations

import argparse
import hashlib
import urllib.request
from pathlib import Path

MODELS = {
    "deim_m_640": {
        "url": "https://huggingface.co/ortizeg/basketball-deim-m-640/resolve/main/deim_m_640.onnx",
        "filename": "deim_m_640.onnx",
        "license": "Apache-2.0 (DEIM/ortizeg) | Dataset: CC BY 4.0 (Roboflow basketball-player-detection-3)",
        "input_size": [640, 640],
        "approx_mb": 74.1,
    },
    "yolox_s_basketball_800": {
        "url": "https://huggingface.co/ortizeg/basketball-yolox-s-800/resolve/main/yolox_s_basketball_800.onnx",
        "filename": "yolox_s_basketball_800.onnx",
        "license": "Apache-2.0 (YOLOX/ortizeg) | Dataset: CC BY 4.0 (Roboflow basketball-player-detection-3)",
        "input_size": [800, 800],
        "approx_mb": 34.2,
    },
    "yolox_nano": {
        "url": "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_nano.onnx",
        "filename": "yolox_nano.onnx",
        "license": "Apache-2.0 (Megvii-BaseDetection/YOLOX)",
        "input_size": [416, 416],
        "approx_mb": 3.7,
    },
    "yolox_tiny": {
        "url": "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_tiny.onnx",
        "filename": "yolox_tiny.onnx",
        "license": "Apache-2.0 (Megvii-BaseDetection/YOLOX)",
        "input_size": [416, 416],
        "approx_mb": 20.0,
    },
    "yolox_s": {
        "url": "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_s.onnx",
        "filename": "yolox_s.onnx",
        "license": "Apache-2.0 (Megvii-BaseDetection/YOLOX)",
        "input_size": [640, 640],
        "approx_mb": 35.8,
    },
    "yolox_m": {
        "url": "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_m.onnx",
        "filename": "yolox_m.onnx",
        "license": "Apache-2.0 (Megvii-BaseDetection/YOLOX)",
        "input_size": [640, 640],
        "approx_mb": 101.0,
    },
}


def download_file(url: str, dest: Path) -> str:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    print(f"Downloading {url} -> {dest}")
    req = urllib.request.Request(url, headers={"User-Agent": "HoopediaTacticalLab/1.0"})
    hasher = hashlib.sha256()
    total = 0
    with urllib.request.urlopen(req, timeout=180) as resp, open(tmp, "wb") as out:
        while True:
            chunk = resp.read(1024 * 256)
            if not chunk:
                break
            out.write(chunk)
            hasher.update(chunk)
            total += len(chunk)
    tmp.replace(dest)
    digest = hasher.hexdigest()
    print(f"Saved {dest} ({total / (1024 * 1024):.2f} MiB, sha256={digest[:16]}...)")
    return digest


def main() -> int:
    parser = argparse.ArgumentParser(description="Download Hoopedia Tactical Lab commercial-safe ONNX models")
    parser.add_argument(
        "--variant",
        choices=["basketball", *MODELS.keys()],
        default="basketball",
    )
    parser.add_argument(
        "--models-dir",
        default=str(Path(__file__).resolve().parent.parent / "models"),
    )
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    targets = ["deim_m_640", "yolox_s_basketball_800"] if args.variant == "basketball" else [args.variant]
    for name in targets:
        spec = MODELS[name]
        dest = Path(args.models_dir) / spec["filename"]
        print(f"Model: {name} | License: {spec['license']} | ~{spec['approx_mb']} MiB")
        if dest.exists() and not args.force:
            print(f"Already exists at {dest} ({dest.stat().st_size / (1024 * 1024):.2f} MiB). Use --force to re-download.")
            continue
        download_file(spec["url"], dest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
