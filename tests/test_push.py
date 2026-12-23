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


def game(gid="g1", away="LAL", home="DAL", home_win=0.4, ai=(), injuries=(), tip=TIP):
    return {"game_id": gid, "tipoff": tip, "home": home, "away": away, "home_win": home_win, "ai": list(ai),
            "injuries": list(injuries)}


SLATE = [game(), game("g2", "BOS", "NYK", 0.52), game("g3", "MIA", "ORL", 0.45, ["ORL", "ORL", "MIA"]), game("g4", "UTA", "OKC", 0.91)]


def body_of(teams=(), lang="en", games=SLATE):
    return push.compose(lang, set(teams), games, NOW).body.split("\n")


# --- the text ---

def test_the_day_in_one_notification():
    m = push.compose("en", set(), SLATE, NOW)
    assert (m.title, m.url, m.ttl) == ("4 games tonight: picks and what to watch", "/predict", 3000)
    assert m.body.split("\n") == ["Split: Heat at Magic, Heat 55%, most AI models say Magic", "Closest: Celtics at Knicks, Knicks 52%",
                                  "Surest: Jazz at Thunder, Thunder 91%"]
    m = push.compose("zh", set(), SLATE, NOW)
    assert (m.title, m.url) == ("今晚 4 场比赛：预测和看点", "/predict?lang=zh")
    assert m.body.split("\n") == ["分歧：热火 @ 魔术，热火胜率 55%，多数 AI 看好魔术", "最接近：凯尔特人 @ 尼克斯，尼克斯胜率 52%",
                                  "最有把握：爵士 @ 雷霆，雷霆胜率 91%"]


def test_followed_teams_come_first():
    assert body_of(["LAL"])[0] == "Lakers at Mavericks, Lakers 60%"
    assert [x.split(":")[0] for x in body_of(["LAL", "OKC"])] == ["Lakers at Mavericks, Lakers 60%", "Jazz at Thunder, Thunder 91%", "Split"]
    assert body_of(["DEN"]) == body_of()                    # not playing today


def test_each_game_is_named_once_and_small_days_work():
    for n in range(1, 5):
        lines = body_of(games=SLATE[:n])
        assert len(lines) == min(n, 3)
        assert len({x.split(", ")[0].split(": ")[-1] for x in lines}) == len(lines)
    noon = dt.datetime(2026, 12, 25, 17, 0, tzinfo=UTC)
    assert push.compose("en", set(), [game(tip=noon)], noon - dt.timedelta(minutes=50)).title == "1 game today: picks and what to watch"
    assert push.compose("zh", set(), [game(tip=noon)], noon - dt.timedelta(minutes=50)).title == "今天 1 场比赛：预测和看点"


def test_only_the_closest_game_is_called_that():
    games = [game("a", "LAL", "DAL", 0.51, ["LAL"]), game("b", "BOS", "NYK", 0.6), game("c", "UTA", "OKC", 0.9)]
    assert body_of(games=games) == ["Split: Lakers at Mavericks, Mavericks 51%, most AI models say Lakers",
                                    "Surest: Jazz at Thunder, Thunder 90%", "Celtics at Knicks, Knicks 60%"]


def test_a_missing_star_is_mentioned():
    out = [{"name": "Role Player", "ovr": 74, "available": 0}, {"name": "Big Star", "ovr": 91, "available": 0},
           {"name": "Bigger Star", "ovr": 95, "available": 1}]
    assert body_of(games=[game(injuries=out)]) == ["Lakers at Mavericks, Lakers 60%, Big Star out"]
    assert body_of(lang="zh", games=[game(injuries=out)]) == ["湖人 @ 独行侠，湖人胜率 60%，Big Star 缺阵"]
    assert body_of(games=[game(injuries=out[:1])]) == ["Lakers at Mavericks, Lakers 60%"]


def test_a_tied_vote_is_no_split():
    assert not push.is_split(game(ai=["LAL", "DAL"])) and not push.is_split(game())
    assert push.is_split(game(ai=["DAL", "DAL", "LAL"])) and not push.is_split(game(ai=["LAL"]))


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


