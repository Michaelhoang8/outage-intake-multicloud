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

-- One row per timed step in a report's journey (see tracing.py). Pruned after a week by the relay.
CREATE TABLE IF NOT EXISTS journey_spans (
    span_id     TEXT     PRIMARY KEY,
    trace_id    TEXT     NOT NULL,
    parent_id   TEXT,
    report_id   UUID     NOT NULL REFERENCES reports (id) ON DELETE CASCADE,
    service     TEXT     NOT NULL,
    name        TEXT     NOT NULL,
    started_ns  BIGINT   NOT NULL,
    ended_ns    BIGINT   NOT NULL CHECK (ended_ns >= started_ns),
    ok          BOOLEAN  NOT NULL,
    detail      JSONB    NOT NULL
);

CREATE INDEX IF NOT EXISTS journey_spans_by_report ON journey_spans (report_id);
CREATE INDEX IF NOT EXISTS journey_spans_by_age ON journey_spans (ended_ns);
