"""Web push: the daily text (push.compose), the subscription API, and what a failed send does (pywebpush is mocked).

The database tests use BALLSTATS_TEST_DSN (an empty database) or start a throwaway Postgres when initdb is installed.
"""
import base64
import datetime as dt
import glob
import os
import shutil
import subprocess
import tempfile
from types import SimpleNamespace

import psycopg
import pytest

from ballstats import db, push

UTC = dt.timezone.utc
DAY = dt.date(2026, 12, 23)
TIP = dt.datetime(2026, 12, 24, 0, 0, tzinfo=UTC)             # 7 pm Eastern on the 23rd
NOW = TIP - dt.timedelta(minutes=50)
P256DH = base64.urlsafe_b64encode(b"\x04" + b"k" * 64).decode().rstrip("=")
AUTH = base64.urlsafe_b64encode(b"s" * 16).decode().rstrip("=")
ENDPOINT = "https://fcm.googleapis.com/fcm/send/abc"


def game(votes=("DAL", "DAL", "LAL"), probs=(0.6, 0.7, 0.4), home_win=0.4, tip=TIP):
    return {"game_id": "g1", "tipoff": tip, "home_team": "DAL", "away_team": "LAL", "snap_win": home_win,
            "ai": [{"winner": w, "home_win_prob": p} for w, p in zip(votes, probs)]}


# --- the text ---

def test_the_notification_is_the_top_game_with_the_ai_pick():
    m = push.compose("en", game(), NOW)
    assert (m.title, m.url, m.ttl) == ("Tonight's top game: Lakers at Mavericks", "/predict/g1", 3000)
    assert m.body == "AI pick: Mavericks, 2 of 3 models, 57% to win on average\nHoopedia: Lakers 60% to win"
    m = push.compose("zh", game(), NOW)
    assert (m.title, m.url) == ("今晚焦点：湖人 @ 独行侠", "/predict/g1?lang=zh")
    assert m.body == "AI 预测独行侠赢：3 个模型里 2 个看好，平均胜率 57%\nHoopedia 预测：湖人胜率 60%"


def test_unanimous_tied_missing_and_odd_votes():
    away = game(("LAL", "LAL"), (0.3, 0.2))
    assert push.compose("en", away, NOW).body.startswith("AI pick: Lakers, all 2 models, 75% to win on average\n")
    assert push.compose("zh", away, NOW).body.startswith("AI 预测湖人赢：2 个模型全部看好，平均胜率 75%\n")
    tie = game(("LAL", "DAL"), (0.4, 0.6))
    assert push.compose("en", tie, NOW).body.startswith("AI models are split 1–1\n")
    assert push.compose("zh", tie, NOW).body.startswith("AI 意见五五开：湖人 1 票，独行侠 1 票\n")
    assert push.compose("en", game(()), NOW).body == "Hoopedia: Lakers 60% to win"
    # Two models lean home, one is sure of the away team: no average that contradicts the pick.
    assert push.compose("en", game(probs=(0.51, 0.51, 0.05)), NOW).body.startswith("AI pick: Mavericks, 2 of 3 models\n")


def test_an_afternoon_game_is_today():
    noon = dt.datetime(2026, 12, 25, 17, 0, tzinfo=UTC)
    assert push.compose("en", game(tip=noon), NOW).title.startswith("Today's top game")
    assert push.compose("zh", game(tip=noon), NOW).title.startswith("今天焦点")


# --- configuration and input checks ---

def key_pair():
    from cryptography.hazmat.primitives import serialization as ser
    from py_vapid import Vapid02, b64urlencode

    v = Vapid02()
    v.generate_keys()
    raw = v.private_key.private_numbers().private_value.to_bytes(32, "big")
    return b64urlencode(v.public_key.public_bytes(ser.Encoding.X962, ser.PublicFormat.UncompressedPoint)), b64urlencode(raw)


@pytest.fixture
def vapid(monkeypatch):
    public, private = key_pair()
    monkeypatch.setenv("VAPID_PUBLIC_KEY", public)
    monkeypatch.setenv("VAPID_PRIVATE_KEY", private)
    monkeypatch.setenv("VAPID_SUBJECT", "mailto:test@example.com")
    return public


