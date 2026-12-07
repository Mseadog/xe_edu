import asyncio
import json
from time import monotonic, time

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from fastapi import HTTPException
from src.app.models.enums import ConversationMode, MessageRole, TurnStatus
from src.app.schemas import AgentProgress, TOOL_LABELS

from src.app.models.models import Message, Conversation, ConversationTurn, RealtimeEvent
from src.common.utils import get_utcnow


class RealTimeService:

    def __init__(self, session: AsyncSession):
        self._session = session

    def add_events(self, message: Message, conversation: Conversation, *, notify_user: bool = False,
                   notify_staff: bool = False, turn_id: str | None = None):
        data = {'event_type': 'message', 'conversation_id': conversation.id, 'message_id': message.message_id,
                'type': message.message_type, 'conversation_mode': conversation.mode,
                'role': message.role, 'content': message.content}
        if turn_id:
            data['turn_id'] = turn_id
        if notify_user:
            self._session.add(RealtimeEvent(target=conversation.user_id, data=data))
        if notify_staff:
            self._session.add(RealtimeEvent(target='staff', data=data))

    def add_status(self, conv: Conversation, turn_id: str, step: str, label: str, tool: str | None = None):
        data = {'event_type': 'progress', 'conversation_id': conv.id, 'turn_id': turn_id,
                'step': step, 'label': label}
        if tool is not None:
            data['tool'] = tool
        self._session.add(RealtimeEvent(target=conv.user_id, data=data, published_at=get_utcnow()))

    def conversation_closed(self, conv: Conversation):
        self._session.add(RealtimeEvent(target=conv.user_id, published_at=get_utcnow(), data={
            'event_type': 'conversation_closed', 'conversation_id': conv.id}))

    async def require_owner(self, user_id: str, conversation_id: str):
        owned = await self._session.scalar(select(Conversation.id).where(
            Conversation.id == conversation_id, Conversation.user_id == user_id))
        if not owned:
            raise HTTPException(404, '没有此会话')

    def clear_status(self, conv: Conversation, turn_id: str):
        self._session.add(RealtimeEvent(target=conv.user_id, published_at=get_utcnow(), data={
            'event_type': 'progress_clear', 'conversation_id': conv.id, 'turn_id': turn_id}))

    async def agent_progress(self, user_id: str, progress: AgentProgress):
        # All producers serialize on the same conversation, so event IDs follow commit order within its stream.
        conv = await self._session.scalar(select(Conversation).where(
            Conversation.id == progress.conversation_id, Conversation.user_id == user_id).with_for_update())
        if conv is None:
            raise HTTPException(404, '没有此会话')
        turn = await self._session.get(ConversationTurn, progress.turn_id)
        if (conv.mode != ConversationMode.AI or not turn or turn.conversation_id != conv.id
                or turn.status != TurnStatus.RUNNING or turn.attempts != progress.turn_attempt):
            return
        latest = await self._session.scalar(select(func.max(Message.id)).where(
            Message.conversation_id == conv.id, Message.role == MessageRole.USER))
        if latest != turn.snapshot_message_id:
            return
        if progress.tool:
            label = ('正在' if progress.step == 'tool_start' else '已结束') + TOOL_LABELS[progress.tool]
        else:
            label = '正在校验答复' if progress.step == 'validating' else '正在重新核对'
        self.add_status(conv, turn.id, progress.step, label, progress.tool)
        await self._session.commit()

    def _events(self, user_id: str, conversation_id: str):
        return select(RealtimeEvent).where(RealtimeEvent.target == user_id,
            RealtimeEvent.data['conversation_id'].astext == conversation_id)

    async def snapshot(self, user_id: str, conversation_id: str):
        last = await self._session.scalar(self._events(user_id, conversation_id).order_by(RealtimeEvent.id.desc()).limit(1))
        progress = None
        if last and last.data['event_type'] == 'progress':
            progress = {k: v for k, v in last.data.items() if k != 'event_type'}
        return (last.id if last else 0), progress

    async def after(self, user_id: str, conversation_id: str, cursor: int):
        query = self._events(user_id, conversation_id).where(RealtimeEvent.id > cursor).order_by(RealtimeEvent.id).limit(100)
        return (await self._session.scalars(query)).all()

    async def get_unpublish_event(self):
        """
        职责：领取待发布的事件
        :return:
        """
        stmt = select(RealtimeEvent).where(RealtimeEvent.published_at.is_(None)).order_by(RealtimeEvent.id)
        return await self._session.scalar(stmt)

    async def mark_published(self, event: RealtimeEvent):

        # 修改
        event.published_at = get_utcnow()
        # 刷盘
        await  self._session.commit()


async def conversation_stream(sessions, user_id: str, conversation_id: str, cursor: int, expires: int):
    """Open a short read transaction per batch. The connection returns to the pool between polls."""

    yield ': connected\n\n'
    heartbeat = monotonic()
    while time() < expires:
        async with sessions() as session:
            batch = await RealTimeService(session).after(user_id, conversation_id, cursor)
        for row in batch:
            if time() >= expires:
                return
            cursor = row.id
            payload = dict(row.data)
            event = payload.pop('event_type')
            yield f'id: {cursor}\nevent: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n'
            if event == 'conversation_closed':
                return
        if len(batch) < 100:
            if not batch and monotonic() - heartbeat >= 15:
                yield ': keep-alive\n\n'
                heartbeat = monotonic()
            await asyncio.sleep(0.25)
