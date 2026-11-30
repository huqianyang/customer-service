"""班次状态的计算规则（不依赖数据库的纯函数）。

在整体架构里的位置：
    课程接口（班次列表）、我的学习接口（报名卡片）、退费规则（"班次已结课"）都要判断
    班次处在什么阶段，统一放在这里，保证各处口径一致。

对应 SPEC：SPEC-02 §1.2（班次 status：由日期计算，录播班次恒为进行中）。
"""

from datetime import date

# 授课方式的取值（PRD §5.1）。种子数据、接口、退费规则都用这几个常量，不要手敲字符串。
LIVE = "online_live"  # 直播
RECORDED = "online_recorded"  # 录播（常开班次，没有结束日期）
OFFLINE = "offline_face_to_face"  # 线下面授

UPCOMING = "upcoming"  # 未开班
ONGOING = "ongoing"  # 进行中
FINISHED = "finished"  # 已结课


def cohort_status(delivery_mode: str, start_date: date, end_date: date | None, today: date) -> str:
    """按日期计算班次状态。

    参数:
        delivery_mode: 授课方式。录播是"常开班次"，没有结束日期，**恒为进行中**。
        start_date: 开班日期。
        end_date: 结课日期（录播为 None）。
        today: 今天（北京时间的日期）。
    返回: ``upcoming`` / ``ongoing`` / ``finished``。

    边界：开班当天算进行中；结课日期当天仍算进行中，过了结课日期的次日才算已结课。
    """
    if delivery_mode == RECORDED:
        return ONGOING
    if today < start_date:
        return UPCOMING
    if end_date is not None and today > end_date:
        return FINISHED
    return ONGOING
