"""M1.9 退费接口测试：SPEC-02 §1.5；SPEC-06 A-E-09 ~ A-E-14、A-E-18。

读接口（预估、列表）用普通 ``client``；会写数据的提交接口用 ``write_client``（共用 db 夹具的事务，测完回滚）。
A-E-13（并发）需要真实的多连接，单独用 ``scratch_engine`` 空库 + 多线程。
"""

import threading

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from edu_service.common.clock import get_now
from edu_service.common.refund_rules import quote_refund
from edu_service.database import get_db
from edu_service.main import create_app
from edu_service.models import IdempotencyRecord, Order, OrderItem, RefundRequest, ServiceTicket
from edu_service.routers import refunds
from edu_service.seed.learning import now_of
from edu_service.seed.reset import reset_demo_data
from tests.conftest import SEED_TODAY

NOW = now_of(SEED_TODAY)
QUOTE = "/api/v1/order-items/{}/refund-quote"
SUBMIT = "/api/v1/order-items/{}/refund-requests"
LIST = "/api/v1/refund-requests"
BODY = {"refund_type": "schedule_conflict", "reason": "工作调整没时间上课"}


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


def count(db, model) -> int:
    return db.scalar(select(func.count()).select_from(model))


# 每个场景明细"能否退费"的结论（与订单接口一致，SPEC-04 §5.1）。预估里不可退时 apply_amount / formula 为 null。
BLOCKED = {
    "ITEM_0001": "该班次已有已通过的退费申请 RF_0001，请等待处理结果。",
    "ITEM_0009": "订单明细当前状态为已退费，只有已支付或已完成的明细可以申请退费。",
    "ITEM_0004": "班次已结课，按规则不予退费。如有特殊情况请转人工。",
    "ITEM_0005": "录播课视频学习进度已超过 50%，按规则不予退费。",
    "ITEM_0006": "该班次已有待审核的退费申请 RF_0006，请等待处理结果。",
    "ITEM_0007": "订单明细当前状态为待支付，只有已支付或已完成的明细可以申请退费。",
}


# ═════════════════ 权限 ═════════════════


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", QUOTE.format("ITEM_0021")),
        ("post", SUBMIT.format("ITEM_0021")),
        ("get", LIST),
    ],
)
def test_requires_login_and_user_role(client, method, path):
    """退费的三个接口：无 token → 401；客服、管理员 → 403（只有学员能申请 / 查看本人退费）。"""
    call = getattr(client, method)
    kwargs = {"json": BODY} if method == "post" else {}
    assert call(path, **kwargs).status_code == 401
    for user_id, role in (("agent_001", "staff"), ("admin_001", "admin")):
        r = call(path, headers=login(client, user_id, role), **kwargs)
        assert r.status_code == 403 and r.json() == {"detail": "当前用户没有接口访问权限"}


# ═════════════════ 退费预估（A-E-09） ═════════════════


def test_a_e_09_quote_item_0021(client, h):
    """A-E-09：refund-quote ITEM_0021 → started_by_sessions，金额与公式一致：
    实付 2280 × 未上 12 ÷ 总 20 = 1368.00（SPEC-02 §1.5 示例原文）。"""
    body = client.get(QUOTE.format("ITEM_0021"), headers=h).json()
    assert body["success"] is True and body["code"] == "OK"
    assert body["data"] == {
        "item_id": "ITEM_0021",
        "refundable": True,
        "refund_block_reason": None,
        "apply_amount": 1368.0,
        "rule": "started_by_sessions",
        "formula": "2280.00 × 未上课次 12 ÷ 总课次 20",
    }
    assert "1368.00" in body["message"]


@pytest.mark.parametrize(("item_id", "reason"), BLOCKED.items())
def test_quote_blocked_items(client, h, item_id, reason):
    """不可退的明细：预估本身成功（success=true），refundable=false、金额与公式为 null，
    规则为 not_refundable，原因就是 R2~R5 的原文案。"""
    body = client.get(QUOTE.format(item_id), headers=h).json()
    assert body["success"] is True and body["message"] == reason
    assert body["data"] == {
        "item_id": item_id, "refundable": False, "refund_block_reason": reason,
        "apply_amount": None, "rule": "not_refundable", "formula": None,
    }  # fmt: skip


