"""Daily refresh of what changes between model runs: finished games and the injury report.

Both come from ESPN's public JSON. Access can be intermittent, so this runs
as a Railway cron job. Players are matched to NBA ids by name. Ratings, roles and the other `feat`
tables are not touched; they still come from the local collection + `roles` / `ratings` pipeline.
"""

import base64
import binascii
import datetime as dt
import gzip
import json
import os
import logging
import re
import time
import unicodedata
from zoneinfo import ZoneInfo

import requests
from psycopg.rows import dict_row, tuple_row
from psycopg.types.json import Jsonb

from ballstats.cli import current_season

log = logging.getLogger("ballstats.live")

BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
EASTERN = ZoneInfo("America/New_York")
# ESPN's team abbreviations that differ from stats.nba.com's.
TEAM_ABBR = {"NJ": "NJN", "UTAH": "UTA", "NO": "NOP", "NY": "NYK", "SA": "SAS", "GS": "GSW", "WSH": "WAS"}
BACKFILL_DAYS = 45
SUFFIXES = {"jr", "sr", "ii", "iii", "iv"}

session = requests.Session()
session.headers["User-Agent"] = "Mozilla/5.0 (compatible; ballstats)"


def fetch(url: str, label: str, **params) -> dict:
    """GET with a few retries for network errors and 5xx. A 403 or 429 means ESPN is turning us away (it has done so
    for hours at a time, e.g. Dec 13 and Dec 19 2026); asking again within seconds does not help, so give up at once and
    let the next hourly run try."""
    last: Exception | None = None
    for attempt in range(4):
        try:
            res = session.get(url, params=params, timeout=30)
            if res.status_code in (403, 429):
                raise RuntimeError(f"ESPN {label} refused: HTTP {res.status_code}")
            res.raise_for_status()
            return res.json()
        except requests.RequestException as e:
            last = e
            time.sleep(2 ** attempt)
    raise RuntimeError(f"ESPN {label} failed: {last}")


def get_json(path: str, **params) -> dict:
    return fetch(f"{BASE}/{path}", path, **params)


def norm(name: str) -> str:
    """'Jaren Jackson Jr.' -> 'jaren jackson'; accents, dots and suffixes dropped."""
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    words = re.sub(r"[^a-z0-9 ]", " ", s.replace("'", "")).split()
    return " ".join(w for w in words if w not in SUFFIXES)


def player_index(conn) -> dict[str, int]:
    """Normalized name -> NBA player id. Same-name players resolve to the one who played last."""
    # The box totals have no minutes cutoff, so they also name this season's deep bench (feat.player_stats drops them).
    box = conn.execute("SELECT to_regclass('feat.player_season_box')").fetchone()[0]
    rows = conn.execute(
        """
        SELECT player_id, name, coalesce(last_season, '') FROM core.player
        UNION ALL
        SELECT DISTINCT player_id, name, season FROM feat.player_stats WHERE season <> 'career'
        """ + (" UNION ALL SELECT player_id, name, season FROM feat.player_season_box" if box else "")).fetchall()
    best: dict[str, tuple[str, int]] = {}
    for pid, name, last in rows:
        key = norm(name)
        if key not in best or last > best[key][0]:
            best[key] = (last, pid)
    return {k: v[1] for k, v in best.items()}


def abbr(team: str) -> str:
    return TEAM_ABBR.get(team, team)


def parse_ts(s: str | None) -> dt.datetime | None:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def update_injuries(conn, index: dict[str, int], *, report=None) -> tuple[int, list[str]]:
    """Replace the injury report with ESPN's current one."""
    rows, unmatched = [], []
    for team in (get_json("injuries")["injuries"] if report is None else report):
        for inj in team["injuries"]:
            ath, det = inj["athlete"], inj.get("details") or {}
            pid = index.get(norm(ath["displayName"]))
            if pid is None:
                unmatched.append(ath["displayName"])
            rows.append((int(inj["id"]), pid, ath["displayName"],
                         abbr(ath.get("team", {}).get("abbreviation", "")), inj["status"], det.get("type"),
                         det.get("detail"), det.get("side"), det.get("returnDate"),
                         inj.get("shortComment"), inj.get("longComment"), parse_ts(inj.get("date"))))
    if not rows:
        raise RuntimeError("ESPN returned an empty injury report; keeping the old one")
    write_injuries(conn, rows)
    return len(rows), unmatched


def nba_team_names() -> dict[str, str]:
    """Full team name as the NBA injury report writes it -> abbreviation."""
    from nba_api.stats.static import teams as nba_teams

    names = {t["full_name"]: t["abbreviation"] for t in nba_teams.get_teams()}
    names["LA Clippers"] = names.get("Los Angeles Clippers", "LAC")
    return names


