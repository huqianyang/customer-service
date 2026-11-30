"""身份认证：解析 JWT、校验角色、为 AI Worker 签发学员令牌。

在整体架构里的位置：
    dependencies.py 里的角色依赖（学员 / 客服 / 管理员）调用 ``require_authorized_user``；
    WebSocket 路由直接调用 ``decode_token``；AI Worker 用 ``encode_token`` 给学员签短期令牌去调 ai-service。

对应 SPEC：SPEC-01 §5（JWT 与权限矩阵）、SPEC-02 §0.1（401 / 403 的响应格式）。
令牌由 edu-service 的 ``POST /auth/demo-token`` 签发，三个服务共用同一个 JWT_SECRET，
Payload 是 ``{"user_id", "role", "exp"}``。
"""

from datetime import UTC, datetime, timedelta

import jwt
from fastapi import HTTPException
from pydantic import ValidationError

from atguigu.app.schemas import CurrentUser
from atguigu.common.settings import get_settings

# 文案与 edu-service 保持一致（SPEC-02 §0.1），前端统一处理 401 / 403
MSG_NO_TOKEN = "Bearer Token 必须提供"
MSG_BAD_TOKEN = "Invalid or expired access token"
MSG_FORBIDDEN = "当前用户没有接口访问权限"


def decode_token(access_token: str) -> CurrentUser:
    """验证并解析 JWT，返回当前用户。

    抛出: HTTP 401——签名不对（密钥错或被篡改）、已过期、不是合法 JWT、
          或 payload 里缺字段 / role 不在三种之内。
    老师的版本没有捕获 jwt 的异常，令牌无效时会变成 500；这里统一成 401。
    """
    settings = get_settings()
    try:
        # algorithms 必须明确指定，否则有"算法替换"攻击风险
        payload = jwt.decode(access_token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
        return CurrentUser.model_validate(payload)
    except (jwt.PyJWTError, ValidationError) as exc:
        raise HTTPException(status_code=401, detail=MSG_BAD_TOKEN) from exc


def require_authorized_user(authorization: str | None, *roles: str) -> CurrentUser:
    """校验请求头里的令牌，并要求角色在 roles 之内。

    参数:
        authorization: ``Authorization`` 请求头的原始值（形如 ``Bearer eyJ...``）。
        roles: 允许访问的角色。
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


def encode_token(user: CurrentUser, expires_minutes: int = 10) -> str:
    """为用户签发 JWT。

    主要给 AI Worker 用：它代表学员去调 ai-service，ai-service 再带着这个令牌去调 edu-service，
    所以 edu-service 看到的就是"这位学员本人"在查自己的数据。令牌有效期很短（默认 10 分钟），
    只够一次调用，泄露了风险也很小。
    """
    settings = get_settings()
    payload = user.model_dump()
    payload["exp"] = datetime.now(UTC) + timedelta(minutes=expires_minutes)
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)
