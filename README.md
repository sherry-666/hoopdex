# Hoopedia

NBA player analytics and prediction platform. Design doc: https://claude.ai/artifact/XxBkiYmw93SMzduJ2LCQwo

## Setup

```bash
python3.12 -m venv .venv && .venv/bin/pip install -e .
scripts/pg.sh start          # project-local Postgres on localhost:5433, data in .pgdata/
.venv/bin/python -m ballstats init-db
```

## Collecting data

```bash
.venv/bin/python -m ballstats collect                         # current season, all groups
.venv/bin/python -m ballstats collect --season 2025-26 --groups season,games
.venv/bin/python -m ballstats status --season 2026-27
```

- Requests go out at most once per second; failures back off and retry, then are recorded as `error`.
- Every response lands verbatim in `raw.raw_response`, keyed by endpoint + params hash. Re-running skips
  what is already there: finished games are cached for good, season aggregates are refetched after 20 h.
- stats.nba.com blocks most cloud IPs. Run from a home network, or set `BALLSTATS_PROXY`.

Settings (env): `BALLSTATS_DSN`, `BALLSTATS_MIN_INTERVAL`, `BALLSTATS_MAX_RETRIES`, `BALLSTATS_TIMEOUT`, `BALLSTATS_PROXY`.

## Roles model

```bash
.venv/bin/python -m ballstats roles --season 2025-26   # families + archetype mixes, map, axes, stat views
```

Writes `feat.player_role`, `feat.role_type`, `feat.player_view`, `feat.role_axis` and `feat.player_stats`.

Other seasons are projected onto that model, so roles mean the same thing every season (the explorer
views stay with the reference season):

```bash
.venv/bin/python -m ballstats roles --season 2024-25 --reference 2025-26
```

## Ratings

```bash
.venv/bin/python -m ballstats collect --groups history   # league box + advanced totals, 1996-97 to now (~60 requests)
.venv/bin/python -m ballstats ratings                    # -> feat.player_rating, feat.player_career_rating, feat.player_season_box (the Rankings stat leaders)
```

OVR (40-99) per player season from three z-scores against that season's 500+ minute players: PIE (40%),
scoring volume and efficiency (40%) and minutes-shrunk on-court net rating (20%), pulled toward replacement
by sample size and scaled as 77 + 6.5 z. Peak = best three qualifying seasons in a row; career = 0.7 peak +
0.3 minutes-weighted average. Details in `ballstats/ratings.py`; the player page explains it too.

Offense and defense ratings use the same scale and pipeline, computed separately (OVR is not their average):
offense = scoring 45%, playmaking (AST% − 0.5 × TOV ratio) 25%, OREB% 10%, on-court offense 20%; defense =
steals/36 20%, blocks/36 15%, DREB% 15%, on-court defense 50%. On-court numbers are measured against his own
team plus 30% of the team's edge on the league, so a strong team doesn't lift everyone.

While a season is in progress (nobody has 70 games yet), the site defaults to it and its model outputs are
transition values (`ballstats/blend.py`): ratings, archetype mixes, superpowers and team styles / ratings are
`w x this season + (1 - w) x last season`, with w = minutes / (minutes + 600) for players and
games / (games + 20) for teams. Box-score stats are never blended. `roles` re-applies the blend after every
rebuild; run `ratings` and `teams` after it.

Team styles (进攻体系, offensive systems) come from how a team runs its offense, not from its players' archetypes: Synergy play-type mix,
passes / drives / elbow, post and paint touches per 100, seconds and dribbles per touch, catch-and-shoot vs
pull-up share, shot zones, assisted share and pace (`ballstats/team_features.py`), standardized within each
season and clustered (k-means, 5 styles) on every team season since 2015-16. Collect the inputs once with
`python -m ballstats collect --groups teams` (~23 requests per season). Against shuffled data this separates
four times better than clustering the rotation's archetype mix did, and 59% of teams keep their style the
next season (chance: 25%); it is still a continuum, so a style means "closest to".

Team ratings (`python -m ballstats teams`, centred on 80) are half the rotation's minutes-weighted player
ratings and half the team's actual net / offensive / defensive rating per 100 possessions, z-scored per season.

To rebuild every season with tracking data on one model, plus the career view (each player's seasons
averaged by minutes, stored as season `career`), with the cluster-view axes fitted once and shared:

