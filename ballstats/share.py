"""The picture a shared link shows (og:image): one game's prediction with the AI models on a court, or the site's own card.

Drawn with Pillow at request time, so that it always carries the numbers of the page it stands for. The look follows the
web app's PickCourt.tsx; the team colors, model icons and the way icons keep apart mirror web/src/teamColors.ts,
components/ModelIcon.tsx and votes.ts (tests/test_share.py compares them). Fonts are cut down to the characters used
here: after changing a text, run scripts/share_assets.py.
"""

import hashlib
import io
import json
import math
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from ballstats import seo

W, H = 1200, 630
SCALE = 2                     # drawn at twice the size and shrunk, for smooth edges
DESIGN = 1                    # part of the picture's address: raise it when the look changes
ASSETS = Path(__file__).parent / "share_assets"
INK, WHITE, YELLOW, RED, CREAM, SOFT = "#111111", "#ffffff", "#ffd23f", "#e23b2e", "#fff8e6", "#4a4640"

COLORS = {
    "ATL": ("#c8232c", "#5a6b12"), "BOS": ("#00793a", "#8a6a2f"), "BKN": ("#33363b", "#4a6296"), "CHA": ("#00788c", "#4a2a8a"),
    "CHI": ("#b8102f", "#33363b"), "CLE": ("#7a1138", "#8f6a1c"), "DAL": ("#0a56b8", "#5b6b7a"), "DEN": ("#17406e", "#a06500"),
    "DET": ("#1d4fc4", "#b8102f"), "GSW": ("#1d4b9c", "#946a00"), "HOU": ("#c4122f", "#4a4f57"), "IND": ("#0c2f66", "#946a00"),
    "LAC": ("#1c4390", "#b8203a"), "LAL": ("#6a2fa5", "#946a00"), "MEM": ("#4a6296", "#1c2b45"), "MIA": ("#98002e", "#b84d00"),
    "MIL": ("#0f5227", "#7d6a45"), "MIN": ("#1b3a63", "#3d7a1e"), "NOP": ("#1a3258", "#8a6a2f"), "NYK": ("#0f5fae", "#bb4a00"),
    "OKC": ("#0072b0", "#bb4a00"), "ORL": ("#0068b0", "#33363b"), "PHI": ("#0f5cb5", "#c4122f"), "PHX": ("#b84a00", "#4a2a7a"),
    "POR": ("#b52b2b", "#33363b"), "SAC": ("#5a2d81", "#8a6a2f"), "SAS": ("#3a3f45", "#8a5a6a"), "TOR": ("#b8102f", "#4a2a7a"),
    "UTA": ("#0f2f5e", "#946a00"), "WAS": ("#14305c", "#c4122f"),
}
ICONS = {
    "thinkingmachines": "inkling", "liquid": "liquid", "minimax": "minimax-color", "mistralai": "mistral-color",
    "baidu": "baidu-color", "tencent": "hunyuan-color", "bytedance-seed": "bytedance-color", "nvidia": "nvidia-color",
    "prime-intellect": "intellect", "deepseek": "deepseek-color", "qwen": "qwen-color", "anthropic": "claude-color",
    "google": "gemini-color", "z-ai": "zhipu-color", "openai": "openai", "x-ai": "grok", "moonshotai": "kimi-color",
    "meta-llama": "meta-color",
}
VARIANTS = {
    "deepseek/deepseek-v4-pro-0813": "P", "deepseek/deepseek-v4.1-flash-1214": "F", "google/gemini-3.8-flash": "F",
    "google/gemini-4-hydrogen": "H", "openai/gpt-6-luna": "L", "openai/gpt-6.2-sol": "S",
    "anthropic/claude-haiku-5.5": "H", "anthropic/claude-sonnet-5.5": "S",
}

