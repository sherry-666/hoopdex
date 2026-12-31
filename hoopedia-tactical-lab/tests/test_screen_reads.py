"""Controlled movement counterexamples for the ball-screen rules."""
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.pipeline.screen_reads import read_screens
from app.pipeline.tactical_rules import analyze_possession_rules, load_tactical_rules


def sequence(response="drop", movement="roll", offset=0):
    rows, handlers = [], {}
    for k in range(30):
        t = k / 10
        ts = round(t + offset, 2)
        h = (65, 25 + 10 * (t - 1.2))
        dx = {"roll": 8, "pop": -8, "hold": 0}[movement] * max(t - 1.6, 0)
        s = (67 + dx, 25)
        a, b = (67, h[1]), (73, 25)
        if t >= 1.5:
            if response == "switch":
                a, b = (s[0] + 1, s[1]), (h[0] + 1, h[1])
            if response == "blitz":
                b = (66, h[1] - 1)
            if response == "deep":
                b = (78, 25)
            if response == "hedge":
                b = (64, h[1]) if t <= 2.1 else (s[0] + 1, s[1])
        handlers[ts] = "h"
        for tid, (x, y) in zip("hsab", [h, s, a, b]):
            rows.append(dict(timestamp=ts, track_id=tid, team_side="offense" if tid in "hs" else "defense",
                             std_court_x=x, std_court_y=y, court_x=x, court_y=y, observation_state="observed",
                             speed_fps=10 if tid == "h" else 0, velocity_x=0, velocity_y=0))
    return pd.DataFrame(rows), handlers


def analyze(df, handlers, events=()):
    meta = {p.track_id: {"team_side": p.team_side, "display_name": p.track_id} for p in df.itertuples()}
    return analyze_possession_rules(
        possession_id="p", source_type="HIGHLIGHTS", start_time=0, end_time=df.timestamp.max(),
        possession_complete=None, offensive_team=None, defensive_team=None, tracks_df=df, track_meta=meta,
        ball_frames=[dict(timestamp=t, ball_handler_track_id=h, observation_state="observed")
                     for t, h in handlers.items()], ball_events=list(events))


@pytest.mark.parametrize(("response", "label"), [
    ("drop", "Drop Coverage"), ("deep", "Deep Drop"), ("switch", "Switch"),
    ("blitz", "Blitz"), ("hedge", "Hedge")
])
def test_simultaneous_matchups(response, label):
    df, handlers = sequence(response)
    read, = read_screens(df.sample(frac=1, random_state=4), handlers, load_tactical_rules())
    assert read["coverage"] == label and read["duration"] >= .29
    assert read["on_ball_defender"] == "a" and read["screen_defender"] == "b"
    assert read["handler"] == "h" and read["screener"] == "s"


def test_no_ball_handler_no_screen_and_no_stitching():
    df, handlers = sequence()
    assert not read_screens(df, {}, load_tactical_rules())
    df.loc[(df.track_id == "h") & df.timestamp.between(1, 1.4), "observation_state"] = "interpolated"
    assert not read_screens(df, handlers, load_tactical_rules())


def test_cannot_call_switch_from_missing_or_late_defender():
    df, handlers = sequence("switch")
    df.loc[(df.track_id == "a") & df.timestamp.between(1.5, 2.2), "observation_state"] = "predicted"
    read, = read_screens(df, handlers, load_tactical_rules())
    assert read["coverage"] is None and read["reason"] == "incomplete_after"
    df, handlers = sequence("switch")
    read, = read_screens(df, handlers, load_tactical_rules(), stops=[1.55])
    assert read["coverage"] is None


def test_contact_without_the_lead_in_is_not_proof_of_assignments():
    df, handlers = sequence("switch")
    read, = read_screens(df[df.timestamp >= .9], handlers, load_tactical_rules())
    assert read["coverage"] is None and read["reason"] == "unclear_before"


