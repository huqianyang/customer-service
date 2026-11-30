"""人工客服与管理接口测试：SPEC-06 A-C-06 ~ A-C-10，以及接入 / 回复 / 结束的状态与推送、并发抢单、运行指标。

数据直接用 ORM 造（会话 + 消息 + 工单），不依赖 AI；接口用 ``api`` 夹具调用。
"""

import asyncio
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

from atguigu.app.models.models import (
    Conversation,
    ConversationTurn,
    Handoff,
    Message,
    RealtimeEvent,
)
from atguigu.common.utils import get_uid, get_utcnow
from tests.conftest import auth

STAFF_1 = ("agent_001", "staff")
STAFF_2 = ("agent_002", "staff")
HANDOFFS = "/api/v1/handoffs"


async def make_handoff(
    session,
    user_id: str = "user_001",
    *,
    status: str = "WAITING",
    staff_id: str | None = None,
    minutes_ago: int = 0,
    summary: str = "学员要求退费，对金额有异议。",
) -> Handoff:
    """造一个转人工场景：会话（模式随工单状态）+ 学员的话 + AI 的转接回复 + 一张工单。"""
    mode = {"WAITING": "QUEUED", "ACTIVE": "HUMAN", "RESOLVED": "AI"}[status]
    conv = Conversation(id=get_uid("conv"), user_id=user_id, mode=mode)
    session.add(conv)
    await session.flush()
    session.add(Message(message_id=get_uid("msg"), conversation_id=conv.id, role="USER", message_type="text",
                        content={"text": "我要转人工"}))  # fmt: skip
    session.add(Message(message_id=get_uid("msg"), conversation_id=conv.id, role="AI", message_type="text",
                        content={"reply_type": "REQUEST_HANDOFF", "text": "正在为您转接人工客服。"}))  # fmt: skip
    handoff = Handoff(
        id=get_uid("handoff"),
        conversation_id=conv.id,
        user_id=user_id,
        summary=summary,
        status=status,
        staff_id=staff_id,
        created_at=get_utcnow() - timedelta(minutes=minutes_ago),
    )
    session.add(handoff)
    await session.commit()
    return handoff


async def fetch(session, model, *where):
    """重新读取（刷新已缓存对象的值），返回全部行。"""
    stmt = select(model).where(*where).execution_options(populate_existing=True)
    return list((await session.scalars(stmt)).all())


async def events(session) -> list[RealtimeEvent]:
    stmt = select(RealtimeEvent).order_by(RealtimeEvent.id).execution_options(populate_existing=True)
    return list((await session.scalars(stmt)).all())


# ═════════════════ 权限（A-C-10） ═════════════════


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", HANDOFFS),
        ("get", f"{HANDOFFS}/handoff_x/messages"),
        ("post", f"{HANDOFFS}/handoff_x/accept"),
        ("post", f"{HANDOFFS}/handoff_x/messages"),
        ("post", f"{HANDOFFS}/handoff_x/resolve"),
    ],
)
async def test_a_c_10_handoff_endpoints_are_staff_only(api, method, path):
    """A-C-10：user token 调客服接口 → 403；管理员（不是客服）也是 403；不带令牌 401。"""
    call = getattr(api, method)
    kwargs = {"json": {"text": "你好"}} if path.endswith("/messages") and method == "post" else {}
    assert (await call(path, **kwargs)).status_code == 401
    for role_args in (("user_001", "user"), ("admin_001", "admin")):
        r = await call(path, headers=auth(*role_args), **kwargs)
        assert r.status_code == 403 and r.json() == {"detail": "当前用户没有接口访问权限"}


async def test_metrics_is_admin_only(api):
    """运行指标只有管理员能看：客服和学员 403。"""
    for role_args in (("agent_001", "staff"), ("user_001", "user")):
        assert (await api.get("/api/v1/admin/metrics", headers=auth(*role_args))).status_code == 403
    assert (await api.get("/api/v1/admin/metrics", headers=auth("admin_001", "admin"))).status_code == 200


