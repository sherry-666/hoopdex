# Model, Code, and Dataset License Review (Commercial Readiness)

Hoopedia Tactical Lab is designed so that **all default runtime dependencies and model weights are commercial-friendly** (MIT, Apache-2.0, BSD-3-Clause) and avoids copyleft AGPL dependencies in its default stack.

> **Important Note on Commercial Deployment**: This document is an engineering license audit, not formal legal advice. Before launching a paid commercial product, verify the latest upstream license files and attribution requirements (especially COCO dataset CC BY 4.0 attribution and any third-party basketball footage copyright).

| Component | Default Choice | Code License | Weights / Data License | Commercial Use Notes |
| --- | --- | --- | --- | --- |
| **Basketball Object Detection (Balanced & High)** | **DEIM-D-FINE-M Basketball 640 ONNX** (`ortizeg/basketball-deim-m-640`) via `onnxruntime` | Apache-2.0 (DEIM/ortizeg), MIT (ONNX Runtime) | Weights: Apache-2.0. Dataset: Roboflow `basketball-player-detection-3` (**CC BY 4.0**). | 10 native basketball classes (`ball`, `ball-in-basket`, `number`, `player`, `player-in-possession`, `jump-shot`, `layup-dunk`, `shot-block`, `referee`, `rim`). Safe for closed-source commercial deployment with CC BY 4.0 attribution. |
| **Basketball Object Detection (Fast Mode)** | **YOLOX-S Basketball 800 ONNX** (`ortizeg/basketball-yolox-s-800`) via `onnxruntime` | Apache-2.0 (YOLOX/ortizeg), MIT (ONNX Runtime) | Weights: Apache-2.0. Dataset: Roboflow `basketball-player-detection-3` (**CC BY 4.0**). | Faster 800x800 ONNX detector with identical 10 basketball classes. Commercial-safe with attribution. |
| **Court Keypoint Auto-Calibration (Optional Kit)** | **RF-DETR Keypoint** (`scripts/colab_train_court_keypoints.ipynb` → `rfdetr_court_keypoints.onnx`) | Apache-2.0 (`roboflow/rf-detr` core & Keypoint) | Dataset: Roboflow `basketball-court-detection-2` (**CC BY 4.0**). | Core `rfdetr` + Keypoint weights are Apache-2.0 (avoid `rfdetr[plus]` PML-1.0 detection sizes). Strictly avoids `koppolusameer/yolo11n-basketball-court-keypoints` (AGPL-3.0). |
| **COCO Fallback Detector** | **Megvii YOLOX-S / YOLOX-M ONNX** via `onnxruntime` | Apache-2.0 (YOLOX), MIT (ONNX Runtime) | Weights: Apache-2.0. Trained on MS COCO (CC BY 4.0 annotations). | Automatic fallback if basketball weights are not downloaded. Avoids Ultralytics AGPL-3.0. |
| **Fallback Detector (Offline)** | **OpenCV HOG + MOG2/Contours** | Apache-2.0 | Built-in OpenCV classical models (Apache-2.0) | Zero external download; lower accuracy; explicitly tagged in `model_versions`. |
| **Optional PyTorch Detector** | **TorchVision Faster R-CNN / FCOS / SSDLite** | BSD-3-Clause | Weights: BSD-3-Clause (COCO-trained) | Commercial-safe alternative when PyTorch/CUDA/MPS is installed. |
| **Multi-Object Tracking** | **In-house ByteTrack + Kalman + HSV/Lab Re-ID** | Project License (MIT-style clean-room algorithm implementation) | No external weights | Based on ByteTrack (MIT, Zhang et al. 2022) & SciPy linear assignment (BSD-3-Clause). |
| **Jersey Number & Clock OCR** | **RapidOCR (`rapidocr-onnxruntime`)** | Apache-2.0 | PP-OCRv4 ONNX models (Apache-2.0, Baidu PaddleOCR) | Lightweight ONNX inference on CPU/CUDA/Apple Silicon without PaddlePaddle build overhead. |
| **Homography & Court Geometry** | **OpenCV RANSAC / Optical Flow / ORB** | Apache-2.0 | Algorithmic (no pretrained weights) | Commercial-safe. |
| **Multimodal Tactical AI (Optional)** | **Google Gemini API (`google-genai`)** | SDK: Apache-2.0 | Paid/free-tier API under Google Gemini API Terms | Off by default; requires explicit API key + `GEMINI_ALLOW_CLOUD_UPLOAD=true`. |
| **Video Transcoding & Export** | **FFmpeg / FFprobe** (invoked as external subprocess) | LGPL / GPL depending on host build (`ffmpeg -version`) | N/A | Invoked out-of-process via CLI; check host FFmpeg build flags (`--enable-gpl` / libx264) before commercial redistribution. |
| **Web Stack** | React, TypeScript, Vite, Tailwind CSS, Zustand, Recharts, FastAPI, SQLAlchemy | MIT / BSD / Apache-2.0 | N/A | Commercial-safe. |

## Explicitly Avoided in Default Stack (Commercial Risk)

1. **Ultralytics YOLOv8 / YOLOv11 (`ultralytics`)**: Licensed under **AGPL-3.0**. Using AGPL-3.0 code or weights in a commercial web service requires either open-sourcing the entire backend under AGPL-3.0 or purchasing a commercial Enterprise license from Ultralytics.
2. **YOLO-NAS (Deci / SuperGradients)**: Pretrained weights carry non-commercial restrictions.
3. **Unlicensed NBA Broadcast Clips**: This software stores videos strictly locally and never redistributes copyrighted video. Users are responsible for holding rights to any video they upload or export.
