"""运行时新建对象的编号生成（SPEC-03 §1.3）。

在整体架构里的位置：
    种子数据的编号是写死的（ORDER_0002、COHORT_0003……），本期运行时只会新建两种对象：
    退费单（``RF_xxxx``）和服务工单（``TK_xxxx``）。它们的编号规则是"当前最大序号 + 1"。

对应 SPEC：SPEC-03 §1.3——在同一事务内生成；冲突时重试一次。
"冲突"指两个请求同时算出了同一个"下一个号"，后写入的那个会因主键重复失败，
所以调用方（退费、新建工单）要准备好捕获这个失败并重新取号再试一次。
"""

from sqlalchemy import Integer, cast, func, select
from sqlalchemy.orm import Session


def next_sequence_id(db: Session, model, prefix: str) -> str:
    """返回 ``{prefix}_{最大序号+1:04d}``，例如已有 RF_0006 时返回 ``RF_0007``。

    参数:
        db: 数据库会话（取号和后面的插入必须在同一个事务里）。
        model: 带 ``id`` 主键列的 ORM 类（RefundRequest / ServiceTicket）。
        prefix: 编号前缀，不含下划线（"RF"、"TK"）。

    为什么用"取数字部分的最大值"而不是直接对字符串取 max：字符串比较是逐字符的，
    编号长到 5 位（RF_10000）时会比 RF_9999 小，取到错误的"最大值"。
    ``substr(id, n)`` 从第 n 个字符（从 1 数）开始截取，这里跳过 "RF_" 这样的前缀，
    再转成整数取最大。表是空的时 max 为 NULL，从 1 开始。
    """
    start = len(prefix) + 2  # 跳过 "前缀" 和 "_"
    current = db.scalar(select(func.max(cast(func.substr(model.id, start), Integer))))
    return f"{prefix}_{(current or 0) + 1:04d}"
