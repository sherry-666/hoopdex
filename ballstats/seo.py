"""Server-rendered head and fallback content for search engines and link previews.

The web app renders in the browser, so crawlers that don't run JavaScript would see the
same empty page everywhere. For each route the API fills index.html with that page's
title, description, canonical URL, hreflang alternates, Open Graph / Twitter tags and
JSON-LD, and puts a plain-text summary inside #root. React replaces that summary on mount.

English is the default language; ?lang=zh is the Chinese version of any page.
"""

import datetime as dt
import html
import json
import re
from dataclasses import dataclass, field
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from ballstats import ai_models, privacy

EASTERN = ZoneInfo("America/New_York")

SITE_NAME = "Hoopedia"
LANGS = ("zh", "en")
HTML_LANG = {"zh": "zh-CN", "en": "en"}
OG_LOCALE = {"zh": "zh_CN", "en": "en_US"}

SITE_TITLE = {"zh": "Hoopedia · NBA AI 预测与推荐、球员评分与打法图鉴",
              "en": "Hoopedia · NBA AI predictions and picks, player ratings and archetypes"}
# The home page's heading: what the site is, in the words people search for.
SITE_H1 = {"zh": "Hoopedia：NBA AI 预测与推荐", "en": "Hoopedia: NBA AI predictions and picks"}
AI_RANKING = "/ai-ranking"
SITE_DESC = {
    "zh": "Hoopedia 预测每场 NBA 比赛的胜率，并让 GPT、Claude、Gemini 等 AI 模型同场竞猜，猜对猜错都公开。"
          "另有每名球员的评分、打法原型和超能力。",
    "en": "Hoopedia predicts every NBA game, lets AI models such as GPT, Claude and Gemini pick the same games, "
          "and grades every pick in public. Plus ratings, archetypes and superpowers for every player.",
}

# Who runs the site and its logo. "/..." addresses in structured data become absolute in render().
ORGANIZATION = {"@type": "Organization", "name": SITE_NAME, "url": "/", "logo": "/icons/icon-512.png"}

# Mirrors web/src/teams.ts and NAMES_EN in web/src/i18n.tsx.
TEAMS = {
    "ATL": ("老鹰", "Atlanta Hawks"), "BOS": ("凯尔特人", "Boston Celtics"), "BKN": ("篮网", "Brooklyn Nets"),
    "CHA": ("黄蜂", "Charlotte Hornets"), "CHI": ("公牛", "Chicago Bulls"), "CLE": ("骑士", "Cleveland Cavaliers"),
    "DAL": ("独行侠", "Dallas Mavericks"), "DEN": ("掘金", "Denver Nuggets"), "DET": ("活塞", "Detroit Pistons"),
    "GSW": ("勇士", "Golden State Warriors"), "HOU": ("火箭", "Houston Rockets"), "IND": ("步行者", "Indiana Pacers"),
    "LAC": ("快船", "LA Clippers"), "LAL": ("湖人", "Los Angeles Lakers"), "MEM": ("灰熊", "Memphis Grizzlies"),
    "MIA": ("热火", "Miami Heat"), "MIL": ("雄鹿", "Milwaukee Bucks"), "MIN": ("森林狼", "Minnesota Timberwolves"),
    "NOP": ("鹈鹕", "New Orleans Pelicans"), "NYK": ("尼克斯", "New York Knicks"), "OKC": ("雷霆", "Oklahoma City Thunder"),
    "ORL": ("魔术", "Orlando Magic"), "PHI": ("76人", "Philadelphia 76ers"), "PHX": ("太阳", "Phoenix Suns"),
    "POR": ("开拓者", "Portland Trail Blazers"), "SAC": ("国王", "Sacramento Kings"), "SAS": ("马刺", "San Antonio Spurs"),
    "TOR": ("猛龙", "Toronto Raptors"), "UTA": ("爵士", "Utah Jazz"), "WAS": ("奇才", "Washington Wizards"),
}
NAMES_EN = {
    "单打得分手": "Iso Scorer", "突破组织": "Drive-and-Dish Creator", "定点射手": "Spot-up Shooter",
    "无球射手": "Movement Shooter", "内线组织者": "Interior Hub", "挡拆发起者": "Pick-and-Roll Engine",
    "篮下终结者": "Rim Finisher", "追防与被针对": "Chaser / Targeted", "外线防投手": "Perimeter Contester",
    "护框": "Rim Protector", "抢断干扰": "Disruptor",
}


STYLE_EN = {"外线单打": "Perimeter Iso", "跑动传切": "Motion Offense", "内线枢纽": "Interior Hub Offense",
            "冲击转换": "Drive and Run", "持球挡拆": "Ball-screen Creator"}


def team_name(abbr: str | None, lang: str) -> str:
    if not abbr:
        return ""
    names = TEAMS.get(abbr)
    return names[0 if lang == "zh" else 1] if names else abbr


def player_name(name: str | None, lang: str) -> str:
    """Never the numeric id: a player no table has a name for is called unknown."""
    return name if name and not name.isdigit() else "未知球员" if lang == "zh" else "Unknown player"


INJURY_STATUS = {"Out": ("缺阵", "Out"), "Suspension": ("停赛", "Suspended"), "Doubtful": ("大概率缺阵", "Doubtful"),
                 "Questionable": ("出战成疑", "Questionable"), "Day-To-Day": ("出战成疑", "Day-to-day"),
                 "Probable": ("大概率出战", "Probable")}


def injury_status(status: str | None, lang: str) -> str:
    """A status of the NBA's injury report or of ESPN's list, as the pages name it (web/src/labels.ts)."""
    return INJURY_STATUS.get(status, (status or "", status or ""))[0 if lang == "zh" else 1]


def role_name(zh: str | None, lang: str) -> str:
    if not zh:
        return ""
    return zh if lang == "zh" else " + ".join(NAMES_EN.get(p, p) for p in zh.split(" + "))


@dataclass
class Page:
    status: int
    title: str
    description: str
    path: str                       # canonical path, without lang
    query: dict = field(default_factory=dict)   # canonical query, without lang
    index: bool = True
    image: str | None = None        # site-relative image path
    og_type: str = "website"
    jsonld: dict | None = None
    crumbs: list[tuple[str, str]] = field(default_factory=list)   # (path, name) from the home page down to this page
    body: str = ""                  # fallback HTML inside #root
    extra_jsonld: list[dict] = field(default_factory=list)   # more JSON-LD blocks, e.g. an FAQPage
    modified: str | None = None     # ISO time the page's data last changed (article:modified_time, dateModified)


def page_url(base: str, path: str, query: dict, lang: str) -> str:
    params = {**query, **({"lang": "zh"} if lang == "zh" else {})}
    return base + path + (f"?{urlencode(params)}" if params else "")


def _absolute(value, base: str):
    """Structured data with its site-relative addresses made absolute."""
    if isinstance(value, dict):
        return {k: _absolute(v, base) for k, v in value.items()}
    if isinstance(value, list):
        return [_absolute(v, base) for v in value]
    return base + value if isinstance(value, str) and re.match(r"/(?!/)", value) else value


def render(template: str, page: Page, lang: str, base: str, default_image: str | None = None) -> str:
    """index.html with this page's head tags and fallback content filled in.
    default_image: what a shared link shows when the page has no picture of its own (share.py)."""
    e = html.escape
    url = page_url(base, page.path, page.query, lang)
    image = page.image or default_image
    head = [
        f'<link rel="canonical" href="{e(url)}" />',
        *(f'<link rel="alternate" hreflang="{HTML_LANG[l]}" href="{e(page_url(base, page.path, page.query, l))}" />'
          for l in LANGS),
        f'<link rel="alternate" hreflang="x-default" href="{e(page_url(base, page.path, page.query, "en"))}" />',
        f'<meta property="og:site_name" content="{SITE_NAME}" />',
        f'<meta property="og:type" content="{page.og_type}" />',
        f'<meta property="og:title" content="{e(page.title)}" />',
        f'<meta property="og:description" content="{e(page.description)}" />',
        f'<meta property="og:url" content="{e(url)}" />',
        f'<meta property="og:locale" content="{OG_LOCALE[lang]}" />',
        f'<meta property="og:locale:alternate" content="{OG_LOCALE["en" if lang == "zh" else "zh"]}" />',
        f'<meta name="twitter:card" content="{"summary_large_image" if image else "summary"}" />',
        f'<meta name="twitter:title" content="{e(page.title)}" />',
        f'<meta name="twitter:description" content="{e(page.description)}" />',
    ]
    if image:
        head += [f'<meta property="og:image" content="{e(base + image)}" />',
                 f'<meta name="twitter:image" content="{e(base + image)}" />']
        if image.startswith("/share/"):
            head += ['<meta property="og:image:width" content="1200" />', '<meta property="og:image:height" content="630" />',
                     f'<meta property="og:image:alt" content="{e(page.title)}" />']
    if page.modified:
        head.append(f'<meta property="article:modified_time" content="{e(page.modified)}" />')
    if not page.index:
        head.append('<meta name="robots" content="noindex" />')
    blocks = []
    if page.jsonld:
        blocks.append({**page.jsonld, **({"image": base + page.image} if page.image else {}),
                       **({"dateModified": page.modified} if page.modified else {})})
    blocks += page.extra_jsonld
    if page.crumbs:
        blocks.append({"@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": i, "name": name, "item": page_url(base, path, {}, lang)}
            for i, (path, name) in enumerate(page.crumbs, 1)]})
    for block in blocks:
        data = json.dumps({"@context": "https://schema.org", **_absolute(block, base)}, ensure_ascii=False).replace("</", "<\\/")
        head.append(f'<script type="application/ld+json">{data}</script>')

    out = re.sub(r'<html lang="[^"]*"', f'<html lang="{HTML_LANG[lang]}"', template, count=1)
    out = re.sub(r"<title>.*?</title>", lambda _: f"<title>{e(page.title)}</title>", out, count=1, flags=re.S)
    out = re.sub(r'<meta name="description" content="[^"]*"\s*/?>',
                 lambda _: f'<meta name="description" content="{e(page.description)}" />', out, count=1)
    out = out.replace("</head>", "    " + "\n    ".join(head) + "\n  </head>", 1)
    return out.replace('<div id="root"></div>', f'<div id="root">{page.body}</div>', 1)


# --- page builders. Each takes the data the API already serves. ---

def _link(path: str, text: str, lang: str, query: dict | None = None) -> str:
    return f'<a href="{html.escape(page_url("", path, query or {}, lang))}">{html.escape(text)}</a>'


def _crumbs(lang: str, section: str, section_zh: str, section_en: str, path: str, name: str) -> list[tuple[str, str]]:
    zh = lang == "zh"
    return [("/", "首页" if zh else "Home"), (section, section_zh if zh else section_en), (path, name)]


