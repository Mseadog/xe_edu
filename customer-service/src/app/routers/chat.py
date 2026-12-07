"""
处理聊天相关的路由请求
处理聊天
加载历史会话
"""
from typing import Any
from fastapi import APIRouter, status

from src.app.dependecies import ChatServiceDep, UserRoleDep, EducationServiceDep
from src.app.schemas import ChatMessageRequest, TaskConfirmation, TaskSelection

router = APIRouter(prefix='/api/v1/chat', tags=["处理对话、加载历史对话的聊天路由"])


@router.post("/messages", description="处理对话", status_code=status.HTTP_204_NO_CONTENT)
async def process_chat_endpoint(payload: ChatMessageRequest,
                                service: ChatServiceDep,
                                education: EducationServiceDep,
                                user_role: UserRoleDep
                                ):
    await service.process_chat_message(payload, user_role.user_id, education)


@router.get("/history", description="获取当前用户的所有会话下的消息")
async def get_chat_history_endpoint(
    service: ChatServiceDep, user_role: UserRoleDep
) -> dict[str, Any]:
    return await service.get_chat_history(user_role.user_id)


@router.post('/conversations', status_code=201)
async def new_conversation(service: ChatServiceDep, user: UserRoleDep):
    return await service.new_conversation(user.user_id)


@router.post('/tasks/{task_id}/select', status_code=204)
async def select_option(task_id: str, body: TaskSelection, service: ChatServiceDep, user: UserRoleDep):
    await service.tasks.change(user.user_id, task_id, 'select', service.save_ai_reply, body)


@router.post('/tasks/{task_id}/resume', status_code=204)
async def resume_task(task_id: str, service: ChatServiceDep, user: UserRoleDep):
    await service.tasks.change(user.user_id, task_id, 'resume', service.save_ai_reply)


@router.post('/tasks/{task_id}/cancel', status_code=204)
async def cancel_task(task_id: str, service: ChatServiceDep, user: UserRoleDep):
    await service.tasks.change(user.user_id, task_id, 'cancel', service.save_ai_reply)


@router.post('/tasks/{task_id}/confirm')
async def confirm_task(task_id: str, body: TaskConfirmation, service: ChatServiceDep, user: UserRoleDep):
    return await service.tasks.confirm(user.user_id, task_id, body.operation_id, service.save_ai_reply)
