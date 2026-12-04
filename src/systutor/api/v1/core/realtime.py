from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse

from systutor.api.deps import get_settings_dep
from systutor.core.config import Settings
from systutor.kernel.auth.dependencies import get_current_tenant_context
from systutor.kernel.realtime.stream import event_stream

router = APIRouter(prefix="/core/realtime", tags=["core"])

STREAM_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


@router.get("/events")
async def stream_events(
    topic: str | None = Query(default=None, max_length=120),
    tenant=Depends(get_current_tenant_context),
    settings: Settings = Depends(get_settings_dep),
) -> StreamingResponse:
    return StreamingResponse(
        event_stream(
            database_url=settings.database_url,
            tenant_id=tenant.current_tenant_id,
            topic=topic,
        ),
        media_type="text/event-stream",
        headers=STREAM_HEADERS,
    )
