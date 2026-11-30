"""我的学习接口：学员档案、学习概览、报名班次、学习进度、作业、考试、视频记录。

在整体架构里的位置：
    学员端"我的学习"页、班次学习详情页直接调用；ai-service 的工具 ``get_profile`` /
    ``get_learning_summary`` / ``list_enrollments`` / ``get_enrollment`` / ``get_study_progress`` /
    ``list_homeworks`` / ``list_exams`` / ``list_video_history`` 也调用这些接口，
    所以 AI 回答的"学到哪了""作业交了没"等数字全部来自这里。

对应 SPEC：SPEC-02 §1.3、SPEC-04 §8（学习进度口径）、SPEC-04 §6（报名状态）。

权限：整个 ``/me`` 只允许学员（role=user）访问**本人**数据；客服、管理员调用返回 403。
    SPEC-01 §5.2 写客服可只读学员数据，但 ``/me`` 没有"指定看哪个学员"的参数，
    本人视角的接口对客服没有意义，所以按 PRD §5 接口表（权限 = user）只开放给学员。
    "只能看自己"靠每条查询都带 ``user_id = 当前用户`` 保证，请求里不接收 user_id。

返回体：统一返回体（SPEC-02 §0.2）。查别人的班次、没报名的班次一律返回 ``ENROLLMENT_NOT_FOUND``，
    不区分"不存在"和"不是你的"，避免通过错误码探测别人的数据。
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from edu_service.common.auth import Principal, require_user
from edu_service.common.clock import get_now, iso
from edu_service.common.cohorts import RECORDED
from edu_service.common.labels import (
    DELIVERY_MODE_LABELS,
    ENROLL_STATUS_LABELS,
    SUBMIT_STATUS_LABELS,
)
from edu_service.common.result import fail, ok
from edu_service.database import get_db
from edu_service.models import (
    Attendance,
    Cohort,
    CohortSession,
    Course,
    Enrollment,
    Exam,
    ExamSubmission,
    Homework,
    HomeworkSubmission,
    OrderItem,
    User,
    VideoProgress,
)

router = APIRouter(prefix="/api/v1/me", tags=["我的学习"])

DbSession = Annotated[Session, Depends(get_db)]
# 只有学员能访问；解析出的 Principal 里的 user_id 就是"我"
Me = Annotated[Principal, Depends(require_user)]
Now = Annotated[datetime, Depends(get_now)]

# 已退费、已取消的报名：学员不再享有学习权益，学习进度、作业、考试、视频都按"没有"处理
INACTIVE_STATUSES = ("refunded", "cancelled")

# 视频记录接口最多返回的条数（SPEC-02 §1.3）
VIDEO_HISTORY_LIMIT = 50


# ═════════════════ 公共小工具 ═════════════════


def _enrollment_not_found(cohort_id: str) -> dict:
    """"没报名这个班次"的统一失败返回。不区分班次不存在还是别人的班次（理由见文件开头）。"""
    return fail(
        "ENROLLMENT_NOT_FOUND", f"你没有报名班次 {cohort_id}，或该班次不存在，请确认班次编号。"
    )


def _my_enrollment(db: Session, user_id: str, cohort_id: str) -> Enrollment | None:
    """查"我"在某个班次的报名（任何状态）。(user_id, cohort_id) 有唯一约束，最多一条。"""
    return db.scalar(
        select(Enrollment).where(Enrollment.user_id == user_id, Enrollment.cohort_id == cohort_id)
    )


def _scope_cohort_ids(db: Session, user_id: str, cohort_id: str | None):
    """作业 / 考试 / 视频列表的范围：返回 (班次编号列表, 失败返回或 None)。

    - 指定了 cohort_id：必须是我报名过的班次，否则失败（``ENROLLMENT_NOT_FOUND``）；
    - 没指定：我所有"有效"报名（学习中、已完成）的班次。
    已退费、已取消的报名不在范围内：退费后不再享有这个班次的学习内容。
    """
    if cohort_id:
        enr = _my_enrollment(db, user_id, cohort_id)
        if enr is None:
            return [], _enrollment_not_found(cohort_id)
        return ([] if enr.enroll_status in INACTIVE_STATUSES else [cohort_id]), None
    ids = db.scalars(
        select(Enrollment.cohort_id).where(
            Enrollment.user_id == user_id, Enrollment.enroll_status.not_in(INACTIVE_STATUSES)
        )
    ).all()
    return list(ids), None


def _session_stats(db: Session, cohort_ids: list[str], now: datetime) -> dict[str, dict]:
    """每个班次的课次统计：总课次数、已上课次数、有视频的课次数。一条 SQL 统计所有班次。

    "已上" = 开始时间早于现在的课次，不论是否出勤（SPEC-04 §5.2、§8）。
    ``func.count().filter(条件)`` 对应 SQL 的 ``COUNT(*) FILTER (WHERE 条件)``：条件计数。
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


