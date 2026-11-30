"""ORM 模型：customer_service 库的全部表。

在整体架构里的位置：
    对话服务的数据层。Service、Worker 通过这些类读写数据库；init_db 根据它们建表。

对应 SPEC：SPEC-03 §2（customer_service 库）、SPEC-04 §1–§3（状态机）。

五张表的关系::

    conversations 1─* messages              会话与它的全部消息
                  1─* conversation_turns    会话的 AI 处理轮次
                  1─* handoffs              会话的转人工工单
    realtime_events                         待发布的实时事件（独立，靠 target 找接收者）

建模约定：
    - 只声明外键，不声明 relationship()：业务代码里用显式查询，异步下更直观，
      也避免 relationship 的懒加载在异步里触发隐式查询（MissingGreenlet）；
    - 三处关键的"部分唯一索引"把状态机里的"最多一个"规则下沉到数据库，防并发重复，见各类的说明。
"""

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from atguigu.app.models.enums import HandoffStatus
from atguigu.common.utils import get_uid, get_utcnow


class Base(DeclarativeBase):
    """所有 ORM 模型的基类；继承它的类会登记到 ``Base.metadata``，``create_all`` 据此建表。"""


class Conversation(Base):
    """会话：一个学员与客服系统之间的一段连续对话。

    部分唯一索引 ``uq_open_conversation_per_user``：同一个学员最多只有一个"活跃"会话
    （模式为 AI / QUEUED / HUMAN）。已关闭（CLOSED）的会话不受限制，可以有很多个。
    这样即使学员同时在两个浏览器标签页里发消息，也不会建出两个活跃会话；
    抢输的一方会因索引冲突失败，代码捕获后重新查询即可（见 services/chat.py）。
    """

    __tablename__ = "conversations"
    __table_args__ = (
        Index(
            "uq_open_conversation_per_user",
            "user_id",
            unique=True,
            postgresql_where=text("mode IN ('AI', 'QUEUED', 'HUMAN')"),
        ),
    )

    # 业务前缀 ID，如 conv_3f2a…
    id: Mapped[str] = mapped_column(String(80), primary_key=True, default=lambda: get_uid("conv"))
    user_id: Mapped[str] = mapped_column(String(40), index=True)  # 所属学员
    mode: Mapped[str] = mapped_column(String(20), default="AI", index=True)  # 见 ConversationMode
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=get_utcnow)
    # 最后活跃时间：用来判断 AI 模式是否空闲超时（SPEC-04 C2）。
    # onupdate：每次更新这一行时自动刷新（但代码里显式赋值优先）。
    last_active_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=get_utcnow, onupdate=get_utcnow
    )


class Message(Base):
    """消息：学员、AI、人工客服在会话里发的每一条话。

    ``id`` 是自增整数，决定消息的先后顺序（取"最新的学员消息"、组装轮次都靠它）；
    ``message_id`` 是业务 ID（学员消息由前端生成 uuid），唯一，用来做幂等：同一个 message_id 重复提交会被忽略。
    """

    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    message_id: Mapped[str] = mapped_column(String(80), unique=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    role: Mapped[str] = mapped_column(String(20))  # USER / AI / HUMAN
    message_type: Mapped[str] = mapped_column(String(20), default="text")  # text / object
    # 消息内容，JSONB：学员文本 {"text": ...}；对象消息 {"object_type", "object_id", "label"}；
    # AI 回复就是 ai-service 的输出 {"reply_type", "text", "page_action", "choices", "handoff_summary"}；
    # AI 失败时 {"kind": "error", "text": ...}。
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=get_utcnow)


class ConversationTurn(Base):
    """轮次：把学员连发的几条消息合并成"一次"交给 AI 处理的单位（SPEC-04 §2）。

    两个部分唯一索引保证每个会话同一时刻最多有 1 个 COLLECTING 轮次、最多 1 个 RUNNING 轮次：
      - 学员在窗口内连发多条消息，都落进同一个 COLLECTING 轮次（并发时第二个插入会被索引拦下）；
      - RUNNING 期间学员又发消息，会新建一个 COLLECTING 轮次排队，不会和 RUNNING 的冲突。
    """

    __tablename__ = "conversation_turns"
    __table_args__ = (
        Index(
            "uq_collecting_turn_per_conversation",
            "conversation_id",
            unique=True,
            postgresql_where=text("status = 'COLLECTING'"),
        ),
        Index(
            "uq_executing_turn_per_conversation",
            "conversation_id",
            unique=True,
            postgresql_where=text("status = 'RUNNING'"),
        ),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True, default=lambda: get_uid("turn"))
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    status: Mapped[str] = mapped_column(String(30), default="COLLECTING", index=True)  # 见 TurnStatus
    # 领取时记录的"本轮包含到哪条学员消息"（messages.id）。AI 返回后拿它和最新学员消息比较，
    # 不一致说明运行期间学员又发了新消息，本轮结果作废（SUPERSEDED）。
    snapshot_message_id: Mapped[int | None] = mapped_column(Integer)
    # 合并窗口截止时间：到这个时间 Worker 才能领取。失败重试时会被推迟。
    collect_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)  # 已经调用 ai-service 的次数
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=get_utcnow)


class RealtimeEvent(Base):
    """待发布的实时事件（SPEC-01 §4.2）。

    为什么先落库再发布：业务事务里把"要推给谁、推什么"和消息一起写进这张表，随事务一起提交；
    Realtime Worker 再轮询没发布的事件，通过 Redis 推出去。这样即使服务重启或 Redis 暂时不可用，
    事件也不会丢（至少投递一次，前端按 message_id 去重）。
    """

    __tablename__ = "realtime_events"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    # 推送目标，也是 Redis 频道名：学员用 user_id，客服统一用 "staff"
    target: Mapped[str] = mapped_column(String(80), index=True)
    # 事件内容：{event_type, message_id, conversation_id, role, content, conversation_mode, created_at}
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=get_utcnow)
    # 发布时间；为空表示还没发布，Worker 靠它找待发布的事件
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)


class Handoff(Base):
    """转人工工单：AI 请求转人工后产生，记录排队、接入、结束的全过程（SPEC-04 §3）。

    部分唯一索引 ``uq_open_handoff_per_conversation``：同一个会话最多一个未结束（WAITING / ACTIVE）的工单，
    防止重复排队。
    """

    __tablename__ = "handoffs"
    __table_args__ = (
        Index(
            "uq_open_handoff_per_conversation",
            "conversation_id",
            unique=True,
            postgresql_where=text("status IN ('WAITING', 'ACTIVE')"),
        ),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True, default=lambda: get_uid("handoff"))
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    user_id: Mapped[str] = mapped_column(String(40), index=True)
    summary: Mapped[str] = mapped_column(Text)  # AI 给客服写的摘要，帮客服快速了解情况
    status: Mapped[str] = mapped_column(String(20), default=HandoffStatus.WAITING, index=True)
    staff_id: Mapped[str | None] = mapped_column(String(40), index=True)  # 接入的客服账号
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=get_utcnow)
    # 本项目新增（SPEC-03 §2）：接入时间、结束时间，工作台用来显示等待时长
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