def _nav(lang: str) -> str:
    zh = lang == "zh"
    items = [("/", "首页" if zh else "Home"), ("/roles", "定位实验室" if zh else "Role Lab"),
             ("/tactics", "战术实验室" if zh else "Tactics Lab"),
             ("/players", "球员名册" if zh else "Player Roster"), ("/teams", "球队体系" if zh else "Team Systems"),
             ("/rankings", "排名" if zh else "Rankings"), ("/predict", "比赛预测" if zh else "Predictions"),
             (AI_RANKING, "AI 排行榜" if zh else "AI leaderboard"),
             ("/predict/record", "预测战绩" if zh else "Prediction record")]
    other = _link("/", "English", "en") if zh else _link("/", "中文", "zh")
    return "<nav>" + " · ".join(_link(p, t, lang) for p, t in items) + f" · {other}</nav>"


def _player_list(players: list[dict], season: str, lang: str, limit: int) -> str:
    items = []
    for p in players[:limit]:
        style = role_name(p.get("off_style"), lang)
        extra = " · ".join(x for x in (team_name(p.get("team"), lang), style,
                                       f"OVR {p['ovr']}" if p.get("ovr") is not None else "") if x)
        items.append(f"<li>{_link(f'/players/{p['player_id']}', p['name'], lang)} {html.escape(extra)}</li>")
    return "<ul>" + "".join(items) + "</ul>"


def home(lang: str, season: str, players: list[dict], games: list[dict] | None = None,
         record: dict | None = None) -> Page:
    """games: today's schedule rows (api._schedule); record: the season's prediction totals (api.record()["all"])."""
    zh = lang == "zh"
    regular = [p for p in players if p.get("in_fit")]

    def best(key: str) -> list[dict]:
        return sorted((p for p in regular if p.get(key) is not None), key=lambda p: -p[key])[:6]

    sections = [("得分火力最猛的球员", "Top scorers", "pts_36"), ("赛季最佳球员", "Best players", "ovr"),
                ("赛季最佳进攻球员", "Best offensive players", "off"),
                ("赛季最佳防守球员", "Best defensive players", "def")]
    lists = "".join(f"<h2>{name_zh if zh else name_en} ({html.escape(season)})</h2>"
                    f"{_player_list(best(key), season, lang, 6)}" for name_zh, name_en, key in sections)
    today = ""
    if games:
        day = games[0]["game_date"]
        today = (f"<h2>{'今日 NBA AI 预测' if zh else 'Today’s NBA AI predictions'} ({html.escape(fmt_day(day, lang))})</h2>"
                 f"<ul>{''.join(f'<li>{_game_line(g, lang)}</li>' for g in games)}</ul>")
    if record and record.get("games"):
        today += (f"<p>{html.escape(_record_sentence(record, lang))} {_link('/predict/record', '预测战绩' if zh else 'Prediction record', lang)}"
                  f" · {_link(AI_RANKING, '哪个 AI 预测 NBA 最准' if zh else 'Which AI predicts the NBA best', lang)}</p>")
    body = (f"<header><h1>{SITE_H1[lang]}</h1>{_nav(lang)}</header><main><p>{html.escape(SITE_DESC[lang])}</p>"
            f"{today}{lists}</main>")
    return Page(200, SITE_TITLE[lang], SITE_DESC[lang], "/", body=body,
                jsonld={"@type": "WebSite", "name": SITE_NAME, "url": "/", "inLanguage": HTML_LANG[lang],
                        "description": SITE_DESC[lang], "publisher": ORGANIZATION}, extra_jsonld=[ORGANIZATION])


def roles_lab(lang: str, season: str | None) -> Page:
    zh = lang == "zh"
    title = f"{'定位实验室：NBA 球员打法原型' if zh else 'Role Lab: NBA player archetypes'} · {SITE_NAME}"
    desc = ("7 种进攻原型、4 种防守原型：看每名 NBA 球员是哪几种打法的混合，以及最接近每种原型的球员。" if zh else
            "7 offensive and 4 defensive archetypes: see which mix of styles makes up each NBA player, "
            "and who comes closest to each archetype.")
    names = "".join(f"<li>{html.escape(role_name(a, lang))}</li>" for a in NAMES_EN)
    body = (f"<header><h1>{'定位实验室' if zh else 'Role Lab'}</h1>{_nav(lang)}</header>"
            f"<main><p>{html.escape(desc)}</p><ul>{names}</ul></main>")
    return Page(200, title, desc, "/roles", {"season": season} if season else {}, body=body)


def _lead(text: str, limit: int = 220) -> str:
    """As many whole sentences from the start of a text as fit, for a page's description."""
    m = re.match(rf".{{1,{limit}}}(?:。|\.(?=\s|$))", text)
    return m.group(0) if m else text


def tactics(lang: str, book: dict) -> Page:
    """/tactics: every system in one list. book: playbook.book(lang)."""
    zh = lang == "zh"
    title = f"{'战术实验室：NBA 进攻和防守体系，谁克谁' if zh else 'Tactics Lab: NBA offenses and defenses, and what beats what'} · {SITE_NAME}"
    desc = ("10 种进攻、10 种防守：牛角、三角进攻、跑轰、2-3 联防……每套怎么跑、有哪些变种、五个位置各干什么、需要什么能力，以及谁克谁。" if zh else
            "Ten offenses and ten defenses, from Horns and the triangle to the 2-3 zone: how each one runs, its variants, "
            "what all five positions do and need, and what beats what.")
    lists = "".join(f"<h2>{head}</h2><ul>" + "".join(
        f"<li>{_link(f'/tactics/{t['id']}', t['name'], lang)}{'：' if zh else ': '}{html.escape(t['tag'])}</li>" for t in book[side]) + "</ul>"
        for side, head in (("offense", "进攻战术" if zh else "Offenses"), ("defense", "防守战术" if zh else "Defenses")))
    counters = _link("/tactics/counters", "克制关系：10 种进攻对 10 种防守" if zh else "What beats what: ten offenses against ten defenses", lang)
    body = (f"<header><h1>{'战术实验室' if zh else 'Tactics Lab'}</h1>{_nav(lang)}</header>"
            f"<main><p>{html.escape(desc)}</p>{lists}<p>{counters}</p></main>")
    return Page(200, title, desc, "/tactics", body=body)


def tactic(lang: str, tactic_id: str, book: dict, season: str | None = None, fits: list[list[dict]] | None = None) -> Page:
    """One offense or defense. fits: for each position the players who come closest to it that season."""
    zh = lang == "zh"
    e, colon, dot = html.escape, "：" if zh else ": ", "。" if zh else ". "
    t = next(t for side in ("offense", "defense") for t in book[side] if t["id"] == tactic_id)
    offense, name = t["side"] == "offense", t["name"]
    title = (f"{name}（{t['name_en']}）：跑位、变种、五个位置和克制关系 · {SITE_NAME}" if zh else
             f"{name} explained: how the {'offense' if offense else 'defense'} works, roles and what beats it · {SITE_NAME}")
    desc = _lead(f"{t['tag']}{dot}{t['intro']}")
    attrs = {k: a["name"] for k, a in book["attributes"].items()}

    def names(keys: list[str]) -> str:
        return ("、" if zh else ", ").join(attrs[k] for k in keys)

    roles = ""
    for i, r in enumerate(t["roles"]):
        like = (fits or [[]] * 5)[i]
        roles += (f"<li><h3>{e(r['title'])}</h3><p>{e(r['job'])}{dot}{'必备' if zh else 'Must have'}{colon}{e(names(r['must']))}{dot}"
                  f"{'加分' if zh else 'Nice to have'}{colon}{e(names(r['plus']))}</p>"
                  + (f"<p>{f'{season} 赛季数据里最像' if zh else f'Closest by {season} numbers'}{colon}"
                     + ", ".join(_link(f"/players/{p['player_id']}", player_name(p["name"], lang), lang) for p in like) + "</p>" if like else "")
                  + "</li>")
    steps = "".join(f"<li>{e(s['text'])}</li>" for s in t["steps"])
    variants = "".join(f"<li><b>{e(v['name'])}</b>{f'（{e(v['name_en'])}）' if zh else ''}{colon}{e(v['text'])}</li>" for v in t["variants"])
    others = book["defense" if offense else "offense"]
    cells = [(o, book["counters"][t["id"]][o["id"]] if offense else book["counters"][o["id"]][t["id"]]) for o in others]
    versus = "".join(f"<li>{_link(f'/tactics/{o['id']}', o['name'], lang)}{colon}{e(book['verdicts'][str(c['score'])])}{dot}{e(c['why'])}</li>" for o, c in cells)
    body = (f"<header><h1>{e(name)}{f'（{e(t['name_en'])}）' if zh else ''}</h1>{_nav(lang)}</header><main><p><b>{e(t['tag'])}</b></p><p>{e(t['intro'])}</p>"
            f"<ul><li>{'适合' if zh else 'Works when'}{colon}{e(t['good'])}</li><li>{'怕' if zh else 'Fails when'}{colon}{e(t['bad'])}</li>"
            f"<li>{'代表' if zh else 'Seen in'}{colon}{e(t['rep'])}</li></ul>"
            f"<h2>{'怎么跑' if zh else 'How it runs'}</h2><ol>{steps}</ol><h2>{'变种' if zh else 'Variants'}</h2><ul>{variants}</ul>"
            f"<h2>{'五个位置' if zh else 'The five positions'}</h2><ol>{roles}</ol>"
            f"<h2>{('碰上各种防守' if offense else '碰上各种进攻') if zh else ('Against each defense' if offense else 'Against each offense')}</h2>"
            f"<ul>{versus}</ul><p>{html.escape(book['note'])}</p></main>")
    return Page(200, title, desc, f"/tactics/{tactic_id}", body=body,
                jsonld={"@type": "WebPage", "name": title.rsplit(" · ", 1)[0], "description": desc,
                        "url": f"/tactics/{tactic_id}", "publisher": ORGANIZATION},
                crumbs=_crumbs(lang, "/tactics", "战术实验室", "Tactics Lab", f"/tactics/{tactic_id}", name))


def tactic_counters(lang: str, book: dict) -> Page:
    """/tactics/counters: the ten-by-ten table, for a crawler as one list per offense."""
    zh = lang == "zh"
    head = "进攻和防守战术的克制关系" if zh else "Which defense beats which offense"
    desc = ("10 种进攻对 10 种防守，每一对谁占便宜、为什么：挡拆怎么破沉退，联防怕什么，谁能破夹击。" if zh else
            "Ten offenses against ten defenses: who has the edge in each matchup and why. What beats drop coverage, "
            "what a zone fears and how to punish a trap.")
    colon, dot = "：" if zh else ": ", "。" if zh else ". "
    lists = "".join(f"<h2>{_link(f'/tactics/{o['id']}', o['name'], lang)}</h2><ul>" + "".join(
        f"<li>{html.escape(d['name'])}{colon}{html.escape(book['verdicts'][str(c['score'])])}{dot}{html.escape(c['why'])}</li>"
        for d in book["defense"] for c in [book["counters"][o["id"]][d["id"]]]) + "</ul>" for o in book["offense"])
    body = f"<header><h1>{head}</h1>{_nav(lang)}</header><main><p>{html.escape(desc)}</p><p>{html.escape(book['note'])}</p>{lists}</main>"
    return Page(200, f"{head} · {SITE_NAME}", desc, "/tactics/counters", body=body,
                crumbs=_crumbs(lang, "/tactics", "战术实验室", "Tactics Lab", "/tactics/counters", "克制关系" if zh else "What beats what"))


