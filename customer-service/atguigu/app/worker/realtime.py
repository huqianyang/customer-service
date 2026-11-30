"""Realtime Worker：后台循环，把 realtime_events 表里还没发布的事件发布到 Redis。

在整体架构里的位置：
    随服务启动。业务代码在事务里写事件，本 Worker 异步发布，WebSocket 路由再订阅转发给浏览器。
    对应 SPEC-01 §4.2：先落库再发布，至少投递一次；每 100ms 轮询一次 ``published_at IS NULL`` 的事件。

为什么要这一层而不是业务代码直接 publish：
    业务事务提交之前就推送，万一事务回滚了，学员会收到"不存在的消息"；
    提交之后再推送，万一进程在两步之间挂了，消息就丢了。先随事务落库、再由 Worker 补发，
    两种情况都不会出错——代价是极小概率下同一条事件会被投递两次，前端按 ``message_id`` 去重即可。
"""

import asyncio
import json
import logging

from atguigu.app.services.realtime import RealtimeService
from atguigu.common.event_loop import run_async
from atguigu.common.settings import get_settings
from atguigu.infrastructure.db import async_session_factory
from atguigu.infrastructure.redis import redis_client

logger = logging.getLogger(__name__)

# 循环里遇到意外异常（Redis 或数据库暂时不可用）后的退避时间（秒）
ERROR_BACKOFF_SECONDS = 1


class RealtimeWorker:
    """Realtime Worker：不断取出未发布的事件并发布。"""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._session_factory = async_session_factory
        self._redis = redis_client

    async def start(self) -> None:
        """主循环：一直运行直到任务被取消。

        取到事件就立刻再取下一条（积压时能尽快追平）；没有事件就睡一个轮询间隔。
        Redis 暂时连不上等异常只记日志并退避——事件仍留在表里，恢复后会补发，不会丢。
        """
        while True:
            try:
                published = await self.pull_next_event()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Realtime Worker 发布事件失败，稍后重试")
                await asyncio.sleep(ERROR_BACKOFF_SECONDS)
                continue
            if not published:
                await asyncio.sleep(self._settings.realtime_worker_poll_interval_ms / 1000)

    async def pull_next_event(self) -> bool:
        """取最早的一条未发布事件，发布到 Redis，并记录发布时间。返回是否发布了事件。

        先 publish 成功、再标记已发布：
        publish 失败时事件保持未发布，下次重试；标记之前进程挂了也会重发（至少一次）。
        """
        async with self._session_factory() as session:
            service = RealtimeService(session)
            event = await service.next_unpublished()
            if event is None:
                return False
            # ensure_ascii=False：中文原样输出，不转成 \uXXXX，浏览器收到的更易读
            await self._redis.publish(event.target, json.dumps(event.data, ensure_ascii=False))
            await service.mark_published(event)
            return True


# 模块级单例：app 的 lifespan 和命令行入口共用
realtime_worker = RealtimeWorker()

if __name__ == "__main__":
    run_async(realtime_worker.start())
