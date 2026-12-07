import logging
from typing import Literal

import httpx
from httpx import AsyncClient

from src.app.schemas import AgentRunRequest
from src.common.settings import Settings


logger = logging.getLogger(__name__)
EDUCATION_TOOLS = frozenset({
    "search_courses", "get_course", "get_cohort", "list_my_cohorts",
    "get_progress", "list_orders", "get_order", "search_knowledge",
})
ProgressStep = Literal["tool_start", "tool_end", "validating", "rechecking"]


async def post_progress(
    settings: Settings, payload: AgentRunRequest, access_token: str,
    step: ProgressStep, tool: str | None = None,
) -> None:
    if payload.turn_id is None:
        return
    data = {
        "conversation_id": payload.conversation_id,
        "turn_id": payload.turn_id,
        "turn_attempt": payload.turn_attempt,
        "step": step,
    }
    if step in ("tool_start", "tool_end"):
        if tool not in EDUCATION_TOOLS:
            return
        data["tool"] = tool
    elif step not in ("validating", "rechecking"):
        return
    try:
        async with AsyncClient(timeout=2.0, trust_env=False) as client:
            response = await client.post(
                settings.customer_service_url.rstrip("/") + "/internal/v1/chat/progress",
                headers={"Authorization": f"Bearer {access_token}",
                         "X-Internal-Service-Token": settings.internal_service_token},
                json=data,
            )
            response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        logger.warning("Progress %s rejected (HTTP %s)", step, exc.response.status_code)
    except (httpx.RequestError, httpx.InvalidURL) as exc:
        logger.warning("Progress %s delivery failed (%s)", step, type(exc).__name__)
