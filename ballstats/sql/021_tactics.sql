-- A team (player_id = 0) or one player's stint with that team in the regular season.
CREATE TABLE IF NOT EXISTS live.tactics (
    season text NOT NULL,
    team text NOT NULL,
    player_id bigint NOT NULL,
    source_at timestamptz NOT NULL,
    profile jsonb NOT NULL,
    PRIMARY KEY (season, player_id, team)
);
