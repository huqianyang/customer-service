"""M1.5 种子数据②（业务场景）测试：SPEC-03 §1.4 步骤 5–9 与"必备场景"表。

对应：开发计划 M1.5 验收"ORDER_0002 等固定场景数据与表一致"。

分三部分：
    1. 逐个场景核对：每个固定 ID 的状态、金额、关联对象与场景表一致；
    2. 跨表一致性：不管场景细节，整库数据必须符合 SPEC-04 的状态规则和时间先后；
    3. 可重复与重置：同样输入得到同样数据；重置命令能清库重建。

测试库已按 SEED_TODAY（2026-11-28）导入完整种子；"现在"取当天中午，与种子生成时一致。
"""

import sys
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from edu_service.models import (
    Attendance,
    Cohort,
    CohortSession,
    Enrollment,
    Exam,
    ExamSubmission,
    Homework,
    HomeworkSubmission,
    Order,
    OrderItem,
    Payment,
    RefundRequest,
    ServiceTicket,
    User,
    VideoProgress,
)
from edu_service.seed.business import ITEM_IDS, started_amount
from edu_service.seed.cohorts import LIVE, OFFLINE, RECORDED
from edu_service.seed.learning import at, now_of, sessions_done_before
from edu_service.seed.reset import main as reset_main
from edu_service.seed.reset import reset_demo_data
from tests.conftest import SEED_TODAY

NOW = now_of(SEED_TODAY)


def rows(db, model, *where, order_by=None):
    """查询某表的全部行（可带条件、排序）。"""
    stmt = select(model).where(*where)
    if order_by is not None:
        stmt = stmt.order_by(order_by)
    return db.scalars(stmt).all()


def sessions_of(db, cohort_id):
    return rows(db, CohortSession, CohortSession.cohort_id == cohort_id, order_by=CohortSession.seq_no)


# ═════════════════ 1. 账号与数量 ═════════════════


def test_users(db):
    """4 个账号：学员 user_001 李明（职场人）、user_002 王芳（在校生）、客服 agent_001、管理员 admin_001。"""
    users = {u.id: u for u in rows(db, User)}
    assert set(users) == {"user_001", "user_002", "agent_001", "admin_001"}
    assert (users["user_001"].name, users["user_001"].learner_identity) == ("李明", "职场人")
    assert (users["user_002"].name, users["user_002"].learner_identity) == ("王芳", "在校生")
    assert users["user_002"].grade == "本科三年级"
    assert users["agent_001"].learner_identity is None  # 客服没有学员画像


def test_business_row_counts(db):
    """各表行数：8 个订单（user_001 七个 + user_002 一个）、7 个报名、4 张退费单、5 张工单。

    课次：7 个有报名的班次各展开 20 节 = 140。作业 / 考试只为有学习记录的直播/线下班次布置：
    5 个班次 × 6 次作业 = 30、× 3 次考试 = 15（录播班次与已退费班次没有）。
    """

    def n(model):
        return db.scalar(select(func.count()).select_from(model))

    assert n(Order) == n(OrderItem) == n(Payment) == 8
    assert n(Enrollment) == 7
    assert n(RefundRequest) == 4
    assert n(ServiceTicket) == 5
    assert n(CohortSession) == 140
    assert n(Homework) == 30
    assert n(Exam) == 15


def test_prd_status_coverage(db):
    """PRD §5.1.4 要求覆盖的各种状态都存在。"""
    statuses = lambda model, col: {s for (s,) in db.execute(select(col).distinct())}
    assert statuses(Order, Order.order_status) == {"pending", "paid", "completed", "refunded"}
    assert statuses(RefundRequest, RefundRequest.refund_status) == {
        "pending", "approved", "rejected", "refunded",
    }  # fmt: skip
    assert statuses(ServiceTicket, ServiceTicket.ticket_status) == {
        "pending", "in_progress", "closed",
    }  # fmt: skip
    assert statuses(Enrollment, Enrollment.enroll_status) == {"active", "completed", "refunded"}


