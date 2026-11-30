"""基础设施测试：启动流程（lifespan）、服务入口、数据库会话依赖、时钟、重置命令行、几个边界分支。

这些代码在业务接口测试里碰不到（接口测试用的是替换过的数据库依赖、不触发 lifespan），
但服务真正启动时每一行都会走，所以单独测一遍，避免"测试全绿、一启动就挂"。
"""

import sys
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

import edu_service.main as main_module
from edu_service import database, server
from edu_service.common import idempotency
from edu_service.common.clock import CST, get_now, iso, today_of
from edu_service.common.config import Settings, get_settings
from edu_service.common.idempotency import run_idempotent
from edu_service.common.refund_facts import build_refund_facts
from edu_service.database import init_db
from edu_service.models import Course, IdempotencyRecord, Order, User
from edu_service.routers.orders import build_order_payloads
from edu_service.seed import reset as reset_module
from tests.conftest import SEED_TODAY

# ═════════════════ 启动流程（lifespan） ═════════════════


def test_lifespan_creates_tables_and_seeds_once(scratch_engine, monkeypatch):
    """服务启动时：建表 + 导入种子；再启动一次不会重复导入。

    ``with TestClient(app)`` 会触发 lifespan。这里把 main 里用到的建表函数和会话工厂换成指向
    空库的版本，所以不会动开发库 edu。第一次启动后 /health 可用、库里有种子；
    第二次启动（模拟重启）课程数量不变。
    """
    factory = sessionmaker(bind=scratch_engine)
    monkeypatch.setattr(main_module, "init_db", lambda: init_db(scratch_engine))
    monkeypatch.setattr(main_module, "SessionLocal", factory)

    for _ in range(2):  # 启动两次
        with TestClient(main_module.create_app()) as client:
            assert client.get("/health").json() == {"status": "ok", "service": "edu-service"}
        with Session(scratch_engine) as db:
            assert db.scalar(select(func.count()).select_from(Course)) == 219
            assert db.scalar(select(func.count()).select_from(User)) == 4


# ═════════════════ 服务入口与数据库会话依赖 ═════════════════


def test_server_main_passes_configured_host_and_port(monkeypatch):
    """server.main 用配置里的地址和端口启动 uvicorn，传的是"模块路径:变量名"字符串（便于热重载）。"""
    captured = {}
    monkeypatch.setattr(server.uvicorn, "run", lambda *args, **kwargs: captured.update(args=args, kwargs=kwargs))
    server.main()
    s = get_settings()
    assert captured["args"] == ("edu_service.main:app",)
    assert captured["kwargs"] == {"host": s.api_host, "port": s.api_port}
    assert (s.api_host, s.api_port) == ("127.0.0.1", 8001)  # 默认只监听本机 8001


def test_get_db_yields_a_session_and_closes_it(monkeypatch):
    """get_db 依赖：yield 出一个会话，用完后关闭（归还连接池）。"""
    closed = []

    class FakeSession:
        def close(self):
            closed.append(True)

    monkeypatch.setattr(database, "SessionLocal", FakeSession)
    gen = database.get_db()
    session = next(gen)
    assert isinstance(session, FakeSession) and not closed
    with pytest.raises(StopIteration):
        next(gen)
    assert closed == [True]


def test_get_db_closes_even_when_handler_raises(monkeypatch):
    """路由处理抛异常时，会话同样被关闭（finally 保证连接不泄漏）。"""
    closed = []

    class FakeSession:
        def close(self):
            closed.append(True)

    monkeypatch.setattr(database, "SessionLocal", FakeSession)
    gen = database.get_db()
    next(gen)
    with pytest.raises(RuntimeError):
        gen.throw(RuntimeError("路由里出错了"))
    assert closed == [True]


# ═════════════════ 配置与时钟 ═════════════════


def test_settings_defaults_match_spec():
    """SPEC-01 §6.1 的默认值：库连接串、JWT 密钥与算法、造数种子、CORS 来源、监听地址。"""
    s = Settings(_env_file=None)  # 不读 .env，只看代码里的默认值
    assert s.edu_database_url == "postgresql+psycopg://customer_service:customer_service@127.0.0.1:5432/edu"
    assert (s.jwt_secret, s.jwt_algorithm, s.seed_random) == ("edu-secret", "HS256", 20261128)
    assert s.cors_origins == ["http://localhost:5173", "http://localhost:5174"]
    assert (s.api_host, s.api_port) == ("127.0.0.1", 8001)


