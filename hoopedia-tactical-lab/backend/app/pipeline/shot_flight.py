"""Finds shots from the ball's own flight: from the rim back to the hands that released it.

A shooting pose is easy to miss in broadcast footage, and at the rim the closest attacker is often not
the shooter. The ball itself is clearer: it comes down on the rim, and the way back leads to the shooter.
Positions are taken relative to the rim and in rim widths, so a panning or zooming camera does not matter.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from app.pipeline.detector import Detection

MIN_BALL_SCORE = 0.2
MIN_ARRIVAL_SCORE = 0.3
MIN_HELD_SCORE = 0.4
MAX_FLIGHT_S = 2.4
MAX_GAP_S = 0.35
MAX_BOUNCE_S = 2.0
STATIC_REACH_S = 1.0
MAX_SPEED = 26.0           # rim widths per second
HELD_S = 0.6               # who had the ball this long before the release
SHOT_POSES = ("jump_shot", "layup_dunk")

# (track_num, bbox, court_x, court_y, action_tag, action_score)
Player = tuple[int, tuple[float, float, float, float], float | None, float | None, str | None, float]


@dataclass
class RimFlight:
    shooter_num: int
    shooter_xy: tuple[float, float]
    release_ts: float
    arrival_ts: float
    path: dict[float, Detection]  # the ball at each time from the release to the arrival
    settled_ts: float             # last time the ball was on the rim
    through_net: bool             # the ball then dropped straight down below the rim


@dataclass
class _Ball:
    ts: float
    x: float  # rim widths right of the rim
    y: float  # rim widths below the rim
    det: Detection
    rim: Detection


def _balls_around_rim(detections_by_ts: dict[float, list[Detection]]) -> list[list[_Ball]]:
    """For each frame that shows the rim, the balls relative to it."""
    frames: list[list[_Ball]] = []
    for ts in sorted(detections_by_ts):
        rims = [d for d in detections_by_ts[ts] if d.label == "rim" and d.score >= 0.4]
        if not rims:
            continue
        rim = max(rims, key=lambda d: d.score)
        size = max(8.0, rim.bbox[2] - rim.bbox[0])
        frames.append([
            _Ball(ts, (d.center[0] - rim.center[0]) / size, (d.center[1] - rim.center[1]) / size, d, rim)
            for d in detections_by_ts[ts]
            if d.label == "basketball" and d.score >= MIN_BALL_SCORE
        ])
    return frames


def _at_rim(b: _Ball) -> bool:
    return b.det.score >= MIN_ARRIVAL_SCORE and abs(b.x) <= 1.2 and -1.6 <= b.y <= 0.5


def _trace_back(frames: list[list[_Ball]], i: int, end: _Ball) -> list[_Ball]:
    """The ball's way to `end`, latest first."""
    chain = [end]
    for balls in reversed(frames[:i]):
        last = chain[-1]
        if not balls:
            continue
        dt = last.ts - balls[0].ts
        if dt > MAX_GAP_S or end.ts - balls[0].ts > MAX_FLIGHT_S:
            break
        vx = vy = 0.0
        if len(chain) >= 2:
            step = chain[-2].ts - last.ts
            vx, vy = (chain[-2].x - last.x) / step, (chain[-2].y - last.y) / step
        best = min(balls, key=lambda b: math.hypot(b.x - (last.x - vx * dt), b.y - (last.y - vy * dt)))
        off = math.hypot(best.x - (last.x - vx * dt), best.y - (last.y - vy * dt))
        if off <= (MAX_SPEED * dt if len(chain) == 1 else 1.2 + 6.0 * dt):
            chain.append(best)
    return chain


def _in_reach(ball: Detection, box: tuple[float, float, float, float], *, raised: bool = False) -> bool:
    (cx, cy), (x1, y1, x2, y2) = ball.center, box
    w, h = x2 - x1, y2 - y1
    return x1 - 0.3 * w <= cx <= x2 + 0.3 * w and y1 - (0.28 if raised else 0.15) * h <= cy <= y1 + 0.75 * h


def ball_near_hands(
    detections_by_ts: dict[float, list[Detection]], ts: float, box: tuple[float, float, float, float]
) -> bool:
    """Whether a ball was seen at this player around `ts`. A raised arm alone also looks like a jump shot."""
    return any(
        d.label == "basketball" and d.score >= MIN_HELD_SCORE and _in_reach(d, box)
        for t, dets in detections_by_ts.items() if -0.35 <= t - ts <= 0.25 for d in dets
    )


def _holder(ball: _Ball, players: list[Player], offense: set[int]) -> Player | None:
    """The attacker whose hands can be on this ball."""
    near = []
    for p in players:
        if p[0] not in offense or p[2] is None or p[3] is None:
            continue
        if _in_reach(ball.det, p[1]):
            x1, _y1, x2, _y2 = p[1]
            pose = p[5] if p[4] in (*SHOT_POSES, "in_possession") else 0.0
            near.append((abs(ball.det.center[0] - (x1 + x2) / 2) / max(1.0, x2 - x1) - pose, p))
    return min(near, key=lambda n: n[0])[1] if near else None


