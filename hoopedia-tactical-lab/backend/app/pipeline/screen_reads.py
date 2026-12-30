"""Ball screens and local defensive reactions, on the standardized (attack right) court.

These are review candidates. A gap in the four tracks cannot establish a switch.
All distances are feet and all windows are in video seconds.
"""
from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from itertools import permutations
from math import dist, isfinite
from statistics import median

import pandas as pd

Point = tuple[float, float]
Frame = dict[str, Point]


def _pair(off: Frame, defense: Frame, h: str, s: str):
    """Two distinct defenders, while the attackers are still separated."""
    if h not in off or s not in off or dist(off[h], off[s]) < 5:
        return None
    costs = sorted((dist(off[h], defense[a]) + dist(off[s], defense[b]), a, b)
                   for a, b in permutations(defense, 2))
    if not costs or costs[1][0] - costs[0][0] < 1:
        return None
    _, a, b = costs[0]
    if dist(off[h], defense[a]) > 7.5 or dist(off[s], defense[b]) > 12:
        return None
    # Do not assign a third attacker's much closer defender to the screener.
    if any(dist(p, defense[b]) + 2 < dist(off[s], defense[b]) for k, p in off.items() if k not in (h, s)):
        return None
    return a, b


def _runs(rows, max_gap):
    group = []
    for row in rows:
        if group and (row[0] - group[-1][0] > max_gap or row[1] != group[-1][1]):
            yield group
            group = []
        group.append(row)
    if group:
        yield group


def _identity_jump(previous, current, dt):
    """Reject a near-exact exchange of two distant tracks in a single step."""
    a, b = previous
    c, d = current
    limit = 3 + 25 * dt
    return min(dist(a, c), dist(b, d)) > limit and max(dist(a, d), dist(b, c)) < 2


def _handoff_entry(read, frames, handlers, action, gap, stops, passes):
    """Recognize a close exchange into an already observed screen, never a new pick.

    The prospective screener controls the ball twice, then the moving receiver
    controls it twice. Only a matching pass may be crossed for the lead-in.
    """
    h, s = read["handler"], read["screener"]
    start = read["start_time"]
    before = sorted(t for t in handlers if start - 2 * gap <= t < start)
    after = sorted(t for t in handlers if start < t <= min(start + gap, read["end_time"]))
    if len(before) < 2 or not after:
        return None
    first, release = before[-2:]
    following = after[0]
    if (max(release - first, start - release) > gap or handlers[following] != h
            or handlers[first] != s or handlers[release] != s):
        return None
    positions = [frames.get(ts, ({}, {}))[0] for ts in (first, release, start, following)]
    if any(h not in off or s not in off for off in positions):
        return None
    _, giver, catch, next_frame = positions
    if (dist(catch[s], catch[h]) > action["dho_proximity_ft"]
            or dist(giver[s], giver[h]) > action["screen_handler_pass_dist_ft"]
            or dist(giver[h], next_frame[h]) < action["dho_receiver_min_speed_fps"] * (following - release)):
        return None
    boundaries = [ts for ts in stops if first <= ts <= following]
    if not boundaries:
        return start, None
    if len(boundaries) != 1 or not release <= boundaries[0] <= start:
        return None
    for event in passes:
        if (event["start_time"] == boundaries[0] and event.get("end_time") is not None
                and event["start_time"] <= event["end_time"] <= start
                and event.get("actor_track_id") == s and event.get("target_track_id") == h):
            return start, boundaries[0]
    return None


