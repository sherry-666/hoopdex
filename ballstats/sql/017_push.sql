-- Web push: who asked for notifications, and what each of them has been sent (ballstats/push.py).
CREATE SCHEMA IF NOT EXISTS live;

CREATE TABLE IF NOT EXISTS live.push_subscriptions (
    id              bigserial PRIMARY KEY,
    endpoint        text NOT NULL UNIQUE,          -- the browser's push service URL for this device
    p256dh          text NOT NULL,                 -- the device's public key and shared secret, base64url
    auth            text NOT NULL,
    language        text NOT NULL DEFAULT 'en' CHECK (language IN ('en', 'zh')),
    followed_teams  text[] NOT NULL DEFAULT '{}',  -- empty: the daily notification only
    created_at      timestamptz NOT NULL DEFAULT now(),
    last_success_at timestamptz,
    failure_count   integer NOT NULL DEFAULT 0     -- failures in a row; the row goes at push.MAX_FAILURES
);

-- One row per thing a device was told: daily:<day>, result:<game>, injury:<game>:<player>. The primary key is
-- what stops a repeat. Several injuries can share one notification, so the daily limit counts messages.
CREATE TABLE IF NOT EXISTS live.push_log (
    subscription_id bigint NOT NULL REFERENCES live.push_subscriptions (id) ON DELETE CASCADE,
    key             text NOT NULL,
    message         text NOT NULL,                 -- the first key of the notification it went out in
    day             date NOT NULL,                 -- US Eastern
    sent            boolean NOT NULL,              -- false: dropped, the device was at its daily limit
    created_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (subscription_id, key)
);
CREATE INDEX IF NOT EXISTS push_log_day_idx ON live.push_log (day);
