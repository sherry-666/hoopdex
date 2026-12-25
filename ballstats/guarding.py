"""Who guarded whom. For every finished game the NBA publishes how many possessions each defender spent on each scorer and
what came of them (BoxScoreMatchupsV3). `daily-update` collects that and has refresh() keep it per game in live.guarding.
Season adds up the games before a day and gives the AI arena's brief the players' own matchups.

A possession here is the NBA's partial possession, the share of it a defender had the scorer, while a basket counts on one
defender only. In the first 448 games of 2026-27 small scorers made 36.5 points per 100 on defenders from 206 cm and 20.9 on
small ones, which looks like late pickups at the rim more than like poor defending. That is why no number here rates a
defender: points allowed next to expected ones would mark a team's rim protector as its worst."""
import datetime as dt
import logging
from bisect import bisect
from collections import Counter, defaultdict

from psycopg.types.json import Jsonb

from ballstats.collector import result_rows
from ballstats.opportunity import OUT

log = logging.getLogger(__name__)
VERSION = 1         # raise it when read() changes: games read by older code are read again
STATS = ("partialPossessions", "playerPoints", "matchupFieldGoalsMade", "matchupFieldGoalsAttempted",
         "matchupThreePointersMade", "matchupThreePointersAttempted")
MAX_GAP = 0.25      # most the tracked points of a game may miss the players' box scores by, as a share of all points
BATCH = 25          # games read at a time: one answer is a few hundred kB

BANDS = ("up to 193", "196-203", "206+")    # cm, for heights up to 6'4", 6'5"-6'8" and from 6'9"
MIN_GUARDED = 100   # possessions a player needs for a line of his own
MIN_PAIR = 5        # possessions two players need to be listed as a pair
MIN_TOP = 10        # possessions that make a player one of the scorers of a game
DEFENDERS, PAIRS = 5, 8     # most players of a team, and pairs of a game
SIZES = (1, 4, 16)  # for the log: possessions of a pair in one game, the bounds between brief and lasting matchups


def read(body: dict, points: dict[int, int]) -> dict[str, list]:
    """One game as {"home": [[scorer, defender, possessions, points, FGM, FGA, 3PM, 3PA], ...], "away": [...]}, by the
    scorer's team. points: what each player scored by the box score. That tells which of the two players in a row of the
    NBA's answer is the scorer; ValueError for a game that does not add up to it either way."""
    box = next((v for k, v in body.items() if k.startswith("boxScore") and isinstance(v, dict)), {})
    rows = {side: [(int(p["personId"]), int(m["personId"]), *(m["statistics"].get(k) or 0 for k in STATS))
                   for p in (box.get(side+"Team") or {}).get("players") or [] for m in p.get("matchups") or []]
            for side in ("home", "away")}
    every = rows["home"] + rows["away"]
    points = {p: points[p] for p in {p for r in every for p in r[:2]} if p in points}
    total = sum(points.values())
    if total < 100:
        raise ValueError("no box score to compare with")

    def gap(who):
        tracked = Counter()
        for r in every:
            tracked[r[who]] += r[3]
        return sum(abs(tracked[p] - scored) for p, scored in points.items()) / total
    first, second = gap(0), gap(1)
    if min(first, second) > MAX_GAP:
        raise ValueError(f"off by {first:.0%} of the points one way, {second:.0%} the other")
    if second < first:      # the player listed under his team is the defender: its rows are the other team's scoring
        rows = {side: [(o, d, *stats) for d, o, *stats in rows[other]] for side, other in (("home", "away"), ("away", "home"))}
    return {side: [[o, d, round(poss, 1), *map(int, stats)] for o, d, poss, *stats in found if poss > 0]
            for side, found in rows.items()}