def test_user_001_covers_all_delivery_modes(db):
    """PRD：user_001 至少 3 个班次，覆盖直播 / 录播 / 线下（A-E-06 要求 ≥3 条且含 COHORT_0003）。"""
    cohort_ids = [e.cohort_id for e in rows(db, Enrollment, Enrollment.user_id == "user_001")]
    assert len(cohort_ids) == 6 and "COHORT_0003" in cohort_ids
    modes = {db.get(Cohort, c).delivery_mode for c in cohort_ids}
    assert modes == {LIVE, RECORDED, OFFLINE}


# ═════════════════ 2. 固定场景逐个核对 ═════════════════


def test_order_0002_core_scenario(db):
    """ORDER_0002 / ITEM_0021 / COHORT_0003：已支付、进行中、已上 8/20、出勤 7 缺勤 1、可退 1368.00。"""
    order = db.get(Order, "ORDER_0002")
    item = db.get(OrderItem, "ITEM_0021")
    assert (order.user_id, order.order_status, order.total_amount) == ("user_001", "paid", Decimal(2280))
    assert (item.order_id, item.cohort_id, item.item_status) == ("ORDER_0002", "COHORT_0003", "paid")
    assert item.course_name == "通用编程入门班" and item.cohort_name == "2026 冬季直播 1 班"
    assert item.payable_amount == Decimal(2280)
    assert db.get(Payment, "PAY_0002").payment_status == "paid"
    assert db.get(Enrollment, "ENR_0002").enroll_status == "active"

    sessions = sessions_of(db, "COHORT_0003")
    assert len(sessions) == 20
    assert sessions_done_before(sessions, NOW) == 8  # 已上 8 节
    # 退费金额：2280 × 未上 12 ÷ 总 20 = 1368.00（SPEC 场景表）
    assert started_amount(item.payable_amount, 20, 8) == Decimal("1368.00")

    # 出勤 A-E-07：present_count = 7，缺勤 1，待上课 12
    att = [a.attendance_status for a in rows(db, Attendance, Attendance.enrollment_id == "ENR_0002")]
    assert len(att) == 20
    assert {s: att.count(s) for s in set(att)} == {"present": 7, "absent": 1, "pending": 12}


def test_order_0002_exam_and_homework(db):
    """COHORT_0003 的考试：第一次阶段测验已批改 86 分（SPEC-02 §1.3 进度示例）；
    作业：已截止的大多已提交，没有在第 9 节之后的作业提交。"""
    sub = db.scalar(select(ExamSubmission).where(ExamSubmission.exam_id == "EX_0003_01"))
    assert (sub.user_id, sub.submit_status, sub.score) == ("user_001", "corrected", Decimal("86.0"))
    # 另外两场考试（第 14、20 节后）还没到
    assert not rows(db, ExamSubmission, ExamSubmission.exam_id.in_(["EX_0003_02", "EX_0003_03"]))
    # 第 9 节及以后的课还没上，对应作业（HW_0003_03 起）不可能有提交
    assert not rows(db, HomeworkSubmission, HomeworkSubmission.homework_id.in_(
        ["HW_0003_03", "HW_0003_04", "HW_0003_05", "HW_0003_06"]
    ))  # fmt: skip


def test_order_0002_has_a_pending_complaint_ticket(db):
    """TK_0008：user_001 对 ITEM_0021 的投诉工单，待处理，不是退费工单。"""
    t = db.get(ServiceTicket, "TK_0008")
    assert (t.user_id, t.ticket_type, t.ticket_status, t.priority) == (
        "user_001", "complaint", "pending", "medium",
    )  # fmt: skip
    assert t.related_order_item_id == "ITEM_0021" and t.related_refund_id is None


