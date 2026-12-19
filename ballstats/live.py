"""Daily refresh of what changes between model runs: finished games and the injury report.

Both come from ESPN's public JSON, which answers cloud IPs (stats.nba.com does not), so this runs
as a Railway cron job. Players are matched to NBA ids by name. Ratings, roles and the other `feat`
tables are not touched; they still come from the local collection + `roles` / `ratings` pipeline.
"""

import datetime as dt
import logging
import re
import time
import unicodedata
from zoneinfo import ZoneInfo

import requests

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
    rows = conn.execute(
        """
        SELECT player_id, name, coalesce(last_season, '') FROM core.player
        UNION ALL
        SELECT DISTINCT player_id, name, season FROM feat.player_stats WHERE season <> 'career'
        """).fetchall()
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


def update_injuries(conn, index: dict[str, int]) -> tuple[int, list[str]]:
    """Replace the injury report with ESPN's current one."""
    rows, unmatched = [], []
    for team in get_json("injuries")["injuries"]:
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
    with conn.transaction():
        conn.execute("DELETE FROM live.injury")
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO live.injury (espn_id, player_id, name, team, status, body_part, detail, side, return_date,"
                " short_comment, long_comment, reported_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (espn_id) DO NOTHING", rows)
    return len(rows), unmatched


def split_made(s: str) -> tuple[int | None, int | None]:
    m = re.fullmatch(r"(\d+)-(\d+)", s or "")
    return (int(m.group(1)), int(m.group(2))) if m else (None, None)


def to_int(s: str | None) -> int | None:
    try:
        return int(s)
    except (TypeError, ValueError):
        return None


def game_rows(event: dict, index: dict[str, int], unmatched: set[str]) -> list[tuple]:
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
            rows = [r + (stype,) for r in game_rows(event, index, unmatched)]
            with conn.transaction(), conn.cursor() as cur:
                cur.executemany(
                    f"INSERT INTO live.player_game ({GAME_COLS}) VALUES ({', '.join(['%s'] * 29)})"
                    " ON CONFLICT (player_id, game_id) DO NOTHING", rows)
            n_games += 1
            log.info("%s %s: %d player lines", day, event["shortName"], len(rows))
    return n_games, sorted(unmatched)


STANDINGS_V = 2          # bump to refetch stored seasons after changing how they are ranked
STANDINGS_FROM = 1997   # end year of the first season kept (1996-97, as far back as the ratings)


def season_label(end_year: int) -> str:
    return f"{end_year - 1}-{end_year % 100:02d}"


def fnum(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def update_standings(conn) -> int:
    """The current season's standings, plus any past season not stored yet."""
    current = int(current_season()[:4]) + 1
    conn.execute("DELETE FROM live.standing WHERE v IS NULL OR v < %s", (STANDINGS_V,))
    have = {r[0] for r in conn.execute("SELECT DISTINCT season FROM live.standing")}
    n = 0
    for end in range(STANDINGS_FROM, current + 1):
        season = season_label(end)
        if end < current and season in have:
            continue
        data = get_standings(end)
        rows = []
        for child in data["children"]:
            conf = "East" if child["name"].startswith("East") else "West"
            entries = child["standings"]["entries"]
            if end == current:   # early on, ESPN's seeds and order say little: win %, then wins (4-0 above 2-0), then point difference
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
                rows.append((season, abbr(e["team"]["abbreviation"]), conf, i, int(val("wins")), int(val("losses")),
                             val("winPercent"), 0.0 if gb in (None, "-") else fnum(gb), disp("Home"), disp("Road"),
                             disp("vs. Conf."), disp("Last Ten Games"), disp("streak"), val("avgPointsFor"),
                             val("avgPointsAgainst"), disp("clincher") or None))
        if not rows:
            continue
        with conn.transaction():
            conn.execute("DELETE FROM live.standing WHERE season = %s", (season,))
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO live.standing (season, team, conf, rank, wins, losses, win_pct, games_behind, home, road,"
                    " conf_record, last10, streak, pts_for, pts_against, clincher, v)"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    [r + (STANDINGS_V,) for r in rows])
        n += len(rows)
        log.info("standings %s: %d teams", season, len(rows))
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


def update_scores(conn) -> int:
    """Tipoff, final flag and score of the games around today, from one scoreboard call per day, onto games already in
    live.game. The full schedule (60 team feeds) is refetched by the twice-daily live-update; asking for it every hour
    was 60 of the 62 requests this job made to ESPN."""
    today = dt.datetime.now(EASTERN).date()
    rows = []
    for d in SCOREBOARD_DAYS:
        day = today + dt.timedelta(days=d)
        for e in get_json("scoreboard", dates=day.strftime("%Y%m%d")).get("events", []):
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
    return len(rows)


def update_light(conn) -> dict:
    """The part of update() that changes within a day and is cheap: injury report, standings, scores of the games
    around today. Leaves box scores, the full schedule and the team ratings to the twice-daily run. Each part runs on
    its own, so one refused request does not stop the others; the run still fails at the end if any part did, so the
    failure shows in Railway."""
    out: dict = {}
    failed: dict[str, str] = {}
    missed: list[str] = []

    def injuries():
        n, m = update_injuries(conn, player_index(conn))
        missed.extend(m)
        return n

    for name, step in (("injuries", injuries), ("standings", lambda: update_standings(conn)),
                       ("scores", lambda: update_scores(conn))):
        try:
            out[name] = step()
        except Exception as e:
            log.error("%s not updated, keeping the stored data: %s", name, e)
            failed[name] = str(e)
    if missed:
        log.warning("%d injury names without an NBA id: %s", len(set(missed)), ", ".join(sorted(set(missed))[:20]))
    if failed:
        raise RuntimeError(f"schedule-update: {out}; failed: {failed}")
    return out


def update(conn, days: int = 3) -> dict:
    """The twice-daily run: box scores, injury report, standings, the full schedule, then team ratings. As in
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
                       ("injuries", with_names(update_injuries)),
                       ("standings", lambda: update_standings(conn)),
                       ("schedule", lambda: update_schedule(conn))):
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