def refresh(conn, season: str) -> None:
    """Read the games of a regular season that came in since the last time."""
    finder = conn.execute("""SELECT body FROM raw.raw_response WHERE status='ok' AND endpoint='LeagueGameFinder'
        AND params->>'season_nullable'=%s AND params->>'season_type_nullable'='Regular Season'
        AND params->>'player_or_team_abbreviation'='T' ORDER BY fetched_at DESC LIMIT 1""", (season,)).fetchone()
    dates = {r["GAME_ID"]: dt.date.fromisoformat(str(r["GAME_DATE"])[:10]) for r in result_rows(finder[0])} if finder else {}
    stored = {g for g, in conn.execute("SELECT game_id FROM live.guarding WHERE season=%s AND version=%s", (season, VERSION))}
    new = sorted(g for g, in conn.execute("""SELECT params->>'game_id' FROM raw.raw_response
        WHERE endpoint='BoxScoreMatchupsV3' AND status='ok'""") if g in dates and g not in stored)
    if not new:
        return
    tracked = scored = 0
    unread = {}
    for batch in (new[i:i+BATCH] for i in range(0, len(new), BATCH)):
        points = defaultdict(dict)      # a player has one game a day
        for day, player, n in conn.execute("""SELECT game_date, player_id, pts FROM live.player_game
                WHERE season=%s AND game_date=ANY(%s) AND pts IS NOT NULL""", (season, sorted({dates[g] for g in batch}))):
            points[day][player] = n
        for game, body in conn.execute("""SELECT params->>'game_id', body FROM raw.raw_response
                WHERE endpoint='BoxScoreMatchupsV3' AND status='ok' AND params->>'game_id'=ANY(%s)""", (batch,)).fetchall():
            box = points[dates[game]]
            try:
                pairs = read(body, box)
            except (AttributeError, KeyError, TypeError, ValueError) as e:
                unread[game] = f"{type(e).__name__}: {e}"
                continue
            rows = pairs["home"] + pairs["away"]
            tracked += sum(r[3] for r in rows if r[0] in box)
            scored += sum(box[p] for p in {p for r in rows for p in r[:2]} if p in box)
            conn.execute("""INSERT INTO live.guarding (game_id, season, game_date, version, pairs) VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (game_id) DO UPDATE SET version=excluded.version, pairs=excluded.pairs""",
                         (game, season, dates[game], VERSION, Jsonb(pairs)))
    log.info("who guarded whom %s: read %d of %d new games, %.1f%% of the points in their box scores", season,
             len(new)-len(unread), len(new), 100*tracked/max(scored, 1))
    for game, why in list(unread.items())[:5]:
        log.warning("who guarded whom: %s left out, %s", game, why)
    so_far = load(conn, season, dt.date.max)
    if so_far:
        log.info("who guarded whom so far: %s", so_far.check())


def load(conn, season: str, day: dt.date) -> "Season | None":
    """The season's tracked matchups before `day`."""
    if not conn.execute("SELECT to_regclass('live.guarding')").fetchone()[0]:
        return None
    games = conn.execute("SELECT game_date, pairs FROM live.guarding WHERE season=%s AND version=%s AND game_date<%s",
                         (season, VERSION, day)).fetchall()
    if not games:
        return None
    before = f"{int(season[:4])-1}-{int(season[:4])%100:02d}"
    inches = {}
    for body, in conn.execute("""SELECT body FROM raw.raw_response WHERE endpoint='LeagueDashPlayerBioStats' AND status='ok'
            AND params->>'season'=ANY(%s) AND params->>'season_type_all_star'='Regular Season' ORDER BY params->>'season'""",
                              ([before, season],)):
        inches.update((r["PLAYER_ID"], float(r["PLAYER_HEIGHT_INCHES"])) for r in result_rows(body) if r.get("PLAYER_HEIGHT_INCHES"))
    return Season(season, games, inches)


def _add(total: list, more) -> None:
    for i, x in enumerate(more):
        total[i] += x


