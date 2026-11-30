"""认证与演示账号路由。

在整体架构里的位置：
    登录页（学员端、管理端）最先调用的两个接口。拿到的 token 同时用于访问
    edu-service、customer-service、ai-service 三个后端（三个服务共用 JWT 密钥）。

对应 SPEC：SPEC-02 §1.1。

注意：这两个接口是"公开接口"，不需要 token，也**不**使用统一返回体
（成功直接返回数据，失败用 HTTP 状态码 + ``{"detail": ...}``），见 SPEC-02 §0.2。
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from edu_service.common.auth import Principal, create_access_token, role_of_user_id
from edu_service.database import get_db
from edu_service.models import Enrollment, User
from edu_service.schemas import DemoLoginRequest

# APIRouter 是一组路由的集合，最后由 main.py 用 include_router 挂到 app 上。
# prefix 统一加上 /api/v1；tags 只影响 Swagger 文档里的分组显示。
router = APIRouter(prefix="/api/v1", tags=["认证与演示"])

# Annotated 把"类型 + 依赖"打包成一个别名，路由函数里写 ``db: DbSession`` 就等于
# ``db: Session = Depends(get_db)``，少写重复代码。
DbSession = Annotated[Session, Depends(get_db)]


@router.post("/auth/demo-token")
def demo_token(body: DemoLoginRequest, db: DbSession):
    """演示登录：用演示账号换取 JWT 令牌。

    参数:
        body: ``{"user_id": "user_001", "role": "user"}``。
    返回 200: ``{"access_token", "token_type": "bearer", "principal": {...}, "display_name"}``。
    错误:
        404 账号不存在；
        403 role 与账号前缀不符（如 user_001 却要求 admin 角色）。
    先查账号再比对角色：账号不存在时没必要谈角色，返回 404 更准确（SPEC-02 §1.1）。
    """
    user = db.get(User, body.user_id)  # db.get 按主键查，找不到返回 None
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    # 防止越权：学员账号不能换出 admin 令牌。角色以账号前缀为准，不信任客户端传的 role。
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
    """演示学员列表：只含 ``user_`` 开头的账号，供学员端登录页让用户挑选。

    返回: ``[{"id", "name", "learner_identity", "enrollment_count"}]``，按 id 排序。
    ``enrollment_count`` 是该学员的报名总数（含已退费、已取消的报名）。
    """
    # 子查询：先按 user_id 分组统计每个学员的报名数。
    # 这样一条 SQL 就能带出所有学员的数量，避免"每个学员再查一次"的 N+1 查询。
    counts = (
        select(Enrollment.user_id, func.count().label("n"))
        .group_by(Enrollment.user_id)
        .subquery()
    )
    rows = db.execute(
        # 左外连接：没有任何报名的学员也要出现在列表里；
        # coalesce(n, 0) 把"没有匹配行"的 NULL 变成 0。
        select(User, func.coalesce(counts.c.n, 0))
        .outerjoin(counts, counts.c.user_id == User.id)
        # LIKE 里 "_" 是通配符（匹配任意一个字符），要匹配字面量下划线必须转义：
        # "user\_%" + escape="\" 才表示"以 user_ 开头"，不会误匹配到 "userX..."。
        .where(User.id.like("user\\_%", escape="\\"))
        .order_by(User.id)
    )
    return [
        {
            "id": u.id,
            "name": u.name,
            "learner_identity": u.learner_identity,
            "enrollment_count": n,
        }
        for u, n in rows
    ]