def update_official(conn, index: dict[str, int], now: dt.datetime | None = None) -> tuple[list[str], dict]:
    """Store the NBA's official injury report (nba_injury.py) in live.injury_report: each team's list for each game in
    it that has not tipped off yet, so what stays is the last one before the game. Returns the names without an NBA id
    and what was stored."""
    from ballstats import nba_injury

    pdf, published, url = nba_injury.latest(session, now)
    name = url.rsplit("/", 1)[-1]
    rows, pending = nba_injury.parse(pdf, nba_team_names())
    if not rows and not pending:
        log.error("NBA report %s gave no rows; its first lines:\n%s", name, nba_injury.describe(pdf))
        raise RuntimeError(f"NBA report {name} gave no rows; keeping the stored lists")
    unmatched, teams = [], 0
    for (day, team), players in nba_injury.filings(rows, pending).items():
        for p in players:
            key = norm(p["name"])
            p["player_id"] = index.get(nba_injury.SPELLING.get(key, key))
            if p["player_id"] is None and not p["reason"].startswith(nba_injury.G_LEAGUE):
                unmatched.append(p["name"])
        teams += conn.execute(
            "INSERT INTO live.injury_report (game_date, team, published_at, players) SELECT %s, %s, %s, %s WHERE EXISTS ("
            " SELECT FROM live.game WHERE team = %s AND game_date = %s AND NOT completed AND tipoff > now())"
            " ON CONFLICT (game_date, team) DO UPDATE SET published_at = excluded.published_at, players = excluded.players"
            " WHERE injury_report.published_at <= excluded.published_at",
            (day, team, published, Jsonb(players), team, day)).rowcount
    return unmatched, {"report": name, "teams": teams, "pending": sorted({str(r["team"]) for r in pending})}


OUT = ("Out", "Suspension")   # ESPN's statuses for a player who is not playing


def merged(espn: list[dict], filed: list[dict] | None, day: dt.date) -> list[dict]:
    """A team's injury list for its game on `day`. Once the team has filed in the NBA's official report (`filed`, the
    players of live.injury_report; None = not yet) that is the list: whoever is on it has that status, the rest play.
    ESPN's entries (`espn`, rows of live.injury) add the return date and the notes where they agree with it, and the
    players ESPN has out beyond the game whom the report leaves out (2 of 24 such players played, Oct 20 - Dec 23, 2026).
    Entries from the report have official=True and its reason."""
    from ballstats import nba_injury

    if filed is None:
        return espn

    def gone(e):
        return e["status"] in OUT and not (e["return_date"] and e["return_date"] <= day)

    known = {norm(e["name"]): e for e in espn}
    by_id = {e["player_id"]: norm(e["name"]) for e in espn if e["player_id"]}
    out = []
    for p in filed:
        e = known.pop(by_id.get(p["player_id"], norm(p["name"])), None) or {}
        agree = bool(e) and gone(e) == (p["status"] == "Out")
        entry = {**e, "player_id": p["player_id"], "name": e.get("name") or p["name"], "status": p["status"],
                 "return_date": e["return_date"] if agree and p["status"] == "Out" else None,
                 "official": True, "reason": nba_injury.short(p["reason"])}
        if not agree:   # written about something else, or before the team decided
            entry.update({k: None for k in ("short_comment", "long_comment") if k in entry})
        out.append(entry)
    return out + [e for e in known.values() if gone(e)]


def official_lists(conn, games: list[tuple[str, dt.date]]) -> dict[tuple[str, dt.date], tuple[list[dict], dt.datetime]]:
    """(team, game date) -> the players it listed and when the report was published, for the teams that have filed."""
    wanted = set(games)
    cur = conn.cursor(row_factory=tuple_row)
    cur.execute("SELECT team, game_date, players, published_at FROM live.injury_report WHERE game_date = ANY(%s)",
                (sorted({day for _, day in wanted}),))
    return {(team, day): (players, at) for team, day, players, at in cur if (team, day) in wanted}


ESPN_ENTRY = ("player_id, name, team, status, body_part, detail, side, return_date, short_comment, long_comment,"
              " reported_at, updated_at")


def game_injuries(conn, team: str, day: dt.date) -> tuple[list[dict], dt.datetime | None]:
    """The team's injury list for its game on `day` (merged), and when the official report behind it was published:
    None while the list is ESPN's."""
    cur = conn.cursor(row_factory=dict_row)
    espn = cur.execute(f"SELECT {ESPN_ENTRY} FROM live.injury WHERE team = %s", (team,)).fetchall()
    filed, at = official_lists(conn, [(team, day)]).get((team, day), (None, None))
    return merged(espn, filed, day), at


