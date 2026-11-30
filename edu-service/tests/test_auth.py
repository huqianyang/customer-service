"""M1.2 认证测试：SPEC-06 §3.1 的 A-E-01 ~ A-E-03，以及 JWT 与角色依赖的边界情况。

对应：开发计划 M1.2、SPEC-01 §5、SPEC-02 §0.1 / §1.1。
基础数据来自 conftest.py：user_001 李明 / user_002 王芳 / agent_001 / admin_001。
"""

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
    """给 app 挂两个受保护的临时路由。

    真实的需要登录的接口（/me/...）要到 M1.7 才有，而 A-E-03 要验证"没带 token 返回 401"，
    所以这里临时挂：
    - /api/v1/_t/me          任何已登录用户都能访问，返回当前用户
    - /api/v1/_t/staff-only  只有 staff / admin 能访问
    """

    @app.get("/api/v1/_t/me")
    def me(p: Annotated[Principal, Depends(current_principal)]):
        return p.model_dump()

    @app.get("/api/v1/_t/staff-only")
    def staff_only(p: Annotated[Principal, Depends(require_roles("staff", "admin"))]):
        return p.model_dump()

    return app


def login(client, user_id: str, role: str):
    """调用 demo-token 接口登录，返回响应对象。"""
    return client.post("/api/v1/auth/demo-token", json={"user_id": user_id, "role": role})


def auth_header(client, user_id: str, role: str) -> dict:
    """登录并返回可直接放进请求的 Authorization 头。"""
    token = login(client, user_id, role).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


# ───────── demo-token：演示登录 ─────────


def test_a_e_01_demo_token_user(client):
    """A-E-01：user_001 以 role=user 登录。

    期望：200；返回 bearer 令牌、principal={user_001, user}、display_name="李明"。
    """
    r = login(client, "user_001", "user")
    assert r.status_code == 200
    body = r.json()
    assert body["token_type"] == "bearer"
    assert body["principal"] == {"user_id": "user_001", "role": "user"}
    assert body["display_name"] == "李明"
    assert body["access_token"]


def test_demo_token_payload_and_expiry(client):
    """令牌内容与有效期（SPEC-01 §5.1）。

    期望：用共享密钥能解开；payload 含 user_id、role；有效期约 24 小时
    （剩余时间在 23~24 小时之间，留 1 小时余量避免测试执行耗时造成误判）。
    """
    token = login(client, "user_001", "user").json()["access_token"]
    s = get_settings()
    payload = jwt.decode(token, s.jwt_secret, algorithms=[s.jwt_algorithm])
    assert payload["user_id"] == "user_001"
    assert payload["role"] == "user"
    remaining = datetime.fromtimestamp(payload["exp"], UTC) - datetime.now(UTC)
    assert timedelta(hours=23) < remaining <= timedelta(hours=24)


def test_a_e_02_role_mismatch_is_403(client):
    """A-E-02：user_001 却以 role=admin 登录（越权）。期望：403。"""
    r = login(client, "user_001", "admin")
    assert r.status_code == 403


@pytest.mark.parametrize(
    ("user_id", "role", "wrong_role"),
    [("agent_001", "staff", "user"), ("admin_001", "admin", "staff")],
)
def test_staff_and_admin_login(client, user_id, role, wrong_role):
    """客服、管理员账号：用对应角色登录成功（200），用别的角色登录被拒（403）。"""
    assert login(client, user_id, role).status_code == 200
    assert login(client, user_id, wrong_role).status_code == 403


def test_demo_token_unknown_user_is_404(client):
    """账号不存在（user_999）。期望：404。注意先判断账号存在，再判断角色。"""
    assert login(client, "user_999", "user").status_code == 404


def test_demo_token_invalid_role_is_422(client):
    """role 取值非法（"root"）或请求体为空。

    期望：422。auth 路径不使用统一返回体，所以是 FastAPI 默认的 422，而不是 VALIDATION_ERROR。
    """
    assert login(client, "user_001", "root").status_code == 422
    assert client.post("/api/v1/auth/demo-token", json={}).status_code == 422


# ───────── demo/users：演示学员列表 ─────────


def test_demo_users_only_lists_learners_and_is_public(client):
    """演示学员列表是公开接口（登录页还没有 token），且只列 user_ 账号。

    前置：基础数据有 user_001、user_002、agent_001、admin_001，没有任何报名。
    期望：200；只返回两个学员（不含 agent / admin），字段齐全，报名数都是 0。
    """
    r = client.get("/api/v1/demo/users")  # 故意不带 token
    assert r.status_code == 200
    users = r.json()
    assert [u["id"] for u in users] == ["user_001", "user_002"]
    assert users[0]["name"] == "李明"
    assert users[0]["learner_identity"] == "职场人"
    assert set(users[0]) == {"id", "name", "learner_identity", "enrollment_count"}
    assert [u["enrollment_count"] for u in users] == [0, 0]


