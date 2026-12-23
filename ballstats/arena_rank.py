"""How the AI arena ranks its predictors.

A predictor needs MIN_GAMES graded games to be ranked. The ranked ones are compared on the same games, those every one
of them has a pick for (an explicit abstention is a pick: a miss, and 50% for the Brier score). While fewer than
MIN_GAMES such games exist, each is scored on its own games instead and `shared` is false. Order: Brier score, lowest
first. "Upsets" counts the right picks a predictor made against the majority of the AI models."""

import os

MIN_GAMES = max(1, int(os.environ.get("AI_ARENA_MIN_GAMES") or 10))


def line(rows: list[tuple[bool | None, float | None, bool]], brier: bool = True) -> dict:
    """Hit rate and Brier of (picked the home team, home win probability, home team won); None, None for an
    abstention, which counts as a miss and as a 50% guess in the Brier score, so passing on hard games gains nothing."""
    n = len(rows)
    correct = sum(pick is not None and pick == won for pick, _, won in rows)
    error = sum(((0.5 if p is None else p) - won) ** 2 for _, p, won in rows) if brier else None
    return {"games": n, "correct": correct, "hit_rate": round(correct / n, 4) if n else None,
            "abstained": sum(pick is None for pick, _, _ in rows),
            "error_sum": error, "brier": round(error / n, 4) if n and error is not None else None}


def majority(picks: dict) -> bool | None:
    """Whether most models picked the home team; None on a tie or without picks."""
    votes = [v[0] for v in picks.values() if v is not None]
    home = sum(votes)
    return None if 2 * home == len(votes) else 2 * home > len(votes)


def entries(game: dict, hoopedia: dict[str, float]) -> dict[str, tuple[bool, float] | None]:
    """Every predictor's pick of one game as (picked home, home probability), None for an abstention. A predictor with
    no pick stored is absent."""
    out = dict(game["picks"])
    probs = [v[1] for v in game["picks"].values() if v is not None]
    if probs:
        mean = sum(probs) / len(probs)
        out["consensus"] = (mean >= 0.5, mean)
    if game["game_id"] in hoopedia:
        p = hoopedia[game["game_id"]]
        out["hoopedia"] = (p >= 0.5, p)
    return out


def rank(games: list[dict], models: list[str], hoopedia: dict[str, float], min_games: int = MIN_GAMES) -> dict:
    """games: finished, with home, winner, picks {model: (picked home, probability) | None} and rank_home."""
    picked = [(g, entries(g, hoopedia)) for g in games]
    count = {i: sum(i in e for _, e in picked) for i in [*models, "consensus", "hoopedia"]}
    ids = [i for i, n in count.items() if n >= min_games]
    common = [(g, e) for g, e in picked if all(i in e for i in ids)] if ids else []
    shared = len(common) >= min_games
    used = common if shared else picked
    lines = {}
    for i in ids:
        rows = [(g, e[i]) for g, e in used if i in e]
        won = lambda g: g["winner"] == g["home"]
        lines[i] = line([(*(v or (None, None)), won(g)) for g, v in rows])
        lines[i]["upsets"] = None if i == "consensus" else sum(
            v is not None and v[0] == won(g) and majority(g["picks"]) == (not v[0]) for g, v in rows)
    return {"min_games": min_games, "shared": shared, "games": len(used),
            "order": sorted(ids, key=lambda i: (lines[i]["brier"], -lines[i]["hit_rate"])), "lines": lines,
            "home": line([(True, None, g["winner"] == g["home"]) for g, _ in used], brier=False),
            "standings": line([(g["rank_home"], None, g["winner"] == g["home"]) for g, _ in used], brier=False)}
