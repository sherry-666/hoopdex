"""The server-rendered pages that crawlers and answer engines read (seo.py)."""

import datetime as dt
import json
import re

from ballstats import ai_models, seo

TEMPLATE = ('<!doctype html><html lang="en"><head><title>x</title><meta name="description" content="x" /></head>'
            '<body><div id="root"></div></body></html>')
TIP = dt.datetime(2026, 12, 24, 0, 0, tzinfo=dt.timezone.utc)   # 7:00 PM ET on Dec 23
GAME = {"game_id": "0022600450", "game_date": dt.date(2026, 12, 23), "tipoff": TIP, "home_team": "OKC",
        "away_team": "DET", "completed": False, "home_score": None, "away_score": None, "has_snapshot": True,
        "home_win": 0.72, "ai": [{"name": "A", "winner": "OKC", "home_win_prob": 0.7},
                                 {"name": "B", "winner": "DET", "home_win_prob": 0.4}]}
PRED = {"home_win": 0.72, "margin": 6.4, "home_edge": 1.0, "team_rating": 3.1, "roster": 2.0, "rest": 0.0,
        "altitude": 0.0, "matchup": 0.3,
        "injuries": [{"team": "OKC", "name": "Jalen Williams", "status": "Out", "available": 0.0},
                     {"team": "DET", "name": "Healthy Guy", "status": "Probable", "available": 1.0}],
        "key_players": {"OKC": [{"player_id": 1628983, "name": "Shai Gilgeous-Alexander", "ovr": 97}],
                        "DET": [{"player_id": 1630595, "name": "Cade Cunningham", "ovr": 92}]}}
AI = {"picks": [{"model": "m1", "name": "Model One", "home_win_prob": 0.65, "abstained": False, "reason": "SGA vs Cade."},
                {"model": "m2", "name": "Model Two", "home_win_prob": None, "abstained": True, "reason": None}]}
REC = {"all": {"games": 300, "correct": 195, "home_correct": 153, "rank_correct": 187, "brier": 0.214},
       "last7": {"games": 28, "correct": 15, "home_correct": 14, "rank_correct": 16, "brier": 0.24},
       "calibration": [{"lo": 0.5, "hi": 0.6, "games": 100, "predicted": 0.55, "actual": 0.56},
                       {"lo": 0.8, "hi": 1.0, "games": 0, "predicted": None, "actual": None}],
       "games": [{"game_id": "0022600449", "game_date": dt.date(2026, 12, 22), "away": "DET", "home": "OKC",
                  "away_score": 110, "home_score": 104, "pick": "OKC", "pick_win": 0.81, "correct": False}]}
_LINES = {"m1": {"games": 50, "correct": 34, "hit_rate": 0.68, "brier": 0.21},
          "hoopedia": {"games": 50, "correct": 35, "hit_rate": 0.7, "brier": 0.2},
          "consensus": {"games": 50, "correct": 32, "hit_rate": 0.64, "brier": 0.22}}
_HOME = {"games": 50, "correct": 26, "hit_rate": 0.52, "brier": None}
_RECORDS = {"games": 50, "correct": 31, "hit_rate": 0.62, "brier": None}
ARENA = {"models": [{"id": "m1", "name": "Model One"}, {"id": "m2", "name": "Late Model"}],
         "boards": {"season": {"models": {"m1": _LINES["m1"], "m2": {"games": 4, "correct": 4, "hit_rate": 1.0, "brier": 0.1}},
                               "hoopedia": _LINES["hoopedia"], "consensus": _LINES["consensus"],
                               "home": _HOME, "standings": _RECORDS,
                               "ranking": {"min_games": 10, "shared": True, "games": 50, "order": ["hoopedia", "m1", "consensus"],
                                           "lines": _LINES, "home": _HOME, "standings": _RECORDS}}}}


def jsonld(out: str) -> list[dict]:
    return [json.loads(m) for m in re.findall(r'<script type="application/ld\+json">(.*?)</script>', out, re.S)]


def text(out: str) -> str:
    return re.sub(r"<[^>]+>", " ", out.split('<div id="root">', 1)[1])


