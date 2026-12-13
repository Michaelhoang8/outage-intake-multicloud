"""Runtime configuration, read from environment variables only.

Secrets (the database URL, a Service Bus connection string) are never baked into the image;
Kubernetes injects them from a Secret that is populated from AWS Secrets Manager or Azure Key Vault.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Settings:
    database_url: str
    queue_backend: str  # "sqs" | "servicebus" | "memory"
    # SQS
    sqs_queue_url: str | None = None
    aws_region: str | None = None
    aws_endpoint_url: str | None = None  # set only for local emulators (moto)
    # Azure Service Bus
    servicebus_namespace: str | None = None  # e.g. sb-outage-dev.servicebus.windows.net
    servicebus_queue: str | None = None
    servicebus_connection_string: str | None = None  # local/dev only; prefer workload identity
    # Behaviour
    incident_window_minutes: int = 30
    relay_batch_size: int = 50
    poll_wait_seconds: int = 10
    # Release management (progressive delivery)
    release: str = "dev"  # shown on /version and as a metric label, set per rollout
    fault_rate: float = 0.0  # demo only: share of API requests that fail with 503

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Settings":
        e = dict(os.environ if env is None else env)
        database_url = e.get("DATABASE_URL")
        if not database_url:
            raise ConfigError("DATABASE_URL is required")
        backend = e.get("QUEUE_BACKEND", "sqs").lower()
        s = cls(
            database_url=database_url,
            queue_backend=backend,
            sqs_queue_url=e.get("SQS_QUEUE_URL"),
            aws_region=e.get("AWS_REGION") or e.get("AWS_DEFAULT_REGION"),
            aws_endpoint_url=e.get("AWS_ENDPOINT_URL") or None,
            servicebus_namespace=e.get("SERVICEBUS_NAMESPACE"),
            servicebus_queue=e.get("SERVICEBUS_QUEUE"),
            servicebus_connection_string=e.get("SERVICEBUS_CONNECTION_STRING") or None,
            incident_window_minutes=int(e.get("INCIDENT_WINDOW_MINUTES", "30")),
            relay_batch_size=int(e.get("RELAY_BATCH_SIZE", "50")),
            poll_wait_seconds=int(e.get("POLL_WAIT_SECONDS", "10")),
            release=e.get("RELEASE", "dev"),
            fault_rate=float(e.get("FAULT_RATE", "0")),
        )
        s.validate()
        return s

    def validate(self) -> None:
        if self.queue_backend == "sqs":
            if not self.sqs_queue_url:
                raise ConfigError("SQS_QUEUE_URL is required when QUEUE_BACKEND=sqs")
            if not self.aws_region:
                raise ConfigError("AWS_REGION is required when QUEUE_BACKEND=sqs")
        elif self.queue_backend == "servicebus":
            if not self.servicebus_queue:
                raise ConfigError("SERVICEBUS_QUEUE is required when QUEUE_BACKEND=servicebus")
            if not (self.servicebus_namespace or self.servicebus_connection_string):
                raise ConfigError(
                    "SERVICEBUS_NAMESPACE (workload identity) or SERVICEBUS_CONNECTION_STRING is required"
                )
        elif self.queue_backend != "memory":
            raise ConfigError(f"Unknown QUEUE_BACKEND {self.queue_backend!r}")
        if not 1 <= self.incident_window_minutes <= 24 * 60:
            raise ConfigError("INCIDENT_WINDOW_MINUTES must be between 1 and 1440")
        if not 1 <= self.relay_batch_size <= 500:
            raise ConfigError("RELAY_BATCH_SIZE must be between 1 and 500")
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", self.release):
            raise ConfigError("RELEASE must be 1-40 letters, digits, dots, dashes or underscores")
        if not 0.0 <= self.fault_rate <= 1.0:
            raise ConfigError("FAULT_RATE must be between 0 and 1")
        if not 0 <= self.poll_wait_seconds <= 20:
            raise ConfigError("POLL_WAIT_SECONDS must be between 0 and 20 (SQS long-poll limit)")
