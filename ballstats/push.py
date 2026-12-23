"""Web push notifications: one a day, before the first game: the day's top game, the AI pick and the win probability.

Runs at the end of the hourly snapshot cron (`run`). `compose` writes the text from plain rows; live.push_log
holds one row per device and day, which is what keeps it to one.
"""

import base64
import binascii
import datetime as dt
import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from urllib.parse import urlsplit

from psycopg.rows import dict_row

from ballstats import featured, seo
from ballstats.live import EASTERN

log = logging.getLogger(__name__)

MAX_FAILURES = 5         # failures in a row before a subscription is dropped
# The cron runs once an hour, so this window always holds one run 30 to 90 minutes before the first tipoff.
LEAD = dt.timedelta(minutes=90)
WORKERS = 8
LOCK = 7_017_001         # advisory lock: one run at a time

# The push services browsers use. The server posts to these addresses, so it takes no others.
PUSH_HOSTS = ("fcm.googleapis.com", "jmt17.google.com", "updates.push.services.mozilla.com")
PUSH_DOMAINS = (".push.apple.com", ".notify.windows.com", ".push.services.mozilla.com")


@dataclass(frozen=True)
class Message:
    tag: str
    title: str
    body: str
    url: str
    ttl: int                     # seconds the push service keeps it for a device that is offline


# --- configuration and input checks ---

def _b64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def public_key() -> str | None:
    return (os.environ.get("VAPID_PUBLIC_KEY") or "").strip().rstrip("=") or None


def credentials():
    """(private key, subject), or None when push is not set up. Raises ValueError when it is set up wrong: sending
    with a bad key would be refused for every device and count as a failure of each."""
    private = (os.environ.get("VAPID_PRIVATE_KEY") or "").strip()
    subject = (os.environ.get("VAPID_SUBJECT") or "").strip()
    if not private and not public_key():
        return None
    if not private or not public_key() or not subject:
        raise ValueError("VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY and VAPID_SUBJECT must all be set")
    if not subject.startswith("mailto:") or "@" not in subject:
        raise ValueError("VAPID_SUBJECT must look like mailto:you@example.com")
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    from py_vapid import Vapid02

    try:
        key = Vapid02.from_string(private)
    except Exception as e:
        raise ValueError("VAPID_PRIVATE_KEY cannot be read") from e
    point = key.public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    if base64.urlsafe_b64encode(point).decode().rstrip("=") != public_key():
        raise ValueError("VAPID_PUBLIC_KEY does not belong to VAPID_PRIVATE_KEY")
    return key, subject


def valid_endpoint(endpoint: str) -> bool:
    try:
        u = urlsplit(endpoint)
        host, port = (u.hostname or "").lower(), u.port
    except ValueError:
        return False
    return (u.scheme == "https" and port in (None, 443) and not u.username and not u.password
            and (host in PUSH_HOSTS or host.endswith(PUSH_DOMAINS)))


def valid_keys(p256dh: str, auth: str) -> bool:
    try:
        point, secret = _b64(p256dh), _b64(auth)
    except (binascii.Error, ValueError):
        return False
    return len(point) == 65 and point[0] == 4 and len(secret) == 16


# --- the text ---

def _url(path: str, lang: str) -> str:
    return path + ("?lang=zh" if lang == "zh" else "")


def _ai_line(lang: str, g: dict) -> str | None:
    """What the AI models say about the game; None without votes."""
    zh = lang == "zh"
    home, away = g["home_team"], g["away_team"]
    votes = [p["winner"] for p in g["ai"]]
    n, h, a = len(votes), votes.count(home), votes.count(away)
    name = lambda t: seo.nickname(t, lang)          # noqa: E731
    if not n:
        return None
    if h == a:
        return f"AI 意见五五开：{name(away)} {a} 票，{name(home)} {h} 票" if zh else f"AI models are split {a}–{h}"
    pick, k = (home, h) if h > a else (away, a)
    mean = sum(p["home_win_prob"] for p in g["ai"]) / n
    p = mean if pick == home else 1 - mean
    if zh:
        text = f"AI 预测{name(pick)}赢：" + (f"{n} 个模型全部看好" if k == n else f"{n} 个模型里 {k} 个看好")
    else:
        text = f"AI pick: {name(pick)}, " + (f"all {n} models" if k == n else f"{k} of {n} models")
    # A few confident models can pull the average to the other side; it would only confuse next to the pick.
    return text + ((f"，平均胜率 {seo.pct(p)}" if zh else f", {seo.pct(p)} to win on average") if p >= 0.5 else "")


