from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

CHANNEL = "systutor_events"


def publish(
    db: Session,
    *,
    tenant_id: str,
    topic: str,
    event: str,
    payload: dict[str, Any] | None = None,
) -> None:
    """Queue a tenant-scoped event with PostgreSQL NOTIFY.

    The notification is delivered when the caller commits the surrounding
    transaction, so subscribers never observe data that was rolled back.
    """
    envelope = {
        "tenant_id": tenant_id,
        "topic": topic,
        "event": event,
        "payload": payload or {},
    }
    db.execute(
        text("SELECT pg_notify(:channel, :payload)"),
        {
            "channel": CHANNEL,
            "payload": json.dumps(envelope, separators=(",", ":")),
        },
    )
