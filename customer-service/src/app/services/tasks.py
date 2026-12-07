from collections.abc import Callable

import httpx
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.app.models.enums import ConversationMode, TurnStatus
from src.app.models.models import Conversation, ConversationTurn, EducationTask
from src.app.services.education_operations import EducationOperations
from src.app.services.realtime import RealTimeService
from src.common.utils import get_uid, get_utcnow
from src.infrastructure.education import EducationClient


OPEN = ('collecting', 'ready', 'submitting')
KINDS = {'refund': '退款申请', 'ticket': '教育工单'}
FIELDS = {'order_no', 'order_item_id', 'refund_type', 'reason', 'amount', 'ticket_type', 'description', 'refund_request_id'}


def public_task(task: EducationTask, for_agent: bool = False) -> dict:
    data = {'kind': task.kind, 'status': task.status, 'slots': task.slots, 'prompt': task.prompt,
            'candidates': task.candidates, 'card': task.card}
    if not for_agent:
        data.update(id=task.id, operation_id=task.operation_id)
    return data


class TaskService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def _open(self, conversation_id: str) -> list[EducationTask]:
        query = select(EducationTask).where(EducationTask.conversation_id == conversation_id,
                                           EducationTask.status.in_(OPEN)).order_by(EducationTask.updated_at.desc())
        return list((await self.session.scalars(query)).all())

    async def state(self, conversation_id: str, *, for_agent: bool = False) -> dict:
        tasks = await self._open(conversation_id)
        return {'active': next((public_task(t, for_agent) for t in tasks if not t.suspended), None),
                'suspended': [public_task(t, for_agent) for t in tasks if t.suspended]}

    async def handoff_task_status(self, conversation_id: str) -> str | None:
        task = await self.session.scalar(select(EducationTask).where(
            EducationTask.conversation_id == conversation_id
        ).order_by(EducationTask.updated_at.desc(), EducationTask.id.desc()).limit(1))
        if task is None:
            return None

        status = {
            'cancelled': '已取消，未提交',
            'collecting': '收集中，未提交',
            'ready': '待学员确认，未提交',
            'submitting': '提交中，待核对业务回执',
            'completed': '缺少有效业务回执，需核对受理结果',
        }[task.status]
        if task.status == 'completed' and task.receipt:
            number = task.receipt.get('number')
            id_field = 'refundRequestId' if task.kind == 'refund' else 'ticketId'
            record_id = task.receipt.get(id_field)
            if isinstance(number, str) and number.strip() and type(record_id) is int and record_id > 0:
                status = f'已受理，业务编号 {number}'
        return f'{KINDS[task.kind]}：{status}'

    async def has_unfinished_work(self, conversation_id: str) -> bool:
        if await self._open(conversation_id):
            return True
        return bool(await self.session.scalar(select(ConversationTurn.id).where(
            ConversationTurn.conversation_id == conversation_id,
            ConversationTurn.status.in_([TurnStatus.RUNNING, TurnStatus.COLLECTING])).limit(1)))

    async def _owned_locked(self, user_id: str, task_id: str):
        conversation = await self.session.scalar(select(Conversation).join(EducationTask).where(
            EducationTask.id == task_id, Conversation.user_id == user_id).with_for_update(of=Conversation))
        if conversation is None:
            raise HTTPException(404, '找不到本人任务')
        task = await self.session.get(EducationTask, task_id, populate_existing=True)
        return conversation, task

    async def _allow_edit(self, conversation: Conversation):
        if conversation.mode != ConversationMode.AI:
            raise HTTPException(409, '当前会话处于人工服务或已结束')
        turn = await self.session.scalar(select(ConversationTurn.id).where(
            ConversationTurn.conversation_id == conversation.id, ConversationTurn.status.in_(
                [TurnStatus.RUNNING, TurnStatus.COLLECTING])).limit(1))
        if turn:
            raise HTTPException(409, '正在处理上一条消息，请等待回复并刷新办理面板')

    async def _known_refunds(self, user_id: str) -> list[dict]:
        # 已确认的卡和教育回执同事务保存，可以跨会话核对本人历史申请。
        query = select(EducationTask.card, EducationTask.receipt).join(Conversation).where(
            Conversation.user_id == user_id, EducationTask.kind == 'refund',
            EducationTask.status == 'completed')
        return [{'order_item_id': card['order_item_id'], 'refund_request_id': receipt['refundRequestId'],
                 'number': receipt['number']} for card, receipt in await self.session.execute(query)]

    async def _prepare(self, user_id: str, task: EducationTask, updates: dict):
        slots = dict(task.slots)
        # 更换订单或明细时，旧的关联字段不能带到新订单上。
        for key, dependent in [('order_no', ('order_item_id', 'amount', 'refund_request_id')),
                               ('order_item_id', ('amount', 'refund_request_id')),
                               ('ticket_type', ('refund_request_id',))]:
            if key in updates and slots.get(key) != updates[key]:
                for item in dependent:
                    slots.pop(item, None)
        slots.update({k: v for k, v in updates.items() if k in FIELDS and v is not None})
        task.slots = slots
        known_refunds = []
        if task.kind == 'ticket' and slots.get('ticket_type') == 'refund' and slots.get('order_no'):
            known_refunds = await self._known_refunds(user_id)
        try:
            async with httpx.AsyncClient(timeout=8, trust_env=False) as http:
                draft = await EducationOperations(EducationClient(http)).prepare(
                    user_id, task.kind, slots, known_refunds=known_refunds)
        except HTTPException as exc:
            draft = {'card': None, 'candidates': [], 'prompt': str(exc.detail)}
        card = draft['card']
        if not card or card != task.card:
            task.operation_id = get_uid('op') if card else None
        task.card, task.candidates, task.prompt = card, draft['candidates'], draft['prompt']
        task.status = 'ready' if card else 'collecting'
        task.updated_at = get_utcnow()

    @staticmethod
    def _activate(task, others):
        for other in others:
            if not other.suspended and other.id != task.id:
                other.suspended = True
                other.updated_at = get_utcnow()
        task.suspended = False
        task.updated_at = get_utcnow()

    def _finish(self, task, status, tasks):
        task.status = status
        next_task = next((other for other in tasks if other.id != task.id and other.suspended), None)
        if next_task and not task.suspended:
            self._activate(next_task, [t for t in tasks if t.id != task.id])
        task.suspended = False
        return next_task

    async def apply_proposal(self, conversation: Conversation, proposal: dict | None) -> str:
        """由finish_turn在持有会话锁、确认最新轮次后执行。此处只读取教育API。"""
        if not proposal:
            return ''
        tasks = await self._open(conversation.id)
        active = next((t for t in tasks if not t.suspended), None)
        action, kind = proposal['action'], proposal.get('kind')
        if active and active.status == 'submitting':
            return '已提交的操作正在核对回执，请在办理面板核对。'
        if action == 'interrupt':
            return f'可以继续办理{KINDS[active.kind]}。{active.prompt}' if active else ''
        if action == 'cancel':
            if not active or (kind and active.kind != kind):
                return '当前没有对应的待取消任务。'
            restored = self._finish(active, 'cancelled', tasks)
            return '已取消待办任务。' + (f'继续办理{KINDS[restored.kind]}。' if restored else '')
        if action == 'resume':
            selected = next((t for t in tasks if t.suspended and (not kind or t.kind == kind)), active)
            if selected:
                self._activate(selected, tasks)
                return selected.prompt
            return '当前没有待恢复任务。'
        if action != 'update':
            return ''
        kind = kind or (active.kind if active else None)
        if kind not in KINDS:
            return '请选择办理退款申请或教育工单。'
        task = next((t for t in tasks if t.kind == kind), None)
        if task is None:
            task = EducationTask(id=get_uid('task'), conversation_id=conversation.id, kind=kind,
                                 status='collecting', slots={}, candidates=[], prompt='', suspended=False)
            self.session.add(task)
        self._activate(task, tasks)
        await self._prepare(conversation.user_id, task, proposal.get('slots') or {})
        return task.prompt

    async def change(self, user_id, task_id, action, save_reply: Callable, selection=None):
        conversation, task = await self._owned_locked(user_id, task_id)
        await self._allow_edit(conversation)
        if task.status not in ('collecting', 'ready'):
            raise HTTPException(409, '该任务已提交或已结束，请刷新记录')
        tasks = await self._open(conversation.id)
        if any(t.status == 'submitting' for t in tasks):
            raise HTTPException(409, '请先核对已提交操作的回执')
        if action == 'resume' and task.suspended:
            self._activate(task, tasks)
            text = f'继续办理{KINDS[task.kind]}。{task.prompt}'
        elif action == 'cancel' and not task.suspended:
            restored = self._finish(task, 'cancelled', tasks)
            text = '已取消待办任务。' + (f'继续办理{KINDS[restored.kind]}。' if restored else '')
        elif action == 'select' and not task.suspended:
            choice = next((c for c in task.candidates if c['field'] == selection.field and c['value'] == selection.value), None)
            if not choice:
                raise HTTPException(409, '候选已变化，请刷新后选择')
            await self._prepare(user_id, task, {choice['field']: choice['value']})
            text = task.prompt
        else:
            raise HTTPException(409, '任务状态已变化，请刷新后操作')
        save_reply(conversation, {'text': text})
        await self.session.commit()

    async def confirm(self, user_id, task_id, operation_id, save_reply: Callable) -> dict:
        conversation, task = await self._owned_locked(user_id, task_id)
        if task.operation_id != operation_id or not task.card:
            raise HTTPException(409, '确认卡已更新，请核对最新内容')
        if task.status == 'completed':
            return task.receipt
        if task.status == 'ready' and not task.suspended:
            await self._allow_edit(conversation)
            task.status = 'submitting'
            RealTimeService(self.session).add_status(conversation, task.id, 'submitting',
                                                     f'正在提交{KINDS[task.kind]}')
            await self.session.commit()  # 写前持久化操作号。失败时不会调用教育服务。
            conversation, task = await self._owned_locked(user_id, task_id)
        if task.operation_id != operation_id:
            raise HTTPException(409, '确认卡已更新，请刷新后核对')
        if task.status == 'completed':  # 两个请求同时确认时，第二次读取第一笔回执。
            return task.receipt
        if task.status != 'submitting' or task.operation_id != operation_id:
            raise HTTPException(409, '该任务不能提交，请刷新记录')
        try:
            async with httpx.AsyncClient(timeout=8, trust_env=False) as http:
                receipt = await EducationOperations(EducationClient(http)).submit(user_id, task.kind, task.card, operation_id)
        except HTTPException as exc:
            if exc.status_code in (409, 422):
                task.status, task.card, task.operation_id = 'collecting', None, None
                if task.kind == 'ticket' and task.slots.get('ticket_type') == 'refund':
                    task.slots = {k: v for k, v in task.slots.items() if k != 'refund_request_id'}
                    await self._prepare(user_id, task, {})
                    task.prompt = f'{exc.detail}。{task.prompt}'
                else:
                    task.prompt = str(exc.detail)
                save_reply(conversation, {'text': task.prompt})
            else:
                RealTimeService(self.session).clear_status(conversation, task.id)
            await self.session.commit()
            raise
        task.receipt = receipt
        restored = self._finish(task, 'completed', await self._open(conversation.id))
        text = f'{KINDS[task.kind]}已受理，业务编号 {receipt["number"]}。'
        if task.kind == 'ticket':
            text += '请保留工单编号，供客服跟进处理进展。'
        if restored:
            text += f'继续办理{KINDS[restored.kind]}。'
        save_reply(conversation, {'text': text, 'receipt': receipt})
        await self.session.commit()
        return receipt
