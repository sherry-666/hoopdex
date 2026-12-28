"""Stage 5: Commercial-Safe Object Detector (Basketball Players, Ball, Referees, Jersey Numbers, Rim).

Backends (all commercial-safe open-source licenses, $0 local inference):
1. `basketball_deim_onnx` (DEFAULT for Balanced & High Accuracy):
   DEIM-M / D-FINE 640x640 fine-tuned on Roboflow `basketball-player-detection-3` (`CC BY 4.0`).
   Model & weights: Apache-2.0 (`ortizeg/basketball-deim-m-640`).
   10 native basketball classes: ball, ball-in-basket, number, player, player-in-possession,
   player-jump-shot, player-layup-dunk, player-shot-block, referee, rim.
2. `basketball_yolox_onnx` (DEFAULT for Fast mode):
   YOLOX-S 800x800 fine-tuned on `basketball-player-detection-3` (`CC BY 4.0`).
   Model & weights: Apache-2.0 (`ortizeg/basketball-yolox-s-800`).
3. `yolox_onnx` (FALLBACK): Megvii YOLOX-S COCO ONNX (Apache-2.0) detecting person (0) and sports_ball (32).
4. `opencv_motion` (ZERO-WEIGHT FALLBACK): OpenCV HOG people + orange-sphere/motion detector (Apache-2.0).
"""
from __future__ import annotations

import platform
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from app.config import get_settings


COCO_PERSON_ID = 0
COCO_SPORTS_BALL_ID = 32

# 0-indexed Roboflow `basketball-player-detection-3` 10-class taxonomy
BB_BALL_ID = 0
BB_BALL_IN_BASKET_ID = 1
BB_NUMBER_ID = 2
BB_PLAYER_ID = 3
BB_PLAYER_POSS_ID = 4
BB_PLAYER_JUMPSHOT_ID = 5
BB_PLAYER_LAYUP_ID = 6
BB_PLAYER_BLOCK_ID = 7
BB_REFEREE_ID = 8
BB_RIM_ID = 9

BB_PLAYER_CLASS_IDS = (
    BB_PLAYER_ID,
    BB_PLAYER_POSS_ID,
    BB_PLAYER_JUMPSHOT_ID,
    BB_PLAYER_LAYUP_ID,
    BB_PLAYER_BLOCK_ID,
)

BB_ACTION_TAGS: dict[int, str] = {
    BB_PLAYER_POSS_ID: "in_possession",
    BB_PLAYER_JUMPSHOT_ID: "jump_shot",
    BB_PLAYER_LAYUP_ID: "layup_dunk",
    BB_PLAYER_BLOCK_ID: "shot_block",
}


@dataclass
class Detection:
    bbox: tuple[float, float, float, float]  # x1, y1, x2, y2 in original frame pixels
    score: float
    class_id: int
    label: str  # "person" | "basketball" | "referee" | "number" | "rim" | "ball_in_basket"
    action_tag: str | None = None  # "in_possession" | "jump_shot" | "layup_dunk" | "shot_block"
    action_score: float = 0.0

    @property
    def foot_point(self) -> tuple[float, float]:
        """Ground contact approximation: bottom-center of bounding box (NEVER box center)."""
        x1, _y1, x2, y2 = self.bbox
        return ((x1 + x2) / 2.0, y2)

    @property
    def center(self) -> tuple[float, float]:
        x1, y1, x2, y2 = self.bbox
        return ((x1 + x2) / 2.0, (y1 + y2) / 2.0)


def _nms(boxes: np.ndarray, scores: np.ndarray, iou_thresh: float) -> list[int]:
    if len(boxes) == 0:
        return []
    x1, y1, x2, y2 = boxes[:, 0], boxes[:, 1], boxes[:, 2], boxes[:, 3]
    areas = np.maximum(0.0, x2 - x1) * np.maximum(0.0, y2 - y1)
    order = scores.argsort()[::-1]
    keep: list[int] = []
    while order.size > 0:
        i = int(order[0])
        keep.append(i)
        xx1 = np.maximum(x1[i], x1[order[1:]])
        yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]])
        yy2 = np.minimum(y2[i], y2[order[1:]])
        w = np.maximum(0.0, xx2 - xx1)
        h = np.maximum(0.0, yy2 - yy1)
        inter = w * h
        iou = inter / np.maximum(1e-6, areas[i] + areas[order[1:]] - inter)
        inds = np.where(iou <= iou_thresh)[0]
        order = order[inds + 1]
    return keep


