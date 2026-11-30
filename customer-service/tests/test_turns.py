"""轮次状态机测试：SPEC-04 §2 的 T1 ~ T6，以及领取规则、请求体组装、并发、崩溃恢复。

不启动 Worker，而是在测试里按 Worker 的方式手动调用 ``claim_turn`` / ``finish_turn``，
这样每一步状态都能精确断言。和 Worker 一样，同一个轮次的领取和结算要用**同一个**数据库会话
（轮次对象属于这个会话，改它的状态才会被保存）。
"""

import asyncio
import uuid
from datetime import timedelta

from sqlalchemy import func, select, update

from atguigu.app.models.models import (
    Conversation,
    ConversationTurn,
    Handoff,
    Message,
    RealtimeEvent,
)
from atguigu.app.services.admin import HandoffService
from atguigu.app.services.chat import AI_ERROR_CONTENT, HISTORY_LIMIT, ChatService
from atguigu.common.settings import get_settings
from atguigu.common.utils import get_uid, get_utcnow
from atguigu.infrastructure.db import async_session_factory
from tests.conftest import auth

SEND = "/api/v1/chat/messages"
ANSWER = {"reply_type": "ANSWER", "text": "您好，有什么可以帮您？", "page_action": None, "choices": None}
HANDOFF = {
    "reply_type": "REQUEST_HANDOFF",
    "text": "正在为您转接人工客服。",
    "handoff_summary": "学员要求退费，对金额有异议。",
}


async def send(api, text: str, user: str = "user_001") -> None:
    body = {"message_id": f"msg_{uuid.uuid4().hex}", "type": "text", "content": {"text": text}}
    assert (await api.post(SEND, json=body, headers=auth(user))).status_code == 204


async def expire_collecting(session) -> None:
    """让所有 COLLECTING 轮次的合并窗口立刻到期（省得每个测试都真的等 800ms）。"""
    await session.execute(
        update(ConversationTurn)
        .where(ConversationTurn.status == "COLLECTING")
        .values(collect_until=get_utcnow() - timedelta(seconds=1))
    )
    await session.commit()


async def run_turn(*, result=None, error=None) -> ConversationTurn | None:
    """像 AI Worker 一样处理一个轮次：领取 → 用给定的结果结算。没有可领取的返回 None。"""
    async with async_session_factory() as s:
        service = ChatService(s)
        claimed = await service.claim_turn()
        if claimed is None:
            return None
        turn, _payload, _user = claimed
        await service.finish_turn(turn, result, error)
        return turn


async def reload(session, model, **where):
    """重新从库里读，返回匹配的全部行。

    接口、Worker 是在别的会话里改的数据，而本会话可能缓存着之前读出的旧对象。
    ``populate_existing=True`` 让查询用数据库里的最新值覆盖这些旧对象的属性；
    不用 ``expire_all()``，因为它会让之前读出的**所有**对象失效，之后再访问它们的属性在异步下会报错。
    """
    stmt = select(model).execution_options(populate_existing=True)
    for key, value in where.items():
        stmt = stmt.where(getattr(model, key) == value)
    return (await session.scalars(stmt)).all()


async def all_messages(session) -> list[Message]:
    stmt = select(Message).order_by(Message.id).execution_options(populate_existing=True)
    return list((await session.scalars(stmt)).all())


async def all_events(session) -> list[RealtimeEvent]:
    stmt = select(RealtimeEvent).order_by(RealtimeEvent.id).execution_options(populate_existing=True)
    return list((await session.scalars(stmt)).all())


# ═════════════════ T1：收集窗口 ═════════════════


async def test_t1_collect_window_defaults_to_800ms(api, session):
    """T1：新轮次的 collect_until = 创建时间 + 800ms（SPEC-01 §6.2 的默认值）。"""
    assert get_settings().message_merge_delay_ms == 800
    await send(api, "你好")
    (turn,) = await reload(session, ConversationTurn)
    assert turn.status == "COLLECTING"
    assert timedelta(milliseconds=700) < turn.collect_until - turn.created_at < timedelta(milliseconds=900)


async def test_t1_later_messages_do_not_extend_the_window(api, session):
    """后到的消息复用同一个轮次，且不会延长它的截止时间（否则学员一直发就永远等不到回复）。"""
    await send(api, "一")
    (first,) = await reload(session, ConversationTurn)
    deadline = first.collect_until
    await send(api, "二")
    (second,) = await reload(session, ConversationTurn)
    assert second.id == first.id and second.collect_until == deadline


# ═════════════════ T2：领取与请求体组装 ═════════════════


