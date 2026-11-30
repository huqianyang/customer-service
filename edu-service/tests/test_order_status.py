"""订单状态汇总的单元测试：U-OS-01 ~ U-OS-06（SPEC-06 §2.2，规则见 SPEC-04 §4.2）。

纯函数测试，不碰数据库。表里每一行规则对应一条用例，再补几条边界情况。
"""

import pytest

from edu_service.common.orders import derive_order_status


@pytest.mark.parametrize(
    ("case", "items", "expected"),
    [
        ("U-OS-01 全部待支付", ["pending"], "pending"),
        ("U-OS-02 全部已取消", ["cancelled", "cancelled"], "cancelled"),
        ("U-OS-03 全部已退费", ["refunded", "refunded"], "refunded"),
        ("U-OS-04 部分已退费，其余已支付", ["refunded", "paid"], "partial_refunded"),
        ("U-OS-04b 部分已退费，其余已完成", ["refunded", "completed"], "partial_refunded"),
        ("U-OS-05 全部已完成", ["completed", "completed"], "completed"),
        ("U-OS-06 其他：已支付", ["paid"], "paid"),
        ("U-OS-06b 其他：已支付 + 已完成", ["paid", "completed"], "paid"),
    ],
)
def test_u_os_rows(case, items, expected):
    """SPEC-04 §4.2 汇总表的每一行：明细状态组合 → 期望的订单状态。"""
    assert derive_order_status(items) == expected, case


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        (["pending", "paid"], "paid"),  # 混合了待支付：落到"其他"，按已支付算
        (["cancelled", "paid"], "paid"),  # 取消了一部分，其余已支付
        (["refunded", "cancelled"], "paid"),  # 表里没有这个组合，按"其他"处理
        (["refunded", "paid", "completed"], "partial_refunded"),
        (["paid", "paid", "paid"], "paid"),
    ],
)
def test_mixed_combinations_fall_back_to_paid(items, expected):
    """表里没有单独列出的混合组合：按"其他"处理，结果是 paid；部分退费仍要求其余全是 paid/completed。"""
    assert derive_order_status(items) == expected


def test_accepts_any_iterable_and_ignores_duplicates_and_order():
    """入参可以是生成器；明细的顺序、重复个数不影响结果（只看"有哪几种状态"）。"""
    assert derive_order_status(s for s in ("paid", "refunded")) == "partial_refunded"
    assert derive_order_status(["refunded", "paid"]) == derive_order_status(["paid", "refunded", "paid"])