@pytest.mark.parametrize("item_id", ["ITEM_0101", "ITEM_9999"])
def test_quote_other_users_or_missing_item(client, h, item_id):
    """别人的明细、不存在的明细：都返回 ORDER_ITEM_NOT_FOUND（R1），不区分。"""
    body = client.get(QUOTE.format(item_id), headers=h).json()
    assert (body["success"], body["code"], body["data"]) == (False, "ORDER_ITEM_NOT_FOUND", None)


# ═════════════════ 提交退费（A-E-10 ~ A-E-12、A-E-14、A-E-18） ═════════════════


def test_a_e_10_submit_creates_refund_and_ticket(write_client, wh, db):
    """A-E-10：POST refund ITEM_0021 → OK，返回新的退费单 RF 和高优先级退费工单 TK（SPEC-04 §5.3）。"""
    r = write_client.post(SUBMIT.format("ITEM_0021"), json=BODY, headers=wh)
    assert r.status_code == 200
    body = r.json()
    assert (body["success"], body["code"]) == (True, "OK")

    rf, tk = body["data"]["refund_request"], body["data"]["ticket"]
    # 退费单：编号接在种子之后（RF_0006 的下一个）、金额由服务端算
    assert rf == {
        "id": "RF_0007", "order_id": "ORDER_0002", "order_item_id": "ITEM_0021",
        "course_name": "通用编程入门班", "refund_type": "schedule_conflict",
        "refund_type_label": "时间冲突", "reason": "工作调整没时间上课", "apply_amount": 1368.0,
        "refund_status": "pending", "refund_status_label": "待审核",
        "created_at": "2026-11-28T12:00:00+08:00", "reviewed_at": None, "refunded_at": None,
    }  # fmt: skip
    # 工单：退费类型、高优先级、待处理，关联明细与退费单；正文格式固定
    assert tk == {
        "id": "TK_0009", "ticket_type": "refund", "ticket_type_label": "退费",
        "priority": "high", "priority_label": "高", "title": "课程退费工单",
        "content": "班次 COHORT_0003；订单 ORDER_0002；明细 ITEM_0021；退费类型 时间冲突；原因 工作调整没时间上课；申请金额 1368.00",
        "ticket_status": "pending", "ticket_status_label": "待处理",
        "related_order_item_id": "ITEM_0021", "related_refund_id": "RF_0007",
        "created_at": "2026-11-28T12:00:00+08:00",
    }  # fmt: skip

    # 数据库：规则被记录下来供审计；提交退费不改明细 / 订单状态（审核通过并退款后才变）
    row = db.get(RefundRequest, "RF_0007")
    assert (row.refund_rule, row.user_id, row.refund_status) == ("started_by_sessions", "user_001", "pending")
    assert db.get(ServiceTicket, "TK_0009").related_refund_id == "RF_0007"
    assert db.get(OrderItem, "ITEM_0021").item_status == "paid"
    assert db.get(Order, "ORDER_0002").order_status == "paid"


def test_submit_amount_is_computed_by_server_not_client(write_client, wh):
    """请求体里即使塞了 apply_amount 也被忽略：金额只由服务端按规则计算（防篡改）。"""
    body = {**BODY, "apply_amount": 1.0}
    rf = write_client.post(SUBMIT.format("ITEM_0021"), json=body, headers=wh).json()["data"]["refund_request"]
    assert rf["apply_amount"] == 1368.0


def test_submit_without_reason(write_client, wh):
    """reason 可以不填：退费单里是 null，工单正文写"原因 未填写"。"""
    r = write_client.post(SUBMIT.format("ITEM_0021"), json={"refund_type": "personal_reason"}, headers=wh).json()
    assert r["data"]["refund_request"]["reason"] is None
    assert "退费类型 个人原因；原因 未填写；" in r["data"]["ticket"]["content"]


def test_a_e_11_same_key_returns_identical_response(write_client, wh, db):
    """A-E-11：同一个 Idempotency-Key 再提交 → 返回与第一次完全相同的结果，只生成一张退费单、一张工单。"""
    headers = {**wh, "Idempotency-Key": "refund-key-1"}
    first = write_client.post(SUBMIT.format("ITEM_0021"), json=BODY, headers=headers)
    second = write_client.post(SUBMIT.format("ITEM_0021"), json=BODY, headers=headers)
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json() and first.json()["code"] == "OK"
    assert count(db, RefundRequest) == 5 and count(db, ServiceTicket) == 6  # 种子 4 + 1、5 + 1
    rec = db.get(IdempotencyRecord, "refund-key-1")
    assert rec.operation == "create_refund_request:ITEM_0021"


