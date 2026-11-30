"""退费资格（能否退费）单元测试：SPEC-04 §5.1 的 R2 ~ R5 及其判断顺序。

纯函数测试，不碰数据库。金额计算（U-RF-01 ~ 10）属于 M1.9，不在这里。
"""

from decimal import Decimal

import pytest

from edu_service.common.cohorts import FINISHED, LIVE, OFFLINE, ONGOING, RECORDED, UPCOMING
from edu_service.common.refund_rules import (
    R2,
    R3,
    R4,
    R5,
    ZERO_AMOUNT,
    RefundFacts,
    check_refundable,
    quote_refund,
)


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


# ═════════════════ 退费金额：U-RF-01 ~ U-RF-10（SPEC-06 §2.1，规则 SPEC-04 §5.2） ═════════════════

def qfacts(**kw) -> RefundFacts:
    """算金额用的事实：默认实付 2280、直播进行中、总 20 节、已上 0 节、购买 0 天、没有退费单。"""
    base = {
        "item_status": "paid", "delivery_mode": LIVE, "cohort_status": ONGOING,
        "payable_amount": Decimal(2280), "total_sessions": 20, "done_sessions": 0,
    }  # fmt: skip
    return RefundFacts(**{**base, **kw})


def test_u_rf_01_live_before_start_full_refund():
    """U-RF-01：直播，未开课，实付 2280 → 可退 / full_before_start / 2280.00。"""
    q = quote_refund(qfacts(cohort_status=UPCOMING))
    assert (q.refundable, q.rule, q.apply_amount) == (True, "full_before_start", Decimal("2280.00"))


def test_u_rf_02_live_started_by_sessions():
    """U-RF-02：直播，20 课次已上 6，实付 2280 → started_by_sessions / 1596.00（2280 × 14 ÷ 20）。"""
    q = quote_refund(qfacts(done_sessions=6))
    assert (q.refundable, q.rule, q.apply_amount) == (True, "started_by_sessions", Decimal("1596.00"))


def test_u_rf_03_recorded_within_7_days_low_progress_full():
    """U-RF-03：录播，购买 3 天，进度 8% → full_within_7_days / 全额。"""
    q = quote_refund(qfacts(delivery_mode=RECORDED, purchase_age_days=3, video_progress_percent=8))
    assert (q.refundable, q.rule, q.apply_amount) == (True, "full_within_7_days", Decimal("2280.00"))


def test_u_rf_04_recorded_within_7_days_but_progress_over_10():
    """U-RF-04：录播，购买 3 天，进度 12% → recorded_by_progress / 实付 × 0.88 = 2006.40。"""
    q = quote_refund(qfacts(delivery_mode=RECORDED, purchase_age_days=3, video_progress_percent=12))
    assert (q.refundable, q.rule, q.apply_amount) == (True, "recorded_by_progress", Decimal("2006.40"))


def test_u_rf_05_recorded_progress_62_not_refundable():
    """U-RF-05：录播，进度 62% → 不可退，原文案为 R5。"""
    q = quote_refund(qfacts(delivery_mode=RECORDED, video_progress_percent=62))
    assert (q.refundable, q.block_rule, q.rule, q.apply_amount) == (False, R5, "not_refundable", None)
    assert q.block_reason == "录播课视频学习进度已超过 50%，按规则不予退费。"


def test_u_rf_06_item_already_refunded():
    """U-RF-06：明细状态 refunded → 不可退，R2 文案。"""
    q = quote_refund(qfacts(item_status="refunded"))
    assert (q.refundable, q.block_rule) == (False, R2)
    assert "订单明细当前状态为已退费" in q.block_reason


def test_u_rf_07_open_refund_exists():
    """U-RF-07：已有待审核的退费单 → 不可退，R3 文案含退费单编号。"""
    q = quote_refund(qfacts(open_refund=("RF_0006", "pending")))
    assert (q.refundable, q.block_rule) == (False, R3)
    assert "RF_0006" in q.block_reason and "待审核" in q.block_reason


