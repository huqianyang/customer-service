"""种子数据②-b：账号与业务场景（订单、支付、报名、退费、工单）。

在整体架构里的位置：
    课程目录和班次（courses.py、cohorts.py）导入之后，本模块按 SPEC 的"必备场景表"
    造出固定编号的演示数据；验收用例（A-E-*、E-*）和前端原型都依赖这些编号，所以
    **ID、状态、金额都是写死的**，只有"随机细节"（出勤、观看、成绩）才由种子决定。

对应 SPEC：SPEC-03 §1.4 步骤 6–9 与"必备场景"表；订单/明细/报名状态见 SPEC-04 §4、§5、§6、§7。

════ 场景一览（user_001 李明，除非另注）════

  ORDER_0001  Linux 系统开发进阶班 · 未开班直播班（COHORT_0018）· 已支付；
              退费 RF_0001 **已通过**（待打款）+ 工单 TK_0001 处理中       → "已通过的退费单"
  ORDER_0002  通用编程入门班 · 直播进行中（COHORT_0003）· 已支付 · 已上 8/20（出勤 7、缺勤 1）
              无退费，可退 1368.00；另有一张投诉工单 TK_0008（待处理）      → 退费可申请、学习进度
  ORDER_0003  脚本自动化入门班 · 直播已结课班（COHORT_0020）· **已退费**
              RF_0003 refunded + 工单 TK_0003 已关闭                      → 不可重复退费
  ORDER_0004  全栈项目实战班 · 线下已结课班（COHORT_0066）· **已完成**
              曾申请退费 RF_0002 被驳回 + 工单 TK_0002 已关闭              → 已完成不可退
  ORDER_0005  考研英语冲刺抢分班 · 录播（COHORT_0341）· 已支付 · 视频 13/20 = 65%
                                                                          → 录播超 50% 不可退
  ORDER_0006  自动化工具开发班 · 直播进行中（COHORT_0027）· 已支付
              退费 RF_0006 **待审核** + 工单 TK_0006 待处理                 → 退费进度查询、重复申请
  ORDER_0007  办公与运维自动化班 · 未开班直播班（COHORT_0024）· **待支付**   → 取消订单
  ORDER_0101  user_002 王芳：前端工程化项目班 · 直播进行中（COHORT_0051）· 已支付
                                                                          → 单班次不触发 CLARIFY

  这样覆盖了 PRD §5.1.4 要求的全部状态：订单 待支付/已支付/已完成/已退费；
  退费单 待审核/已通过/已驳回/已退款；工单 待处理/处理中/已关闭；报名 学习中/已完成/已退费。

════ 编号与金额约定 ════

  订单号决定其余编号：ORDER_000N → 支付 PAY_000N、报名 ENR_000N；明细号见 ``ITEM_IDS``
  （ITEM_0021、ITEM_0009 是 SPEC 钉死的，其余顺手取与订单相近的号）。
  实付金额 = 课程售价（不模拟优惠）。退费单、工单的编号沿用 SPEC 钉死的 RF_0003/RF_0006/TK_0006，
  其余按场景挑；运行时新建的退费单、工单取"当前最大序号 + 1"（SPEC-03 §1.3），所以下一张退费单是 RF_0007。

════ 时间 ════

  所有时间点都相对"今天"推算（见 cohorts.py 文件开头对原因的说明），保证刚导入时前后自洽：
  下单早于开班、退费发生在下单之后、已结课班次的订单在结课后完成……
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy.orm import Session

from edu_service.common.labels import REFUND_TYPE_LABELS
from edu_service.models import (
    Cohort,
    Course,
    Enrollment,
    Order,
    OrderItem,
    Payment,
    RefundRequest,
    ServiceTicket,
    User,
)
from edu_service.seed.learning import (
    LearningOverrides,
    at,
    expand_sessions,
    now_of,
    seed_learning_records,
    sessions_done_before,
)

# 订单号 → 订单明细号。ITEM_0021、ITEM_0009 由 SPEC 钉死（接口示例与 A-E-14 用到）。
ITEM_IDS = {
    1: "ITEM_0001",
    2: "ITEM_0021",
    3: "ITEM_0009",
    4: "ITEM_0004",
    5: "ITEM_0005",
    6: "ITEM_0006",
    7: "ITEM_0007",
    101: "ITEM_0101",
}

def make_users() -> list[User]:
    """构造 4 个演示账号（每次调用都新建对象）。

    为什么是函数而不是模块级常量：ORM 对象一旦被某个会话保存过，就带上了"已入库"的身份，
    再把它 add 进另一个会话（比如重置命令第二次导入）时 SQLAlchemy 会认为它已经在库里而**不插入**，
    后面的订单就会因找不到 user_001 而违反外键。每次导入都必须用全新的对象。

    学员画像取值来自旧项目的维度表（中文名），见 SPEC-03 users 表说明。
    """
    return [
        User(
            id="user_001",
            name="李明",
            learner_identity="职场人",
            learning_goal="技能提升",
            grade=None,  # 职场人没有年级
            education_level="本科",
        ),
        User(
            id="user_002",
            name="王芳",
            learner_identity="在校生",
            learning_goal="技能提升",
            grade="本科三年级",
            education_level="本科",
        ),
        User(id="agent_001", name="客服小张"),  # 客服顾问：没有学员画像
        User(id="admin_001", name="管理员"),
    ]


def started_amount(payable: Decimal, total_sessions: int, done_sessions: int) -> Decimal:
    """"已开课"班次的退费金额：实付 × 未上课次 ÷ 总课次，四舍五入保留 2 位（SPEC-04 §5.2）。

    种子数据里的退费单金额要和这条规则一致；M1.9 实现正式的退费计算模块后，
    会有测试核对两者结果相同。ROUND_HALF_UP 是"四舍五入"（Python 默认的银行家舍入不是）。
    """
    amount = payable * Decimal(total_sessions - done_sessions) / Decimal(total_sessions)
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass
class _Builder:
    """一次种子导入的上下文：持有会话、种子、"今天/现在"，并统计各表导入行数。"""

    db: Session
    seed_random: int
    today: date
    now: datetime

    def cohort_and_course(self, cohort_id: str) -> tuple[Cohort, Course]:
        cohort = self.db.get(Cohort, cohort_id)
        return cohort, self.db.get(Course, cohort.course_id)

    def place_order(
        self,
        order_no: int,
        user_id: str,
        cohort_id: str,
        created_at: datetime,
        *,
        order_status: str,
        item_status: str,
        pay_status: str,
        channel: str = "wechat",
        enroll_status: str | None,
        completed_at: datetime | None = None,
    ) -> tuple[OrderItem, Enrollment | None]:
        """建一个"单明细订单"：订单 + 明细 + 支付，以及（已支付的）报名。

        参数:
            order_no: 订单序号，决定 ORDER_/PAY_/ENR_ 编号。
            created_at: 下单时间；支付、报名时间都在它之后 2 分钟（待支付订单没有支付时间）。
            order_status / item_status: 订单与明细状态（须符合 SPEC-04 §4.2 的汇总关系）。
            pay_status: 支付记录状态（待支付订单为 pending）。
            enroll_status: 报名状态；None 表示没有报名（待支付订单）。
            completed_at: 结课完成时间（仅"已完成"的报名有）。
        返回: (订单明细, 报名或 None)。
        """
        cohort, course = self.cohort_and_course(cohort_id)
        payable = course.sale_price  # 实付 = 售价
        paid = pay_status != "pending"
        paid_at = created_at + timedelta(minutes=2) if paid else None
        order_id = f"ORDER_{order_no:04d}"

        order = Order(
            id=order_id,
            user_id=user_id,
            order_status=order_status,
            total_amount=payable,
            created_at=created_at,
            paid_at=paid_at,
        )
        self.db.add(order)
        self.db.flush()  # 没有 relationship，按外键顺序逐层 flush
        item = OrderItem(
            id=ITEM_IDS[order_no],
            order_id=order_id,
            cohort_id=cohort.id,
            course_name=course.name,  # 下单时的名称快照
            cohort_name=cohort.name,
            item_status=item_status,
            payable_amount=payable,
        )
        self.db.add(item)
        self.db.add(
            Payment(
                id=f"PAY_{order_no:04d}",
                order_id=order_id,
                amount=payable,
                channel=channel,
                payment_status=pay_status,
                paid_at=paid_at,
            )
        )
        self.db.flush()

        enrollment = None
        if enroll_status:
            enrollment = Enrollment(
                id=f"ENR_{order_no:04d}",
                user_id=user_id,
                cohort_id=cohort.id,
                order_item_id=item.id,
                enroll_status=enroll_status,
                enroll_at=paid_at,
                completed_at=completed_at,
            )
            self.db.add(enrollment)
            self.db.flush()
        return item, enrollment

    def refund_with_ticket(
        self,
        rf_no: int,
        tk_no: int,
        item: OrderItem,
        cohort: Cohort,
        user_id: str,
        *,
        refund_type: str,
        reason: str,
        amount: Decimal,
        rule: str,
        refund_status: str,
        created_at: datetime,
        reviewed_at: datetime | None = None,
        refunded_at: datetime | None = None,
        ticket_status: str,
    ) -> None:
        """建一张退费单和它对应的退费工单（SPEC-04 §5.3：提交退费必同时生成高优先级工单）。

        工单正文格式固定为：班次、订单、明细、退费类型、原因、申请金额。
        工单的处理状态独立于退费状态（如退费已通过时工单仍可"处理中"），由调用方指定。
        """
        refund = RefundRequest(
            id=f"RF_{rf_no:04d}",
            user_id=user_id,
            order_id=item.order_id,
            order_item_id=item.id,
            refund_type=refund_type,
            reason=reason,
            apply_amount=amount,
            refund_rule=rule,
            refund_status=refund_status,
            created_at=created_at,
            reviewed_at=reviewed_at,
            refunded_at=refunded_at,
        )
        self.db.add(refund)
        self.db.flush()  # 工单要引用退费单 ID
        self.db.add(
            ServiceTicket(
                id=f"TK_{tk_no:04d}",
                user_id=user_id,
                ticket_type="refund",
                priority="high",
                title="课程退费工单",
                content=(
                    f"班次 {cohort.id}；订单 {item.order_id}；明细 {item.id}；"
                    f"退费类型 {REFUND_TYPE_LABELS[refund_type]}；原因 {reason}；"
                    f"申请金额 {amount:.2f}"
                ),
                ticket_status=ticket_status,
                related_order_item_id=item.id,
                related_refund_id=refund.id,
                created_at=created_at,
            )
        )
        self.db.flush()

    def learn(
        self, enrollment: Enrollment, cohort: Cohort, overrides: LearningOverrides | None = None
    ) -> None:
        """展开该班次课次并生成学习记录（班次若已展开过课次，不会重复展开）。"""
        sessions = self.sessions_of(cohort)
        seed_learning_records(
            self.db, enrollment, cohort, sessions, self.seed_random, self.now, overrides
        )

    def sessions_of(self, cohort: Cohort):
        """取班次的课次；第一次用到时展开并缓存（同一班次不会展开两次）。"""
        if cohort.id not in self._sessions:
            self._sessions[cohort.id] = expand_sessions(self.db, cohort)
        return self._sessions[cohort.id]

    def __post_init__(self):
        self._sessions: dict[str, list] = {}


def seed_business(db: Session, seed_random: int, today: date) -> dict[str, int]:
    """导入账号和全部业务场景，返回各类数据的行数统计。

    前提：课程目录和班次已导入（场景里引用了具体的 COHORT_xxxx）。
    """
    b = _Builder(db, seed_random, today, now_of(today))

    # ── 账号 ──
    db.add_all(make_users())
    db.flush()

    # ── ORDER_0001：已支付 + 退费已通过（待打款）。班次未开班，所以全额退（full_before_start） ──
    cohort, course = b.cohort_and_course("COHORT_0018")
    item, enr = b.place_order(
        1, "user_001", cohort.id, at(today - timedelta(days=9), 15, 20),
        order_status="paid", item_status="paid", pay_status="paid", channel="alipay",
        enroll_status="active",
    )  # fmt: skip
    b.refund_with_ticket(
        1, 1, item, cohort, "user_001",
        refund_type="schedule_conflict", reason="近期工作调整，没时间按时上课",
        amount=course.sale_price, rule="full_before_start", refund_status="approved",
        created_at=at(today - timedelta(days=5), 11, 0),
        reviewed_at=at(today - timedelta(days=3), 16, 0),
        ticket_status="in_progress",
    )  # fmt: skip
    b.learn(enr, cohort)

    # ── ORDER_0002：核心场景。开班前一天 10:21 下单（与 SPEC-02 示例一致） ──
    cohort, course = b.cohort_and_course("COHORT_0003")
    item, enr = b.place_order(
        2, "user_001", cohort.id, at(cohort.start_date - timedelta(days=1), 10, 21),
        order_status="paid", item_status="paid", pay_status="paid",
        enroll_status="active",
    )  # fmt: skip
    # 已上 8 节：出勤 7、缺勤 1；第一次阶段测验（第 7 节后）86 分已批改（SPEC-02 §1.3 进度示例）
    b.learn(
        enr, cohort,
        LearningOverrides(absent_sessions=1, exam_scores={0: Decimal("86.0")}),
    )  # fmt: skip
    b.db.add(
        ServiceTicket(
            id="TK_0008",
            user_id="user_001",
            ticket_type="complaint",
            priority="medium",
            title="直播回放加载缓慢",
            content="第 6 讲的直播回放加载很慢，反复缓冲，希望尽快处理。",
            ticket_status="pending",
            related_order_item_id=item.id,
            created_at=at(today - timedelta(days=3), 20, 15),
        )
    )

    # ── ORDER_0003：已退费。开班前 8 天申请、全额退，退款完成后订单/明细/报名/支付全部为"已退费" ──
    cohort, course = b.cohort_and_course("COHORT_0020")
    start = cohort.start_date
    item, enr = b.place_order(
        3, "user_001", cohort.id, at(start - timedelta(days=12), 9, 30),
        order_status="refunded", item_status="refunded", pay_status="refunded",
        enroll_status="refunded",
    )  # fmt: skip
    b.refund_with_ticket(
        3, 3, item, cohort, "user_001",
        refund_type="personal_reason", reason="个人原因，本期无法参加",
        amount=course.sale_price, rule="full_before_start", refund_status="refunded",
        created_at=at(start - timedelta(days=8), 10, 0),
        reviewed_at=at(start - timedelta(days=7), 15, 0),
        refunded_at=at(start - timedelta(days=5), 11, 0),
        ticket_status="closed",
    )  # fmt: skip
    b.sessions_of(cohort)  # 已退费的报名没有学习记录，但班次课次仍要展开

    # ── ORDER_0004：线下班已结课，订单已完成。学习期间曾申请退费（第 14 节课后）被驳回 ──
    cohort, course = b.cohort_and_course("COHORT_0066")
    start = cohort.start_date
    item, enr = b.place_order(
        4, "user_001", cohort.id, at(start - timedelta(days=10), 20, 10),
        order_status="completed", item_status="completed", pay_status="paid",
        enroll_status="completed", completed_at=at(cohort.end_date, 18, 0),
    )  # fmt: skip
    sessions = b.sessions_of(cohort)
    applied_at = at(start + timedelta(days=47), 12, 0)
    b.refund_with_ticket(
        2, 2, item, cohort, "user_001",
        refund_type="course_unsatisfied", reason="线下教室离得远，课程节奏不太适合",
        amount=started_amount(
            course.sale_price, len(sessions), sessions_done_before(sessions, applied_at)
        ),
        rule="started_by_sessions", refund_status="rejected",
        created_at=applied_at, reviewed_at=applied_at + timedelta(days=1),
        ticket_status="closed",
    )  # fmt: skip
    b.learn(enr, cohort)

    # ── ORDER_0005：录播，已看完 13/20 节 = 65%，超过 50%，按规则不可退 ──
    cohort, course = b.cohort_and_course("COHORT_0341")
    item, enr = b.place_order(
        5, "user_001", cohort.id, at(today - timedelta(days=48), 14, 5),
        order_status="paid", item_status="paid", pay_status="paid",
        enroll_status="active",
    )  # fmt: skip
    b.learn(enr, cohort, LearningOverrides(completed_videos=13))

    # ── ORDER_0006：直播进行中、已支付，昨天提交了退费申请，待审核 ──
    cohort, course = b.cohort_and_course("COHORT_0027")
    item, enr = b.place_order(
        6, "user_001", cohort.id, at(cohort.start_date - timedelta(days=3), 11, 0),
        order_status="paid", item_status="paid", pay_status="paid", channel="card",
        enroll_status="active",
    )  # fmt: skip
    sessions = b.sessions_of(cohort)
    applied_at = at(today - timedelta(days=1), 10, 0)
    b.refund_with_ticket(
        6, 6, item, cohort, "user_001",
        refund_type="schedule_conflict", reason="工作调整没时间上课",
        amount=started_amount(
            course.sale_price, len(sessions), sessions_done_before(sessions, applied_at)
        ),
        rule="started_by_sessions", refund_status="pending",
        created_at=applied_at, ticket_status="pending",
    )  # fmt: skip
    b.learn(enr, cohort)

    # ── ORDER_0007：待支付。没有支付时间、没有报名，可以取消 ──
    b.place_order(
        7, "user_001", "COHORT_0024", at(today - timedelta(days=1), 21, 40),
        order_status="pending", item_status="pending", pay_status="pending",
        enroll_status=None,
    )  # fmt: skip

    # ── ORDER_0101：user_002 唯一的订单与班次 ──
    cohort, _ = b.cohort_and_course("COHORT_0051")
    _, enr = b.place_order(
        101, "user_002", cohort.id, at(cohort.start_date - timedelta(days=2), 16, 45),
        order_status="paid", item_status="paid", pay_status="paid", channel="alipay",
        enroll_status="active",
    )  # fmt: skip
    b.learn(enr, cohort)

    db.flush()
    return _count_rows(db)


def _count_rows(db: Session) -> dict[str, int]:
    """统计业务相关各表的行数（用作导入结果的返回值与日志）。"""
    from sqlalchemy import func, select

    from edu_service import models

    tables = {
        "users": models.User,
        "orders": models.Order,
        "order_items": models.OrderItem,
        "payments": models.Payment,
        "enrollments": models.Enrollment,
        "cohort_sessions": models.CohortSession,
        "attendances": models.Attendance,
        "video_progress": models.VideoProgress,
        "homeworks": models.Homework,
        "exams": models.Exam,
        "homework_submissions": models.HomeworkSubmission,
        "exam_submissions": models.ExamSubmission,
        "refund_requests": models.RefundRequest,
        "service_tickets": models.ServiceTicket,
    }
    return {name: db.scalar(select(func.count()).select_from(m)) for name, m in tables.items()}
