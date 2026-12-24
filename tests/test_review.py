"""The post-game review next to the locked prediction (review.py)."""
import copy
import datetime as dt

from ballstats import review, seo

GAME = {"game_id": "1", "season": "2026-27", "game_date": dt.date(2026, 12, 22), "tipoff": None, "home_team": "DAL",
        "away_team": "LAL", "home_score": 100, "away_score": 112, "completed": True}
PRED = {"home_win": 0.6, "margin": 3.2, "injuries": [
    {"team": "DAL", "player_id": 11, "name": "Doubt", "status": "Day-To-Day", "available": 0.95, "ovr": 88},
    {"team": "LAL", "player_id": 21, "name": "Back", "status": "Out", "available": 0.0, "ovr": 85},
    {"team": "LAL", "player_id": 29, "name": "Fit", "available": 1.0, "ovr": 70}]}


def row(pid, team, minutes, pts, **kw):
    return {"player_id": pid, "name": f"P{pid}", "team": team, "min": minutes, "pts": pts, "reb": 4, "ast": 3,
            "fgm": 4, "fga": 10, "fg3m": 1, "fg3a": 5} | kw


BOX = [row(10, "DAL", 38, 30), row(11, "DAL", None, None, fgm=None, fga=None, fg3m=None, fg3a=None), row(12, "DAL", 20, 9),
       row(20, "LAL", 36, 28), row(21, "LAL", 24, 18), row(22, "LAL", 30, 31), row(23, "LAL", 12, 2)]
BEFORE = {"DAL": {"fgm": 480, "fga": 1000, "fg3m": 380, "fg3a": 1000}, "LAL": {"fgm": 400, "fga": 1000, "fg3m": 200, "fg3a": 1000}}
PLANS = {"DAL": [{"id": 10, "name": "P10", "min": 34.0}, {"id": 11, "name": "Doubt", "min": 30.0}, {"id": 12, "name": "P12", "min": 19.0},
                 {"id": 13, "name": "Ghost", "min": 15.0}],
         "LAL": [{"id": 20, "name": "P20", "min": 35.0}, {"id": 22, "name": "P22", "min": 18.0}]}


def test_review_compares_the_game_with_the_locked_prediction():
    pred = copy.deepcopy(PRED)
    r = review.compose(GAME, pred, BOX, BEFORE, PLANS)
    assert pred == PRED                                       # the snapshot is read, never rewritten
    assert (r["winner"], r["pick"], r["correct"], r["pick_win"]) == ("LAL", "DAL", False, 0.6)
    assert r["shooting"]["DAL"]["three"] == {"made": 2, "att": 10, "pct": 0.2, "season": 0.38}
    assert [(i["name"], i["expected"], i["played"], i["min"]) for i in r["injuries"]] == [
        ("Doubt", "doubt", False, 0), ("Back", "out", True, 24)]
    assert [(g["player_id"], g["expected"], g["actual"]) for g in r["minutes"]] == [
        (11, 30.0, 0), (21, 0.0, 24), (13, 15.0, 0), (22, 18.0, 30), (23, 0.0, 12)]
    assert [s["player_id"] for s in r["scorers"]["LAL"]] == [22, 20, 21]
    en, zh = " ".join(r["why"]["en"]), "".join(r["why"]["zh"])
    assert "Mavericks were expected to win by 3.2. The Lakers won by 12." in en
    assert "Mavericks shot 20.0% from three, 18.0 points below their season average" in en and "hurt the pick" in en
    assert "Uncertain before the game and did not play: Doubt (Mavericks, day-to-day)" in en and "Back (Lakers, 24 min)" in en
    assert "最后没有出场：Doubt（独行侠，出战成疑）" in zh
    assert "Not on the injury report but did not play: Ghost" in en
    assert "比本季平均低 18.0 个百分点" in zh and "对赛前预测不利" in zh


def test_official_statuses():
    """Doubtful counts as out, probable as uncertain, and nobody on the list is called missing from it."""
    pred = {**PRED, "injuries": [
        {"team": "DAL", "player_id": 11, "name": "Doubt", "status": "Doubtful", "available": 0.05, "ovr": 88},
        {"team": "DAL", "player_id": 13, "name": "Ghost", "status": "Out", "return_date": "2026-12-22", "available": 1.0, "ovr": 70},
        {"team": "LAL", "player_id": 24, "name": "Prob", "status": "Probable", "available": 0.95, "ovr": 85}]}
    r = review.compose(GAME, pred, BOX, BEFORE, PLANS)
    assert [(i["status"], i["expected"], i["played"]) for i in r["injuries"]] == [("Doubtful", "out", False), ("Probable", "doubt", False)]
    en, zh = " ".join(r["why"]["en"]), "".join(r["why"]["zh"])
    assert "did not play: Prob (Lakers, probable)" in en and "Prob（湖人，大概率出战）" in zh
    assert "Not on the injury report" not in en


def test_no_box_scores_yet_keeps_the_verdict_only():
    r = review.compose(GAME, PRED, [], {}, {})
    assert r["correct"] is False and r["box"] is False and "why" not in r and r["minutes"] == []


def test_early_season_without_averages():
    r = review.compose(GAME, PRED, BOX, {}, {})
    assert r["shooting"]["DAL"]["fg"]["season"] is None and r["minutes"] == []
    assert "close to their season averages" not in " ".join(r["why"]["en"])


def test_page_states_the_result_then_why():
    r = review.compose(GAME, PRED, BOX, BEFORE, PLANS)
    ai = {"picks": [{"name": "A", "winner": "LAL", "home_win_prob": 0.4, "abstained": False}]}
    for lang, why, verdict in (("en", "Why the pick was wrong", "AI consensus was right"), ("zh", "为什么猜错了", "AI 合议猜对了")):
        page = seo.game(lang, GAME, PRED, ai, None, r)
        assert page.body.index(verdict) < page.body.index(why) and "/players/22" in page.body
        assert len(page.extra_jsonld[0]["mainEntity"]) == 4