def test_a_e_12_new_key_gives_already_exists(write_client, wh, db):
    """A-E-12：新 key 再提交同一个明细 → ALREADY_EXISTS（success=true），带上已有的那张退费单，不再新建。"""
    first = write_client.post(SUBMIT.format("ITEM_0021"), json=BODY, headers={**wh, "Idempotency-Key": "k1"}).json()
    second = write_client.post(SUBMIT.format("ITEM_0021"), json=BODY, headers={**wh, "Idempotency-Key": "k2"}).json()
    assert (second["success"], second["code"]) == (True, "ALREADY_EXISTS")
    assert second["data"]["refund_request"] == first["data"]["refund_request"]
    assert "ticket" not in second["data"]
    assert count(db, RefundRequest) == 5


def test_after_submit_item_becomes_not_refundable_everywhere(write_client, wh):
    """提交后，预估和订单详情都立刻显示 R3（已有待审核的申请 RF_0007），页面不会再给"申请退费"入口。"""
    write_client.post(SUBMIT.format("ITEM_0021"), json=BODY, headers=wh)
    reason = "该班次已有待审核的退费申请 RF_0007，请等待处理结果。"
    q = write_client.get(QUOTE.format("ITEM_0021"), headers=wh).json()["data"]
    assert (q["refundable"], q["refund_block_reason"]) == (False, reason)
    item = write_client.get("/api/v1/orders/ORDER_0002", headers=wh).json()["data"]["items"][0]
    assert (item["refundable"], item["refund_block_reason"]) == (False, reason)


@pytest.mark.parametrize(
    ("item_id", "message"),
    [(i, m) for i, m in BLOCKED.items() if i not in ("ITEM_0001", "ITEM_0006")],
)
def test_a_e_14_not_allowed(write_client, wh, db, item_id, message):
    """A-E-14：不满足退费条件 → success=false、REFUND_NOT_ALLOWED，message 就是不可退原因。
    覆盖 ITEM_0009（已退费，原用例）、已完成、录播超 50%、待支付；不会新建退费单或工单。"""
    body = write_client.post(SUBMIT.format(item_id), json=BODY, headers=wh).json()
    assert (body["success"], body["code"], body["message"]) == (False, "REFUND_NOT_ALLOWED", message)
    assert body["data"] is None and count(db, RefundRequest) == 4 and count(db, ServiceTicket) == 5


@pytest.mark.parametrize(("item_id", "existing"), [("ITEM_0006", "RF_0006"), ("ITEM_0001", "RF_0001")])
def test_open_refund_returns_already_exists(write_client, wh, db, item_id, existing):
    """明细上已有进行中的申请（待审核 RF_0006 / 已通过 RF_0001）：提交返回 ALREADY_EXISTS 和那张单，不新建。"""
    body = write_client.post(SUBMIT.format(item_id), json=BODY, headers=wh).json()
    assert (body["success"], body["code"]) == (True, "ALREADY_EXISTS")
    assert body["data"]["refund_request"]["id"] == existing
    assert count(db, RefundRequest) == 4


@pytest.mark.parametrize("item_id", ["ITEM_0101", "ITEM_9999"])
def test_submit_other_users_or_missing_item(write_client, wh, db, item_id):
    """提交别人的 / 不存在的明细：ORDER_ITEM_NOT_FOUND，不新建任何记录。"""
    body = write_client.post(SUBMIT.format(item_id), json=BODY, headers=wh).json()
    assert (body["success"], body["code"]) == (False, "ORDER_ITEM_NOT_FOUND")
    assert count(db, RefundRequest) == 4


def test_a_e_18_invalid_parameters(write_client, wh, db):
    """A-E-18：参数非法 → success=false、VALIDATION_ERROR（HTTP 200）。
    覆盖：refund_type 不在 4 个取值内、缺少 refund_type、reason 超过 300 字；正好 300 字则通过。"""
    for bad in (
        {"refund_type": "xxx"},
        {"reason": "只有原因"},
        {"refund_type": "personal_reason", "reason": "字" * 301},
    ):
        r = write_client.post(SUBMIT.format("ITEM_0021"), json=bad, headers=wh)
        assert r.status_code == 200
        assert (r.json()["success"], r.json()["code"]) == (False, "VALIDATION_ERROR"), bad
    assert count(db, RefundRequest) == 4  # 校验失败不产生任何数据
    ok_body = {"refund_type": "personal_reason", "reason": "字" * 300}
    assert write_client.post(SUBMIT.format("ITEM_0021"), json=ok_body, headers=wh).json()["code"] == "OK"


