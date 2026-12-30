"""Stage 2 & 3: HUD-Masked Scene Cut Detection, Broadcast Scorebug/Clock OCR,
Court Visibility Scoring, Replay Duplicate Detection, and Candidate Possession Segmentation.

Note:
- A camera cut does NOT automatically mean a new possession.
- Highlight splices from the same camera angle are detected via score changes & game-clock jumps.
- Multi-angle replays of the same play are flagged with `is_replay=True` and linked via `replay_of`
  so they are excluded from tactical statistics deduplication.
- Unreadable quarter / game_clock / score fields stay `None` (NEVER fabricated).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from app.pipeline.court_calibration import estimate_court_visibility_ratio


QUARTER_RE = re.compile(r"\b(1ST|2ND|3RD|4TH|Q[1-4]|[1-4]Q|OT[1-4]?|[1-4]?OT)\b", re.IGNORECASE)
CLOCK_MMSS_RE = re.compile(r"\b([0-1]?\d:[0-5]\d)\b")
CLOCK_DEC_RE = re.compile(r"\b([0-5]?\d\.\d)\b")
TEAM_CODE_RE = re.compile(r"^[A-Z]{2,4}$")
SCORE_INT_RE = re.compile(r"^\d{1,3}$")

IGNORED_HUD_TOKENS = {
    "ESPN", "ESPT", "ESFT", "ESFN", "ESRN", "ESPI", "ESN", "SPN",
    "TNT", "ABC", "NBA", "CBS", "FOX", "NBC", "FIBA", "TSN", "BALLY",
    "LIVE", "HD", "FINAL", "HALF", "WEST", "EAST", "BONUS", "TO", "TOL", "PM", "AM",
    "ST", "ND", "RD", "TH", "OT", "QTR", "MIN", "SEC",
}


@dataclass
class ScorebugReading:
    quarter: str | None = None
    quarter_int: int | None = None
    game_clock: str | None = None
    clock_seconds: float | None = None
    score: str | None = None
    score_left: int | None = None
    score_right: int | None = None
    team_left: str | None = None
    team_right: str | None = None
    has_scorebug: bool = False


@dataclass
class DetectedSegment:
    clip_index: int
    start_time: float
    end_time: float
    category: str  # possession | offensive_action | shot_attempt | replay | dead_ball | incomplete_possession
    court_visibility_ratio: float
    is_replay: bool
    replay_of_index: int | None
    classification_confidence: float
    possession_complete: bool | None
    quarter: str | None = None
    quarter_int: int | None = None
    game_clock: str | None = None
    score: str | None = None
    score_away: int | None = None
    score_home: int | None = None
    has_scorebug: bool | None = None


def _quarter_to_int(q_str: str | None) -> int | None:
    if not q_str:
        return None
    u = q_str.upper()
    if u in ("Q1", "1ST", "1Q"):
        return 1
    if u in ("Q2", "2ND", "2Q"):
        return 2
    if u in ("Q3", "3RD", "3Q"):
        return 3
    if u in ("Q4", "4TH", "4Q"):
        return 4
    if "OT" in u:
        m = re.search(r"(\d)", u)
        return 4 + (int(m.group(1)) if m else 1)
    return None


def _normalize_quarter(raw: str) -> str:
    u = raw.upper()
    mapping = {
        "1ST": "Q1", "1Q": "Q1", "Q1": "Q1",
        "2ND": "Q2", "2Q": "Q2", "Q2": "Q2",
        "3RD": "Q3", "3Q": "Q3", "Q3": "Q3",
        "4TH": "Q4", "4Q": "Q4", "Q4": "Q4",
    }
    return mapping.get(u, u)


def _clock_to_seconds(clock_str: str | None) -> float | None:
    if not clock_str:
        return None
    if ":" in clock_str:
        parts = clock_str.split(":")
        try:
            return float(int(parts[0]) * 60 + int(parts[1]))
        except ValueError:
            return None
    try:
        return float(clock_str)
    except ValueError:
        return None


def parse_broadcast_scorebug(frame: np.ndarray, *, ocr_engine: Any = None, region: str = "center") -> ScorebugReading:
    """Read quarter, game clock, and team score from broadcast bottom HUD strip via RapidOCR (Apache-2.0).

    Returns honest `None` values whenever HUD text is absent or unreadable.
    """
    if ocr_engine is None:
        try:
            from app.pipeline.ocr_identity import _get_rapidocr
            ocr_engine = _get_rapidocr()
        except Exception:
            ocr_engine = None
    if ocr_engine is None or frame is None or frame.size == 0:
        return ScorebugReading()

    h, w = frame.shape[:2]
    hud = frame[int(h * 0.83) :, int(w * 0.14) : int(w * 0.86)]
    if region == "right":
        hud = frame[int(h * 0.74):, int(w * 0.70):]
    elif region == "wide":
        hud = frame[int(h * 0.77):, int(w * 0.05):int(w * 0.97)]
    if hud.size == 0 or hud.shape[0] < 16 or hud.shape[1] < 40:
        return ScorebugReading()
    # Downscale tall 1080p/720p HUD strips to ~76px height for 3x faster CPU OCR without hurting legibility
    if region == "center" and hud.shape[0] > 80:
        scale_h = 76.0 / float(hud.shape[0])
        hud = cv2.resize(hud, (int(hud.shape[1] * scale_h), 76), interpolation=cv2.INTER_AREA)

    try:
        res, _ = ocr_engine(hud)
    except Exception:
        return ScorebugReading()
    if not res:
        return ScorebugReading()

    # Sort OCR tokens left-to-right by box center x so adjacent (TEAM, SCORE) pairs stay ordered
    tokens: list[tuple[float, float, str, float]] = []
    for item in res:
        if len(item) < 3:
            continue
        box, txt, sc = item[0], str(item[1]).strip(), float(item[2])
        if sc < 0.58 or not txt:
            continue
        cx = float(np.mean([pt[0] for pt in box])) if box else 0.0
        cy = float(np.mean([pt[1] for pt in box])) if box else 0.0
        tokens.append((cx, cy, txt, sc))
    tokens.sort(key=lambda t: (round(t[1] / 24.0), t[0]))

    quarter: str | None = None
    game_clock: str | None = None
    team_scores: list[tuple[str, int]] = []
    period_at: tuple[float, float] | None = None

    for idx, (_cx, _cy, txt, _sc) in enumerate(tokens):
        # Some broadcasters place the quarter, QTR suffix and clock in one box.
        txt = re.sub(r"^IST(?=QTR|$)", "1ST", txt, flags=re.I)
        txt = re.sub(r"^([1-4](?:ST|ND|RD|TH))(?:QTR)?(?=\d|$)", r"\1 ", txt, flags=re.I).strip()
        if quarter is None:
            qm = QUARTER_RE.search(txt)
            if qm:
                quarter = _normalize_quarter(qm.group(1))
                period_at = (_cx, _cy)
        if game_clock is None and "-" not in txt:
            cm = CLOCK_MMSS_RE.search(txt) or CLOCK_DEC_RE.search(txt)
            if cm:
                val = cm.group(1)
                sec = _clock_to_seconds(val)
                if sec is not None and 0.0 <= sec <= 720.0:
                    game_clock = val
        # Detect adjacent (TEAM_ABBR, SCORE_INT) pairs on the scorebug row.
        # Require pure alphabetic token (rejects `1ST`/`2ND` ordinals and distorted `ES*` network logos!)
        txt_u = txt.upper().strip()
        if (
            txt_u.isalpha()
            and 2 <= len(txt_u) <= 3
            and txt_u not in IGNORED_HUD_TOKENS
            and not txt_u.startswith("ES")
        ):
            for nxt in tokens[idx + 1 : idx + 3]:
                if TEAM_CODE_RE.fullmatch(nxt[2].upper()):
                    break
                if abs(nxt[1] - _cy) > hud.shape[0] * 0.45:
                    continue
                if SCORE_INT_RE.match(nxt[2]):
                    pts = int(nxt[2])
                    if 0 <= pts <= 200:
                        team_scores.append((txt_u, pts))
                        break

    score_str: str | None = None
    score_left: int | None = None
    score_right: int | None = None
    team_left: str | None = None
    team_right: str | None = None
    if len(team_scores) >= 2:
        t1, s1 = team_scores[0]
        t2, s2 = team_scores[1]
        if t1 != t2:
            score_str = f"{t1} {s1} - {t2} {s2}"
            team_left, score_left = t1, s1
            team_right, score_right = t2, s2
    elif not team_scores and period_at is not None and game_clock is not None:
        # Scorebugs with team logos show only two numbers left of the period: [logo] 8 [logo] 3 1ST 10:10
        numbers = [
            int(txt) for cx, cy, txt, _sc in tokens
            if cx < period_at[0] and abs(cy - period_at[1]) <= hud.shape[0] * 0.15 and SCORE_INT_RE.match(txt)
        ]
        if len(numbers) == 2 and max(numbers) <= 200:
            score_left, score_right = numbers
            score_str = f"{score_left} - {score_right}"

    signals = sum(1 for x in (quarter, game_clock, score_str) if x is not None)
    return ScorebugReading(
        quarter=quarter,
        quarter_int=_quarter_to_int(quarter),
        game_clock=game_clock,
        clock_seconds=_clock_to_seconds(game_clock),
        score=score_str,
        score_left=score_left,
        score_right=score_right,
        team_left=team_left,
        team_right=team_right,
        has_scorebug=(signals >= 2 or (score_str is not None and signals >= 1)),
    )


def _dhash(gray: np.ndarray, hash_size: int = 8) -> np.ndarray:
    small = cv2.resize(gray, (hash_size + 1, hash_size), interpolation=cv2.INTER_AREA)
    return (small[:, 1:] > small[:, :-1]).ravel()


def _hsv_hist(frame: np.ndarray) -> np.ndarray:
    # Mask top 8% & bottom 16% broadcast HUD so static scorebugs do not dilute scene-cut detection
    h = frame.shape[0]
    active = frame[int(h * 0.08) : max(int(h * 0.08) + 1, int(h * 0.84)), :]
    hsv = cv2.cvtColor(active, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [16, 8], [0, 180, 0, 256])
    cv2.normalize(hist, hist)
    return hist


def _splice_time(path: Path, fps: float, previous: float, current: float) -> float:
    """Refine an OCR jump only when a single frame discontinuity stands out.

    A late clock reading can otherwise put the next basket in the set of
    calibration keyframes. Ignore the scorebug itself and ordinary camera pans.
    """
    if fps < 10 or current - previous < 4 / fps:
        return current
    first = round(max(previous, current - 2.0) * fps)
    last = round(current * fps)
    cap = cv2.VideoCapture(str(path))
    try:
        if not cap.isOpened() or not cap.set(cv2.CAP_PROP_POS_FRAMES, first):
            return current
        changes = []
        prev = None
        for _ in range(first, last + 1):
            ok, frame = cap.read()
            if not ok:
                return current
            crop = cv2.resize(frame, (192, 108), interpolation=cv2.INTER_AREA)[10:89]
            gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
            if prev is not None:
                changes.append(float(cv2.absdiff(gray, prev).mean()))
            prev = gray
    finally:
        cap.release()
    peak = int(np.argmax(changes))
    runner_up = sorted(changes)[-2]
    if changes[peak] >= max(32, 2.1 * float(np.median(changes)), 1.55 * runner_up):
        return round((first + peak + 1) / fps, 3)
    return current


def _consistent_clocks(samples: list[dict]) -> None:
    """Ignore isolated misreads from a corner scoreboard, including shot clocks."""
    readings = [(s["ts"], s["hud"]) for s in samples if s["hud"] and s["hud"].clock_seconds is not None]
    supported = set()
    for (t, a), (u, b) in zip(readings, readings[1:]):
        if u - t > 5 or max(a.clock_seconds, b.clock_seconds) > 720:
            continue
        if a.quarter_int and b.quarter_int and a.quarter_int != b.quarter_int:
            continue
        if -1 <= a.clock_seconds - b.clock_seconds <= u - t + 1.5:
            supported.update([t, u])
    for t, hud in readings:
        if t not in supported:
            hud.clock_seconds = hud.game_clock = None
            hud.has_scorebug = bool(hud.score)


def _highlight_huds(samples: list[dict]) -> list[ScorebugReading]:
    """Drop a previous shot's trailing clock at a two-cut transition."""
    huds = [s["hud"] for s in samples if s["hud"] is not None]
    clocks = [(i, s["ts"], s["hud"]) for i, s in enumerate(samples)
              if s["hud"] and s["hud"].clock_seconds is not None]
    if len(clocks) < 3:
        return huds
    (_, t, a), (start, u, b), (_, v, c) = clocks[:3]
    # A visual cut and the real splice can be closer than the minimum
    # shot length. Accept the second clock only with independent support.
    if (u - samples[0]["ts"] <= 1.5 and v - u <= 5
            and b.quarter_int and b.quarter_int == c.quarter_int
            and abs(a.clock_seconds - b.clock_seconds) > u - t + 6
            and -1 <= b.clock_seconds - c.clock_seconds <= v - u + 1.5):
        return [s["hud"] for s in samples[start:] if s["hud"] is not None]
    return huds


