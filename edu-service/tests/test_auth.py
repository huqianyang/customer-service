"""M1.2 认证测试：A-E-01 ~ A-E-03，以及 JWT 与角色依赖的边界情况。"""

from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
import pytest
from fastapi import Depends

from edu_service.common.auth import (
    Principal,
    create_access_token,
    current_principal,
    decode_access_token,
    require_roles,
    role_of_user_id,
)
from edu_service.common.config import get_settings


@pytest.fixture()
def protected(app):
    """给 app 加几个受保护的临时路由（真实的 /me 等接口在后面的模块里才有）。"""

    @app.get("/api/v1/_t/me")
    def me(p: Annotated[Principal, Depends(current_principal)]):
        return p.model_dump()

    @app.get("/api/v1/_t/staff-only")
    def staff_only(p: Annotated[Principal, Depends(require_roles("staff", "admin"))]):
        return p.model_dump()

    return app


def login(client, user_id: str, role: str):
    return client.post("/api/v1/auth/demo-token", json={"user_id": user_id, "role": role})


def auth_header(client, user_id: str, role: str) -> dict:
    token = login(client, user_id, role).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


# ---------- demo-token ----------


def test_a_e_01_demo_token_user(client):
    r = login(client, "user_001", "user")
    assert r.status_code == 200
    body = r.json()
    assert body["token_type"] == "bearer"
    assert body["principal"] == {"user_id": "user_001", "role": "user"}
    assert body["display_name"] == "李明"
    assert body["access_token"]


def test_demo_token_payload_and_expiry(client):
    token = login(client, "user_001", "user").json()["access_token"]
    s = get_settings()
    payload = jwt.decode(token, s.jwt_secret, algorithms=[s.jwt_algorithm])
    assert payload["user_id"] == "user_001"
    assert payload["role"] == "user"
    remaining = datetime.fromtimestamp(payload["exp"], UTC) - datetime.now(UTC)
    assert timedelta(hours=23) < remaining <= timedelta(hours=24)


def test_a_e_02_role_mismatch_is_403(client):
    r = login(client, "user_001", "admin")
    assert r.status_code == 403


@pytest.mark.parametrize(
    ("user_id", "role", "wrong_role"),
    [("agent_001", "staff", "user"), ("admin_001", "admin", "staff")],
)
def test_staff_and_admin_login(client, user_id, role, wrong_role):
    assert login(client, user_id, role).status_code == 200
    assert login(client, user_id, wrong_role).status_code == 403


def test_demo_token_unknown_user_is_404(client):
    assert login(client, "user_999", "user").status_code == 404


def test_demo_token_invalid_role_is_422(client):
    # auth 路径不使用统一返回体，保持 FastAPI 默认 422
    assert login(client, "user_001", "root").status_code == 422
    assert client.post("/api/v1/auth/demo-token", json={}).status_code == 422


# ---------- demo/users ----------


def test_demo_users_only_lists_learners_and_is_public(client):
    r = client.get("/api/v1/demo/users")  # 不带 token
    assert r.status_code == 200
    users = r.json()
    assert [u["id"] for u in users] == ["user_001", "user_002"]
    assert users[0]["name"] == "李明"
    assert users[0]["learner_identity"] == "职场人"
    assert set(users[0]) == {"id", "name", "learner_identity", "enrollment_count"}


# ---------- 令牌校验 ----------


def test_a_e_03_no_token_is_401(client, protected):
    r = client.get("/api/v1/_t/me")
    assert r.status_code == 401
    assert r.json() == {"detail": "Bearer Token 必须提供"}


def test_non_bearer_header_is_401(client, protected):
    r = client.get("/api/v1/_t/me", headers={"Authorization": "Basic abc"})
    assert r.status_code == 401
    assert r.json()["detail"] == "Bearer Token 必须提供"


def test_empty_bearer_is_401(client, protected):
    r = client.get("/api/v1/_t/me", headers={"Authorization": "Bearer "})
    assert r.status_code == 401


def test_valid_token_returns_principal(client, protected):
    r = client.get("/api/v1/_t/me", headers=auth_header(client, "user_001", "user"))
    assert r.status_code == 200
    assert r.json() == {"user_id": "user_001", "role": "user"}


def test_bad_signature_is_401(client, protected):
    token = jwt.encode({"user_id": "user_001", "role": "user"}, "wrong-secret", algorithm="HS256")
    r = client.get("/api/v1/_t/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401
    assert r.json() == {"detail": "Invalid or expired access token"}


def test_expired_token_is_401(client, protected):
    s = get_settings()
    token = jwt.encode(
        {"user_id": "user_001", "role": "user", "exp": datetime.now(UTC) - timedelta(seconds=5)},
        s.jwt_secret,
        algorithm=s.jwt_algorithm,
    )
    r = client.get("/api/v1/_t/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401
    assert r.json() == {"detail": "Invalid or expired access token"}


def test_garbage_token_and_unknown_role_are_401(client, protected):
    r = client.get("/api/v1/_t/me", headers={"Authorization": "Bearer not-a-jwt"})
    assert r.status_code == 401
    s = get_settings()
    token = jwt.encode(
        {"user_id": "x", "role": "root", "exp": datetime.now(UTC) + timedelta(hours=1)},
        s.jwt_secret,
        algorithm=s.jwt_algorithm,
    )
    r = client.get("/api/v1/_t/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


# ---------- 角色依赖 ----------


def test_require_roles(client, protected):
    url = "/api/v1/_t/staff-only"
    r = client.get(url, headers=auth_header(client, "user_001", "user"))
    assert r.status_code == 403
    assert r.json() == {"detail": "当前用户没有接口访问权限"}
    assert client.get(url, headers=auth_header(client, "agent_001", "staff")).status_code == 200
    assert client.get(url, headers=auth_header(client, "admin_001", "admin")).status_code == 200
    assert client.get(url).status_code == 401


# ---------- 纯函数 ----------


def test_role_of_user_id():
    assert role_of_user_id("admin_001") == "admin"
    assert role_of_user_id("agent_001") == "staff"
    assert role_of_user_id("user_001") == "user"
    assert role_of_user_id("anything") == "user"


def test_token_roundtrip():
    p = Principal(user_id="agent_001", role="staff")
    assert decode_access_token(create_access_token(p)) == p
