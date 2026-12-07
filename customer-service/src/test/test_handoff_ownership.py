import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException
from sqlalchemy.dialects import postgresql

from src.app.models.enums import ConversationMode, HandoffStatus
from src.app.routers.admin import (
    accept_handoff_endpoint,
    reply_message_endpoint,
    resolve_handoff_endpoint,
)
from src.app.schemas import ReplyRequest
from src.app.services.admin import AdminService


@pytest.fixture
def setup_handoff():
    def setup(state, owner):
        handoff = None if state is None else SimpleNamespace(
            status=state, staff_id=owner, conversation_id="conversation",
        )
        mode = ConversationMode.HUMAN if state == HandoffStatus.ACTIVE else ConversationMode.QUEUED
        conversation = SimpleNamespace(id="conversation", mode=mode, last_active_at=None)
        session = Mock(scalar=AsyncMock(side_effect=[handoff, conversation]), commit=AsyncMock())
        service = AdminService(session)
        service._realtime_service = Mock()
        return service, session, handoff, conversation
    return setup


def invoke(operation, service, actor):
    staff = SimpleNamespace(user_id=actor)
    if operation == "accept":
        return asyncio.run(accept_handoff_endpoint("handoff", service, staff))
    if operation == "reply":
        return asyncio.run(reply_message_endpoint("handoff", ReplyRequest(text="你好"), service, staff))
    return asyncio.run(resolve_handoff_endpoint("handoff", service, staff))


@pytest.mark.parametrize("operation,state,owner,code", [
    ("accept", None, None, 404),
    ("reply", None, None, 404),
    ("resolve", None, None, 404),
    ("accept", HandoffStatus.ACTIVE, "staff-a", 409),
    ("accept", HandoffStatus.RESOLVE, "staff-b", 409),
    ("reply", HandoffStatus.WAITING, None, 409),
    ("reply", HandoffStatus.RESOLVE, "staff-b", 409),
    ("resolve", HandoffStatus.WAITING, None, 409),
    ("resolve", HandoffStatus.RESOLVE, "staff-b", 409),
    ("reply", HandoffStatus.ACTIVE, "staff-a", 403),
    ("resolve", HandoffStatus.ACTIVE, "staff-a", 403),
])
def test_rejected_operation_has_no_writes(setup_handoff, operation, state, owner, code):
    service, session, handoff, conversation = setup_handoff(state, owner)
    original = vars(conversation).copy()
    with pytest.raises(HTTPException) as error:
        invoke(operation, service, "staff-b")
    assert error.value.status_code == code
    session.scalar.assert_awaited_once()
    assert "FOR UPDATE" in str(session.scalar.call_args.args[0].compile(dialect=postgresql.dialect()))
    session.add.assert_not_called()
    session.commit.assert_not_awaited()
    service._realtime_service.add_events.assert_not_called()
    assert vars(conversation) == original
    if handoff is not None:
        assert (handoff.status, handoff.staff_id) == (state, owner)


@pytest.mark.parametrize("operation,initial,final,mode", [
    ("accept", HandoffStatus.WAITING, HandoffStatus.ACTIVE, ConversationMode.HUMAN),
    ("reply", HandoffStatus.ACTIVE, HandoffStatus.ACTIVE, ConversationMode.HUMAN),
    ("resolve", HandoffStatus.ACTIVE, HandoffStatus.RESOLVE, ConversationMode.AI),
])
def test_legal_operation_commits_message_and_event(setup_handoff, operation, initial, final, mode):
    owner = None if initial == HandoffStatus.WAITING else "staff-b"
    service, session, handoff, conversation = setup_handoff(initial, owner)
    invoke(operation, service, "staff-b")
    assert (handoff.status, handoff.staff_id, conversation.mode) == (final, "staff-b", mode)
    assert session.scalar.await_count == 2
    for query in session.scalar.await_args_list:
        assert "FOR UPDATE" in str(query.args[0].compile(dialect=postgresql.dialect()))
    session.add.assert_called_once()
    message = session.add.call_args.args[0]
    assert message.conversation_id == conversation.id
    if operation == "reply":
        assert message.content == {"text": "你好"}
    assert conversation.last_active_at is not None
    service._realtime_service.add_events.assert_called_once_with(message, conversation, notify_user=True)
    session.commit.assert_awaited_once()