async def test_t2_claim_only_after_window_expires(api, session):
    """窗口没到期不能领；到期后领到：状态 RUNNING、attempts=1、快照 = 最新一条学员消息的 id。"""
    await send(api, "第一句")
    await send(api, "第二句")
    async with async_session_factory() as s:
        assert await ChatService(s).claim_turn() is None  # 还在合并窗口内

    await expire_collecting(session)
    async with async_session_factory() as s:
        turn, payload, user_id = await ChatService(s).claim_turn()
        assert (turn.status, turn.attempts, user_id) == ("RUNNING", 1, "user_001")
        last_user_message_id = await s.scalar(select(func.max(Message.id)))
        assert turn.snapshot_message_id == last_user_message_id
        assert [m["content"]["text"] for m in payload["messages"]] == ["第一句", "第二句"]
        assert payload["history"] == []
        assert payload["conversation_id"].startswith("conv_")


async def test_payload_messages_are_after_last_reply_and_history_is_capped(session):
    """请求体组装规则（SPEC-04 §2）：
    messages = 上一条**非学员**消息之后的全部学员消息；history = 这批消息之前最多 30 条，按时间正序。

    造数据：会话里有 40 条旧消息（学员 / AI 交替），然后是一条 AI 回复，再然后 3 条学员消息。
    """
    conv = Conversation(id=get_uid("conv"), user_id="user_001", mode="AI")
    session.add(conv)
    await session.flush()
    for i in range(40):
        session.add(
            Message(
                message_id=f"m_old_{i:02d}",
                conversation_id=conv.id,
                role="USER" if i % 2 == 0 else "AI",
                message_type="text",
                content={"text": f"旧消息{i:02d}"},
            )
        )
    session.add(Message(message_id="m_reply", conversation_id=conv.id, role="AI", message_type="text",
                        content={"text": "最近一条 AI 回复"}))  # fmt: skip
    for i in range(3):
        session.add(Message(message_id=f"m_cur_{i}", conversation_id=conv.id, role="USER",
                            message_type="text", content={"text": f"本轮第{i + 1}句"}))  # fmt: skip
    session.add(
        ConversationTurn(id=get_uid("turn"), conversation_id=conv.id, status="COLLECTING",
                         collect_until=get_utcnow() - timedelta(seconds=1))
    )
    await session.commit()

    async with async_session_factory() as s:
        _turn, payload, _ = await ChatService(s).claim_turn()
    assert [m["content"]["text"] for m in payload["messages"]] == ["本轮第1句", "本轮第2句", "本轮第3句"]
    history = payload["history"]
    assert len(history) == HISTORY_LIMIT == 30
    # 历史是"本轮之前最近的 30 条"并按时间正序：最后一条是 AI 回复，第一条是旧消息 11（共 41 条取后 30）
    assert history[-1]["content"]["text"] == "最近一条 AI 回复"
    assert history[0]["content"]["text"] == "旧消息11"
    assert history[0]["role"] == "AI" and history[1]["role"] == "USER"
    assert set(history[0]) == {"role", "type", "content"}


async def test_claim_skips_conversations_with_a_running_turn(api, session):
    """修正老师版的隐患：RUNNING 期间学员又发消息会新建 COLLECTING 轮次，
    此时不能再领它（否则同一会话出现两个 RUNNING，违反唯一索引）；等当前 RUNNING 结算后才能领。"""
    await send(api, "第一句")
    await expire_collecting(session)
    async with async_session_factory() as s1:
        service1 = ChatService(s1)
        turn1, _, _ = await service1.claim_turn()  # turn1 进入 RUNNING

        await send(api, "AI 还在想的时候我又说了一句")
        await expire_collecting(session)
        async with async_session_factory() as s2:
            assert await ChatService(s2).claim_turn() is None  # 有 RUNNING，不领新轮次

        await service1.finish_turn(turn1, ANSWER, None)  # 结算：被取代 (T3)

    async with async_session_factory() as s3:
        turn2, payload, _ = await ChatService(s3).claim_turn()
        # 第二轮包含两条学员消息：第一轮的结果被丢弃、没有产生 AI 回复，所以"上一条非学员消息"仍不存在
        assert [m["content"]["text"] for m in payload["messages"]] == ["第一句", "AI 还在想的时候我又说了一句"]
        assert turn2.id != turn1.id


async def test_claim_discards_turns_that_should_not_run(api, session):
    """领到的轮次如果会话已不是 AI 模式（比如已转人工排队），或没有待处理消息，直接作废并返回 None，
    不会让 AI 去回复正在等客服的学员。"""
    await send(api, "你好")
    await session.execute(update(Conversation).values(mode="QUEUED"))
    await session.commit()
    await expire_collecting(session)
    async with async_session_factory() as s:
        assert await ChatService(s).claim_turn() is None
    (turn,) = await reload(session, ConversationTurn)
    assert turn.status == "SUPERSEDED"


