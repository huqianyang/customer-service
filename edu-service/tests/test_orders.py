"""M1.8 订单接口测试：SPEC-02 §1.4；SPEC-06 A-E-04、A-E-08、A-E-15、A-E-16，以及取消订单的幂等。

读接口用普通 ``client``（数据来自测试库的完整种子，"现在"固定为 2026-11-28 中午）；
会修改数据的取消接口用 ``write_client``（共用 db 夹具的事务，测完回滚，不污染其他测试）。
"""

import pytest
from sqlalchemy import func, select

from edu_service.models import IdempotencyRecord, Order, OrderItem, Payment

URL = "/api/v1/orders"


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
    """写测试用的 user_001 登录头（登录接口不写库，用哪个 client 都行）。"""
    return login(write_client)


def order_of(body: dict, order_id: str) -> dict:
    return next(o for o in body["data"] if o["id"] == order_id)


# ═════════════════ 权限 ═════════════════


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", URL),
        ("get", f"{URL}/ORDER_0002"),
        ("get", f"{URL}/ORDER_0002/payments"),
        ("post", f"{URL}/ORDER_0007/cancel"),
    ],
)
def test_requires_login_and_user_role(client, method, path):
    """四个接口：无 token → 401；客服、管理员 → 403（订单只给学员本人）；学员 → 200。"""
    call = getattr(client, method)
    assert call(path).status_code == 401
    for user_id, role in (("agent_001", "staff"), ("admin_001", "admin")):
        r = call(path, headers=login(client, user_id, role))
        assert r.status_code == 403 and r.json() == {"detail": "当前用户没有接口访问权限"}


# ═════════════════ 订单列表与详情 ═════════════════


def test_order_list(client, h):
    """user_001 有 7 个订单，按下单时间倒序；user_002 只看得到自己的 1 个。"""
    body = client.get(URL, headers=h).json()
    assert body["success"] is True and body["message"] == "共 7 个订单"
    ids = [o["id"] for o in body["data"]]
    assert sorted(ids) == [f"ORDER_000{n}" for n in range(1, 8)]
    created = [o["created_at"] for o in body["data"]]
    assert created == sorted(created, reverse=True)

    mine = client.get(URL, headers=login(client, "user_002")).json()["data"]
    assert [o["id"] for o in mine] == ["ORDER_0101"]


def test_order_shape(client, h):
    """订单与明细字段与 SPEC-02 §1.4 示例一致；时间是带 +08:00 的字符串，金额是数字。"""
    o = order_of(client.get(URL, headers=h).json(), "ORDER_0002")
    assert set(o) == {"id", "order_status", "order_status_label", "total_amount", "created_at", "items"}
    assert (o["order_status"], o["order_status_label"], o["total_amount"]) == ("paid", "已支付", 2280.0)
    assert o["created_at"] == "2026-11-01T10:21:00+08:00"
    (item,) = o["items"]
    assert set(item) == {
        "id", "cohort_id", "course_name", "cohort_name", "item_status", "item_status_label",
        "payable_amount", "refundable", "refund_block_reason",
    }  # fmt: skip
    assert item["id"] == "ITEM_0021" and item["cohort_id"] == "COHORT_0003"
    assert (item["course_name"], item["cohort_name"]) == ("通用编程入门班", "2026 冬季直播 1 班")
    assert (item["item_status"], item["item_status_label"], item["payable_amount"]) == ("paid", "已支付", 2280.0)


# 每个场景订单的"能否退费"结论（SPEC-04 §5.1，R2–R5）。原因文案是给学员看的原句，AI 会直接转述。
REFUND_EXPECTATIONS = {
    "ORDER_0001": (False, "该班次已有已通过的退费申请 RF_0001，请等待处理结果。"),  # R3 已通过
    "ORDER_0002": (True, None),
    "ORDER_0003": (False, "订单明细当前状态为已退费，只有已支付或已完成的明细可以申请退费。"),  # R2
    "ORDER_0004": (False, "班次已结课，按规则不予退费。如有特殊情况请转人工。"),  # R4
    "ORDER_0005": (False, "录播课视频学习进度已超过 50%，按规则不予退费。"),  # R5，视频 65%
    "ORDER_0006": (False, "该班次已有待审核的退费申请 RF_0006，请等待处理结果。"),  # R3 待审核
    "ORDER_0007": (False, "订单明细当前状态为待支付，只有已支付或已完成的明细可以申请退费。"),  # R2
}


