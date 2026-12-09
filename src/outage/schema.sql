-- Idempotent schema. Applied by `python -m outage migrate` (a Kubernetes Job in each overlay).

CREATE TABLE IF NOT EXISTS incidents (
    id              UUID PRIMARY KEY,
    fsa             CHAR(3)      NOT NULL,
    opened_at       TIMESTAMPTZ  NOT NULL,
    last_report_at  TIMESTAMPTZ  NOT NULL,
    report_count    INTEGER      NOT NULL CHECK (report_count > 0),
    status          TEXT         NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved'))
);

CREATE INDEX IF NOT EXISTS incidents_open_by_fsa ON incidents (fsa, last_report_at) WHERE status = 'open';

CREATE TABLE IF NOT EXISTS reports (
    id               UUID PRIMARY KEY,
    idempotency_key  TEXT         NOT NULL UNIQUE,
    account_id       TEXT         NOT NULL,
    fsa              CHAR(3)      NOT NULL,
    description      TEXT         NOT NULL,
    reported_at      TIMESTAMPTZ  NOT NULL,
    received_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    incident_id      UUID         REFERENCES incidents (id)
);

-- Transactional outbox: written in the same transaction as the report, published by the relay.
CREATE TABLE IF NOT EXISTS outbox (
    id            BIGSERIAL    PRIMARY KEY,
    report_id     UUID         NOT NULL UNIQUE REFERENCES reports (id),
    payload       JSONB        NOT NULL,
    created_at    TIMESTAMPTZ  NOT NULL DEFAULT now(),
    attempts      INTEGER      NOT NULL DEFAULT 0,
    last_error    TEXT,
    published_at  TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS outbox_pending ON outbox (id) WHERE published_at IS NULL;
