"""订单状态汇总规则（纯函数）。

在整体架构里的位置：
    订单没有自己独立维护的状态，而是由它的各个明细状态**汇总**出来（SPEC-04 §4.2）。
    取消订单、（以后的）退费完成，都是先改明细状态，再调用这里重新算订单状态，
    这样订单状态永远和明细一致，不会出现"明细都退了订单还显示已支付"。

对应 SPEC：SPEC-04 §4.2；单元测试 U-OS-01 ~ U-OS-06（SPEC-06 §2.2）。
"""

from collections.abc import Iterable


def derive_order_status(item_statuses: Iterable[str]) -> str:
    """按明细状态汇总出订单状态。规则按下表**从上到下**依次判断，命中即返回：

    =============================================  ================
    明细情况                                        订单状态
    =============================================  ================
    全部 pending                                    pending
    全部 cancelled                                  cancelled
    全部 refunded                                   refunded
    部分 refunded，其余是 paid / completed           partial_refunded
    全部 completed                                  completed
    其他（含 paid）                                  paid
    =============================================  ================

    参数:
        item_statuses: 订单下全部明细的状态（至少一个）。
    返回: 订单状态码。
    """
    statuses = set(item_statuses)
    if statuses == {"pending"}:
        return "pending"
    if statuses == {"cancelled"}:
        return "cancelled"
    if statuses == {"refunded"}:
        return "refunded"
    if "refunded" in statuses and statuses <= {"refunded", "paid", "completed"}:
        return "partial_refunded"
    if statuses == {"completed"}:
        return "completed"
    return "paid"
