"""Synthetic court sequences. These check rule behavior, not accuracy on game film."""
from pathlib import Path
import json
import sys

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.pipeline.formations import formation_summary, recognize_formations


FIVE = [(59, 25), (65, 10), (64, 40), (87, 2), (87, 48)]
FOUR = FIVE[:4] + [(84, 30)]
HORNS = [(58, 25), (75, 17), (75, 33), (83, 2), (83, 48)]
HIGH = [(58, 25), (69, 17), (69, 33), (64, 4), (63, 46)]
ZONE = [(63, 17), (63, 33), (80, 10), (80, 25), (80, 40)]
INVERTED = [(63, 10), (63, 25), (63, 40), (80, 17), (80, 33)]


def analyze(attack, defense=None, *, handlers=(), direction="right", times=None,
            state="observed", calibration=.8, changes=None):
    rows, balls, meta = [], [], {}
    times = times or [0, .2, .4, .6]
    for i, t in enumerate(times):
        for side, group in (("offense", attack), ("defense", defense)):
            if not group:
                continue
            for n, (x, y) in enumerate(group(i) if callable(group) else group):
                tid = side[0] + str(n)
                meta[tid] = {"team_side": side}
                if direction == "left":
                    x, y = 94-x, 50-y
                rows.append(dict(track_id=tid, timestamp=t, court_x=x, court_y=y, observation_state=state))
        if handlers:
            balls.append(dict(timestamp=t, ball_handler_track_id=handlers[i],
                              ball_state="dribbling", observation_state="observed"))
    if changes:
        changes(rows)
    return recognize_formations(pd.DataFrame(rows), meta, balls, direction=direction,
                                start=0, end=times[-1], calibration=calibration)


@pytest.mark.parametrize("points,label", [
    (FIVE, "Five-Out"), (FOUR, "Four-Out One-In"), (HORNS, "Horns"), (HIGH, "Double High"),
])
def test_shapes_merge_and_rotate(points, label):
    right = analyze(points)
    assert right == analyze(points, direction="left")
    w, = right["windows"]
    assert w["label"] == label and w["duration"] == .6
    assert len(w["players"]) == 5 and w["snapshot"] == .2
    assert not analyze(points[:4])["windows"]
    assert not analyze(points + [(55, 34)])["windows"]


def test_local_reads_require_control():
    support = [(59, 3), (67, 41)]
    assert not analyze([(84, 18)] + support)["windows"]
    post = analyze([(84, 18)] + support, handlers=["o0"]*4)["windows"][0]
    assert post["label"] == "Low Post" and post["players"][0]["on_ball"]
    hub = [(74, 18)] + support
    assert not analyze(hub, handlers=["o0"]*4)["windows"]
    assert analyze(hub, handlers=["o0", "o0", "o1", "o1"])["windows"][0]["label"] == "Elbow Hub"
    assert not analyze(HIGH, handlers=["o1"]*4)["windows"]

    def run(i):
        return [(43+i*3, 25), (38+i*3, 8), (51+i*3, 45)]
    assert not analyze(run)["windows"]
    assert analyze(run, handlers=["o0"]*4)["windows"][0]["label"] == "Transition"


def moving(i):
    return [(52, 10+3*i), (52, 40-3*i), (70, 25), (91, 2), (91, 48)]


@pytest.mark.parametrize("defense,label", [
    (ZONE, "2-3 Zone"), (INVERTED, "3-2 Zone"),
    (lambda i: [(x+2, y) for x, y in moving(i)], "Man-to-Man"),
    (lambda i: [(54, 10+3*i), (65, 16), (65, 34), (82, 15), (82, 35)], "Box-and-One"),
])
def test_defense_requires_motion(defense, label):
    result = analyze(moving, defense)
    w, = [w for w in result["windows"] if w["side"] == "defense"]
    assert w["label"] == label and w["evidence"]["moving_attackers"] == 2
    assert len(w["players"]) == 5
    assert "defense" in analyze(moving(0), defense)["reasons"]
    assert "defense" in analyze(moving, defense, times=[0, .2, .4])["reasons"]
    assert "defense" in analyze(lambda i: moving(i)[:3], defense)["reasons"]


def test_abstain_and_break_on_gaps():
    for kw in [dict(direction="unknown"), dict(calibration=None), dict(calibration=.4),
               dict(state="interpolated"), dict(times=[0, .2, 1, 1.2]), dict(handlers=["d0"]*4)]:
        assert not analyze(FIVE, ZONE, **kw)["windows"]
    assert not analyze(FIVE, changes=lambda rows: rows[5].update(court_x=-1))["windows"]
    assert not analyze(FIVE, changes=lambda rows: rows.append(rows[5]))["windows"]
    assert not analyze(FIVE, changes=lambda rows: rows[5].update(track_id="swap"))["windows"]
    assert not analyze(FIVE, changes=lambda rows: rows[6].update(court_y=40))["windows"]
    sample = analyze(FIVE, times=[0, .2, .4, 1, 1.2, 1.4])
    summary = formation_summary([None, sample, analyze(FIVE[:3])], "offense")
    assert summary["analyzed"] == 2 and summary["unknown"] == 1
    assert summary["labels"] == [dict(label="Five-Out", windows=2, possessions=1, seconds=.8)]
    assert summary["coverage"] == .4 and summary["unknown_seconds"] == 1.2
    assert formation_summary([], "defense")["coverage"] is None


def test_window_schema():
    import jsonschema
    schema = json.loads((Path(__file__).resolve().parents[1] / "schemas/tactical_analysis.schema.json").read_text())
    jsonschema.validate(analyze(moving, ZONE), schema["properties"]["formation_analysis"])


def test_short_occlusion_is_marked_and_snapshot_is_measured():
    def hide(rows):
        rows[5]["observation_state"] = "interpolated"
        rows[10]["reacquired"] = True

    result = analyze(FIVE, changes=hide)
    w, = result["windows"]
    assert w["evidence"]["occlusion"] == 1 and w["evidence"]["frames"] == 3
    assert w["confidence"] < analyze(FIVE)["windows"][0]["confidence"]
    assert w["snapshot"] == .4 and result["visibility"]["reacquired_positions"] == 1

    def jump(rows):
        hide(rows)
        rows[5]["court_x"] += 7

    assert not analyze(FIVE, changes=jump)["windows"]
    assert not analyze(FIVE, changes=hide, times=[0, .2, .4])["windows"]
    assert not analyze(FIVE, changes=hide, times=[0, .3, .6, .9])["windows"]


def test_slow_man_follow_needs_a_longer_measured_window():
    def slow(i):
        return [(52, 10+1.1*i), (52, 40-1.1*i), (70, 25), (91, 2), (91, 48)]

    def follow(i):
        return [(x+2, y) for x, y in slow(i)]

    assert "defense" in analyze(slow, follow)["reasons"]
    result = analyze(slow, follow, times=[0, .2, .4, .6, .8, 1.])
    w, = [w for w in result["windows"] if w["side"] == "defense"]
    assert w["label"] == "Man-to-Man" and w["duration"] == 1
    assert result["visibility"]["full_frames"] == 6
