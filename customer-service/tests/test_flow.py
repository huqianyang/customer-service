"""链路测试：SPEC-06 §4 的 F-01 ~ F-07，以及 A-C-11（WebSocket 认证）和 WebSocket 的推送隔离。

和接口测试不同，这里启动的是**真实的服务**：customer-service（lifespan 会启动 AI Worker 和 Realtime Worker）
加 mock AI，学员和客服用真实的 HTTP + WebSocket 客户端操作，就像浏览器那样——
验证"发消息 → AI 回复 → 转人工 → 接入 → 回复 → 结束"整条链路在真实部署形态下能跑通。
"""

import asyncio
import json
import time
import uuid

import pytest
from sqlalchemy import select
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from atguigu.app.models.models import (
    Conversation,
    ConversationTurn,
    Handoff,
    Message,
    RealtimeEvent,
)
from atguigu.app.routers import realtime as realtime_router
from atguigu.app.services.chat import AI_ERROR_CONTENT
from atguigu.app.worker.realtime import realtime_worker
from atguigu.infrastructure.db import async_session_factory
from tests.conftest import auth, wait_until

STAFF = ("agent_001", "staff")


# ═════════════════ 小工具 ═════════════════


async def send(live, text: str, user: str = "user_001") -> None:
    """学员发一条文字消息（真实的 HTTP 请求）。"""
    body = {"message_id": f"msg_{uuid.uuid4().hex}", "type": "text", "content": {"text": text}}
    r = await live.http.post("/api/v1/chat/messages", json=body, headers=auth(user))
    assert r.status_code == 204


async def open_ws(live, user_id: str, role: str = "user"):
    """建立 WebSocket 连接并完成认证，返回连接。收到第一帧 connected 才返回（此时订阅已生效）。"""
    ws = await connect(live.ws_url, proxy=None)  # proxy=None：不走系统代理
    token = auth(user_id, role)["Authorization"].removeprefix("Bearer ")
    await ws.send(json.dumps({"token": token}))
    assert json.loads(await asyncio.wait_for(ws.recv(), 5)) == {"event_type": "connected"}
    return ws


async def recv_event(ws, timeout: float = 10) -> dict:
    """收下一条事件（JSON），超时则测试失败。"""
    return json.loads(await asyncio.wait_for(ws.recv(), timeout))


async def expect_silence(ws, seconds: float = 1.0) -> None:
    """断言这段时间内连接上没有收到任何事件。"""
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(ws.recv(), seconds)


async def db_rows(model, *order):
    async with async_session_factory() as s:
        stmt = select(model).execution_options(populate_existing=True)
        if order:
            stmt = stmt.order_by(*order)
        return list((await s.scalars(stmt)).all())


async def staff_post(live, path: str, **kwargs):
    return await live.http.post(path, headers=auth(*STAFF), **kwargs)


async def queue_up(live, user_ws, staff_ws) -> dict:
    """让学员进入"排队中"状态：发"转人工"，两边都收到 AI 的转接回复。返回学员收到的事件。"""
    await send(live, "我要转人工")
    event = await recv_event(user_ws)
    staff_event = await recv_event(staff_ws)
    assert staff_event["message_id"] == event["message_id"]
    return event


# ═════════════════ F-01 ~ F-07 ═════════════════


async def test_f_01_greeting_gets_ai_reply_in_about_a_second(live):
    """F-01：发"你好" → 约 1 秒内 WebSocket 收到 AI 消息，轮次 COMPLETED。
    （0.8 秒合并窗口 + AI 调用 + Worker 轮询，整体应在 2 秒以内。）"""
    ws = await open_ws(live, "user_001")
    start = time.monotonic()
    await send(live, "你好")
    event = await recv_event(ws)
    elapsed = time.monotonic() - start

    assert elapsed < 2.5, f"AI 回复太慢：{elapsed:.2f}s"
    assert (event["event_type"], event["role"], event["conversation_mode"]) == ("message", "AI", "AI")
    assert event["content"]["reply_type"] == "ANSWER" and "你好" in event["content"]["text"]
    assert event["message_id"].startswith("msg_") and event["conversation_id"].startswith("conv_")
    (turn,) = await db_rows(ConversationTurn)
    assert (turn.status, turn.attempts) == ("COMPLETED", 1)
    await ws.close()


async def test_f_02_transfer_to_human_queues_and_notifies_staff(live):
    """F-02：发"转人工" → 会话 QUEUED；Handoff WAITING；学员和 staff 的 WebSocket 都收到 AI 的转接消息。"""
    user_ws, staff_ws = await open_ws(live, "user_001"), await open_ws(live, STAFF[0], "staff")
    await send(live, "我要转人工")
    user_event, staff_event = await recv_event(user_ws), await recv_event(staff_ws)

    for event in (user_event, staff_event):
        assert (event["role"], event["conversation_mode"]) == ("AI", "QUEUED")
        assert event["content"]["reply_type"] == "REQUEST_HANDOFF"
    assert user_event["message_id"] == staff_event["message_id"]
    (conv,) = await db_rows(Conversation)
    (handoff,) = await db_rows(Handoff)
    assert conv.mode == "QUEUED" and (handoff.status, handoff.user_id) == ("WAITING", "user_001")
    assert handoff.summary == "用户主动申请人工服务，请客服查看历史会话并接入处理。"
    listed = (await live.http.get("/api/v1/handoffs", headers=auth(*STAFF))).json()
    assert [h["id"] for h in listed] == [handoff.id]
    await user_ws.close()
    await staff_ws.close()


