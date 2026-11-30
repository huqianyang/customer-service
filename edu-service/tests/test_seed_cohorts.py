"""M1.4 种子数据①（班次）测试：SPEC-03 §1.4 步骤 4。

对应：开发计划 M1.4 验收"每门课 1–3 个班次"，以及 SPEC-03 场景表里依赖的固定班次。

日期基准固定为 TODAY（不用真实的当天），所以期望值写死也不会随时间变化。
和课程测试一样，每个用例在 ``db`` 夹具的事务里导入，结束后整体回滚。
"""

from collections import Counter
from datetime import date

import pytest
from sqlalchemy import select

from edu_service.models import Cohort, Course
from edu_service.seed import seed_demo_data
from edu_service.seed.cohorts import (
    LIVE,
    OFFLINE,
    RECORDED,
    CohortPlan,
    plan_for_course,
    season_of,
    session_offset_days,
)

TODAY = date(2026, 11, 28)  # 与 PRD 的文档日期一致，测试里的"今天"


@pytest.fixture()
def seeded(db):
    """在回滚会话里导入课程目录 + 班次，返回会话。"""
    db.commit = db.flush  # seed_demo_data 内部会 commit，测试里改成只 flush，保持可回滚
    stats = seed_demo_data(db, today=TODAY)
    assert stats["cohorts"] == 621
    return db


def status_of(c: Cohort, today: date = TODAY) -> str:
    """按日期计算班次状态（与 SPEC-02 §1.2 一致）：录播恒为进行中。"""
    if c.delivery_mode == RECORDED:
        return "ongoing"
    if today < c.start_date:
        return "upcoming"
    if today > c.end_date:
        return "finished"
    return "ongoing"


def sessions_done(c: Cohort, today: date = TODAY, n: int = 20) -> int:
    """"已上几节" = 开始日期早于今天的课次数（SPEC-04 §5：不论是否出勤）。"""
    return sum(1 for i in range(n) if c.start_date + date.resolution * session_offset_days(i) < today)


# ───────── 数量与编号 ─────────


def test_total_and_per_course_counts(seeded):
    """共 621 个班次；每门课 2–3 个（36 门课 2 个、183 门课 3 个）；ID 从 0001 连续到 0621。"""
    cohorts = seeded.scalars(select(Cohort).order_by(Cohort.id)).all()
    assert [c.id for c in cohorts] == [f"COHORT_{i:04d}" for i in range(1, 622)]
    per_course = Counter(c.course_id for c in cohorts)
    assert len(per_course) == 219
    assert Counter(per_course.values()) == {3: 183, 2: 36}


def test_cohort_ids_follow_course_order(seeded):
    """班次编号随课程顺序递增：前一门课的所有班次编号都小于后一门课的。"""
    cohorts = seeded.scalars(select(Cohort).order_by(Cohort.id)).all()
    course_ids = [c.course_id for c in cohorts]
    assert course_ids == sorted(course_ids)


# ───────── 授课方式 ─────────


def test_delivery_mode_belongs_to_course(seeded):
    """班次的授课方式必须是所属课程支持的方式之一（SPEC-03 §1.2 cohorts.delivery_mode）。"""
    modes = {c.id: c.delivery_modes for c in seeded.scalars(select(Course))}
    for c in seeded.scalars(select(Cohort)):
        assert c.delivery_mode in modes[c.course_id]


def test_recorded_cohort_exactly_one_and_always_open(seeded):
    """含录播的课程恰好 1 个录播班次；录播班次：无结束日期、不限名额、无班主任、已开班。"""
    cohorts = seeded.scalars(select(Cohort)).all()
    recorded_courses = {
        c.id for c in seeded.scalars(select(Course)) if RECORDED in c.delivery_modes
    }
    per_course = Counter(c.course_id for c in cohorts if c.delivery_mode == RECORDED)
    assert set(per_course) == recorded_courses
    assert set(per_course.values()) == {1}
    for c in cohorts:
        if c.delivery_mode == RECORDED:
            assert c.end_date is None and c.capacity is None
            assert c.head_teacher_name is None and c.campus_name is None
            assert c.name == "录播常开班"
            assert c.start_date < TODAY
            assert status_of(c) == "ongoing"


def test_offline_has_campus_and_others_do_not(seeded):
    """只有线下班次有校区；直播、录播没有。直播和线下都有班主任、名额。"""
    for c in seeded.scalars(select(Cohort)):
        assert (c.campus_name is not None) == (c.delivery_mode == OFFLINE)
        if c.delivery_mode != RECORDED:
            assert c.head_teacher_name and c.teacher_name
            assert c.capacity in (40, 50, 60)


