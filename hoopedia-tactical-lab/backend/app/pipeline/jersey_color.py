"""Tell the two teams apart by jersey color, from the pixels in the middle of the chest.

The most common color of a player's box is often the floor, the painted key or the crowd behind.
Here each pixel votes for the team color it is close to, and pixels close to neither (skin, floor,
key, numbers) do not vote. The colors of both teams and of the floor are learned from the clip,
because arena light moves them far from the official ones: a white jersey can look nearly as tan
as the floor.
"""
from __future__ import annotations

import cv2
import numpy as np

LIGHTNESS_WEIGHT = 0.45  # shadows change lightness much more than hue
MAX_DISTANCE = 34.0      # a pixel farther than this from both team colors does not vote
MIN_SHARE = 0.14         # share of the chest pixels that must vote for the winning team
MIN_RATIO = 1.8          # and how many times more votes it needs than the other team
MIN_COLOR_GAP = 45.0     # closer team colors than this cannot be told apart this way
MIN_FLOOR_GAP = 14.0
FIT_REACH = (1.2, 0.8, 0.7)  # wide first: the official color can be far from the filmed one


def _hex_to_lab(color: str | None) -> np.ndarray | None:
    s = (color or "").strip().lstrip("#")
    try:
        rgb = [int(s[i:i + 2], 16) for i in (0, 2, 4)] if len(s) == 6 else None
    except ValueError:
        rgb = None
    if rgb is None:
        return None
    return cv2.cvtColor(np.uint8([[rgb[::-1]]]), cv2.COLOR_BGR2LAB)[0, 0].astype(np.float32)


def _distance(px: np.ndarray, center: np.ndarray) -> np.ndarray:
    d = px - center
    return np.sqrt((LIGHTNESS_WEIGHT * d[:, 0]) ** 2 + d[:, 1] ** 2 + d[:, 2] ** 2)


def _box_pixels(frame: np.ndarray, bbox: tuple[float, float, float, float], scale_to_orig: float,
                across: tuple[float, float], down: tuple[float, float]) -> np.ndarray:
    """LAB pixels of a part of the box, as an (n, 3) array that may be empty."""
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = (v / scale_to_orig for v in bbox)
    bw, bh = x2 - x1, y2 - y1
    rows = slice(max(0, int(y1 + down[0] * bh)), max(0, min(h, int(y1 + down[1] * bh))))
    cols = slice(max(0, int(x1 + across[0] * bw)), max(0, min(w, int(x1 + across[1] * bw))))
    return lab_pixels(frame[rows, cols])


def lab_pixels(crop: np.ndarray) -> np.ndarray:
    if crop.size == 0:
        return np.empty((0, 3), np.float32)
    return cv2.cvtColor(crop, cv2.COLOR_BGR2LAB).reshape(-1, 3).astype(np.float32)


def chest_pixels(frame: np.ndarray, bbox: tuple[float, float, float, float], scale_to_orig: float = 1.0) -> np.ndarray:
    return _box_pixels(frame, bbox, scale_to_orig, (0.27, 0.73), (0.18, 0.50))


def ground_pixels(frame: np.ndarray, bbox: tuple[float, float, float, float], scale_to_orig: float = 1.0) -> np.ndarray:
    """What the player stands on: a strip just below the feet. Empty near the bottom, where the crowd starts."""
    if bbox[3] / scale_to_orig > 0.78 * frame.shape[0]:
        return np.empty((0, 3), np.float32)
    return _box_pixels(frame, bbox, scale_to_orig, (0.0, 1.0), (1.02, 1.12))


def _thin(boxes: list[np.ndarray], each: int) -> np.ndarray:
    kept = [b[:: max(1, len(b) // each)] for b in boxes if len(b) >= 12]
    return np.vstack(kept) if kept else np.empty((0, 3), np.float32)


class JerseyColorModel:
    def __init__(self, first: np.ndarray, second: np.ndarray, floor: np.ndarray | None = None) -> None:
        self.centers = (first, second)
        floor = np.empty((0, 3), np.float32) if floor is None else floor
        # A floor painted in a team color must not take that team's votes away
        self.floor = [f for f in floor if min(float(_distance(f[None], c)[0]) for c in self.centers) > MIN_FLOOR_GAP]

    @classmethod
    def fit(cls, first_hex: str | None, second_hex: str | None, chests: list[np.ndarray],
            grounds: list[np.ndarray]) -> "JerseyColorModel | None":
        """Start from the official colors and move them to what the clip shows.

        None when a color is missing, when the two are too similar, or when the clip does not show both.
        """
        first, second = _hex_to_lab(first_hex), _hex_to_lab(second_hex)
        px, ground = _thin(chests, 200), _thin(grounds, 60)
        if first is None or second is None or len(px) < 500:
            return None
        floor = None
        if len(ground) >= 200:
            stop = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.5)
            cv2.setRNGSeed(0)
            _, labels, found = cv2.kmeans(ground, 4, None, stop, 3, cv2.KMEANS_PP_CENTERS)
            floor = found[np.bincount(labels.ravel(), minlength=4) >= 0.08 * len(ground)]
        model = cls(first, second, floor)
        for reach in FIT_REACH:
            if float(_distance(model.centers[0][None], model.centers[1])[0]) < MIN_COLOR_GAP:
                return None
            votes = model._votes(px, MAX_DISTANCE * reach)
            if min(np.count_nonzero(votes == 0), np.count_nonzero(votes == 1)) < 0.03 * len(px):
                return None
            model = cls(np.median(px[votes == 0], axis=0), np.median(px[votes == 1], axis=0), floor)
        return model

    def _votes(self, px: np.ndarray, reach: float = MAX_DISTANCE) -> np.ndarray:
        """0 or 1 for each pixel near a team color, -1 for the rest."""
        d = np.stack([_distance(px, c) for c in (*self.centers, *self.floor)])
        nearest = d.argmin(axis=0)
        return np.where((nearest <= 1) & (d.min(axis=0) < reach), nearest, -1)

    def vote(self, chest: np.ndarray) -> int | None:
        """0 or 1 for the team this chest belongs to, or None when it is not clear."""
        if len(chest) < 12:
            return None
        votes = self._votes(chest)
        n0, n1 = np.count_nonzero(votes == 0) / len(chest), np.count_nonzero(votes == 1) / len(chest)
        if max(n0, n1) < MIN_SHARE or max(n0, n1) < MIN_RATIO * min(n0, n1):
            return None
        return 0 if n0 > n1 else 1
