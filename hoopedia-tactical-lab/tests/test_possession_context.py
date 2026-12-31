"""Which team attacks, and towards which basket, is read from the court instead of assumed."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.pipeline.detector import Detection  # noqa: E402
from app.pipeline.possession_context import (  # noqa: E402
    MIN_EVIDENCE,
    direction_from_tracks,
    fields_set_by_person,
    infer_direction,
    offense_evidence,
    restandardize,
)

TIMES = [i / 10 for i in range(20)]
ATTACK = [(66, 25), (70, 8), (70, 42), (88, 4), (76, 25)]   # outside, attacking the right basket
DEFEND = [(70, 25), (75, 13), (75, 37), (87, 12), (83, 25)]  # between them and the basket


def _track(num, xy, mirror=False, tag=None):
    x, y = xy
    x = 94 - x if mirror else x
    box = (x * 10, y * 10, x * 10 + 30, y * 10 + 80)
    return SimpleNamespace(track_num=num, points=[
        SimpleNamespace(timestamp=t, bbox=box, court_x=float(x), court_y=float(y), std_court_x=None, std_court_y=None,
                        action_tag=tag, action_score=0.9 if tag else 0.0) for t in TIMES])


def _scene(first, second, mirror=False, holder=None):
    """Tracks 1-5 are labelled offense and 6-10 defense, whatever they are really doing."""
    tracks = [_track(i, xy, mirror, "in_possession" if i == holder else None) for i, xy in enumerate([*first, *second], 1)]
    return tracks, {i: "offense" if i <= 5 else "defense" for i in range(1, 11)}


@pytest.mark.parametrize("mirror,direction", [(False, "right"), (True, "left")])
def test_direction_and_offense_are_read_from_positions(mirror, direction):
    tracks, sides = _scene(ATTACK, DEFEND, mirror)
    assert direction_from_tracks(tracks, sides) == direction
    assert offense_evidence(tracks, sides, {}, direction) >= MIN_EVIDENCE
    swapped, sides = _scene(DEFEND, ATTACK, mirror)
    assert offense_evidence(swapped, sides, {}, direction) <= -MIN_EVIDENCE


def test_fast_break_is_judged_by_where_it_ends():
    xs = {t: [10 + 40 * t] * 5 for t in TIMES}  # from x=10 to x=86
    assert infer_direction(xs) == "right"
    assert infer_direction({t: [48.0] * 5 for t in TIMES}) is None  # still at half-court: unknown


def test_ball_and_spacing_that_disagree_change_nothing():
    tracks, sides = _scene(ATTACK, DEFEND, holder=6)  # spaced like the offense, but the other team has the ball
    assert offense_evidence(tracks, sides, {}, "right") == 0.0
    sides[6] = "referee"  # a holder who is not a player does not count
    assert offense_evidence(tracks, sides, {}, "right") == 1.0


def test_ball_between_opponents_is_not_evidence():
    tracks = [_track(1, (70, 25)), _track(2, (70, 25))]
    ball = {t: [Detection(bbox=(705, 280, 715, 290), score=0.9, class_id=32, label="basketball")] for t in TIMES}
    assert offense_evidence(tracks, {1: "offense", 2: "defense"}, ball, "right") == 0.0
    assert offense_evidence(tracks[:1], {1: "defense"}, ball, "right") == -1.0


def test_restandardize_turns_a_left_attack_to_the_right():
    tracks, _ = _scene(ATTACK, DEFEND, mirror=True)
    restandardize(tracks, "left")
    p = tracks[0].points[0]
    assert (p.court_x, p.std_court_x, p.std_court_y) == (28.0, 66.0, 25.0)


@pytest.fixture
def lab(tmp_path):
    """The API on an empty database, with one possession in it."""
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker

    from app import database, models
    from app.main import create_app

    engine = database._make_engine(f"sqlite:///{tmp_path / 'lab.db'}")
    database.Base.metadata.create_all(engine)
    make = sessionmaker(bind=engine, expire_on_commit=False)
    with make() as db:
        for team in ("home", "away"):
            db.add(models.Team(id=team, abbreviation=team[:3].upper(), name=team))
        db.add(models.Video(id="v", title="Game", original_filename="g.mp4", file_path="g.mp4"))
        db.flush()
        db.add(models.Possession(id="p", code="P001", video_id="v", start_time=0.0, end_time=10.0,
                                 offensive_team_id="home", defensive_team_id="away"))
        db.commit()

    def get_db():
        with make() as db:
            yield db

    app = create_app()
    app.dependency_overrides[database.get_db] = get_db

    def chosen(possession_id):
        with make() as db:
            return fields_set_by_person(db, possession_id)

    yield TestClient(app), chosen
    engine.dispose()


def test_only_a_persons_choice_is_kept(lab):
    client, chosen = lab
    assert chosen("p") == set()  # the defaults of a new possession are open to inference
    client.patch("/api/possessions/p", json={"notes": "x", "offensive_direction": "unknown"})
    assert chosen("p") == set()
    client.patch("/api/possessions/p", json={"offensive_team_id": "away", "defensive_team_id": "home"})
    client.patch("/api/possessions/p", json={"offensive_direction": "left"})
    assert chosen("p") == {"offensive_team_id", "offensive_direction"}

    # It is not an edit on the board: undo and redo leave it alone, and a split carries it over
    assert client.post("/api/possessions/p/manual-edit/undo").json() == {"undone": False}
    assert client.post("/api/possessions/p/manual-edit/redo").json() == {"redone": False}
    second = client.post("/api/possessions/p/split", json={"split_time": 5.0}).json()[1]
    assert chosen(second["id"]) == {"offensive_team_id", "offensive_direction"}


def test_a_new_possession_keeps_only_an_explicit_direction(lab):
    client, chosen = lab
    body = {"video_id": "v", "start_time": 0, "end_time": 5, "offensive_team_id": "home", "defensive_team_id": "away"}
    assert chosen(client.post("/api/possessions", json=body).json()["id"]) == set()
    assert chosen(client.post("/api/possessions", json={**body, "offensive_direction": "left"}).json()["id"]) == {"offensive_direction"}


def test_releasing_direction_preserves_team_override(lab):
    client, chosen = lab
    path = "/api/possessions/p"
    assert client.patch(path, json={"offensive_team_id": "away", "offensive_direction": "left"}).is_success
    assert client.patch(path, json={"offensive_direction": "unknown"}).is_success
    assert chosen("p") == {"offensive_team_id"}
    assert client.patch(path, json={"offensive_team_id": None}).is_success
    assert chosen("p") == set()


def test_estimates_do_not_vote_on_direction_or_reverse_live_possession():
    tracks, sides = _scene(ATTACK, DEFEND, holder=6)
    for track in tracks:
        for point in track.points:
            point.observation_state = "interpolated"
    assert direction_from_tracks(tracks, sides) is None
    assert offense_evidence(tracks, sides, {}, "right") == 0.
    for track in tracks[:4]:
        for point in track.points:
            point.observation_state = "observed"
            point.court_y = 62.
    assert direction_from_tracks(tracks, sides) is None


def test_sparse_finish_never_moves_the_halfway_point_into_the_backcourt():
    xs = {t: [20.] * 8 for t in TIMES[:9]}
    xs.update({t: [] for t in TIMES[9:]})
    xs[1.8] = [75.] * 4
    assert infer_direction(xs) is None
    xs[1.3] = xs[1.6] = [76.] * 4
    assert infer_direction(xs) == "right"