def roster(lang: str, season: str, players: list[dict], explicit_season: bool) -> Page:
    zh = lang == "zh"
    query = {"season": season} if explicit_season else {}
    title = f"{'NBA 球员名册' if zh else 'NBA player roster'} {season} · {SITE_NAME}"
    desc = (f"{season} 赛季全部 NBA 球员：打法原型、2K 式能力值和每 36 分钟数据。" if zh else
            f"Every NBA player of {season}: archetypes, 2K-style ratings and per-36 stats.")
    body = (f"<header><h1>{html.escape(title.split(' · ')[0])}</h1>{_nav(lang)}</header>"
            f"<main><p>{html.escape(desc)}</p>{_player_list(players, season, lang, 200)}</main>")
    return Page(200, title, desc, "/players", query, body=body)


def teams(lang: str, season: str, explicit_season: bool, view: dict) -> Page:
    zh = lang == "zh"
    title = f"{'NBA 球队进攻体系' if zh else 'NBA team offensive systems'} {season} · {SITE_NAME}"
    desc = (f"{season} 赛季每支 NBA 球队的进攻体系、球队评分（综合、进攻、防守）和主力轮换。" if zh else
            f"Every NBA team's offensive system, team ratings (overall, offense, defense) and rotation for {season}.")
    style_names = {s["style_id"]: s["name"] for s in view["styles"]}
    items = []
    for t in view["teams"]:
        style = style_names.get(t["style_id"]) or ""
        if not zh:
            style = STYLE_EN.get(style, style)
        rating = f"{'评分' if zh else 'rating'} {t['ovr']}" if t.get("ovr") is not None else ""
        items.append(f"<li>{_link(f'/teams/{t['team']}', team_name(t['team'], lang), lang)} · {html.escape(style)} · {html.escape(rating)}</li>")
    body = (f"<header><h1>{html.escape(title.split(' · ')[0])}</h1>{_nav(lang)}</header>"
            f"<main><p>{html.escape(desc)}</p><ul>{''.join(items)}</ul></main>")
    return Page(200, title, desc, "/teams", {"season": season} if explicit_season else {}, body=body)


def team(lang: str, season: str, explicit_season: bool, view: dict) -> Page:
    zh = lang == "zh"
    abbr, prof = view["team"], view["profile"]
    name = team_name(abbr, lang)
    title = f"{name} {season} {'阵容、评分与赛程' if zh else 'roster, ratings and schedule'} · {SITE_NAME}"
    st = view.get("standing")
    record = f"{st['wins']}-{st['losses']}" if st else ""
    desc = (f"{name} {season} 赛季球队评分 {prof.get('ovr')}{'，战绩 ' + record if record else ''}。球员阵容、球员评分、数据和赛程。" if zh else
            f"{name} {season}: team rating {prof.get('ovr')}{', record ' + record if record else ''}. Roster, player ratings, stats and schedule.")
    players = "".join(f"<li>{_link(f'/players/{p['player_id']}', player_name(p['name'], lang), lang, {'season': season})} · OVR {p['ovr']}</li>"
                      for p in view["roster"] if p.get("ovr") is not None)
    body = (f"<header><h1>{html.escape(title.split(' · ')[0])}</h1>{_nav(lang)}</header>"
            f"<main><p>{html.escape(desc)}</p><ul>{players}</ul></main>")
    return Page(200, title, desc, f"/teams/{abbr}", {"season": season} if explicit_season else {}, body=body,
                jsonld={"@type": "SportsTeam", "name": TEAMS[abbr][1] if abbr in TEAMS else abbr, "sport": "Basketball",
                        "description": desc},
                crumbs=_crumbs(lang, "/teams", "球队体系", "Team Systems", f"/teams/{abbr}", name))


def rankings(lang: str, season: str, explicit_season: bool, view: dict) -> Page:
    zh = lang == "zh"
    title = f"{'NBA 排名：东西部排名与球员评分' if zh else 'NBA rankings: standings and player ratings'} {season} · {SITE_NAME}"
    desc = (f"{season} 赛季 NBA 东部、西部球队排名和球员综合评分排名，每天更新。" if zh else
            f"NBA {season} Eastern and Western Conference standings and player rating rankings, updated daily.")
    def conf(name: str, rows: list[dict]) -> str:
        items = "".join(f"<li>{r['rank']}. {_link(f'/teams/{r['team']}', team_name(r['team'], lang), lang)} {r['wins']}-{r['losses']}</li>" for r in rows)
        return f"<h2>{name}</h2><ol>{items}</ol>"
    players = "".join(f"<li>{_link(f'/players/{p['player_id']}', p['name'], lang)} · {html.escape(team_name(p['team'], lang))} · OVR {p['ovr']}</li>"
                      for p in view["players"][:50])
    body = (f"<header><h1>{html.escape(title.split(' · ')[0])}</h1>{_nav(lang)}</header>"
            f"<main><p>{html.escape(desc)}</p>{conf('东部' if zh else 'Eastern Conference', view['east'])}"
            f"{conf('西部' if zh else 'Western Conference', view['west'])}"
            f"<h2>{'球员排名' if zh else 'Player rankings'}</h2><ol>{players}</ol></main>")
    return Page(200, title, desc, "/rankings", {"season": season} if explicit_season else {}, body=body)


def player(lang: str, season: str, explicit_season: bool, p: dict, line: dict | None = None) -> Page:
    """line: the season's box-score totals (api.player_career), for the per-game averages."""
    zh = lang == "zh"
    name, team = p["name"], team_name(p.get("team"), lang)
    rating, career = p.get("rating") or {}, p.get("career_rating") or {}
    off, de = (p.get("roles") or {}).get("offense"), (p.get("roles") or {}).get("defense")
    ovr = rating.get("ovr")
    stats = p.get("stats") or {}

    def mix_text(side: dict | None) -> str:
        if not side:
            return ""
        return ("、" if zh else ", ").join(f"{role_name(m['name'], lang)} {round(m['weight'] * 100)}%"
                                          for m in side["mix"][:3] if m["weight"] >= 0.1)

    if zh:
        title = f"{name} {season} 赛季数据、能力值与打法 · {SITE_NAME}"
        parts = [f"{name}（{team}）{season} 赛季"]
        if off:
            parts.append(f"进攻定位：{role_name(off['style'], lang)}")
        if de:
            parts.append(f"防守：{role_name(de['style'], lang)}")
        if ovr is not None:
            parts.append(f"能力值 {ovr}")
        if career.get("peak") is not None:
            parts.append(f"生涯巅峰 {round(career['peak'])}")
        powers = [pw["name"] for pw in p.get("powers") or []]
        if powers:
            parts.append("超能力：" + "、".join(powers))
        desc = "，".join(parts) + "。"
    else:
        title = f"{name} {season} stats, rating and play style · {SITE_NAME}"
        parts = [f"{name} ({team}), {season}"]
        if off:
            parts.append(f"offense: {role_name(off['style'], lang)}")
        if de:
            parts.append(f"defense: {role_name(de['style'], lang)}")
        if ovr is not None:
            parts.append(f"OVR {ovr}")
        if career.get("peak") is not None:
            parts.append(f"career peak {round(career['peak'])}")
        desc = ", ".join(parts) + "."
    if line and line.get("gp"):
        pts, reb, ast = (f"{line[k] / line['gp']:.1f}" for k in ("pts", "reb", "ast"))
        # Name and team once, then the averages, then the ratings.
        rest = ("，" if zh else ", ").join(parts[1:])
        desc = (f"{name}（{team}）{season} 赛季出场 {line['gp']} 场，场均 {pts} 分 {reb} 篮板 {ast} 助攻" + (f"；{rest}。" if rest else "。") if zh else
                f"{name} ({team}) {season}: {pts} points, {reb} rebounds and {ast} assists per game in {line['gp']} games."
                + (f" {rest[0].upper()}{rest[1:]}." if rest else ""))

    def stat(code: str, label_zh: str, label_en: str, pct: bool = False) -> str:
        v = stats.get(code)
        if v is None:
            return ""
        text = f"{v * 100:.1f}%" if pct else f"{v:.1f}"
        return f"<li>{label_zh if zh else label_en}: {text}</li>"

    body = (
        f"<header>{_nav(lang)}</header><main><h1>{html.escape(name)}</h1>"
        f"<p>{html.escape(desc)}</p>"
        + (f"<h2>{'进攻原型' if zh else 'Offensive mix'}</h2><p>{html.escape(mix_text(off))}</p>" if off else "")
        + (f"<h2>{'防守原型' if zh else 'Defensive mix'}</h2><p>{html.escape(mix_text(de))}</p>" if de else "")
        + "<ul>" + stat("pts_36", "每 36 分钟得分", "Points per 36") + stat("reb_36", "每 36 分钟篮板", "Rebounds per 36")
        + stat("ast_36", "每 36 分钟助攻", "Assists per 36") + stat("ts_pct", "真实命中率", "True shooting", True)
        + "</ul>"
        + _zones(p.get("shots"), lang) + _similar(off, lang) + "</main>"
    )
    jsonld = {"@type": "Person", "name": name, "description": desc}
    if p.get("team") in TEAMS:
        jsonld["affiliation"] = {"@type": "SportsTeam", "name": TEAMS[p["team"]][1], "sport": "Basketball"}
    return Page(200, title, desc, f"/players/{p['player_id']}", {"season": season} if explicit_season else {},
                og_type="profile", jsonld=jsonld, body=body,
                crumbs=_crumbs(lang, "/players", "球员名册", "Player Roster", f"/players/{p['player_id']}", name))


# The areas of the hot zone charts (shot_zones.py), as (Chinese, English).
ZONE_NAMES = {
    "rim": ("篮下", "at the rim"), "paint": ("油漆区", "in the paint"),
    "mid_l": ("左侧底线中投", "left baseline mid-range"), "mid_lc": ("左侧 45° 中投", "left wing mid-range"),
    "mid_c": ("正面中投", "straight-on mid-range"), "mid_rc": ("右侧 45° 中投", "right wing mid-range"),
    "mid_r": ("右侧底线中投", "right baseline mid-range"), "corner_l": ("左侧底角三分", "left corner threes"),
    "arc_lc": ("左侧 45° 三分", "left wing threes"), "arc_c": ("弧顶三分", "top of the arc threes"),
    "arc_rc": ("右侧 45° 三分", "right wing threes"), "corner_r": ("右侧底角三分", "right corner threes"),
    "ft6": ("篮下 6 英尺内", "inside 6 ft"), "ft10": ("6–10 英尺", "6–10 ft"), "two": ("10 英尺到三分线", "10 ft to the arc"),
    "three": ("三分线外", "beyond the arc"),
}


