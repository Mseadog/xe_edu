"""Stage 3 integration on PostgreSQL session-local tables. No public rows or education writes."""
from datetime import timedelta
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI, HTTPException
import httpx
import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.schema import CreateIndex, CreateTable

from src.app.models.enums import TurnStatus
from src.app.models.models import Base, Conversation, ConversationTurn, EducationTask, RealtimeEvent
from src.app.routers.chat import router
from src.app.schemas import ChatMessageRequest
from src.app.services.auth import encode_access_token
from src.app.services.chat import ChatService
from src.app.services.education_operations import EducationOperations
from src.app.worker.ai import AIWorker
from src.common.event_loop import run_async
from src.common.settings import get_settings
from src.common.utils import get_uid, get_utcnow
from src.infrastructure.db import get_async_session


def temporary_tables(conn):
    # pg_temp-only search path and TEMP declarations isolate also the serial sequences and indexes.
    conn.exec_driver_sql('SET search_path TO pg_temp')
    for table in Base.metadata.sorted_tables:
        ddl = str(CreateTable(table).compile(dialect=conn.dialect)).replace('CREATE TABLE', 'CREATE TEMP TABLE', 1)
        conn.exec_driver_sql(ddl)
        for index in table.indexes:
            conn.execute(CreateIndex(index))


async def scenario():
    engine = create_async_engine(get_settings().database_url)
    try:
        async with engine.connect() as conn:
            await conn.run_sync(temporary_tables)
            await conn.commit()
            sessions = async_sessionmaker(conn, expire_on_commit=False)
            app = FastAPI()
            app.include_router(router)

            async def session_dep():
                async with sessions() as session:
                    yield session

            app.dependency_overrides[get_async_session] = session_dep
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as browser:
                await exercise(sessions, browser)
    finally:
        await engine.dispose()


