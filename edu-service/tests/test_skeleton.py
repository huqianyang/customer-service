"""M1.1 骨架测试：/health、422 → VALIDATION_ERROR、INTERNAL_ERROR、CORS。"""

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from edu_service.main import create_app


class Body(BaseModel):
    refund_type: str
    count: int


@pytest.fixture()
def client():
    app = create_app()

    # 临时路由：业务路径（统一返回体）与 auth 路径（默认格式），以及会抛异常的路由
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
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "service": "edu-service"}


def test_validation_error_business_path(client):
    r = client.post("/api/v1/_t/business", json={"refund_type": "x", "count": "abc"})
    assert r.status_code == 200
    body = r.json()
    assert body["success"] is False
    assert body["code"] == "VALIDATION_ERROR"
    assert body["retryable"] is False
    assert set(body) == {"success", "code", "message", "data", "retryable"}
    assert "count" in body["message"]


def test_validation_error_missing_body(client):
    r = client.post("/api/v1/_t/business", json={})
    assert r.status_code == 200
    assert r.json()["code"] == "VALIDATION_ERROR"


def test_validation_error_plain_path_keeps_422(client):
    r = client.post("/api/v1/auth/_t", json={})
    assert r.status_code == 422
    assert "detail" in r.json()


def test_internal_error_business_path(client):
    r = client.get("/api/v1/_t/boom")
    assert r.status_code == 200
    body = r.json()
    assert body["success"] is False
    assert body["code"] == "INTERNAL_ERROR"
    assert body["retryable"] is True


def test_internal_error_plain_path_is_500(client):
    r = client.get("/api/v1/auth/_boom")
    assert r.status_code == 500


def test_cors_allows_user_frontend(client):
    r = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert r.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_cors_rejects_unknown_origin(client):
    r = client.get("/health", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in r.headers
