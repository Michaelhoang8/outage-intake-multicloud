"""PostgreSQL access. Plain SQL through SQLAlchemy Core so every statement is visible and reviewable."""

from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from importlib import resources
from typing import Any

from sqlalchemy import Engine, create_engine, text

log = logging.getLogger("outage.db")


def make_engine(database_url: str) -> Engine:
    if database_url.startswith("postgresql://"):
        database_url = "postgresql+psycopg://" + database_url[len("postgresql://"):]
    return create_engine(database_url, pool_pre_ping=True, pool_size=5, max_overflow=5)


def migrate(engine: Engine) -> None:
    sql = resources.files("outage").joinpath("schema.sql").read_text()
    with engine.begin() as conn:
        # One advisory lock so concurrent migrate Jobs/pods cannot interleave DDL.
        conn.execute(text("SELECT pg_advisory_xact_lock(424242)"))
        conn.exec_driver_sql(sql)


OUTBOX_CHANNEL = "outage_outbox"


class OutboxBell:
    """Lets the relay sleep until a report is saved, instead of checking on a timer.

    A missed or broken notification only costs time: `wait` always returns after `seconds`,
    and the relay then looks at the outbox table, which remains the source of truth.
    """

    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._conn = None

    def wait(self, seconds: float) -> None:
        started = time.monotonic()
        try:
            if self._conn is None:
                self._conn = self._engine.connect().execution_options(isolation_level="AUTOCOMMIT")
                self._conn.exec_driver_sql(f"LISTEN {OUTBOX_CHANNEL}")
                return  # something may have arrived before we were listening: look once now
            for _ in self._conn.connection.driver_connection.notifies(timeout=seconds, stop_after=1):
                pass
        except Exception:  # noqa: BLE001 - fall back to the timer until the database is back
            log.warning("outbox notifications unavailable; checking on a timer", exc_info=True)
            self.close()
            time.sleep(max(0.0, seconds - (time.monotonic() - started)))

    def close(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            conn.invalidate()  # never hand a listening connection back to the pool
            conn.close()


def ping(engine: Engine) -> None:
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))


@dataclass(frozen=True)
class NewReport:
    idempotency_key: str
    account_id: str
    fsa: str
    description: str
    reported_at: datetime


def create_report(
    engine: Engine, r: NewReport, rid: uuid.UUID | None = None, traceparent: str | None = None
) -> tuple[uuid.UUID, bool]:
    """Insert a report and its outbox row in one transaction.

    Returns (report_id, created). A repeated idempotency key returns the original id with created=False;
    a reused key with a different body raises IdempotencyConflict.
    """
    rid = rid or uuid.uuid4()
    payload = {
        "report_id": str(rid),
        "fsa": r.fsa,
        "reported_at": r.reported_at.isoformat(),
    }
    if traceparent:
        payload["traceparent"] = traceparent
    with engine.begin() as conn:
        row = conn.execute(
            text(
                """
                INSERT INTO reports (id, idempotency_key, account_id, fsa, description, reported_at)
                VALUES (:id, :key, :account, :fsa, :description, :reported_at)
                ON CONFLICT (idempotency_key) DO NOTHING
                RETURNING id
                """
            ),
            {
                "id": rid,
                "key": r.idempotency_key,
                "account": r.account_id,
                "fsa": r.fsa,
                "description": r.description,
                "reported_at": r.reported_at,
            },
        ).first()
        if row is None:
            existing = conn.execute(
                text(
                    "SELECT id, account_id, fsa, description, reported_at FROM reports "
                    "WHERE idempotency_key = :key"
                ),
                {"key": r.idempotency_key},
            ).one()
            same = (
                existing.account_id == r.account_id
                and existing.fsa.strip() == r.fsa
                and existing.description == r.description
                and existing.reported_at == r.reported_at
            )
            if not same:
                raise IdempotencyConflict(existing.id)
            return existing.id, False
        conn.execute(
            text("INSERT INTO outbox (report_id, payload) VALUES (:id, CAST(:payload AS JSONB))"),
            {"id": rid, "payload": json.dumps(payload)},
        )
        # Delivered by PostgreSQL only if this transaction commits, so it can never run ahead.
        conn.execute(text("SELECT pg_notify(:channel, '')"), {"channel": OUTBOX_CHANNEL})
        return rid, True


class IdempotencyConflict(Exception):
    def __init__(self, report_id: uuid.UUID) -> None:
        super().__init__(f"idempotency key already used for report {report_id} with a different body")
        self.report_id = report_id


def get_report(engine: Engine, report_id: uuid.UUID) -> dict[str, Any] | None:
    with engine.connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT r.id, r.account_id, r.fsa, r.description, r.reported_at, r.received_at,
                       r.incident_id, o.published_at
                FROM reports r LEFT JOIN outbox o ON o.report_id = r.id
                WHERE r.id = :id
                """
            ),
            {"id": report_id},
        ).first()
    if row is None:
        return None
    if row.incident_id:
        status = "grouped"
    elif row.published_at:
        status = "queued"
    else:
        status = "pending_publish"
    return {
        "id": str(row.id),
        "account_id": row.account_id,
        "fsa": row.fsa.strip(),
        "description": row.description,
        "reported_at": row.reported_at.isoformat(),
        "received_at": row.received_at.isoformat(),
        "incident_id": str(row.incident_id) if row.incident_id else None,
        "status": status,
    }


def list_recent_reports(engine: Engine, limit: int = 20) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT r.id, r.fsa, r.description, r.reported_at, r.received_at, r.incident_id,
                       o.published_at
                FROM reports r LEFT JOIN outbox o ON o.report_id = r.id
                ORDER BY r.received_at DESC, r.id
                LIMIT :limit
                """
            ),
            {"limit": limit},
        ).all()
    return [
        {
            "id": str(r.id),
            "fsa": r.fsa.strip(),
            "description": r.description,
            "reported_at": r.reported_at.isoformat(),
            "received_at": r.received_at.isoformat(),
            "incident_id": str(r.incident_id) if r.incident_id else None,
            "status": "grouped" if r.incident_id else ("queued" if r.published_at else "pending_publish"),
        }
        for r in rows
    ]


