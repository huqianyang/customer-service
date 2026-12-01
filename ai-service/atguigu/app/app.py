"""ai-service 的 FastAPI 应用：建表、构造 Agent、挂中间件和路由。

对应 SPEC：SPEC-01 §4.3（单事件循环由 main.py 负责）、§7.3（健康检查）。
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from atguigu.agent.agent import build_agent
from atguigu.app.routers import admin, run
from atguigu.common.settings import get_settings
from atguigu.infrastructure.init_db import init_database


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """启动时建表并构造 Agent；Agent 实例挂在 ``app.state`` 上，整个进程生命周期内复用。"""
    await init_database()
    app.state.agent = build_agent()
    yield


app = FastAPI(title="ai-service", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health() -> dict[str, str]:
    """健康检查（SPEC-01 §7.3）。"""
    return {"status": "ok", "service": "ai-service"}


app.include_router(run.router)
app.include_router(admin.router)
