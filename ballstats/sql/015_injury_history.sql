-- Dated, structured observations only. No fabricated onset date or diagnosis from a DNP.
CREATE TABLE IF NOT EXISTS live.injury_history (
    observed_on date NOT NULL,
    espn_id bigint NOT NULL,
    player_id bigint NOT NULL,
    status text NOT NULL,
    body_part text,
    detail text,
    PRIMARY KEY (observed_on, espn_id)
);
CREATE INDEX IF NOT EXISTS injury_history_player ON live.injury_history(player_id, observed_on DESC);
