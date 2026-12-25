-- Pages the search engines were told about (indexnow.py), so each change is sent once.
CREATE TABLE IF NOT EXISTS live.indexnow_log (
    path    text NOT NULL,
    state   text NOT NULL,                 -- a game: predicted, then final; a page about today: the day
    sent_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (path, state)
);
