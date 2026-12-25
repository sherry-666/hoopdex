"""Hot zones of the player page: how he shoots from each area of the court, and how opponents shoot at each
distance when he is the closest defender. Both come from what the nightly refresh collects anyway."""
import logging
from collections import defaultdict

import numpy as np
import pandas as pd
from psycopg.types.json import Jsonb

from ballstats.features import _load
from ballstats.shots import every_shot

log = logging.getLogger(__name__)
LEAGUE = 0      # player_id of the row with the league's totals
VERSION = 2     # raise it when the numbers are counted differently: 1 took cut-off shot charts for whole seasons
LIMIT = 90_000  # one answer of the NBA's shot chart ends at 100,000 shots or a little more, in the middle of a season

# The NBA's own shot zones. Mid-range and above-the-break shots are split further by their angle at the hoop, where
# 0 is along the baseline: below the first line baseline, above the second center, between them wing. The drawing in
# web/src/court.ts uses the same lines: one through the end of the corner three, one through the elbow.
ZONES = {"Restricted Area": "rim", "In The Paint (Non-RA)": "paint", "Mid-Range": "mid", "Left Corner 3": "corner_l",
         "Right Corner 3": "corner_r", "Above the Break 3": "arc"}
BASELINE_DEG, WING_DEG = np.degrees(np.arccos(22 / 23.75)), np.degrees(np.arctan2(13.75, 8))     # 22.1 and 59.8
HEAVE = 360     # tenths of a foot: longer shots are heaves at the buzzer, not a place he shoots from

# The NBA counts defended shots in categories that nest: inside 6 ft is part of inside 10 ft, that is part of the twos.
CATEGORIES = {"Less Than 6Ft": ("FGM_LT_06", "FGA_LT_06"), "Less Than 10Ft": ("FGM_LT_10", "FGA_LT_10"),
              "2 Pointers": ("FG2M", "FG2A"), "3 Pointers": ("FG3M", "FG3A")}
BANDS = {"ft6": ("Less Than 6Ft", None), "ft10": ("Less Than 10Ft", "Less Than 6Ft"),
         "two": ("2 Pointers", "Less Than 10Ft"), "three": ("3 Pointers", None)}


def offense(shots: pd.DataFrame) -> dict[int, dict]:
    """player -> {zone: [made, attempted]} from every shot of a season, with the league under LEAGUE."""
    x, y = shots["LOC_X"], shots["LOC_Y"]
    zone = shots["SHOT_ZONE_BASIC"].map(ZONES).where(np.hypot(x, y) <= HEAVE)
    deg = np.degrees(np.arctan2(y, x.abs()))
    side = pd.Series(np.where(x < 0, "l", "r"), index=shots.index)
    part = side.where((zone == "mid") & (deg < BASELINE_DEG), side + "c").where(deg < WING_DEG, "c")
    zone = zone.where(~zone.isin(["mid", "arc"]), zone + "_" + part)
    out = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for (player, name), made, tried in shots.groupby(["PLAYER_ID", zone])["SHOT_MADE_FLAG"].agg(["sum", "count"]).itertuples():
        for who in (player, LEAGUE):
            out[who][name][0] += int(made)
            out[who][name][1] += int(tried)
    return out


def defense(categories: dict[str, pd.DataFrame]) -> dict[int, dict]:
    """defender -> {band: [made, attempted]} from the nested categories, with the league under LEAGUE."""
    totals = {}
    for name, (made, tried) in CATEGORIES.items():
        # A defender listed twice (a rare duplicate in some seasons) keeps the line with more games.
        rows = categories[name].sort_values("GP", ascending=False).drop_duplicates("CLOSE_DEF_PERSON_ID")
        totals[name] = rows.set_index("CLOSE_DEF_PERSON_ID")[[made, tried]].set_axis(["made", "tried"], axis=1)
    players = totals["2 Pointers"].index.union(totals["3 Pointers"].index)
    out = defaultdict(dict)
    for band, (outer, inner) in BANDS.items():
        rows = totals[outer].reindex(players, fill_value=0)
        if inner:
            rows = rows - totals[inner].reindex(players, fill_value=0)
        rows = rows.clip(lower=0).astype(int)
        for player, made, tried in rows.itertuples():
            out[player][band] = [made, tried]
        out[LEAGUE][band] = [int(rows["made"].sum()), int(rows["tried"].sum())]
    return out


def cut_off(shots: pd.DataFrame, taken: int) -> bool:
    """Whether the answer for the whole season ended early and not all of its months are here yet, given the season's field
    goal attempts. These can be a night or two ahead of the shots, no more than 3% of the games by the time the limit is near."""
    return len(shots) >= LIMIT and len(shots) < 0.95 * taken


def refresh(conn) -> None:
    """Fill the seasons whose raw numbers are newer than what is stored."""
    stale = conn.execute("""SELECT season, max(fetched_at) FROM (
            SELECT coalesce(params->>'season', params->>'season_nullable') AS season, fetched_at FROM raw.raw_response
            WHERE status = 'ok' AND endpoint IN ('ShotChartDetail', 'LeagueDashPtDefend')) r
        LEFT JOIN (SELECT season, max(source_at) AS stored FROM live.shot_zones WHERE version = %s GROUP BY season) s USING (season)
        GROUP BY season, stored HAVING stored IS NULL OR max(fetched_at) > stored ORDER BY season DESC""", (VERSION,)).fetchall()
    for season, source_at in stale:
        try:
            guarded = defense({c: _load(conn, "LeagueDashPtDefend", season, defense_category=c) for c in CATEGORIES})
            taken = _load(conn, "LeagueDashPlayerStats", season, measure_type_detailed_defense="Base",
                          per_mode_detailed="Totals")["FGA"].sum()
            chart = every_shot(conn, season)
            log.info("shot zones %s: %d of %d shots", season, len(chart), taken)
            shots = offense(chart)
            if cut_off(chart, taken):       # half a season must not pass for all of it: no zones, and no second try
                shots, guarded = {LEAGUE: {}}, {}
            with conn.transaction(), conn.cursor() as cur:
                cur.execute("DELETE FROM live.shot_zones WHERE season = %s", (season,))
                cur.executemany("""INSERT INTO live.shot_zones (season, player_id, source_at, offense, defense, version)
                    VALUES (%s, %s, %s, %s, %s, %s)""",
                    [(season, int(p), source_at, Jsonb(shots.get(p, {})), Jsonb(guarded.get(p, {})), VERSION)
                     for p in {*shots, *guarded}])
        except LookupError as gap:      # not collected yet
            log.info("shot zones %s: %s", season, gap)
        except Exception:               # one panel of a page must not stop the update of the whole site
            log.exception("shot zones %s", season)
        else:
            log.info("shot zones %s: %d players", season, len({*shots, *guarded}) - 1)


def view(rows: dict[int, dict]) -> dict | None:
    """What the page shows, from the stored rows of a player and the league: made, attempts and the league's
    percentage for each zone the player has shots in."""
    if LEAGUE not in rows or len(rows) < 2:
        return None
    mine = next(r for p, r in rows.items() if p != LEAGUE)
    return {side: [{"zone": z, "made": made, "att": tried, "league": round(lg[0] / lg[1], 4)}
                   for z, lg in rows[LEAGUE][side].items() if lg[1]
                   for made, tried in [mine[side].get(z, [0, 0])]]
            for side in ("offense", "defense")}
