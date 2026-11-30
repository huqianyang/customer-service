"""服务工单接口：我的工单列表、新建工单。

在整体架构里的位置：
    学员端"我的工单"页调用列表（含提交退费时自动生成的退费工单）；"新建工单"页调用新建；
    ai-service 的工具 ``list_service_tickets`` 调用列表回答"我的工单处理得怎么样了"。
    **新建工单只能由学员在页面上提交，AI 不调用**——AI 只能生成"提交工单"按钮（AI 只读）。

对应 SPEC：SPEC-02 §1.6（新建为 P1）、SPEC-04 §7（工单状态）。
权限：只允许学员操作**本人**的工单；客服的工单处理不在本服务，在 customer-service 的转人工流程里。

工单的几种来源：
    - ``refund``：提交退费申请时自动生成（见 routers/refunds.py），**不能手动创建**；
    - ``after_sales`` / ``complaint``：学员手动提交，优先级固定 medium，状态 pending。
    后续流转（处理中、已关闭）本期由种子数据模拟，学员侧只读。
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from edu_service.common.auth import Principal, require_user
from edu_service.common.clock import get_now
from edu_service.common.idempotency import IdempotencyKey, run_idempotent
from edu_service.common.ids import next_sequence_id
from edu_service.common.payloads import ticket_payload
from edu_service.common.result import fail, ok
from edu_service.database import get_db
from edu_service.models import ServiceTicket
from edu_service.routers.refunds import MAX_ID_ATTEMPTS, item_not_found, own_item
from edu_service.schemas import TicketCreate

router = APIRouter(prefix="/api/v1/service-tickets", tags=["服务工单"])

DbSession = Annotated[Session, Depends(get_db)]
Me = Annotated[Principal, Depends(require_user)]
Now = Annotated[datetime, Depends(get_now)]


@router.get("")
def list_service_tickets(db: DbSession, me: Me):
    """我的服务工单：含退费自动生成的工单，按创建时间倒序（SPEC-02 §1.6）。

    AI 用它回答工单进度；退费工单的进度也可以从这里查（SPEC-05 ticket_service）。
    """
    tickets = db.scalars(
        select(ServiceTicket)
        .where(ServiceTicket.user_id == me.user_id)
        .order_by(ServiceTicket.created_at.desc(), ServiceTicket.id.desc())
    ).all()
    return ok(f"共 {len(tickets)} 张工单", [ticket_payload(t) for t in tickets])


def _create_ticket(db: Session, user_id: str, body: TicketCreate, now: datetime) -> dict:
    """新建工单的业务处理，只修改数据、不提交（由 run_idempotent 统一提交）。

    结果:
        ``OK``：data = 新工单；
        ``TICKET_TYPE_NOT_ALLOWED``：试图手动创建 refund 类工单；
        ``ORDER_ITEM_NOT_FOUND``：关联的订单明细不存在或不是本人的。
    编号取"当前最大序号 + 1"，取号冲突（主键重复）时重试一次（SPEC-03 §1.3），与退费单一致。
    """
    if body.ticket_type == "refund":
        return fail(
            "TICKET_TYPE_NOT_ALLOWED",
            "退费工单只能在提交退费申请时自动生成，不能手动创建。如需退费，请到订单页面申请退费。",
        )
    if body.related_order_item_id and own_item(db, body.related_order_item_id, user_id) is None:
        return item_not_found(body.related_order_item_id)

    for attempt in range(MAX_ID_ATTEMPTS):
        ticket = ServiceTicket(
            id=next_sequence_id(db, ServiceTicket, "TK"),
            user_id=user_id,
            ticket_type=body.ticket_type,
            priority="medium",  # 手动建的工单优先级固定为中，退费工单才是高
            title=body.title,
            content=body.content,
            ticket_status="pending",
            related_order_item_id=body.related_order_item_id,
            created_at=now,
        )
        try:
            with db.begin_nested():  # 保存点：冲突时只回滚这一小段，可以重新取号再试
                db.add(ticket)
                db.flush()
            break
        except IntegrityError:
            if attempt == MAX_ID_ATTEMPTS - 1:
                raise  # 重试过一次仍冲突，不是正常竞争，交给全局异常处理（INTERNAL_ERROR，可重试）
    return ok(f"工单 {ticket.id} 已提交，请等待处理。", ticket_payload(ticket))


@router.post("")
def create_service_ticket(
    body: TicketCreate,
    db: DbSession,
    me: Me,
    now: Now,
    idempotency_key: IdempotencyKey = None,
):
    """新建服务工单（幂等，SPEC-02 §1.6，P1）。只由学员在"新建工单"页提交，AI 不调用。

    ``ticket_type`` 只允许 ``after_sales`` / ``complaint``；``refund`` 返回 ``TICKET_TYPE_NOT_ALLOWED``。
    带 ``Idempotency-Key`` 时重复提交返回与第一次相同的结果（规则见 common/idempotency.py）；
    新建工单没有"目标对象"，操作名固定写成 ``create_service_ticket:new``。
    """
    return run_idempotent(
        db,
        key=idempotency_key,
        user_id=me.user_id,
        operation="create_service_ticket:new",
        action=lambda: _create_ticket(db, me.user_id, body, now),
    )
