"""M1.3 数据模型测试：表与索引齐全、各种约束真的会拦住违规数据。

对应：开发计划 M1.3、SPEC-03 §1.2。这些用例不属于 SPEC-06 的编号用例，
是验证"数据库结构本身正确"的补充测试——业务规则最终要靠数据库约束兜底，
所以要确认约束不是只写在代码里、而是真的在数据库里生效。

测试数据说明：
    ``make_chain`` 造一条最小的 类目 → 课程 → 班次 → 订单 → 订单明细 链，
    其他测试在它的基础上再叠加报名、退费单等。所有数据都写在 ``db`` 夹具的事务里，测完回滚。
    测试用的编号（CAT_1、COURSE_1、ORDER_1、RF_9001…）刻意避开种子数据的编号区间，
    因为测试库里已经有完整的种子数据（见 conftest.py）。
"""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from edu_service.models import (
    Cohort,
    Course,
    CourseCategory,
    Enrollment,
    IdempotencyRecord,
    Order,
    OrderItem,
    RefundRequest,
    User,
)

# SPEC-03 §1.2 定义的全部 21 张表（开发计划里写的"20 张"是笔误，实际含 P1 的两张优惠券表）
EXPECTED_TABLES = {
    "users", "course_categories", "courses", "course_modules", "cohorts", "cohort_sessions",
    "enrollments", "attendances", "video_progress", "homeworks", "exams",
    "homework_submissions", "exam_submissions", "orders", "order_items", "payments",
    "refund_requests", "service_tickets", "coupons", "user_coupons", "idempotency_records",
}  # fmt: skip

# 测试里统一使用的固定时间，避免用当前时间造成结果不稳定
NOW = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)


def make_chain(db, suffix="1", user_id="user_001"):
    """造一条最小的数据链：类目 → 课程 → 班次 → 订单 → 订单明细。

    参数:
        db: 测试会话（会话里的数据测完回滚）。
        suffix: 加在各 ID 后面的后缀，同一个用例里要造两条链时用不同后缀避免主键冲突。
        user_id: 订单属于哪个学员，默认 user_001（conftest 里已有）。
    返回: ``(订单明细, 班次)``，方便后续造报名、退费单。

    注意：模型里没有 relationship()，SQLAlchemy 不会自动按外键排插入顺序，
    所以每一层都要先 flush 写进数据库，下一层才能引用到它。
    """
    cat = CourseCategory(code=f"CAT_{suffix}", name="编程", level=1, sort_no=1)
    db.add(cat)
    db.flush()
    course = Course(
        id=f"COURSE_{suffix}", series_code=f"S_{suffix}", name="通用编程入门",
        product_code="P", product_name="编程产品线",
        category_l1=cat.code, category_l2=cat.code, category_l3=cat.code,
        delivery_modes=["online_live"], sale_price=Decimal(2280), original_price=Decimal(2980),
        description="d", avg_score=Decimal("4.5"),
    )  # fmt: skip
    db.add(course)
    db.flush()  # 没有定义 relationship，需要自己按外键顺序 flush
    cohort = Cohort(
        id=f"COHORT_{suffix}", course_id=course.id, name="冬季班",
        delivery_mode="online_live", start_date=date(2026, 12, 1),
    )
    order = Order(
        id=f"ORDER_{suffix}", user_id=user_id, order_status="paid",
        total_amount=Decimal(2280), created_at=NOW,
    )  # fmt: skip
    db.add_all([cohort, order])
    db.flush()
    item = OrderItem(
        id=f"ITEM_{suffix}", order_id=order.id, cohort_id=cohort.id, course_name=course.name,
        cohort_name=cohort.name, item_status="paid", payable_amount=Decimal(2280),
    )  # fmt: skip
    db.add(item)
    db.flush()
    return item, cohort


def make_refund(item, rid, status="pending", amount="100"):
    """构造一张退费单（不入库，由调用方 add）。

    参数:
        item: 要退的订单明细。
        rid: 退费单编号，如 RF_9001。
        status: 退费状态，默认 pending（进行中）。
        amount: 申请金额（字符串，转成 Decimal，避免浮点误差）。
    """
    return RefundRequest(
        id=rid, user_id="user_001", order_id=item.order_id, order_item_id=item.id,
        refund_type="not_satisfied", apply_amount=Decimal(amount), refund_rule="full_before_start",
        refund_status=status, created_at=NOW,
    )  # fmt: skip


# ───────── 结构：表、索引、唯一约束是否齐全 ─────────


