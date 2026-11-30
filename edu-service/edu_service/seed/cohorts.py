"""种子数据①续：班次（cohorts）。

在整体架构里的位置：
    课程目录（courses.py）导入之后，为每门课生成 2–3 个班次，
    后续的订单、报名、课次、出勤（M1.5）都挂在这些班次上。

对应 SPEC：SPEC-03 §1.4 步骤 4、SPEC-02 §1.2（班次状态由日期计算）、
          SPEC-04 §5（退费规则按"开课与否"判断，所以日期必须真实、自洽）。

════ 班次生成规则（已与用户确认，见 SPEC-03 §1.4）════

每门课的班次按"授课方式 + 课程序号奇偶"决定，按下面的顺序依次编号（COHORT_0001…）：

  课程含录播（152 门）  X = 另一种授课方式（直播或线下）
      奇数序号课程：录播常开 → X 已结课 → X 进行中
      偶数序号课程：录播常开 → X 进行中 → X 未开班
  课程是 直播+线下（67 门）
      奇数序号课程：线下已结课 → 直播进行中 → 直播未开班
      偶数序号课程：直播已结课 → 线下进行中

  这样每门课 2–3 个班次（共 621 个），三种状态（已结课 / 进行中 / 未开班）都有，
  线下已结课的班次也有（第一个是 COHORT_0066，供"已完成不可退"场景使用）。

════ 日期怎么定：相对"今天"生成 ════

退费规则、班次状态都用"现在"和日期比较（SPEC-04 §5、SPEC-02 §1.2），
所以种子日期不能写死，而要以"导入当天"为基准推算，这样刚导入时数据一定自洽：
进行中的班次确实在上课、已结课的确实结束了、未开班的确实还没开。
缺点：数据导入后随时间推移会慢慢"变旧"（进行中的班次会逐渐上完），
演示环境需要时用 ``seed --reset``（M1.5）重新导入即可重新对齐。

课次节奏：每周 2 次，第 i 节课（从 0 开始）在开班后第 ``session_offset_days(i)`` 天，
M1.5 生成课次时复用同一个函数，保证班次日期与课次日期一致。
"""

import random
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from edu_service.models import Cohort, Course, CourseModule

# 授课方式的取值（PRD §5.1），写成常量避免到处手敲字符串
LIVE = "online_live"
RECORDED = "online_recorded"
OFFLINE = "offline_face_to_face"

# 班次状态（只在本模块内部用来描述"这个班次要生成成什么状态"）
FINISHED = "finished"  # 已结课
ONGOING = "ongoing"  # 进行中
UPCOMING = "upcoming"  # 未开班
ALWAYS_OPEN = "always_open"  # 录播常开

# 每个班次最多生成多少节课次（SPEC-03 §1.4 步骤 5，已与用户确认：控制数据量，也让
# COHORT_0003 的"已上 8/20"成立）。课程模块的课时合计超过 20 时只取 20。
MAX_SESSIONS = 20

# 固定场景：这些班次"已上几节"要写死，其余进行中班次随机。
# COHORT_0003 = COURSE_0001 的"2026 冬季直播 1 班"，SPEC-03 场景表要求已上 8/20。
SCENARIO_DONE_SESSIONS = {"COHORT_0003": 8}

# 下面几组名字只是造数用的"演示数据"，不对应真实人员
HEAD_TEACHERS = ["张敏", "李娜", "王磊", "赵静", "陈浩", "刘洋"]
TEACHERS = ["周老师", "吴老师", "郑老师", "孙老师", "钱老师", "冯老师", "蒋老师", "沈老师"]
CAMPUSES = [
    "北京中关村校区",
    "上海徐汇校区",
    "深圳南山校区",
    "杭州滨江校区",
    "成都高新校区",
]


