"""ai-service 的启动入口：``uv run python -m atguigu.main``。

与 customer-service/atguigu/main.py 同样的约定（SPEC-01 §4.3）：自建唯一事件循环，
用 ``loop="none"`` 让 uvicorn 在这个循环里跑，而不是自己另起一个。
"""

import uvicorn

from atguigu.common.event_loop import run_async
from atguigu.common.settings import get_settings


async def start_uvicorn() -> None:
    settings = get_settings()
    server = uvicorn.Server(
        uvicorn.Config(app="atguigu.app.app:app", host=settings.api_host, port=settings.api_port, loop="none")
    )
    await server.serve()


if __name__ == "__main__":
    run_async(start_uvicorn())
