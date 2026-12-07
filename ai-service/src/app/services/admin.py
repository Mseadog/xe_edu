from io import BytesIO
from typing import Any, TypeGuard

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from pypdf import PdfReader
from watchfiles import awatch

from src.app.models.models import KnowledgeChunk, AgentTrace, AgentToolCall
from src.infrastructure.db import async_session_factory


class AdminService:

    def __init__(self, session: AsyncSession):
        self._session = session

    async def upload_knowledge(self,
                               file_name: str,
                               file_bytes: bytes) -> int:
        """
        职责：上传知识文档pdf,切分chunks，返回分片数。
        """
        # 1. 获取pdf读取器
        pdf_reader = PdfReader(BytesIO(file_bytes))  # BytesIO

        # 2. 提取内容
        content = "\n".join(page.extract_text() for page in pdf_reader.pages)

        # 3. 存储到数据库中
        knowledge_chunk = KnowledgeChunk(file_name=file_name, content=content)
        self._session.add(knowledge_chunk)

        await self._session.commit()

        # 4. 返回固定切片数1
        return 1

    async def list_knowledge(self) -> list[dict[str, Any]]:
        stmt = select(KnowledgeChunk).order_by(KnowledgeChunk.created_at)

        chunks = list((await  self._session.scalars(stmt)).all())

        return [
            {
                "id": chunk.id,
                "file_name": chunk.file_name,
                "content": chunk.content,
                "created_at": chunk.created_at
            }
            for chunk in chunks
        ]

    async def get_metric(self) -> dict[str, Any]:
        """
        职责：统计整体运行状况
        """
        return {
            "agent_runs": await self._scalar(func.count(AgentTrace.id)),
            "average_latency_ms": await self._scalar(func.avg(AgentTrace.latency_ms)),
            "input_tokens": await self._scalar(func.sum(AgentTrace.input_tokens)),
            "output_tokens": await self._scalar(func.sum(AgentTrace.output_tokens))
        }

    async def _scalar(self, expr):
        return await self._session.scalar(select(expr))

    async def get_metric_runs(self) -> list[dict[str, Any]]:
        """
        职责：获取指定的Agent运行轨迹的记录(指定30条)
        Agent运行状态：state: 优先用回复类型，如果没有回复类型，用状态[RUNNING/COMPLETED/FAILED]
        如果Agent在运行中，取Agent标准三态的RUNNING
        如果Agent运行失败，取Agent标准三态FAILED。
        """

        stmt = select(AgentTrace).order_by(AgentTrace.created_at.desc()).limit(30)

        traces = list((await  self._session.scalars(stmt)).all())

        return [
            {
                "id": trace.id,
                "conversation_id": trace.conversation_id,
                "state": ((trace.result or {}).get("reply_type")) or trace.status,
                "model_name": trace.model_name,
                "latency_ms": trace.latency_ms,
                "input_tokens": trace.input_tokens,
                "output_tokens": trace.output_tokens
            }
            for trace in traces
        ]

    async def get_traces_detail(self, trace_id: str) -> dict[str, Any]:
        """
        职责：查询指定Agent运行轨迹的详情
        详情分为来两部分
        run:Agent运行情况(耗时、输入token 输出token、Agent返回结果)
        tool_calls:Agent运行调用工具的情况
        """

        # 1. 根据trace_id查询AgentTrace
        trace = await self._session.get(AgentTrace, trace_id)

        # 2. 根据trace_id查询工具调用列表

        tool_calls = list(
            (await self._session.scalars(select(AgentToolCall).where(AgentToolCall.trace_id == trace_id))).all())

        return {
            "run": {
                "id": trace.id,
                "state": ((trace.result or {}).get("reply_type")) or trace.status,
                "prompt_version": trace.prompt_version,
                "outcome": trace.result,
                "input_tokens": trace.input_tokens,
                "output_tokens": trace.output_tokens
            },
            "tool_calls": [
                {
                    "tool_call_id": tool_call.tool_call_id,
                    "tool_name": tool_call.tool_name,
                    "arguments": tool_call.arguments,
                    "latency_ms": tool_call.latency_ms
                }
                for tool_call in tool_calls
            ]
        }


async def search_kb() -> dict[str, Any]:
    async with  async_session_factory() as session:
        chunk = await session.scalar(select(KnowledgeChunk).order_by(KnowledgeChunk.created_at))

        return {
            "success": True,
            "code": "OK",
            "message": "查询知识内容成功",
            "data": {
                "file_name": chunk.file_name,
                "content": chunk.content
            }
        }
