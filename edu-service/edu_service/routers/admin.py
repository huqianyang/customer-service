"""管理接口：业务数据汇总。

在整体架构里的位置：
    管理端"运行观测"页顶部的业务指标卡片调用（和 ai-service、customer-service 的运行指标一起展示）。

对应 SPEC：SPEC-02 §1.8、SPEC-01 §5.2（仅客服 / 管理员可访问）。
与业务接口不同，本接口返回**普通 JSON**，不使用统一返回体（SPEC-02 §0.2：auth、demo、admin 除外），
错误也保持 FastAPI 默认格式（401 / 403 的 ``{"detail": ...}``），见 main.py 的 PLAIN_PREFIXES。
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from edu_service.common.auth import Principal, require_staff_or_admin
from edu_service.common.clock import get_now, iso
from edu_service.database import get_db
from edu_service.models import Course, Order, RefundRequest, ServiceTicket

router = APIRouter(prefix="/api/v1/admin", tags=["管理"])

DbSession = Annotated[Session, Depends(get_db)]
StaffOrAdmin = Annotated[Principal, Depends(require_staff_or_admin)]
Now = Annotated[datetime, Depends(get_now)]


@router.get("/summary")
def admin_summary(db: DbSession, _: StaffOrAdmin, now: Now):
    """业务数据汇总：课程、订单、退费申请、服务工单的总数，以及生成时间。

    学员（role=user）调用返回 403（A-E-19）。数字都是实时统计，没有缓存。
    """

    def total(model) -> int:
        return db.scalar(select(func.count()).select_from(model))

    return {
        "courses": total(Course),
        "orders": total(Order),
        "refund_requests": total(RefundRequest),
        "service_tickets": total(ServiceTicket),
        "generated_at": iso(now),
    }
