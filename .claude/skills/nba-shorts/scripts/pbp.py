#!/usr/bin/env python3
"""Play-by-play of one game, to derive a claim or to test one (no keys, reads only).

  python3 pbp.py GAME_ID                 quarters, long threes, who assisted whom, runs, score while each starter sat
  python3 pbp.py GAME_ID --season TEAM   the same team's other games: is tonight's shooting or passing really unusual?
  python3 pbp.py GAME_ID --plays 3       every scoring play, turnover, block and substitution of the 3rd quarter

GAME_ID is the site's id (scan.py prints it); ESPN uses the same one. Only plays and box score are read, never the odds in the answer.
Not in here: who guarded whom, passes that led to a miss, standing around, isolation calls. Do not claim those from this data.
"""
import collections, json, os, re, sys, tempfile, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event="
SITE = "https://www.hoopedia.xyz/api/"
CACHE = os.path.join(tempfile.gettempdir(), "hoopedia_pbp")
OFF_DRIBBLE = ("pullup", "pull-up", "step back", "stepback", "fade")


def read(url):
    for n in range(3):
        try:
            with urllib.request.urlopen(url, timeout=40) as r:
                return json.load(r)
        except Exception as e:
            err = e
            time.sleep(1 + n)
    raise SystemExit(f"could not read {url}: {err}")


def game(gid):
    os.makedirs(CACHE, exist_ok=True)
    f = os.path.join(CACHE, f"{int(gid)}.json")
    if os.path.exists(f):
        return json.load(open(f))
    d = read(URL + str(int(gid)))
    done = d["header"]["competitions"][0]["status"]["type"]["completed"]
    who, start = {}, collections.defaultdict(set)
    for t in d["boxscore"].get("players", []):
        for a in t["statistics"][0]["athletes"]:
            who[a["athlete"]["id"]] = a["athlete"]["displayName"]
            if a.get("starter"):
                start[t["team"]["abbreviation"]].add(a["athlete"]["displayName"])
    g = dict(done=done, teams={t["team"]["id"]: t["team"]["abbreviation"] for t in d["boxscore"]["teams"]}, who=who,
             home=next(c["team"]["abbreviation"] for c in d["header"]["competitions"][0]["competitors"] if c["homeAway"] == "home"),
             start={k: sorted(v) for k, v in start.items()}, plays=d.get("plays", []))
    if done:
        json.dump(g, open(f, "w"))
    return g


def clock(p):
    c = p["clock"]["displayValue"]
    return int(c.split(":")[0]) * 60 + float(c.split(":")[1]) if ":" in c else float(c)


def shots(g):
    out = []
    for p in g["plays"]:
        x, k = p["text"], (p["type"]["text"] + " " + p["text"]).lower()
        if not p.get("shootingPlay") or "free throw" in k or "team" not in p:
            continue
        ft, by = re.search(r"(\d+)-foot", x), re.search(r"\((.+?) assists", x)
        out.append(dict(team=g["teams"][p["team"]["id"]], q=p["period"]["number"], t=clock(p), made=p["scoringPlay"], three=p.get("pointsAttempted") == 3,
                        by=by and by[1], ft=int(ft[1]) if ft else None, dribble=any(w in k for w in OFF_DRIBBLE),
                        who=g["who"].get(p["participants"][0]["athlete"]["id"], "?") if p.get("participants") else "?"))
    return out


def line(z):
    m, h = [s for s in z if s["made"]], [s for s in z if s["three"]]
    return f"FG {len(m)}/{len(z)}  3P {sum(s['made'] for s in h)}/{len(h)}  assisted {sum(bool(s['by']) for s in m)} of {len(m)}  off the dribble {sum(s['dribble'] for s in z)}"


