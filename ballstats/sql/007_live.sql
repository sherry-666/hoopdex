-- live layer: refreshed daily by `ballstats live-update` (ballstats/live.py) from ESPN's public
-- feeds, which unlike stats.nba.com answer cloud IPs. Kept apart from raw / feat so that
-- scripts/push_db.sh (which replaces those schemas) never wipes it.
CREATE SCHEMA IF NOT EXISTS live;

-- Current injury report: a full snapshot, so a player who recovers drops out on the next run.
CREATE TABLE IF NOT EXISTS live.injury (
    espn_id       bigint PRIMARY KEY,     -- ESPN's injury record id
    player_id     bigint,                 -- NBA person id, matched by name; null if unmatched
    name          text NOT NULL,
    team          text,
    status        text NOT NULL,          -- Out, Day-To-Day
    body_part     text,                   -- Foot, Knee, ...
    detail        text,                   -- Fracture, Soreness, ...
    side          text,
    return_date   date,                   -- ESPN's estimate, when it gives one
    short_comment text,
    long_comment  text,
    reported_at   timestamptz,
    updated_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS injury_player_idx ON live.injury (player_id);

-- The NBA's official injury report (ballstats/nba_injury.py), one row per team and game: everyone the team listed, as
-- last published before tipoff. An empty list: the team reported nobody. No row: it had not filed.
CREATE TABLE IF NOT EXISTS live.injury_report (
    game_date    date NOT NULL,           -- US Eastern calendar date
    team         text NOT NULL,
    published_at timestamptz NOT NULL,    -- of the report
    players      jsonb NOT NULL,          -- [{player_id (null if unmatched), name, status, reason}]
    PRIMARY KEY (game_date, team)
);

-- One row per player per finished game; players who sat out have dnp_reason instead of stats.
CREATE TABLE IF NOT EXISTS live.player_game (
    player_id    bigint NOT NULL,
    game_id      text   NOT NULL,         -- ESPN event id
    game_date    date   NOT NULL,         -- US Eastern calendar date
    season       text   NOT NULL,
    team         text   NOT NULL,
    opp          text   NOT NULL,
    home         boolean NOT NULL,
    team_score   integer,
    opp_score    integer,
    started      boolean,
    dnp_reason   text,
    min integer, pts integer, reb integer, ast integer, stl integer, blk integer, tov integer, pf integer,
    fgm integer, fga integer, fg3m integer, fg3a integer, ftm integer, fta integer,
    oreb integer, dreb integer, plus_minus integer,
    PRIMARY KEY (player_id, game_id)
);
ALTER TABLE live.player_game ADD COLUMN IF NOT EXISTS season_type smallint;   -- ESPN: 2 regular season, 3 playoffs
CREATE INDEX IF NOT EXISTS player_game_date_idx ON live.player_game (player_id, game_date DESC);

CREATE TABLE IF NOT EXISTS live.update_log (
    id          bigserial PRIMARY KEY,
    ran_at      timestamptz NOT NULL DEFAULT now(),
    games       integer,
    injuries    integer,
    unmatched   text[]
);

-- Regular-season standings per season. The current one is worked out from live.game on every run (standings.py), with
-- ESPN's clinch marks; past seasons are ESPN's final ones. rank is the position within the conference.
CREATE TABLE IF NOT EXISTS live.standing (
    season       text NOT NULL,
    team         text NOT NULL,
    conf         text NOT NULL CHECK (conf IN ('East', 'West')),
    rank         integer NOT NULL,
    wins         integer NOT NULL,
    losses       integer NOT NULL,
    win_pct      double precision,
    games_behind double precision,
    home         text, road text, conf_record text, last10 text, streak text,
    pts_for      double precision,       -- per game
    pts_against  double precision,
    clincher     text,                   -- z / y / x / e: clinched best record / division / playoffs / eliminated
    updated_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (season, team)
);
ALTER TABLE live.standing ADD COLUMN IF NOT EXISTS v smallint;   -- ranking logic version, see live.STANDINGS_V; 0 for the season in progress

-- Every game of a team's season, finished or not, from ESPN's team schedule feed: two rows per game, one per team.
-- Past seasons are final once stored; the current one is refreshed on every run (live.update_schedule).
CREATE TABLE IF NOT EXISTS live.game (
    season       text NOT NULL,
    season_type  smallint NOT NULL,       -- ESPN: 2 regular season, 3 playoffs
    game_id      text NOT NULL,           -- ESPN event id
    team         text NOT NULL,
    opp          text NOT NULL,
    home         boolean NOT NULL,
    tipoff       timestamptz NOT NULL,
    game_date    date NOT NULL,           -- US Eastern calendar date
    completed    boolean NOT NULL,
    team_score   integer,
    opp_score    integer,
    updated_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (game_id, team)
);
CREATE INDEX IF NOT EXISTS game_team_season_idx ON live.game (team, season, tipoff);