# ═════════════════ T3：被取代 ═════════════════


async def test_t3_superseded_when_user_spoke_again(api, session):
    """T3：AI 运行期间学员又说话了 → 本轮结果丢弃（SUPERSEDED）：不存 AI 消息、不推送事件；
    新消息已经排了新的 COLLECTING 轮次。"""
    await send(api, "第一句")
    await expire_collecting(session)
    async with async_session_factory() as s:
        service = ChatService(s)
        turn, _, _ = await service.claim_turn()
        await send(api, "第二句")  # 运行期间学员又发了一条
        await service.finish_turn(turn, ANSWER, None)

    turns = {t.status for t in await reload(session, ConversationTurn)}
    assert turns == {"SUPERSEDED", "COLLECTING"}
    assert [m.role for m in await all_messages(session)] == ["USER", "USER"]  # 没有 AI 消息
    assert await all_events(session) == []


async def test_t3_superseded_also_applies_to_failures(api, session):
    """被取代优先于失败处理：运行期间学员又说话了，即使这次调用失败也不重试、不报错，直接作废。"""
    await send(api, "第一句")
    await expire_collecting(session)
    async with async_session_factory() as s:
        service = ChatService(s)
        turn, _, _ = await service.claim_turn()
        await send(api, "第二句")
        await service.finish_turn(turn, None, RuntimeError("ai down"))
    assert {t.status for t in await reload(session, ConversationTurn)} == {"SUPERSEDED", "COLLECTING"}
    assert [m.role for m in await all_messages(session)] == ["USER", "USER"]


# ═════════════════ T4 / T5：失败重试与最终失败 ═════════════════


async def test_t4_failure_retries_after_delay(api, session):
    """T4：失败且 attempts < 3 → 回到 COLLECTING，collect_until 推迟「重试等待」秒（测试环境配置为 1 秒）；
    没有向学员发任何消息。"""
    await send(api, "你好")
    await expire_collecting(session)
    before = get_utcnow()
    turn = await run_turn(error=RuntimeError("ai down"))
    assert (turn.status, turn.attempts) == ("COLLECTING", 1)
    retry_delay = timedelta(seconds=get_settings().ai_worker_retry_delay_seconds)
    assert before + retry_delay - timedelta(milliseconds=200) < turn.collect_until < get_utcnow() + retry_delay
    assert [m.role for m in await all_messages(session)] == ["USER"]
    assert await all_events(session) == []


async def test_t5_failed_after_max_attempts_replies_with_error(api, session):
    """T5：连续失败 3 次 → FAILED，保存并推送一条"AI 服务不可用，请稍后重试。"；
    前两次失败不产生消息。"""
    await send(api, "你好")
    for attempt in (1, 2, 3):
        await expire_collecting(session)
        turn = await run_turn(error=RuntimeError("ai down"))
        assert turn.attempts == attempt
    assert turn.status == "FAILED"
    ai_messages = [m for m in await all_messages(session) if m.role == "AI"]
    assert len(ai_messages) == 1 and ai_messages[0].content == AI_ERROR_CONTENT
    assert AI_ERROR_CONTENT["text"] == "AI 服务不可用，请稍后重试。"
    (event,) = await all_events(session)
    assert event.target == "user_001" and event.data["content"] == AI_ERROR_CONTENT


# ═════════════════ T6：成功 ═════════════════


async def test_t6_success_saves_reply_and_notifies_student_only(api, session):
    """T6：成功 → COMPLETED；AI 回复原样存库（reply_type、text 等）；只推给学员，不推给客服；会话仍是 AI 模式。"""
    await send(api, "你好")
    await expire_collecting(session)
    turn = await run_turn(result=ANSWER)
    assert turn.status == "COMPLETED"

    ai_message = (await all_messages(session))[-1]
    assert (ai_message.role, ai_message.message_type, ai_message.content) == ("AI", "text", ANSWER)
    (event,) = await all_events(session)
    assert event.target == "user_001"
    assert event.data["event_type"] == "message" and event.data["role"] == "AI"
    assert event.data["conversation_mode"] == "AI" and event.data["message_id"] == ai_message.message_id
    assert (await reload(session, Conversation))[0].mode == "AI"
    assert await reload(session, Handoff) == []


async def test_c3_request_handoff_creates_ticket_and_queues(api, session):
    """C3：AI 返回 REQUEST_HANDOFF → COMPLETED；建 WAITING 工单（带摘要）；会话 → QUEUED；
    这条 AI 回复同时推给学员和客服（让客服看到转人工的那句话）。"""
    await send(api, "我要转人工")
    await expire_collecting(session)
    turn = await run_turn(result=HANDOFF)
    assert turn.status == "COMPLETED"

    (conv,) = await reload(session, Conversation)
    (handoff,) = await reload(session, Handoff)
    assert conv.mode == "QUEUED"
    assert (handoff.status, handoff.summary, handoff.staff_id) == ("WAITING", HANDOFF["handoff_summary"], None)
    assert (handoff.conversation_id, handoff.user_id) == (conv.id, "user_001")
    events = await all_events(session)
    assert sorted(e.target for e in events) == ["staff", "user_001"]
    assert all(e.data["conversation_mode"] == "QUEUED" and e.data["content"] == HANDOFF for e in events)


