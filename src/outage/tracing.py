"""Follow one report through every service, as a single OpenTelemetry trace.

A report crosses three programs that never call each other: the API writes a database row, the
relay reads it later, and a worker picks it off a queue later still. Ordinary HTTP tracing loses
the thread at the first gap. Here the W3C `traceparent` travels inside the outbox row and then
inside the queue message, so all three programs add to the same trace.

Finished spans go to two places:
  * any OpenTelemetry backend, when OTEL_EXPORTER_OTLP_ENDPOINT is set (Jaeger, Tempo, X-Ray...)
  * the `journey_spans` table, which the dashboard draws when a dispatcher clicks a report

Tracing must never lose a report, so exporting happens on a background thread and its failures
are logged and dropped.
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
from opentelemetry.trace import Span, SpanKind, Status, StatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from sqlalchemy import Engine, text

log = logging.getLogger("outage.tracing")
_w3c = TraceContextTextMapPropagator()
FIELD = "traceparent"


class JourneyExporter(SpanExporter):
    """Keep the spans that belong to a report next to the report itself."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        rows = [self._row(s) for s in spans if "report.id" in (s.attributes or {})]
        if not rows:
            return SpanExportResult.SUCCESS
        try:
            with self._engine.begin() as conn:
                conn.execute(
                    text(
                        """
                        INSERT INTO journey_spans
                          (trace_id, span_id, parent_id, report_id, service, name, started_ns, ended_ns, ok, detail)
                        SELECT :trace_id, :span_id, :parent_id, r.id, :service, :name, :started_ns, :ended_ns,
                               :ok, CAST(:detail AS JSONB)
                        FROM reports r WHERE r.id = CAST(:report_id AS UUID)
                        ON CONFLICT (span_id) DO NOTHING
                        """
                    ),
                    rows,
                )
        except Exception:  # noqa: BLE001 - a lost trace is better than a lost report
            log.warning("could not store %d spans", len(rows), exc_info=True)
            return SpanExportResult.FAILURE
        return SpanExportResult.SUCCESS

    @staticmethod
    def _row(s: ReadableSpan) -> dict[str, Any]:
        attributes = dict(s.attributes or {})
        return {
            "trace_id": trace.format_trace_id(s.context.trace_id),
            "span_id": trace.format_span_id(s.context.span_id),
            "parent_id": trace.format_span_id(s.parent.span_id) if s.parent else None,
            "report_id": attributes.pop("report.id"),
            "service": s.resource.attributes.get("service.name", "unknown"),
            "name": s.name,
            "started_ns": s.start_time,
            "ended_ns": s.end_time,
            "ok": s.status.status_code is not StatusCode.ERROR,
            "detail": json.dumps(attributes, default=str),
        }


def setup(service: str, engine: Engine | None, release: str = "dev") -> TracerProvider:
    """Configure tracing for one process. Returns the provider so the caller can flush it on exit."""
    provider = TracerProvider(
        resource=Resource.create({"service.name": f"outage-{service}", "service.version": release}),
        sampler=ParentBased(TraceIdRatioBased(float(os.environ.get("TRACE_SAMPLE_RATE", "1")))),
    )
    if engine is not None:
        provider.add_span_processor(BatchSpanProcessor(JourneyExporter(engine), schedule_delay_millis=500))
    if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    return provider


def tracer() -> trace.Tracer:
    return trace.get_tracer("outage")


def current() -> str | None:
    """The current position in the trace, ready to store or send."""
    carrier: dict[str, str] = {}
    _w3c.inject(carrier)
    return carrier.get(FIELD)


def _context(traceparent: Any) -> otel_context.Context:
    # Message bodies are input: anything malformed simply starts a new trace.
    carrier = {FIELD: traceparent} if isinstance(traceparent, str) else {}
    return _w3c.extract(carrier, context=otel_context.Context())


@contextmanager
def step(name: str, *, parent: Any = ..., kind: SpanKind = SpanKind.INTERNAL, **attributes: Any) -> Iterator[Span]:
    """One timed step. `parent` is a stored traceparent; leave it out to nest under the current step."""
    context = None if parent is ... else _context(parent)
    named = {k.replace("__", "."): v for k, v in attributes.items() if v is not None}
    with tracer().start_as_current_span(name, context=context, kind=kind, attributes=named) as span:
        yield span


def waited(name: str, parent: Any, since: float, **attributes: Any) -> None:
    """Record time nobody was working: sitting in the outbox, or in the queue."""
    now = time.time_ns()
    start = min(int(since * 1e9), now)
    named = {k.replace("__", "."): v for k, v in attributes.items() if v is not None}
    named["waiting"] = True
    tracer().start_span(name, context=_context(parent), start_time=start, attributes=named).end(now)


def failed(span: Span, reason: str) -> None:
    span.set_status(Status(StatusCode.ERROR, reason))


class TraceIdFilter(logging.Filter):
    """Put the trace id on every log line, so a log entry leads straight to its trace."""

    def filter(self, record: logging.LogRecord) -> bool:
        ctx = trace.get_current_span().get_span_context()
        record.trace_id = trace.format_trace_id(ctx.trace_id) if ctx.is_valid else ""
        return True


def journey(engine: Engine, report_id) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT trace_id, span_id, parent_id, service, name, started_ns, ended_ns, ok, detail
                FROM journey_spans WHERE report_id = :id ORDER BY started_ns, ended_ns DESC LIMIT 200
                """
            ),
            {"id": report_id},
        ).all()
    if not rows:
        return []
    zero = min(r.started_ns for r in rows)
    return [
        {
            "trace_id": r.trace_id,
            "span_id": r.span_id,
            "parent_id": r.parent_id,
            "service": r.service.removeprefix("outage-"),
            "name": r.name,
            "start_ms": round((r.started_ns - zero) / 1e6, 2),
            "duration_ms": round((r.ended_ns - r.started_ns) / 1e6, 2),
            "ok": r.ok,
            "waiting": bool(r.detail.get("waiting")),
            "detail": {k: v for k, v in r.detail.items() if k != "waiting"},
        }
        for r in rows
    ]


def prune(engine: Engine, before: datetime) -> int:
    with engine.begin() as conn:
        return conn.execute(
            text("DELETE FROM journey_spans WHERE ended_ns < :ns"), {"ns": int(before.timestamp() * 1e9)}
        ).rowcount