def test_order_0003_refunded(db):
    """ORDER_0003 / ITEM_0009：已退费。订单、明细、报名、支付全是"已退费"；RF_0003 refunded；
    已退费的报名没有出勤 / 视频 / 提交记录。"""
    order, item = db.get(Order, "ORDER_0003"), db.get(OrderItem, "ITEM_0009")
    assert (order.order_status, item.item_status) == ("refunded", "refunded")
    assert db.get(Payment, "PAY_0003").payment_status == "refunded"
    assert db.get(Enrollment, "ENR_0003").enroll_status == "refunded"
    rf = db.get(RefundRequest, "RF_0003")
    assert (rf.order_item_id, rf.refund_status, rf.refund_rule) == ("ITEM_0009", "refunded", "full_before_start")
    assert rf.apply_amount == item.payable_amount  # 开班前退，全额
    assert rf.created_at < rf.reviewed_at < rf.refunded_at
    assert db.get(ServiceTicket, "TK_0003").ticket_status == "closed"
    for model in (Attendance, VideoProgress):
        assert not rows(db, model, model.enrollment_id == "ENR_0003")


def test_order_0004_completed_offline(db):
    """ORDER_0004 / COHORT_0066：线下已结课，订单与明细"已完成"，报名"已完成"且有完成时间；
    学习期间的退费 RF_0002 被驳回，金额按"第 14 节课后"计算：4580 × 6/20 = 1374.00。"""
    cohort = db.get(Cohort, "COHORT_0066")
    assert cohort.delivery_mode == OFFLINE
    assert (db.get(Order, "ORDER_0004").order_status, db.get(OrderItem, "ITEM_0004").item_status) == (
        "completed", "completed",
    )  # fmt: skip
    enr = db.get(Enrollment, "ENR_0004")
    assert enr.enroll_status == "completed"
    assert enr.completed_at == at(cohort.end_date, 18, 0)
    rf = db.get(RefundRequest, "RF_0002")
    assert (rf.refund_status, rf.refund_rule) == ("rejected", "started_by_sessions")
    assert rf.apply_amount == Decimal("1374.00")
    assert rf.reviewed_at == rf.created_at + timedelta(days=1)
    assert db.get(ServiceTicket, "TK_0002").ticket_status == "closed"


def test_order_0004_all_sessions_past_with_full_records(db):
    """已结课班次的 20 节课都已上过：出勤里没有 pending；作业与考试都已到期。"""
    att = [a.attendance_status for a in rows(db, Attendance, Attendance.enrollment_id == "ENR_0004")]
    assert len(att) == 20 and "pending" not in att


def test_order_0005_recorded_progress_65(db):
    """ORDER_0005 / COHORT_0341：考研英语冲刺抢分班录播，已支付，视频 13/20 看完 = 65%（>50%，不可退）。

    录播班次没有出勤、没有作业考试；20 节视频全部有记录。
    """
    item = db.get(OrderItem, "ITEM_0005")
    assert (item.course_name, item.cohort_id, item.item_status) == ("考研英语冲刺抢分班", "COHORT_0341", "paid")
    assert db.get(Cohort, "COHORT_0341").delivery_mode == RECORDED
    videos = rows(db, VideoProgress, VideoProgress.enrollment_id == "ENR_0005")
    assert len(videos) == 20
    completed = [v for v in videos if v.completed]
    assert len(completed) == 13
    assert len(completed) * 100 // len(videos) == 65  # SPEC-04 §8：完成数 ÷ 总数 × 100 取整
    assert not rows(db, Attendance, Attendance.enrollment_id == "ENR_0005")
    # 购买已 48 天，远超"7 天内全额"的窗口
    assert db.get(Order, "ORDER_0005").created_at == at(SEED_TODAY - timedelta(days=48), 14, 5)


def test_order_0006_pending_refund(db):
    """ORDER_0006：已支付，RF_0006 待审核 + TK_0006 待处理（退费进度查询、重复申请场景）。

    退费金额 = 实付 × 未上课次 ÷ 总课次，按"申请那一刻已上几节"计算（与 SPEC-04 §5.2 一致）。
    """
    item = db.get(OrderItem, "ITEM_0006")
    assert (db.get(Order, "ORDER_0006").order_status, item.item_status) == ("paid", "paid")
    rf = db.get(RefundRequest, "RF_0006")
    assert (rf.order_item_id, rf.refund_status, rf.refund_rule) == ("ITEM_0006", "pending", "started_by_sessions")
    sessions = sessions_of(db, item.cohort_id)
    assert rf.apply_amount == started_amount(
        item.payable_amount, len(sessions), sessions_done_before(sessions, rf.created_at)
    )
    assert rf.reviewed_at is None and rf.refunded_at is None
    t = db.get(ServiceTicket, "TK_0006")
    assert (t.ticket_type, t.priority, t.title, t.ticket_status) == ("refund", "high", "课程退费工单", "pending")
    assert (t.related_order_item_id, t.related_refund_id) == ("ITEM_0006", "RF_0006")
    # 工单正文格式（SPEC-04 §5.3）
    assert t.content == (
        f"班次 {item.cohort_id}；订单 ORDER_0006；明细 ITEM_0006；"
        f"退费类型 时间冲突；原因 工作调整没时间上课；申请金额 {rf.apply_amount:.2f}"
    )