def test_a_wrong_setup_stops_before_anything_is_sent(monkeypatch, vapid):
    assert push.credentials()[1] == "mailto:test@example.com"
    monkeypatch.setenv("VAPID_SUBJECT", "test@example.com")
    with pytest.raises(ValueError, match="mailto"):
        push.credentials()
    monkeypatch.setenv("VAPID_SUBJECT", "mailto:test@example.com")
    monkeypatch.setenv("VAPID_PUBLIC_KEY", key_pair()[0])
    with pytest.raises(ValueError, match="does not belong"):
        push.credentials()
    monkeypatch.delenv("VAPID_PRIVATE_KEY")
    with pytest.raises(ValueError, match="must all be set"):
        push.credentials()
    monkeypatch.delenv("VAPID_PUBLIC_KEY")
    assert push.credentials() is None and push.run(None) == {"skipped": "VAPID keys not set"}


@pytest.mark.parametrize("url,ok", [
    (ENDPOINT, True), ("https://web.push.apple.com/QGx", True), ("https://updates.push.services.mozilla.com/wpush/v2/x", True),
    ("https://db5p.notify.windows.com/w/?token=x", True), ("http://fcm.googleapis.com/fcm/send/abc", False),
    ("https://localhost/x", False), ("https://169.254.169.254/x", False), ("https://fcm.googleapis.com.evil.com/x", False),
    ("https://evilpush.apple.com/x", False), ("https://a@fcm.googleapis.com/x", False), ("https://fcm.googleapis.com:99999/x", False)])
def test_only_browser_push_services_are_accepted(url, ok):
    assert push.valid_endpoint(url) is ok


# --- database ---

@pytest.fixture(scope="module")
def dsn():
    if os.environ.get("BALLSTATS_TEST_DSN"):
        yield os.environ["BALLSTATS_TEST_DSN"]
        return
    found = shutil.which("initdb") or next(iter(sorted(glob.glob("/usr/lib/postgresql/*/bin/initdb"), reverse=True)), None)
    if not found:
        pytest.skip("no Postgres: install it or set BALLSTATS_TEST_DSN")
    home = tempfile.mkdtemp(prefix="hoopdex-test-")
    data, pg_ctl = os.path.join(home, "data"), os.path.join(os.path.dirname(found), "pg_ctl")
    user = {}
    if os.geteuid() == 0:                           # Postgres refuses to run as root
        shutil.chown(home, "postgres")
        user = {"user": "postgres"}

    def run(*cmd):
        subprocess.run(cmd, check=True, cwd=home, stdout=subprocess.DEVNULL, **user)

    try:
        run(found, "-D", data, "-U", "ballstats", "--auth=trust", "--no-sync")
        run(pg_ctl, "-D", data, "-w", "-l", os.path.join(home, "log"), "-o", f"-c listen_addresses='' -c fsync=off -k {home}", "start")
        try:
            yield f"host={home} user=ballstats dbname=postgres"
        finally:
            run(pg_ctl, "-D", data, "-m", "immediate", "stop")
    finally:
        shutil.rmtree(home, ignore_errors=True)


@pytest.fixture
def conn(dsn):
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute("DROP SCHEMA IF EXISTS live CASCADE")
        for f in ("007_live.sql", "012_prediction_snapshot.sql", "014_ai_arena.sql", "017_push.sql", "017_push.sql"):
            db.init_schema(c, only=f)
        c.execute("CREATE SCHEMA IF NOT EXISTS feat; DROP TABLE IF EXISTS feat.team_profile;"
                  " CREATE TABLE feat.team_profile (season text, team text, ovr integer)")
        yield c


@pytest.fixture
def client(dsn, conn, vapid, monkeypatch):
    from fastapi.testclient import TestClient
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    from ballstats import api

    api._push_calls.clear()
    with ConnectionPool(dsn, min_size=1, kwargs={"row_factory": dict_row}) as pool:
        monkeypatch.setattr(api, "pool", pool)
        yield TestClient(api.app)


