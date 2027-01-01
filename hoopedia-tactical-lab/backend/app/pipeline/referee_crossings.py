"""Keep local referee observations out of mixed player tracks on highlights."""
from __future__ import annotations

from dataclasses import replace

from app.pipeline.detector import Detection
from app.pipeline.tracker import ActiveTrack, TrackPoint, _bbox_iou


def _official_box(point: TrackPoint, detections: list[Detection]) -> bool:
    if point.observation_state != "observed" or point.reacquired:
        return False
    # Require the actual detector box. A nearby referee crossing a player
    # or an interpolation through a referee is insufficient.
    return (any(d.label == "referee" and d.score >= .80 and _bbox_iou(d.bbox, point.bbox) >= .95
                for d in detections)
            and not any(d.label == "person" and _bbox_iou(d.bbox, point.bbox) >= .45
                        for d in detections))


def _crossings(points, detections, order):
    times = set()
    run = []
    for p in points:
        t = p.timestamp
        if not _official_box(p, detections.get(t, [])):
            run.clear()
            continue
        if run and (order[t] != order[run[-1]] + 1 or t - run[-1] > .31):
            run.clear()
        run.append(t)
        if len(run) >= 3 and t - run[0] >= .18:
            if run[0] in times:
                times.add(t)
            else:
                times.update(run)
    # Remove dependent interpolation before matching against the shorter
    # post-cap tracks, where some original anchors may be missing.
    dependent = set()
    for i, point in enumerate(points):
        if point.timestamp not in times:
            continue
        for step in (-1, 1):
            j = i + step
            while 0 <= j < len(points) and points[j].observation_state == "interpolated":
                dependent.add(points[j].timestamp)
                j += step
    return times | dependent


def _without_crossings(tracks, excluded):
    retained = []
    for tr in tracks:
        times = excluded.get(tr.track_num)
        if not times:
            retained.append(tr)
            continue
        points = []
        gap = False
        for p in tr.points:
            if p.timestamp in times and p.observation_state in ("observed", "interpolated"):
                gap = True
                continue
            if gap:
                gap = False
                # Do not carry velocity from the official into the player.
                p = replace(p, velocity_x=0., velocity_y=0., speed_fps=0.,
                            acceleration_fps2=0., direction_deg=None)
            points.append(p)
        if points:
            retained.append(replace(tr, points=points, last_timestamp=points[-1].timestamp))
    return retained


def exclude_referee_crossings(
    tracks: list[ActiveTrack], before_cap: list[ActiveTrack], sides: dict[int, str],
    detections: dict[float, list[Detection]],
) -> tuple[list[ActiveTrack], list[ActiveTrack], int]:
    """Apply the same local veto to action inputs and to the replay recovery pool."""
    order = {t: i for i, t in enumerate(sorted(detections))}
    excluded = {tr.track_num: _crossings(tr.points, detections, order)
                for tr in before_cap or tracks if sides.get(tr.track_num) in ("offense", "defense")}
    count = sum(p.observation_state == "observed" and p.timestamp in excluded.get(tr.track_num, ())
                for tr in tracks for p in tr.points)
    return _without_crossings(tracks, excluded), _without_crossings(before_cap, excluded), count