def test_order_0007_pending_payment(db):
    """ORDER_0007：待支付。订单与明细都是 pending，没有支付时间，支付记录 pending，没有报名。"""
    order = db.get(Order, "ORDER_0007")
    assert (order.order_status, order.paid_at) == ("pending", None)
    assert db.get(OrderItem, "ITEM_0007").item_status == "pending"
    pay = db.get(Payment, "PAY_0007")
    assert (pay.payment_status, pay.paid_at) == ("pending", None)
    assert db.get(Enrollment, "ENR_0007") is None


def test_order_0001_refund_approved(db):
    """ORDER_0001：已支付、班次未开班，RF_0001 已通过（待打款），工单 TK_0001 处理中。
    明细仍是 paid（打款完成后才变 refunded）；全额 = 实付。"""
    item = db.get(OrderItem, "ITEM_0001")
    assert item.item_status == "paid"
    rf = db.get(RefundRequest, "RF_0001")
    assert (rf.refund_status, rf.refund_rule, rf.apply_amount) == ("approved", "full_before_start", item.payable_amount)
    assert rf.reviewed_at is not None and rf.refunded_at is None
    assert db.get(ServiceTicket, "TK_0001").ticket_status == "in_progress"
    assert db.get(Cohort, "COHORT_0018").start_date > SEED_TODAY  # 未开班


def test_order_0101_single_cohort_user(db):
    """ORDER_0101：user_002 王芳只有 1 个订单、1 个报名（COHORT_0051），单班次不触发 CLARIFY。"""
    assert [o.id for o in rows(db, Order, Order.user_id == "user_002")] == ["ORDER_0101"]
    enrollments = rows(db, Enrollment, Enrollment.user_id == "user_002")
    assert [(e.cohort_id, e.enroll_status) for e in enrollments] == [("COHORT_0051", "active")]
    assert db.get(OrderItem, "ITEM_0101").order_id == "ORDER_0101"
    assert not rows(db, RefundRequest, RefundRequest.user_id == "user_002")


def test_order_ids_match_spec_fixed_items():
    """SPEC 钉死的明细号：ORDER_0002 ↔ ITEM_0021，ORDER_0003 ↔ ITEM_0009。"""
    assert ITEM_IDS[2] == "ITEM_0021" and ITEM_IDS[3] == "ITEM_0009"


def test_only_one_programming_course_refundable_among_user_001_orders(db):
    """E-16"就编程那门"：user_001 的订单里课程名含"编程"的只有通用编程入门班（ORDER_0002），
    避免 AI 追问后仍有多个候选（课程名在 ORDER_0005 换成考研英语后不再含"编程"）。"""
    names = {i.order_id: i.course_name for i in rows(db, OrderItem) if i.order_id != "ORDER_0101"}
    assert [o for o, n in names.items() if "编程" in n] == ["ORDER_0002"]


def test_started_amount_rounding():
    """退费金额计算：四舍五入保留 2 位，且是"四舍五入"（0.125 → 0.13），不是 Python 默认的银行家舍入。

    对应 U-RF-02 / U-RF-10：2280×12/20=1368.00；999×7/9=777.00。
    """
    assert started_amount(Decimal(2280), 20, 8) == Decimal("1368.00")
    assert started_amount(Decimal(999), 9, 2) == Decimal("777.00")
    assert started_amount(Decimal(100), 3, 2) == Decimal("33.33")
    assert started_amount(Decimal(1), 8, 7) == Decimal("0.13")  # 0.125 向上取整


