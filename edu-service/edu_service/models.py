"""ORM 模型：edu 库的全部 21 张表。

在整体架构里的位置：
    edu-service 的数据层。routers 通过这些类读写数据库；seed/ 用它们导入种子数据；
    database.init_db() 根据它们在启动时建表。

对应 SPEC：SPEC-03 §1.2（表定义）、§1.3（ID 生成规则）。

整体业务关系（SPEC-03 §1.1）::

    users ─┬─ orders ─┬─ order_items ──── enrollments ─┬─ attendances（出勤）
           │          └─ payments                      └─ video_progress（录播进度）
           ├─ refund_requests（退费单，指向某个订单明细）
           └─ service_tickets（工单）
    course_categories ── courses ─┬─ course_modules
                                  └─ cohorts（班次）─┬─ cohort_sessions（课次）
                                                     ├─ homeworks ── homework_submissions
                                                     └─ exams     ── exam_submissions

建模约定（SPEC-03 开头）：
    - 主键用带业务前缀的字符串（如 ORDER_0002），方便人和 AI 一眼认出是什么对象；
    - 时间全部用 timestamptz（带时区），避免服务器时区变化造成错乱；
    - 金额用 numeric(12,2)，Python 侧用 Decimal，**不用 float**（浮点数有精度误差，
      金额会出现 0.1+0.2≠0.3 这种问题）；
    - 状态等枚举用 varchar 存英文码，不建 PG 枚举类型（以后加状态值不用改库结构）；
    - 只声明外键，不声明 ``relationship()``：业务代码里用显式查询，逻辑更直观，
      代价是批量插入时要自己按外键顺序 flush（种子导入模块会处理）。
"""

from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from edu_service.database import Base


def utcnow() -> datetime:
    """当前 UTC 时间（带时区）。用作 created_at 等列的默认值：插入时由 Python 端生成。"""
    return datetime.now(UTC)


def _ts(nullable: bool = False, default=None):
    """生成一个 timestamptz 列。

    参数:
        nullable: 是否允许为空（如"支付时间"在未支付时为空）。
        default: 插入时的默认值（可调用对象，如 utcnow）。
    """
    return mapped_column(DateTime(timezone=True), nullable=nullable, default=default)


# 金额统一类型：numeric(12,2)，最多 12 位数字、其中 2 位小数（最大约 100 亿）。
MONEY = Numeric(12, 2)


# ═══════════════════════════ 用户 ═══════════════════════════


class User(Base):
    """用户表：学员、客服顾问、管理员都在这张表（靠 id 前缀区分，见 common/auth.py）。

    ``learner_identity`` 等 4 个画像字段只有学员有值，AI 可据此做课程推荐。
    """

    __tablename__ = "users"

    # 账号 ID：user_001 学员 / agent_001 客服 / admin_001 管理员
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))  # 显示名，如"李明"
    # 学员画像（中文取值，沿用旧项目的维度表）：
    learner_identity: Mapped[str | None] = mapped_column(String(40))  # 在校生/职场人/求职者/自由职业者
    learning_goal: Mapped[str | None] = mapped_column(String(40))  # 学习目标
    grade: Mapped[str | None] = mapped_column(String(40))  # 年级
    education_level: Mapped[str | None] = mapped_column(String(40))  # 学历
    created_at: Mapped[datetime] = _ts(default=utcnow)


# ═══════════════════════════ 课程 ═══════════════════════════


class CourseCategory(Base):
    """课程分类，三级树：一级（如"编程"）→ 二级 → 三级。课程挂在三级分类上。

    ``parent_code`` 自引用外键：一级分类为空，其余指向上一级。
    """

    __tablename__ = "course_categories"
    # 层级只能是 1、2、3；数据库层兜底，防止造数时写错
    __table_args__ = (CheckConstraint("level BETWEEN 1 AND 3", name="ck_category_level"),)

    code: Mapped[str] = mapped_column(String(80), primary_key=True)  # 分类编码（旧 category_code）
    name: Mapped[str] = mapped_column(String(80))
    level: Mapped[int] = mapped_column(SmallInteger)  # 1~3
    parent_code: Mapped[str | None] = mapped_column(ForeignKey("course_categories.code"))
    sort_no: Mapped[int] = mapped_column(Integer)  # 同级排序号


