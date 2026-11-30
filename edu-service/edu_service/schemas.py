"""请求体的 Pydantic 模型。

在整体架构里的位置：
    路由函数把它声明为参数类型，FastAPI 就会自动把请求 JSON 解析并校验成这个对象；
    校验失败会触发 main.py 里的 422 处理器（业务接口转成 ``VALIDATION_ERROR``）。
    后面模块的请求体（取消订单、提交退费、新建工单）也都加在这个文件里。

对应 SPEC：SPEC-02 §1（各接口的请求字段）。
"""

from typing import Literal

from pydantic import BaseModel, Field


class RefundRequestCreate(BaseModel):
    """提交退费申请的请求体：``POST /api/v1/order-items/{item_id}/refund-requests``（SPEC-02 §1.5）。

    注意：**没有金额字段**。退费金额由服务端按退费规则计算，不接受前端传入（防止篡改）。

    属性:
        refund_type: 退费原因分类，取值见 SPEC-02 §1.5 与知识库《课程退费规则》第四条。
        reason: 补充说明，可不填，最长 300 字。
    """

    refund_type: Literal["personal_reason", "course_unsatisfied", "schedule_conflict", "duplicate_purchase"]
    reason: str | None = Field(default=None, max_length=300)


class TicketCreate(BaseModel):
    """新建服务工单的请求体：``POST /api/v1/service-tickets``（SPEC-02 §1.6，P1）。

    属性:
        ticket_type: 工单类型。取值范围里包含 ``refund``，是为了让"手动建退费工单"得到明确的
                     ``TICKET_TYPE_NOT_ALLOWED``（业务码）而不是笼统的参数错误；真正允许的只有
                     ``after_sales``（售后）和 ``complaint``（投诉），退费工单只能由退费流程自动生成。
        title: 标题，1~120 字（与数据库列一致）。
        content: 详细描述，1~2000 字。
        related_order_item_id: 关联的订单明细，可不填；填了必须是本人的明细。
    """

    ticket_type: Literal["after_sales", "complaint", "refund"]
    title: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=2000)
    related_order_item_id: str | None = None


class DemoLoginRequest(BaseModel):
    """演示登录请求体：``POST /api/v1/auth/demo-token``（SPEC-02 §1.1）。

    属性:
        user_id: 演示账号，如 ``user_001`` / ``agent_001`` / ``admin_001``。
        role: 想以什么角色登录。必须和账号前缀对应，否则接口返回 403；
              取值不在三种角色内时，Pydantic 校验直接失败（422）。
    """

    user_id: str
    role: Literal["user", "staff", "admin"]
