"""customer-service 的启动入口：``uv run python -m atguigu.main``。

对应 SPEC：SPEC-01 §4.3（单事件循环约定）——**禁止直接 ``uvicorn.run()``**。

为什么不直接 ``uvicorn.run()``：
    ``uvicorn.run()`` 会自己新建一个事件循环。而数据库连接池、Redis 客户端、两个后台 Worker
    都要和 Web 请求处理在同一个事件循环里；循环不一致会在跨循环使用时崩溃（attached to a different loop）。
    所以这里的做法是：我们自己创建唯一的事件循环（见 common/event_loop.py），
    再让 uvicorn 以 ``loop="none"`` 的方式在这个循环里运行——"工人我出，你只负责指挥"。
"""

import uvicorn

from atguigu.common.event_loop import run_async
from atguigu.common.settings import get_settings


async def start_uvicorn() -> None:
    """在当前事件循环里启动 uvicorn 服务（相当于 ``uvicorn.run()`` 的手动拆解版）。

    ``loop="none"`` 告诉 uvicorn 不要自己建循环，直接用当前正在运行的这个。
    ``server.serve()`` 是异步方法：调用它就开始监听端口、处理请求，直到服务关闭。
    """
    settings = get_settings()
    server = uvicorn.Server(
        uvicorn.Config(
            app="atguigu.app.app:app",  # 格式：模块路径:变量名
            host=settings.api_host,
            port=settings.api_port,
            loop="none",
        )
    )
    await server.serve()


if __name__ == "__main__":
    run_async(start_uvicorn())
