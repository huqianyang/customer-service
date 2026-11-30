"""AI Worker：后台循环，把到期的轮次交给 ai-service 处理并结算。

在整体架构里的位置：
    随服务启动（app/app.py 的 lifespan 里 ``asyncio.create_task(ai_worker.start())``），
    与 Web 请求、数据库连接池、Redis 客户端跑在同一个事件循环里（SPEC-01 §4.3）。

对应 SPEC：SPEC-04 §2（轮次状态机）、SPEC-01 §4.1（调用 ai-service：30s 超时、连接 5s）。

一轮的流程::

    领取到期的 COLLECTING 轮次（→ RUNNING）→ HTTP 调 ai-service → 结算（成功 / 重试 / 失败 / 被取代）

关于调用 ai-service 的两个请求头：
    Authorization: Bearer <学员令牌>        Worker 代表该学员签发的短期令牌，ai-service 带着它去查学员自己的数据；
    X-Internal-Service-Token: <内部令牌>    证明"我是 customer-service，不是浏览器"。
    老师代码这里写成 ``X-Internal_Service_Token``（下划线），而 ai-service 读的是连字符版本，
    取不到值会一律 403（SPEC-01 §8）。本项目统一用连字符。
"""

import asyncio
import logging
from typing import Any

import httpx

from atguigu.app.schemas import CurrentUser
from atguigu.app.services.auth import encode_token
from atguigu.app.services.chat import ChatService
from atguigu.common.event_loop import run_async
from atguigu.common.settings import get_settings
from atguigu.infrastructure.db import async_session_factory

logger = logging.getLogger(__name__)

# 内部令牌的请求头名字（两端必须一致，SPEC-01 §8）
INTERNAL_TOKEN_HEADER = "X-Internal-Service-Token"
# 连接 ai-service 的超时（秒）：连不上就快速失败重试，不要干等
CONNECT_TIMEOUT_SECONDS = 5
# 循环里遇到意外异常（如数据库暂时连不上）后的退避时间（秒），避免疯狂报错刷屏
ERROR_BACKOFF_SECONDS = 1


class AIWorker:
    """AI Worker：不断领取轮次并处理。"""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._session_factory = async_session_factory

    async def start(self) -> None:
        """Worker 主循环：一直运行直到任务被取消（服务关闭）。

        - 先做一次"崩溃恢复"：上次进程异常退出时留在 RUNNING 的轮次没人结算了，会永远卡住该会话，
          这里把它们放回队列（见 ``ChatService.recover_orphan_turns``）；
        - 每次循环处理一个轮次；没有可领取的就睡一会儿（轮询间隔）；
        - 循环里的任何异常都只记日志并退避重试——不能让一个意外异常把整个 Worker 永远杀死
          （老师版就是这样，Worker 一挂就再也没有 AI 回复，而且没有任何提示）。
        """
        await self._recover_on_startup()
        while True:
            try:
                handled = await self.process_next_turn()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("AI Worker 处理轮次时出现意外异常，稍后重试")
                await asyncio.sleep(ERROR_BACKOFF_SECONDS)
                continue
            if not handled:
                await asyncio.sleep(self._settings.ai_worker_poll_interval_ms / 1000)

    async def _recover_on_startup(self) -> None:
        try:
            async with self._session_factory() as session:
                recovered = await ChatService(session).recover_orphan_turns()
            if recovered:
                logger.warning("启动时恢复了 %s 个遗留的 RUNNING 轮次", recovered)
        except Exception:
            logger.exception("恢复遗留轮次失败，继续启动")

    async def process_next_turn(self) -> bool:
        """领取并处理一个轮次，返回是否处理了（False 表示当前没有可领取的轮次）。

        没有 FastAPI 的依赖注入可用，所以这里自己从会话工厂开会话、自己构造 ChatService。
        """
        async with self._session_factory() as session:
            chat_service = ChatService(session)

            claimed = await chat_service.claim_turn()
            if claimed is None:
                return False
            turn, payload, user_id = claimed

            run_result, error = await self.call_ai_service(payload, user_id)
            await chat_service.finish_turn(turn, run_result, error)
        return True

    async def call_ai_service(
        self, payload: dict[str, Any], user_id: str
    ) -> tuple[dict[str, Any] | None, Exception | None]:
        """调用 ai-service 执行一轮 AI 回复（SPEC-02 §3.1）。

        返回 ``(AI 输出, None)`` 或 ``(None, 异常)``——不向外抛异常，成败交给 ``finish_turn`` 统一结算。
        以下情况都算失败：连接 / 超时错误、HTTP 状态码不是 2xx（如 ai-service 返回 500）、
        响应不是 JSON 对象或缺少 ``reply_type``。
        """
        headers = {
            "Authorization": f"Bearer {encode_token(CurrentUser(user_id=user_id, role='user'))}",
            INTERNAL_TOKEN_HEADER: self._settings.internal_service_token,
        }
        # 读取超时来自配置（默认 30s），连接超时固定 5s
        timeout = httpx.Timeout(self._settings.ai_timeout_seconds, connect=CONNECT_TIMEOUT_SECONDS)
        try:
            # trust_env=False：不读取系统的代理环境变量。内网服务间调用不该走代理，
            # 本机开了代理软件时，不关掉它请求会被代理截走而失败。
            async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
                response = await client.post(
                    f"{self._settings.ai_service_url}/internal/v1/agent/runs",
                    headers=headers,
                    json=payload,
                )
                response.raise_for_status()  # 4xx / 5xx 在这里变成异常
                data = response.json()
            if not isinstance(data, dict) or "reply_type" not in data:
                raise ValueError("ai-service 返回的内容缺少 reply_type")
            return data, None
        except Exception as exc:  # noqa: BLE001  有意捕获全部异常：任何失败都交给 finish_turn 统一结算
            return None, exc


# 模块级单例：app 的 lifespan 和命令行入口共用
ai_worker = AIWorker()

if __name__ == "__main__":
    # 单独运行 Worker（不启动 Web 服务）：uv run python -m atguigu.app.worker.ai
    run_async(ai_worker.start())
