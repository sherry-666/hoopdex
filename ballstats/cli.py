import argparse
import datetime as dt
import json
import logging
import os
import sys

from nba_api.stats.static import teams as nba_teams

from ballstats import catalog, db
from ballstats.collector import Collector, RunStopped, result_rows

log = logging.getLogger("ballstats")
GROUPS = ("season", "games", "players")
OPTIONAL_GROUPS = ("recent", "coaches", "careers", "history", "teams", "lineups", "honors")   # run only when asked for
HISTORY_FROM = 1996   # first season with advanced stats on stats.nba.com
MATCHUP_MIN_MINUTES = 100   # players with fewer minutes are not asked for their matchups
COACHES_FROM = 2008     # head-coach history for tenure and experience
TEAMS_FROM = 2015     # first season with Synergy play types


def current_season(today: dt.date | None = None) -> str:
    today = today or dt.date.today()
    start = today.year if today.month >= 10 else today.year - 1
    return f"{start}-{(start + 1) % 100:02d}"


def run_jobs(collector: Collector, jobs: list[catalog.Job], label: str, refresh: bool) -> None:
    log.info("%s: %d requests", label, len(jobs))
    for i, job in enumerate(jobs, 1):
        collector.fetch(job.endpoint, job.params, max_age_h=job.max_age_h, refresh=refresh)
        if i % 25 == 0 or i == len(jobs):
            log.info("%s: %d/%d  %s", label, i, len(jobs), collector.stats)


def cmd_collect(args) -> int:
    """Exit codes: 0 done, 1 no game list, 2 some requests failed, 3 stopped early (budget / refused)."""
    conn = db.connect()
    db.init_schema(conn)
    collector = Collector(conn)
    args.stats = collector.stats
    try:
        return collect_season(args, conn, collector)
    except RunStopped as e:
        log.warning("stopped early: %s; %s", e, collector.stats)
        return 3


def collect_season(args, conn, collector) -> int:
    groups = set(args.groups.split(","))

    finder = catalog.game_finder_job(args.season, args.season_type)
    body = collector.fetch(finder.endpoint, finder.params, max_age_h=finder.max_age_h)
    if body is None:
        log.error("could not load the game list; is stats.nba.com reachable?")
        return 1
    # Team-level rows: two per game; WL is empty until the game is final.
    game_ids = sorted({r["GAME_ID"] for r in result_rows(body) if r.get("WL")})
    log.info("%s %s: %d finished games", args.season, args.season_type, len(game_ids))

    if "season" in groups:
        run_jobs(collector, catalog.season_jobs(args.season, args.season_type),
                 "season", args.refresh)
    if "games" in groups:
        run_jobs(collector, catalog.game_jobs(game_ids), "games", args.refresh)
    if "players" in groups:
        base = collector.fetch("LeagueDashPlayerStats", {
            "season": args.season, "season_type_all_star": args.season_type,
            "per_mode_detailed": "Totals", "measure_type_detailed_defense": "Base",
        }, max_age_h=catalog.SEASON_MAX_AGE_H)
        roster = sorted({(r["TEAM_ID"], r["PLAYER_ID"]) for r in result_rows(base or {})})
        run_jobs(collector, catalog.player_jobs(args.season, args.season_type, roster),
                 "players", args.refresh)
    if "recent" in groups:
        jobs = catalog.recent_jobs(args.season, dt.date.today())
        run_jobs(collector, jobs, "recent", args.refresh)
        # Only the latest window is read; drop the earlier days' requests.
        conn.execute("DELETE FROM raw.raw_response WHERE endpoint = 'LeagueDashPlayerStats'"
                     " AND params->>'season' = %s AND params ? 'date_from_nullable'"
                     " AND params->>'date_from_nullable' <> %s",
                     (args.season, jobs[0].params["date_from_nullable"]))
    if "coaches" in groups:
        start = int(args.season[:4])
        seasons = [f"{y}-{(y + 1) % 100:02d}" for y in range(COACHES_FROM, start + 1)]
        run_jobs(collector, catalog.coach_jobs(seasons, args.season), "coaches", args.refresh)
    if "matchups" in groups:
        base = collector.fetch("LeagueDashPlayerStats", {
            "season": args.season, "season_type_all_star": args.season_type,
            "per_mode_detailed": "Totals", "measure_type_detailed_defense": "Base",
        }, max_age_h=catalog.SEASON_MAX_AGE_H)
        # Players with real minutes; the rest barely appear in anyone's matchups.
        shooters = sorted({r["PLAYER_ID"] for r in result_rows(base or {}) if (r.get("MIN") or 0) >= MATCHUP_MIN_MINUTES})
        run_jobs(collector, catalog.matchup_jobs(args.season, args.season_type, shooters), "matchups", args.refresh)
    if "lineups" in groups:
        run_jobs(collector, catalog.lineup_jobs(args.season, args.season_type), "lineups", args.refresh)
        five = collector.fetch("LeagueDashLineups", catalog.lineup_jobs(args.season, args.season_type)[1].params)
        teams = sorted({r["TEAM_ID"] for r in result_rows(five or {})})
        run_jobs(collector, catalog.team_pair_jobs(args.season, args.season_type, teams), "pairs", args.refresh)
    if "history" in groups:
        start = int(args.season[:4])
        seasons = [f"{y}-{(y + 1) % 100:02d}" for y in range(HISTORY_FROM, start + 1)]
        run_jobs(collector, catalog.history_jobs(seasons, args.season), "history", args.refresh)
    if "teams" in groups:
        start = int(args.season[:4])
        seasons = [f"{y}-{(y + 1) % 100:02d}" for y in range(TEAMS_FROM, start + 1)]
        run_jobs(collector, catalog.team_jobs(seasons, args.season), "teams", args.refresh)
    if "careers" in groups:
        # Everyone on this season's league list plus everyone the app already shows.
        allp = collector.fetch("CommonAllPlayers", {"season": args.season, "league_id": "00",
                                                    "is_only_current_season": 1}, max_age_h=catalog.SEASON_MAX_AGE_H)
        ids = {r["PERSON_ID"] for r in result_rows(allp or {})}
        ids |= {r[0] for r in conn.execute("SELECT DISTINCT player_id FROM feat.player_stats")}
        run_jobs(collector, catalog.career_jobs(sorted(ids)), "careers", args.refresh)

    if "honors" in groups:
        ids = {r[0] for r in conn.execute("SELECT player_id FROM core.player")}
        team_ids = sorted(t["id"] for t in nba_teams.get_teams())
        run_jobs(collector, catalog.honor_jobs(sorted(ids), team_ids), "honors", args.refresh)

    log.info("done: %s", collector.stats)
    return 0 if collector.stats["failed"] == 0 else 2