@pytest.fixture
def pushes(monkeypatch):
    """What pywebpush was asked to send; set .status to have the push service refuse."""
    import pywebpush

    box = SimpleNamespace(calls=[], status=201)

    def webpush(info, data, **kw):
        box.calls.append((info["endpoint"], data, kw))
        if box.status is None:
            raise ConnectionError("offline")
        if box.status > 202:
            raise pywebpush.WebPushException("refused", response=SimpleNamespace(status_code=box.status))

    monkeypatch.setattr(pywebpush, "webpush", webpush)
    return box


def body(**kw):
    return {"endpoint": ENDPOINT, "keys": {"p256dh": P256DH, "auth": AUTH}, **kw}


def add_game(c, gid="g1", away="LAL", home="DAL", tip=TIP, home_win=0.4):
    for team, opp, is_home in ((home, away, True), (away, home, False)):
        c.execute("INSERT INTO live.game (season, season_type, game_id, team, opp, home, tipoff, game_date, completed)"
                  " VALUES ('2026-27', 2, %s, %s, %s, %s, %s, %s, false)", (gid, team, opp, is_home, tip, DAY))
    c.execute("INSERT INTO live.prediction_snapshot (game_id, snapshot_date, game_date, season, home, away, margin, home_win,"
              " components, inputs, injuries, prediction) VALUES (%s, %s, %s, '2026-27', %s, %s, -3, %s, '{}', '{}', '[]', '{}')",
              (gid, DAY, DAY, home, away, home_win))


def add_sub(c, endpoint=ENDPOINT):
    c.execute("INSERT INTO live.push_subscriptions (endpoint, p256dh, auth) VALUES (%s, %s, %s)", (endpoint, P256DH, AUTH))


def stored(c, columns="count(*)"):
    return c.execute(f"SELECT {columns} FROM live.push_subscriptions").fetchone()


def test_subscribe_update_and_unsubscribe(client, conn, vapid):
    assert client.get("/api/push/vapid-public-key").json() == {"public_key": vapid}
    assert client.post("/api/push/subscribe", json=body(language="zh")).json() == {"language": "zh"}
    conn.execute("UPDATE live.push_subscriptions SET failure_count = 3")
    assert client.post("/api/push/subscribe", json=body()).json() == {"language": "en"}
    assert stored(conn, "count(*), max(failure_count), max(language)") == (1, 0, "en")
    assert client.post("/api/push/unsubscribe", json={"endpoint": ENDPOINT}).json() == {"removed": 1}
    assert client.post("/api/push/unsubscribe", json={"endpoint": ENDPOINT}).json() == {"removed": 0}
    assert stored(conn) == (0,)


def test_bad_subscriptions_are_refused(client, conn, monkeypatch):
    bad = [body(endpoint="https://example.com/x"), body(keys={"p256dh": "AAAA", "auth": AUTH}),
           body(language="fr"), {"endpoint": ENDPOINT}]
    assert [client.post("/api/push/subscribe", json=b).status_code for b in bad] == [422] * len(bad)
    monkeypatch.delenv("VAPID_PUBLIC_KEY")
    assert client.get("/api/push/vapid-public-key").json() == {"public_key": None}
    assert client.post("/api/push/subscribe", json=body()).status_code == 503
    assert stored(conn) == (0,)


def test_calls_are_rate_limited(client):
    from ballstats import api

    codes = [client.post("/api/push/unsubscribe", json={"endpoint": "x"}).status_code for _ in range(api.PUSH_LIMIT + 1)]
    assert codes == [200] * api.PUSH_LIMIT + [429]


