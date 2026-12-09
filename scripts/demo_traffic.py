"""Send a realistic stream of outage reports to a running API, for demos and the README recording.

usage: python scripts/demo_traffic.py http://127.0.0.1:8080 [--speed 1.0]

Story: a small outage is already open in T3A; then a larger one starts downtown (T2P) and grows,
and a separate outage begins in T2E. Standard library only.
"""

import argparse
import json
import time
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone

SEED = [  # already reported before the recording starts
    ("T3A 2E4", "Power out in our townhouse complex", 14),
    ("T3A 1B6", "No power, neighbours are out too", 11),
]
STREAM = [  # (postal code, description, seconds to wait before sending)
    ("T2P 1J9", "Whole office tower just went dark", 1.5),
    ("T2P 3C5", "Power out on the whole block", 2.0),
    ("T2E 3N7", "Lights flickered and then went out", 2.0),
    ("T2P 2M5", "Elevators stopped, no power on our floor", 1.5),
    ("T2P 0A1", "Traffic lights out at the intersection", 1.5),
    ("T3A 2E4", "Still no power here", 2.0),
    ("T2E 6W5", "No power since about ten minutes ago", 1.5),
    ("T2P 4K2", "Restaurant lost power mid-service", 1.5),
    ("T2P 2V7", "Apartment building completely dark", 1.5),
    ("T2E 3N7", "Whole street is out", 2.0),
    ("T2P 1J9", "Backup generator running, main power out", 1.5),
]


def post(base: str, postal: str, text: str, minutes_ago: float) -> None:
    body = {
        "account_id": f"ACCT-{uuid.uuid4().hex[:8].upper()}",
        "postal_code": postal,
        "description": text,
        "reported_at": (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat(),
    }
    req = urllib.request.Request(
        base + "/reports",
        data=json.dumps(body).encode(),
        method="POST",
        headers={"Content-Type": "application/json", "Idempotency-Key": f"demo-{uuid.uuid4()}"},
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        assert r.status == 201, r.status


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("base")
    p.add_argument("--speed", type=float, default=1.0, help=">1 is faster")
    p.add_argument("--seed-only", action="store_true")
    p.add_argument("--stream-only", action="store_true")
    a = p.parse_args()
    base = a.base.rstrip("/")
    if not a.stream_only:
        for postal, text, minutes_ago in SEED:
            post(base, postal, text, minutes_ago)
    if a.seed_only:
        return
    for postal, text, wait in STREAM:
        time.sleep(wait / a.speed)
        post(base, postal, text, 0)
    print(f"sent {len(STREAM)} reports")


if __name__ == "__main__":
    main()
