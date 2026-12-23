"""Web push notifications: the day's predictions, injury news and results of followed teams.

Runs at the end of the hourly snapshot cron (`run`). `plan` decides who gets what and touches nothing, so
the rules (once each, at most DAILY_CAP a day) can be tested without a database; `deliver` sends.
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

DAILY_CAP = 3            # notifications per device per US Eastern day
MAX_FAILURES = 5         # failures in a row before a subscription is dropped
# The cron runs once an hour, so this window always holds one run 30 to 90 minutes before the first tipoff.
DAILY_LEAD = dt.timedelta(minutes=90)
RESULT_WINDOW = dt.timedelta(hours=12)       # after tipoff; an older result is no longer news
GAME_LENGTH = dt.timedelta(hours=2, minutes=30)
BASELINE_DAYS = 3        # the last injury report before today must be this recent to say what is new
LISTED = {"out", "doubtful"}
NAMES_SHOWN = 4
WORKERS = 8
LOCK = 7_017_001         # advisory lock: one run at a time

# The push services browsers use. The server posts to these addresses, so it takes no others.
PUSH_HOSTS = ("fcm.googleapis.com", "jmt17.google.com", "updates.push.services.mozilla.com")
PUSH_DOMAINS = (".push.apple.com", ".notify.windows.com", ".push.services.mozilla.com")


@dataclass(frozen=True)
class Message:
    keys: tuple[str, ...]        # what it tells, see live.push_log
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


# --- texts ---

def _url(path: str, lang: str) -> str:
    return path + ("?lang=zh" if lang == "zh" else "")


def daily_message(lang: str, day: dt.date, n: int, first: dt.datetime, now: dt.datetime) -> Message:
    evening = first.astimezone(EASTERN).hour >= 17
    if lang == "zh":
        title, body = f"{'今晚' if evening else '今天'} {n} 场比赛", "Hoopedia 预测已出，点开看每场的胜率。"
    else:
        title = f"{n} game{'' if n == 1 else 's'} {'tonight' if evening else 'today'}"
        body = "Hoopedia's predictions are in. See who is favored."
    return Message((f"daily:{day}",), title, body, _url("/predict", lang), _seconds(first - now))


def injury_message(lang: str, g: dict, players: list[dict], now: dt.datetime) -> Message:
    zh = lang == "zh"
    teams = [t for t in (g["away"], g["home"]) if any(p["team"] == t for p in players)]
    status = {"out": "伤停" if zh else "out", "doubtful": "大概率缺阵" if zh else "doubtful"}
    names = [f"{seo.player_name(p['name'], lang)} {status[p['status'].lower()]}" for p in players]
    text = ("，" if zh else ", ").join(names[:NAMES_SHOWN])
    if len(names) > NAMES_SHOWN:
        text += f" 等 {len(names)} 人" if zh else f" and {len(names) - NAMES_SHOWN} more"
    who = ("、" if zh else " and ").join(seo.nickname(t, lang) for t in teams)
    away, home = seo.nickname(g["away"], lang), seo.nickname(g["home"], lang)
    return Message(tuple(f"injury:{g['game_id']}:{p['player_id']}" for p in players),
                   f"{who}伤病更新" if zh else f"{who} injury update",
                   f"{text}。今天 {away} @ {home}" if zh else f"{text}. {away} at {home} today",
                   _url(f"/predict/{g['game_id']}", lang), _seconds(g["tipoff"] - now))


def result_message(lang: str, g: dict) -> Message:
    zh = lang == "zh"
    pick, p = seo._favorite(g["home"], g["away"], g["home_win"])
    winner = g["home"] if g["home_score"] > g["away_score"] else g["away"]
    away, home = seo.nickname(g["away"], lang), seo.nickname(g["home"], lang)
    right = pick == winner
    score = f"{away} {g['away_score']}–{g['home_score']} {home}"
    verdict = ("猜对 ✓" if right else "猜错 ×") if zh else ("Right ✓" if right else "Wrong ×")
    body = (f"赛前 Hoopedia 看好{seo.nickname(pick, lang)}（{seo.pct(p)}），点开看复盘。" if zh else
            f"Hoopedia had the {seo.nickname(pick, lang)} at {seo.pct(p)}. See the review.")
    return Message((f"result:{g['game_id']}",), f"{verdict} {score}", body,
                   _url(f"/predict/{g['game_id']}", lang), 6 * 3600)


def _seconds(left: dt.timedelta) -> int:
    return max(60, int(left.total_seconds()))


# --- who gets what ---

def new_injuries(injuries: list[dict], before: dict[int, str] | None) -> list[dict]:
    """Players now Out or Doubtful who were neither in the last report before today. Nothing without one to compare
    with: every long-term absence would look new."""
    if before is None:
        return []
    return [i for i in injuries if i["status"].lower() in LISTED and before.get(i["player_id"], "").lower() not in LISTED]


def plan(subs: list[dict], games: list[dict], injuries: list[dict], seen: dict[int, set[str]], sent: dict[int, int],
         now: dt.datetime) -> tuple[dict[int, list[Message]], dict[int, list[Message]]]:
    """(messages to send, messages dropped at the daily limit), by subscription id.

    games: today's and yesterday's with a stored prediction. injuries: new ones, see new_injuries. seen: the keys each
    device already has; sent: how many notifications it got today. Until the day's predictions are out one place is
    kept for them, so injury news cannot use up the day.
    """
    day = now.astimezone(EASTERN).date()
    today = [g for g in games if g["game_date"] == day]
    first = min((g["tipoff"] for g in today), default=None)
    ahead = first is not None and now < first
    results = [g for g in games if g["completed"] and g["home_score"] is not None and g["away_score"] is not None
               and now - g["tipoff"] <= RESULT_WINDOW]
    upcoming = [g for g in today if not g["completed"] and now < g["tipoff"]]
    out, dropped = {}, {}
    for s in subs:
        lang, teams, known, used = s["language"], set(s["followed_teams"]), seen.get(s["id"], set()), sent.get(s["id"], 0)
        daily_key = f"daily:{day}"
        news: list[Message] = []
        if ahead and daily_key not in known and first - now <= DAILY_LEAD:
            news.append(daily_message(lang, day, len(today), first, now))
        for g in results:
            # A device that signed up after the final has no use for it.
            if teams & {g["home"], g["away"]} and s["created_at"] < g["tipoff"] + GAME_LENGTH:
                news.append(result_message(lang, g))
        for g in upcoming:
            hurt = [i for i in injuries if i["team"] in teams and i["team"] in (g["home"], g["away"])
                    and f"injury:{g['game_id']}:{i['player_id']}" not in known]
            if hurt:
                news.append(injury_message(lang, g, hurt, now))
        reserve = 1 if ahead and daily_key not in known else 0
        for m in news:
            if set(m.keys) <= known:
                continue
            if m.keys[0] == daily_key:
                reserve = 0
            if used + reserve < DAILY_CAP:
                out.setdefault(s["id"], []).append(m)
                used += 1
            else:
                dropped.setdefault(s["id"], []).append(m)
    return out, dropped


# --- sending ---

def post(sub: dict, message: Message, creds) -> str:
    """Send one notification: "ok", "gone" (the device unsubscribed) or "failed"."""
    from pywebpush import WebPushException, webpush

    key, subject = creds
    data = json.dumps({"title": message.title, "body": message.body, "url": message.url, "tag": message.keys[0]},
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


def _log(conn, sub_id: int, m: Message, day: dt.date, sent: bool) -> None:
    conn.execute("INSERT INTO live.push_log (subscription_id, key, message, day, sent)"
                 " SELECT s.id, k, %s, %s, %s FROM live.push_subscriptions s, unnest(%s::text[]) k WHERE s.id = %s"
                 " ON CONFLICT DO NOTHING", (m.keys[0], day, sent, list(m.keys), sub_id))


def deliver(conn, sub: dict, messages: list[Message], day: dt.date, creds) -> int:
    """Send one device its messages; how many arrived. Each is logged before it goes out, so a run that dies cannot
    repeat it; a failed one is taken off the log for the next run to try again."""
    n = 0
    for m in messages:
        _log(conn, sub["id"], m, day, True)
        result = post(sub, m, creds)
        record(conn, sub["id"], result)
        if result != "ok":
            conn.execute("DELETE FROM live.push_log WHERE subscription_id = %s AND key = ANY(%s)", (sub["id"], list(m.keys)))
            break
        n += 1
    return n


def _rows(conn, sql: str, params: tuple = ()) -> list[dict]:
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(sql, params).fetchall()


def load(conn, day: dt.date) -> tuple[list[dict], list[dict]]:
    """(games, new injuries) as plan() takes them."""
    games = _rows(conn, "SELECT g.game_id, g.game_date, g.tipoff, g.team AS home, g.opp AS away, g.completed,"
                        " g.team_score AS home_score, g.opp_score AS away_score, s.home_win FROM live.game g"
                        " JOIN live.prediction_snapshot s USING (game_id)"
                        " WHERE g.home AND g.game_date BETWEEN %s AND %s ORDER BY g.tipoff, g.game_id",
                  (day - dt.timedelta(days=1), day))
    injuries = _rows(conn, "SELECT player_id, name, team, status FROM live.injury"
                           " WHERE player_id IS NOT NULL AND team IS NOT NULL ORDER BY team, name")
    before = _rows(conn, "SELECT player_id, status FROM live.injury_history WHERE observed_on ="
                         " (SELECT max(observed_on) FROM live.injury_history WHERE observed_on BETWEEN %s AND %s)",
                   (day - dt.timedelta(days=BASELINE_DAYS), day - dt.timedelta(days=1)))
    return games, new_injuries(injuries, {r["player_id"]: r["status"] for r in before} if before else None)


def run(conn, now: dt.datetime | None = None) -> dict:
    """Send everything that is due. Safe to call at any time: nothing goes out twice."""
    creds = credentials()
    if creds is None:
        return {"skipped": "VAPID keys not set"}
    if not conn.execute("SELECT pg_try_advisory_lock(%s)", (LOCK,)).fetchone()[0]:
        return {"skipped": "another run is sending"}
    try:
        now = now or dt.datetime.now(dt.timezone.utc)
        day = now.astimezone(EASTERN).date()
        conn.execute("DELETE FROM live.push_log WHERE day < %s", (day - dt.timedelta(days=30),))
        subs = _rows(conn, "SELECT * FROM live.push_subscriptions ORDER BY id")
        if not subs:
            return {"subscriptions": 0}
        seen: dict[int, set[str]] = {}
        for r in _rows(conn, "SELECT subscription_id, key FROM live.push_log"):
            seen.setdefault(r["subscription_id"], set()).add(r["key"])
        sent = {r["subscription_id"]: r["n"] for r in _rows(
            conn, "SELECT subscription_id, count(DISTINCT message) AS n FROM live.push_log WHERE sent AND day = %s"
                  " GROUP BY 1", (day,))}
        due, dropped = plan(subs, *load(conn, day), seen, sent, now)
        for sub_id, messages in dropped.items():
            for m in messages:
                _log(conn, sub_id, m, day, False)
        by_id = {s["id"]: s for s in subs}
        # psycopg connections can be shared between threads: statements queue, the slow HTTP calls do not.
        with ThreadPoolExecutor(WORKERS) as ex:
            ok = sum(ex.map(lambda i: deliver(conn, by_id[i], due[i], day, creds), due))
        return {"subscriptions": len(subs), "due": sum(map(len, due.values())), "sent": ok,
                "over_limit": sum(map(len, dropped.values()))}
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
    result = post(subs[0], Message(("test",), "Hoopedia 测试通知" if zh else "Hoopedia test notification",
                                   "收到这条就说明通知正常。" if zh else "Notifications are working on this device.",
                                   _url("/predict", subs[0]["language"]), 600), creds)
    record(conn, subs[0]["id"], result)
    return result
