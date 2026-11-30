"""为退费规则查齐"事实"：把数据库里的数据组装成 ``RefundFacts``。

在整体架构里的位置：
    ``refund_rules.py`` 是不碰数据库的纯函数，它需要的输入（班次状态、有没有进行中的退费单、
    视频进度、已上课次、购买多久了……）由本模块从数据库查出来。
    订单接口（给每个明细带 refundable）和退费接口（预估、提交）都调用同一个函数，
    保证两处看到的"能不能退"一模一样。

为什么批量查：订单列表一次有好几个明细，逐个明细各查几次库太慢；
这里对一批明细只发固定的几条 SQL（明细所属订单、班次、报名、进行中退费单、课次统计、视频统计）。
"""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from edu_service.common.clock import today_of
from edu_service.common.cohorts import RECORDED, cohort_status
from edu_service.common.refund_rules import RefundFacts
from edu_service.common.study import completed_videos, percent, session_stats
from edu_service.models import Cohort, Enrollment, Order, OrderItem, RefundRequest

# 进行中的退费单状态：这两种会占用"同一明细只能有一个进行中退费单"的名额（SPEC-03 部分唯一索引）
OPEN_REFUND_STATUSES = ("pending", "approved")


def find_open_refund(db: Session, item_id: str) -> RefundRequest | None:
    """查某个明细当前进行中（待审核 / 已通过）的退费单，没有返回 None。

    单独提供给"提交退费"用：并发冲突后要重新确认"是不是别人抢先建了单"。
    """
    return db.scalar(
        select(RefundRequest).where(
            RefundRequest.order_item_id == item_id,
            RefundRequest.refund_status.in_(OPEN_REFUND_STATUSES),
        )
    )


def build_refund_facts(
    db: Session, items: list[OrderItem], now: datetime
) -> dict[str, RefundFacts]:
    """批量为订单明细组装 ``RefundFacts``，返回 ``{明细编号: RefundFacts}``。

    参数:
        items: 要判断的订单明细（可以来自不同订单）。
        now: "现在"，用于判断班次状态、已上课次、购买了多少天。
    """
    if not items:
        return {}
    item_ids = [i.id for i in items]
    orders = {
        o.id: o
        for o in db.scalars(select(Order).where(Order.id.in_({i.order_id for i in items})))
    }
    cohorts = {
        c.id: c for c in db.scalars(select(Cohort).where(Cohort.id.in_({i.cohort_id for i in items})))
    }
    enrollments = {
        e.order_item_id: e
        for e in db.scalars(select(Enrollment).where(Enrollment.order_item_id.in_(item_ids)))
    }
    open_refunds = {
        r.order_item_id: (r.id, r.refund_status)
        for r in db.scalars(
            select(RefundRequest).where(
                RefundRequest.order_item_id.in_(item_ids),
                RefundRequest.refund_status.in_(OPEN_REFUND_STATUSES),
            )
        )
    }
    # 课次统计（直播/线下按课次退费用；录播算视频进度用）与已看完视频数
    sessions = session_stats(db, list({i.cohort_id for i in items}), now)
    done_videos = completed_videos(db, [e.id for e in enrollments.values()])

    today = today_of(now)
    result: dict[str, RefundFacts] = {}
    for item in items:
        cohort = cohorts[item.cohort_id]
        order = orders[item.order_id]
        enrollment = enrollments.get(item.id)
        stats = sessions.get(cohort.id, {})

        video_progress = 0
        if cohort.delivery_mode == RECORDED and enrollment is not None:
            video_progress = percent(done_videos.get(enrollment.id, 0), stats.get("videos", 0))

        # 购买时间：以支付时间为准（未支付的明细没有支付时间，用下单时间兜底；反正会被 R2 拦住）
        purchased_at = order.paid_at or order.created_at
        age_days = max((now - purchased_at).total_seconds(), 0) / 86400

        result[item.id] = RefundFacts(
            item_status=item.item_status,
            delivery_mode=cohort.delivery_mode,
            cohort_status=cohort_status(cohort.delivery_mode, cohort.start_date, cohort.end_date, today),
            open_refund=open_refunds.get(item.id),
            video_progress_percent=video_progress,
            payable_amount=item.payable_amount,
            total_sessions=stats.get("total", 0),
            done_sessions=stats.get("done", 0),
            purchase_age_days=age_days,
        )
    return result