def test_repeated_screens_get_individual_reads_and_no_single_verdict():
    df1, h1 = sequence("switch")
    df2, h2 = sequence("drop", offset=4)
    result = analyze(pd.concat([df1, df2]), h1 | h2)
    assert [r["coverage"] for r in result["screen_reads"]] == ["Switch", "Drop Coverage"]
    assert result["defense"]["screen_coverage"]["label"] is None
    roles = {r["track_id"]: r["roles"] for r in result["player_roles"]}
    assert "On-Ball Defender" in roles["a"] and "Screen Defender" in roles["b"]
    assert all("Switch Defender" in roles[k] for k in "ab")
    assert result["offense"]["system"]["label"] != "Double Drag"


@pytest.mark.parametrize(("move", "expected"), [("pop", "Popper"), ("roll", "Roller"), ("hold", None)])
def test_screener_needs_actual_movement_for_a_role(move, expected):
    df, handlers = sequence(movement=move)
    result = analyze(df, handlers, [dict(event_type="shot", start_time=2.8, actor_track_id="s")])
    roles = next(r["roles"] for r in result["player_roles"] if r["track_id"] == "s")
    assert "Screener" in roles
    assert (set(roles) & {"Roller", "Popper"}) == ({expected} if expected else set())
    finish = result["offense"]["finishing_play_type"]["label"]
    assert (finish == "PRRollman") == bool(expected)
    assert finish != "PRBallHandler"


def test_loss_of_control_blocks_late_switch():
    df, handlers = sequence("switch")
    # Enough time for the pick, too little to verify the exchange afterwards.
    read, = read_screens(df, {t: h for t, h in handlers.items() if t <= 1.5}, load_tactical_rules())
    assert read["coverage"] is None


def test_diagnostics_explain_absent_and_distant_handlers():
    df, handlers = sequence()
    assert analyze(df, {})["screen_diagnostics"]["handler_frames"] == 0
    df.loc[df.track_id == "s", "std_court_x"] = 85
    result = analyze(df, handlers)
    assert not result["screen_reads"]
    assert result["screen_diagnostics"] == dict(handler_frames=30, frontcourt_frames=30, proximity_frames=0)


def test_horns_needs_an_entry_by_an_elbow_player():
    df, handlers = sequence()
    for tid, spot in zip("hsab", [(64, 25), (75, 17), (75, 33), (85, 4)]):
        df.loc[df.track_id == tid, ["std_court_x", "std_court_y"]] = spot
    df["team_side"] = "offense"
    handoff = dict(event_type="pass", start_time=.8, end_time=1.2, actor_track_id="s",
                   target_track_id="h", court_x=75, court_y=17, end_court_x=74, end_court_y=18)
    assert analyze(df, handlers, [handoff])["offense"]["system"]["label"] == "Horns Action"
    other = analyze(df, handlers, [dict(handoff, actor_track_id="b")])["offense"]
    assert other["alignment"]["label"] == "Horns"
    assert other["system"]["label"] != "Horns Action"


def test_kickout_and_return_does_not_count_as_handler_finish():
    df, handlers = sequence()
    result = analyze(df, handlers, [
        dict(event_type="pass", start_time=2, end_time=2.2, actor_track_id="h", target_track_id="s"),
        dict(event_type="pass", start_time=2.4, end_time=2.6, actor_track_id="s", target_track_id="h"),
        dict(event_type="shot", start_time=2.8, actor_track_id="h"),
    ])
    assert result["screen_reads"]
    assert result["offense"]["finishing_play_type"]["label"] != "PRBallHandler"


def test_short_occlusion_needs_same_matchup_and_real_observations_on_both_sides():
    df, handlers = sequence()
    occluded = {t: handlers.pop(t) for t in [1.1, 1.2]}
    rules = load_tactical_rules()
    assert not read_screens(df, handlers, rules)
    read, = read_screens(df, handlers, rules, occluded_handlers=occluded)
    assert read["contact_gap_s"] == .3
    assert read["contact_samples"] == sum(read["start_time"] <= t <= read["end_time"] for t in handlers)
    assert not read_screens(df, handlers, rules, stops=[1.15], occluded_handlers=occluded)
    assert not read_screens(df, handlers, rules, occluded_handlers={1.1: "s", 1.2: "h"})
    away = df.copy()
    away.loc[(df.track_id == "a") & (df.timestamp == 1.1), "std_court_x"] = 88
    assert not read_screens(away, handlers, rules, occluded_handlers=occluded)
    df.loc[(df.track_id == "a") & (df.timestamp >= 1.2), "track_id"] = "replacement"
    assert not read_screens(df, handlers, rules, occluded_handlers=occluded)