def _reaction(read, frames, handlers, cfg, hoop, since, until, stopped):
    h, s = read["handler"], read["screener"]
    t = read["contact_time"]
    x = read["x"]
    gap = cfg["screen_max_gap_s"]
    before = [(ts, _pair(off, defense, h, s)) for ts, (off, defense) in frames.items()
              if since <= ts <= t - .15]
    pairs = [r for r in _runs(before, gap) if r[0][1] and r[-1][0] - r[0][0] >= .19]
    if not pairs or t - pairs[-1][-1][0] > .85:
        return
    a, b = pairs[-1][0][1]
    # Follow the original pair into contact. A role at the pick requires
    # repeated simultaneous observations, even if the ball leaves immediately.
    read["reason"] = "unclear_contact"
    anchor = pairs[-1][-1][0]
    last = anchor
    prev = (frames[last][1][a], frames[last][1][b])
    contact = []
    continuous = []
    last_control = t
    interrupted = False
    for ts, (off, d) in frames.items():
        if ts < anchor or ts >= until:
            continue
        expected = s if ts < read.get("handoff_time", since) else h
        if handlers.get(ts) not in (None, expected):
            interrupted = True
            break
        if ts >= t and handlers.get(ts) == h:
            last_control = ts
        if ts - last_control > gap:
            interrupted = True
            break
        if ts - last > gap:
            break
        if a not in d or b not in d:
            if ts >= t:
                break
            continue
        current = d[a], d[b]
        if _identity_jump(prev, current, ts - last):
            read["reason"] = "identity_jump"
            return
        prev, last = current, ts
        if h not in off or s not in off:
            if ts >= t:
                break
            continue
        if (read["start_time"] <= ts <= read["end_time"] and handlers.get(ts) == h
                and dist(d[a], off[s]) <= 5):
            # Signed difference in distances to the rim, independent of wing.
            contact.append((ts, True, dist(off[s], hoop) - dist(d[b], hoop), d[a][0] - off[s][0]))
        if ts < t + .15:
            continue
        ah, bh = dist(d[a], off[h]), dist(d[b], off[h])
        as_, bs = dist(d[a], off[s]), dist(d[b], off[s])
        depth = d[b][0] - x
        label = "unclear"
        if (dist(off[h], off[s]) >= 5 and max(bh, as_) <= cfg["switch_post_screen_swap_dist_ft"]
                and bh + 1.5 < ah and as_ + 1.5 < bs):
            label = "Switch"
        elif max(ah, bh) <= cfg["blitz_both_defenders_dist_ft"] and dist(off[h], off[s]) >= 5:
            label = "Blitz"
        elif depth >= cfg["drop_rim_bias_ft"] and ah <= 8 and ah <= bh and bs <= 14:
            label = "Drop Coverage"
        elif depth <= -cfg["hedge_above_screen_ft"] and bh <= 6:
            label = "show"
        elif abs(depth) <= 2 and bh <= 7 and ah <= 7:
            label = "At The Level"
        continuous.append((ts, label, (depth, dist(d[b], hoop), ah, bh, as_, bs)))

    # Two defenders seen only before (or only after) the pick do not establish
    # a matchup. Summarize just the observed stretch containing closest approach.
    near = next((r for r in _runs(contact, gap) if any(p[0] == t for p in r)), [])
    if len(near) < 2:
        return
    span = continuous[-1][0] - continuous[0][0] if continuous else 0.
    read.update(on_ball_defender=a, screen_defender=b, before_time=pairs[-1][0][0],
                matchup_samples=len(near), matchup_start_time=near[0][0], matchup_end_time=near[-1][0],
                rim_gap_ft=round(median(r[2] for r in near), 1),
                post_samples=len(continuous), post_span_s=round(span, 3))
    if continuous:
        read["after_time"] = continuous[-1][0]
    if len(continuous) < 2 or span < cfg["coverage_hold_s"]:
        early_stop = stopped and until - t <= .15 + cfg["coverage_hold_s"]
        read["reason"] = "short_window" if interrupted or early_stop else "incomplete_after"
        return
    read["reason"] = "ambiguous_response"
    path = [r[3] for r in near if abs(r[0] - t) <= .25]
    # During a handoff the giver can still be moving across the guard.
    # Their relative x alone cannot establish an over/under route.
    if "handoff_time" not in read and len(path) >= 2 and abs(median(path)) >= .5:
        read["navigation"] = "Over" if median(path) < 0 else "Under"
    stable = [r for r in _runs(continuous, gap)
              if r[0][1] != "unclear" and r[-1][0] - r[0][0] >= cfg["coverage_hold_s"]]
    if not stable:
        return
    # A hedge includes recovery. Evaluate the high pressure *before* the
    # recovery, or the final return to the paint can look like a drop.
    shows = [r for r in stable if r[0][1] in ("Blitz", "show")
             and median(p[2][0] for p in r) <= -cfg["hedge_above_screen_ft"]]
    _, _, ah, bh, as_, bs = continuous[-1][2]
    recovered = bs < bh and ah < as_ and max(bs, ah) <= 7
    run = stable[-1]
    label = run[0][1]
    if shows and recovered and label != "Switch":
        run = shows[-1]
        label = "Hedge"
    elif label == "show":
        return
    elif label == "Blitz" and sum(handlers.get(p[0]) == h for p in run) < 2:
        return
    elif label == "Switch":
        if continuous[-1][0] - run[-1][0] > .25:
            return
        read["navigation"] = "Switch"
    elif label == "Drop Coverage" and median(r[2][1] for r in run) <= cfg["deep_drop_rim_dist_max_ft"]:
        label = "Deep Drop"
    read.update(coverage=label, reason=None, response_time=run[0][0],
                duration=round(run[-1][0] - run[0][0], 3), sample_count=len(run),
                depth_ft=round(median(r[2][0] for r in run), 1))


