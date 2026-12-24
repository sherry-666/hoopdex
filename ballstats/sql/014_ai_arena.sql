-- AI prediction arena (ballstats/ai_arena.py, the ai-cron job): large language models called through OpenRouter pick
-- each game before tipoff; the picks are graded against the final scores like live.prediction_snapshot.
CREATE SCHEMA IF NOT EXISTS live;

-- The facts every model was given for a game (one brief per game, the same for all models).
CREATE TABLE IF NOT EXISTS live.ai_brief (
    game_id     text PRIMARY KEY,
    built_at    timestamptz NOT NULL DEFAULT now(),
    game_date   date NOT NULL,
    brief       jsonb NOT NULL,           -- records, last 10, home / road, back-to-back, injuries
    prompt      text NOT NULL             -- the exact user message sent
);

-- One pick per game per model. A pick is written once, before tipoff, and never changed (triggers below).
CREATE TABLE IF NOT EXISTS live.ai_prediction (
    game_id           text NOT NULL,
    model             text NOT NULL,      -- OpenRouter model id, e.g. openai/gpt-6-luna
    predicted_at      timestamptz NOT NULL DEFAULT now(),
    game_date         date NOT NULL,      -- US Eastern
    tipoff            timestamptz NOT NULL,
    home              text NOT NULL,
    away              text NOT NULL,
    winner            text,               -- team abbreviation; null when the model abstained
    home_win_prob     real CHECK (home_win_prob BETWEEN 0 AND 1),
    reason            text,
    abstained         boolean NOT NULL DEFAULT false,
    error             text,               -- why it abstained (unparseable reply, HTTP error, ...)
    attempts          smallint NOT NULL,
    prompt_tokens     integer,
    completion_tokens integer,
    cost_usd          numeric(10, 6) NOT NULL DEFAULT 0,   -- both attempts together
    served_model      text,               -- the model the response says answered
    prompt_version    text NOT NULL,
    PRIMARY KEY (game_id, model),
    CHECK (abstained OR (winner IS NOT NULL AND home_win_prob IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS ai_prediction_date_idx ON live.ai_prediction (game_date);

-- Each cron run: what it did and what the day has cost so far; stopped says why it ended early (daily cap, ...).
CREATE TABLE IF NOT EXISTS live.ai_run_log (
    id             bigserial PRIMARY KEY,
    ran_at         timestamptz NOT NULL DEFAULT now(),
    game_day       date NOT NULL,
    games          integer NOT NULL DEFAULT 0,
    calls          integer NOT NULL DEFAULT 0,
    spent_usd      numeric(10, 6) NOT NULL DEFAULT 0,
    day_spent_usd  numeric(10, 6) NOT NULL DEFAULT 0,
    stopped        text,
    detail         jsonb
);

-- No pick once the game has tipped off, and no pick or brief is ever edited: a row is inserted once and stays.
CREATE OR REPLACE FUNCTION live.ai_before_tipoff() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE t timestamptz;
BEGIN
    SELECT tipoff INTO t FROM live.game WHERE game_id = NEW.game_id AND home;
    IF t IS NULL THEN
        RAISE EXCEPTION 'ai pick for unknown game %', NEW.game_id;
    END IF;
    IF now() >= t THEN
        RAISE EXCEPTION 'game % tipped off at %; picks are closed', NEW.game_id, t;
    END IF;
    NEW.predicted_at := now();
    NEW.tipoff := t;
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION live.ai_no_update() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% rows are never changed once written', TG_TABLE_NAME;
END $$;

DROP TRIGGER IF EXISTS ai_prediction_before_tipoff ON live.ai_prediction;
CREATE TRIGGER ai_prediction_before_tipoff BEFORE INSERT ON live.ai_prediction
    FOR EACH ROW EXECUTE FUNCTION live.ai_before_tipoff();
DROP TRIGGER IF EXISTS ai_prediction_no_update ON live.ai_prediction;
CREATE TRIGGER ai_prediction_no_update BEFORE UPDATE ON live.ai_prediction
    FOR EACH ROW EXECUTE FUNCTION live.ai_no_update();
DROP TRIGGER IF EXISTS ai_brief_no_update ON live.ai_brief;
CREATE TRIGGER ai_brief_no_update BEFORE UPDATE ON live.ai_brief
    FOR EACH ROW EXECUTE FUNCTION live.ai_no_update();

-- A separately frozen pregame rerun. Originals remain immutable and available for audit.
CREATE TABLE IF NOT EXISTS live.ai_rebrief (LIKE live.ai_brief INCLUDING ALL);
CREATE TABLE IF NOT EXISTS live.ai_repick (LIKE live.ai_prediction INCLUDING ALL);
DROP TRIGGER IF EXISTS ai_repick_before_tipoff ON live.ai_repick;
CREATE TRIGGER ai_repick_before_tipoff BEFORE INSERT ON live.ai_repick
    FOR EACH ROW EXECUTE FUNCTION live.ai_before_tipoff();
DROP TRIGGER IF EXISTS ai_repick_no_update ON live.ai_repick;
CREATE TRIGGER ai_repick_no_update BEFORE UPDATE ON live.ai_repick
    FOR EACH ROW EXECUTE FUNCTION live.ai_no_update();
DROP TRIGGER IF EXISTS ai_rebrief_no_update ON live.ai_rebrief;
CREATE TRIGGER ai_rebrief_no_update BEFORE UPDATE ON live.ai_rebrief
    FOR EACH ROW EXECUTE FUNCTION live.ai_no_update();

CREATE OR REPLACE VIEW live.ai_all_picks AS
    SELECT * FROM live.ai_prediction UNION ALL SELECT * FROM live.ai_repick;
CREATE OR REPLACE VIEW live.ai_current_picks AS
    SELECT p.* FROM live.ai_prediction p WHERE NOT EXISTS (
        SELECT 1 FROM live.ai_repick r WHERE r.game_id=p.game_id AND r.model=p.model AND NOT r.abstained)
    UNION ALL SELECT * FROM live.ai_repick WHERE NOT abstained;

-- Since V8 (versions ending in -early or -final) one whole round is published at a time. Never mix early and final models.
-- Keep the original per-model fallback for legacy manual repicks.
CREATE OR REPLACE VIEW live.ai_display_picks AS
    SELECT p.* FROM live.ai_current_picks p
      WHERE p.prompt_version !~ '-(early|final)$'
        AND NOT EXISTS (SELECT FROM live.ai_repick r WHERE r.game_id=p.game_id AND r.prompt_version ~ '-final$')
    UNION ALL SELECT p.* FROM live.ai_prediction p WHERE p.prompt_version ~ '-early$'
        AND NOT EXISTS (SELECT FROM live.ai_repick r WHERE r.game_id=p.game_id AND r.prompt_version ~ '-final$')
    UNION ALL SELECT * FROM live.ai_repick WHERE prompt_version ~ '-final$';