def _shooter(
    chain: list[_Ball], k: int, holder: Player, players_at_ts: dict[float, list[Player]], offense: set[int]
) -> Player:
    """The holder at the release, unless he only stands behind the shooter: then a teammate had the ball before.

    With both in the same place, only the frames count in which just one of them can have the ball.
    """
    alone: dict[int, int] = {}
    holder_alone = 0
    for b in chain[k + 1:]:
        if chain[k].ts - b.ts > HELD_S:
            break
        having = {p[0] for p in players_at_ts.get(b.ts, []) if _holder(b, [p], offense) is not None}
        if holder[0] in having:
            holder_alone += len(having) == 1
        else:
            for num in having:
                alone[num] = alone.get(num, 0) + 1
    num = max(alone, key=lambda n: alone[n], default=holder[0])
    if alone.get(num, 0) < 2 or holder_alone * 3 > alone[num]:
        return holder
    x1, y1, x2, y2 = holder[1]
    return next((p for p in players_at_ts[chain[k].ts] if p[0] == num and p[2] is not None and p[3] is not None
                 and min(p[1][2], x2) > max(p[1][0], x1) and min(p[1][3], y2) > max(p[1][1], y1)), holder)


def _after_arrival(frames: list[list[_Ball]], i: int) -> tuple[float, bool]:
    """Until when the ball bounces on the rim, and whether it then drops straight through the net.

    Through the net: twice in a row right below the rim, going down. A miss bounces off to the side.
    """
    settled, last_y, seen = frames[i][0].ts, 0.0, 0
    for balls in frames[i + 1:]:
        if not balls:
            continue
        ts = balls[0].ts
        if ts - settled > 0.6 or ts - frames[i][0].ts > MAX_BOUNCE_S:
            break
        sure = [b for b in balls if b.det.score >= MIN_ARRIVAL_SCORE]
        below = [b for b in sure if abs(b.x) <= 0.65 and 0.4 <= b.y <= 3.2 and b.y > last_y]
        if any(_at_rim(b) for b in sure) and not seen:
            settled = ts
        elif below:
            last_y, seen = min(b.y for b in below), seen + 1
            if seen >= 2:
                return settled, True
        elif seen:
            break
    return settled, False


def drop_static_balls(detections_by_ts: dict[float, list[Detection]]) -> dict[float, list[Detection]]:
    """Removes "balls" that hang still at the basket: something bright in the crowd or on the stand behind it.

    The camera only turns, so such a thing keeps its place relative to the rim. A real ball never does for
    long, except on top of the rim.
    """
    seen: list[tuple[float, float, float, Detection]] = []
    for ts, dets in detections_by_ts.items():
        rim = max((d for d in dets if d.label == "rim" and d.score >= 0.4), key=lambda d: d.score, default=None)
        if rim is None:
            continue
        size = max(8.0, rim.bbox[2] - rim.bbox[0])
        for d in dets:
            if d.label in ("basketball", "ball_in_basket"):
                x, y = (d.center[0] - rim.center[0]) / size, (d.center[1] - rim.center[1]) / size
                if abs(x) <= 2 and abs(y) <= 2 and (y > 0.3 or abs(x) > 0.9):
                    seen.append((ts, x, y, d))
    static: set[int] = set()
    for ts, x, y, d in seen:
        same = [s for s in seen if abs(s[0] - ts) <= STATIC_REACH_S and math.hypot(s[1] - x, s[2] - y) <= 0.13]
        times = {s[0] for s in same}
        if len(times) >= 6 and max(times) - min(times) >= 0.5:
            static.add(id(d))
    return {ts: [d for d in dets if id(d) not in static] for ts, dets in detections_by_ts.items()} if static else detections_by_ts


def find_rim_flights(
    detections_by_ts: dict[float, list[Detection]],
    players_at_ts: dict[float, list[Player]],
    offense: set[int],
) -> list[RimFlight]:
    frames = _balls_around_rim(detections_by_ts)
    flights: list[RimFlight] = []
    for i, balls in enumerate(frames):
        for ball in sorted((b for b in balls if _at_rim(b)), key=lambda b: -b.det.score):
            if flights and ball.ts < max(flights[-1].arrival_ts + 0.8, flights[-1].settled_ts + 0.3):
                break
            chain = _trace_back(frames, i, ball)
            if max(math.hypot(b.x, b.y) for b in chain) < 2.5 or min(b.y for b in chain) > -0.3:
                continue  # it did not come to the rim from somewhere else, from above
            # A lob that a teammate finishes at the rim belongs to the finisher, not to the passer
            if any(p[0] in offense and p[4] == "layup_dunk" and p[5] >= 0.36 and _holder(ball, [p], offense)
                   for p in players_at_ts.get(ball.ts, [])):
                continue
            top = min(range(len(chain)), key=lambda k: chain[k].y)
            for k in range(top, len(chain)):
                shooter = _holder(chain[k], players_at_ts.get(chain[k].ts, []), offense)
                if shooter is not None:
                    break
            else:
                continue
            if flights and chain[k].ts < flights[-1].arrival_ts + 0.2:
                continue
            shooter = _shooter(chain, k, shooter, players_at_ts, offense)
            flights.append(RimFlight(
                shooter[0], (float(shooter[2]), float(shooter[3])), chain[k].ts, ball.ts,
                {b.ts: b.det for b in chain[: k + 1]}, *_after_arrival(frames, i),
            ))
            break
    return flights