@pytest.mark.parametrize(("order_id", "expected"), REFUND_EXPECTATIONS.items())
def test_refundable_for_every_scenario_order(client, h, order_id, expected):
    """逐个场景核对 refundable / refund_block_reason：覆盖 R2、R3（两种状态）、R4、R5 和"可退"。"""
    item = order_of(client.get(URL, headers=h).json(), order_id)["items"][0]
    assert (item["refundable"], item["refund_block_reason"]) == expected


def test_a_e_08_get_order_0002(client, h):
    """A-E-08：GET /orders/ORDER_0002 → ITEM_0021 refundable=true。"""
    body = client.get(f"{URL}/ORDER_0002", headers=h).json()
    assert body["success"] is True and body["code"] == "OK"
    (item,) = body["data"]["items"]
    assert (item["id"], item["refundable"], item["refund_block_reason"]) == ("ITEM_0021", True, None)


@pytest.mark.parametrize(
    ("order_id", "status", "label"),
    [
        ("ORDER_0001", "paid", "已支付"),
        ("ORDER_0003", "refunded", "已退费"),
        ("ORDER_0004", "completed", "已完成"),
        ("ORDER_0007", "pending", "待支付"),
    ],
)
def test_order_detail_statuses(client, h, order_id, status, label):
    """订单详情的状态与中文名：已支付 / 已退费 / 已完成 / 待支付。"""
    d = client.get(f"{URL}/{order_id}", headers=h).json()["data"]
    assert (d["order_status"], d["order_status_label"]) == (status, label)


def test_a_e_04_other_users_order_is_forbidden(client, h):
    """A-E-04：user_001 查 user_002 的 ORDER_0101 → success=false、ORDER_FORBIDDEN（HTTP 200）。"""
    r = client.get(f"{URL}/ORDER_0101", headers=h)
    assert r.status_code == 200
    body = r.json()
    assert (body["success"], body["code"], body["data"]) == (False, "ORDER_FORBIDDEN", None)
    assert "ORDER_0101" in body["message"]


def test_order_not_found(client, h):
    """订单不存在 → ORDER_NOT_FOUND；反过来 user_002 查 user_001 的订单同样是 ORDER_FORBIDDEN。"""
    body = client.get(f"{URL}/ORDER_9999", headers=h).json()
    assert (body["success"], body["code"]) == (False, "ORDER_NOT_FOUND")
    other = client.get(f"{URL}/ORDER_0002", headers=login(client, "user_002")).json()
    assert other["code"] == "ORDER_FORBIDDEN"


# ═════════════════ 支付记录 ═════════════════


def test_payments_of_paid_order(client, h):
    """ORDER_0002 的支付记录：PAY_0002，微信支付，已支付，金额 2280，有支付时间。"""
    body = client.get(f"{URL}/ORDER_0002/payments", headers=h).json()
    assert body["success"] is True
    (p,) = body["data"]
    assert set(p) == {
        "id", "order_id", "amount", "channel", "channel_label", "payment_status",
        "payment_status_label", "paid_at",
    }  # fmt: skip
    assert (p["id"], p["order_id"], p["amount"]) == ("PAY_0002", "ORDER_0002", 2280.0)
    assert (p["channel"], p["channel_label"]) == ("wechat", "微信支付")
    assert (p["payment_status"], p["payment_status_label"]) == ("paid", "已支付")
    assert p["paid_at"] == "2026-11-01T10:23:00+08:00"


@pytest.mark.parametrize(
    ("order_id", "channel_label", "status_label", "has_paid_at"),
    [
        ("ORDER_0001", "支付宝", "已支付", True),
        ("ORDER_0003", "微信支付", "已退款", True),
        ("ORDER_0006", "银行卡", "已支付", True),
        ("ORDER_0007", "微信支付", "待支付", False),  # 待支付订单没有支付时间
    ],
)
def test_payments_labels(client, h, order_id, channel_label, status_label, has_paid_at):
    """各渠道、各支付状态的中文名；待支付的支付记录 paid_at 为 null。"""
    (p,) = client.get(f"{URL}/{order_id}/payments", headers=h).json()["data"]
    assert (p["channel_label"], p["payment_status_label"]) == (channel_label, status_label)
    assert (p["paid_at"] is not None) == has_paid_at