def _box_iou_pair(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    xx1, yy1 = max(a[0], b[0]), max(a[1], b[1])
    xx2, yy2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, xx2 - xx1) * max(0.0, yy2 - yy1)
    if inter <= 0.0:
        return 0.0
    area_a = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    area_b = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    return inter / max(1e-6, area_a + area_b - inter)


def _select_ort_providers(device: str) -> list[str]:
    import onnxruntime as ort

    avail = ort.get_available_providers()
    is_apple_silicon = platform.system() == "Darwin" and platform.machine() == "arm64"
    providers = ["CPUExecutionProvider"]
    if device in ("auto", "cuda") and "CUDAExecutionProvider" in avail:
        providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]
    elif (device == "mps" or (device == "auto" and is_apple_silicon)) and "CoreMLExecutionProvider" in avail:
        providers = ["CoreMLExecutionProvider", "CPUExecutionProvider"]
    return providers


def _merge_basketball_10class(
    raw_items: list[tuple[int, float, tuple[float, float, float, float]]],
    frame_h: int,
    frame_w: int,
    *,
    person_conf: float,
    ball_conf: float,
    nms_iou: float,
    scale_to_orig: float,
) -> list[Detection]:
    """Fuse 10-class basketball detections into unified Detection objects.

    Key design:
    - Merges `player` (3) and player-action subclasses (`player-in-possession` 4, `player-jump-shot` 5,
      `player-layup-dunk` 6, `player-shot-block` 7) via class-agnostic NMS so shooting/dribbling players
      never double-spawn or disappear, while preserving their strongest `action_tag` + `action_score`.
    - Resolves overlapping `referee` (8) vs `person` detections cleanly so refs are never duplicated.
    - Emits `basketball` (0), `ball_in_basket` (1), `number` (2), `referee` (8), and `rim` (9).
    """
    clipped_by_cls: dict[int, list[tuple[float, tuple[float, float, float, float]]]] = {}
    for cls_id, sc, (x1, y1, x2, y2) in raw_items:
        cx1 = max(0.0, min(float(frame_w), float(x1))) * scale_to_orig
        cy1 = max(0.0, min(float(frame_h), float(y1))) * scale_to_orig
        cx2 = max(0.0, min(float(frame_w), float(x2))) * scale_to_orig
        cy2 = max(0.0, min(float(frame_h), float(y2))) * scale_to_orig
        bw, bh = cx2 - cx1, cy2 - cy1
        if bw < 3.0 or bh < 3.0:
            continue
        clipped_by_cls.setdefault(cls_id, []).append((float(sc), (round(cx1, 2), round(cy1, 2), round(cx2, 2), round(cy2, 2))))

    def _run_cls_nms(cls_id: int, thresh: float, iou_t: float) -> list[tuple[float, tuple[float, float, float, float]]]:
        items = [it for it in clipped_by_cls.get(cls_id, []) if it[0] >= thresh]
        if not items:
            return []
        boxes = np.array([it[1] for it in items], dtype=np.float32)
        scores = np.array([it[0] for it in items], dtype=np.float32)
        keep = _nms(boxes, scores, iou_t)
        return [items[k] for k in keep]

    # 1. Collect all action boxes (4..7) and base player boxes (3)
    action_boxes: list[tuple[str, float, tuple[float, float, float, float]]] = []
    for aid, tag in BB_ACTION_TAGS.items():
        for sc, box in _run_cls_nms(aid, max(0.28, person_conf), 0.50):
            action_boxes.append((tag, sc, box))

    player_pool: list[tuple[int, float, tuple[float, float, float, float], str | None, float]] = []
    for sc, box in _run_cls_nms(BB_PLAYER_ID, person_conf, nms_iou):
        player_pool.append((BB_PLAYER_ID, sc, box, None, 0.0))
    for tag, sc, box in action_boxes:
        aid = next(k for k, v in BB_ACTION_TAGS.items() if v == tag)
        player_pool.append((aid, sc, box, tag, sc))

    # Class-agnostic NMS across player + player-action classes, propagating action tags onto kept boxes
    kept_players: list[Detection] = []
    if player_pool:
        boxes_arr = np.array([p[2] for p in player_pool], dtype=np.float32)
        # Prefer standard `player` box slightly when scores are tied so bbox geometry stays consistent
        sort_scores = np.array([p[1] + (0.04 if p[0] == BB_PLAYER_ID else 0.0) for p in player_pool], dtype=np.float32)
        keep_idx = _nms(boxes_arr, sort_scores, min(nms_iou, 0.52))
        for ki in keep_idx:
            cid, sc, box, atag, ascore = player_pool[ki]
            best_tag, best_asc = atag, ascore
            # Attach strongest overlapping action subclass (e.g., player-in-possession / jump-shot)
            for tag, asc, abox in action_boxes:
                if _box_iou_pair(box, abox) >= 0.42 and asc > best_asc:
                    best_tag = tag
                    best_asc = asc
            kept_players.append(
                Detection(
                    bbox=box,
                    score=round(max(sc, best_asc), 4),
                    class_id=cid,
                    label="person",
                    action_tag=best_tag,
                    action_score=round(best_asc, 4),
                )
            )

    # 2. Referees (deduplicate against players when heavily overlapping)
    kept_refs: list[Detection] = []
    for sc, box in _run_cls_nms(BB_REFEREE_ID, max(0.40, person_conf + 0.05), 0.50):
        suppressed = False
        remove_player_idxs: list[int] = []
        for pi, pdet in enumerate(kept_players):
            if _box_iou_pair(box, pdet.bbox) >= 0.62:
                if sc + 0.05 >= pdet.score:
                    remove_player_idxs.append(pi)
                else:
                    suppressed = True
                    break
        if suppressed:
            continue
        for pi in reversed(remove_player_idxs):
            kept_players.pop(pi)
        kept_refs.append(
            Detection(
                bbox=box,
                score=round(sc, 4),
                class_id=BB_REFEREE_ID,
                label="referee",
            )
        )

    detections: list[Detection] = kept_players + kept_refs

    # 3. Basketball, ball-in-basket, jersey numbers, and rim
    for cls_id, thresh, iou_t, label in (
        (BB_BALL_ID, ball_conf, 0.45, "basketball"),
        (BB_BALL_IN_BASKET_ID, 0.35, 0.45, "ball_in_basket"),
        (BB_NUMBER_ID, 0.35, 0.45, "number"),
        (BB_RIM_ID, 0.35, 0.45, "rim"),
    ):
        for sc, box in _run_cls_nms(cls_id, thresh, iou_t):
            detections.append(
                Detection(
                    bbox=box,
                    score=round(sc, 4),
                    class_id=cls_id,
                    label=label,
                )
            )

    return detections


