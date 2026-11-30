"""人工客服与管理接口：转人工工单的查看 / 接入 / 回复 / 结束，运行指标。

在整体架构里的位置：
    管理端（admin-frontend）的客服工作台、运行观测页调用。

对应 SPEC：SPEC-02 §2.2（客服，role=staff）、§2.3（管理员，role=admin）。
错误用 HTTP 状态码表达：404 工单不存在，409 状态冲突（已被别人接入、非本人接入等）。
"""

from typing import Any

from fastapi import APIRouter

from atguigu.app.dependencies import AdminDep, HandoffServiceDep, StaffDep
from atguigu.app.schemas import ReplyRequest

router = APIRouter(prefix="/api/v1", tags=["人工客服与管理"])


@router.get("/handoffs")
async def list_handoffs(service: HandoffServiceDep, _: StaffDep) -> list[dict[str, Any]]:
    """待处理工单列表：排队中（WAITING）和已接入（ACTIVE）的，按创建时间升序。工作台左侧列表使用。"""
    return await service.get_open_handoffs()


@router.get("/handoffs/{handoff_id}/messages")
async def get_handoff_messages(
    handoff_id: str, service: HandoffServiceDep, _: StaffDep
) -> dict[str, Any]:
    """查看工单所属会话的完整聊天记录（从 AI 阶段到人工阶段）。工单不存在返回 404。"""
    return await service.get_handoff_messages(handoff_id)


@router.post("/handoffs/{handoff_id}/accept")
async def accept_handoff(handoff_id: str, service: HandoffServiceDep, staff: StaffDep) -> None:
    """接入工单：会话切到人工模式并通知学员。已被别人接入返回 409。"""
    await service.accept_handoff(handoff_id, staff.user_id)


@router.post("/handoffs/{handoff_id}/messages")
async def reply_handoff(
    handoff_id: str, payload: ReplyRequest, service: HandoffServiceDep, staff: StaffDep
) -> None:
    """客服回复：消息实时推送到学员端。工单非 ACTIVE 或不是本人接入返回 409。"""
    await service.reply_handoff(handoff_id, staff.user_id, payload.text)


@router.post("/handoffs/{handoff_id}/resolve")
async def resolve_handoff(handoff_id: str, service: HandoffServiceDep, staff: StaffDep) -> None:
    """结束工单：会话切回 AI 模式并通知学员。工单非 ACTIVE 或不是本人接入返回 409。"""
    await service.resolve_handoff(handoff_id, staff.user_id)


@router.get("/admin/metrics")
async def get_admin_metrics(service: HandoffServiceDep, _: AdminDep) -> dict[str, int]:
    """会话运行指标：会话总数、转人工工单数、当前排队数、当前人工服务数。管理端"运行观测"页使用。"""
    return await service.get_admin_metrics()
