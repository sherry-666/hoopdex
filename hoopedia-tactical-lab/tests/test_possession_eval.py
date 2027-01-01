"""The labelling spreadsheet and the scoring of the model against it."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))

import possession_eval as pe  # noqa: E402
from openpyxl import load_workbook  # noqa: E402


def _fill(path: Path, poss=(), events=(), positions=()) -> Path:
    pe.write_template(path)
    wb = load_workbook(path)
    for sheet, rows in ((pe.SHEET_POSS, poss), (pe.SHEET_EVENTS, events), (pe.SHEET_POS, positions)):
        for r, row in enumerate(rows, 2):
            for c, v in enumerate(row, 1):
                wb[sheet].cell(r, c, v)
    wb.save(path)
    return path


def _labels(events, positions=(), passes_complete=False):
    return {"possessions": [{"id": "P01", "video": "a.mp4", "start": 0.0, "end": 20.0, "passes_complete": passes_complete,
                             "events": list(events), "positions": list(positions)}]}


def _shot(t, type_="Pull-Up", zone="Mid-Range", made=True, jersey="30", side="offense", **kw):
    return {"action": "shot", "t": t, "type": type_, "zone": zone, "made": made, "jersey": jersey, "side": side,
            "manual_identity": False, **kw}


def _ev(action, t, jersey=None, side="defense"):
    return {"action": action, "t": t, "jersey": jersey, "side": side, "manual_identity": False}


def test_filled_template_reads_back(tmp_path):
    path = _fill(
        tmp_path / "l.xlsx",
        poss=[("P01", "game.mp4", "1:20", 95.5, "是")],
        events=[("P01", "1:23.4", "投篮", "进攻", "00", "接球投篮", "底角三分", "进"),
                ("P01", 84, "篮板", "防守", 23.0),
                ("P01", "85", "投篮", "进攻", None, "看不清", "油漆区", "看不清")],
        positions=[("P01", "1:21", "进攻", "30", 89, 3)],
    )
    (p,) = pe.read_labels(path)["possessions"]  # P02-P10 were left empty
    assert (p["start"], p["end"], p["passes_complete"]) == (80.0, 95.5, True)
    assert [e["t"] for e in p["events"]] == pytest.approx([83.4, 84, 85])
    assert p["events"][0]["jersey"] == "00" and p["events"][1]["jersey"] == "23"
    assert p["events"][0]["type"] == "Catch and Shoot" and p["events"][0]["made"] is True
    assert p["events"][2]["type"] is None and p["events"][2]["zone"] == "Paint (Non-RA)"
    assert p["positions"] == [{"t": 81.0, "side": "offense", "jersey": "30", "x": 89.0, "y": 3.0}]


def test_every_label_problem_is_listed_with_its_row(tmp_path):
    path = _fill(
        tmp_path / "l.xlsx",
        poss=[("P01", "game.mp4", 10, 20)],
        events=[("P01", 50, "投篮", "进攻"), ("P02", 12, "传球", "进攻"), ("P01", "12s", "扣篮", "进攻")],
        positions=[("P01", 12, "进攻", None, 200, 3)],
    )
    with pytest.raises(pe.LabelErrors) as e:
        pe.read_labels(path)
    text = "\n".join(e.value.problems)
    for part in ("第 2 行：时间 50 秒不在 P01", "第 3 行：回合“P02”", "第 4 行：看不懂的时间“12s”", "第 4 行：“动作”应为", "“球员位置”表第 2 行：x"):
        assert part in text


def test_labels_speak_the_models_vocabulary():
    from app.pipeline import action_recognizer as ar

    assert set(ar._SHOT_TYPE_ZH) <= set(pe.SHOT_TYPES.values())
    assert set(ar._SHOT_ZONE_ZH) <= set(pe.SHOT_ZONES.values())
    assert set(pe.ACTIONS.values()) <= set(ar.ACTION_TYPES)


def test_event_scores():
    labels = _labels([
        _shot(5.0, "Step Back", "Above Break Three", True),
        _shot(12.0, "Pull-Up", "Mid-Range", False),
        _shot(18.0, None, None, None, jersey=None),       # unclear: counts as found, details not scored
        _ev("rebound", 13.0, "7"),
        _ev("pass", 3.0),                                  # passes not marked complete: not scored
    ])
    preds = {"P01": {"tracks": [], "events": [
        _shot(5.6, "Pull-Up", "Above Break Three", None, jersey="30"),
        _shot(14.0),                                       # 2 s off: a miss and an extra
        _shot(18.2),
        _ev("rebound", 13.1, "7", side="offense"),         # right number, wrong team
        _ev("block", 5.1),
    ]}}
    r = pe.score(labels, preds)
    assert r["events"]["shot"] == {"labelled": 3, "predicted": 3, "matched": 2}
    assert r["events"]["rebound"]["matched"] == 1
    assert r["events"]["block"] == {"labelled": 0, "predicted": 1, "matched": 0}
    assert r["events"]["pass"]["labelled"] == 0
    f = r["fields"]
    assert (f["type"]["right"], f["type"]["total"]) == (0, 1)
    assert (f["zone"]["right"], f["zone"]["total"]) == (1, 1)
    assert (f["three"]["right"], f["three"]["total"]) == (1, 1)
    assert f["made"] == {"right": 0, "total": 1, "no_answer": 1}
    assert (f["player"]["right"], f["player"]["total"]) == (1, 2)
    report = pe.render_report(r, [])
    assert "后撤步 → 认成 急停跳投：1 次" in report and "| P01 | 0:12.0 | 投篮 | 漏掉了 |" in report


def test_position_scores():
    gt = [{"t": 5.0, "side": s, "jersey": None, "x": x, "y": 10.0} for s, x in (("offense", 50.0), ("defense", 53.0), ("offense", 80.0))]

    def track(side, x, state="observed", t=5.05):
        return {"jersey": None, "side": side, "manual_identity": False, "points": [(t, x, 10.0, state)]}

    tracks = [track("offense", 51.0), track("offense", 55.0), track("defense", 20.0), track("referee", 80.0),
              track("offense", 80.0, state="manual"), track("offense", 80.0, t=6.0)]
    p = pe.score(_labels([], gt), {"P01": {"events": [], "tracks": tracks}})["positions"]
    assert (p["labelled"], p["found"], p["extra"]) == (3, 2, 1)
    assert (p["side_right"], p["side_total"]) == (1, 2)
    assert p["error_ft"]["median"] == 1.5 and p["error_ft"]["max"] == 2.0


def test_hand_corrections_and_double_steals_are_not_credited():
    tracks = [{"track_id": "a", "team_side": "defense", "jersey_number": "5", "identity_source": "ocr"},
              {"track_id": "b", "team_side": "offense", "jersey_number": "9", "identity_source": "manual"}]

    def ev(kind, t, tid, **kw):
        return {"event_type": kind, "start_time": t, "actor_track_id": tid, "source": "layer2", **kw}

    out = pe.predictions_from_payloads([{"tracks": tracks, "trajectories": {}, "events": [
        ev("steal", 5.0, "a"), ev("turnover", 5.0, "b"), ev("turnover", 9.0, "b"), ev("screen", 6.0, "b"),
        ev("shot", 3.0, "b", shot_zone="In The Paint (Non-RA)"), ev("shot", 40.0, "b"),
    ]}], 0.0, 20.0)["events"]
    assert [(e["action"], e["t"]) for e in out] == [("shot", 3.0), ("steal", 5.0), ("turnover", 9.0)]
    assert out[0]["zone"] == "Paint (Non-RA)" and out[0]["manual_identity"] and not out[1]["manual_identity"]


def test_scores_from_the_workbench_database(tmp_path, monkeypatch, capsys):
    from app import database
    from app.config import get_settings
    from app.models import PlayerIdentity, PlayerTrack, Possession, PossessionEvent, ShotEvent, Video

    url = f"sqlite:///{tmp_path / 'lab.db'}"
    monkeypatch.setitem(os.environ, "DATABASE_URL", url)
    get_settings.cache_clear()
    old = database.engine
    engine = database._make_engine(url)
    database.SessionLocal.configure(bind=engine)
    try:
        database.init_db(engine)
        with database.SessionLocal() as db:
            v = Video(title="Game 1", original_filename="game1.mp4", file_path="x")
            db.add(v)
            db.flush()
            p = Possession(video_id=v.id, start_time=0.0, end_time=20.0, tracking_parquet_path=str(tmp_path / "none.parquet"))
            db.add(p)
            db.flush()
            t = PlayerTrack(possession_id=p.id, video_id=v.id, track_num=1, team_side="offense")
            db.add(t)
            db.flush()
            db.add_all([
                PlayerIdentity(track_id=t.id, possession_id=p.id, display_name="x", jersey_number="30", source="ocr"),
                PossessionEvent(possession_id=p.id, event_type="shot", start_time=8.2, end_time=9.0, actor_track_id=t.id, source="layer2"),
                ShotEvent(possession_id=p.id, shooter_track_id=t.id, timestamp=8.2, shot_type="Pull-Up", shot_zone="Corner Three", shot_made=True),
            ])
            db.commit()
        path = _fill(tmp_path / "l.xlsx",
                     poss=[("P01", "Game1", 0, 20), ("P02", "other.mp4", 0, 5)],
                     events=[("P01", 8.4, "投篮", "进攻", 30, "接球投篮", "底角三分", "进")])
        assert pe.main(["score", str(path)]) == 0
        out = capsys.readouterr().out
        assert "标注了 2 个回合，其中 1 个有模型结果" in out and "没有叫“other.mp4”的视频" in out
        assert "接球投篮 → 认成 急停跳投：1 次" in out
        assert (tmp_path / "l.report.md").exists() and (tmp_path / "l.report.json").exists()
        assert pe.main(["template", str(path)]) == 2  # never overwrites filled labels
    finally:
        database.SessionLocal.configure(bind=old)
        engine.dispose()
        monkeypatch.undo()
        get_settings.cache_clear()


def test_screen_scoring_is_opt_in_and_distinguishes_roles(tmp_path):
    path = _fill(tmp_path / "screen.xlsx", poss=[("P01", "a", 0, 10, "否", "", "是")],
                 events=[("P01", "4.8", "有球掩护", "进攻", "00", None, None, None, None, "7")])
    labels = pe.read_labels(path)
    tracks = [{"track_id": str(i), "jersey_number": num, "team_side": "offense"}
              for i, num in enumerate(["00", "9"])]
    read = {"contact_time": 5., "screener": "0", "handler": "1"}
    pl = {"tracks": tracks, "screen_reads": [read, dict(read, source="manual")],
          "events": [{"event_type": "screen", "start_time": 5., "source": "rules"}]}
    preds = {"P01": pe.predictions_from_payloads([pl], 0, 10)}
    res = pe.score(labels, preds)
    assert res["events"]["screen"] == {"matched": 1, "labelled": 1, "predicted": 1}
    assert res["fields"]["screener"]["right"] == 1
    assert res["fields"]["handler"]["right"] == 0
    assert "持球人错" in pe.render_report(res, [])
    tracks[1]["is_confirmed"] = True
    assert pe.score(labels, {"P01": pe.predictions_from_payloads([pl], 0, 10)})["fields"]["handler"]["total"] == 0
    assert pe.score(_labels([]), preds)["events"]["screen"]["predicted"] == 0


def test_ball_screen_replay_uses_contact_time_without_workbench_edits():
    from test_screen_reads import sequence
    df, handlers = sequence()
    payload = {"possession_id": "p", "start_time": 0., "end_time": 3.,
               "tracks": [{"track_id": tid, "team_side": "offense" if tid in "hs" else "defense"}
                          for tid in "hsab"], "events": [],
               "ball": [{"timestamp": t, "ball_handler_track_id": h, "observation_state": "observed"}
                        for t, h in handlers.items()]}
    evidence = pe.screen_evidence(payload, df)
    assert evidence["screen_diagnostics"]["proximity_frames"] > 0
    screen, = evidence["screen_reads"]
    assert screen["handler"] == "h" and screen["screener"] == "s"
    assert screen["start_time"] < screen["contact_time"] < screen["end_time"]
    df.loc[df.track_id == "s", "observation_state"] = "manual"
    assert not pe.screen_evidence(payload, df)["screen_reads"]


def test_tracking_diagnostics_do_not_union_nearby_samples():
    tracks = [{"side": side, "points": [(t, x, 20, state)]} for side, t, x, state in [
        ("offense", 3, 1, "observed"), ("defense", 3.1, 1, "observed"), ("offense", 3, 2, "manual"),
        ("defense", 3, 2, "interpolated"), ("defense", 3, -5, "observed"), ("referee", 3, 1, "observed")]]
    assert pe.tracking_at(tracks, 3.02, [3., 3.1], [3.]) == {
        "timestamp": 3., "offense": 1, "defense": 0, "interpolated": 1, "handler": True}
    assert pe.tracking_at(tracks, 3.02, [3.02, 3.1])["offense"] == 0
    assert pe.tracking_at(tracks, 4)["timestamp"] is None


def test_template_for_100_has_range_validation_and_preserves_ids(tmp_path):
    path = tmp_path / "set.xlsx"
    pe.write_template(path, 100)
    wb = load_workbook(path)
    assert wb.defined_names["PossessionIDs"].attr_text.endswith("$A$101")
    assert wb[pe.SHEET_POSS]["A101"].value == "P100"
    assert wb[pe.SHEET_EVENTS]["J2"].number_format == "@"
    assert wb[pe.SHEET_EVENTS].data_validations.dataValidation[0].formula1 == "PossessionIDs"
