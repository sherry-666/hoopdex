#!/usr/bin/env python3
"""Topic scan for the Hoopedia Shorts, from the site's own public data (no keys, reads only).

  python3 scan.py today   [YYYY-MM-DD]   games of the day: the AIs' picks, who switched, where they differ from Hoopedia's model
  python3 scan.py results [YYYY-MM-DD]   finished games of the day: who was right, upsets, lone right AIs, switches that paid off

The date is the US Eastern game date. Default: today; for results before noon Eastern, yesterday.
Lines that start with ">>" are possible topics. Everything printed is a fact from the site; reasons are the AIs' own words.
"""
import json, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
BASE = "https://www.hoopedia.xyz/api/"


def get(path):
    for n in range(3):
        try:
            with urllib.request.urlopen(BASE + path, timeout=40) as r:
                return json.load(r)
        except Exception as e:
            err = e
            time.sleep(1 + n)
    print(f"!! could not read {path}: {err}")
    return None


def picks(arena, rnd):
    r = ((arena or {}).get("rounds") or {}).get(rnd) or {}
    return {p["name"]: p for p in r.get("picks") or [] if not p.get("abstained") and p.get("winner")}


def split(ps, a, b):
    n = {a: 0, b: 0}
    for p in ps.values():
        n[p["winner"]] = n.get(p["winner"], 0) + 1
    return n


def why(p):
    return f"{p['name']}: {p['reason']}"


def switches(early, final):
    return [(n, early[n]["winner"], final[n]["winner"]) for n in final if n in early and early[n]["winner"] != final[n]["winner"]]


def today(day):
    games = sorted((g for g in get("schedule") or [] if g["game_date"] == day), key=lambda g: g["tipoff"] or "")
    print(f"# {day}: {len(games)} games")
    with ThreadPoolExecutor(6) as ex:
        arena = list(ex.map(lambda g: get("ai-arena/game/" + g["game_id"]), games))
        pred = list(ex.map(lambda g: get("predict/game/" + g["game_id"]), games))
    for g, a, p in zip(games, arena, pred):
        h, w = g["home_team"], g["away_team"]
        tip = datetime.fromisoformat(g["tipoff"].replace("Z", "+00:00")).astimezone(ET).strftime("%-I:%M %p ET") if g["tipoff"] else "?"
        print(f"\n## {w} at {h}, {tip}  (game {g['game_id']}; team rating {w} {g.get('away_ovr')}, {h} {g.get('home_ovr')})")
        if g["completed"]:
            print(f"finished {w} {g['away_score']}, {h} {g['home_score']}")
        hw = g.get("home_win")
        model = None
        if hw is not None:
            model = h if hw >= .5 else w
            print(f"Hoopedia's model: {model} {max(hw, 1 - hw):.0%}")
        early, final = picks(a, "early"), picks(a, "final")
        now, rnd = (final, "final") if final else (early, "early")
        if not now:
            print("no AI picks yet")
        else:
            n = split(now, h, w)
            fav = max(n, key=n.get)
            print(f"AI picks ({rnd}): {h} {n[h]}, {w} {n[w]}")
            few = [p for p in now.values() if p["winner"] != fav]
            if not few:
                print(f">> all {len(now)} AIs take {fav}")
            elif len(few) <= 3:
                print(f">> only {len(few)} of {len(now)} go against {fav}:")
                for p in few:
                    print("   -", why(p))
            elif min(n.values()) >= .4 * len(now):
                print(">> the AIs are split")
            if model and model != fav and n[h] != n[w]:
                print(f">> Hoopedia's model ({model}) disagrees with most AIs ({fav})")
            if g.get("home_ovr") and g.get("away_ovr"):
                low = h if g["home_ovr"] < g["away_ovr"] else w
                if fav == low and abs(g["home_ovr"] - g["away_ovr"]) >= 3:
                    print(f">> counter-intuitive: most AIs take {fav}, the lower-rated team")
            sw = switches(early, final)
            if sw:
                print(f">> {len(sw)} AIs switched between the early and the final round:")
                for name, x, y in sw:
                    print(f"   - {x} to {y}, {why(final[name])}")
            print("two reasons for the favourite:")
            for q in sorted((q for q in now.values() if q["winner"] == fav), key=lambda q: -abs(q["home_win_prob"] - .5))[:2]:
                print("   -", why(q))
        out = [i for i in (p or {}).get("injuries") or [] if (i.get("available") or 0) < 1 and (i.get("ovr") or 0) >= 78]
        if out:
            print("key injuries: " + "; ".join(f"{i['name']} ({i['team']}) {i['status']}, {i.get('reason') or '?'}, missed {i.get('missed')}" for i in out))