# Every text on the pictures. The fonts hold the characters of these, the team names and ASCII.
TEXT = {
    "zh": {"to_win": "{team}胜率", "who": "Hoopedia 预测", "votes": "{n} 票", "majority": "{total} 个 AI 里有 {n} 个押{team}",
           "all": "{total} 个 AI 全押{team}", "split": "{total} 个 AI 各押一半", "no_votes": "每场都预测，对错都公开", "won": "{team}赢了", "final": "终场",
           "right": "{total} 个 AI 里有 {n} 个猜对", "all_right": "{total} 个 AI 全猜对", "none_right": "{total} 个 AI 全猜错",
           "had": "赛前看好{team} {pct}", "day": "{m} 月 {d} 日",
           "home": ("{n} 个 AI", "每天预测 NBA"), "home_foot": "谁猜得最准？"},
    "en": {"to_win": "{team} to win", "who": "Hoopedia's pick", "votes": "{n} votes", "majority": "{n} of {total} AIs pick the {team}",
           "all": "All {total} AIs pick the {team}", "split": "The {total} AIs are split", "no_votes": "Every pick is graded in public", "won": "{team} win", "final": "Final",
           "right": "{n} of {total} AIs got it right", "all_right": "All {total} AIs got it right",
           "none_right": "None of the {total} AIs got it right", "had": "We had the {team} at {pct}", "day": "{mon} {d}",
           "home": ("{n} AIs predict", "every NBA game"), "home_foot": "Which one gets it right?"},
}


def game_colors(away: str, home: str) -> tuple[str, str]:
    """The two teams' colors: their own, unless those look alike; then the home team wears its second one."""
    a, a2 = COLORS.get(away, ("#1d4fc4", "#b8102f"))
    h, h2 = COLORS.get(home, ("#b8102f", "#1d4fc4"))
    rgb = lambda c: [int(c[i:i + 2], 16) for i in (1, 3, 5)]
    options = [(a, h), (a, h2), (a2, h), (a2, h2)]
    return next((o for o in options if math.dist(rgb(o[0]), rgb(o[1])) >= 90), options[1])


def stand_apart(xs: list[float], size: float, height: float) -> list[float]:
    """Heights for icons whose places across are fixed, so that they do not cover each other. xs must be sorted."""
    lo, hi = size / 2, height - size / 2
    ys = [lo + ((0.5 + i * 0.618034) % 1) * (hi - lo) for i in range(len(xs))]
    for _ in range(300):
        push = [0.0] * len(xs)
        for i in range(len(xs)):
            for k in range(i + 1, len(xs)):
                if xs[k] - xs[i] >= size:
                    break
                dy = ys[k] - ys[i]
                near = size - math.hypot(xs[k] - xs[i], dy)
                if near > 0:
                    step = (-1 if dy < 0 else 1) * near * 0.25
                    push[i] -= step
                    push[k] += step
        if not any(push):
            break
        ys = [min(hi, max(lo, y + d)) for y, d in zip(ys, push)]
    return ys


@lru_cache(maxsize=64)
def _font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(ASSETS / f"{name}.ttf", size * SCALE)


@lru_cache(maxsize=64)
def _asset(name: str, size: int) -> Image.Image:
    return Image.open(ASSETS / f"{name}.png").convert("RGBA").resize((size * SCALE, size * SCALE), Image.LANCZOS)