# ───────── 日期与状态 ─────────


def test_dates_consistent_with_status_and_session_rhythm(seeded):
    """直播/线下班次：结束日期 = 开班日 + 最后一节课的偏移（66 天），即 20 节课、每周 2 次。"""
    for c in seeded.scalars(select(Cohort)):
        if c.delivery_mode != RECORDED:
            assert (c.end_date - c.start_date).days == session_offset_days(19) == 66


def test_all_three_statuses_present(seeded):
    """三种状态都有：已结课、进行中、未开班（演示和测试都需要各种状态的班次）。"""
    statuses = Counter(
        status_of(c) for c in seeded.scalars(select(Cohort)) if c.delivery_mode != RECORDED
    )
    assert set(statuses) == {"finished", "ongoing", "upcoming"}


def test_finished_cohorts_ended_at_least_two_weeks_ago(seeded):
    """已结课班次的结束日期至少在 14 天前（不会出现"刚结束"的模糊情形）。"""
    finished = [c for c in seeded.scalars(select(Cohort)) if status_of(c) == "finished"]
    assert finished
    assert all((TODAY - c.end_date).days >= 14 for c in finished)


def test_ongoing_cohorts_have_partial_progress(seeded):
    """进行中的班次（直播/线下）：已上 4..16 节，既不是刚开课也不是快上完；今天不与任何课次同一天。"""
    ongoing = [
        c for c in seeded.scalars(select(Cohort)) if c.delivery_mode != RECORDED and status_of(c) == "ongoing"
    ]
    assert ongoing
    for c in ongoing:
        assert 4 <= sessions_done(c) <= 16
        days_since_start = (TODAY - c.start_date).days
        assert days_since_start not in {session_offset_days(i) for i in range(20)}


def test_upcoming_cohorts_start_within_45_days(seeded):
    """未开班班次在 7–45 天后开班。"""
    upcoming = [c for c in seeded.scalars(select(Cohort)) if status_of(c) == "upcoming"]
    assert upcoming
    assert all(7 <= (c.start_date - TODAY).days <= 45 for c in upcoming)


def test_dates_are_relative_to_today(db):
    """日期基准生效：把"今天"往后挪 10 天，每个班次的开班日也整体后挪 10 天，状态不变。

    这是"相对今天生成"的核心保证——演示环境任何时候重新导入，数据都自洽。
    """
    db.commit = db.flush
    seed_demo_data(db, today=TODAY)
    first = {c.id: c.start_date for c in db.scalars(select(Cohort))}
    # 清空后再用另一个"今天"重新导入（按外键顺序：先删依赖别人的表）
    from sqlalchemy import delete

    from edu_service.models import CourseCategory, CourseModule

    for model in (Cohort, CourseModule, Course, CourseCategory):  # 按外键顺序清空
        db.execute(delete(model))
    db.flush()
    later = date(2026, 12, 8)
    seed_demo_data(db, today=later)
    second = {c.id: c.start_date for c in db.scalars(select(Cohort))}
    assert first.keys() == second.keys()
    # 随机偏移（已结课 14–60 天等）只依赖班次 ID 与种子，不依赖 today，所以平移量恒为 10 天
    assert {(second[k] - first[k]).days for k in first} == {10}


# ───────── 固定场景班次（SPEC-03 §1.4 场景表） ─────────


def test_scenario_cohort_0003(seeded):
    """COHORT_0003：COURSE_0001 的"2026 冬季直播 1 班"，直播、进行中、共 20 节、已上 8 节。

    SPEC 场景表：已上 8/20 → 按未上课次可退 2280 × 12/20 = 1368.00。
    """
    c = seeded.get(Cohort, "COHORT_0003")
    assert c.course_id == "COURSE_0001"
    assert c.name == "2026 冬季直播 1 班"
    assert c.delivery_mode == LIVE
    assert status_of(c) == "ongoing"
    assert sessions_done(c) == 8


def test_scenario_cohort_0010_recorded(seeded):
    """COHORT_0010：COURSE_0004 的录播常开班（ORDER_0005 的录播场景，原 SPEC 写的 0011）。"""
    c = seeded.get(Cohort, "COHORT_0010")
    assert (c.course_id, c.delivery_mode) == ("COURSE_0004", RECORDED)