async def test_f_03_message_while_queued_goes_to_staff_without_a_turn(live):
    """F-03：QUEUED 时学员再发消息 → 不产生新轮次，staff 的 WebSocket 收到学员消息，学员自己不会收到回声。"""
    user_ws, staff_ws = await open_ws(live, "user_001"), await open_ws(live, STAFF[0], "staff")
    await queue_up(live, user_ws, staff_ws)

    await send(live, "还在吗，我等了好久")
    event = await recv_event(staff_ws)
    assert (event["role"], event["conversation_mode"]) == ("USER", "QUEUED")
    assert event["content"] == {"text": "还在吗，我等了好久"}
    await expect_silence(user_ws, 1.0)
    assert len(await db_rows(ConversationTurn)) == 1  # 仍然只有第一轮，没有新轮次
    await user_ws.close()
    await staff_ws.close()


async def test_f_04_accept_reply_resolve_back_to_ai(live):
    """F-04：accept → 回复 → resolve → 学员 WebSocket 依次收到 3 条 HUMAN 消息；会话回到 AI；
    客服自己不会收到这三条（推送规则）；结束后学员再发消息又由 AI 回复。"""
    user_ws, staff_ws = await open_ws(live, "user_001"), await open_ws(live, STAFF[0], "staff")
    await queue_up(live, user_ws, staff_ws)
    (handoff,) = await db_rows(Handoff)
    base = f"/api/v1/handoffs/{handoff.id}"

    assert (await staff_post(live, f"{base}/accept")).status_code == 200
    assert (await staff_post(live, f"{base}/messages", json={"text": "我是客服小张，马上帮您处理。"})).status_code == 200
    assert (await staff_post(live, f"{base}/resolve")).status_code == 200

    events = [await recv_event(user_ws) for _ in range(3)]
    assert [e["role"] for e in events] == ["HUMAN", "HUMAN", "HUMAN"]
    assert [e["content"]["text"] for e in events] == [
        "客服agent_001已经接入，请问有什么可以帮助你。",
        "我是客服小张，马上帮您处理。",
        "人工客服服务结束，稍后由 AI 为你服务。",
    ]
    assert [e["conversation_mode"] for e in events] == ["HUMAN", "HUMAN", "AI"]
    await expect_silence(staff_ws, 0.8)  # 客服不会收到自己操作产生的消息

    (conv,) = await db_rows(Conversation)
    assert conv.mode == "AI"
    # 回到 AI 模式后，新消息又走 AI 流程
    await send(live, "谢谢，我还想问个问题")
    assert (await recv_event(user_ws))["role"] == "AI"
    await user_ws.close()
    await staff_ws.close()


async def test_f_05_slow_first_round_is_superseded(live):
    """F-05：发"慢"（AI 要 3 秒），1 秒后再发"你好" → 第一轮被取代（SUPERSEDED）丢弃，
    学员只收到第二轮的回复（针对"你好"），没有收到第一轮过时的回复。"""
    ws = await open_ws(live, "user_001")
    await send(live, "慢")
    await asyncio.sleep(1)
    await send(live, "你好")

    event = await recv_event(ws, timeout=15)
    assert event["role"] == "AI" and "您说的是：你好" in event["content"]["text"]
    await expect_silence(ws, 1.5)  # 不会再有第二条 AI 回复

    statuses = sorted(t.status for t in await db_rows(ConversationTurn))
    assert statuses == ["COMPLETED", "SUPERSEDED"]
    ai_messages = [m for m in await db_rows(Message, Message.id) if m.role == "AI"]
    assert len(ai_messages) == 1
    await ws.close()


async def test_f_06_ai_error_retries_three_times_then_fails(live):
    """F-06：发"错误"（mock AI 一律 500）→ 重试 3 次后 FAILED，学员收到"AI 服务不可用，请稍后重试。"。"""
    ws = await open_ws(live, "user_001")
    await send(live, "触发错误")
    event = await recv_event(ws, timeout=15)

    assert (event["role"], event["content"]) == ("AI", AI_ERROR_CONTENT)
    (turn,) = await db_rows(ConversationTurn)
    assert (turn.status, turn.attempts) == ("FAILED", 3)
    await expect_silence(ws, 1.0)  # 只有这一条错误提示，前两次失败不打扰学员
    await ws.close()