# ═════════════════ 工单列表（A-C-06） ═════════════════


async def test_a_c_06_list_only_open_handoffs_in_ascending_order(api, session):
    """A-C-06：staff 查 handoffs → 只含 WAITING / ACTIVE（已结束的不显示），按创建时间升序（先来先服务）。"""
    newest = await make_handoff(session, "user_004", minutes_ago=1)
    oldest = await make_handoff(session, "user_001", minutes_ago=30)
    active = await make_handoff(session, "user_002", status="ACTIVE", staff_id="agent_001", minutes_ago=10)
    await make_handoff(session, "user_003", status="RESOLVED", staff_id="agent_001", minutes_ago=60)

    r = await api.get(HANDOFFS, headers=auth(*STAFF_1))
    assert r.status_code == 200
    data = r.json()
    assert [h["id"] for h in data] == [oldest.id, active.id, newest.id]
    assert [h["status"] for h in data] == ["WAITING", "ACTIVE", "WAITING"]
    assert set(data[0]) == {
        "id", "conversation_id", "user_id", "summary", "status", "staff_id",
        "created_at", "accepted_at", "resolved_at",
    }  # fmt: skip
    assert data[0]["summary"] == "学员要求退费，对金额有异议。" and data[0]["staff_id"] is None
    assert data[1]["staff_id"] == "agent_001"
    assert data[0]["created_at"].endswith("+08:00")


async def test_list_is_empty_without_handoffs(api):
    assert (await api.get(HANDOFFS, headers=auth(*STAFF_1))).json() == []


async def test_handoff_messages_returns_whole_conversation(api, session):
    """工单会话消息：返回该会话从 AI 阶段起的全部消息（按时间顺序），结构与聊天历史一致。"""
    handoff = await make_handoff(session)
    r = await api.get(f"{HANDOFFS}/{handoff.id}/messages", headers=auth(*STAFF_1))
    assert r.status_code == 200
    messages = r.json()["messages"]
    assert [m["role"] for m in messages] == ["USER", "AI"]
    assert messages[1]["content"]["reply_type"] == "REQUEST_HANDOFF"
    assert set(messages[0]) == {"message_id", "conversation_id", "role", "message_type", "content", "created_at"}


# ═════════════════ 接入（A-C-07） ═════════════════


async def test_a_c_07_second_accept_gets_409(api, session):
    """A-C-07：两个顾问先后 accept → 第一个 200，第二个 409（"该工单已经被其他客服接入"）。
    工单记下第一个客服，会话切到人工模式，并给学员发一条接入通知（只推给学员）。"""
    handoff = await make_handoff(session)
    first = await api.post(f"{HANDOFFS}/{handoff.id}/accept", headers=auth(*STAFF_1))
    second = await api.post(f"{HANDOFFS}/{handoff.id}/accept", headers=auth(*STAFF_2))
    assert first.status_code == 200
    assert second.status_code == 409 and second.json() == {"detail": "该工单已经被其他客服接入"}

    (h,) = await fetch(session, Handoff)
    (conv,) = await fetch(session, Conversation)
    assert (h.status, h.staff_id) == ("ACTIVE", "agent_001") and h.accepted_at is not None
    assert conv.mode == "HUMAN"

    greeting = (await fetch(session, Message, Message.role == "HUMAN"))[0]
    assert greeting.content == {"text": "客服agent_001已经接入，请问有什么可以帮助你。"}
    (event,) = await events(session)
    assert (event.target, event.data["role"], event.data["conversation_mode"]) == ("user_001", "HUMAN", "HUMAN")
    assert event.data["content"] == greeting.content


