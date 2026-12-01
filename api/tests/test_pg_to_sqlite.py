"""The one-off Postgres -> SQLite copy: connection retry (k8s NetworkPolicy warm-up)."""

import socket
import sys
import types

import pytest

from scripts import pg_to_sqlite


@pytest.fixture
def fake_asyncpg(monkeypatch):
    calls = []
    failures = [ConnectionRefusedError(111, "refused"), socket.gaierror(-3, "no DNS yet")]

    async def connect(url):
        calls.append(url)
        if failures:
            raise failures.pop(0)
        return "connection"

    monkeypatch.setitem(sys.modules, "asyncpg", types.SimpleNamespace(connect=connect))
    return calls


async def test_retries_until_the_network_allows_it(fake_asyncpg):
    conn = await pg_to_sqlite.connect_with_retry("postgresql://x", delay=0)
    assert conn == "connection" and len(fake_asyncpg) == 3


async def test_gives_up_eventually(fake_asyncpg):
    with pytest.raises(OSError):
        await pg_to_sqlite.connect_with_retry("postgresql://x", attempts=2, delay=0)