def test_payments_access_errors(client, h):
    """支付记录的归属检查与订单详情一致：别人的订单 → ORDER_FORBIDDEN，不存在 → ORDER_NOT_FOUND。"""
    assert client.get(f"{URL}/ORDER_0101/payments", headers=h).json()["code"] == "ORDER_FORBIDDEN"
    assert client.get(f"{URL}/ORDER_9999/payments", headers=h).json()["code"] == "ORDER_NOT_FOUND"


# ═════════════════ 取消订单 ═════════════════


def test_a_e_15_cancel_pending_order(write_client, wh, db):
    """A-E-15：取消 ORDER_0007（待支付）→ OK；订单和明细都变成 cancelled；
    未付款的支付记录随之关闭；返回的订单里该明细因"已取消"不可退。"""
    r = write_client.post(f"{URL}/ORDER_0007/cancel", headers=wh)
    assert r.status_code == 200
    body = r.json()
    assert (body["success"], body["code"]) == (True, "OK")
    data = body["data"]
    assert (data["id"], data["order_status"], data["order_status_label"]) == ("ORDER_0007", "cancelled", "已取消")
    (item,) = data["items"]
    assert (item["item_status"], item["refundable"]) == ("cancelled", False)
    assert "已取消" in item["refund_block_reason"]
    # 数据库里确实改了
    assert db.get(Order, "ORDER_0007").order_status == "cancelled"
    assert db.get(OrderItem, "ITEM_0007").item_status == "cancelled"
    assert db.get(Payment, "PAY_0007").payment_status == "closed"


def test_cancel_twice_is_already_cancelled(write_client, wh):
    """重复取消（两次用不同的幂等键，或都不带）：第二次返回 ALREADY_CANCELLED，success=true，不算错。"""
    assert write_client.post(f"{URL}/ORDER_0007/cancel", headers=wh).json()["code"] == "OK"
    again = write_client.post(f"{URL}/ORDER_0007/cancel", headers=wh).json()
    assert (again["success"], again["code"]) == (True, "ALREADY_CANCELLED")
    assert again["data"]["order_status"] == "cancelled"


@pytest.mark.parametrize(
    ("order_id", "label"),
    [("ORDER_0002", "已支付"), ("ORDER_0004", "已完成"), ("ORDER_0003", "已退费")],
)
def test_a_e_16_non_pending_cannot_be_cancelled(write_client, wh, db, order_id, label):
    """A-E-16：取消 ORDER_0002（已支付）→ ORDER_NOT_CANCELLABLE，message 写明当前状态；
    已完成、已退费的订单同样不能取消；订单状态不变。"""
    before = db.get(Order, order_id).order_status
    body = write_client.post(f"{URL}/{order_id}/cancel", headers=wh).json()
    assert (body["success"], body["code"]) == (False, "ORDER_NOT_CANCELLABLE")
    assert body["message"] == f"订单当前状态为{label}，只有待支付订单可以取消。"
    assert db.get(Order, order_id).order_status == before


def test_cancel_other_users_or_missing_order_is_not_found(write_client, wh, db):
    """取消别人的订单、不存在的订单 → 都是 ORDER_NOT_FOUND（写操作不暴露别人订单是否存在），数据不变。"""
    for order_id in ("ORDER_0101", "ORDER_9999"):
        body = write_client.post(f"{URL}/{order_id}/cancel", headers=wh).json()
        assert (body["success"], body["code"]) == (False, "ORDER_NOT_FOUND")
    assert db.get(Order, "ORDER_0101").order_status == "paid"


# ───────── 幂等 ─────────


def records(db) -> int:
    return db.scalar(select(func.count()).select_from(IdempotencyRecord))


def test_cancel_idempotent_replay_is_identical(write_client, wh, db):
    """同一个 Idempotency-Key 取消两次：第二次返回与第一次**完全相同**的响应（仍是 OK，
    而不是 ALREADY_CANCELLED），只存一条幂等记录。"""
    headers = {**wh, "Idempotency-Key": "key-cancel-1"}
    first = write_client.post(f"{URL}/ORDER_0007/cancel", headers=headers)
    second = write_client.post(f"{URL}/ORDER_0007/cancel", headers=headers)
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json() and first.json()["code"] == "OK"
    rec = db.get(IdempotencyRecord, "key-cancel-1")
    assert (rec.user_id, rec.operation) == ("user_001", "cancel_order:ORDER_0007")
    assert records(db) == 1


