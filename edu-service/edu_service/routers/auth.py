"""认证与演示账号（SPEC-02 §1.1）。两个接口都是公开接口，不使用统一返回体。"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from edu_service.common.auth import Principal, create_access_token, role_of_user_id
from edu_service.database import get_db
from edu_service.models import User
from edu_service.schemas import DemoLoginRequest

router = APIRouter(prefix="/api/v1", tags=["认证与演示"])

DbSession = Annotated[Session, Depends(get_db)]


@router.post("/auth/demo-token")
def demo_token(body: DemoLoginRequest, db: DbSession):
    """演示登录：用演示账号换取 JWT，用于访问三个后端。"""
    user = db.get(User, body.user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if role_of_user_id(user.id) != body.role:
        raise HTTPException(status_code=403, detail="角色与账号不符")
    principal = Principal(user_id=user.id, role=body.role)
    return {
        "access_token": create_access_token(principal),
        "token_type": "bearer",
        "principal": principal.model_dump(),
        "display_name": user.name,
    }


@router.get("/demo/users")
def demo_users(db: DbSession):
    """演示学员列表（只含 user_ 账号），供学员端登录页选择。"""
    users = db.scalars(select(User).where(User.id.like("user\\_%", escape="\\")).order_by(User.id))
    return [
        {
            "id": u.id,
            "name": u.name,
            "learner_identity": u.learner_identity,
            # TODO(M1.3)：报名表建好后改为真实的报名数量
            "enrollment_count": 0,
        }
        for u in users
    ]