class Season:
    def __init__(self, season: str, games: list[tuple[dt.date, dict]], inches: dict[int, float]):
        self.season, self.games, self.through = season, len(games), max(day for day, _ in games)
        self.band = {p: (h > 76) + (h > 80) for p, h in inches.items()}     # player -> index in BANDS
        self.pair = defaultdict(lambda: [0]*6)          # scorer, defender -> possessions, points, FGM, FGA, 3PM, 3PA
        self.guarded = defaultdict(lambda: [0]*len(BANDS))      # defender -> possessions on scorers of each band
        self.sizes = defaultdict(lambda: [0, 0])        # index in SIZES -> possessions, points
        played, scored = Counter(), Counter()
        sides = [side for _, pairs in games for side in pairs.values()]
        for side in sides:
            for o, d, *stats in side:
                _add(self.pair[o, d], stats)
                _add(self.sizes[bisect(SIZES, stats[0])], stats[:2])
                if o in self.band:
                    self.guarded[d][self.band[o]] += stats[0]
                scored[o] += stats[1]
            played.update({r[0] for r in side})
        # The share of the other team's top scorer each defender took in his games. The top scorer is the one of that game's
        # scorers with the most points a game this season.
        took, there = Counter(), Counter()
        for side in sides:
            poss = defaultdict(Counter)
            for o, d, n, *_ in side:
                poss[o][d] += n
            regulars = [o for o, by in poss.items() if by.total() >= MIN_TOP]
            if regulars:
                top = poss[max(regulars, key=lambda o: scored[o]/played[o])]
                for d in {r[1] for r in side}:
                    took[d] += top[d]
                    there[d] += top.total()
        self.on_top = {d: took[d]/n for d, n in there.items()}

    def guarding(self, d: int) -> list | None:
        """The share of his possessions on scorers of each band, and his share of the opposing top scorer's possessions, in %."""
        by = self.guarded.get(d, [0])
        if sum(by) < MIN_GUARDED:
            return None
        return [[round(100*n/sum(by)) for n in by], round(100*self.on_top.get(d, 0))]

    def check(self) -> str:
        """A few numbers for the job's log, to tell whether the NBA's answers still mean what this module takes them for."""
        total = sum(n for n, _ in self.sizes.values())
        players = {p for pair in self.pair for p in pair}
        lines = {d: x for d in self.guarded if (x := self.guarding(d))}
        longest = sorted(self.pair.items(), key=lambda kv: -kv[1][0])[:5]
        stoppers = sorted(lines, key=lambda d: -self.on_top.get(d, 0))[:12]
        return (f"{self.games} games; {total/self.games:.0f} possessions a game; heights unknown: {len(players - set(self.band))} of "
                f"{len(players)}; points per 100 by a pair's possessions in the game, bounds {SIZES}: "
                + ", ".join(f"{100*points/n:.0f} ({n/total:.0%})" for _, (n, points) in sorted(self.sizes.items()))
                + "; most possessions (scorer, defender): "
                + ", ".join(f"{o} {d} {n:.0f} poss {points} pts" for (o, d), (n, points, *_) in longest)
                + f"; {len(lines)} defenders, most of the opposing top scorers: "
                + ", ".join(f"{d} {lines[d][1]}% ({'/'.join(map(str, lines[d][0]))})" for d in stoppers))

    def side(self, rotation: list[dict]) -> list[list]:
        """One team's defenders, from its rotation (arena_stats.rotation, by minutes)."""
        here = [p for p in rotation if (p["status"] or "").lower() not in OUT][:DEFENDERS]
        return [[p["name"], *found] for p in here if (found := self.guarding(p["player_id"]))]

    def between(self, home: list[dict], away: list[dict]) -> list[list]:
        """The pairs of the two rotations that have met this season, the longest first."""
        sides = [[p for p in side if (p["status"] or "").lower() not in OUT] for side in (home, away)]
        met = [(o["name"], d["name"], self.pair[key]) for scorers, defenders in (sides, sides[::-1]) for o in scorers
               for d in defenders if (key := (o["player_id"], d["player_id"])) in self.pair]
        met = sorted((m for m in met if m[2][0] >= MIN_PAIR), key=lambda m: -m[2][0])[:PAIRS]
        return [[self.season, o, d, round(poss, 1), points, f"{fgm}-{fga}", f"{tpm}-{tpa}"]
                for o, d, (poss, points, fgm, fga, tpm, tpa) in met]


def legend(tracked: dict) -> str:
    return (f"Tracked matchups are the players' own, this regular season through {tracked['through']}. A possession is shared among the "
            "defenders by the time each had the scorer, while a basket counts on one of them only. So many points in few possessions "
            "may mean a late pickup, not poor defending.\n")


def render(side: list[list]) -> list[str]:
    """The line of one team's block of the brief."""
    return [f"Tracked guarding, % of his possessions on scorers {' | '.join(BANDS)} cm (% of the opposing top scorer's possessions "
            "he took): " + "; ".join(f"{name} {'|'.join(map(str, bands))} ({top})" for name, bands, top in side)] if side else []