def _zones(shots: dict | None, lang: str) -> str:
    """How he shoots from the places he shoots from most, and how opponents shoot in front of him, next to the league."""
    zh = lang == "zh"

    def area(a: dict) -> str:
        name, rate, league = ZONE_NAMES[a["zone"]][0 if zh else 1], f"{a['made'] / a['att']:.1%}", f"{a['league']:.1%}"
        return (f"{name} {rate}（{a['att']} 投 {a['made']} 中，联盟平均 {league}）" if zh
                else f"{name} {rate} ({a['made']} of {a['att']}, league average {league})")

    out = ""
    for side, title in (("offense", ("各区域命中率", "Shooting by area")),
                        ("defense", ("对手在他防守下的命中率", "Opponents' shooting against his defense"))):
        most = sorted((a for a in (shots or {}).get(side, []) if a["att"] >= 10), key=lambda a: -a["att"])[:5]
        if most:
            out += f"<h2>{title[0 if zh else 1]}</h2><p>{html.escape(('；' if zh else '; ').join(map(area, most)))}</p>"
    return out


def _similar(side: dict | None, lang: str) -> str:
    if not side or not side.get("similar"):
        return ""
    links = " · ".join(_link(f"/players/{s['player_id']}", s["name"], lang) for s in side["similar"])
    return f"<h2>{'打法相近的球员' if lang == 'zh' else 'Similar players'}</h2><p>{links}</p>"


# --- prediction pages: the numbers no other site has, written so an answer engine can quote them. ---

def nickname(abbr: str, lang: str) -> str:
    """Short team name: 雷霆 / Thunder (Trail Blazers keeps both words)."""
    if lang == "zh" or abbr not in TEAMS:
        return team_name(abbr, lang)
    full = TEAMS[abbr][1]
    return "Trail Blazers" if full.endswith("Trail Blazers") else full.rsplit(" ", 1)[-1]


def _as_date(day) -> dt.date:
    return day if isinstance(day, dt.date) and not isinstance(day, dt.datetime) else dt.date.fromisoformat(str(day)[:10])


def fmt_day(day, lang: str) -> str:
    d = _as_date(day)
    return f"{d.year}年{d.month}月{d.day}日" if lang == "zh" else f"{d:%b} {d.day}, {d.year}"


def fmt_tip(ts, lang: str) -> str:
    """Tipoff in US Eastern time."""
    if not ts:
        return ""
    t = (ts if isinstance(ts, dt.datetime) else dt.datetime.fromisoformat(str(ts))).astimezone(EASTERN)
    if lang == "zh":
        return f"美东 {t:%H:%M}"
    return f"{t.hour % 12 or 12}:{t:%M} {'AM' if t.hour < 12 else 'PM'} ET"


def _iso(ts) -> str | None:
    if not ts:
        return None
    return ts.isoformat() if isinstance(ts, (dt.datetime, dt.date)) else str(ts)


def pct(x: float | None) -> str:
    return "" if x is None else f"{round(float(x) * 100)}%"


def _a_pct(x: float) -> str:
    """'a 72%' / 'an 81%'."""
    text = pct(x)
    return f"{'an' if text in ('8%', '11%', '18%') or re.fullmatch('8[0-9]%', text) else 'a'} {text}"


def _favorite(home: str, away: str, home_win: float) -> tuple[str, float]:
    return (home, home_win) if home_win >= 0.5 else (away, 1 - home_win)


def _consensus(ai: list[dict]) -> tuple[float | None, int]:
    ps = [float(a["home_win_prob"]) for a in ai if a.get("home_win_prob") is not None and not a.get("abstained")]
    return (sum(ps) / len(ps) if ps else None), len(ps)


def _majority(home: str, away: str, ai: list[dict]) -> tuple[str, int]:
    """The team most models name and how many do (the home team on a tie)."""
    votes = [a.get("winner") or _favorite(home, away, float(a["home_win_prob"]))[0] for a in ai]
    lead = home if votes.count(home) >= votes.count(away) else away
    return lead, votes.count(lead)


def _record_sentence(rec: dict, lang: str) -> str:
    n, c = rec["games"], rec["correct"]
    share = f"{c / n * 100:.1f}%" if n else ""
    if lang == "zh":
        out = f"本赛季 Hoopedia 模型预测了 {n} 场比赛，猜对 {c} 场（{share}）"
        if rec.get("home_correct") is not None:
            out += f"；每场都选主队只能猜对 {rec['home_correct']} 场，选战绩更好的球队猜对 {rec['rank_correct']} 场"
        return out + "。"
    out = f"This season Hoopedia's model has picked {c} of {n} NBA games correctly ({share})"
    if rec.get("home_correct") is not None:
        out += (f", against {rec['home_correct']} for always picking the home team"
                f" and {rec['rank_correct']} for picking the team with the better record")
    return out + "."


def _game_href(g: dict) -> str:
    if g.get("has_snapshot", True):
        return f"/predict/{g['game_id']}"
    return f"/predict/{g['away_team']}/{g['home_team']}"


def _game_line(g: dict, lang: str) -> str:
    """One schedule row (api._schedule) as a sentence that answers 'who will win'."""
    zh = lang == "zh"
    home, away = g["home_team"], g["away_team"]
    query = {} if g.get("has_snapshot", True) else {"date": str(g["game_date"])}
    label = (f"{team_name(away, lang)} @ {team_name(home, lang)}" if zh
             else f"{team_name(away, lang)} at {team_name(home, lang)}")
    parts = [_link(_game_href(g), label, lang, query)]
    tip = fmt_tip(g.get("tipoff"), lang)
    text = []
    if g.get("completed") and g.get("home_score") is not None:
        text.append(f"终场 {nickname(away, lang)} {g['away_score']}-{g['home_score']} {nickname(home, lang)}" if zh else
                    f"final: {nickname(away, lang)} {g['away_score']}, {nickname(home, lang)} {g['home_score']}")
    elif tip:
        text.append(tip)
    if g.get("home_win") is not None:
        fav, p = _favorite(home, away, float(g["home_win"]))
        text.append(f"Hoopedia 预测{nickname(fav, lang)}胜率 {pct(p)}" if zh else
                    f"Hoopedia gives the {nickname(fav, lang)} {_a_pct(p)} chance to win")
    cons, n = _consensus(g.get("ai") or [])
    if cons is not None:
        fav, p = _favorite(home, away, cons)
        text.append(f"{n} 个 AI 模型平均看好{nickname(fav, lang)}（{pct(p)}）" if zh else
                    f"{n} AI models average {nickname(fav, lang)} {pct(p)}")
    return parts[0] + html.escape(("：" if zh else ": ") + ("，" if zh else "; ").join(text)) if text else parts[0]


# Each team's home arena: the place of a game for its structured data (Google's Event results require a location).
# Games at neutral sites (the Europe games, the NBA Cup final) still show the home team's arena.
ARENAS = {
    "ATL": ("State Farm Arena", "Atlanta", "GA", "US"), "BOS": ("TD Garden", "Boston", "MA", "US"),
    "BKN": ("Barclays Center", "Brooklyn", "NY", "US"), "CHA": ("Spectrum Center", "Charlotte", "NC", "US"),
    "CHI": ("United Center", "Chicago", "IL", "US"), "CLE": ("Rocket Arena", "Cleveland", "OH", "US"),
    "DAL": ("American Airlines Center", "Dallas", "TX", "US"), "DEN": ("Ball Arena", "Denver", "CO", "US"),
    "DET": ("Little Caesars Arena", "Detroit", "MI", "US"), "GSW": ("Chase Center", "San Francisco", "CA", "US"),
    "HOU": ("Toyota Center", "Houston", "TX", "US"), "IND": ("Gainbridge Fieldhouse", "Indianapolis", "IN", "US"),
    "LAC": ("Intuit Dome", "Inglewood", "CA", "US"), "LAL": ("Crypto.com Arena", "Los Angeles", "CA", "US"),
    "MEM": ("FedExForum", "Memphis", "TN", "US"), "MIA": ("Kaseya Center", "Miami", "FL", "US"),
    "MIL": ("Fiserv Forum", "Milwaukee", "WI", "US"), "MIN": ("Target Center", "Minneapolis", "MN", "US"),
    "NOP": ("Smoothie King Center", "New Orleans", "LA", "US"), "NYK": ("Madison Square Garden", "New York", "NY", "US"),
    "OKC": ("Paycom Center", "Oklahoma City", "OK", "US"), "ORL": ("Kia Center", "Orlando", "FL", "US"),
    "PHI": ("Xfinity Mobile Arena", "Philadelphia", "PA", "US"), "PHX": ("Mortgage Matchup Center", "Phoenix", "AZ", "US"),
    "POR": ("Moda Center", "Portland", "OR", "US"), "SAC": ("Golden 1 Center", "Sacramento", "CA", "US"),
    "SAS": ("Frost Bank Center", "San Antonio", "TX", "US"), "TOR": ("Scotiabank Arena", "Toronto", "ON", "CA"),
    "UTA": ("Delta Center", "Salt Lake City", "UT", "US"), "WAS": ("Capital One Arena", "Washington", "DC", "US"),
}
GAME_LENGTH = dt.timedelta(hours=2, minutes=30)   # an NBA game's usual length, tipoff to final buzzer


def _place(team: str) -> dict | None:
    if team not in ARENAS:
        return None
    name, city, region, country = ARENAS[team]
    return {"@type": "Place", "name": name, "address": {"@type": "PostalAddress", "addressLocality": city,
                                                        "addressRegion": region, "addressCountry": country}}


def _tip_dt(ts) -> dt.datetime | None:
    """The tipoff as a datetime with its UTC offset; None when it is missing or has no time zone."""
    if isinstance(ts, str):
        try:
            ts = dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except ValueError:
            return None
    return ts if isinstance(ts, dt.datetime) and ts.tzinfo else None


def _event_ld(g: dict, base_path: str, lang: str, description: str | None = None) -> dict:
    """A game as schema.org SportsEvent, with the fields Google's Event results require (name, startDate, location)
    and those it recommends: endDate, eventStatus, performer, organizer."""
    home, away = g["home_team"], g["away_team"]
    home_team = {"@type": "SportsTeam", "name": TEAMS.get(home, (home, home))[1]}
    away_team = {"@type": "SportsTeam", "name": TEAMS.get(away, (away, away))[1]}
    tip = _tip_dt(g.get("tipoff"))
    ev = {"@type": "SportsEvent", "name": f"{away_team['name']} at {home_team['name']}",
          "sport": "Basketball",
          "startDate": tip.isoformat() if tip else str(g["game_date"]),
          "endDate": (tip + GAME_LENGTH).isoformat() if tip else str(g["game_date"]),
          "eventStatus": "https://schema.org/EventScheduled",
          "eventAttendanceMode": "https://schema.org/OfflineEventAttendanceMode",
          "url": base_path,
          "homeTeam": home_team, "awayTeam": away_team, "performer": [home_team, away_team],
          "organizer": {"@type": "Organization", "name": "NBA", "url": "https://www.nba.com"}}
    if place := _place(home):
        ev["location"] = place
    if description:
        ev["description"] = description
    return ev


def _faq(pairs: list[tuple[str, str]]) -> dict:
    return {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
        {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in pairs if a]}