def test_game_page_answers_first_and_is_indexable():
    page = seo.game("en", GAME, PRED, AI, "2026-12-23T23:10:00+00:00")
    out = seo.render(TEMPLATE, page, "en", "https://hoopedia.xyz")
    assert "noindex" not in out
    assert "Pistons vs Thunder prediction (Dec 23, 2026): Thunder 72% to win" in out
    body = text(out)
    assert "Oklahoma City Thunder a 72% chance to win, by about 6.4 points" in body
    assert body.index("72% chance") < body.index("Injuries")
    # The AI consensus is part of the answer at the top; the models' reasons come last.
    assert "1 of 1 AI language models pick the Thunder." in body
    assert body.index("1 of 1 AI") < body.index("What drives the prediction") < body.index("SGA vs Cade.")
    assert "Jalen Williams" in body and "Healthy Guy" not in body
    assert "7:00 PM ET" in body and "Model One" in body and "Model Two" not in body
    kinds = {b["@type"] for b in jsonld(out)}
    assert {"SportsEvent", "FAQPage", "BreadcrumbList"} <= kinds
    ev = next(b for b in jsonld(out) if b["@type"] == "SportsEvent")
    assert ev["homeTeam"]["name"] == "Oklahoma City Thunder" and ev["dateModified"].startswith("2026-12-23")
    assert '<link rel="canonical" href="https://hoopedia.xyz/predict/0022600450" />' in out


def test_finished_game_says_whether_the_pick_was_right():
    done = {**GAME, "completed": True, "home_score": 104, "away_score": 110}
    page = seo.game("zh", done, PRED, None)
    assert page.description.startswith("终场：活塞 110-104 雷霆，底特律活塞获胜") or "没猜中" in page.description
    assert "没猜中" in page.description


def test_predict_index_lists_every_game_with_its_probability():
    out = seo.render(TEMPLATE, seo.predict_index("en", dt.date(2026, 12, 23), [GAME], REC["all"]), "en", "https://h")
    body = text(out)
    assert "Detroit Pistons at Oklahoma City Thunder" in body and "Thunder a 72% chance" in body
    assert "2 AI models average Thunder 55%" in body
    assert "195 of 300" in body and "noindex" not in out
    lst = next(b for b in jsonld(out) if b["@type"] == "ItemList")
    assert lst["itemListElement"][0]["item"]["@type"] == "SportsEvent"


def test_record_page_has_the_numbers_and_leaderboard():
    out = seo.render(TEMPLATE, seo.record_page("en", REC, ARENA, "2026-12-23T05:00:00+00:00"), "en", "https://h")
    body = text(out)
    assert "picked 195 of 300 NBA games correctly (65.0%)" in body
    assert "AI prediction arena: Hoopedia, 70%, with 35 of 50 picks right. Best language model: Model One (68%)." in body
    assert "compared on the same 50 games; at least 10 games to be ranked" in body and "Always the home team" in body
    assert "Not enough games: Late Model (4)" in body
    assert "✗ wrong" in body and "noindex" not in out
    kinds = {b["@type"] for b in jsonld(out)}
    assert {"Dataset", "FAQPage"} <= kinds


def test_home_page_lists_today_and_the_record():
    out = seo.render(TEMPLATE, seo.home("zh", "2026-27", [], [GAME], REC["all"]), "zh", "https://h")
    body = text(out)
    assert "今日 NBA 比赛预测" in body and "雷霆胜率 72%" in body and "猜对 195 场" in body


def test_robots_names_ai_crawlers_and_keeps_api_closed():
    txt = seo.robots("https://h")
    for bot in ("GPTBot", "ClaudeBot", "PerplexityBot", "OAI-SearchBot", "Google-Extended"):
        assert f"User-agent: {bot}\n" in txt
    assert txt.count("Disallow: /api/") == 2 and "Sitemap: https://h/sitemap.xml" in txt


def test_search_engines_that_run_scripts_may_load_the_page_data():
    from urllib.robotparser import RobotFileParser
    rules = RobotFileParser()
    rules.parse(seo.robots("https://h").splitlines())
    for bot in ("Googlebot", "Bingbot", "Applebot"):
        assert rules.can_fetch(bot, "/predict") and rules.can_fetch(bot, "/api/schedule"), bot
    for bot in ("GPTBot", "ClaudeBot", "SomeCrawler"):
        assert rules.can_fetch(bot, "/predict") and not rules.can_fetch(bot, "/api/schedule"), bot


def test_structured_data_names_the_publisher_with_absolute_addresses():
    out = seo.render(TEMPLATE, seo.home("en", "2026-27", [], [GAME], REC["all"]), "en", "https://h")
    assert '"@type": "Organization"' in out and '"logo": "https://h/icons/icon-512.png"' in out and '": "/' not in out


