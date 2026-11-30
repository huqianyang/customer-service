"""状态、类型的中文名映射（"英文码 → 给人看的中文"）。

在整体架构里的位置：
    SPEC-02 §0.4 规定：每个状态字段同时返回 ``xxx_status``（英文码）和 ``xxx_status_label``（中文）。
    各接口、种子数据、工单正文都要用到这些中文名，统一放在这里，避免同一个词在多处各写一份而不一致。

本文件会随模块逐步补充：M1.5 放了种子数据生成工单正文要用的"退费类型"，M1.6 加入授课方式和班次状态，M1.7 加入报名状态和提交状态，M1.8 加入订单、明细、退费、支付的状态与渠道；
订单、报名、退费、工单等状态的中文名在后面的接口模块里陆续加入。
"""

# 授课方式（课程、班次都用；SPEC-02 §1.2 示例里的 delivery_mode_label）
DELIVERY_MODE_LABELS: dict[str, str] = {
    "online_live": "直播",
    "online_recorded": "录播",
    "offline_face_to_face": "线下",
}

# 班次状态（由日期计算，见 common/cohorts.py）
COHORT_STATUS_LABELS: dict[str, str] = {
    "upcoming": "未开班",
    "ongoing": "进行中",
    "finished": "已结课",
}

# 报名状态（SPEC-04 §6）
ENROLL_STATUS_LABELS: dict[str, str] = {
    "active": "学习中",
    "completed": "已完成",
    "cancelled": "已取消",
    "refunded": "已退费",
}

# 作业 / 考试的提交状态（SPEC-02 §1.3）。not_submitted 不存库：没有提交记录就是"未提交"。
SUBMIT_STATUS_LABELS: dict[str, str] = {
    "not_submitted": "未提交",
    "submitted": "已提交",
    "corrected": "已批改",
}

# 订单状态（SPEC-04 §4.2，由各明细状态汇总得出）
ORDER_STATUS_LABELS: dict[str, str] = {
    "pending": "待支付",
    "paid": "已支付",
    "completed": "已完成",
    "cancelled": "已取消",
    "partial_refunded": "部分退费",
    "refunded": "已退费",
}

# 订单明细状态（SPEC-04 §4.1）
ITEM_STATUS_LABELS: dict[str, str] = {
    "pending": "待支付",
    "paid": "已支付",
    "completed": "已完成",
    "cancelled": "已取消",
    "refunded": "已退费",
}

# 退费申请状态（SPEC-04 §5.4）。"待审核"等文案会出现在 R3 的不可退原因里，AI 会直接转述。
REFUND_STATUS_LABELS: dict[str, str] = {
    "pending": "待审核",
    "approved": "已通过",
    "rejected": "已驳回",
    "refunded": "已退款",
}

# 支付渠道与支付状态（SPEC-02 §1.4 支付记录）
CHANNEL_LABELS: dict[str, str] = {
    "wechat": "微信支付",
    "alipay": "支付宝",
    "card": "银行卡",
}
PAYMENT_STATUS_LABELS: dict[str, str] = {
    "pending": "待支付",
    "paid": "已支付",
    "failed": "支付失败",
    "closed": "已关闭",
    "partial_refunded": "部分退款",
    "refunded": "已退款",
}

# 服务工单的类型、优先级、状态（SPEC-02 §1.6、SPEC-04 §7）
TICKET_TYPE_LABELS: dict[str, str] = {
    "after_sales": "售后",
    "complaint": "投诉",
    "refund": "退费",
}
TICKET_PRIORITY_LABELS: dict[str, str] = {
    "low": "低",
    "medium": "中",
    "high": "高",
    "urgent": "紧急",
}
TICKET_STATUS_LABELS: dict[str, str] = {
    "pending": "待处理",
    "in_progress": "处理中",
    "closed": "已关闭",
}

# 退费类型（SPEC-02 §1.5：refund_type 的 4 个取值）
REFUND_TYPE_LABELS: dict[str, str] = {
    "personal_reason": "个人原因",
    "course_unsatisfied": "课程不满意",
    "schedule_conflict": "时间冲突",
    "duplicate_purchase": "重复购买",
}
