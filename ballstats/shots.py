"""Every shot of a season. One answer of the NBA's shot chart ends at about 100,000 shots, the middle of a season, so
the shots are also collected month by month (catalog.shot_jobs) and put together here."""
import datetime as dt
import logging

import pandas as pd

from ballstats import catalog
from ballstats.collector import Collector, params_hash, result_rows

log = logging.getLogger(__name__)
SHOTS = "Shot_Chart_Detail"
PER_RUN = 12    # requests an hour: the finished seasons, some 60 once, must not hold up what the site needs every day


def collect(conn, today: dt.date) -> None:
    """Ask for the months that are missing or old, newest season first. The first request without an answer ends it
    until the next run."""
    try:
        seasons = conn.execute("SELECT DISTINCT params->>'season_nullable' FROM raw.raw_response"
                               " WHERE endpoint = 'ShotChartDetail' AND status = 'ok' ORDER BY 1 DESC").fetchall()
        age_h = dict(conn.execute("SELECT params_hash, extract(epoch FROM now() - fetched_at)::float / 3600"
                                  " FROM raw.raw_response WHERE endpoint = 'ShotChartDetail' AND status = 'ok'").fetchall())
        due = [job for season, in seasons for job in catalog.shot_jobs(season, today)
               if age_h.get(params_hash(job.params), float("inf")) > job.max_age_h]
        collector, got = Collector(conn), 0
        for job in due[:PER_RUN]:
            if collector.fetch(job.endpoint, job.params, refresh=True, retries=1, keep_on_error=True) is None:
                break
            got += 1
        if due:
            log.info("shots by month: %d of %d due", got, len(due))
    except Exception:       # its readers have the season's first 100,000 shots without it: no reason to stop the update
        log.exception("shots by month")


def season_chart(conn, season: str) -> dict | None:
    """All shots of a regular season in the form of one answer: the months together, or the answer for the whole
    season while that one has more."""
    whole, months, headers = [], {}, None
    for by_month, body in conn.execute("""SELECT params ? 'date_from_nullable', body FROM raw.raw_response
            WHERE endpoint = 'ShotChartDetail' AND status = 'ok' AND params->>'season_nullable' = %s
            AND params->>'season_type_all_star' = 'Regular Season'
            AND params->>'player_id' = '0' AND params->>'team_id' = '0'""", (season,)):
        for rs in (r for r in body.get("resultSets") or [] if r["name"] == SHOTS):
            headers = rs["headers"]
            if by_month:    # each shot once, whatever dates the NBA answered for
                game, event = headers.index("GAME_ID"), headers.index("GAME_EVENT_ID")
                months.update(((row[game], row[event]), row) for row in rs["rowSet"])
            else:
                whole = rs["rowSet"]
    if headers is None:
        return None
    rows = list(months.values()) if len(months) >= len(whole) else whole
    return {"resultSets": [{"name": SHOTS, "headers": headers, "rowSet": rows}]}


def every_shot(conn, season: str) -> pd.DataFrame:
    """The same as a table; LookupError when nothing is collected."""
    chart = season_chart(conn, season)
    if chart is None:
        raise LookupError(f"no shot chart for {season}")
    return pd.DataFrame(result_rows(chart), columns=chart["resultSets"][0]["headers"])
