"""退费资格（能否退费）单元测试：SPEC-04 §5.1 的 R2 ~ R5 及其判断顺序。

纯函数测试，不碰数据库。金额计算（U-RF-01 ~ 10）属于 M1.9，不在这里。
"""

import pytest

from edu_service.common.cohorts import FINISHED, LIVE, OFFLINE, ONGOING, RECORDED, UPCOMING
from edu_service.common.refund_rules import RefundFacts, check_refundable


def facts(**kw) -> RefundFacts:
    """默认是"最普通的可退明细"：已支付、直播、进行中、没有退费单；用例按需覆盖个别字段。"""
    base = {"item_status": "paid", "delivery_mode": LIVE, "cohort_status": ONGOING}
    return RefundFacts(**{**base, **kw})


def test_refundable_when_no_rule_blocks():
    """没有任何规则拦截：可退，原因为 None。"""
    assert check_refundable(facts()) == (True, None)
    assert check_refundable(facts(cohort_status=UPCOMING))[0] is True  # 未开班可退
    assert check_refundable(facts(delivery_mode=OFFLINE))[0] is True


@pytest.mark.parametrize(
    ("status", "label"),
    [("pending", "待支付"), ("cancelled", "已取消"), ("refunded", "已退费")],
)
def test_r2_wrong_item_status(status, label):
    """R2：只有已支付 / 已完成的明细才能退。文案写明当前状态。"""
    ok, reason = check_refundable(facts(item_status=status))
    assert ok is False
    assert reason == f"订单明细当前状态为{label}，只有已支付或已完成的明细可以申请退费。"


@pytest.mark.parametrize(("status", "label"), [("pending", "待审核"), ("approved", "已通过")])
def test_r3_open_refund_blocks(status, label):
    """R3：已有待审核 / 已通过的退费单，不能重复申请；文案带退费单号与状态。"""
    ok, reason = check_refundable(facts(open_refund=("RF_0006", status)))
    assert ok is False
    assert reason == f"该班次已有{label}的退费申请 RF_0006，请等待处理结果。"


def test_r4_finished_cohort_or_completed_item():
    """R4：班次已结课，或明细已完成，按规则不予退费。"""
    expected = "班次已结课，按规则不予退费。如有特殊情况请转人工。"
    assert check_refundable(facts(cohort_status=FINISHED)) == (False, expected)
    assert check_refundable(facts(item_status="completed")) == (False, expected)  # 即使班次还在进行中


def test_r5_recorded_progress_over_50_percent():
    """R5：录播且视频进度超过 50% 不可退；正好 50% 仍可退（严格大于）；直播不看视频进度。"""
    msg = "录播课视频学习进度已超过 50%，按规则不予退费。"
    assert check_refundable(facts(delivery_mode=RECORDED, video_progress_percent=65)) == (False, msg)
    assert check_refundable(facts(delivery_mode=RECORDED, video_progress_percent=51)) == (False, msg)
    assert check_refundable(facts(delivery_mode=RECORDED, video_progress_percent=50)) == (True, None)
    assert check_refundable(facts(delivery_mode=LIVE, video_progress_percent=99)) == (True, None)


def test_rule_order_r2_before_r3():
    """判断顺序 R2 → R3：已退费的明细通常也有一张已退款的单，但此处没有进行中的单；
    若同时满足 R2 和 R3（异常数据），优先提示 R2 的"当前状态"。"""
    ok, reason = check_refundable(facts(item_status="refunded", open_refund=("RF_0003", "pending")))
    assert ok is False and "当前状态为已退费" in reason


def test_rule_order_r3_before_r4_and_r4_before_r5():
    """R3 先于 R4：已结课但还有未处理的退费单，提示"请等待处理结果"；
    R4 先于 R5：已结课的录播（理论上不会出现，录播恒为进行中）也先报 R4。"""
    _, reason = check_refundable(
        facts(cohort_status=FINISHED, open_refund=("RF_0001", "approved"))
    )
    assert "请等待处理结果" in reason
    _, reason = check_refundable(
        facts(delivery_mode=RECORDED, cohort_status=FINISHED, video_progress_percent=90)
    )
    assert "班次已结课" in reason
