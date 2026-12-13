import pytest

from outage.config import ConfigError, Settings

BASE = {"DATABASE_URL": "postgresql://x@y/z"}


def test_sqs_requires_queue_url_and_region():
    with pytest.raises(ConfigError, match="SQS_QUEUE_URL"):
        Settings.from_env({**BASE, "QUEUE_BACKEND": "sqs", "AWS_REGION": "ca-central-1"})
    with pytest.raises(ConfigError, match="AWS_REGION"):
        Settings.from_env({**BASE, "QUEUE_BACKEND": "sqs", "SQS_QUEUE_URL": "https://q"})
    s = Settings.from_env({**BASE, "SQS_QUEUE_URL": "https://q", "AWS_REGION": "ca-central-1"})
    assert s.queue_backend == "sqs" and s.aws_endpoint_url is None


def test_servicebus_requires_identity_or_connection_string():
    with pytest.raises(ConfigError, match="SERVICEBUS_NAMESPACE"):
        Settings.from_env({**BASE, "QUEUE_BACKEND": "servicebus", "SERVICEBUS_QUEUE": "reports"})
    s = Settings.from_env(
        {**BASE, "QUEUE_BACKEND": "servicebus", "SERVICEBUS_QUEUE": "reports",
         "SERVICEBUS_NAMESPACE": "sb-outage-dev.servicebus.windows.net"}
    )
    assert s.servicebus_connection_string is None


@pytest.mark.parametrize(
    "extra,msg",
    [
        ({"QUEUE_BACKEND": "rabbit"}, "Unknown QUEUE_BACKEND"),
        ({"QUEUE_BACKEND": "memory", "INCIDENT_WINDOW_MINUTES": "0"}, "INCIDENT_WINDOW"),
        ({"QUEUE_BACKEND": "memory", "POLL_WAIT_SECONDS": "21"}, "POLL_WAIT"),
        ({"QUEUE_BACKEND": "memory", "RELAY_BATCH_SIZE": "501"}, "RELAY_BATCH"),
    ],
)
def test_rejects_bad_values(extra, msg):
    with pytest.raises(ConfigError, match=msg):
        Settings.from_env({**BASE, **extra})


def test_database_url_required():
    with pytest.raises(ConfigError, match="DATABASE_URL"):
        Settings.from_env({"QUEUE_BACKEND": "memory"})


def test_release_and_fault_rate():
    from outage.config import ConfigError, Settings

    base = {"DATABASE_URL": "postgresql://x", "QUEUE_BACKEND": "memory"}
    s = Settings.from_env({**base, "RELEASE": "v2-canary", "FAULT_RATE": "0.25"})
    assert (s.release, s.fault_rate) == ("v2-canary", 0.25)
    assert Settings.from_env(base).fault_rate == 0.0
    import pytest

    with pytest.raises(ConfigError):
        Settings.from_env({**base, "FAULT_RATE": "1.5"})
    with pytest.raises(ConfigError):
        Settings.from_env({**base, "RELEASE": "bad release!"})
