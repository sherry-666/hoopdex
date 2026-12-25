-- Who guarded whom in every finished game (ballstats/guarding.py), from the NBA's tracked matchups, for the AI arena's brief.
-- pairs: {"home": [[scorer, defender, partial possessions, points, FGM, FGA, 3PM, 3PA], ...], "away": [...]}, by the scorer's team.
CREATE TABLE IF NOT EXISTS live.guarding (
    game_id   text PRIMARY KEY,         -- stats.nba.com id
    season    text NOT NULL,
    game_date date NOT NULL,            -- US Eastern calendar date
    version   int  NOT NULL,            -- guarding.VERSION of the code that read the game
    pairs     jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS guarding_season_idx ON live.guarding (season, game_date);
