"""One report, three programs, one trace."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from opentelemetry import trace
from sqlalchemy import text

from outage import db, metrics, relay, tracing, worker
from outage.api import create_app
from outage.queues import MemoryQueue

WINDOW = timedelta(minutes=30)


@pytest.fixture
def providers(engine, monkeypatch):
    """Each program has its own tracer provider, exactly as it does when they run separately."""
    made = {}
    monkeypatch.setattr(trace, "set_tracer_provider", lambda p: None)
    for service in ("api", "relay", "worker"):
        made[service] = tracing.setup(service, engine)
    active = {"now": "api"}
    monkeypatch.setattr(tracing, "tracer", lambda: made[active["now"]].get_tracer("outage"))

    def switch(service):
        active["now"] = service

    switch.flush = lambda: [p.force_flush() for p in made.values()]
    yield switch
    for p in made.values():
        p.shutdown()


def submit(client, headers=None, key=None):
    return client.post(
        "/reports",
        json={
            "account_id": "ACCT-1",
            "postal_code": "T2P 1J9",
            "description": "Power is out",
            "reported_at": datetime.now(timezone.utc).isoformat(),
        },
        headers={"Idempotency-Key": key or f"k-{uuid.uuid4()}", **(headers or {})},
    )


def run_through(engine, providers, queue, client, **kwargs):
    rid = submit(client, **kwargs).json()["id"]
    providers("relay")
    assert relay.publish_batch(engine, queue, 10) == (1, 0)
    providers("worker")
    (message,) = queue.receive(1, 0)
    worker.handle(engine, queue, message, WINDOW)
    providers.flush()
    providers("api")
    return rid


def test_one_trace_crosses_all_three_programs(engine, providers):
    client = TestClient(create_app(engine))
    rid = run_through(engine, providers, MemoryQueue(), client)
    steps = client.get(f"/reports/{rid}/journey").json()

    assert len({s["trace_id"] for s in steps}) == 1
    assert {s["service"] for s in steps} == {"api", "relay", "worker"}
    by_name = {s["name"]: s for s in steps}
    assert set(by_name) == {
        "Receive report", "Save report", "Waiting to be sent",
        "Send to queue", "Waiting in the queue", "Match to an outage",
    }
    # The chain of parents runs from the customer's request to the worker.
    assert by_name["Receive report"]["parent_id"] is None
    assert by_name["Save report"]["parent_id"] == by_name["Receive report"]["span_id"]
    assert by_name["Send to queue"]["parent_id"] == by_name["Save report"]["span_id"]
    assert by_name["Match to an outage"]["parent_id"] == by_name["Send to queue"]["span_id"]
    assert by_name["Match to an outage"]["detail"]["result"] == "opened"
    assert [s["name"] for s in steps if s["waiting"]] == ["Waiting to be sent", "Waiting in the queue"]


def test_continues_a_trace_the_caller_started(engine, providers):
    client = TestClient(create_app(engine))
    caller = "4bf92f3577b34da6a3ce929d0e0e4736"
    rid = run_through(
        engine, providers, MemoryQueue(), client, headers={"traceparent": f"00-{caller}-00f067aa0ba902b7-01"}
    )
    assert {s["trace_id"] for s in client.get(f"/reports/{rid}/journey").json()} == {caller}


@pytest.mark.parametrize("bad", [None, 7, "", "nonsense", {"a": 1}, "00-" + "0" * 32 + "-" + "0" * 16 + "-01"])
def test_a_malformed_position_never_blocks_a_report(engine, providers, bad):
    client, queue = TestClient(create_app(engine)), MemoryQueue()
    rid = submit(client).json()["id"]
    body = {"report_id": rid, "traceparent": bad, "sent_at": bad}
    queue.send(body, rid)
    (message,) = queue.receive(1, 0)
    assert worker.handle(engine, queue, message, WINDOW) == "opened"
    assert queue.depth() == 0


def test_messages_from_before_tracing_still_work(engine, providers):
    client, queue = TestClient(create_app(engine)), MemoryQueue()
    rid = submit(client).json()["id"]
    with engine.begin() as conn:
        conn.execute(text("UPDATE outbox SET payload = payload - 'traceparent'"))
    assert relay.publish_batch(engine, queue, 10) == (1, 0)
    (message,) = queue.receive(1, 0)
    assert worker.handle(engine, queue, message, WINDOW) == "opened"


def test_failed_attempt_and_its_retry_are_both_visible(engine, providers, monkeypatch):
    client, queue = TestClient(create_app(engine)), MemoryQueue()
    rid = submit(client).json()["id"]
    relay.publish_batch(engine, queue, 10)
    real = db.group_report
    monkeypatch.setattr(db, "group_report", lambda *a: (_ for _ in ()).throw(ConnectionError("database away")))
    (message,) = queue.receive(1, 0)
    assert worker.handle(engine, queue, message, WINDOW) == "error"
    monkeypatch.setattr(db, "group_report", real)
    (message,) = queue.receive(1, 0)
    assert worker.handle(engine, queue, message, WINDOW) == "opened"
    providers.flush()
    tries = [s for s in client.get(f"/reports/{rid}/journey").json() if s["name"] == "Match to an outage"]
    assert [(s["ok"], s["detail"]["attempt"]) for s in tries] == [(False, 1), (True, 2)]


def test_a_duplicate_submission_adds_nothing_to_the_journey(engine, providers):
    client = TestClient(create_app(engine))
    first = submit(client, key="same-key-1")
    body = {**first.json()}
    providers.flush()
    before = client.get(f"/reports/{body['id']}/journey").json()
    # Same key, same content: a customer's app retrying after a timeout.
    with engine.connect() as conn:
        reported = conn.execute(text("SELECT reported_at FROM reports")).scalar_one()
    again = client.post(
        "/reports",
        json={"account_id": "ACCT-1", "postal_code": "T2P 1J9", "description": "Power is out",
              "reported_at": reported.isoformat()},
        headers={"Idempotency-Key": "same-key-1"},
    )
    assert again.status_code == 200
    providers.flush()
    assert client.get(f"/reports/{body['id']}/journey").json() == before


def test_a_broken_trace_store_does_not_break_reporting(engine, providers):
    client = TestClient(create_app(engine))
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE journey_spans RENAME TO journey_spans_away"))
    try:
        assert submit(client).status_code == 201
        providers.flush()
    finally:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE journey_spans_away RENAME TO journey_spans"))


def test_old_journeys_are_pruned(engine, providers):
    client = TestClient(create_app(engine))
    rid = run_through(engine, providers, MemoryQueue(), client)
    assert tracing.prune(engine, db.utcnow() - timedelta(days=7)) == 0
    assert tracing.prune(engine, db.utcnow() + timedelta(minutes=1)) == 6
    assert client.get(f"/reports/{rid}/journey").json() == []
    assert client.get(f"/reports/{uuid.uuid4()}/journey").status_code == 404


def test_time_to_grouped_is_measured_once_per_report(engine, providers):
    def count():
        samples = metrics.TIME_TO_GROUPED.collect()[0].samples
        return next(s.value for s in samples if s.name.endswith("_count"))

    before = count()
    client, queue = TestClient(create_app(engine)), MemoryQueue()
    rid = run_through(engine, providers, queue, client)
    queue.send({"report_id": rid}, rid)  # delivered twice
    (message,) = queue.receive(1, 0)
    assert worker.handle(engine, queue, message, WINDOW) == "duplicate"
    assert count() == before + 1