def test_scenario_cohort_0066_offline_finished(seeded):
    """COHORT_0066：线下、已结课（ORDER_0004"已完成不可退"场景，原 SPEC 写的 0020）。"""
    c = seeded.get(Cohort, "COHORT_0066")
    assert c.delivery_mode == OFFLINE
    assert status_of(c) == "finished"


def test_scenario_cohort_0051_single_cohort_user(seeded):
    """COHORT_0051：直播、进行中（user_002 的 ORDER_0101，原 SPEC 写的 0050）。"""
    c = seeded.get(Cohort, "COHORT_0051")
    assert c.delivery_mode == LIVE
    assert status_of(c) == "ongoing"


def test_first_course_cohort_layout(seeded):
    """COURSE_0001 的三个班次：0001 录播 → 0002 直播已结课 → 0003 直播进行中。"""
    assert [
        (c.id, c.delivery_mode, status_of(c))
        for c in seeded.scalars(select(Cohort).where(Cohort.course_id == "COURSE_0001").order_by(Cohort.id))
    ] == [
        ("COHORT_0001", RECORDED, "ongoing"),
        ("COHORT_0002", LIVE, "finished"),
        ("COHORT_0003", LIVE, "ongoing"),
    ]


# ───────── 名称、可重复性、纯函数 ─────────


def test_cohort_names_unique_within_course(seeded):
    """同一门课内班次名不重复。"""
    names = Counter((c.course_id, c.name) for c in seeded.scalars(select(Cohort)))
    assert max(names.values()) == 1


def test_generation_is_deterministic(db):
    """同一种子、同一日期基准，两次生成的班次完全一致（含随机选出的老师、校区、名额）。"""
    db.commit = db.flush
    seed_demo_data(db, today=TODAY)
    snapshot = [
        (c.id, c.name, c.start_date, c.teacher_name, c.head_teacher_name, c.campus_name, c.capacity)
        for c in db.scalars(select(Cohort).order_by(Cohort.id))
    ]
    from sqlalchemy import delete

    from edu_service.models import CourseCategory, CourseModule

    for model in (Cohort, CourseModule, Course, CourseCategory):
        db.execute(delete(model))
    db.flush()
    seed_demo_data(db, today=TODAY)
    again = [
        (c.id, c.name, c.start_date, c.teacher_name, c.head_teacher_name, c.campus_name, c.capacity)
        for c in db.scalars(select(Cohort).order_by(Cohort.id))
    ]
    assert snapshot == again


def test_plan_for_course_rules():
    """班次生成计划的四种情形（不涉及数据库）。"""
    live_rec = [LIVE, RECORDED]
    # 含录播：奇数课 录播 + X 已结课 + X 进行中；偶数课 录播 + X 进行中 + X 未开班
    assert plan_for_course(1, "C1", live_rec) == [
        CohortPlan("C1", RECORDED, "always_open"),
        CohortPlan("C1", LIVE, "finished"),
        CohortPlan("C1", LIVE, "ongoing"),
    ]
    assert [p.stage for p in plan_for_course(2, "C2", [OFFLINE, RECORDED])] == [
        "always_open",
        "ongoing",
        "upcoming",
    ]
    assert {p.delivery_mode for p in plan_for_course(2, "C2", [OFFLINE, RECORDED])} == {
        RECORDED,
        OFFLINE,
    }
    # 直播 + 线下：奇数课 3 个，偶数课 2 个
    assert [(p.delivery_mode, p.stage) for p in plan_for_course(23, "C", [LIVE, OFFLINE])] == [
        (OFFLINE, "finished"),
        (LIVE, "ongoing"),
        (LIVE, "upcoming"),
    ]
    assert [(p.delivery_mode, p.stage) for p in plan_for_course(22, "C", [LIVE, OFFLINE])] == [
        (LIVE, "finished"),
        (OFFLINE, "ongoing"),
    ]


def test_session_offsets_and_seasons():
    """课次节奏：每周 2 次（第 0、3 天）；季节划分 11 月起算冬季。"""
    assert [session_offset_days(i) for i in (0, 1, 2, 3, 7, 8, 19)] == [0, 3, 7, 10, 24, 28, 66]
    assert [season_of(date(2026, m, 1)) for m in (1, 2, 3, 5, 6, 8, 9, 10, 11, 12)] == [
        "冬季", "冬季", "春季", "春季", "夏季", "夏季", "秋季", "秋季", "冬季", "冬季",
    ]  # fmt: skip
