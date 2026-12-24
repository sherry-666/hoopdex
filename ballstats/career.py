"""The season in progress on a player's career table.

core.player_season comes from PlayerCareerStats, which is collected by hand, so its line for the running season stays
where it was that day. live.player_game gets every game each night: the running season is summed from there.
"""

SUMS = ["min", "fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "reb", "ast", "stl", "blk", "tov", "pf", "pts"]
SQL = ("SELECT season, CASE season_type WHEN 2 THEN 'regular' ELSE 'playoffs' END AS season_type, team,"
       " count(*) AS gp, count(*) FILTER (WHERE started) AS gs, "
       + ", ".join(f"coalesce(sum({c}), 0)::int AS {c}" for c in SUMS)
       + " FROM live.player_game WHERE player_id = %s AND season_type IN (2, 3) AND min > 0"
         " GROUP BY season, season_type, team ORDER BY season, min(game_date)")


def freshen(career: dict, stints: list[dict]) -> dict:
    """`career` (the /career answer) with each season that has more games in `stints` (rows of SQL, one per team)
    taken from there, and the career totals moved by the difference."""
    lines: dict[tuple[str, str], dict] = {}
    for s in stints:
        line = lines.setdefault((s["season"], s["season_type"]), {"season": s["season"], "teams": [], **dict.fromkeys(["gp", "gs", *SUMS], 0)})
        line["teams"].append(s["team"])
        for k in ("gp", "gs", *SUMS):
            line[k] += s[k]
    for (season, stype), line in lines.items():
        old = next((r for r in career[stype] if r["season"] == season), None)
        if old and old["gp"] >= line["gp"]:
            continue
        new = {**(old or {"season": season, "age": None}), **{k: v for k, v in line.items() if k != "teams"}, "team": "/".join(line["teams"])}
        career[stype] = sorted([r for r in career[stype] if r is not old] + [new], key=lambda r: r["season"])
        total = career["career"].get(stype) or {}
        career["career"][stype] = {**total, **{k: (total.get(k) or 0) + line[k] - ((old or {}).get(k) or 0) for k in ("gp", "gs", *SUMS)}}
        if career["player"] and stype == "regular":
            career["player"] = {**career["player"], "first_season": career["player"]["first_season"] or season,
                                "last_season": max(career["player"]["last_season"] or "", season)}
    return career
