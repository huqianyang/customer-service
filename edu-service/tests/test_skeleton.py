"""M1.1 工程骨架测试：健康检查、422 → VALIDATION_ERROR、INTERNAL_ERROR、CORS。

对应：开发计划 M1.1、SPEC-02 §0.2 / §4、SPEC-01 §6.1 / §7.3。
本文件的用例不属于 SPEC-06 的编号用例，是骨架本身的补充测试；其中 A-E-18（参数非法）
的完整接口用例要等业务接口出现后在 M1.9 补上，这里先验证转换机制本身。
"""

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from edu_service.main import create_app


class Body(BaseModel):
    """临时测试用的请求体：两个必填字段，count 必须是整数。"""

    refund_type: str
    count: int


@pytest.fixture()
def client():
    """本文件专用客户端：不连数据库，所以不用 conftest 里的 client。

    因为真正的业务路由此时还不存在，这里往 app 上挂几个临时路由来触发各种场景：
    - /api/v1/_t/business      业务路径（应使用统一返回体）
    - /api/v1/auth/_t          auth 路径（应保持 FastAPI 默认格式）
    - /api/v1/_t/boom 与 /api/v1/auth/_boom   故意抛异常，分别在业务路径和 auth 路径上
    """
    app = create_app()

    @app.post("/api/v1/_t/business")
    def business(body: Body):
        return {"ok": True}

    @app.post("/api/v1/auth/_t")
    def auth_like(body: Body):
        return {"ok": True}

    @app.get("/api/v1/_t/boom")
    def boom():
        raise RuntimeError("boom")

    @app.get("/api/v1/auth/_boom")
    def auth_boom():
        raise RuntimeError("boom")

    return TestClient(app, raise_server_exceptions=False)


def test_health(client):
    """健康检查。前置：无。期望：200，body 为 {"status":"ok","service":"edu-service"}。"""
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "service": "edu-service"}


def test_validation_error_business_path(client):
    """业务路径上参数类型错误（count 传了 "abc"）。

    期望：HTTP 200（不是 422），body 是统一返回体，success=false、code=VALIDATION_ERROR、
    retryable=false，且 message 里指出出错的字段 count。
    """
    r = client.post("/api/v1/_t/business", json={"refund_type": "x", "count": "abc"})
    assert r.status_code == 200
    body = r.json()
    assert body["success"] is False
    assert body["code"] == "VALIDATION_ERROR"
    assert body["retryable"] is False
    assert set(body) == {"success", "code", "message", "data", "retryable"}  # 五个字段一个不少
    assert "count" in body["message"]


def test_validation_error_missing_body(client):
    """业务路径上必填字段全部缺失（body 为 {}）。期望：同样返回 VALIDATION_ERROR。"""
    r = client.post("/api/v1/_t/business", json={})
    assert r.status_code == 200
    assert r.json()["code"] == "VALIDATION_ERROR"


def test_validation_error_plain_path_keeps_422(client):
    """auth 路径不使用统一返回体。期望：保持 FastAPI 默认的 HTTP 422 + {"detail": [...]}。"""
    r = client.post("/api/v1/auth/_t", json={})
    assert r.status_code == 422
    assert "detail" in r.json()


def test_internal_error_business_path(client):
    """业务路径上路由抛出未预期异常。

    期望：HTTP 200 + INTERNAL_ERROR，retryable=true（提示调用方可以重试）；
    堆栈不会出现在响应里。
    """
    r = client.get("/api/v1/_t/boom")
    assert r.status_code == 200
    body = r.json()
    assert body["success"] is False
    assert body["code"] == "INTERNAL_ERROR"
    assert body["retryable"] is True


def test_internal_error_plain_path_is_500(client):
    """auth 路径上抛出未预期异常。期望：普通 HTTP 500（不使用统一返回体）。"""
    r = client.get("/api/v1/auth/_boom")
    assert r.status_code == 500


def test_cors_allows_user_frontend(client):
    """CORS 预检请求（浏览器跨域访问前会先发 OPTIONS 询问是否允许）。

    前置：来源是学员端 http://localhost:5173，在默认配置的允许列表里。
    期望：响应头 Access-Control-Allow-Origin 回显这个来源。
    """
    r = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert r.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_cors_rejects_unknown_origin(client):
    """不在允许列表里的来源。期望：响应里没有 Access-Control-Allow-Origin，浏览器会拦截。"""
    r = client.get("/health", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in r.headers
