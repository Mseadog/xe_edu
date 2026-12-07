import json
import logging

import time
from typing import Callable, Any, Awaitable

from langgraph.prebuilt import ToolRuntime
from pydantic import BaseModel

from src.agent.harness.run.context import AgentRunContext
from src.app.models.models import AgentToolCall
from src.infrastructure.db import async_session_factory


logger = logging.getLogger(__name__)


class ToolResult(BaseModel):
    """
    职责：定义统一的结果对象
    """

    success: bool  # False   True
    code: str  # ok  各种业务对应的失败码
    message: str  # 业务成功消息提示    业务失败的消息提示
    data: Any | None = None  # dict[str,Any]    list[dict[str,Any]]


class ToolExecutor:

    async def execute_tool(
        self,
        runtime: ToolRuntime[AgentRunContext],
        tool_name: str,
        tool_arguments: dict[str, Any],
        operate: Callable[[], Awaitable[dict[str, Any]]],
    ):
        """
        职责：真正调用业务服务各个接口，发起请求，获取数据
        1. 调用业务服务接口
        2. 统一数据格式ToolResult
        3. 保存工具调用结果到agent_tool_calls表中
        4. 返回数据
        """

        progress = runtime.context.progress
        if progress is not None:
            await progress("tool_start", tool_name)
        start_time = time.perf_counter()
        try:
            # 1. 调用业务服务接口
            result: dict[str, Any] = await operate()
            # 2. 转换数据模型
            tool_result = ToolResult.model_validate(result)
        except Exception as exc:
            logger.warning("工具 %s 调用失败 (%s)", tool_name, type(exc).__name__)
            tool_result = ToolResult(
                success=False,
                code="TOOL_CALL_FAILED",
                message="工具调用失败，暂时无法获取可信数据",
            )

        finally:
            if progress is not None:
                await progress("tool_end", tool_name)

        # 3. 存储agent_tool_calls表
        await self._save_tool_result(
            runtime.context.trace_id,
            runtime.tool_call_id, # type: ignore
            tool_name,
            tool_arguments,
            tool_result,
            start_time,
        )

        return json.dumps(tool_result.model_dump(), ensure_ascii=False)

    async def _save_tool_result(
        self,
        trace_id: str,
        tool_call_id: str,
        tool_name: str,
        tool_arguments: dict[str, Any],
        tool_result: ToolResult,
        start_time: float,
    ):
        """
        职责：保存工具调用的结果到agent_tool_calls表
        1. 未来监控平台检测
        2. 作为校验的实时依据（明天一直在用的）
        """

        async with async_session_factory() as session:
            agent_tool_call = AgentToolCall(
                trace_id=trace_id,
                tool_call_id=tool_call_id,
                tool_name=tool_name,
                arguments=tool_arguments,
                result=tool_result.model_dump(),
                success=tool_result.success,
                latency_ms=int((time.perf_counter() - start_time) * 1000),
            )

            session.add(agent_tool_call)

            await session.commit()


tool_executor = ToolExecutor()
