"""实时事件与 Realtime Worker 测试：事件内容、推送规则、发布到 Redis、至少投递一次、Worker 不会因异常死亡。

SPEC-02 §2.4（事件字段与推送规则）、SPEC-01 §4.2（先落库再发布）。
发布用的是真实的 Redis（测试用 1 号库）：测试里订阅频道，再手动调用 Worker 的 ``pull_next_event``。
"""

import asyncio
import json

import pytest
from sqlalchemy import select

from atguigu.app.models.models import Conversation, Message, RealtimeEvent
from atguigu.app.services.realtime import RealtimeService, message_payload
from atguigu.app.worker import realtime as realtime_module
from atguigu.app.worker.realtime import RealtimeWorker, realtime_worker
from atguigu.common.utils import get_uid, get_utcnow
from atguigu.infrastructure.db import async_session_factory
from atguigu.infrastructure.redis import redis_client
from tests.conftest import wait_until


async def make_message(session, *, mode: str = "AI", role: str = "AI", user_id: str = "user_001"):
    """造一个会话和一条消息（不登记事件，由测试自己调用 add_event）。"""
    conv = Conversation(id=get_uid("conv"), user_id=user_id, mode=mode)
    session.add(conv)
    await session.flush()
    message = Message(
        message_id=get_uid("msg"),
        conversation_id=conv.id,
        role=role,
        message_type="text",
        content={"reply_type": "ANSWER", "text": "你好"},
        created_at=get_utcnow(),
    )
    session.add(message)
    await session.flush()
    return conv, message


async def all_events(session) -> list[RealtimeEvent]:
    stmt = select(RealtimeEvent).order_by(RealtimeEvent.id).execution_options(populate_existing=True)
    return list((await session.scalars(stmt)).all())


# ═════════════════ 事件内容与推送规则 ═════════════════


async def test_event_data_has_all_spec_fields(session):
    """事件内容（SPEC-02 §2.4）：event_type、message_id、conversation_id、role、content、
    conversation_mode、created_at 齐全；created_at 是北京时间 ISO 字符串。"""
    conv, message = await make_message(session)
    RealtimeService(session).add_event(message, conv, notify_user=True)
    await session.commit()
    (event,) = await all_events(session)
    assert event.target == "user_001" and event.published_at is None
    assert event.data == {
        "event_type": "message",
        "message_id": message.message_id,
        "conversation_id": conv.id,
        "role": "AI",
        "content": message.content,
        "conversation_mode": "AI",
        "created_at": message_payload(message)["created_at"],
    }
    assert event.data["created_at"].endswith("+08:00")


@pytest.mark.parametrize(
    ("notify_user", "notify_staff", "expected_targets"),
    [
        (True, False, ["user_001"]),
        (False, True, ["staff"]),
        (True, True, ["staff", "user_001"]),  # 同一条消息要推给两边时登记两条事件
        (False, False, []),
    ],
)
async def test_targets_follow_notify_flags(session, notify_user, notify_staff, expected_targets):
    """推送目标：学员的频道是 user_id，客服统一是 "staff"；两个开关都关就不登记事件。"""
    conv, message = await make_message(session)
    RealtimeService(session).add_event(message, conv, notify_user=notify_user, notify_staff=notify_staff)
    await session.commit()
    assert [e.target for e in await all_events(session)] == expected_targets


async def test_event_carries_conversation_mode_at_that_moment(session):
    """事件里的 conversation_mode 是登记那一刻的会话模式，前端据此切换界面（如显示"排队中"）。"""
    conv, message = await make_message(session, mode="QUEUED")
    RealtimeService(session).add_event(message, conv, notify_staff=True)
    await session.commit()
    assert (await all_events(session))[0].data["conversation_mode"] == "QUEUED"


async def test_event_is_part_of_the_business_transaction(session):
    """事件随业务事务一起提交或回滚：事务回滚后不会留下"幽灵事件"（先落库的意义）。"""
    conv, message = await make_message(session)
    RealtimeService(session).add_event(message, conv, notify_user=True)
    await session.rollback()
    assert await all_events(session) == []


# ═════════════════ Worker 发布 ═════════════════


async def subscribe(channel: str):
    """订阅一个 Redis 频道，返回 pubsub 对象（订阅确认已收到）。"""
    pubsub = redis_client.pubsub()
    await pubsub.subscribe(channel)
    await pubsub.get_message(timeout=1)  # 吃掉"订阅成功"控制包
    return pubsub


async def next_message(pubsub, timeout: float = 2.0) -> dict | None:
    """从订阅里取下一条真正的消息，超时返回 None。"""
    message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=timeout)
    return json.loads(message["data"]) if message else None


