"""FastAPI 依赖：把数据库会话、各个 Service、当前用户（按角色）注入到路由函数里。

在整体架构里的位置：
    路由函数在参数里声明 ``service: ChatServiceDep``、``user: UserDep`` 这样的类型别名，
    FastAPI 就会按依赖关系自动构造对象并传进来，路由本身不关心怎么创建、怎么认证。

``Annotated[类型, Depends(函数)]`` 是 FastAPI 推荐的写法：把"类型 + 依赖"打包成一个别名，
多个路由复用，少写重复代码。
"""

from typing import Annotated

from fastapi import Depends, Header
from sqlalchemy.ext.asyncio import AsyncSession

from atguigu.app.schemas import CurrentUser
from atguigu.app.services.admin import HandoffService
from atguigu.app.services.auth import require_authorized_user
from atguigu.app.services.chat import ChatService
from atguigu.infrastructure.db import get_async_session

# 数据库会话：每个请求一个，请求结束自动关闭
SessionDep = Annotated[AsyncSession, Depends(get_async_session)]


def get_chat_service(session: SessionDep) -> ChatService:
    return ChatService(session)


def get_handoff_service(session: SessionDep) -> HandoffService:
    return HandoffService(session)


ChatServiceDep = Annotated[ChatService, Depends(get_chat_service)]
HandoffServiceDep = Annotated[HandoffService, Depends(get_handoff_service)]


# ───────── 按角色校验身份（SPEC-01 §5.2 权限矩阵） ─────────
# 每个函数从请求头 Authorization 取令牌，校验通过返回当前用户，没带令牌 401、角色不符 403。
# ``Header()`` 让 FastAPI 自动从请求头读取同名参数。


def require_user_role(authorization: Annotated[str | None, Header()] = None) -> CurrentUser:
    """学员专用：聊天接口。"""
    return require_authorized_user(authorization, "user")


def require_staff_role(authorization: Annotated[str | None, Header()] = None) -> CurrentUser:
    """客服专用：转人工工单的查看、接入、回复、结束。"""
    return require_authorized_user(authorization, "staff")


def require_admin_role(authorization: Annotated[str | None, Header()] = None) -> CurrentUser:
    """管理员专用：运行指标。"""
    return require_authorized_user(authorization, "admin")


UserDep = Annotated[CurrentUser, Depends(require_user_role)]
StaffDep = Annotated[CurrentUser, Depends(require_staff_role)]
AdminDep = Annotated[CurrentUser, Depends(require_admin_role)]
