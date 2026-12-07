import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.app.routers import chat, admin, realtime, education
from src.app.worker.ai import AIWorker
from src.app.worker.realtime import RealtimeWorker
from src.common.settings import get_settings
from src.infrastructure.db import ensure_task_schema


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 应用启动之前，先启动两个worker工作(AIWorker---轮询扫描turns表：请求AI Service；RealtimeWorker---扫描realtime_events表---事实推送数据)
    await ensure_task_schema()
    ai = asyncio.create_task(AIWorker().start())
    realtime = asyncio.create_task(RealtimeWorker().start())
    try:
        yield
    finally:
        for worker in (ai, realtime):
            worker.cancel()
        await asyncio.gather(ai, realtime, return_exceptions=True)


app = FastAPI(description="应用的FastAPI实例对象", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,  # type: ignore
    allow_origins=get_settings().cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"]
)
app.include_router(chat.router)
app.include_router(admin.router)
app.include_router(realtime.router)
app.include_router(realtime.internal)

app.include_router(education.demo)
app.include_router(education.portal)