async def test_concurrent_accept_exactly_one_wins(api, session):
    """真正的并发抢单：两个顾问同时 accept，数据库行锁让他们排队——恰好一个 200、一个 409，
    不会出现两个都成功（老师版没有任何保护）。"""
    handoff = await make_handoff(session)
    responses = await asyncio.gather(
        api.post(f"{HANDOFFS}/{handoff.id}/accept", headers=auth(*STAFF_1)),
        api.post(f"{HANDOFFS}/{handoff.id}/accept", headers=auth(*STAFF_2)),
    )
    assert sorted(r.status_code for r in responses) == [200, 409]
    (h,) = await fetch(session, Handoff)
    assert h.status == "ACTIVE"
    assert len(await fetch(session, Message, Message.role == "HUMAN")) == 1  # 接入通知只发一条


async def test_accept_conflicts_for_non_waiting_handoffs(api, session):
    """已接入或已结束的工单都不能再接入（409）。"""
    active = await make_handoff(session, "user_001", status="ACTIVE", staff_id="agent_001")
    resolved = await make_handoff(session, "user_002", status="RESOLVED", staff_id="agent_001")
    for h in (active, resolved):
        assert (await api.post(f"{HANDOFFS}/{h.id}/accept", headers=auth(*STAFF_2))).status_code == 409


# ═════════════════ 回复（A-C-08） ═════════════════


async def test_a_c_08_reply_by_staff_who_did_not_accept_is_409(api, session):
    """A-C-08：没接入（或接入的不是自己）的顾问回复 → 409，不产生消息。
    覆盖：工单还在排队中（谁都不是接入人）、别人接入的工单。"""
    waiting = await make_handoff(session, "user_001")
    taken = await make_handoff(session, "user_002", status="ACTIVE", staff_id="agent_001")
    for h in (waiting, taken):
        r = await api.post(f"{HANDOFFS}/{h.id}/messages", json={"text": "您好"}, headers=auth(*STAFF_2))
        assert r.status_code == 409
    assert await fetch(session, Message, Message.role == "HUMAN") == []
    assert await events(session) == []


async def test_reply_by_assigned_staff_is_saved_and_pushed_to_student(api, session):
    """接入的顾问回复 → 200；存一条 HUMAN 消息；只推给学员（推送规则：顾问回复不推给 staff）。"""
    handoff = await make_handoff(session, status="ACTIVE", staff_id="agent_001")
    r = await api.post(f"{HANDOFFS}/{handoff.id}/messages", json={"text": "您好，我来帮您核对。"}, headers=auth(*STAFF_1))
    assert r.status_code == 200
    (message,) = await fetch(session, Message, Message.role == "HUMAN")
    assert message.content == {"text": "您好，我来帮您核对。"} and message.message_type == "text"
    (event,) = await events(session)
    assert event.target == "user_001" and event.data["role"] == "HUMAN"
    assert event.data["conversation_mode"] == "HUMAN" and event.data["message_id"] == message.message_id


async def test_reply_text_validation(api, session):
    """顾问回复 1~2000 字：空文本 / 超长 → 422；正好 2000 字通过。"""
    handoff = await make_handoff(session, status="ACTIVE", staff_id="agent_001")
    url = f"{HANDOFFS}/{handoff.id}/messages"
    for bad in ({"text": ""}, {"text": "字" * 2001}, {}):
        assert (await api.post(url, json=bad, headers=auth(*STAFF_1))).status_code == 422
    assert (await api.post(url, json={"text": "字" * 2000}, headers=auth(*STAFF_1))).status_code == 200


# ═════════════════ 结束（A-C-09） ═════════════════


async def test_a_c_09_resolve_returns_conversation_to_ai(api, session):
    """A-C-09：接入顾问 resolve → 工单 RESOLVED，会话回到 AI，学员收到结束语（存库 + 推送，模式为 AI）。"""
    handoff = await make_handoff(session, status="ACTIVE", staff_id="agent_001")
    r = await api.post(f"{HANDOFFS}/{handoff.id}/resolve", headers=auth(*STAFF_1))
    assert r.status_code == 200

    (h,) = await fetch(session, Handoff)
    (conv,) = await fetch(session, Conversation)
    assert h.status == "RESOLVED" and h.resolved_at is not None and conv.mode == "AI"
    (message,) = await fetch(session, Message, Message.role == "HUMAN")
    assert message.content == {"text": "人工客服服务结束，稍后由 AI 为你服务。"}
    (event,) = await events(session)
    assert (event.target, event.data["conversation_mode"]) == ("user_001", "AI")

    # 结束后不在待处理列表里
    assert (await api.get(HANDOFFS, headers=auth(*STAFF_1))).json() == []