def test_same_key_for_other_item_is_409(write_client, wh):
    """同一个 key 用于另一个明细 → 409，不串用第一个明细的结果。"""
    headers = {**wh, "Idempotency-Key": "shared"}
    assert write_client.post(SUBMIT.format("ITEM_0021"), json=BODY, headers=headers).json()["code"] == "OK"
    r = write_client.post(SUBMIT.format("ITEM_0006"), json=BODY, headers=headers)
    assert r.status_code == 409


@pytest.mark.parametrize("refund_type", ["personal_reason", "course_unsatisfied", "schedule_conflict", "duplicate_purchase"])
def test_all_four_refund_types_accepted(write_client, wh, refund_type):
    """4 个退费类型都能提交，返回里有对应的中文名。"""
    r = write_client.post(SUBMIT.format("ITEM_0021"), json={"refund_type": refund_type}, headers=wh).json()
    assert r["code"] == "OK"
    assert r["data"]["refund_request"]["refund_type_label"] in {"个人原因", "课程不满意", "时间冲突", "重复购买"}


# ═════════════════ 唯一索引兜底与取号冲突 ═════════════════


def test_unique_index_backstop_when_pre_check_is_bypassed(write_client, wh, db, monkeypatch):
    """部分唯一索引兜底：模拟"并发时前置检查漏过了"——预估被篡改成"可退"，而 ITEM_0006 其实已有待审核的单。
    插入新单会违反 uq_open_refund_per_item，代码应回滚这一小段并按 R3 返回 ALREADY_EXISTS，
    而不是报错或建出第二张进行中的单（SPEC-04 §5.3 第 4 条）。"""
    from tests.test_refund_rules import qfacts  # 一份"可退"的事实，借来造一个"可退"的预估

    monkeypatch.setattr(refunds, "_quote_for", lambda db_, item, now: quote_refund(qfacts()))
    body = write_client.post(SUBMIT.format("ITEM_0006"), json=BODY, headers=wh).json()
    assert (body["success"], body["code"]) == (True, "ALREADY_EXISTS")
    assert body["data"]["refund_request"]["id"] == "RF_0006"
    assert count(db, RefundRequest) == 4 and count(db, ServiceTicket) == 5  # 回滚干净，没有残留


def test_id_collision_is_retried_once(write_client, wh, db, monkeypatch):
    """取号冲突重试一次（SPEC-03 §1.3）：第一次取到的退费单号已被占用（主键冲突），
    不是"已有进行中申请"，于是重新取号再试，第二次成功。"""
    real = refunds.next_sequence_id
    calls = []

    def flaky(session, model, prefix):
        calls.append(prefix)
        if prefix == "RF" and calls.count("RF") == 1:
            return "RF_0006"  # 故意给一个已存在的号
        return real(session, model, prefix)

    monkeypatch.setattr(refunds, "next_sequence_id", flaky)
    body = write_client.post(SUBMIT.format("ITEM_0021"), json=BODY, headers=wh).json()
    assert (body["success"], body["code"]) == (True, "OK")
    assert body["data"]["refund_request"]["id"] == "RF_0007"
    assert calls.count("RF") == 2  # 取过两次号
    assert count(db, RefundRequest) == 5


def test_persistent_id_collision_becomes_internal_error(write_client, wh, db, monkeypatch):
    """重试一次后仍然冲突：不是正常竞争，交给全局异常处理，返回 INTERNAL_ERROR（retryable=true），不留半截数据。"""
    monkeypatch.setattr(refunds, "next_sequence_id", lambda session, model, prefix: "RF_0006" if prefix == "RF" else "TK_0009")
    body = write_client.post(SUBMIT.format("ITEM_0021"), json=BODY, headers=wh).json()
    assert (body["success"], body["code"], body["retryable"]) == (False, "INTERNAL_ERROR", True)
    assert count(db, RefundRequest) == 4 and count(db, ServiceTicket) == 5