def stats(engine: Engine) -> dict[str, int]:
    with engine.connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT
                  (SELECT count(*) FROM reports WHERE received_at > now() - interval '1 hour') AS last_hour,
                  (SELECT count(*) FROM reports WHERE incident_id IS NULL) AS waiting,
                  (SELECT count(*) FROM incidents WHERE status = 'open') AS open_incidents,
                  (SELECT count(*) FROM reports) AS total
                """
            )
        ).one()
    return {
        "reports_last_hour": row.last_hour,
        "reports_waiting": row.waiting,
        "open_incidents": row.open_incidents,
        "reports_total": row.total,
    }


def list_incidents(engine: Engine, status: str = "open", limit: int = 100) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT id, fsa, opened_at, last_report_at, report_count, status
                FROM incidents WHERE status = :status
                ORDER BY last_report_at DESC LIMIT :limit
                """
            ),
            {"status": status, "limit": limit},
        ).all()
    return [
        {
            "id": str(r.id),
            "fsa": r.fsa.strip(),
            "opened_at": r.opened_at.isoformat(),
            "last_report_at": r.last_report_at.isoformat(),
            "report_count": r.report_count,
            "status": r.status,
        }
        for r in rows
    ]


@dataclass(frozen=True)
class OutboxRow:
    id: int
    report_id: uuid.UUID
    payload: dict[str, Any]
    created_at: datetime


def claim_outbox(conn, limit: int) -> list[OutboxRow]:
    """Lock a batch of unpublished rows. SKIP LOCKED lets several relay replicas run safely."""
    rows = conn.execute(
        text(
            """
            SELECT id, report_id, payload, created_at FROM outbox
            WHERE published_at IS NULL
            ORDER BY id
            LIMIT :limit
            FOR UPDATE SKIP LOCKED
            """
        ),
        {"limit": limit},
    ).all()
    return [OutboxRow(r.id, r.report_id, r.payload, r.created_at) for r in rows]


def mark_published(conn, outbox_id: int) -> None:
    conn.execute(
        text("UPDATE outbox SET published_at = now(), attempts = attempts + 1 WHERE id = :id"),
        {"id": outbox_id},
    )


def mark_failed(conn, outbox_id: int, error: str) -> None:
    conn.execute(
        text("UPDATE outbox SET attempts = attempts + 1, last_error = :err WHERE id = :id"),
        {"id": outbox_id, "err": error[:500]},
    )


def outbox_stats(engine: Engine) -> tuple[int, float]:
    with engine.connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT count(*) AS n,
                       COALESCE(EXTRACT(EPOCH FROM now() - min(created_at)), 0) AS age
                FROM outbox WHERE published_at IS NULL
                """
            )
        ).one()
    return int(row.n), float(row.age)


def group_report(engine: Engine, report_id: uuid.UUID, window: timedelta) -> tuple[str, uuid.UUID | None]:
    """Attach a report to an open incident in the same FSA, or open a new one.

    Idempotent: a report that already has an incident is left unchanged ("duplicate").
    A per-FSA advisory lock serialises grouping so two workers cannot open twin incidents.
    Returns (result, incident_id) where result is "grouped", "opened", "duplicate" or "missing".
    """
    with engine.begin() as conn:
        report = conn.execute(
            text("SELECT id, fsa, reported_at, incident_id FROM reports WHERE id = :id FOR UPDATE"),
            {"id": report_id},
        ).first()
        if report is None:
            return "missing", None
        if report.incident_id is not None:
            return "duplicate", report.incident_id
        fsa = report.fsa.strip()
        conn.execute(text("SELECT pg_advisory_xact_lock(hashtext(:fsa))"), {"fsa": fsa})
        incident = conn.execute(
            text(
                """
                SELECT id FROM incidents
                WHERE status = 'open' AND fsa = :fsa
                  AND last_report_at >= :earliest AND opened_at <= :latest
                ORDER BY last_report_at DESC
                LIMIT 1
                FOR UPDATE
                """
            ),
            {
                "fsa": fsa,
                "earliest": report.reported_at - window,
                "latest": report.reported_at + window,
            },
        ).first()
        if incident is None:
            iid = uuid.uuid4()
            conn.execute(
                text(
                    """
                    INSERT INTO incidents (id, fsa, opened_at, last_report_at, report_count)
                    VALUES (:id, :fsa, :at, :at, 1)
                    """
                ),
                {"id": iid, "fsa": fsa, "at": report.reported_at},
            )
            result = "opened"
        else:
            iid = incident.id
            conn.execute(
                text(
                    """
                    UPDATE incidents
                    SET report_count = report_count + 1,
                        last_report_at = GREATEST(last_report_at, :at),
                        opened_at = LEAST(opened_at, :at)
                    WHERE id = :id
                    """
                ),
                {"id": iid, "at": report.reported_at},
            )
            result = "grouped"
        conn.execute(
            text("UPDATE reports SET incident_id = :iid WHERE id = :rid"),
            {"iid": iid, "rid": report_id},
        )
        return result, iid


def seconds_since_received(engine: Engine, report_id: uuid.UUID) -> float:
    with engine.connect() as conn:
        return float(
            conn.execute(
                text("SELECT EXTRACT(EPOCH FROM now() - received_at) FROM reports WHERE id = :id"),
                {"id": report_id},
            ).scalar_one()
        )


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