def test_an_before_eight():
    assert [seo._a_pct(x) for x in (0.08, 0.11, 0.18, 0.54, 0.81, 0.9)] == ["an 8%", "an 11%", "an 18%", "a 54%", "an 81%", "a 90%"]


def test_player_page_gives_per_game_averages():
    p = {"player_id": 1, "name": "Some Guard", "team": "DAL", "stats": {}, "roles": {}, "rating": {"ovr": 90}, "career_rating": None, "powers": []}
    line = {"gp": 20, "pts": 500, "reb": 90, "ast": 130}
    en, zh = (seo.player(lang, "2026-27", False, p, line) for lang in ("en", "zh"))
    assert "25.0 points, 4.5 rebounds and 6.5 assists per game in 20 games" in en.description and "OVR 90" in en.description
    assert "场均 25.0 分 4.5 篮板 6.5 助攻" in zh.description
    assert "per game" not in seo.player("en", "2026-27", False, p).description


def test_llms_txt_and_sitemap_lastmod():
    txt = seo.llms_txt("https://h", REC["all"])
    assert txt.startswith("# Hoopedia\n") and "https://h/predict/record" in txt and "195 of 300" in txt
    xml = seo.sitemap("https://h", [("/", {}), ("/predict", {}, "2026-12-23")])
    assert "<lastmod>2026-12-23</lastmod>" in xml and xml.count("<url>") == 4


def test_player_page_names_his_zones():
    p = {"player_id": 1, "name": "Some Guard", "team": "DAL", "stats": {}, "roles": {}, "rating": None, "career_rating": None, "powers": []}
    shots = {"offense": [{"zone": "arc_c", "made": 12, "att": 30, "league": 0.35}, {"zone": "rim", "made": 45, "att": 60, "league": 0.66},
                         {"zone": "mid_l", "made": 5, "att": 9, "league": 0.41}],
             "defense": [{"zone": "ft6", "made": 20, "att": 50, "league": 0.62}]}
    en, zh = (text(seo.render(TEMPLATE, seo.player(lang, "2026-27", False, {**p, "shots": shots}), lang, "https://hoopedia.xyz")) for lang in ("en", "zh"))
    assert "at the rim 75.0% (45 of 60, league average 66.0%); top of the arc threes 40.0% (12 of 30, league average 35.0%)" in en
    assert "mid-range" not in en                                          # nine attempts say nothing
    assert "inside 6 ft 40.0% (20 of 50, league average 62.0%)" in en
    assert "篮下 75.0%（60 投 45 中，联盟平均 66.0%）；弧顶三分" in zh and "篮下 6 英尺内 40.0%" in zh
    assert "Shooting by area" not in text(seo.render(TEMPLATE, seo.player("en", "2026-27", False, {**p, "shots": None}), "en", "https://hoopedia.xyz"))


def test_model_page_answers_with_record_rank_and_cost():
    line = {"games": 42, "correct": 29, "hit_rate": 0.6905, "abstained": 0, "brier": 0.2}
    call = {"game_id": "7", "game_date": dt.date(2026, 12, 23), "home": "LAC", "away": "GSW", "home_score": 114, "away_score": 109,
            "winner": "LAC", "pick": "GSW", "prob": 0.68, "right_n": 0, "n": 20}
    m = ai_models.BY_SLUG["glm-5-3"]
    d = {"model": ai_models.profile(m), "place": 1, "ranked": 20, "shared": True, "line": line,
         "ranked_line": line | {"games": 19, "correct": 11}, "cost": {"each": 0.0042, "place": 12, "priced": 20},
         "review": {"best": None, "worst": call | {"reason": "Curry <b>"}}, "upcoming": [], "games": [call],
         "field": [{"id": x.id, "name": x.name} for x in ai_models.ai_arena.MODELS]}
    out = seo.render(TEMPLATE, seo.model_page("en", d), "en", "https://h")
    body = text(out)
    assert "GLM 5.3 has picked 29 of 42 NBA games right" in body and "ranks 1 of 20 AI models (11 of 19 right)" in body
    assert "$0.0042" in body and "0 of 20 models got it right" in body and "<b>" not in out.split("blockquote")[1]
    assert 'href="/ai/claude-haiku-5-5"' in out and '<link rel="canonical" href="https://h/ai/glm-5-3" />' in out
    assert {"WebPage", "FAQPage", "BreadcrumbList"} <= {b["@type"] for b in jsonld(out)}
    assert "预测了 42 场" in seo.model_page("zh", d).description
