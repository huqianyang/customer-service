"""种子数据包：演示环境的初始数据（SPEC-03 §1.4）。

模块分工：
    courses.py   步骤 1–3  课程分类、课程、课程模块（来自 seeds/*.csv）
    cohorts.py   步骤 4    班次（相对"今天"生成日期）
    learning.py  步骤 5、8 课次与学习记录（出勤、视频、作业、考试）
    business.py  步骤 6–9  账号、订单、支付、报名、退费、工单（固定 ID 场景）
    reset.py              清库重建命令：``uv run python -m edu_service.seed.reset --yes``

启动时由 main.py 的 lifespan 调用 ``seed_demo_data``。
"""

import logging
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from edu_service.common.config import get_settings
from edu_service.models import CourseCategory, User
from edu_service.seed.business import seed_business
from edu_service.seed.cohorts import seed_cohorts
from edu_service.seed.courses import seed_course_catalog

logger = logging.getLogger("edu_service.seed")


def seed_demo_data(db: Session, today: date | None = None) -> dict[str, int] | None:
    """导入全部演示数据；库里已经有数据时直接跳过。

    参数:
        db: 数据库会话。
        today: 日期基准（班次、订单等所有日期都相对它推算）。不传就用当天；
               测试里传固定日期，结果才可重复。
    返回: 导入的统计（各表行数）；已有数据而跳过时返回 None。

    "已有数据"的判断以 users 表为准：有账号就说明已经完整导入过，重启服务不会重复导入、
    也不会冲掉已有数据（SPEC-03 §1.4 末尾）。要清库重建用 ``seed.reset``。

    整个导入在同一个事务里，最后一次性提交：中途出错会全部回滚，不会留下"只导了一半"的数据。
    """
    if db.scalar(select(func.count()).select_from(User)):
        return None
    if db.scalar(select(func.count()).select_from(CourseCategory)):
        # 只有课程目录、没有账号：说明是早期版本（只含课程）留下的数据。
        # 在它上面再导入会因主键重复失败，所以只提示，不处理——让使用者显式清库。
        logger.warning(
            "库里已有课程目录但没有账号，疑似旧版本留下的数据，已跳过导入。"
            "请运行 uv run python -m edu_service.seed.reset --yes 清库重建。"
        )
        return None

    seed_random = get_settings().seed_random
    today = today or date.today()
    stats = seed_course_catalog(db, seed_random)
    stats["cohorts"] = seed_cohorts(db, seed_random, today)
    stats.update(seed_business(db, seed_random, today))
    db.commit()
    return stats