def report(g):
    S, home = shots(g), g["home"]
    away = next(t for t in g["teams"].values() if t != home)
    if not g["done"]:
        print("!! NOT FINAL")
    for t in (away, home):
        print(f"\n{t}")
        for q in sorted({s["q"] for s in S}):
            print(f"  Q{q}  " + line([s for s in S if s["team"] == t and s["q"] == q]))
        z = [s for s in S if s["team"] == t]
        print("  all " + line(z))
        print("  made threes, feet:", ", ".join(f"{s['who']} {s['ft']}" for s in z if s["made"] and s["three"]))
        print("  assists:", ", ".join(f"{a} > {b} {n}" for (a, b), n in collections.Counter((s["by"], s["who"]) for s in z if s["by"]).most_common(8)))

    # runs of one team without an answer, and the score while each starter sat
    on = {t: set(g["start"].get(t, [])) for t in (away, home)}
    last, run, runs, off = (0, 0), None, [], collections.defaultdict(list)
    sat = {}
    for p in g["plays"]:
        now = (p["awayScore"], p["homeScore"])
        d = (max(0, now[0] - last[0]), max(0, now[1] - last[1]))
        if any(d):
            side = 0 if d[0] else 1
            if run and run[0] == side and not (d[0] and d[1]):
                run[1] += d[side]; run[3] = (p["period"]["number"], p["clock"]["displayValue"], now)
            else:
                if run:
                    runs.append(run)
                run = [side, d[side], (p["period"]["number"], p["clock"]["displayValue"], last), (p["period"]["number"], p["clock"]["displayValue"], now)]
        last = now
        m = re.match(r"(.+?) enters the game for (.+)", p["text"])
        if m and "team" in p:
            t, at = g["teams"][p["team"]["id"]], (p["period"]["number"], p["clock"]["displayValue"])
            on[t].discard(m[2]); on[t].add(m[1])
            if m[2] in g["start"].get(t, []):
                sat[m[2]] = (at, now, t)
            if m[1] in sat:
                a, s0, t = sat.pop(m[1]); off[m[1]].append((t, a, at, s0, now))
    runs += [run] if run else []
    for n, (a, s0, t) in sat.items():
        off[n].append((t, a, "end", s0, last))
    print("\nlongest runs without an answer")
    for r in sorted(runs, key=lambda r: -r[1])[:4]:
        print(f"  {(away, home)[r[0]]} {r[1]}-0   Q{r[2][0]} {r[2][1]} at {away} {r[2][2][0]}-{r[2][2][1]} {home}, to Q{r[3][0]} {r[3][1]}")
    print("\nwhile a starter sat (points for his team - against; free throws around a substitution can shift it by a few points)")
    for n, L in off.items():
        i = 0 if L[0][0] == away else 1
        f = [(b[i] - a[i], b[1 - i] - a[1 - i]) for *_, a, b in L]
        print(f"  {L[0][0]} {n}: {sum(x for x, _ in f)}-{sum(y for _, y in f)} in total;", "; ".join(f"Q{a[0]} {a[1]} to {e if e == 'end' else f'Q{e[0]} {e[1]}'} {x}-{y}" for (_, a, e, *_), (x, y) in zip(L, f)))


def parts(S, t):
    out = {}
    for nm, qs in (("1st half", (1, 2)), ("2nd half", (3, 4)), ("Q1", (1,)), ("Q2", (2,)), ("Q3", (3,)), ("Q4", (4,)), ("game", range(1, 9))):
        z = [s for s in S if s["team"] == t and s["q"] in qs]
        m, h = [s for s in z if s["made"]], [s for s in z if s["three"]]
        if z:
            out[nm] = {"FG %": 100 * len(m) / len(z), "threes made": sum(s["made"] for s in h), "3P %": 100 * sum(s["made"] for s in h) / max(1, len(h)),
                       "% of baskets assisted": 100 * sum(bool(s["by"]) for s in m) / max(1, len(m)), "% of shots off the dribble": 100 * sum(s["dribble"] for s in z) / len(z),
                       "threes made from 28+ feet": sum(bool(s["made"] and s["three"] and s["ft"] and s["ft"] >= 28) for s in z)}
    return out


def season(gid, team):
    ids = [str(x["game_id"]) for x in read(SITE + "record")["games"] if team in (x["home"], x["away"])]
    ids = sorted(set(ids) | {str(gid)})
    with ThreadPoolExecutor(4) as ex:
        A = {i: parts(shots(g), team) for i, g in zip(ids, ex.map(game, ids)) if g["plays"]}
    me = A.pop(str(gid))
    print(f"\n{team}: tonight against {len(A)} other games the site has predicted. Rank 1 = lowest of {len(A) + 1}.")
    for nm, v in me.items():
        for k, x in v.items():
            o = [a[nm][k] for a in A.values() if nm in a]
            lo, hi = 1 + sum(y < x for y in o), 1 + sum(y <= x for y in o)
            flag = "  >> lowest of these games" if x < min(o) else "  >> highest of these games" if x > max(o) else ""
            print(f"  {nm:9}{k:28}{x:6.1f}   usual {sum(o) / len(o):5.1f}   rank {lo}{'' if lo == hi else f' to {hi}'}{flag}")


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a or not a[0].isdigit():
        raise SystemExit(__doc__)
    G = game(a[0])
    if "--season" in a:
        season(a[0], a[a.index("--season") + 1].upper())
    elif "--plays" in a:
        q = int(a[a.index("--plays") + 1])
        for p in G["plays"]:
            x = p["text"].replace("\n", " ")
            if p["period"]["number"] == q and (p["scoringPlay"] or re.search("turnover|blocks|enters|timeout|steals", x)):
                print(p["clock"]["displayValue"].rjust(5), f"{p['awayScore']}-{p['homeScore']}", x)
    else:
        report(G)
