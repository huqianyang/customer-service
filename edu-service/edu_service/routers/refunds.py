"""退费接口：退费金额预估、提交退费申请、退费申请列表。

在整体架构里的位置：
    学员端"申请退费"页调用预估（显示"预计退款 ¥xxx"）和提交；订单详情页的"退费记录"区调用列表；
    ai-service 的工具 ``list_refund_requests`` 调用列表回答"退费到哪一步了"。
    **提交退费只能由学员在页面上点击触发，AI 不调用**——AI 只能生成"申请退费"按钮引导学员过来
    （PRD 已定决策：AI 只读，写操作都走前端页面）。

对应 SPEC：SPEC-02 §1.5、SPEC-04 §5（退费规则、提交的副作用）。
权限：只允许学员操作**本人**的订单明细（SPEC-01 §5.2）。

**金额由服务端算，不接受前端传入**：请求体里没有金额字段，预估和提交都调用同一个
``quote_refund``，所以页面上显示的预估金额与最终建单的金额必然一致（除非中间又上了一节课）。
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from edu_service.common.auth import Principal, require_user
from edu_service.common.clock import get_now
from edu_service.common.idempotency import IdempotencyKey, run_idempotent
from edu_service.common.ids import next_sequence_id
from edu_service.common.labels import REFUND_TYPE_LABELS
from edu_service.common.payloads import refund_payload, ticket_payload
from edu_service.common.refund_facts import build_refund_facts, find_open_refund
from edu_service.common.refund_rules import R3, RefundQuote, quote_refund
from edu_service.common.result import fail, money, ok
from edu_service.database import get_db
from edu_service.models import Order, OrderItem, RefundRequest, ServiceTicket
from edu_service.routers.orders import lookup_own_order
from edu_service.schemas import RefundRequestCreate

router = APIRouter(tags=["退费"])

DbSession = Annotated[Session, Depends(get_db)]
Me = Annotated[Principal, Depends(require_user)]
Now = Annotated[datetime, Depends(get_now)]

# 取号冲突（两个请求同时算出同一个号）时的最多尝试次数：第一次 + 重试一次（SPEC-03 §1.3）
MAX_ID_ATTEMPTS = 2


def item_not_found(item_id: str) -> dict:
    """R1：明细不存在或不属于当前学员。不区分两种情况，避免通过错误码探测别人的订单。"""
    return fail(
        "ORDER_ITEM_NOT_FOUND", f"没有找到订单明细 {item_id}，请确认明细编号是否正确。"
    )


def own_item(db: Session, item_id: str, user_id: str, *, lock: bool = False) -> OrderItem | None:
    """查"我"的订单明细（通过所属订单校验归属）。不存在或属于别人返回 None（规则 R1）。

    参数:
        lock: 为 True 时对明细行加锁（``SELECT ... FOR UPDATE``）。提交退费时用：
              同一个明细的并发提交会在这里排队，后到的请求要等前一个提交完才继续，
              继续后就能看到"已有进行中退费单"，于是返回 ALREADY_EXISTS，而不是各建一张。
    """
    stmt = (
        select(OrderItem)
        .join(Order, Order.id == OrderItem.order_id)
        .where(OrderItem.id == item_id, Order.user_id == user_id)
    )
    if lock:
        stmt = stmt.with_for_update(of=OrderItem)
    return db.scalar(stmt)


def _quote_for(db: Session, item: OrderItem, now: datetime) -> RefundQuote:
    """对一个明细算退费预估（查事实 + 套规则）。预估接口和提交接口共用，保证口径一致。"""
    return quote_refund(build_refund_facts(db, [item], now)[item.id])


# ═════════════════ 退费预估 ═════════════════


@router.get("/api/v1/order-items/{item_id}/refund-quote")
def get_refund_quote(item_id: str, db: DbSession, me: Me, now: Now):
    """退费金额预估：能不能退、能退多少、用的哪条规则（只计算，不落库）。

    返回（SPEC-02 §1.5）: ``{item_id, refundable, refund_block_reason, apply_amount, rule, formula}``。
    "不可退"也是一次成功的预估（success=true，refundable=false 并给出原因），
    只有明细不存在 / 不是本人的才返回失败 ``ORDER_ITEM_NOT_FOUND``。
    ``rule``：full_before_start / full_within_7_days / started_by_sessions / recorded_by_progress / not_refundable。
    """
    item = own_item(db, item_id, me.user_id)
    if item is None:
        return item_not_found(item_id)
    quote = _quote_for(db, item, now)
    data = {
        "item_id": item.id,
        "refundable": quote.refundable,
        "refund_block_reason": quote.block_reason,
        "apply_amount": money(quote.apply_amount) if quote.apply_amount is not None else None,
        "rule": quote.rule,
        "formula": quote.formula,
    }
    message = (
        f"预计可退 {quote.apply_amount:.2f} 元（{quote.formula}）"
        if quote.refundable
        else quote.block_reason
    )
    return ok(message, data)


# ═════════════════ 提交退费 ═════════════════


def _ticket_content(item: OrderItem, body: RefundRequestCreate, amount) -> str:
    """退费工单正文（SPEC-04 §5.3）：班次、订单、明细、退费类型、原因、申请金额。"""
    return (
        f"班次 {item.cohort_id}；订单 {item.order_id}；明细 {item.id}；"
        f"退费类型 {REFUND_TYPE_LABELS[body.refund_type]}；"
        f"原因 {body.reason or '未填写'}；申请金额 {amount:.2f}"
    )


def _already_exists(db: Session, refund: RefundRequest, item: OrderItem) -> dict:
    """"已有进行中申请"的返回：success=true、code=ALREADY_EXISTS，带上已有的那张退费单。"""
    return ok(
        f"该明细已有进行中的退费申请 {refund.id}，无需重复提交。",
        {"refund_request": refund_payload(refund, item.course_name)},
        code="ALREADY_EXISTS",
    )


def _submit_refund(
    db: Session, item_id: str, user_id: str, body: RefundRequestCreate, now: datetime
) -> dict:
    """提交退费的业务处理（SPEC-04 §5.3），只修改数据、不提交（由 run_idempotent 统一提交）。

    流程：
      1. 明细不属于当前学员 → ``ORDER_ITEM_NOT_FOUND``（R1），同时给明细行加锁，让同一明细的并发提交排队；
      2. 按退费规则判断：已有进行中的退费单（R3）→ ``ALREADY_EXISTS``；其他不满足条件 → ``REFUND_NOT_ALLOWED``；
      3. 同一事务内插入退费单（pending，记录命中的规则）和一张高优先级退费工单；
      4. 数据库的部分唯一索引兜底：万一并发漏过了上面的检查，重复的退费单会插入失败，
         这里捕获后回滚并按 R3 返回 ``ALREADY_EXISTS``——最终同一明细只会有一张进行中的退费单。
    """
    item = own_item(db, item_id, user_id, lock=True)
    if item is None:
        return item_not_found(item_id)

    quote = _quote_for(db, item, now)
    if not quote.refundable:
        if quote.block_rule == R3:
            return _already_exists(db, find_open_refund(db, item.id), item)
        return fail("REFUND_NOT_ALLOWED", quote.block_reason)

    for attempt in range(MAX_ID_ATTEMPTS):
        refund_id = next_sequence_id(db, RefundRequest, "RF")
        ticket_id = next_sequence_id(db, ServiceTicket, "TK")
        try:
            # 保存点：插入失败时只回滚这一小段，外层事务（含行锁）不受影响，可以继续重试或查询
            with db.begin_nested():
                refund = RefundRequest(
                    id=refund_id,
                    user_id=user_id,
                    order_id=item.order_id,
                    order_item_id=item.id,
                    refund_type=body.refund_type,
                    reason=body.reason,
                    apply_amount=quote.apply_amount,  # 服务端算的金额，不信前端
                    refund_rule=quote.rule,  # 命中的规则，留作审计
                    refund_status="pending",
                    created_at=now,
                )
                db.add(refund)
                db.flush()  # 工单要引用退费单，先写入退费单
                ticket = ServiceTicket(
                    id=ticket_id,
                    user_id=user_id,
                    ticket_type="refund",
                    priority="high",
                    title="课程退费工单",
                    content=_ticket_content(item, body, quote.apply_amount),
                    ticket_status="pending",
                    related_order_item_id=item.id,
                    related_refund_id=refund.id,
                    created_at=now,
                )
                db.add(ticket)
                db.flush()
            break
        except IntegrityError:
            # 两种可能：别的请求抢先建了这个明细的退费单（部分唯一索引冲突），
            # 或者两个请求同时取到了同一个编号（主键冲突）。先看是不是前一种。
            existing = find_open_refund(db, item.id)
            if existing is not None:
                return _already_exists(db, existing, item)
            if attempt == MAX_ID_ATTEMPTS - 1:
                raise  # 重试过一次仍冲突，不是正常竞争，交给全局异常处理（INTERNAL_ERROR，可重试）

    return ok(
        f"退费申请 {refund.id} 已提交，预计退款 {quote.apply_amount:.2f} 元，已生成工单 {ticket.id}，请等待审核。",
        {
            "refund_request": refund_payload(refund, item.course_name),
            "ticket": ticket_payload(ticket),
        },
    )


@router.post("/api/v1/order-items/{item_id}/refund-requests")
def submit_refund_request(
    item_id: str,
    body: RefundRequestCreate,
    db: DbSession,
    me: Me,
    now: Now,
    idempotency_key: IdempotencyKey = None,
):
    """提交退费申请（幂等，SPEC-02 §1.5）。自动生成一张高优先级退费工单。

    结果（HTTP 都是 200，看 success / code）:
        ``OK``（成功）：data = ``{refund_request, ticket}``；
        ``ALREADY_EXISTS``（success=true）：该明细已有进行中的申请，data = ``{refund_request: 已有的}``；
        ``REFUND_NOT_ALLOWED``（失败）：不满足退费条件，message 就是不可退原因；
        ``ORDER_ITEM_NOT_FOUND``（失败）：明细不存在或不是本人的。
    ``refund_type`` 不合法、``reason`` 超过 300 字由参数校验拦截，返回 ``VALIDATION_ERROR``。
    带 ``Idempotency-Key`` 时重复提交返回与第一次完全相同的结果（规则见 common/idempotency.py）。
    """
    return run_idempotent(
        db,
        key=idempotency_key,
        user_id=me.user_id,
        operation=f"create_refund_request:{item_id}",
        action=lambda: _submit_refund(db, item_id, me.user_id, body, now),
    )


# ═════════════════ 退费申请列表 ═════════════════


@router.get("/api/v1/refund-requests")
def list_refund_requests(
    db: DbSession,
    me: Me,
    order_id: Annotated[str | None, Query(description="只看某个订单的退费申请，可选")] = None,
):
    """我的退费申请及处理进度，按申请时间倒序；可按订单筛选（SPEC-02 §1.5）。

    订单详情页"退费记录"区使用；AI 用它回答"我的退费到哪一步了"。
    指定的 ``order_id`` 不存在或不是本人的，返回 ``ORDER_NOT_FOUND`` / ``ORDER_FORBIDDEN``（与订单详情一致）。
    """
    stmt = (
        select(RefundRequest, OrderItem.course_name)
        .join(OrderItem, OrderItem.id == RefundRequest.order_item_id)
        .where(RefundRequest.user_id == me.user_id)
        .order_by(RefundRequest.created_at.desc(), RefundRequest.id.desc())
    )
    if order_id:
        order, error = lookup_own_order(db, order_id, me.user_id)
        if error:
            return error
        stmt = stmt.where(RefundRequest.order_id == order.id)
    data = [refund_payload(r, course_name) for r, course_name in db.execute(stmt)]
    return ok(f"共 {len(data)} 条退费申请", data)
