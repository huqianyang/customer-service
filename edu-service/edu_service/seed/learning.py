"""种子数据②-a：课次与学习记录（出勤、视频进度、作业、考试）。

在整体架构里的位置：
    business.py 先为学员建好订单和报名，再调用本模块，给"有报名的班次"展开课次，
    并为每个报名生成学习过程数据。"我的学习"各接口（M1.7）读的就是这些数据。

对应 SPEC：SPEC-03 §1.4 步骤 5 与步骤 8、SPEC-04 §8（学习进度口径）。

════ 规则摘要 ════

课次（步骤 5）：只为"有报名的班次"展开（控制数据量）。课次数 = min(各模块课时合计, 20)，
    每周 2 次，节奏函数 ``session_offset_days`` 与班次日期生成共用，所以课次一定落在班次起止日期内。

学习记录（步骤 8）：全部以"现在"为界——**开始时间早于现在的课次才有出勤、观看、提交记录**，
    未来的课次出勤是 pending（待上课）。这与 SPEC-04 §5/§8 的口径一致："已上" = 开始时间早于现在。
    各类数据的生成规则：
      出勤   直播/线下班次每个课次一条：已上的随机（出勤为主），未上的 pending；录播班次没有出勤。
      视频   直播班次：已上课次的回放；录播班次：全部课次的视频；线下班次没有视频。
             看完（completed）的条件是进度 ≥ 90%（SPEC-03 video_progress.completed）。
      作业   直播/线下班次每 3 节课布置一次（第 3、6、9…节），截止 = 该节课后 7 天；录播班次不布置。
      考试   直播/线下班次在第 7、14、20 节课后进行；录播班次没有。
      提交   截止/考试时间已过的才可能有提交，且批改要等提交后一段时间；没有记录 = 未提交。
    已退费的报名没有学习记录（退费前尚未开课，也不会再产生）。

随机性：每个报名一个独立的随机数发生器，种子 = "全局种子 + 报名 ID"，同样的输入永远得到同样的数据。

场景覆盖（``LearningOverrides``）：SPEC 场景表要求某些数字是确定的（如 COHORT_0003 出勤 7、缺勤 1，
    录播 13/20 视频看完），这些通过参数传入，其余仍随机。
"""

import random
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from edu_service.models import (
    Attendance,
    Cohort,
    CohortSession,
    CourseModule,
    Enrollment,
    Exam,
    ExamSubmission,
    Homework,
    HomeworkSubmission,
    VideoProgress,
)
from edu_service.seed.cohorts import LIVE, OFFLINE, RECORDED, session_count, session_offset_days

# 平台用北京时间（SPEC-02 §0.4 示例带 +08:00），种子里所有"几点几分"都按这个时区写，
# 入库后 PostgreSQL 的 timestamptz 会统一换算成 UTC 存储，不影响比较。
CST = timezone(timedelta(hours=8))

# 各授课方式的上课时刻（时, 分）和每节时长（分钟）
SESSION_TIME = {LIVE: (19, 30), OFFLINE: (9, 0), RECORDED: (21, 0)}
SESSION_MINUTES = {LIVE: 90, OFFLINE: 180, RECORDED: 45}

# 哪几节课后布置作业 / 安排考试（下标从 0 开始，即第 3、6、9、12、15、18 节；第 7、14、20 节）
HOMEWORK_EVERY = 3  # 每 3 节课一次作业，从第 3 节开始
EXAM_AFTER = (6, 13)  # 两次阶段测验在第 7、14 节；最后一次"结业考试"固定在最后一节


def at(d: date, hour: int, minute: int = 0) -> datetime:
    """某天的某个时刻（北京时间）。种子数据里写时间戳的统一入口。"""
    return datetime.combine(d, time(hour, minute), tzinfo=CST)


def now_of(today: date) -> datetime:
    """把"今天"换成"现在"：取当天中午 12:00（北京时间）。

    为什么取中午而不是真实时刻：班次日期生成时保证了"今天"落在两节课之间且距离前后至少一天
    （见 cohorts.start_date_for），中午这个固定时刻离任何一节课（19:30 / 09:00 / 21:00）都足够远，
    不管种子是几点导入的，"已上几节"都一样，测试才可重复。
    """
    return at(today, 12, 0)


def cohort_no(cohort: Cohort) -> int:
    """班次编号里的数字部分：COHORT_0003 → 3，用来拼课次、作业、考试的 ID。"""
    return int(cohort.id.split("_")[1])


def session_start_at(cohort: Cohort, i: int) -> datetime:
    """班次第 i 节课（从 0 开始）的开始时间。"""
    hour, minute = SESSION_TIME[cohort.delivery_mode]
    return at(cohort.start_date + timedelta(days=session_offset_days(i)), hour, minute)


