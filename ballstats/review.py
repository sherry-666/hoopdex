"""What a finished game looked like next to its locked pregame prediction.

Reads the snapshot (live.prediction_snapshot, frozen at tipoff), the final score and the box scores; writes nothing.
Everything expected (season shooting, projected minutes) uses only games before this one."""

import logging

from psycopg.rows import dict_row

from ballstats import names, opportunity, seo

log = logging.getLogger(__name__)
GAPS_SHOWN = 6          # biggest expected-vs-actual minutes gaps
MIN_GAP = 5             # minutes; smaller differences are ordinary
TOP_SCORERS = 3
SHOOTING_NOTE = 0.03    # a team this far (as a share) from its season average is worth a sentence


def _share(made, att) -> float | None:
    return round(made / att, 4) if att else None


def shooting(rows: list[dict], before: dict) -> dict:
    """A team's field-goal and three-point accuracy in the game, next to its season average before the game."""
    out = {}
    for key, made, att in (("fg", "fgm", "fga"), ("three", "fg3m", "fg3a")):
        m, a = sum(r[made] or 0 for r in rows), sum(r[att] or 0 for r in rows)
        out[key] = {"made": m, "att": a, "pct": _share(m, a), "season": _share(before.get(made) or 0, before.get(att) or 0)}
    return out


def minutes_gaps(plan: list[dict], rows: list[dict], team: str) -> list[dict]:
    """Projected against actual minutes for the projected rotation and anyone else who played real minutes."""
    actual = {r["player_id"]: r for r in rows}
    expected = {r["id"]: r for r in plan}
    out = [{"team": team, "player_id": i, "name": (actual.get(i) or {}).get("name") or r["name"],
            "expected": round(r["min"], 1), "actual": (actual.get(i) or {}).get("min") or 0} for i, r in expected.items()]
    if expected:   # with no projection there is nothing to compare anyone with
        out += [{"team": team, "player_id": i, "name": r["name"], "expected": 0.0, "actual": r["min"]}
                for i, r in actual.items() if i not in expected and (r["min"] or 0) > 0]
    return [g for g in out if abs(g["actual"] - g["expected"]) >= MIN_GAP]


def expected_out(injury: dict) -> bool:
    """Ruled out or doubtful before the game, rather than questionable, day-to-day or probable."""
    return float(injury["available"]) < .5


def compose(game: dict, pred: dict, box: list[dict], before: dict[str, dict], plans: dict[str, list[dict]]) -> dict:
    """The review from data already loaded. game: the home row of live.game; before: each team's season totals so far."""
    home, away = game["home_team"], game["away_team"]
    hs, as_ = game["home_score"], game["away_score"]
    winner = home if hs > as_ else away
    pick = home if float(pred["home_win"]) >= 0.5 else away
    by_team = {t: [r for r in box if r["team"] == t] for t in (away, home)}
    has_box = all(any((r["min"] or 0) > 0 for r in rows) for rows in by_team.values())
    out = {"game_id": game["game_id"], "home": home, "away": away, "home_score": hs, "away_score": as_, "winner": winner,
           "pick": pick, "pick_win": round(max(float(pred["home_win"]), 1 - float(pred["home_win"])), 3),
           "correct": pick == winner, "expected_margin": float(pred.get("margin") or 0), "box": has_box,
           "shooting": {}, "injuries": [], "minutes": [], "scorers": {}}
    if not has_box:
        return out
    played = {r["player_id"]: r["min"] or 0 for r in box}
    for team, rows in by_team.items():
        out["shooting"][team] = shooting(rows, before.get(team, {}))
        out["scorers"][team] = [{k: r[k] for k in ("player_id", "name", "min", "pts", "reb", "ast")} for r in
                                sorted((r for r in rows if (r["min"] or 0) > 0), key=lambda r: (-(r["pts"] or 0), -(r["min"] or 0)))[:TOP_SCORERS]]
        out["minutes"] += minutes_gaps(plans.get(team, []), rows, team)
    out["minutes"].sort(key=lambda g: -abs(g["actual"] - g["expected"]))
    listed = {i["player_id"] for i in pred.get("injuries") or []}
    out["minutes"] = [{**g, "listed": g["player_id"] in listed} for g in out["minutes"][:GAPS_SHOWN]]
    out["injuries"] = [{"team": i["team"], "player_id": i["player_id"], "name": i["name"], "ovr": i.get("ovr"),
                        "status": i.get("status"), "expected": "out" if expected_out(i) else "doubt",
                        "played": played.get(i["player_id"], 0) > 0, "min": played.get(i["player_id"], 0)}
                       for i in pred.get("injuries") or [] if i.get("available") is not None and float(i["available"]) < 1]
    out["why"] = {lang: sentences(out, lang) for lang in ("zh", "en")}
    return out