class DeimBasketballOnnxDetector:
    """DEIM-M / D-FINE 640x640 basketball ONNX detector (`ortizeg/basketball-deim-m-640`, Apache-2.0).

    Trained on `basketball-player-detection-3` (CC BY 4.0).
    Preprocessing: RGB square resize 640x640, divide by 255.0, NCHW float32.
    Outputs: 1-indexed COCO/Roboflow class IDs (`1..10` -> mapped to 0-indexed `0..9`), xyxy boxes, scores.
    """

    def __init__(self, model_path: Path, device: str = "auto") -> None:
        import onnxruntime as ort

        self.model_path = model_path
        providers = _select_ort_providers(device)
        self.session = ort.InferenceSession(str(model_path), providers=providers)
        self.active_providers = self.session.get_providers()
        self.input_h = 640
        self.input_w = 640

    def detect(
        self,
        frame: np.ndarray,
        *,
        person_conf: float = 0.30,
        ball_conf: float = 0.22,
        nms_iou: float = 0.54,
        scale_to_orig: float = 1.0,
    ) -> list[Detection]:
        h_f, w_f = frame.shape[:2]
        resized = cv2.resize(frame, (self.input_w, self.input_h), interpolation=cv2.INTER_LINEAR)
        rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB).astype(np.float32) * (1.0 / 255.0)
        blob = np.ascontiguousarray(rgb.transpose(2, 0, 1)[None, ...], dtype=np.float32)
        orig_sizes = np.array([[w_f, h_f]], dtype=np.int64)

        labels, boxes, scores = self.session.run(
            None,
            {"images": blob, "orig_target_sizes": orig_sizes},
        )
        raw_items: list[tuple[int, float, tuple[float, float, float, float]]] = []
        min_thresh = min(person_conf, ball_conf, 0.22)
        for lbl, box, sc in zip(labels[0], boxes[0], scores[0]):
            s = float(sc)
            if s < min_thresh:
                continue
            cls_0 = int(lbl) - 1  # DEIM Roboflow export uses 1-indexed category IDs (1..10)
            if 0 <= cls_0 <= 9:
                raw_items.append((cls_0, s, (float(box[0]), float(box[1]), float(box[2]), float(box[3]))))

        return _merge_basketball_10class(
            raw_items,
            h_f,
            w_f,
            person_conf=person_conf,
            ball_conf=ball_conf,
            nms_iou=nms_iou,
            scale_to_orig=scale_to_orig,
        )


