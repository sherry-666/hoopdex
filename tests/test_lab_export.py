from unittest.mock import Mock

import pytest

from ballstats.lab_export import game_bundle


def test_game_bundle_only_returns_the_two_cached_bodies():
    conn = Mock()
    conn.execute.return_value = [("PlayByPlayV3", {"game": {}}), ("BoxScoreTraditionalV3", {"boxScoreTraditional": {}})]
    assert game_bundle(conn, "0021500675") == {
        "game_id": "0021500675", "pbp": {"game": {}}, "box": {"boxScoreTraditional": {}},
    }
    sql, params = conn.execute.call_args.args
    assert params == ("0021500675",)
    assert "status='ok'" in sql and "raw.raw_response" in sql
    conn.execute.return_value = [("PlayByPlayV3", {})]
    with pytest.raises(ValueError, match="missing"):
        game_bundle(conn, "0021500675")
    with pytest.raises(ValueError, match="ten-digit"):
        game_bundle(conn, "../untrusted")