async def test_resolve_requires_own_active_handoff(api, session):
    """结束：别人接入的 409、还在排队的 409、已经结束的再结束 409（第二次）。"""
    taken = await make_handoff(session, "user_001", status="ACTIVE", staff_id="agent_001")
    waiting = await make_handoff(session, "user_002")
    assert (await api.post(f"{HANDOFFS}/{taken.id}/resolve", headers=auth(*STAFF_2))).status_code == 409
    assert (await api.post(f"{HANDOFFS}/{waiting.id}/resolve", headers=auth(*STAFF_1))).status_code == 409
    assert (await api.post(f"{HANDOFFS}/{taken.id}/resolve", headers=auth(*STAFF_1))).status_code == 200
    assert (await api.post(f"{HANDOFFS}/{taken.id}/resolve", headers=auth(*STAFF_1))).status_code == 409


async def test_student_messages_follow_the_mode(api, session):
    """学员消息的去向随会话模式变（SPEC-04 §1 表）：
    人工模式下不产生轮次、只推给客服；结束后回到 AI 模式，新消息又会产生轮次。"""
    handoff = await make_handoff(session, status="ACTIVE", staff_id="agent_001")
    send = lambda text: api.post(
        "/api/v1/chat/messages",
        json={"message_id": f"msg_{uuid.uuid4().hex}", "type": "text", "content": {"text": text}},
        headers=auth("user_001"),
    )
    await send("人工模式下我说一句")
    assert await fetch(session, ConversationTurn) == []
    (event,) = await events(session)
    assert (event.target, event.data["role"], event.data["conversation_mode"]) == ("staff", "USER", "HUMAN")

    await api.post(f"{HANDOFFS}/{handoff.id}/resolve", headers=auth(*STAFF_1))
    await send("结束之后我再说一句")
    assert len(await fetch(session, ConversationTurn, ConversationTurn.status == "COLLECTING")) == 1


# ═════════════════ 工单不存在 ═════════════════


@pytest.mark.parametrize(
    ("method", "suffix", "kwargs"),
    [
        ("get", "/messages", {}),
        ("post", "/accept", {}),
        ("post", "/messages", {"json": {"text": "你好"}}),
        ("post", "/resolve", {}),
    ],
)
async def test_unknown_handoff_is_404(api, method, suffix, kwargs):
    """工单不存在 → 404（老师版会直接崩溃成 500）。"""
    r = await getattr(api, method)(f"{HANDOFFS}/handoff_nope{suffix}", headers=auth(*STAFF_1), **kwargs)
    assert r.status_code == 404 and r.json() == {"detail": "工单不存在"}


# ═════════════════ 运行指标 ═════════════════


async def test_admin_metrics(api, session):
    """运行指标：会话总数、工单总数、排队中的会话数、人工服务中的工单数。
    场景：4 个会话 / 4 张工单——排队 2、人工 1、已结束 1。"""
    await make_handoff(session, "user_001")
    await make_handoff(session, "user_002")
    await make_handoff(session, "user_003", status="ACTIVE", staff_id="agent_001")
    await make_handoff(session, "user_004", status="RESOLVED", staff_id="agent_001")
    r = await api.get("/api/v1/admin/metrics", headers=auth("admin_001", "admin"))
    assert r.json() == {"conversations": 4, "handoffs": 4, "queued": 2, "human": 1}


async def test_admin_metrics_when_empty(api):
    r = await api.get("/api/v1/admin/metrics", headers=auth("admin_001", "admin"))
    assert r.json() == {"conversations": 0, "handoffs": 0, "queued": 0, "human": 0}
