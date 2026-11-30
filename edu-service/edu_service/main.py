import logging

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from edu_service.common.config import get_settings
from edu_service.common.result import fail
from edu_service.routers import auth

logger = logging.getLogger("edu_service")

API_PREFIX = "/api/v1"
# 这些路径不使用统一返回体，保持 FastAPI 默认的错误格式（SPEC-02 §0.2）
PLAIN_PREFIXES = (f"{API_PREFIX}/auth", f"{API_PREFIX}/demo", f"{API_PREFIX}/admin")


def is_business_path(path: str) -> bool:
    return path.startswith(API_PREFIX) and not path.startswith(PLAIN_PREFIXES)


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="edu-service", version="1.0.0")

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        """422 → VALIDATION_ERROR。业务接口返回 200 + 统一返回体，其余保持 FastAPI 默认。"""
        errors = jsonable_encoder(exc.errors(), custom_encoder={Exception: str})
        if not is_business_path(request.url.path):
            return JSONResponse(status_code=422, content={"detail": errors})
        fields = "、".join(
            ".".join(str(p) for p in e["loc"] if p not in ("body", "query", "path"))
            for e in errors
        )
        return JSONResponse(
            content=fail("VALIDATION_ERROR", f"请求参数不合法：{fields}", {"errors": errors})
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception):
        """未预期异常 → INTERNAL_ERROR，可重试。业务接口同样 200 + 统一返回体。"""
        logger.exception("未处理的异常: %s %s", request.method, request.url.path)
        if not is_business_path(request.url.path):
            return JSONResponse(status_code=500, content={"detail": "Internal Server Error"})
        return JSONResponse(
            content=fail("INTERNAL_ERROR", "服务内部错误，请稍后重试", retryable=True)
        )

    @app.get("/health")
    def health():
        return {"status": "ok", "service": "edu-service"}

    app.include_router(auth.router)

    return app


app = create_app()
