"""Send one report through a running system and prove a separate tracing backend saw all of it.

usage: python scripts/check_trace.py http://127.0.0.1:8080 http://127.0.0.1:16686
"""

import json
import sys
import time
import urllib.request
import uuid
from datetime import datetime, timezone

EXPECTED = {
    ("outage-api", "Receive report"),
    ("outage-api", "Save report"),
    ("outage-relay", "Waiting to be sent"),
    ("outage-relay", "Send to queue"),
    ("outage-worker", "Waiting in the queue"),
    ("outage-worker", "Match to an outage"),
}


def get(url: str):
    with urllib.request.urlopen(url, timeout=10) as r:
        return json.load(r)


def main() -> None:
    api, jaeger = (a.rstrip("/") for a in sys.argv[1:3])
    trace_id = uuid.uuid4().hex
    request = urllib.request.Request(
        f"{api}/reports",
        method="POST",
        data=json.dumps(
            {
                "account_id": "ACCT-TRACE",
                "postal_code": "T2P 1J9",
                "description": "Trace check",
                "reported_at": datetime.now(timezone.utc).isoformat(),
            }
        ).encode(),
        headers={
            "Content-Type": "application/json",
            "Idempotency-Key": f"trace-{trace_id}",
            "traceparent": f"00-{trace_id}-00f067aa0ba902b7-01",
        },
    )
    with urllib.request.urlopen(request, timeout=10) as r:
        report = json.load(r)["id"]
    found: set[tuple[str, str]] = set()
    for _ in range(60):
        try:
            (trace,) = get(f"{jaeger}/api/traces/{trace_id}")["data"]
            found = {(trace["processes"][s["processID"]]["serviceName"], s["operationName"]) for s in trace["spans"]}
        except (OSError, ValueError):
            pass
        if found >= EXPECTED:
            break
        time.sleep(1)
    else:
        raise SystemExit(f"Jaeger is missing {sorted(EXPECTED - found)}")
    own = {(f"outage-{s['service']}", s["name"]) for s in get(f"{api}/reports/{report}/journey")}
    if own != EXPECTED:
        raise SystemExit(f"The dashboard and Jaeger disagree: {sorted(own ^ EXPECTED)}")
    print(f"One trace, {len(found)} steps, {len({s for s, _ in found})} programs: {trace_id}")


if __name__ == "__main__":
    main()
