"""The AI arena leaderboard's rules (arena_rank.py)."""
import pytest

from ballstats import arena_rank


def game(i, picks, home_won=True):
    return {"game_id": str(i), "home": "H", "away": "A", "winner": "H" if home_won else "A", "rank_home": True, "picks": picks}


HOME, AWAY = (True, 0.8), (False, 0.3)


def test_only_games_every_ranked_model_picked_count():
    games = [game(i, {"a": HOME, "b": (True, 0.6)}) for i in range(10)]
    games += [game(20 + i, {"a": (False, 0.1)}) for i in range(5)]          # b has none of these: a's misses don't count
    r = arena_rank.rank(games, ["a", "b"], {}, 10)
    assert r["shared"] and r["games"] == 10
    assert r["lines"]["a"]["games"] == r["lines"]["b"]["games"] == 10
    assert r["order"][0] == "a" and r["lines"]["a"]["brier"] == 0.04


def test_brier_comes_before_hit_rate():
    # a is right more often but overconfident when wrong; b's probabilities are better.
    games = [game(i, {"a": (True, 0.99), "b": (True, 0.7) if i < 6 else (False, 0.45)}, home_won=i < 7) for i in range(10)]
    r = arena_rank.rank(games, ["a", "b"], {}, 10)
    assert r["lines"]["a"]["hit_rate"] == 0.7 and r["lines"]["b"]["brier"] < r["lines"]["a"]["brier"]
    assert r["order"].index("b") < r["order"].index("a")


def test_a_model_short_of_games_neither_ranks_nor_shrinks_the_sample():
    games = [game(i, {"a": HOME, "b": HOME} | ({"late": HOME} if i < 9 else {})) for i in range(12)]
    r = arena_rank.rank(games, ["a", "b", "late"], {}, 10)
    assert "late" not in r["lines"] and r["games"] == 12


def test_too_few_shared_games_falls_back_to_each_models_own():
    games = [game(i, {"a": HOME}) for i in range(10)] + [game(20 + i, {"b": HOME}) for i in range(11)]
    r = arena_rank.rank(games, ["a", "b"], {}, 10)
    assert not r["shared"] and (r["lines"]["a"]["games"], r["lines"]["b"]["games"]) == (10, 11)


def test_upsets_need_a_right_pick_against_a_clear_majority():
    picks = {"a": AWAY, "b": HOME, "c": HOME, "d": None}
    r = arena_rank.rank([game(1, picks, home_won=False)], list(picks), {"1": 0.4}, 1)
    assert r["lines"]["a"]["upsets"] == 1 and r["lines"]["hoopedia"]["upsets"] == 1
    assert r["lines"]["b"]["upsets"] == r["lines"]["d"]["upsets"] == 0 and r["lines"]["consensus"]["upsets"] is None
    assert r["lines"]["d"]["abstained"] == 1 and r["lines"]["d"]["brier"] == 0.25
    tie = arena_rank.rank([game(1, {"a": AWAY, "b": HOME}, home_won=False)], ["a", "b"], {}, 1)
    assert tie["lines"]["a"]["upsets"] == 0


def test_nothing_graded_yet():
    r = arena_rank.rank([], ["a"], {}, 10)
    assert r["order"] == [] and r["games"] == 0


@pytest.mark.parametrize("value,expected", [("25", 25), ("", 10), ("0", 1)])
def test_the_minimum_is_configurable(monkeypatch, value, expected):
    import importlib
    with monkeypatch.context() as m:
        m.setenv("AI_ARENA_MIN_GAMES", value)
        assert importlib.reload(arena_rank).MIN_GAMES == expected
    importlib.reload(arena_rank)
