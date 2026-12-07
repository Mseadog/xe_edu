"""Real HTTP/SSE and PostgreSQL temp tables. The AI worker is driven by deterministic test inputs."""
import asyncio
from contextlib import asynccontextmanager
from datetime import timedelta
import json
import socket

from anyio import CancelScope
from fastapi import FastAPI
import httpx
from sqlalchemy import update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
import uvicorn

from src.app.dependecies import get_event_sessions
from src.app.models.enums import TurnStatus
from src.app.models.models import ConversationTurn
from src.app.routers import chat, realtime
from src.app.services.auth import encode_access_token
from src.app.services.chat import ChatService
from src.common.event_loop import run_async
from src.common.settings import get_settings
from src.common.utils import get_utcnow
from src.infrastructure.db import get_async_session
from src.test.test_task_transactions import temporary_tables


@asynccontextmanager
async def serve(sessions):
    app = FastAPI()
    for router in (chat.router, realtime.router, realtime.internal):
        app.include_router(router)

    async def session_dep():
        async with sessions() as session:
            yield session

    app.dependency_overrides[get_async_session] = session_dep
    app.dependency_overrides[get_event_sessions] = lambda: sessions
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        server = uvicorn.Server(uvicorn.Config(app, lifespan='off', log_level='error', timeout_graceful_shutdown=2))
        running = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                if running.done():
                    await running
                await asyncio.sleep(.01)
            yield f'http://127.0.0.1:{sock.getsockname()[1]}'
        finally:
            server.should_exit = True
            await running


async def read_event(lines):
    async with asyncio.timeout(5):
        fields = {}
        async for line in lines:
            if not line and fields:
                return int(fields['id']), fields['event'], json.loads(fields['data'])
            if line and not line.startswith(':'):
                key, value = line.split(': ', 1)
                fields[key] = value
    raise AssertionError('SSE closed before the expected event')


async def scenario():
    engine = create_async_engine(get_settings().database_url, connect_args={"options": "-c search_path=pg_temp"})
    try:
        async with engine.connect() as conn:
            await conn.run_sync(temporary_tables)
            await conn.commit()
            factory = async_sessionmaker(conn, expire_on_commit=False)
            # One connection owns the TEMP tables. Keep concurrent polling and fixture writes in separate transactions.
            lock = asyncio.Lock()

            @asynccontextmanager
            async def sessions():
                async with lock:
                    # A cancelled HTTP stream must not invalidate the single connection holding our TEMP tables.
                    with CancelScope(shield=True):
                        async with factory() as session:
                            yield session

            async with serve(sessions) as url, httpx.AsyncClient(base_url=url, timeout=6, trust_env=False) as client:
                await exercise(client, sessions)
    finally:
        await engine.dispose()