class Course(Base):
    """课程（旧项目叫"系列 series"）：学员在课程页看到的商品。

    一门课可以开多个班次（cohorts）。价格在课程上，班次不单独定价。
    """

    __tablename__ = "courses"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # COURSE_0001…，按 CSV 行号
    series_code: Mapped[str] = mapped_column(String(120), unique=True)  # 旧系列编码，唯一
    # 课程名加普通索引：课程搜索按名称做 ilike 模糊查询（SPEC-02 §1.2）
    name: Mapped[str] = mapped_column(String(160), index=True)
    product_code: Mapped[str] = mapped_column(String(120))  # 所属产品线
    product_name: Mapped[str] = mapped_column(String(160))
    # 三级分类都存，查询时不用逐层回溯
    category_l1: Mapped[str] = mapped_column(ForeignKey("course_categories.code"))
    category_l2: Mapped[str] = mapped_column(ForeignKey("course_categories.code"))
    category_l3: Mapped[str] = mapped_column(ForeignKey("course_categories.code"))
    # 授课方式列表，如 ["online_live","online_recorded"]。
    # 用 JSONB 存数组：一门课可同时支持多种授课方式，不必再建关联表。
    delivery_modes: Mapped[list] = mapped_column(JSONB)
    # 适合人群，旧 CSV 原值。server_default 是数据库层默认值（'[]'），
    # default=list 是 Python 层默认值，两边都设，哪种方式插入都不会出现 NULL。
    target_learning_goals: Mapped[list] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb"), default=list
    )
    target_identities: Mapped[list] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb"), default=list
    )
    target_grades: Mapped[list] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb"), default=list
    )
    sale_price: Mapped[Decimal] = mapped_column(MONEY)  # 售价
    original_price: Mapped[Decimal] = mapped_column(MONEY)  # 划线原价
    description: Mapped[str] = mapped_column(Text)  # CSV 里没有，导入时按"产品线+课程名+模块名"拼接
    avg_score: Mapped[Decimal] = mapped_column(Numeric(2, 1))  # 评分，造数 4.2–4.9
    status: Mapped[str] = mapped_column(String(20), default="on_sale", server_default="on_sale")


class CourseModule(Base):
    """课程模块（旧 series_course）：一门课由若干模块（阶段）组成，如"Python 基础""项目实战"。"""

    __tablename__ = "course_modules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)  # 自增主键
    course_id: Mapped[str] = mapped_column(ForeignKey("courses.id"), index=True)
    module_code: Mapped[str] = mapped_column(String(120), unique=True)
    module_name: Mapped[str] = mapped_column(String(160))
    stage_no: Mapped[int] = mapped_column(Integer)  # 第几阶段
    lesson_count: Mapped[int] = mapped_column(Integer)  # 课时数
    total_hours: Mapped[int] = mapped_column(Integer)  # 总学时