def add_game(c, gid="g1", away="LAL", home="DAL", tip=TIP):
    for team, opp, is_home in ((home, away, True), (away, home, False)):
        c.execute("INSERT INTO live.game (season, season_type, game_id, team, opp, home, tipoff, game_date, completed)"
                  " VALUES ('2026-27', 2, %s, %s, %s, %s, %s, %s, false)", (gid, team, opp, is_home, tip, DAY))
    c.execute("INSERT INTO live.prediction_snapshot (game_id, snapshot_date, game_date, season, home, away, margin, home_win,"
              " components, inputs, injuries, prediction) VALUES (%s, %s, %s, '2026-27', %s, %s, -3, 0.4, '{}', '{}', '[]', '{}')",
              (gid, DAY, DAY, home, away))


def add_sub(c, teams=(), endpoint=ENDPOINT):
    c.execute("INSERT INTO live.push_subscriptions (endpoint, p256dh, auth, followed_teams, created_at)"
              " VALUES (%s, %s, %s, %s, %s)", (endpoint, P256DH, AUTH, list(teams), TIP - dt.timedelta(days=9)))


def stored(c, columns="count(*)"):
    return c.execute(f"SELECT {columns} FROM live.push_subscriptions").fetchone()


def test_subscribe_update_and_unsubscribe(client, conn, vapid):
    assert client.get("/api/push/vapid-public-key").json() == {"public_key": vapid}
    r = client.post("/api/push/subscribe", json=body(followed_teams=["LAL", "BOS", "LAL"], language="zh"))
    assert r.json() == {"language": "zh", "followed_teams": ["BOS", "LAL"]}
    conn.execute("UPDATE live.push_subscriptions SET failure_count = 3")
    # Without teams the stored ones stay; an empty list clears them.
    assert client.post("/api/push/subscribe", json=body()).json() == {"language": "en", "followed_teams": ["BOS", "LAL"]}
    assert stored(conn, "count(*), max(failure_count)") == (1, 0)
    assert client.post("/api/push/subscribe", json=body(followed_teams=[])).json()["followed_teams"] == []
    assert client.post("/api/push/unsubscribe", json={"endpoint": ENDPOINT}).json() == {"removed": 1}
    assert client.post("/api/push/unsubscribe", json={"endpoint": ENDPOINT}).json() == {"removed": 0}
    assert stored(conn) == (0,)


def test_bad_subscriptions_are_refused(client, conn, monkeypatch):
    bad = [body(endpoint="https://example.com/x"), body(keys={"p256dh": "AAAA", "auth": AUTH}), body(followed_teams=["XYZ"]),
           body(language="fr"), body(followed_teams=["LAL"] * 31), {"endpoint": ENDPOINT}]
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
    add_sub(conn, ["LAL"])
    add_sub(conn, [], ENDPOINT + "2")
    add_game(conn)
    add_game(conn, "g2", "BOS", "NYK", TIP + dt.timedelta(hours=2))
    for hour in range(-6, 8):                                                     # the whole evening, two runs an hour
        for minute in (10, 40):
            push.run(conn, TIP + dt.timedelta(hours=hour, minutes=minute))
    assert sorted(c[0] for c in pushes.calls) == [ENDPOINT, ENDPOINT + "2"]
    assert all("2 games tonight" in c[1] for c in pushes.calls)
    assert stored(conn, "bool_and(last_success_at IS NOT NULL)") == (True,)
    conn.execute("UPDATE live.game SET game_date = game_date + 1, tipoff = tipoff + interval '1 day'")
    assert push.run(conn, NOW + dt.timedelta(days=1)) == {"due": 2, "sent": 2}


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
    add_sub(conn, [], ENDPOINT + "2")
    assert push.send_test(conn, ENDPOINT) == "ok"
    assert [c[0] for c in pushes.calls] == [ENDPOINT] and pushes.calls[0][2]["vapid_claims"] == {"sub": "mailto:test@example.com"}
    assert conn.execute("SELECT count(*) FROM live.push_log").fetchone() == (0,)
    with pytest.raises(ValueError):
        push.send_test(conn, ENDPOINT + "3")
