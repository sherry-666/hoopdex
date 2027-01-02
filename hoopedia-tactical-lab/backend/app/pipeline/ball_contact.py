"""Short sequences of visually supported basketball contacts in image space."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import hypot

from app.pipeline.detector import Detection
from app.pipeline.tracker import ActiveTrack, TrackPoint


@dataclass(frozen=True)
class Contact:
    track: int
    ball: Detection
    pose: bool


def moving_contact(a: Contact, b: Contact, dt: float) -> bool:
    """Reject static logos and implausible jumps across a camera cut."""
    if a.track != b.track or not 0 < dt <= .31:
        return False
    width = max(1., b.ball.bbox[2] - b.ball.bbox[0])
    distance = hypot(*(x - y for x, y in zip(a.ball.center, b.ball.center)))
    return .10 * width <= distance <= (2 + 24 * dt) * width


def contact_candidate(
    players: Sequence[tuple[int, TrackPoint | Detection]], balls: list[Detection],
) -> Contact | None:
    # A ball on a shoe is not a hand contact. A ball at chest height for a
    # background player may, however, coincide with somebody else's shoe.
    choices = []
    for n, p in players:
        left, top, right, bottom = p.bbox
        height = max(bottom - top, 1)
        pose = p.action_tag == "in_possession" and p.action_score >= .45
        for ball in balls:
            if ball.label != "basketball" or ball.score < (.40 if pose else .55):
                continue
            x, y = ball.center
            dx = abs(x - (left + right) / 2) / height
            dy = (y - top) / height
            if dx > .44 or not .10 <= dy <= .79:
                continue
            score = ball.score + (.30 if pose else 0) - hypot(dx, (dy - .42) * .75)
            choices.append((score, Contact(n, ball, pose)))
    choices.sort(key=lambda item: -item[0])
    if not choices or (len(choices) > 1 and choices[0][0] - choices[1][0] < .10):
        return None
    return choices[0][1]


def supported_contacts(tracks: list[ActiveTrack], sides: dict[int, str],
                       detections: dict[float, list[Detection]]) -> dict[float, Contact]:
    """Use only measured boxes and balls. Never fill a missing ball from a pose."""
    by_time: dict[float, list[tuple[int, TrackPoint]]] = {}
    for tr in tracks:
        if sides.get(tr.track_num) not in ("offense", "defense", "unknown"):
            continue
        for p in tr.points:
            if p.observation_state == "observed":
                by_time.setdefault(p.timestamp, []).append((tr.track_num, p))

    result = {}
    previous = None
    for ts in sorted(by_time):
        current = contact_candidate(by_time[ts], detections.get(ts, []))
        if current is None:
            continue
        if previous:
            prev_ts, prev = previous
            if (prev.pose or current.pose) and moving_contact(prev, current, ts - prev_ts):
                result[prev_ts] = prev
                result[ts] = current
        previous = ts, current
    return result


def low_ball_candidate(n: int, group: dict[int, TrackPoint], detections: list[Detection]) -> Detection | None:
    """One basketball in reach near the floor, outside other players' silhouettes."""
    balls = [d for d in detections if d.label == "basketball" and d.score >= .55]
    if len(balls) != 1:
        return None
    ball = balls[0]
    left, top, right, bottom = group[n].bbox
    h = bottom - top
    x, y = ball.center
    if (h <= 0 or ball.score < .8 or not .055 * h <= ball.bbox[2] - ball.bbox[0] <= .21 * h
            or not top + .79 * h <= y <= bottom or abs(x - (left + right) / 2) > .4 * h):
        return None
    if any(k != n and p.bbox[0] <= x <= p.bbox[2] and p.bbox[1] <= y <= p.bbox[3]
           for k, p in group.items()):
        return None
    return ball


def measured_controls(tracks: list[ActiveTrack], sides: dict[int, str],
                      detections: dict[float, list[Detection]]) -> dict[float, Contact]:
    """An unambiguous ball and possession pose can reacquire a dribbler after a cut.

    Also consider the low part of a bounce, but only between two measured
    controls of the same player. Never turn a pose alone into a ball.
    """
    players: dict[float, dict[int, TrackPoint]] = {}
    for tr in tracks:
        if sides.get(tr.track_num) not in ("offense", "defense", "unknown"):
            continue
        for pt in tr.points:
            if pt.observation_state == "observed":
                players.setdefault(pt.timestamp, {})[tr.track_num] = pt
    anchors = {}
    controls = {}
    for t, group in players.items():
        c = contact_candidate(list(group.items()), detections.get(t, []))
        if not c or sides[c.track] != "offense" or c.ball.score < .65:
            continue
        p = group[c.track]
        height = p.bbox[3] - p.bbox[1]
        if not .045 * height <= c.ball.bbox[2] - c.ball.bbox[0] <= .24 * height:
            continue
        anchors[t] = c
        if c.pose and p.action_score >= .60 and c.ball.score >= .75:
            controls[t] = c

    times = sorted(detections)
    for a, t, b in zip(times, times[1:], times[2:]):
        if t in controls or a not in anchors or b not in anchors or max(t - a, b - t) > .25:
            continue
        n = anchors[a].track
        point = players.get(t, {}).get(n)
        if (anchors[b].track != n or point is None or point.action_tag != "in_possession"
                or point.action_score < .50 or not (anchors[a].pose or anchors[b].pose)):
            continue
        if t in anchors and anchors[t].track != n and anchors[t].pose:
            continue
        ball = low_ball_candidate(n, players[t], detections[t])
        if not ball:
            continue
        contact = Contact(n, ball, True)
        if moving_contact(anchors[a], contact, t - a) and moving_contact(contact, anchors[b], b - t):
            controls[t] = contact
    return controls