def test_settings_read_environment_variables(monkeypatch):
    """环境变量优先于默认值（部署时用它改密钥、库地址、监听地址）；变量名不区分大小写，JSON 数组能解析。"""
    monkeypatch.setenv("EDU_DATABASE_URL", "postgresql+psycopg://u:p@db:5432/x")
    monkeypatch.setenv("JWT_SECRET", "a-long-production-secret-at-least-32-bytes")
    monkeypatch.setenv("API_HOST", "0.0.0.0")
    monkeypatch.setenv("CORS_ORIGINS", '["http://example.com"]')
    s = Settings(_env_file=None)
    assert s.edu_database_url.endswith("@db:5432/x") and s.api_host == "0.0.0.0"
    assert s.jwt_secret.startswith("a-long-production") and s.cors_origins == ["http://example.com"]


def test_get_settings_is_cached():
    """get_settings 只构造一次，每次返回同一个对象。"""
    assert get_settings() is get_settings()


def test_clock_helpers():
    """时钟：get_now 返回带北京时区的当前时间；iso 输出 +08:00；today_of 按北京时间取日期（UTC 16:30 已是次日）。"""
    now = get_now()
    assert now.utcoffset() == timedelta(hours=8)
    assert abs((datetime.now(CST) - now).total_seconds()) < 5
    assert iso(None) is None
    assert iso(datetime(2026, 11, 28, 4, 0, tzinfo=CST)) == "2026-11-28T04:00:00+08:00"
    from datetime import UTC

    late_utc = datetime(2026, 11, 28, 16, 30, tzinfo=UTC)  # 北京时间已是 11-29 00:30
    assert today_of(late_utc) == date(2026, 11, 29)
    assert iso(late_utc) == "2026-11-29T00:30:00+08:00"


# ═════════════════ 重置命令行 ═════════════════


def test_reset_cli_with_yes_runs_reset(monkeypatch, capsys):
    """命令行带 --yes（和 --today）：调用重置函数并打印导入统计；不带日期时 today 为 None（用当天）。"""
    calls = []
    monkeypatch.setattr(
        reset_module, "reset_demo_data", lambda engine=None, today=None: calls.append(today) or {"courses": 219, "orders": 8}
    )
    monkeypatch.setattr(sys, "argv", ["reset", "--yes", "--today", "2026-11-28"])
    reset_module.main()
    monkeypatch.setattr(sys, "argv", ["reset", "--yes"])
    reset_module.main()
    assert calls == [SEED_TODAY, None]
    out = capsys.readouterr().out
    assert "已重建" in out and "courses: 219" in out and "orders: 8" in out


# ═════════════════ 边界分支 ═════════════════


def test_empty_inputs_return_empty_results(db):
    """空输入不查库、不报错：没有明细时事实字典为空；没有订单时订单列表为空。"""
    assert build_refund_facts(db, [], get_now()) == {}
    assert build_order_payloads(db, [], get_now()) == []


def test_idempotency_unexplained_conflict_is_reraised(db, monkeypatch):
    """写幂等记录时冲突，但回头又查不到对方的记录：说明冲突不是"key 被抢先使用"，
    是别的约束出了问题——不能假装成功，原样抛出 IntegrityError。"""
    db.add(IdempotencyRecord(key="dup", user_id="user_001", operation="op:1", response={}))
    db.flush()
    monkeypatch.setattr(idempotency, "_find_record", lambda session, key: None)
    with pytest.raises(IntegrityError):
        run_idempotent(db, key="dup", user_id="user_001", operation="op:1", action=lambda: {"ok": True})


def test_order_cancel_leaves_other_orders_untouched(write_client, db):
    """取消一个订单只影响它自己：其他订单状态不变（防止批量更新写错范围）。"""
    token = write_client.post(
        "/api/v1/auth/demo-token", json={"user_id": "user_001", "role": "user"}
    ).json()["access_token"]
    write_client.post("/api/v1/orders/ORDER_0007/cancel", headers={"Authorization": f"Bearer {token}"})
    statuses = {o.id: o.order_status for o in db.scalars(select(Order))}
    assert statuses["ORDER_0007"] == "cancelled"
    assert {k: v for k, v in statuses.items() if k != "ORDER_0007"} == {
        "ORDER_0001": "paid", "ORDER_0002": "paid", "ORDER_0003": "refunded", "ORDER_0004": "completed",
        "ORDER_0005": "paid", "ORDER_0006": "paid", "ORDER_0101": "paid",
    }  # fmt: skip