def predict_index(lang: str, day, games: list[dict], record: dict | None, modified: str | None = None) -> Page:
    """/predict: today's games, each with the model's and the AI models' win probability. The title and heading are the
    words people search for ("NBA AI predictions today", "NBA AI picks"), with the date so the page reads as today's."""
    zh = lang == "zh"
    when = fmt_day(day, lang)
    if zh:
        title = f"今日 NBA AI 预测（{when}）：每场比赛的 AI 推荐 · {SITE_NAME}"
        desc = (f"{when} 共 {len(games)} 场 NBA 比赛的 AI 预测：Hoopedia 模型和 GPT、Claude、Gemini 等 AI 模型各自给出每场的胜者和胜率，"
                f"赛后按真实比分公开打分。" if games else
                f"{when} 没有 NBA 比赛。Hoopedia 每天给出每场比赛的 AI 预测：胜率、预计分差和各 AI 模型的推荐。")
    else:
        title = f"NBA AI Predictions Today ({when}): AI Picks for Every Game · {SITE_NAME}"
        desc = (f"NBA AI picks for all {len(games)} games on {when}: Hoopedia's model and AI models such as GPT, Claude and "
                f"Gemini each pick the winner and a win probability, and every pick is graded against the final score." if games else
                f"No NBA games on {when}. Every game day Hoopedia publishes NBA AI predictions: a win probability, "
                f"a predicted margin and the picks of AI models for every game.")
    lines = "".join(f"<li>{_game_line(g, lang)}</li>" for g in games)
    rec = f"<p>{html.escape(_record_sentence(record, lang))} {_link('/predict/record', '看完整战绩' if zh else 'Full record', lang)}</p>" \
        if record and record.get("games") else ""
    how = ("<p>预测怎么算：球队评分、当天能上场的轮换（含伤病）、背靠背、主场和高原主场、打法克制，"
           "每小时更新一次，开赛时锁定。AI 模型拿到同样的赛前数据，各自独立预测，看不到 Hoopedia 的预测。</p>" if zh else
           "<p>How it works: team rating, the rotation available that day (injuries included), back-to-backs, "
           "home court and altitude, and style matchups. Updated hourly and locked at tipoff. The AI models get the same "
           "pregame data and pick on their own, without seeing Hoopedia's prediction.</p>")
    board = (f"<p>{_link(AI_RANKING, '哪个 AI 预测 NBA 最准？看 AI 排行榜' if zh else 'Which AI predicts the NBA best? See the AI leaderboard', lang)}</p>")
    body = (f"<header><h1>{html.escape(title.split(' · ')[0])}</h1>{_nav(lang)}</header>"
            f"<main><p>{html.escape(desc)}</p><ul>{lines}</ul>{rec}{board}{how}</main>")
    items = {"@context": "https://schema.org", "@type": "ItemList", "name": title.split(" · ")[0],
             "itemListElement": [{"@type": "ListItem", "position": i, "item": _event_ld(g, _game_href(g), lang)}
                                 for i, g in enumerate(games, 1)]}
    return Page(200, title, desc, "/predict", body=body, modified=modified,
                jsonld={"@type": "WebPage", "name": title.split(" · ")[0], "description": desc},
                extra_jsonld=[items] if games else [],
                crumbs=[("/", "首页" if zh else "Home"), ("/predict", "比赛预测" if zh else "Predictions")])


def game(lang: str, g: dict, pred: dict, ai: dict | None, modified: str | None = None, review: dict | None = None,
         recent: dict | None = None) -> Page:
    """/predict/<game_id>: the stored prediction of one game, answer first.
    g: the live.game row (game_id, game_date, tipoff, home_team, away_team, completed, home_score, away_score);
    pred: the snapshot's prediction (predict.py); ai: api.ai_arena_game(); review: review.load(), finished games; recent: recent.load()."""
    zh = lang == "zh"
    home, away = g["home_team"], g["away_team"]
    hn, an = team_name(home, lang), team_name(away, lang)
    when = fmt_day(g["game_date"], lang)
    home_win, margin = float(pred["home_win"]), float(pred.get("margin") or 0)
    fav, p = _favorite(home, away, home_win)
    points = abs(margin)
    final = g.get("completed") and g.get("home_score") is not None
    if zh:
        title = f"{nickname(away, lang)} vs {nickname(home, lang)} 预测（{when}）：AI 推荐，{nickname(fav, lang)}胜率 {pct(p)} · {SITE_NAME}"
        answer = f"{when}{an}客场对{hn}，谁会赢？Hoopedia 模型预测{team_name(fav, lang)}获胜，胜率 {pct(p)}，预计赢 {points:.1f} 分左右。"
    else:
        # The long-tail search ("Lakers vs Celtics prediction", "... AI picks") first, then the answer.
        title = (f"{nickname(away, lang)} vs {nickname(home, lang)} Prediction, {when}: AI Picks, "
                 f"{nickname(fav, lang)} {pct(p)} to Win · {SITE_NAME}")
        answer = (f"Who will win {an} at {hn} on {when}? Hoopedia's model gives the {team_name(fav, lang)} {_a_pct(p)} "
                  f"chance to win, by about {points:.1f} points.")
    result = ""
    if final:
        winner = home if g["home_score"] > g["away_score"] else away
        right = winner == fav
        result = (f"终场：{nickname(away, lang)} {g['away_score']}-{g['home_score']} {nickname(home, lang)}，"
                  f"{team_name(winner, lang)}获胜。赛前 Hoopedia 看好{nickname(fav, lang)}（{pct(p)}），这场{'猜对了' if right else '没猜中'}。"
                  if zh else
                  f"Final: {nickname(away, lang)} {g['away_score']}, {nickname(home, lang)} {g['home_score']} "
                  f"({team_name(winner, lang)} won). Before tipoff Hoopedia had the {nickname(fav, lang)} at {pct(p)}, "
                  f"so the pick was {'right' if right else 'wrong'}.")
    desc = (result + " " + answer).strip() if final else answer

    def toward(v: float) -> str:
        team = home if v > 0 else away
        return (f"{nickname(team, lang)} +{abs(v):.1f} 分" if zh else f"+{abs(v):.1f} pts {nickname(team, lang)}")

    factors = [("主场优势", "Home court", pred.get("home_edge")), ("球队评分差", "Team rating gap", pred.get("team_rating")),
               ("当天轮换（含伤病）", "Rotation on the day (injuries)", pred.get("roster")),
               ("背靠背", "Back-to-back", pred.get("rest")), ("高原主场", "Altitude", pred.get("altitude")),
               ("打法克制", "Style matchups", pred.get("matchup"))]
    factor_items = "".join(f"<li>{zh_ if zh else en}: {html.escape(toward(float(v)))}</li>"
                           for zh_, en, v in factors if v is not None and abs(float(v)) >= 0.05)
    out = [i for i in pred.get("injuries") or [] if i.get("available") is not None and float(i["available"]) < 1]
    inj_text = ("、" if zh else ", ").join(
        f"{player_name(i['name'], lang)}（{nickname(i['team'], lang)}，{injury_status(i['status'], lang)}）" if zh else
        f"{i['name']} ({nickname(i['team'], lang)}, {injury_status(i['status'], lang)})" for i in out)
    if inj_text:
        filed = [t for t in (away, home) if (pred.get("injury_report") or {}).get(t)]
        inj_text += "。" if zh else "."
        if filed:
            both = len(filed) == 2
            inj_text += (f"来源：NBA 官方伤病报告{'' if both else f'（{nickname(filed[0], lang)}），另一队为 ESPN 名单'}。" if zh else
                         f" Source: the NBA's official injury report{'' if both else f' for the {nickname(filed[0], lang)}, ESPN for the other team'}.")
    key = pred.get("key_players") or {}

    def players(team: str) -> str:
        rows = key.get(team) or []
        return ", ".join(_link(f"/players/{r['player_id']}", r["name"], lang) + html.escape(f" {r['ovr']}") for r in rows[:4])

    ai_html, ai_answer = "", ""
    picks = [a for a in (ai or {}).get("picks") or [] if not a.get("abstained") and a.get("home_win_prob") is not None]
    if picks:
        cons, n = _consensus(picks)
        cfav, cp = _favorite(home, away, cons)
        lead, votes = _majority(home, away, picks)
        ai_answer = (f"{n} 个 AI 语言模型里有 {votes} 个押{nickname(lead, lang)}，平均预测是{team_name(cfav, lang)}胜率 {pct(cp)}。" if zh else
                     f"{votes} of {n} AI language models pick the {nickname(lead, lang)}. "
                     f"Their average gives the {team_name(cfav, lang)} {pct(cp)}.")
        rows = []
        for a in picks:
            af, ap = _favorite(home, away, float(a["home_win_prob"]))
            reason = (a.get("reason") or "").strip()
            reason = (reason[:240] + "…") if len(reason) > 240 else reason
            rows.append(f"<li>{html.escape(a.get('name') or a.get('model', ''))}: {html.escape(nickname(af, lang))} {pct(ap)}"
                        + (f" — {html.escape(reason)}" if reason else "") + "</li>")
        ai_html = f"<h2>{'AI 模型怎么看' if zh else 'What AI models predict'}</h2><p>{html.escape(ai_answer)}</p><ul>{''.join(rows)}</ul>"

    if ai_answer and not final:
        desc = answer + ("" if zh else " ") + ai_answer   # the AI picks, the other half of what the title promises
    if ai_answer and final:
        ok = cfav == winner
        ai_answer += f"AI 合议{'猜对了' if ok else '没猜中'}。" if zh else f" The AI consensus was {'right' if ok else 'wrong'}."
    why_html, why = "", ((review or {}).get("why") or {}).get(lang) or []
    if why:
        why_q = (f"为什么{'猜对' if right else '猜错'}了" if zh else f"Why the pick was {'right' if right else 'wrong'}")
        scorers = "".join(
            f"<p>{html.escape(team_name(t, lang))}: " + ", ".join(
                _link(f"/players/{r['player_id']}", player_name(r["name"], lang), lang)
                + html.escape(f" {r['pts']} {'分' if zh else 'pts'}") for r in rows) + "</p>"
            for t, rows in review["scorers"].items())
        why_html = (f"<h2>{why_q}</h2><ul>{''.join(f'<li>{html.escape(s)}</li>' for s in why)}</ul>"
                    f"<h2>{'得分最高的球员' if zh else 'Top scorers'}</h2>{scorers}")

    form_html, form_text = "", _recent_text(recent, lang) if recent else []
    if form_text:
        form_html = (f"<h2>{'近期状态' if zh else 'Recent form'}</h2><ul>"
                     + "".join(f"<li>{html.escape(s)}</li>" for s in form_text) + "</ul>")

    updated = (f"<p>{'预测更新于' if zh else 'Prediction updated'} {html.escape(_stamp(modified, lang))}"
               f"{'（开赛时锁定）' if zh else ' (locked at tipoff)'}</p>") if modified else ""
    body = (f"<header>{_nav(lang)}</header><main><h1>{html.escape(title.split(' · ')[0])}</h1>"
            + (f"<p><strong>{html.escape(result)}</strong></p>" if result else "")
            + f"<p>{html.escape(answer)}</p>"
            + (f"<p>{html.escape(fmt_tip(g.get('tipoff'), lang))}</p>" if g.get("tipoff") and not final else "")
            + (f"<p>{html.escape(ai_answer)}</p>" if ai_answer else "") + why_html
            + (f"<h2>{'影响预测的因素' if zh else 'What drives the prediction'}</h2><ul>{factor_items}</ul>" if factor_items else "")
            + (f"<h2>{'伤病' if zh else 'Injuries'}</h2><p>{html.escape(inj_text)}</p>" if inj_text else "")
            + (f"<h2>{'关键球员' if zh else 'Key players'}</h2><p>{html.escape(an)}: {players(away)}</p>"
               f"<p>{html.escape(hn)}: {players(home)}</p>" if key else "")
            + form_html + ai_html + updated
            + f"<p>{_link('/predict', '今天的全部预测' if zh else 'All of today’s predictions', lang)} · "
              f"{_link('/predict/record', '预测战绩' if zh else 'Prediction record', lang)}</p></main>")
    q_win = (f"{when}{an}对{hn}谁会赢？" if zh else f"Who will win {an} vs {hn} on {when}?")
    faq = [(q_win, (result + " " if result else "") + answer)]
    if inj_text:
        faq.append(((f"{an}对{hn}有哪些伤病？" if zh else f"Who is injured for {an} vs {hn}?"),
                    (f"开赛前的伤病名单：{inj_text}" if zh else f"Injury report before the game: {inj_text}")))
    if ai_answer:
        faq.append(((f"AI 模型怎么预测{an}对{hn}？" if zh else f"What do AI models predict for {an} vs {hn}?"), ai_answer))
    if form_text:
        faq.append(((f"{an}和{hn}最近状态怎么样？" if zh else f"How have {an} and {hn} played recently?"), (" " if not zh else "").join(form_text)))
    if why:
        faq.append(((f"Hoopedia 这场{why_q}？" if zh else f"Why was Hoopedia's pick {'right' if right else 'wrong'}?"), (" " if not zh else "").join(why)))
    path = f"/predict/{g['game_id']}"
    return Page(200, title, desc, path, body=body, modified=modified,
                jsonld=_event_ld(g, path, lang, desc), extra_jsonld=[_faq(faq)],
                crumbs=[("/", "首页" if zh else "Home"), ("/predict", "比赛预测" if zh else "Predictions"),
                        (path, title.split(" · ")[0])])


