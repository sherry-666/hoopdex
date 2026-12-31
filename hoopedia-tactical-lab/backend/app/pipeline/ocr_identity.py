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
from app.pipeline.jersey_numbers import number_of
from app.pipeline.tracker import ActiveTrack

JERSEY_NUM_RE = re.compile(r"\b(\d{1,2})\b")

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
        # Three sessions share the CPU with tracking. Default per-core worker
        # pools oversubscribe containers with a much smaller CPU quota.
        _OCR_ENGINE = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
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


def read_jersey_number_votes(crops: list[np.ndarray]) -> tuple[str | None, float, dict[str, float]]:
    """Run RapidOCR across torso crops, for tracks on which the detector never found the number itself."""
    ocr = _get_rapidocr()
    if ocr is None or not crops:
        return (None, 0.0, {})

    votes: dict[str, float] = defaultdict(float)
    vote_counts: dict[str, int] = defaultdict(int)
    max_single_score: dict[str, float] = defaultdict(float)

    ranked_crops = sorted(
        [c for c in crops if c is not None and c.size > 0 and c.shape[0] >= 24 and c.shape[1] >= 14],
        key=lambda c: c.shape[0] * c.shape[1],
        reverse=True,
    )[:4]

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
    jersey_conflict: bool = False,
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

    num: str | None = None
    ocr_conf = 0.0
    votes: dict[str, float] = {}
    if run_ocr:
        num, ocr_conf, votes = number_of(track.points, roster=set(own_by_norm) if len(own_by_norm) >= 5 else None)
        if not any(p.number_read is not None for p in track.points):
            num, ocr_conf, votes = read_jersey_number_votes(track.torso_crops)

    # Preserve the raw votes for review without propagating a later player's
    # number or roster name through a suspected identity switch.
    if jersey_conflict:
        num = None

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


def match_unassigned_rosters(rows, rosters, home, away, *, clusters=None) -> None:
    """Name OCR candidates within this clip when jersey colors are unknown.

    A number unique to one roster votes for the orientation of the two
    clusters. Require independent, simultaneous evidence for both sides.
    Never carry this inference to another possession or to the lineup.
    """
    if not home or not away or home == away:
        return
    by_team = {}
    for team in (home, away):
        numbers = defaultdict(list)
        for player in rosters.get(team, []):
            jersey = _norm_jersey(player.get("jersey_number"))
            if jersey and player.get("player_id"):
                numbers[jersey].append(player)
        if len(numbers) < 5:
            return
        by_team[team] = numbers

    candidates = []
    anchors = []
    for ident, track in rows:
        # Before possession is known the classifier's two labels are
        # arbitrary uniform groups. Do not turn them into offensive roles.
        group = clusters.get(track.track_num) if clusters is not None else track.team_side
        if group not in ("offense", "defense"):
            continue
        if ident.is_confirmed or track.team_id or ident.team_id or ident.player_id:
            return
        if ident.source != "ocr" or not ident.jersey_number:
            continue
        number = _norm_jersey(ident.jersey_number)
        votes = ident.ocr_votes_json or {}
        support = votes.get(ident.jersey_number, 0)
        if support < 3 or support < 0.75 * sum(votes.values()):
            continue
        owners = [team for team, roster in by_team.items() if number in roster]
        if not owners:
            continue
        candidates.append((ident, track, number, group))
        if len(owners) == 1 and len(by_team[owners[0]][number]) == 1:
            anchors.append((track, group, owners[0]))

    teams = {group: team for _, group, team in anchors}
    if len(set(teams.values())) != 2 or any(teams[group] != team for _, group, team in anchors):
        return

    # Require simultaneous anchors from opposite groups. Never fill a
    # name from a different stint, even if the uniform color matches.
    windows = [
        (max(a.start_time, b.start_time), min(a.end_time, b.end_time))
        for a, group_a, _ in anchors if group_a == "offense"
        for b, group_b, _ in anchors if group_b == "defense"
    ]
    for ident, track, number, group in candidates:
        if not any(min(end, track.end_time) - max(start, track.start_time) >= 0.4
                   for start, end in windows):
            continue
        if any(other is not track and g == group and n == number
               and min(track.end_time, other.end_time) - max(track.start_time, other.start_time) > 0.3
               for _, other, n, g in candidates):
            continue
        team = teams[group]
        matches = by_team[team].get(number, [])
        if len(matches) != 1:
            continue
        player = matches[0]
        ident.display_name = player["full_name"]
        ident.player_id = player["player_id"]
        # Save only an unconfirmed OCR suggestion. A track's team is
        # authoritative for manual edits and reruns, so leave it alone.
        ident.team_id = team