class _Canvas:
    """Drawing in the picture's own 1200x630 units."""

    def __init__(self, background: str):
        self.image = Image.new("RGB", (W * SCALE, H * SCALE), background)
        self.draw = ImageDraw.Draw(self.image)

    @staticmethod
    def _s(*v: float) -> list[int]:
        return [round(x * SCALE) for x in v]

    def rect(self, x0, y0, x1, y1, fill=None, outline=None, width=0):
        self.draw.rectangle(self._s(x0, y0, x1, y1), fill, outline, round(width * SCALE))

    def circle(self, x, y, r, fill=None, outline=None, width=0):
        self.draw.ellipse(self._s(x - r, y - r, x + r, y + r), fill, outline, round(width * SCALE))

    def arc(self, x, y, r, start, end, fill, width):
        self.draw.arc(self._s(x - r, y - r, x + r, y + r), start, end, fill, round(width * SCALE))

    def line(self, x0, y0, x1, y1, fill, width):
        self.draw.line(self._s(x0, y0, x1, y1), fill, round(width * SCALE))

    def text(self, x, y, text, font, size, fill=INK, anchor="lm", stroke=0) -> float:
        """Draws it and returns how wide it is."""
        f = _font(font, size)
        self.draw.text(self._s(x, y), text, fill, f, anchor, stroke_width=round(stroke * SCALE), stroke_fill=INK)
        return f.getlength(text) / SCALE

    def paste(self, picture: Image.Image, x, y):
        """Centered on x, y."""
        self.image.paste(picture, (round(x * SCALE - picture.width / 2), round(y * SCALE - picture.height / 2)), picture)

    def model(self, model: str, x, y, size):
        self.circle(x, y, size / 2, WHITE, INK, 2)
        vendor = model.split("/")[0]
        icon = "gemma-color" if model.startswith("google/gemma-") else ICONS.get(vendor)
        if icon:
            self.paste(_asset(icon, round(size * 0.72)), x, y)
        else:
            self.text(x, y, vendor[:1].upper(), "NotoSansSC", round(size * 0.5), anchor="mm")
        if letter := VARIANTS.get(model):
            bx, by = x + size * 0.36, y + size * 0.36
            self.circle(bx, by, size * 0.2, "#ffea90", INK, 1.2)
            self.text(bx, by, letter, "NotoSansSC", round(size * 0.27), anchor="mm")

    def court(self, x0, y0, x1, y1, left: str, right: str, key: float, half: float):
        planks = 40
        for i in range(planks):
            a, b = x0 + (x1 - x0) * i / planks, x0 + (x1 - x0) * (i + 1) / planks
            self.rect(a, y0, b, y1, "#e2aa60" if i % 2 else "#e8b36e")
        m, lw = (y0 + y1) / 2, 3
        arc = (y1 - y0) / 2 - 12
        bend = 90
        for base, way, color in ((x0, 1, left), (x1, -1, right)):
            edge = base + way * key
            self.rect(min(base, edge), m - half, max(base, edge), m + half, color, WHITE, lw)
            self.circle(edge, m, half * 0.7, outline=WHITE, width=lw)
            for y in (m - arc, m + arc):
                self.line(base, y, base + way * bend, y, WHITE, lw)
            self.arc(base + way * bend, m, arc + lw / 2, *((270, 90) if way > 0 else (90, 270)), WHITE, lw)
        self.line((x0 + x1) / 2, y0, (x0 + x1) / 2, y1, WHITE, lw)
        self.circle((x0 + x1) / 2, m, half * 0.8, outline=WHITE, width=lw)

    def brand(self, right: float, y: float, size: int):
        """The logo and the site's name, ending at `right`."""
        name = _font("Bangers", size).getlength("HOOPEDIA") / SCALE
        self.text(right - name + 2.5, y + 2.5, "HOOPEDIA", "Bangers", size, INK, stroke=3)
        self.text(right - name, y, "HOOPEDIA", "Bangers", size, WHITE, stroke=3)
        logo = round(size * 1.45)
        self.paste(_asset("logo", logo), right - name - 14 - logo / 2, y)

    def jpeg(self) -> bytes:
        self.rect(0, 0, W - 1 / SCALE, H - 1 / SCALE, outline=INK, width=8)
        out = io.BytesIO()
        self.image.resize((W, H), Image.LANCZOS).save(out, "JPEG", quality=88, subsampling=0, optimize=True)
        return out.getvalue()


