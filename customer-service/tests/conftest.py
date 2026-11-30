"""测试公共设置与夹具。

对应 SPEC-06 §1：接口测试、链路测试都用**真实的 PostgreSQL 和 Redis**（本地 docker compose 起的那两个），
数据库用独立的测试库 ``customer_service_test``，Redis 用 1 号库，都不碰开发用的数据。
运行前提：``docker compose up -d postgres redis``。

三个关键设计：

1. **所有测试和夹具共用同一个事件循环**（pyproject 里 session 级循环配置）。
   数据库连接池、Redis 连接、后台 Worker、被测的 uvicorn 服务都挂在它上面，
   不会出现"attached to a different loop"。

2. **测试配置通过环境变量注入，而且必须在 import 被测代码之前**。
   ``get_settings()`` 第一次调用时读环境变量并缓存，所以本文件最前面先设置环境变量，再导入 atguigu。

3. **两类测试**：
   · 接口测试：用 httpx 的 ASGITransport 直接调用 app（不启动服务器、不触发 lifespan，所以两个 Worker
     不会自动运行），需要 Worker 动作时测试里手动调用，行为完全可控；
   · 链路测试（test_flow.py）：在测试进程里启动真实的 uvicorn 服务（customer-service + mock AI），
     lifespan 会真的启动两个 Worker，用 HTTP + WebSocket 客户端像真实前端那样操作。
"""

import asyncio
import os
import sys

# ───────── ① 先设环境变量，再导入被测代码 ─────────
os.environ["DATABASE_URL"] = "postgresql+psycopg://customer_service:customer_service@127.0.0.1:5432/customer_service_test"
os.environ["REDIS_URL"] = "redis://127.0.0.1:6379/1"
os.environ["JWT_SECRET"] = "test-jwt-secret-for-customer-service-0123456789"
os.environ["INTERNAL_SERVICE_TOKEN"] = "test-internal-token"
os.environ["AI_SERVICE_URL"] = "http://127.0.0.1:18002"  # 链路测试里 mock AI 监听的端口
os.environ["AI_WORKER_RETRY_DELAY_SECONDS"] = "1"  # 重试等待从默认 2 秒缩短到 1 秒，让失败重试的测试快一些
os.environ["AI_TIMEOUT_SECONDS"] = "10"

# psycopg 的异步模式不支持 Windows 默认的 ProactorEventLoop，必须用 selector 循环（见 common/event_loop.py）
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import httpx
import psycopg
import pytest_asyncio
import uvicorn
from sqlalchemy import text

from atguigu.app.app import app
from atguigu.app.schemas import CurrentUser
from atguigu.app.services.auth import encode_token
from atguigu.infrastructure.db import async_engine, async_session_factory
from atguigu.infrastructure.init_db import init_database
from atguigu.mock_ai.app import app as mock_ai_app

TEST_DB_NAME = "customer_service_test"
ADMIN_DSN = "postgresql://customer_service:customer_service@127.0.0.1:5432/postgres"

# 链路测试里被测服务和 mock AI 的端口（固定，避免和本机开发服务冲突用了 18xxx）
APP_PORT = 18000
MOCK_AI_PORT = 18002

TABLES = "realtime_events, handoffs, conversation_turns, messages, conversations"


def auth(user_id: str = "user_001", role: str = "user") -> dict[str, str]:
    """生成带 Authorization 头的字典，测试里直接 ``headers=auth("agent_001", "staff")`` 使用。"""
    token = encode_token(CurrentUser(user_id=user_id, role=role), expires_minutes=60)
    return {"Authorization": f"Bearer {token}"}


async def wait_until(predicate, timeout: float = 8.0, interval: float = 0.05):
    """反复执行异步断言函数 predicate，直到它返回真值或超时。返回最后一次的结果。

    用来等"后台 Worker 异步完成的事"（AI 回复入库、事件被发布……），比固定 sleep 又快又稳。
    """
    deadline = asyncio.get_event_loop().time() + timeout
    result = await predicate()
    while not result and asyncio.get_event_loop().time() < deadline:
        await asyncio.sleep(interval)
        result = await predicate()
    return result


@pytest_asyncio.fixture(scope="session", autouse=True)
async def _database():
    """整个测试会话开始时：删除并重建测试库，建好全部表；结束时释放连接池。"""
    # DROP / CREATE DATABASE 不能在事务里执行，所以 autocommit；WITH (FORCE) 踢掉上次异常退出残留的连接
    with psycopg.connect(ADMIN_DSN, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {TEST_DB_NAME} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {TEST_DB_NAME}")
    await init_database()
    yield
    await async_engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def _clean_tables(_database):
    """每个测试开始前清空全部表（并让自增 id 从头开始），保证用例之间互不影响。"""
    async with async_engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
    yield


@pytest_asyncio.fixture
async def session():
    """一个数据库会话，测试里直接查库验证结果。"""
    async with async_session_factory() as s:
        yield s


@pytest_asyncio.fixture
async def api():
    """直接调用 app 的 HTTP 客户端（不启动服务器、不触发 lifespan，所以后台 Worker 不会运行）。"""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


class LiveServers:
    """链路测试用：持有被测服务的地址和后台任务。"""

    http_url = f"http://127.0.0.1:{APP_PORT}"
    ws_url = f"ws://127.0.0.1:{APP_PORT}/api/v1/realtime"
    app = app

    def __init__(self, http: httpx.AsyncClient):
        self.http = http


async def _start_uvicorn(application, port: int) -> tuple[uvicorn.Server, asyncio.Task]:
    """在当前事件循环里启动一个 uvicorn 服务，等到它真正开始监听再返回。"""
    server = uvicorn.Server(
        uvicorn.Config(application, host="127.0.0.1", port=port, loop="none", log_level="warning")
    )
    task = asyncio.create_task(server.serve())
    for _ in range(200):  # 最多等 10 秒
        if server.started:
            return server, task
        if task.done():  # 启动失败（比如端口被占用），把异常抛出来
            task.result()
        await asyncio.sleep(0.05)
    raise RuntimeError(f"服务在端口 {port} 上没有启动")


@pytest_asyncio.fixture
async def live():
    """启动真实的 customer-service（含两个 Worker）和 mock AI，测试结束后关闭。

    customer-service 的 lifespan 会建表并启动 AI Worker 和 Realtime Worker，
    所以这里的行为和真实部署一致。每个测试一套全新的服务，互不影响。
    """
    mock_server, mock_task = await _start_uvicorn(mock_ai_app, MOCK_AI_PORT)
    app_server, app_task = await _start_uvicorn(app, APP_PORT)
    async with httpx.AsyncClient(base_url=LiveServers.http_url, trust_env=False) as client:
        yield LiveServers(client)
    for server, task in ((app_server, app_task), (mock_server, mock_task)):
        server.should_exit = True
        await task