def test_cancel_new_key_after_success_is_already_cancelled(write_client, wh):
    """换一个新 key 再取消：不是重放，而是正常执行 → ALREADY_CANCELLED。"""
    write_client.post(f"{URL}/ORDER_0007/cancel", headers={**wh, "Idempotency-Key": "k-a"})
    r = write_client.post(f"{URL}/ORDER_0007/cancel", headers={**wh, "Idempotency-Key": "k-b"}).json()
    assert r["code"] == "ALREADY_CANCELLED"


def test_cancel_failure_is_replayed_too(write_client, wh, db):
    """第一次是业务失败（ORDER_0002 不可取消）也会被记录；同一个 key 重试得到同样的失败。"""
    headers = {**wh, "Idempotency-Key": "key-fail"}
    first = write_client.post(f"{URL}/ORDER_0002/cancel", headers=headers).json()
    second = write_client.post(f"{URL}/ORDER_0002/cancel", headers=headers).json()
    assert first == second and first["code"] == "ORDER_NOT_CANCELLABLE"
    assert records(db) == 1


def test_same_key_for_other_order_is_409(write_client, wh, db):
    """同一个 key 用于另一个订单 → 409，第二个订单不受影响。"""
    headers = {**wh, "Idempotency-Key": "key-shared"}
    assert write_client.post(f"{URL}/ORDER_0007/cancel", headers=headers).json()["code"] == "OK"
    r = write_client.post(f"{URL}/ORDER_0002/cancel", headers=headers)
    assert r.status_code == 409 and "Idempotency-Key" in r.json()["detail"]
    assert db.get(Order, "ORDER_0002").order_status == "paid"


def test_same_key_from_other_user_is_409(write_client, wh):
    """另一个学员拿同一个 key（即使操作的是自己的订单）→ 409，拿不到别人存下的响应。"""
    write_client.post(f"{URL}/ORDER_0007/cancel", headers={**wh, "Idempotency-Key": "key-user"})
    other = {**login(write_client, "user_002"), "Idempotency-Key": "key-user"}
    r = write_client.post(f"{URL}/ORDER_0101/cancel", headers=other)
    assert r.status_code == 409


def test_without_key_nothing_is_recorded(write_client, wh, db):
    """不带 Idempotency-Key：照常取消，但不写幂等记录。"""
    write_client.post(f"{URL}/ORDER_0007/cancel", headers=wh)
    assert records(db) == 0


def test_key_too_long_is_validation_error(write_client, wh):
    """幂等键最长 160 字符：超长 → VALIDATION_ERROR；正好 160 可以。"""
    ok_key = {**wh, "Idempotency-Key": "k" * 160}
    assert write_client.post(f"{URL}/ORDER_0007/cancel", headers=ok_key).json()["code"] == "OK"
    bad = write_client.post(f"{URL}/ORDER_0007/cancel", headers={**wh, "Idempotency-Key": "k" * 161})
    assert (bad.json()["success"], bad.json()["code"]) == (False, "VALIDATION_ERROR")


# ═════════════════ 数据一致性 ═════════════════


def test_all_status_codes_have_labels(db):
    """库里出现过的所有订单、明细、支付状态都有中文名（接口取标签时不会 KeyError）。"""
    from edu_service.common.labels import (
        CHANNEL_LABELS,
        ITEM_STATUS_LABELS,
        ORDER_STATUS_LABELS,
        PAYMENT_STATUS_LABELS,
    )

    assert {o.order_status for o in db.scalars(select(Order))} <= set(ORDER_STATUS_LABELS)
    assert {i.item_status for i in db.scalars(select(OrderItem))} <= set(ITEM_STATUS_LABELS)
    assert {p.payment_status for p in db.scalars(select(Payment))} <= set(PAYMENT_STATUS_LABELS)
    assert {p.channel for p in db.scalars(select(Payment))} <= set(CHANNEL_LABELS)
