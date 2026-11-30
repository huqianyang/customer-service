"""实时推送：WebSocket 长连接，把 Redis 里的事件转给浏览器。

在整体架构里的位置：
    学员端、客服工作台打开页面时各建立一个连接。业务代码把"要推送的消息"写进 realtime_events 表，
    Realtime Worker 发布到 Redis，这里订阅对应频道，再通过 WebSocket 转发给浏览器。

对应 SPEC：SPEC-02 §2.4、SPEC-01 §4.2。

协议::

    客户端                                   服务端
      │── connect ──────────────────────────►│ accept
      │── {"token": "<JWT>"} ───────────────►│ 校验令牌；失败 → 关闭连接，close code 1008
      │◄────────────── {"event_type":"connected"}
      │◄────────────── 事件 JSON ……（消息、模式变化）

订阅的频道：学员 = 自己的 user_id；客服 = "staff"；管理员不允许建立连接（close 1008）。

与老师版相比：令牌缺失、格式不对、已过期、角色不允许时，统一优雅地关闭连接（1008），
而不是抛出未处理的异常；还给"等第一帧令牌"加了超时，防止有人只连接不发令牌一直占着连接。
"""

import asyncio
import contextlib
import logging

from fastapi import APIRouter, HTTPException
from starlette import status
from starlette.websockets import WebSocket, WebSocketDisconnect

from atguigu.app.schemas import CurrentUser
from atguigu.app.services.auth import decode_token
from atguigu.infrastructure.redis import redis_client

logger = logging.getLogger(__name__)
router = APIRouter()

# 建立连接后，等客户端发来令牌的最长时间（秒）
AUTH_TIMEOUT_SECONDS = 10


async def _authenticate(websocket: WebSocket) -> CurrentUser | None:
    """读取第一帧 ``{"token": "..."}`` 并解析出用户；任何一步失败都关闭连接（1008）并返回 None。

    1008 是 WebSocket 标准里的"违反策略"关闭码，前端据此知道是认证问题，不必无限重连。
    """
    try:
        frame = await asyncio.wait_for(websocket.receive_json(), timeout=AUTH_TIMEOUT_SECONDS)
        user = decode_token(frame["token"])
    except WebSocketDisconnect:
        return None  # 客户端自己断开了，没必要再关
    except (TimeoutError, KeyError, TypeError, ValueError, HTTPException):
        # 超时 / 没有 token 字段 / 帧不是对象 / 不是合法 JSON / 令牌无效或过期
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="未获取到有效的用户身份")
        return None
    if user.role == "admin":  # SPEC-02 §2.4：管理员不允许连接
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="该角色不允许建立实时连接")
        return None
    return user


@router.websocket("/api/v1/realtime")
async def realtime_endpoint(websocket: WebSocket) -> None:
    """建立实时推送连接。流程见文件开头的协议图。"""
    await websocket.accept()

    user = await _authenticate(websocket)
    if user is None:
        return

    # 学员订阅自己的频道，客服统一订阅 staff 频道（SPEC-01 §4.2）
    channel = user.user_id if user.role == "user" else "staff"

    # 每个连接一个独立的订阅对象，离开 async with 时自动退订并释放连接
    async with redis_client.pubsub() as pubsub:
        await pubsub.subscribe(channel)
        # 先订阅、再告诉客户端"已连接"：客户端一收到 connected 就保证之后的事件不会漏
        await websocket.send_json({"event_type": "connected"})

        async def forward_events() -> None:
            """任务 1：把 Redis 收到的事件原样转发给浏览器。"""
            async for item in pubsub.listen():
                # listen() 还会产出"订阅成功"之类的控制包，只转发真正的消息
                if item["type"] == "message":
                    await websocket.send_text(item["data"])

        async def wait_for_disconnect() -> None:
            """任务 2：不停读客户端发来的帧（心跳等），客户端断开时这里抛异常，任务结束。"""
            while True:
                await websocket.receive_text()

        # 两个任务并发跑，任何一个结束（多半是客户端断开）就收工
        tasks = [asyncio.create_task(forward_events()), asyncio.create_task(wait_for_disconnect())]
        _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        # 等所有任务真正结束；return_exceptions=True 让任务里的异常（如断开）不再向外抛
        await asyncio.gather(*tasks, return_exceptions=True)

    # 服务端主动结束时（如 forward 出错）确保连接被关闭；已经关闭则忽略
    with contextlib.suppress(RuntimeError):
        await websocket.close()