def _completed_videos(db: Session, enrollment_ids: list[str]) -> dict[str, int]:
    """每个报名已看完的视频数（completed=true，即单个视频进度 ≥ 90%）。"""
    rows = db.execute(
        select(VideoProgress.enrollment_id, func.count())
        .where(VideoProgress.enrollment_id.in_(enrollment_ids), VideoProgress.completed)
        .group_by(VideoProgress.enrollment_id)
    ).all()
    return dict(rows)


def _percent(part: int, whole: int) -> int:
    """百分比，向下取整；分母为 0 时按 0 处理（SPEC-04 §8：取整）。"""
    return part * 100 // whole if whole else 0


def _progress_percent(
    enr: Enrollment, delivery_mode: str, stats: dict, completed_videos: int
) -> int:
    """报名卡片上的进度百分比（SPEC-04 §8 最后一行）。

    直播 / 线下：已上课次 ÷ 总课次；录播：视频进度（看完的视频数 ÷ 视频总数）。
    已退费、已取消的报名没有学习进度，固定为 0（否则已结课班次会显示 100%，容易误导）。
    """
    if enr.enroll_status in INACTIVE_STATUSES:
        return 0
    if delivery_mode == RECORDED:
        return _percent(completed_videos, stats.get("videos", 0))
    return _percent(stats.get("done", 0), stats.get("total", 0))


def enrollment_payload(
    enr: Enrollment, cohort: Cohort, course: Course, order_id: str, progress_percent: int
) -> dict:
    """报名条目（SPEC-02 §1.3 的 Enrollment 结构）。"""
    return {
        "cohort_id": cohort.id,
        "cohort_name": cohort.name,
        "course_id": course.id,
        "course_name": course.name,
        "delivery_mode": cohort.delivery_mode,
        "delivery_mode_label": DELIVERY_MODE_LABELS[cohort.delivery_mode],
        "enroll_status": enr.enroll_status,
        "enroll_status_label": ENROLL_STATUS_LABELS[enr.enroll_status],
        "enroll_at": iso(enr.enroll_at),
        "completed_at": iso(enr.completed_at),
        "order_id": order_id,
        "order_item_id": enr.order_item_id,
        "progress_percent": progress_percent,
    }


def _my_enrollment_rows(db: Session, user_id: str, cohort_id: str | None = None):
    """我的报名 + 班次 + 课程 + 订单明细，按报名时间倒序。可限定一个班次。"""
    stmt = (
        select(Enrollment, Cohort, Course, OrderItem)
        .join(Cohort, Cohort.id == Enrollment.cohort_id)
        .join(Course, Course.id == Cohort.course_id)
        .join(OrderItem, OrderItem.id == Enrollment.order_item_id)
        .where(Enrollment.user_id == user_id)
        .order_by(Enrollment.enroll_at.desc(), Enrollment.id)
    )
    if cohort_id:
        stmt = stmt.where(Enrollment.cohort_id == cohort_id)
    return db.execute(stmt).all()


# ═════════════════ 档案与概览 ═════════════════


@router.get("/profile")
def get_profile(db: DbSession, me: Me):
    """学员档案：身份、学习目标、年级、学历（SPEC-02 §1.3）。AI 工具 ``get_profile`` 用。"""
    user = db.get(User, me.user_id)
    return ok(
        f"{user.name} 的学员档案",
        {
            "user_id": user.id,
            "name": user.name,
            "learner_identity": user.learner_identity,
            "learning_goal": user.learning_goal,
            "grade": user.grade,
            "education_level": user.education_level,
        },
    )