def facts(g: dict, pred: dict, ai: dict | None) -> dict:
    """All a game's picture shows, as plain values: the picture's address and its cache are made from these."""
    votes = [[p["model"], p["winner"], round(float(p["home_win_prob"]), 3)] for p in (ai or {}).get("picks") or []
             if not p.get("abstained") and p.get("winner") and p.get("home_win_prob") is not None]
    final = g.get("completed") and g.get("home_score") is not None
    return {"home": g["home_team"], "away": g["away_team"], "day": str(g["game_date"])[:10],
            "home_win": round(float(pred["home_win"]), 4), "votes": sorted(votes, key=lambda v: (v[2], v[0])),
            "score": [int(g["away_score"]), int(g["home_score"])] if final else None}


def version(f: dict) -> str:
    """Changes when the picture does, so that a site that keeps pictures fetches the new one."""
    return hashlib.sha256(json.dumps([DESIGN, f], sort_keys=True).encode()).hexdigest()[:10]


def game_path(game_id: str, lang: str, f: dict) -> str:
    return f"/share/game-{game_id}.jpg?" + ("lang=zh&" if lang == "zh" else "") + f"v={version(f)}"


def home_path(lang: str) -> str:
    return "/share/home.jpg?" + ("lang=zh&" if lang == "zh" else "") + f"v={DESIGN}"


def _day(day: str, lang: str) -> str:
    d = seo._as_date(day)
    return TEXT[lang]["day"].format(m=d.month, d=d.day, mon=f"{d:%b}")


def _team_logo(logos: Path, team: str, size: int) -> Image.Image | None:
    try:
        return Image.open(logos / f"{team}.webp").convert("RGBA").resize((size * SCALE, size * SCALE), Image.LANCZOS)
    except OSError:
        return None


