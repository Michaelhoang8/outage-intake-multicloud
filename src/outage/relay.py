"""Outbox relay: publish committed reports to the queue.

The row stays locked (FOR UPDATE SKIP LOCKED) while it is being published and is marked published
in the same transaction. If the process dies after sending but before commit, the row is sent
again later: delivery is at-least-once, and the worker de-duplicates by report id.
"""

from __future__ import annotations

import logging
import time

from sqlalchemy import Engine

from . import db, metrics
from .queues import QueueClient

log = logging.getLogger("outage.relay")


def publish_batch(engine: Engine, queue: QueueClient, limit: int) -> tuple[int, int]:
    published = failed = 0
    with engine.begin() as conn:
        for row in db.claim_outbox(conn, limit):
            try:
                queue.send(row.payload, message_id=str(row.report_id))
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


def run(engine: Engine, queue: QueueClient, limit: int, idle_sleep: float = 1.0, stop=lambda: False) -> None:
    backoff = idle_sleep
    while not stop():
        try:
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
                time.sleep(idle_sleep)