```bash
.venv/bin/python -m ballstats roles --all --season 2025-26
```

## Careers

```bash
.venv/bin/python -m ballstats collect --groups careers   # PlayerCareerStats for every player (~700 requests)
.venv/bin/python -m ballstats parse                      # -> core.player, core.player_season, core.player_career
```

`core.player_season` has one row per player, season, season type and team (a traded player also gets a
`TOT` row); `core.player_career` has career totals for the regular season and playoffs.
Family and archetype names live in `ballstats/role_names.json`, tied to the model version.

## Web app

FastAPI (`ballstats/api.py`) serves `/api/*` from the feat tables; the React app lives in `web/`.

```bash
.venv/bin/uvicorn ballstats.api:app --port 8000      # API
npm --prefix web install && npm --prefix web run dev  # http://localhost:5173, proxies /api to :8000
```

For a single server, `npm --prefix web run build` and the API also serves `web/dist` at http://localhost:8000.

### Team play DNA and offensive roles

On a team page, expand a play type to see the three most frequent finishers and the league's
possession-weighted PPP for that play. Follow a name to the player's Tactics tab. For example,
`/players/203999?season=2025-26&tab=tactics&team=DEN` selects one stint. The player page separates
stints after a trade. Creation and screening per 36 minutes are full-season figures across teams.

Both views use regular-season offensive Synergy totals. Shares divide possessions by the ten
non-Misc play types, as in the team style model, without smoothing or prior-season blending.
Team rank compares each team's share with teams recording the play that season. A player's team
share divides his count by the sum of player counts for the same team and play. These can differ
from the team dashboard totals. The type identifies the finish, not every action in the set.
The two passing lists are independent totals from PlayerDashPtPass, available only for collected
player/team pairs. A missing list means no records are available for that stint.

The existing `daily-update` job populates `live.tactics` from cached responses, including past seasons,
then replaces only seasons with newer inputs. No new source, requests, or scheduled service are needed.
The web service creates the empty table at startup. To populate locally without fetching NBA data,
run after `init-db` with the raw data loaded:

```bash
.venv/bin/python -c 'from ballstats import db, tactics; tactics.refresh(db.connect())'
```

### Tactics Lab

`/tactics` explains ten offenses and ten defenses: an animated diagram of the play and of each variant, what
each of the five positions does and needs, and what beats what. A diagram stands still until it is played, then loops.
Each tactic has its own page (`/tactics/horns`); `/tactics/counters` is the 10x10 table.

All of it is in `ballstats/playbook.json`, in Chinese and English side by side, and served by `/api/tactics`. To add or
change a tactic, edit that file: positions are in feet from the basket, `x` to the right and `y` toward half court
(`ballstats/playbook.py` describes the fields, `tests/test_playbook.py` checks them). The counter scores are basketball
judgment, not computed from games, and the page says so.

The players listed as closest to a position are computed (`/api/tactics/fits`, cached for an hour): rotation players
(500+ minutes, 24+ a game) of the right height, ranked by how far their stats behind the needed attributes are above the
average, with their offensive or defensive rating as a smaller part. Early in a season it uses the season before.

### SEO

The app renders in the browser, so the API fills `index.html` per route (`ballstats/seo.py`): title,
description, canonical URL, hreflang, Open Graph / Twitter tags, JSON-LD and a plain-HTML summary inside
`#root` that React replaces on mount. Unknown routes, players and seasons return 404. English is the
default; `?lang=zh` is the Chinese version of any page (old `?lang=en` links 301 to the bare URL). `/robots.txt` and `/sitemap.xml` (every player, both
languages) are generated. Set `BALLSTATS_SITE_URL` (e.g. `https://hoopedia.app`) so canonical URLs use the
public domain. Only the built app on :8000 does this; the Vite dev server doesn't.

Search engines that run scripts (Googlebot, Bingbot, ...) may load `/api/` in robots.txt, because the pages get their content
from it; API answers carry `X-Robots-Tag: noindex`. After each hourly snapshot `ballstats/indexnow.py` tells IndexNow (Bing and
others, not Google) which pages changed. It needs no account; the key it shows at `/<key>.txt` is public. Off outside production.

