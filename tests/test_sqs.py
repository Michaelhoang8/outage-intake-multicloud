"""The same pipeline against the real boto3 SQS client, served by a local moto server.

Includes the dead-letter path: a poison message moves to the DLQ after maxReceiveCount receives,
matching the redrive policy that infra/aws configures.
"""

import json
from datetime import datetime, timedelta, timezone

import boto3
import pytest
from moto.server import ThreadedMotoServer

from outage import db, relay, worker
from outage.queues import SqsQueue

REGION = "ca-central-1"


@pytest.fixture(scope="module")
def moto_endpoint():
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=0)
    server.start()
    host, port = server.get_host_and_port()
    yield f"http://{host}:{port}"
    server.stop()


@pytest.fixture
def queues(moto_endpoint, monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    sqs = boto3.client("sqs", region_name=REGION, endpoint_url=moto_endpoint)
    suffix = datetime.now().strftime("%H%M%S%f")
    dlq_url = sqs.create_queue(QueueName=f"reports-dlq-{suffix}")["QueueUrl"]
    dlq_arn = sqs.get_queue_attributes(QueueUrl=dlq_url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    url = sqs.create_queue(
        QueueName=f"reports-{suffix}",
        Attributes={
            "VisibilityTimeout": "30",
            "RedrivePolicy": json.dumps({"deadLetterTargetArn": dlq_arn, "maxReceiveCount": "3"}),
        },
    )["QueueUrl"]
    yield SqsQueue(url, REGION, moto_endpoint), sqs, dlq_url


def test_end_to_end_over_sqs(engine, queues):
    q, _, _ = queues
    t0 = datetime.now(timezone.utc) - timedelta(minutes=10)
    for i in range(3):
        db.create_report(engine, db.NewReport(f"key-{i}", "ACCT-9", "T2P", "dark", t0 + timedelta(minutes=i)))
    assert relay.publish_batch(engine, q, 10) == (3, 0)
    seen = []
    for _ in range(5):
        for m in q.receive(10, 0):
            seen.append(worker.handle(engine, q, m, timedelta(minutes=30)))
        if len(seen) == 3:
            break
    assert sorted(seen) == ["grouped", "grouped", "opened"]
    assert q.receive(10, 0) == []  # all acknowledged (deleted)
    [inc] = db.list_incidents(engine)
    assert inc["report_count"] == 3
    q.ping()


def test_poison_message_reaches_dead_letter_queue(engine, queues):
    q, sqs, dlq_url = queues
    q.send({"garbage": True}, "poison-1")
    for _ in range(4):
        for m in q.receive(10, 0):
            assert worker.handle(engine, q, m, timedelta(minutes=30)) == "invalid"
    # After 3 receives the 4th receive attempt moves it to the DLQ.
    assert q.receive(10, 0) == []
    moved = sqs.receive_message(QueueUrl=dlq_url, MaxNumberOfMessages=10).get("Messages", [])
    assert len(moved) == 1 and json.loads(moved[0]["Body"]) == {"garbage": True}