def test_quick_pass_keeps_relative_spacing_without_crediting_drop():
    df, handlers = sequence("drop")
    result = analyze(df, handlers, [{"start_time": 1.34, "event_type": "pass",
                                     "actor_track_id": "h", "target_track_id": "s"}])
    read, = result["screen_reads"]
    assert read["reason"] == "short_window"
    assert read["on_ball_defender"] == "a" and read["screen_defender"] == "b"
    assert read["matchup_start_time"] < read["contact_time"] <= read["matchup_end_time"] < 1.34
    assert read["matchup_samples"] >= 3 and read["rim_gap_ft"] == 6
    assert read["post_samples"] == read["post_span_s"] == 0
    assert read["coverage"] is None and result["defense"]["screen_coverage"]["label"] is None


def test_before_and_after_cannot_replace_all_four_players_at_contact():
    df, handlers = sequence("switch")
    df.loc[(df.track_id == "b") & (df.timestamp == 1.2), "observation_state"] = "interpolated"
    read, = read_screens(df, handlers, load_tactical_rules())
    assert read["reason"] == "unclear_contact"
    assert not read["screen_defender"] and "rim_gap_ft" not in read


def test_track_number_swap_cannot_be_a_basketball_switch():
    df, handlers = sequence()
    changed = (df.timestamp >= 1.4) & df.track_id.isin(["a", "b"])
    df.loc[changed, "track_id"] = df.loc[changed, "track_id"].map({"a": "b", "b": "a"})
    read, = read_screens(df, handlers, load_tactical_rules())
    assert read["reason"] == "identity_jump"
    assert read["coverage"] is None and read["on_ball_defender"] is None


def test_no_reuse_of_pre_pick_assignments_across_long_defender_gap():
    df, handlers = sequence("drop")
    df = df[~((df.track_id == "b") & df.timestamp.between(.7, 1.1))]
    read, = read_screens(df, handlers, load_tactical_rules())
    assert read["reason"] == "unclear_contact" and read["coverage"] is None


def test_only_the_screeners_observed_handoff_can_extend_the_lead_in():
    df, handlers = sequence("drop")
    handlers = {t: "s" if t < .9 else "h" for t in handlers}
    exchange = dict(event_type="pass", start_time=.8, end_time=.9, actor_track_id="s", target_track_id="h")
    shot = dict(event_type="shot", start_time=2.6, actor_track_id="h")
    for events in ([exchange, shot], [shot]):
        result = analyze(df, handlers, events)
        read, = result["screen_reads"]
        assert read["handoff_time"] == .9 and read["before_time"] < .8
        assert read["on_ball_defender"] == "a" and read["screen_defender"] == "b"
        assert read["coverage"] == "Drop Coverage"
        assert read["navigation"] is None
        assert result["offense"]["finishing_play_type"]["label"] == "Handoff"
    for wrong in (dict(exchange, actor_track_id="other"), dict(exchange, target_track_id="other"),
                  dict(exchange, end_time=1.5), dict(exchange, event_type="turnover")):
        read, = analyze(df, handlers, [wrong])["screen_reads"]
        assert "handoff_time" not in read and read["coverage"] is None
    # A subsequent pass still ends the response.
    read, = analyze(df, handlers, [exchange, dict(exchange, actor_track_id="h", target_track_id="s", start_time=1.5, end_time=1.6)])["screen_reads"]
    assert read["handoff_time"] == .9 and read["coverage"] is None


