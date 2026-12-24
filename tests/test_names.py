"""Every player on a page has a name or a placeholder, never his numeric id (names.py)."""
from ballstats import api, live, names, seo

ROOKIE, NOBODY = 1643721, 1999999


class FakeConn:
    """Tables as {name: {player_id: name}}; a table left out does not exist."""

    def __init__(self, tables):
        self.tables, self.asked = tables, []

    def cursor(self, **kw):
        return self

    __enter__ = lambda self: self
    __exit__ = lambda self, *a: False

    def execute(self, sql, params):
        if "to_regclass" in sql:
            self.rows = [(params[0] if params[0] in self.tables else None,)]
        else:
            table = next(t for t, _ in names.SOURCES if f"FROM {t}" in sql)
            self.asked.append(table)
            self.rows = [(i, n) for i, n in self.tables[table].items() if i in params[0]]
        return self

    fetchone = lambda self: self.rows[0]
    fetchall = lambda self: self.rows


def test_rookie_below_the_minutes_cutoff_is_named_from_the_box_totals():
    conn = FakeConn({"feat.player_stats": {1: "A"}, "feat.player_season_box": {1: "Old A", ROOKIE: "Rookie Name"}, "core.player": {}})
    assert names.lookup(conn, [1, ROOKIE, NOBODY, None]) == {1: "A", ROOKIE: "Rookie Name"}


def test_fill_only_asks_when_a_name_is_missing():
    conn = FakeConn({"feat.player_season_box": {ROOKIE: "Rookie Name"}})
    assert names.fill(conn, [{"player_id": 1, "name": "A"}]) and not conn.asked
    rows = names.fill(conn, [{"player_id": ROOKIE, "name": None}, {"player_id": NOBODY, "name": None}])
    assert [r["name"] for r in rows] == ["Rookie Name", None]


def test_player_index_matches_box_names_of_deep_bench_players():
    class Conn:
        def execute(self, sql, params=()):
            self.sql = sql
            return self

        fetchone = lambda self: ("feat.player_season_box",)
        fetchall = lambda self: [(ROOKIE, "Rookie Name", "2026-27")] if "feat.player_season_box" in self.sql else []
    assert live.player_index(Conn()) == {"rookie name": ROOKIE}


def test_roster_never_shows_an_id(monkeypatch):
    def q(sql, params=()):
        if "feat.team_profile p" in sql:
            return [{"ovr": 80, "off": 80, "def": 80}]
        if "FROM live.player_game" in sql:
            return [{"player_id": i, "name": None, "gp": 1, "min": 5, "pts": 2, "reb": 1, "ast": 0} for i in (ROOKIE, NOBODY)]
        if "unnest" in sql:
            return [{"player_id": i, "name": None, "final_team": None, "minutes": None, "gp": None, "ovr": 70} for i in (ROOKIE, NOBODY)]
        return []

    class Pool:
        connection = lambda self: FakeConn({"feat.player_season_box": {ROOKIE: "Rookie Name"}})
    monkeypatch.setattr(api, "q", q)
    monkeypatch.setattr(api, "pool", Pool())
    monkeypatch.setattr(api, "default_season", lambda: "2026-27")
    monkeypatch.setattr(api, "injuries_now", lambda: {ROOKIE: {"player_id": ROOKIE, "status": "Questionable", "game": {"opp": "BOS"}}})
    monkeypatch.setattr(api.team_model, "injury_availability", lambda conn: {ROOKIE: 0.95})
    view = api.team_page("LAL", "2026-27")
    assert [r["name"] for r in view["roster"]] == ["Rookie Name", None]
    assert [(r["avail"], (r["injury"] or {}).get("status")) for r in view["roster"]] == [(0.95, "Questionable"), (1.0, None)]
    for lang, unknown in (("en", "Unknown player"), ("zh", "未知球员")):
        body = seo.team(lang, "2026-27", False, view).body
        assert "Rookie Name" in body and unknown in body and f">{NOBODY}<" not in body
    assert seo.player_name("1643721", "en") == "Unknown player"
