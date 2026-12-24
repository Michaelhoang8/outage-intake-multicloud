"""Entry point: python -m outage {api|relay|worker|migrate}."""

from __future__ import annotations

import argparse
import logging
import os
import signal
import threading
from datetime import timedelta

from prometheus_client import start_http_server

from . import db, relay, tracing, worker
from .config import Settings
from .queues import build_queue


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="outage")
    p.add_argument("command", choices=["api", "relay", "worker", "migrate"])
    p.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8080")))
    p.add_argument("--metrics-port", type=int, default=int(os.environ.get("METRICS_PORT", "9100")))
    args = p.parse_args(argv)

    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format='{"time":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","msg":"%(message)s","trace_id":"%(trace_id)s"}',
    )
    for handler in logging.getLogger().handlers:
        handler.addFilter(tracing.TraceIdFilter())
    settings = Settings.from_env()
    engine = db.make_engine(settings.database_url)

    if args.command == "migrate":
        db.migrate(engine)
        logging.getLogger("outage").info("schema applied")
        return

    provider = tracing.setup(args.command, engine, settings.release)

    if args.command == "api":
        # The API only needs the database: it publishes through the outbox, so its pod identity
        # gets no queue permissions at all (least privilege). /readyz therefore checks the DB only.
        import uvicorn

        from .api import create_app

        app = create_app(engine, None, release=settings.release, fault_rate=settings.fault_rate)
        uvicorn.run(app, host="0.0.0.0", port=args.port, log_level="info")
        provider.shutdown()
        return

    queue = build_queue(settings)
    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())
    start_http_server(args.metrics_port)
    try:
        if args.command == "relay":
            relay.run(engine, queue, settings.relay_batch_size, stop=stopping.is_set)
        else:
            worker.run(
                engine,
                queue,
                timedelta(minutes=settings.incident_window_minutes),
                settings.poll_wait_seconds,
                stop=stopping.is_set,
            )
    finally:
        queue.close()
        provider.shutdown()


if __name__ == "__main__":
    main()
