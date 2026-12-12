-- Extra tables/columns applied after core schema (pgvector or fallback).

ALTER TABLE videos ADD COLUMN IF NOT EXISTS progress REAL DEFAULT 0;
ALTER TABLE videos ADD COLUMN IF NOT EXISTS object_count INTEGER DEFAULT 0;

CREATE TABLE IF NOT EXISTS refresh_tokens (
    id              BIGSERIAL PRIMARY KEY,
    user_id         BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash      TEXT NOT NULL UNIQUE,
    expires_at      TIMESTAMPTZ NOT NULL,
    revoked         BOOLEAN NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS refresh_tokens_user_idx ON refresh_tokens (user_id);

CREATE TABLE IF NOT EXISTS password_reset_tokens (
    id              BIGSERIAL PRIMARY KEY,
    user_id         BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash      TEXT NOT NULL UNIQUE,
    expires_at      TIMESTAMPTZ NOT NULL,
    used            BOOLEAN NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Video metadata used by search and playback.
ALTER TABLE videos ADD COLUMN IF NOT EXISTS grayscale BOOLEAN DEFAULT FALSE;
ALTER TABLE videos ADD COLUMN IF NOT EXISTS playable BOOLEAN DEFAULT TRUE;
ALTER TABLE videos ADD COLUMN IF NOT EXISTS width INTEGER;
ALTER TABLE videos ADD COLUMN IF NOT EXISTS height INTEGER;
ALTER TABLE videos ADD COLUMN IF NOT EXISTS index_seconds REAL;

-- One row per tracked object: when it was on screen. Search returns these spans as
-- the relevant moments instead of fixed windows around a single sampled frame.
CREATE TABLE IF NOT EXISTS tracks (
    video_id        BIGINT NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
    track_id        INTEGER NOT NULL,
    class_name      TEXT NOT NULL,
    start_time      DOUBLE PRECISION NOT NULL,
    end_time        DOUBLE PRECISION NOT NULL,
    max_confidence  REAL NOT NULL,
    PRIMARY KEY (video_id, track_id)
);
