"""Tests run against a real PostgreSQL server.

CI provides one through DATABASE_URL (a postgres service container). Locally, if DATABASE_URL is
unset and `initdb`/`pg_ctl` are on PATH, a throwaway cluster is started in a temp directory.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import tempfile

import pytest
from sqlalchemy import text

from outage import db


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def database_url():
    url = os.environ.get("DATABASE_URL")
    if url:
        yield url
        return
    if not (shutil.which("initdb") and shutil.which("pg_ctl")):
        pytest.skip("DATABASE_URL not set and PostgreSQL binaries not found")
    tmp = tempfile.mkdtemp(prefix="outage-pg-")
    data = os.path.join(tmp, "data")
    port = _free_port()
    subprocess.run(["initdb", "-D", data, "-U", "postgres", "--auth=trust", "-E", "UTF8"],
                   check=True, capture_output=True)
    subprocess.run(["pg_ctl", "-D", data, "-o", f"-p {port} -k {tmp} -c listen_addresses=127.0.0.1",
                    "-l", os.path.join(tmp, "log"), "-w", "start"], check=True, capture_output=True)
    try:
        yield f"postgresql://postgres@127.0.0.1:{port}/postgres"
    finally:
        subprocess.run(["pg_ctl", "-D", data, "-m", "immediate", "stop"], capture_output=True)
        shutil.rmtree(tmp, ignore_errors=True)


@pytest.fixture(scope="session")
def engine(database_url):
    eng = db.make_engine(database_url)
    db.migrate(eng)
    yield eng
    eng.dispose()


@pytest.fixture(autouse=True)
def clean(request):
    if "engine" not in request.fixturenames:
        yield
        return
    eng = request.getfixturevalue("engine")
    with eng.begin() as conn:
        conn.execute(text("TRUNCATE journey_spans, outbox, reports, incidents RESTART IDENTITY CASCADE"))
    yield