async def test_worker_publishes_event_and_marks_it(session):
    """Worker 取出未发布事件 → 发布到以 target 命名的 Redis 频道（JSON 原文，中文不转义）→ 记录 published_at。
    没有事件时返回 False。"""
    conv, message = await make_message(session)
    RealtimeService(session).add_event(message, conv, notify_user=True)
    await session.commit()

    pubsub = await subscribe("user_001")
    try:
        assert await realtime_worker.pull_next_event() is True
        received = await next_message(pubsub)
        assert received["message_id"] == message.message_id and received["content"]["text"] == "你好"
        (event,) = await all_events(session)
        assert event.published_at is not None
        assert await realtime_worker.pull_next_event() is False  # 已经没有待发布的了
    finally:
        await pubsub.aclose()


async def test_worker_publishes_in_creation_order(session):
    """事件按产生顺序发布（学员才会按"接入 → 回复 → 结束"的顺序收到）。"""
    conv, _ = await make_message(session)
    service = RealtimeService(session)
    for text in ("第一条", "第二条", "第三条"):
        m = Message(message_id=get_uid("msg"), conversation_id=conv.id, role="HUMAN", message_type="text",
                    content={"text": text}, created_at=get_utcnow())  # fmt: skip
        session.add(m)
        service.add_event(m, conv, notify_user=True)
    await session.commit()

    pubsub = await subscribe("user_001")
    try:
        for _ in range(3):
            assert await realtime_worker.pull_next_event() is True
        texts = [(await next_message(pubsub))["content"]["text"] for _ in range(3)]
        assert texts == ["第一条", "第二条", "第三条"]
    finally:
        await pubsub.aclose()


async def test_event_stays_unpublished_when_redis_publish_fails(session, monkeypatch):
    """至少投递一次：Redis 发布失败时事件保持"未发布"，恢复后重新发布，不会丢。"""
    conv, message = await make_message(session)
    RealtimeService(session).add_event(message, conv, notify_user=True)
    await session.commit()

    async def broken_publish(*args, **kwargs):
        raise ConnectionError("redis down")

    with monkeypatch.context() as m:
        m.setattr(redis_client, "publish", broken_publish)
        with pytest.raises(ConnectionError):
            await realtime_worker.pull_next_event()
    assert (await all_events(session))[0].published_at is None  # 仍未发布

    assert await realtime_worker.pull_next_event() is True  # Redis 恢复后补发
    assert (await all_events(session))[0].published_at is not None


async def test_skip_locked_prevents_double_publish(session):
    """FOR UPDATE SKIP LOCKED：事件被一个 Worker 取走（加锁、未提交）时，另一个 Worker 取不到它，
    不会重复发布；第一个提交后事件已发布，第二个也不会再取到。"""
    conv, message = await make_message(session)
    RealtimeService(session).add_event(message, conv, notify_user=True)
    await session.commit()

    async with async_session_factory() as s1, async_session_factory() as s2:
        first = await RealtimeService(s1).next_unpublished()
        assert first is not None
        assert await RealtimeService(s2).next_unpublished() is None  # 被 s1 锁住，跳过
        await RealtimeService(s1).mark_published(first)
    async with async_session_factory() as s3:
        assert await RealtimeService(s3).next_unpublished() is None


# ═════════════════ Worker 循环的健壮性 ═════════════════


async def test_worker_loop_survives_exceptions(monkeypatch):
    """Worker 循环里出现意外异常（如 Redis 暂时连不上）只记日志并退避重试，不会让任务死掉——
    老师版一旦抛异常任务就永久终止，之后再也没有任何实时推送。"""
    monkeypatch.setattr(realtime_module, "ERROR_BACKOFF_SECONDS", 0.01)
    worker = RealtimeWorker()
    calls = 0

    async def flaky_pull() -> bool:
        nonlocal calls
        calls += 1
        if calls <= 2:
            raise ConnectionError("redis down")
        return False

    monkeypatch.setattr(worker, "pull_next_event", flaky_pull)
    monkeypatch.setattr(worker._settings, "realtime_worker_poll_interval_ms", 10)
    task = asyncio.create_task(worker.start())
    try:
        assert await wait_until(lambda: asyncio.sleep(0, calls >= 5), timeout=3)  # 异常之后循环还在继续
        assert not task.done()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_worker_drains_backlog_quickly(session):
    """有积压时 Worker 不睡觉连续发布：10 条事件很快发完。"""
    conv, message = await make_message(session)
    service = RealtimeService(session)
    for _ in range(10):
        service.add_event(message, conv, notify_user=True)
    await session.commit()

    task = asyncio.create_task(realtime_worker.start())
    try:

        async def drained() -> bool:
            events = await all_events(session)
            return all(e.published_at is not None for e in events)

        assert await wait_until(drained, timeout=5)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