For answer engines (ChatGPT, Perplexity, Google AI Overviews, Claude), the prediction pages are server-rendered too,
answer first: `/predict` (today's games with win probabilities, ItemList of SportsEvent), `/predict/<game_id>`
(the stored prediction, its factors, injuries, key players and the AI models' picks; SportsEvent + FAQPage) and
`/ai/<model>` (one arena model: record, cost, best and worst call, every pick; `ballstats/ai_models.py`), `/predict/record` (season record, calibration and the AI arena leaderboard; Dataset + FAQPage), all in the sitemap
with `lastmod`. `/robots.txt` names the AI crawlers and `/llms.txt` describes the site and its key pages. If building
a page's summary fails, the app is still served (logged, no summary).

## Deploy (Railway)

The `Dockerfile` builds the frontend and serves it plus the API from one FastAPI process; `railway.json`
points Railway at it with a health check on `/api/seasons`. The app reads `DATABASE_URL` (or `BALLSTATS_DSN`).

```bash
railway login                                    # once, opens the browser
railway init -n ballstats                        # new project
railway add --database postgres                  # managed Postgres
railway add --service web
railway variables --service web --set 'DATABASE_URL=${{Postgres.DATABASE_URL}}'
railway up --service web                         # build and deploy this folder
railway domain --service web                     # public URL
```

Load the data (only `feat` by default; the site needs nothing else). This needs a TCP Proxy on the Postgres
service (dashboard: Postgres → Settings → Networking, port 5432); remove it again once the data is loaded. Collection and model fitting stay on
this machine, since stats.nba.com blocks cloud IPs; re-run this after `ballstats roles`:

```bash
REMOTE_DATABASE_URL="$(railway variables --service Postgres --json | jq -r '"postgresql://postgres:\(.POSTGRES_PASSWORD)@\(.RAILWAY_TCP_PROXY_DOMAIN):\(.RAILWAY_TCP_PROXY_PORT)/railway"')" scripts/push_db.sh
```

### Daily update (cron)

`python -m ballstats live-update [--days 3]` pulls finished games' box scores and the current injury lists
from ESPN's public feeds (and the NBA's own injury report, see below) into the `live` schema
(`live.player_game`, `live.injury`, `live.standing`; `ballstats/live.py`). Players are matched to NBA ids by name; names it
cannot match (mostly rookies not in the data yet) are logged and skipped. The player page shows the injury
as a banner (current season only) and the last 10 games. It also keeps the conference standings per season, 1996-97 on. Past seasons are ESPN's final ones, fetched once. The
current one is worked out on every run from the scores in `live.game` (`ballstats/standings.py`), so it stays as fresh as the
scores when ESPN refuses the server; ESPN only adds who has clinched what. The NBA Cup final counts for no record. Games on
neutral courts count as home and road for the listed teams, where ESPN leaves them out of both. The standings feed the Rankings tab together with the player ratings in `feat`. It does not touch `feat`: ratings, roles and
team styles still come from the local pipeline. `push_db.sh` only replaces `raw` / `feat`, so `live` survives it.

On Railway it is a second service from the same repo and image, run on a schedule (`railway.cron.json`, 11:00 and 21:00 UTC
daily: after the last games end in the US, and again before the evening tip-offs so the injury report is fresh):

1. Dashboard → New → GitHub repo / empty service named `espn-cron`; deploy the same source (`railway up --service espn-cron`).
2. Service → Settings → Config-as-code → file path `/railway.cron.json`.
3. Service → Variables: `DATABASE_URL=${{Postgres.DATABASE_URL}}`.
4. The first run, with an empty `live.player_game`, looks back 45 days to fill the season so far.

### Injuries: the NBA's official report and ESPN's list

Both are read by `live-update`, `schedule-update` and the AI arena before it writes a brief, and the official one also by
`snapshot`. Either may fail; what is stored then stays.

* The NBA's official injury report (`ballstats/nba_injury.py`) is a public PDF, published every 15 minutes at
  ak-static.cms.nba.com. Teams list every player who is out, doubtful, questionable, probable or available for one
  game, and change the list until tipoff. `live.injury_report` keeps the last list of each team and game from before tipoff:
  an empty list means the team reported nobody, no row that it has not filed (most file by the evening before, on the
  second night of a back-to-back only on game day). `python -m ballstats nba-injury-report` prints the newest one.
* ESPN's list (`live.injury`) covers every team at any time and has expected return dates and a comment.

`live.merged` makes one list of the two for a game: the team's official list once it has filed (with ESPN's return date
and comment where the two agree, and players ESPN has out beyond the game whom the report leaves out), ESPN's until
then. Our predictions, the AI brief, the comparison, the review and the pages use this list and say which source it is.
The predictor counts a questionable player at 0.7, a probable one at 0.95 and a doubtful one at 0.05
(`predict.PLAYS`), about how often each played this season. On 381 games up to Dec 23, 2026 that
gave a Brier score of .2179 against .2195 with ESPN's list alone (difference .0017 ± .0023): in the right direction,
not proven.

