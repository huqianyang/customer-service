"""FastAPI 依赖：数据库会话、各个 Service、角色校验、Agent 执行器。

写法与 edu-service / customer-service 一致：``Annotated[类型, Depends(函数)]`` 打包成别名，
路由函数直接用，不重复写依赖声明。
"""

from typing import Annotated

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

from atguigu.agent.harness.run.executor import AgentExecutor
from atguigu.app.schemas import CurrentUser
from atguigu.app.services.admin import AdminService
from atguigu.app.services.auth import require_authorized_user
from atguigu.app.services.knowledge import KnowledgeService
from atguigu.common.settings import get_settings
from atguigu.infrastructure.db import get_async_session

SessionDep = Annotated[AsyncSession, Depends(get_async_session)]


def require_user(authorization: Annotated[str | None, Header()] = None) -> CurrentUser:
    """学员身份：``/internal/v1/agent/runs`` 要求调用方带学员自己的令牌。"""
    return require_authorized_user(authorization, "user")


def require_admin(authorization: Annotated[str | None, Header()] = None) -> CurrentUser:
    """管理员身份：观测、知识库接口。"""
    return require_authorized_user(authorization, "admin")


def require_internal_service(
    token: Annotated[str | None, Header(alias="X-Internal-Service-Token")] = None,
) -> None:
    """只允许带着正确内部令牌的调用方（customer-service）访问内部接口。

    SPEC-01 §8：两端的请求头名字必须一致，这里固定用连字符 ``X-Internal-Service-Token``，
    与 customer-service 的 AI Worker 发送的头名字对应（老师代码两端不一致，会一律 403）。
    """
    if token != get_settings().internal_service_token:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无效的内部访问令牌")


UserDep = Annotated[CurrentUser, Depends(require_user)]
AdminDep = Annotated[CurrentUser, Depends(require_admin)]
InternalServiceDep = Annotated[None, Depends(require_internal_service)]


def get_agent_executor(session: SessionDep, request: Request) -> AgentExecutor:
    """Agent 实例挂在 ``app.state.agent`` 上（lifespan 里构造一次，整个进程复用）。"""
    return AgentExecutor(session, request.app.state.agent)


AgentExecutorDep = Annotated[AgentExecutor, Depends(get_agent_executor)]


def get_knowledge_service(session: SessionDep) -> KnowledgeService:
    return KnowledgeService(session)


KnowledgeServiceDep = Annotated[KnowledgeService, Depends(get_knowledge_service)]


def get_admin_service(session: SessionDep) -> AdminService:
    return AdminService(session)


AdminServiceDep = Annotated[AdminService, Depends(get_admin_service)]
