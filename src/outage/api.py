"""HTTP API: accept outage reports, look them up, list open incidents."""

from __future__ import annotations

import random
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from importlib import resources
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field, field_validator
from opentelemetry.trace import SpanKind
from sqlalchemy import Engine

from . import db, metrics, tracing
from .queues import QueueClient

# Canadian postal code; Alberta FSAs start with T.
POSTAL = re.compile(r"^([ABCEGHJ-NPRSTVXY]\d[ABCEGHJ-NPRSTV-Z]) ?\d[ABCEGHJ-NPRSTV-Z]\d$")
MAX_CLOCK_SKEW = timedelta(minutes=5)
MAX_REPORT_AGE = timedelta(days=2)


class ReportIn(BaseModel):
    account_id: str = Field(min_length=3, max_length=40, pattern=r"^[A-Za-z0-9-]+$")
    postal_code: str = Field(min_length=6, max_length=7)
    description: str = Field(min_length=3, max_length=1000)
    reported_at: datetime

    @field_validator("postal_code")
    @classmethod
    def alberta_postal(cls, v: str) -> str:
        v = v.strip().upper()
        m = POSTAL.match(v)
        if not m:
            raise ValueError("not a valid Canadian postal code")
        if not v.startswith("T"):
            raise ValueError("only Alberta (T) postal codes are served")
        return v

    @field_validator("reported_at")
    @classmethod
    def aware_and_plausible(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            raise ValueError("reported_at must include a timezone offset")
        v = v.astimezone(timezone.utc)
        now = datetime.now(timezone.utc)
        if v > now + MAX_CLOCK_SKEW:
            raise ValueError("reported_at is in the future")
        if v < now - MAX_REPORT_AGE:
            raise ValueError("reported_at is more than 2 days old")
        return v

    @property
    def fsa(self) -> str:
        return self.postal_code[:3]


# Probes and scraping must keep working in a faulty release, or Kubernetes would hide the fault.
UNFAULTED = ("/healthz", "/readyz", "/metrics", "/version")


def create_app(
    engine: Engine,
    queue: QueueClient | None = None,
    *,
    release: str = "dev",
    fault_rate: float = 0.0,
    rand=random.random,
) -> FastAPI:
    """`queue` is only used by /readyz; the API publishes through the outbox, never directly.

    `fault_rate` exists for the progressive-delivery demo: a release built with FAULT_RATE=0.3
    fails 30% of real requests, which is what the canary analysis must catch.
    """
    app = FastAPI(title="Outage intake", version="1.0.0")
    metrics.BUILD_INFO.labels(release).set(1)

    @app.middleware("http")
    async def timing(request: Request, call_next):
        start = time.perf_counter()
        if fault_rate > 0 and request.url.path not in UNFAULTED and rand() < fault_rate:
            metrics.FAULTS_INJECTED.inc()
            response = JSONResponse({"detail": "injected fault"}, status_code=503)
        else:
            response = await call_next(request)
        response.headers["X-Release"] = release
        route = request.scope.get("route")
        path = getattr(route, "path", "unmatched")
        metrics.HTTP_LATENCY.labels(request.method, path, str(response.status_code)).observe(
            time.perf_counter() - start
        )
        return response

    @app.post("/reports", status_code=201)
    def submit(
        body: ReportIn,
        response: Response,
        idempotency_key: str = Header(min_length=8, max_length=100),
        traceparent: str | None = Header(None, max_length=100),
    ):
        new_id = uuid.uuid4()
        with tracing.step(
            "Receive report", parent=traceparent, kind=SpanKind.SERVER, http__route="/reports", fsa=body.fsa
        ) as span:
            try:
                with tracing.step("Save report", db__system="postgresql") as save:
                    rid, created = db.create_report(
                        engine,
                        db.NewReport(
                            idempotency_key=idempotency_key,
                            account_id=body.account_id,
                            fsa=body.fsa,
                            description=body.description,
                            reported_at=body.reported_at,
                        ),
                        new_id,
                        tracing.current(),
                    )
                    if created:
                        save.set_attribute("report.id", str(rid))
            except db.IdempotencyConflict as e:
                tracing.failed(span, "idempotency key reused")
                metrics.REPORTS.labels("rejected").inc()
                raise HTTPException(409, str(e)) from e
            # A retry that created nothing is not part of the report's own journey.
            span.set_attribute("report.id" if created else "report.duplicate_of", str(rid))
        metrics.REPORTS.labels("accepted" if created else "duplicate").inc()
        if not created:
            response.status_code = 200
        response.headers["Location"] = f"/reports/{rid}"
        return {"id": str(rid), "created": created}

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def dashboard():
        """Read-only dispatcher view. It only calls the GET endpoints below."""
        return resources.files("outage").joinpath("dashboard.html").read_text()

    @app.get("/fonts/{name}", include_in_schema=False)
    def font(name: Literal["marker.woff2", "medium.woff2", "bold.woff2"]):
        data = resources.files("outage").joinpath("fonts", name).read_bytes()
        return Response(data, media_type="font/woff2", headers={"Cache-Control": "max-age=86400"})

    @app.get("/reports")
    def recent(limit: int = Query(20, ge=1, le=100)):
        return db.list_recent_reports(engine, limit)

    @app.get("/stats")
    def summary():
        return db.stats(engine)

    @app.get("/reports/{report_id}")
    def get(report_id: uuid.UUID):
        r = db.get_report(engine, report_id)
        if r is None:
            raise HTTPException(404, "report not found")
        return r

    @app.get("/reports/{report_id}/journey")
    def journey(report_id: uuid.UUID):
        """Every timed step this report went through, across all services."""
        if db.get_report(engine, report_id) is None:
            raise HTTPException(404, "report not found")
        return tracing.journey(engine, report_id)

    @app.get("/incidents")
    def incidents(status: str = Query("open", pattern="^(open|resolved)$"), limit: int = Query(100, ge=1, le=500)):
        return db.list_incidents(engine, status, limit)

    @app.get("/version")
    def version():
        return {"release": release}

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz(response: Response):
        checks = {}
        try:
            db.ping(engine)
            checks["database"] = "ok"
        except Exception as e:  # noqa: BLE001 - report any dependency failure
            checks["database"] = f"error: {type(e).__name__}"
        if queue is not None:
            try:
                queue.ping()
                checks["queue"] = "ok"
            except Exception as e:  # noqa: BLE001
                checks["queue"] = f"error: {type(e).__name__}"
        ok = all(v == "ok" for v in checks.values())
        response.status_code = 200 if ok else 503
        return {"status": "ok" if ok else "degraded", "checks": checks}

    @app.get("/metrics")
    def prom():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return app
