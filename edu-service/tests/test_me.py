"""M1.7 我的学习接口测试：SPEC-02 §1.3、SPEC-04 §8；SPEC-06 A-E-03（真实接口）、A-E-06、A-E-07。

数据来自测试库的完整种子，"现在"固定为 2026-11-28 中午（conftest.py 的 get_now 覆盖）。
期望值尽量从数据库里独立算出来再和接口比对，而不是照抄接口代码里的逻辑。
"""

import pytest
from sqlalchemy import func, select

from edu_service.models import (
    Attendance,
    CohortSession,
    Enrollment,
    Exam,
    ExamSubmission,
    Homework,
    HomeworkSubmission,
    VideoProgress,
)
from edu_service.seed.learning import now_of
from tests.conftest import SEED_TODAY

NOW = now_of(SEED_TODAY)

ME_PATHS = [
    "/api/v1/me/profile",
    "/api/v1/me/learning-summary",
    "/api/v1/me/enrollments",
    "/api/v1/me/enrollments/COHORT_0003",
    "/api/v1/me/enrollments/COHORT_0003/progress",
    "/api/v1/me/homeworks",
    "/api/v1/me/exams",
    "/api/v1/me/video-history",
]


def login(client, user_id="user_001", role="user") -> dict:
    token = client.post(
        "/api/v1/auth/demo-token", json={"user_id": user_id, "role": role}
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def h(client):
    """学员 user_001 李明的登录头。"""
    return login(client)


@pytest.fixture()
def h2(client):
    """学员 user_002 王芳的登录头。"""
    return login(client, "user_002")


def get(client, headers, path, **params) -> dict:
    return client.get(f"/api/v1/me{path}", params=params, headers=headers).json()


# ═════════════════ 权限 ═════════════════


@pytest.mark.parametrize("path", ME_PATHS)
def test_a_e_03_no_token_is_401(client, path):
    """A-E-03（真实接口）：无 token 调 /me/* 全部返回 401，提示 Bearer Token 必须提供。"""
    r = client.get(path)
    assert r.status_code == 401
    assert r.json() == {"detail": "Bearer Token 必须提供"}


@pytest.mark.parametrize("path", ME_PATHS)
@pytest.mark.parametrize(("user_id", "role"), [("agent_001", "staff"), ("admin_001", "admin")])
def test_staff_and_admin_are_forbidden(client, path, user_id, role):
    """/me 只给学员本人用：客服、管理员返回 403（理由见 routers/me.py 文件开头）。"""
    r = client.get(path, headers=login(client, user_id, role))
    assert r.status_code == 403
    assert r.json() == {"detail": "当前用户没有接口访问权限"}


# ═════════════════ 档案与概览 ═════════════════


def test_profile(client, h, h2):
    """学员档案：字段与种子一致，各看各的。"""
    d = get(client, h, "/profile")["data"]
    assert d == {
        "user_id": "user_001", "name": "李明", "learner_identity": "职场人",
        "learning_goal": "技能提升", "grade": None, "education_level": "本科",
    }  # fmt: skip
    d2 = get(client, h2, "/profile")["data"]
    assert (d2["user_id"], d2["name"], d2["grade"]) == ("user_002", "王芳", "本科三年级")


def test_learning_summary(client, h, db):
    """学习概览：user_001 共 6 个报名，其中学习中 4（ORDER_0001/0002/0005/0006）、已完成 1（ORDER_0004），
    1 个已退费（不算在两者里）。最近学习时间 = 四类学习行为里最晚的一个，且不晚于"现在"。"""
    body = get(client, h, "/learning-summary")
    assert body["success"] is True
    d = body["data"]
    assert (d["enrollment_count"], d["active_count"], d["completed_count"]) == (6, 4, 1)

    # 独立算最近学习时间：四类行为的最晚时间
    times = [
        db.scalar(select(func.max(VideoProgress.last_watched_at)).join(Enrollment, Enrollment.id == VideoProgress.enrollment_id).where(Enrollment.user_id == "user_001")),
        db.scalar(select(func.max(CohortSession.start_at)).join(Attendance, Attendance.session_id == CohortSession.id).join(Enrollment, Enrollment.id == Attendance.enrollment_id).where(Enrollment.user_id == "user_001", Attendance.attendance_status.in_(["present", "late"]))),
        db.scalar(select(func.max(HomeworkSubmission.submitted_at)).where(HomeworkSubmission.user_id == "user_001")),
        db.scalar(select(func.max(ExamSubmission.submitted_at)).where(ExamSubmission.user_id == "user_001")),
    ]  # fmt: skip
    latest = max(t for t in times if t)
    assert d["last_study_at"] == latest.astimezone(NOW.tzinfo).isoformat()
    assert latest <= NOW
    assert d["last_study_at"].endswith("+08:00")
    assert d["last_study_cohort_name"]


def test_learning_summary_for_user_002(client, h2):
    """user_002 只有 1 个学习中的报名。"""
    d = get(client, h2, "/learning-summary")["data"]
    assert (d["enrollment_count"], d["active_count"], d["completed_count"]) == (1, 1, 0)


# ═════════════════ 报名列表与详情 ═════════════════


def test_a_e_06_enrollments(client, h):
    """A-E-06：GET /me/enrollments（user_001）：≥3 条且含 COHORT_0003。实际 6 条，按报名时间倒序。"""
    body = get(client, h, "/enrollments")
    assert body["success"] is True and body["code"] == "OK"
    data = body["data"]
    assert len(data) == 6
    assert "COHORT_0003" in [e["cohort_id"] for e in data]
    assert {e["cohort_id"] for e in data} == {
        "COHORT_0018", "COHORT_0003", "COHORT_0020", "COHORT_0066", "COHORT_0341", "COHORT_0027",
    }  # fmt: skip
    times = [e["enroll_at"] for e in data]
    assert times == sorted(times, reverse=True)  # 同为 +08:00 的 ISO 字符串，字符串序即时间序


def test_enrollment_item_shape_and_values(client, h):
    """COHORT_0003 这条报名：字段齐全、值与 SPEC-02 §1.3 示例一致（时间带 +08:00）。"""
    e = next(x for x in get(client, h, "/enrollments")["data"] if x["cohort_id"] == "COHORT_0003")
    assert set(e) == {
        "cohort_id", "cohort_name", "course_id", "course_name", "delivery_mode",
        "delivery_mode_label", "enroll_status", "enroll_status_label", "enroll_at",
        "completed_at", "order_id", "order_item_id", "progress_percent",
    }  # fmt: skip
    assert e["cohort_name"] == "2026 冬季直播 1 班"
    assert (e["course_id"], e["course_name"]) == ("COURSE_0001", "通用编程入门班")
    assert (e["delivery_mode"], e["delivery_mode_label"]) == ("online_live", "直播")
    assert (e["enroll_status"], e["enroll_status_label"]) == ("active", "学习中")
    assert e["enroll_at"] == "2026-11-01T10:23:00+08:00"  # 开班前一天 10:21 下单、2 分钟后支付
    assert e["completed_at"] is None
    assert (e["order_id"], e["order_item_id"]) == ("ORDER_0002", "ITEM_0021")


def test_enrollment_statuses_and_progress_percent(client, h):
    """各报名的状态与进度（SPEC-04 §8）：
    直播 = 已上课次 ÷ 总课次（COHORT_0003：8/20 = 40）；录播 = 看完视频数 ÷ 视频总数（13/20 = 65）；
    已结课线下班 100；未开班 0；已退费固定为 0（即使班次已结课）。"""
    by = {e["cohort_id"]: e for e in get(client, h, "/enrollments")["data"]}
    assert by["COHORT_0003"]["progress_percent"] == 40
    assert by["COHORT_0341"]["progress_percent"] == 65
    assert (by["COHORT_0066"]["enroll_status_label"], by["COHORT_0066"]["progress_percent"]) == ("已完成", 100)
    assert by["COHORT_0066"]["completed_at"] is not None
    assert by["COHORT_0018"]["progress_percent"] == 0  # 未开班
    assert (by["COHORT_0020"]["enroll_status_label"], by["COHORT_0020"]["progress_percent"]) == ("已退费", 0)
    assert 20 <= by["COHORT_0027"]["progress_percent"] <= 80  # 进行中，已上 4~16 节


def test_enrollments_are_isolated_between_users(client, h, h2):
    """数据隔离：user_002 只能看到自己的 1 个报名，看不到 user_001 的；反之亦然。"""
    mine = get(client, h2, "/enrollments")["data"]
    assert [e["cohort_id"] for e in mine] == ["COHORT_0051"]
    assert "COHORT_0051" not in {e["cohort_id"] for e in get(client, h, "/enrollments")["data"]}


def test_enrollment_detail(client, h):
    """报名详情：在报名条目基础上多 head_teacher_name、start_date、end_date。"""
    body = get(client, h, "/enrollments/COHORT_0003")
    assert body["success"] is True
    d = body["data"]
    assert d["head_teacher_name"]
    assert (d["start_date"], d["end_date"]) == ("2026-11-02", "2027-01-07")
    assert d["progress_percent"] == 40 and d["order_item_id"] == "ITEM_0021"
    # 录播班次没有结束日期
    rec = get(client, h, "/enrollments/COHORT_0341")["data"]
    assert (rec["end_date"], rec["head_teacher_name"]) == (None, None)


def test_enrollment_detail_not_found_cases(client, h, h2):
    """ENROLLMENT_NOT_FOUND 的三种情形：班次不存在、没报名的班次、别人的班次——错误码相同，不泄露差别。"""
    for headers, cohort in [(h, "COHORT_9999"), (h, "COHORT_0051"), (h2, "COHORT_0003")]:
        body = get(client, headers, f"/enrollments/{cohort}")
        assert (body["success"], body["code"], body["data"]) == (False, "ENROLLMENT_NOT_FOUND", None)
        assert cohort in body["message"]


# ═════════════════ 学习进度 ═════════════════


def test_a_e_07_progress_cohort_0003(client, h, db):
    """A-E-07：COHORT_0003 进度：present_count=7，缺勤 1，待上课 12，共 20 节；
    视频、作业、考试的数字都与数据库一致；阶段测验 1 已批改 86 分 → latest_score=86。"""
    body = get(client, h, "/enrollments/COHORT_0003/progress")
    assert body["success"] is True
    d = body["data"]
    assert d["cohort_id"] == "COHORT_0003" and d["course_name"] == "通用编程入门班"
    assert d["attendance"] == {
        "total_sessions": 20, "present_count": 7, "absent_count": 1,
        "leave_count": 0, "late_count": 0, "pending_count": 12,
    }  # fmt: skip

    # 视频：20 节都有回放，已上 8 节有观看记录
    done = db.scalar(select(func.count()).select_from(VideoProgress).where(VideoProgress.enrollment_id == "ENR_0002", VideoProgress.completed))
    assert d["video"] == {"total_videos": 20, "completed_videos": done, "progress_percent": done * 100 // 20}

    # 作业：共 6 份，已提交 = 有记录的份数，已批改 = 其中 corrected
    subs = db.scalars(select(HomeworkSubmission).join(Homework, Homework.id == HomeworkSubmission.homework_id).where(Homework.cohort_id == "COHORT_0003", HomeworkSubmission.user_id == "user_001")).all()  # fmt: skip
    assert d["homework"] == {
        "total_homeworks": 6,
        "submitted_count": len(subs),
        "corrected_count": sum(s.submit_status == "corrected" for s in subs),
    }
    # 考试：共 3 场，只有第 1 场已开考并已批改，86 分
    assert d["exam"] == {"total_exams": 3, "submitted_count": 1, "latest_score": 86.0}


def test_attendance_counts_late_as_present(client, h, db):
    """出勤口径：present_count = 出席 + 迟到，late_count 是迟到的数量（SPEC-04 §8）。
    用线下班 COHORT_0066（20 节全部已上，出勤随机）核对：各项与数据库逐一相等，且相加等于 20。"""
    a = get(client, h, "/enrollments/COHORT_0066/progress")["data"]["attendance"]
    rows = dict(db.execute(select(Attendance.attendance_status, func.count()).where(Attendance.enrollment_id == "ENR_0004").group_by(Attendance.attendance_status)).all())  # fmt: skip
    assert a["present_count"] == rows.get("present", 0) + rows.get("late", 0)
    assert a["late_count"] == rows.get("late", 0)
    assert a["absent_count"] == rows.get("absent", 0) and a["leave_count"] == rows.get("leave", 0)
    assert a["present_count"] + a["absent_count"] + a["leave_count"] == 20
    assert (a["total_sessions"], a["pending_count"]) == (20, 0)


def test_progress_for_offline_has_no_video(client, h):
    """线下班次没有视频：视频各项为 0；作业与考试仍然有（已结课，全部到期）。"""
    d = get(client, h, "/enrollments/COHORT_0066/progress")["data"]
    assert d["video"] == {"total_videos": 0, "completed_videos": 0, "progress_percent": 0}
    assert d["homework"]["total_homeworks"] == 6 and d["exam"]["total_exams"] == 3


def test_progress_for_recorded(client, h):
    """录播班次（ORDER_0005 的 COHORT_0341）：视频 13/20 = 65%；没有出勤、作业、考试。"""
    d = get(client, h, "/enrollments/COHORT_0341/progress")["data"]
    assert d["video"] == {"total_videos": 20, "completed_videos": 13, "progress_percent": 65}
    assert d["attendance"]["total_sessions"] == 0 and d["attendance"]["present_count"] == 0
    assert d["homework"]["total_homeworks"] == 0
    assert d["exam"] == {"total_exams": 0, "submitted_count": 0, "latest_score": None}


def test_progress_for_upcoming_cohort(client, h):
    """未开班（COHORT_0018）：20 节全部待上课，没有任何学习记录，考试成绩为 null。"""
    d = get(client, h, "/enrollments/COHORT_0018/progress")["data"]
    assert d["attendance"]["pending_count"] == 20 and d["attendance"]["present_count"] == 0
    assert d["video"]["completed_videos"] == 0
    assert d["exam"]["submitted_count"] == 0 and d["exam"]["latest_score"] is None


def test_progress_for_refunded_enrollment_is_all_zero(client, h):
    """已退费的报名（COHORT_0020）：没有学习进度，各项全为 0。"""
    d = get(client, h, "/enrollments/COHORT_0020/progress")["data"]
    assert d["attendance"] == dict.fromkeys(d["attendance"], 0)
    assert d["video"] == {"total_videos": 0, "completed_videos": 0, "progress_percent": 0}
    assert d["homework"]["total_homeworks"] == 0 and d["exam"]["latest_score"] is None


def test_progress_not_found(client, h, h2):
    """没报名 / 别人的班次 → ENROLLMENT_NOT_FOUND。"""
    assert get(client, h, "/enrollments/COHORT_0051/progress")["code"] == "ENROLLMENT_NOT_FOUND"
    assert get(client, h2, "/enrollments/COHORT_0003/progress")["code"] == "ENROLLMENT_NOT_FOUND"


# ═════════════════ 作业 ═════════════════


def test_homeworks_of_cohort_0003(client, h):
    """COHORT_0003 的作业：6 份，按截止时间升序；已截止的大多已提交；第 9 节之后的作业还没布置，
    状态都是未提交；已批改的有分数，仅已提交的没有分数。"""
    body = get(client, h, "/homeworks", cohort_id="COHORT_0003")
    data = body["data"]
    assert [x["id"] for x in data] == [f"HW_0003_{n:02d}" for n in range(1, 7)]
    assert [x["due_at"] for x in data] == sorted(x["due_at"] for x in data)
    assert set(data[0]) == {"id", "cohort_id", "title", "due_at", "submit_status", "submit_status_label", "score"}
    for x in data:
        assert x["cohort_id"] == "COHORT_0003"
        assert (x["score"] is not None) == (x["submit_status"] == "corrected")
        assert x["submit_status_label"] == {"not_submitted": "未提交", "submitted": "已提交", "corrected": "已批改"}[x["submit_status"]]
    assert {x["submit_status"] for x in data[2:]} == {"not_submitted"}  # 第 9、12、15、18 节课后的作业


def test_homeworks_without_filter_and_scope(client, h, h2):
    """不传 cohort_id：返回我所有有效报名班次的作业。user_001：4 个直播/线下班次 × 6 = 24 份
    （录播、已退费的班次没有作业）；user_002 只有自己 COHORT_0051 的 6 份。"""
    mine = get(client, h, "/homeworks")["data"]
    assert len(mine) == 24 and {x["cohort_id"] for x in mine} == {
        "COHORT_0018", "COHORT_0003", "COHORT_0066", "COHORT_0027",
    }  # fmt: skip
    theirs = get(client, h2, "/homeworks")["data"]
    assert len(theirs) == 6 and {x["cohort_id"] for x in theirs} == {"COHORT_0051"}


def test_homeworks_filter_edge_cases(client, h):
    """cohort_id 的边界：已退费 / 录播班次 → 空列表（成功）；没报名的班次 → ENROLLMENT_NOT_FOUND。"""
    assert get(client, h, "/homeworks", cohort_id="COHORT_0020")["data"] == []
    assert get(client, h, "/homeworks", cohort_id="COHORT_0341")["data"] == []
    body = get(client, h, "/homeworks", cohort_id="COHORT_0051")
    assert (body["success"], body["code"]) == (False, "ENROLLMENT_NOT_FOUND")


# ═════════════════ 考试 ═════════════════


def test_exams_of_cohort_0003(client, h):
    """COHORT_0003 的考试：3 场；第 1 场已批改 86.0，另两场还没到，未提交、没有分数。"""
    data = get(client, h, "/exams", cohort_id="COHORT_0003")["data"]
    assert [x["id"] for x in data] == ["EX_0003_01", "EX_0003_02", "EX_0003_03"]
    assert set(data[0]) == {"id", "cohort_id", "title", "exam_at", "submit_status", "submit_status_label", "score"}
    assert (data[0]["submit_status"], data[0]["score"]) == ("corrected", 86.0)
    assert [(x["submit_status"], x["score"]) for x in data[1:]] == [("not_submitted", None)] * 2
    assert [x["title"] for x in data] == ["阶段测验 1", "阶段测验 2", "结业考试"]


def test_exams_scope_and_not_found(client, h, h2):
    """考试列表同样只看自己的；没报名的班次 → ENROLLMENT_NOT_FOUND。"""
    mine = get(client, h, "/exams")["data"]
    assert len(mine) == 12 and all(x["cohort_id"] != "COHORT_0051" for x in mine)
    assert {x["cohort_id"] for x in get(client, h2, "/exams")["data"]} == {"COHORT_0051"}
    assert get(client, h2, "/exams", cohort_id="COHORT_0003")["code"] == "ENROLLMENT_NOT_FOUND"


# ═════════════════ 视频记录 ═════════════════


def test_video_history_of_cohort_0003(client, h, db):
    """COHORT_0003 的视频记录：只有已上的 8 节有回放记录；按最近观看倒序（没点开过的排最后）；
    字段齐全，标题带"（回放）"；进度与 completed 一致（≥90 才算看完）。"""
    data = get(client, h, "/video-history", cohort_id="COHORT_0003")["data"]
    assert len(data) == 8
    assert set(data[0]) == {"cohort_id", "video_title", "progress_percent", "completed", "last_watched_at"}
    assert all(x["video_title"].endswith("（回放）") for x in data)
    assert all(x["completed"] == (x["progress_percent"] >= 90) for x in data)
    watched = [x["last_watched_at"] for x in data if x["last_watched_at"]]
    assert watched == sorted(watched, reverse=True)
    # 没点开过的（进度 0、无观看时间）全部排在有观看时间的后面
    flags = [x["last_watched_at"] is None for x in data]
    assert flags == sorted(flags)


def test_video_history_without_filter(client, h, db):
    """不传 cohort_id：返回我所有有效班次的视频记录，数量与数据库一致、不超过 50，
    且不含别人（user_002）的记录。"""
    data = get(client, h, "/video-history")["data"]
    expected = db.scalar(
        select(func.count()).select_from(VideoProgress).join(Enrollment, Enrollment.id == VideoProgress.enrollment_id).where(Enrollment.user_id == "user_001")
    )  # fmt: skip
    assert len(data) == min(expected, 50) and len(data) <= 50
    assert "COHORT_0051" not in {x["cohort_id"] for x in data}


def test_video_history_edge_cases(client, h):
    """线下班次没有视频 → 空列表；没报名的班次 → ENROLLMENT_NOT_FOUND。"""
    assert get(client, h, "/video-history", cohort_id="COHORT_0066")["data"] == []
    assert get(client, h, "/video-history", cohort_id="COHORT_0051")["code"] == "ENROLLMENT_NOT_FOUND"


def test_exam_counts_match_database(db):
    """数据一致性补充：user_001 名下考试（不含已退费班次）共 12 场，这是上面列表用例的期望依据。"""
    cohorts = {"COHORT_0018", "COHORT_0003", "COHORT_0066", "COHORT_0027"}
    assert db.scalar(select(func.count()).select_from(Exam).where(Exam.cohort_id.in_(cohorts))) == 12
