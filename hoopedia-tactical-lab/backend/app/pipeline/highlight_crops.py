"""Lazy, per-possession detector cache for small objects in broadcast highlights."""
from __future__ import annotations

from dataclasses import replace

from app.pipeline.detector import Detection, DetectorService, _box_iou_pair


class HighlightCrops:
    """Share two overlapping views between player and ball recovery, in source pixels."""

    def __init__(self, frames, detector: DetectorService):
        self.frames = {t: (image, scale) for t, _, image, scale in frames}
        self.detector = detector
        self.cache: dict[tuple[float, int], list[Detection]] = {}

    def _detect(self, t: float, x: int) -> list[Detection]:
        image, scale = self.frames[t]
        h, w = image.shape[:2]
        boxes = []
        for d in self.detector.detect(image[:, x:x + h], scale_to_orig=scale, ball_conf=.45):
            if d.label not in ("person", "basketball"):
                continue
            left, top, right, bottom = d.bbox
            if (x > 0 and left < 3 * scale) or (x + h < w and right >= (h - 3) * scale):
                continue  # cut off by the crop seam
            boxes.append(replace(d, bbox=(left + x * scale, top, right + x * scale, bottom)))
        return boxes

    def detections(self, t: float, label: str, centers=()) -> list[Detection]:
        image, scale = self.frames[t]
        h, w = image.shape[:2]
        if not 1.25 * h <= w <= 1.95 * h or h < 160:
            return []
        offsets = {0 if cx < w * scale / 2 else w - h for cx in centers} or {0, w - h}
        boxes = []
        for x in sorted(offsets):
            if (t, x) not in self.cache:
                self.cache[t, x] = self._detect(t, x)
            boxes.extend(d for d in self.cache[t, x] if d.label == label)
        # The same ball seen on both sides of the seam is one observation.
        result = []
        for d in sorted(boxes, key=lambda q: -q.score):
            if all(_box_iou_pair(d.bbox, q.bbox) < .60 for q in result):
                result.append(d)
        return result