### Hourly schedule update (third cron)

`python -m ballstats schedule-update` is the light part of `live-update`: schedule and scores, the injury lists and the
standings. After a successful scoreboard refresh it checks for missed finals and collects up to 16 missing boxes from the last 45 days. Service `schedule-cron`, same repo, `0 * * * *`, start command
`python -m ballstats schedule-update` (`railway.schedule.json` has the same settings; Railway no longer reads
config-as-code for a service made from the CLI, so they are set on the service itself), `DATABASE_URL=${{Postgres.DATABASE_URL}}`.
ESPN can return 403 or 429. The last successful report stays in place and the next scheduled run tries again.
For a one-time recovery, run `python -m scripts.espn_snapshot` where the public ESPN feeds are available.
Set its single output line as `ESPN_RECOVERY_SNAPSHOT` on schedule-cron, run once and clear the variable.
For hosts with small variable limits, split the string into consecutive chunks named `ESPN_RECOVERY_PART_0` through `ESPN_RECOVERY_PART_19` as needed. Clear all chunks after use.
The import accepts only a newer snapshot from the same Eastern day under 30 minutes old. It never edits AI picks.
The regular feed remains the default.

### Hourly prediction snapshot (fourth cron)

`python -m ballstats snapshot` stores the model's prediction for each game that has not tipped off yet, of today (US Eastern) and the next 3 days in
`live.prediction_snapshot`: margin, win probability, every component, the raw inputs (rotation ratings healthy / on the day /
effective, recent form, back-to-back, constants) and the injury report for both teams, plus the full `/api/predict` payload.
Later, join `game_id` to `live.game` for the final score and fit the coefficients (`INJURY_AMP`, `C_ROSTER`, ...).
It refreshes the NBA's official injury report first.
Service `snapshot-cron`, `10 * * * *` (every hour, ten minutes after the schedule cron; `railway.snapshot.json` has the settings,
which are set on the service itself), start command `python -m ballstats snapshot`, `DATABASE_URL=${{Postgres.DATABASE_URL}}`.
A game has a single row, updated by every run until tipoff and then locked (a game in progress or finished is never rewritten, checked again at write time), so what stays is the last snapshot before the game. `/api/predict` reads the latest snapshot of a game back (finished
or not) instead of recomputing, and falls back to a live computation when the game has none.

### Web push notifications

`ballstats/push.py` sends browser notifications with standard Web Push and VAPID (pywebpush), no third-party service. Each device gets at
most one a day, 30 to 90 minutes before the first tipoff, at the end of the hourly `snapshot` run (so there is no extra cron service). It is
about the day's top game, chosen as on the home page (`ballstats/featured.py`): the AI models' pick, their average win probability and
Hoopedia's own. A tap opens that game's page.

Two places offer it: a button on the prediction pages, and a card on any page after 30 seconds of use in all (`web/src/pushPrompt.ts`; put off for
30 days by "Not now" and shown three times at most). The browser's own permission prompt only opens on a click in either.

`live.push_log` holds one row per device and US Eastern day, which is what keeps it to one. A 404 or 410 from the push service deletes the
subscription, any other error counts and is retried in the next run before the tipoff, and the fifth in a row deletes it.

The tables (`live.push_subscriptions`, `live.push_log`, `ballstats/sql/017_push.sql`) are created when the web app starts and by every snapshot
run; `python -m ballstats init-db` does it by hand. The page side is `web/public/sw.js`, `web/src/push.ts` and `web/src/components/PushToggle.tsx`.
On iPhone and iPad push only works from the Home Screen, which is what `web/public/manifest.webmanifest` is for.

Make a key pair once, with py_vapid (installed with pywebpush):

