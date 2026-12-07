import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.dialects import postgresql

from src.app.models.enums import ConversationMode, TurnStatus
from src.app.services.chat import ChatService


@pytest.mark.parametrize('status,receipt,expected', [
    (None, None, None),
    ('cancelled', None, '已取消，未提交'),
    ('collecting', None, '收集中，未提交'),
    ('ready', None, '待学员确认，未提交'),
    ('submitting', {'number': 'RF-OLD', 'refundRequestId': 31}, '提交中，待核对业务回执'),
    ('completed', {'number': 'RF-REAL', 'refundRequestId': 31}, '已受理，业务编号 RF-REAL'),
    ('completed', {'number': 'RF-UNVERIFIED'}, '缺少有效业务回执，需核对受理结果'),
])
@pytest.mark.parametrize('fallback', [False, True])
def test_finish_turn_handoff_summary(monkeypatch, status, receipt, expected, fallback):
    monkeypatch.setattr('src.app.services.chat.get_settings',
                        lambda: SimpleNamespace(ai_worker_max_attempts=3))
    conversation = SimpleNamespace(id='conversation-a', user_id='learner-a', mode=ConversationMode.AI)
    task = None if status is None else SimpleNamespace(kind='refund', status=status, receipt=receipt)
    session = Mock(scalar=AsyncMock(side_effect=[conversation, task]), commit=AsyncMock())
    chat = ChatService(session)
    chat._get_latest_user_message_id = AsyncMock(return_value='message-a')
    chat.save_ai_reply = Mock()
    turn = SimpleNamespace(id='turn-a', conversation_id=conversation.id,
                           snapshot_message_id='message-a', status=TurnStatus.RUNNING, attempts=3)
    model_summary = '学员已申请退款，业务编号 RF-MODEL'
    ai_result = {'reply_type': 'REQUEST_HANDOFF', 'summary': model_summary, 'text': '为您转接人工'}
    error = RuntimeError('AI调用失败') if fallback else None
    asyncio.run(chat.finish_turn(turn, None if fallback else ai_result, error))

    handoff = session.add.call_args_list[0].args[0]
    original = 'AI 服务多次调用异常，系统自动降级转接人工客服' if fallback else model_summary
    if expected is None:
        assert handoff.summary == original
    else:
        prefix = original if fallback else f'学员诉求（模型摘要）：{original}'
        assert handoff.summary == f'{prefix}\n服务端最近办理状态：退款申请：{expected}'
    assert conversation.mode == ConversationMode.QUEUED
    session.commit.assert_awaited_once()

    query = session.scalar.await_args_list[1].args[0]
    sql = str(query.compile(dialect=postgresql.dialect(), compile_kwargs={'literal_binds': True}))
    table = query.column_descriptions[0]['entity'].__tablename__
    assert f"WHERE {table}.conversation_id = 'conversation-a'" in sql
    assert f'ORDER BY {table}.updated_at DESC' in sql
    assert 'LIMIT 1' in sql
