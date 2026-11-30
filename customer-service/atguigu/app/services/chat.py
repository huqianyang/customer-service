"""聊天服务：收消息、管会话、管轮次（AI 处理的状态机）。

在整体架构里的位置：
    ChatService 是 customer-service 的核心。
      · 学员端的路由（routers/chat.py）调用 ``process_chat_message`` / ``get_chat_history``；
      · AI Worker（worker/ai.py）调用 ``claim_turn`` 领取轮次、``finish_turn`` 结算 AI 的结果。
    所有"会话模式切换、轮次状态流转、什么消息推给谁"的规则都集中在这里。

对应 SPEC：SPEC-04 §1（会话 C1–C5）、§2（轮次 T1–T6）、SPEC-02 §2.1（聊天接口）、§2.4（推送规则）。

一次完整的 AI 对话是这样走的::

    学员发消息 ──► 存消息；会话是 AI 模式 → 创建/复用 COLLECTING 轮次（800ms 内的消息合并）
         ▲
         │                       AI Worker 轮询
         │        COLLECTING ──到期被领取──► RUNNING ──► 调 ai-service
         │             ▲                                  │
         │             └─ 失败且次数不够：延后重试 ◄───────┤
         │                                                ├─ 成功 → COMPLETED，保存 AI 回复并推给学员
         │                                                │         （要求转人工：建工单、会话 QUEUED）
         │                                                ├─ 失败且次数用尽 → FAILED，回复"AI 服务不可用"
         └────────────────────────────────────────────────┴─ 期间学员又发了消息 → SUPERSEDED，丢弃结果

与老师版相比的修正：
    - 领取轮次时排除"该会话已有 RUNNING 轮次"的情况（否则会违反"每会话最多一个 RUNNING"的唯一索引），
      并用 ``FOR UPDATE SKIP LOCKED`` 防止多个 Worker 领到同一个轮次；
    - 并发（同一学员两个标签页同时发消息、同一 message_id 重复提交）造成唯一索引冲突时，
      回滚后重试一次，而不是报 500 或丢消息；
    - 领取到的轮次没有可处理的消息、或会话已不是 AI 模式时，直接作废，不会崩溃或让 AI 回复排队中的学员。
"""

from datetime import timedelta
from typing import Any

from sqlalchemy import exists, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from atguigu.app.models.enums import ConversationMode, MessageRole, TurnStatus
from atguigu.app.models.models import Conversation, ConversationTurn, Message
from atguigu.app.schemas import ChatMessageRequest
from atguigu.app.services.admin import HandoffService
from atguigu.app.services.realtime import RealtimeService, message_payload
from atguigu.common.settings import get_settings
from atguigu.common.utils import get_uid, get_utcnow

# 发给 AI 的历史消息最多取多少条（SPEC-04 §2 Payload 组装）
HISTORY_LIMIT = 30
# AI 多次失败后回复给学员的话（SPEC-04 T5、SPEC-02 §2.1）
AI_ERROR_CONTENT = {"kind": "error", "text": "AI 服务不可用，请稍后重试。"}
# 并发冲突后最多尝试几次（第一次 + 重试一次）
MAX_ATTEMPTS = 2


