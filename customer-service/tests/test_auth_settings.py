"""认证、配置、工具函数、事件循环、启动入口、数据库依赖的测试。

这些是"地基"：认证错了所有接口都不安全；配置默认值错了部署就连不上；事件循环选错 Windows 上直接起不来。
"""

import asyncio
import re
from datetime import UTC, datetime, timedelta

import jwt
import pytest

import atguigu.main as main_module
from atguigu.app.schemas import CurrentUser
from atguigu.app.services.auth import decode_token, encode_token, require_authorized_user
from atguigu.common.event_loop import run_async
from atguigu.common.settings import Settings, get_settings
from atguigu.common.utils import CST, get_uid, get_utcnow, iso
from atguigu.infrastructure.db import async_session_factory, get_async_session
from atguigu.infrastructure.init_db import init_database
from tests.conftest import auth

HISTORY = "/api/v1/chat/history"  # 一个需要学员身份的接口，用来试各种令牌


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def forge(**claims) -> str:
    """用测试密钥签一个令牌；claims 不传的默认字段用学员 user_001、一小时后过期。"""
    payload = {"user_id": "user_001", "role": "user", "exp": datetime.now(UTC) + timedelta(hours=1)}
    payload.update(claims)
    return jwt.encode(payload, get_settings().jwt_secret, algorithm="HS256")


# ═════════════════ 认证 ═════════════════


async def test_missing_or_malformed_authorization_is_401(api):
    """没带令牌、不是 Bearer、Bearer 后是空的 → 401，提示"Bearer Token 必须提供"（SPEC-02 §0.1）。"""
    for headers in ({}, {"Authorization": "Basic abc"}, {"Authorization": "Bearer "}, {"Authorization": "Bearer"}):
        r = await api.get(HISTORY, headers=headers)
        assert r.status_code == 401 and r.json() == {"detail": "Bearer Token 必须提供"}, headers


@pytest.mark.parametrize(
    "token",
    [
        "not-a-jwt",
        jwt.encode({"user_id": "user_001", "role": "user"}, "wrong-secret-0123456789-0123456789", algorithm="HS256"),
        forge(exp=datetime.now(UTC) - timedelta(seconds=5)),  # 已过期
        forge(role="root"),  # 角色不在三种之内
        jwt.encode({"role": "user"}, "x" * 40, algorithm="HS256"),  # 缺 user_id 且签名不对
    ],
)
async def test_invalid_tokens_are_401(api, token):
    """乱码、签名不对、已过期、角色非法的令牌 → 401（老师版没捕获 jwt 异常，会变成 500）。"""
    r = await api.get(HISTORY, headers=bearer(token))
    assert r.status_code == 401 and r.json() == {"detail": "Invalid or expired access token"}


async def test_token_missing_user_id_is_401(api):
    """签名正确但 payload 缺 user_id → 校验失败 401（不是 500）。"""
    token = jwt.encode({"role": "user", "exp": datetime.now(UTC) + timedelta(hours=1)}, get_settings().jwt_secret, algorithm="HS256")
    assert (await api.get(HISTORY, headers=bearer(token))).status_code == 401


async def test_wrong_role_is_403(api):
    """令牌有效但角色不符 → 403，提示"当前用户没有接口访问权限"。"""
    r = await api.get(HISTORY, headers=auth("agent_001", "staff"))
    assert r.status_code == 403 and r.json() == {"detail": "当前用户没有接口访问权限"}


def test_encode_decode_roundtrip_and_short_expiry():
    """签发再解析得到同一个人；默认有效期 10 分钟（给 AI Worker 的短期令牌）。"""
    user = CurrentUser(user_id="user_007", role="user")
    token = encode_token(user)
    assert decode_token(token) == user
    exp = jwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"])["exp"]
    assert 9 * 60 < exp - get_utcnow().timestamp() <= 10 * 60


def test_require_authorized_user_accepts_any_listed_role():
    """require_authorized_user 支持多个允许的角色。"""
    header = f"Bearer {forge(role='staff', user_id='agent_001')}"
    assert require_authorized_user(header, "staff", "admin").user_id == "agent_001"
    assert require_authorized_user(header.replace("Bearer", "bearer"), "staff").role == "staff"  # 大小写不敏感


# ═════════════════ 配置 ═════════════════


