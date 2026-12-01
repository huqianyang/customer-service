"""身份认证：解析 JWT、校验角色。

令牌由 edu-service 签发，三个服务共用 JWT_SECRET（SPEC-01 §5）。
"""

import jwt
from fastapi import HTTPException
from pydantic import ValidationError

from atguigu.app.schemas import CurrentUser
from atguigu.common.settings import get_settings

MSG_NO_TOKEN = "Bearer Token 必须提供"
MSG_BAD_TOKEN = "Invalid or expired access token"
MSG_FORBIDDEN = "当前用户没有接口访问权限"


def decode_token(access_token: str) -> CurrentUser:
    """验证并解析 JWT，返回当前用户（含原始令牌，供 EduClient 使用）。

    抛出: HTTP 401——签名不对、已过期、不是合法 JWT，或 payload 缺字段 / role 不合法。
    """
    settings = get_settings()
    try:
        payload = jwt.decode(access_token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
        return CurrentUser.model_validate({**payload, "access_token": access_token})
    except (jwt.PyJWTError, ValidationError) as exc:
        raise HTTPException(status_code=401, detail=MSG_BAD_TOKEN) from exc


def require_authorized_user(authorization: str | None, *roles: str) -> CurrentUser:
    """校验请求头里的令牌，并要求角色在 roles 之内。

    抛出: 401 没带令牌 / 令牌无效；403 角色不符。
    """
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail=MSG_NO_TOKEN)
    token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise HTTPException(status_code=401, detail=MSG_NO_TOKEN)
    user = decode_token(token)
    if user.role not in roles:
        raise HTTPException(status_code=403, detail=MSG_FORBIDDEN)
    return user