```
python - <<'PY'
from cryptography.hazmat.primitives import serialization as s
from py_vapid import Vapid02, b64urlencode
v = Vapid02(); v.generate_keys()
print("VAPID_PUBLIC_KEY=" + b64urlencode(v.public_key.public_bytes(s.Encoding.X962, s.PublicFormat.UncompressedPoint)))
print("VAPID_PRIVATE_KEY=" + b64urlencode(v.private_key.private_numbers().private_value.to_bytes(32, "big")))
PY
```

| Variable | `web` | `snapshot-cron` |
|---|---|---|
| `VAPID_PUBLIC_KEY` | yes | yes |
| `VAPID_PRIVATE_KEY` | | yes |
| `VAPID_SUBJECT`, e.g. `mailto:you@example.com` | | yes |

Never commit the private key. Keep the pair: browsers subscribe to one public key, so after a change every device has to turn notifications on
again. Without the variables the button is hidden and nothing is sent; with a pair that does not match, the run logs an error and sends nothing.

To test on a real device, turn notifications on there, then run where `DATABASE_URL` and the three variables are set:

```
python -m ballstats push-test                      # the 20 newest subscriptions
python -m ballstats push-test --endpoint <URL>     # send that one a test notification
```

### AI prediction arena (fifth cron)

`python -m ballstats ai-predict` (ballstats/ai_arena.py) asks 20 language models through OpenRouter to pick each game,
and asks again before tipoff if there is news.
Every model gets the same anonymous V14 brief for a given round without web search. It includes season and recent records, home/away splits,
rest, seven-day load, opponent win percentage excluding meetings with this team, season and last-ten efficiency,
shot profile, rebounding and turnovers, head-to-head results and injuries. For the top eight by minutes per game
and everyone else who can play (minimum three appearances) it adds last-five form, true shooting, team record in explicitly listed DNPs and
estimated on/off margins per 48 from plus/minus and minutes in games played. Projected starters use recency-weighted
starts in the last five team games, excluding out, suspended and doubtful players. V6 confines current facts to the supplied brief and uses basketball knowledge for tactics. It includes the injury sync time, latest result and player box dates, and missing box counts. The brief includes game volatility, minutes in the past week, DNP margin and teammate workload splits.
Cached NBA data supplies shot zones and shot actions for and against, Q4 and clutch margins,
comebacks and shot creation. Dated events must precede game day. The brief pairs each team's
offense with the other team's defense for ten Synergy possession endings. It reports NBA frequency
(including Misc in the denominator), points per possession, sample sizes, the league reference when
all teams are available and up to two finishers from the listed rotation. Elbow touches, passes and
assists give context for creation. Neither source identifies full sets or defensive formations.
Each AI decides how much weight to give the evidence. Hoopedia's numeric predictor is unchanged.

The existing nba-cron fetches up to ten additional current regular-season team defense responses
from SynergyPlayTypes per refresh (20-hour cache). Failures leave prior responses intact and do
not gate the feature rebuild. Aggregates must precede the day's first tipoff and be at most 14 days
old by Eastern date. Missing values are omitted or shown as dashes. Because the cache keeps only
the latest response, historical replays may lack these aggregates.
The ai-cron service checks every ten minutes. Each tipoff independently opens an
early window at T−24h (catch-up until T−2h) and a final window at T−60m
(stop issuing calls at T−5m). The database rejects post-tipoff picks.
Early uses ai_brief/ai_prediction, final uses ai_rebrief/ai_repick. The final round
stands on the early picks when nothing changed (V14). Each round
freezes its own fresh anonymous prompt and internal alias map. No earlier pick
is sent to a model. Restore real names before displaying reasons. Retry missing
routes for up to 30 minutes from the freeze. The leaderboard grades each model's
latest submission once per game, retaining its early pick if the final is missing.
It ranks by hit rate (ties: the lower Brier score) on the games every ranked predictor has a pick for. A
predictor needs AI_ARENA_MIN_GAMES graded games (default 10) to be ranked, the
rest are listed as short of games (ballstats/arena_rank.py).
A reply that names a winner but gives that team under 50% is inconsistent: it is
logged, asked once more, and stored as an abstention if it happens again.
Only game pages compare both rounds. Legacy single-round records stay intact.

Production uses AI_ARENA_MONTHLY_CAP_USD (default and ceiling USD 100 per UTC
calendar month) and honors a lower OpenRouter key balance. Check provider usage
and the local ledger before paid jobs. A session advisory lock serializes runs.
AI_ARENA_DAILY_CAP_USD still applies to manual backtests. Test runs on finished
games via ai-predict --backtest use paid calls and store no picks.

