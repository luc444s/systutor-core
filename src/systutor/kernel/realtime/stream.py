from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import asyncpg

from systutor.kernel.realtime.publisher import CHANNEL

HEARTBEAT_SECONDS = 15.0


def _dsn(database_url: str) -> str:
    return database_url.replace("postgresql+psycopg://", "postgresql://", 1)


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


async def event_stream(
    *,
    database_url: str,
    tenant_id: str,
    topic: str | None = None,
) -> AsyncIterator[str]:
    """Tenant-scoped Server-Sent Events backed by PostgreSQL LISTEN/NOTIFY."""
    connection = await asyncpg.connect(_dsn(database_url))
    queue: asyncio.Queue[str] = asyncio.Queue()

    def on_notify(
        _connection: asyncpg.Connection,
        _pid: int,
        _channel: str,
        payload: str,
    ) -> None:
        queue.put_nowait(payload)

    try:
        await connection.add_listener(CHANNEL, on_notify)
        yield _sse("ready", {"tenant_id": tenant_id, "topic": topic})
        while True:
            try:
                payload = await asyncio.wait_for(
                    queue.get(), timeout=HEARTBEAT_SECONDS
                )
            except TimeoutError:
                yield ": keep-alive\n\n"
                continue
            try:
                data = json.loads(payload)
            except ValueError:
                continue
            if not isinstance(data, dict) or data.get("tenant_id") != tenant_id:
                continue
            if topic is not None and data.get("topic") != topic:
                continue
            yield _sse(str(data.get("event") or "message"), data)
    finally:
        await connection.remove_listener(CHANNEL, on_notify)
        await connection.close()
