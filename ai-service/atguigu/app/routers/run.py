"""AI 运行路由：customer-service 唯一会调用的内部接口。

对应 SPEC：SPEC-02 §3.1。权限：学员 JWT + 内部令牌缺一不可（SPEC-06 A-A-01/02：
缺内部令牌 403；内部令牌对但角色不是 user 也 403，防止别的角色绕过 customer-service 直接调）。
"""

from typing import Any

from fastapi import APIRouter

from atguigu.app.dependencies import AgentExecutorDep, InternalServiceDep, UserDep
from atguigu.app.schemas import AgentRunRequest

router = APIRouter(tags=["AI 运行"])


@router.post("/internal/v1/agent/runs")
async def start_run(
    payload: AgentRunRequest,
    current_user: UserDep,
    _: InternalServiceDep,
    executor: AgentExecutorDep,
) -> dict[str, Any]:
    """执行一轮 AI 回复：加载技能、调用只读工具、通过护栏校验后返回结构化回复。"""
    return await executor.start_run(payload, current_user.access_token)