def current_injuries(conn) -> dict[int, dict]:
    """player -> his entry now, for the player and team pages: ESPN's list, and on top the official report for each team's
    next game or the one being played. Entries from the report name that game (`game`: date, opp, home, published_at)."""
    from ballstats import nba_injury

    cur = conn.cursor(row_factory=dict_row)
    by_team: dict[str | None, list[dict]] = {}
    found: dict[int, dict] = {}
    for e in cur.execute(f"SELECT DISTINCT ON (player_id) {ESPN_ENTRY} FROM live.injury WHERE player_id IS NOT NULL"
                         " ORDER BY player_id, reported_at DESC NULLS LAST"):
        by_team.setdefault(e["team"], []).append(e)
        found[e["player_id"]] = e
    upcoming = cur.execute("SELECT DISTINCT ON (team) team, opp, home, game_date FROM live.game WHERE NOT completed"
                           " AND tipoff > now() - interval '4 hours' ORDER BY team, tipoff").fetchall()
    filed = official_lists(conn, [(g["team"], g["game_date"]) for g in upcoming])
    for g in upcoming:
        players, at = filed.get((g["team"], g["game_date"]), (None, None))
        if players is None:
            continue
        espn = by_team.get(g["team"], [])
        for e in espn:
            found.pop(e["player_id"], None)
        for e in merged(espn, players, g["game_date"]):
            if e["player_id"] is None or e["status"] == "Available" or e.get("reason") == nba_injury.G_LEAGUE:
                continue
            if e.get("official"):
                if e["reason"]:
                    part, side = nba_injury.body_part(e["reason"])
                    e.update(body_part=part, side=side, detail=None)
                e.update(team=g["team"], updated_at=at, reported_at=at,
                         game={"date": g["game_date"], "opp": g["opp"], "home": g["home"], "published_at": at})
            found[e["player_id"]] = e
    return found


def write_injuries(conn, rows: list[tuple]) -> None:
    """Replace live.injury with these rows and record the day's observations in live.injury_history."""
    with conn.transaction():
        conn.execute("DELETE FROM live.injury")
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO live.injury (espn_id, player_id, name, team, status, body_part, detail, side, return_date,"
                " short_comment, long_comment, reported_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (espn_id) DO NOTHING", rows)
        conn.execute("""INSERT INTO live.injury_history
                (observed_on,espn_id,player_id,status,body_part,detail)
            SELECT (updated_at AT TIME ZONE 'America/New_York')::date,espn_id,player_id,status,body_part,detail
            FROM live.injury WHERE player_id IS NOT NULL
            ON CONFLICT (observed_on,espn_id) DO UPDATE SET player_id=excluded.player_id,
                status=excluded.status,body_part=excluded.body_part,detail=excluded.detail""")


def update_injuries_any(conn, index: dict[str, int]) -> tuple[int | None, list[str], str]:
    """Both injury sources: ESPN's list (every team, with expected return dates) and the NBA's official report (each
    team's word on its next game). Either may fail, its stored rows then stay; raises if both do. Returns (ESPN rows,
    unmatched names, sources)."""
    n, missed, sources, errors = None, [], [], []
    try:
        n, missed = update_injuries(conn, index)
        sources.append("espn")
    except Exception as e:
        log.warning("ESPN injuries unavailable, keeping its last list: %s", e)
        errors.append(e)
    try:
        names, info = update_official(conn, index)
        missed = missed + names
        sources.append(f"nba {info['report']}")
        log.info("official injury report: %s", info)
    except Exception as e:
        log.warning("The NBA's injury report is unavailable, keeping the stored lists: %s", e)
        errors.append(e)
    if not sources:
        raise RuntimeError(f"no injury source answered: {'; '.join(map(str, errors))}")
    return n, missed, " + ".join(sources)


def split_made(s: str) -> tuple[int | None, int | None]:
    m = re.fullmatch(r"(\d+)-(\d+)", s or "")
    return (int(m.group(1)), int(m.group(2))) if m else (None, None)


def to_int(s: str | None) -> int | None:
    try:
        return int(s)
    except (TypeError, ValueError):
        return None


def game_rows(event: dict, index: dict[str, int], unmatched: set[str], summary=None) -> list[tuple]:
    if summary is None:
        summary = get_json("summary", event=event["id"])
    comp = summary["header"]["competitions"][0]
    date = parse_ts(comp["date"]).astimezone(EASTERN).date()
    teams = {c["team"]["id"]: c for c in comp["competitors"]}
    out = []
    for block in summary["boxscore"]["players"]:
        me = teams[block["team"]["id"]]
        opp = next(c for tid, c in teams.items() if tid != block["team"]["id"])
        stat = block["statistics"][0]
        keys = stat["keys"]
        for a in stat["athletes"]:
            name = a["athlete"]["displayName"]
            pid = index.get(norm(name))
            if pid is None:
                unmatched.add(name)
                continue
            v = dict(zip(keys, a.get("stats") or []))
            fgm, fga = split_made(v.get("fieldGoalsMade-fieldGoalsAttempted", ""))
            fg3m, fg3a = split_made(v.get("threePointFieldGoalsMade-threePointFieldGoalsAttempted", ""))
            ftm, fta = split_made(v.get("freeThrowsMade-freeThrowsAttempted", ""))
            played = bool(v) and not a.get("didNotPlay")
            out.append((
                pid, event["id"], date, current_season(date), abbr(me["team"]["abbreviation"]),
                abbr(opp["team"]["abbreviation"]), me["homeAway"] == "home",
                to_int(me.get("score")), to_int(opp.get("score")), bool(a.get("starter")),
                None if played else (a.get("reason") or "DNP"),
                *(to_int(v.get(k)) if played else None for k in
                  ("minutes", "points", "rebounds", "assists", "steals", "blocks", "turnovers", "fouls")),
                *((fgm, fga, fg3m, fg3a, ftm, fta) if played else (None,) * 6),
                *(to_int(v.get(k)) if played else None for k in ("offensiveRebounds", "defensiveRebounds")),
                to_int((v.get("plusMinus") or "").lstrip("+")) if played else None,
            ))
    return out


