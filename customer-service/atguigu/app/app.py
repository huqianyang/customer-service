"""customer-service 的 FastAPI 应用：创建 app、启动后台 Worker、挂中间件和路由。

在整体架构里的位置：
    customer-service（:8000）负责对话：会话、AI 处理轮次、转人工、实时推送。
    它不知道课程、订单是什么（那是 edu-service 的事），只把学员的话交给 ai-service，再把回复推回去。

对应 SPEC：SPEC-01 §4.3（单事件循环、Worker 在 lifespan 里 create_task）、§7.3（健康检查）。

启动方式：``uv run python -m atguigu.main``（见 main.py，自建事件循环）。
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from atguigu.app.routers import admin, chat, realtime
from atguigu.app.worker.ai import ai_worker
from atguigu.app.worker.realtime import realtime_worker
from atguigu.common.settings import get_settings
from atguigu.infrastructure.init_db import init_database

logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """应用生命周期：``yield`` 之前在启动时执行，之后在关闭时执行。

    启动：
      1. 建表（幂等，表已存在就跳过），这样容器首次启动不需要单独的初始化步骤；
      2. 把两个 Worker 作为后台任务启动——它们和 Web 请求跑在**同一个事件循环**里（SPEC-01 §4.3）。
    关闭：取消两个任务并等它们退出，避免进程退出时留下"任务被销毁但还没结束"的警告。
    任务保存在 ``app.state.workers``，测试里可以据此停掉 / 重启某个 Worker。
    """
    await init_database()
    app.state.workers = {
        "ai": asyncio.create_task(ai_worker.start(), name="ai-worker"),
        "realtime": asyncio.create_task(realtime_worker.start(), name="realtime-worker"),
    }
    try:
        yield
    finally:
        tasks = list(app.state.workers.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(title="customer-service", version="1.0.0", lifespan=lifespan)

# 跨域（CORS）：浏览器里 5173 / 5174 的前端页面访问 8000 属于跨域，
# 必须由服务端在响应头里声明"允许这个来源"，否则浏览器会拦截。
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_credentials=True,  # 允许带认证信息（Authorization 头）
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health() -> dict[str, str]:
    """健康检查（SPEC-01 §7.3）：容器编排、部署脚本用它判断服务是否起来了。"""
    return {"status": "ok", "service": "customer-service"}


app.include_router(chat.router)
app.include_router(admin.router)
app.include_router(realtime.router)