async def exercise(sessions, browser):
    browser.headers['Authorization'] = 'Bearer ' + encode_access_token('learner-a')
    root = '/api/v1/chat'

    async def turn(text, proposal, reply):
        async with sessions() as session:
            chat = ChatService(session)
            await chat.process_chat_message(ChatMessageRequest(message_id=get_uid('msg'), type='text',
                                                                content={'text': text}), 'learner-a')
            await session.execute(update(ConversationTurn).where(ConversationTurn.status == TurnStatus.COLLECTING)
                                  .values(collect_until=get_utcnow() - timedelta(seconds=1)))
            claimed, payload, user = await chat.claim_turn_build_payload()
            assert user == 'learner-a' and payload['message'][-1]['content']['text'] == text
            assert 'operation_id' not in (payload['task_state']['active'] or {})
            await chat.finish_turn(claimed, {'reply_type': 'ANSWERER', 'text': reply, 'task': proposal}, None)
        history = (await browser.get(root + '/history')).json()
        assert 'task' not in history['messages'][-1]['content']
        return history['task_state']

    def prepared(user, kind, slots, *, known_refunds):
        if not slots.get('reason') and kind == 'refund':
            return {'prompt': '请填写退款原因', 'candidates': [], 'card': None}
        if kind == 'ticket':
            return {'prompt': '请选择类型', 'candidates': [{'field': 'ticket_type', 'value': 'complaint', 'label': '投诉'}], 'card': None}
        return {'prompt': '请核对并确认提交。', 'candidates': [], 'card': dict(slots, order_item_id=45)}

    writes, calls = {}, []

    async def submit(user, kind, card, operation_id):
        assert user == 'learner-a' and kind == 'refund'
        calls.append(operation_id)
        # Simulate the education commit succeeding before the connection times out.
        if operation_id not in writes:
            writes[operation_id] = {'number': 'RF-DEMO', 'refundRequestId': 31}
            raise HTTPException(503, '回执待核对')
        return writes[operation_id]

    assert (await browser.post(root + '/conversations')).status_code == 201
    async with sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Conversation)) == 1
    update_refund = {'kind': 'refund', 'action': 'update', 'slots': {'order_no': 'ORD001'}}
    with patch.object(EducationOperations, 'prepare', new=AsyncMock(side_effect=prepared)), \
         patch.object(EducationOperations, 'submit', new=AsyncMock(side_effect=submit)):
        active = (await turn('学了多少？想退课', update_refund, '已播放14个视频。'))['active']
        assert active['status'] == 'collecting'
        assert (await browser.post(root + '/conversations')).status_code == 409
        state = await turn('请先查实付', {'action': 'interrupt'}, '实付2999元。')
        assert state['active'] == active
        state = await turn('先办投诉', {'action': 'update', 'kind': 'ticket'}, '请说明诉求。')
        ticket_id = state['active']['id']
        assert state['suspended'][0]['id'] == active['id']
        ticket_url = f'{root}/tasks/{ticket_id}'
        assert (await browser.post(ticket_url + '/select', json={'field': 'ticket_type', 'value': 'bogus'})).status_code == 409
        assert (await browser.post(ticket_url + '/select', json={'field': 'ticket_type', 'value': 'complaint'})).status_code == 204
        task_url = f'{root}/tasks/{active["id"]}'
        assert (await browser.post(task_url + '/resume')).status_code == 204
        assert (await browser.post(ticket_url + '/resume')).status_code == 204
        assert (await browser.post(ticket_url + '/cancel')).status_code == 204
        slots = {'reason': '上课时间冲突', 'amount': '10.00', 'refund_type': 'schedule_conflict'}
        card = (await turn('时间冲突，退10元', dict(update_refund, slots=slots), '请核对。'))['active']
        old_key = card['operation_id']
        card = (await turn('改为8元', dict(update_refund, slots={'amount': '8.00'}), '已记录。'))['active']
        confirm = task_url + '/confirm'
        key = {'operation_id': card['operation_id']}
        assert key['operation_id'] != old_key
        assert (await browser.post(confirm, json={'operation_id': old_key})).status_code == 409
        assert (await browser.post(confirm, headers={'Authorization': 'Bearer ' + encode_access_token('learner-b')}, json=key)).status_code == 404
        assert (await browser.post(confirm, json=dict(key, amount='90.00'))).status_code == 422
        assert not calls
        async with sessions() as session:
            chat = ChatService(session)
            with patch.object(session, 'commit', side_effect=RuntimeError('模拟保存失败')), pytest.raises(RuntimeError):
                await chat.tasks.confirm('learner-a', card['id'], key['operation_id'], chat.save_ai_reply)
        assert not calls
        assert (await browser.post(confirm, json=key)).status_code == 503
        pending = (await browser.get(root + '/history')).json()['task_state']['active']
        assert pending['status'] == 'submitting' and pending['operation_id'] == key['operation_id']
        assert (await browser.post(task_url + '/cancel')).status_code == 409
        for _ in range(2):
            response = await browser.post(confirm, json=key)
            assert response.status_code == 200 and response.json()['number'] == 'RF-DEMO'
        assert calls == [key['operation_id']] * 2 and len(writes) == 1
        history = (await browser.get(root + '/history')).json()
        assert history['task_state'] == {'active': None, 'suspended': []}
        assert len([m for m in history['messages'] if 'RF-DEMO' in m['content']['text']]) == 1
        # A legacy refund with no read-side item link can be rejected by the education write API.
        async def prepare_ticket(user, kind, slots, *, known_refunds):
            assert known_refunds == [{'order_item_id': 45, 'refund_request_id': 31, 'number': 'RF-DEMO'}]
            if slots.get('refund_request_id'):
                return {'prompt': '提交时核对明细', 'card': slots, 'candidates': []}
            return {'prompt': '请选择本人退款申请', 'card': None,
                    'candidates': [{'field': 'refund_request_id', 'value': 31, 'label': 'RF-DEMO'}]}

        with patch.object(EducationOperations, 'prepare', side_effect=prepare_ticket), \
             patch.object(EducationOperations, 'submit', side_effect=HTTPException(422, '申请与明细不匹配')):
            slots = {'order_no': 'ORD001', 'order_item_id': 45, 'ticket_type': 'refund',
                     'description': '查询进度', 'refund_request_id': 26}
            ticket = (await turn('请办退款工单', {'kind': 'ticket', 'action': 'update', 'slots': slots}, '请核对。'))['active']
            url = f'{root}/tasks/{ticket["id"]}'
            assert (await browser.post(url + '/confirm', json={'operation_id': ticket['operation_id']})).status_code == 422
            correction = (await browser.get(root + '/history')).json()['task_state']['active']
            assert correction['card'] is None and correction['candidates'][0]['value'] == 31
            assert 'refund_request_id' not in correction['slots']
            assert (await browser.post(url + '/cancel')).status_code == 204
        assert (await browser.post(root + '/conversations')).status_code == 201
        async with sessions() as session:
            chat = ChatService(session)
            assert await chat.tasks._known_refunds('learner-b') == []
            assert (await chat.tasks._known_refunds('learner-a'))[0]['refund_request_id'] == 31
            assert await session.scalar(select(func.count()).select_from(RealtimeEvent).where(
                RealtimeEvent.data['content']['receipt']['number'].astext == 'RF-DEMO')) == 1
            assert await session.scalar(select(func.count()).select_from(EducationTask).where(EducationTask.status == 'completed')) == 1
            # Recover an interrupted AI turn, without running the live model worker.
            await chat.process_chat_message(ChatMessageRequest(message_id=get_uid('msg'), type='text', content={'text': '继续'}), 'learner-a')
            await session.execute(update(ConversationTurn).where(ConversationTurn.status == TurnStatus.COLLECTING)
                                  .values(collect_until=get_utcnow() - timedelta(seconds=1)))
            abandoned, _, _ = await chat.claim_turn_build_payload()
        worker = AIWorker()
        worker._session_factory = sessions
        await worker.recover_running_turns()
        async with sessions() as session:
            recovered, _, _ = await ChatService(session).claim_turn_build_payload()
            assert recovered.id == abandoned.id and recovered.attempts == 2


def test_stage3_postgres_and_routes():
    run_async(scenario())
