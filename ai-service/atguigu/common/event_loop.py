"""自建事件循环：保证整个进程"有且只有一个事件循环"（与 customer-service 同样的约定）。

在整体架构里的位置：main.py 用它启动 uvicorn；init_db 的命令行入口也用它。
原因见 customer-service/atguigu/common/event_loop.py 的详细说明：异步数据库连接、
HTTP 客户端如果创建于不同的事件循环，跨循环使用会直接崩溃（attached to a different loop）；
Windows 上 psycopg 的异步模式还要求必须是基于 select 的循环，不能用默认的 ProactorEventLoop。
"""

import asyncio
import selectors
from collections.abc import Coroutine
from typing import Any


def run_async(coro: Coroutine[Any, Any, Any]) -> Any:
    """在一个手工创建的 SelectorEventLoop 里运行协程，直到它结束，并返回协程的返回值。"""
    return asyncio.run(coro, loop_factory=lambda: asyncio.SelectorEventLoop(selectors.DefaultSelector()))
