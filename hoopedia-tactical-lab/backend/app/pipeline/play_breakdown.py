"""Trace a shot back to the last uninterrupted exchange, using track IDs, never names."""
from __future__ import annotations

from collections import Counter
from math import dist

from app.pipeline.action_recognizer import ActionStep

_STOPS = {"rebound", "turnover", "steal", "block"}


def _visible_defender(payload, attacker, at):
    """Only compare feet observed in the same frames. No credit/blame for a matchup."""
    sides = {t["track_id"]: t["team_side"] for t in payload["tracks"]
             if t.get("track_num", 0) > 0}
    frames = {}
    for tid, points in payload["trajectories"].items():
        if tid != attacker and sides.get(tid) != "defense":
            continue
        for p in points:
            ts = p["timestamp"]
            if (abs(ts - at) <= 0.23 and p["observation_state"] in ("observed", "manual")
                    and p["court_x"] is not None and p["court_y"] is not None):
                frames.setdefault(ts, {})[tid] = (p["court_x"], p["court_y"])
    nearest = {}
    for ts, frame in frames.items():
        if attacker not in frame or len(frame) < 3:
            continue
        xy = frame[attacker]
        ranked = sorted((dist(xy, pt), tid) for tid, pt in frame.items() if tid != attacker)
        if ranked[0][0] <= 9 and ranked[1][0] - ranked[0][0] >= 0.5:
            nearest[ts] = ranked[0]
    if len(nearest) < 3:
        return None
    ts = min(nearest, key=lambda t: abs(t - at))
    gap, tid = nearest[ts]
    votes = Counter(item[1] for item in nearest.values())
    if abs(ts - at) > 0.09 or votes[tid] < max(3, 0.7 * len(frames)):
        return None
    return {"track_id": tid, "distance_ft": round(gap, 1), "timestamp": ts, "frames": votes[tid]}


def build_play_breakdowns(payload: dict, steps: list[ActionStep]) -> list[dict]:
    """One candidate per shot. Never bridge a lost ball, shot, or unrelated pass."""
    players = {t["track_id"]: t for t in payload["tracks"]}
    sides = {tid: player["team_side"] for tid, player in players.items()}
    plays = []
    history = []
    for shot in steps:
        if shot.action in _STOPS:
            history = []
            continue
        if shot.action != "shot":
            history.append(shot)
            continue
        prior, history = history, []
        shooter = shot.actor_track_id
        if sides.get(shooter) != "offense" or shot.confidence < 0.5:
            continue

        def valid_pair(step):
            return (step.confidence >= 0.5 and step.actor_track_id != step.target_track_id
                    and sides.get(step.actor_track_id) == sides.get(step.target_track_id) == "offense")

        def controlled_by(tid, start, end):
            return not any(s.action == "hold_ball" and s.actor_track_id != tid
                           and s.start_time < end and s.end_time > start + 0.05 for s in prior)

        passes = [s for s in prior if s.action == "pass"]
        last = passes[-1] if passes else None
        catch = bool(last and valid_pair(last) and last.target_track_id == shooter
                     and 0 <= shot.start_time - last.end_time <= 1.3
                     and shot.details.get("shot_type") == "Catch and Shoot"
                     and controlled_by(shooter, last.end_time, shot.start_time))
        handler = last.actor_track_id if catch else shooter
        finish = last if catch else shot
        before = passes[:-1] if catch else passes
        boundary = before[-1].end_time if before else float("-inf")
        screen = next((s for s in reversed(prior) if s.action == "screen" and valid_pair(s)
                       and s.target_track_id == handler and boundary <= s.start_time < finish.start_time
                       and -0.15 <= finish.start_time - s.end_time <= 2.5
                       and controlled_by(handler, s.start_time, finish.start_time)
                       and any(h.action == "hold_ball" and h.actor_track_id == handler
                               and h.start_time <= s.end_time and h.end_time >= s.start_time for h in prior)), None)
        roles = []
        evidence = [shot]

        def role(step, key, tid, other=None):
            roles.append({"role": key, "track_id": tid, "other_track_id": other, "timestamp": step.start_time})

        if screen:
            evidence.append(screen)
            role(screen, "screener", screen.actor_track_id, handler)
            role(screen, "handler", handler, screen.actor_track_id)
            kind = ("screen_return" if shooter == screen.actor_track_id else "screen_pass") if catch else "screen_shot"
        elif catch:
            prev = before[-1] if before else None
            if last.details.get("is_handoff"):
                kind = "handoff"
            elif last.details.get("is_kickout"):
                kind = "drive_kick"
            elif (prev and valid_pair(prev) and prev.target_track_id == handler and prev.actor_track_id != shooter
                  and 0 <= last.start_time - prev.end_time <= 1.0
                  and controlled_by(handler, prev.end_time, last.start_time)):
                kind = "extra_pass"
                evidence.append(prev)
                role(prev, "first_pass", prev.actor_track_id, handler)
            else:
                kind = "catch_shoot"
        else:
            continue

        if catch:
            evidence.append(last)
            role(last, "handoff" if last.details.get("is_handoff") else "passer", handler, shooter)
        role(shot, "shooter", shooter)
        # Nearest visible defenders are observations, not assignments or a verdict on coverage.
        if screen:
            defender = _visible_defender(payload, handler, screen.start_time)
            if defender:
                roles.append({"role": "screen_defender", "other_track_id": handler, **defender})
        defender = _visible_defender(payload, shooter, shot.start_time)
        if defender:
            # Compare the same pair at release and pass, only if both observations
            # independently qualify. A different defender cannot inherit the gap.
            if catch and shot.start_time - last.start_time >= 0.45:
                earlier = _visible_defender(payload, shooter, last.start_time)
                if earlier and earlier["track_id"] == defender["track_id"]:
                    roles.append({"role": "pass_defender", "other_track_id": shooter, **earlier})
            roles.append({"role": "shot_defender", "other_track_id": shooter, **defender})
        for item in roles:
            player = players[item["track_id"]]
            item["display_name"] = player.get("display_name")
            item["identity_confirmed"] = bool(player.get("is_confirmed"))
            item["other_display_name"] = players.get(item.get("other_track_id"), {}).get("display_name")
        plays.append({
            "kind": kind, "start_time": min(e.start_time for e in evidence), "end_time": shot.end_time,
            "step_ids": sorted(e.seq for e in evidence), "roles": roles,
            "catch_to_shot_s": round(shot.start_time - last.end_time, 2) if catch else None,
            "shot_zone": shot.details.get("shot_zone"), "shot_made": shot.details.get("shot_made"),
        })
    return plays
