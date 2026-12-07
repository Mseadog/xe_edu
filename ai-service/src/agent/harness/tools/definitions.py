from typing import Annotated

from langchain_core.tools import tool
from langchain.tools import ToolRuntime
from langchain.messages import ToolMessage
from langgraph.types import Command
from pydantic import Field, PositiveInt

from src.agent.harness.rule.skill import SKILL_CATALOG, SkillCode
from src.agent.harness.run.context import AgentRunContext
from src.agent.harness.tools.executor import tool_executor
from src.app.services.admin import search_kb
from src.infrastructure.client import EducationClient, EducationNotFound


PageSize = Annotated[int, Field(ge=1, le=20)]


async def _education_tool(runtime, name, **arguments):
    async def operate():
        try:
            async with EducationClient(runtime.context.access_token) as client:
                data = await getattr(client, name)(**arguments)
        except EducationNotFound:
            return {"success": False, "code": "NOT_FOUND", "message": "记录不存在或无权查看"}
        return {"success": True, "code": "OK", "message": "查询成功", "data": data}

    return await tool_executor.execute_tool(runtime, name, arguments, operate)


@tool
async def search_courses(
    query: Annotated[str, "课程名称或关键词"], runtime: ToolRuntime[AgentRunContext],
    page: PositiveInt = 1, size: PageSize = 10,
) -> str:
    """按关键词查询课程候选；使用候选的 seriesId 查询详情。"""
    return await _education_tool(runtime, "search_courses", query=query, page=page, size=size)


@tool
async def get_course(series_id: PositiveInt, runtime: ToolRuntime[AgentRunContext]) -> str:
    """按课程 seriesId 查询课程详情与在售班次候选。"""
    return await _education_tool(runtime, "get_course", series_id=series_id)


@tool
async def get_cohort(cohort_id: PositiveInt, runtime: ToolRuntime[AgentRunContext]) -> str:
    """按班次 cohortId 查询开班日期、价格、课程模块和排课。"""
    return await _education_tool(runtime, "get_cohort", cohort_id=cohort_id)


@tool
async def list_my_cohorts(
    runtime: ToolRuntime[AgentRunContext], page: PositiveInt = 1, size: PageSize = 10,
) -> str:
    """分页查询当前学员报名的班次，用于确认要查学习进度的班次。"""
    return await _education_tool(runtime, "list_my_cohorts", page=page, size=size)


@tool
async def get_progress(cohort_id: PositiveInt, runtime: ToolRuntime[AgentRunContext]) -> str:
    """按已确认的班次 cohortId 查询当前学员考勤、视频、作业和考试统计；以各组总数为分母。"""
    return await _education_tool(runtime, "get_progress", cohort_id=cohort_id)


@tool
async def list_orders(
    runtime: ToolRuntime[AgentRunContext], page: PositiveInt = 1, size: PageSize = 10,
) -> str:
    """分页查询当前学员的订单候选，返回学员可见订单号 orderNo。"""
    return await _education_tool(runtime, "list_orders", page=page, size=size)


@tool
async def get_order(
    order_no: Annotated[str, "完整的学员可见订单号 ORD...，不是内部数字 ID"],
    runtime: ToolRuntime[AgentRunContext],
) -> str:
    """用完整订单号精确查询当前学员订单的状态、金额、支付和报名信息。"""
    return await _education_tool(runtime, "get_order", order_no=order_no)


@tool
async def load_skill(
    skill_code: Annotated[SkillCode, "用户当前问题最相关的领域码"],
    runtime: ToolRuntime[AgentRunContext],
) -> Command:
    """
    加载与用户问题对应的客服领域技能。
    用户问题属于某个领域，或用户问题切换到另一个领域时调用。
    加载后返回该领域技能的处理指引。
    """
    skill_definition = SKILL_CATALOG.get_skill_definition(skill_code)
    skill_guidance = "\n".join(
        f"{index}. {guidance}"
        for index, guidance in enumerate(skill_definition.guidance, start=1)
    )
    return Command(
        update={
            "skill_code": skill_code,
            "messages": [
                ToolMessage(
                    content=f"已经加载领域技能{skill_code}下的领域码，且该领域下的领域技能规则是{skill_guidance}",
                    tool_call_id=runtime.tool_call_id,
                )
            ],
        }
    )


@tool
async def search_knowledge(
    query: Annotated[str, "需要查询的平台规则、服务政策或帮助说明"],
    runtime: ToolRuntime[AgentRunContext],
) -> str:
    """
    查询平台知识内容。
    用户询问教育平台规则或服务政策时调用。
    该工具不用于查询订单、课程、班次、学习进度等实时业务数据。
    """
    return await tool_executor.execute_tool(
        runtime=runtime,
        tool_name="search_knowledge",
        tool_arguments={"query": query},
        operate=lambda: search_kb(query),
    )