class YoloxOnnxDetector:
    """YOLOX ONNX detector (Apache-2.0) supporting BOTH 10-class basketball (`ortizeg/basketball-yolox-s-800`)
    and 80-class COCO (`Megvii yolox_s.onnx`) automatically via output channel inspection.
    """

    def __init__(self, model_path: Path, device: str = "auto") -> None:
        import onnxruntime as ort

        self.model_path = model_path
        providers = _select_ort_providers(device)
        self.session = ort.InferenceSession(str(model_path), providers=providers)
        inp = self.session.get_inputs()[0]
        out = self.session.get_outputs()[0]
        self.input_name = inp.name
        shape = inp.shape
        self.input_h = int(shape[2]) if isinstance(shape[2], int) else 640
        self.input_w = int(shape[3]) if isinstance(shape[3], int) else 640
        out_dim = out.shape[-1] if len(out.shape) >= 3 and isinstance(out.shape[-1], int) else 85
        self.num_classes = max(1, out_dim - 5)
        self.is_basketball_10class = self.num_classes == 10
        self.active_providers = self.session.get_providers()
        self._grids, self._expanded_strides = self._build_grids((self.input_h, self.input_w))

    @staticmethod
    def _build_grids(img_size: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
        strides = [8, 16, 32]
        grids = []
        expanded = []
        for s in strides:
            hs, ws = img_size[0] // s, img_size[1] // s
            xv, yv = np.meshgrid(np.arange(ws), np.arange(hs))
            grid = np.stack((xv, yv), axis=2).reshape(1, -1, 2)
            grids.append(grid)
            expanded.append(np.full((*grid.shape[:2], 1), s, dtype=np.float32))
        return np.concatenate(grids, axis=1).astype(np.float32), np.concatenate(expanded, axis=1).astype(np.float32)

    def _preprocess(self, frame: np.ndarray) -> tuple[np.ndarray, float]:
        h, w = frame.shape[:2]
        r = min(self.input_h / float(h), self.input_w / float(w))
        nh, nw = int(round(h * r)), int(round(w * r))
        resized = cv2.resize(frame, (nw, nh), interpolation=cv2.INTER_LINEAR)
        padded = np.full((self.input_h, self.input_w, 3), 114, dtype=np.uint8)
        padded[:nh, :nw] = resized
        # YOLOX ONNX expects BGR float32 in [0, 255], top-left letterbox, NCHW
        blob = np.ascontiguousarray(padded.transpose(2, 0, 1)[None, ...], dtype=np.float32)
        return blob, r

    def detect(
        self,
        frame: np.ndarray,
        *,
        person_conf: float = 0.25,
        ball_conf: float = 0.20,
        nms_iou: float = 0.56,
        scale_to_orig: float = 1.0,
    ) -> list[Detection]:
        blob, ratio = self._preprocess(frame)
        outputs = self.session.run(None, {self.input_name: blob})[0]
        preds = outputs[0].copy()

        # Decode raw grid offsets if graph did not already decode them (Megvii 0.1.1rc0 vs ortizeg decoded export)
        if preds.shape[0] == self._grids.shape[1] and float(np.max(np.abs(preds[:, :2]))) < 20.0:
            preds[:, :2] = (preds[:, :2] + self._grids[0]) * self._expanded_strides[0]
            preds[:, 2:4] = np.exp(preds[:, 2:4]) * self._expanded_strides[0]

        boxes_cxcywh = preds[:, :4]
        obj_conf = preds[:, 4:5]
        cls_scores = preds[:, 5:] * obj_conf
        h_f, w_f = frame.shape[:2]

        if self.is_basketball_10class:
            best_cls = np.argmax(cls_scores, axis=1)
            best_sc = cls_scores[np.arange(len(cls_scores)), best_cls]
            min_thresh = min(person_conf, ball_conf, 0.20)
            mask = best_sc >= min_thresh
            raw_items: list[tuple[int, float, tuple[float, float, float, float]]] = []
            for idx in np.where(mask)[0]:
                cx, cy, bw, bh = boxes_cxcywh[idx] / ratio
                raw_items.append(
                    (
                        int(best_cls[idx]),
                        float(best_sc[idx]),
                        (float(cx - bw / 2.0), float(cy - bh / 2.0), float(cx + bw / 2.0), float(cy + bh / 2.0)),
                    )
                )
            return _merge_basketball_10class(
                raw_items,
                h_f,
                w_f,
                person_conf=person_conf,
                ball_conf=ball_conf,
                nms_iou=nms_iou,
                scale_to_orig=scale_to_orig,
            )

        # Legacy 80-class COCO YOLOX fallback
        detections: list[Detection] = []
        for cls_id, thresh, label in (
            (COCO_PERSON_ID, person_conf, "person"),
            (COCO_SPORTS_BALL_ID, ball_conf, "basketball"),
        ):
            scores = cls_scores[:, cls_id]
            mask = scores >= thresh
            if not np.any(mask):
                continue
            b = boxes_cxcywh[mask]
            s = scores[mask]
            xyxy = np.empty_like(b)
            xyxy[:, 0] = (b[:, 0] - b[:, 2] / 2.0) / ratio
            xyxy[:, 1] = (b[:, 1] - b[:, 3] / 2.0) / ratio
            xyxy[:, 2] = (b[:, 0] + b[:, 2] / 2.0) / ratio
            xyxy[:, 3] = (b[:, 1] + b[:, 3] / 2.0) / ratio
            keep = _nms(xyxy, s, nms_iou)
            for k in keep:
                x1 = max(0.0, min(float(w_f), float(xyxy[k, 0]))) * scale_to_orig
                y1 = max(0.0, min(float(h_f), float(xyxy[k, 1]))) * scale_to_orig
                x2 = max(0.0, min(float(w_f), float(xyxy[k, 2]))) * scale_to_orig
                y2 = max(0.0, min(float(h_f), float(xyxy[k, 3]))) * scale_to_orig
                if x2 - x1 < 4 or y2 - y1 < 4:
                    continue
                detections.append(
                    Detection(
                        bbox=(round(x1, 2), round(y1, 2), round(x2, 2), round(y2, 2)),
                        score=round(float(s[k]), 4),
                        class_id=cls_id,
                        label=label,
                    )
                )
        return detections


class OpenCVFallbackDetector:
    """Zero-weight Apache-2.0 OpenCV fallback detector (HOG people + orange ball blob + motion contours).

    Used automatically only if ONNX/TorchVision weights are unavailable.
    """

    def __init__(self) -> None:
        self.hog = cv2.HOGDescriptor()
        self.hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
        self.bg_sub = cv2.createBackgroundSubtractorMOG2(history=120, varThreshold=32, detectShadows=False)

    def detect(
        self,
        frame: np.ndarray,
        *,
        person_conf: float = 0.25,
        ball_conf: float = 0.25,
        nms_iou: float = 0.45,
        scale_to_orig: float = 1.0,
    ) -> list[Detection]:
        h_f, w_f = frame.shape[:2]
        detections: list[Detection] = []

        rects, weights = self.hog.detectMultiScale(frame, winStride=(8, 8), padding=(4, 4), scale=1.06)
        boxes = []
        scores = []
        for (x, y, w, h), wt in zip(rects, weights):
            conf = float(1.0 / (1.0 + np.exp(-float(wt))))
            if conf >= person_conf and h > w * 1.1:
                boxes.append([x, y, x + w, y + h])
                scores.append(conf)

        fg = self.bg_sub.apply(frame)
        fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        fg = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, np.ones((7, 13), np.uint8))
        contours, _ = cv2.findContours(fg, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        min_area = (h_f * w_f) * 0.0008
        max_area = (h_f * w_f) * 0.08
        for c in contours:
            area = cv2.contourArea(c)
            if area < min_area or area > max_area:
                continue
            x, y, w, h = cv2.boundingRect(c)
            aspect = h / max(1.0, float(w))
            if 1.1 <= aspect <= 4.2 and h >= h_f * 0.06:
                boxes.append([x, y, x + w, y + h])
                scores.append(0.42)

        if boxes:
            b_arr = np.asarray(boxes, dtype=np.float32)
            s_arr = np.asarray(scores, dtype=np.float32)
            for idx in _nms(b_arr, s_arr, nms_iou):
                x1, y1, x2, y2 = b_arr[idx] * scale_to_orig
                detections.append(
                    Detection(
                        bbox=(round(float(x1), 2), round(float(y1), 2), round(float(x2), 2), round(float(y2), 2)),
                        score=round(float(s_arr[idx]), 4),
                        class_id=COCO_PERSON_ID,
                        label="person",
                    )
                )

        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        ball_mask = cv2.inRange(hsv, np.array([5, 120, 90]), np.array([22, 255, 255]))
        ball_mask = cv2.morphologyEx(ball_mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        b_cnts, _ = cv2.findContours(ball_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for c in b_cnts:
            area = cv2.contourArea(c)
            if area < 28 or area > (h_f * w_f) * 0.008:
                continue
            peri = cv2.arcLength(c, True)
            if peri <= 0:
                continue
            circ = 4.0 * np.pi * area / (peri * peri)
            if circ >= 0.62:
                x, y, w, h = cv2.boundingRect(c)
                if 0.65 <= (w / max(1.0, float(h))) <= 1.45:
                    detections.append(
                        Detection(
                            bbox=(
                                round(x * scale_to_orig, 2),
                                round(y * scale_to_orig, 2),
                                round((x + w) * scale_to_orig, 2),
                                round((y + h) * scale_to_orig, 2),
                            ),
                            score=round(min(0.85, float(circ) * 0.75), 4),
                            class_id=COCO_SPORTS_BALL_ID,
                            label="basketball",
                        )
                    )
        return detections


class DetectorService:
    """Unified commercial-safe detector wrapper exposing active model metadata, classes & license."""

    def __init__(self, mode: str = "balanced") -> None:
        settings = get_settings()
        self.backend_name = "opencv_motion"
        self.model_name = "OpenCV-HOG-MOG2"
        self.model_version = "opencv-4.11"
        self.license_name = "Apache-2.0"
        self.weights_path: Path | None = None
        self.has_native_basketball_classes = False
        self._impl: Any = None

        prefer_fast_yolox = (mode or "balanced").lower() == "fast" or settings.cv_detector_backend == "basketball_yolox_onnx"
        candidates: list[str] = []
        if settings.cv_detector_backend == "yolox_onnx":
            candidates = ["yolox_coco", "basketball_deim", "basketball_yolox"]
        elif prefer_fast_yolox:
            candidates = ["basketball_yolox", "basketball_deim", "yolox_coco"]
        else:
            candidates = ["basketball_deim", "basketball_yolox", "yolox_coco"]

        for cand in candidates:
            if cand == "basketball_deim" and settings.deim_basketball_model_path.exists():
                try:
                    self._impl = DeimBasketballOnnxDetector(settings.deim_basketball_model_path, device=settings.cv_device)
                    self.backend_name = "basketball_deim_onnx"
                    self.model_name = "DEIM-D-FINE-M-Basketball-640"
                    self.model_version = "ortizeg-deim-m-640-onnx"
                    self.license_name = "Apache-2.0 (DEIM/ortizeg) / CC BY 4.0 (Roboflow basketball-player-detection-3) / MIT (ONNX Runtime)"
                    self.weights_path = settings.deim_basketball_model_path
                    self.has_native_basketball_classes = True
                    break
                except Exception:
                    self._impl = None
            elif cand == "basketball_yolox" and settings.yolox_basketball_model_path.exists():
                try:
                    self._impl = YoloxOnnxDetector(settings.yolox_basketball_model_path, device=settings.cv_device)
                    self.backend_name = "basketball_yolox_onnx"
                    self.model_name = "YOLOX-S-Basketball-800"
                    self.model_version = "ortizeg-yolox-s-800-onnx"
                    self.license_name = "Apache-2.0 (YOLOX/ortizeg) / CC BY 4.0 (Roboflow basketball-player-detection-3) / MIT (ONNX Runtime)"
                    self.weights_path = settings.yolox_basketball_model_path
                    self.has_native_basketball_classes = True
                    break
                except Exception:
                    self._impl = None
            elif cand == "yolox_coco" and settings.yolox_model_path.exists():
                try:
                    self._impl = YoloxOnnxDetector(settings.yolox_model_path, device=settings.cv_device)
                    self.backend_name = "yolox_onnx"
                    self.model_name = f"Megvii-{settings.yolox_model_variant}"
                    self.model_version = "0.1.1rc0-onnx"
                    self.license_name = "Apache-2.0 (Megvii YOLOX) / MIT (ONNX Runtime)"
                    self.weights_path = settings.yolox_model_path
                    self.has_native_basketball_classes = False
                    break
                except Exception:
                    self._impl = None

        if self._impl is None:
            self._impl = OpenCVFallbackDetector()

    def detect(
        self,
        frame: np.ndarray,
        *,
        person_conf: float | None = None,
        ball_conf: float | None = None,
        scale_to_orig: float = 1.0,
    ) -> list[Detection]:
        if self.has_native_basketball_classes:
            # Feed ByteTrack Stage-2 occluded low-conf detections [0.20, 0.42) so partially occluded
            # players stay connected (ByteTrack only spawns NEW tracks above high_conf=0.42!).
            p_conf = 0.20 if person_conf is None else person_conf
            b_conf = 0.22 if ball_conf is None else ball_conf
        else:
            p_conf = 0.16 if person_conf is None else person_conf
            b_conf = 0.18 if ball_conf is None else ball_conf
        return self._impl.detect(
            frame,
            person_conf=p_conf,
            ball_conf=b_conf,
            scale_to_orig=scale_to_orig,
        )


_DETECTOR_CACHE: dict[str, DetectorService] = {}


def get_detector(mode: str = "balanced") -> DetectorService:
    key = "fast" if (mode or "balanced").lower() == "fast" else "default"
    if key not in _DETECTOR_CACHE:
        _DETECTOR_CACHE[key] = DetectorService(mode=mode)
    return _DETECTOR_CACHE[key]
