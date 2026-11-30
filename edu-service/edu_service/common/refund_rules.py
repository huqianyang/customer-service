"""退费规则：判断一个订单明细"能不能退"（纯函数，不碰数据库）。

在整体架构里的位置：
    订单接口给每个明细带上 ``refundable`` / ``refund_block_reason``（SPEC-02 §1.4），
    前端和 AI 都**只信这个结论**，自己不判断。M1.9 会在本文件里继续加入"能退多少"的金额计算
    （quote、提交退费），两部分共用同一份规则，所以单独成文件、与数据库解耦，方便写单元测试。

对应 SPEC：SPEC-04 §5.1（能否退费，R1–R5）。R1（明细不属于当前学员）要查归属，
由调用方在进入本函数前处理，本函数只负责 R2–R5。

注意：不可退原因（``reason``）是**给学员看的完整中文句子**，AI 会原样转述，文案以 SPEC 为准，不要随意改字。
"""

from dataclasses import dataclass

from edu_service.common.cohorts import FINISHED, RECORDED
from edu_service.common.labels import ITEM_STATUS_LABELS, REFUND_STATUS_LABELS

# 录播视频进度超过这个百分比就不予退费（R5，严格大于：正好 50% 仍可退）
RECORDED_MAX_REFUNDABLE_PROGRESS = 50


@dataclass(frozen=True)
class RefundFacts:
    """判断能否退费所需的全部事实。由调用方从数据库查好后传入。

    属性:
        item_status: 订单明细状态。
        delivery_mode: 班次授课方式。
        cohort_status: 班次状态（upcoming / ongoing / finished，见 common/cohorts.py）。
        open_refund: 该明细当前进行中的退费单 ``(退费单号, 状态)``，没有则 None。
                     "进行中"指 pending 或 approved。
        video_progress_percent: 报名的视频进度（看完的视频数 ÷ 视频总数 × 100，取整）；
                                只有录播班次用到，其他情况传 0 即可。
    """

    item_status: str
    delivery_mode: str
    cohort_status: str
    open_refund: tuple[str, str] | None = None
    video_progress_percent: int = 0


def check_refundable(facts: RefundFacts) -> tuple[bool, str | None]:
    """按 R2 → R5 的顺序判断，**命中即停**（SPEC-04 §5.1）。

    =====  ===========================================  ==========================================
    规则    条件                                          不可退时的原因文案
    =====  ===========================================  ==========================================
    R2     明细状态不是 paid / completed                  订单明细当前状态为{状态}，只有已支付或已完成的明细可以申请退费。
    R3     已有进行中（待审核/已通过）的退费单              该班次已有{状态}的退费申请 {RF 编号}，请等待处理结果。
    R4     明细已完成，或班次已结课                        班次已结课，按规则不予退费。如有特殊情况请转人工。
    R5     录播且视频进度 > 50%                           录播课视频学习进度已超过 50%，按规则不予退费。
    =====  ===========================================  ==========================================

    返回: ``(能否退费, 不可退原因)``；能退时原因为 None。
    顺序有意义：例如已退费的明细同时"已有退费单"，应优先提示 R2 的"当前状态为已退费"，
    而不是 R3 的"请等待处理结果"。
    """
    # R2：状态不对（待支付、已取消、已退费）
    if facts.item_status not in ("paid", "completed"):
        label = ITEM_STATUS_LABELS[facts.item_status]
        return False, f"订单明细当前状态为{label}，只有已支付或已完成的明细可以申请退费。"

    # R3：已经有一张在处理的退费单，不能重复申请
    if facts.open_refund is not None:
        refund_id, refund_status = facts.open_refund
        label = REFUND_STATUS_LABELS[refund_status]
        return False, f"该班次已有{label}的退费申请 {refund_id}，请等待处理结果。"

    # R4：学完了 / 班次已结束
    if facts.item_status == "completed" or facts.cohort_status == FINISHED:
        return False, "班次已结课，按规则不予退费。如有特殊情况请转人工。"

    # R5：录播看得太多
    if (
        facts.delivery_mode == RECORDED
        and facts.video_progress_percent > RECORDED_MAX_REFUNDABLE_PROGRESS
    ):
        return False, "录播课视频学习进度已超过 50%，按规则不予退费。"

    return True, None
