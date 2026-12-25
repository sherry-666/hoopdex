"""The pictures of shared links (share.py), and that its copies of the web app's tables stay the same."""

import datetime as dt
import io
import re
from pathlib import Path

import pytest
from PIL import Image

from ballstats import ai_arena, seo, share

ROOT = Path(__file__).parents[1]
LOGOS = ROOT / "web/public/team-logos"
GAME = {"home_team": "MIN", "away_team": "POR", "game_date": dt.date(2026, 12, 25), "completed": False,
        "home_score": None, "away_score": None}
FINAL = {**GAME, "completed": True, "home_score": 101, "away_score": 122}


def picks(home: int, away: int) -> dict:
    models = [m.id for m in ai_arena.MODELS]
    return {"picks": [{"model": m, "winner": "MIN" if i < home else "POR", "home_win_prob": 0.7 if i < home else 0.3,
                       "abstained": False} for i, m in enumerate(models[:home + away])]
            + [{"model": "x/y", "winner": None, "home_win_prob": None, "abstained": True}]}


def said(monkeypatch, lang: str, facts: dict) -> list[str]:
    """Every text the picture carries."""
    texts, draw = [], share._Canvas.text
    monkeypatch.setattr(share._Canvas, "text", lambda self, x, y, text, *a, **k: texts.append(text) or draw(self, x, y, text, *a, **k))
    picture = Image.open(io.BytesIO(share.game(lang, facts, LOGOS)))
    assert picture.size == (1200, 630) and picture.format == "JPEG"
    return texts


@pytest.mark.parametrize("lang,game,votes,expected", [
    ("en", GAME, (19, 1), ["Timberwolves to win", "64%", "19 of 20 AIs pick the Timberwolves", "Trail Blazers 1 vote", "Dec 25"]),
    ("zh", GAME, (0, 20), ["森林狼胜率", "20 个 AI 全押开拓者", "12 月 25 日"]),
    ("en", GAME, (10, 10), ["The 20 AIs are split"]),
    ("en", GAME, (0, 0), ["Every pick is graded in public"]),
    ("en", FINAL, (19, 1), ["122-101", "Trail Blazers win", "1 of 20 AIs got it right", "We had the Timberwolves at 64%"]),
    ("zh", FINAL, (20, 0), ["122-101", "开拓者赢了", "20 个 AI 全猜错"]),
])
def test_a_game_picture_says_what_the_page_says(monkeypatch, lang, game, votes, expected):
    texts = said(monkeypatch, lang, share.facts(game, {"home_win": 0.64}, picks(*votes)))
    assert [e for e in expected if e not in texts] == []


def test_the_answer_never_runs_into_the_lines_beside_it(monkeypatch):
    boxes, draw = [], share._Canvas.text
    def spy(self, x, y, text, font, size, fill=share.INK, anchor="lm", stroke=0):
        width = draw(self, x, y, text, font, size, fill, anchor, stroke)
        if 130 < y < 175:
            boxes.append((x - width, x) if anchor == "rm" else (x, x + width))
        return width
    monkeypatch.setattr(share._Canvas, "text", spy)
    share.game("en", {**share.facts(FINAL, {"home_win": 0.64}, None)}, LOGOS)
    beside = min(a for a, b in boxes if b > 1100)
    assert max(b for a, b in boxes if b < 1100) < beside


def test_the_address_changes_with_the_picture():
    before = share.facts(GAME, {"home_win": 0.64}, picks(19, 1))
    assert share.version(before) == share.version(share.facts(GAME, {"home_win": 0.64}, picks(19, 1)))
    assert len({share.version(f) for f in (before, share.facts(GAME, {"home_win": 0.6}, picks(19, 1)),
                                           share.facts(GAME, {"home_win": 0.64}, picks(18, 2)),
                                           share.facts(FINAL, {"home_win": 0.64}, picks(19, 1)))}) == 4


def test_the_site_picture_in_both_languages():
    models = tuple(m.id for m in ai_arena.MODELS)
    assert len({share.home(lang, models) for lang in seo.LANGS}) == 2


def test_the_fonts_hold_every_character():
    texts = "".join("".join(t) for by_lang in share.TEXT.values() for t in by_lang.values())
    names = "".join(a + b for a, b in seo.TEAMS.values())
    for font in ("ZCOOLKuaiLe", "NotoSansSC"):
        f = share._font(font, 20)
        blank = bytes(f.getmask("\uffff"))
        assert [c for c in sorted(set(texts + names)) if c.strip() and bytes(f.getmask(c)) == blank] == []


def test_tables_match_the_web_app():
    colors = (ROOT / "web/src/teamColors.ts").read_text()
    assert dict((t, (a, b)) for t, a, b in re.findall(r'(\w{3}): \["(#\w+)", "(#\w+)"\]', colors)) == share.COLORS
    icon = (ROOT / "web/src/components/ModelIcon.tsx").read_text()
    icons, variants = icon.split("export const variants")
    assert dict(re.findall(r'"?([\w-]+)"?: "([\w-]+)"', icons)) == share.ICONS
    assert dict(re.findall(r'"([\w./-]+)": "(\w)"', variants)) == share.VARIANTS
    for m in ai_arena.MODELS:
        assert (share.ASSETS / f"{share.ICONS[m.id.split('/')[0]]}.png").is_file()


def test_a_page_without_a_picture_shares_the_site_picture():
    template = '<html lang="en"><head><title>x</title><meta name="description" content="x" /></head><div id="root"></div></html>'
    out = seo.render(template, seo.roles_lab("zh", None), "zh", "https://h.xyz", share.home_path("zh"))
    assert '<meta property="og:image" content="https://h.xyz/share/home.jpg?lang=zh&amp;v=' in out
    assert "summary_large_image" in out and 'og:image:width" content="1200"' in out
    own = seo.roles_lab("en", None)
    own.image = "/portraits/1.webp"
    out = seo.render(template, own, "en", "https://h.xyz", share.home_path("en"))
    assert "/portraits/1.webp" in out and "/share/" not in out


def test_the_picture_routes(monkeypatch):
    from fastapi.testclient import TestClient

    from ballstats import api

    def q(sql, params=()):
        if params != ("401909097",):
            return []
        return [{"prediction": {"home_win": 0.64}}] if "prediction_snapshot" in sql else [dict(GAME)]

    monkeypatch.setattr(api, "q", q)
    monkeypatch.setattr(api, "ai_arena_game", lambda game_id: picks(19, 1))
    client = TestClient(api.app)      # not entered: no database
    game = client.get("/share/game-401909097.jpg?lang=zh&v=1")
    assert game.status_code == 200 and game.headers["content-type"] == "image/jpeg"
    assert "max-age" in game.headers["cache-control"]
    assert client.get("/share/game-1.jpg").status_code == client.get("/share/game-x'.jpg").status_code == 404
    site = client.get("/share/home.jpg")
    assert Image.open(io.BytesIO(site.content)).size == (1200, 630)
