"""Pregame role expansion evidence. No ratings or outcomes from the target game."""
import datetime as dt
import logging
from collections import defaultdict
from statistics import mean

from ballstats import athleticism, live, names

log = logging.getLogger(__name__)
# ESPN says Suspension. Doubtful players hardly ever play (predict.PLAYS); probable and available ones count as active.
OUT = {"out", "suspended", "suspension", "inactive", "doubtful"}
UNCERTAIN = {"questionable", "day-to-day", "game time decision"}


def load(conn, team, season, day, cutoff):
    from psycopg.rows import dict_row
    try:
        with conn.transaction():
            left, joined = moves(conn, team, season, day)
    except Exception:
        log.exception("Roster moves unavailable for %s; using box scores as they are", team)
        left, joined = set(), {}
    with conn.cursor(row_factory=dict_row) as c:
        c.execute("""SELECT g.game_id,g.game_date,g.player_id,coalesce(p.name,
                    (SELECT max(s.name) FROM feat.player_stats s WHERE s.player_id=g.player_id)) AS name,g.started,g.min,g.pts,g.reb,
                    g.ast,g.stl,g.blk,g.tov,g.fga,g.fta,g.team_score,g.opp_score
                FROM live.player_game g LEFT JOIN core.player p USING (player_id)
                WHERE g.team=%s AND g.season=%s AND g.season_type=2 AND g.game_date<%s
                ORDER BY g.game_date,g.game_id,g.player_id""", (team, season, day))
        rows = names.fill(conn, c.fetchall())
    return Team(rows, day, motors(conn, rows, season, cutoff), left, joined)


def pregame(day):
    """Today's or a later game: today's rosters apply. An earlier day keeps to its box scores."""
    return day >= dt.datetime.now(live.EASTERN).date()


def moves(conn, team, season, day, current=None):
    """Who left `team` and who joined it during the regular season, from box scores before `day` (see changes).
    For a game today or later, also the team stats.nba.com lists each player on now (feat.player_stats), so a trade
    counts before the player's first game for his new team."""
    from psycopg.rows import tuple_row
    cur = conn.cursor(row_factory=tuple_row)   # the web pool's connections hand out dict rows
    spans = defaultdict(dict)
    for pid, t, first, last in cur.execute(
            """SELECT player_id, team, min(game_date), max(game_date) FROM live.player_game
               WHERE season=%(season)s AND season_type=2 AND game_date<%(day)s AND player_id IN (
                   SELECT player_id FROM live.player_game
                   WHERE season=%(season)s AND season_type=2 AND game_date<%(day)s AND team=%(team)s
                   UNION SELECT player_id FROM feat.player_stats WHERE season=%(season)s AND team=%(team)s)
               GROUP BY player_id, team""", dict(season=season, day=day, team=team)):
        spans[pid][t] = (first, last)
    if current is None:
        current = pregame(day)
    now = {}
    if current and spans:
        now = dict(cur.execute("SELECT player_id, team FROM feat.player_stats WHERE season=%s AND player_id = ANY(%s)"
                                " AND team IS NOT NULL", (season, list(spans))).fetchall())
    return changes(spans, team, now)


def changes(spans, team, now=None):
    """(left, joined) for `team`. spans: player -> {team: (first, last game date)}; now: player -> current team.
    left: players whose latest game is for another team, or who are listed now on a team they have not played for
    yet.
    joined: player -> first game here (None before it), for players whose games here began after games elsewhere,
    or who are listed here now after playing only elsewhere."""
    now = now or {}
    left, joined = set(), {}
    for pid, by_team in spans.items():
        here = by_team.get(team)
        other = [span for t, span in by_team.items() if t != team]
        latest = max((last for _, last in other), default=None)
        listed = now.get(pid)
        if here:
            # A game here after every game elsewhere outranks a listing that has not caught up yet.
            back = latest is None or here[1] > latest
            if not back or listed and listed != team and listed not in by_team:
                left.add(pid)
            elif any(first < here[0] for first, _ in other):
                joined[pid] = here[0]
        elif other and listed == team:
            joined[pid] = None
    return left, joined


