"""实时事件：写入待发布事件、给 Realtime Worker 取事件、消息的接口输出格式。

在整体架构里的位置：
    业务代码（聊天、转人工、AI 回复）在保存消息的同一个事务里调用 ``add_event`` 登记"要推给谁"；
    Realtime Worker（worker/realtime.py）再用 ``next_unpublished`` / ``mark_published`` 把它们发布到 Redis，
    WebSocket 路由订阅 Redis 把事件转给浏览器。

对应 SPEC：SPEC-01 §4.2（先落库再发布，至少投递一次）、SPEC-02 §2.4（事件字段与推送规则）。

推送规则（SPEC-02 §2.4）——由调用方通过 notify_user / notify_staff 决定：

    ======================================  ========  ========
    触发                                     推给学员   推给客服
    ======================================  ========  ========
    学员消息（会话 QUEUED / HUMAN）            ✗         ✓
    AI 回复                                  ✓         会话为 QUEUED 时 ✓（让客服看到转人工那句话）
    客服接入 / 回复 / 结束                    ✓         ✗
    ======================================  ========  ========
"""

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from atguigu.app.models.models import Conversation, Message, RealtimeEvent
from atguigu.common.utils import get_utcnow, iso

# 客服统一订阅的频道名；学员订阅的频道名是自己的 user_id（SPEC-01 §4.2）
STAFF_CHANNEL = "staff"
# 目前只有一种事件：有新消息
EVENT_TYPE_MESSAGE = "message"


def message_payload(message: Message) -> dict[str, Any]:
    """把消息转成接口输出格式（聊天历史、客服看会话消息都用它）。

    比老师版多返回 ``message_id``、``message_type``、``created_at``：
    前端靠 message_id 去重（WebSocket 断线重连后会重复收到），靠 created_at 排序和展示时间（SPEC-02 §2.1）。
    """
    return {
        "message_id": message.message_id,
        "conversation_id": message.conversation_id,
        "role": message.role,
        "message_type": message.message_type,
        "content": message.content,
        "created_at": iso(message.created_at),
    }


class RealtimeService:
    """实时事件的读写。和调用方共用同一个数据库会话，所以事件随业务事务一起提交或回滚。"""

    def __init__(self, session: AsyncSession):
        self._session = session

    def add_event(
        self,
        message: Message,
        conversation: Conversation,
        *,
        notify_user: bool = False,
        notify_staff: bool = False,
    ) -> None:
        """登记一条"某消息要实时推给谁"的事件（只 add，不提交，随调用方的事务一起提交）。

        参数:
            message: 触发事件的消息。
            conversation: 消息所属会话（取学员 ID 做频道、取当前模式给前端更新界面）。
            notify_user: 是否推给这个学员。
            notify_staff: 是否推给客服（所有在线客服都会收到）。
        一个事件对应一个目标：两个都为 True 时登记两条事件，Worker 分别发布到两个频道。
        """
        targets: list[str] = []
        if notify_staff:
            targets.append(STAFF_CHANNEL)
        if notify_user:
            targets.append(conversation.user_id)

        # 事件内容（SPEC-02 §2.4）：前端据此渲染消息气泡、更新会话模式
        data = {
            "event_type": EVENT_TYPE_MESSAGE,
            "message_id": message.message_id,
            "conversation_id": conversation.id,
            "role": str(message.role),
            "content": message.content,
            "conversation_mode": str(conversation.mode),
            "created_at": iso(message.created_at),
        }
        for target in targets:
            self._session.add(RealtimeEvent(target=target, data=data))

    async def next_unpublished(self) -> RealtimeEvent | None:
        """取出最早的一条还没发布的事件，没有则返回 None。

        两个关键点（老师的版本都没有）：
          - ``ORDER BY id``：按产生顺序发布，学员才会按顺序收到"接入 → 回复 → 结束"；
          - ``FOR UPDATE SKIP LOCKED``：把取到的行加锁，并跳过别的会话已经锁住的行，
            这样即使将来跑多个 Worker 也不会重复发布同一条事件。锁在提交事务时释放。
        """
        stmt = (
            select(RealtimeEvent)
            .where(RealtimeEvent.published_at.is_(None))
            .order_by(RealtimeEvent.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        return await self._session.scalar(stmt)

    async def mark_published(self, event: RealtimeEvent) -> None:
        """记录发布时间并提交（同时释放 ``next_unpublished`` 加的行锁）。"""
        event.published_at = get_utcnow()
        await self._session.commit()
