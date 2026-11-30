"""自建事件循环：保证整个进程"有且只有一个事件循环"。

在整体架构里的位置：
    main.py 用它启动 uvicorn；两个 Worker 的命令行入口、init_db 的命令行入口也用它。
    对应 SPEC-01 §4.3（单事件循环约定）：禁止直接 ``uvicorn.run()``。

为什么要自己管事件循环（沿用老师的设计）：
    asyncio 的数据库连接池、Redis 客户端、后台 Worker 任务，都会"绑定"到创建它们时所在的事件循环。
    ``uvicorn.run()`` 会自己新建一个事件循环；如果先在别处用 ``asyncio.run`` 建了资源，
    请求却在 uvicorn 的另一个循环里处理，一旦跨循环使用就会崩溃（attached to a different loop）。
    所以这里自己建唯一的循环，再让 uvicorn 以 ``loop="none"`` 的方式"借用"它。

为什么用 SelectorEventLoop：
    psycopg 的异步模式不支持 Windows 默认的 ProactorEventLoop，必须用基于 select 的循环，
    否则连接数据库时会报错。Linux 上默认就是 selector 循环，用它没有任何副作用。
"""

import asyncio
import selectors
from collections.abc import Coroutine
from typing import Any


def run_async(coro: Coroutine[Any, Any, Any]) -> Any:
    """在一个手工创建的 SelectorEventLoop 里运行协程，直到它结束。

    ``asyncio.run(coro, loop_factory=...)``：新建事件循环 → 跑完协程 → 清理收尾；
    ``loop_factory`` 决定用哪种循环，这里强制 selector 循环。
    ``selectors.DefaultSelector()`` 是当前平台最合适的 selector：
    Windows 上是基于 select() 的 SelectSelector（正好满足 psycopg），Linux 上是更高效的 epoll。

    参数:
        coro: 要运行的协程对象（注意要传调用后的结果，如 ``run_async(main())``）。
    返回: 协程的返回值。
    """
    return asyncio.run(coro, loop_factory=lambda: asyncio.SelectorEventLoop(selectors.DefaultSelector()))
