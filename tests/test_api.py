from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from outage.api import create_app
from outage.queues import MemoryQueue


@pytest.fixture
def client(engine):
    return TestClient(create_app(engine, MemoryQueue()))


def report(**over):
    body = {
        "account_id": "ACCT-1001",
        "postal_code": "T2P 1J9",
        "description": "Power out on the whole block",
        "reported_at": (datetime.now(timezone.utc) - timedelta(minutes=3)).isoformat(),
    }
    body.update(over)
    return body


def test_submit_and_read_back(client):
    r = client.post("/reports", json=report(), headers={"Idempotency-Key": "key-0001"})
    assert r.status_code == 201
    rid = r.json()["id"]
    assert r.headers["Location"] == f"/reports/{rid}"
    got = client.get(f"/reports/{rid}").json()
    assert got["fsa"] == "T2P"
    assert got["status"] == "pending_publish"
    assert got["incident_id"] is None


def test_same_key_same_body_is_idempotent(client):
    body = report()
    first = client.post("/reports", json=body, headers={"Idempotency-Key": "key-0002"})
    again = client.post("/reports", json=body, headers={"Idempotency-Key": "key-0002"})
    assert first.status_code == 201 and again.status_code == 200
    assert again.json() == {"id": first.json()["id"], "created": False}


def test_same_key_different_body_conflicts(client):
    client.post("/reports", json=report(), headers={"Idempotency-Key": "key-0003"})
    r = client.post("/reports", json=report(description="Different text"),
                    headers={"Idempotency-Key": "key-0003"})
    assert r.status_code == 409


@pytest.mark.parametrize(
    "over",
    [
        {"postal_code": "M5V 2T6"},  # Ontario
        {"postal_code": "T2P1J"},  # malformed
        {"postal_code": "TDP 1J9"},  # D is never used
        {"reported_at": "2026-01-01T10:00:00"},  # no timezone
        {"reported_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()},
        {"reported_at": (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()},
        {"account_id": "x"},
        {"account_id": "ACCT 1001; DROP"},
        {"description": ""},
    ],
)
def test_validation(client, over):
    r = client.post("/reports", json=report(**over), headers={"Idempotency-Key": "key-0004"})
    assert r.status_code == 422


def test_idempotency_key_required(client):
    assert client.post("/reports", json=report()).status_code == 422


def test_postal_code_normalised(client):
    r = client.post("/reports", json=report(postal_code="t3a2e4"), headers={"Idempotency-Key": "key-0005"})
    assert r.status_code == 201
    assert client.get(f"/reports/{r.json()['id']}").json()["fsa"] == "T3A"


def test_unknown_report_404(client):
    assert client.get("/reports/00000000-0000-0000-0000-000000000000").status_code == 404


def test_health_ready_metrics(client):
    assert client.get("/healthz").json() == {"status": "ok"}
    ready = client.get("/readyz")
    assert ready.status_code == 200 and ready.json()["checks"] == {"database": "ok", "queue": "ok"}
    client.post("/reports", json=report(), headers={"Idempotency-Key": "key-0006"})
    text = client.get("/metrics").text
    assert 'outage_reports_total{result="accepted"}' in text
    assert 'outage_http_request_seconds_count{method="POST",route="/reports",status="201"}' in text


def test_readyz_reports_queue_failure(engine):
    class Down(MemoryQueue):
        def ping(self):
            raise ConnectionError("no route")

    r = TestClient(create_app(engine, Down())).get("/readyz")
    assert r.status_code == 503
    assert r.json()["checks"]["queue"] == "error: ConnectionError"


def test_dashboard_recent_reports_and_stats(client, engine):
    page = client.get("/")
    assert page.status_code == 200 and "What’s out" in page.text
    for font in ("marker", "medium", "bold"):
        assert client.get(f"/fonts/{font}.woff2").content[:4] == b"wOF2"
    assert client.get("/fonts/other.woff2").status_code == 422
    assert "textContent" in page.text and "innerHTML" not in page.text  # user text is never parsed as HTML
    ids = [client.post("/reports", json=report(description=f"report {i}"),
                       headers={"Idempotency-Key": f"key-list-{i}"}).json()["id"] for i in range(3)]
    recent = client.get("/reports?limit=2").json()
    assert len(recent) == 2 and {r["id"] for r in recent} <= set(ids)
    assert all(r["status"] == "pending_publish" for r in recent)
    assert client.get("/reports?limit=0").status_code == 422
    assert client.get("/stats").json() == {
        "reports_last_hour": 3, "reports_waiting": 3, "open_incidents": 0, "reports_total": 3,
    }


def test_release_is_reported(engine):
    c = TestClient(create_app(engine, MemoryQueue(), release="v7"))
    r = c.get("/version")
    assert r.json() == {"release": "v7"}
    assert r.headers["X-Release"] == "v7"


def test_fault_rate_fails_real_requests_but_never_probes(engine):
    # A deterministic "random" that always says yes: every eligible request is faulted.
    c = TestClient(create_app(engine, MemoryQueue(), release="bad", fault_rate=0.3, rand=lambda: 0.1))
    assert c.get("/stats").status_code == 503
    assert c.post("/reports", json=report(), headers={"Idempotency-Key": "key-fault1"}).status_code == 503
    for probe in ("/healthz", "/readyz", "/metrics", "/version"):
        assert c.get(probe).status_code == 200, probe


def test_fault_rate_spares_requests_above_the_threshold(engine):
    c = TestClient(create_app(engine, MemoryQueue(), fault_rate=0.3, rand=lambda: 0.9))
    assert c.get("/stats").status_code == 200