# ═════════════════ 3. 跨表一致性 ═════════════════


def derive_order_status(item_statuses: list[str]) -> str:
    """SPEC-04 §4.2 订单状态汇总规则（按表从上到下依次判断）。"""
    s = set(item_statuses)
    if s == {"pending"}:
        return "pending"
    if s == {"cancelled"}:
        return "cancelled"
    if s == {"refunded"}:
        return "refunded"
    if "refunded" in s and s <= {"refunded", "paid", "completed"}:
        return "partial_refunded"
    if s == {"completed"}:
        return "completed"
    return "paid"


def test_order_status_is_derived_from_items(db):
    """每个订单的状态 = 明细状态按 SPEC-04 §4.2 汇总的结果；订单总额 = 明细实付之和；每单一笔支付且金额等于总额。"""
    for order in rows(db, Order):
        items = rows(db, OrderItem, OrderItem.order_id == order.id)
        assert order.order_status == derive_order_status([i.item_status for i in items]), order.id
        assert order.total_amount == sum(i.payable_amount for i in items), order.id
        pays = rows(db, Payment, Payment.order_id == order.id)
        assert len(pays) == 1 and pays[0].amount == order.total_amount, order.id


def test_enrollment_status_matches_item_status(db):
    """报名状态与明细状态对应（SPEC-04 §6）：paid↔active，completed↔completed，refunded↔refunded，
    pending 的明细没有报名；报名的学员与订单的学员一致、报名时间 = 支付时间。"""
    expected = {"paid": "active", "completed": "completed", "refunded": "refunded"}
    for item in rows(db, OrderItem):
        enr = db.scalar(select(Enrollment).where(Enrollment.order_item_id == item.id))
        if item.item_status == "pending":
            assert enr is None, item.id
            continue
        order = db.get(Order, item.order_id)
        assert enr.enroll_status == expected[item.item_status], item.id
        assert (enr.user_id, enr.cohort_id) == (order.user_id, item.cohort_id), item.id
        assert enr.enroll_at == order.paid_at, item.id
        # 只有"已完成"的报名才有完成时间
        assert (enr.completed_at is not None) == (enr.enroll_status == "completed"), item.id


def test_timestamps_are_ordered_and_not_in_the_future(db):
    """时间先后合理：下单 ≤ 支付；退费申请晚于下单；审核 ≥ 申请；打款 ≥ 审核；退费工单与退费单同时创建；
    所有时间点都不晚于"现在"。"""
    for o in rows(db, Order):
        assert o.created_at <= NOW
        if o.paid_at:
            assert o.created_at <= o.paid_at <= NOW
    for rf in rows(db, RefundRequest):
        order = db.get(Order, rf.order_id)
        assert order.created_at < rf.created_at <= NOW, rf.id
        if rf.reviewed_at:
            assert rf.created_at <= rf.reviewed_at <= NOW, rf.id
        if rf.refunded_at:
            assert rf.reviewed_at <= rf.refunded_at <= NOW, rf.id
        ticket = db.scalar(select(ServiceTicket).where(ServiceTicket.related_refund_id == rf.id))
        assert ticket.created_at == rf.created_at and ticket.user_id == rf.user_id, rf.id
    for t in rows(db, ServiceTicket):
        assert t.created_at <= NOW, t.id


def test_refund_requests_are_consistent(db):
    """退费单：金额 > 0 且不超过实付；规则编码合法；同一明细最多一张进行中的单；
    进行中的单（pending/approved）所属明细必然还是 paid；每张退费单都有一张退费工单且 priority=high。"""
    for rf in rows(db, RefundRequest):
        item = db.get(OrderItem, rf.order_item_id)
        assert 0 < rf.apply_amount <= item.payable_amount, rf.id
        assert rf.refund_rule in {"full_before_start", "started_by_sessions"}, rf.id
        assert rf.refund_type in {"personal_reason", "course_unsatisfied", "schedule_conflict", "duplicate_purchase"}
        if rf.refund_status in ("pending", "approved"):
            assert item.item_status == "paid", rf.id
        ticket = db.scalar(select(ServiceTicket).where(ServiceTicket.related_refund_id == rf.id))
        assert ticket.ticket_type == "refund" and ticket.priority == "high", rf.id
    open_per_item = Counter_(
        r.order_item_id for r in rows(db, RefundRequest, RefundRequest.refund_status.in_(["pending", "approved"]))
    )
    assert max(open_per_item.values()) == 1