def cmd_status(args) -> int:
    conn = db.connect()
    rows = conn.execute(
        """
        SELECT endpoint,
               count(*) FILTER (WHERE status = 'ok')    AS ok,
               count(*) FILTER (WHERE status = 'error') AS error,
               max(fetched_at)                          AS last_fetch
        FROM raw.raw_response
        WHERE params ->> 'season' = %(s)s OR params ->> 'season_nullable' = %(s)s
           OR params ? 'game_id'
        GROUP BY endpoint ORDER BY endpoint
        """,
        {"s": args.season},
    ).fetchall()
    print(f"{'endpoint':32} {'ok':>6} {'error':>6}  last fetch")
    for endpoint, ok, error, last in rows:
        print(f"{endpoint:32} {ok:>6} {error:>6}  {last:%Y-%m-%d %H:%M}")
    return 0


def cmd_roles(args) -> int:
    from ballstats import features, roles, views  # heavy imports only when needed

    conn = db.connect()
    db.init_schema(conn)
    if args.all:
        seasons = [r[0] for r in conn.execute(
            "SELECT DISTINCT params->>'season' FROM raw.raw_response WHERE endpoint = 'LeagueDashPtStats'"
            " AND status = 'ok' ORDER BY 1")]
        reference = args.reference or args.season
        print(f"rebuilding {seasons} on the {reference} model:", views.rebuild_all(conn, reference, seasons))
        return 0
    reference = args.reference or args.season
    info, off, de = features.build(conn, args.season, all_shots=reference != args.season)
    if reference != args.season:
        # Fit on the reference season, then project this season onto that model so the
        # roles carry the same meaning; the explorer views stay with the reference season.
        ref_info, ref_off, ref_de = features.build(conn, reference)
        for side, X, ref_X in (("offense", off, ref_off), ("defense", de, ref_de)):
            fit = roles.project(roles.fit_side(side, ref_X, ref_info["min"], reference), X, info["min"])
            print(f"{side}: projected {len(fit.weights)} players of {args.season} onto {fit.model_version} ({reference}),"
                  f" {int(fit.in_fit.sum())} with {roles.MIN_MINUTES}+ minutes")
            if not args.dry_run:
                roles.store(conn, args.season, fit)
    else:
        for side, X in (("offense", off), ("defense", de)):
            fit = roles.fit_side(side, X, info["min"], args.season)
            print(roles.report(fit, info, args.season))
            print()
            if not args.dry_run:
                roles.store(conn, args.season, fit)
                views.store_side(conn, args.season, fit, X, info)
    if not args.dry_run:
        views.store_stats(conn, args.season, info, off, de)
        from ballstats import blend
        print("blend:", blend.blend_roles(conn))
    return 0


