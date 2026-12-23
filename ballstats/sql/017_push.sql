-- Web push: who asked for notifications, and what each of them has been sent (ballstats/push.py).
CREATE SCHEMA IF NOT EXISTS live;

CREATE TABLE IF NOT EXISTS live.push_subscriptions (
    id              bigserial PRIMARY KEY,
    endpoint        text NOT NULL UNIQUE,          -- the browser's push service URL for this device
    p256dh          text NOT NULL,                 -- the device's public key and shared secret, base64url
    auth            text NOT NULL,
    language        text NOT NULL DEFAULT 'en' CHECK (language IN ('en', 'zh')),
    followed_teams  text[] NOT NULL DEFAULT '{}',  -- not used: everyone gets the same game
    created_at      timestamptz NOT NULL DEFAULT now(),
    last_success_at timestamptz,
    failure_count   integer NOT NULL DEFAULT 0     -- failures in a row; the row goes at push.MAX_FAILURES
);

-- The days each device was notified. One row a day at most, so one notification a day at most.
CREATE TABLE IF NOT EXISTS live.push_log (
    subscription_id bigint NOT NULL REFERENCES live.push_subscriptions (id) ON DELETE CASCADE,
    day             date NOT NULL,                 -- US Eastern
    sent_at         timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (subscription_id, day)
);
