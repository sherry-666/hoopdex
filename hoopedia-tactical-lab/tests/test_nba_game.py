"""No credentials, network or game footage required."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.pipeline.nba_game import lineup_at, match, normalize
from app.pipeline.scene_detector import parse_broadcast_scorebug
from app.video_probe import probe, sample


def bundle(*actions):
    def team(tid):
        return {"teamId": tid, "teamTricode": "AAA" if tid == 1 else "BBB", "players": [
            dict(personId=tid*10+i, firstName="Alex", familyName=f"Player{chr(65+i)}",
                 jerseyNum=str(i), position="G" if i < 5 else "") for i in range(7)]}

    gid = "0021500675"
    return {"game_id": gid, "pbp": {"game": {"gameId": gid, "actions": list(actions)}},
            "box": {"boxScoreTraditional": {"gameId": gid, "awayTeam": team(1), "homeTeam": team(2)}}}


def action(n, actor, kind="Missed Shot", desc="", period=1, clock="PT08M00.00S", **kw):
    return dict(actionNumber=n, personId=actor, teamId=actor//10, period=period, clock=clock,
                actionType=kind, description=desc, videoAvailable=1, **kw)


def clip(**kw):
    return SimpleNamespace(**dict(dict(quarter=1, game_clock="8:03", start_time=0, end_time=5,
                                      score_away=None, score_home=None, is_replay=False), **kw))


def test_stopped_clock_and_historical_alias():
    game = normalize(bundle(action(24, 10), action(25, 10, "Substitution", "SUB: Oldname FOR PlayerA"),
                            action(26, 15, "Turnover"),
                            action(27, 15, "Substitution", "SUB: PlayerA FOR Oldname", clock="PT05M10.00S")))
    assert lineup_at(game, 1, "08:00", 24)["away"] == [10, 11, 12, 13, 14]
    assert lineup_at(game, 1, "08:00")["away"] == [11, 12, 13, 14, 15]
    assert lineup_at(game, 1, "5:11")["away"] == [11, 12, 13, 14, 15]
    assert lineup_at(game, 1, "05:09")["away"] == [10, 11, 12, 13, 14]
    assert match(game, clip())["status"] == "ambiguous"
    with pytest.raises(ValueError):
        lineup_at(game, 1, "08:01", 24)


def test_period_reset_and_unknown_change_never_reuse_previous_five():
    game = normalize(bundle(action(1, 10), action(2, 10, "Substitution", "SUB: Someone FOR PlayerA"),
                            *[action(i, i, period=2) for i in range(12, 17)],
                            action(40, 20, period=5, clock="PT02M30.00S")))
    assert lineup_at(game, 1, "7:59")["away"] is None
    assert lineup_at(game, 2, "10:00") == {"home": None, "away": [12, 13, 14, 15, 16]}
    assert lineup_at(game, 5, "02:30") == {"home": None, "away": None}
    with pytest.raises(ValueError):
        lineup_at(game, 5, "6:00")


def test_reject_mixed_games_replays_missing_clocks_and_wrong_scores():
    raw = bundle(action(1, 10, "Made Shot", scoreHome="0", scoreAway="2"))
    game = normalize(raw)
    assert match(game, clip(is_replay=True))["status"] == "replay"
    assert match(game, clip(game_clock=None))["status"] == "missing_clock"
    assert match(game, clip(quarter=2))["status"] == "unmatched"
    assert match(game, clip(score_home=2, score_away=0))["status"] == "unmatched"
    assert match(game, clip(score_home=0, score_away=2))["event"]["number"] == 1
    raw["game_id"] = "0021500571"
    with pytest.raises(ValueError):
        normalize(raw)


def test_same_number_block_is_evidence_not_a_duplicate_shot():
    game = normalize(bundle(action(25, 10), action(25, 20, "", "B BLOCK (1 BLK)")))
    event = match(game, clip())["event"]
    assert event["defense"]["player_id"] == 20
    assert list(sample(game)) == [("Block", 25)]


def test_metadata_flag_does_not_imply_access():
    def handler(req):
        assert req.url.params["GameID"] == "0021500675"
        return httpx.Response(200, json={"resultSets": {"Meta": {"videoUrls": []}}})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert probe(client, "0021500675", 25) == "no_url"


@pytest.mark.parametrize("words", [["1st11:47"], ["ISTQTR", "11:47"]])
def test_local_broadcast_clock(words):
    def ocr(_):
        return [[[[10, 10]]*4, w, .95] for w in words], None

    read = parse_broadcast_scorebug(np.zeros((720, 1280, 3), np.uint8), ocr_engine=ocr, region="right")
    assert (read.quarter_int, read.game_clock) == (1, "11:47")


def test_upload_handoff_and_recoverable_queue(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker
    from app import batch, database
    from app.config import get_settings
    from app.main import create_app
    from app.models import ProcessingJob
    from app.routers import videos

    engine = database._make_engine(f"sqlite:///{tmp_path}/db")
    database.init_db(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(batch, "SessionLocal", sessions)
    monkeypatch.setattr(database, "SessionLocal", sessions)
    monkeypatch.setattr(get_settings(), "data_dir", tmp_path)
    get_settings().ensure_dirs()
    monkeypatch.setattr(videos, "probe_video", lambda _: SimpleNamespace(
        width=1280, height=720, fps=30, is_vfr=False, duration_seconds=5, frame_count=150, codec="h264", pts_timebase="1/30"))
    monkeypatch.setattr(videos, "generate_thumbnail", lambda *a, **kw: None)
    monkeypatch.setattr(videos, "needs_browser_proxy", lambda *a: False)

    (tmp_path / "clip.mp4").write_bytes(b"test")
    (tmp_path / "game.json").write_text(json.dumps(bundle(action(1, 10))))
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps([{"bundle": "game.json", "video": "clip.mp4"}]))
    batch.enqueue(manifest)
    with sessions() as db:
        job = db.query(ProcessingJob).one()
        assert job.status == "queued" and not job.params_json["run_gemini"]
        job.status = "running"  # simulate a process exiting mid-job
        db.commit()
        vid = job.video_id

    client = TestClient(create_app())
    url = f"/api/videos/{vid}"
    detail = client.get(url).json()
    assert detail["possessions"] == []  # no placeholder blocking segmentation
    assert detail["game"]["home_jersey_color"] is None and detail["game"]["away_jersey_color"] is None
    assert detail["game"]["nba_game_id"] == "0021500675" and len(detail["roster"]) == 14
    assert client.get(url + "/lineup?period=1&clock=8:00").json()["lineup"]["home"] == [20, 21, 22, 23, 24]
    assert client.get(url + "/lineup?period=1&clock=8:63").status_code == 422
    assert client.post("/api/videos/upload", files={"file": ("x.mp4", b"x"),
                       "nba_bundle": ("x.json", b"{}")}).status_code == 422

    calls = []

    def execute(jid, video_id, params):
        calls.append(video_id)
        with sessions() as db:
            db.get(ProcessingJob, jid).status = "completed"
            db.commit()

    monkeypatch.setattr(batch, "_execute_video_job", execute)
    batch.work()
    assert not calls
    batch.work(recover=True)
    batch.work()
    assert calls == [vid]
    engine.dispose()


def test_clock_jump_cuts_same_camera_without_trailing_fragment(monkeypatch):
    from app.pipeline import ocr_identity, scene_detector as scenes

    capture = SimpleNamespace(
        isOpened=lambda: True, release=lambda: None, grab=lambda: True,
        get=lambda k: 2 if k == scenes.cv2.CAP_PROP_FPS else 20,
        read=lambda: (True, np.zeros((180, 320, 3), dtype=np.uint8)),
    )
    monkeypatch.setattr(scenes.cv2, "VideoCapture", lambda _: capture)
    monkeypatch.setattr(scenes, "estimate_court_visibility_ratio", lambda _: .6)
    monkeypatch.setattr(ocr_identity, "_get_rapidocr", lambda: object())
    clocks = iter([660, 659, 658, 657, 656, 500, 499, 498, 497, 380, 379])

    def hud(*args, **kwargs):
        t = next(clocks)
        return scenes.ScorebugReading(quarter="Q1", quarter_int=1, game_clock=f"{t//60}:{t%60:02d}",
                                      clock_seconds=t, has_scorebug=True)

    monkeypatch.setattr(scenes, "parse_broadcast_scorebug", hud)
    segments = scenes.detect_scenes_and_possessions(Path("test"), highlight_teams={"away": "AAA", "home": "BBB"})
    assert [(s.start_time, s.end_time, s.game_clock) for s in segments] == [(0, 5, "11:00"), (5, 10, "8:20")]
