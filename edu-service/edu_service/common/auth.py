"""JWT 签发与解析、角色依赖（SPEC-01 §5、SPEC-02 §0.1）。

三个服务共用同一个 JWT_SECRET，Payload：{"user_id", "role", "exp"}。
"""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

import jwt
from fastapi import Depends, Header, HTTPException
from pydantic import BaseModel, ValidationError

from edu_service.common.config import get_settings

Role = Literal["user", "staff", "admin"]


class Principal(BaseModel):
    user_id: str
    role: Role = "user"


def role_of_user_id(user_id: str) -> Role:
    """按账号前缀判定角色：admin_ → admin，agent_ → staff，其余 → user。"""
    if user_id.startswith("admin_"):
        return "admin"
    if user_id.startswith("agent_"):
        return "staff"
    return "user"


def create_access_token(principal: Principal, expires_hours: int = 24) -> str:
    settings = get_settings()
    payload = principal.model_dump()
    payload["exp"] = datetime.now(UTC) + timedelta(hours=expires_hours)
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> Principal:
    settings = get_settings()
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
        return Principal.model_validate(payload)
    except (jwt.PyJWTError, ValidationError) as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired access token") from exc


def bearer_token(authorization: Annotated[str | None, Header()] = None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Bearer Token 必须提供")
    token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise HTTPException(status_code=401, detail="Bearer Token 必须提供")
    return token


def current_principal(token: Annotated[str, Depends(bearer_token)]) -> Principal:
    return decode_access_token(token)


def require_roles(*roles: Role):
    """角色依赖：当前用户的角色不在 roles 内返回 403。"""

    def dependency(principal: Annotated[Principal, Depends(current_principal)]) -> Principal:
        if principal.role not in roles:
            raise HTTPException(status_code=403, detail="当前用户没有接口访问权限")
        return principal

    return dependency


# 常用角色依赖
require_user = require_roles("user")
require_any_login = require_roles("user", "staff", "admin")
require_staff_or_admin = require_roles("staff", "admin")
