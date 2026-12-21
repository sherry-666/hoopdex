-- Keep the last daily reading for trend comparisons, independently of the role rebuild.
CREATE TABLE IF NOT EXISTS live.athleticism (
    season text NOT NULL,
    player_id bigint NOT NULL,
    observed_on date NOT NULL DEFAULT (now() AT TIME ZONE 'America/New_York')::date,
    calculated_at timestamptz NOT NULL DEFAULT now(),
    source_at timestamptz NOT NULL,
    metrics jsonb NOT NULL,
    PRIMARY KEY (season, player_id, observed_on)
);
CREATE INDEX IF NOT EXISTS athleticism_history ON live.athleticism(player_id, season, calculated_at DESC);
