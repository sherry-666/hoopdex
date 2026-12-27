"""Tell search engines which pages changed (IndexNow, indexnow.org), so Bing and others read a new prediction the same day.

Runs at the end of the hourly snapshot cron. Google does not take part: it finds pages by the sitemap. No account and
no secret: the site shows the key at /<KEY>.txt, which proves the addresses come from it.
"""

import datetime as dt
import hashlib
import os
from urllib.parse import urlsplit

import requests

from ballstats import ai_models, config, seo
from ballstats.live import EASTERN

ENDPOINT = "https://api.indexnow.org/indexnow"
KEY = hashlib.sha256(b"hoopedia indexnow").hexdigest()[:32]   # public: anyone can read it on the site
BACK = dt.timedelta(days=3)      # a first run, or one after an outage, does not send the whole season


def site() -> str | None:
    """The public address, or None anywhere but on the live site: a copy on a developer's machine must send nothing."""
    if os.environ.get("RAILWAY_ENVIRONMENT_NAME") != "production":
        return None
    return config.SITE_URL or "https://www.hoopedia.xyz"


def changed(games: list[tuple[str, bool]], today: dt.date) -> list[tuple[str, str]]:
    """(path, state) of every page that may have news. games: (game id, completed)."""
    daily = [(p, today.isoformat()) for p in ("/", "/predict", "/ai-ranking", "/predict/record", "/rankings")]
    daily += [(f"/ai/{slug}", today.isoformat()) for slug in ai_models.BY_SLUG]
    return daily + [(f"/predict/{g}", "final" if done else "predicted") for g, done in games]


def run(conn, session=requests) -> str:
    base = site()
    if not base:
        return "off (not the live site)"
    today = dt.datetime.now(EASTERN).date()
    games = conn.execute("SELECT s.game_id, g.completed FROM live.prediction_snapshot s JOIN live.game g"
                         " ON g.game_id = s.game_id AND g.home WHERE s.game_date >= %s ORDER BY s.game_date, s.game_id",
                         (today - BACK,)).fetchall()
    sent = set(conn.execute("SELECT path, state FROM live.indexnow_log WHERE sent_at > now() - interval '30 days'").fetchall())
    news = [c for c in changed(games, today) if c not in sent]
    if not news:
        return "nothing new"
    urls = [seo.page_url(base, path, {}, lang) for path, _ in news for lang in seo.LANGS]
    r = session.post(ENDPOINT, timeout=15, json={"host": urlsplit(base).netloc, "key": KEY,
                                                 "keyLocation": f"{base}/{KEY}.txt", "urlList": urls})
    r.raise_for_status()
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO live.indexnow_log (path, state) VALUES (%s, %s) ON CONFLICT DO NOTHING", news)
    return f"{len(urls)} addresses sent"
