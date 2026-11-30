"""种子数据包：演示环境的初始数据（SPEC-03 §1.4）。

当前（M1.4）只实现课程目录（步骤 1–3），班次生成（步骤 4）和业务场景数据（步骤 5–9，M1.5）
会陆续加入。启动时由 main.py 的 lifespan 调用 ``seed_demo_data``。
"""

from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from edu_service.common.config import get_settings
from edu_service.models import CourseCategory
from edu_service.seed.cohorts import seed_cohorts
from edu_service.seed.courses import seed_course_catalog


def seed_demo_data(db: Session, today: date | None = None) -> dict[str, int] | None:
    """导入全部演示数据；库里已经有数据时直接跳过。

    参数:
        db: 数据库会话。
        today: 日期基准（班次开班日期都相对它推算）。不传就用当天；
               测试里传固定日期，结果才可重复。
    返回: 导入的统计（各表行数）；已有数据而跳过时返回 None。

    "已有数据"的判断：course_categories 表不为空。这样重启服务不会重复导入、
    也不会冲掉已有数据（SPEC-03 §1.4 末尾：已有数据则跳过）。
    M1.5 加入用户和业务场景后，这个判断会改成以 users 表为准。
    要清库重建，等 M1.5 提供的 ``seed --reset``。
    """
    if db.scalar(select(func.count()).select_from(CourseCategory)):
        return None
    seed_random = get_settings().seed_random
    stats = seed_course_catalog(db, seed_random)
    stats["cohorts"] = seed_cohorts(db, seed_random, today or date.today())
    db.commit()  # 一次性提交：要么全部导入成功，要么（中途出错时）全部不入库
    return stats
