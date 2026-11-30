"""edu-service 的 FastAPI 应用入口：创建 app、挂中间件、挂异常处理器、挂路由。

在整体架构里的位置：
    edu-service 是"业务服务"（:8001），是课程、订单、退费、工单等数据的唯一来源。
    学员端 / 管理端前端直接调它；ai-service 的工具也通过它查业务数据（AI 只读）。

对应 SPEC：SPEC-01 §6.1 / §7.3（健康检查）、SPEC-02 §0.2 与 §4（统一返回体、VALIDATION_ERROR、
          INTERNAL_ERROR）、开发计划 M1.1。

启动方式：``uv run python -m edu_service.server``（见 server.py），或
          ``uvicorn edu_service.main:app``。
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from edu_service.common.config import get_settings
from edu_service.common.result import fail
from edu_service.database import SessionLocal, init_db
from edu_service.routers import admin, auth, courses, me, orders, refunds, tickets
from edu_service.seed import seed_demo_data

logger = logging.getLogger("edu_service")

API_PREFIX = "/api/v1"
# 这三类路径不使用统一返回体，错误保持 FastAPI 默认格式（SPEC-02 §0.2）：
#   auth  登录接口；demo  登录页的账号列表；admin  管理端汇总。
# 其余 /api/v1 下的业务接口一律用统一返回体。
PLAIN_PREFIXES = (f"{API_PREFIX}/auth", f"{API_PREFIX}/demo", f"{API_PREFIX}/admin")


def is_business_path(path: str) -> bool:
    """判断请求路径是否属于"使用统一返回体"的业务接口。

    规则：以 /api/v1 开头，且不在 PLAIN_PREFIXES 里。
    ``/health``、``/docs`` 等不以 /api/v1 开头的路径返回 False，保持框架默认行为。
    """
    return path.startswith(API_PREFIX) and not path.startswith(PLAIN_PREFIXES)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期：``yield`` 之前在启动时执行，``yield`` 之后在关闭时执行。

    启动时依次做两件事：
      1. 建表（幂等，表已存在就跳过）；
      2. 导入演示种子数据（库里已有数据则跳过，所以重启不会重复导入）。
    注意：测试里用 ``TestClient(app)`` 而不加 ``with`` 时不会触发 lifespan，
    所以测试不会误动真实的 edu 库。
    """
    init_db()
    with SessionLocal() as db:
        seed_demo_data(db)
    yield


def create_app() -> FastAPI:
    """应用工厂：每次调用返回一个全新的 FastAPI 实例。

    为什么用工厂而不是直接写全局 app：测试里需要给每个用例造一个干净的 app，
    再往上挂临时路由、替换依赖，互相不污染。模块底部的 ``app = create_app()`` 供 uvicorn 使用。
    """
    settings = get_settings()
    app = FastAPI(title="edu-service", version="1.0.0", lifespan=lifespan)

    # CORS（跨域资源共享）：浏览器里 5173 / 5174 的前端页面去请求 8001 的接口属于跨域，
    # 必须由服务端在响应头里声明"允许这个来源"，否则浏览器会拦截。
    # 只放行配置里列出的来源，不用 "*"，因为我们还允许携带凭证（allow_credentials）。
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        """请求参数校验失败（FastAPI 默认返回 HTTP 422）时的处理。

        业务接口：转成 HTTP 200 + ``{success: false, code: "VALIDATION_ERROR", ...}``，
                  这样 AI 工具层看到的永远是统一结构（SPEC-02 §4）。
        其他接口：保持 422 + ``{"detail": [...]}`` 的默认格式。
        """
        # exc.errors() 里可能带有无法直接转 JSON 的对象（如 ValueError 实例），
        # 先用 jsonable_encoder 转成可序列化的结构，异常对象用 str 兜底。
        errors = jsonable_encoder(exc.errors(), custom_encoder={Exception: str})
        if not is_business_path(request.url.path):
            return JSONResponse(status_code=422, content={"detail": errors})
        # loc 形如 ["body", "count"]，去掉 body/query/path 前缀，只留字段名，拼进 message 给人看
        fields = "、".join(
            ".".join(str(p) for p in e["loc"] if p not in ("body", "query", "path"))
            for e in errors
        )
        return JSONResponse(
            content=fail("VALIDATION_ERROR", f"请求参数不合法：{fields}", {"errors": errors})
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception):
        """兜底：任何没被捕获的异常都会走到这里，避免把堆栈信息暴露给调用方。

        业务接口：HTTP 200 + ``INTERNAL_ERROR``，``retryable=true``（服务端临时错误，值得重试）。
        其他接口：普通 HTTP 500。
        完整的堆栈只写进服务端日志（logger.exception 会自动附带堆栈），方便排查。
        """
        logger.exception("未处理的异常: %s %s", request.method, request.url.path)
        if not is_business_path(request.url.path):
            return JSONResponse(status_code=500, content={"detail": "Internal Server Error"})
        return JSONResponse(
            content=fail("INTERNAL_ERROR", "服务内部错误，请稍后重试", retryable=True)
        )

    @app.get("/health")
    def health():
        """健康检查（SPEC-01 §7.3）：容器编排、部署脚本用它判断服务是否起来了。"""
        return {"status": "ok", "service": "edu-service"}

    # 挂载路由。后续模块的 courses / me / orders / refunds / tickets / admin 都在这里追加。
    app.include_router(auth.router)
    app.include_router(courses.router)
    app.include_router(me.router)
    app.include_router(orders.router)
    app.include_router(refunds.router)
    app.include_router(tickets.router)
    app.include_router(admin.router)

    return app


app = create_app()
