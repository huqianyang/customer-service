"""课程接口：搜索课程、课程详情、课程班次列表。

在整体架构里的位置：
    学员端的课程列表页、课程详情页直接调用；ai-service 的工具 ``search_courses`` / ``get_course`` /
    ``list_course_cohorts`` 也调用这三个接口，让 AI 能回答"有什么课""这门课讲什么""什么时候开班"。

对应 SPEC：SPEC-02 §1.2；权限见 SPEC-01 §5.2（任何已登录角色可读）。
返回体：统一返回体（SPEC-02 §0.2）——成功 ``success=true``，课程不存在 ``COURSE_NOT_FOUND``。

价格、评分等字段都由数据库实时读取，**AI 不得编造**（SPEC-05 的约束），所以这里返回的字段
要尽量完整、清楚，让 AI 无需猜测。
"""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from edu_service.common.auth import Principal, require_any_login
from edu_service.common.clock import get_now, today_of
from edu_service.common.cohorts import cohort_status
from edu_service.common.labels import COHORT_STATUS_LABELS, DELIVERY_MODE_LABELS
from edu_service.common.result import fail, money, ok
from edu_service.database import get_db
from edu_service.models import Cohort, Course, CourseCategory, CourseModule, Enrollment

router = APIRouter(prefix="/api/v1/courses", tags=["课程"])

DbSession = Annotated[Session, Depends(get_db)]
# 任何已登录角色都能查课程（学员、客服、管理员）；未登录返回 401，由依赖统一处理
LoggedIn = Annotated[Principal, Depends(require_any_login)]

# 搜索结果上限（SPEC-02 §1.2）。上限也是对 AI 的保护：一次最多给它 20 条，避免上下文被撑爆。
SEARCH_LIMIT = 20

# 计入"已报名人数"的报名状态：学习中和已完成；已退费、已取消的不占名额
COUNTED_ENROLL_STATUSES = ("active", "completed")


def _escape_like(term: str) -> str:
    """转义 LIKE 通配符。

    SQL 的 LIKE 里 ``%`` 表示"任意多个字符"、``_`` 表示"任意一个字符"。用户（或 AI）搜 "100%" 或
    "a_b" 时，这些符号应当按字面意思匹配，否则 ``%`` 会匹配所有课程。做法是在它们前面加转义符 ``\\``，
    并在查询里声明 ``escape="\\"``。转义符自己也要先转义。
    """
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _category_names(db: Session) -> dict[str, str]:
    """全部分类的 {编码: 中文名}。只有 96 行，每次请求整表读一次，比逐门课联表查询简单得多。"""
    return {c.code: c.name for c in db.scalars(select(CourseCategory))}


def course_payload(course: Course, category_names: dict[str, str]) -> dict:
    """把一门课转成接口返回的字典（SPEC-02 §1.2 的 Course 结构）。

    参数:
        course: 课程 ORM 对象。
        category_names: ``_category_names`` 的结果，用来把分类编码换成中文名。
    """
    return {
        "id": course.id,
        "series_code": course.series_code,
        "name": course.name,
        "product_name": course.product_name,
        "category": {
            "l1": category_names[course.category_l1],
            "l2": category_names[course.category_l2],
            "l3": category_names[course.category_l3],
        },
        "delivery_modes": course.delivery_modes,
        "delivery_mode_labels": [DELIVERY_MODE_LABELS[m] for m in course.delivery_modes],
        "sale_price": money(course.sale_price),
        "original_price": money(course.original_price),
        "avg_score": float(course.avg_score),
        "description": course.description,
        "status": course.status,
    }


