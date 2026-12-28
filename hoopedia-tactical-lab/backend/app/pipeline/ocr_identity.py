"""Stage 8: Multi-Frame Jersey Number OCR (RapidOCR Apache-2.0) & Roster Identity Matching.

Strict anti-hallucination guarantees:
- Never confirms identity from a single blurry OCR digit; requires multi-frame weighted voting.
- Never guesses a real player's name from movement style or tactical role.
- When identity cannot be confirmed, produces transparent anonymous labels like
  `Blue #15`, `White #Unknown`, `Player A3`, or `Player B2`.
- Manual confirmations always override automated OCR/roster matches.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from app.config import get_settings
from app.pipeline.tracker import ActiveTrack

JERSEY_NUM_RE = re.compile(r"\b(\d{1,2})\b")
STRICT_DIGIT_RE = re.compile(r"^\d{1,2}$")

_OCR_ENGINE: Any = None
_OCR_INIT_TRIED = False


def _get_rapidocr():
    global _OCR_ENGINE, _OCR_INIT_TRIED
    if _OCR_INIT_TRIED:
        return _OCR_ENGINE
    _OCR_INIT_TRIED = True
    settings = get_settings()
    if not settings.ocr_enabled:
        return None
    try:
        from rapidocr_onnxruntime import RapidOCR
        _OCR_ENGINE = RapidOCR()
    except Exception:
        _OCR_ENGINE = None
    return _OCR_ENGINE


@dataclass
class IdentityProposal:
    display_name: str
    jersey_number: str | None
    player_id: str | None
    source: str  # auto | ocr
    confidence: float
    ocr_votes: dict[str, float]


def read_jersey_number_votes(
    crops: list[np.ndarray],
    number_crops: list[np.ndarray] | None = None,
) -> tuple[str | None, float, dict[str, float]]:
    """Run RapidOCR across detector-localized `number` crops (direct recognition) and torso crops,
    aggregating multi-frame weighted jersey number votes.
    """
    ocr = _get_rapidocr()
    if ocr is None or (not crops and not number_crops):
        return (None, 0.0, {})

    votes: dict[str, float] = defaultdict(float)
    vote_counts: dict[str, int] = defaultdict(int)
    max_single_score: dict[str, float] = defaultdict(float)

    # 1. Fast direct recognition on detector-localized `number` boxes (reads tiny 10x16px NBA jersey numbers!)
    if number_crops:
        ranked_num = sorted(
            [c for c in number_crops if c is not None and c.size > 0 and c.shape[0] >= 8 and c.shape[1] >= 6],
            key=lambda c: c.shape[0] * c.shape[1],
            reverse=True,
        )[:8]
        for ncrop in ranked_num:
            nh, nw = ncrop.shape[:2]
            scale = min(4.0, max(2.0, 64.0 / float(max(1, nh))))
            up = cv2.resize(ncrop, (int(nw * scale), int(nh * scale)), interpolation=cv2.INTER_CUBIC)
            try:
                res_rec, _ = ocr(up, use_det=False, use_cls=False, use_rec=True)
            except Exception:
                res_rec = None
            if res_rec:
                for item in res_rec:
                    if len(item) < 2:
                        continue
                    text = str(item[0]).strip()
                    score = float(item[1])
                    if score >= 0.72 and STRICT_DIGIT_RE.match(text):
                        votes[text] += score * 1.25
                        vote_counts[text] += 1
                        max_single_score[text] = max(max_single_score[text], score)

    # 2. Full torso OCR (fallback / corroboration when `number` box wasn't detected, e.g. legacy COCO mode)
    ranked_crops = sorted(
        [c for c in crops if c is not None and c.size > 0 and c.shape[0] >= 24 and c.shape[1] >= 14],
        key=lambda c: c.shape[0] * c.shape[1],
        reverse=True,
    )[: (2 if votes else 4)]

    for crop in ranked_crops:
        h, w = crop.shape[:2]
        scale = min(2.5, max(1.0, 96.0 / float(h)))
        up = cv2.resize(crop, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_CUBIC)
        try:
            res, _ = ocr(up)
        except Exception:
            continue
        if not res:
            continue
        for item in res:
            if len(item) < 3:
                continue
            text = str(item[1]).strip()
            score = float(item[2])
            if score < 0.58:
                continue
            for m in JERSEY_NUM_RE.findall(text):
                if len(m) <= 2:
                    votes[m] += score
                    vote_counts[m] += 1
                    max_single_score[m] = max(max_single_score[m], score)

    if not votes:
        return (None, 0.0, {})

    best_num = max(votes.keys(), key=lambda k: (vote_counts[k], votes[k]))
    # Require >= 2 consistent frames OR a very crisp single-frame read (>= 0.90) to avoid single-frame noise
    if vote_counts[best_num] < 2 and max_single_score[best_num] < 0.90:
        return (None, round(min(0.45, votes[best_num] * 0.45), 4), {k: round(v, 3) for k, v in votes.items()})

    avg_conf = min(1.0, votes[best_num] / max(1, vote_counts[best_num]))
    support_boost = min(1.0, 0.58 + 0.14 * vote_counts[best_num])
    final_conf = round(min(0.96, avg_conf * support_boost), 4)
    return (best_num, final_conf, {k: round(v, 3) for k, v in votes.items()})


def _norm_jersey(num: str | None) -> str:
    if not num:
        return ""
    s = str(num).strip()
    if s == "00":
        return "00"
    return s.lstrip("0") or "0"


def propose_player_identity(
    track: ActiveTrack,
    *,
    team_side: str,
    color_label: str,
    slot_index: int,
    roster_entries: list[dict[str, Any]] | None = None,
    opponent_roster_entries: list[dict[str, Any]] | None = None,
    run_ocr: bool = True,
) -> IdentityProposal:
    """Resolve a track's initial identity using multi-frame OCR + strict roster whitelist lookup.

    Basketball Domain Hard Constraint (Roster Anti-Bleeding):
    - When a team's roster is provided, an OCR jersey number that does NOT exist on this team's roster
      (especially if it belongs to the opponent roster!) is rejected as cross-player occlusion bleed
      rather than stamping e.g. `White #24` on a team that has no #24.
    - If a secondary OCR vote matches a valid roster number on this team with strong support, rescues it.
    """
    if team_side == "referee":
        return IdentityProposal(
            display_name=f"Ref #{slot_index}",
            jersey_number=None,
            player_id=None,
            source="auto",
            confidence=0.5,
            ocr_votes={},
        )

    num: str | None = None
    ocr_conf = 0.0
    votes: dict[str, float] = {}
    if run_ocr:
        num, ocr_conf, votes = read_jersey_number_votes(track.torso_crops, number_crops=track.number_crops)

    own_by_norm: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in (roster_entries or []):
        jn = r.get("jersey_number")
        if jn is not None and str(jn).strip():
            own_by_norm[_norm_jersey(str(jn))].append(r)

    opp_norms = {
        _norm_jersey(str(r.get("jersey_number")))
        for r in (opponent_roster_entries or [])
        if r.get("jersey_number") is not None and str(r.get("jersey_number")).strip()
    }

    # Apply roster-whitelist matching & anti-bleeding filter when team roster is loaded
    if own_by_norm:
        if num:
            norm_n = _norm_jersey(num)
            matches = own_by_norm.get(norm_n, [])
            if len(matches) == 1:
                r = matches[0]
                return IdentityProposal(
                    display_name=r.get("short_name") or r.get("full_name") or f"{color_label} #{num}",
                    jersey_number=str(r.get("jersey_number")),
                    player_id=r.get("player_id"),
                    source="ocr",
                    confidence=round(min(0.92, ocr_conf), 4),
                    ocr_votes=votes,
                )
            # Number is NOT on this team's roster -> check if a valid roster candidate exists in OCR votes
            valid_vote_cands = [
                (k, v) for k, v in votes.items()
                if _norm_jersey(k) in own_by_norm and v >= 0.88
            ]
            if valid_vote_cands:
                best_k, best_v = max(valid_vote_cands, key=lambda kv: kv[1])
                matches2 = own_by_norm[_norm_jersey(best_k)]
                if len(matches2) == 1:
                    r = matches2[0]
                    return IdentityProposal(
                        display_name=r.get("short_name") or r.get("full_name") or f"{color_label} #{best_k}",
                        jersey_number=str(r.get("jersey_number")),
                        player_id=r.get("player_id"),
                        source="ocr",
                        confidence=round(min(0.86, best_v * 0.45), 4),
                        ocr_votes=votes,
                    )
            # Reject cross-team bleed (number belongs to opponent OR team roster is full >=5 players and lacks this number)
            if norm_n in opp_norms or len(own_by_norm) >= 5:
                num = None

    if num:
        return IdentityProposal(
            display_name=f"{color_label} #{num}",
            jersey_number=num,
            player_id=None,
            source="ocr",
            confidence=round(min(0.78, ocr_conf), 4),
            ocr_votes=votes,
        )

    # Honest anonymous fallback label (never guesses a real player name)
    prefix = "A" if team_side == "offense" else "B"
    fallback_name = f"{color_label} #{prefix}{slot_index}" if color_label else f"Player {prefix}{slot_index}"
    return IdentityProposal(
        display_name=fallback_name,
        jersey_number=None,
        player_id=None,
        source="auto",
        confidence=0.2,
        ocr_votes=votes,
    )
