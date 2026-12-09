"""Queue consumer: group reports into incidents by forward sortation area (FSA) and time window."""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta

from sqlalchemy import Engine

from . import db, metrics
from .queues import Message, QueueClient

log = logging.getLogger("outage.worker")


def handle(engine: Engine, queue: QueueClient, message: Message, window: timedelta) -> str:
    try:
        report_id = uuid.UUID(str(message.body["report_id"]))
    except (KeyError, ValueError, TypeError):
        # Malformed messages will never succeed. Leave them unacknowledged: after the
        # queue's max receive/delivery count they move to the dead-letter queue for review.
        metrics.WORKER_MESSAGES.labels("invalid").inc()
        log.error("invalid message %s: %r", message.message_id, message.body)
        queue.release(message)
        return "invalid"
    try:
        result, incident = db.group_report(engine, report_id, window)
    except Exception:  # noqa: BLE001 - transient (database) failure: retry via redelivery
        metrics.WORKER_MESSAGES.labels("error").inc()
        log.exception("grouping failed for report %s", report_id)
        queue.release(message)
        return "error"
    if result == "missing":
        # The relay only publishes committed reports, so this means a different database
        # (misconfiguration). Do not acknowledge; let it dead-letter.
        metrics.WORKER_MESSAGES.labels("invalid").inc()
        log.error("report %s not found", report_id)
        queue.release(message)
        return "missing"
    queue.ack(message)
    if result == "opened":
        metrics.INCIDENTS_OPENED.inc()
    metrics.WORKER_MESSAGES.labels("duplicate" if result == "duplicate" else "grouped").inc()
    log.info("report %s %s incident %s", report_id, result, incident)
    return result


def run(engine: Engine, queue: QueueClient, window: timedelta, wait_seconds: int, stop=lambda: False) -> None:
    while not stop():
        try:
            batch = queue.receive(max_messages=10, wait_seconds=wait_seconds)
        except Exception:  # noqa: BLE001
            log.exception("receive failed")
            import time

            time.sleep(5)
            continue
        for m in batch:
            handle(engine, queue, m, window)