def motors(conn, rows, season, cutoff):
    paths = athleticism.series(conn, list({r['player_id'] for r in rows}), season, cutoff)
    return {pid: path[-1]['parts']['motor'] for pid, path in paths.items()
            if path[-1]['season'] == season and 'motor' in path[-1]['parts']
            and 0 <= (cutoff.date() - dt.date.fromisoformat(path[-1]['date'])).days <= 14}


def attempts(r):
    return r['fga'] + .44*r['fta']


def usage(r):
    return (attempts(r) + r['tov']) * 36 / r['min']


def summary(rows):
    if not rows:
        return None
    n = len(rows)
    total = sum(map(attempts, rows))
    s = {k: sum(r[k] for r in rows) for k in ('min','pts','reb','ast','stl','blk','tov')}
    # Box production per minute, with possession costs. Not an estimate of plus-minus.
    value = s['pts'] - 1.1*total + .42*s['reb'] + .75*s['ast'] + s['stl'] + .8*s['blk'] - s['tov']
    return dict(n=n, **{k: round(v/n, 1) for k,v in s.items()},
                ts=round(50*s['pts']/total, 1) if total else None,
                load=round(36*(total+s['tov'])/s['min'], 1),
                rate=round(value*36/s['min'], 2))


def contrast(a, b):
    if not a or not b or min(a['n'], b['n']) < 2:
        return None
    n = min(a['n'], b['n'])
    return max(-10, min(10, a['rate']-b['rate'])) * n/(n+6)