@router.get("/learning-summary")
def get_learning_summary(db: DbSession, me: Me):
    """学习概览：报名数、学习中 / 已完成的班次数、最近一次学习记录（SPEC-02 §1.3）。

    - ``enrollment_count``：全部报名数（含已退费）；``active_count``：学习中；``completed_count``：已完成。
    - ``last_study_at`` / ``last_study_cohort_name``：最近一次"学习行为"的时间和所在班次。
      学习行为指：出勤（出席或迟到的课次开始时间）、观看视频、提交作业、提交考试，取其中最晚的一个。
      一次学习行为都没有时两项为 null。
    """
    counts = dict(
        db.execute(
            select(Enrollment.enroll_status, func.count())
            .where(Enrollment.user_id == me.user_id)
            .group_by(Enrollment.enroll_status)
        ).all()
    )

    # 四类学习行为各取最近的一条（时间, 班次编号），再在 Python 里取最晚的
    mine = Enrollment.user_id == me.user_id
    candidates = [
        db.execute(
            select(VideoProgress.last_watched_at, Enrollment.cohort_id)
            .join(Enrollment, Enrollment.id == VideoProgress.enrollment_id)
            .where(mine, VideoProgress.last_watched_at.is_not(None))
            .order_by(VideoProgress.last_watched_at.desc())
            .limit(1)
        ).first(),
        db.execute(
            select(CohortSession.start_at, Enrollment.cohort_id)
            .join(Attendance, Attendance.session_id == CohortSession.id)
            .join(Enrollment, Enrollment.id == Attendance.enrollment_id)
            .where(mine, Attendance.attendance_status.in_(["present", "late"]))
            .order_by(CohortSession.start_at.desc())
            .limit(1)
        ).first(),
        db.execute(
            select(HomeworkSubmission.submitted_at, Homework.cohort_id)
            .join(Homework, Homework.id == HomeworkSubmission.homework_id)
            .where(HomeworkSubmission.user_id == me.user_id)
            .order_by(HomeworkSubmission.submitted_at.desc())
            .limit(1)
        ).first(),
        db.execute(
            select(ExamSubmission.submitted_at, Exam.cohort_id)
            .join(Exam, Exam.id == ExamSubmission.exam_id)
            .where(ExamSubmission.user_id == me.user_id)
            .order_by(ExamSubmission.submitted_at.desc())
            .limit(1)
        ).first(),
    ]
    latest = max((c for c in candidates if c), key=lambda c: c[0], default=None)
    cohort_name = db.get(Cohort, latest[1]).name if latest else None

    return ok(
        "学习概览",
        {
            "enrollment_count": sum(counts.values()),
            "active_count": counts.get("active", 0),
            "completed_count": counts.get("completed", 0),
            "last_study_at": iso(latest[0]) if latest else None,
            "last_study_cohort_name": cohort_name,
        },
    )


# ═════════════════ 报名 ═════════════════


@router.get("/enrollments")
def list_enrollments(db: DbSession, me: Me, now: Now):
    """我的班次列表：全部报名及状态、进度，按报名时间倒序（SPEC-02 §1.3）。

    学员端"我的学习"页的班次卡片用；AI 用它定位学员说的"我的班"，多个班次时生成候选卡片。
    """
    rows = _my_enrollment_rows(db, me.user_id)
    stats = _session_stats(db, [c.id for _, c, _, _ in rows], now)
    completed = _completed_videos(db, [e.id for e, _, _, _ in rows])
    data = [
        enrollment_payload(
            enr,
            cohort,
            course,
            item.order_id,
            _progress_percent(enr, cohort.delivery_mode, stats.get(cohort.id, {}), completed.get(enr.id, 0)),
        )
        for enr, cohort, course, item in rows
    ]
    return ok(f"共 {len(data)} 个报名班次", data)


@router.get("/enrollments/{cohort_id}")
def get_enrollment(cohort_id: str, db: DbSession, me: Me, now: Now):
    """某个班次的报名详情：报名状态、报名 / 结课时间，加上班主任和起止日期（SPEC-02 §1.3）。

    失败: ``ENROLLMENT_NOT_FOUND``（没报名、班次不存在或是别人的班次）。
    """
    rows = _my_enrollment_rows(db, me.user_id, cohort_id)
    if not rows:
        return _enrollment_not_found(cohort_id)
    enr, cohort, course, item = rows[0]
    stats = _session_stats(db, [cohort.id], now)
    completed = _completed_videos(db, [enr.id])
    data = enrollment_payload(
        enr,
        cohort,
        course,
        item.order_id,
        _progress_percent(enr, cohort.delivery_mode, stats.get(cohort.id, {}), completed.get(enr.id, 0)),
    )
    data["head_teacher_name"] = cohort.head_teacher_name
    data["start_date"] = cohort.start_date.isoformat()
    data["end_date"] = cohort.end_date.isoformat() if cohort.end_date else None
    return ok(f"{course.name} · {cohort.name}：{ENROLL_STATUS_LABELS[enr.enroll_status]}", data)


