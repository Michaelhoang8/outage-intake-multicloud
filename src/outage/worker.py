"""Queue consumer: group reports into incidents by forward sortation area (FSA) and time window."""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta

from opentelemetry.trace import SpanKind
from sqlalchemy import Engine

from . import db, metrics, tracing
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
    parent, sent_at = message.body.get(tracing.FIELD), message.body.get("sent_at")
    if isinstance(sent_at, (int, float)) and message.delivery_count == 1:
        tracing.waited("Waiting in the queue", parent, sent_at, report__id=str(report_id))
    with tracing.step(
        "Match to an outage",
        parent=parent,
        kind=SpanKind.CONSUMER,
        report__id=str(report_id),
        attempt=message.delivery_count,
    ) as span:
        return _group(engine, queue, message, window, report_id, span)


def _group(engine, queue, message, window, report_id, span) -> str:
    try:
        result, incident = db.group_report(engine, report_id, window)
    except Exception as e:  # noqa: BLE001 - transient (database) failure: retry via redelivery
        tracing.failed(span, type(e).__name__)
        metrics.WORKER_MESSAGES.labels("error").inc()
        log.exception("grouping failed for report %s", report_id)
        queue.release(message)
        return "error"
    span.set_attribute("result", result)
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
    if result != "duplicate":
        metrics.TIME_TO_GROUPED.observe(db.seconds_since_received(engine, report_id))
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
