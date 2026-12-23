"""Web push notifications: one a day, before the first game, with the day's predictions and what to watch.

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

from ballstats import seo
from ballstats.live import EASTERN

log = logging.getLogger(__name__)

MAX_FAILURES = 5         # failures in a row before a subscription is dropped
# The cron runs once an hour, so this window always holds one run 30 to 90 minutes before the first tipoff.
LEAD = dt.timedelta(minutes=90)
LINES = 3                # games named in one notification
STAR_OVR = 85            # an absence worth a mention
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


def ai_pick(g: dict) -> str | None:
    """The team most AI models name; None on a tie or without votes."""
    home, away = g["ai"].count(g["home"]), g["ai"].count(g["away"])
    return None if home == away else g["home"] if home > away else g["away"]


def is_split(g: dict) -> bool:
    return ai_pick(g) not in (None, seo._favorite(g["home"], g["away"], g["home_win"])[0])


def highlights(games: list[dict], teams: set[str]) -> list[tuple[str, dict]]:
    """The games to name, best first, as (why, game): the followed teams' own, one where Hoopedia and the AI models
    differ, the closest one, the surest pick. Each game once."""
    by_edge = sorted(games, key=lambda g: abs(g["home_win"] - 0.5))
    picks = [("", g) for g in games if teams & {g["home"], g["away"]}][:2]
    picks += [("split", g) for g in reversed(by_edge) if is_split(g)][:1]
    if len(games) > 1:
        picks += [("closest", by_edge[0]), ("surest", by_edge[-1])]
    out, used = [], set()
    for why, g in picks + [("", g) for g in by_edge]:       # the rest fill up, without a label
        if g["game_id"] not in used:
            used.add(g["game_id"])
            out.append((why, g))
    return out[:LINES]


def _line(lang: str, why: str, g: dict) -> str:
    zh = lang == "zh"
    pick, p = seo._favorite(g["home"], g["away"], g["home_win"])
    name = lambda t: seo.nickname(t, lang)          # noqa: E731
    label = {"": ("", ""), "split": ("分歧：", "Split: "), "closest": ("最接近：", "Closest: "), "surest": ("最有把握：", "Surest: ")}
    text = label[why][0 if zh else 1]
    text += (f"{name(g['away'])} @ {name(g['home'])}，{name(pick)}胜率 {seo.pct(p)}" if zh else
             f"{name(g['away'])} at {name(g['home'])}, {name(pick)} {seo.pct(p)}")
    if is_split(g):
        return text + (f"，多数 AI 看好{name(ai_pick(g))}" if zh else f", most AI models say {name(ai_pick(g))}")
    out = [i for i in g["injuries"] if i.get("available") == 0 and (i.get("ovr") or 0) >= STAR_OVR]
    if out:
        star = seo.player_name(max(out, key=lambda i: i["ovr"])["name"], lang)
        text += f"，{star} 缺阵" if zh else f", {star} out"
    return text


def compose(lang: str, teams: set[str], games: list[dict], now: dt.datetime) -> Message:
    """The day's notification. games: all of the day's with a stored prediction, earliest first."""
    first, n = games[0]["tipoff"], len(games)
    evening = first.astimezone(EASTERN).hour >= 17
    if lang == "zh":
        title = f"{'今晚' if evening else '今天'} {n} 场比赛：预测和看点"
    else:
        title = f"{n} game{'' if n == 1 else 's'} {'tonight' if evening else 'today'}: picks and what to watch"
    return Message("daily", title, "\n".join(_line(lang, *h) for h in highlights(games, teams)), _url("/predict", lang),
                   max(60, int((first - now).total_seconds())))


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


def load(conn, day: dt.date) -> list[dict]:
    """The day's games with a stored prediction, as compose() takes them."""
    games = _rows(conn, "SELECT g.game_id, g.tipoff, g.team AS home, g.opp AS away, s.home_win, s.injuries FROM live.game g"
                        " JOIN live.prediction_snapshot s USING (game_id) WHERE g.home AND g.game_date = %s"
                        " ORDER BY g.tipoff, g.game_id", (day,))
    votes: dict[str, list[str]] = {}
    if conn.execute("SELECT to_regclass('live.ai_display_picks')").fetchone()[0]:
        for r in _rows(conn, "SELECT game_id, winner FROM live.ai_display_picks WHERE game_id = ANY(%s) AND NOT abstained",
                       ([g["game_id"] for g in games],)):
            votes.setdefault(r["game_id"], []).append(r["winner"])
    for g in games:
        g["ai"] = votes.get(g["game_id"], [])
    return games


def run(conn, now: dt.datetime | None = None) -> dict:
    """Send the day's notification if it is time. Safe to call at any time: nobody gets it twice."""
    creds = credentials()
    if creds is None:
        return {"skipped": "VAPID keys not set"}
    now = now or dt.datetime.now(dt.timezone.utc)
    day = now.astimezone(EASTERN).date()
    games = load(conn, day)
    if not games or not dt.timedelta(0) < games[0]["tipoff"] - now <= LEAD:
        return {"skipped": "not the hour before the first game"}
    if not conn.execute("SELECT pg_try_advisory_lock(%s)", (LOCK,)).fetchone()[0]:
        return {"skipped": "another run is sending"}
    try:
        conn.execute("DELETE FROM live.push_log WHERE day < %s", (day - dt.timedelta(days=30),))
        subs = _rows(conn, "SELECT * FROM live.push_subscriptions s WHERE NOT EXISTS"
                           " (SELECT 1 FROM live.push_log l WHERE l.subscription_id = s.id AND l.day = %s) ORDER BY id", (day,))
        # psycopg connections can be shared between threads: statements queue, the slow HTTP calls do not.
        with ThreadPoolExecutor(WORKERS) as ex:
            ok = sum(ex.map(lambda s: deliver(conn, s, compose(s["language"], set(s["followed_teams"]), games, now), day, creds),
                            subs))
        return {"due": len(subs), "sent": ok}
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