@router.get("/enrollments/{cohort_id}/progress")
def get_progress(cohort_id: str, db: DbSession, me: Me, now: Now):
    """班次学习进度：出勤、视频、作业、考试四项汇总（SPEC-02 §1.3，口径见 SPEC-04 §8）。

    口径要点：
      - 出勤 ``present_count`` = 出席 + 迟到（``late_count`` 是其中迟到的部分）；
        ``pending_count`` = 开始时间晚于现在的课次数（按时间算，不看出勤记录）；
      - 视频进度 = 看完的视频数 ÷ 视频总数 × 100，取整；
      - 作业"已提交" = 有提交记录；"已批改" = 状态 corrected；
      - 考试 ``latest_score`` = 最近一场已批改考试的成绩，没有则 null。
    录播班次没有出勤（出勤各项为 0）；线下班次没有视频（视频各项为 0）；
    已退费 / 已取消的报名各项全为 0。
    除 SPEC 规定的字段外多返回 ``cohort_name`` 和 ``course_name``，方便 AI 直接转述。
    失败: ``ENROLLMENT_NOT_FOUND``。
    """
    rows = _my_enrollment_rows(db, me.user_id, cohort_id)
    if not rows:
        return _enrollment_not_found(cohort_id)
    enr, cohort, course, _ = rows[0]

    attendance = {"total_sessions": 0, "present_count": 0, "absent_count": 0, "leave_count": 0, "late_count": 0, "pending_count": 0}  # fmt: skip
    video = {"total_videos": 0, "completed_videos": 0, "progress_percent": 0}
    homework = {"total_homeworks": 0, "submitted_count": 0, "corrected_count": 0}
    exam = {"total_exams": 0, "submitted_count": 0, "latest_score": None}

    if enr.enroll_status not in INACTIVE_STATUSES:
        stats = _session_stats(db, [cohort.id], now).get(cohort.id, {"total": 0, "done": 0, "videos": 0})

        # 出勤：录播班次不涉及
        if cohort.delivery_mode != RECORDED:
            by_status = dict(
                db.execute(
                    select(Attendance.attendance_status, func.count())
                    .where(Attendance.enrollment_id == enr.id)
                    .group_by(Attendance.attendance_status)
                ).all()
            )
            attendance = {
                "total_sessions": stats["total"],
                "present_count": by_status.get("present", 0) + by_status.get("late", 0),
                "absent_count": by_status.get("absent", 0),
                "leave_count": by_status.get("leave", 0),
                "late_count": by_status.get("late", 0),
                "pending_count": stats["total"] - stats["done"],
            }

        # 视频：线下班次没有视频（total_videos = 0）
        done_videos = _completed_videos(db, [enr.id]).get(enr.id, 0)
        video = {
            "total_videos": stats["videos"],
            "completed_videos": done_videos,
            "progress_percent": _percent(done_videos, stats["videos"]),
        }

        # 作业
        hw_status = dict(
            db.execute(
                select(HomeworkSubmission.submit_status, func.count())
                .join(Homework, Homework.id == HomeworkSubmission.homework_id)
                .where(Homework.cohort_id == cohort.id, HomeworkSubmission.user_id == me.user_id)
                .group_by(HomeworkSubmission.submit_status)
            ).all()
        )
        homework = {
            "total_homeworks": db.scalar(
                select(func.count()).select_from(Homework).where(Homework.cohort_id == cohort.id)
            ),
            "submitted_count": sum(hw_status.values()),
            "corrected_count": hw_status.get("corrected", 0),
        }

        # 考试：最近成绩 = 已批改的考试里考试时间最晚的那场
        latest = db.scalar(
            select(ExamSubmission.score)
            .join(Exam, Exam.id == ExamSubmission.exam_id)
            .where(
                Exam.cohort_id == cohort.id,
                ExamSubmission.user_id == me.user_id,
                ExamSubmission.submit_status == "corrected",
            )
            .order_by(Exam.exam_at.desc())
            .limit(1)
        )
        exam = {
            "total_exams": db.scalar(
                select(func.count()).select_from(Exam).where(Exam.cohort_id == cohort.id)
            ),
            "submitted_count": db.scalar(
                select(func.count())
                .select_from(ExamSubmission)
                .join(Exam, Exam.id == ExamSubmission.exam_id)
                .where(Exam.cohort_id == cohort.id, ExamSubmission.user_id == me.user_id)
            ),
            "latest_score": float(latest) if latest is not None else None,
        }

    return ok(
        f"{course.name} · {cohort.name} 的学习进度",
        {
            "cohort_id": cohort.id,
            "cohort_name": cohort.name,
            "course_name": course.name,
            "attendance": attendance,
            "video": video,
            "homework": homework,
            "exam": exam,
        },
    )


