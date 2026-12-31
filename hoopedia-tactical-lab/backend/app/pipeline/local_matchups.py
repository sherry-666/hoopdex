"""Local film evidence. Neither proximity nor a two-man action establishes team coverage."""
from __future__ import annotations

from collections import defaultdict
from itertools import pairwise
from math import dist
from statistics import median

from app.pipeline.formations import Frame, MAX_GAP, MIN_CALIBRATION, _frames
from app.pipeline.screen_reads import _reaction
from app.pipeline.tactical_rules import load_tactical_rules


MIN_BALL_CONFIDENCE = .55


def _jump(a: Frame, b: Frame) -> bool:
    """Catch discontinuities in projected positions even when the clock is continuous."""
    before, after = a.offense | a.defense, b.offense | b.defense
    steps = [dist(before[k], after[k]) for k in before.keys() & after.keys()]
    return len(steps) >= 3 and median(steps) > 2 + 24 * (b.t-a.t)


def _chunks(frames, stops):
    part = []
    for f in frames:
        if part:
            prev = part[-1]
            if (f.t-prev.t > MAX_GAP or _jump(prev, f)
                    or any(prev.t < t <= f.t for t in stops)):
                yield part
                part = []
        if f.t not in stops:
            part.append(f)
    if part:
        yield part


def _continuous(a, b, keys):
    prev, curr = a.offense | a.defense, b.offense | b.defense
    return all(k in prev and k in curr and dist(prev[k], curr[k]) <= 1.5 + 24 * (b.t-a.t) for k in keys)


def _pressure(frames, radius):
    """Count concurrent proximity, including when the screener is out of frame."""
    run = []
    last = None
    for f in [*frames, None]:
        key = None
        if f and f.handler in f.offense and f.offense[f.handler][0] >= 47:
            xy = f.offense[f.handler]
            close = sorted(k for k, p in f.defense.items() if dist(xy, p) <= radius)
            if len(close) == 2 and dist(*(f.defense[k] for k in close)) >= 1.5:
                key = (f.handler, *close)
        if run and (last != key or not _continuous(run[-1], f, key)):
            if run[-1].t - run[0].t >= .19:
                h, a, b = last
                gaps = [max(dist(p.offense[h], p.defense[k]) for k in (a, b)) for p in run]
                yield dict(kind="two_close", handler=h, screener=None, defenders=[a, b],
                           start=run[0].t, end=run[-1].t, focus=run[gaps.index(min(gaps))].t,
                           samples=len(run), controls=len(run), distance_ft=round(max(gaps), 2),
                           coverage=None, response_time=None)
            run = []
        if key:
            run.append(f)
        last = key


def _crossing(fs, h, s):
    """Require the handler to go past a near-stationary teammate, not just approach."""
    origin, end = fs[0].offense[h], fs[-1].offense[h]
    move = dist(origin, end)
    if move < 4:
        return
    focus = min((f for f in fs if f.handler == h), key=lambda f: dist(f.offense[h], f.offense[s]))
    pos = focus.offense[s]
    separation = dist(focus.offense[h], pos)
    if separation > 4.5 or max(dist(p.offense[s], pos) for p in fs) > 2.5:
        return
    advance = sum((pos[i]-origin[i])*(end[i]-origin[i]) for i in (0, 1)) / move
    if not 1 <= advance <= move-1:
        return
    # A trailing defender must be visible next to both players more than once.
    guards = defaultdict(list)
    for f in fs:
        for k, xy in f.defense.items():
            if dist(xy, f.offense[s]) <= 5 and dist(xy, f.offense[h]) <= 7:
                guards[k].append(f)
    near = [k for k, group in guards.items() if focus in group and any(
        focus in (a, b) and b.t-a.t <= MAX_GAP and _continuous(a, b, [k]) for a, b in pairwise(group))]
    return dict(kind="screen_path" if len(near) == 1 else "pair_path",
                handler=h, screener=s, defenders=near if len(near) == 1 else [],
                start=fs[0].t, end=fs[-1].t, focus=focus.t, samples=len(fs),
                controls=sum(f.handler == h for f in fs), distance_ft=round(separation, 2),
                coverage=None, response_time=None)