async def test_handoff_without_summary_falls_back_to_text(api, session):
    """AI 没给 handoff_summary 时，用回复文字当摘要，保证工单摘要不为空。"""
    await send(api, "转人工")
    await expire_collecting(session)
    await run_turn(result={"reply_type": "REQUEST_HANDOFF", "text": "转接中"})
    (handoff,) = await reload(session, Handoff)
    assert handoff.summary == "转接中"


async def test_h1_no_duplicate_open_handoff(api, session):
    """H1：会话已有未结束的工单时不重复创建（create_handoff 返回 None）。"""
    await send(api, "转人工")
    await expire_collecting(session)
    await run_turn(result=HANDOFF)
    (conv,) = await reload(session, Conversation)
    async with async_session_factory() as s:
        conversation = await s.get(Conversation, conv.id)
        assert await HandoffService(s).create_handoff(conversation, "再来一张") is None
    assert len(await reload(session, Handoff)) == 1


# ═════════════════ 并发保护 ═════════════════


async def test_concurrent_first_messages_create_one_conversation(api, session):
    """同一学员的 5 个请求同时到达（模拟两个标签页同时发消息）：只建一个会话、一个 COLLECTING 轮次，
    5 条消息一条不丢。靠部分唯一索引拦截重复创建，冲突的请求回滚后重试。"""
    await asyncio.gather(*(send(api, f"并发消息{i}") for i in range(5)))
    assert len(await reload(session, Conversation)) == 1
    assert len(await all_messages(session)) == 5
    assert len([t for t in await reload(session, ConversationTurn) if t.status == "COLLECTING"]) == 1


async def test_concurrent_same_message_id_is_stored_once(api, session):
    """同一个 message_id 同时提交 5 次：只存一条，请求都返回 204。"""
    body = {"message_id": "msg_same", "type": "text", "content": {"text": "重复提交"}}
    responses = await asyncio.gather(*(api.post(SEND, json=body, headers=auth()) for _ in range(5)))
    assert {r.status_code for r in responses} == {204}
    assert len(await all_messages(session)) == 1


async def test_concurrent_history_requests_create_one_conversation(api, session):
    """两个标签页同时第一次打开聊天窗口：只建一个会话，两个请求都成功。"""
    responses = await asyncio.gather(*(api.get("/api/v1/chat/history", headers=auth()) for _ in range(4)))
    assert {r.status_code for r in responses} == {200}
    assert len({r.json()["conversation_id"] for r in responses}) == 1
    assert len(await reload(session, Conversation)) == 1


# ═════════════════ 崩溃恢复 ═════════════════


async def test_recover_orphan_running_turn(api, session):
    """进程在 AI 调用中途被杀，轮次永远停在 RUNNING，该学员的 AI 对话就此卡死。
    启动时恢复：RUNNING → COLLECTING 并立即可领取；恢复后能正常处理。"""
    await send(api, "你好")
    await expire_collecting(session)
    async with async_session_factory() as s:
        await ChatService(s).claim_turn()  # 领取后"进程崩溃"，没有结算

    async with async_session_factory() as s:
        assert await ChatService(s).recover_orphan_turns() == 1
    (turn,) = await reload(session, ConversationTurn)
    assert turn.status == "COLLECTING"
    done = await run_turn(result=ANSWER)
    assert done.status == "COMPLETED"


async def test_recover_orphan_with_newer_collecting_turn_is_superseded(api, session):
    """遗留的 RUNNING 轮次，如果学员后来又发了消息（已有新的 COLLECTING 轮次），旧轮次直接作废，
    不然两个轮次都变 COLLECTING 会违反唯一索引。"""
    await send(api, "第一句")
    await expire_collecting(session)
    async with async_session_factory() as s:
        await ChatService(s).claim_turn()
    await send(api, "第二句")
    async with async_session_factory() as s:
        assert await ChatService(s).recover_orphan_turns() == 1
    assert sorted(t.status for t in await reload(session, ConversationTurn)) == ["COLLECTING", "SUPERSEDED"]


async def test_recover_with_nothing_to_do(session):
    """没有遗留轮次时恢复返回 0，不改任何数据。"""
    async with async_session_factory() as s:
        assert await ChatService(s).recover_orphan_turns() == 0