def test_all_21_tables_created(test_engine):
    """前置：test_engine 已用 init_db 建表。期望：21 张表全部存在。"""
    tables = set(inspect(test_engine).get_table_names())
    assert EXPECTED_TABLES <= tables
    assert len(EXPECTED_TABLES) == 21


def test_partial_unique_index_exists(test_engine):
    """部分唯一索引 uq_open_refund_per_item 已建好，且带有 WHERE 条件。

    直接查 pg_indexes 系统视图看索引定义。期望：是 UNIQUE 索引、建在 order_item_id 上、
    条件里包含 pending 和 approved 两种状态。
    """
    with test_engine.connect() as conn:
        row = conn.execute(
            text("SELECT indexdef FROM pg_indexes WHERE indexname = 'uq_open_refund_per_item'")
        ).scalar_one()
    assert "UNIQUE" in row
    assert "order_item_id" in row
    assert "pending" in row and "approved" in row


@pytest.mark.parametrize(
    ("table", "unique_cols"),
    [
        ("enrollments", {"user_id", "cohort_id"}),
        ("cohort_sessions", {"cohort_id", "seq_no"}),
        ("attendances", {"enrollment_id", "session_id"}),
        ("homework_submissions", {"homework_id", "user_id"}),
        ("exam_submissions", {"exam_id", "user_id"}),
    ],
)
def test_composite_unique_constraints(test_engine, table, unique_cols):
    """5 组联合唯一约束都存在（如"同一学员不能重复报同一班次"）。"""
    uniques = inspect(test_engine).get_unique_constraints(table)
    assert unique_cols in [set(u["column_names"]) for u in uniques]


@pytest.mark.parametrize(
    ("table", "column"),
    [
        ("courses", "name"),
        ("enrollments", "enroll_status"),
        ("orders", "order_status"),
        ("refund_requests", "refund_status"),
        ("service_tickets", "ticket_status"),
        ("order_items", "order_id"),
        ("idempotency_records", "user_id"),
    ],
)
def test_key_columns_are_indexed(test_engine, table, column):
    """常用于筛选 / 关联的列都建了索引（课程名搜索、各种状态筛选、按订单查明细等）。"""
    indexed = {c for ix in inspect(test_engine).get_indexes(table) for c in ix["column_names"]}
    assert column in indexed


# ───────── 部分唯一索引：同一明细只能有一个进行中的退费单 ─────────


def test_second_open_refund_is_rejected(db):
    """前置：明细已有一张 pending 退费单。期望：再插入第二张 pending 单，数据库拒绝（IntegrityError）。

    ``with pytest.raises(...), db.begin_nested()``：预期里面会失败，
    begin_nested 开保存点，失败后只回滚到保存点，不破坏外层测试事务。
    """
    item, _ = make_chain(db)
    db.add(make_refund(item, "RF_9001", "pending"))
    db.flush()
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(make_refund(item, "RF_9002", "pending"))
        db.flush()


def test_approved_counts_as_open(db):
    """前置：明细已有一张 approved（已通过、待打款）退费单。期望：approved 也算进行中，再插入 pending 被拒。"""
    item, _ = make_chain(db)
    db.add(make_refund(item, "RF_9001", "approved"))
    db.flush()
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(make_refund(item, "RF_9002", "pending"))
        db.flush()


@pytest.mark.parametrize("old_status", ["rejected", "refunded"])
def test_closed_refund_does_not_block_new_one(db, old_status):
    """前置：明细上的旧退费单已结束（被驳回 rejected / 已退款 refunded）。

    期望：可以再提交新的 pending 单，不报错——这正是"部分"唯一索引的意义：
    只限制进行中的单，不限制历史单。
    """
    item, _ = make_chain(db)
    db.add(make_refund(item, "RF_9001", old_status))
    db.flush()
    db.add(make_refund(item, "RF_9002", "pending"))
    db.flush()  # 不报错即通过


def test_open_refunds_on_different_items_are_fine(db):
    """两个不同明细各有一张 pending 单。期望：互不影响，都能插入。"""
    item1, _ = make_chain(db, "1")
    item2, _ = make_chain(db, "2")
    db.add_all([make_refund(item1, "RF_9001"), make_refund(item2, "RF_9002")])
    db.flush()


# ───────── 其他约束：唯一、CHECK、外键 ─────────


