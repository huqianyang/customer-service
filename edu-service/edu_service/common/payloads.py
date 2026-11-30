"""退费单、服务工单转成接口返回字典的函数。

在整体架构里的位置：
    退费接口（提交、列表）和工单接口（列表、新建，M1.10）返回同样结构的退费单、工单，
    放在公共模块里，字段和中文名只写一份。

对应 SPEC：SPEC-02 §1.5（RefundRequest）、§1.6（Ticket）。
"""

from edu_service.common.clock import iso
from edu_service.common.labels import (
    REFUND_STATUS_LABELS,
    REFUND_TYPE_LABELS,
    TICKET_PRIORITY_LABELS,
    TICKET_STATUS_LABELS,
    TICKET_TYPE_LABELS,
)
from edu_service.common.result import money
from edu_service.models import RefundRequest, ServiceTicket


def refund_payload(refund: RefundRequest, course_name: str) -> dict:
    """退费申请（SPEC-02 §1.5 的 RefundRequest 结构）。

    参数:
        refund: 退费单。
        course_name: 对应订单明细里的课程名（下单时的快照），退费单本身不存课程名。
    """
    return {
        "id": refund.id,
        "order_id": refund.order_id,
        "order_item_id": refund.order_item_id,
        "course_name": course_name,
        "refund_type": refund.refund_type,
        "refund_type_label": REFUND_TYPE_LABELS[refund.refund_type],
        "reason": refund.reason,
        "apply_amount": money(refund.apply_amount),
        "refund_status": refund.refund_status,
        "refund_status_label": REFUND_STATUS_LABELS[refund.refund_status],
        "created_at": iso(refund.created_at),
        "reviewed_at": iso(refund.reviewed_at),
        "refunded_at": iso(refund.refunded_at),
    }


def ticket_payload(ticket: ServiceTicket) -> dict:
    """服务工单（SPEC-02 §1.6 的 Ticket 结构）。"""
    return {
        "id": ticket.id,
        "ticket_type": ticket.ticket_type,
        "ticket_type_label": TICKET_TYPE_LABELS[ticket.ticket_type],
        "priority": ticket.priority,
        "priority_label": TICKET_PRIORITY_LABELS[ticket.priority],
        "title": ticket.title,
        "content": ticket.content,
        "ticket_status": ticket.ticket_status,
        "ticket_status_label": TICKET_STATUS_LABELS[ticket.ticket_status],
        "related_order_item_id": ticket.related_order_item_id,
        "related_refund_id": ticket.related_refund_id,
        "created_at": iso(ticket.created_at),
    }
