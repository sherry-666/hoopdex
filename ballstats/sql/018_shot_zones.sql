-- Shooting by area and defended shots by distance, one row per player and season, for the player page.
-- player_id 0 holds the league's totals; a season with that row alone has no complete shot chart.
-- Each jsonb is {zone: [made, attempted]} (ballstats/shot_zones.py).
CREATE TABLE IF NOT EXISTS live.shot_zones (
    season text NOT NULL,
    player_id bigint NOT NULL,
    source_at timestamptz NOT NULL,
    offense jsonb NOT NULL,
    defense jsonb NOT NULL,
    PRIMARY KEY (season, player_id)
);
-- shot_zones.VERSION of the code that wrote the row: rows of older code are not shown, and replaced by the next refresh.
ALTER TABLE live.shot_zones ADD COLUMN IF NOT EXISTS version int NOT NULL DEFAULT 1;