def game(lang: str, f: dict, logos: Path) -> bytes:
    """One game's picture. f: facts(); logos: the folder with the teams' logos."""
    t, home, away = TEXT[lang], f["home"], f["away"]
    names = {team: seo.nickname(team, lang) for team in (away, home)}
    fav, p = seo._favorite(home, away, f["home_win"])
    votes, score = f["votes"], f["score"]
    winner = None if score is None else home if score[1] > score[0] else away
    c = _Canvas(WHITE)
    x0, x1 = 36, W - 36

    # Who plays.
    c.rect(0, 0, W, 92, YELLOW)
    c.rect(0, 90, W, 94, INK)
    for team, x, way, anchor in ((away, x0, 1, "lm"), (home, x1, -1, "rm")):
        if logo := _team_logo(logos, team, 70):
            c.paste(logo, x + way * 35, 50)
        c.text(x + way * 86, 50, names[team], "ZCOOLKuaiLe", 50, anchor=anchor)
    c.text(W / 2, 50, "@", "ZCOOLKuaiLe", 40, anchor="mm")

    # The answer.
    y = 152
    if score is None:
        side = [t["who"], _day(f["day"], lang)]
        parts = [(t["to_win"].format(team=names[fav]), "ZCOOLKuaiLe", 62, INK), (seo.pct(p), "Orbitron", 74, RED)]
    else:
        side = [f"{t['final']} · {_day(f['day'], lang)}", t["had"].format(team=names[fav], pct=seo.pct(p))]
        parts = [(f"{score[0]}-{score[1]}", "Orbitron", 62, RED), (t["won"].format(team=names[winner]), "ZCOOLKuaiLe", 56, INK)]
    beside = max(c.text(x1, y - 18 + 36 * i, line, "NotoSansSC", 25, SOFT, anchor="rm") for i, line in enumerate(side))
    # A long team name makes the answer smaller, so that it never runs into the lines on the right.
    wide = sum(_font(font, size).getlength(text) / SCALE for text, font, size, _ in parts) + 22
    shrink = min(1, (x1 - x0 - beside - 30) / wide)
    x = x0
    for text, font, size, color in parts:
        x += c.text(x, y, text, font, int(size * shrink), color) + 22

    # The court: each model stands at the win probability it gives.
    top, bottom, m = 242, 494, 368
    if votes:
        for team, x, anchor in ((away, x0, "lm"), (home, x1, "rm")):
            n = sum(v[1] == team for v in votes)
            label = f"{names[team]} " + t["votes"].format(n=n)
            c.text(x, 220, label[:-1] if lang == "en" and n == 1 else label, "NotoSansSC", 23, anchor=anchor)
    c.court(x0, top, x1, bottom, *game_colors(away, home), key=150, half=50)
    for team, x in ((away, x0 + 50), (home, x1 - 50)):
        if logo := _team_logo(logos, team, 76):
            c.paste(logo, x, m)
    if winner:      # the half of the team that lost goes dark
        middle = W // 2
        box = [v * SCALE for v in ((middle, top, x1, bottom) if winner == away else (x0, top, middle, bottom))]
        part = c.image.crop(box)
        c.image.paste(Image.blend(part, Image.new("RGB", part.size, "#5c574f"), 0.5), box[:2])
    size = 42
    if votes:
        xs = [x0 + 4 + size / 2 + v[2] * (x1 - x0 - 8 - size) for v in votes]
        for v, x, dy in zip(votes, xs, stand_apart(xs, size + 1, bottom - top - 14)):
            c.model(v[0], x, top + 5 + dy, size)
    else:
        c.paste(_asset("logo", 74), x0 + 41 + f["home_win"] * (x1 - x0 - 82), m)
    c.rect(x0 - 3, top - 3, x1 + 3, bottom + 3, outline=INK, width=4)
    for i, label in enumerate(("100%", "75%", "50%", "75%", "100%")):
        c.text(x0 + (x1 - x0) * i / 4, 518, label, "Orbitron", 19, SOFT, anchor=("lm", "mm", "mm", "mm", "rm")[i])

    # What the AIs say, and whose picture this is.
    c.rect(0, 542, W, H, RED)
    c.rect(0, 540, W, 544, INK)
    n = {team: sum(v[1] == team for v in votes) for team in (away, home)}
    if not votes:
        line = t["no_votes"]
    elif winner:
        kind = "none_right" if n[winner] == 0 else "all_right" if n[winner] == len(votes) else "right"
        line = t[kind].format(total=len(votes), n=n[winner])
    elif n[home] == n[away]:
        line = t["split"].format(total=len(votes))
    else:
        lead = max(n, key=n.get)
        line = t["all" if n[lead] == len(votes) else "majority"].format(total=len(votes), n=n[lead], team=names[lead])
    c.text(x0, 583, line, "NotoSansSC", 35, WHITE)
    c.brand(x1, 583, 44)
    return c.jpeg()


def home(lang: str, models: tuple[str, ...]) -> bytes:
    """The site's own picture, for every page without one: the models that predict, on a court."""
    t = TEXT[lang]
    c = _Canvas(CREAM)
    c.court(0, 300, W, 552, "#17406e", "#b8102f", key=170, half=62)
    c.rect(0, 0, W, 300, RED)
    c.rect(0, 298, W, 303, INK)
    c.paste(_asset("logo", 216), 156, 152)
    first, second = t["home"]
    for i, line in enumerate((first.format(n=len(models)), second)):
        for shift, color in ((4, INK), (0, WHITE)):
            c.text(296 + shift, 104 + 92 * i + shift, line, "ZCOOLKuaiLe", 86 if lang == "zh" else 80, color, stroke=4)
    size, columns = 72, 10
    for i, model in enumerate(models):
        row, col = divmod(i, columns)
        c.model(model, W / 2 + (col - (columns - 1) / 2) * 96 + (20 if row % 2 else -20), 381 + row * 92, size)
    c.rect(0, 552, W, H, INK)
    c.text(40, 588, t["home_foot"], "NotoSansSC", 34, YELLOW)
    c.text(W - 40, 588, "hoopedia.xyz", "NotoSansSC", 30, WHITE, anchor="rm")
    return c.jpeg()
