"""One AI model's page (ai_models.py)."""
import datetime as dt

import pytest

from ballstats import ai_arena, ai_models, arena_rank

ME, *OTHERS = [m.id for m in ai_arena.MODELS[:4]]


def game(i, mine, others, home_won=True):
    """mine and others: home win probabilities; None is an abstention."""
    pick = lambda p: None if p is None else {"home": p >= 0.5, "prob": p}
    return {"game_id": str(i), "game_date": dt.date(2026, 12, 20), "home": "H", "away": "A", "home_score": 100 + home_won,
            "away_score": 100 + (not home_won), "winner": "H" if home_won else "A", "hoopedia": 0.6,
            "picks": {ME: pick(mine), **{m: pick(p) for m, p in zip(OTHERS, others)}}}


def arena(games):
    lines = {m.id: arena_rank.line([]) for m in ai_arena.MODELS}
    lines[ME] = arena_rank.line([(*((v["home"], v["prob"]) if (v := g["picks"][ME]) else (None, None)), g["winner"] == "H") for g in games])
    board = {"models": lines, "ranking": {"order": ["hoopedia", OTHERS[0], ME], "lines": {ME: lines[ME]}, "shared": True}}
    return {"season": "2026-27", "games": games, "boards": {"season": board, "last7": board}}


GAMES = [game(1, 0.55, [0.2, 0.3, 0.6]),                    # right, one other model too: 2 of 4 is not most of them wrong
         game(2, 0.45, [0.8, 0.8, 0.8], home_won=False),    # right alone
         game(3, 0.9, [0.8, 0.8, 0.2], home_won=False),     # wrong and very sure
         game(4, 0.6, [0.8, 0.8, 0.2], home_won=False),
         game(5, None, [0.8, 0.8, 0.8])]


def build(picks=(), costs=()):
    return ai_models.build(ai_arena.MODELS[0], arena(GAMES), list(costs), list(picks))


def pick(g, stage, winner, reason=None):
    return {"game_id": str(g), "stage": stage, "winner": winner, "home_win_prob": 0.5, "reason": reason, "abstained": False}


def test_best_call_is_the_lonely_one_and_worst_the_surest_miss():
    r = build([pick(3, "early", "H", "first"), pick(3, "final", "H", "last")])["review"]
    assert r["best"]["game_id"] == "2" and r["best"]["prob"] == pytest.approx(0.55) and r["best"]["right_n"] == 1
    assert r["worst"]["game_id"] == "3" and r["worst"]["reason"] == "last"
    assert (r["named"], r["right"], r["home"], r["home_won"], r["upsets"]) == (4, 2, 3, 1, 1)


def test_a_changed_pick_is_marked_and_counted():
    d = build([pick(2, "early", "H"), pick(2, "final", "A"), pick(4, "early", "A"), pick(4, "final", "H")])
    assert (d["review"]["flips"], d["review"]["flips_right"]) == (2, 1)
    assert [g["first"] for g in d["games"]] == [None, "H", None, "A", None]


def test_an_abstention_has_no_pick():
    g = build()["games"][4]
    assert g["pick"] is None and g["prob"] is None and g["n"] == 4


def test_place_skips_hoopedia_and_unpriced_picks_do_not_lower_the_average():
    row = {"tokens_in": 1, "tokens_out": 1, "since": dt.date(2026, 12, 19)}
    d = build(costs=[{"model": ME, "usd": 0.3, "paid": 3, **row}, {"model": OTHERS[0], "usd": 0.1, "paid": 10, **row},
                     {"model": OTHERS[1], "usd": 0.0, "paid": 0, **row}])
    assert d["place"] == 2 and d["ranked"] == 2
    assert d["cost"]["each"] == pytest.approx(0.1) and (d["cost"]["place"], d["cost"]["priced"]) == (2, 2)


def test_every_arena_model_has_a_profile_and_its_own_address():
    assert set(ai_models.PROFILES) == {m.id for m in ai_arena.MODELS}
    assert len(ai_models.BY_SLUG) == len(ai_arena.MODELS) and "qwen3-7-plus" in ai_models.BY_SLUG
    assert ai_models.path("liquid/lfm-3-1.7b:free") is None
