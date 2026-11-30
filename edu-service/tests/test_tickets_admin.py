"""M1.10 工单与管理接口测试：SPEC-02 §1.6、§1.8；SPEC-06 A-E-17、A-E-19。

工单列表是只读接口，用普通 ``client``；新建工单会写数据，用 ``write_client``（共用 db 夹具的事务，测完回滚）。
"""

import pytest
from sqlalchemy import func, select

from edu_service.models import IdempotencyRecord, ServiceTicket
from edu_service.routers import tickets

URL = "/api/v1/service-tickets"
SUMMARY = "/api/v1/admin/summary"
NEW = {"ticket_type": "complaint", "title": "直播卡顿", "content": "昨晚直播画面一直卡顿，几乎看不清。"}


def login(client, user_id="user_001", role="user") -> dict:
    token = client.post(
        "/api/v1/auth/demo-token", json={"user_id": user_id, "role": role}
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def h(client):
    return login(client)


@pytest.fixture()
def wh(write_client):
    return login(write_client)


def count(db) -> int:
    return db.scalar(select(func.count()).select_from(ServiceTicket))


# ═════════════════ 权限 ═════════════════


@pytest.mark.parametrize(("method", "kwargs"), [("get", {}), ("post", {"json": NEW})])
def test_ticket_endpoints_require_user_role(client, method, kwargs):
    """工单列表、新建：无 token → 401；客服、管理员 → 403（学员侧接口，只处理本人工单）。"""
    call = getattr(client, method)
    assert call(URL, **kwargs).status_code == 401
    for user_id, role in (("agent_001", "staff"), ("admin_001", "admin")):
        assert call(URL, headers=login(client, user_id, role), **kwargs).status_code == 403


# ═════════════════ 工单列表 ═════════════════


def test_ticket_list(client, h):
    """user_001 有 5 张工单（TK_0001/0002/0003/0006 退费工单 + TK_0008 投诉），按创建时间倒序；
    状态中文名正确，覆盖 待处理 / 处理中 / 已关闭 三种状态。"""
    body = client.get(URL, headers=h).json()
    assert body["success"] is True and body["message"] == "共 5 张工单"
    data = body["data"]
    assert {t["id"]: t["ticket_status_label"] for t in data} == {
        "TK_0001": "处理中", "TK_0002": "已关闭", "TK_0003": "已关闭", "TK_0006": "待处理", "TK_0008": "待处理",
    }  # fmt: skip
    created = [t["created_at"] for t in data]
    assert created == sorted(created, reverse=True)


def test_ticket_shape_and_refund_ticket_fields(client, h):
    """工单字段与 SPEC-02 §1.6 示例一致；TK_0006 是退费自动生成的：高优先级、关联明细与退费单。"""
    data = client.get(URL, headers=h).json()["data"]
    t = next(x for x in data if x["id"] == "TK_0006")
    assert set(t) == {
        "id", "ticket_type", "ticket_type_label", "priority", "priority_label", "title", "content",
        "ticket_status", "ticket_status_label", "related_order_item_id", "related_refund_id", "created_at",
    }  # fmt: skip
    assert (t["ticket_type"], t["ticket_type_label"], t["priority"], t["priority_label"]) == ("refund", "退费", "high", "高")
    assert (t["related_order_item_id"], t["related_refund_id"]) == ("ITEM_0006", "RF_0006")
    complaint = next(x for x in data if x["id"] == "TK_0008")
    assert (complaint["ticket_type_label"], complaint["priority_label"]) == ("投诉", "中")
    assert complaint["related_refund_id"] is None


def test_ticket_list_is_isolated(client):
    """user_002 看不到 user_001 的工单（也没有自己的工单）。"""
    assert client.get(URL, headers=login(client, "user_002")).json()["data"] == []


# ═════════════════ 新建工单 ═════════════════


def test_create_ticket(write_client, wh, db):
    """新建投诉工单：OK；编号接在种子之后（TK_0009）；优先级固定 medium，状态 pending；
    出现在我的工单列表最前面。"""
    body = write_client.post(URL, json=NEW, headers=wh).json()
    assert (body["success"], body["code"]) == (True, "OK")
    t = body["data"]
    assert t["id"] == "TK_0009"
    assert (t["ticket_type"], t["priority"], t["ticket_status"]) == ("complaint", "medium", "pending")
    assert (t["title"], t["related_order_item_id"], t["related_refund_id"]) == ("直播卡顿", None, None)
    assert t["created_at"] == "2026-11-28T12:00:00+08:00"
    assert db.get(ServiceTicket, "TK_0009").user_id == "user_001"
    assert write_client.get(URL, headers=wh).json()["data"][0]["id"] == "TK_0009"


def test_create_after_sales_ticket_with_related_item(write_client, wh):
    """售后工单可以关联自己的订单明细。"""
    body = write_client.post(
        URL, json={**NEW, "ticket_type": "after_sales", "related_order_item_id": "ITEM_0021"}, headers=wh
    ).json()
    assert body["code"] == "OK"
    assert (body["data"]["ticket_type_label"], body["data"]["related_order_item_id"]) == ("售后", "ITEM_0021")


def test_a_e_17_refund_type_is_not_allowed(write_client, wh, db):
    """A-E-17：POST service-tickets，ticket_type=refund → success=false、TICKET_TYPE_NOT_ALLOWED，
    不建任何工单（退费工单只能由退费流程自动生成）。"""
    body = write_client.post(URL, json={**NEW, "ticket_type": "refund"}, headers=wh).json()
    assert (body["success"], body["code"]) == (False, "TICKET_TYPE_NOT_ALLOWED")
    assert "退费" in body["message"] and count(db) == 5


@pytest.mark.parametrize("item_id", ["ITEM_0101", "ITEM_9999"])
def test_related_item_must_be_mine(write_client, wh, db, item_id):
    """关联别人的 / 不存在的订单明细 → ORDER_ITEM_NOT_FOUND，不建工单。"""
    body = write_client.post(URL, json={**NEW, "related_order_item_id": item_id}, headers=wh).json()
    assert (body["success"], body["code"]) == (False, "ORDER_ITEM_NOT_FOUND")
    assert count(db) == 5


@pytest.mark.parametrize(
    "bad",
    [
        {"ticket_type": "other"},  # 类型不在取值范围
        {"title": ""},  # 标题为空
        {"title": "题" * 121},  # 标题超过 120
        {"content": ""},  # 内容为空
        {"content": "字" * 2001},  # 内容超过 2000
    ],
)
def test_invalid_ticket_parameters(write_client, wh, db, bad):
    """参数非法 → VALIDATION_ERROR（HTTP 200），不建工单。边界值（标题 120 字、内容 2000 字）见下一个用例。"""
    r = write_client.post(URL, json={**NEW, **bad}, headers=wh)
    assert (r.status_code, r.json()["code"]) == (200, "VALIDATION_ERROR")
    assert count(db) == 5


def test_ticket_length_limits_are_inclusive(write_client, wh):
    """标题正好 120 字、内容正好 2000 字可以通过。"""
    body = write_client.post(URL, json={**NEW, "title": "题" * 120, "content": "字" * 2000}, headers=wh).json()
    assert body["code"] == "OK"


def test_create_ticket_is_idempotent(write_client, wh, db):
    """同一个 Idempotency-Key 提交两次：第二次返回与第一次相同的结果，只建一张工单；
    记录的操作名是 create_service_ticket:new；换一个新 key 才会建第二张。"""
    headers = {**wh, "Idempotency-Key": "ticket-key-1"}
    first = write_client.post(URL, json=NEW, headers=headers).json()
    second = write_client.post(URL, json=NEW, headers=headers).json()
    assert first == second and first["data"]["id"] == "TK_0009"
    assert count(db) == 6
    assert db.get(IdempotencyRecord, "ticket-key-1").operation == "create_service_ticket:new"
    third = write_client.post(URL, json=NEW, headers={**wh, "Idempotency-Key": "ticket-key-2"}).json()
    assert third["data"]["id"] == "TK_0010" and count(db) == 7


def test_ticket_key_reuse_by_other_user_is_409(write_client, wh):
    """另一个学员拿同一个 key → 409。"""
    write_client.post(URL, json=NEW, headers={**wh, "Idempotency-Key": "tk-shared"})
    other = {**login(write_client, "user_002"), "Idempotency-Key": "tk-shared"}
    assert write_client.post(URL, json=NEW, headers=other).status_code == 409


def test_ticket_id_collision_is_retried_once(write_client, wh, monkeypatch):
    """取号冲突重试一次：第一次取到已占用的 TK_0008，重新取号后拿到 TK_0009；连续冲突则 INTERNAL_ERROR。"""
    real = tickets.next_sequence_id
    calls = []

    def flaky(session, model, prefix):
        calls.append(1)
        return "TK_0008" if len(calls) == 1 else real(session, model, prefix)

    monkeypatch.setattr(tickets, "next_sequence_id", flaky)
    body = write_client.post(URL, json=NEW, headers=wh).json()
    assert (body["code"], body["data"]["id"], len(calls)) == ("OK", "TK_0009", 2)

    monkeypatch.setattr(tickets, "next_sequence_id", lambda session, model, prefix: "TK_0008")
    body = write_client.post(URL, json=NEW, headers={**wh, "Idempotency-Key": "k-x"}).json()
    assert (body["code"], body["retryable"]) == ("INTERNAL_ERROR", True)


def test_ticket_ids_continue_after_refund_submission(write_client, wh):
    """退费自动生成的工单和手动工单共用同一个编号序列：先提交退费得 TK_0009，再新建得 TK_0010。"""
    r = write_client.post(
        "/api/v1/order-items/ITEM_0021/refund-requests", json={"refund_type": "personal_reason"}, headers=wh
    ).json()
    assert r["data"]["ticket"]["id"] == "TK_0009"
    assert write_client.post(URL, json=NEW, headers=wh).json()["data"]["id"] == "TK_0010"


# ═════════════════ 管理汇总（A-E-19） ═════════════════


def test_a_e_19_summary_staff_and_admin_ok_user_forbidden(client):
    """A-E-19：staff 调 /admin/summary → 200；admin 同样 200；学员（user）→ 403；无 token → 401。
    本接口返回普通 JSON：错误也是 FastAPI 默认的 {"detail": ...}，不是统一返回体。"""
    assert client.get(SUMMARY, headers=login(client, "agent_001", "staff")).status_code == 200
    assert client.get(SUMMARY, headers=login(client, "admin_001", "admin")).status_code == 200
    r = client.get(SUMMARY, headers=login(client))
    assert r.status_code == 403 and r.json() == {"detail": "当前用户没有接口访问权限"}
    r = client.get(SUMMARY)
    assert r.status_code == 401 and r.json() == {"detail": "Bearer Token 必须提供"}


def test_summary_values_and_shape(client):
    """汇总数字与种子一致：课程 219、订单 8、退费申请 4、服务工单 5；不带统一返回体的外壳；
    generated_at 是带 +08:00 的时间。"""
    body = client.get(SUMMARY, headers=login(client, "agent_001", "staff")).json()
    assert body == {
        "courses": 219, "orders": 8, "refund_requests": 4, "service_tickets": 5,
        "generated_at": "2026-11-28T12:00:00+08:00",
    }  # fmt: skip
    assert "success" not in body and "code" not in body


def test_summary_counts_are_live(write_client, wh):
    """汇总是实时统计：新建一张工单、提交一张退费后，对应数字立刻 +1（新建退费会同时多一张工单）。"""
    staff = login(write_client, "agent_001", "staff")
    write_client.post(URL, json=NEW, headers=wh)
    write_client.post("/api/v1/order-items/ITEM_0021/refund-requests", json={"refund_type": "personal_reason"}, headers=wh)
    body = write_client.get(SUMMARY, headers=staff).json()
    assert (body["refund_requests"], body["service_tickets"]) == (5, 7)
