"""幂等工具 ``run_idempotent`` 的单元测试（SPEC-02 §0.3）。

不经过 HTTP，直接用 ``db`` 夹具的会话调用，覆盖各条分支，包括真实请求里很难稳定复现的
"并发时抢写同一个 key"。接口层的幂等行为（取消订单）在 test_orders.py 里验证。
"""

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from edu_service.common import idempotency
from edu_service.common.idempotency import run_idempotent
from edu_service.models import IdempotencyRecord


def count(db) -> int:
    return db.scalar(select(func.count()).select_from(IdempotencyRecord))


class Counter:
    """一个会数自己被调用了几次的 action：用来证明"重复请求没有再执行业务"。"""

    def __init__(self, result):
        self.calls = 0
        self.result = result

    def __call__(self):
        self.calls += 1
        return self.result


def call(db, action, key="k-1", user="user_001", op="cancel_order:ORDER_0007"):
    return run_idempotent(db, key=key, user_id=user, operation=op, action=action)


def test_without_key_executes_every_time_and_records_nothing(db):
    """没带 key：每次都执行，不写幂等记录。"""
    action = Counter({"n": 1})
    call(db, action, key=None)
    call(db, action, key=None)
    assert action.calls == 2 and count(db) == 0


def test_first_call_executes_and_stores_response(db):
    """第一次带 key：执行业务，并把完整响应存进 idempotency_records。"""
    action = Counter({"success": True, "code": "OK", "data": {"x": 1}})
    assert call(db, action) == action.result
    rec = db.get(IdempotencyRecord, "k-1")
    assert (rec.user_id, rec.operation) == ("user_001", "cancel_order:ORDER_0007")
    assert rec.response == action.result and action.calls == 1


def test_replay_returns_first_result_without_executing(db):
    """同一个 key 再来：不再执行，原样返回第一次的响应——即使这次的 action 本来会返回不同结果。"""
    first = Counter({"code": "OK"})
    second = Counter({"code": "ALREADY_CANCELLED"})
    assert call(db, first) == {"code": "OK"}
    assert call(db, second) == {"code": "OK"}
    assert second.calls == 0 and count(db) == 1


def test_business_failure_is_also_replayed(db):
    """第一次是业务失败（success=false）也会被记录，重试得到同样的失败。"""
    failure = {"success": False, "code": "ORDER_NOT_CANCELLABLE"}
    call(db, Counter(failure))
    assert call(db, Counter({"success": True})) == failure


@pytest.mark.parametrize(
    ("user", "op"),
    [
        ("user_002", "cancel_order:ORDER_0007"),  # 别的用户拿同一个 key
        ("user_001", "cancel_order:ORDER_0002"),  # 同一个 key 取消另一个订单
        ("user_001", "create_refund_request:ITEM_0021"),  # 同一个 key 做另一种操作
    ],
)
def test_key_reuse_for_other_user_or_operation_is_409(db, user, op):
    """同一个 key 被另一个用户 / 另一个目标 / 另一种操作使用 → 409，且不执行业务、不覆盖原记录。"""
    call(db, Counter({"code": "OK"}))
    action = Counter({"code": "OK"})
    with pytest.raises(HTTPException) as exc:
        call(db, action, user=user, op=op)
    assert exc.value.status_code == 409 and "Idempotency-Key" in exc.value.detail
    assert action.calls == 0 and count(db) == 1


def test_concurrent_race_loser_reuses_winner_result(db, monkeypatch):
    """并发抢写：两个相同 key 的请求同时到达，都先查不到记录；输的一方写记录时主键冲突，
    应当放弃自己的结果、改为返回赢家存下的响应。

    模拟方式：先写入"赢家"的记录，再让第一次查询（_find_record）假装查不到，第二次（冲突后）查到真实记录。
    """
    call(db, Counter({"code": "WINNER"}))  # 赢家已提交
    real_find = idempotency._find_record
    lookups = []

    def fake_find(session, key):
        lookups.append(key)
        return None if len(lookups) == 1 else real_find(session, key)

    monkeypatch.setattr(idempotency, "_find_record", fake_find)
    loser = Counter({"code": "LOSER"})
    assert call(db, loser) == {"code": "WINNER"}
    assert loser.calls == 1  # 输家确实执行过一次（并发时无法避免），但它的结果没有被采用
    assert count(db) == 1 and db.get(IdempotencyRecord, "k-1").response == {"code": "WINNER"}


def test_concurrent_race_with_different_user_is_409(db, monkeypatch):
    """并发抢写时，赢家其实是另一个用户（或另一个操作）：输家得到 409，而不是别人的结果。"""
    call(db, Counter({"code": "WINNER"}), user="user_002")
    real_find = idempotency._find_record
    lookups = []

    def fake_find(session, key):
        lookups.append(key)
        return None if len(lookups) == 1 else real_find(session, key)

    monkeypatch.setattr(idempotency, "_find_record", fake_find)
    with pytest.raises(HTTPException) as exc:
        call(db, Counter({"code": "LOSER"}), user="user_001")
    assert exc.value.status_code == 409