def test_u_rf_08_item_completed():
    """U-RF-08：明细状态 completed → 不可退，R4 文案。"""
    q = quote_refund(qfacts(item_status="completed"))
    assert (q.refundable, q.block_rule) == (False, R4)


def test_u_rf_09_zero_amount_is_not_refundable():
    """U-RF-09：计算结果为 0（20 节课全部已上，但班次还没到结课日期）→ 不可退。

    PDF 与 SPEC 都说"结果必须 > 0，否则视为不可退"，但没给文案；这里的文案是实现时补的。
    """
    q = quote_refund(qfacts(done_sessions=20))
    assert (q.refundable, q.block_rule, q.apply_amount) == (False, ZERO_AMOUNT, None)
    assert "可退金额为 0" in q.block_reason


def test_u_rf_10_rounding():
    """U-RF-10：实付 999，9 节课已上 2 节 → 999 × 7 ÷ 9 = 777.00。

    再补一个必须"四舍五入"的：实付 1 元、8 节课已上 7 节 → 1 × 1 ÷ 8 = 0.125，
    四舍五入得 0.13；Python 默认的"银行家舍入"会得到 0.12，那是不对的。
    """
    q = quote_refund(qfacts(payable_amount=Decimal(999), total_sessions=9, done_sessions=2))
    assert q.apply_amount == Decimal("777.00")
    q = quote_refund(qfacts(payable_amount=Decimal(1), total_sessions=8, done_sessions=7))
    assert q.apply_amount == Decimal("0.13")


def test_quote_formula_text():
    """预估的计算过程文案（SPEC-02 §1.5 示例）：2280.00 × 未上课次 12 ÷ 总课次 20。"""
    q = quote_refund(qfacts(done_sessions=8))
    assert q.formula == "2280.00 × 未上课次 12 ÷ 总课次 20" and q.apply_amount == Decimal("1368.00")
    assert quote_refund(qfacts(item_status="refunded")).formula is None


def test_recorded_boundaries():
    """录播的边界：购买正好 7 天、进度正好 10% 仍算全额；超过 7 天或进度 11% 改按进度；
    进度 50% 仍可退（按 50%），51% 不可退。"""
    full = {"delivery_mode": RECORDED}
    assert quote_refund(qfacts(**full, purchase_age_days=7, video_progress_percent=10)).rule == "full_within_7_days"
    q = quote_refund(qfacts(**full, purchase_age_days=7.01, video_progress_percent=10))
    assert (q.rule, q.apply_amount) == ("recorded_by_progress", Decimal("2052.00"))
    assert quote_refund(qfacts(**full, purchase_age_days=1, video_progress_percent=11)).rule == "recorded_by_progress"
    q = quote_refund(qfacts(**full, purchase_age_days=30, video_progress_percent=50))
    assert (q.rule, q.apply_amount) == ("recorded_by_progress", Decimal("1140.00"))
    assert quote_refund(qfacts(**full, video_progress_percent=51)).refundable is False


def test_offline_follows_live_rules():
    """线下和直播同一套规则：未开课全额，开课后按未上课次比例。"""
    assert quote_refund(qfacts(delivery_mode=OFFLINE, cohort_status=UPCOMING)).rule == "full_before_start"
    q = quote_refund(qfacts(delivery_mode=OFFLINE, done_sessions=5))
    assert (q.rule, q.apply_amount) == ("started_by_sessions", Decimal("1710.00"))


def test_missing_session_info_is_not_refundable():
    """直播已开课但查不到课次（total=0）：没法按比例算，按"金额为 0"处理，不会除零崩溃。"""
    q = quote_refund(qfacts(total_sessions=0, done_sessions=0))
    assert (q.refundable, q.block_rule) == (False, ZERO_AMOUNT)
