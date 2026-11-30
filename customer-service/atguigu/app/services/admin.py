"""转人工工单服务：创建工单、客服接入 / 回复 / 结束、工作台查询、运行指标。

在整体架构里的位置：
    ChatService 在 AI 请求转人工时调用 ``create_handoff``；
    客服工作台的路由（routers/admin.py）调用其余方法；管理端的运行指标页调用 ``get_admin_metrics``。

对应 SPEC：SPEC-04 §3（工单状态机 H1–H4）、§1（会话模式 C3–C5）、SPEC-02 §2.2–§2.3。

与老师版相比的修正（SPEC-01 §8、SPEC-02 §2.2 "调整"）：
    - ``HTTPException`` 从 fastapi 导入（老师从 http.client 导入，抛不出 409）；
    - 回复和结束增加"必须是 ACTIVE 且 staff_id 为本人"的校验；
    - 工单不存在返回 404（老师版直接崩溃成 500）；
    - 接入 / 回复 / 结束先对工单行加锁（``FOR UPDATE``），两个客服同时点接入时只有一个成功，另一个得到 409。
"""

from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from atguigu.app.models.enums import ConversationMode, HandoffStatus, MessageRole
from atguigu.app.models.models import Conversation, Handoff, Message
from atguigu.app.services.realtime import RealtimeService, message_payload
from atguigu.common.utils import get_uid, get_utcnow, iso

# 业务文案（SPEC-04 C4、C5）
MSG_ACCEPTED = "客服{staff_id}已经接入，请问有什么可以帮助你。"
MSG_RESOLVED = "人工客服服务结束，稍后由 AI 为你服务。"


def handoff_payload(handoff: Handoff) -> dict[str, Any]:
    """工单转成接口输出格式（SPEC-02 §2.2 的 Handoff，另加 accepted_at / resolved_at 供工作台显示等待时长）。"""
    return {
        "id": handoff.id,
        "conversation_id": handoff.conversation_id,
        "user_id": handoff.user_id,
        "summary": handoff.summary,
        "status": handoff.status,
        "staff_id": handoff.staff_id,
        "created_at": iso(handoff.created_at),
        "accepted_at": iso(handoff.accepted_at),
        "resolved_at": iso(handoff.resolved_at),
    }


