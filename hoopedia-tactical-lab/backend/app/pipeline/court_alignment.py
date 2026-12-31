"""Fits the broadcast camera to the painted lines that are visible on the floor.

The painted key alone fixes four points close together, so a few pixels of error at its corners put the
near sideline ten feet off. The main broadcast camera stands still and only pans, tilts and zooms. One
camera position for the whole possession and three numbers per frame therefore describe every view, and
all visible lines (three-point arc, sidelines, baseline, key, circles) can be used to find them.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import cv2
import numpy as np
from scipy.optimize import least_squares
from threadpoolctl import threadpool_limits

from app.pipeline.court_calibration import COURT_SPECS
from app.pipeline.detector import Detection

DIRECTIONS = 8             # edges are matched only to court lines that run the same way
RIM_HEIGHT_FT = 10.0
HUD_TOP = 0.875            # the scorebug starts below this part of the frame
MIN_FIT = 0.35             # below this the lines do not support the camera
CAMERA_PRIOR = (65.0, 32.0)                         # ft beyond the near sideline, ft above the floor
CAMERA_PRIOR_SPREAD = np.array([8.0, 35.0, 14.0])   # along the court, away from it, height
MIN_ROUGH_FIT = 0.2         # a given calibration that fits less than this is not even roughly right
MAX_BRIDGE_S = 1.0
FIT_FRAMES = 8
# Typical size of a change, for the solver: camera position (ft), roll, then the three pose numbers
CAMERA_SCALE = np.array([8.0, 25.0, 8.0, 0.01])
POSE_SCALE = np.array([3.0, 6.0, 1.0])


@dataclass
class _Frame:
    ts: float
    img: np.ndarray
    people: np.ndarray          # 255 where a person stands
    rim: np.ndarray | None      # rim center in pixels
    edge_dist: np.ndarray | None = None  # one distance map per direction: how far is the next edge that runs this way
    pose: np.ndarray | None = None  # court x and y at the center of the picture, and pixels per foot there
    fit: float = 0.0


@dataclass
class _Court:
    points: np.ndarray
    along: np.ndarray           # direction of the line at each point
    length: float
    width: float
    hoop: float
    key: np.ndarray             # corners of the left key


def _court(standard: str) -> _Court:
    s = COURT_SPECS.get(standard.upper(), COURT_SPECS["NBA"])
    length, width, mid = s["length"], s["width"], s["width"] / 2.0
    pts: list[np.ndarray] = []
    dirs: list[np.ndarray] = []

    def line(a: tuple[float, float], b: tuple[float, float], step: float = 1.0) -> None:
        p, q = np.array(a, float), np.array(b, float)
        n = int(np.linalg.norm(q - p) / step) + 2
        pts.append(p + (q - p) * np.linspace(0, 1, n)[:, None])
        dirs.append(np.tile((q - p) / np.linalg.norm(q - p), (n, 1)))

    def arc(cx: float, r: float, a0: float, a1: float, step: float) -> None:
        a = np.linspace(a0, a1, int(abs(a1 - a0) * r / step) + 2)
        pts.append(np.c_[cx + r * np.cos(a), mid + r * np.sin(a)])
        dirs.append(np.c_[-np.sin(a), np.cos(a)])

    top, bot = mid - s["paint_width"] / 2.0, mid + s["paint_width"] / 2.0
    line((0, 0), (length, 0))
    line((0, width), (length, width))
    line((length / 2.0, 0), (length / 2.0, width))
    arc(length / 2.0, s["center_circle_radius"], 0, 2 * np.pi, 1.0)
    spread = np.arcsin(min(0.999, (mid - s["corner_three_y"]) / s["three_arc_radius"]))
    for end, sign, turn in ((0.0, 1.0, 0.0), (length, -1.0, np.pi)):
        line((end, 0), (end, width))
        free_throw, hoop = end + sign * s["paint_length"], end + sign * s["hoop_offset"]
        for y in (top, bot):
            line((end, y), (free_throw, y), 0.5)
        line((free_throw, top), (free_throw, bot), 0.5)
        for y in (s["corner_three_y"], width - s["corner_three_y"]):
            line((end, y), (end + sign * s["corner_three_x"], y))
        arc(hoop, s["three_arc_radius"], turn - spread, turn + spread, 1.0)
        arc(free_throw, s["center_circle_radius"], 0, 2 * np.pi, 0.7)
        arc(hoop, 4.0, turn - np.pi / 2, turn + np.pi / 2, 0.5)
    key = np.array([[0, top], [s["paint_length"], top], [s["paint_length"], bot], [0, bot]], float)
    return _Court(np.vstack(pts), np.vstack(dirs), length, width, s["hoop_offset"], key)


def _project(M: np.ndarray, pts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    q = pts @ M[:, :2].T + M[:, 2]
    return q[:, :2] / q[:, 2:], q[:, 2]


def _camera(position: np.ndarray, roll: float, pose: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """3x4 matrix from (court x, court y, height) to pixels."""
    ahead = np.array([pose[0], pose[1], 0.0]) - position
    distance = float(np.linalg.norm(ahead))
    ahead = ahead / distance
    right = np.array([-ahead[1], ahead[0], 0.0]) / np.hypot(ahead[0], ahead[1])
    down = np.cross(right, ahead)  # court x, court y and height are a left-handed system
    R = np.stack([np.cos(roll) * right + np.sin(roll) * down, np.cos(roll) * down - np.sin(roll) * right, ahead])
    focal, (w, h) = pose[2] * distance, size
    K = np.array([[focal, 0, w / 2.0], [0, focal, h / 2.0], [0, 0, 1.0]])
    return K @ np.c_[R, -R @ position]


class CourtAligner:
    def __init__(self, size: tuple[int, int], court_standard: str = "NBA") -> None:
        self.size = size
        self.court = _court(court_standard)
        self.position = np.zeros(3)
        self.roll = 0.0
        self.colors: list[np.ndarray] = []

    # ---- what the frame shows -------------------------------------------------------------------
    def _side(self, court_to_px: np.ndarray) -> str:
        """The end of the court that is in view."""
        c = self.court
        px, _ = _project(court_to_px, np.array([[9.5, c.width / 2], [c.length - 9.5, c.width / 2]]))
        off = np.abs(px[:, 0] - self.size[0] / 2)
        return "left" if off[0] <= off[1] else "right"

    def _mirror(self, pts: np.ndarray, side: str) -> np.ndarray:
        return pts if side == "left" else pts * [-1, 1] + [self.court.length, 0]

    def frame(self, ts: float, img: np.ndarray, dets: list[Detection], scale_to_orig: float) -> _Frame:
        people = np.zeros(self.size[::-1], np.uint8)
        for d in dets:
            if d.label in ("person", "referee"):
                x1, y1, x2, y2 = (v / scale_to_orig for v in d.bbox)
                cv2.rectangle(people, (int(x1 - 3), int(y1)), (int(x2 + 3), int(y2 + 4)), 255, -1)
        rims = [d for d in dets if d.label == "rim" and d.score >= 0.4]
        rim = np.array(max(rims, key=lambda d: d.score).center) / scale_to_orig if rims else None
        return _Frame(ts, img, people, rim)

    def _floor_colors(self, f: _Frame, lab: np.ndarray, court_to_px: np.ndarray) -> list[np.ndarray]:
        """LAB color of the wood beside the key, and of the key. Fewer when they are not in view."""
        (w, h), side, found = self.size, self._side(court_to_px), []
        for rows in ((*range(6, 15), *range(36, 44)), range(18, 33)):
            spots = np.array([(x, y) for x in range(2, 28 if not found else 18) for y in rows], float)
            uv, _ = _project(court_to_px, self._mirror(spots, side))
            uv = uv[(uv[:, 0] >= 0) & (uv[:, 0] < w) & (uv[:, 1] >= 0) & (uv[:, 1] < h * HUD_TOP)].astype(int)
            uv = uv[f.people[uv[:, 1], uv[:, 0]] == 0]
            if len(uv) < 25:
                break
            found.append(np.median(lab[uv[:, 1], uv[:, 0]], axis=0))
        return found

    def read_lines(self, f: _Frame, court_to_px: np.ndarray | None) -> bool:
        """Finds the edges on the floor. The map only has to be good enough to sample the floor's colors,
        which change during a clip when the wood mirrors the arena's screens."""
        w, h = self.size
        hud = int(h * HUD_TOP)
        lab = cv2.cvtColor(f.img, cv2.COLOR_BGR2LAB)
        if court_to_px is not None:
            self.colors = self._floor_colors(f, lab, court_to_px) or self.colors
        else:
            hsv = cv2.cvtColor(f.img[:hud], cv2.COLOR_BGR2HSV)
            wood = cv2.inRange(hsv, np.array([8, 20, 70]), np.array([35, 205, 255])) > 0
            wood[: h // 3] = False
            self.colors = [np.median(lab[:hud][wood], axis=0)] if np.count_nonzero(wood) > 0.05 * w * h else []
        if not self.colors:
            return False
        floor = np.zeros((h, w), np.uint8)
        for color, light, tint in zip(self.colors, (48.0, 40.0), (11.0, 13.0)):
            low, high = color - [light, tint, tint], color + [light, tint, tint]
            floor |= cv2.inRange(lab, np.clip(low, 0, 255), np.clip(high, 0, 255))
        floor[hud:] = 0
        floor = cv2.morphologyEx(floor, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        floor = cv2.morphologyEx(floor, cv2.MORPH_CLOSE, np.ones((13, 13), np.uint8))
        n, labels, stats, _ = cv2.connectedComponentsWithStats(floor)
        if n < 2 or stats[1:, cv2.CC_STAT_AREA].max() < 0.08 * w * h:
            return False
        floor = labels == 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        # Paint between two pieces of wood belongs to the floor whatever its color is
        floor = (np.maximum.accumulate(floor) & np.maximum.accumulate(floor[::-1])[::-1]).astype(np.uint8)
        floor = cv2.dilate(floor, np.ones((9, 9), np.uint8))

        # Edges in brightness or color, whichever is stronger, sorted by the direction they run in
        soft = cv2.GaussianBlur(lab, (3, 3), 0).astype(np.float32) * np.array([1, 2, 2], np.float32)
        gx, gy = cv2.Sobel(soft, cv2.CV_32F, 1, 0), cv2.Sobel(soft, cv2.CV_32F, 0, 1)
        best = np.hypot(gx, gy).argmax(-1)[..., None]
        gx, gy = np.take_along_axis(gx, best, -1)[..., 0], np.take_along_axis(gy, best, -1)[..., 0]
        edges = cv2.Canny(gx.astype(np.int16), gy.astype(np.int16), 60, 140, L2gradient=True) > 0
        edges &= (floor > 0) & (f.people == 0)
        edges[hud:] = False
        runs = (np.arctan2(gy, gx) + np.pi / 2) % np.pi
        maps = []
        for k in range(DIRECTIONS):
            off = np.abs((runs - (k + 0.5) * np.pi / DIRECTIONS + np.pi / 2) % np.pi - np.pi / 2)
            maps.append(cv2.distanceTransform((~(edges & (off < np.pi / DIRECTIONS))).astype(np.uint8), cv2.DIST_L2, 3))
        f.edge_dist = np.stack(maps)
        return True

    # ---- how well a camera explains it ----------------------------------------------------------
    def _line_errors(self, frame: _Frame, court_to_px: np.ndarray, reach: float) -> np.ndarray:
        """For each court line point 0 (on an edge) to 1 (none within `reach` px); -1 where it is not in view."""
        c, (w, h) = self.court, self.size
        uv, z = _project(court_to_px, c.points)
        nxt, _ = _project(court_to_px, c.points + 0.25 * c.along)
        out = np.full(len(uv), -1.0)
        seen = np.flatnonzero((z > 0) & (uv[:, 0] > 1) & (uv[:, 0] < w - 2) & (uv[:, 1] > 1) & (uv[:, 1] < h * HUD_TOP - 2))
        x, y, d = uv[seen, 0], uv[seen, 1], nxt[seen] - uv[seen]
        k = np.minimum((np.arctan2(d[:, 1], d[:, 0]) % np.pi / np.pi * DIRECTIONS).astype(int), DIRECTIONS - 1)
        xi, yi = x.astype(int), y.astype(int)
        fx, fy, m = x - xi, y - yi, frame.edge_dist
        dist = (m[k, yi, xi] * (1 - fx) * (1 - fy) + m[k, yi, xi + 1] * fx * (1 - fy)
                + m[k, yi + 1, xi] * (1 - fx) * fy + m[k, yi + 1, xi + 1] * fx * fy)
        out[seen] = np.where(frame.people[yi, xi] == 0, np.minimum(dist, reach) / reach, -1.0)
        return out

    def fit_of(self, frame: _Frame, court_to_px: np.ndarray, reach: float = 5.0) -> float:
        """0 to 1: how much of the court lines in view lies on an edge."""
        e = self._line_errors(frame, court_to_px, reach)
        e = e[e >= 0]
        return float(1 - e.mean()) if len(e) >= 60 else 0.0

    def homography(self, pose: np.ndarray) -> np.ndarray:
        """Court to pixels for one frame."""
        return _camera(self.position, self.roll, pose, self.size)[:, [0, 1, 3]]

    def _rim_error(self, P: np.ndarray, frame: _Frame) -> np.ndarray:
        if frame.rim is None:
            return np.zeros(2)
        c = self.court
        rims = np.array([[x, c.width / 2, RIM_HEIGHT_FT, 1.0] for x in (c.hoop, c.length - c.hoop)]) @ P.T
        err = rims[:, :2] / rims[:, 2:] - frame.rim
        return np.clip(err[np.abs(err).sum(1).argmin()] / 3.0, -8, 8)

    # ---- finding the camera ---------------------------------------------------------------------
    def _view_errors(self, frame: _Frame, pose: np.ndarray, reach: float) -> np.ndarray:
        P = _camera(self.position, self.roll, pose, self.size)
        return np.r_[np.maximum(self._line_errors(frame, P[:, [0, 1, 3]], reach), 0), self._rim_error(P, frame)]

    def _solve_pose(self, frame: _Frame, pose: np.ndarray, reaches: tuple[float, ...]) -> None:
        for reach in reaches:
            def errors(p: np.ndarray) -> np.ndarray:
                return self._view_errors(frame, p, reach)

            def slopes(p: np.ndarray) -> np.ndarray:
                base = errors(p)
                return np.stack([(errors(p + d) - base) / d.max() for d in np.diag(0.02 * POSE_SCALE)], axis=1)

            pose = least_squares(errors, pose, jac=slopes, x_scale=POSE_SCALE, max_nfev=12).x
        frame.pose, frame.fit = pose, self.fit_of(frame, self.homography(pose))

    def _solve_camera(self, frames: list[_Frame], view_errors: Callable[[int, np.ndarray], np.ndarray]) -> None:
        """One position and roll for all `frames`, together with the pose of each."""
        c = self.court
        prior = np.array([c.length / 2, c.width + CAMERA_PRIOR[0], CAMERA_PRIOR[1]])

        def errors(v: np.ndarray) -> list[np.ndarray]:
            self.position, self.roll = v[:3], float(v[3])
            return [np.r_[(v[:3] - prior) / CAMERA_PRIOR_SPREAD, v[3] / 0.01],
                    *(view_errors(i, p) for i, p in enumerate(v[4:].reshape(-1, 3)))]

        def slopes(v: np.ndarray) -> np.ndarray:
            base = errors(v)
            rows = np.cumsum([0, *(len(e) for e in base)])
            out = np.zeros((rows[-1], len(v)))
            for k, step in enumerate(0.02 * CAMERA_SCALE):
                moved = v.copy()
                moved[k] += step
                out[:, k] = np.concatenate([a - b for a, b in zip(errors(moved), base)]) / step
            # A pose only matters in its own frame, so one step moves the same number in all of them
            for k, step in enumerate(0.02 * POSE_SCALE):
                moved = v.copy()
                moved[4 + k:: 3] += step
                for i, (a, b) in enumerate(zip(errors(moved)[1:], base[1:])):
                    out[rows[i + 1]: rows[i + 2], 4 + 3 * i + k] = (a - b) / step
            return out

        v = least_squares(
            lambda v: np.concatenate(errors(v)), np.r_[self.position, self.roll, np.concatenate([f.pose for f in frames])],
            jac=slopes, x_scale=np.r_[CAMERA_SCALE, np.tile(POSE_SCALE, len(frames))], max_nfev=30,
        ).x
        errors(v)
        for f, pose in zip(frames, v[4:].reshape(-1, 3)):
            f.pose, f.fit = pose, self.fit_of(f, self.homography(pose))

    def _solve_from_lines(self, frames: list[_Frame], reaches: tuple[float, ...]) -> None:
        for reach in reaches:
            self._solve_camera(frames, lambda i, pose: self._view_errors(frames[i], pose, reach))

    def _find_by_rim(self, frames: list[_Frame]) -> list[_Frame]:
        """Poses without any calibration: put the rim where it is seen and try how far the camera is zoomed in."""
        c = self.court
        self.position = np.array([c.length / 2, c.width / 2 + 92.0, 26.0])
        self.roll = 0.0
        seen = [f for f in frames if f.rim is not None]
        found = []
        for f in [seen[i] for i in sorted({int(i) for i in np.linspace(0, len(seen) - 1, FIT_FRAMES)})] if seen else []:
            if not self.read_lines(f, None):
                continue
            tries = []
            for hoop, sign in ((c.hoop, 1.0), (c.length - c.hoop, -1.0)):
                rim = np.array([hoop, c.width / 2, RIM_HEIGHT_FT, 1.0])
                for zoom in np.geomspace(10, 28, 9) * self.size[0] / 960:
                    def miss(aim: np.ndarray, rim: np.ndarray = rim, zoom: float = zoom) -> np.ndarray:
                        q = _camera(self.position, 0.0, np.r_[aim, zoom], self.size) @ rim
                        return q[:2] / q[2] - f.rim
                    aim = least_squares(miss, [hoop + sign * 12.0, 10.0], x_scale=POSE_SCALE[:2]).x
                    self._solve_pose(f, np.r_[aim, zoom], (30.0, 10.0))
                    tries.append((f.fit, f.pose))
            f.fit, f.pose = max(tries, key=lambda t: t[0])
            if f.fit >= MIN_FIT:
                found.append(f)
        return found

    def _spots(self, court_to_px: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """A grid of court points in or near the picture, and where they are in it."""
        c, size = self.court, np.array(self.size)
        grid = np.array([(x, y) for x in np.linspace(0, c.length, 9) for y in np.linspace(0, c.width, 6)])
        uv, z = _project(court_to_px, grid)
        near = (z > 0) & (np.abs(uv - size / 2) < size * 0.75).all(1)
        return grid[near], uv[near]

    def _same_view(self, spots: tuple[np.ndarray, np.ndarray], pose: np.ndarray) -> np.ndarray:
        """The pose at the current camera position that shows the spots in the same places."""
        pts, uv = spots
        return least_squares(lambda p: (_project(self.homography(p), pts)[0] - uv).ravel(), pose, x_scale=POSE_SCALE).x

    def _search_position(self, frames: list[_Frame]) -> None:
        """Tries camera positions around the likely one, because the solver alone stops in the nearest dip.

        A nearer camera that zooms less gives almost the same picture, so the poses are carried over from the
        views found so far, and how steeply the camera looks down is kept.
        """
        c = self.court
        steepness = self.position[2] / max(20.0, self.position[1] - c.width / 2)
        views = [(self._spots(self.homography(f.pose)), f.pose) for f in frames]
        found: list[tuple[float, np.ndarray, float, list[np.ndarray]]] = []

        def keep() -> None:
            found.append((float(np.mean([f.fit for f in frames])), self.position, self.roll, [f.pose for f in frames]))

        def restore(k: int) -> None:
            _, self.position, self.roll, poses = found[k]
            for f, pose in zip(frames, poses):
                f.pose = pose

        self._solve_from_lines(frames, (12.0, 6.0))
        keep()
        for x in (-6.0, 0.0, 6.0):
            for away in (80.0, 92.0, 104.0):
                self.position = np.array([c.length / 2 + x, c.width / 2 + away, steepness * away])
                self.roll = 0.0
                for f, (spots, pose) in zip(frames, views):
                    self._solve_pose(f, self._same_view(spots, pose), (20.0, 7.0))
                keep()
        for k in sorted(range(1, len(found)), key=lambda k: -found[k][0])[:2]:
            restore(k)
            self._solve_from_lines(frames, (12.0, 6.0))
            keep()
        restore(max(range(len(found)), key=lambda k: found[k][0]))
        for f in frames:
            f.fit = self.fit_of(f, self.homography(f.pose))

    def _follow(self, frames: list[_Frame], start: int, rough: dict[float, np.ndarray]) -> None:
        """From one good frame outwards, each frame starting from its neighbour's pose."""
        for step, stop in ((1, len(frames)), (-1, -1)):
            last, before = frames[start], None
            for i in range(start + step, stop, step):
                f = frames[i]
                if abs(f.ts - last.ts) > 1.5:
                    break
                guesses = [last.pose]
                if before is not None and abs(last.ts - before.ts) < 0.3:
                    guesses.append(last.pose + (last.pose - before.pose) * (f.ts - last.ts) / (last.ts - before.ts))
                if f.pose is not None:
                    guesses.append(f.pose)
                # The rough maps can be wrong on the court and still tell how the picture moved
                moved = rough[f.ts] @ np.linalg.inv(rough[last.ts]) @ self.homography(last.pose)
                spots = self._spots(moved * np.sign(moved[2] @ [last.pose[0], last.pose[1], 1.0]))
                if len(spots[0]) >= 4:
                    guesses.append(self._same_view(spots, last.pose))
                if f.edge_dist is None and not self.read_lines(f, self.homography(guesses[-1])):
                    continue
                guess = max(guesses, key=lambda p: self.fit_of(f, self.homography(p), 25.0))
                self._solve_pose(f, guess, (20.0, 6.0))
                if f.fit < 0.6:  # a fast pan can carry the lines further than that
                    pose, fit = f.pose, f.fit
                    self._solve_pose(f, guess, (60.0, 25.0, 6.0))
                    if f.fit < fit:
                        f.pose, f.fit = pose, fit
                if f.fit >= MIN_FIT:
                    last, before = f, last
                else:
                    f.pose = f.edge_dist = None

    def _start_from_key(self, frames: list[_Frame], rough: dict[float, np.ndarray]) -> None:
        c, corners = self.court, []
        for f in frames:
            side = self._side(rough[f.ts])
            key = self._mirror(c.key, side)
            corners.append((key, _project(rough[f.ts], key)[0]))
            f.pose = np.array([16.0 if side == "left" else c.length - 16.0, 10.0, self.size[0] / 48])
        self.position = np.array([c.length / 2, c.width + CAMERA_PRIOR[0], CAMERA_PRIOR[1]])

        def corner_errors(i: int, pose: np.ndarray) -> np.ndarray:
            P = _camera(self.position, self.roll, pose, self.size)
            off = (_project(P[:, [0, 1, 3]], corners[i][0])[0] - corners[i][1]) / 8
            return np.r_[np.clip(off.ravel(), -20, 20), self._rim_error(P, frames[i])]

        self._solve_camera(frames, corner_errors)

    def align(self, frames: list[_Frame], rough: dict[float, np.ndarray], trusted: set[float]) -> None:
        """Finds the camera for all frames, given a rough court-to-pixel map of each and the times to start from."""
        first = [f for f in frames if f.ts in trusted and self.read_lines(f, rough[f.ts])]
        rough_fit = {f.ts: self.fit_of(f, rough[f.ts]) for f in first}
        # One of the calibrated moments may be plain wrong; its lines then lie nowhere near an edge
        first = [f for f in first if rough_fit[f.ts] >= max(MIN_ROUGH_FIT, 0.6 * max(rough_fit.values()))]
        if len(first) >= 2:
            first = [first[i] for i in sorted({int(i) for i in np.linspace(0, len(first) - 1, FIT_FRAMES)})]
            self._start_from_key(first, rough)
        else:
            first = self._find_by_rim(frames)
            if len(first) < 2:
                return
        self._search_position(first)
        self._follow(frames, frames.index(max(first, key=lambda f: f.fit)), rough)
        # The first position comes from one stretch of the clip; now every kind of view can correct it
        good = sorted((f for f in frames if f.pose is not None), key=lambda f: f.pose[0])
        if len(good) >= 3:
            spread = [good[i] for i in sorted({int(i) for i in np.linspace(0, len(good) - 1, FIT_FRAMES)})]
            self._search_position(spread)
            self._follow(frames, frames.index(max(spread, key=lambda f: f.fit)), rough)


def align_homographies(
    frames: list[tuple[float, int, np.ndarray, float]],
    detections_by_ts: dict[float, list[Detection]],
    homographies_by_ts: dict[float, tuple[np.ndarray, float]],
    calibrated_ts: list[float],
    court_standard: str = "NBA",
) -> dict[float, tuple[np.ndarray, float]]:
    """Pixel-to-court maps that fit the visible lines better than the given ones; the given ones elsewhere."""
    if not frames or not homographies_by_ts:
        return homographies_by_ts
    h, w = frames[0][2].shape[:2]
    aligner = CourtAligner((w, h), court_standard)
    if any(ts not in homographies_by_ts for ts, *_ in frames):
        return homographies_by_ts
    rough: dict[float, np.ndarray] = {}
    for ts, _idx, _img, scale in frames:
        m = np.linalg.inv(np.asarray(homographies_by_ts[ts][0], float) @ np.diag([scale, scale, 1.0]))
        # Positive depth in front of the camera, so that points behind it can be told apart
        rough[ts] = m * np.sign(m[2] @ np.array([aligner.court.length / 2, aligner.court.width / 2, 1.0]))
    read = [aligner.frame(ts, img, detections_by_ts.get(ts, []), scale) for ts, _idx, img, scale in frames]
    # Thousands of tiny solves: with more threads they spend their time waiting for each other
    with threadpool_limits(1):
        aligner.align(read, rough, {ts for ts in rough if any(abs(ts - t) <= 0.8 for t in calibrated_ts)})
    # Seed poses may survive outside the stretch reached by _follow.
    # They are optimizer starting points, not necessarily validated views.
    # Do not let one weak fit override a propagated map or anchor a bridge.
    found = [f for f in read if f.pose is not None and f.fit >= MIN_FIT
             and np.isfinite(f.fit) and np.isfinite(f.pose).all()]
    if not found:
        return homographies_by_ts
    out = dict(homographies_by_ts)
    times = np.array([f.ts for f in found])
    for ts, _idx, _img, scale in frames:
        k = int(np.searchsorted(times, ts))
        if k < len(times) and times[k] == ts:
            pose, fit = found[k].pose, found[k].fit
        elif 0 < k < len(times) and times[k] - times[k - 1] <= MAX_BRIDGE_S:
            # A few frames without readable lines: the camera moves on smoothly in between
            part = (ts - times[k - 1]) / (times[k] - times[k - 1])
            pose = found[k - 1].pose * (1 - part) + found[k].pose * part
            fit = min(found[k - 1].fit, found[k].fit)
        else:
            continue
        H = np.linalg.inv(aligner.homography(pose)) @ np.diag([1 / scale, 1 / scale, 1.0])
        out[ts] = (H / H[2, 2], round(fit, 4))
    return out