def _recent_text(r: dict, lang: str) -> list[str]:
    """Last results, season meetings and key players' recent averages (recent.py), one sentence each."""
    zh, out = lang == "zh", []
    for team, games in r["results"].items():
        if games:
            wins = sum(g["won"] for g in games)
            each = [f"{'胜' if g['won'] else '负'}{nickname(g['opp'], lang)} {g['score']}-{g['opp_score']}" if zh else
                    f"{'beat' if g['won'] else 'lost to'} the {nickname(g['opp'], lang)} {g['score']}-{g['opp_score']}" for g in games]
            out.append(f"{nickname(team, lang)}最近 {len(games)} 场 {wins} 胜 {len(games) - wins} 负：{'、'.join(each)}。" if zh else
                       f"The {nickname(team, lang)} are {wins}-{len(games) - wins} in their last {len(games)}: {', '.join(each)}.")
    met, a, h = r["head_to_head"], r["away"], r["home"]
    if met["games"]:
        out.append(f"两队本季交手 {len(met['games'])} 次：{nickname(a, lang)} {met['wins'][a]} 胜，{nickname(h, lang)} {met['wins'][h]} 胜。" if zh else
                   f"Season series: {nickname(a, lang)} {met['wins'][a]}, {nickname(h, lang)} {met['wins'][h]}.")
    elif out:
        out.append("两队本季还没有交手。" if zh else "The teams have not met this season.")
    for p in r["players"]:
        n = player_name(p["name"], lang)
        out.append(f"{n}最近 {p['games']} 场场均 {p['pts']} 分 {p['reb']} 篮板 {p['ast']} 助攻，出场 {p['min']} 分钟。" if zh else
                   f"{n} averages {p['pts']} points, {p['reb']} rebounds and {p['ast']} assists in {p['min']} minutes over the last {p['games']} games played.")
    return out


def _stamp(ts, lang: str) -> str:
    t = (ts if isinstance(ts, dt.datetime) else dt.datetime.fromisoformat(str(ts))).astimezone(EASTERN)
    return f"{fmt_day(t.date(), lang)} {fmt_tip(t, lang)}"


def _leaderboard(lang: str, arena: dict | None, period: str = "season") -> dict | None:
    """One board of the AI arena (api.ai_arena_board): the ranked rows, the sentence naming the leader, the ranking rule
    and the models short of games. None when there is no such board."""
    zh = lang == "zh"
    board = ((arena or {}).get("boards") or {}).get(period)
    if not board:
        return None
    names = {m["id"]: m["name"] for m in arena.get("models") or []} | {
        "hoopedia": "Hoopedia", "consensus": "AI 合议" if zh else "AI consensus"}
    ranking = board["ranking"]
    ranked = [(i, names.get(i, i), ranking["lines"][i]) for i in ranking["order"]]
    few = [(m["id"], m["name"], board["models"][m["id"]]["games"]) for m in arena.get("models") or []
           if m["id"] not in ranking["lines"] and m["id"] in board["models"]]
    low, n_games = ranking["min_games"], ranking["games"]
    rule = (("按命中率排名，相同时 Brier 分数低的在前。" + (f"上榜的都用同一批 {n_games} 场比赛来比" if ranking["shared"] else
             "共同预测过的比赛还不够，暂时各按自己预测过的场次计算") + f"，至少预测过 {low} 场才上榜。") if zh else
            ("Ranked by hit rate; ties go to the lower Brier score. " + (f"Everyone ranked is compared on the same {n_games} games" if ranking["shared"] else
             "There are too few shared games yet, so each is scored on its own games") + f"; at least {low} games to be ranked."))
    leader = ""
    if ranked:
        _, top_name, top = ranked[0]
        when = "本赛季" if period == "season" else "最近 7 天"
        when_en = "this season" if period == "season" else "over the last 7 days"
        leader = (f"{when} AI 预测擂台命中率最高的是 {top_name}：{pct(top['hit_rate'])}，猜对 {top['correct']}/{top['games']}。" if zh else
                  f"Best hit rate in the AI prediction arena {when_en}: {top_name}, {pct(top['hit_rate'])}, with "
                  f"{top['correct']} of {top['games']} picks right.")
        best = next((i for i in ranking["order"] if i not in ("hoopedia", "consensus")), None)
        if best and best != ranking["order"][0]:
            score = pct(ranking["lines"][best]["hit_rate"])
            leader += f"语言模型里最好的是 {names[best]}（{score}）。" if zh else f" Best language model: {names[best]} ({score})."
    return {"ranked": ranked, "few": few, "rule": rule, "leader": leader, "ranking": ranking, "names": names}


def _board_table(lang: str, lb: dict, makers: bool = False) -> str:
    """The ranked rows as a table, with the two simple baselines after them."""
    zh = lang == "zh"
    ranking = lb["ranking"]
    rows = [(i, n, l) for i, n, l in lb["ranked"]] + [
        (None, n, l) for n, l in (("每场选主队" if zh else "Always the home team", ranking["home"]),
                                  ("选战绩更好的队" if zh else "Better record", ranking["standings"])) if lb["ranked"] and l["games"]]

    def maker(i: str | None) -> str:
        if i == "hoopedia":
            return "Hoopedia 自己的模型" if zh else "Hoopedia's own model"
        if i == "consensus":
            return "全部 AI 的平均" if zh else "Average of all AI models"
        prof = ai_models.PROFILES.get(i or "")
        return prof["maker"][lang] if prof else ("基准" if zh and i is None else "Baseline" if i is None else "")

    trs = []
    for place, (i, n, l) in enumerate(rows, 1):
        page = ai_models.path(i) if i and i not in ("hoopedia", "consensus") else None
        name = _link(page, n, lang) if page else html.escape(n)
        rank_cell = f"<td>{place}</td>" if i is not None else "<td></td>"
        trs.append(f"<tr>{rank_cell}<td>{name}</td>" + (f"<td>{html.escape(maker(i))}</td>" if makers else "")
                   + f"<td>{pct(l['hit_rate'])}</td><td>{l['correct']}/{l['games']}</td>"
                   f"<td>{'' if l.get('brier') is None else l['brier']}</td></tr>")
    head = (f"<tr><th>#</th><th>{'预测者' if zh else 'Predictor'}</th>" + (f"<th>{'开发者' if zh else 'Made by'}</th>" if makers else "")
            + f"<th>{'命中率' if zh else 'Hit rate'}</th><th>{'猜对' if zh else 'Correct'}</th><th>Brier</th></tr>")
    few = (f"<p>{'场数不足' if zh else 'Not enough games'}: "
           f"{html.escape(', '.join(f'{n} ({g})' for _, n, g in lb['few']))}</p>" if lb["few"] else "")
    return f"<table>{head}{''.join(trs)}</table>{few}"


ARENA_HOW = {
    "zh": "每个比赛日，{n} 个 AI 语言模型（GPT、Claude、Gemini、DeepSeek、Qwen、Grok 等）拿到同样的赛前数据：战绩、近况、"
          "主客场、背靠背、伤病名单和打法对位，各自预测每场比赛的胜者和胜率，看不到 Hoopedia 的预测，也看不到彼此的答案。"
          "开赛即锁定，赛后按真实比分打分。模型自己没给出有效答案算弃权，弃权算错；接口故障导致的缺席不计分。",
    "en": "Every game day, {n} AI language models (GPT, Claude, Gemini, DeepSeek, Qwen, Grok and others) get "
          "the same pregame data: records, recent form, home and road splits, back-to-backs, the injury report and style "
          "matchups. Each picks the winner and a win probability for every game without seeing Hoopedia's prediction or "
          "each other's answers. Picks lock at tipoff and are graded against the final score. A model that fails to give "
          "a valid answer has abstained, which counts as a miss; a pick lost to an outage of the model's service is not scored.",
}