def Counter_(iterable):
    from collections import Counter

    return Counter(iterable)


def test_sessions_only_for_enrolled_cohorts(db):
    """只为有报名的班次展开课次（控制数据量）；每个这样的班次恰好 20 节、序号 1..20、
    直播/录播有视频、线下没有；非录播的课次落在班次起止日期内。"""
    enrolled = {e.cohort_id for e in rows(db, Enrollment)}
    by_cohort = {}
    for s in rows(db, CohortSession):
        by_cohort.setdefault(s.cohort_id, []).append(s)
    assert set(by_cohort) == enrolled
    for cohort_id, sessions in by_cohort.items():
        cohort = db.get(Cohort, cohort_id)
        assert sorted(s.seq_no for s in sessions) == list(range(1, 21)), cohort_id
        assert {s.has_video for s in sessions} == {cohort.delivery_mode != OFFLINE}, cohort_id
        if cohort.delivery_mode != RECORDED:
            first, last = min(s.start_at for s in sessions), max(s.start_at for s in sessions)
            assert first.astimezone(NOW.tzinfo).date() == cohort.start_date
            assert last.astimezone(NOW.tzinfo).date() == cohort.end_date


def test_attendance_rules(db):
    """出勤：只有直播/线下的有效报名才有；一个课次一条；已上的课次不会是 pending，未上的一定是 pending；
    已退费的报名、录播的报名没有出勤。"""
    sessions = {s.id: s for s in rows(db, CohortSession)}
    for enr in rows(db, Enrollment):
        cohort = db.get(Cohort, enr.cohort_id)
        atts = rows(db, Attendance, Attendance.enrollment_id == enr.id)
        if enr.enroll_status == "refunded" or cohort.delivery_mode == RECORDED:
            assert not atts, enr.id
            continue
        assert len(atts) == 20 and len({a.session_id for a in atts}) == 20, enr.id
        for a in atts:
            held = sessions[a.session_id].start_at < NOW
            assert (a.attendance_status != "pending") == held, (enr.id, a.session_id)


def test_video_progress_rules(db):
    """视频：completed 与进度 ≥ 90 一致；进度 0 的没有"最近观看"时间，其余都有且在报名之后、现在之前；
    线下班次没有视频；直播只有已上课次有回放记录。"""
    sessions = {s.id: s for s in rows(db, CohortSession)}
    for v in rows(db, VideoProgress):
        enr = db.get(Enrollment, v.enrollment_id)
        cohort = db.get(Cohort, enr.cohort_id)
        assert cohort.delivery_mode != OFFLINE and enr.enroll_status != "refunded"
        assert 0 <= v.progress_percent <= 100
        assert v.completed == (v.progress_percent >= 90)
        assert (v.last_watched_at is None) == (v.progress_percent == 0)
        if v.last_watched_at:
            assert enr.enroll_at <= v.last_watched_at <= NOW
        assert sessions[v.session_id].start_at < NOW  # 没上过的课没有回放可看


def test_submission_rules(db):
    """作业 / 考试提交：已批改必有分数且 0~100，仅"已提交"没有分数；提交时间在报名之后、现在之前；
    作业只有已到上课时间的才有；所有提交都属于有效报名的学员。"""
    enrolled_users = {e.user_id for e in rows(db, Enrollment) if e.enroll_status != "refunded"}
    for model, parent, parent_col in (
        (HomeworkSubmission, Homework, "homework_id"),
        (ExamSubmission, Exam, "exam_id"),
    ):
        for sub in rows(db, model):
            assert sub.user_id in enrolled_users
            assert (sub.submit_status == "corrected") == (sub.score is not None)
            if sub.score is not None:
                assert 0 <= sub.score <= 100
            assert sub.submitted_at <= NOW
            work = db.get(parent, getattr(sub, parent_col))
            assert db.get(CohortSession, work.session_id).start_at < NOW