### Nightly nba stats update (second cron)

`python -m ballstats daily-update` is the Railway-side version of the local routine: it collects the current
season from stats.nba.com (season, games, players, history, teams; cached requests are skipped), then runs
`roles --reference <previous season>`, `ratings` and `teams`. If collection does not fully succeed (for example
stats.nba.com refuses the host) it exits non-zero before touching `feat`. It refuses to run when `raw` for the
reference season is missing, since every past season would be refetched.

Setup: load `raw` once (`REMOTE_DATABASE_URL=<DATABASE_PUBLIC_URL> scripts/push_db.sh raw`), add a second cron
service `nba-cron` with config file `/railway.nba.json` (hourly, `0 * * * *`; the cache lets it resume where the last run stopped), `DATABASE_URL=${{Postgres.DATABASE_URL}}`,
and `BALLSTATS_PROXY` if stats.nba.com blocks Railway's IPs.

Comic portraits: drop `web/public/portraits/<player_id>.webp` (5:6 aspect, about 840x1008). Players without one show a placeholder.
Superpowers come from `ballstats/powers.py`: a player's most extreme style stats (z >= 1 among 500+ minute players),
graded S / A / B, each quoting the stat behind it.

### V6 rotation profiles and blind replays

Each new pregame brief freezes the same compact rotation profiles for named predictions and subsequent
paired replays. Previously frozen briefs stay unchanged. Listed height, weight and approximate season age
come from NBA bio snapshots. Tracking includes average offensive/defensive speeds and miles per game from
SpeedDistance (current snapshots at most 14 days old and a separate prior season baseline). Only aggregates
collected before tipoff qualify. Prior career numbers use completed seasons and prefer TOT over team stints.
The scoring percentile uses the available career pool with 100+ regular-season games, rounded to the nearest ten.
No total career points, awards or draft slot enter the prompt.

Refresh the numeric NBA DraftCombineStats bundle with `python scripts/export_combine.py 2027` after a new
combine. The initial export covers 2003–2026. A player's latest eligible test is used starting July 1 of
that year. Standing/max jump touches are estimates (standing reach plus vertical). Agility times and mean
speed are not measurements of lateral speed. Missing data stay unknown.

Structured ESPN Out observations are retained by Eastern date in live.injury_history going forward.
Older pregame snapshots supply partial Out counts. DNP dates and return minutes use recorded games only.
Neither DNP nor a gap is proof of injury. Blind prompts exclude injury narrative and keep only allowlisted
historical categories. No new paid API, web search or automatic blind replay is enabled.

### Dynamic Athleticism Index (DAI v1)

The NBA refresh builds daily readings in live.athleticism from existing regular-season data, starting
with 2015–16 where available. The player page and frozen AI profiles use the same scores. No combine
numbers or inferred diagnoses enter the score. A reading requires 10 games and 250 minutes. Each input
is midranked against up to 60 same-season neighbors matched on height, usage, touches and offensive
and defensive role families (at least 20 measured peers). Counts and distance adjust to a 100 pace.
Each dimension needs two usable inputs. A full composite needs all five. The weighted composite is
ranked within the season, and displayed points are shrunk toward 50 below 500 minutes.

* Speed (20): average offensive and defensive movement.
* Burst (20): drives per 36, rim shot share and dunk attempts per 36.
* Vertical activity (15): blocks per 36, contested boards per rebound chance and dunk attempts per 36.
* Agility (20): defensive movement, deflections and perimeter contests per 36.
* Work rate (15): miles per game and per 36.

These are proxies for observed play, affected by tactics and minutes. The weights are heuristic.
For retention, divide each measurement by its season mean, cap at 3, average by dimension, then
compare with that player's best three 500-minute seasons per dimension up to the selected season.
Aggregate these ratios with the same weights. It can exceed 100%. Daily snapshots enable 5/15/30
appearance changes in the cumulative score when exact baselines exist. Return workload separately
compares up to 20 earlier games with the first 5/15/30 appearances following a recorded absence.

### Shooting and defense zones