def test_handoff_cannot_cross_a_stop_or_use_an_isolated_or_distant_touch():
    df, handlers = sequence("drop")
    handlers = {t: "s" if t < .9 else "h" for t in handlers}
    rules = load_tactical_rules()
    for control, stops in [(handlers, [.8]), (handlers | {.7: "other"}, []),
                           ({t: "s" if t < .7 else "h" for t in handlers}, [])]:
        read, = read_screens(df, control, rules, stops=stops)
        assert "handoff_time" not in read
    df.loc[(df.track_id == "s") & (df.timestamp == .8), "observation_state"] = "interpolated"
    read, = read_screens(df, handlers, rules)
    assert "handoff_time" not in read


def local(df, handlers, *, events=(), direction="right", calibration=.8, screens=()):
    from app.pipeline.local_matchups import local_matchups
    meta = {p.track_id: {"team_side": p.team_side} for p in df.itertuples()}
    ball = [dict(timestamp=t, ball_handler_track_id="h", ball_state="dribbling",
                 observation_state="interpolated" if h == "gap" else "observed",
                 confidence=.4 if h == "weak" else .88)
            for t, h in handlers.items()]
    return local_matchups(df, meta, ball, events, start=0, end=3, calibration=calibration,
                          direction=direction, screens=screens)


def short_pick():
    df, _ = sequence()
    return df[df.timestamp.isin([1., 1.2, 1.4]) & (df.track_id != "b")].copy(), {1.: "h", 1.2: "gap", 1.4: "h"}


def test_partial_pick_requires_visible_players_and_bracketed_control():
    df, h = short_pick()
    read, = local(df, h)
    assert read["kind"] == "screen_path" and read["defenders"] == ["a"]
    assert read["coverage"] is None and read["controls"] == 2 and read["samples"] == 3
    pair, = local(df[df.track_id != "a"], h)
    assert pair["kind"] == "pair_path" and not pair["defenders"] and pair["coverage"] is None
    mirrored = df.assign(court_x=94-df.court_x, court_y=50-df.court_y)
    assert local(mirrored, h, direction="left") == [read]
    assert not local(df, h, direction="unknown")
    assert not local(df, h, calibration=.3)
    assert not local(df, {**h, 1.: "weak"})
    assert not local(df, {**h, 1.4: "gap"})
    assert not local(df, {**h, 1.2: "weak"})
    df.loc[(df.track_id == "s") & (df.timestamp == 1.2), "observation_state"] = "interpolated"
    assert not local(df, h)


def test_partial_action_stops_at_events_jumps_and_track_changes():
    df, h = short_pick()
    for event in ("shot", "pass", "turnover", "foul", "rebound"):
        assert not local(df, h, events=[{"event_type": event, "start_time": 1.1}])
    assert not local(df.assign(court_y=25), h)
    assert not local(df.assign(track_id=df.track_id.mask((df.timestamp == 1.4) & (df.track_id == "s"), "new")), h)
    df.loc[df.timestamp == 1.2, "court_x"] += 12
    assert not local(df, h)


def test_pressure_is_not_a_trap_and_needs_the_same_two_defenders():
    df, h = short_pick()
    h[1.2] = "h"
    df = df[df.track_id != "s"]
    df = pd.concat([df, df[df.track_id == "a"].assign(track_id="b", court_x=63)])
    r, = local(df, h)
    assert r["kind"] == "two_close" and r["defenders"] == ["a", "b"]
    assert not r["coverage"] and not r["screener"]
    assert not local(df, {**h, 1.2: "weak"})
    assert not local(df.assign(track_id=df.track_id.mask((df.timestamp == 1.2) & (df.track_id == "a"), "c")), h)
    assert not local(df.assign(court_x=65), h)


@pytest.mark.parametrize(("mode", "label"), [("switch", "Switch"), ("drop", "Drop Coverage"), ("blitz", "Blitz")])
def test_local_defense_requires_four_people_and_respects_full_reads(mode, label):
    df, h = sequence(mode)
    r, = local(df, h)
    assert r["coverage"] == label and r["response_time"] > r["focus"]
    assert r["defenders"] == ["a", "b"]
    assert all(not p["coverage"] for p in local(df, h, events=[{"event_type": "pass", "start_time": 1.55}]))
    assert not local(df, h, screens=read_screens(df, h, load_tactical_rules()))
