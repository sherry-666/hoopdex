"""Broadcast highlights without pinned uniforms or an NBA play-by-play feed."""
from pathlib import Path
import sys
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.pipeline import ocr_identity, scene_detector
from app.pipeline.court_calibration import estimate_court_visibility_ratio
from app.pipeline.ocr_identity import match_unassigned_rosters
from app.pipeline.scene_detector import ScorebugReading, _consistent_clocks


def roster():
    return {
        team: [dict(jersey_number=n, player_id=team+n, full_name=f"Name {team}{n}") for n in numbers]
        for team, numbers in (("H", ["0", "1", "2", "3", "8"]), ("A", ["00", "1", "4", "5", "6"]))
    }


def row(n, side="offense", *, votes=None, start=0, end=2, track_num=1):
    return (
        SimpleNamespace(jersey_number=n, ocr_votes_json=votes or {n: 3}, is_confirmed=False,
                        player_id=None, team_id=None, source="ocr"),
        SimpleNamespace(team_side=side, team_id=None, start_time=start, end_time=end, track_num=track_num),
    )


def test_opposite_anchors_resolve_shared_jersey_only_during_overlap():
    rows = [row("00"), row("0", "defense"), row("1"), row("1", "defense", start=1.8)]
    match_unassigned_rosters(rows, roster(), "H", "A")
    assert [i.player_id for i, _ in rows] == ["A00", "H0", "A1", None]
    assert all(not i.is_confirmed and not t.team_id for i, t in rows)


def test_uniform_groups_do_not_establish_possession():
    rows = [row("0", "unknown"), row("00", "unknown", track_num=2)]
    match_unassigned_rosters(rows, roster(), "H", "A", clusters={1: "defense", 2: "offense"})
    assert [i.display_name for i, _ in rows] == ["Name H0", "Name A00"]
    assert all(t.team_side == "unknown" for _, t in rows)


@pytest.mark.parametrize("extra", [
    row("1", "defense"), row("4"), row("4", "defense", start=3, end=6),
    row("4", "defense", votes={"4": 2}), row("4", "defense", votes={"4": 5, "2": 2}),
])
def test_missing_or_unreliable_second_anchor_abstains(extra):
    rows = [row("2"), extra]
    match_unassigned_rosters(rows, roster(), "H", "A")
    assert not any(i.player_id for i, _ in rows)


@pytest.mark.parametrize("reason", ["conflict", "confirmed", "short", "existing"])
def test_inconsistent_or_existing_assignment_abstains(reason):
    teams = roster()
    rows = [row("2"), row("4", "defense")]
    if reason == "conflict":
        rows.append(row("5"))
    elif reason == "confirmed":
        rows[0][0].is_confirmed = True
    elif reason == "short":
        teams["A"].pop()
    else:
        rows[0][1].team_id = "H"
    match_unassigned_rosters(rows, teams, "H", "A")
    assert not any(i.player_id for i, _ in rows)


def test_duplicate_jersey_cannot_name_two_simultaneous_tracks():
    rows = [row("2"), row("4", "defense"), row("1"), row("1")]
    match_unassigned_rosters(rows, roster(), "H", "A")
    assert [i.player_id for i, _ in rows] == ["H2", "A4", None, None]


def test_corner_clock_ignores_lone_digit_jump():
    samples = [dict(ts=t, hud=ScorebugReading(quarter_int=2, game_clock=str(s), clock_seconds=s))
               for t, s in enumerate([131, 130, 18, 128, 127, 39, 38])]
    _consistent_clocks(samples)
    assert [s["hud"].clock_seconds for s in samples] == [131, 130, None, 128, 127, 39, 38]


def test_pale_floor_needs_broad_bands():
    frame = np.full((100, 200, 3), (5, 5, 245), np.uint8)
    frame[:, :40] = (170, 175, 210)
    assert estimate_court_visibility_ratio(frame) < .1
    frame[:, :] = (170, 175, 210)
    assert estimate_court_visibility_ratio(frame) > .8


def test_unlinked_highlight_can_split_on_corner_scoreboard(tmp_path, monkeypatch):
    path = tmp_path / "clock.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 4, (160, 90))
    for _ in range(120):
        writer.write(np.full((90, 160, 3), (170, 175, 210), np.uint8))
    writer.release()
    readings = iter(range(30))

    def parse(frame, *, ocr_engine, region="center"):
        if region != "right":
            return ScorebugReading()
        i = next(readings)
        seconds = 150 - int(i * 1.5) - (30 if i >= 10 else 0)
        return ScorebugReading(quarter_int=2, clock_seconds=seconds, game_clock=str(seconds), has_scorebug=True,
                               score=f"CHI {10 if i < 4 else 20} - ATL 12", score_left=1, score_right=12)

    monkeypatch.setattr(ocr_identity, "_get_rapidocr", lambda: object())
    monkeypatch.setattr(scene_detector, "parse_broadcast_scorebug", parse)
    segments = scene_detector.detect_scenes_and_possessions(path, highlight=True, sample_fps=2)
    assert len(segments) == 2
    assert segments[1].start_time == pytest.approx(15, abs=1.5)
    assert all(s.score is None and s.score_home is None and s.score_away is None for s in segments)


def test_stale_transition_clock_is_dropped_only_with_two_consistent_reads():
    samples = [dict(ts=t, hud=ScorebugReading(quarter_int=2, clock_seconds=clock, score=score))
               for t, clock, score in [(20.5, 668, "old"), (21, 380, "new"), (25, 376, "new")]]
    assert scene_detector._highlight_huds(samples)[0].score == "new"
    assert scene_detector._highlight_huds(samples[:2])[0].score == "old"
    samples[2]["hud"].quarter_int = 3
    assert scene_detector._highlight_huds(samples)[0].score == "old"