# ═════════════════ 作业、考试、视频 ═════════════════


@router.get("/homeworks")
def list_homeworks(
    db: DbSession,
    me: Me,
    cohort_id: Annotated[str | None, Query(description="只看某个班次，可选")] = None,
):
    """我的作业：每份作业的提交、批改状态和分数（SPEC-02 §1.3）。

    不传 ``cohort_id`` 返回我所有有效报名班次的作业；传了就只返回该班次（须是我报名过的）。
    ``submit_status``：``not_submitted``（没有提交记录）/ ``submitted`` / ``corrected``，分数只有已批改才有。
    按截止时间升序。
    """
    cohort_ids, error = _scope_cohort_ids(db, me.user_id, cohort_id)
    if error:
        return error
    submissions = {
        s.homework_id: s
        for s in db.scalars(select(HomeworkSubmission).where(HomeworkSubmission.user_id == me.user_id))
    }
    homeworks = db.scalars(
        select(Homework)
        .where(Homework.cohort_id.in_(cohort_ids))
        .order_by(Homework.due_at, Homework.id)
    ).all()
    data = []
    for hw in homeworks:
        sub = submissions.get(hw.id)
        status = sub.submit_status if sub else "not_submitted"
        data.append(
            {
                "id": hw.id,
                "cohort_id": hw.cohort_id,
                "title": hw.title,
                "due_at": iso(hw.due_at),
                "submit_status": status,
                "submit_status_label": SUBMIT_STATUS_LABELS[status],
                "score": float(sub.score) if sub and sub.score is not None else None,
            }
        )
    return ok(f"共 {len(data)} 份作业", data)


@router.get("/exams")
def list_exams(
    db: DbSession,
    me: Me,
    cohort_id: Annotated[str | None, Query(description="只看某个班次，可选")] = None,
):
    """我的考试：每场考试的提交状态和成绩（SPEC-02 §1.3）。规则同作业，按考试时间升序。"""
    cohort_ids, error = _scope_cohort_ids(db, me.user_id, cohort_id)
    if error:
        return error
    submissions = {
        s.exam_id: s
        for s in db.scalars(select(ExamSubmission).where(ExamSubmission.user_id == me.user_id))
    }
    exams = db.scalars(
        select(Exam).where(Exam.cohort_id.in_(cohort_ids)).order_by(Exam.exam_at, Exam.id)
    ).all()
    data = []
    for ex in exams:
        sub = submissions.get(ex.id)
        status = sub.submit_status if sub else "not_submitted"
        data.append(
            {
                "id": ex.id,
                "cohort_id": ex.cohort_id,
                "title": ex.title,
                "exam_at": iso(ex.exam_at),
                "submit_status": status,
                "submit_status_label": SUBMIT_STATUS_LABELS[status],
                "score": float(sub.score) if sub and sub.score is not None else None,
            }
        )
    return ok(f"共 {len(data)} 场考试", data)


@router.get("/video-history")
def list_video_history(
    db: DbSession,
    me: Me,
    cohort_id: Annotated[str | None, Query(description="只看某个班次，可选")] = None,
):
    """视频观看记录：按最近观看倒序，最多 50 条（SPEC-02 §1.3）。

    从未点开过的视频（进度 0、没有观看时间）排在最后。
    """
    cohort_ids, error = _scope_cohort_ids(db, me.user_id, cohort_id)
    if error:
        return error
    rows = db.execute(
        select(VideoProgress, Enrollment.cohort_id)
        .join(Enrollment, Enrollment.id == VideoProgress.enrollment_id)
        .where(Enrollment.user_id == me.user_id, Enrollment.cohort_id.in_(cohort_ids))
        .order_by(VideoProgress.last_watched_at.desc().nulls_last(), VideoProgress.id)
        .limit(VIDEO_HISTORY_LIMIT)
    ).all()
    data = [
        {
            "cohort_id": cid,
            "video_title": v.video_title,
            "progress_percent": v.progress_percent,
            "completed": v.completed,
            "last_watched_at": iso(v.last_watched_at),
        }
        for v, cid in rows
    ]
    return ok(f"共 {len(data)} 条观看记录", data)
