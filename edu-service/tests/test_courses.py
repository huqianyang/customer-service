"""M1.6 课程接口测试：SPEC-02 §1.2，SPEC-06 A-E-05，以及搜索规则、权限、班次状态的边界情况。

数据来自测试库里的完整种子（conftest.py）；"现在"被固定为 2026-11-28 中午，
所以班次状态（未开班 / 进行中 / 已结课）的期望值是确定的。
"""

from datetime import date

import pytest
from sqlalchemy import select

from edu_service.common.cohorts import FINISHED, LIVE, ONGOING, RECORDED, UPCOMING, cohort_status
from edu_service.models import Course, CourseCategory

URL = "/api/v1/courses"


def login(client, user_id="user_001", role="user") -> dict:
    token = client.post(
        "/api/v1/auth/demo-token", json={"user_id": user_id, "role": role}
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def h(client):
    """学员 user_001 的登录头。"""
    return login(client)


def search(client, h, **params):
    """调搜索接口，返回解析后的响应体。"""
    return client.get(URL, params=params, headers=h).json()


def searchable_text(db, course_dict) -> str:
    """一门课所有"可被搜索命中"的文字拼在一起：课程名、产品线、三级分类名、简介。"""
    c = course_dict
    return " ".join([c["name"], c["product_name"], *c["category"].values(), c["description"]]).lower()


# ═════════════════ 搜索课程 ═════════════════


def test_a_e_05_search_programming(client, h, db):
    """A-E-05：GET /courses?query=编程。期望：success；结果每一门都和"编程"相关
    （课程名 / 产品线 / 分类名 / 简介里含"编程"）；至多 20 条；课程名含"编程"的排在最前面。"""
    body = search(client, h, query="编程")
    assert body["success"] is True and body["code"] == "OK"
    data = body["data"]
    assert 1 <= len(data) <= 20
    assert all("编程" in searchable_text(db, c) for c in data)
    # 排序：课程名含"编程"的 7 门课（COURSE_0001~0005、0089、0218）一定排在不含的前面
    names_with = [i for i, c in enumerate(data) if "编程" in c["name"]]
    assert names_with == list(range(len(names_with)))
    assert len(names_with) == 7


def test_empty_query_returns_first_20_by_id(client, h):
    """没有关键词：返回前 20 门课，按课程编号排序；提示语说明被截断。"""
    body = search(client, h)
    assert [c["id"] for c in body["data"]] == [f"COURSE_{i:04d}" for i in range(1, 21)]
    assert "前 20 门" in body["message"]


def test_few_results_message_has_count(client, h):
    """结果少于 20 条时，提示语里写明数量，AI 可直接转述。"""
    body = search(client, h, query="通用编程入门")
    assert [c["id"] for c in body["data"]] == ["COURSE_0001"]
    assert body["message"] == "找到 1 门课程"


def test_no_result_is_success_with_empty_list(client, h):
    """没有匹配：success=true、data=[]（不是错误），提示"没有找到"。"""
    body = search(client, h, query="不存在的课程名xyz")
    assert body["success"] is True and body["data"] == []
    assert "没有找到" in body["message"]


def test_multiple_keywords_are_anded(client, h, db):
    """空格分隔的多个关键词必须"都"命中（并且关系）。

    "编程 入门"：结果里每门课都同时含"编程"和"入门"，且包含 COURSE_0001（通用编程入门班）。
    """
    data = search(client, h, query="编程 入门")["data"]
    assert "COURSE_0001" in [c["id"] for c in data]
    for c in data:
        text = searchable_text(db, c)
        assert "编程" in text and "入门" in text


def test_search_matches_category_name_and_product_name(client, h):
    """能按分类名、产品线名搜到：
    "通用程序设计"是 COURSE_0001 的三级分类名；"计算机科学能力线"是它的产品线名；两者课程名里都没有。"""
    by_category = search(client, h, query="通用程序设计")["data"]
    assert "COURSE_0001" in [c["id"] for c in by_category]
    by_product = search(client, h, query="计算机科学能力线")["data"]
    assert "COURSE_0001" in [c["id"] for c in by_product]


def test_search_is_case_insensitive(client, h):
    """不区分大小写：搜 "javascript" 能命中 "JavaScript核心实战班"。"""
    ids = [c["id"] for c in search(client, h, query="javascript")["data"]]
    assert "COURSE_0011" in ids


def test_like_wildcards_are_matched_literally(client, h):
    """"%" 和 "_" 按字面匹配，不当作通配符：搜 "%" 或 "_" 不会返回全部课程（课程文字里没有这两个符号）。"""
    assert search(client, h, query="%")["data"] == []
    assert search(client, h, query="_")["data"] == []


def test_filter_by_category(client, h, db):
    """按一级分类筛选：每门课的一级分类中文名都是"计算机"；换一个不存在的编码得到空列表。"""
    data = search(client, h, category="computer_science")["data"]
    assert data and all(c["category"]["l1"] == "计算机" for c in data)
    unknown = search(client, h, category="no_such_category")
    assert unknown["success"] is True and unknown["data"] == []


def test_filter_by_delivery_mode(client, h):
    """按授课方式筛选：结果课程的授课方式列表都包含它。线下面授的课只有 70 门，结果都含线下。"""
    data = search(client, h, delivery_mode="offline_face_to_face")["data"]
    assert data
    assert all("offline_face_to_face" in c["delivery_modes"] for c in data)
    assert all("线下" in c["delivery_mode_labels"] for c in data)


def test_filters_combine_with_query(client, h):
    """关键词 + 分类 + 授课方式可以叠加。"""
    data = search(client, h, query="编程", category="computer_science", delivery_mode="online_recorded")["data"]
    assert data
    for c in data:
        assert c["category"]["l1"] == "计算机" and "online_recorded" in c["delivery_modes"]


def test_invalid_delivery_mode_is_validation_error(client, h):
    """授课方式取值不合法：返回 200 + VALIDATION_ERROR（SPEC-02 §4，业务接口统一返回体）。"""
    r = client.get(URL, params={"delivery_mode": "zoom"}, headers=h)
    assert r.status_code == 200
    assert (r.json()["success"], r.json()["code"]) == (False, "VALIDATION_ERROR")
    assert "delivery_mode" in r.json()["message"]


def test_query_longer_than_100_is_validation_error(client, h):
    """关键词最长 100 字：100 字可以，101 字被拦截。"""
    assert search(client, h, query="编" * 100)["success"] is True
    body = search(client, h, query="编" * 101)
    assert (body["success"], body["code"]) == (False, "VALIDATION_ERROR")


# ═════════════════ 字段形状 ═════════════════


def test_course_payload_shape_and_values(client, h, db):
    """COURSE_0001 的返回字段与 SPEC-02 §1.2 示例一致：键齐全、价格是数字、评分与库里一致、分类是中文名。"""
    c = search(client, h, query="通用编程入门")["data"][0]
    assert set(c) == {
        "id", "series_code", "name", "product_name", "category", "delivery_modes",
        "delivery_mode_labels", "sale_price", "original_price", "avg_score", "description", "status",
    }  # fmt: skip
    assert c["id"] == "COURSE_0001" and c["name"] == "通用编程入门班"
    assert c["series_code"] == "general_purpose_programming_foundation"
    assert c["product_name"] == "计算机科学能力线"
    assert c["category"] == {"l1": "计算机", "l2": "编程语言", "l3": "通用程序设计"}
    assert c["delivery_modes"] == ["online_live", "online_recorded"]
    assert c["delivery_mode_labels"] == ["直播", "录播"]
    assert (c["sale_price"], c["original_price"]) == (2280.0, 3280.0)
    assert isinstance(c["sale_price"], float)
    assert c["avg_score"] == float(db.get(Course, "COURSE_0001").avg_score)
    assert 4.2 <= c["avg_score"] <= 4.9
    assert c["status"] == "on_sale" and c["description"]


# ═════════════════ 权限 ═════════════════


def test_requires_login(client):
    """三个接口都需要登录：不带 token → 401。"""
    for path in (URL, f"{URL}/COURSE_0001", f"{URL}/COURSE_0001/cohorts"):
        r = client.get(path)
        assert r.status_code == 401, path
        assert r.json() == {"detail": "Bearer Token 必须提供"}


@pytest.mark.parametrize(("user_id", "role"), [("agent_001", "staff"), ("admin_001", "admin")])
def test_staff_and_admin_can_read(client, user_id, role):
    """客服、管理员也能读课程（SPEC-01 §5.2：读接口任何已登录角色可访问）。"""
    h = login(client, user_id, role)
    assert search(client, h, query="编程")["success"] is True
    assert client.get(f"{URL}/COURSE_0001", headers=h).json()["success"] is True


# ═════════════════ 课程详情 ═════════════════


def test_course_detail_with_modules(client, h):
    """COURSE_0001 详情：课程字段 + 3 个模块，按阶段排序，每个模块含名称、阶段号、课时、学时。"""
    body = client.get(f"{URL}/COURSE_0001", headers=h).json()
    assert body["success"] is True and body["code"] == "OK"
    d = body["data"]
    assert d["name"] == "通用编程入门班" and d["sale_price"] == 2280.0
    assert [m["stage_no"] for m in d["modules"]] == [1, 2, 3]
    assert [m["lesson_count"] for m in d["modules"]] == [8, 10, 10]
    assert set(d["modules"][0]) == {"module_name", "stage_no", "lesson_count", "total_hours"}
    assert all(m["module_name"] in d["description"] for m in d["modules"])  # 简介里写了模块名


def test_course_detail_not_found(client, h):
    """课程不存在：success=false、code=COURSE_NOT_FOUND，HTTP 仍是 200，message 写明编号。"""
    r = client.get(f"{URL}/COURSE_9999", headers=h)
    assert r.status_code == 200
    body = r.json()
    assert (body["success"], body["code"], body["data"]) == (False, "COURSE_NOT_FOUND", None)
    assert "COURSE_9999" in body["message"]
    assert body["retryable"] is False


# ═════════════════ 班次列表 ═════════════════


def test_cohort_list_course_0001(client, h):
    """COURSE_0001 的班次列表：3 个，按开班日期升序（录播半年前开班排第一）；
    直播已结课 / 直播进行中的状态与中文名正确；报名人数是真实值（0003 有 user_001 一人）。"""
    body = client.get(f"{URL}/COURSE_0001/cohorts", headers=h).json()
    assert body["success"] is True
    data = body["data"]
    assert [c["id"] for c in data] == ["COHORT_0001", "COHORT_0002", "COHORT_0003"]  # 日期升序
    assert [c["status"] for c in data] == [ONGOING, FINISHED, ONGOING]
    assert [c["status_label"] for c in data] == ["进行中", "已结课", "进行中"]
    assert [c["delivery_mode_label"] for c in data] == ["录播", "直播", "直播"]
    assert [c["enrolled_count"] for c in data] == [0, 0, 1]
    assert data[2]["name"] == "2026 冬季直播 1 班"
    assert data[2]["course_name"] == "通用编程入门班" and data[2]["course_id"] == "COURSE_0001"
    assert data[2]["capacity"] in (40, 50, 60) and data[2]["head_teacher_name"]
    assert data[2]["campus_name"] is None
    # 日期是 ISO 字符串；录播没有结束日期、不限名额、没有班主任
    assert data[2]["start_date"] == "2026-11-02" and data[2]["end_date"] == "2027-01-07"
    assert (data[0]["end_date"], data[0]["capacity"], data[0]["head_teacher_name"]) == (None, None, None)


def test_cohort_list_shape(client, h):
    """班次字段齐全（SPEC-02 §1.2 示例）。"""
    c = client.get(f"{URL}/COURSE_0001/cohorts", headers=h).json()["data"][0]
    assert set(c) == {
        "id", "course_id", "course_name", "name", "delivery_mode", "delivery_mode_label",
        "start_date", "end_date", "campus_name", "head_teacher_name", "capacity",
        "enrolled_count", "status", "status_label",
    }  # fmt: skip


def test_cohort_list_has_upcoming_and_offline(client, h):
    """COURSE_0006 的班次含未开班（COHORT_0018，已有 1 人报名但退费已通过——仍计入，因为明细还是已支付）；
    线下课程 COURSE_0023 的线下班有校区。"""
    data = client.get(f"{URL}/COURSE_0006/cohorts", headers=h).json()["data"]
    by_id = {c["id"]: c for c in data}
    assert by_id["COHORT_0018"]["status"] == UPCOMING
    assert by_id["COHORT_0018"]["status_label"] == "未开班"
    assert by_id["COHORT_0018"]["enrolled_count"] == 1
    cohorts_0023 = client.get(f"{URL}/COURSE_0023/cohorts", headers=h).json()["data"]
    offline = next(c for c in cohorts_0023 if c["id"] == "COHORT_0066")
    assert offline["campus_name"] and offline["status"] == FINISHED


def test_refunded_enrollment_not_counted(client, h):
    """已退费的报名不占名额：COHORT_0020 只有 ORDER_0003 一个已退费报名，报名人数为 0。"""
    data = client.get(f"{URL}/COURSE_0007/cohorts", headers=h).json()["data"]
    assert {c["id"]: c["enrolled_count"] for c in data}["COHORT_0020"] == 0


def test_cohort_list_course_not_found(client, h):
    body = client.get(f"{URL}/COURSE_9999/cohorts", headers=h).json()
    assert (body["success"], body["code"]) == (False, "COURSE_NOT_FOUND")


def test_every_course_has_cohorts(client, h, db):
    """随机抽查：任意一门课都能返回班次，且 2~3 个（M1.4 验收的接口层确认）。"""
    for cid in ("COURSE_0050", "COURSE_0117", "COURSE_0219"):
        data = client.get(f"{URL}/{cid}/cohorts", headers=h).json()["data"]
        assert 2 <= len(data) <= 3, cid


# ═════════════════ 班次状态的纯函数 ═════════════════


def test_cohort_status_boundaries():
    """班次状态的边界（不涉及数据库）：开班当天算进行中；结课日期当天仍是进行中，次日才是已结课；
    录播（没有结束日期）恒为进行中，即使开班日期在未来也一样。"""
    start, end = date(2026, 12, 1), date(2027, 2, 9)
    assert cohort_status(LIVE, start, end, date(2026, 11, 30)) == UPCOMING
    assert cohort_status(LIVE, start, end, date(2026, 12, 1)) == ONGOING
    assert cohort_status(LIVE, start, end, date(2027, 2, 9)) == ONGOING
    assert cohort_status(LIVE, start, end, date(2027, 2, 10)) == FINISHED
    assert cohort_status(RECORDED, date(2030, 1, 1), None, date(2026, 11, 28)) == ONGOING


def test_all_courses_resolve_category_names(db):
    """数据完整性：每门课的三级分类编码都能在分类表里找到（接口取中文名时不会 KeyError）。"""
    codes = set(db.scalars(select(CourseCategory.code)))
    for c in db.scalars(select(Course)):
        assert {c.category_l1, c.category_l2, c.category_l3} <= codes