def test_one_notification_a_day(conn, vapid, pushes):
    add_sub(conn)
    add_sub(conn, ENDPOINT + "2")
    add_game(conn)
    add_game(conn, "g2", "BOS", "NYK", TIP + dt.timedelta(hours=2), 0.5)             # rivals, even odds: the top game
    for hour in range(-6, 8):                                                     # the whole evening, two runs an hour
        for minute in (10, 40):
            push.run(conn, TIP + dt.timedelta(hours=hour, minutes=minute))
    assert sorted(c[0] for c in pushes.calls) == [ENDPOINT, ENDPOINT + "2"]
    assert all("Celtics at Knicks" in c[1] and "/predict/g2" in c[1] for c in pushes.calls)
    assert stored(conn, "bool_and(last_success_at IS NOT NULL)") == (True,)
    conn.execute("UPDATE live.game SET game_date = game_date + 1, tipoff = tipoff + interval '1 day'")
    assert push.run(conn, NOW + dt.timedelta(days=1)) == {"game": "g2", "due": 2, "sent": 2}


@pytest.mark.parametrize("minutes,sent", [(150, 0), (91, 0), (90, 1), (30, 1), (0, 0), (-10, 0)])
def test_it_goes_out_shortly_before_the_first_tipoff(conn, vapid, pushes, minutes, sent):
    add_sub(conn)
    add_game(conn)
    push.run(conn, TIP - dt.timedelta(minutes=minutes))
    assert len(pushes.calls) == sent


def test_an_hourly_run_always_hits_the_window():
    for first in range(0, 60, 5):
        left = [dt.timedelta(minutes=first - 10 + 60 * h) for h in range(-1, 5)]      # the cron runs at :10
        assert any(dt.timedelta(minutes=30) <= x <= push.LEAD for x in left)


def test_the_top_game_is_the_home_pages(conn, client, monkeypatch):
    from ballstats import api

    conn.execute("INSERT INTO feat.team_profile VALUES ('2026-27', 'LAL', 86), ('2026-27', 'DAL', 70), ('2026-27', 'UTA', 80),"
                 " ('2026-27', 'OKC', 88)")
    for i, (a, h, p) in enumerate([("LAL", "DAL", 0.4), ("BOS", "NYK", 0.7), ("UTA", "OKC", 0.55), ("MIA", "ORL", 0.5)]):
        add_game(conn, f"g{i}", a, h, home_win=p)
    api._featured.cache_clear()
    monkeypatch.setattr(api, "_featured_lock", None)
    assert push.top_game(conn, DAY)["game_id"] == api._featured(DAY, 0)["game_id"]
    api._featured.cache_clear()


def test_a_day_without_games_sends_nothing(conn, vapid, pushes):
    add_sub(conn)
    assert "skipped" in push.run(conn, NOW) and not pushes.calls


@pytest.mark.parametrize("status", [404, 410])
def test_a_gone_device_is_deleted(conn, vapid, pushes, status):
    add_sub(conn)
    add_game(conn)
    pushes.status = status
    assert push.run(conn, NOW)["sent"] == 0
    assert stored(conn) == (0,) and conn.execute("SELECT count(*) FROM live.push_log").fetchone() == (0,)


def test_failures_are_retried_and_the_fifth_in_a_row_deletes(conn, vapid, pushes):
    add_sub(conn)
    add_game(conn)
    for n, status in enumerate((500, None, 429, 403), 1):
        pushes.status = status
        assert push.run(conn, NOW)["sent"] == 0 and stored(conn, "failure_count") == (n,)
    pushes.status = 201
    assert push.run(conn, NOW)["sent"] == 1 and stored(conn, "failure_count") == (0,)       # retried; a success resets
    conn.execute("UPDATE live.push_subscriptions SET failure_count = 4")
    pushes.status = 500
    assert push.send_test(conn, ENDPOINT) == "failed" and stored(conn) == (0,)


def test_a_test_push_goes_to_the_named_device_only(conn, vapid, pushes):
    add_sub(conn)
    add_sub(conn, ENDPOINT + "2")
    assert push.send_test(conn, ENDPOINT) == "ok"
    assert [c[0] for c in pushes.calls] == [ENDPOINT] and pushes.calls[0][2]["vapid_claims"] == {"sub": "mailto:test@example.com"}
    assert conn.execute("SELECT count(*) FROM live.push_log").fetchone() == (0,)
    with pytest.raises(ValueError):
        push.send_test(conn, ENDPOINT + "3")
