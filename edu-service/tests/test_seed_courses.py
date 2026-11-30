"""M1.4 种子数据①（课程目录）测试：SPEC-03 §1.4 步骤 1–3。

对应：开发计划 M1.4 验收"课程 219、模块 657"。班次相关的验收（每门课 1–3 个班次）
等班次生成规则确定后在 M1.4 后半补充。

每个用例拿到的 ``seeded`` 是"已导入课程目录的会话"：在 ``db`` 夹具的事务里执行导入，
用例结束后整体回滚，所以不会污染测试库，每个用例都从空表开始。
"""

from decimal import Decimal

import pytest
from sqlalchemy import func, select

from edu_service.models import Course, CourseCategory, CourseModule
from edu_service.seed import seed_demo_data
from edu_service.seed.courses import (
    _avg_score,
    course_id_of,
    read_csv,
    seed_course_catalog,
)

SEED = 20261128  # 与 SPEC-01 §6.1 的默认 SEED_RANDOM 一致


@pytest.fixture()
def seeded(db):
    """在回滚会话里导入课程目录，返回 (会话, 导入统计)。"""
    stats = seed_course_catalog(db, SEED)
    return db, stats


def count(db, model) -> int:
    return db.scalar(select(func.count()).select_from(model))


# ───────── 数量（验收标准） ─────────


def test_row_counts(seeded):
    """导入后：分类 96、课程 219、模块 657（SPEC-03 §1.4）。统计返回值与表里实际行数一致。"""
    db, stats = seeded
    assert stats == {"categories": 96, "courses": 219, "modules": 657}
    assert count(db, CourseCategory) == 96
    assert count(db, Course) == 219
    assert count(db, CourseModule) == 657


def test_category_levels(seeded):
    """分类层级分布：一级 6、二级 17、三级 73；一级没有父分类，其余都有。"""
    db, _ = seeded
    by_level = dict(
        db.execute(
            select(CourseCategory.level, func.count()).group_by(CourseCategory.level)
        ).all()
    )
    assert by_level == {1: 6, 2: 17, 3: 73}
    top = db.scalars(select(CourseCategory).where(CourseCategory.level == 1)).all()
    assert all(c.parent_code is None for c in top)
    rest = db.scalars(select(CourseCategory).where(CourseCategory.level > 1)).all()
    assert all(c.parent_code is not None for c in rest)


def test_category_parent_is_one_level_up(seeded):
    """每个分类的父分类层级恰好比它小 1（树结构没有跨级、没有错位）。"""
    db, _ = seeded
    level_of = {c.code: c.level for c in db.scalars(select(CourseCategory))}
    for c in db.scalars(select(CourseCategory).where(CourseCategory.parent_code.is_not(None))):
        assert level_of[c.parent_code] == c.level - 1


# ───────── 课程字段映射 ─────────


def test_course_0001_fields(seeded):
    """固定场景依赖的 COURSE_0001（SPEC-02 §1.2 示例、SPEC-03 场景表）：通用编程入门班。

    期望：ID、名称、课程编码、授课方式、价格（Decimal 精确值）、所属三级分类都与 CSV 第一行一致。
    """
    db, _ = seeded
    c = db.get(Course, "COURSE_0001")
    assert c.name == "通用编程入门班"
    assert c.series_code == "general_purpose_programming_foundation"
    assert c.delivery_modes == ["online_live", "online_recorded"]
    assert c.sale_price == Decimal(2280)
    assert c.original_price == Decimal(3280)
    assert (c.category_l1, c.category_l2, c.category_l3) == (
        "computer_science",
        "programming_languages",
        "general_purpose_programming",
    )
    assert c.status == "on_sale"
    assert c.target_learning_goals == ["skill_improvement", "job_hunting", "career_switch"]


def test_course_ids_follow_csv_row_order(seeded):
    """课程 ID 按 CSV 行号顺序：第 N 行 ↔ COURSE_000N；最后一行是 COURSE_0219。"""
    db, _ = seeded
    series = read_csv("series.csv")
    assert course_id_of(1) == "COURSE_0001"
    for i in (1, 22, 219):
        assert db.get(Course, course_id_of(i)).series_code == series[i - 1]["series_code"]
    assert db.get(Course, "COURSE_0220") is None


def test_all_courses_on_sale_with_valid_prices(seeded):
    """全部 219 门课在售，且售价不高于原价、都大于 0。"""
    db, _ = seeded
    courses = db.scalars(select(Course)).all()
    assert {c.status for c in courses} == {"on_sale"}
    assert all(0 < c.sale_price <= c.original_price for c in courses)