@router.get("")
def search_courses(
    db: DbSession,
    _: LoggedIn,
    query: Annotated[str, Query(max_length=100, description="关键词，空则返回前 20 门课")] = "",
    category: Annotated[str | None, Query(description="一级分类编码，如 computer_science")] = None,
    delivery_mode: Annotated[
        Literal["online_live", "online_recorded", "offline_face_to_face"] | None,
        Query(description="授课方式"),
    ] = None,
):
    """搜索在售课程（SPEC-02 §1.2）。

    匹配规则：``query`` 按空格拆成多个关键词，**每个关键词**都要在课程名、产品线名、
    三级分类名、简介中的至少一处出现（不区分大小写）；多个关键词之间是"并且"关系，
    这样 AI 传 "编程 入门" 这样的组合也能命中。空关键词则不过滤。
    排序：课程名里就含完整关键词的排前面，其次按课程编号。最多返回 20 条。

    ``category`` 不存在的编码、或没有符合条件的课程时，返回 success=true 和空列表（不是错误）。
    ``delivery_mode`` 取值不合法或 ``query`` 超过 100 字，由参数校验拦截，返回 ``VALIDATION_ERROR``。
    """
    stmt = select(Course).where(Course.status == "on_sale")
    if category:
        stmt = stmt.where(Course.category_l1 == category)
    if delivery_mode:
        # JSONB 的"包含"运算（@>）：delivery_modes 数组里含有这个授课方式
        stmt = stmt.where(Course.delivery_modes.contains([delivery_mode]))

    terms = query.split()
    for term in terms:
        like = f"%{_escape_like(term)}%"
        # 分类名匹配：先找出名字命中的分类编码，课程的一/二/三级分类任一落在其中即算命中
        matched_codes = select(CourseCategory.code).where(CourseCategory.name.ilike(like, escape="\\"))
        stmt = stmt.where(
            or_(
                Course.name.ilike(like, escape="\\"),
                Course.product_name.ilike(like, escape="\\"),
                Course.description.ilike(like, escape="\\"),
                Course.category_l1.in_(matched_codes),
                Course.category_l2.in_(matched_codes),
                Course.category_l3.in_(matched_codes),
            )
        )

    # 排序：课程名含完整关键词的优先（相关度最高），同级按编号。无关键词时就是按编号。
    whole = f"%{_escape_like(query.strip())}%" if terms else None
    if whole:
        stmt = stmt.order_by(case((Course.name.ilike(whole, escape="\\"), 0), else_=1), Course.id)
    else:
        stmt = stmt.order_by(Course.id)

    courses = db.scalars(stmt.limit(SEARCH_LIMIT)).all()
    names = _category_names(db)
    data = [course_payload(c, names) for c in courses]

    if not data:
        return ok("没有找到符合条件的课程", [])
    if len(data) == SEARCH_LIMIT:
        return ok(f"找到的课程较多，仅显示前 {SEARCH_LIMIT} 门，可补充关键词缩小范围", data)
    return ok(f"找到 {len(data)} 门课程", data)


@router.get("/{course_id}")
def get_course(course_id: str, db: DbSession, _: LoggedIn):
    """课程详情：课程信息 + 课程模块（SPEC-02 §1.2）。

    返回: ``Course`` 字段 + ``modules: [{module_name, stage_no, lesson_count, total_hours}]``，
          模块按阶段顺序排列。
    失败: ``COURSE_NOT_FOUND``。
    """
    course = db.get(Course, course_id)
    if course is None:
        return fail("COURSE_NOT_FOUND", f"没有找到课程 {course_id}，请确认课程编号是否正确。")
    modules = db.scalars(
        select(CourseModule).where(CourseModule.course_id == course_id).order_by(CourseModule.stage_no)
    ).all()
    data = course_payload(course, _category_names(db))
    data["modules"] = [
        {
            "module_name": m.module_name,
            "stage_no": m.stage_no,
            "lesson_count": m.lesson_count,
            "total_hours": m.total_hours,
        }
        for m in modules
    ]
    return ok(f"课程 {course.name} 共 {len(modules)} 个模块", data)


@router.get("/{course_id}/cohorts")
def list_course_cohorts(
    course_id: str,
    db: DbSession,
    _: LoggedIn,
    now: Annotated[datetime, Depends(get_now)],
):
    """课程班次列表：开课时间、授课方式、名额、报名人数和状态（SPEC-02 §1.2）。

    返回: ``Cohort[]``，按开班日期升序；包含已结课的班次（前端置灰）。
    每个班次的 ``status`` 由日期和"现在"计算（录播恒为进行中，见 common/cohorts.py）；
    ``enrolled_count`` 是真实的报名人数（学习中 + 已完成，不含已退费/已取消）。
    失败: ``COURSE_NOT_FOUND``。
    """
    course = db.get(Course, course_id)
    if course is None:
        return fail("COURSE_NOT_FOUND", f"没有找到课程 {course_id}，请确认课程编号是否正确。")

    cohorts = db.scalars(
        select(Cohort).where(Cohort.course_id == course_id).order_by(Cohort.start_date, Cohort.id)
    ).all()
    # 一条 SQL 统计这门课所有班次的报名人数，避免每个班次各查一次
    counts = dict(
        db.execute(
            select(Enrollment.cohort_id, func.count())
            .where(
                Enrollment.cohort_id.in_([c.id for c in cohorts]),
                Enrollment.enroll_status.in_(COUNTED_ENROLL_STATUSES),
            )
            .group_by(Enrollment.cohort_id)
        ).all()
    )
    today = today_of(now)
    data = []
    for c in cohorts:
        status = cohort_status(c.delivery_mode, c.start_date, c.end_date, today)
        data.append(
            {
                "id": c.id,
                "course_id": course.id,
                "course_name": course.name,
                "name": c.name,
                "delivery_mode": c.delivery_mode,
                "delivery_mode_label": DELIVERY_MODE_LABELS[c.delivery_mode],
                "start_date": c.start_date.isoformat(),
                "end_date": c.end_date.isoformat() if c.end_date else None,
                "campus_name": c.campus_name,
                "head_teacher_name": c.head_teacher_name,
                "capacity": c.capacity,
                "enrolled_count": counts.get(c.id, 0),
                "status": status,
                "status_label": COHORT_STATUS_LABELS[status],
            }
        )
    return ok(f"课程 {course.name} 共有 {len(data)} 个班次", data)