def test_demo_users_enrollment_count(app, client, db):
    """enrollment_count 是真实的报名数。

    前置：给 user_001 造 2 条报名，user_002 没有。
    期望：user_001 的 enrollment_count=2，user_002=0。

    技巧：造的数据在 db 夹具的未提交事务里，普通请求读不到；
    所以把 get_db 临时替换成"直接返回 db 会话"，让接口和测试共用同一个事务。
    """
    # 在函数内 import：这些只在本用例用到，避免文件顶部的导入关系过于复杂
    from edu_service.database import get_db
    from edu_service.models import Enrollment
    from tests.test_models import NOW, make_chain

    item1, cohort1 = make_chain(db, "1")
    item2, cohort2 = make_chain(db, "2")
    for n, (item, cohort) in enumerate([(item1, cohort1), (item2, cohort2)], start=1):
        db.add(
            Enrollment(
                id=f"ENR_{n}", user_id="user_001", cohort_id=cohort.id, order_item_id=item.id,
                enroll_status="active", enroll_at=NOW,
            )
        )  # fmt: skip
    db.flush()
    app.dependency_overrides[get_db] = lambda: db
    users = {u["id"]: u for u in client.get("/api/v1/demo/users").json()}
    assert users["user_001"]["enrollment_count"] == 2
    assert users["user_002"]["enrollment_count"] == 0


# ───────── 令牌校验：401 的各种情形 ─────────


def test_a_e_03_no_token_is_401(client, protected):
    """A-E-03：不带 token 访问受保护接口。

    期望：401，body 为 {"detail": "Bearer Token 必须提供"}（SPEC-02 §0.1）。
    SPEC 原文用的是 /me/enrollments，该接口 M1.7 才有，M1.7 会再补一条真实接口的用例。
    """
    r = client.get("/api/v1/_t/me")
    assert r.status_code == 401
    assert r.json() == {"detail": "Bearer Token 必须提供"}


def test_non_bearer_header_is_401(client, protected):
    """Authorization 头不是 Bearer 方案（如 Basic）。期望：401，提示同上。"""
    r = client.get("/api/v1/_t/me", headers={"Authorization": "Basic abc"})
    assert r.status_code == 401
    assert r.json()["detail"] == "Bearer Token 必须提供"


def test_empty_bearer_is_401(client, protected):
    """写了 "Bearer " 但后面没有 token。期望：401。"""
    r = client.get("/api/v1/_t/me", headers={"Authorization": "Bearer "})
    assert r.status_code == 401


def test_valid_token_returns_principal(client, protected):
    """带上合法 token。期望：200，接口拿到的当前用户就是登录时的账号和角色。"""
    r = client.get("/api/v1/_t/me", headers=auth_header(client, "user_001", "user"))
    assert r.status_code == 200
    assert r.json() == {"user_id": "user_001", "role": "user"}


def test_bad_signature_is_401(client, protected):
    """用错误密钥签发的令牌（模拟伪造）。

    期望：401，{"detail": "Invalid or expired access token"}（SPEC-02 §0.1）。
    """
    token = jwt.encode({"user_id": "user_001", "role": "user"}, "wrong-secret", algorithm="HS256")
    r = client.get("/api/v1/_t/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401
    assert r.json() == {"detail": "Invalid or expired access token"}


def test_expired_token_is_401(client, protected):
    """密钥正确但已过期 5 秒的令牌。期望：401，提示同上。"""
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
    """两种异常令牌都应被当作无效：
    ① 根本不是 JWT 的乱码；② 签名正确但 role 不在 user/staff/admin 里（payload 校验失败）。
    期望：都是 401。
    """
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


# ───────── 角色依赖：403 ─────────


def test_require_roles(client, protected):
    """require_roles("staff", "admin") 的权限矩阵（SPEC-01 §5.2）。

    期望：学员 → 403 且提示"当前用户没有接口访问权限"；客服 → 200；管理员 → 200；
    完全没登录 → 401（先判断登录，再判断角色）。
    """
    url = "/api/v1/_t/staff-only"
    r = client.get(url, headers=auth_header(client, "user_001", "user"))
    assert r.status_code == 403
    assert r.json() == {"detail": "当前用户没有接口访问权限"}
    assert client.get(url, headers=auth_header(client, "agent_001", "staff")).status_code == 200
    assert client.get(url, headers=auth_header(client, "admin_001", "admin")).status_code == 200
    assert client.get(url).status_code == 401


# ───────── 纯函数（不涉及 HTTP 和数据库） ─────────


def test_role_of_user_id():
    """账号前缀 → 角色：admin_→admin，agent_→staff，其余（含任意字符串）→user。"""
    assert role_of_user_id("admin_001") == "admin"
    assert role_of_user_id("agent_001") == "staff"
    assert role_of_user_id("user_001") == "user"
    assert role_of_user_id("anything") == "user"


def test_token_roundtrip():
    """签发再解析，得到的身份与原来完全一致。"""
    p = Principal(user_id="agent_001", role="staff")
    assert decode_access_token(create_access_token(p)) == p
