"""Outbox relay -> queue -> worker, using the in-memory queue."""

import threading
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from outage import db, relay, worker
from outage.queues import Message, MemoryQueue

WINDOW = timedelta(minutes=30)
T0 = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=1)


def add(engine, key, fsa="T2P", minutes=0, account="ACCT-1"):
    rid, created = db.create_report(
        engine,
        db.NewReport(key, account, fsa, "no power", T0 + timedelta(minutes=minutes)),
    )
    assert created
    return rid


def drain(engine, q):
    relay.publish_batch(engine, q, 100)
    results = []
    while True:
        batch = q.receive(10, 0)
        if not batch:
            return results
        results += [worker.handle(engine, q, m, WINDOW) for m in batch]


def incidents(engine):
    with engine.connect() as c:
        return c.execute(text("SELECT fsa, report_count FROM incidents ORDER BY fsa, opened_at")).all()


def test_reports_group_by_fsa_and_window(engine):
    q = MemoryQueue()
    add(engine, "k1", "T2P", 0)
    add(engine, "k2", "T2P", 20)
    add(engine, "k3", "T2P", 45)  # within 30 min of the previous report: same incident
    add(engine, "k4", "T2P", 120)  # gap > 30 min: new incident
    add(engine, "k5", "T3A", 5)  # other area
    results = drain(engine, q)
    assert sorted(results) == ["grouped", "grouped", "opened", "opened", "opened"]
    assert [tuple(r) for r in incidents(engine)] == [("T2P", 3), ("T2P", 1), ("T3A", 1)]
    assert q.depth() == 0


def test_relay_marks_published_and_status_moves(engine):
    q = MemoryQueue()
    rid = add(engine, "k1")
    assert db.get_report(engine, rid)["status"] == "pending_publish"
    assert relay.publish_batch(engine, q, 10) == (1, 0)
    assert db.get_report(engine, rid)["status"] == "queued"
    assert relay.publish_batch(engine, q, 10) == (0, 0)  # nothing left
    [m] = q.receive(10, 0)
    worker.handle(engine, q, m, WINDOW)
    assert db.get_report(engine, rid)["status"] == "grouped"


def test_redelivered_message_is_not_double_counted(engine):
    q = MemoryQueue()
    rid = add(engine, "k1")
    body = {"report_id": str(rid)}
    assert worker.handle(engine, q, Message(str(rid), body, 1, None), WINDOW) == "opened"
    assert worker.handle(engine, q, Message(str(rid), body, 2, None), WINDOW) == "duplicate"
    assert [tuple(r) for r in incidents(engine)] == [("T2P", 1)]


def test_publish_failure_keeps_row_and_records_error(engine):
    class Flaky(MemoryQueue):
        def send(self, body, message_id):
            raise TimeoutError("queue unavailable")

    add(engine, "k1")
    add(engine, "k2")
    assert relay.publish_batch(engine, Flaky(), 10) == (0, 1)
    with engine.connect() as c:
        rows = c.execute(text("SELECT attempts, last_error, published_at FROM outbox ORDER BY id")).all()
    assert rows[0].attempts == 1 and "TimeoutError" in rows[0].last_error and rows[0].published_at is None
    assert rows[1].attempts == 0  # batch stopped at the first failure
    q = MemoryQueue()
    assert relay.publish_batch(engine, q, 10) == (2, 0)


def test_invalid_and_unknown_messages_are_released_not_acked(engine):
    q = MemoryQueue()
    q.send({"nope": 1}, "bad")
    q.send({"report_id": str(uuid.uuid4())}, "missing")
    results = [worker.handle(engine, q, m, WINDOW) for m in q.receive(10, 0)]
    assert results == ["invalid", "missing"]
    assert q.depth() == 2  # back on the queue; the real queues dead-letter after N deliveries


def test_concurrent_workers_open_one_incident(engine):
    ids = [add(engine, f"k{i}", "T2E", i) for i in range(12)]
    q = MemoryQueue()
    barrier = threading.Barrier(4)
    results = []

    def run(chunk):
        barrier.wait()
        for rid in chunk:
            results.append(worker.handle(engine, q, Message(str(rid), {"report_id": str(rid)}, 1, None), WINDOW))

    threads = [threading.Thread(target=run, args=(ids[i::4],)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count("opened") == 1 and results.count("grouped") == 11
    assert [tuple(r) for r in incidents(engine)] == [("T2E", 12)]


def test_out_of_order_arrival_extends_incident_backwards(engine):
    q = MemoryQueue()
    late = add(engine, "k1", "T2P", 25)
    early = add(engine, "k2", "T2P", 0)
    for rid in (late, early):
        worker.handle(engine, q, Message(str(rid), {"report_id": str(rid)}, 1, None), WINDOW)
    [inc] = db.list_incidents(engine)
    assert inc["report_count"] == 2
    assert inc["opened_at"] == T0.isoformat()


def test_relay_wakes_as_soon_as_a_report_is_saved(engine):
    """Without the notification this would take the full 30 seconds."""
    import threading
    import time

    from outage import relay

    queue, stop = MemoryQueue(), threading.Event()
    thread = threading.Thread(target=relay.run, args=(engine, queue, 10, 30.0, stop.is_set))
    thread.start()
    try:
        time.sleep(1.0)  # the relay is now asleep
        started = time.monotonic()
        db.create_report(engine, db.NewReport("bell-key-1", "ACCT-1", "T2P", "Power out", db.utcnow()))
        while queue.depth() == 0 and time.monotonic() - started < 10:
            time.sleep(0.005)
        assert queue.depth() == 1
        assert time.monotonic() - started < 2
    finally:
        stop.set()
        db.create_report(engine, db.NewReport("bell-key-2", "ACCT-1", "T2P", "Wake up", db.utcnow()))
        thread.join(10)
    assert not thread.is_alive()


def test_bell_falls_back_to_the_timer_when_its_connection_dies(engine):
    import time

    from sqlalchemy import text

    bell = db.OutboxBell(engine)
    bell.wait(5)  # starts listening
    with engine.begin() as conn:
        conn.execute(
            text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE query LIKE 'LISTEN%'")
        )
    started = time.monotonic()
    bell.wait(0.3)
    assert 0.25 < time.monotonic() - started < 3
    bell.wait(5)  # reconnects
    db.create_report(engine, db.NewReport("bell-key-3", "ACCT-1", "T2P", "Power out", db.utcnow()))
    started = time.monotonic()
    bell.wait(5)
    assert time.monotonic() - started < 2
    bell.close()