def sentences(r: dict, lang: str) -> list[str]:
    """Why the pick was right or wrong, in facts: margin, shooting, who was missing, whose minutes changed."""
    zh = lang == "zh"
    nick = lambda t: seo.nickname(t, lang)
    person = lambda p: seo.player_name(p["name"], lang)
    join = ("、" if zh else ", ").join
    actual, expected = r["home_score"] - r["away_score"], r["expected_margin"]
    side = lambda m: nick(r["home"] if m >= 0 else r["away"])
    out = [f"赛前预计{side(expected)}赢 {abs(expected):.1f} 分，实际{side(actual)}赢 {abs(actual)} 分。" if zh else
           f"The {side(expected)} were expected to win by {abs(expected):.1f}. The {side(actual)} won by {abs(actual)}."]
    near = any(s["season"] is not None for shot in r["shooting"].values() for s in shot.values())
    for team, shot in r["shooting"].items():
        parts, total = [], 0.0
        for key, zh_, en in (("three", "三分", "from three"), ("fg", "投篮", "from the field")):
            s = shot[key]
            if s["pct"] is None or s["season"] is None or abs(s["pct"] - s["season"]) < SHOOTING_NOTE:
                continue
            d = s["pct"] - s["season"]
            total += d
            parts.append(f"{zh_}命中率 {s['pct']:.1%}，比本季平均{'高' if d > 0 else '低'} {abs(d) * 100:.1f} 个百分点" if zh else
                         f"{s['pct']:.1%} {en}, {abs(d) * 100:.1f} points {'above' if d > 0 else 'below'} their season average")
        if parts:
            near = False
            helped = (total > 0) == (team == r["pick"])
            out.append(f"{nick(team)}{'；'.join(parts)}，对赛前预测{'有利' if helped else '不利'}。" if zh else
                       f"The {nick(team)} shot {' and '.join(parts)}, which {'helped' if helped else 'hurt'} the pick.")
    if near:
        out.append("两队的投篮和三分命中率都接近本季平均。" if zh else "Both teams shot close to their season averages.")
    sat = [i for i in r["injuries"] if i["expected"] == "doubt" and not i["played"]]
    back = [i for i in r["injuries"] if i["expected"] == "out" and i["played"]]
    if sat:
        who = join(f"{person(i)}（{nick(i['team'])}，{seo.injury_status(i['status'], lang)}）" if zh else
                   f"{person(i)} ({nick(i['team'])}, {seo.injury_status(i['status'], lang).lower()})" for i in sat)
        out.append(f"赛前不确定能否出战、最后没有出场：{who}。" if zh else f"Uncertain before the game and did not play: {who}.")
    if back:
        who = join(f"{person(i)}（{nick(i['team'])}，{i['min']} 分钟）" if zh else f"{person(i)} ({nick(i['team'])}, {i['min']} min)" for i in back)
        out.append(f"赛前按缺阵计算、实际出场：{who}。" if zh else f"Counted out before the game but played: {who}.")
    if r["injuries"] and not sat and not back:
        out.append("伤病名单上的球员，出场情况和赛前预计一致。" if zh else "Everyone on the injury report played or sat as expected.")
    absent = [g for g in r["minutes"] if not g["actual"] and not g["listed"]]
    if absent:
        who = join(f"{person(g)}（{nick(g['team'])}，预计 {g['expected']:.0f} 分钟）" if zh else
                   f"{person(g)} ({nick(g['team'])}, {g['expected']:.0f} min projected)" for g in absent)
        out.append(f"不在赛前伤病名单上、但没有出场：{who}。" if zh else f"Not on the injury report but did not play: {who}.")
    changed = [g for g in r["minutes"] if g["actual"]][:2]
    if changed:
        who = join(f"{person(g)}（{nick(g['team'])}）预计 {g['expected']:.0f} 分钟、实际 {g['actual']} 分钟" if zh else
                   f"{person(g)} ({nick(g['team'])}) {g['expected']:.0f} projected, {g['actual']} played" for g in changed)
        out.append(f"上场时间变化最大：{who}。" if zh else f"Biggest minutes changes: {who}.")
    return out


def load(conn, game_id: str) -> dict | None:
    """The review of one finished game with a stored prediction, else None."""
    with conn.cursor(row_factory=dict_row) as cur:
        game = cur.execute(
            "SELECT g.game_id, g.season, g.game_date, g.tipoff, g.team AS home_team, g.opp AS away_team, g.team_score AS home_score,"
            " g.opp_score AS away_score, s.prediction, s.taken_at FROM live.game g JOIN live.prediction_snapshot s USING (game_id)"
            " WHERE g.game_id = %s AND g.home AND g.completed AND g.team_score <> g.opp_score", (game_id,)).fetchone()
        if not game:
            return None
        box = cur.execute("SELECT g.player_id, p.name, g.team, g.min, g.pts, g.reb, g.ast, g.fgm, g.fga, g.fg3m, g.fg3a"
                          " FROM live.player_game g LEFT JOIN core.player p USING (player_id) WHERE g.game_id = %s",
                          (game_id,)).fetchall()
        teams = [game["away_team"], game["home_team"]]
        before = {r["team"]: r for r in cur.execute(
            "SELECT team, sum(fgm) AS fgm, sum(fga) AS fga, sum(fg3m) AS fg3m, sum(fg3a) AS fg3a FROM live.player_game"
            " WHERE season = %s AND season_type = 2 AND game_date < %s AND team = ANY(%s) GROUP BY team",
            (game["season"], game["game_date"], teams)).fetchall()}
    names.fill(conn, box)
    pred, plans = game["prediction"], {}
    for team in teams if box else []:
        try:
            plans[team] = opportunity.load(conn, team, game["season"], game["game_date"], min(game["taken_at"], game["tipoff"])).plan(
                [i for i in pred.get("injuries") or [] if i["team"] == team])["rows"]
        except Exception:
            log.exception("No projected minutes for %s in game %s", team, game_id)
    return compose(game, pred, box, before, plans)
