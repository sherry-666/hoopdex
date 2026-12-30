"""Reference-only evaluation must never silently reward missing or edited data."""
from collections import Counter
import json
from pathlib import Path
import sqlite3
import sys

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import tracking_benchmark as bench


def test_mapping_uses_one_identity_per_clip_and_disallows_singletons():
    votes = Counter({(1, 'A'): 3, (2, 'A'): 2, (1, 'B'): 1})
    assert bench._mapping(votes) == {1: 'A'}
    assert bench._pairs({1: (1, 0), 2: (4, 0)}, {'A': (0, 0), 'B': (14, 0)}) == {1: 'A'}


def test_pass_requires_two_sustained_contacts_and_both_endpoints():
    players = {'A': (2, 0), 'B': (20, 0)}
    samples = {i / 25: (players, 'A' if i < 3 else 'B' if i > 5 else None) for i in range(9)}
    passes = bench.reference_passes(samples)
    assert passes == [(.08, .24, 'A', 'B')]
    pred = [(.08, .24, 8, 9)]
    assert bench.match_passes(pred * 2, passes, {8: 'A', 9: 'B'}) == 1
    assert bench.match_passes(pred, passes, {8: 'B', 9: 'A'}) == 0
    assert bench.match_passes([(.08, .65, 8, 9)], passes, {8: 'A', 9: 'B'}) == 0
    del samples[0.]
    assert not bench.reference_passes(samples)


def test_missing_video_is_a_miss_and_reference_gap_excludes_passes():
    row = dict(step=.1, seconds=.5)
    samples = {t: ({'A': (2, 0)}, 'A') for t in (0., .1, .3)}
    tracks = {0.: {1: (2, 0)}, .1: {2: (2, 0)}}
    c, errors, misses, windows = bench.score(row, samples, tracks, {}, [(0., .2, 1, 2)])
    m = bench.metrics(c, errors)
    assert m['synchronization'] == .6
    assert c['id_switches'] == c['adjacent_matches'] == 1
    assert m['handler_agreement'] is None and m['handler_recall'] == 0
    assert len(misses) == 3 and misses[-1] == [.3, "missing"]
    assert windows is None and c['pass_clips_excluded'] == 1 and m['pass_f1'] is None
    assert m['position_median_ft'] is None


def fixture_data(tmp_path):
    row = dict(database='db', video='game', code='P001', archive='archive.json',
               team=10, step=.1, seconds=.3, event=42, period=1, clock=10.)
    manifest = tmp_path / 'cases.json'
    manifest.write_text(json.dumps([row]))
    points = [[10 + i // 5, i + 1, i * 6, 5, 0] for i in range(10)]
    points.append([-1, -1, 1, 5, 3])
    moments = [[1, 0, 10.3 - i / 25, 0, 0, points] for i in range(8)]
    archive = dict(gameid='abc', events=[dict(eventId='42', moments=moments)])
    (tmp_path / row['archive']).write_text(json.dumps(archive))
    return manifest, row, archive


def test_clock_and_game_must_match(tmp_path):
    _, row, archive = fixture_data(tmp_path)
    with pytest.raises(ValueError, match='game'):
        bench.reference(archive, row, 'wrong', 0.)
    with pytest.raises(ValueError, match='times'):
        bench.reference(archive, row, 'abc', 4.)
    archive['events'][0]['moments'] *= 2
    with pytest.raises(ValueError, match='Repeated'):
        bench.reference(archive, row, 'abc', 0.)


def test_raw_database_roundtrip_and_reject_edits(tmp_path):
    manifest, row, _ = fixture_data(tmp_path)
    path = tmp_path / 'players.parquet'
    pd.DataFrame([dict(timestamp=4 + i / 10, track_id='a', observation_state='observed',
                       court_x=1., court_y=5.) for i in range(3)]).to_parquet(path)
    with sqlite3.connect(tmp_path / 'db') as db:
        db.executescript("""
            CREATE TABLE possessions(id, start_time, end_time, tracking_parquet_path, video_id, game_id, code);
            CREATE TABLE videos(id, title);
            CREATE TABLE games(id, nba_game_id);
            CREATE TABLE court_calibrations(possession_id, video_id, method);
            CREATE TABLE player_tracks(id, track_num, team_side, possession_id, is_deleted);
            CREATE TABLE manual_corrections(possession_id, is_active);
            CREATE TABLE player_identities(possession_id, is_confirmed, source);
            CREATE TABLE ball_tracks(possession_id, timestamp, ball_handler_track_id, ball_state, observation_state, source);
            CREATE TABLE possession_events(possession_id, start_time, end_time, actor_track_id, target_track_id, event_type, source);
            INSERT INTO videos VALUES (1, 'game');
            INSERT INTO games VALUES (2, 'abc');
            INSERT INTO player_tracks VALUES ('a', 9, 'offense', 3, 0);
            INSERT INTO ball_tracks VALUES (3, 4.1, 'a', 'held', 'observed', 'auto');
            INSERT INTO ball_tracks VALUES (3, 4.2, 'a', 'held', 'interpolated', 'auto');
        """)
        db.execute("INSERT INTO possessions VALUES (3,4.,4.4,?,1,2,'P001')", (str(path),))
        db.commit()
        result = bench.run(manifest)['total']
        assert result['handler_agreement'] == 1 and result['handler_coverage'] == .3333
        assert result['position_median_ft'] == 1 and result['position_coverage'] == .1
        manifest.write_text(json.dumps([row, row]))
        with pytest.raises(ValueError, match='Duplicate'):
            bench.run(manifest)
        db.execute("INSERT INTO manual_corrections VALUES (3,1)")
        with pytest.raises(ValueError, match='non-raw'):
            bench.load_raw(db, row)
        db.execute("INSERT INTO court_calibrations VALUES (NULL,1,'manual')")
        with pytest.raises(ValueError, match='manual court'):
            bench.load_raw(db, row)
