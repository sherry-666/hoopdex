"""The Tactics Lab: playbook.json hangs together, the players it finds, and its server-rendered pages."""
import re

import pytest

from ballstats import api, playbook, seo, views
from test_seo import TEMPLATE

BOOK = playbook.BOOK
ALL = [t for side in playbook.SIDES for t in BOOK[side]]
# Every diagram: (what it is called, its tactic, the play). A variant takes what it lacks from its tactic.
PLAYS = [(f"{t['id']} / {v['name']['en'] if v else 'main'}", t, {**t, **(v or {})}) for t in ALL for v in (None, *t["variants"])]


def texts(value, path=""):
    """Every {zh, en} pair in the playbook, with where it is."""
    if isinstance(value, dict):
        if value.keys() & {"zh", "en"}:
            yield path, value
        else:
            for k, v in value.items():
                yield from texts(v, f"{path}/{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from texts(v, f"{path}/{i}")


def test_every_text_is_in_both_languages():
    for path, pair in texts(BOOK):
        assert pair.keys() == {"zh", "en"} and pair["zh"].strip() and pair["en"].strip(), path
        assert not re.search(r"[\u3000-\u9fff\uff00-\uffef]", pair["en"]), path


def test_tactics_are_complete():
    assert [len(BOOK[s]) for s in playbook.SIDES] == [10, 10]
    assert len({t["id"] for t in ALL}) == 20 and playbook.COUNTERS not in playbook.BY_ID
    for t in ALL:
        assert re.fullmatch(r"[a-z0-9-]+", t["id"]) and len(t["variants"]) >= 3 and len(t["roles"]) == 5
        for r in t["roles"]:
            assert r["must"] and set(r["must"] + r["plus"]) <= BOOK["attributes"].keys(), t["id"]
            assert not set(r["must"]) & set(r["plus"]), t["id"]
    box = {"height_cm", "weight_kg", "pts_36", "ts_pct", "fg3a_36", "fg3_pct"}      # known, but no style feature
    for a in BOOK["attributes"].values():
        assert a["stats"].keys() <= views.FEATURE_LABELS.keys() | box


def test_diagrams_stay_on_the_court():
    five = {"1", "2", "3", "4", "5"}
    on_court = lambda p: -25 <= p[0] <= 25 and -5.25 <= p[1] <= 33
    for t in ALL:
        defense = t in BOOK["defense"]
        assert ("defenders" in t) == ("weak" in t) == defense
        assert all(("defenders" in s) == defense and s["text"] for s in t["steps"]), t["id"]
    for name, t, play in PLAYS:
        guards = play.get("defenders", {}).keys()
        # All five show that a diagram is about the defense, so an offense can only have the few who matter.
        assert guards == five if t in BOOK["defense"] else len(guards) < 5 and guards <= five, name
        assert play["players"].keys() == five and str(play["ball"]) in five and len(play["steps"]) >= 2, name
        spots = [*play["players"].values(), *play.get("defenders", {}).values()]
        for s in play["steps"]:
            assert s.keys() <= {"text", "moves", "passes", "shot", "defenders"} and s.keys() - {"text"}, name
            for kind, x, y in s.get("moves", {}).values():
                assert kind in ("dribble", "cut", "screen"), name
                spots.append((x, y))
            assert s.get("moves", {}).keys() <= five and s.get("defenders", {}).keys() <= guards, name
            spots += s.get("defenders", {}).values()
            assert all(a != b and {str(a), str(b)} <= five for a, b in s.get("passes", [])), name
        assert all(on_court(p) for p in spots), name


def test_every_variant_has_its_own_play():
    for t in ALL:
        steps = [str(p["steps"]) for _, of, p in PLAYS if of is t]
        assert len(set(steps)) == len(steps) == len(t["variants"]) + 1, t["id"]


def test_a_pass_comes_from_whoever_has_the_ball():
    for name, _, play in PLAYS:
        ball = play["ball"]
        for i, s in enumerate(play["steps"], 1):
            assert all(m[0] != "dribble" or int(k) == ball for k, m in s.get("moves", {}).items()), (name, i)
            for a, b in s.get("passes", []):
                assert a == ball, (name, i)
                ball = b
            assert s.get("shot") in (None, ball), (name, i)


def test_counters_cover_every_pair():
    assert BOOK["counters"].keys() == {t["id"] for t in BOOK["offense"]}
    for row in BOOK["counters"].values():
        assert row.keys() == {t["id"] for t in BOOK["defense"]}
        assert all(str(c["score"]) in BOOK["verdicts"] for c in row.values())


def test_book_in_one_language():
    zh, en = playbook.book("zh"), playbook.book("en")
    assert zh["offense"][2]["name"] == "牛角" and zh["offense"][2]["name_en"] == en["offense"][2]["name"] == "Horns"
    assert zh["defense"][0]["side"] == "defense" and "stats" not in zh["attributes"]["three"]
    assert not any(True for _ in texts(zh)) and "name_en" not in BOOK["offense"][2]


def players(n=60, **special):
    """n ordinary players from 185 to 218 cm; special: index -> stats that stand out."""
    keys = {k for a in BOOK["attributes"].values() for k in a["stats"]}
    return [{"player_id": i, "name": f"P{i}", "gp": 40, "minutes": 1200, "off": 75 + i % 3, "def": 75 + i % 4,
             "stats": {**{k: 10 + (i * 7 + len(k)) % 5 for k in keys}, "height_cm": 185 + i % 34, "weight_kg": 95,
                       **special.get(f"p{i}", {})}} for i in range(n)]


def test_fits_find_the_standout_and_nobody_twice():
    pool = players(p20={"height_cm": 211, "off_pt_PRRollman": 40, "screen_ast_36": 40, "shot_rim": 40, "ts_pct": 40},
                   p21={"height_cm": 211, "off_pt_PRRollman": 60, "screen_ast_36": 60, "shot_rim": 60, "ts_pct": 60})
    pool[21]["minutes"] = 600                      # 15 a game: not in the rotation
    found = playbook.fits(pool)
    assert found.keys() == playbook.BY_ID.keys()
    assert found["pick-and-roll"][4][0]["player_id"] == 20
    for positions in found.values():
        ids = [p["player_id"] for like in positions for p in like]
        assert len(positions) == 5 and len(ids) == len(set(ids)) and 21 not in ids
        assert all(len(like) <= 3 for like in positions)


def test_fits_without_enough_players_or_with_missing_stats():
    assert playbook.fits([]) == {} and playbook.fits(players(4)) == {}
    pool = players()
    for p in pool:
        p["stats"] = {k: None for k in p["stats"]} | {"height_cm": p["stats"]["height_cm"]}
        del p["stats"]["drives_36"]                # a season without tracking data
    assert playbook.fits(pool).keys() == playbook.BY_ID.keys()


@pytest.mark.parametrize("lang", ["en", "zh"])
def test_server_rendered_pages(lang):
    book = playbook.book(lang)
    index = seo.tactics(lang, book)
    pages = [index, seo.tactic_counters(lang, book)]
    for t in [*book["offense"], *book["defense"]]:
        fits = [[{"player_id": 7, "name": "Some Player"}], [], [], [], []]
        page = seo.tactic(lang, t["id"], book, "2026-27", fits)
        assert f'href="/tactics/{t["id"]}' in index.body and page.path == f"/tactics/{t['id']}"
        assert page.body.count('href="/players/7') == 1 and book["note"] in page.body
        assert seo.tactic(lang, t["id"], book).body.count("/players/7") == 0
        pages.append(page)
    assert len({p.title for p in pages}) == len({p.description for p in pages}) == 22
    for page in pages:
        assert page.status == 200 and page.index and 40 < len(page.description) <= 230
        out = seo.render(TEMPLATE, page, lang, "https://h")
        assert f'<link rel="canonical" href="https://h{page.path}' in out and "/tactics" in out
    assert 'href="/tactics' in seo._nav(lang) and "/tactics" in seo.llms_txt("https://h")


def test_routes(monkeypatch):
    monkeypatch.setattr(api, "seasons", lambda: [{"season": "2026-27", "has_teams": True}])
    monkeypatch.setattr(api, "tactic_fits", lambda: {"season": "2026-27", "fits": {"horns": [[{"player_id": 7, "name": "X"}]] * 5}})
    assert api.page_for("/tactics", {}, "en").status == 200
    assert api.page_for("/tactics/counters", {}, "zh").path == "/tactics/counters"
    assert "/players/7" in api.page_for("/tactics/horns", {}, "en").body
    assert api.page_for("/tactics/nope", {}, "en").status == 404

    def broken():
        raise RuntimeError("no database")
    monkeypatch.setattr(api, "tactic_fits", broken)      # the players are a bonus: the page stays up without them
    assert api.page_for("/tactics/horns", {}, "en").status == 200


def test_fits_from_the_database(monkeypatch):
    """The endpoint reads one season's 500-minute players and names the season."""
    asked = []
    monkeypatch.setattr(api, "default_season", lambda: "2026-27")
    monkeypatch.setattr(api, "compare_season", lambda s: "2025-26")
    monkeypatch.setattr(api, "q", lambda sql, params=(): asked.append(params) or players())
    api._tactic_fits.cache_clear()
    try:
        got = api.tactic_fits()
    finally:
        api._tactic_fits.cache_clear()
    assert got["season"] == "2025-26" and asked == [("2025-26", api.roles.MIN_MINUTES)] and len(got["fits"]) == 20
