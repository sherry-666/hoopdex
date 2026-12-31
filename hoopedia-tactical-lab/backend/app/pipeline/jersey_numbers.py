"""Reads the jersey number along the whole track and uses it to undo swapped players.

A text recognizer that knows every character takes a slanted 77 for a letter, so here it may only choose between
the numbers 0 to 99. One picture is rarely certain, but all pictures of a track together are.

When two teammates cross, the tracker can follow the wrong one from there on. The number on the back tells:
a track that reads 25 before the crossing and 77 after it is two players. Such a track is cut there, and the
pieces with the same number are put together again.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

import cv2
import numpy as np

from app.pipeline.tracker import ActiveTrack, TrackPoint

NUMBERS = [str(n) for n in range(100)] + ["00"]
SLANTS = (-0.35, 0.0, 0.35)          # a turned or leaning player has a slanted number
READ_SIZE = (96, 48)
# How a worn number shows: as it is, with only one digit in view, with a thin 7 that looks like a 1, or as anything
SEEN_WHOLE, SEEN_PART, SEEN_ONE_FOR_SEVEN, SEEN_WRONG = 0.65, 0.2, 0.1, 0.04
SAME_VIEW = 0.5                      # pictures a tenth of a second apart are not independent
CLEAR_READ = 0.6
MIN_CLEAR_READS = 2
MIN_LEAD = 2.0                       # log-likelihood by which a number must beat every other one
SWITCH_COST = 2.0                    # the same for a change of the number within a track
ALIKE_SWITCH_COST = 5.0              # 45 and 15, 26 and 2 or 7 and 1 may be one number, seen from two sides


def _seen_as() -> np.ndarray:
    """Row n: how likely each number is read when n is worn."""
    m = np.zeros((len(NUMBERS), len(NUMBERS)))
    for i, worn in enumerate(NUMBERS):
        m[i, i] += SEEN_WHOLE
        for digit in set(worn) if len(worn) == 2 else ():
            m[i, NUMBERS.index(digit)] += SEEN_PART
        if "7" in worn:
            for read in {worn.replace("7", "1"), worn.replace("7", "1", 1), worn[:-1] + worn[-1].replace("7", "1"), "1"}:
                m[i, NUMBERS.index(read)] += SEEN_ONE_FOR_SEVEN
    return m


_SEEN_AS = _seen_as()


class NumberReader:
    """The recognition network of RapidOCR, asked only about numbers."""

    def __init__(self, ocr: Any) -> None:
        self._run = ocr.text_rec.session
        characters = ocr.text_rec.postprocess_op.character
        self._columns = [0] + [characters.index(str(d)) for d in range(10)]

    @staticmethod
    def _picture(crop: np.ndarray, slant: float) -> np.ndarray:
        """The number in the middle of the crop, upright, in the form that the network takes."""
        h, w = crop.shape[:2]
        wide, high = READ_SIZE
        zoom = high / (0.87 * h)
        width = min(wide, int(0.82 * w * zoom))
        warp = np.array([[zoom, zoom * slant, width / 2 - zoom * (w + slant * h) / 2], [0, zoom, high / 2 - zoom * h / 2]])
        flat = cv2.warpAffine(crop, warp, (width, high), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
        out = np.zeros((3, high, wide), np.float32)
        out[:, :, :width] = (flat.transpose(2, 0, 1) / 255.0 - 0.5) / 0.5
        return out

    def read(self, crops: list[np.ndarray]) -> np.ndarray:
        """For each crop how much the network believes in each of NUMBERS. A row sums to 1 at most."""
        pictures = [self._picture(c, slant) for c in crops for slant in SLANTS]
        columns = [self._run(np.stack(pictures[i:i + 30]))[0][:, :, self._columns] for i in range(0, len(pictures), 30)]
        likely = _label_likelihood(np.concatenate(columns).astype(np.float64))
        likely = likely.reshape(len(crops), len(SLANTS), -1)
        sure = likely.max(axis=2, keepdims=True) ** 2 + 1e-9      # at the right slant the reading is the surest
        return (likely * sure).sum(axis=1) / sure.sum(axis=1)


def _label_likelihood(p: np.ndarray) -> np.ndarray:
    """CTC likelihood of each number, from the (picture, step, blank and ten digits) output of the network."""
    out = np.zeros((len(p), len(NUMBERS)))
    for i, number in enumerate(NUMBERS):
        states = [0]
        for digit in number:
            states += [int(digit) + 1, 0]
        a = np.zeros((len(p), len(states)))
        a[:, :2] = p[:, 0, states[:2]]
        for step in range(1, p.shape[1]):
            b = a.copy()
            b[:, 1:] += a[:, :-1]
            if len(number) == 2 and number[0] != number[1]:
                b[:, 3] += a[:, 1]
            a = b * p[:, step, states]
        out[:, i] = a[:, -1] + a[:, -2]
    return out


def read_numbers(tracks: list[ActiveTrack], ocr: Any) -> None:
    """Fills `number_read` of the points from their pictures of the number."""
    points = [p for tr in tracks for p in tr.points if p.number_crop is not None]
    if points and ocr is not None:
        for p, row in zip(points, NumberReader(ocr).read([p.number_crop for p in points])):
            p.number_read = row
    for p in points:
        p.number_crop = None


def clear_read(p: TrackPoint) -> str | None:
    """The number in this one picture, if there is no doubt about it."""
    if p.number_read is None or p.number_read.max() < CLEAR_READ:
        return None
    return NUMBERS[int(p.number_read.argmax())]


def _evidence(points: list[TrackPoint]) -> tuple[list[TrackPoint], np.ndarray]:
    """The points with a picture of the number, and for each the log-likelihood of every number."""
    seen = [p for p in points if p.number_read is not None]
    if not seen:
        return [], np.zeros((0, len(NUMBERS)))
    rows = np.stack([p.number_read for p in seen])
    nothing = 1.0 - rows.sum(axis=1, keepdims=True).clip(0, 1)     # what the network could not read says nothing
    return seen, SAME_VIEW * np.log(rows @ _SEEN_AS.T + SEEN_WRONG + (1 - SEEN_WRONG) * nothing)


def _switch_cost(a: str, b: str) -> float:
    if a == b:
        return 0.0
    one, two = a.replace("7", "1"), b.replace("7", "1")
    alike = any(x == y for x, y in zip(one, two)) if len(one) == len(two) else set(one) & set(two)
    alike = alike or "1" in (one, two)      # from the side every number is a thin line
    return ALIKE_SWITCH_COST if alike else SWITCH_COST


def consistent_number(points: list[TrackPoint]) -> str | None:
    """Require repeated full reads. A partial digit alone cannot protect a track."""
    observed = [p for p in points if p.observation_state == "observed"]
    counts = Counter(n for p in observed if (n := clear_read(p)) is not None)
    if not counts or max(counts.values()) < 3:
        return None
    number = number_of(observed)[0]
    if number is None or counts[number] < 3 or _mixed_numbers(counts, number):
        return None
    return number


def _mixed_numbers(counts: Mapping[str, float], number: str) -> bool:
    return any(n >= 2 and _switch_cost(other, number) == SWITCH_COST
               for other, n in counts.items())


def _segments(points: list[TrackPoint]) -> list[tuple[str, float, float]]:
    """The numbers worn along a track, as (number, first and last time it was clear). Usually just one."""
    seen, evidence = _evidence(points)
    clear = [clear_read(p) for p in seen]
    candidates = [i for i, n in enumerate(NUMBERS) if clear.count(n) >= MIN_CLEAR_READS]
    if not candidates:
        return []
    gain = evidence[:, candidates]
    cost = np.array([[_switch_cost(NUMBERS[a], NUMBERS[b]) for b in candidates] for a in candidates])
    total, came_from = gain[0].copy(), []
    for row in gain[1:]:
        through = total[:, None] - cost
        came_from.append(through.argmax(axis=0))
        total = through.max(axis=0) + row
    state = int(np.argmax(total))
    path = [state]
    for back in reversed(came_from):
        state = int(back[state])
        path.append(state)
    path.reverse()

    found: list[tuple[str, float, float]] = []
    start = 0
    for i in range(1, len(path) + 1):
        if i < len(path) and path[i] == path[start]:
            continue
        number = NUMBERS[candidates[path[start]]]
        own = [p.timestamp for p, n in zip(seen[start:i], clear[start:i]) if n == number]
        if len(own) >= MIN_CLEAR_READS:
            if found and found[-1][0] == number:
                found[-1] = (number, found[-1][1], own[-1])
            else:
                found.append((number, own[0], own[-1]))
        start = i
    return found


def number_of(points: list[TrackPoint], roster: set[str] | None = None) -> tuple[str | None, float, dict[str, float]]:
    """The number of a track with its confidence, and in how many pictures each number was clear.

    With the numbers of the team's roster, a picture that is not clear by itself can still tell the players apart.
    """
    seen, evidence = _evidence(points)
    votes: dict[str, float] = defaultdict(float)
    for p in seen:
        if clear_read(p) is not None:
            votes[clear_read(p)] += 1.0
    if not seen:
        return None, 0.0, {}
    allowed = [n in roster for n in NUMBERS] if roster else [True] * len(NUMBERS)
    total = np.where(allowed, evidence.sum(axis=0), -np.inf)
    best, second = np.argsort(total)[::-1][:2]
    lead = float(total[best] - total[second])
    if lead < MIN_LEAD or not (roster or votes.get(NUMBERS[best])):
        return None, 0.0, dict(votes)
    return NUMBERS[best], round(min(0.96, 1.0 - 0.5 * float(np.exp(-lead / 4))), 4), dict(votes)


def _overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return max(0.0, w) * max(0.0, h) / max(1.0, min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])))


def conflicting_jerseys(tracks: list[ActiveTrack], sides: dict[int, str]) -> set[int]:
    """Withhold whole-track labels when a jersey is visibly elsewhere on that team."""
    anchors = defaultdict(list)
    conflicts = set()
    for tr in tracks:
        side = sides.get(tr.track_num)
        if side not in ("offense", "defense"):
            continue
        observed = [p for p in tr.points if p.observation_state == "observed"]
        number, _, votes = number_of(observed)
        if number is None:
            continue
        if _mixed_numbers(votes, number):
            conflicts.add(tr.track_num)
            continue
        anchors[side, number].append((tr.track_num, {p.timestamp: p for p in observed}))

    for (_, number), group in anchors.items():
        for owner, points in group:
            reads = [p for p in points.values() if clear_read(p) == number]
            if len(reads) < 3:
                continue
            for other, boxes in group:
                if other == owner:
                    continue
                # Overlapping boxes may be two detections of one player.
                elsewhere = sum(p.timestamp in boxes and _overlap(p.bbox, boxes[p.timestamp].bbox) < .1
                                for p in reads)
                if elsewhere >= 2:
                    conflicts.add(other)
    return conflicts


def _crossing(tr: ActiveTrack, tracks: list[ActiveTrack], after: float, before: float) -> float:
    """When the track met the player it was swapped with, between the last read of one number and the first of the next."""
    best_ts, best = (after + before) / 2, 0.0
    boxes = {p.timestamp: p.bbox for p in tr.points if after <= p.timestamp < before}
    for other in tracks:
        if other is tr or (tr.team is not None and other.team != tr.team):
            continue
        for p in other.points:
            if p.timestamp in boxes and _overlap(boxes[p.timestamp], p.bbox) > best:
                best_ts, best = p.timestamp, _overlap(boxes[p.timestamp], p.bbox)
    return best_ts


def _piece(tr: ActiveTrack, points: list[TrackPoint], track_num: int) -> ActiveTrack:
    share = len(points) / max(1, len(tr.points))
    return replace(tr, track_num=track_num, points=points, last_timestamp=points[-1].timestamp, hits=len(points),
                   torso_crops=list(tr.torso_crops), pants_crops=list(tr.pants_crops),
                   referee_votes=round(tr.referee_votes * share), player_votes=round(tr.player_votes * share))


def _join(first: ActiveTrack, second: ActiveTrack, number: str) -> tuple[ActiveTrack, list[TrackPoint]]:
    """One track out of two that wear the same number. Where both exist, the one read nearer in time is right."""
    times = {id(t): [p.timestamp for p in t.points if clear_read(p) == number] for t in (first, second)}
    others = {p.timestamp: p for p in second.points}
    points, spare = [], []
    for p in first.points:
        q = others.pop(p.timestamp, None)
        if q is None:
            points.append(p)
            continue
        away = [min((abs(p.timestamp - ts) for ts in times[id(t)]), default=9.9) for t in (first, second)]
        points.append(p if away[0] <= away[1] else q)
        spare.append(q if away[0] <= away[1] else p)
    points = sorted([*points, *others.values()], key=lambda p: p.timestamp)
    whole = replace(first, points=points, last_timestamp=points[-1].timestamp, hits=first.hits + second.hits,
                    torso_crops=(first.torso_crops + second.torso_crops)[:12],
                    pants_crops=(first.pants_crops + second.pants_crops)[:8],
                    referee_votes=first.referee_votes + second.referee_votes,
                    player_votes=first.player_votes + second.player_votes)
    return whole, spare


def undo_swaps(tracks: list[ActiveTrack], min_points: int = 3) -> list[ActiveTrack]:
    """Cuts tracks where their number changes and joins the pieces that wear the same number for the same team."""
    next_num = max((t.track_num for t in tracks), default=0) + 1
    numbered: dict[tuple[int, str], list[ActiveTrack]] = defaultdict(list)
    out: list[ActiveTrack] = []
    for tr in tracks:
        segments = _segments(tr.points)
        cuts = [_crossing(tr, tracks, a[2], b[1]) for a, b in zip(segments, segments[1:])]
        bounds = [-np.inf, *cuts, np.inf]
        for i, (low, high) in enumerate(zip(bounds, bounds[1:])):
            points = [p for p in tr.points if low < p.timestamp <= high] if cuts else tr.points
            if not points:
                continue
            piece = tr
            if cuts:
                piece = _piece(tr, points, tr.track_num if i == 0 else next_num)
                next_num += i > 0
            if segments and piece.team is not None:
                numbered[(piece.team, segments[i][0])].append(piece)
            else:
                out.append(piece)
    for (_team, number), pieces in numbered.items():
        pieces.sort(key=lambda t: -sum(clear_read(p) == number for p in t.points))
        whole = pieces[0]
        for piece in pieces[1:]:
            own = {p.timestamp for p in whole.points if p.observation_state == "observed"}
            both = [p for p in piece.points if p.timestamp in own]
            if sum(clear_read(p) == number for p in both) >= 3 and len(both) > 0.5 * len(piece.points):
                out.append(piece)  # two players at the same time: one of them is misread, not swapped
                continue
            whole, spare = _join(whole, piece, number)
            if len(spare) >= max(min_points, 6):
                out.append(_piece(piece, spare, next_num))
                next_num += 1
        out.append(whole)
    out = [t for t in out if len(t.points) >= min_points]
    for t in out:
        t.points.sort(key=lambda p: p.timestamp)
    return sorted(out, key=lambda t: t.track_num)