GAME_COLS = ("player_id, game_id, game_date, season, team, opp, home, team_score, opp_score, started, dnp_reason,"
             " min, pts, reb, ast, stl, blk, tov, pf, fgm, fga, fg3m, fg3a, ftm, fta, oreb, dreb, plus_minus, season_type")


def update_games(conn, index: dict[str, int], days: int) -> tuple[int, list[str]]:
    """Box scores of games finished in the last `days` days (US Eastern) not stored yet."""
    today = dt.datetime.now(EASTERN).date()
    have = {r[0] for r in conn.execute("SELECT DISTINCT game_id FROM live.player_game")}
    unmatched: set[str] = set()
    n_games = 0
    for back in range(days, -1, -1):
        day = today - dt.timedelta(days=back)
        for event in get_json("scoreboard", dates=day.strftime("%Y%m%d"))["events"]:
            stype = event["season"]["type"]
            if stype < 2 or event["status"]["type"]["name"] != "STATUS_FINAL" or event["id"] in have:   # no preseason
                continue
            n_games += store_box(conn, event["id"], stype, index, unmatched)
    return n_games, sorted(unmatched)


def store_box(conn, gid, stype, index, unmatched, summary=None):
    """A partial response must not mark a game as collected."""
    rows = [r + (stype,) for r in game_rows({"id": gid}, index, unmatched, summary)]
    if any(sum(r[6] == home and r[11] is not None for r in rows) < 5 for home in (False, True)):
        log.warning("Incomplete player data for %s, leaving it for the next run", gid)
        return 0
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO live.player_game ({GAME_COLS}) VALUES ({', '.join(['%s'] * 29)})"
            " ON CONFLICT (player_id, game_id) DO NOTHING", rows)
        return int(cur.rowcount > 0)


def catch_up_boxes(conn, today):
    """Recover missed games from the known schedule, including gaps beyond the daily window."""
    missing = conn.execute("""
        SELECT g.game_id, g.season_type FROM live.game g
        WHERE g.home AND g.completed AND g.season_type IN (2,3)
          AND g.game_date BETWEEN %s AND %s
          AND NOT EXISTS (SELECT 1 FROM live.player_game p WHERE p.game_id=g.game_id)
        ORDER BY g.game_date DESC, g.game_id LIMIT 16
        """, (today - dt.timedelta(days=BACKFILL_DAYS), today)).fetchall()
    if not missing:
        return 0
    index = player_index(conn)
    unmatched = set()
    count = sum(store_box(conn, gid, stype, index, unmatched) for gid, stype in missing)
    if unmatched:
        log.warning("Box recovery: %s unmatched player names", len(unmatched))
    return count


STANDINGS_V = 2          # bump to refetch stored seasons after changing how they are ranked
STANDINGS_FROM = 1997   # end year of the first season kept (1996-97, as far back as the ratings)


def season_label(end_year: int) -> str:
    return f"{end_year - 1}-{end_year % 100:02d}"


