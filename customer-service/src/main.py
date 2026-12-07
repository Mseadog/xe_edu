"""
启动uvicorn web服务
"""
import uvicorn

from src.common.settings import get_settings
from src.common.event_loop import run_async

async def start_async_uvicorn():
    settings = get_settings()
    # 1. 先获取Server对象
    server = uvicorn.Server(
        uvicorn.Config(
            app="src.app.app:app",
            host=settings.api_host,
            port=settings.api_port,
            loop="none",  # 一定用到指定的事件循环执行
        )
    )

    # 2. server对象的异步方法
    await server.serve()  # 和uvicorn.run实现的效果一样，启动方式换成了异步

if __name__ == "__main__":
    import logging

    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    run_async(start_async_uvicorn())