def cmd_ratings(args) -> int:
    from ballstats import ratings

    conn = db.connect()
    db.init_schema(conn)
    print("ratings:", ratings.compute(conn))
    print("box totals:", ratings.store_box(conn))
    return 0


def cmd_teams(args) -> int:
    from ballstats import teams

    conn = db.connect()
    db.init_schema(conn)
    print("teams:", teams.compute(conn))
    return 0


def cmd_parse(args) -> int:
    from ballstats import core

    conn = db.connect()
    db.init_schema(conn)
    print("careers:", core.parse_careers(conn))
    print("honors:", core.parse_honors(conn))
    return 0


def cmd_matchup(args) -> int:
    from ballstats import matchup

    conn = db.connect()
    db.init_schema(conn)
    print("matchup:", matchup.compute(conn))
    return 0


def cmd_player_matchup(args) -> int:
    from ballstats import player_matchup

    conn = db.connect()
    db.init_schema(conn)
    print("player-matchup:", player_matchup.compute(conn))
    return 0


def cmd_role_synergy(args) -> int:
    from ballstats import lineup_synergy

    conn = db.connect()
    db.init_schema(conn)
    print("role-synergy:", lineup_synergy.compute(conn))
    return 0


def cmd_live_update(args) -> int:
    from ballstats import live

    conn = db.connect()
    db.init_schema(conn)
    print("live-update:", live.update(conn, args.days))
    return 0


def cmd_schedule_update(args) -> int:
    from ballstats import live

    conn = db.connect()
    db.init_schema(conn)
    print("schedule-update:", live.update_light(conn))
    return 0


def cmd_nba_injury_report(args) -> int:
    """Read the NBA's newest official injury report and show who each team lists. Uses no database, writes nothing."""
    from ballstats import live, nba_injury

    pdf, _, url = nba_injury.latest(live.session)
    rows, pending = nba_injury.parse(pdf, live.nba_team_names())
    print("nba-injury-report:", url.rsplit("/", 1)[-1])
    for (day, team), players in nba_injury.filings(rows, pending).items():
        print(day, team, "; ".join(f"{p['name']} {p['status']} ({nba_injury.short(p['reason'])})" for p in players) or "nobody listed")
    for r in pending:
        print(r["date"], r["team"], "not submitted yet")
    return 0


def cmd_snapshot(args) -> int:
    from ballstats import indexnow, live, predict, push

    conn = db.connect()
    db.init_schema(conn)
    try:       # teams file and change their lists until tipoff, and this run may be the last one before it
        print("injury report:", live.update_official(conn, live.player_index(conn))[1])
    except Exception as e:
        log.warning("the NBA's injury report is unavailable, predicting with the stored lists: %s", e)
    print("snapshot:", predict.snapshot(conn), "games")
    try:       # notifications go by the predictions just stored; a problem there must not fail the snapshot
        print("push:", push.run(conn))
    except Exception as e:
        log.exception("push notifications failed: %s", e)
    try:       # nor may telling the search engines which pages changed
        print("indexnow:", indexnow.run(conn))
    except Exception as e:
        log.warning("search engines were not told about changed pages, next run tries again: %s", e)
    return 0


def cmd_push_test(args) -> int:
    from ballstats import push

    conn = db.connect()
    if not args.endpoint:
        for r in conn.execute("SELECT id, language, failure_count, created_at, endpoint"
                              " FROM live.push_subscriptions ORDER BY id DESC LIMIT 20"):
            print(*r)
        return 0
    try:
        result = push.send_test(conn, args.endpoint)
    except ValueError as e:
        print("push-test:", e)
        return 1
    print("push-test:", result)
    return 0 if result == "ok" else 1


