"""订单与支付接口：订单列表、订单详情、支付记录、取消订单。

在整体架构里的位置：
    学员端"我的订单"页、订单详情页调用；ai-service 的工具 ``list_orders`` / ``get_order`` /
    ``list_payments`` 也调用。其中 ``get_order`` 是 AI 生成"申请退费""查看订单详情"按钮的前置条件，
    所以订单里每个明细都带着服务端算好的 ``refundable`` / ``refund_block_reason``，
    前端和 AI 都以它为准，不自行判断（SPEC-02 §1.4）。
    **取消订单只能由学员在页面上点击触发，AI 不调用**（AI 只读，PRD 已定决策）。

对应 SPEC：SPEC-02 §1.4、SPEC-04 §4（订单 / 明细状态与汇总、取消规则）、§5.1（能否退费）。
权限：整个 ``/orders`` 只允许学员访问**本人**的订单（SPEC-02 §1.4 标注为 user）。

错误码的区别（SPEC-02 §1.4 / §4）：
    查看订单详情 / 支付记录：订单不存在 → ``ORDER_NOT_FOUND``；订单属于别人 → ``ORDER_FORBIDDEN``；
    取消订单：不存在**或**非本人 → 都是 ``ORDER_NOT_FOUND``（写操作不暴露别人订单是否存在）。
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header
from sqlalchemy import select
from sqlalchemy.orm import Session

from edu_service.common.auth import Principal, require_user
from edu_service.common.clock import get_now, iso, today_of
from edu_service.common.cohorts import RECORDED, cohort_status
from edu_service.common.idempotency import KEY_MAX_LENGTH, run_idempotent
from edu_service.common.labels import (
    CHANNEL_LABELS,
    ITEM_STATUS_LABELS,
    ORDER_STATUS_LABELS,
    PAYMENT_STATUS_LABELS,
)
from edu_service.common.orders import derive_order_status
from edu_service.common.refund_rules import RefundFacts, check_refundable
from edu_service.common.result import fail, money, ok
from edu_service.common.study import completed_videos, percent, session_stats
from edu_service.database import get_db
from edu_service.models import (
    Cohort,
    Enrollment,
    Order,
    OrderItem,
    Payment,
    RefundRequest,
)

router = APIRouter(prefix="/api/v1/orders", tags=["订单与支付"])

DbSession = Annotated[Session, Depends(get_db)]
Me = Annotated[Principal, Depends(require_user)]
Now = Annotated[datetime, Depends(get_now)]
# 幂等键请求头（SPEC-02 §0.3）。FastAPI 会把参数名里的下划线换成连字符，对应 "Idempotency-Key"。
IdempotencyKey = Annotated[
    str | None,
    Header(max_length=KEY_MAX_LENGTH, description="幂等键，前端每次打开表单生成一个 uuid"),
]

# 进行中的退费单状态：这两种会占用"同一明细只能有一个进行中退费单"的名额（SPEC-03 部分唯一索引）
OPEN_REFUND_STATUSES = ("pending", "approved")


# ═════════════════ 订单数据组装 ═════════════════


def build_order_payloads(db: Session, orders: list[Order], now: datetime) -> list[dict]:
    """把一批订单转成接口返回的 ``Order`` 结构（SPEC-02 §1.4），每个明细带上能否退费的结论。

    为避免"每个明细各查几次库"，先把整批订单需要的数据一次性查好再逐个判断：
    明细、班次、报名、进行中的退费单、录播的视频统计，各一条 SQL。

    参数:
        orders: 订单列表（顺序即输出顺序）。
        now: "现在"，用来判断班次是否已结课。
    """
    if not orders:
        return []
    order_ids = [o.id for o in orders]
    items = db.scalars(
        select(OrderItem).where(OrderItem.order_id.in_(order_ids)).order_by(OrderItem.id)
    ).all()
    item_ids = [i.id for i in items]
    cohorts = {
        c.id: c
        for c in db.scalars(select(Cohort).where(Cohort.id.in_({i.cohort_id for i in items})))
    }
    enrollments = {
        e.order_item_id: e
        for e in db.scalars(select(Enrollment).where(Enrollment.order_item_id.in_(item_ids)))
    }
    # 每个明细进行中的退费单（唯一索引保证每个明细最多一条）
    open_refunds = {
        r.order_item_id: (r.id, r.refund_status)
        for r in db.scalars(
            select(RefundRequest).where(
                RefundRequest.order_item_id.in_(item_ids),
                RefundRequest.refund_status.in_(OPEN_REFUND_STATUSES),
            )
        )
    }
    # 录播班次的视频进度（规则 R5 用）：看完的视频数 ÷ 视频总数
    recorded = [e for e in enrollments.values() if cohorts[e.cohort_id].delivery_mode == RECORDED]
    totals = session_stats(db, [e.cohort_id for e in recorded], now)
    done = completed_videos(db, [e.id for e in recorded])
    video_percent = {
        e.order_item_id: percent(done.get(e.id, 0), totals.get(e.cohort_id, {}).get("videos", 0))
        for e in recorded
    }

    today = today_of(now)
    items_by_order: dict[str, list[dict]] = {}
    for item in items:
        cohort = cohorts[item.cohort_id]
        refundable, reason = check_refundable(
            RefundFacts(
                item_status=item.item_status,
                delivery_mode=cohort.delivery_mode,
                cohort_status=cohort_status(
                    cohort.delivery_mode, cohort.start_date, cohort.end_date, today
                ),
                open_refund=open_refunds.get(item.id),
                video_progress_percent=video_percent.get(item.id, 0),
            )
        )
        items_by_order.setdefault(item.order_id, []).append(
            {
                "id": item.id,
                "cohort_id": item.cohort_id,
                "course_name": item.course_name,
                "cohort_name": item.cohort_name,
                "item_status": item.item_status,
                "item_status_label": ITEM_STATUS_LABELS[item.item_status],
                "payable_amount": money(item.payable_amount),
                "refundable": refundable,
                "refund_block_reason": reason,
            }
        )

    return [
        {
            "id": o.id,
            "order_status": o.order_status,
            "order_status_label": ORDER_STATUS_LABELS[o.order_status],
            "total_amount": money(o.total_amount),
            "created_at": iso(o.created_at),
            "items": items_by_order.get(o.id, []),
        }
        for o in orders
    ]


def _lookup_for_read(db: Session, order_id: str, user_id: str) -> tuple[Order | None, dict | None]:
    """读接口的订单归属检查：返回 (订单, 失败响应)，二者必有一个为 None。

    不存在 → ``ORDER_NOT_FOUND``；属于别人 → ``ORDER_FORBIDDEN``（SPEC-02 §1.4、A-E-04）。
    """
    order = db.get(Order, order_id)
    if order is None:
        return None, fail("ORDER_NOT_FOUND", f"没有找到订单 {order_id}，请确认订单编号是否正确。")
    if order.user_id != user_id:
        return None, fail("ORDER_FORBIDDEN", f"订单 {order_id} 不属于当前账号，无法查看。")
    return order, None


# ═════════════════ 查询 ═════════════════


@router.get("")
def list_orders(db: DbSession, me: Me, now: Now):
    """我的订单列表：全部订单及明细，按下单时间倒序（SPEC-02 §1.4）。

    每个明细带 ``refundable`` 和 ``refund_block_reason``。AI 用它按课程名找订单。
    """
    orders = db.scalars(
        select(Order).where(Order.user_id == me.user_id).order_by(Order.created_at.desc(), Order.id)
    ).all()
    return ok(f"共 {len(orders)} 个订单", build_order_payloads(db, list(orders), now))


@router.get("/{order_id}")
def get_order(order_id: str, db: DbSession, me: Me, now: Now):
    """订单详情（SPEC-02 §1.4）。AI 生成退费、订单详情按钮前必须调用它确认。

    失败: ``ORDER_NOT_FOUND``、``ORDER_FORBIDDEN``。
    """
    order, error = _lookup_for_read(db, order_id, me.user_id)
    if error:
        return error
    payload = build_order_payloads(db, [order], now)[0]
    return ok(f"订单 {order.id}：{ORDER_STATUS_LABELS[order.order_status]}", payload)


@router.get("/{order_id}/payments")
def list_payments(order_id: str, db: DbSession, me: Me):
    """订单的支付记录：金额、渠道、状态、支付时间（SPEC-02 §1.4）。失败码同订单详情。"""
    order, error = _lookup_for_read(db, order_id, me.user_id)
    if error:
        return error
    payments = db.scalars(
        select(Payment).where(Payment.order_id == order.id).order_by(Payment.id)
    ).all()
    data = [
        {
            "id": p.id,
            "order_id": p.order_id,
            "amount": money(p.amount),
            "channel": p.channel,
            "channel_label": CHANNEL_LABELS[p.channel],
            "payment_status": p.payment_status,
            "payment_status_label": PAYMENT_STATUS_LABELS[p.payment_status],
            "paid_at": iso(p.paid_at),
        }
        for p in payments
    ]
    return ok(f"订单 {order.id} 共有 {len(data)} 条支付记录", data)


# ═════════════════ 取消订单 ═════════════════


def _cancel_order(db: Session, order_id: str, user_id: str, now: datetime) -> dict:
    """取消订单的业务处理（SPEC-04 §4.3），只修改数据、不提交（由 run_idempotent 统一提交）。

    ===============  =========================================================
    订单当前状态       结果
    ===============  =========================================================
    pending          订单与全部明细 → cancelled，未支付的支付记录 → closed，``OK``
    cancelled        ``ALREADY_CANCELLED``（success=true，重复取消不算错）
    其他              ``ORDER_NOT_CANCELLABLE``，message 写明当前状态
    不存在 / 非本人    ``ORDER_NOT_FOUND``
    ===============  =========================================================

    先对订单行加锁（``FOR UPDATE``）再判断，避免两个取消请求同时进来、各自都看到 pending。
    """
    order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if order is None or order.user_id != user_id:
        return fail("ORDER_NOT_FOUND", f"没有找到订单 {order_id}，请确认订单编号是否正确。")

    if order.order_status == "cancelled":
        payload = build_order_payloads(db, [order], now)[0]
        return ok(f"订单 {order.id} 已经是取消状态", payload, code="ALREADY_CANCELLED")

    if order.order_status != "pending":
        label = ORDER_STATUS_LABELS[order.order_status]
        return fail(
            "ORDER_NOT_CANCELLABLE", f"订单当前状态为{label}，只有待支付订单可以取消。"
        )

    items = db.scalars(select(OrderItem).where(OrderItem.order_id == order.id)).all()
    for item in items:
        item.item_status = "cancelled"
    # 订单状态不手工指定，而是按明细汇总（SPEC-04 §4.2），保证两者一致
    order.order_status = derive_order_status(i.item_status for i in items)
    # 还没付款的支付记录随订单一起关闭（SPEC 未明确写，属于合理的配套处理）
    for payment in db.scalars(
        select(Payment).where(Payment.order_id == order.id, Payment.payment_status == "pending")
    ):
        payment.payment_status = "closed"
    db.flush()
    payload = build_order_payloads(db, [order], now)[0]
    return ok(f"订单 {order.id} 已取消", payload)


@router.post("/{order_id}/cancel")
def cancel_order(
    order_id: str,
    db: DbSession,
    me: Me,
    now: Now,
    idempotency_key: IdempotencyKey = None,
):
    """取消一笔待支付订单（幂等，SPEC-02 §1.4）。只由学员在订单页面点击触发，AI 不调用。

    带上 ``Idempotency-Key`` 请求头时，重复提交返回与第一次完全相同的结果；
    同一个 key 用于别的订单 / 别的操作 / 别的用户返回 409（规则见 common/idempotency.py）。
    """
    return run_idempotent(
        db,
        key=idempotency_key,
        user_id=me.user_id,
        operation=f"cancel_order:{order_id}",
        action=lambda: _cancel_order(db, order_id, me.user_id, now),
    )