The ability tab of a player page opens with two half courts, joined into one full court on phones
(`ballstats/shot_zones.py`, `web/src/court.ts`), from data the nba stats refresh collects anyway. Offense counts his
shots in twelve areas: the NBA's shot zones, with mid-range and above-the-break shots split by their angle at the hoop.
Shots from beyond 36 feet are left out as heaves. Defense counts the shots with him as the closest defender by distance:
inside 6 ft, 6-10 ft, longer twos and threes, the difference of the NBA's nested categories. The NBA does not publish
which side they came from.

An area's color is his percentage against the league's from the same area, with 25 attempts at the league's percentage added
to his so that a few shots do not paint an area: 2, 5 and 9 points are the steps. `daily-update` fills `live.shot_zones` for
every season with both raw sources, whenever they are newer than the table.

One answer of the NBA's shot chart ends at about 100,000 shots, the middle of a season. `daily-update` therefore also asks for
the shots month by month (`ballstats/shots.py`), the current month daily and a finished one until two days after its end, at
most 12 requests an hour. A season that still has fewer shots than field goal attempts shows no courts. The role model stays
fitted on the one answer, as its roles were named on that fit; this season's shot shares, dunks and team zones use every shot.

### V7 opportunity and rotation scenarios

Only prior regular-season team boxes enter a matchup. Compare production per 36
(PTS − 1.1 × (FGA + .44 FTA) + .42 REB + .75 AST + STL + .8 BLK − TOV)
in higher-minute games, higher possession use, starts and teammate absences.
For the first three splits, require 8 minutes and final margin within 20. At least
six such appearances and two on each side of one comparison are required.
Clip each difference to ±10, shrink by smaller sample n/(n+6), average available
contrasts and map to 50 + 5 × difference. A recent DAI motor percentile contributes
up to ±4. This heuristic describes role changes, not player quality or causal effects.

The 240-minute scenario uses recent ten-game team shares, a floor for returning
regulars, prior teammate splits, observed workload ceilings and opportunity scores.
The first qualifying absent teammate by minutes supplies a shrunk per-minute
projection. DNP splits include all nonappearances after the teammate first played.
Trades, limited injury history and coaching changes can distort these estimates.
Uncertain players default to active. Three potential beneficiaries enter new AI
briefs including blind replays. Frozen picks and the numerical predictor are unchanged.
Run python scripts/backtest_opportunity.py for a shadow adjustment using
public saved predictions and reconstructed pregame plans, without model calls.

### V9 official injury report, uncertain players and three-point luck

Each team's injury line names its source and time: the NBA's official report, or ESPN's
list while the team has not filed. Questionable and day-to-day players count as uncertain,
and so do players ESPN has out with an expected return on or before game day. Doubtful
players count as out, and so do day-to-day players due back only after the game
(arena_stats.chance).

* Play rates. For the official report, how often regulars (15+ minutes a game) with each
  status played, for the early and the final round apart (arena_stats.OFFICIAL_RATES, a
  dated constant from 449 games: questionable 59% the evening before and 70% an hour
  before tipoff, doubtful 3 of 33 and 0 of 10, out 0 of 1,637). For ESPN's list, computed
  from this season's earlier prediction snapshots and box scores, so it uses nothing from
  game day on; a group with fewer than ten listings is left out. Through Dec 23, 2026 it
  was 248 of 414 (60%), 44 of 110 (40%) on the second night of a back-to-back, and 1 of 13
  for day-to-day players due back later.
* Second rotation scenario: the 240-minute estimate again without the uncertain
  regulars, for the three teammates who gain most compared with the scenario in which
  they play. The quoted split is from games without one of those players.
* Three-point luck: each team's 3P% and its opponents', season and last ten games, and what
  the difference was worth in net points per 100 possessions; and key players' 3P% over
  the previous three seasons (50+ attempts). A note says why: a team's last-ten swing
  barely showed in its next game (correlation +0.03 for its own threes and +0.11 for its
  opponents', noise ±0.06, 298 team games), and the previous three seasons told a
  shooter's second-half 3P% better than the first half did (off by 5.4 against 6.7 points,
  91 shooters). Reproduce with `python scripts/backtest_threes.py`.

Suspended players now count as out in the scenarios and projected starters.
Counting ESPN's uncertain players at these rates did not improve the numerical predictor's
Brier score over 381 games (+0.0005 ± 0.0010), so they still count as they did.
Rounds are recognised by the end of prompt_version (-early, -final), so picks from
older versions stay on the pages and a game may have rounds from two versions.