def results(day):
    games = [g for g in (get("record") or {}).get("games", []) if g["game_date"] == day]
    left = {g["game_id"]: f"{g['away_team']} at {g['home_team']}" for g in get("schedule") or [] if g["game_date"] == day and not g["completed"]}
    left.update({g["game_id"]: f"{g['away']} at {g['home']}" for g in (get("prediction-summary") or {}).get("pending", []) if g["game_date"] == day})
    print(f"# {day}: {len(games)} games graded" + (", NOT finished or not in yet: " + ", ".join(left.values()) if left else ""))
    with ThreadPoolExecutor(6) as ex:
        arena = list(ex.map(lambda g: get("ai-arena/game/" + g["game_id"]), games))
        rev = list(ex.map(lambda g: get("review/" + g["game_id"]), games))
    total, right, model_ok, by = 0, 0, 0, {}
    for g, a, r in zip(games, arena, rev):
        h, w, win = g["home"], g["away"], g["winner"]
        gap = abs(g["home_score"] - g["away_score"])
        model_ok += bool(g["correct"])
        print(f"\n## {w} {g['away_score']}, {h} {g['home_score']}: {win} by {gap}  (game {g['game_id']})")
        print(f"Hoopedia's model: {g['pick']} {g['pick_win']:.0%}, {'right' if g['correct'] else 'WRONG'}")
        early, final = picks(a, "early"), picks(a, "final")
        now, rnd = (final, "final") if final else (early, "early")
        if now:
            ok = [p for p in now.values() if p["winner"] == win]
            bad = [p for p in now.values() if p["winner"] != win]
            total, right = total + len(now), right + len(ok)
            for p in now.values():
                s = by.setdefault(p["name"], [0, 0])
                s[0] += p["winner"] == win
                s[1] += 1
            print(f"AI picks ({rnd}): {len(ok)} of {len(now)} right")
            if not ok:
                print(f">> UPSET: all {len(now)} AIs were wrong")
            elif not bad:
                print(f">> all {len(now)} AIs were right")
            elif len(ok) <= 3:
                print(f">> UPSET: only {len(ok)} of {len(now)} AIs were right:")
                for p in ok:
                    print("   -", why(p))
            elif len(ok) <= .3 * len(now):
                print(">> most AIs were wrong")
            if g["correct"] and len(ok) < len(now) / 2:
                print(">> Hoopedia's model was right against most AIs")
            if bad and len(ok) <= .5 * len(now):
                print("what the wrong ones said:")
                for p in sorted(bad, key=lambda q: -abs(q["home_win_prob"] - .5))[:3]:
                    print("   -", why(p))
            elif len(ok) > .5 * len(now):
                print("what the right ones said (check against the box score):")
                for p in sorted(ok, key=lambda q: -abs(q["home_win_prob"] - .5))[:3]:
                    print("   -", why(p))
            sw = switches(early, final)
            if sw:
                good = sum(y == win for _, _, y in sw)
                print(f">> {len(sw)} AIs switched before tip-off, {good} to the winner, {len(sw) - good} to the loser: " + ", ".join(f"{n} ({x} to {y})" for n, x, y in sw))
        exp = g["margin"] - (g["home_score"] - g["away_score"])
        if abs(exp) >= 20:
            print(f">> the score was {abs(exp):.0f} points away from the model's expected margin")
        for team, L in ((r or {}).get("scorers") or {}).items():
            print(f"{team}: " + ", ".join(f"{s['name']} {s['pts']}" for s in L[:3]))
    if total:
        print(f"\n# day total: AIs {right} of {total} right ({right / total:.0%}), Hoopedia's model {model_ok} of {len(games)}")
        rank = sorted(by.items(), key=lambda x: (-x[1][0], x[0]))
        print("best: " + ", ".join(f"{n} {a}/{b}" for n, (a, b) in rank[:4]) + " | worst: " + ", ".join(f"{n} {a}/{b}" for n, (a, b) in rank[-4:]))


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    now = datetime.now(ET)
    if mode not in ("today", "results"):
        sys.exit(__doc__)
    day = sys.argv[2] if len(sys.argv) > 2 else (now - timedelta(days=mode == "results" and now.hour < 12)).strftime("%Y-%m-%d")
    (today if mode == "today" else results)(day)
