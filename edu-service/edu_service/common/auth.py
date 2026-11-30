"""认证与权限：JWT 签发 / 解析，以及 FastAPI 的登录、角色依赖。

在整体架构里的位置：
    - routers/auth.py 的 demo-token 接口调用 ``create_access_token`` 签发令牌；
    - 其余所有需要登录的接口，通过 ``Depends(current_principal)`` 或 ``require_roles(...)``
      拿到当前用户，再据此做"只能看自己的数据"之类的权限判断；
    - customer-service、ai-service 用同一个 ``JWT_SECRET`` 验同一种 token（SPEC-01 §5.1）。

对应 SPEC：SPEC-01 §5（JWT 与权限矩阵）、SPEC-02 §0.1（401 / 403 的响应格式）。

Payload 结构：``{"user_id": "user_001", "role": "user", "exp": <24 小时后的时间戳>}``。
本项目是演示系统，没有密码：演示账号靠 ``demo-token`` 接口直接换令牌。
"""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

import jwt
from fastapi import Depends, Header, HTTPException
from pydantic import BaseModel, ValidationError

from edu_service.common.config import get_settings

# 角色只有三种：user=学员，staff=客服顾问，admin=管理员（SPEC-01 §5.2 权限矩阵）
Role = Literal["user", "staff", "admin"]


class Principal(BaseModel):
    """当前登录主体：解析 token 后得到的"我是谁"。

    属性:
        user_id: 账号 ID，如 ``user_001``。学员数据按它做"本人"过滤。
        role: 角色，决定能访问哪些接口。
    """

    user_id: str
    role: Role = "user"


def role_of_user_id(user_id: str) -> Role:
    """按账号前缀判定这个账号应有的角色（SPEC-01 §5.1）。

    ``admin_`` → admin，``agent_`` → staff，其余 → user。
    demo-token 用它校验"请求的 role 和账号是否相符"，防止学员账号冒充管理员。
    """
    if user_id.startswith("admin_"):
        return "admin"
    if user_id.startswith("agent_"):
        return "staff"
    return "user"


def create_access_token(principal: Principal, expires_hours: int = 24) -> str:
    """签发 JWT。

    参数:
        principal: 要写进令牌的用户身份。
        expires_hours: 有效期（小时），默认 24。
    返回: 形如 ``eyJ...`` 的令牌字符串。
    """
    settings = get_settings()
    payload = principal.model_dump()
    # exp 是 JWT 标准字段（过期时间）。解码时 PyJWT 会自动检查，过期就抛异常。
    # 用带时区的 UTC 时间，避免本地时区造成的偏差。
    payload["exp"] = datetime.now(UTC) + timedelta(hours=expires_hours)
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> Principal:
    """验证并解析 JWT。

    返回: 解析出的 ``Principal``。
    抛出: HTTP 401 ``Invalid or expired access token``，涵盖四种情况——
        签名不对（密钥错或被篡改）、已过期、格式不是合法 JWT、
        payload 里的 role 不是三种之一（pydantic 校验失败）。
    """
    settings = get_settings()
    try:
        # algorithms 必须明确指定：不指定会有"算法替换"攻击风险（攻击者把算法改成 none）。
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
        return Principal.model_validate(payload)
    except (jwt.PyJWTError, ValidationError) as exc:
        # 对外统一一句话，不泄露具体是哪里错了（避免给攻击者提示）。
        raise HTTPException(status_code=401, detail="Invalid or expired access token") from exc


def bearer_token(authorization: Annotated[str | None, Header()] = None) -> str:
    """FastAPI 依赖：从请求头 ``Authorization: Bearer <token>`` 里取出 token 字符串。

    ``Header()`` 让 FastAPI 自动从请求头读取同名参数（authorization）。
    抛出: HTTP 401 ``Bearer Token 必须提供``——没带头、不是 Bearer 格式、或 token 为空。
    """
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Bearer Token 必须提供")
    token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise HTTPException(status_code=401, detail="Bearer Token 必须提供")
    return token


def current_principal(token: Annotated[str, Depends(bearer_token)]) -> Principal:
    """FastAPI 依赖：要求已登录，返回当前用户。不限制角色。

    依赖可以嵌套：本依赖先执行 ``bearer_token`` 取出 token，再解码。
    """
    return decode_access_token(token)


def require_roles(*roles: Role):
    """依赖工厂：生成"只允许指定角色访问"的依赖。

    用法::

        def route(p: Annotated[Principal, Depends(require_roles("staff", "admin"))]): ...

    角色不在 roles 里 → HTTP 403 ``当前用户没有接口访问权限``；没登录 → 先由 401 拦截。
    为什么是"函数返回函数"：Depends 需要一个无参数可调用对象，
    而我们要把"允许哪些角色"这个参数带进去，所以用闭包。
    """

    def dependency(principal: Annotated[Principal, Depends(current_principal)]) -> Principal:
        if principal.role not in roles:
            raise HTTPException(status_code=403, detail="当前用户没有接口访问权限")
        return principal

    return dependency


# 下面三个是最常用的角色组合，路由里直接 Depends(require_user) 即可（SPEC-01 §5.2）：
# 仅学员（写接口：取消订单、提交退费等，只允许本人操作）
require_user = require_roles("user")
# 任何已登录角色（读接口：学员只能看自己的，staff / admin 可看全部，由路由内部再区分）
require_any_login = require_roles("user", "staff", "admin")
# 仅客服和管理员（如 /admin/summary）
require_staff_or_admin = require_roles("staff", "admin")