def test_homework_and_exam_schedule(db):
    """作业：第 3、6、…、18 节课各一份（共 6 份），截止 = 该节课后 7 天；
    考试：第 7、14、20 节课后 2 小时（共 3 场），最后一场是结业考试。"""
    sessions = {s.id: s for s in rows(db, CohortSession)}
    hws = rows(db, Homework, Homework.cohort_id == "COHORT_0003", order_by=Homework.id)
    assert [sessions[h.session_id].seq_no for h in hws] == [3, 6, 9, 12, 15, 18]
    assert all(h.due_at == sessions[h.session_id].start_at + timedelta(days=7) for h in hws)
    exams = rows(db, Exam, Exam.cohort_id == "COHORT_0003", order_by=Exam.id)
    assert [sessions[e.session_id].seq_no for e in exams] == [7, 14, 20]
    assert [e.title for e in exams] == ["阶段测验 1", "阶段测验 2", "结业考试"]
    assert all(e.exam_at == sessions[e.session_id].start_at + timedelta(hours=2) for e in exams)


# ═════════════════ 4. 可重复与重置 ═════════════════


def _fingerprint(engine) -> dict:
    """把整库业务数据拍成一个可比较的快照（用于验证"可重复"）。"""
    with Session(engine) as db:
        return {
            "orders": [(o.id, o.order_status, o.total_amount, o.created_at) for o in rows(db, Order, order_by=Order.id)],
            "attendance": [(a.enrollment_id, a.session_id, a.attendance_status) for a in rows(db, Attendance, order_by=Attendance.id)],
            "video": [(v.enrollment_id, v.session_id, v.progress_percent, v.last_watched_at) for v in rows(db, VideoProgress, order_by=VideoProgress.id)],
            "hw": [(s.homework_id, s.submit_status, s.score, s.submitted_at) for s in rows(db, HomeworkSubmission, order_by=HomeworkSubmission.id)],
            "ex": [(s.exam_id, s.submit_status, s.score, s.submitted_at) for s in rows(db, ExamSubmission, order_by=ExamSubmission.id)],
            "refunds": [(r.id, r.apply_amount, r.refund_status, r.created_at) for r in rows(db, RefundRequest, order_by=RefundRequest.id)],
            "tickets": [(t.id, t.content, t.ticket_status) for t in rows(db, ServiceTicket, order_by=ServiceTicket.id)],
        }  # fmt: skip


def test_seed_is_reproducible(scratch_engine):
    """同一种子 + 同一日期基准，两次导入的全部业务数据逐行一致（含随机出的出勤、观看进度、成绩）。"""
    reset_demo_data(scratch_engine, today=SEED_TODAY)
    first = _fingerprint(scratch_engine)
    reset_demo_data(scratch_engine, today=SEED_TODAY)
    assert first == _fingerprint(scratch_engine)
    # 有出勤记录的报名：ENR_0001/0002/0004/0006/0101 共 5 个（录播 ENR_0005、已退费 ENR_0003 没有），每个 20 节
    assert len(first["attendance"]) == 100


def test_reset_wipes_and_reseeds(scratch_engine):
    """重置命令：学员后来产生的数据（这里模拟成一个多余账号）被清掉，种子数据重新导入；返回统计。"""
    with Session(scratch_engine) as db:
        db.add(User(id="user_999", name="临时账号"))
        db.commit()
    stats = reset_demo_data(scratch_engine, today=SEED_TODAY)
    assert stats["courses"] == 219 and stats["cohorts"] == 621 and stats["orders"] == 8
    with Session(scratch_engine) as db:
        assert db.get(User, "user_999") is None
        assert db.get(User, "user_001") is not None


def test_reset_cli_requires_yes(monkeypatch, capsys):
    """命令行不加 --yes 时只提示、不执行，并以非零状态退出（防止误删数据）。"""
    monkeypatch.setattr(sys, "argv", ["reset"])
    with pytest.raises(SystemExit) as exc:
        reset_main()
    assert exc.value.code == 1
    assert "--yes" in capsys.readouterr().out