### V10 the players' own tracked matchups

Earlier briefs listed "historical role effects": last season's average of a pair of player types, printed next to
two names. Every ball handler against every rim protector was +18.7, and in the briefs of Dec 24 and 25, 2026 the models
quoted such a number in 42 of 160 reasons, often as what the one player had done to the other. These lines are gone.
In their place come the players' own numbers from the NBA's tracked matchups of this season's finished games
(`BoxScoreMatchupsV3`; `ballstats/guarding.py`). `daily-update` collects them anyway and now keeps each game as one row of
`live.guarding`. Its log says how much of the box scores' points the rows add up to, with a few numbers to check by eye.

* For each defender with 100 tracked possessions who can play: which share of their possessions they spend on scorers up to 193, 196-203 and from
  206 cm, and which share of the opposing top scorer's possessions they take in the games they play. A possession is
  the NBA's partial possession, the share of it a defender had the scorer.
* Next to each earlier meeting of the two teams this season, who has changed since: regulars of that game who have left,
  players of the brief who had not joined yet, and those who did not play. For DEN at GSW on Dec 25, 2026 the V9 brief gave only
  the two scores; 11 of the 13 models that picked GSW cited them, though Denver had made a trade since.
* Up to eight pairs of the two rotations that have met this season, with possessions, points, field goals and threes; pairs of
  last season where its totals (`LeagueSeasonMatchups`) are in `raw`.

There is no line that sets the points a defender allowed against the points to be expected. Possessions are shared by time but
a basket counts on one defender, so whoever picks up a driver late has few possessions and many points: small scorers made
36.5 points per 100 on defenders from 206 cm and 20.9 on small ones (first 448 games of 2026-27). On simulated possessions
of defenders with equal skill, where a rim protector picked the scorer up late in 3-6% of them, such a comparison put 15-25% of
the defenders beyond chance, rim protectors as poor and tall wings as good. In the real data it was 21%. Allowing for how long
the two had been matched up did not cure it. The brief warns of late pickups next to the pairs.

Only games before the game day count. The scorer of a row is the player whose tracked points add up to his box score; a game that
misses the box scores by more than a quarter either way is left out (3 of the first 451).

### V13 everyone who can play, at both ends

For the Thunder's 119-102 win in Houston on Dec 27, 2026 the brief had places for eight players a team by minutes. Five went to
regulars who were out, and six of the nine who could play had no row. Nothing told how any player defends the rim: the lines that
name a rim defender, fives and defenders by play type were built, then dropped before sending, because not every name in them had
a label. All 20 models picked Houston and none mentioned Aday Mara's rim defense (opponents 61 of 129 inside 6 ft).

* The eight regulars stay in the brief when they are out; everyone else who can play joins them.
* Each player gets two more lines (`ballstats/arena_skills.py`): FG% by area, points per possession of his three most frequent play
  types, usage and creation; what opponents shoot by distance with him as the nearest defender, the play types he defends,
  contests, deflections and rebounding. Season totals at most 14 days old; small samples are left out.
* `context_names` of a team lists the players its context lines name, so `blind_test.prompts` gives them labels. Fives carry full names
  instead of the NBA's "J. McCain". Briefs frozen before V13 have no such list and still lose those lines.

The brief of that game grows by about 12,000 characters (some 5,000 tokens), roughly 0.11 USD a game over 20 models and two rounds.

### V14 fewer tokens

* The body line of each player keeps age, height, weight, wingspan, standing reach, max jump, speed on offense and defense, listed
  DNPs, his last recorded injury and the activity index. Gone are last season's movement, career averages, the other combine numbers
  and the parts of the activity index: of 708 reasons on Dec 28, 2026, 0.3% to 3% cited anything like them. Unknown parts are left out
  instead of written as dashes.
* The final round asks the models again only when there is news since the early round (`ai_arena.news`): a team has a new result or
  box score, or a player of 10+ minutes went from one of "in", "uncertain", "out" to another. Otherwise `keep_early` copies the early
  picks into `live.ai_repick` with `attempts` 0 and no cost; the game page says so. A model without a usable early pick is still asked,
  and so is everyone when the early round had an older brief. Of 40 games with two rounds, 5.4% of the picks changed team, and the
  final ones were not better (61.1% right against 61.7%). `ai_run_log.detail.kept` counts the kept picks per game.