async def exercise(client, sessions):
    root = '/api/v1/chat'
    learner = {'Authorization': 'Bearer ' + encode_access_token('161')}
    other = {'Authorization': 'Bearer ' + encode_access_token('162')}
    internal = {**learner, 'X-Internal-Service-Token': get_settings().internal_service_token}
    client.headers.update(learner)
    history = (await client.get(root + '/history')).json()
    conversation = history['conversation_id']
    stream = f'{root}/conversations/{conversation}/events'
    assert history['event_cursor'] == 0 and history['progress'] is None
    assert (await client.get(stream, headers=other)).status_code == 404
    assert (await client.get(stream, headers={'Authorization': 'Bearer bad'})).status_code == 401
    card = {'message_id': 'object-message', 'type': 'object', 'content': {
        'object_type': 'order', 'object_id': 657, 'text': '这笔订单实付多少？'}}
    assert (await client.post(root + '/messages', json=card, headers=other)).status_code in (403, 404)
    forged = dict(card, content=dict(card['content'], paidAmount=0))
    assert (await client.post(root + '/messages', json=forged)).status_code == 422
    assert (await client.post(root + '/messages', json=card)).status_code == 204

    async def claim():
        async with sessions() as session:
            await session.execute(update(ConversationTurn).where(ConversationTurn.status == TurnStatus.COLLECTING)
                                  .values(collect_until=get_utcnow() - timedelta(seconds=1)))
            claimed, payload, _ = await ChatService(session).claim_turn_build_payload()
            assert payload['turn_id'] == claimed.id and payload['turn_attempt'] == claimed.attempts
            return claimed.id, payload

    turn, payload = await claim()
    assert payload['message'][0]['content']['order_no'] == 'ORD0000000657'
    progress = {'conversation_id': conversation, 'turn_id': turn, 'turn_attempt': 1, 'step': 'tool_start', 'tool': 'get_order'}
    callback = '/internal/v1/chat/progress'
    assert (await client.post(callback, json=progress)).status_code == 403
    for extra in ({'draft': 'private draft'}, {'tool': 'private_tool'}):
        assert (await client.post(callback, headers=internal, json=dict(progress, **extra))).status_code == 422
    headers_other = {**internal, **other}
    assert (await client.post(callback, headers=headers_other, json=progress)).status_code == 404

    async with client.stream('GET', stream) as response:
        assert response.status_code == 200 and response.headers['content-type'].startswith('text/event-stream')
        lines = response.aiter_lines()
        _, event, message = await read_event(lines)
        assert event == 'message' and message['message_id'] == 'object-message'
        assert (await client.post(callback, headers=internal, json=progress)).status_code == 204
        cursor, event, data = await read_event(lines)
        assert event == 'progress' and data == {'conversation_id': conversation, 'turn_id': turn,
            'step': 'tool_start', 'tool': 'get_order', 'label': '正在读取订单'}
        h = (await client.get(root + '/history')).json()
        assert h['progress'] == data and h['event_cursor'] == cursor and len(h['messages']) == 1

    # The client is disconnected while checking/rechecking. Replay only the events after the acknowledged ID.
    for step in ('tool_end', 'validating', 'rechecking', 'validating'):
        body = dict(progress, step=step)
        if step != 'tool_end':
            del body['tool']
        assert (await client.post(callback, headers=internal, json=body)).status_code == 204
    async with sessions() as session:
        claimed = await session.get(ConversationTurn, turn)
        await ChatService(session).finish_turn(claimed, {'reply_type': 'ANSWERER', 'text': '订单实付3999元。',
            'draft': '未校验草稿', 'summary': '工作人员用摘要'}, None)
    assert (await client.post(callback, headers=internal, json=progress)).status_code == 204
    async with client.stream('GET', stream, headers={'Last-Event-ID': str(cursor)}) as response:
        lines = response.aiter_lines()
        replay = [await read_event(lines) for _ in range(5)]
    assert [row[2].get('step') for row in replay] == ['tool_end', 'validating', 'rechecking', 'validating', None]
    assert cursor < replay[0][0] and [r[0] for r in replay] == sorted({r[0] for r in replay})
    last_id, event, final = replay[-1]
    assert event == 'message' and final['turn_id'] == turn and final['content'] == {'text': '订单实付3999元。', 'reply_type': 'ANSWERER'}
    snapshot = (await client.get(root + '/history')).json()
    assert snapshot['conversation_id'] == conversation, (snapshot['conversation_id'], conversation, [(m['message_id'], m['role']) for m in snapshot['messages']])
    assert snapshot['event_cursor'] == last_id and snapshot['progress'] is None
    assert [m['message_id'] for m in snapshot['messages']] == ['object-message', final['message_id']]
    assert snapshot['messages'][-1]['content'] == final['content']

    second = dict(card, message_id='cohort-message', content={'object_type': 'cohort', 'object_id': 737, 'text': '视频进度是多少？'})
    assert (await client.post(root + '/messages', json=second)).status_code == 204
    old_turn, old_payload = await claim()
    assert old_payload['message'][0]['content']['label']
    interrupt = {'type': 'text', 'message_id': 'more', 'content': {'text': '我再补充一句'}}
    assert (await client.post(root + '/messages', json=interrupt)).status_code == 204
    assert (await client.post(callback, json=dict(progress, turn_id=old_turn), headers=internal)).status_code == 204
    snapshot = (await client.get(root + '/history')).json()
    assert snapshot['progress'] is None


def test_sse_over_http_and_scoped_cards():
    run_async(scenario())