def test_defaults_match_spec_section_6_2():
    """SPEC-01 §6.2 的默认值（读字段声明里的默认，不受测试环境变量影响）。

    重点：端口是 8000（老师代码是 8001，会和业务服务冲突）；Redis 地址是配置项而不是写死的 IP。
    """
    d = {name: field.default for name, field in Settings.model_fields.items()}
    assert d["database_url"].endswith("@127.0.0.1:5432/customer_service")
    assert d["redis_url"] == "redis://127.0.0.1:6379/0"
    assert (d["api_host"], d["api_port"]) == ("127.0.0.1", 8000)
    assert (d["jwt_secret"], d["jwt_algorithm"]) == ("edu-secret", "HS256")
    assert d["internal_service_token"] == "customer-internal-token"
    assert d["cors_origins"] == ["http://localhost:5173", "http://localhost:5174"]
    assert d["conversation_idle_timeout_minutes"] == 30
    assert d["message_merge_delay_ms"] == 800
    assert d["ai_service_url"] == "http://127.0.0.1:8002"
    assert (d["ai_worker_poll_interval_ms"], d["ai_timeout_seconds"]) == (100, 30)
    assert (d["ai_worker_max_attempts"], d["ai_worker_retry_delay_seconds"]) == (3, 2)
    assert d["db_echo"] is False  # 老师代码写死了开启，生产里会刷屏
    assert not re.search(r"\d+\.\d+\.\d+\.\d+", d["redis_url"].replace("127.0.0.1", ""))  # 没有写死的外网 IP


def test_environment_variables_override_defaults():
    """环境变量优先于默认值：conftest 设置的测试配置确实生效。"""
    s = get_settings()
    assert s.database_url.endswith("/customer_service_test")
    assert s.redis_url.endswith("/1") and s.internal_service_token == "test-internal-token"
    assert get_settings() is get_settings()  # 缓存：同一个对象


# ═════════════════ 工具函数 ═════════════════


def test_get_uid_has_prefix_and_is_unique():
    ids = {get_uid("msg") for _ in range(1000)}
    assert len(ids) == 1000 and all(re.fullmatch(r"msg_[0-9a-f]{32}", i) for i in ids)


def test_iso_outputs_beijing_time():
    """iso 输出北京时间 +08:00；None 原样返回；UTC 的 16:30 是北京时间次日 00:30。"""
    assert iso(None) is None
    assert iso(datetime(2026, 11, 28, 16, 30, tzinfo=UTC)) == "2026-11-29T00:30:00+08:00"
    assert iso(datetime(2026, 11, 28, 4, 0, tzinfo=CST)) == "2026-11-28T04:00:00+08:00"


# ═════════════════ 事件循环、入口、数据库 ═════════════════


async def test_run_async_uses_a_selector_event_loop():
    """run_async 创建的是 SelectorEventLoop（psycopg 异步模式在 Windows 上的硬性要求），并返回协程的结果。
    在线程里跑，因为 asyncio.run 不能在已有事件循环的线程里嵌套调用。"""

    async def probe() -> str:
        return type(asyncio.get_running_loop()).__name__

    name = await asyncio.to_thread(run_async, probe())
    assert "Selector" in name and "Proactor" not in name


async def test_start_uvicorn_runs_inside_our_event_loop(monkeypatch):
    """启动入口：以 loop="none" 让 uvicorn 在我们自己的事件循环里跑（SPEC-01 §4.3），
    地址端口来自配置，应用路径是 atguigu.app.app:app。"""
    captured = {}

    class FakeServer:
        def __init__(self, config):
            captured["config"] = config

        async def serve(self):
            captured["served"] = True

    monkeypatch.setattr(main_module.uvicorn, "Server", FakeServer)
    await main_module.start_uvicorn()
    config = captured["config"]
    assert captured["served"] is True
    assert (config.app, config.loop) == ("atguigu.app.app:app", "none")
    assert (config.host, config.port) == (get_settings().api_host, get_settings().api_port)


async def test_init_database_is_idempotent():
    """建表可以重复执行（服务每次启动都会跑一遍），已有的表不受影响。"""
    await init_database()
    await init_database()


async def test_get_async_session_rolls_back_and_reraises():
    """请求处理里抛异常时：依赖先回滚会话，再把异常原样往外抛（交给 FastAPI 转成 HTTP 响应），不吞异常。"""
    gen = get_async_session()
    session = await gen.__anext__()
    assert session.in_transaction() is False
    with pytest.raises(RuntimeError, match="业务异常"):
        await gen.athrow(RuntimeError("业务异常"))


async def test_session_factory_does_not_expire_objects_on_commit(session):
    """expire_on_commit=False：提交后对象属性仍可读，不会触发异步下的隐式查询（MissingGreenlet）。"""
    from atguigu.app.models.models import Conversation

    async with async_session_factory() as s:
        conv = Conversation(id=get_uid("conv"), user_id="user_001", mode="AI")
        s.add(conv)
        await s.commit()
        assert conv.user_id == "user_001"  # 提交后直接读，不报错
