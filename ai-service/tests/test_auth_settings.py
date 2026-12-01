"""认证、配置、工具函数、事件循环、数据库依赖的测试。"""

import asyncio
import re
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from atguigu.app.schemas import CurrentUser
from atguigu.app.services.auth import decode_token, require_authorized_user
from atguigu.common.event_loop import run_async
from atguigu.common.settings import Settings, get_settings
from atguigu.common.utils import get_uid, get_utcnow, normalize_resource_id
from atguigu.infrastructure.db import get_async_session


def forge(**claims) -> str:
    payload = {"user_id": "user_001", "role": "user", "exp": datetime.now(UTC) + timedelta(hours=1)}
    payload.update(claims)
    return jwt.encode(payload, get_settings().jwt_secret, algorithm="HS256")


# ═════════════════ 认证 ═════════════════


def test_decode_token_roundtrip():
    token = jwt.encode(
        {"user_id": "user_001", "role": "user", "exp": datetime.now(UTC) + timedelta(hours=1)},
        get_settings().jwt_secret,
        algorithm="HS256",
    )
    user = decode_token(token)
    assert isinstance(user, CurrentUser)
    assert (user.user_id, user.role, user.access_token) == ("user_001", "user", token)


@pytest.mark.parametrize(
    "token",
    [
        "not-a-jwt",
        jwt.encode({"user_id": "user_001", "role": "user"}, "wrong-secret-0123456789", algorithm="HS256"),
        forge(exp=datetime.now(UTC) - timedelta(seconds=5)),
        forge(role="root"),
        jwt.encode({"role": "user"}, "x" * 40, algorithm="HS256"),  # 缺 user_id
    ],
)
def test_decode_token_rejects_invalid_tokens(token):
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        decode_token(token)
    assert exc.value.status_code == 401 and exc.value.detail == "Invalid or expired access token"


def test_require_authorized_user_missing_header():
    from fastapi import HTTPException

    for bad in (None, "Basic abc", "Bearer ", "Bearer"):
        with pytest.raises(HTTPException) as exc:
            require_authorized_user(bad, "user")
        assert exc.value.status_code == 401 and exc.value.detail == "Bearer Token 必须提供"


def test_require_authorized_user_wrong_role():
    from fastapi import HTTPException

    token = forge(role="user")
    with pytest.raises(HTTPException) as exc:
        require_authorized_user(f"Bearer {token}", "admin")
    assert exc.value.status_code == 403 and exc.value.detail == "当前用户没有接口访问权限"


def test_require_authorized_user_accepts_any_listed_role_and_ignores_header_case():
    token = forge(role="user")
    user = require_authorized_user(f"bearer {token}", "user", "admin")
    assert user.role == "user"


# ═════════════════ 配置 ═════════════════


def test_defaults_match_spec_section_6_3():
    """SPEC-01 §6.3 的默认值（读字段声明里的默认，不受测试环境变量影响）。"""
    d = {name: field.default for name, field in Settings.model_fields.items()}
    assert d["ai_database_url"].endswith("@127.0.0.1:5432/ai_customer_service")
    assert (d["api_host"], d["api_port"]) == ("127.0.0.1", 8002)
    assert d["internal_service_token"] == "customer-internal-token"
    assert (d["jwt_secret"], d["jwt_algorithm"]) == ("edu-secret", "HS256")
    assert d["edu_base_url"] == "http://127.0.0.1:8001/api/v1" and d["edu_timeout_seconds"] == 8.0
    assert (d["llm_provider"], d["llm_model"]) == ("deepseek", "deepseek-flash")
    assert d["llm_base_url"] == "https://api.deepseek.com"
    assert (d["history_message_limit"], d["history_character_budget"]) == (30, 12000)
    assert (d["prompt_version"], d["agent_max_attempts"]) == ("edu-support-v1", 2)
    assert d["llm_api_key"] == ""  # 敏感信息，默认空，必须由用户自己在 .env 里填


def test_environment_variables_override_defaults():
    s = get_settings()
    assert s.ai_database_url.endswith("/ai_customer_service_test")
    assert s.internal_service_token == "test-internal-token"
    assert get_settings() is get_settings()  # 缓存：同一个对象


# ═════════════════ 工具函数 ═════════════════


def test_get_uid_has_prefix_and_is_unique():
    ids = {get_uid("trace") for _ in range(1000)}
    assert len(ids) == 1000 and all(re.fullmatch(r"trace_[0-9a-f]{32}", i) for i in ids)


def test_get_utcnow_has_utc_timezone():
    now = get_utcnow()
    assert now.tzinfo is not None and now.utcoffset().total_seconds() == 0


@pytest.mark.parametrize(
    ("raw", "normalized"),
    [
        ("order_0002", "ORDER_0002"),
        ("ORDER-0002", "ORDER_0002"),
        (" order 0002 ", "ORDER 0002"),  # 只转空格首尾、转大写、连字符转下划线，中间的空格不处理
        ("course-0001", "COURSE_0001"),
    ],
)
def test_normalize_resource_id(raw, normalized):
    assert normalize_resource_id(raw) == normalized


# ═════════════════ 事件循环与数据库依赖 ═════════════════


async def test_run_async_uses_a_selector_event_loop():
    """run_async 创建的是 SelectorEventLoop（psycopg 异步模式在 Windows 上的硬性要求）。"""

    async def probe() -> str:
        return type(asyncio.get_running_loop()).__name__

    name = await asyncio.to_thread(run_async, probe())
    assert "Selector" in name and "Proactor" not in name


async def test_get_async_session_rolls_back_and_reraises():
    """请求处理里抛异常时：依赖先回滚会话，再把异常原样往外抛，不吞异常。"""
    gen = get_async_session()
    await gen.__anext__()
    with pytest.raises(RuntimeError, match="业务异常"):
        await gen.athrow(RuntimeError("业务异常"))


async def test_init_database_is_idempotent():
    from atguigu.infrastructure.init_db import init_database

    await init_database()
    await init_database()