def ai_ranking(lang: str, arena: dict | None, modified: str | None = None) -> Page:
    """/ai-ranking: which AI predicts NBA games best, the AI arena's leaderboard written so an answer engine can quote it."""
    zh = lang == "zh"
    title = (f"哪个 AI 预测 NBA 最准？NBA AI 预测排行榜 · {SITE_NAME}" if zh else
             f"Which AI Predicts the NBA Best? NBA AI Prediction Leaderboard · {SITE_NAME}")
    season, week = _leaderboard(lang, arena, "season"), _leaderboard(lang, arena, "last7")
    models = (arena or {}).get("models") or []
    leader = season["leader"] if season else ""
    if not leader:
        leader = "还没有完赛的 AI 预测。" if zh else "No graded AI predictions yet."
    intro = (f"Hoopedia 的 AI 预测擂台让 {len(models)} 个 AI 模型预测同样的 NBA 比赛，猜对猜错都公开。" if zh else
             f"Hoopedia's AI prediction arena has {len(models)} AI models pick the same NBA games and grades every pick in public.")
    desc = leader + ("" if zh else " ") + intro
    how = ARENA_HOW[lang].format(n=len(models) or len(ai_models.ai_arena.MODELS))
    sections = []
    if season and season["ranked"]:
        sections.append(f"<h2>{'本赛季 AI 排行榜' if zh else 'AI leaderboard this season'}</h2>"
                        f"<p>{html.escape(season['rule'])}</p>{_board_table(lang, season, makers=True)}")
    if week and week["ranked"]:
        sections.append(f"<h2>{'最近 7 天' if zh else 'Last 7 days'}</h2><p>{html.escape(week['leader'])}</p>"
                        f"{_board_table(lang, week)}")
    explain = (f"<h2>{'AI 擂台怎么比' if zh else 'How the AI arena works'}</h2><p>{html.escape(how)}</p>"
               f"<p>{html.escape('命中率：押对胜者的比例。Brier 分数：预测胜率和实际结果的平方差的平均，越低越好，每场都猜 50% 是 0.25，所以它也奖励把握大小说得准。' if zh else 'Hit rate: the share of games where the model named the winner. Brier score: the average squared gap between the win probability and the result; lower is better, and always saying 50% scores 0.25, so it also rewards being right about how sure to be.')}</p>")
    links = " · ".join(_link(ai_models.path(m["id"]), m["name"], lang) for m in models if ai_models.path(m["id"]))
    body = (f"<header><h1>{html.escape(title.split(' · ')[0])}</h1>{_nav(lang)}</header>"
            f"<main><p><strong>{html.escape(leader)}</strong></p><p>{html.escape(intro)}</p>"
            + (f"<p>{'数据更新于' if zh else 'Updated'} {html.escape(_stamp(modified, lang))}</p>" if modified else "")
            + "".join(sections) + explain
            + (f"<h2>{'每个 AI 模型的战绩' if zh else 'Every AI model’s record'}</h2><p>{links}</p>" if links else "")
            + f"<p>{_link('/predict', '今日 NBA AI 预测' if zh else 'Today’s NBA AI predictions', lang)} · "
              f"{_link('/predict/record', 'Hoopedia 预测战绩' if zh else 'Hoopedia prediction record', lang)}</p></main>")
    faq = [(("哪个 AI 预测 NBA 比赛最准？" if zh else "Which AI predicts NBA games best?"), leader),
           (("AI 模型是怎么排名的？" if zh else "How are the AI models ranked?"), season["rule"] if season else ""),
           (("AI 预测擂台怎么比？" if zh else "How does the AI prediction arena work?"), how)]
    if season and "hoopedia" in season["ranking"]["lines"]:
        h = season["ranking"]["lines"]["hoopedia"]
        place = season["ranking"]["order"].index("hoopedia") + 1
        faq.append((("Hoopedia 自己的模型比 AI 准吗？" if zh else "Does Hoopedia's own model beat the AI models?"),
                    (f"同样的比赛上，Hoopedia 模型命中率 {pct(h['hit_rate'])}（{h['correct']}/{h['games']}），"
                     f"在 {len(season['ranked'])} 个上榜的预测者里排第 {place}。" if zh else
                     f"On the same games Hoopedia's model has a {pct(h['hit_rate'])} hit rate ({h['correct']} of {h['games']}), "
                     f"number {place} of {len(season['ranked'])} ranked predictors.")))
    items = {"@context": "https://schema.org", "@type": "ItemList", "name": title.split(" · ")[0],
             "itemListOrder": "https://schema.org/ItemListOrderDescending",
             "itemListElement": [{"@type": "ListItem", "position": place, "name": name,
                                  **({"url": ai_models.path(i)} if ai_models.path(i) else {})}
                                 for place, (i, name, _) in enumerate(season["ranked"] if season else [], 1)]}
    return Page(200, title, desc, AI_RANKING, body=body, modified=modified,
                jsonld={"@type": "WebPage", "name": title.split(" · ")[0], "description": desc},
                extra_jsonld=[_faq(faq)] + ([items] if season and season["ranked"] else []),
                crumbs=[("/", "首页" if zh else "Home"), ("/predict", "比赛预测" if zh else "Predictions"),
                        (AI_RANKING, "AI 排行榜" if zh else "AI leaderboard")])


def record_page(lang: str, rec: dict, arena: dict | None, modified: str | None = None) -> Page:
    """/predict/record: how Hoopedia's own model has done, the numbers an answer engine would cite. The AI models'
    leaderboard has its own page (ai_ranking); this one names the leader and links there."""
    zh = lang == "zh"
    alls, last7 = rec["all"], rec["last7"]
    title = (f"Hoopedia NBA 预测战绩：命中率、校准和每场结果 · {SITE_NAME}" if zh else
             f"NBA Prediction Record: How Accurate Is Hoopedia? · {SITE_NAME}")
    answer = _record_sentence(alls, lang) if alls["games"] else ("还没有完赛的预测。" if zh else "No graded predictions yet.")
    if last7["games"]:
        answer += (f" 最近 7 天猜对 {last7['correct']}/{last7['games']}。" if zh else
                   f" Last 7 days: {last7['correct']} of {last7['games']}.")
    if alls.get("brier") is not None:
        answer += (f" Brier 分数 {alls['brier']}（越低越好，乱猜是 0.25）。" if zh else
                   f" Brier score {alls['brier']} (lower is better; a coin flip scores 0.25).")
    cal = "".join(
        f"<tr><td>{pct(b['lo'])}–{pct(b['hi'])}</td><td>{b['games']}</td><td>{pct(b['predicted'])}</td><td>{pct(b['actual'])}</td></tr>"
        for b in rec.get("calibration") or [] if b["games"])
    cal_html = (f"<h2>{'校准：说 70% 的比赛真赢了七成吗' if zh else 'Calibration: do 70% picks win 70% of the time?'}</h2>"
                f"<table><tr><th>{'预测胜率' if zh else 'Predicted'}</th><th>{'场数' if zh else 'Games'}</th>"
                f"<th>{'平均预测' if zh else 'Average pick'}</th><th>{'实际命中' if zh else 'Actual'}</th></tr>{cal}</table>") if cal else ""
    lb = _leaderboard(lang, arena, "season")
    leader = lb["leader"] if lb else ""
    board_html = (f"<h2>{'AI 模型对比' if zh else 'Against the AI models'}</h2><p>{html.escape(leader)} "
                  f"{_link(AI_RANKING, '完整 AI 排行榜' if zh else 'Full AI leaderboard', lang)}</p>") if leader else ""
    recent = []
    for g in (rec.get("games") or [])[:30]:
        recent.append(
            f"<li>{html.escape(fmt_day(g['game_date'], lang))} "
            + _link(f"/predict/{g['game_id']}", f"{nickname(g['away'], lang)} {g['away_score']} @ {nickname(g['home'], lang)} {g['home_score']}", lang)
            + html.escape(f" · {'预测' if zh else 'pick'} {nickname(g['pick'], lang)} {pct(g['pick_win'])} · "
                          + (("✓ 猜对" if zh else "✓ right") if g["correct"] else ("✗ 没猜中" if zh else "✗ wrong")))
            + "</li>")
    recent_html = f"<h2>{'最近的比赛' if zh else 'Recent games'}</h2><ul>{''.join(recent)}</ul>" if recent else ""
    desc = answer
    body = (f"<header><h1>{html.escape(title.split(' · ')[0])}</h1>{_nav(lang)}</header>"
            f"<main><p><strong>{html.escape(answer)}</strong></p>"
            + (f"<p>{'数据更新于' if zh else 'Updated'} {html.escape(_stamp(modified, lang))}</p>" if modified else "")
            + cal_html + board_html + recent_html
            + f"<p>{html.escape('每场比赛记的是开赛前最后一次（每小时一次）预测，开赛即锁定，不会事后修改。' if zh else 'Each game is graded on the last hourly prediction before tipoff, locked when the game starts and never changed afterwards.')}</p>"
            + "</main>")
    faq = [(("Hoopedia 的 NBA 预测准吗？" if zh else "How accurate are Hoopedia's NBA predictions?"), answer)]
    dataset = {"@type": "Dataset", "name": title.split(" · ")[0], "description": desc,
               "creator": {"@type": "Organization", "name": SITE_NAME}, "isAccessibleForFree": True,
               "variableMeasured": ["games predicted", "correct picks", "hit rate", "Brier score"],
               "temporalCoverage": str(rec["games"][-1]["game_date"]) + "/" + str(rec["games"][0]["game_date"])
               if rec.get("games") else None}
    return Page(200, title, desc, "/predict/record", body=body, modified=modified,
                jsonld={k: v for k, v in dataset.items() if v is not None}, extra_jsonld=[_faq(faq)],
                crumbs=[("/", "首页" if zh else "Home"), ("/predict", "比赛预测" if zh else "Predictions"),
                        ("/predict/record", "预测战绩" if zh else "Prediction record")])


def money(x: float) -> str:
    """Dollars; under ten cents, two significant digits: a prediction can cost a twentieth of a cent."""
    if x >= 0.1:
        return f"${x:.2f}"
    return f"${float(f'{x:.2g}'):.6f}".rstrip("0") if x > 0 else "$0"