def read_screens(tracks: pd.DataFrame, handlers: dict[float, str], rules: dict, stops=(), *, passes=(), diagnostics: dict | None = None,
                 occluded_handlers: dict[float, str] | None = None) -> list[dict]:
    """Find separate, observed screen windows, then evaluate each same-time matchup."""
    action, defense = rules["actions"], rules["defense"]
    hoop = tuple(rules["court_nba"]["right_hoop"])
    gap = defense["screen_max_gap_s"]
    frames = {}
    for p in tracks.sort_values("timestamp").itertuples():
        if (getattr(p, "observation_state", "observed") not in ("observed", "manual")
                or p.team_side not in ("offense", "defense")
                or not all(map(isfinite, (p.std_court_x, p.std_court_y)))):
            continue
        off, defenders = frames.setdefault(p.timestamp, ({}, {}))
        (off if p.team_side == "offense" else defenders)[str(p.track_id)] = (p.std_court_x, p.std_court_y)

    passes = tuple(passes)
    stops = sorted([*stops, *(event["start_time"] for event in passes)])
    windows = defaultdict(list)
    visible = frontcourt = close = 0
    for ts, (off, defenders) in frames.items():
        h = handlers.get(ts)
        if h not in off:
            continue
        visible += 1
        if not defenders or len(off) < 2 or off[h][0] < 47:
            continue
        frontcourt += 1
        in_range = False
        for s, pos in off.items():
            if (s != h and dist(off[h], pos) <= action["screen_handler_pass_dist_ft"]
                    and min(dist(d, pos) for d in defenders.values()) <= action["screen_defender_dist_ft"]):
                in_range = True
                windows[h, s].append((ts, bisect_right(stops, ts), pos, off[h]))
        close += int(in_range)
    if diagnostics is not None:
        diagnostics.update(handler_frames=visible, frontcourt_frames=frontcourt, proximity_frames=close)

    reads = []
    for (h, s), hits in windows.items():
        # A short occlusion is not a new action. Bridge at most one gap
        # between two pairs of real observations, never a visible rejection.
        # Verify the same defender at the pick before and after the gap.
        times = {row[0] for row in hits}
        stream = []
        hidden = set()
        for ts, (off, _) in frames.items():
            if not hits[0][0] <= ts <= hits[-1][0] or ts in times:
                continue
            same_handler = (occluded_handlers or {}).get(ts) == h or (handlers.get(ts) == h and h not in off)
            if same_handler and s in off and (h not in off or dist(off[s], off[h]) <= action["screen_handler_pass_dist_ft"]):
                hidden.add(ts)
            else:
                stream.append((ts, None))
        for run in _runs(sorted(hits + stream), gap):
            if run[0][1] is None or len(run) < 3:
                continue
            contact_gap = 0.
            holes = [i for i in range(1, len(run)) if any(run[i-1][0] < ts < run[i][0] for ts in hidden)]
            if holes:
                i = holes[0]
                if len(holes) > 1 or min(i, len(run) - i) < 2:
                    continue
                left, right = run[i-1], run[i]
                near = [{n for n, pt in frames[row[0]][1].items()
                         if dist(pt, row[2]) <= action["screen_defender_dist_ft"]} for row in (left, right)]
                shared = near[0].intersection(near[1])
                for ts in hidden:
                    if left[0] < ts < right[0]:
                        off, d = frames[ts]
                        if dist(off[s], left[2]) > 3.5:
                            shared.clear()
                            break
                        shared = {n for n in shared if n not in d or dist(d[n], off[s]) <= action["screen_defender_dist_ft"]}
                if not shared:
                    continue
                contact_gap = round(right[0] - left[0], 3)
            first, last = run[0], run[-1]
            dt = last[0] - first[0]
            if dt < action["screen_min_duration_s"] - 1e-6:
                continue
            closest = min(run, key=lambda r: dist(r[2], r[3]))
            t, _, pos, handler = closest
            if (dist(pos, handler) > 4 or dist(first[3], last[3]) < max(3, 2.5 * dt)
                    or max(dist(r[2], pos) for r in run) > min(3.5, action["screen_screener_max_speed_fps"] * dt)):
                continue
            # The handler must travel past the screen, not merely approach it.
            v = (last[3][0] - first[3][0], last[3][1] - first[3][1])
            advance = sum((pos[i] - first[3][i]) * v[i] for i in (0, 1)) / dist(first[3], last[3])
            if not 1 <= advance <= dist(first[3], last[3]) - 1:
                continue
            reads.append(dict(handler=h, screener=s, start_time=first[0], end_time=last[0],
                              contact_time=t, x=pos[0], y=pos[1], contact_samples=len(run),
                              contact_gap_s=contact_gap,
                              before_time=first[0], after_time=last[0],
                              on_ball_defender=None, screen_defender=None, coverage=None, navigation=None,
                              reason="unclear_before", movement=None))

    reads.sort(key=lambda r: r["contact_time"])
    for i, read in enumerate(reads):
        t, s = read["contact_time"], read["screener"]
        until = min([t + 1.6] + [stop for stop in stops if stop > t])
        if i + 1 < len(reads):
            until = min(until, reads[i + 1]["contact_time"])
        entry = _handoff_entry(read, frames, handlers, action, gap, stops, passes)
        skip = None
        if entry is not None:
            read["handoff_time"], skip = entry
        since = max([t - 1.2] + [stop for stop in stops if stop <= t and stop != skip])
        _reaction(read, frames, handlers, defense, hoop, since, until, until in stops)
        # A stationary screener is not a roller.
        origin = (read["x"], read["y"])
        last = t
        for ts, (off, _) in frames.items():
            if not t < ts < until:
                continue
            if s not in off or ts - last > gap:
                break
            last = ts
            if dist(off[s], hoop) < dist(origin, hoop) - 4.5:
                read["movement"] = "Roll"
            elif dist(off[s], hoop) > max(23.75, dist(origin, hoop) + 3):
                read["movement"] = "Pop"
    return reads
