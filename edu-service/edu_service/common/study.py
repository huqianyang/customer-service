"""学习统计的公共查询：课次统计、已看完视频数、百分比。

在整体架构里的位置：
    "我的学习"接口（routers/me.py）算进度要用；订单接口判断"录播视频进度是否超过 50%"
    （退费规则 R5，SPEC-04 §5.1）也要用。同一个口径只写一份，两处才不会算出不同的数字。

对应 SPEC：SPEC-04 §8（学习进度口径）。
"""

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from edu_service.models import CohortSession, VideoProgress


def session_stats(db: Session, cohort_ids: list[str], now: datetime) -> dict[str, dict]:
    """每个班次的课次统计：总课次数、已上课次数、有视频的课次数。一条 SQL 统计所有班次。

    "已上" = 开始时间早于现在的课次，不论是否出勤（SPEC-04 §5.2、§8）。
    ``func.count().filter(条件)`` 对应 SQL 的 ``COUNT(*) FILTER (WHERE 条件)``：条件计数。
    没有课次的班次（没人报名、没展开课次）不会出现在结果里，调用方用 ``.get(id, {})`` 取。

    返回: ``{班次编号: {"total": 总课次, "done": 已上课次, "videos": 有视频的课次数}}``。
    """
    rows = db.execute(
        select(
            CohortSession.cohort_id,
            func.count(),
            func.count().filter(CohortSession.start_at < now),
            func.count().filter(CohortSession.has_video),
        )
        .where(CohortSession.cohort_id.in_(cohort_ids))
        .group_by(CohortSession.cohort_id)
    ).all()
    return {cid: {"total": t, "done": d, "videos": v} for cid, t, d, v in rows}


def completed_videos(db: Session, enrollment_ids: list[str]) -> dict[str, int]:
    """每个报名已看完的视频数（completed=true，即单个视频进度 ≥ 90%）。没看完任何一个的报名不在结果里。"""
    rows = db.execute(
        select(VideoProgress.enrollment_id, func.count())
        .where(VideoProgress.enrollment_id.in_(enrollment_ids), VideoProgress.completed)
        .group_by(VideoProgress.enrollment_id)
    ).all()
    return dict(rows)


def percent(part: int, whole: int) -> int:
    """百分比，向下取整；分母为 0 时按 0 处理（SPEC-04 §8：取整）。"""
    return part * 100 // whole if whole else 0