def model_page(lang: str, d: dict) -> Page:
    """/ai/<slug>: one AI model's record, cost and past picks (ai_models.build)."""
    zh = lang == "zh"
    m, line, cost, seen = d["model"], d["line"], d["cost"], d["review"]
    name, maker = m["name"], m["maker"][lang]
    title = (f"{name} 预测 NBA 准吗？战绩、花费和每场回顾 · {SITE_NAME}" if zh else
             f"{name} NBA predictions: record, cost and every pick · {SITE_NAME}")
    if line["games"]:
        answer = (f"{name} 本赛季在 Hoopedia 的 AI 擂台预测了 {line['games']} 场 NBA 比赛，猜对 {line['correct']} 场，命中率 {pct(line['hit_rate'])}。" if zh else
                  f"{name} has picked {line['correct']} of {line['games']} NBA games right ({pct(line['hit_rate'])}) in Hoopedia's AI prediction arena this season.")
    else:
        answer = f"{name} 还没有完赛的预测。" if zh else f"{name} has no graded NBA predictions yet."
    rank = ""
    if d["place"]:
        l = d["ranked_line"]
        base = ((f"大家都预测过的 {l['games']} 场" if zh else f"the {l['games']} games every ranked model has picked") if d["shared"] else
                ("各自预测过的场次" if zh else "each model's own games"))
        rank = (f"按{base}比，它在 {d['ranked']} 个 AI 模型里排第 {d['place']}（{l['correct']}/{l['games']}）。" if zh else
                f"On {base}, it ranks {d['place']} of {d['ranked']} AI models ({l['correct']} of {l['games']} right).")
    spend = ""
    if cost and cost["each"]:
        spend = (f"平均每次预测花费 {money(cost['each'])}，在 {cost['priced']} 个模型里第 {cost['place']} 便宜。" if zh else
                 f"One prediction costs {money(cost['each'])} on average, number {cost['place']} of {cost['priced']} from the cheapest.")
    facts = [f"{'开发者' if zh else 'Made by'}: {maker}", f"{'发布' if zh else 'Released'}: {m['released']}"]
    if m["open_weights"] is not None:
        facts.append(("开放权重" if m["open_weights"] else "不开放权重") if zh else ("Open weights" if m["open_weights"] else "Closed weights"))

    def call(c: dict) -> str:
        return (_link(f"/predict/{c['game_id']}", f"{nickname(c['away'], lang)} {c['away_score']} @ {nickname(c['home'], lang)} {c['home_score']}", lang)
                + html.escape(f" ({fmt_day(c['game_date'], lang)}) · {'预测' if zh else 'pick'} {nickname(c['pick'], lang)} {pct(c['prob'])}"
                              if c["pick"] else f" ({fmt_day(c['game_date'], lang)}) · {'弃权' if zh else 'no pick'}"))

    looks = []
    for key, label in (("best", "最漂亮的一次" if zh else "Best call"), ("worst", "最惨的一次" if zh else "Worst miss")):
        if c := seen[key]:
            looks.append(f"<h3>{label}</h3><p>{call(c)} · "
                         + html.escape(f"{c['n']} 个模型里 {c['right_n']} 个猜对" if zh else f"{c['right_n']} of {c['n']} models got it right")
                         + (f"</p><blockquote lang=\"en\">{html.escape(c['reason'])}</blockquote>" if c.get("reason") else "</p>"))
    up = "".join(f"<li>{_link('/predict/' + g['game_id'], nickname(g['away'], lang) + ' @ ' + nickname(g['home'], lang), lang)} "
                 + html.escape(f"({fmt_day(g['game_date'], lang)}) · {nickname(g['pick'], lang)} {pct(g['prob'])}") + "</li>" for g in d["upcoming"])
    past = "".join(f"<li>{call(c)}{'' if not c['pick'] else ' ✓' if c['pick'] == c['winner'] else ' ✗'}</li>" for c in d["games"][:40])
    others = " · ".join(_link(ai_models.path(x["id"]), x["name"], lang) for x in d["field"] if x["id"] != m["id"])
    h2 = lambda a, b: f"<h2>{a if zh else b}</h2>"
    body = (f"<header><h1>{html.escape(name)}</h1>{_nav(lang)}</header><main><p><strong>{html.escape(answer)}</strong> {html.escape(rank)}</p>"
            f"<p>{html.escape(m['about'][lang])} {html.escape(' · '.join(facts))}</p>"
            + (h2("花费", "Cost") + f"<p>{html.escape(spend)}</p>" if spend else "")
            + (h2("回顾", "Looking back") + "".join(looks) if looks else "")
            + (h2("接下来的预测", "Upcoming picks") + f"<ul>{up}</ul>" if up else "")
            + (h2("每场预测", "Every pick") + f"<ul>{past}</ul>" if past else "")
            + h2("其他 AI 模型", "Other AI models") + f"<p>{others}</p><p>{_link(AI_RANKING, '完整 AI 排行榜' if zh else 'Full AI leaderboard', lang)}</p></main>")
    faq = [(f"{name} 预测 NBA 比赛准吗？" if zh else f"How accurate is {name} at predicting NBA games?", (answer + ("" if zh else " ") + rank).strip())]
    if spend:
        faq.append((f"让 {name} 预测一场 NBA 比赛要花多少钱？" if zh else f"How much does it cost to have {name} predict an NBA game?", spend))
    return Page(200, title, " ".join(x for x in (answer, rank, spend) if x) if not zh else answer + rank + spend, f"/ai/{m['slug']}", body=body,
                jsonld={"@type": "WebPage", "name": title.split(" · ")[0], "description": answer,
                        "about": {"@type": "SoftwareApplication", "name": name, "applicationCategory": "Large language model",
                                  "creator": {"@type": "Organization", "name": m["maker"]["en"]}}},
                extra_jsonld=[_faq(faq)],
                crumbs=[("/", "首页" if zh else "Home"), ("/predict", "比赛预测" if zh else "Predictions"),
                        (AI_RANKING, "AI 排行榜" if zh else "AI leaderboard"), (f"/ai/{m['slug']}", name)])


def privacy_page(lang: str) -> Page:
    """The privacy policy (privacy.py), the same text the app shows."""
    d = privacy.policy(lang)
    title = f"{d['title']} · {SITE_NAME}"
    body = f"<header>{_nav(lang)}</header><article>{privacy.body_html(lang)}</article>"
    return Page(200, title, d["description"], "/privacy", body=body, modified=d["effective_date"],
                jsonld={"@type": "WebPage", "name": d["title"], "description": d["description"],
                        "url": "/privacy", "publisher": ORGANIZATION},
                crumbs=[("/", "首页" if lang == "zh" else "Home"), ("/privacy", d["title"])])


def coming_soon(lang: str, path: str, title_zh: str, title_en: str) -> Page:
    title = f"{title_zh if lang == 'zh' else title_en} · {SITE_NAME}"
    return Page(200, title, SITE_DESC[lang], path, index=False,
                body=f"<header><h1>{html.escape(title)}</h1>{_nav(lang)}</header>")


def not_found(lang: str, path: str) -> Page:
    title = f"{'走错片场了' if lang == 'zh' else 'Page not found'} · {SITE_NAME}"
    return Page(404, title, SITE_DESC[lang], path, index=False,
                body=f"<header><h1>{html.escape(title)}</h1>{_nav(lang)}</header>")


# AI crawlers and answer engines. They are allowed by "*" too; naming them says so on purpose, and a crawler that
# finds its own group reads only that group, so each repeats the /api/ rule.
RENDERERS = ("Googlebot", "Google-InspectionTool", "Bingbot", "Applebot", "YandexBot")
AI_BOTS = ("GPTBot", "OAI-SearchBot", "ChatGPT-User", "ClaudeBot", "Claude-SearchBot", "Claude-User", "PerplexityBot",
           "Perplexity-User", "Google-Extended", "Applebot-Extended", "Amazonbot", "meta-externalagent", "DuckAssistBot",
           "MistralAI-User", "CCBot")


def robots(base: str) -> str:
    bots = "".join(f"User-agent: {b}\n" for b in AI_BOTS)
    renderers = "".join(f"User-agent: {b}\n" for b in RENDERERS)
    return (f"User-agent: *\nDisallow: /api/\nAllow: /\n\n"
            "# These search engines run the page's scripts, which load the page's content from /api/. Closed to them,\n"
            "# they would index an error message instead of the page.\n"
            f"{renderers}Allow: /\n\n"
            f"# AI search and answer engines are welcome to read and cite Hoopedia.\n{bots}Disallow: /api/\nAllow: /\n\n"
            f"Sitemap: {base}/sitemap_index.xml\n")


def llms_txt(base: str, record: dict | None = None) -> str:
    """/llms.txt (llmstxt.org): what the site is and which pages answer which questions."""
    rec = f"\n{_record_sentence(record, 'en')}\n" if record and record.get("games") else ""
    return f"""# Hoopedia

> Hoopedia is an NBA analytics site. It breaks every NBA player's game into offensive and defensive archetypes from
> play-by-play and tracking data, rates players and teams, and predicts every NBA game with a win probability and a
> predicted margin. It also runs an AI prediction arena where AI language models pick the same games and are graded.
{rec}
Predictions are made by Hoopedia's own model (team rating, the rotation available on game day by the NBA's official injury
report, back-to-backs, home court and altitude, style matchups). They update hourly and are locked at tipoff, so the record is
graded on what was published before each game. Pages are in English; add ?lang=zh to any URL for Chinese.

## Predictions

- [Today's NBA predictions]({base}/predict): win probability and predicted margin for every game today, with the AI models' picks
- [Which AI predicts the NBA best? NBA AI prediction leaderboard]({base}/ai-ranking): the AI arena's leaderboard this season and over the last 7 days, ranked by hit rate on the games every ranked model has picked, with Brier scores, who made each model and the rules
- [NBA prediction record]({base}/predict/record): how many games Hoopedia's own model has picked right this season, calibration and every graded game
- AI model pages ({base}/ai/<model name>, e.g. {base}/ai/glm-5-3): one AI model's NBA record this season, what each of its predictions costs, its best and worst calls and every pick
- Game pages ({base}/predict/<game id>): one game's prediction, the factors behind it, injuries, both teams' last five results, the season series, key players' recent box scores and every AI model's pick and reason

## Players and teams

- [Player roster]({base}/players): every NBA player this season with archetypes, ratings and per-36 stats
- Player pages ({base}/players/<NBA player id>): a player's archetype mix, superpowers, ratings, career peak and similar players
- [Team systems]({base}/teams): each team's offensive system and team ratings
- Team pages ({base}/teams/<abbreviation>, e.g. {base}/teams/OKC): roster, ratings and schedule
- [Rankings]({base}/rankings): conference standings and player rating rankings
- [Role Lab]({base}/roles): the 7 offensive and 4 defensive archetypes and who comes closest to each

## Tactics

- [Tactics Lab]({base}/tactics): ten offenses and ten defenses explained, with a page each ({base}/tactics/horns, {base}/tactics/2-3-zone): how it runs, variants, what all five positions do and need, and the NBA players who fit
- [Which defense beats which offense]({base}/tactics/counters): who has the edge, and why, in each of the 100 matchups (basketball judgment, not game data)

## Optional

- [Sitemap]({base}/sitemap_index.xml)
- [Chinese home page]({base}/?lang=zh)
"""


# The sitemap's parts, each its own small file under /sitemaps/, listed by the index at /sitemap.xml.
SITEMAP_PARTS = ("pages", "players", "games")


def sitemap_index(base: str, parts: list[tuple[str, str | None]]) -> str:
    """A sitemap index (sitemaps.org) listing (path, lastmod) child sitemaps."""
    e = html.escape
    items = "".join(f"<sitemap><loc>{e(base + path)}</loc>{f'<lastmod>{e(mod)}</lastmod>' if mod else ''}</sitemap>\n"
                    for path, mod in parts)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + items + "</sitemapindex>\n")


def sitemap(base: str, paths: list[tuple]) -> str:
    """Every indexable page in both languages, each listing its alternates. An entry is (path, query) or
    (path, query, lastmod as an ISO date or time)."""
    e = html.escape
    urls = []
    for path, query, *rest in paths:
        mod = f"<lastmod>{e(str(rest[0]))}</lastmod>" if rest and rest[0] else ""
        alts = "".join(f'<xhtml:link rel="alternate" hreflang="{HTML_LANG[l]}" href="{e(page_url(base, path, query, l))}"/>'
                       for l in LANGS)
        alts += f'<xhtml:link rel="alternate" hreflang="x-default" href="{e(page_url(base, path, query, "en"))}"/>'
        urls += [f"<url><loc>{e(page_url(base, path, query, l))}</loc>{mod}{alts}</url>" for l in LANGS]
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">\n'
            + "\n".join(urls) + "\n</urlset>\n")