def cmd_ai_predict(args) -> int:
    from ballstats import ai_arena

    conn = db.connect()
    if (os.getenv("AI_BLIND_TEST_DAY") and not args.backtest
            and os.getenv("AI_BLIND_TEST_UNTIL", "") > dt.datetime.now(dt.timezone.utc).isoformat()):
        from ballstats import blind_test
        blind_test.run(conn, dt.date.fromisoformat(os.environ["AI_BLIND_TEST_DAY"]))
        return 0
    if args.backtest:   # reads only: no schema change, nothing stored
        out = ai_arena.backtest(conn, dt.date.fromisoformat(args.backtest), args.limit,
                                args.models.split(",") if args.models else None)
        if args.out:
            with open(args.out, "w") as f:
                json.dump(out, f, indent=2, default=str, ensure_ascii=False)
        print(json.dumps({k: v for k, v in out.items() if k not in ("briefs", "answers")}, indent=2, ensure_ascii=False))
        for gid, prompt in list(out["briefs"].items())[:1]:
            print(f"--- brief sent for game {gid} ---\n{prompt}\n---")
        for a in out["answers"]:
            pick = "abstained: " + str(a["error"]) if a["abstained"] else f'{a["winner"]} {a["home_win_prob"]:.2f} {a["reason"]}'
            print(f'{a["matchup"]:12} {a["final"]:8} {a["model"]:32} {"OK " if a["correct"] else "-- "} ${a["cost_usd"]:.5f}  {pick}')
        return 0
    if not all(conn.execute("SELECT to_regclass('live.ai_repick'), to_regclass('live.injury_report')").fetchone()):
        db.init_schema(conn)
    print("ai-predict:", ai_arena.run(conn, force=args.force))
    from ballstats import what_if
    what_if.run(conn)
    return 0