def session_offset_days(i: int) -> int:
    """第 i 节课（从 0 开始）距离开班当天的天数。每周 2 次：每周的第 0 天和第 3 天上课。

    例：0→0, 1→3, 2→7, 3→10, …, 7→24, 8→28, 19→66。
    所以 20 节课的班次从开班到最后一节课共 66 天（约 9.5 周）。
    """
    return (i // 2) * 7 + (i % 2) * 3


def session_count(total_lessons: int) -> int:
    """班次要有多少节课次 = 课程各模块课时合计，最多 MAX_SESSIONS。"""
    return min(total_lessons, MAX_SESSIONS)


def season_of(d: date) -> str:
    """按开班月份取季节名，用于班次名称（如"2026 冬季直播 1 班"）。

    3–5 月春季，6–8 月夏季，9–10 月秋季，11–2 月冬季。
    （11 月归冬季：立冬在 11 月初，也让 SPEC 里"2026 冬季直播 1 班"在 11 月开班时成立。）
    """
    if 3 <= d.month <= 5:
        return "春季"
    if 6 <= d.month <= 8:
        return "夏季"
    if 9 <= d.month <= 10:
        return "秋季"
    return "冬季"


@dataclass(frozen=True)
class CohortPlan:
    """一个班次的"生成计划"：纯数据，不涉及数据库，便于单独测试。

    属性:
        course_id: 所属课程。
        delivery_mode: 本班次的授课方式（单一值）。
        stage: 要生成成什么状态：FINISHED / ONGOING / UPCOMING / ALWAYS_OPEN。
    """

    course_id: str
    delivery_mode: str
    stage: str


def plan_for_course(course_index: int, course_id: str, delivery_modes: list[str]) -> list[CohortPlan]:
    """决定一门课要生成哪几个班次、按什么顺序（顺序即编号顺序）。规则见本文件开头说明。

    参数:
        course_index: 课程序号（从 1 开始，等于 COURSE_ 后面的数字），用来判断奇偶。
        course_id: 课程 ID。
        delivery_modes: 课程支持的授课方式列表。
    """
    odd = course_index % 2 == 1

    if RECORDED in delivery_modes:
        # 含录播：另一种授课方式 X 就是列表里不是录播的那个
        x = next(m for m in delivery_modes if m != RECORDED)
        stages = [FINISHED, ONGOING] if odd else [ONGOING, UPCOMING]
        return [CohortPlan(course_id, RECORDED, ALWAYS_OPEN)] + [
            CohortPlan(course_id, x, s) for s in stages
        ]

    # 直播 + 线下（没有录播）
    if odd:
        return [
            CohortPlan(course_id, OFFLINE, FINISHED),
            CohortPlan(course_id, LIVE, ONGOING),
            CohortPlan(course_id, LIVE, UPCOMING),
        ]
    return [CohortPlan(course_id, LIVE, FINISHED), CohortPlan(course_id, OFFLINE, ONGOING)]


def start_date_for(
    stage: str, n_sessions: int, today: date, rng: random.Random, done_sessions: int | None = None
) -> date:
    """按状态推算开班日期（相对 today）。

    参数:
        stage: 目标状态。
        n_sessions: 本班次总课次数（决定上完整个班次要多少天）。
        today: 基准日期（导入当天）。
        rng: 本班次专属的随机数发生器（固定种子，保证可重复）。
        done_sessions: 仅对进行中班次有效，指定"已上几节"；不传则在 4..n-4 之间随机。

    各状态的含义：
        已结课：最后一节课在 today 之前 14–60 天；
        进行中：恰好已上 done_sessions 节——开班日取"第 done-1 节与第 done 节课正中间"，
                这样今天落在两节课之间，不会和任何一节课同一天；
        未开班：7–45 天后开班；
        录播常开：半年前开班，已是常年开放状态。
    """
    if stage == FINISHED:
        return today - timedelta(days=session_offset_days(n_sessions - 1) + rng.randint(14, 60))
    if stage == ONGOING:
        k = done_sessions if done_sessions is not None else rng.randint(4, n_sessions - 4)
        middle = (session_offset_days(k - 1) + session_offset_days(k)) // 2
        return today - timedelta(days=middle)
    if stage == UPCOMING:
        return today + timedelta(days=rng.randint(7, 45))
    return today - timedelta(days=180)  # ALWAYS_OPEN


def seed_cohorts(db: Session, seed_random: int, today: date) -> int:
    """步骤 4：为全部课程生成班次，返回生成的班次数量。

    参数:
        db: 数据库会话（课程和模块必须已导入并 flush）。
        seed_random: 造数随机种子。
        today: 日期基准，见文件开头"日期怎么定"。
    """
    # 每门课的课时合计：把课程模块按 course_id 分组求和，一条 SQL 取出所有课程
    lessons = dict(
        db.execute(
            select(CourseModule.course_id, func.sum(CourseModule.lesson_count)).group_by(
                CourseModule.course_id
            )
        ).all()
    )
    courses = db.scalars(select(Course).order_by(Course.id)).all()

    cohorts: list[Cohort] = []
    for index, course in enumerate(courses, start=1):
        n = session_count(int(lessons[course.id]))
        used_names: set[str] = set()  # 同一门课内班次名不能重复
        for plan in plan_for_course(index, course.id, course.delivery_modes):
            cohort_id = f"COHORT_{len(cohorts) + 1:04d}"
            # 随机数只取决于"全局种子 + 班次 ID"，互不影响、可重复
            rng = random.Random(f"{seed_random}-cohort-{cohort_id}")
            start = start_date_for(
                plan.stage, n, today, rng, SCENARIO_DONE_SESSIONS.get(cohort_id)
            )
            is_recorded = plan.delivery_mode == RECORDED
            cohorts.append(
                Cohort(
                    id=cohort_id,
                    course_id=course.id,
                    name=_cohort_name(plan.delivery_mode, start, used_names),
                    delivery_mode=plan.delivery_mode,
                    start_date=start,
                    # 录播常开：没有结束日期、不限名额
                    end_date=None
                    if is_recorded
                    else start + timedelta(days=session_offset_days(n - 1)),
                    campus_name=rng.choice(CAMPUSES) if plan.delivery_mode == OFFLINE else None,
                    head_teacher_name=None if is_recorded else rng.choice(HEAD_TEACHERS),
                    teacher_name=rng.choice(TEACHERS),
                    capacity=None if is_recorded else rng.choice([40, 50, 60]),
                )
            )
    db.add_all(cohorts)
    db.flush()
    return len(cohorts)


def _cohort_name(delivery_mode: str, start: date, used_names: set[str]) -> str:
    """生成班次名：录播叫"录播常开班"，其余是"{年} {季}{直播/线下} {序号} 班"。

    序号从 1 开始：同一门课里如果出现同年同季同方式的班次，后面的依次是 2、3…，保证不重名。
    例：2026-11-03 开班的直播班 → "2026 冬季直播 1 班"。
    """
    if delivery_mode == RECORDED:
        used_names.add("录播常开班")
        return "录播常开班"
    kind = "直播" if delivery_mode == LIVE else "线下"
    n = 1
    while (name := f"{start.year} {season_of(start)}{kind} {n} 班") in used_names:
        n += 1
    used_names.add(name)
    return name
