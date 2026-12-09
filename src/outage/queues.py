"""One small queue interface with two cloud implementations.

The API never talks to a queue directly: the relay publishes outbox rows, and the worker consumes.
Both use this interface, so the same containers run against Amazon SQS or Azure Service Bus.
Delivery is at-least-once on both clouds; the worker is idempotent per report.
"""

from __future__ import annotations

import json
import threading
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Protocol

from .config import Settings


@dataclass
class Message:
    message_id: str
    body: dict[str, Any]
    delivery_count: int
    handle: Any = field(repr=False, default=None)  # SQS receipt handle or Service Bus message


class QueueClient(Protocol):
    def send(self, body: dict[str, Any], message_id: str) -> None: ...
    def receive(self, max_messages: int, wait_seconds: int) -> list[Message]: ...
    def ack(self, message: Message) -> None: ...
    def release(self, message: Message) -> None: ...
    def ping(self) -> None: ...
    def close(self) -> None: ...


class MemoryQueue:
    """In-process queue for unit tests. Mirrors visibility semantics closely enough for the worker."""

    def __init__(self) -> None:
        self._ready: deque[tuple[str, str, int]] = deque()
        self._inflight: dict[str, tuple[str, str, int]] = {}
        self._lock = threading.Lock()
        self._n = 0

    def send(self, body: dict[str, Any], message_id: str) -> None:
        with self._lock:
            self._ready.append((message_id, json.dumps(body), 0))

    def receive(self, max_messages: int, wait_seconds: int) -> list[Message]:
        out: list[Message] = []
        with self._lock:
            while self._ready and len(out) < max_messages:
                mid, raw, count = self._ready.popleft()
                self._n += 1
                handle = f"h{self._n}"
                self._inflight[handle] = (mid, raw, count + 1)
                out.append(Message(mid, json.loads(raw), count + 1, handle))
        return out

    def ack(self, message: Message) -> None:
        with self._lock:
            self._inflight.pop(message.handle, None)

    def release(self, message: Message) -> None:
        with self._lock:
            item = self._inflight.pop(message.handle, None)
            if item:
                self._ready.append(item)

    def ping(self) -> None:
        return None

    def close(self) -> None:
        return None

    def depth(self) -> int:
        with self._lock:
            return len(self._ready) + len(self._inflight)


class SqsQueue:
    def __init__(self, queue_url: str, region: str, endpoint_url: str | None = None) -> None:
        import boto3

        self._url = queue_url
        self._sqs = boto3.client("sqs", region_name=region, endpoint_url=endpoint_url)

    def send(self, body: dict[str, Any], message_id: str) -> None:
        self._sqs.send_message(
            QueueUrl=self._url,
            MessageBody=json.dumps(body, separators=(",", ":")),
            MessageAttributes={"report_id": {"DataType": "String", "StringValue": message_id}},
        )

    def receive(self, max_messages: int, wait_seconds: int) -> list[Message]:
        resp = self._sqs.receive_message(
            QueueUrl=self._url,
            MaxNumberOfMessages=max(1, min(max_messages, 10)),
            WaitTimeSeconds=wait_seconds,
            MessageAttributeNames=["All"],
            MessageSystemAttributeNames=["ApproximateReceiveCount"],
        )
        out = []
        for m in resp.get("Messages", []):
            attrs = m.get("MessageAttributes", {})
            mid = attrs.get("report_id", {}).get("StringValue", m["MessageId"])
            count = int(m.get("Attributes", {}).get("ApproximateReceiveCount", "1"))
            out.append(Message(mid, json.loads(m["Body"]), count, m["ReceiptHandle"]))
        return out

    def ack(self, message: Message) -> None:
        self._sqs.delete_message(QueueUrl=self._url, ReceiptHandle=message.handle)

    def release(self, message: Message) -> None:
        # Make the message visible again now instead of waiting for the visibility timeout.
        self._sqs.change_message_visibility(
            QueueUrl=self._url, ReceiptHandle=message.handle, VisibilityTimeout=0
        )

    def ping(self) -> None:
        self._sqs.get_queue_attributes(QueueUrl=self._url, AttributeNames=["QueueArn"])

    def close(self) -> None:
        self._sqs.close()


class ServiceBusQueue:
    """Azure Service Bus queue.

    Uses workload identity (DefaultAzureCredential) when SERVICEBUS_NAMESPACE is set,
    or a connection string for local development. Not exercised against a live namespace
    in this repository's tests; see docs/VERIFICATION.md.
    """

    def __init__(self, queue: str, namespace: str | None, connection_string: str | None) -> None:
        from azure.servicebus import ServiceBusClient

        if connection_string:
            self._client = ServiceBusClient.from_connection_string(connection_string)
        else:
            from azure.identity import DefaultAzureCredential

            self._client = ServiceBusClient(namespace, DefaultAzureCredential())
        self._queue = queue
        self._sender = None
        self._receiver = None

    def _get_sender(self):
        if self._sender is None:
            self._sender = self._client.get_queue_sender(self._queue)
        return self._sender

    def _get_receiver(self):
        if self._receiver is None:
            self._receiver = self._client.get_queue_receiver(self._queue)
        return self._receiver

    def send(self, body: dict[str, Any], message_id: str) -> None:
        from azure.servicebus import ServiceBusMessage

        msg = ServiceBusMessage(
            json.dumps(body, separators=(",", ":")),
            message_id=message_id,
            content_type="application/json",
        )
        self._get_sender().send_messages(msg)

    def receive(self, max_messages: int, wait_seconds: int) -> list[Message]:
        msgs = self._get_receiver().receive_messages(
            max_message_count=max_messages, max_wait_time=max(1, wait_seconds)
        )
        return [
            Message(m.message_id, json.loads(str(m)), int(m.delivery_count or 0) + 1, m)
            for m in msgs
        ]

    def ack(self, message: Message) -> None:
        self._get_receiver().complete_message(message.handle)

    def release(self, message: Message) -> None:
        self._get_receiver().abandon_message(message.handle)

    def ping(self) -> None:
        self._get_receiver().peek_messages(max_message_count=1)

    def close(self) -> None:
        for c in (self._sender, self._receiver, self._client):
            if c is not None:
                c.close()


def build_queue(settings: Settings) -> QueueClient:
    if settings.queue_backend == "sqs":
        return SqsQueue(settings.sqs_queue_url, settings.aws_region, settings.aws_endpoint_url)
    if settings.queue_backend == "servicebus":
        return ServiceBusQueue(
            settings.servicebus_queue,
            settings.servicebus_namespace,
            settings.servicebus_connection_string,
        )
    return MemoryQueue()