def test_delivery_modes_only_known_values(seeded):
    """授课方式只会出现三种取值（PRD §5.1），且每门课至少有一种。"""
    db, _ = seeded
    known = {"online_live", "online_recorded", "offline_face_to_face"}
    for c in db.scalars(select(Course)):
        assert c.delivery_modes
        assert set(c.delivery_modes) <= known


def test_empty_targets_become_empty_list(seeded):
    """CSV 里"适合年级"为空的课程（共 36 门），导入后是空数组 []，而不是 None 或空字符串。"""
    db, _ = seeded
    rows = read_csv("series.csv")
    empty_ids = [
        course_id_of(i)
        for i, r in enumerate(rows, start=1)
        if r["target_grade_codes"].strip() in ("", "[]")
    ]
    assert len(empty_ids) == 36
    for cid in empty_ids:
        assert db.get(Course, cid).target_grades == []


# ───────── 生成字段：描述与评分 ─────────


def test_description_built_from_product_course_and_modules(seeded):
    """简介 = 产品线 + 课程名 + 模块名（SPEC-03 §1.2）。

    期望：COURSE_0001 的简介里包含产品线名、课程名和它的 3 个模块名，且不为空。
    """
    db, _ = seeded
    c = db.get(Course, "COURSE_0001")
    modules = db.scalars(
        select(CourseModule).where(CourseModule.course_id == c.id).order_by(CourseModule.stage_no)
    ).all()
    assert len(modules) == 3
    assert c.product_name in c.description
    assert c.name in c.description
    for m in modules:
        assert m.module_name in c.description
    assert all(c.description for c in db.scalars(select(Course)))


def test_avg_score_range_and_precision(seeded):
    """评分在 4.2~4.9 之间，且只有 1 位小数（SPEC-03 §1.2 avg_score）。"""
    db, _ = seeded
    scores = [c.avg_score for c in db.scalars(select(Course))]
    assert all(Decimal("4.2") <= s <= Decimal("4.9") for s in scores)
    assert all(s == s.quantize(Decimal("0.1")) for s in scores)
    assert len(set(scores)) > 1  # 不是所有课程同一个分


def test_avg_score_is_deterministic(seeded):
    """同一种子 + 同一课程编码，评分永远相同；换种子则（整体上）不同。

    这是"演示数据可重复"的保证：测试能写死期望，服务器重建后评分也不变。
    """
    code = "general_purpose_programming_foundation"
    assert _avg_score(code, SEED) == _avg_score(code, SEED)
    db, _ = seeded
    assert db.get(Course, "COURSE_0001").avg_score == _avg_score(code, SEED)
    codes = [r["series_code"] for r in read_csv("series.csv")]
    assert [_avg_score(c, SEED) for c in codes] != [_avg_score(c, SEED + 1) for c in codes]


# ───────── 课程模块 ─────────


def test_every_course_has_three_modules(seeded):
    """每门课正好 3 个模块（219 × 3 = 657），且都能关联回存在的课程。"""
    db, _ = seeded
    per_course = dict(
        db.execute(
            select(CourseModule.course_id, func.count()).group_by(CourseModule.course_id)
        ).all()
    )
    assert len(per_course) == 219
    assert set(per_course.values()) == {3}


def test_module_fields(seeded):
    """模块字段：阶段号、课时、学时按 CSV 导入，模块编码唯一。COURSE_0001 的课时是 [8, 10, 10]。"""
    db, _ = seeded
    modules = db.scalars(
        select(CourseModule)
        .where(CourseModule.course_id == "COURSE_0001")
        .order_by(CourseModule.stage_no)
    ).all()
    assert [m.stage_no for m in modules] == [1, 2, 3]
    assert [m.lesson_count for m in modules] == [8, 10, 10]
    assert modules[0].module_code == "general_purpose_programming_foundation_m1"
    assert count(db, CourseModule) == db.scalar(
        select(func.count(func.distinct(CourseModule.module_code)))
    )


# ───────── 启动入口：重复导入保护 ─────────


def test_seed_demo_data_skips_when_data_exists(db):
    """seed_demo_data 的幂等性：库为空时导入，库里已有数据时返回 None 且不再导入。

    注意：函数内部会 commit，所以这里 monkeypatch 掉 commit，保持在回滚事务里。
    """
    db.commit = db.flush  # 不真正提交，避免污染测试库
    first = seed_demo_data(db)
    assert first == {"categories": 96, "courses": 219, "modules": 657, "cohorts": 621}
    assert seed_demo_data(db) is None
    assert count(db, Course) == 219  # 没有重复导入