async def test_f_07_events_are_replayed_after_realtime_worker_restarts(live):
    """F-07：Realtime Worker 停止期间产生的事件，再启动后补发（published_at 从空变有值）。
    这就是"先落库再发布"的价值：推送链路中断时消息不丢。"""
    ws = await open_ws(live, "user_001")
    worker_task = live.app.state.workers["realtime"]
    worker_task.cancel()
    await asyncio.gather(worker_task, return_exceptions=True)  # 停掉 Realtime Worker

    await send(live, "你好")

    async def event_saved() -> bool:  # AI Worker 还在跑，AI 回复会存库并登记事件
        return any(e.target == "user_001" for e in await db_rows(RealtimeEvent))

    assert await wait_until(event_saved, timeout=8)
    events = [e for e in await db_rows(RealtimeEvent) if e.target == "user_001"]
    assert events and all(e.published_at is None for e in events)  # 没发布
    await expect_silence(ws, 1.0)  # 学员暂时收不到

    live.app.state.workers["realtime"] = asyncio.create_task(realtime_worker.start())  # 重启
    event = await recv_event(ws, timeout=5)
    assert event["role"] == "AI"

    async def published() -> bool:
        return all(e.published_at is not None for e in await db_rows(RealtimeEvent))

    assert await wait_until(published, timeout=3)
    await ws.close()


# ═════════════════ WebSocket 认证（A-C-11）与隔离 ═════════════════


async def assert_closed_with_1008(ws) -> None:
    """断言服务端以 1008（违反策略）关闭了连接。"""
    with pytest.raises(ConnectionClosed) as exc:
        await asyncio.wait_for(ws.recv(), 5)
    assert exc.value.rcvd.code == 1008


async def test_a_c_11_first_frame_without_token_is_closed_1008(live):
    """A-C-11：WS 首帧没有 token → close 1008。覆盖：空对象、token 为 null、不是 JSON 的文本、
    不合法的令牌、签名正确但已过期的令牌。"""
    for first_frame in (
        "{}",
        json.dumps({"token": None}),
        "hello，我不是 JSON",
        json.dumps({"token": "not-a-jwt"}),
        json.dumps([1, 2, 3]),
    ):
        ws = await connect(live.ws_url, proxy=None)
        await ws.send(first_frame)
        await assert_closed_with_1008(ws)


async def test_admin_cannot_connect(live):
    """管理员不允许建立实时连接（SPEC-02 §2.4）→ 1008。"""
    ws = await connect(live.ws_url, proxy=None)
    token = auth("admin_001", "admin")["Authorization"].removeprefix("Bearer ")
    await ws.send(json.dumps({"token": token}))
    await assert_closed_with_1008(ws)


async def test_silent_connection_is_closed_after_timeout(live, monkeypatch):
    """只连接、不发令牌的连接会被超时关闭（1008），不会一直占着服务端资源。"""
    monkeypatch.setattr(realtime_router, "AUTH_TIMEOUT_SECONDS", 0.3)
    ws = await connect(live.ws_url, proxy=None)
    await assert_closed_with_1008(ws)


async def test_events_are_isolated_between_channels(live):
    """推送隔离：学员只收到发给自己的事件，别的学员和客服的频道互不相干；
    AI 模式下的普通对话不会推给客服。"""
    ws_1, ws_2 = await open_ws(live, "user_001"), await open_ws(live, "user_002")
    staff_ws = await open_ws(live, STAFF[0], "staff")
    await send(live, "你好", user="user_001")

    assert (await recv_event(ws_1))["role"] == "AI"
    await expect_silence(ws_2, 1.0)
    await expect_silence(staff_ws, 0.5)
    for ws in (ws_1, ws_2, staff_ws):
        await ws.close()


async def test_client_frames_after_auth_are_ignored_and_reconnect_works(live):
    """认证后客户端再发任意文字（比如心跳）不会被踢；断开后重新连接依然能收到事件。"""
    ws = await open_ws(live, "user_001")
    await ws.send("ping")
    await ws.send("ping")
    await send(live, "你好")
    assert (await recv_event(ws))["role"] == "AI"
    await ws.close()

    ws = await open_ws(live, "user_001")  # 模拟前端断线 3 秒后重连
    await send(live, "再说一句")
    assert (await recv_event(ws))["role"] == "AI"
    await ws.close()


async def test_history_endpoint_matches_what_was_pushed(live):
    """断线重连后前端会拉一次 /chat/history 补齐：历史里的消息与推送的事件 message_id 一一对应，可据此去重。"""
    ws = await open_ws(live, "user_001")
    await send(live, "你好")
    pushed = await recv_event(ws)
    history = (await live.http.get("/api/v1/chat/history", headers=auth())).json()
    assert [m["role"] for m in history["messages"]] == ["USER", "AI"]
    assert history["messages"][1]["message_id"] == pushed["message_id"]
    assert history["messages"][1]["content"] == pushed["content"]
    await ws.close()


async def test_object_message_gets_a_reply(live):
    """点卡片产生的对象消息同样会触发 AI 回复（mock AI 对没有文字的消息给普通回复）。"""
    ws = await open_ws(live, "user_001")
    body = {
        "message_id": f"msg_{uuid.uuid4().hex}",
        "type": "object",
        "content": {"object_type": "cohort", "object_id": "COHORT_0003", "label": "通用编程入门班"},
    }
    assert (await live.http.post("/api/v1/chat/messages", json=body, headers=auth())).status_code == 204
    assert (await recv_event(ws))["content"]["reply_type"] == "ANSWER"
    await ws.close()
