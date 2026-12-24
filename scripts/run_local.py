"""Run the whole system on one computer: API, relay, two workers and a stand-in for Amazon SQS.

usage: DATABASE_URL=postgresql://... python scripts/run_local.py [--port 8080]

Needs `pip install -e ".[dev]"` and a PostgreSQL server. Set OTEL_EXPORTER_OTLP_ENDPOINT to send
traces to a collector such as Jaeger as well. Ctrl+C stops everything it started.
"""

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request

import boto3


def ready(url: str, seconds: float = 30) -> None:
    deadline = time.monotonic() + seconds
    while True:
        try:
            with urllib.request.urlopen(url, timeout=2):
                return
        except OSError:
            if time.monotonic() > deadline:
                raise SystemExit(f"{url} did not start") from None
            time.sleep(0.2)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--queue-port", type=int, default=5555)
    a = p.parse_args()
    if not os.environ.get("DATABASE_URL"):
        raise SystemExit("Set DATABASE_URL to a PostgreSQL server first")
    endpoint = f"http://127.0.0.1:{a.queue_port}"
    env = {
        **os.environ,
        "AWS_ACCESS_KEY_ID": "test",
        "AWS_SECRET_ACCESS_KEY": "test",
        "AWS_REGION": "ca-central-1",
        "AWS_ENDPOINT_URL": endpoint,
        "QUEUE_BACKEND": "sqs",
        "POLL_WAIT_SECONDS": "1",
    }
    running: list[subprocess.Popen] = []

    def start(*args: str, **extra: str) -> None:
        running.append(subprocess.Popen(args, env={**env, **extra}))

    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        start("moto_server", "-H", "127.0.0.1", "-p", str(a.queue_port))
        ready(f"{endpoint}/moto-api/")
        sqs = boto3.client(
            "sqs", region_name="ca-central-1", endpoint_url=endpoint,
            aws_access_key_id="test", aws_secret_access_key="test",
        )
        dead = sqs.create_queue(QueueName="reports-dlq")["QueueUrl"]
        arn = sqs.get_queue_attributes(QueueUrl=dead, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
        redrive = json.dumps({"deadLetterTargetArn": arn, "maxReceiveCount": 5})
        env["SQS_QUEUE_URL"] = sqs.create_queue(QueueName="reports", Attributes={"RedrivePolicy": redrive})["QueueUrl"]
        outage = (sys.executable, "-m", "outage")
        subprocess.run([*outage, "migrate"], env=env, check=True)
        start(*outage, "api", "--port", str(a.port))
        start(*outage, "relay", METRICS_PORT="9101")
        start(*outage, "worker", METRICS_PORT="9102")
        start(*outage, "worker", METRICS_PORT="9103")
        ready(f"http://127.0.0.1:{a.port}/readyz")
        print(f"\nOpen http://127.0.0.1:{a.port}\n", flush=True)
        while all(process.poll() is None for process in running):
            time.sleep(0.5)
        raise SystemExit("One of the programs stopped; see its output above")
    except KeyboardInterrupt:
        pass
    finally:
        for process in reversed(running):
            process.terminate()
        for process in running:
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill()


if __name__ == "__main__":
    main()
