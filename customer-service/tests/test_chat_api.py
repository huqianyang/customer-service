"""学员聊天接口测试：SPEC-06 A-C-01 ~ A-C-05，以及消息校验、历史、权限。

接口测试用 ``api`` 夹具直接调用 app，后台 Worker 不运行，所以"轮次"停留在 COLLECTING，便于断言。
"""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from atguigu.app.models.models import Conversation, ConversationTurn, Message
from atguigu.common.utils import get_utcnow
from tests.conftest import auth

SEND = "/api/v1/chat/messages"
HISTORY = "/api/v1/chat/history"


def msg(text: str = "你好", message_id: str | None = None) -> dict:
    """一条文字消息的请求体。message_id 不传就随机生成（模拟前端的 uuid）。"""
    return {"message_id": message_id or f"msg_{uuid.uuid4().hex}", "type": "text", "content": {"text": text}}


async def count(session, model, *where) -> int:
    session.expire_all()  # 接口是在别的会话里改的数据，先让本会话缓存的对象失效，才能读到最新值
    return await session.scalar(select(func.count()).select_from(model).where(*where))


async def test_a_c_01_send_message(api, session):
    """A-C-01：发消息 → 204；历史里 messages 有 1 条；COLLECTING 轮次 1 个；会话模式是 AI。"""
    r = await api.post(SEND, json=msg("我想退课"), headers=auth())
    assert r.status_code == 204 and r.content == b""

    history = (await api.get(HISTORY, headers=auth())).json()
    assert history["conversation_mode"] == "AI"
    assert len(history["messages"]) == 1
    m = history["messages"][0]
    assert (m["role"], m["message_type"], m["content"]) == ("USER", "text", {"text": "我想退课"})
    assert m["conversation_id"] == history["conversation_id"] and m["message_id"].startswith("msg_")
    assert m["created_at"].endswith("+08:00")  # 北京时间的 ISO 字符串

    session.expire_all()
    turns = (await session.scalars(select(ConversationTurn))).all()
    assert [t.status for t in turns] == ["COLLECTING"]
    assert turns[0].attempts == 0 and turns[0].snapshot_message_id is None


async def test_a_c_02_duplicate_message_id_is_ignored(api, session):
    """A-C-02：相同 message_id 再发 → 204，不新增消息，轮次也不新增。"""
    body = msg("你好", "msg_fixed_id")
    assert (await api.post(SEND, json=body, headers=auth())).status_code == 204
    assert (await api.post(SEND, json=body, headers=auth())).status_code == 204
    assert await count(session, Message) == 1
    assert await count(session, ConversationTurn) == 1


async def test_a_c_03_three_messages_one_collecting_turn(api, session):
    """A-C-03：合并窗口内连发 3 条 → 只有 1 个 COLLECTING 轮次，3 条消息都在同一个会话里。"""
    for text in ("第一句", "第二句", "第三句"):
        assert (await api.post(SEND, json=msg(text), headers=auth())).status_code == 204
    assert await count(session, Message) == 3
    assert await count(session, ConversationTurn, ConversationTurn.status == "COLLECTING") == 1
    assert await count(session, Conversation) == 1


async def test_a_c_04_first_history_creates_ai_conversation(api, session):
    """A-C-04：首次拉历史 → 新建会话，模式 AI，没有消息；再拉一次还是同一个会话。"""
    first = (await api.get(HISTORY, headers=auth())).json()
    assert first["conversation_mode"] == "AI" and first["messages"] == []
    assert first["conversation_id"].startswith("conv_")
    second = (await api.get(HISTORY, headers=auth())).json()
    assert second["conversation_id"] == first["conversation_id"]
    assert await count(session, Conversation) == 1


async def test_a_c_05_idle_ai_conversation_is_closed_and_replaced(api, session):
    """A-C-05：AI 会话的 last_active_at 改成 31 分钟前，再发消息 → 旧会话 CLOSED，新会话 AI，
    新消息进新会话。历史接口返回两个会话的全部消息。"""
    await api.post(SEND, json=msg("旧会话的话"), headers=auth())
    old = await session.scalar(select(Conversation))
    await session.execute(
        update(Conversation)
        .where(Conversation.id == old.id)
        .values(last_active_at=get_utcnow() - timedelta(minutes=31))
    )
    await session.commit()

    await api.post(SEND, json=msg("新会话的话"), headers=auth())

    session.expire_all()  # 旧会话是在接口的会话里被关闭的，本会话里缓存着旧状态，先让缓存失效
    conversations = (await session.scalars(select(Conversation).order_by(Conversation.started_at))).all()
    assert [c.mode for c in conversations] == ["CLOSED", "AI"]
    assert conversations[0].id == old.id and conversations[1].id != old.id
    new_message = await session.scalar(select(Message).where(Message.content["text"].astext == "新会话的话"))
    assert new_message.conversation_id == conversations[1].id

    history = (await api.get(HISTORY, headers=auth())).json()
    assert history["conversation_id"] == conversations[1].id
    assert [m["content"]["text"] for m in history["messages"]] == ["旧会话的话", "新会话的话"]


