"""Submit outage reports to a running API and wait until they are grouped into incidents.

usage: python scripts/smoke.py http://127.0.0.1:18080
Standard library only, so it runs on a bare CI runner.
"""

import json
import sys
import time
import uuid
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

BASE = sys.argv[1].rstrip("/")


def call(method, path, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


now = datetime.now(timezone.utc)
run = uuid.uuid4().hex[:8]
codes = ["T2P 1J9", "T2P 3C5", "T2P 2M5", "T3A 2E4", "T2P 0A1"]
ids = []
for i, pc in enumerate(codes):
    status, body = call("POST", "/reports",
                        {"account_id": f"ACCT-{run}-{i}", "postal_code": pc, "description": "No power",
                         "reported_at": (now - timedelta(minutes=10 - i)).isoformat()},
                        {"Idempotency-Key": f"smoke-{run}-{i}"})
    assert status == 201, (status, body)
    ids.append(body["id"])

status, body = call("POST", "/reports",
                    {"account_id": f"ACCT-{run}-0", "postal_code": codes[0], "description": "No power",
                     "reported_at": (now - timedelta(minutes=10)).isoformat()},
                    {"Idempotency-Key": f"smoke-{run}-0"})
assert status == 200 and body == {"id": ids[0], "created": False}, (status, body)
status, _ = call("POST", "/reports", {"account_id": "ACCT-1", "postal_code": "M5V 2T6",
                                      "description": "x" * 5, "reported_at": now.isoformat()},
                 {"Idempotency-Key": f"smoke-{run}-bad"})
assert status == 422, status

deadline = time.time() + 90
while True:
    statuses = [call("GET", f"/reports/{i}")[1]["status"] for i in ids]
    if all(s == "grouped" for s in statuses):
        break
    if time.time() > deadline:
        raise SystemExit(f"reports not grouped in time: {statuses}")
    time.sleep(1)

reports = [call("GET", f"/reports/{i}")[1] for i in ids]
t2p = {r["incident_id"] for r in reports if r["fsa"] == "T2P"}
t3a = {r["incident_id"] for r in reports if r["fsa"] == "T3A"}
# The four T2P reports (within 30 minutes) share one incident; T3A is a separate area.
assert len(t2p) == 1 and len(t3a) == 1 and t2p != t3a, (t2p, t3a)
_, incidents = call("GET", "/incidents")
by_id = {i["id"]: i for i in incidents}
assert by_id[t2p.pop()]["report_count"] >= 4 and by_id[t3a.pop()]["report_count"] >= 1
print(f"smoke OK: {len(ids)} reports grouped into a T2P incident and a T3A incident")