class Team:
    def __init__(self, rows, day, motor, left=(), joined=None):
        """left: players traded or released since playing here, dropped from the plan. joined: player -> first game
        here; a newcomer's minutes count only over the team games since then."""
        self.motor = motor
        self.left = set(left)
        self.joined = {p: d for p, d in (joined or {}).items() if d is not None}
        self.games = {}
        self.dates = {}
        self.players = defaultdict(list)
        self.names = {}
        for r in sorted(rows, key=lambda r: (r['game_date'], r['game_id'])):
            if r['game_date'] >= day or r['team_score'] is None or r['opp_score'] is None:
                continue
            pid = r['player_id']
            if r.get('mine', True) and pid and r.get('name'):
                self.games.setdefault(r['game_id'], len(self.games))
                self.dates[r['game_id']] = r['game_date']
                self.names[pid] = r['name']
                if (r['min'] or 0) > 0 and all(r[k] is not None for k in
                        ('pts','reb','ast','stl','blk','tov','fga','fta')):
                    self.players[pid].append(r)
        self.played = {p: {r['game_id'] for r in rows} for p,rows in self.players.items()}
        self.recent = set(list(self.games)[-10:])

    def split(self, pid, mate):
        # Limit to the teammate's tenure. Missing from a box means no appearance,
        # not necessarily a documented injury.
        start = self.players[mate][0]['game_date']
        rows = [r for r in self.players[pid] if r['game_date'] >= start]
        return tuple(summary([r for r in rows if (r['game_id'] in self.played[mate]) == active])
                     for active in (False, True))

    def profile(self, pid, missing=()):
        rows = self.players.get(pid)
        if not rows:
            return None
        base = summary(rows)
        threshold = min(36, max(15, round(base['min']+4)))
        # Downweight likely garbage time by excluding lopsided games from the score.
        close = [r for r in rows if abs(r['team_score']-r['opp_score']) <= 20 and r['min'] >= 8]
        pairs = {}
        for key, test in [('minutes', lambda r: r['min'] >= threshold),
                          ('usage', lambda r: usage(r) >= base['load']+2),
                          ('start', lambda r: bool(r['started']))]:
            pairs[key] = [summary([r for r in close if test(r) == flag]) for flag in (True, False)]
        mates = []
        for mate, games in self.players.items():
            if mate == pid or mate in self.left or len(games) < 3 or mean(r['min'] for r in games) < 18:
                continue
            out, active = self.split(pid, mate)
            if out and active and min(out['n'], active['n']) >= 2:
                mates.append(dict(id=mate, name=self.names[mate], out=out, active=active,
                                  mpg=round(mean(r['min'] for r in games), 1)))
        mates.sort(key=lambda m: (m['id'] in missing, m['mpg']), reverse=True)
        relevant = [m for m in mates if m['id'] in missing] if missing else mates[:3]
        effects = [contrast(*pair) for pair in pairs.values()]
        if relevant:
            effects.append(mean(contrast(m['out'], m['active']) for m in relevant))
        usable = [x for x in effects if x is not None]
        motor = self.motor.get(pid)
        score = None
        if len(close) >= 6 and usable:
            score = round(max(0, min(100, 50 + 5*mean(usable) + .08*((motor if motor is not None else 50)-50))))
        return dict(id=pid, name=self.names[pid], base=base, threshold=threshold, pairs=pairs,
                    mates=mates, motor=motor, score=score, comparisons=len(usable))

    def plan(self, injuries, extra=()):
        statuses = {live.norm(i['name']): i['status'].lower() for i in injuries if i.get('status')}
        status = {p: statuses.get(live.norm(n or ''), '') for p,n in self.names.items()}
        here = {p: rs for p, rs in self.players.items() if p not in self.left}
        uncertain = [p for p in here if status[p] in UNCERTAIN]
        missing = {p for p in here if status[p] in OUT or p in extra and p in uncertain}
        # Recent share of team minutes (including zeroes), normalized for overtime.
        raw = {p: sum(r['min'] for r in rs if r['game_id'] in self.recent)
               for p,rs in here.items() if self.played[p] & self.recent}
        # A newcomer was not on the team for the earlier games: scale his minutes since he joined to the window.
        for p, start in self.joined.items():
            since = [g for g in self.recent if self.dates[g] >= start]
            if p in raw and since:
                raw[p] *= len(self.recent) / len(since)
        available = sorted(set(raw)-missing)
        options = [dict(id=p, name=self.names[p]) for p in uncertain if p in raw]
        result = dict(options=options, out=[self.names[p] for p in sorted(missing)], rows=[],
                      major=sum(mean(r['min'] for r in self.players[p]) >= 24 for p in missing if p in raw))
        if len(available) < 6 or len(self.games) < 3:
            return result
        # Returning regulars should not be treated like end-of-bench players after missed games.
        for p in raw:
            recent = [r for r in self.players[p] if r['game_id'] in self.recent]
            if len(self.players[p]) >= 5 and recent[-1]['game_id'] in list(self.games)[-2:]:
                raw[p] = max(raw[p], len(self.recent)*mean(r['min'] for r in recent)*.9)
        total = sum(raw.values())
        baseline = {p: 240*v/total for p,v in raw.items()}
        profiles = {p: self.profile(p, missing) for p in available}
        weights, caps = {}, {}
        for p, item in profiles.items():
            lifts = [m['out']['min']-m['active']['min'] for m in item['mates'] if m['id'] in missing]
            peak = max(r['min'] for r in self.players[p])
            caps[p] = min(42, max(baseline[p], peak+4))
            rating = item['score'] if item['score'] is not None else 50
            weights[p] = max(1, min(14, baseline[p]) + sum(lifts)*.6) * (.5+rating/100)
        # Allocate in tenths, honoring observed workloads when feasible.
        minutes = {p: min(round(10*baseline[p]), int(10*caps[p])) for p in available}
        if sum(caps.values()) < 241:
            caps = dict.fromkeys(available, 42)
        while sum(minutes.values()) < 2400:
            p = min((p for p in available if minutes[p] < int(10*caps[p])),
                    key=lambda p: (minutes[p]+1-10*baseline[p])/weights[p])
            minutes[p] += 1
        while sum(minutes.values()) > 2400:
            p = max(available, key=lambda p: minutes[p]-10*baseline[p])
            minutes[p] -= 1
        for p, item in profiles.items():
            ref = item['base']
            split = next((m for m in item['mates'] if m['id'] in missing), None)
            mpg = minutes[p]/10
            role = {}
            for k in ('pts','ast','reb','stl','blk'):
                rate = ref[k]/ref['min']
                if split:
                    out = split['out']
                    rate += (out[k]/out['min']-rate)*out['n']/(out['n']+8)
                role[k] = round(rate*mpg, 1)
            # Include per-minute role changes even if expected minutes barely rise.
            shift = sum(role[k]-mpg*ref[k]/ref['min'] for k in ('ast','stl','blk'))
            result['rows'].append(dict(id=p, name=item['name'], score=item['score'], min=mpg,
                baseline=round(baseline[p], 1), shift=round(shift,2), projected=role, evidence=split))
        result['rows'].sort(key=lambda x: (x['min']-x['baseline'], x['min']), reverse=True)
        return result