def fnum(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


STANDING_COLS = ("season", "team", "conf", "rank", "wins", "losses", "win_pct", "games_behind", "home", "road", "conf_record",
                 "last10", "streak", "pts_for", "pts_against", "clincher")


def espn_standings(data: dict, season: str, *, final: bool) -> list[dict]:
    """live.standing rows from ESPN's feed."""
    rows = []
    for child in data["children"]:
        conf = "East" if child["name"].startswith("East") else "West"
        entries = child["standings"]["entries"]
        if not final:   # early on, ESPN's seeds and order say little: win %, then wins (4-0 above 2-0), then point difference
            def key(e):
                st = {s["name"]: s.get("value") for s in e["stats"]}
                return -(fnum(st.get("winPercent")) or 0), -(fnum(st.get("wins")) or 0), -((fnum(st.get("avgPointsFor")) or 0) - (fnum(st.get("avgPointsAgainst")) or 0))
        else:   # final standings: ESPN's list is not in seed order, its playoffSeed is
            def key(e):
                return fnum(next((s.get("value") for s in e["stats"] if s["name"] == "playoffSeed"), None)) or 99
        entries = sorted(entries, key=key)
        for i, e in enumerate(entries, 1):
            st = {s["name"]: s for s in e["stats"]}
            disp = lambda k: st.get(k, {}).get("displayValue")
            val = lambda k: fnum(st.get(k, {}).get("value"))
            gb = disp("gamesBehind")
            rows.append(dict(zip(STANDING_COLS, (
                season, abbr(e["team"]["abbreviation"]), conf, i, int(val("wins")), int(val("losses")),
                val("winPercent"), 0.0 if gb in (None, "-") else fnum(gb), disp("Home"), disp("Road"),
                disp("vs. Conf."), disp("Last Ten Games"), disp("streak"), val("avgPointsFor"),
                val("avgPointsAgainst"), disp("clincher") or None))))
    return rows


def store_standings(conn, season: str, rows: list[dict], v: int) -> None:
    with conn.transaction():
        conn.execute("DELETE FROM live.standing WHERE season = %s", (season,))
        with conn.cursor() as cur:
            cur.executemany(f"INSERT INTO live.standing ({', '.join(STANDING_COLS)}, v)"
                            f" VALUES ({', '.join(['%s'] * (len(STANDING_COLS) + 1))})",
                            [(*(r[c] for c in STANDING_COLS), v) for r in rows])
    log.info("standings %s: %d teams", season, len(rows))


def update_standings(conn, *, standings=None) -> int:
    """The current season's standings, from the scores in live.game (standings.py), so run it after they are updated.
    ESPN adds who has clinched what, or the whole table while the schedule is not stored; when it refuses, the stored
    clinch marks stay. Then any past season not stored yet, whose final order only ESPN has."""
    from ballstats import standings as own

    current = int(current_season()[:4]) + 1
    season = season_label(current)
    espn, refused = [], None
    try:
        espn = espn_standings(standings or get_standings(current), season, final=False)
    except Exception as e:
        refused = e
        log.info("ESPN standings unavailable (%s); clinch marks stay as stored", e)
    cur = conn.execute("SELECT game_id, team, opp, home, tipoff, game_date, completed, team_score, opp_score FROM live.game"
                       " WHERE season = %s AND season_type = 2", (season,))
    cols = [c.name for c in cur.description]
    rows = own.table([dict(zip(cols, r)) for r in cur.fetchall()])
    if rows:
        marks = {r["team"]: r["clincher"] for r in espn} if len(espn) == own.TEAMS else dict(
            conn.execute("SELECT team, clincher FROM live.standing WHERE season = %s", (season,)).fetchall())
        rows = [dict(r, season=season, clincher=marks.get(r["team"])) for r in rows]
        theirs = {r["team"]: (r["wins"], r["losses"]) for r in espn}
        off = [f"{r['team']} {r['wins']}-{r['losses']}, ESPN {theirs[r['team']][0]}-{theirs[r['team']][1]}" for r in rows
               if theirs.get(r["team"], (r["wins"], r["losses"])) != (r["wins"], r["losses"])]
        if off:   # normal for minutes after a game; not for hours
            log.warning("standings differ from ESPN's: %s", "; ".join(off))
    elif len({r["team"] for r in espn}) == own.TEAMS:
        rows = espn
    else:   # keep the last complete standings
        raise RuntimeError(f"No complete schedule stored and no standings from ESPN ({refused or 'incomplete'})")
    # Version 0: not final, so once the season is over its final standings are fetched as for any past season.
    store_standings(conn, season, rows, 0)
    n = len(rows)
    if standings is not None:
        return n
    have = {r[0] for r in conn.execute("SELECT DISTINCT season FROM live.standing WHERE v >= %s", (STANDINGS_V,))}
    for end in range(STANDINGS_FROM, current):
        past = season_label(end)
        if past not in have and (rows := espn_standings(get_standings(end), past, final=True)):
            store_standings(conn, past, rows, STANDINGS_V)
            n += len(rows)
    return n


def get_standings(end_year: int) -> dict:
    return fetch("https://site.api.espn.com/apis/v2/sports/basketball/nba/standings", f"standings {end_year}",
                 season=end_year)


def score_of(c: dict) -> int | None:
    """A competitor's score: an object with displayValue in the team schedule feed, a plain string on the scoreboard."""
    sc = c.get("score")
    return to_int(sc.get("displayValue") if isinstance(sc, dict) else sc)


def schedule_rows(season: str, stype: int, events: list[dict]) -> list[tuple]:
    """One row per team per game from a team's schedule feed."""
    out = []
    for e in events:
        comp = e["competitions"][0]
        if e["seasonType"]["type"] != stype:
            continue
        tipoff = dt.datetime.fromisoformat(e["date"].replace("Z", "+00:00"))
        done = bool(comp["status"]["type"]["completed"])
        sides = {c["homeAway"]: c for c in comp["competitors"]}
        for me, opp in (("home", "away"), ("away", "home")):
            score = lambda c: score_of(c) if done else None
            out.append((season, stype, e["id"], abbr(sides[me]["team"]["abbreviation"]), abbr(sides[opp]["team"]["abbreviation"]),
                        me == "home", tipoff, tipoff.astimezone(EASTERN).date(), done, score(sides[me]), score(sides[opp])))
    return out


def update_schedule(conn) -> int:
    """Games, played and still to play, of every season that has team profiles. Finished seasons are
    fetched once; the current one is refreshed every run."""
    seasons = [r[0] for r in conn.execute("SELECT DISTINCT season FROM feat.team_profile ORDER BY season")]
    teams = [r[0] for r in conn.execute("SELECT DISTINCT team FROM feat.team_profile")]
    espn = {v: k for k, v in TEAM_ABBR.items()}
    current = current_season()
    n = 0
    for season in seasons:
        if season != current and conn.execute("SELECT 1 FROM live.game WHERE season = %s LIMIT 1", (season,)).fetchone():
            continue
        end = int(season[:4]) + 1
        rows: dict[tuple[str, str], tuple] = {}
        for team in teams:
            for stype in (2, 3):
                data = get_json(f"teams/{espn.get(team, team).lower()}/schedule", season=end, seasontype=stype)
                for r in schedule_rows(season, stype, data.get("events", [])):
                    rows[(r[2], r[3])] = r
        if not rows:
            continue
        with conn.transaction(), conn.cursor() as cur:
            cur.execute("DELETE FROM live.game WHERE season = %s", (season,))
            cur.executemany(
                "INSERT INTO live.game (season, season_type, game_id, team, opp, home, tipoff, game_date, completed,"
                " team_score, opp_score) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)", list(rows.values()))
        n += len(rows)
        log.info("schedule %s: %d team games", season, len(rows))
    return n


def refresh_teams(conn) -> bool:
    """Rebuild team ratings and rotations so they follow today's injury report (teams.py). Best effort:
    a failure here must not fail the rest of the daily update."""
    from ballstats import teams

    try:
        teams.compute(conn)
        return True
    except Exception:
        log.exception("team ratings not refreshed")
        return False


SCOREBOARD_DAYS = (-1, 0, 1)   # US Eastern days around today whose games the hourly run refreshes


def update_scores(conn, *, boards=None) -> int:
    """Tipoff, final flag and score of the games around today, from one scoreboard call per day, onto games already in
    live.game. The full schedule (60 team feeds) is refetched by the twice-daily live-update; asking for it every hour
    was 60 of the 62 requests this job made to ESPN."""
    today = dt.datetime.now(EASTERN).date()
    rows = []
    # Include unresolved past dates after a prolonged outage, newest first.
    gaps = conn.execute("""
        SELECT DISTINCT game_date FROM live.game WHERE home AND NOT completed
          AND game_date BETWEEN %s AND %s AND season_type IN (2,3)
        ORDER BY game_date DESC LIMIT 3
        """, (today - dt.timedelta(days=BACKFILL_DAYS), today - dt.timedelta(days=2)))
    offsets = [*SCOREBOARD_DAYS, *((row[0]-today).days for row in gaps)]
    if boards is None:
        boards = {}
        for offset in offsets:
            date = (today + dt.timedelta(days=offset)).strftime("%Y%m%d")
            boards[date] = get_json("scoreboard", dates=date)["events"]
    for events in boards.values():
        for e in events:
            comp = e["competitions"][0]
            tipoff = dt.datetime.fromisoformat(e["date"].replace("Z", "+00:00"))
            done = bool(comp["status"]["type"]["completed"])
            sides = {c["homeAway"]: c for c in comp["competitors"]}
            for me, opp in (("home", "away"), ("away", "home")):
                rows.append((tipoff, tipoff.astimezone(EASTERN).date(), done,
                             score_of(sides[me]) if done else None, score_of(sides[opp]) if done else None,
                             e["id"], abbr(sides[me]["team"]["abbreviation"])))
    if not rows:
        return 0
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(
            "UPDATE live.game SET tipoff = %s, game_date = %s, completed = %s, team_score = %s, opp_score = %s,"
            " updated_at = now() WHERE game_id = %s AND team = %s", rows)
        return cur.rowcount


def update_scores_nba(conn) -> int:
    """update_scores from the NBA's own JSON (nba_scores.py), for when ESPN refuses: the games of yesterday, today and
    tomorrow (US Eastern) and of any earlier day in the backfill window that still has an unfinished game. Matches stored
    games by team, opponent and date; only moves a game to final, and writes a score only for a final game."""
    from ballstats import nba_scores

    today = dt.datetime.now(EASTERN).date()
    days = {today + dt.timedelta(days=d) for d in SCOREBOARD_DAYS}
    days |= {r[0] for r in conn.execute(
        "SELECT DISTINCT game_date FROM live.game WHERE home AND NOT completed AND season_type IN (2,3)"
        " AND game_date BETWEEN %s AND %s", (today - dt.timedelta(days=BACKFILL_DAYS), today))}
    games, read = nba_scores.fetch_games(session, min(days), max(days))
    rows = nba_scores.update_rows([g for g in games if g["date"] in days])
    if not rows:
        return 0
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(
            "UPDATE live.game SET tipoff = CASE WHEN completed THEN tipoff ELSE %s END, completed = completed OR %s,"
            " team_score = CASE WHEN %s THEN %s ELSE team_score END, opp_score = CASE WHEN %s THEN %s ELSE opp_score END,"
            " updated_at = now() WHERE team = %s AND opp = %s AND game_date = %s", rows)
        n = cur.rowcount
    log.info("scores from the NBA (%s): %d team games matched", ", ".join(read), n)
    return n


STATS_MAX_AGE_H = 0.25   # a LeagueGameFinder copy younger than this is reused rather than asked for again
STATS_RETRIES = 2


def update_scores_stats(conn) -> int:
    """Final scores from stats.nba.com's LeagueGameFinder (stats_scores.py), the backup when ESPN and cdn.nba.com both
    refuse. Covers every day in the backfill window that still has an unfinished game. Only fills games not already
    final with a score, so it never overwrites what ESPN wrote; tipoff times are left alone. A fresh copy is asked for
    (and cached in raw.raw_response for nba-cron); when stats.nba.com refuses too, the last good copy is used."""
    from ballstats import catalog, stats_scores
    from ballstats.collector import Collector, params_hash, result_rows

    today = dt.datetime.now(EASTERN).date()
    open_games = conn.execute(
        "SELECT DISTINCT game_date, season_type FROM live.game WHERE home AND season_type IN (2,3)"
        " AND (NOT completed OR team_score IS NULL) AND game_date BETWEEN %s AND %s",
        (today - dt.timedelta(days=BACKFILL_DAYS), today)).fetchall()
    if not open_games:
        return 0
    days = {r[0] for r in open_games}
    kinds = ["Regular Season"] + (["PlayIn", "Playoffs"] if any(r[1] == 3 for r in open_games) else [])
    season = current_season(today)
    collector = Collector(conn)
    games, sources = [], []
    for kind in kinds:
        job = catalog.game_finder_job(season, kind)
        body = collector.fetch(job.endpoint, job.params, max_age_h=STATS_MAX_AGE_H, retries=STATS_RETRIES,
                               keep_on_error=True)
        if body is None:   # refused: fall back to the copy nba-cron stored last
            body = collector._cached(job.endpoint, params_hash(job.params), None)
            if body is not None:
                log.warning("stats.nba.com %s refused; using its last stored game list", kind)
        if body is None:
            continue
        sources.append(kind)
        games += [g for g in stats_scores.final_games(result_rows(body)) if g["date"] in days]
    if not sources:
        raise RuntimeError("stats.nba.com game list unavailable and none stored")
    rows = stats_scores.update_rows(games)
    if not rows:
        return 0
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(
            "UPDATE live.game SET completed = true, team_score = %s, opp_score = %s, updated_at = now()"
            " WHERE team = %s AND opp = %s AND game_date = %s AND (NOT completed OR team_score IS NULL)", rows)
        n = cur.rowcount
    log.info("scores from stats.nba.com (%s): %d team games filled", ", ".join(sources), n)
    return n


def nba_or_stats_scores(conn, cause: Exception) -> tuple[int, str]:
    """After ESPN refused: the NBA's own scoreboard, then stats.nba.com's game list for what is still unfinished."""
    n, source = 0, "nba"
    try:
        n = update_scores_nba(conn)
    except Exception as e:
        log.warning("NBA scoreboard unavailable (%s); trying stats.nba.com", e)
    try:
        m = update_scores_stats(conn)
    except Exception as e:
        if not n:
            raise RuntimeError(f"ESPN, the NBA scoreboard and stats.nba.com all failed: {e}") from cause
        log.warning("stats.nba.com scores unavailable (%s)", e)
        m = 0
    if m:
        source = "stats.nba.com" if not n else "nba+stats.nba.com"
    elif not n:
        source = "stats.nba.com (nothing new)"
    return n + m, source


def schedule_or_nba_scores(conn) -> int:
    """The full ESPN schedule; when ESPN refuses, at least the scores of unfinished games from the NBA's own sources."""
    try:
        return update_schedule(conn)
    except Exception as e:
        log.warning("ESPN schedule unavailable (%s); updating scores from the NBA instead", e)
        return nba_or_stats_scores(conn, e)[0]


def update_scores_any(conn) -> tuple[int, str]:
    """ESPN's scoreboard; when ESPN refuses, the NBA's own, then stats.nba.com. Returns (team games updated, source)."""
    try:
        return update_scores(conn), "espn"
    except Exception as e:
        log.warning("ESPN scores unavailable (%s); trying the NBA's own scoreboard", e)
        return nba_or_stats_scores(conn, e)


def import_snapshot(conn, encoded, now):
    """Apply an operator-provided snapshot only once and only while fresh."""
    raw = json.loads(gzip.decompress(base64.b64decode(encoded, validate=True)))
    at = dt.datetime.fromisoformat(raw["at"])
    if not dt.timedelta() <= now - at < dt.timedelta(minutes=30) or at.date() != now.date():
        log.warning("Ignoring expired ESPN snapshot")
        return None
    with conn.transaction():
        conn.execute("LOCK TABLE live.injury, live.standing, live.game IN SHARE ROW EXCLUSIVE MODE")
        newest = conn.execute("""SELECT greatest((SELECT max(updated_at) FROM live.injury),
                                (SELECT max(updated_at) FROM live.standing),
                                (SELECT max(updated_at) FROM live.game))""").fetchone()[0]
        if newest and newest >= at:
            return None
        index = player_index(conn)
        count, missing = update_injuries(conn, index, report=raw["injuries"])
        scores = update_scores(conn, boards=raw["boards"])
        standings = update_standings(conn, standings=raw["standings"])
        # The offline fetch time is the freshness boundary, not the import time.
        for table in ("injury", "standing", "game"):
            conn.execute(f"UPDATE live.{table} SET updated_at=%s WHERE updated_at=now()", (at,))
        boxes = 0
        unmatched = set(missing)
        for gid, summary in raw["summaries"].items():
            game = conn.execute("""SELECT season_type FROM live.game WHERE home AND completed AND game_id=%s
                AND season_type IN (2,3) AND NOT EXISTS (SELECT 1 FROM live.player_game WHERE game_id=%s)""",
                (gid, gid)).fetchone()
            if game:
                boxes += store_box(conn, gid, game[0], index, unmatched, summary)
        return dict(snapshot=at.isoformat(), injuries=count, standings=standings, scores=scores,
                    boxes_recovered=boxes, unmatched=len(unmatched))


def update_light(conn) -> dict:
    """The part of update() that changes within a day and is cheap: injury report, scores of the games around today,
    standings. Catch up missing boxes after a successful score refresh. Each part runs on
    its own, so one refused request does not stop the others; the run still fails at the end if any part did, so the
    failure shows in Railway."""
    encoded = os.getenv("ESPN_RECOVERY_SNAPSHOT") or "".join(
        os.getenv(f"ESPN_RECOVERY_PART_{i}", "") for i in range(20))
    if encoded:
        try:
            result = import_snapshot(conn, encoded, dt.datetime.now(EASTERN))
        except (binascii.Error, ValueError, KeyError, TypeError, gzip.BadGzipFile, EOFError):
            log.warning("Invalid ESPN snapshot, using regular sync")
        else:
            if result is not None:
                return result
    out: dict = {}
    failed: dict[str, str] = {}
    missed: list[str] = []

    def injuries():
        n, m, source = update_injuries_any(conn, player_index(conn))
        missed.extend(m)
        out["injury_source"] = source
        return n

    def scores():
        n, source = update_scores_any(conn)
        out["score_source"] = source
        return n

    for name, step in (("injuries", injuries), ("scores", scores), ("standings", lambda: update_standings(conn))):
        if name == "standings" and "scores" in failed:
            continue   # nothing new to count, and their update time should say so
        try:
            out[name] = step()
        except Exception as e:
            log.error("%s not updated, keeping the stored data: %s", name, e)
            failed[name] = str(e)
    if out.get("score_source") == "espn":   # box scores come from ESPN only; no point asking while it refuses
        try:
            out["boxes_recovered"] = catch_up_boxes(conn, dt.datetime.now(EASTERN).date())
        except Exception as e:
            failed["boxes"] = str(e)
    if missed:
        log.warning("%d injury names without an NBA id: %s", len(set(missed)), ", ".join(sorted(set(missed))[:20]))
    if failed:
        raise RuntimeError(f"schedule-update: {out}; failed: {failed}")
    return out


def update(conn, days: int = 3) -> dict:
    """The twice-daily run: box scores, injury report, the full schedule, standings, then team ratings. As in
    update_light, each part runs on its own and the run fails at the end if any part did."""
    index = player_index(conn)
    # Rows from before season_type was stored may include preseason games; refetch them.
    conn.execute("DELETE FROM live.player_game WHERE season_type IS NULL")
    if not conn.execute("SELECT 1 FROM live.player_game LIMIT 1").fetchone():
        days = max(days, BACKFILL_DAYS)   # first run: fill the season so far
    out: dict = {}
    failed: dict[str, str] = {}
    unmatched: set[str] = set()

    def with_names(fn):
        def run():
            n, m = fn(conn, index)
            unmatched.update(m)
            return n
        return run

    for name, step in (("games", with_names(lambda c, i: update_games(c, i, days))),
                       ("injuries", with_names(lambda c, i: update_injuries_any(c, i)[:2])),
                       ("schedule", lambda: schedule_or_nba_scores(conn)),
                       ("standings", lambda: update_standings(conn))):
        if name == "standings" and "schedule" in failed:
            continue   # nothing new to count, and their update time should say so
        try:
            out[name] = step()
        except Exception as e:
            log.error("%s not updated, keeping the stored data: %s", name, e)
            failed[name] = str(e)
    out["teams_refreshed"] = refresh_teams(conn)
    names = sorted(unmatched)
    conn.execute("INSERT INTO live.update_log (games, injuries, unmatched) VALUES (%s, %s, %s)",
                 (out.get("games"), out.get("injuries"), names))
    if names:
        log.warning("%d names without an NBA id: %s", len(names), ", ".join(names[:20]))
    out["unmatched"] = len(names)
    if failed:
        raise RuntimeError(f"live-update: {out}; failed: {failed}")
    return out