class ChatService:
    """聊天业务。和调用方共用一个异步数据库会话；会话的提交时机由本类的各个公开方法决定。"""

    def __init__(self, session: AsyncSession):
        self._session = session
        self._settings = get_settings()
        self._realtime_service = RealtimeService(session)
        self._handoff_service = HandoffService(session)

    # ═════════════════ 学员发消息 ═════════════════

    async def process_chat_message(self, payload: ChatMessageRequest, user_id: str) -> None:
        """处理学员发来的一条消息（SPEC-02 §2.1 ``POST /chat/messages``）。

        步骤：幂等校验 → 取得有效会话 → 存消息 → 按会话模式分流 → 提交。
          · AI 模式：创建或复用 COLLECTING 轮次，让 AI Worker 稍后处理（T1）；
          · 排队 / 人工模式：不触发 AI，只把消息实时推给客服。

        并发保护：两个并发请求可能同时创建会话、同时创建轮次，或重复提交同一个 message_id，
        数据库的唯一索引会拦下后到的那个（抛 IntegrityError）。这里整体回滚后重试一次：
        重试时幂等检查能识别出"已经存在"，会话和轮次也都已经有了，于是顺利完成。
        """
        for attempt in range(MAX_ATTEMPTS):
            try:
                await self._process_once(payload, user_id)
                return
            except IntegrityError:
                await self._session.rollback()
                if attempt == MAX_ATTEMPTS - 1:
                    raise

    async def _process_once(self, payload: ChatMessageRequest, user_id: str) -> None:
        # 1. 幂等：同一个 message_id 已经处理过就直接返回（前端重试、网络抖动都不会产生重复消息）
        duplicated = await self._session.scalar(
            select(Message.id).where(Message.message_id == payload.message_id)
        )
        if duplicated is not None:
            return

        # 2. 取得有效会话：没有就新建；AI 模式空闲超时则先关闭旧会话再新建（C1 / C2）
        conversation = await self._get_or_create_conversation(user_id)

        # 3. 保存学员消息，并刷新会话的最后活跃时间
        now = get_utcnow()
        message = Message(
            message_id=payload.message_id,
            conversation_id=conversation.id,
            role=MessageRole.USER,
            message_type=payload.type,
            content=payload.content,
            created_at=now,
        )
        self._session.add(message)
        conversation.last_active_at = now

        # 4. 按会话模式分流（SPEC-04 §1 下方"学员消息的去向"表）
        if conversation.mode == ConversationMode.AI:
            await self._get_or_create_turn(conversation)
        else:
            self._realtime_service.add_event(message, conversation, notify_staff=True)

        await self._session.commit()

    async def _get_or_create_conversation(self, user_id: str) -> Conversation:
        """取得学员当前的有效会话，没有就新建（SPEC-04 C1 / C2）。

        - 有未关闭的会话且没超时：直接用；
        - AI 模式且距离最后活跃已超过空闲时限：关闭它，再新建一个。排队（QUEUED）和人工（HUMAN）
          模式不超时——学员在等客服时不能被擅自关掉会话；
        - 没有会话：新建，模式为 AI。
        新会话先 flush 写入数据库：后面的消息、轮次都要引用它的 ID，
        而且部分唯一索引需要旧会话的 CLOSED 状态先生效，新会话才能插入。
        """
        conversation = await self._session.scalar(
            select(Conversation).where(
                Conversation.user_id == user_id, Conversation.mode != ConversationMode.CLOSED
            )
        )
        if conversation is not None:
            timeout = timedelta(minutes=self._settings.conversation_idle_timeout_minutes)
            idle = get_utcnow() - conversation.last_active_at
            if conversation.mode == ConversationMode.AI and idle >= timeout:
                conversation.mode = ConversationMode.CLOSED
                await self._session.flush()  # 先让旧会话"关闭"生效，再插入新会话
            else:
                return conversation

        now = get_utcnow()
        conversation = Conversation(
            id=get_uid("conv"),
            user_id=user_id,
            mode=ConversationMode.AI,
            started_at=now,
            last_active_at=now,
        )
        self._session.add(conversation)
        await self._session.flush()
        return conversation

    async def _get_or_create_turn(self, conversation: Conversation) -> ConversationTurn:
        """取得会话正在收集的轮次，没有就新建（SPEC-04 T1）。

        新轮次的截止时间 = 现在 + 合并窗口（默认 800ms）。窗口内学员连发的消息都复用这个轮次，
        所以 AI 只会被调用一次，看到的是合并后的几条消息。已有轮次时不延长截止时间，
        否则学员一直发就永远等不到回复。
        """
        turn = await self._session.scalar(
            select(ConversationTurn).where(
                ConversationTurn.conversation_id == conversation.id,
                ConversationTurn.status == TurnStatus.COLLECTING,
            )
        )
        if turn is None:
            turn = ConversationTurn(
                id=get_uid("turn"),
                conversation_id=conversation.id,
                status=TurnStatus.COLLECTING,
                collect_until=get_utcnow() + timedelta(milliseconds=self._settings.message_merge_delay_ms),
                attempts=0,
                created_at=get_utcnow(),
            )
            self._session.add(turn)
        return turn

    # ═════════════════ 聊天历史 ═════════════════

    async def get_chat_history(self, user_id: str) -> dict[str, Any]:
        """返回学员当前会话的 ID、模式和全部历史消息（SPEC-02 §2.1 ``GET /chat/history``）。

        打开聊天窗口、WebSocket 断线重连后前端调用它还原聊天记录。
        没有有效会话时会新建一个（C1），所以"首次拉历史"得到的是一个 AI 模式的空会话（A-C-04）。
        返回的是该学员**所有会话**的消息，按先后顺序排列。
        """
        for attempt in range(MAX_ATTEMPTS):
            try:
                conversation = await self._get_or_create_conversation(user_id)
                await self._session.commit()
                break
            except IntegrityError:  # 两个标签页同时首次打开，抢着建会话
                await self._session.rollback()
                if attempt == MAX_ATTEMPTS - 1:
                    raise

        stmt = (
            select(Message)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Conversation.user_id == user_id)
            .order_by(Message.id)
        )
        records = (await self._session.scalars(stmt)).all()
        return {
            "conversation_id": conversation.id,
            "conversation_mode": conversation.mode,
            "messages": [message_payload(m) for m in records],
        }

    # ═════════════════ AI Worker：领取与结算轮次 ═════════════════

    async def claim_turn(self) -> tuple[ConversationTurn, dict[str, Any], str] | None:
        """领取一个到期的轮次，组装好发给 ai-service 的请求（SPEC-04 T2）。

        返回 ``(轮次, 请求体, 学员 ID)``；没有可领取的轮次返回 None。

        可领取 = 状态是 COLLECTING、合并窗口已到期、并且**该会话当前没有 RUNNING 的轮次**
        （RUNNING 期间学员又发的消息会排队，等当前这轮结束再领，SPEC-04 §2"并发保护"）。
        ``FOR UPDATE SKIP LOCKED`` 保证同一个轮次不会被两个 Worker 同时领走。

        领取时：记录快照（本轮包含到哪条学员消息）、状态改 RUNNING、尝试次数 +1。
        遇到不该交给 AI 的轮次（会话已经不是 AI 模式，或者没有任何待处理消息）就直接作废并继续找下一个。
        """
        while True:
            running = aliased(ConversationTurn)
            no_running_turn = ~exists().where(
                running.conversation_id == ConversationTurn.conversation_id,
                running.status == TurnStatus.RUNNING,
            )
            stmt = (
                select(ConversationTurn)
                .where(
                    ConversationTurn.status == TurnStatus.COLLECTING,
                    ConversationTurn.collect_until < get_utcnow(),
                    no_running_turn,
                )
                .order_by(ConversationTurn.collect_until)
                .limit(1)
                .with_for_update(skip_locked=True, of=ConversationTurn)
            )
            turn = await self._session.scalar(stmt)
            if turn is None:
                return None

            conversation = await self._session.get(Conversation, turn.conversation_id)
            latest_user_id = await self._latest_user_message_id(turn.conversation_id)
            if conversation.mode != ConversationMode.AI or latest_user_id is None:
                turn.status = TurnStatus.SUPERSEDED  # 不该由 AI 处理：作废
                await self._session.commit()
                continue

            turn.snapshot_message_id = latest_user_id
            turn.status = TurnStatus.RUNNING
            turn.attempts += 1

            payload = await self._build_request_payload(turn, conversation)
            if not payload["messages"]:
                turn.status = TurnStatus.SUPERSEDED  # 没有待处理的学员消息：作废
                await self._session.commit()
                continue

            await self._session.commit()
            return turn, payload, conversation.user_id

    async def recover_orphan_turns(self) -> int:
        """崩溃恢复：把进程异常退出时遗留的 RUNNING 轮次放回队列，返回处理的个数。

        问题：轮次被领取后状态是 RUNNING，只有 ``finish_turn`` 才会结算它。如果服务在 AI 调用中途被杀
        （重启、部署、崩溃），这个轮次就永远是 RUNNING，而"每会话最多一个 RUNNING / 有 RUNNING 就不领新轮次"
        的规则会让这个学员的 AI 对话从此再也没有回复。
        做法：Worker 启动时（此时不可能有别的 Worker 在跑——本项目单进程单 Worker）把所有 RUNNING 轮次放回
        COLLECTING 重新处理；如果该会话已经有一个新的 COLLECTING 轮次（学员后来又发了消息），
        旧轮次直接作废，因为新轮次会覆盖这些消息。
        """
        orphans = (
            await self._session.scalars(
                select(ConversationTurn).where(ConversationTurn.status == TurnStatus.RUNNING)
            )
        ).all()
        for turn in orphans:
            has_newer = await self._session.scalar(
                select(ConversationTurn.id).where(
                    ConversationTurn.conversation_id == turn.conversation_id,
                    ConversationTurn.status == TurnStatus.COLLECTING,
                )
            )
            if has_newer is not None:
                turn.status = TurnStatus.SUPERSEDED
            else:
                turn.status = TurnStatus.COLLECTING
                turn.collect_until = get_utcnow()
        await self._session.commit()
        return len(orphans)

    async def _latest_user_message_id(self, conversation_id: str) -> int | None:
        """会话里最新一条学员消息的自增 id（没有则 None）。"""
        return await self._session.scalar(
            select(func.max(Message.id)).where(
                Message.conversation_id == conversation_id, Message.role == MessageRole.USER
            )
        )

    async def _build_request_payload(
        self, turn: ConversationTurn, conversation: Conversation
    ) -> dict[str, Any]:
        """组装发给 ai-service 的请求体（SPEC-02 §3.1、SPEC-04 §2 "Payload 组装"）。

        - ``messages``：上一条**非学员**消息（AI 或人工的回复）之后，到快照为止的全部学员消息——
          也就是"这一轮学员说的话"；
        - ``history``：这批消息之前最多 30 条（任何角色），按时间正序，给 AI 提供上下文。
        """
        # 上一条非学员消息的 id（没有则为 0）：它之后的学员消息才属于本轮
        last_reply_id = (
            await self._session.scalar(
                select(func.max(Message.id)).where(
                    Message.conversation_id == conversation.id, Message.role != MessageRole.USER
                )
            )
            or 0
        )
        current = (
            await self._session.scalars(
                select(Message)
                .where(
                    Message.conversation_id == conversation.id,
                    Message.id > last_reply_id,
                    Message.id <= turn.snapshot_message_id,
                )
                .order_by(Message.id)
            )
        ).all()

        history: list[Message] = []
        if current:
            history_desc = (
                await self._session.scalars(
                    select(Message)
                    .where(Message.conversation_id == conversation.id, Message.id < current[0].id)
                    .order_by(Message.id.desc())
                    .limit(HISTORY_LIMIT)
                )
            ).all()
            history = list(reversed(history_desc))

        def to_item(m: Message) -> dict[str, Any]:
            return {"role": m.role, "type": m.message_type, "content": m.content}

        return {
            "conversation_id": conversation.id,
            "messages": [to_item(m) for m in current],
            "history": [to_item(m) for m in history],
        }

    async def finish_turn(
        self,
        turn: ConversationTurn,
        run_result: dict[str, Any] | None,
        error: Exception | None,
    ) -> None:
        """AI 调用结束后结算轮次（SPEC-04 T3–T6）。

        参数:
            turn: ``claim_turn`` 领到的轮次。
            run_result: ai-service 成功时返回的 JSON（reply_type、text、page_action、choices、handoff_summary）。
            error: 调用失败时的异常；成功时为 None。

        判断顺序：
          1. **被取代（T3）**：现在的最新学员消息已经不是快照里那条——运行期间学员又说话了，
             这一轮的结果过时，直接丢弃（新消息已经排了新的 COLLECTING 轮次）；
          2. **失败**：次数没用完 → 回到 COLLECTING，推迟几秒再试（T4）；用完了 → FAILED，
             存一条"AI 服务不可用"的消息推给学员（T5）；
          3. **成功（T6）**：COMPLETED，保存 AI 回复并推给学员；AI 要求转人工（REQUEST_HANDOFF）时
             还要建工单、会话切到排队，这条回复也要推给客服（C3）。
        """
        # populate_existing=True：强制从数据库重新读取。同一个会话对象在 claim_turn 时已经缓存过，
        # AI 调用期间（可能长达几十秒）它的状态可能被别的请求改过，必须看最新的。
        conversation = await self._session.get(
            Conversation, turn.conversation_id, populate_existing=True
        )
        latest_user_id = await self._latest_user_message_id(turn.conversation_id)

        # 1. 被取代：丢弃本轮结果
        if turn.snapshot_message_id != latest_user_id:
            turn.status = TurnStatus.SUPERSEDED
            await self._session.commit()
            return

        # 2. 失败
        if error is not None:
            if turn.attempts < self._settings.ai_worker_max_attempts:
                turn.status = TurnStatus.COLLECTING
                turn.collect_until = get_utcnow() + timedelta(
                    seconds=self._settings.ai_worker_retry_delay_seconds
                )
            else:
                turn.status = TurnStatus.FAILED
                self._save_ai_reply(conversation, dict(AI_ERROR_CONTENT))
            await self._session.commit()
            return

        # 3. 成功
        turn.status = TurnStatus.COMPLETED
        if run_result.get("reply_type") == "REQUEST_HANDOFF":
            summary = run_result.get("handoff_summary") or run_result.get("text") or "学员请求转人工服务"
            await self._handoff_service.create_handoff(conversation, summary)
            conversation.mode = ConversationMode.QUEUED  # 先改模式，下面保存回复时才会同时推给客服
        self._save_ai_reply(conversation, run_result)
        await self._session.commit()

    def _save_ai_reply(self, conversation: Conversation, content: dict[str, Any]) -> None:
        """保存一条 AI 回复，并登记实时事件：推给学员；会话处于排队中时也推给客服。

        内容原样存 ai-service 的输出（reply_type、text、page_action、choices……），前端据此渲染按钮和卡片。
        """
        message = Message(
            message_id=get_uid("msg"),
            conversation_id=conversation.id,
            role=MessageRole.AI,
            message_type="text",
            content=content,
            created_at=get_utcnow(),
        )
        conversation.last_active_at = get_utcnow()
        self._session.add(message)
        self._realtime_service.add_event(
            message,
            conversation,
            notify_user=True,
            notify_staff=conversation.mode == ConversationMode.QUEUED,
        )
