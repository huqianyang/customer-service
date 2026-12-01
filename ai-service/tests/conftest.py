"""测试公共设置与夹具。

与 customer-service/tests/conftest.py 同样的三个关键设计：
    1. 所有测试和夹具共用同一个事件循环（session 级，pyproject 已配置）；
    2. 测试配置通过环境变量注入，且必须在 import 被测代码之前设置
       （``get_settings()`` 第一次调用就会读环境变量并缓存）；
    3. 接口测试用 httpx 的 ASGITransport 直接调用 app，不启动真实服务器。

真实大模型调用的测试（标记 ``@pytest.mark.llm``）只有在设置了 ``LLM_API_KEY``
环境变量时才会真正发请求；没有配置时自动跳过，这样没有 API Key 的人也能跑通整个测试套件。
"""

import asyncio
import os
import sys

# ───────── ① 先设环境变量，再导入被测代码 ─────────
os.environ["AI_DATABASE_URL"] = "postgresql+psycopg://customer_service:customer_service@127.0.0.1:5432/ai_customer_service_test"
os.environ["JWT_SECRET"] = "test-jwt-secret-for-ai-service-0123456789"
os.environ["INTERNAL_SERVICE_TOKEN"] = "test-internal-token"
os.environ["EDU_BASE_URL"] = "http://127.0.0.1:18001/api/v1"  # 指向测试里自己起的假 edu-service
os.environ.setdefault("LLM_PROVIDER", "deepseek")
os.environ.setdefault("LLM_MODEL", "deepseek-chat")
os.environ.setdefault("LLM_BASE_URL", "https://api.deepseek.com")
# 故意不在这里设置 LLM_API_KEY：pydantic-settings 的环境变量优先级高于 .env 文件，
# 不设置就会退回读 ai-service/.env——配置了真实 Key 时，标记为 @pytest.mark.llm 的测试会真的
# 发请求（见下面 has_real_llm_key）；没配置 Key 的人（比如 CI、别的开发者）运行同一套测试会自动跳过这些用例。

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import httpx
import psycopg
import pytest
import pytest_asyncio
from sqlalchemy import text

from atguigu.app.app import app
from atguigu.app.schemas import CurrentUser
from atguigu.common.settings import get_settings
from atguigu.infrastructure.db import async_engine
from atguigu.infrastructure.init_db import init_database

TEST_DB_NAME = "ai_customer_service_test"
ADMIN_DSN = "postgresql://customer_service:customer_service@127.0.0.1:5432/postgres"
TABLES = "agent_tool_calls, agent_traces, knowledge_chunks"

INTERNAL_HEADER = {"X-Internal-Service-Token": "test-internal-token"}


def auth_token(user_id: str = "user_001", role: str = "user") -> str:
    """用测试密钥签一个令牌（不经过 edu-service），返回原始 token 字符串。"""
    from datetime import UTC, datetime, timedelta

    import jwt

    payload = {"user_id": user_id, "role": role, "exp": datetime.now(UTC) + timedelta(hours=1)}
    return jwt.encode(payload, get_settings().jwt_secret, algorithm=get_settings().jwt_algorithm)


def auth_header(user_id: str = "user_001", role: str = "user") -> dict[str, str]:
    return {"Authorization": f"Bearer {auth_token(user_id, role)}"}


def make_user(user_id: str = "user_001", role: str = "user") -> CurrentUser:
    return CurrentUser(user_id=user_id, role=role, access_token=auth_token(user_id, role))


async def wait_until(predicate, timeout: float = 8.0, interval: float = 0.05):
    """反复执行异步断言函数，直到它返回真值或超时；返回最后一次的结果。"""
    deadline = asyncio.get_event_loop().time() + timeout
    result = await predicate()
    while not result and asyncio.get_event_loop().time() < deadline:
        await asyncio.sleep(interval)
        result = await predicate()
    return result


@pytest_asyncio.fixture(scope="session", autouse=True)
async def _database():
    """整个测试会话开始时：删除并重建测试库，建好全部表；结束时释放连接池。"""
    with psycopg.connect(ADMIN_DSN, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {TEST_DB_NAME} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {TEST_DB_NAME}")
    with psycopg.connect(ADMIN_DSN.replace("/postgres", f"/{TEST_DB_NAME}"), autocommit=True) as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")  # Vector(1024) 列需要这个扩展
    await init_database()
    yield
    await async_engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def _clean_tables(_database):
    """每个测试开始前清空全部表，保证用例之间互不影响。"""
    async with async_engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
    yield


@pytest_asyncio.fixture
async def session():
    """一个数据库会话，测试里直接造数据 / 查库验证结果。"""
    from atguigu.infrastructure.db import async_session_factory

    async with async_session_factory() as s:
        yield s


@pytest_asyncio.fixture
async def api():
    """直接调用 app 的 HTTP 客户端，不触发 lifespan（不会真的去构造 Agent）。"""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


def has_real_llm_key() -> bool:
    """是否配置了真实的大模型 API Key（真正决定 ``@pytest.mark.llm`` 测试要不要跳过）。"""
    return bool(get_settings().llm_api_key)


skip_without_llm_key = pytest.mark.skipif(
    not has_real_llm_key(), reason="未配置 LLM_API_KEY，跳过需要真实大模型的测试"
)
