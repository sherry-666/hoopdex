"""Web push: who gets what (push.plan), the subscription API, and what a failed send does (pywebpush is mocked).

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


def game(gid="g1", away="LAL", home="DAL", tip=TIP, day=DAY, score=None, home_win=0.4):
    return {"game_id": gid, "game_date": day, "tipoff": tip, "home": home, "away": away, "completed": score is not None,
            "away_score": score and score[0], "home_score": score and score[1], "home_win": home_win}


def sub(i=1, teams=(), lang="en", created=TIP - dt.timedelta(days=9)):
    return {"id": i, "language": lang, "followed_teams": list(teams), "created_at": created}


def hurt(pid, team="LAL", status="Out"):
    return {"player_id": pid, "name": f"Player {chr(64 + pid)}", "team": team, "status": status}


def keys(messages, i=1):
    return [m.keys for m in messages.get(i, [])]


# --- the rules ---

def test_the_daily_note_goes_to_everyone_once_shortly_before_the_first_tipoff():
    games = [game(), game("g2", "BOS", "NYK", TIP + dt.timedelta(hours=2))]
    out, _ = push.plan([sub(), sub(2, ["MIA"], "zh")], games, [], {}, {}, NOW)
    assert keys(out) == keys(out, 2) == [(f"daily:{DAY}",)]
    assert (out[1][0].title, out[1][0].url) == ("2 games tonight", "/predict")
    assert (out[2][0].title, out[2][0].url) == ("今晚 2 场比赛", "/predict?lang=zh")
    assert push.plan([sub()], games, [], {1: {f"daily:{DAY}"}}, {1: 1}, NOW) == ({}, {})


@pytest.mark.parametrize("minutes,sent", [(150, 0), (91, 0), (90, 1), (30, 1), (0, 0), (-10, 0)])
def test_the_daily_window(minutes, sent):
    out, _ = push.plan([sub()], [game()], [], {}, {}, TIP - dt.timedelta(minutes=minutes))
    assert len(out.get(1, [])) == sent


@pytest.mark.parametrize("minute", range(0, 60, 5))
def test_an_hourly_run_always_hits_the_daily_window(minute):
    tip = TIP + dt.timedelta(minutes=minute)
    runs = [TIP - dt.timedelta(hours=h) + dt.timedelta(minutes=10) for h in range(-1, 5)]
    assert any(push.plan([sub()], [game(tip=tip)], [], {}, {}, r)[0] for r in runs)


def test_an_afternoon_first_game_is_today_and_no_games_means_nothing():
    tip = dt.datetime(2026, 12, 23, 17, 0, tzinfo=UTC)
    out, _ = push.plan([sub()], [game(tip=tip)], [], {}, {}, tip - dt.timedelta(minutes=50))
    assert out[1][0].title == "1 game today"
    assert push.plan([sub()], [], [], {}, {}, NOW) == ({}, {})


def test_only_a_change_since_the_last_report_is_injury_news():
    now = [hurt(1), hurt(2), hurt(3, status="Doubtful"), hurt(4, status="Questionable"), hurt(5)]
    new = push.new_injuries(now, {1: "Out", 2: "Questionable", 5: "Doubtful"})
    assert [i["player_id"] for i in new] == [2, 3]
    assert push.new_injuries(now, None) == []


def test_injuries_reach_followers_once_per_player_and_game():
    early = TIP - dt.timedelta(hours=6)
    subs = [sub(1, ["LAL"]), sub(2, ["BOS"]), sub(3)]
    out, _ = push.plan(subs, [game()], [hurt(1), hurt(2, status="Doubtful")], {}, {}, early)
    assert list(out) == [1] and keys(out) == [("injury:g1:1", "injury:g1:2")]
    m = out[1][0]
    assert (m.title, m.url) == ("Lakers injury update", "/predict/g1")
    assert m.body == "Player A out, Player B doubtful. Lakers at Mavericks today"
    seen = {1: {"injury:g1:1", "injury:g1:2"}}
    out, _ = push.plan(subs, [game()], [hurt(1), hurt(2), hurt(3)], seen, {1: 1}, early)
    assert keys(out) == [("injury:g1:3",)]
    assert push.plan(subs, [game()], [hurt(1)], {}, {}, TIP + dt.timedelta(minutes=5))[0] == {}      # tipped off


def test_injury_text_in_chinese():
    out, _ = push.plan([sub(1, ["LAL", "DAL"], "zh")], [game()], [hurt(i) for i in range(1, 6)] + [hurt(6, "DAL")], {}, {},
                       TIP - dt.timedelta(hours=6))
    assert out[1][0].title == "湖人、独行侠伤病更新"
    assert out[1][0].body.endswith("Player D 伤停 等 6 人。今天 湖人 @ 独行侠")


def test_results_say_whether_the_locked_pick_was_right():
    late = TIP + dt.timedelta(hours=3)
    out, _ = push.plan([sub(1, ["DAL"]), sub(2, ["LAL"], "zh"), sub(3, ["BOS"])], [game(score=(112, 105))], [], {}, {}, late)
    assert sorted(out) == [1, 2]
    assert out[1][0].title == "Right ✓ Lakers 112–105 Mavericks" and "Lakers at 60%" in out[1][0].body
    assert out[2][0].title == "猜对 ✓ 湖人 112–105 独行侠" and out[2][0].url == "/predict/g1?lang=zh"
    out, _ = push.plan([sub(1, ["DAL"])], [game(score=(99, 105))], [], {}, {}, late)
    assert out[1][0].title.startswith("Wrong ×")
    assert push.plan([sub(1, ["DAL"])], [game(score=(99, 105))], [], {1: {"result:g1"}}, {}, late) == ({}, {})
    # Old results, and ones from before the sign-up, are not news.
    assert push.plan([sub(1, ["DAL"])], [game(score=(99, 105))], [], {}, {}, TIP + dt.timedelta(hours=13)) == ({}, {})
    assert push.plan([sub(1, ["DAL"], created=late)], [game(score=(99, 105))], [], {}, {}, late) == ({}, {})


def test_no_more_than_three_a_day():
    late = TIP + dt.timedelta(hours=3)
    teams = ["LAL", "BOS", "MIA", "DEN"]
    done = [game(f"g{i}", t, h, score=(100, 90)) for i, (t, h) in enumerate(zip(teams, ["DAL", "NYK", "ORL", "UTA"]))]
    out, dropped = push.plan([sub(1, teams)], done, [], {}, {}, late)
    assert len(out[1]) == 3 and keys(dropped) == [("result:g3",)]
    out, dropped = push.plan([sub(1, teams)], done, [], {}, {1: 2}, late)
    assert len(out[1]) == 1 and len(dropped[1]) == 3


def test_a_place_is_kept_for_the_days_predictions():
    games = [game(), game("g2", "BOS", "NYK"), game("g3", "MIA", "ORL")]
    news = [hurt(1), hurt(2, "BOS"), hurt(3, "MIA")]
    s = [sub(1, ["LAL", "BOS", "MIA"])]
    out, dropped = push.plan(s, games, news, {}, {}, TIP - dt.timedelta(hours=6))
    assert len(out[1]) == 2 and len(dropped[1]) == 1
    seen = {1: {k for m in out[1] + dropped[1] for k in m.keys}}
    out, dropped = push.plan(s, games, news, seen, {1: 2}, NOW)
    assert keys(out) == [(f"daily:{DAY}",)] and not dropped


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
        for f in ("007_live.sql", "012_prediction_snapshot.sql", "015_injury_history.sql", "017_push.sql", "017_push.sql"):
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


def add_game(c, gid="g1", away="LAL", home="DAL", tip=TIP, score=None):
    for team, opp, is_home, a, b in ((home, away, True, 1, 0), (away, home, False, 0, 1)):
        c.execute("INSERT INTO live.game (season, season_type, game_id, team, opp, home, tipoff, game_date, completed, team_score,"
                  " opp_score) VALUES ('2026-27', 2, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                  (gid, team, opp, is_home, tip, DAY, bool(score), score and score[a], score and score[b]))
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


def test_a_day_of_runs_sends_each_thing_once(conn, vapid, pushes):
    add_sub(conn, ["LAL"])
    add_sub(conn, [], ENDPOINT + "2")
    add_game(conn)
    conn.execute("INSERT INTO live.injury_history VALUES (%s, 1, 11, 'Out')", (DAY - dt.timedelta(days=1),))
    conn.execute("INSERT INTO live.injury (espn_id, player_id, name, team, status) VALUES (1, 11, 'Old News', 'LAL', 'Out'),"
                 " (2, 12, 'New Name', 'LAL', 'Doubtful'), (3, 13, 'Other Team', 'DAL', 'Out')")
    early = TIP - dt.timedelta(hours=6)
    assert push.run(conn, early) == {"subscriptions": 2, "due": 1, "sent": 1, "over_limit": 0}
    assert "New Name" in pushes.calls[0][1] and "Old News" not in pushes.calls[0][1]
    assert push.run(conn, early + dt.timedelta(hours=1))["due"] == 0
    assert push.run(conn, NOW)["sent"] == 2 and push.run(conn, NOW)["due"] == 0
    conn.execute("UPDATE live.game SET completed = true, team_score = CASE WHEN home THEN 105 ELSE 112 END,"
                 " opp_score = CASE WHEN home THEN 112 ELSE 105 END")
    late = TIP + dt.timedelta(hours=3)
    assert push.run(conn, late)["sent"] == 1 and "Right ✓ Lakers 112–105 Mavericks" in pushes.calls[-1][1]
    assert push.run(conn, late)["due"] == 0
    assert len(pushes.calls) == 4 and stored(conn, "bool_and(last_success_at IS NOT NULL)") == (True,)


def test_the_limit_holds_across_runs(conn, vapid, pushes):
    add_sub(conn, ["LAL", "BOS", "MIA", "DEN"])
    pairs = [("LAL", "DAL"), ("BOS", "NYK"), ("MIA", "ORL"), ("DEN", "UTA")]
    for i, (a, h) in enumerate(pairs[:2]):
        add_game(conn, f"g{i}", a, h, score=(100, 90))
    late = TIP + dt.timedelta(hours=3)
    assert push.run(conn, late)["sent"] == 2
    for i, (a, h) in enumerate(pairs[2:], 2):
        add_game(conn, f"g{i}", a, h, score=(100, 90))
    assert push.run(conn, late)["over_limit"] == 1
    # Dropped for good: a new day does not bring yesterday's leftovers.
    assert push.run(conn, late + dt.timedelta(hours=3))["due"] == 0
    assert len(pushes.calls) == 3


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