def cmd_daily_update(args) -> int:
    """The nightly nba stats refresh: collect the season so far, then rebuild what is derived from it.

    Cheap when nothing is new (requests already cached are skipped). Stops before touching `feat` if
    the collection did not fully succeed, e.g. when stats.nba.com refuses this host.
    """
    from ballstats import arena_tactics, athleticism, blend, guarding, shot_zones, shots, tactics

    def derive(conn):
        """What is read straight from the raw answers, whenever newer ones are there."""
        athleticism.refresh(conn)
        shot_zones.refresh(conn)
        tactics.refresh(conn)
        try:
            guarding.refresh(conn, args.season)
        except Exception:       # used by the AI arena's brief only, which does without
            log.exception("who guarded whom: not read")

    reference = args.reference or blend.previous(args.season)
    conn = db.connect()
    db.init_schema(conn)
    shots.collect(conn, dt.date.today())
    derive(conn)
    have = conn.execute(
        "SELECT count(*) FROM raw.raw_response WHERE endpoint = 'LeagueDashPtStats' AND status = 'ok'"
        " AND params->>'season' = %s", (reference,)).fetchone()[0]
    conn.close()
    if not have:
        log.error("raw data for %s is missing; load it first (scripts/push_db.sh raw feat), "
                  "otherwise every past season would be refetched", reference)
        return 1

    collect = argparse.Namespace(season=args.season, season_type="Regular Season", refresh=False,
                                 groups="season,games,players,history,teams,recent")
    code = cmd_collect(collect)
    if code == 3:   # not an error for an hourly job: the cache keeps the progress
        log.info("collection not finished; resuming next run. feat left as it was")
        return 0
    # Keep the arena-only requests outside the feature refresh success gate.
    try:
        with db.connect() as conn:
            arena_tactics.collect_defense(conn, args.season)
    except Exception:
        log.exception("Optional arena team defense unavailable")
    if code:
        log.error("collection incomplete (exit %d); feat left as it was", code)
        return code
    if not collect.stats["fetched"]:
        log.info("nothing new on stats.nba.com; feat is up to date")
        return 0
    cmd_roles(argparse.Namespace(season=args.season, reference=reference, all=False, dry_run=False))
    cmd_ratings(args)
    cmd_teams(args)
    with db.connect() as conn:
        derive(conn)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ballstats")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="create the raw schema")

    collect = sub.add_parser("collect", help="fetch one season into raw.raw_response")
    collect.add_argument("--season", default=current_season())
    collect.add_argument("--season-type", default="Regular Season",
                         choices=["Regular Season", "Playoffs", "PlayIn"])
    collect.add_argument("--groups", default=",".join(GROUPS),
                         help=f"comma-separated subset of {','.join(GROUPS + OPTIONAL_GROUPS)}")
    collect.add_argument("--refresh", action="store_true",
                         help="refetch even requests that are cached and fresh")

    status = sub.add_parser("status", help="per-endpoint counts for a season")
    status.add_argument("--season", default=current_season())

    sub.add_parser("parse", help="parse raw responses into the core tables (players, seasons, careers)")
    sub.add_parser("ratings", help="compute season OVR and peak / career ratings")
    sub.add_parser("teams", help="team style profiles and offensive systems (after roles and ratings)")

    sub.add_parser("player-matchup", help="offensive x defensive player-type matchups from LeagueSeasonMatchups (after roles and collect --groups matchups)")
    sub.add_parser("role-synergy", help="offensive role pairs that play better or worse together (after roles and collect --groups lineups)")
    sub.add_parser("matchup", help="offence x defence system matchups with team quality removed (after teams and live-update)")

    live_p = sub.add_parser("live-update", help="finished games and the injury report from ESPN (the daily cron job)")
    live_p.add_argument("--days", type=int, default=3, help="look back this many days for games not stored yet")

    sub.add_parser("schedule-update", help="schedule and scores, injury report and standings from ESPN (the hourly cron job)")

    sub.add_parser("nba-injury-report", help="read the NBA's newest official injury report and show who each team lists; writes nothing")

    sub.add_parser("snapshot", help="store the predictions of today's and the next 3 days' games with every input, games that have tipped off left as they are (the hourly cron job)")

    push_p = sub.add_parser("push-test", help="send a test notification to one stored push subscription")
    push_p.add_argument("--endpoint", help="the subscription's endpoint URL; left out: list the 20 newest subscriptions")

    ai_p = sub.add_parser("ai-predict", help="AI arena: language models pick today's games through OpenRouter (the hourly ai cron job)")
    ai_p.add_argument("--force", action="store_true", help="compatibility flag, respects both timing windows")
    ai_p.add_argument("--backtest", metavar="DATE", help="test run on that day's finished games; stores nothing")
    ai_p.add_argument("--limit", type=int, help="with --backtest: at most this many games")
    ai_p.add_argument("--models", help="with --backtest: comma-separated OpenRouter model ids (default: all)")
    ai_p.add_argument("--out", help="with --backtest: write the full result (briefs, answers) to this JSON file")

    daily_p = sub.add_parser("daily-update", help="nba stats refresh of the current season, then roles / ratings / teams (the nightly job)")
    daily_p.add_argument("--season", default=current_season())
    daily_p.add_argument("--reference", help="role model season (default: the previous season)")

    roles_p = sub.add_parser("roles", help="fit role families and archetype mixes for a season")
    roles_p.add_argument("--season", default=current_season())
    roles_p.add_argument("--reference", help="fit on this season and project --season onto it")
    roles_p.add_argument("--all", action="store_true",
                         help="every season with tracking data on the --reference model, plus the career view")
    roles_p.add_argument("--dry-run", action="store_true", help="print the report, store nothing")

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        stream=sys.stdout)

    if args.command == "init-db":
        print("applied:", ", ".join(db.init_schema(db.connect())))
        return 0
    if args.command == "collect":
        return cmd_collect(args)
    if args.command == "roles":
        return cmd_roles(args)
    if args.command == "parse":
        return cmd_parse(args)
    if args.command == "ratings":
        return cmd_ratings(args)
    if args.command == "schedule-update":
        return cmd_schedule_update(args)
    if args.command == "nba-injury-report":
        return cmd_nba_injury_report(args)
    if args.command == "snapshot":
        return cmd_snapshot(args)
    if args.command == "push-test":
        return cmd_push_test(args)
    if args.command == "live-update":
        return cmd_live_update(args)
    if args.command == "ai-predict":
        return cmd_ai_predict(args)
    if args.command == "teams":
        return cmd_teams(args)
    if args.command == "daily-update":
        return cmd_daily_update(args)
    if args.command == "matchup":
        return cmd_matchup(args)
    if args.command == "role-synergy":
        return cmd_role_synergy(args)
    if args.command == "player-matchup":
        return cmd_player_matchup(args)
    return cmd_status(args)
