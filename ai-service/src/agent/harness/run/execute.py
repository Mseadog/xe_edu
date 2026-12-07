import time
import logging
from functools import partial
from typing import Any
from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from langchain_core.callbacks import UsageMetadataCallbackHandler
from langchain_core.messages import BaseMessage, SystemMessage

from src.agent.harness.run.context import AgentRunContext, build_message_context
from src.agent.harness.run.progress import post_progress
from src.agent.harness.validator.errors import ValidatedAgentOutputError
from src.agent.harness.validator.jev import check_input
from src.app.models.enums import AgentTraceStatus, ReplyType
from src.app.schemas import AgentRunRequest
from src.app.models.models import AgentTrace
from src.common.settings import get_settings
from src.agent.harness.validator.validator import Validator, build_result

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class AgentExecute:
    """
    Agent执行器（Agent执行的核心大组件）
    """

    def __init__(self, session: AsyncSession, *, agent: Any):
        self.settings = get_settings()
        self._session = session
        self._agent = agent
        self._validator = Validator(session)

    async def start_run(
        self, payload: AgentRunRequest, access_token: str
    ) -> dict[str, Any]:
        audit = {"turn_id": payload.turn_id, "turn_attempt": payload.turn_attempt}
        audit_result = {"audit": audit} if payload.turn_id is not None else {}
        # 1. 实例化AgentTraces对象
        agent_traces = AgentTrace(
            conversation_id=payload.conversation_id,
            status=AgentTraceStatus.RUNNING,  # 初始状态
            model_name=self.settings.llm_model,  # 初始主模型名字
            prompt_version=self.settings.prompt_version,
            result=audit_result or None,
        )

        # 2. 添加到数据库
        self._session.add(agent_traces)

        # 3. 提交事务
        await self._session.commit()

        # 4. 调用Agent
        start_time = time.perf_counter()
        try:
            ai_result: dict[str, Any] = await self._invoke_agent(
                payload, agent_traces, access_token
            )
        except Exception as exc:
            logger.exception(f"AI 智能体执行出错，异常原因：%s", str(exc))
            agent_traces.status = AgentTraceStatus.FAILED
            agent_traces.result = {
                "error_type": type(exc).__name__,
                "text": str(exc) if isinstance(exc, ValidatedAgentOutputError) else "Agent依赖调用失败，请查看本地服务日志",
                **audit_result,
            }
            agent_traces.latency_ms = int((time.perf_counter() - start_time) * 1000)
            await self._session.commit()  # 刷盘
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="AI 智能体调用失败",
            )

        # 5. 修改Agent运行状态
        agent_traces.status = AgentTraceStatus.COMPLETED
        agent_traces.result = {**ai_result, **audit_result}
        agent_traces.latency_ms = int((time.perf_counter() - start_time) * 1000)

        await self._session.commit()

        # 6. 返回智能体的结果
        return ai_result

    async def _invoke_agent(
        self,
        payload: AgentRunRequest,
        agent_traces: AgentTrace,
        access_token: str,
    ) -> dict[str, Any]:
        callback_handler = UsageMetadataCallbackHandler()
        try:
            # Jev 前置检查：识别转人工或愤怒情绪，并预选技能
            # 默认由原Agent结合完整历史选择技能；显式启用Jev时才做前置分流。
            need_handoff, skill_code = False, None
            if self.settings.edu_verifier == 'jev':
                need_handoff, skill_code, _, _ = await check_input(payload.message)
            # 1. 构建运行时上下文
            progress = partial(post_progress, self.settings, payload, access_token)
            context = AgentRunContext(
                access_token=access_token, trace_id=agent_traces.id,
                progress=progress if payload.turn_id is not None else None,
            )
            # 2. 构建消息上下文
            message_context: list[BaseMessage] = build_message_context(payload, skill_code)

            if need_handoff:
                message_context.insert(-1, SystemMessage(content="预检建议考虑人工介入；结合完整对话判断，不得遗漏查询和任务意图。"))
            student_context = message_context
            for attempt in range(self.settings.agent_max_attempts):
                state_result: dict[str, Any] = await self._agent.ainvoke(
                    {"messages": message_context, "skill_code": skill_code},
                    context=context,
                    config={"callbacks": [callback_handler]},
                )
                try:
                    await progress("validating")
                    return await self._validator.validate_agent_output(
                        agent_output=state_result["structured_response"],
                        trace_id=agent_traces.id,
                        messages=student_context,
                        skill_code=state_result.get("skill_code"),
                        task_state=payload.task_state,
                    )
                except ValidatedAgentOutputError as exc:
                    if attempt == self.settings.agent_max_attempts - 1:
                        logger.warning("Agent reply failed validation after all attempts")
                        break
                    await progress("rechecking")
                    skill_code = state_result.get("skill_code")
                    message_context = [
                        *state_result["messages"],
                        SystemMessage(content=f"上一次回复未通过校验：{exc}，请修正后重新回复。"),
                    ]
            return build_result(ReplyType.DECLINE, "暂时无法核实并提供可靠答复，请稍后重试或联系人工客服。")
            # 3. 收集token用量
        finally:
            input_tokens, output_tokens = self._summary_tokens(callback_handler)
            agent_traces.input_tokens = input_tokens
            agent_traces.output_tokens = output_tokens

    def _summary_tokens(
        self, callback_handler: UsageMetadataCallbackHandler
    ) -> tuple[int, int]:
        """
        职责： 获取Agent推理任务时用到所有模型的token用量
        """

        all_model_tokens = list(callback_handler.usage_metadata.values())

        input_tokens = sum(
            model_token.get("input_tokens", 0) for model_token in all_model_tokens
        )
        output_tokens = sum(
            model_token.get("output_tokens", 0) for model_token in all_model_tokens
        )

        return input_tokens, output_tokens