async def test_conversation_within_timeout_is_reused(api, session):
    """29 分钟内的 AI 会话不算超时，继续用同一个会话（边界的另一侧）。"""
    await api.post(SEND, json=msg("一"), headers=auth())
    await session.execute(update(Conversation).values(last_active_at=get_utcnow() - timedelta(minutes=29)))
    await session.commit()
    await api.post(SEND, json=msg("二"), headers=auth())
    assert await count(session, Conversation) == 1


async def test_queued_and_human_conversations_never_time_out(api, session):
    """排队（QUEUED）和人工（HUMAN）模式不做空闲超时：即使两小时没动静，学员再发消息仍是原会话
    （SPEC-04 C2：不能在学员等客服时擅自关掉会话）。"""
    for mode in ("QUEUED", "HUMAN"):
        await api.post(SEND, json=msg(f"{mode} 前"), headers=auth("user_002"))
        await session.execute(
            update(Conversation)
            .where(Conversation.user_id == "user_002", Conversation.mode.in_(["AI", "QUEUED", "HUMAN"]))
            .values(mode=mode, last_active_at=get_utcnow() - timedelta(hours=2))
        )
        await session.commit()
        await api.post(SEND, json=msg(f"{mode} 后"), headers=auth("user_002"))
        session.expire_all()
        convs = (await session.scalars(select(Conversation).where(Conversation.user_id == "user_002"))).all()
        assert [c.mode for c in convs] == [mode]


async def test_object_message(api, session):
    """点候选卡片产生的对象消息：存库、message_type=object，历史里原样返回 content。"""
    content = {"object_type": "cohort", "object_id": "COHORT_0003", "label": "通用编程入门班 · 学习中"}
    body = {"message_id": "msg_obj_1", "type": "object", "content": content}
    assert (await api.post(SEND, json=body, headers=auth())).status_code == 204
    m = (await api.get(HISTORY, headers=auth())).json()["messages"][0]
    assert (m["message_type"], m["content"]) == ("object", content)
    assert await count(session, ConversationTurn, ConversationTurn.status == "COLLECTING") == 1


@pytest.mark.parametrize(
    "bad",
    [
        {"message_id": "", "type": "text", "content": {"text": "x"}},  # message_id 为空
        {"message_id": "m1", "type": "voice", "content": {"text": "x"}},  # 类型不合法
        {"message_id": "m1", "type": "text", "content": {}},  # 文本消息缺少 text
        {"message_id": "m1", "type": "text", "content": {"text": "   "}},  # 全空白
        {"message_id": "m1", "type": "text", "content": {"text": "字" * 2001}},  # 超过 2000 字
        {"message_id": "m1", "type": "text", "content": {"text": 123}},  # text 不是字符串
        {"message_id": "m1", "type": "object", "content": {"object_type": "course"}},  # 缺 object_id
        {"message_id": "m1", "type": "object", "content": {"object_type": "ticket", "object_id": "T1"}},  # 类型不在白名单
        {"type": "text", "content": {"text": "x"}},  # 缺 message_id
    ],
)
async def test_invalid_messages_are_rejected(api, session, bad):
    """参数不合法 → 422，不产生任何数据。"""
    r = await api.post(SEND, json=bad, headers=auth())
    assert r.status_code == 422
    assert await count(session, Message) == 0 and await count(session, Conversation) == 0


async def test_text_length_boundary(api):
    """正好 2000 字的文本消息可以发送。"""
    assert (await api.post(SEND, json=msg("字" * 2000), headers=auth())).status_code == 204


async def test_history_is_isolated_between_users(api):
    """学员只能看到自己的消息：user_002 的历史里没有 user_001 的话。"""
    await api.post(SEND, json=msg("user_001 的秘密"), headers=auth("user_001"))
    other = (await api.get(HISTORY, headers=auth("user_002"))).json()
    assert other["messages"] == []
    mine = (await api.get(HISTORY, headers=auth("user_001"))).json()
    assert len(mine["messages"]) == 1


async def test_history_messages_are_in_order(api):
    """历史按发送顺序排列。"""
    for text in ("一", "二", "三"):
        await api.post(SEND, json=msg(text), headers=auth())
    texts = [m["content"]["text"] for m in (await api.get(HISTORY, headers=auth())).json()["messages"]]
    assert texts == ["一", "二", "三"]


@pytest.mark.parametrize(("method", "path"), [("post", SEND), ("get", HISTORY)])
async def test_chat_is_for_students_only(api, method, path):
    """聊天接口只有学员能用：不带令牌 401，客服 / 管理员 403。"""
    call = getattr(api, method)
    kwargs = {"json": msg()} if method == "post" else {}
    assert (await call(path, **kwargs)).status_code == 401
    for user_id, role in (("agent_001", "staff"), ("admin_001", "admin")):
        r = await call(path, headers=auth(user_id, role), **kwargs)
        assert r.status_code == 403 and r.json() == {"detail": "当前用户没有接口访问权限"}


async def test_health(api):
    """健康检查返回服务名（SPEC-01 §7.3）。"""
    assert (await api.get("/health")).json() == {"status": "ok", "service": "customer-service"}


async def test_cors_allows_user_frontend(api):
    """CORS：学员端（5173）的预检请求被允许；陌生来源不会得到允许头。"""
    r = await api.options(
        "/api/v1/chat/history",
        headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET"},
    )
    assert r.headers["access-control-allow-origin"] == "http://localhost:5173"
    r = await api.get("/health", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in r.headers