# ═════════════════ A-E-13 并发 ═════════════════


def test_a_e_13_concurrent_submissions_create_only_one_refund(scratch_engine):
    """A-E-13：并发 2 个请求提交同一明细 → 只生成 1 条退费单、1 张工单。

    用真实的两个数据库连接、两个线程、同时发出请求（Barrier 让两个线程同时出发，不带幂等键，
    所以不是靠幂等去重，而是靠"明细行加锁排队 + 部分唯一索引兜底"）。
    结果应当是一个 OK、一个 ALREADY_EXISTS。需要真正提交的数据，所以用独立的空库而不是回滚夹具。
    """
    reset_demo_data(scratch_engine, today=SEED_TODAY)
    factory = sessionmaker(bind=scratch_engine, expire_on_commit=False)

    def override_get_db():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app = create_app()
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_now] = lambda: NOW
    headers = login(TestClient(app))

    results: list[dict] = []
    barrier = threading.Barrier(2)

    def worker():
        client = TestClient(app, raise_server_exceptions=False)
        barrier.wait()  # 两个线程在这里集合，同时发请求
        results.append(client.post(SUBMIT.format("ITEM_0021"), json=BODY, headers=headers).json())

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert sorted(r["code"] for r in results) == ["ALREADY_EXISTS", "OK"]
    assert all(r["success"] for r in results)
    with Session(scratch_engine) as db:
        open_refunds = db.scalars(
            select(RefundRequest).where(
                RefundRequest.order_item_id == "ITEM_0021",
                RefundRequest.refund_status.in_(["pending", "approved"]),
            )
        ).all()
        assert len(open_refunds) == 1
        assert count(db, RefundRequest) == 5 and count(db, ServiceTicket) == 6


# ═════════════════ 退费申请列表 ═════════════════


def test_refund_list(client, h):
    """user_001 的退费申请：4 张（RF_0001 已通过、0002 已驳回、0003 已退款、0006 待审核），
    按申请时间倒序；状态中文名正确；E-08 要求的 RF_0006 与"待审核"都在。"""
    body = client.get(LIST, headers=h).json()
    assert body["success"] is True and body["message"] == "共 4 条退费申请"
    data = body["data"]
    assert {r["id"]: r["refund_status_label"] for r in data} == {
        "RF_0001": "已通过", "RF_0002": "已驳回", "RF_0003": "已退款", "RF_0006": "待审核",
    }  # fmt: skip
    created = [r["created_at"] for r in data]
    assert created == sorted(created, reverse=True)
    assert set(data[0]) == {
        "id", "order_id", "order_item_id", "course_name", "refund_type", "refund_type_label",
        "reason", "apply_amount", "refund_status", "refund_status_label", "created_at",
        "reviewed_at", "refunded_at",
    }  # fmt: skip
    rf3 = next(r for r in data if r["id"] == "RF_0003")
    assert rf3["refunded_at"] and rf3["reviewed_at"] and rf3["course_name"] == "脚本自动化入门班"


def test_refund_list_filter_by_order(client, h):
    """按订单筛选：ORDER_0006 → 只有 RF_0006；没有退费的订单 → 空列表；
    别人的订单 → ORDER_FORBIDDEN；不存在的订单 → ORDER_NOT_FOUND。"""
    assert [r["id"] for r in client.get(LIST, params={"order_id": "ORDER_0006"}, headers=h).json()["data"]] == ["RF_0006"]
    assert client.get(LIST, params={"order_id": "ORDER_0002"}, headers=h).json()["data"] == []
    assert client.get(LIST, params={"order_id": "ORDER_0101"}, headers=h).json()["code"] == "ORDER_FORBIDDEN"
    assert client.get(LIST, params={"order_id": "ORDER_9999"}, headers=h).json()["code"] == "ORDER_NOT_FOUND"


def test_refund_list_is_isolated_between_users(client, h):
    """user_002 看不到 user_001 的退费申请。"""
    assert client.get(LIST, headers=login(client, "user_002")).json()["data"] == []


def test_new_refund_appears_first_in_list(write_client, wh):
    """提交后列表里立刻出现新的申请，排在最前面。"""
    write_client.post(SUBMIT.format("ITEM_0021"), json=BODY, headers=wh)
    data = write_client.get(LIST, headers=wh).json()["data"]
    assert len(data) == 5 and data[0]["id"] == "RF_0007"
