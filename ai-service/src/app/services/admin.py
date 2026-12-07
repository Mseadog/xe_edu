import re
from io import BytesIO
from typing import Any, TypeGuard

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from pypdf import PdfReader
from watchfiles import awatch

from src.app.models.models import KnowledgeChunk, AgentTrace, AgentToolCall
from src.infrastructure.db import async_session_factory


def _turn_audit(result: dict | None) -> dict:
    audit = (result or {}).get("audit", {})
    return {"turn_id": audit.get("turn_id"), "turn_attempt": audit.get("turn_attempt")}


_PROGRESS_EVIDENCE = {
    "attendance": ("totalSessions", "presentCount", "absentCount"),
    "video": ("totalVideos", "playedVideos", "completedVideos", "watchedSeconds"),
    "homework": ("totalHomeworks", "submittedCount", "correctedCount", "expiredUnsubmittedCount"),
    "exam": ("totalExams", "submittedCount", "absentCount", "averageScore"),
}


def _numeric_facts(data: dict, fields: tuple[str, ...]) -> dict:
    return {key: data[key] for key in fields if type(data.get(key)) in (int, float)}


def _tool_evidence(call: AgentToolCall) -> dict:
    data = (call.result or {}).get("data")
    if call.success is not True or not isinstance(data, dict):
        return {}
    if call.tool_name == "get_order":
        evidence = _numeric_facts(data, ("paidAmount",))
        order_no = data.get("orderNo")
        if isinstance(order_no, str) and re.fullmatch(r"ORD[A-Za-z0-9-]{1,77}", order_no):
            evidence["orderNo"] = order_no
        # Some business APIs serialize decimal amounts as strings.
        paid = data.get("paidAmount")
        if isinstance(paid, str) and re.fullmatch(r"[0-9]{1,16}(?:\.[0-9]{1,4})?", paid):
            evidence["paidAmount"] = paid
        return evidence
    if call.tool_name == "get_progress":
        evidence = _numeric_facts(data, ("cohortId",))
        for group, fields in _PROGRESS_EVIDENCE.items():
            stats = data.get(group)
            if isinstance(stats, dict) and (facts := _numeric_facts(stats, fields)):
                evidence[group] = facts
        return evidence
    return {}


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
                **_turn_audit(trace.result),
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

        result = trace.result or {}
        return {
            "run": {
                "id": trace.id,
                "state": ((trace.result or {}).get("reply_type")) or trace.status,
                "prompt_version": trace.prompt_version,
                "conversation_id": trace.conversation_id,
                **_turn_audit(trace.result),
                "outcome": {key: result[key] for key in ("reply_type", "error_type") if key in result},
                "input_tokens": trace.input_tokens,
                "output_tokens": trace.output_tokens
            },
            "tool_calls": [
                {
                    "tool_call_id": tool_call.tool_call_id,
                    "tool_name": tool_call.tool_name,
                    "arguments": tool_call.arguments,
                    "latency_ms": tool_call.latency_ms,
                    "success": tool_call.success,
                    "code": (tool_call.result or {}).get("code"),
                    "evidence": _tool_evidence(tool_call),
                }
                for tool_call in tool_calls
            ]
        }


async def search_kb(query: str) -> dict[str, Any]:

    # Remove common question framing before comparing Chinese character bigrams.
    query = re.sub(
        r"请问|您好|你好|我想知道|我想了解|我想问|能不能|是不是|有没有|"
        r"是否|可以|如何|怎么|怎样|什么时候|什么|多少|哪些|哪里|需要|吗|呢",
        " ", query.casefold(),
    )
    chinese_terms = set(re.findall(r"[\u3400-\u9fff]{2,}", query))
    latin_terms = set(re.findall(r"[a-z0-9]+", query))
    terms = chinese_terms | latin_terms
    keywords = latin_terms | {
        term[i:i + 2] for term in chinese_terms for i in range(len(term) - 1)
    }
    matches: dict[str, tuple[tuple[int, int], str]] = {}
    if keywords:
        async with async_session_factory() as session:
            chunks = (await session.scalars(
                select(KnowledgeChunk).order_by(KnowledgeChunk.created_at, KnowledgeChunk.id)
            )).all()

        for chunk in chunks:
            for paragraph in re.findall(r"[^\n。！？；]+[。！？；]?", chunk.content):
                paragraph = paragraph.strip()
                for start in range(0, len(paragraph), 120):
                    excerpt = paragraph[start:start + 240]
                    normalized = excerpt.casefold()
                    hits = sum(keyword in normalized for keyword in keywords)
                    exact = sum(term in normalized for term in terms)
                    # A lone shared bigram in a longer question is weak evidence.
                    if hits >= 2 or (hits == 1 and exact):
                        score = (hits, exact)
                        if chunk.file_name not in matches or score > matches[chunk.file_name][0]:
                            matches[chunk.file_name] = (score, excerpt)
                    if start + 240 >= len(paragraph):
                        break

    ranked = sorted(matches.items(), key=lambda item: item[1][0], reverse=True)[:3]
    return {
        "success": True,
        "code": "OK",
        "message": "查询知识内容成功" if ranked else "未找到匹配的已上传资料",
        "data": [{"source": source, "content": excerpt} for source, (_, excerpt) in ranked],
    }