class Cohort(Base):
    """班次：一门课在某个时间段的一次开班，学员报名报的是班次（SPEC-04 §8 进度口径也按班次算）。

    直播 / 线下班有起止日期和人数上限；录播是"常开班次"，没有结束日期和人数上限。
    """

    __tablename__ = "cohorts"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # COHORT_0001…
    course_id: Mapped[str] = mapped_column(ForeignKey("courses.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))  # 如"2026 冬季直播 1 班"
    # 本班次的授课方式，单一值，必须是所属课程 delivery_modes 里的一个（造数时保证）
    delivery_mode: Mapped[str] = mapped_column(String(32))
    start_date: Mapped[date] = mapped_column(Date)  # 开班日期
    end_date: Mapped[date | None] = mapped_column(Date)  # 结课日期；录播为空
    campus_name: Mapped[str | None] = mapped_column(String(80))  # 校区，仅线下班有
    head_teacher_name: Mapped[str | None] = mapped_column(String(40))  # 班主任
    teacher_name: Mapped[str | None] = mapped_column(String(40))  # 授课老师
    capacity: Mapped[int | None] = mapped_column(Integer)  # 人数上限；录播不限，为空


class CohortSession(Base):
    """课次：班次里的每一节课。出勤、作业、考试、录播进度都挂在课次上。"""

    __tablename__ = "cohort_sessions"
    # 同一班次内课次序号不能重复（第 3 节课只能有一节）
    __table_args__ = (UniqueConstraint("cohort_id", "seq_no", name="uq_session_cohort_seq"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # SESS_…
    cohort_id: Mapped[str] = mapped_column(ForeignKey("cohorts.id"), index=True)
    module_code: Mapped[str] = mapped_column(String(120))  # 属于哪个课程模块
    seq_no: Mapped[int] = mapped_column(Integer)  # 班次内第几节
    title: Mapped[str] = mapped_column(String(160))
    start_at: Mapped[datetime] = _ts()  # 上课时间，必须落在班次日期区间内（造数保证）
    duration_minutes: Mapped[int] = mapped_column(Integer)
    has_video: Mapped[bool] = mapped_column(Boolean, default=False)  # 是否有录播回放


# ═══════════════════════════ 订单与支付 ═══════════════════════════


class Order(Base):
    """订单：一次下单，可包含多个明细（一次买多个班次）。

    订单状态不是手工维护的，而是由各明细的状态汇总得出（SPEC-04 §4.2，M1.8 实现）。
    """

    __tablename__ = "orders"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # ORDER_0001…
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    # pending 待支付 / paid 已支付 / completed 已完成 / cancelled 已取消 /
    # partial_refunded 部分退款 / refunded 全部退款。加索引：按状态筛选订单很常用。
    order_status: Mapped[str] = mapped_column(String(32), index=True)
    total_amount: Mapped[Decimal] = mapped_column(MONEY)  # 订单总额 = 各明细 payable_amount 之和
    created_at: Mapped[datetime] = _ts(default=utcnow)
    paid_at: Mapped[datetime | None] = _ts(nullable=True)  # 未支付时为空


class OrderItem(Base):
    """订单明细：订单里的一行，对应买了某个班次。退费、报名都以明细为单位。"""

    __tablename__ = "order_items"
    # 实付金额必须大于 0（免费课不走订单）
    __table_args__ = (CheckConstraint("payable_amount > 0", name="ck_item_payable_positive"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # ITEM_…
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    cohort_id: Mapped[str] = mapped_column(ForeignKey("cohorts.id"))
    # 下单时的课程名、班次名快照：以后课程改名或下架，历史订单仍显示下单时的名字
    course_name: Mapped[str] = mapped_column(String(160))
    cohort_name: Mapped[str] = mapped_column(String(160))
    # pending / paid / completed / cancelled / refunded，状态流转见 SPEC-04
    item_status: Mapped[str] = mapped_column(String(32))
    payable_amount: Mapped[Decimal] = mapped_column(MONEY)  # 实付金额，退费按它计算


class Payment(Base):
    """支付记录：一个订单可能有多笔支付（失败重试、部分退款后状态变化）。"""

    __tablename__ = "payments"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # PAY_…
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    amount: Mapped[Decimal] = mapped_column(MONEY)
    channel: Mapped[str] = mapped_column(String(20))  # 支付渠道：wechat / alipay / card
    # pending / paid / failed / closed / partial_refunded / refunded
    payment_status: Mapped[str] = mapped_column(String(32))
    paid_at: Mapped[datetime | None] = _ts(nullable=True)


# ═══════════════════════════ 学习 ═══════════════════════════


class Enrollment(Base):
    """报名：学员已加入某个班次的记录，"我的学习"页面的数据来源。

    一个订单明细 ↔ 一次报名（order_item_id 唯一），一个学员在一个班次里只能报一次。
    """

    __tablename__ = "enrollments"
    __table_args__ = (
        # 同一学员不能重复报同一个班次
        UniqueConstraint("user_id", "cohort_id", name="uq_enrollment_user_cohort"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # ENR_…
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    cohort_id: Mapped[str] = mapped_column(ForeignKey("cohorts.id"), index=True)
    # unique=True：一个订单明细最多对应一次报名，防止重复发放学习资格
    order_item_id: Mapped[str] = mapped_column(ForeignKey("order_items.id"), unique=True)
    # active 学习中 / completed 已完成 / cancelled 已取消 / refunded 已退费
    enroll_status: Mapped[str] = mapped_column(String(32), index=True)
    enroll_at: Mapped[datetime] = _ts()
    completed_at: Mapped[datetime | None] = _ts(nullable=True)


class Attendance(Base):
    """出勤记录：某个学员（通过报名）在某节课（课次）的出勤情况。"""

    __tablename__ = "attendances"
    # 一次报名在一个课次只有一条出勤记录
    __table_args__ = (
        UniqueConstraint("enrollment_id", "session_id", name="uq_attendance_enrollment_session"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    enrollment_id: Mapped[str] = mapped_column(ForeignKey("enrollments.id"), index=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("cohort_sessions.id"))
    # pending 未开始 / present 出勤 / absent 缺勤 / leave 请假 / late 迟到
    attendance_status: Mapped[str] = mapped_column(String(32))


class VideoProgress(Base):
    """录播观看进度：某次报名在某个课次的回放视频观看百分比。"""

    __tablename__ = "video_progress"
    # 百分比只能在 0~100 之间
    __table_args__ = (
        CheckConstraint("progress_percent BETWEEN 0 AND 100", name="ck_video_percent"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    enrollment_id: Mapped[str] = mapped_column(ForeignKey("enrollments.id"), index=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("cohort_sessions.id"))
    video_title: Mapped[str] = mapped_column(String(160))
    progress_percent: Mapped[int] = mapped_column(SmallInteger)  # 0~100
    completed: Mapped[bool] = mapped_column(Boolean)  # 观看 ≥ 90% 视为看完（造数时保持一致）
    last_watched_at: Mapped[datetime | None] = _ts(nullable=True)  # 没看过为空


class Homework(Base):
    """作业：布置在某个班次的某个课次上，有截止时间。"""

    __tablename__ = "homeworks"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # HW_…
    cohort_id: Mapped[str] = mapped_column(ForeignKey("cohorts.id"), index=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("cohort_sessions.id"))
    title: Mapped[str] = mapped_column(String(160))
    due_at: Mapped[datetime] = _ts()  # 截止时间


class Exam(Base):
    """考试：布置在某个班次的某个课次上，有考试时间。"""

    __tablename__ = "exams"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # EX_…
    cohort_id: Mapped[str] = mapped_column(ForeignKey("cohorts.id"), index=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("cohort_sessions.id"))
    title: Mapped[str] = mapped_column(String(160))
    exam_at: Mapped[datetime] = _ts()  # 考试时间


class HomeworkSubmission(Base):
    """作业提交：没有记录就等于"未提交"（not_submitted），所以这里只有 submitted / corrected。"""

    __tablename__ = "homework_submissions"
    # 一个学员对同一份作业只有一条提交记录
    __table_args__ = (UniqueConstraint("homework_id", "user_id", name="uq_hw_submission_user"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    homework_id: Mapped[str] = mapped_column(ForeignKey("homeworks.id"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    submit_status: Mapped[str] = mapped_column(String(32))  # submitted 已提交 / corrected 已批改
    score: Mapped[Decimal | None] = mapped_column(Numeric(5, 1))  # 只有已批改才有分数
    submitted_at: Mapped[datetime] = _ts()


class ExamSubmission(Base):
    """考试提交：规则同 HomeworkSubmission。"""

    __tablename__ = "exam_submissions"
    __table_args__ = (UniqueConstraint("exam_id", "user_id", name="uq_exam_submission_user"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    exam_id: Mapped[str] = mapped_column(ForeignKey("exams.id"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    submit_status: Mapped[str] = mapped_column(String(32))  # submitted / corrected
    score: Mapped[Decimal | None] = mapped_column(Numeric(5, 1))
    submitted_at: Mapped[datetime] = _ts()


# ═══════════════════════════ 售后 ═══════════════════════════


class RefundRequest(Base):
    """退费申请单：学员对某个订单明细发起的退费。金额由服务端按规则计算，不信任前端传值。"""

    __tablename__ = "refund_requests"
    __table_args__ = (
        CheckConstraint("apply_amount > 0", name="ck_refund_amount_positive"),
        # 部分唯一索引（只对满足 WHERE 条件的行生效）：
        #   同一个订单明细，处于 pending / approved（进行中）状态的退费单最多一张。
        #   已驳回（rejected）或已退款（refunded）的旧单不受限制，可以再次申请。
        # 为什么要在数据库层做：应用层先查"有没有进行中的单"再插入，在并发请求下会出现
        #   两个请求同时通过检查、各插入一张的竞态；唯一索引由数据库保证，彻底杜绝重复单。
        Index(
            "uq_open_refund_per_item",
            "order_item_id",
            unique=True,
            postgresql_where=text("refund_status IN ('pending','approved')"),
        ),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # RF_0001…，运行时取 max+1
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    order_item_id: Mapped[str] = mapped_column(ForeignKey("order_items.id"), index=True)
    refund_type: Mapped[str] = mapped_column(String(32))  # 退费原因类型，4 个枚举（SPEC-04 §5）
    reason: Mapped[str | None] = mapped_column(String(300))  # 学员填写的补充说明
    apply_amount: Mapped[Decimal] = mapped_column(MONEY)  # 申请金额，服务端按退费规则计算
    # 计算时命中的规则编码（如 full_before_start），留作审计：事后能看出为什么是这个金额
    refund_rule: Mapped[str] = mapped_column(String(40))
    # pending 待审核 / approved 已通过 / rejected 已驳回 / refunded 已退款
    refund_status: Mapped[str] = mapped_column(String(32), index=True)
    created_at: Mapped[datetime] = _ts(default=utcnow)
    reviewed_at: Mapped[datetime | None] = _ts(nullable=True)  # 审核时间
    refunded_at: Mapped[datetime | None] = _ts(nullable=True)  # 打款时间


class ServiceTicket(Base):
    """工单：售后、投诉，以及提交退费申请时自动生成的 refund 类工单，由客服跟进。"""

    __tablename__ = "service_tickets"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # TK_…，运行时取 max+1
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    ticket_type: Mapped[str] = mapped_column(String(32))  # after_sales 售后 / complaint 投诉 / refund 退费
    priority: Mapped[str] = mapped_column(String(32))  # low / medium / high / urgent
    title: Mapped[str] = mapped_column(String(120))
    content: Mapped[str] = mapped_column(Text)
    # pending 待处理 / in_progress 处理中 / closed 已关闭；加索引便于客服按状态筛选
    ticket_status: Mapped[str] = mapped_column(String(32), index=True)
    # 关联对象均可为空：工单可以不针对某个订单明细或退费单
    related_order_item_id: Mapped[str | None] = mapped_column(ForeignKey("order_items.id"))
    related_refund_id: Mapped[str | None] = mapped_column(ForeignKey("refund_requests.id"))
    created_at: Mapped[datetime] = _ts(default=utcnow)


# ═══════════════════════════ 优惠券（P1，本期只建表） ═══════════════════════════


class Coupon(Base):
    """优惠券定义：满 threshold_amount 减 discount_amount，在有效期内可用。"""

    __tablename__ = "coupons"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    discount_amount: Mapped[Decimal] = mapped_column(MONEY)  # 立减金额
    threshold_amount: Mapped[Decimal] = mapped_column(MONEY)  # 使用门槛（满多少可用）
    valid_from: Mapped[datetime] = _ts()
    valid_until: Mapped[datetime] = _ts()


class UserCoupon(Base):
    """学员领取的优惠券。"""

    __tablename__ = "user_coupons"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    coupon_id: Mapped[str] = mapped_column(ForeignKey("coupons.id"))
    coupon_status: Mapped[str] = mapped_column(String(20))  # unused 未使用 / used 已使用 / expired 已过期
    received_at: Mapped[datetime] = _ts(default=utcnow)
    used_at: Mapped[datetime | None] = _ts(nullable=True)


# ═══════════════════════════ 幂等 ═══════════════════════════


class IdempotencyRecord(Base):
    """幂等记录：保证"同一个请求重复提交只生效一次"（SPEC-02 §0.3）。

    写接口（取消订单、提交退费、新建工单）支持请求头 ``Idempotency-Key``：
    第一次处理后把完整响应存在这里；同一个 key 再来就直接返回当时的响应，不再重复执行。
    典型场景：学员网络卡顿连点两次"提交"、前端失败重试。
    """

    __tablename__ = "idempotency_records"

    # 主键就是 key 本身（前端每次打开表单生成的 uuid），天然保证同一个 key 只有一条记录
    key: Mapped[str] = mapped_column(String(160), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(40), index=True)
    # 这个 key 第一次用于哪个操作；同一个 key 用到别的操作要返回 409（SPEC-02 §0.3）
    operation: Mapped[str] = mapped_column(String(80))  # cancel_order / create_refund_request / create_service_ticket
    response: Mapped[dict] = mapped_column(JSONB)  # 第一次的完整响应，重复请求时原样返回
    created_at: Mapped[datetime] = _ts(default=utcnow)