def compose(lang: str, g: dict, now: dt.datetime) -> Message:
    """The day's notification, about its top game."""
    zh = lang == "zh"
    evening = g["tipoff"].astimezone(EASTERN).hour >= 17
    away, home = seo.nickname(g["away_team"], lang), seo.nickname(g["home_team"], lang)
    pick, p = seo._favorite(g["home_team"], g["away_team"], g["snap_win"])
    if zh:
        title = f"{'今晚' if evening else '今天'}焦点：{away} @ {home}"
        ours = f"Hoopedia 预测：{seo.nickname(pick, lang)}胜率 {seo.pct(p)}"
    else:
        title = f"{'Tonight' if evening else 'Today'}'s top game: {away} at {home}"
        ours = f"Hoopedia: {seo.nickname(pick, lang)} {seo.pct(p)} to win"
    return Message("daily", title, "\n".join(filter(None, (_ai_line(lang, g), ours))), _url(f"/predict/{g['game_id']}", lang),
                   max(60, int((g["tipoff"] - now).total_seconds())))


# --- sending ---

def post(sub: dict, message: Message, creds) -> str:
    """Send one notification: "ok", "gone" (the device unsubscribed) or "failed"."""
    from pywebpush import WebPushException, webpush

    key, subject = creds
    data = json.dumps({"title": message.title, "body": message.body, "url": message.url, "tag": message.tag},
                      ensure_ascii=False)
    try:
        webpush({"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}}, data,
                vapid_private_key=key, vapid_claims={"sub": subject}, ttl=message.ttl, timeout=10)
        return "ok"
    except WebPushException as e:
        code = getattr(e.response, "status_code", None)
        if code in (404, 410):
            return "gone"
        log.warning("push to subscription %s failed: HTTP %s", sub["id"], code)
    except Exception as e:       # network errors, unusable device keys
        log.warning("push to subscription %s failed: %s", sub["id"], type(e).__name__)
    return "failed"


def record(conn, sub_id: int, result: str) -> None:
    """Keep the subscription's health up to date after a send."""
    if result == "ok":
        conn.execute("UPDATE live.push_subscriptions SET failure_count = 0, last_success_at = now() WHERE id = %s", (sub_id,))
    elif result == "gone":
        conn.execute("DELETE FROM live.push_subscriptions WHERE id = %s", (sub_id,))
    else:
        conn.execute("UPDATE live.push_subscriptions SET failure_count = failure_count + 1 WHERE id = %s", (sub_id,))
        conn.execute("DELETE FROM live.push_subscriptions WHERE id = %s AND failure_count >= %s", (sub_id, MAX_FAILURES))


def deliver(conn, sub: dict, message: Message, day: dt.date, creds) -> bool:
    """Send one device its notification. The day is logged first, so a run that dies cannot repeat it; after a failure
    it is taken off the log for the next run to try again."""
    if not conn.execute("INSERT INTO live.push_log (subscription_id, day) SELECT id, %s FROM live.push_subscriptions WHERE id = %s"
                        " ON CONFLICT DO NOTHING", (day, sub["id"])).rowcount:
        return False
    result = post(sub, message, creds)
    record(conn, sub["id"], result)
    if result != "ok":
        conn.execute("DELETE FROM live.push_log WHERE subscription_id = %s AND day = %s", (sub["id"], day))
    return result == "ok"


def _rows(conn, sql: str, params: tuple = ()) -> list[dict]:
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(sql, params).fetchall()


def first_tipoff(conn, day: dt.date) -> dt.datetime | None:
    return conn.execute("SELECT min(tipoff) FROM live.game WHERE home AND game_date = %s", (day,)).fetchone()[0]


def top_game(conn, day: dt.date) -> dict | None:
    """The day's featured game, picked the way the home page does (featured.py), from the stored predictions."""
    games = _rows(conn, "SELECT g.game_id, g.game_date, g.tipoff, g.season_type, g.team AS home_team, g.opp AS away_team,"
                        " s.home_win::float8 AS snap_win, s.prediction->'key_players' AS players FROM live.game g"
                        " JOIN live.prediction_snapshot s USING (game_id) WHERE g.home AND g.game_date = %s AND NOT g.completed"
                        " ORDER BY g.tipoff, g.game_id", (day,))
    ovr = {r["team"]: r["ovr"] for r in _rows(conn, featured.OVR_SQL)}
    votes: dict[str, list[dict]] = {}
    for r in _rows(conn, "SELECT game_id, winner, home_win_prob::float8 FROM live.ai_display_picks"
                         " WHERE game_id = ANY(%s) AND NOT abstained", ([g["game_id"] for g in games],)):
        votes.setdefault(r["game_id"], []).append(r)
    for g in games:
        g.update(ai=votes.get(g["game_id"], []), players=g["players"] or {},
                 home_ovr=ovr.get(g["home_team"]), away_ovr=ovr.get(g["away_team"]))
    return featured.select(day, games, featured.wins(_rows(conn, featured.HISTORY_SQL, (day, day - dt.timedelta(days=45)))))


def run(conn, now: dt.datetime | None = None) -> dict:
    """Send the day's notification if it is time. Safe to call at any time: nobody gets it twice."""
    creds = credentials()
    if creds is None:
        return {"skipped": "VAPID keys not set"}
    now = now or dt.datetime.now(dt.timezone.utc)
    day = now.astimezone(EASTERN).date()
    first = first_tipoff(conn, day)
    if first is None or not dt.timedelta(0) < first - now <= LEAD:
        return {"skipped": "not the hour before the first game"}
    game = top_game(conn, day)
    if game is None:
        return {"skipped": "no stored prediction"}
    if not conn.execute("SELECT pg_try_advisory_lock(%s)", (LOCK,)).fetchone()[0]:
        return {"skipped": "another run is sending"}
    try:
        conn.execute("DELETE FROM live.push_log WHERE day < %s", (day - dt.timedelta(days=30),))
        subs = _rows(conn, "SELECT * FROM live.push_subscriptions s WHERE NOT EXISTS"
                           " (SELECT 1 FROM live.push_log l WHERE l.subscription_id = s.id AND l.day = %s) ORDER BY id", (day,))
        # psycopg connections can be shared between threads: statements queue, the slow HTTP calls do not.
        with ThreadPoolExecutor(WORKERS) as ex:
            ok = sum(ex.map(lambda s: deliver(conn, s, compose(s["language"], game, now), day, creds), subs))
        return {"game": game["game_id"], "due": len(subs), "sent": ok}
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK,))


def send_test(conn, endpoint: str) -> str:
    """One test notification to a stored subscription, outside the daily limit; what post() returned."""
    creds = credentials()
    if creds is None:
        raise ValueError("VAPID keys not set")
    subs = _rows(conn, "SELECT * FROM live.push_subscriptions WHERE endpoint = %s", (endpoint,))
    if not subs:
        raise ValueError("no subscription with that endpoint")
    zh = subs[0]["language"] == "zh"
    result = post(subs[0], Message("test", "Hoopedia 测试通知" if zh else "Hoopedia test notification",
                                   "收到这条就说明通知正常。" if zh else "Notifications are working on this device.",
                                   _url("/predict", subs[0]["language"]), 600), creds)
    record(conn, subs[0]["id"], result)
    return result
