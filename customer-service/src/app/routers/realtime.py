import asyncio
from asyncio import FIRST_COMPLETED
from time import time
from typing import Any, Annotated
from fastapi import Depends, Header
from fastapi.responses import StreamingResponse
from src.app.dependecies import EventSessionsDep, SessionDep, UserRoleDep, require_internal_service
from src.app.schemas import AgentProgress
from src.app.services.realtime import RealTimeService, conversation_stream

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect, status
from src.infrastructure.redis_client import redis_client

from src.app.services.auth import decode_access_token

router = APIRouter(prefix="/api/v1", tags=["实时事件订阅者路由"])


@router.websocket("/realtime")
async def realtime(ws: WebSocket):
    """

    :return:
    """

    # 1. 确保建立好ws通道
    await ws.accept()

    # 2. 从ws通道中获取客户端发送的令牌token
    try:
        user_info: dict[str, Any] = await ws.receive_json()
        access_token = user_info['token']
        current_user = decode_access_token(access_token)
    except WebSocketDisconnect:
        return
    except (KeyError, TypeError, ValueError, HTTPException):
        await ws.close(code=status.WS_1008_POLICY_VIOLATION, reason="用户未认证")  # 关闭通道
        return

    # 4. 用户的角色确定通道
    target_channel = current_user.user_id if current_user.role == "user" else "staff"

    # 5. 连通服务中图标
    await ws.send_json({"event_type": "connected"})

    # 6. 注册通道到redis
    async with redis_client.pubsub() as pubsub:
        # 6.1 注册目标通道
        await pubsub.subscribe(target_channel)

        # 6.2 定会转发通道数据协程任务
        async def event_forward():
            """
            职责：将通道的数据 转发到ws通道中推送给前端
            :return:
            """
            async  for message in pubsub.listen():  # Redis宕机了，出现RedisError
                # 过滤业务数据
                if message['type'] == "message":
                    channel_data = message["data"]
                    await ws.send_text(channel_data)

        # 6.3 定义从ws通道中获取数据
        async def listen_ws():
            """
            职责：从ws通道中获取数据。【获取数据，监听前端有没有手动将ws通道关闭。【关闭浏览器或者页面】】
            :return:
            """
            while True:
                await ws.receive_text()  # DisconnectedError

        # 6.4 并发启动两个协程任务执行 且把这两个协程任务对象收集到了列表中
        tasks = [
            asyncio.create_task(event_forward()),
            asyncio.create_task(listen_ws()),
        ]

        try:
            done, _ = await asyncio.wait(tasks, timeout=max(0, current_user.exp - time()),
                                         return_when=FIRST_COMPLETED)
            if not done:
                await ws.close(code=status.WS_1008_POLICY_VIOLATION, reason="登录已失效")
            for task in done:
                task.result()
        except WebSocketDisconnect:
            return
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


@router.get('/chat/conversations/{conversation_id}/events')
async def stream_conversation(conversation_id: str, user: UserRoleDep, sessions: EventSessionsDep,
                              last_event_id: Annotated[int, Header(ge=0, le=2**63-1)] = 0):
    async with sessions() as session:
        await RealTimeService(session).require_owner(user.user_id, conversation_id)
    return StreamingResponse(conversation_stream(sessions, user.user_id, conversation_id, last_event_id, user.exp),
                             media_type='text/event-stream', headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})


internal = APIRouter(prefix='/internal/v1/chat', tags=['AI运行进度'])


@internal.post('/progress', status_code=204, dependencies=[Depends(require_internal_service)])
async def record_progress(payload: AgentProgress, user: UserRoleDep, session: SessionDep):
    await RealTimeService(session).agent_progress(user.user_id, payload)