def test_enrollment_unique_user_cohort(db):
    """同一学员不能重复报同一个班次（uq_enrollment_user_cohort）。

    前置：user_001 已报名 COHORT_1（用明细 ITEM_1）。
    再造另一个明细 ITEM_X，用它给同一学员、同一班次再报一次。期望：被拒。
    """
    item, cohort = make_chain(db)
    db.add(
        Enrollment(
            id="ENR_1", user_id="user_001", cohort_id=cohort.id, order_item_id=item.id,
            enroll_status="active", enroll_at=NOW,
        )
    )  # fmt: skip
    db.flush()
    item2 = OrderItem(
        id="ITEM_X", order_id=item.order_id, cohort_id=cohort.id, course_name="c",
        cohort_name="n", item_status="paid", payable_amount=Decimal(1),
    )  # fmt: skip
    db.add(item2)
    db.flush()
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(
            Enrollment(
                id="ENR_2", user_id="user_001", cohort_id=cohort.id, order_item_id=item2.id,
                enroll_status="active", enroll_at=NOW,
            )
        )  # fmt: skip
        db.flush()


def test_one_order_item_one_enrollment(db):
    """一个订单明细最多对应一次报名（order_item_id 唯一）。

    前置：user_001 用 ITEM_1 报了名。期望：另一个学员 user_002 再拿同一个明细报名被拒
    （防止一笔订单重复发放多个学习资格）。
    """
    item, cohort = make_chain(db)
    db.add(
        Enrollment(
            id="ENR_1", user_id="user_001", cohort_id=cohort.id, order_item_id=item.id,
            enroll_status="active", enroll_at=NOW,
        )
    )  # fmt: skip
    db.flush()
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(
            Enrollment(
                id="ENR_2", user_id="user_002", cohort_id=cohort.id, order_item_id=item.id,
                enroll_status="active", enroll_at=NOW,
            )
        )  # fmt: skip
        db.flush()


@pytest.mark.parametrize("amount", ["0", "-5"])
def test_refund_amount_must_be_positive(db, amount):
    """退费金额必须 > 0（CHECK 约束）。期望：金额为 0 或负数的退费单被拒。"""
    item, _ = make_chain(db)
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(make_refund(item, "RF_9001", amount=amount))
        db.flush()


def test_payable_amount_must_be_positive(db):
    """订单明细的实付金额必须 > 0（CHECK 约束）。期望：实付 0 元的明细被拒。"""
    item, cohort = make_chain(db)
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(
            OrderItem(
                id="ITEM_Z", order_id=item.order_id, cohort_id=cohort.id, course_name="c",
                cohort_name="n", item_status="paid", payable_amount=Decimal(0),
            )
        )  # fmt: skip
        db.flush()


def test_category_level_range(db):
    """课程分类层级只能是 1~3（CHECK 约束）。期望：level=4 被拒。"""
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(CourseCategory(code="BAD", name="x", level=4, sort_no=1))
        db.flush()


def test_foreign_key_enforced(db):
    """外键生效。期望：订单指向不存在的用户 "nobody" 被拒。"""
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(Order(id="ORDER_9", user_id="nobody", order_status="paid", total_amount=1))
        db.flush()


# ───────── 默认值与 JSONB ─────────


def test_course_defaults_and_jsonb_roundtrip(db):
    """课程的默认值与 JSONB 往返。

    期望：没指定 status 时默认 on_sale；没指定的适合人群默认是空数组 []；
    JSONB 列存进去的 Python 列表，读出来仍是等价的列表。
    refresh 强制从数据库重新读取，确保看到的是数据库里实际保存的值，而不是内存里的缓存。
    """
    _item, cohort = make_chain(db)
    course = db.get(Course, cohort.course_id)
    db.refresh(course)
    assert course.status == "on_sale"
    assert course.target_identities == []
    assert course.delivery_modes == ["online_live"]


def test_idempotency_record_jsonb(db):
    """幂等记录：响应字典以 JSONB 保存并能原样读回，created_at 自动填充。"""
    db.add(
        IdempotencyRecord(
            key="k-1", user_id="user_001", operation="cancel_order",
            response={"success": True, "code": "OK"},
        )
    )  # fmt: skip
    db.flush()
    rec = db.get(IdempotencyRecord, "k-1")
    assert rec.response["code"] == "OK"
    assert rec.created_at is not None


def test_user_created_at_default(db):
    """用户的 created_at 没传值时自动填充为当前时间。"""
    db.add(User(id="user_777", name="测试"))
    db.flush()
    assert db.get(User, "user_777").created_at is not None
