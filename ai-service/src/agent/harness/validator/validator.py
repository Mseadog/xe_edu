from typing import Any

from langchain_core.messages import BaseMessage
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.agent.harness.rule.skill import SKILL_CATALOG, SkillCode
from src.agent.harness.validator.answer import validate_answer
from src.agent.harness.validator.errors import ValidatedAgentOutputError
from src.agent.harness.validator.jev import check_output
from src.agent.llm.output import AgentOutput
from src.app.models.enums import ReplyType
from src.app.models.models import AgentToolCall


class Validator:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def validate_agent_output(self, agent_output: AgentOutput, trace_id: str,
                                    messages: list[BaseMessage], skill_code: str | None = None,
                                    task_state: dict[str, Any] | None = None) -> dict[str, Any]:
        stmt = select(AgentToolCall).where(AgentToolCall.trace_id == trace_id).order_by(AgentToolCall.created_at)
        records = list((await self._session.scalars(stmt)).all())
        evidence = [call for call in records if call.success]
        kind, text = agent_output.reply_type, agent_output.text.strip()
        if not text:
            raise ValidatedAgentOutputError('请提供完整回复')
        proposal = agent_output.task
        # 无回执的纯任务反馈仍交给语义校验，检查是否遗漏查询或捏造事实。
        task_without_evidence = proposal is not None and proposal.action != 'interrupt' and not evidence
        if kind == ReplyType.ANSWERER and skill_code and not task_without_evidence:
            tools = SKILL_CATALOG.get_skill_definition(skill_code).tools
            if not any(call.tool_name in tools for call in evidence):
                raise ValidatedAgentOutputError('业务答复需要当前技能的成功查询。无法取得依据时澄清或说明无法核实。')
            if skill_code == SkillCode.POLICY_SERVICE:
                sources = {hit['source'] for call in evidence if call.tool_name == 'search_knowledge'
                           for hit in call.result['data']}
                if not any(source in text for source in sources):
                    raise ValidatedAgentOutputError('政策答复须引用命中资料的文件名。没有匹配依据时说明无法核实。')
        if kind == ReplyType.REQUEST_HANDOFF and not (agent_output.handoff_summary or '').strip():
            raise ValidatedAgentOutputError('转人工时需要提供学员诉求摘要')
        choices = None
        if agent_output.choice_ids:
            if kind != ReplyType.CLARIFY:
                raise ValidatedAgentOutputError('仅澄清回复支持候选列表')
            choices = _build_clarify_choices(agent_output.choice_ids, evidence)
        validate_answer(text, evidence)
        summary = agent_output.handoff_summary if kind == ReplyType.REQUEST_HANDOFF else None
        task = None if proposal is None else {
            'action': proposal.action, 'kind': proposal.kind,
            'slots': proposal.slots.model_dump(exclude_none=True),
        }
        await check_output(text, records, summary=summary, messages=messages, choices=choices,
                           task=task, task_state=task_state)
        result = build_result(kind, text, handoff_summary=summary, choices=choices)
        if task is not None:
            result['task'] = task
        return result


def _build_clarify_choices(ids: list[str], evidence: list[AgentToolCall]) -> list[dict]:
    # 只选择同次列表查询的候选，顺序与学员实际看到的一致。
    lists = {'search_courses': ('list', 'course', 'seriesId', 'seriesName'),
             'get_course': ('cohorts', 'cohort', 'cohortId', 'cohortName'),
             'list_my_cohorts': ('list', 'cohort', 'cohortId', 'cohortName'),
             'list_orders': ('list', 'order', 'orderNo', 'orderNo')}
    for call in reversed(evidence):
        if call.tool_name not in lists:
            continue
        key, kind, id_field, label = lists[call.tool_name]
        by_id = {str(row[id_field]): row for row in call.result['data'][key]}
        if len(set(ids)) == len(ids) and all(i in by_id for i in ids):
            choices = []
            for candidate_id in ids:
                row = by_id[candidate_id]
                choice = {'object_type': kind, 'object_id': candidate_id, 'label': row[label]}
                if kind == 'cohort':
                    choice['description'] = ' · '.join(filter(None, [f'班次 #{candidate_id}', row.get('campusName'), row.get('startDate')]))
                choices.append(choice)
            return choices
    raise ValidatedAgentOutputError('候选编号必须来自本轮同一次查询，且不得重复')


def build_result(reply_type: ReplyType, text: str, *, handoff_summary: str | None = None,
                 choices: list[dict] | None = None) -> dict[str, Any]:
    return {'reply_type': reply_type, 'text': text, 'summary': handoff_summary, 'choices': choices, 'page_action': None}