def sessions_done_before(sessions: list[CohortSession], moment: datetime) -> int:
    """在 moment 这一刻已经上过的课次数 = 开始时间早于 moment 的课次数（SPEC-04 §5，不论是否出勤）。"""
    return sum(1 for s in sessions if s.start_at < moment)


def expand_sessions(db: Session, cohort: Cohort) -> list[CohortSession]:
    """为一个班次展开课次（SPEC-03 §1.4 步骤 5），返回按序号排好的课次列表。

    每一节课属于课程的某个模块：按模块阶段顺序依次分配，模块 1 的课时用完再轮到模块 2……，
    课次数不足课时合计时（合计 28、只取 20）后面的课时就不展开。
    课次标题形如"某模块 第 3 讲"。
    """
    modules = db.scalars(
        select(CourseModule)
        .where(CourseModule.course_id == cohort.course_id)
        .order_by(CourseModule.stage_no)
    ).all()
    n = session_count(sum(m.lesson_count for m in modules))
    lessons = [(m, k) for m in modules for k in range(1, m.lesson_count + 1)][:n]
    sessions = [
        CohortSession(
            id=f"SESS_{cohort_no(cohort):04d}_{seq:02d}",
            cohort_id=cohort.id,
            module_code=module.module_code,
            seq_no=seq,
            title=f"{module.module_name} 第{k}讲",
            start_at=session_start_at(cohort, seq - 1),
            duration_minutes=SESSION_MINUTES[cohort.delivery_mode],
            # 直播有回放、录播本身就是视频；线下面授没有视频
            has_video=cohort.delivery_mode in (LIVE, RECORDED),
        )
        for seq, (module, k) in enumerate(lessons, start=1)
    ]
    db.add_all(sessions)
    db.flush()  # 作业、考试、出勤、视频都要引用课次 ID
    return sessions


@dataclass
class LearningOverrides:
    """场景数据的"硬性数字"：传了就按它生成，没传就随机。

    属性:
        absent_sessions: 已上课次里恰好有几节缺勤，其余全部出勤（用于"出勤 7、缺勤 1"）。
        completed_videos: 录播班次恰好看完几节视频（用于"13/20 = 65%"）。
        exam_scores: {考试序号(从 0): 分数}，这几场考试一定有提交并已批改，且分数固定。
    """

    absent_sessions: int | None = None
    completed_videos: int | None = None
    exam_scores: dict[int, Decimal] = field(default_factory=dict)


def _random_between(rng: random.Random, start: datetime, end: datetime) -> datetime:
    """在 [start, end] 之间随机取一个时刻（精确到秒）。要求 start ≤ end。"""
    seconds = int((end - start).total_seconds())
    return start + timedelta(seconds=rng.randint(0, max(seconds, 0)))


def _score(rng: random.Random) -> Decimal:
    """随机分数 60.0 ~ 100.0，保留 1 位小数（SPEC-03：score numeric(5,1)）。"""
    return Decimal(rng.randint(600, 1000)) / 10