def detect_scenes_and_possessions(
    video_path: Path,
    *,
    start_time: float = 0.0,
    end_time: float | None = None,
    sample_fps: float = 2.0,
    cut_threshold: float = 0.46,
    min_segment_sec: float = 1.8,
    enable_scorebug_ocr: bool = True,
    highlight_teams: dict[str, str] | None = None,
    highlight: bool = False,
) -> list[DetectedSegment]:
    """Detect HUD-masked camera cuts, score/clock jumps, court visibility, replays, and candidate possessions."""
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"Cannot open video for scene detection: {video_path}")

    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    duration = (total_frames / fps) if (total_frames > 0 and fps > 0) else 0.0
    end_t = min(duration, end_time) if (end_time is not None and duration > 0) else (end_time or duration)

    if end_t <= start_time + 0.2:
        cap.release()
        return []

    step = max(1, int(round(fps / max(0.5, sample_fps))))
    start_frame = int(round(start_time * fps))
    end_frame = int(round(end_t * fps)) if end_t > 0 else total_frames
    if start_frame > 0:
        cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame)

    ocr_engine = None
    if enable_scorebug_ocr:
        try:
            from app.pipeline.ocr_identity import _get_rapidocr
            ocr_engine = _get_rapidocr()
        except Exception:
            ocr_engine = None

    samples: list[dict[str, Any]] = []
    idx = start_frame
    prev_hist: np.ndarray | None = None
    prev_gray: np.ndarray | None = None
    last_ocr_ts = -999.0
    ocr_interval_s = 4.0 if (end_t - start_time) > 25.0 else 2.5

    if highlight_teams:
        ocr_interval_s = 1.0

    # A highlight without a linked NBA game may have a stacked scoreboard
    # outside the center crop. Probe only until we locate the broadcast clock.
    probe_corner = highlight and not highlight_teams and end_t - start_time > 25
    corner = False
    try:
        while idx <= end_frame:
            if (idx - start_frame) % step != 0:
                if not cap.grab():
                    break
                idx += 1
                continue
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            small = cv2.resize(frame, (320, 180), interpolation=cv2.INTER_AREA)
            ts = round(idx / fps, 3)
            hist = _hsv_hist(small)
            h_s = small.shape[0]
            gray_active = cv2.cvtColor(small[int(h_s * 0.08) : int(h_s * 0.84), :], cv2.COLOR_BGR2GRAY)
            vis = estimate_court_visibility_ratio(small)
            dhash = _dhash(gray_active)

            hist_diff = 0.0
            motion_mag = 0.0
            if prev_hist is not None and prev_gray is not None:
                corr = float(cv2.compareHist(prev_hist, hist, cv2.HISTCMP_CORREL))
                hist_diff = max(0.0, 1.0 - corr)
                motion_mag = float(np.mean(cv2.absdiff(prev_gray, gray_active))) / 255.0

            hud: ScorebugReading | None = None
            if ocr_engine is not None and (ts - last_ocr_ts >= ocr_interval_s or hist_diff >= cut_threshold):
                if highlight_teams:
                    hud = parse_broadcast_scorebug(frame, ocr_engine=ocr_engine, region="right")
                    if not (hud.quarter_int and hud.game_clock):
                        wide = parse_broadcast_scorebug(frame, ocr_engine=ocr_engine, region="wide")
                        if wide.game_clock:
                            hud = wide
                elif corner:
                    hud = parse_broadcast_scorebug(frame, ocr_engine=ocr_engine, region="right")
                else:
                    hud = parse_broadcast_scorebug(frame, ocr_engine=ocr_engine)
                    if probe_corner:
                        if hud.quarter_int and hud.game_clock:
                            probe_corner = False
                        else:
                            right = parse_broadcast_scorebug(frame, ocr_engine=ocr_engine, region="right")
                            if right.quarter_int and right.game_clock and right.clock_seconds is not None and right.clock_seconds <= 720:
                                corner = True
                                hud = right
                                ocr_interval_s = 1.5
                last_ocr_ts = ts

            samples.append(
                {
                    "ts": ts,
                    "hist_diff": hist_diff,
                    "motion": motion_mag,
                    "vis": vis,
                    "dhash": dhash,
                    "hud": hud,
                }
            )
            prev_hist = hist
            prev_gray = gray_active
            idx += 1
    finally:
        cap.release()

    if not samples:
        return [
            DetectedSegment(
                clip_index=0,
                start_time=round(start_time, 3),
                end_time=round(end_t, 3),
                category="possession",
                court_visibility_ratio=0.5,
                is_replay=False,
                replay_of_index=None,
                classification_confidence=0.4,
                possession_complete=None,
            )
        ]

    if corner:
        _consistent_clocks(samples)

    # Identify shot boundaries from HUD-masked visual cuts AND verified broadcast clock/score jumps
    def _parse_score_tuple(sc_str: str | None) -> tuple[str, int, str, int] | None:
        if not sc_str:
            return None
        m = re.match(r"^([A-Z]{2,3})\s+(\d+)\s*-\s*([A-Z]{2,3})\s+(\d+)$", sc_str)
        if not m:
            return None
        return (m.group(1), int(m.group(2)), m.group(3), int(m.group(4)))

    cut_times: list[float] = [round(start_time, 3)]
    last_score_tup: tuple[str, int, str, int] | None = None
    last_clock_s: float | None = None
    last_clock_ts: float | None = None

    for s in samples:
        is_visual_cut = s["hist_diff"] >= cut_threshold
        is_broadcast_jump = False
        prior_read = last_clock_ts
        hud: ScorebugReading | None = s["hud"]
        continuous_clock = False
        if hud is not None:
            sc_tup = None if corner else _parse_score_tuple(hud.score)
            if sc_tup is not None:
                if last_score_tup is not None and sc_tup[0] == last_score_tup[0] and sc_tup[2] == last_score_tup[2]:
                    d1 = sc_tup[1] - last_score_tup[1]
                    d2 = sc_tup[3] - last_score_tup[3]
                    # Only split on monotonic score increase (avoids OCR glitch splits)
                    # A normal basket within a highlight is not itself a splice.
                    if d1 >= 0 and d2 >= 0 and (3 if highlight_teams else 0) < d1 + d2 <= 25:
                        is_broadcast_jump = True
                last_score_tup = sc_tup
            if hud.clock_seconds is not None:
                if last_clock_s is not None and last_clock_ts is not None:
                    elapsed_video = s["ts"] - last_clock_ts
                    clock_delta = last_clock_s - hud.clock_seconds
                    continuous_clock = -1 <= clock_delta <= elapsed_video + 2
                    jump = elapsed_video + 6.0 if highlight_teams or corner else max(25.0, elapsed_video + 18.0)
                    if clock_delta > jump or clock_delta < -10.0:
                        is_broadcast_jump = True
                last_clock_s = hud.clock_seconds
                last_clock_ts = s["ts"]

        if highlight_teams and is_visual_cut and continuous_clock:
            # A quick pan across the floor can change the entire color histogram.
            # A running broadcast clock is stronger evidence of continuity.
            is_visual_cut = False
        if (is_visual_cut or is_broadcast_jump) and (s["ts"] - cut_times[-1]) >= min_segment_sec:
            boundary = s["ts"]
            if (highlight_teams or corner) and is_broadcast_jump and prior_read is not None:
                boundary = _splice_time(video_path, fps, prior_read, boundary)
            if boundary - cut_times[-1] >= min_segment_sec:
                cut_times.append(boundary)

    min_tail = min_segment_sec if highlight_teams else 0.8
    if end_t - cut_times[-1] >= min_tail or len(cut_times) == 1:
        cut_times.append(round(end_t, 3))
    else:
        cut_times[-1] = round(end_t, 3)

    # Check whether this video is a broadcast with a persistent scorebug (helps flag scorebug-off replays!)
    hud_samples = [s["hud"] for s in samples if s["hud"] is not None]
    video_has_broadcast_hud = (
        len(hud_samples) >= 3
        and (sum(1 for h in hud_samples if h.has_scorebug) / len(hud_samples)) >= 0.35
    )

    segments: list[DetectedSegment] = []
    seg_hashes: list[np.ndarray] = []

    for ci in range(len(cut_times) - 1):
        st, et = cut_times[ci], cut_times[ci + 1]
        seg_samples = [s for s in samples if st <= s["ts"] < et]
        # Trim leading/trailing low-visibility close-up reaction shots (vis < 0.18) from live court clips
        if len(seg_samples) >= 4:
            live_idxs = [k for k, s in enumerate(seg_samples) if s["vis"] >= 0.18]
            if len(live_idxs) >= 2:
                first_l, last_l = live_idxs[0], live_idxs[-1]
                trim_tail = last_l < len(seg_samples) - 1
                if first_l > 0 or trim_tail:
                    seg_samples = seg_samples[first_l : last_l + 1]
                    if first_l > 0:
                        st = seg_samples[0]["ts"]
                    if trim_tail:
                        et = min(et, round(seg_samples[-1]["ts"] + step / fps, 3))
        dur = max(0.1, et - st)
        avg_vis = float(np.mean([s["vis"] for s in seg_samples])) if seg_samples else 0.0
        avg_motion = float(np.mean([s["motion"] for s in seg_samples])) if seg_samples else 0.0
        rep_hash = seg_samples[len(seg_samples) // 2]["dhash"] if seg_samples else np.zeros(64, dtype=bool)

        seg_huds = (_highlight_huds(seg_samples) if highlight and not highlight_teams
                    else [s["hud"] for s in seg_samples if s["hud"] is not None])
        seg_quarter = next((h.quarter for h in seg_huds if h.quarter), None)
        seg_quarter_int = next((h.quarter_int for h in seg_huds if h.quarter_int is not None), None)
        seg_clock = next((h.game_clock for h in seg_huds if h.game_clock), None)
        # A stacked, unlinked HUD can put fouls or timeouts beside the
        # team abbreviation. Its clock is usable, its score order is not.
        hud_with_score = None if corner else next((h for h in seg_huds if h.score), None)
        seg_score = hud_with_score.score if hud_with_score else None
        seg_score_away = hud_with_score.score_left if hud_with_score else None
        seg_score_home = hud_with_score.score_right if hud_with_score else None
        if highlight_teams:
            # Only use scores with a known orientation and from the clock reading.
            first = next((h for h in seg_huds if h.game_clock), None)
            seg_score_away = seg_score_home = None
            if first and first.team_left and first.team_right:
                scores = {first.team_left: first.score_left, first.team_right: first.score_right}
                seg_score_home = scores.get(highlight_teams["home"])
                seg_score_away = scores.get(highlight_teams["away"])
        seg_has_hud: bool | None = (
            any(h.has_scorebug for h in seg_huds) if seg_huds else None
        )

        is_replay = False
        replay_of: int | None = None
        cur_clk_s = _clock_to_seconds(seg_clock)
        for prev_i, prev_h in enumerate(seg_hashes):
            hamming = float(np.mean(rep_hash != prev_h))
            prev_clk_s = _clock_to_seconds(segments[prev_i].game_clock)
            # Two live broadcast clips with clearly different game clocks (>18s apart) are DIFFERENT plays, NOT replays!
            if cur_clk_s is not None and prev_clk_s is not None and abs(cur_clk_s - prev_clk_s) > 18.0:
                continue
            if hamming < 0.24 and not segments[prev_i].is_replay and avg_vis >= 0.18:
                is_replay = True
                replay_of = prev_i
                break
        if (
            not is_replay
            and video_has_broadcast_hud
            and seg_has_hud is False
            and avg_vis >= 0.22
            and segments
            and not segments[-1].is_replay
            and segments[-1].category in ("possession", "offensive_action", "shot_attempt")
        ):
            is_replay = True
            replay_of = len(segments) - 1

        if is_replay:
            category = "replay"
            complete = False
            conf = 0.74 if (video_has_broadcast_hud and seg_has_hud is False) else 0.68
        elif avg_vis < 0.15 or (video_has_broadcast_hud and seg_has_hud is False and avg_vis < 0.22):
            category = "dead_ball"
            complete = False
            conf = 0.74
        elif dur < 3.0:
            category = "shot_attempt" if avg_motion > 0.03 else "incomplete_possession"
            complete = False
            conf = 0.58
        elif dur < 6.0:
            category = "offensive_action"
            complete = None
            conf = 0.64
        else:
            category = "possession"
            complete = None
            conf = round(min(0.86, 0.56 + avg_vis * 0.34), 4)

        segments.append(
            DetectedSegment(
                clip_index=ci,
                start_time=round(st, 3),
                end_time=round(et, 3),
                category=category,
                court_visibility_ratio=round(avg_vis, 4),
                is_replay=is_replay,
                replay_of_index=replay_of,
                classification_confidence=conf,
                possession_complete=complete,
                quarter=seg_quarter,
                quarter_int=seg_quarter_int,
                game_clock=seg_clock,
                score=seg_score,
                score_away=seg_score_away,
                score_home=seg_score_home,
                has_scorebug=seg_has_hud,
            )
        )
        seg_hashes.append(rep_hash)

    # Highlight-splice incomplete possession check:
    # If segment k ends with NO score change and the next segment k+1 jumps >6s in game clock,
    # the highlight editor cut out the ending of segment k -> honestly tag `incomplete_possession`.
    for idx_s in range(len(segments) - 1):
        cur_s, nxt_s = segments[idx_s], segments[idx_s + 1]
        if cur_s.category not in ("possession", "offensive_action") or cur_s.is_replay:
            continue
        c0 = _clock_to_seconds(cur_s.game_clock)
        c1 = _clock_to_seconds(nxt_s.game_clock)
        if c0 is not None and c1 is not None:
            seg_len = cur_s.end_time - cur_s.start_time
            # Expected clock drop during segment is ~seg_len; excess jump >6s with same score = hard-cut incomplete play!
            same_score = (cur_s.score is not None and cur_s.score == nxt_s.score) or (
                cur_s.score_away is not None and cur_s.score_away == nxt_s.score_away and cur_s.score_home == nxt_s.score_home
            )
            if same_score and (c0 - c1) > (seg_len + 6.0):
                cur_s.possession_complete = False
                if seg_len < 6.5:
                    cur_s.category = "incomplete_possession"

    return segments