def _paths(frames, occluded):
    for i, first in enumerate(frames):
        h = first.handler
        if h not in first.offense or first.offense[h][0] < 47:
            continue
        for s, xy in first.offense.items():
            if s == h or dist(first.offense[h], xy) > 8:
                continue
            holes = 0
            for j in range(i+1, len(frames)):
                f = frames[j]
                elapsed = f.t-first.t
                if (elapsed > .85 or not _continuous(frames[j-1], f, (h, s))
                        or f.offense[h][0] < 47 or dist(f.offense[h], f.offense[s]) > 8):
                    break
                if f.handler != h:
                    if f.handler is not None or holes or occluded.get(f.t) != h:
                        break
                    holes += 1
                    continue
                if elapsed >= .38 and j-i >= 2:
                    path = _crossing(frames[i:j+1], h, s)
                    if path:
                        yield path


def _resolve(path, frames, rules):
    """Use the same strict four-person coverage rules as the full screen reader."""
    if path["kind"] != "screen_path":
        return
    s, h, t = path["screener"], path["handler"], path["focus"]
    positions = {f.t: (f.offense, f.defense) for f in frames}
    handlers = {f.t: f.handler for f in frames if f.handler}
    read = dict(handler=h, screener=s, contact_time=t, x=positions[t][0][s][0],
                start_time=path["start"], end_time=path["end"])
    _reaction(read, positions, handlers, rules["defense"], tuple(rules["court_nba"]["right_hoop"]),
              max(frames[0].t, t-1.2), min(t+1.6, frames[-1].t+.001), False)
    if read.get("coverage") and read["on_ball_defender"] == path["defenders"][0]:
        path.update(coverage=read["coverage"], response_time=read["response_time"],
                    defenders=[read["on_ball_defender"], read["screen_defender"]],
                    start=min(path["start"], read["before_time"]), end=max(path["end"], read["after_time"]))


def local_matchups(df, meta, ball, events, *, start, end, direction, calibration,
                   length=94., width=50., screens=()):
    """Return supplemental, replayable evidence only, separate from the tactical verdict."""
    if direction not in ("left", "right") or df.empty:
        return []
    if not calibration or not MIN_CALIBRATION <= calibration <= 1 or min(length, width) <= 0:
        return []
    rules = load_tactical_rules()
    # Ball proximity scores are not probabilities. Suppress weak assignments
    # entirely, even if several nearby players make pressure look plausible.
    trusted = [b if (b.get("observation_state") == "manual" or
                     MIN_BALL_CONFIDENCE <= (b.get("confidence") or 0) <= 1)
               else {**b, "ball_handler_track_id": None} for b in ball]
    frames = _frames(df, meta, trusted, direction, length, width, start, end)
    occluded = {round(b["timestamp"], 4): b.get("ball_handler_track_id") for b in ball
                if b.get("observation_state") == "interpolated" and b.get("ball_state") in ("held", "dribbling")}
    stops = {round(e["start_time"], 4) for e in events
             if e["event_type"] in ("pass", "turnover", "shot", "rebound", "foul")}
    stops.update(round(b["timestamp"], 4) for b in ball if b.get("ball_state") in ("passing", "shooting", "dead_ball"))
    out = []
    for chunk in _chunks(frames, stops):
        # Prefer measured three-player evidence and the longest corroborated span.
        paths = sorted(_paths(chunk, occluded), key=lambda r: (
            not r["defenders"], -r["controls"], -r["samples"], r["distance_ft"], r["start"]))
        picked = []
        for path in paths:
            h, s = path["handler"], path["screener"]
            if any(r["handler"] == h and r["screener"] == s and
                   r["start_time"] <= path["end"] and r["end_time"] >= path["start"] for r in screens):
                continue
            if any(r["handler"] == h and r["start"] <= path["end"] and r["end"] >= path["start"] for r in picked):
                continue
            picked.append(path)
        for path in picked:
            # A later action cannot supply the reaction to an earlier one.
            left = max((p["end"] for p in picked if p["end"] < path["start"]), default=-1)
            right = min((p["start"] for p in picked if p["start"] > path["end"]), default=end+1)
            _resolve(path, [f for f in chunk if left < f.t < right], rules)
        out.extend(picked)
        for pressure in _pressure(chunk, rules["defense"]["blitz_both_defenders_dist_ft"]):
            if any(r["handler"] == pressure["handler"] and r.get("coverage") and
                   r["before_time"] <= pressure["end"] and r["after_time"] >= pressure["start"] for r in screens):
                continue
            if not any(r["coverage"] and r["handler"] == pressure["handler"]
                       and r["start"] <= pressure["end"] and r["end"] >= pressure["start"] for r in picked):
                out.append(pressure)
    return sorted(out, key=lambda r: r["focus"])
