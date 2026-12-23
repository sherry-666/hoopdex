"""Player names by NBA id, from every table that stores one.

No single table has everybody. `core.player` is filled by the local `parse` command, so this season's rookies are missing
from it on the server. `feat.player_stats` keeps only players above a minutes cutoff that rises through the season, so a
deep-bench rookie is in it in October and gone by December, while his October box scores stay in live.player_game. The
league-wide box totals (`feat.player_season_box`) have no cutoff and name everyone who has played.
"""

from psycopg.rows import tuple_row

# (table, column that orders its rows, newest last); earlier tables win.
SOURCES = (("feat.player_stats", "season"), ("feat.player_season_box", "season"), ("feat.player_rating", "season"),
           ("core.player", "last_season"), ("live.injury", "updated_at"))


def lookup(conn, ids) -> dict[int, str]:
    """player id -> name for those ids any table knows; an unknown id is simply absent."""
    missing, found = {int(i) for i in ids if i is not None}, {}
    with conn.cursor(row_factory=tuple_row) as cur:   # the web pool's connections hand out dict rows
        for table, order in SOURCES:
            if not missing:
                break
            if cur.execute("SELECT to_regclass(%s)", (table,)).fetchone()[0] is None:
                continue
            rows = cur.execute(f"SELECT DISTINCT ON (player_id) player_id, name FROM {table}"
                               f" WHERE player_id = ANY(%s) AND name <> '' ORDER BY player_id, {order} DESC NULLS LAST",
                               (list(missing),)).fetchall()
            found.update(rows)
            missing -= found.keys()
    return found


def fill(conn, rows: list[dict]) -> list[dict]:
    """Give the rows that came back without a name the one another table has; None if there is none anywhere."""
    gaps = [r for r in rows if not r.get("name")]
    if gaps:
        found = lookup(conn, {r["player_id"] for r in gaps})
        for r in gaps:
            r["name"] = found.get(r["player_id"])
    return rows
