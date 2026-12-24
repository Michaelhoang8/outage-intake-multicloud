"""Outbox relay: publish committed reports to the queue.

The row stays locked (FOR UPDATE SKIP LOCKED) while it is being published and is marked published
in the same transaction. If the process dies after sending but before commit, the row is sent
again later: delivery is at-least-once, and the worker de-duplicates by report id.
"""

from __future__ import annotations

import logging
import time
from datetime import timedelta

from opentelemetry.trace import SpanKind
from sqlalchemy import Engine

from . import db, metrics, tracing
from .queues import QueueClient

log = logging.getLogger("outage.relay")


def publish_batch(engine: Engine, queue: QueueClient, limit: int) -> tuple[int, int]:
    published = failed = 0
    with engine.begin() as conn:
        for row in db.claim_outbox(conn, limit):
            parent, rid = row.payload.get(tracing.FIELD), str(row.report_id)
            try:
                tracing.waited("Waiting to be sent", parent, row.created_at.timestamp(), report__id=rid)
                with tracing.step("Send to queue", parent=parent, kind=SpanKind.PRODUCER, report__id=rid):
                    # The worker continues from this step, so the message carries this position.
                    message = {**row.payload, "sent_at": time.time()}
                    if tracing.current():
                        message[tracing.FIELD] = tracing.current()
                    queue.send(message, message_id=rid)
            except Exception as e:  # noqa: BLE001 - keep the row and retry later
                failed += 1
                metrics.OUTBOX_FAILURES.inc()
                db.mark_failed(conn, row.id, f"{type(e).__name__}: {e}")
                log.warning("publish failed for outbox %s: %s", row.id, e)
                # Stop the batch: the queue is probably unavailable, and order is preserved.
                break
            db.mark_published(conn, row.id)
            published += 1
            metrics.OUTBOX_PUBLISHED.inc()
    return published, failed


def update_backlog_metrics(engine: Engine) -> None:
    n, age = db.outbox_stats(engine)
    metrics.OUTBOX_BACKLOG.set(n)
    metrics.OUTBOX_OLDEST_AGE.set(age)


KEEP_JOURNEYS = timedelta(days=7)


def run(engine: Engine, queue: QueueClient, limit: int, idle_sleep: float = 1.0, stop=lambda: False) -> None:
    backoff = idle_sleep
    prune_at = 0.0
    bell = db.OutboxBell(engine)
    while not stop():
        try:
            if time.monotonic() >= prune_at:
                tracing.prune(engine, db.utcnow() - KEEP_JOURNEYS)
                prune_at = time.monotonic() + 3600
            published, failed = publish_batch(engine, queue, limit)
            update_backlog_metrics(engine)
        except Exception:  # noqa: BLE001 - database outage; back off and retry
            log.exception("relay iteration failed")
            published, failed = 0, 1
        if failed:
            backoff = min(backoff * 2, 30.0)
            time.sleep(backoff)
        else:
            backoff = idle_sleep
            if published == 0:
                bell.wait(idle_sleep)
    bell.close()