@dataclass
class ReleaseWindow:
    """A visible shot motion without a reliably tracked shooter."""
    kind: str
    path: list[_Ball]

    @property
    def start(self) -> float:
        return self.path[0].ts

    @property
    def end(self) -> float:
        return self.path[-1].ts


def _raised_ball(b: _Ball, detections: list[Detection]) -> bool:
    # A detector box can survive even if the tracker lost the player.
    return any(d.label == "person" and d.score >= .55 and at_release_height(b.det, d.bbox)
               for d in detections)


def at_release_height(ball: Detection, box: tuple[float, float, float, float]) -> bool:
    x, y = ball.center
    left, top, right, bottom = box
    return (left - .45 * (right - left) <= x <= right + .45 * (right - left)
            and top - .28 * (bottom - top) <= y <= top + .22 * (bottom - top))


def _same_view(a: _Ball, b: _Ball) -> bool:
    wa = a.rim.bbox[2] - a.rim.bbox[0]
    wb = b.rim.bbox[2] - b.rim.bbox[0]
    dt = b.ts - a.ts
    return (0 < dt <= .42 and min(wa, wb) >= .7 * max(wa, wb)
            and math.dist(a.rim.center, b.rim.center) <= max(wa, wb) * (1 + 12 * dt))


def _arc(start: _Ball, end: _Ball, interior: list[list[_Ball]]) -> list[_Ball]:
    """Fit a rim-relative parabola through a release, a high point and an arrival.

    A missing sample is allowed. Only actual detections go into the path.
    The horizontal residual rejects stationary detections around the backboard.
    """
    duration = end.ts - start.ts
    best = []
    for row in interior:
        for high in row:
            u = (high.ts - start.ts) / duration
            if not .25 <= u <= .75 or high.y > min(-1.8, end.y - .9):
                continue
            bend = ((1 - u) * start.y + u * end.y - high.y) / (u * (1 - u))
            if not 4 <= bend / duration**2 <= 26:
                continue
            path = [start]
            for balls in interior:
                if not balls:
                    continue
                f = (balls[0].ts - start.ts) / duration
                x = start.x + (end.x - start.x) * f
                y = start.y + (end.y - start.y) * f - bend * f * (1 - f)
                b = min(balls, key=lambda p: math.hypot(p.x - x, p.y - y))
                if math.hypot(b.x - x, b.y - y) <= .72:
                    path.append(b)
            path.append(end)
            if (len(path) >= 5 and len(path) > len(best) and high in path
                    and path[-2].y < end.y - .2 and path[1].y < start.y - .2
                    and sum(b.det.score >= .70 for b in path) >= 4
                    and all(_same_view(a, b) for a, b in zip(path, path[1:]))):
                best = path
    return best


def release_windows(detections_by_ts: dict[float, list[Detection]]) -> list[ReleaseWindow]:
    """Independent pixel evidence for gaps in the normal holder-based tracker."""
    frames = [[b for b in row if b.det.score >= .52] for row in _balls_around_rim(detections_by_ts)]
    windows = []
    for i, row in enumerate(frames):
        for start in row:
            if windows and start.ts <= windows[-1].end:
                continue
            if not _raised_ball(start, detections_by_ts[start.ts]):
                continue
            if abs(start.x) >= 4 and start.y >= -.5:
                for j in range(i + 4, len(frames)):
                    if not frames[j]:
                        continue
                    dt = frames[j][0].ts - start.ts
                    if dt > MAX_FLIGHT_S:
                        break
                    if dt < .65:
                        continue
                    end = max((b for b in frames[j] if _at_rim(b)), key=lambda b: b.det.score, default=None)
                    if end is not None and (path := _arc(start, end, frames[i+1:j])):
                        windows.append(ReleaseWindow("arc", path))
                        break
            elif .65 <= abs(start.x) <= 1.45 and -.9 <= start.y <= .2 and i:
                # A short layup may never be far enough from the rim to fit an arc.
                # Require a rising approach and prolonged contact with the rim.
                if not any(_same_view(p, start) and .4 < abs(p.x) - abs(start.x) < 2
                           and p.x * start.x > 0 and .25 < p.y - start.y < 2
                           for p in frames[i-1]):
                    continue
                path = [start]
                for later in frames[i+1:]:
                    b = max((p for p in later if abs(p.x) <= .65 and -.85 <= p.y <= .5),
                            key=lambda p: p.det.score, default=None)
                    if b is None or not _same_view(path[-1], b) or b.ts - start.ts > MAX_BOUNCE_S:
                        break
                    path.append(b)
                    if b.y >= .3 or any(d.label == "ball_in_basket" and d.score >= .5
                                         for d in detections_by_ts[b.ts]):
                        break
                if len(path) >= 4 and path[-1].ts - start.ts >= .55:
                    windows.append(ReleaseWindow("rim roll", path))
    return windows