def seed_learning_records(
    db: Session,
    enrollment: Enrollment,
    cohort: Cohort,
    sessions: list[CohortSession],
    seed_random: int,
    now: datetime,
    overrides: LearningOverrides | None = None,
) -> None:
    """为一个报名生成全部学习过程数据（出勤、视频、作业与考试及提交）。

    参数:
        db: 数据库会话。
        enrollment: 学员的报名（决定数据属于谁；已退费的报名不应调用本函数）。
        cohort: 报名的班次。
        sessions: 该班次已展开的课次（``expand_sessions`` 的返回值）。
        seed_random: 全局随机种子。
        now: "现在"，以此区分已上 / 未上、已截止 / 未截止。
        overrides: 场景要求的硬性数字，见 ``LearningOverrides``。
    """
    overrides = overrides or LearningOverrides()
    # 每个报名独立的随机数：互不影响、可重复
    rng = random.Random(f"{seed_random}-learning-{enrollment.id}")
    mode = cohort.delivery_mode
    past = [s for s in sessions if s.start_at < now]

    # ── 出勤：只有直播 / 线下班次有 ──
    if mode != RECORDED:
        absent_ids: set[str] = set()
        if overrides.absent_sessions is not None:
            absent_ids = {s.id for s in rng.sample(past, overrides.absent_sessions)}
        for s in sessions:
            if s.start_at >= now:
                status = "pending"  # 还没上，待上课
            elif overrides.absent_sessions is not None:
                status = "absent" if s.id in absent_ids else "present"
            else:
                # 出勤为主，偶有迟到 / 请假 / 缺勤
                status = rng.choices(
                    ["present", "late", "leave", "absent"], weights=[85, 5, 5, 5]
                )[0]
            db.add(Attendance(enrollment_id=enrollment.id, session_id=s.id, attendance_status=status))

    # ── 视频：直播看回放（只有已上的课才有回放）；录播所有课次都是视频 ──
    if mode != OFFLINE:
        # 有视频的课次：录播全部（它们的"开始时间"都早于现在）、直播只有已上的
        videos = [s for s in sessions if s.has_video and s.start_at < now]
        if overrides.completed_videos is not None:
            done_ids = {s.id for s in rng.sample(videos, overrides.completed_videos)}
        else:
            done_ids = {s.id for s in videos if rng.random() < 0.65}
        for s in videos:
            # 观看窗口：不早于课次开始，也不早于报名（报名之前不可能看）
            window_start = max(s.start_at, enrollment.enroll_at)
            if s.id in done_ids:
                percent = rng.randint(90, 100)
            else:
                # 没看完：约四分之一完全没点开（进度 0，也没有"最近观看"时间）
                percent = 0 if rng.random() < 0.25 else rng.randint(5, 85)
            db.add(
                VideoProgress(
                    enrollment_id=enrollment.id,
                    session_id=s.id,
                    video_title=f"{s.title}（回放）" if mode == LIVE else s.title,
                    progress_percent=percent,
                    completed=percent >= 90,  # SPEC-03：观看 ≥ 90% 视为看完，两个字段必须一致
                    last_watched_at=_random_between(rng, window_start, now) if percent else None,
                )
            )

    # ── 作业与考试：录播班次不布置 ──
    if mode == RECORDED:
        return

    homeworks = []
    for n, idx in enumerate(range(HOMEWORK_EVERY - 1, len(sessions), HOMEWORK_EVERY), start=1):
        s = sessions[idx]
        homeworks.append(
            Homework(
                id=f"HW_{cohort_no(cohort):04d}_{n:02d}",
                cohort_id=cohort.id,
                session_id=s.id,
                title=f"第{idx + 1}讲课后作业",
                due_at=s.start_at + timedelta(days=7),
            )
        )
    exam_indexes = sorted({i for i in (*EXAM_AFTER, len(sessions) - 1) if i < len(sessions)})
    exams = []
    for n, idx in enumerate(exam_indexes, start=1):
        s = sessions[idx]
        last = idx == len(sessions) - 1
        exams.append(
            Exam(
                id=f"EX_{cohort_no(cohort):04d}_{n:02d}",
                cohort_id=cohort.id,
                session_id=s.id,
                title="结业考试" if last else f"阶段测验 {n}",
                exam_at=s.start_at + timedelta(hours=2),  # 课后两小时开考
            )
        )
    db.add_all([*homeworks, *exams])
    db.flush()  # 提交记录要引用作业 / 考试 ID

    start_of = {s.id: s.start_at for s in sessions}
    for hw in homeworks:
        held = start_of[hw.session_id] < now  # 这节课已经上过，作业才布置得出来
        if not held:
            continue
        window_start = max(start_of[hw.session_id], enrollment.enroll_at)
        if hw.due_at < now:
            submits = rng.random() < 0.85  # 已截止：大多数人交了，少数没交
            upper = hw.due_at
        else:
            submits = rng.random() < 0.30  # 未截止：少数人提前交
            upper = now
        if not submits or window_start >= upper:
            continue
        submitted_at = _random_between(rng, window_start, upper)
        # 提交满 3 天才批改完；还没批改的只有"已提交"，没有分数
        corrected = submitted_at + timedelta(days=3) <= now
        db.add(
            HomeworkSubmission(
                homework_id=hw.id,
                user_id=enrollment.user_id,
                submit_status="corrected" if corrected else "submitted",
                score=_score(rng) if corrected else None,
                submitted_at=submitted_at,
            )
        )
    for i, ex in enumerate(exams):
        if ex.exam_at >= now:
            continue  # 还没考
        forced = overrides.exam_scores.get(i)
        if forced is None and rng.random() >= 0.92:
            continue  # 少数人缺考
        submitted_at = min(ex.exam_at + timedelta(minutes=45), now)
        corrected = forced is not None or ex.exam_at + timedelta(days=1) <= now
        db.add(
            ExamSubmission(
                exam_id=ex.id,
                user_id=enrollment.user_id,
                submit_status="corrected" if corrected else "submitted",
                score=(forced if forced is not None else _score(rng)) if corrected else None,
                submitted_at=submitted_at,
            )
        )
    db.flush()
