"""The Tactics Lab at /tactics: ten offenses, ten defenses and which beats which.

The words and diagrams live in playbook.json, in both languages, so the server-rendered pages (seo.py) and the app
(/api/tactics) never drift apart. The counters are judgment, not data: say so wherever they are shown.

playbook.json
  attributes  what a position can need: its name, a one-line meaning and the player stats (with weights) behind it
  offense, defense  the tactics. A position is in feet from the basket, as in web/src/court.ts. `players` are the
              offense at the start; a defense also has its own `defenders` and the `weak` spots it leaves open,
              named below the spot or, where a player stands there, `above` it.
              A step has the offense's `moves` (dribble, cut or screen, then where to), `passes`, the `shot` and, for a
              defense, where its `defenders` go; whoever is not named stays put.
              Each of the `variants` is a play of its own: `steps` without words and, where they differ from its tactic's,
              the `players`, the `ball` and the `defenders`. An offense's variant may show the few defenders it is about,
              never all five: five make it a diagram of the defense.
              The app turns steps into motion (timeline in web/src/tacticsLab.ts); nothing here says how fast.
  counters    offense id -> defense id -> score (+2 the offense is well ahead ... -2 the defense is) and why;
              `verdicts` puts the five scores in words, `note` says what the table is
"""

import json
import math
from functools import lru_cache
from pathlib import Path

import pandas as pd

BOOK = json.loads((Path(__file__).with_name("playbook.json")).read_text(encoding="utf-8"))
SIDES = ("offense", "defense")
BY_ID = {t["id"]: t for side in SIDES for t in BOOK[side]}
COUNTERS = "counters"            # /tactics/counters, the table; not a tactic's id


def _localize(value, lang: str):
    if isinstance(value, dict):
        if value.keys() == {"zh", "en"}:
            return value[lang]
        return {k: _localize(v, lang) for k, v in value.items()}
    return [_localize(v, lang) for v in value] if isinstance(value, list) else value


@lru_cache(maxsize=2)
def book(lang: str) -> dict:
    """The whole playbook in one language. Names keep their English form as name_en: that is what the plays are called."""
    out = _localize(BOOK, lang)
    for side in SIDES:
        for t, raw in zip(out[side], BOOK[side]):
            t["side"], t["name_en"] = side, raw["name"]["en"]
            for v, raw_v in zip(t["variants"], raw["variants"]):
                v["name_en"] = raw_v["name"]["en"]
    out["attributes"] = {k: {"name": a["name"], "tip": a["tip"]} for k, a in out["attributes"].items()}
    return out


# --- "Players who fit": for each position of each tactic, the players whose stats look most like what it needs. ---

MIN_MPG = 24                     # rotation players only, on top of the 500 minutes every comparison asks for
FITS = 3
# Listed heights in cm a position is played at; a role in playbook.json can set its own.
HEIGHTS = {"offense": [(0, 199), (187, 204), (192, 209), (200, 214), (205, 240)],
           "defense": [(0, 197), (187, 204), (193, 209), (200, 214), (205, 240)]}
RATING = {"offense": ("off", 0.25), "defense": ("def", 0.5)}   # how much the side's rating counts next to the attributes
GOOD = 0.3                       # standard deviations above the average from which a needed attribute counts as there


def _z(col: pd.Series) -> pd.Series:
    sd = col.std(ddof=0)
    return ((col - col.mean()) / sd if sd else col * 0).clip(-2.5, 2.5).fillna(0)


def fits(players: list[dict]) -> dict[str, list[list[dict]]]:
    """tactic id -> for each of its five positions, up to three players. No one appears twice in a tactic.

    players: player_id, name, gp, minutes, off, def and stats (feat.player_stats) of one season."""
    pool = [p for p in players if p["gp"] and p["minutes"] / p["gp"] >= MIN_MPG]
    if len(pool) < 5 * FITS:
        return {}
    used = {k for a in BOOK["attributes"].values() for k in a["stats"]} | {"height_cm"}
    stats = pd.DataFrame([p["stats"] for p in pool]).reindex(columns=sorted(used)).astype(float)
    z = stats.apply(_z)
    attr = {name: sum(w * z[k] for k, w in a["stats"].items()) / math.sqrt(sum(w * w for w in a["stats"].values()))
            for name, a in BOOK["attributes"].items()}
    out = {}
    for side in SIDES:
        key, weight = RATING[side]
        rating = weight * _z(pd.Series([p[key] for p in pool], dtype=float))
        for t in BOOK[side]:
            ranked = []          # per position: (has every needed attribute, score, index in the pool), best first
            for role, (lo, hi) in zip(t["roles"], HEIGHTS[side]):
                lo, hi = role.get("height", (lo, hi))
                must, plus = [attr[a] for a in role["must"]], [attr[a] for a in role["plus"]]
                score = (sum(must) + 0.5 * sum(plus)) / (len(must) + 0.5 * len(plus)) + rating
                has = pd.concat(must, axis=1).min(axis=1) >= GOOD
                tall = stats["height_cm"].between(lo, hi)
                ranked.append(sorted(((bool(has[i]), float(score[i]), i) for i in stats.index[tall]), reverse=True))
            taken: set[int] = set()
            picks: list[list[dict]] = [[] for _ in ranked]
            # The position with the clearest best player chooses first.
            for pos in sorted(range(len(ranked)), key=lambda n: -ranked[n][0][1] if ranked[n] else 0):
                free = [r for r in ranked[pos] if r[2] not in taken][:FITS]
                # The first is shown whatever his score; the others only if they really look the part.
                kept = [i for n, (has, score, i) in enumerate(free) if not n or has or score >= 1]
                taken.update(kept)
                picks[pos] = [{"player_id": pool[i]["player_id"], "name": pool[i]["name"]} for i in kept]
            out[t["id"]] = picks
    return out
