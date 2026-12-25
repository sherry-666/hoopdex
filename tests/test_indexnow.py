"""Telling search engines about changed pages (indexnow.py)."""
import datetime as dt

import pytest

from ballstats import indexnow


class Conn:
    """The three statements run() makes, on lists instead of a database."""
    def __init__(self, games):
        self.games, self.log = games, []

    def execute(self, sql, params=None):
        self.rows = self.games if "prediction_snapshot" in sql else list(self.log)
        return self

    def fetchall(self):
        return self.rows

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def executemany(self, sql, rows):
        self.log += rows


class Session:
    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def post(self, url, timeout, json):
        self.sent.append((url, json))
        return self

    def raise_for_status(self):
        if self.fail:
            raise RuntimeError("503")


@pytest.fixture
def live_site(monkeypatch):
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_NAME", "production")
    monkeypatch.setattr(indexnow.config, "SITE_URL", "https://h")


def test_sends_nothing_from_a_developers_machine(monkeypatch):
    monkeypatch.delenv("RAILWAY_ENVIRONMENT_NAME", raising=False)
    s = Session()
    assert "off" in indexnow.run(Conn([("1", False)]), s) and not s.sent


def test_each_change_is_sent_once_in_both_languages(live_site):
    conn, s = Conn([("1", False)]), Session()
    indexnow.run(conn, s)
    url, body = s.sent[0]
    assert url == indexnow.ENDPOINT and body["host"] == "h" and body["keyLocation"] == f"https://h/{indexnow.KEY}.txt"
    assert {"https://h/predict/1", "https://h/predict/1?lang=zh", "https://h/predict"} <= set(body["urlList"])
    assert indexnow.run(conn, s) == "nothing new" and len(s.sent) == 1
    conn.games = [("1", True)]            # the final score changes the page
    indexnow.run(conn, s)
    assert s.sent[1][1]["urlList"] == ["https://h/predict/1?lang=zh", "https://h/predict/1"]


def test_a_refused_send_is_tried_again(live_site):
    conn = Conn([("1", False)])
    with pytest.raises(RuntimeError):
        indexnow.run(conn, Session(fail=True))
    assert not conn.log


def test_pages_about_today_change_daily():
    a, b = (indexnow.changed([], dt.date(2026, 12, d)) for d in (24, 25))
    assert not set(a) & set(b)


def test_head_is_answered_like_get_and_the_key_is_shown():
    from fastapi.testclient import TestClient

    from ballstats import api
    client = TestClient(api.app)          # not entered: no database
    assert client.get(f"/{indexnow.KEY}.txt").text == indexnow.KEY
    assert client.head("/robots.txt").status_code == 200
    assert client.get("/api/nothing-here").headers["X-Robots-Tag"] == "noindex"
