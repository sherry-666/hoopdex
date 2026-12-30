"""Stage 13 & Phase 4: Tactical Analytics Engine (Team Tactical DNA, Player Tactical Profile,
Possession Library Search, Dashboard Stats) with STRICT sample-bias enforcement.

Product Integrity Rules (Section 20):
1. Replays (`is_replay=True`) are ALWAYS excluded from statistical counts.
2. When samples include `HIGHLIGHTS` (or `SINGLE_POSSESSION` / `UNKNOWN`), official PPP,
   true season usage rate, and true defensive PPP Allowed are BLOCKED (returned as `null`),
   and a prominent sample-bias warning is returned.
3. Multi-label tactic frequency (sum can exceed 100%) is strictly separated from mutually
   exclusive finishing play type shares (sum <= 100% including explicit `Unknown`).
4. `Unknown` classifications are tracked explicitly alongside recognition coverage rate;
   missing values are NEVER coerced to zero.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from sqlalchemy.orm import Session

from app.pipeline.formations import formation_summary
from app.models import (
    DefensiveAction,
    Game,
    OffensiveAction,
    Player,
    PlayerTacticalRole,
    Possession,
    ShotEvent,
    TacticalClassification,
    Team,
    Video,
)


OFFICIAL_SOURCE_TYPES = {"FULL_GAME", "CONTINUOUS_PARTIAL_GAME"}

HIGHLIGHTS_WARNING_ZH = "当前数据来自比赛集锦或非连续样本，存在明显选择偏差，仅代表所上传片段，不可视为球队真实战术使用率或真实 PPP。"
HIGHLIGHTS_WARNING_EN = "Current sample includes highlights or non-continuous clips with selection bias. Metrics reflect uploaded clips only and must NOT be interpreted as true team usage or PPP."


def _eligible_for_ppp(p: Possession) -> bool:
    return (
        p.source_type in OFFICIAL_SOURCE_TYPES
        and not p.is_replay
        and p.possession_complete is True
        and p.review_status in ("confirmed", "corrected")
        and p.points_scored is not None
    )


def _classify_sample_eligibility(possessions: list[Possession]) -> dict[str, Any]:
    source_counts = Counter(p.source_type for p in possessions)
    total = len(possessions)
    eligible_official = [p for p in possessions if _eligible_for_ppp(p)]
    has_highlights_or_biased = any(s not in OFFICIAL_SOURCE_TYPES for s in source_counts.keys())
    official_ppp_allowed = len(eligible_official) > 0 and not has_highlights_or_biased

    return {
        "total_possessions_deduped": total,
        "eligible_official_possessions": len(eligible_official),
        "source_breakdown": dict(source_counts),
        "contains_highlights_or_unverified_sources": has_highlights_or_biased,
        "official_efficiency_eligible": official_ppp_allowed,
        "bias_warning_zh": HIGHLIGHTS_WARNING_ZH if has_highlights_or_biased else None,
        "bias_warning_en": HIGHLIGHTS_WARNING_EN if has_highlights_or_biased else None,
    }


def compute_team_tactical_dna(db: Session, team_id: str) -> dict[str, Any]:
    team = db.get(Team, team_id)
    if not team:
        # Also allow lookup by abbreviation
        team = db.query(Team).filter(Team.abbreviation == team_id.upper()).first()
    if not team:
        raise ValueError(f"Team not found: {team_id}")

    off_poss = (
        db.query(Possession)
        .filter(Possession.offensive_team_id == team.id, Possession.is_replay == False)  # noqa: E712
        .all()
    )
    def_poss = (
        db.query(Possession)
        .filter(Possession.defensive_team_id == team.id, Possession.is_replay == False)  # noqa: E712
        .all()
    )

    off_ids = [p.id for p in off_poss]
    def_ids = [p.id for p in def_poss]

    off_tactics = (
        db.query(TacticalClassification)
        .filter(TacticalClassification.possession_id.in_(off_ids), TacticalClassification.is_active == True)  # noqa: E712
        .all()
        if off_ids
        else []
    )
    def_tactics = (
        db.query(TacticalClassification)
        .filter(TacticalClassification.possession_id.in_(def_ids), TacticalClassification.is_active == True)  # noqa: E712
        .all()
        if def_ids
        else []
    )
    off_actions = db.query(OffensiveAction).filter(OffensiveAction.possession_id.in_(off_ids)).all() if off_ids else []
    def_actions = db.query(DefensiveAction).filter(DefensiveAction.possession_id.in_(def_ids)).all() if def_ids else []
    off_roles = db.query(PlayerTacticalRole).filter(PlayerTacticalRole.possession_id.in_(off_ids), PlayerTacticalRole.side == "offense").all() if off_ids else []

    off_sample = _classify_sample_eligibility(off_poss)
    def_sample = _classify_sample_eligibility(def_poss)
    n_off = len(off_poss)
    n_def = len(def_poss)

    # Offensive DNA
    alignment_counts = Counter(tc.offensive_alignment or "Unknown" for tc in off_tactics)
    system_counts = Counter(tc.offensive_system or "Unknown" for tc in off_tactics)
    finish_counts = Counter(tc.finishing_play_type or "Unknown" for tc in off_tactics)

    # Multi-label action usage: possessions containing action / n_off
    action_poss_map: dict[str, set[str]] = defaultdict(set)
    action_occ_counts: Counter[str] = Counter()
    for oa in off_actions:
        action_poss_map[oa.action_type].add(oa.possession_id)
        action_occ_counts[oa.action_type] += 1

    action_stats = [
        {
            "action": act,
            "occurrences": int(action_occ_counts[act]),
            "possessions_with_action": len(pids),
            "clip_possession_share": round(len(pids) / n_off, 4) if n_off > 0 else None,
            "actions_per_100_possessions": round(action_occ_counts[act] / n_off * 100.0, 2) if n_off > 0 else None,
        }
        for act, pids in sorted(action_poss_map.items(), key=lambda kv: -len(kv[1]))
    ]

    # Official PPP by finishing play type ONLY if official_efficiency_eligible
    poss_by_id = {p.id: p for p in off_poss}
    finishing_distribution = []
    for ftype, cnt in finish_counts.most_common():
        ppp_val = None
        if off_sample["official_efficiency_eligible"]:
            matched_p = [
                poss_by_id[tc.possession_id]
                for tc in off_tactics
                if (tc.finishing_play_type or "Unknown") == ftype
                and tc.possession_id in poss_by_id
                and _eligible_for_ppp(poss_by_id[tc.possession_id])
            ]
            if matched_p:
                ppp_val = round(sum(int(p.points_scored or 0) for p in matched_p) / len(matched_p), 3)
        finishing_distribution.append(
            {
                "label": ftype,
                "count": cnt,
                "clip_share": round(cnt / n_off, 4) if n_off > 0 else None,
                "official_ppp": ppp_val,
            }
        )

    off_unknown_count = alignment_counts.get("Unknown", 0)
    off_coverage = round(1.0 - (off_unknown_count / max(1, len(off_tactics))), 4) if off_tactics else None

    # Defensive DNA
    base_def_counts = Counter(tc.base_defense or "Unknown" for tc in def_tactics)
    form_counts = Counter(tc.defensive_formation or "None/N/A" for tc in def_tactics)
    cov_counts = Counter(tc.screen_coverage or "None/Unknown" for tc in def_tactics)
    help_counts = Counter(da.label for da in def_actions if da.category == "help_defense")
    breakdown_counts = Counter(da.label for da in def_actions if da.category == "breakdown")

    def_ppp_allowed = None
    if def_sample["official_efficiency_eligible"]:
        scored_list = [int(p.points_scored) for p in def_poss if _eligible_for_ppp(p)]
        if scored_list:
            def_ppp_allowed = round(sum(scored_list) / len(scored_list), 3)

    top_participants = Counter(r.player_name for r in off_roles).most_common(10)

    return {
        "team": {
            "id": team.id,
            "nba_team_id": team.nba_team_id,
            "abbreviation": team.abbreviation,
            "name": team.name,
            "name_zh": team.name_zh,
            "primary_color": team.primary_color,
        },
        "offensive_sample": off_sample,
        "defensive_sample": def_sample,
        "formation_analysis": {
            "offense": formation_summary((t.structured_json.get("formation_analysis") for t in off_tactics), "offense"),
            "defense": formation_summary((t.structured_json.get("formation_analysis") for t in def_tactics), "defense"),
        },
        "offensive_dna": {
            "recognition_coverage": off_coverage,
            "unknown_count": off_unknown_count,
            "alignments": [{"label": k, "count": v, "clip_share": round(v / n_off, 4) if n_off else None} for k, v in alignment_counts.most_common()],
            "systems": [{"label": k, "count": v, "clip_share": round(v / n_off, 4) if n_off else None} for k, v in system_counts.most_common()],
            "multi_label_actions": action_stats,
            "mutually_exclusive_finishing": finishing_distribution,
            "top_participants": [{"player_name": name, "role_appearances": cnt} for name, cnt in top_participants],
        },
        "defensive_dna": {
            "official_ppp_allowed": def_ppp_allowed,
            "base_defense": [{"label": k, "count": v, "clip_share": round(v / n_def, 4) if n_def else None} for k, v in base_def_counts.most_common()],
            "formations": [{"label": k, "count": v, "clip_share": round(v / n_def, 4) if n_def else None} for k, v in form_counts.most_common()],
            "screen_coverages": [{"label": k, "count": v, "clip_share": round(v / n_def, 4) if n_def else None} for k, v in cov_counts.most_common()],
            "help_defense": [{"label": k, "count": v} for k, v in help_counts.most_common()],
            "breakdowns": [{"label": k, "count": v} for k, v in breakdown_counts.most_common()],
        },
    }


def compute_player_tactical_profile(db: Session, player_id_or_name: str) -> dict[str, Any]:
    player = db.get(Player, player_id_or_name)
    if not player and player_id_or_name.isdigit():
        player = db.query(Player).filter(Player.nba_player_id == int(player_id_or_name)).first()

    if player:
        roles = db.query(PlayerTacticalRole).filter(
            (PlayerTacticalRole.player_id == player.id) | (PlayerTacticalRole.player_name == player.full_name)
        ).all()
        display_name = player.full_name
        team = db.get(Team, player.team_id) if player.team_id else None
    else:
        roles = db.query(PlayerTacticalRole).filter(PlayerTacticalRole.player_name == player_id_or_name).all()
        display_name = player_id_or_name
        team = None

    poss_ids = list({r.possession_id for r in roles})
    possessions = (
        db.query(Possession)
        .filter(Possession.id.in_(poss_ids), Possession.is_replay == False)  # noqa: E712
        .all()
        if poss_ids
        else []
    )
    valid_pid_set = {p.id for p in possessions}
    roles = [r for r in roles if r.possession_id in valid_pid_set]

    sample_meta = _classify_sample_eligibility(possessions)
    off_role_counts = Counter(r.role for r in roles if r.side == "offense")
    def_role_counts = Counter(r.role for r in roles if r.side == "defense")

    # Find common P&R partners (co-occurring Screener / Ball Handler in same possession)
    partner_counts: Counter[str] = Counter()
    if valid_pid_set:
        co_roles = db.query(PlayerTacticalRole).filter(PlayerTacticalRole.possession_id.in_(valid_pid_set)).all()
        by_poss: dict[str, list[PlayerTacticalRole]] = defaultdict(list)
        for cr in co_roles:
            by_poss[cr.possession_id].append(cr)
        for pid, plist in by_poss.items():
            my_roles = {r.role for r in plist if r.player_name == display_name or (player and r.player_id == player.id)}
            if my_roles & {"Primary Ball Handler", "Screener", "Roller", "Popper"}:
                for other in plist:
                    if other.player_name != display_name and other.side == "offense" and other.role in ("Primary Ball Handler", "Screener", "Roller", "Popper"):
                        partner_counts[other.player_name] += 1

    clips = [
        {
            "possession_id": p.id,
            "code": p.code,
            "video_id": p.video_id,
            "start_time": p.start_time,
            "end_time": p.end_time,
            "source_type": p.source_type,
            "review_status": p.review_status,
            "roles": sorted({r.role for r in roles if r.possession_id == p.id}),
        }
        for p in possessions
    ]

    n_poss = len(possessions)
    return {
        "player": {
            "id": player.id if player else None,
            "nba_player_id": player.nba_player_id if player else None,
            "name": display_name,
            "jersey_number": player.jersey_number if player else None,
            "team_abbreviation": team.abbreviation if team else None,
        },
        "sample": sample_meta,
        "summary_counts": {
            "possessions_involved": n_poss,
            "ball_handler_possessions": off_role_counts.get("Primary Ball Handler", 0) + off_role_counts.get("Secondary Ball Handler", 0),
            "screener_count": off_role_counts.get("Screener", 0),
            "roller_count": off_role_counts.get("Roller", 0) + off_role_counts.get("Short Roller", 0),
            "cutter_count": off_role_counts.get("Cutter", 0),
            "playmaker_count": off_role_counts.get("Playmaker", 0) + off_role_counts.get("Point Center", 0),
            "help_defense_count": def_role_counts.get("Help Defender", 0) + def_role_counts.get("Low Man", 0) + def_role_counts.get("Nail Defender", 0),
        },
        "offensive_roles": [{"role": k, "count": v, "clip_share": round(v / n_poss, 4) if n_poss else None} for k, v in off_role_counts.most_common()],
        "defensive_roles": [{"role": k, "count": v, "clip_share": round(v / n_poss, 4) if n_poss else None} for k, v in def_role_counts.most_common()],
        "common_pnr_partners": [{"player_name": k, "count": v} for k, v in partner_counts.most_common(8)],
        "clips": clips,
    }


def search_possession_library(
    db: Session,
    *,
    team_id: str | None = None,
    opponent_id: str | None = None,
    player_name: str | None = None,
    offensive_alignment: str | None = None,
    offensive_system: str | None = None,
    offensive_action: str | None = None,
    base_defense: str | None = None,
    screen_coverage: str | None = None,
    review_status: str | None = None,
    possession_complete: bool | None = None,
    shot_made: bool | None = None,
    min_confidence: float | None = None,
    include_replays: bool = False,
) -> dict[str, Any]:
    q = db.query(Possession)
    if not include_replays:
        q = q.filter(Possession.is_replay == False)  # noqa: E712
    if team_id:
        q = q.filter(Possession.offensive_team_id == team_id)
    if opponent_id:
        q = q.filter(Possession.defensive_team_id == opponent_id)
    if review_status:
        q = q.filter(Possession.review_status == review_status)
    if possession_complete is not None:
        q = q.filter(Possession.possession_complete == possession_complete)

    possessions = q.order_by(Possession.created_at.desc()).all()
    if not possessions:
        return {"items": [], "sample": _classify_sample_eligibility([])}

    pids = [p.id for p in possessions]
    tactics_by_pid = {
        tc.possession_id: tc
        for tc in db.query(TacticalClassification)
        .filter(TacticalClassification.possession_id.in_(pids), TacticalClassification.is_active == True)  # noqa: E712
        .all()
    }
    actions_by_pid: dict[str, list[str]] = defaultdict(list)
    for oa in db.query(OffensiveAction).filter(OffensiveAction.possession_id.in_(pids)).all():
        actions_by_pid[oa.possession_id].append(oa.action_type)
    roles_by_pid: dict[str, list[str]] = defaultdict(list)
    for r in db.query(PlayerTacticalRole).filter(PlayerTacticalRole.possession_id.in_(pids)).all():
        roles_by_pid[r.possession_id].append(r.player_name)
    shots_by_pid = {
        s.possession_id: s for s in db.query(ShotEvent).filter(ShotEvent.possession_id.in_(pids)).all()
    }
    teams = {t.id: t for t in db.query(Team).all()}
    videos = {v.id: v for v in db.query(Video).all()}

    filtered_poss: list[Possession] = []
    items: list[dict[str, Any]] = []
    for p in possessions:
        tc = tactics_by_pid.get(p.id)
        acts = actions_by_pid.get(p.id, [])
        pnames = roles_by_pid.get(p.id, [])
        sh = shots_by_pid.get(p.id)

        if offensive_alignment and (not tc or tc.offensive_alignment != offensive_alignment):
            continue
        if offensive_system and (not tc or tc.offensive_system != offensive_system):
            continue
        if offensive_action and offensive_action not in acts:
            continue
        if base_defense and (not tc or tc.base_defense != base_defense):
            continue
        if screen_coverage and (not tc or tc.screen_coverage != screen_coverage):
            continue
        if player_name and not any(player_name.lower() in n.lower() for n in pnames):
            continue
        if shot_made is not None and (not sh or sh.shot_made != shot_made):
            continue
        if min_confidence is not None and (not tc or (tc.tactical_confidence or 0.0) < min_confidence):
            continue

        filtered_poss.append(p)
        off_t = teams.get(p.offensive_team_id or "")
        def_t = teams.get(p.defensive_team_id or "")
        vid = videos.get(p.video_id)
        items.append(
            {
                "id": p.id,
                "code": p.code,
                "video_id": p.video_id,
                "video_title": vid.title if vid else "",
                "source_type": p.source_type,
                "start_time": p.start_time,
                "end_time": p.end_time,
                "offensive_team": off_t.abbreviation if off_t else None,
                "defensive_team": def_t.abbreviation if def_t else None,
                "offensive_alignment": tc.offensive_alignment if tc else "Unknown",
                "offensive_system": tc.offensive_system if tc else "Unknown",
                "offensive_actions": list(dict.fromkeys(acts)),
                "finishing_play_type": tc.finishing_play_type if tc else "Unknown",
                "base_defense": tc.base_defense if tc else "Unknown",
                "screen_coverage": tc.screen_coverage if tc else None,
                "tactical_confidence": tc.tactical_confidence if tc else None,
                "review_status": p.review_status,
                "possession_complete": p.possession_complete,
                "points_scored": p.points_scored,
                "shot_made": sh.shot_made if sh else None,
                "players": sorted(set(pnames)),
            }
        )

    return {"items": items, "sample": _classify_sample_eligibility(filtered_poss)}
