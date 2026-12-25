"""Who guarded whom. For every finished game the NBA publishes how many possessions each defender spent on each scorer and
what came of them (BoxScoreMatchupsV3). `daily-update` collects that and has refresh() keep it per game in live.guarding.
Season adds up the games before a day and gives the AI arena's brief the players' own matchups: the possessions and
points, next to the points that were to be expected.

A possession here is the NBA's partial possession: the share of it a defender spent on a scorer."""
import datetime as dt
import logging
import math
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
PRIOR = 100         # possessions at the league's pace added to a scorer's, so that a few of his do not make an expectation
MIN_GUARDED = 100   # possessions a player needs for a line of his own
MIN_PAIR = 5        # possessions two players need to be listed as a pair
MIN_TOP = 10        # possessions that make a player one of the scorers of a game
DEFENDERS, SCORERS, PAIRS = 5, 3, 8     # most lines per team, and per game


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
        self.scored = defaultdict(lambda: [0, 0])       # scorer -> possessions, points
        self.faced = defaultdict(lambda: [0, 0])        # scorer, defenders' band -> the same
        self.men = defaultdict(set)                     # defender -> the scorers he guarded
        played = Counter()
        sides = [side for _, pairs in games for side in pairs.values()]
        for side in sides:
            for o, d, *stats in side:
                _add(self.pair[o, d], stats)
                _add(self.scored[o], stats[:2])
                _add(self.faced[o, self.band.get(d)], stats[:2])
                self.men[d].add(o)
            played.update({r[0] for r in side})
        league = defaultdict(lambda: [0, 0])            # scorers' band, defenders' band -> the same
        for (o, b), made in self.faced.items():
            _add(league[self.band.get(o), b], made)
        self.rate = {bands: points/poss for bands, (poss, points) in league.items()}
        self.prior = PRIOR * sum(points for _, points in league.values()) / sum(poss for poss, _ in league.values())
        self.base = Counter()       # scorer -> the points the league's scorers of his height would make on the defenders he has seen
        for (o, b), (poss, _) in self.faced.items():
            self.base[o] += poss * self.rate[self.band.get(o), b]
        # How far the points of a pair stray from what was to be expected, in points squared per possession.
        off = [(points - poss*self._expect(o, d, own=True), poss) for side in sides for o, d, poss, points, *_ in side]
        self.noise = sum(x*x for x, _ in off) / sum(poss for _, poss in off)
        # The share of the other team's top scorer each defender took in his games. The top scorer is the one of that game's
        # scorers with the most points a game this season.
        average = {o: points/played[o] for o, (_, points) in self.scored.items()}
        took, there = Counter(), Counter()
        for side in sides:
            poss = defaultdict(Counter)
            for o, d, n, *_ in side:
                poss[o][d] += n
            regulars = [o for o, by in poss.items() if by.total() >= MIN_TOP]
            if regulars:
                top = poss[max(regulars, key=average.get)]
                for d in {r[1] for r in side}:
                    took[d] += top[d]
                    there[d] += top.total()
        self.on_top = {d: took[d]/n for d, n in there.items()}

    def _expect(self, o: int, d: int, own: bool = False) -> float:
        """Points per possession for scorer o on defender d: what the league's scorers of o's height make on defenders of
        d's height, times how o does against that on everyone else (own: on everyone)."""
        rate = self.rate[self.band.get(o), self.band.get(d)]
        poss, points = (0, 0) if own else self.pair[o, d][:2]
        return rate * (self.scored[o][1]-points + self.prior) / (self.base[o]-poss*rate + self.prior)

    def _line(self, poss: float, points: int, expected: float) -> list:
        """[possessions, points, expected points, whether the gap is more than chance]"""
        return [round(poss), points, round(expected), abs(points-expected) > 2*math.sqrt(self.noise*poss)]

    def defending(self, d: int) -> list | None:
        """All the scorers he guarded, and his share of the opposing top scorer's possessions in %."""
        men = [(o, *self.pair[o, d][:2]) for o in self.men.get(d, ())]
        poss = sum(n for _, n, _ in men)
        if poss < MIN_GUARDED:
            return None
        return [*self._line(poss, sum(p for *_, p in men), sum(n*self._expect(o, d) for o, n, _ in men)), round(100*self.on_top.get(d, 0))]

    def scoring(self, o: int) -> list | None:
        """A line for each of BANDS: how he does on defenders of that height against his own season."""
        poss, points = self.scored.get(o, (0, 0))
        if poss < MIN_GUARDED:
            return None
        seen = [self.faced.get((o, b), (0, 0)) for b in range(len(BANDS))]
        return [self._line(n, p, n * self.rate[self.band.get(o), b] * points/self.base[o]) if n >= 1 else None
                for b, (n, p) in enumerate(seen)]

    def check(self) -> str:
        """A few numbers for the job's log, to tell whether the NBA's answers still mean what this module takes them for."""
        lines = [x for d in self.men if (x := self.defending(d))]
        longest = sorted(self.pair.items(), key=lambda kv: -kv[1][0])[:5]
        return (f"{self.games} games; {sum(n for n, _ in self.scored.values())/self.games:.0f} possessions a game; points per 100 by "
                "height of scorer/defender: " + ", ".join(f"{o}/{d} {100*r:.1f}" for (o, d), r in sorted(
                    (k, r) for k, r in self.rate.items() if None not in k))
                + f"; heights unknown: {len(set(self.scored) - set(self.band))} of {len(self.scored)}; spread {self.noise:.2f}; "
                f"{sum(x[3] for x in lines)} of {len(lines)} defenders beyond chance; most possessions (scorer, defender): "
                + ", ".join(f"{o} {d} {n:.0f} poss {p} pts" for (o, d), (n, p, *_) in longest))

    def side(self, rotation: list[dict]) -> dict:
        """One team's own matchups, from its rotation (arena_stats.rotation, by minutes)."""
        here = [p for p in rotation if (p["status"] or "").lower() not in OUT]
        lines = lambda players, line: [[p["name"], found] for p in players if (found := line(p["player_id"]))]
        return dict(defending=lines(here[:DEFENDERS], self.defending),
                    scoring=lines(sorted(here, key=lambda p: -p["pts"])[:SCORERS], self.scoring))

    def between(self, home: list[dict], away: list[dict]) -> list[list]:
        """The pairs of the two rotations that have met this season, the longest first."""
        sides = [[p for p in side if (p["status"] or "").lower() not in OUT] for side in (home, away)]
        met = [(o["name"], d["name"], self.pair[key]) for scorers, defenders in (sides, sides[::-1]) for o in scorers
               for d in defenders if (key := (o["player_id"], d["player_id"])) in self.pair]
        met = sorted((m for m in met if m[2][0] >= MIN_PAIR), key=lambda m: -m[2][0])[:PAIRS]
        return [[self.season, o, d, round(poss, 1), points, f"{fgm}-{fga}", f"{tpm}-{tpa}"]
                for o, d, (poss, points, fgm, fga, tpm, tpa) in met]


def legend(tracked: dict) -> str:
    return (f"Tracked matchups are the players' own, this regular season through {tracked['through']}. A possession counts by the "
            "share of it the defender spent on the scorer. Expected points: for a defender, what the same scorers make on everyone "
            "else; for a scorer, his own season rate; both adjusted for height. * = more than chance (2 SD); no * = normal variation.\n")


def render(side: dict) -> list[str]:
    """The lines of one team's block of the brief."""
    line = lambda x: "-" if x is None else f"{x[0]}/{x[1]}/{x[2]}{'*' if x[3] else ''}"
    lines = []
    if side["defending"]:
        lines.append("Tracked defending, possessions/points allowed/expected (his share of the opposing top scorer's possessions): "
                     + "; ".join(f"{name} {line(x)} ({x[4]}%)" for name, x in side["defending"]))
    if side["scoring"]:
        lines.append(f"Tracked scoring on defenders {' | '.join(BANDS)} cm, possessions/points/expected: "
                     + "; ".join(f"{name} {' | '.join(map(line, bands))}" for name, bands in side["scoring"]))
    return lines
