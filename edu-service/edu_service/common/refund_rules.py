"""退费规则：判断一个订单明细"能不能退"和"能退多少"（纯函数，不碰数据库）。

在整体架构里的位置：
    订单接口给每个明细带 ``refundable`` / ``refund_block_reason``（SPEC-02 §1.4），
    退费接口算预估金额、校验提交（SPEC-02 §1.5）——两处都只调用本文件，规则只有一份。
    前端和 AI 都**只信服务端的结论**，不自行判断。
    单独成文件、与数据库解耦，是为了能用 U-RF-01 ~ U-RF-10 这样的单元测试把规则逐条锁死。

对应 SPEC：SPEC-04 §5.1（能否退费，R1–R5）、§5.2（退费金额）；规则原文见知识库《课程退费规则》。
R1（明细不属于当前学员）要查归属，由调用方在进入本模块前处理，这里只负责 R2 之后。

注意：不可退原因（``reason``）是**给学员看的完整中文句子**，AI 会原样转述，文案以 SPEC 为准，不要随意改字。
金额一律用 Decimal 计算，不用 float（浮点数有精度误差）。
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from edu_service.common.cohorts import FINISHED, RECORDED, UPCOMING
from edu_service.common.labels import ITEM_STATUS_LABELS, REFUND_STATUS_LABELS

# 录播视频进度超过这个百分比就不予退费（R5，严格大于：正好 50% 仍可退）
RECORDED_MAX_REFUNDABLE_PROGRESS = 50
# 录播"全额退费"的条件：购买不超过 7 天，且视频进度不超过 10%（SPEC-04 §5.2）
FULL_REFUND_MAX_DAYS = 7
FULL_REFUND_MAX_PROGRESS = 10

# 退费规则编码（SPEC-02 §1.5 的 rule 取值）。写进退费单的 refund_rule 列，留作审计。
RULE_FULL_BEFORE_START = "full_before_start"  # 直播/线下，班次未开课：全额
RULE_STARTED_BY_SESSIONS = "started_by_sessions"  # 直播/线下，已开课：按未上课次比例
RULE_FULL_WITHIN_7_DAYS = "full_within_7_days"  # 录播，7 天内且进度 ≤10%：全额
RULE_RECORDED_BY_PROGRESS = "recorded_by_progress"  # 录播，其余且进度 ≤50%：按进度
RULE_NOT_REFUNDABLE = "not_refundable"  # 不可退

# 不可退的具体规则编号（Eligibility.rule）。R3 要单独识别：提交退费时 R3 表示"已有进行中申请"，
# 返回 ALREADY_EXISTS（成功）而不是 REFUND_NOT_ALLOWED（失败）。
R2, R3, R4, R5, ZERO_AMOUNT = "R2", "R3", "R4", "R5", "ZERO_AMOUNT"

CENT = Decimal("0.01")


@dataclass(frozen=True)
class RefundFacts:
    """判断能否退费、算退多少所需的全部事实。由调用方从数据库查好后传入。

    属性:
        item_status: 订单明细状态。
        delivery_mode: 班次授课方式。
        cohort_status: 班次状态（upcoming / ongoing / finished，见 common/cohorts.py）。
        open_refund: 该明细当前进行中的退费单 ``(退费单号, 状态)``，没有则 None。
                     "进行中"指 pending 或 approved。
        video_progress_percent: 报名的视频进度（看完的视频数 ÷ 视频总数 × 100，取整）；
                                只有录播班次用到，其他情况传 0 即可。
        payable_amount: 明细实付金额（Decimal）。算金额时用，只判断资格时可以不传。
        total_sessions: 班次总课次数（直播/线下按课次比例退费时用）。
        done_sessions: 已上课次数 = 开始时间早于现在的课次，不论是否出勤（SPEC-04 §5.2）。
        purchase_age_days: 购买（支付）到现在过去了多少天，可以是小数（录播 7 天内全额时用）。
    """

    item_status: str
    delivery_mode: str
    cohort_status: str
    open_refund: tuple[str, str] | None = None
    video_progress_percent: int = 0
    payable_amount: Decimal = Decimal(0)
    total_sessions: int = 0
    done_sessions: int = 0
    purchase_age_days: float = 0


@dataclass(frozen=True)
class Eligibility:
    """能否退费的判断结果。

    属性:
        rule: 命中的不可退规则编号（R2/R3/R4/R5）；能退时为 None。
        reason: 不可退原因（给学员看的句子）；能退时为 None。
    """

    rule: str | None = None
    reason: str | None = None

    @property
    def refundable(self) -> bool:
        return self.rule is None


@dataclass(frozen=True)
class RefundQuote:
    """退费预估结果（SPEC-02 §1.5 refund-quote 的内容）。

    属性:
        refundable: 能否退费。
        block_rule: 不可退时命中的规则编号（R2/R3/R4/R5/ZERO_AMOUNT）。
        block_reason: 不可退原因。
        apply_amount: 预计退费金额（Decimal，已四舍五入到分）；不可退时为 None。
        rule: 金额计算用的规则编码（RULE_*）；不可退时为 ``not_refundable``。
        formula: 给人看的计算过程，如 ``2280.00 × 未上课次 12 ÷ 总课次 20``；不可退时为 None。
    """

    refundable: bool
    block_rule: str | None
    block_reason: str | None
    apply_amount: Decimal | None
    rule: str
    formula: str | None


def evaluate_eligibility(facts: RefundFacts) -> Eligibility:
    """按 R2 → R5 的顺序判断，**命中即停**（SPEC-04 §5.1）。

    =====  ===========================================  ==========================================
    规则    条件                                          不可退时的原因文案
    =====  ===========================================  ==========================================
    R2     明细状态不是 paid / completed                  订单明细当前状态为{状态}，只有已支付或已完成的明细可以申请退费。
    R3     已有进行中（待审核/已通过）的退费单              该班次已有{状态}的退费申请 {RF 编号}，请等待处理结果。
    R4     明细已完成，或班次已结课                        班次已结课，按规则不予退费。如有特殊情况请转人工。
    R5     录播且视频进度 > 50%                           录播课视频学习进度已超过 50%，按规则不予退费。
    =====  ===========================================  ==========================================

    顺序有意义：例如已退费的明细同时"已有退费单"，应优先提示 R2 的"当前状态为已退费"，
    而不是 R3 的"请等待处理结果"。
    """
    # R2：状态不对（待支付、已取消、已退费）
    if facts.item_status not in ("paid", "completed"):
        label = ITEM_STATUS_LABELS[facts.item_status]
        return Eligibility(R2, f"订单明细当前状态为{label}，只有已支付或已完成的明细可以申请退费。")

    # R3：已经有一张在处理的退费单，不能重复申请
    if facts.open_refund is not None:
        refund_id, refund_status = facts.open_refund
        label = REFUND_STATUS_LABELS[refund_status]
        return Eligibility(R3, f"该班次已有{label}的退费申请 {refund_id}，请等待处理结果。")

    # R4：学完了 / 班次已结束
    if facts.item_status == "completed" or facts.cohort_status == FINISHED:
        return Eligibility(R4, "班次已结课，按规则不予退费。如有特殊情况请转人工。")

    # R5：录播看得太多
    if (
        facts.delivery_mode == RECORDED
        and facts.video_progress_percent > RECORDED_MAX_REFUNDABLE_PROGRESS
    ):
        return Eligibility(R5, "录播课视频学习进度已超过 50%，按规则不予退费。")

    return Eligibility()


def check_refundable(facts: RefundFacts) -> tuple[bool, str | None]:
    """``evaluate_eligibility`` 的简化形式：返回 ``(能否退费, 不可退原因)``。

    订单接口只需要这两项，不关心具体命中哪条规则。
    """
    result = evaluate_eligibility(facts)
    return result.refundable, result.reason


def _money(value: Decimal) -> Decimal:
    """四舍五入（ROUND_HALF_UP，0.125 → 0.13）保留 2 位。

    不用 Python 默认的"银行家舍入"（0.125 → 0.12），那不是中国日常说的四舍五入。
    """
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def quote_refund(facts: RefundFacts) -> RefundQuote:
    """算退费预估：先判断资格，再按 SPEC-04 §5.2 选规则算金额。

    金额规则（资格已通过后）：

    ===================  =========================================  ==========================
    规则编码               适用                                        金额
    ===================  =========================================  ==========================
    full_before_start    直播 / 线下，班次未开课                       实付金额
    started_by_sessions  直播 / 线下，已开课                           实付 × 未上课次 ÷ 总课次
    full_within_7_days   录播，购买 ≤ 7 天 且 视频进度 ≤ 10%            实付金额
    recorded_by_progress 录播，其余（进度 ≤ 50%，R5 已拦截更高的）       实付 × (1 − 视频进度)
    ===================  =========================================  ==========================

    "已上" = 开始时间早于现在的课次，不论学员是否出勤。
    结果四舍五入到分；**结果必须 > 0，否则视为不可退**（U-RF-09：全部课次都已上但班次还没结课）。
    PDF 里"扣除随课物料费用"本期没有物料数据，不扣。
    """
    eligibility = evaluate_eligibility(facts)
    if not eligibility.refundable:
        return RefundQuote(False, eligibility.rule, eligibility.reason, None, RULE_NOT_REFUNDABLE, None)

    payable = facts.payable_amount
    if facts.delivery_mode == RECORDED:
        progress = facts.video_progress_percent
        if (
            facts.purchase_age_days <= FULL_REFUND_MAX_DAYS
            and progress <= FULL_REFUND_MAX_PROGRESS
        ):
            rule = RULE_FULL_WITHIN_7_DAYS
            amount = payable
            formula = f"实付 {payable:.2f}，购买 {FULL_REFUND_MAX_DAYS} 天内且视频进度 {progress}%（不超过 {FULL_REFUND_MAX_PROGRESS}%），全额退还"
        else:
            rule = RULE_RECORDED_BY_PROGRESS
            amount = _money(payable * (100 - progress) / 100)
            formula = f"{payable:.2f} × (1 − 视频进度 {progress}%)"
    elif facts.cohort_status == UPCOMING:
        rule = RULE_FULL_BEFORE_START
        amount = payable
        formula = f"实付 {payable:.2f}，班次未开课，全额退还"
    else:
        rule = RULE_STARTED_BY_SESSIONS
        total, done = facts.total_sessions, facts.done_sessions
        undone = max(total - done, 0)
        # 没有课次信息（total=0）时无法按比例算，按 0 处理 → 下面统一判为不可退
        amount = _money(payable * undone / total) if total > 0 else Decimal(0)
        formula = f"{payable:.2f} × 未上课次 {undone} ÷ 总课次 {total}"

    if amount <= 0:
        # 例如直播的全部课次都已经上完、但班次还没到结课日期：按比例算出来是 0，没有可退的钱
        return RefundQuote(
            False, ZERO_AMOUNT, "按规则计算的可退金额为 0，不予退费。如有疑问请转人工。", None,
            RULE_NOT_REFUNDABLE, None,
        )  # fmt: skip
    return RefundQuote(True, None, None, amount, rule, formula)