class HandoffService:
    """转人工工单的全部业务。和调用方共用一个会话，创建工单时随调用方的事务一起提交。"""

    def __init__(self, session: AsyncSession):
        self._session = session
        self._realtime_service = RealtimeService(session)

    # ───────── 创建（AI 请求转人工时由 ChatService 调用） ─────────

    async def create_handoff(self, conversation: Conversation, summary: str) -> Handoff | None:
        """为会话创建一张排队中（WAITING）的工单（SPEC-04 H1）。

        会话已经有未结束的工单（WAITING / ACTIVE）时不重复创建，返回 None。
        只 add 不提交，由调用方统一提交。
        """
        existing = await self._session.scalar(
            select(Handoff.id).where(
                Handoff.conversation_id == conversation.id,
                Handoff.status.in_([HandoffStatus.WAITING, HandoffStatus.ACTIVE]),
            )
        )
        if existing is not None:
            return None
        handoff = Handoff(
            id=get_uid("handoff"),
            conversation_id=conversation.id,
            user_id=conversation.user_id,
            summary=summary,
            status=HandoffStatus.WAITING,
            created_at=get_utcnow(),
        )
        self._session.add(handoff)
        return handoff

    # ───────── 客服工作台：查询 ─────────

    async def get_open_handoffs(self) -> list[dict[str, Any]]:
        """待处理工单列表：排队中和已接入的，按创建时间升序（先来先服务）（SPEC-02 §2.2）。"""
        stmt = (
            select(Handoff)
            .where(Handoff.status.in_([HandoffStatus.WAITING, HandoffStatus.ACTIVE]))
            .order_by(Handoff.created_at, Handoff.id)
        )
        return [handoff_payload(h) for h in (await self._session.scalars(stmt)).all()]

    async def get_handoff_messages(self, handoff_id: str) -> dict[str, Any]:
        """工单所属会话的全部消息（从 AI 阶段到人工阶段），按时间顺序。工单不存在返回 404。"""
        handoff = await self._session.get(Handoff, handoff_id)
        if handoff is None:
            raise HTTPException(status_code=404, detail="工单不存在")
        stmt = (
            select(Message)
            .where(Message.conversation_id == handoff.conversation_id)
            .order_by(Message.id)
        )
        return {"messages": [message_payload(m) for m in (await self._session.scalars(stmt)).all()]}

    # ───────── 客服工作台：状态流转 ─────────

    async def accept_handoff(self, handoff_id: str, staff_id: str) -> None:
        """客服接入排队中的工单（SPEC-04 H2 / C4）。

        只有 WAITING 的工单能接入；已被别人接入（或已结束）返回 409，这是"抢单"的保护。
        成功后：工单 → ACTIVE 并记下客服，会话 → HUMAN，给学员发一句"客服 xxx 已经接入…"。
        """
        handoff, conversation = await self._load_locked(handoff_id)
        if handoff.status != HandoffStatus.WAITING:
            raise HTTPException(status_code=409, detail="该工单已经被其他客服接入")
        handoff.status = HandoffStatus.ACTIVE
        handoff.staff_id = staff_id
        handoff.accepted_at = get_utcnow()
        conversation.mode = ConversationMode.HUMAN
        self._save_human_reply(conversation, MSG_ACCEPTED.format(staff_id=staff_id))
        await self._session.commit()

    async def reply_handoff(self, handoff_id: str, staff_id: str, text: str) -> None:
        """客服给学员回复一条消息（SPEC-04 H3）。

        必须是"已接入（ACTIVE）且接入人就是当前客服"，否则 409——
        防止没接单的客服、或别人接的单被第三个人插嘴（老师版没有这个校验）。
        """
        handoff, conversation = await self._load_locked(handoff_id)
        self._require_own_active(handoff, staff_id)
        self._save_human_reply(conversation, text)
        await self._session.commit()

    async def resolve_handoff(self, handoff_id: str, staff_id: str) -> None:
        """客服结束工单，会话切回 AI（SPEC-04 H4 / C5）。校验同回复。

        成功后：工单 → RESOLVED，会话 → AI，给学员发一句"人工服务结束，稍后由 AI 为你服务。"。
        """
        handoff, conversation = await self._load_locked(handoff_id)
        self._require_own_active(handoff, staff_id)
        handoff.status = HandoffStatus.RESOLVED
        handoff.resolved_at = get_utcnow()
        conversation.mode = ConversationMode.AI
        self._save_human_reply(conversation, MSG_RESOLVED)
        await self._session.commit()

    # ───────── 运行指标 ─────────

    async def get_admin_metrics(self) -> dict[str, int]:
        """会话运行指标（SPEC-02 §2.3）：会话总数、转人工工单总数、当前排队的会话数、当前人工服务中的工单数。"""
        return {
            "conversations": await self._count(Conversation.id),
            "handoffs": await self._count(Handoff.id),
            "queued": await self._count(Conversation.id, Conversation.mode == ConversationMode.QUEUED),
            "human": await self._count(Handoff.id, Handoff.status == HandoffStatus.ACTIVE),
        }

    async def _count(self, column, *conditions) -> int:
        return await self._session.scalar(select(func.count(column)).where(*conditions))

    # ───────── 内部辅助 ─────────

    async def _load_locked(self, handoff_id: str) -> tuple[Handoff, Conversation]:
        """读取工单和它的会话，并对两行加锁（``FOR UPDATE``）直到事务结束。

        加锁让"同一张工单的并发操作"排队：第二个请求要等第一个提交后才继续，
        继续时看到的是最新状态，于是能正确返回 409，而不是两个都成功。
        加锁顺序固定（先工单后会话）避免死锁。工单不存在返回 404。
        """
        handoff = await self._session.scalar(
            select(Handoff).where(Handoff.id == handoff_id).with_for_update()
        )
        if handoff is None:
            raise HTTPException(status_code=404, detail="工单不存在")
        conversation = await self._session.scalar(
            select(Conversation).where(Conversation.id == handoff.conversation_id).with_for_update()
        )
        return handoff, conversation

    @staticmethod
    def _require_own_active(handoff: Handoff, staff_id: str) -> None:
        """要求工单处于 ACTIVE 且接入人是当前客服，否则 409。"""
        if handoff.status != HandoffStatus.ACTIVE:
            raise HTTPException(status_code=409, detail="工单不是已接入状态")
        if handoff.staff_id != staff_id:
            raise HTTPException(status_code=409, detail="该工单不是由你接入的")

    def _save_human_reply(self, conversation: Conversation, text: str) -> None:
        """保存一条人工客服消息，并登记"只推给学员"的实时事件（SPEC-02 §2.4 推送规则）。

        同时刷新会话的最后活跃时间：人工服务期间不会因为"空闲"而被关闭，
        结束后 AI 模式的空闲计时也从这一刻重新开始。
        """
        message = Message(
            message_id=get_uid("msg"),
            conversation_id=conversation.id,
            role=MessageRole.HUMAN,
            message_type="text",
            content={"text": text},
            created_at=get_utcnow(),
        )
        conversation.last_active_at = get_utcnow()
        self._session.add(message)
        self._realtime_service.add_event(message, conversation, notify_user=True, notify_staff=False)
