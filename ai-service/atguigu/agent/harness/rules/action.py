"""页面动作白名单：Agent 只能从这里挑动作，不能自己编一个 href。

在整体架构里的位置：
    结构化输出（llm/output.py 的 ``PageAction.action_code``）的取值范围就是这里的
    ``ActionCode``；护栏（validator/action.py）校验动作合法性、资源编号是否已被确认、
    状态是否满足条件，通过后用 ``build()`` 生成前端要的 ``{label, description, href}``。

⚠ 和 skill.py 一样，是本项目与"在线教育"领域强绑定的文件，姊妹项目复用框架时需要替换。

对应 SPEC：SPEC-05 §7。``resource_type`` 非空的动作，护栏要求本轮必须有对应的"确认工具"
成功调用过同一个资源编号，才允许生成（防止模型凭空编一个订单号就生成"申请退费"按钮）。
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class ActionCode(StrEnum):
    """服务端允许生成的页面动作编码（SPEC-05 §7 表的 action_code 列）。"""

    BROWSE_COURSES = "browse_courses"
    OPEN_COURSE_DETAIL = "open_course_detail"
    BROWSE_ENROLLMENTS = "browse_enrollments"
    OPEN_ENROLLMENT_DETAIL = "open_enrollment_detail"
    BROWSE_ORDERS = "browse_orders"
    OPEN_ORDER_DETAIL = "open_order_detail"
    APPLY_REFUND = "apply_refund"
    VIEW_REFUNDS = "view_refunds"
    VIEW_TICKETS = "view_tickets"
    CREATE_SERVICE_TICKET = "create_service_ticket"


@dataclass(slots=True, frozen=True)
class ActionDefinition:
    """一个页面动作的完整定义。

    属性:
        action_code: 动作编码。
        label: 前端按钮文字。
        description: 给模型看的一句话说明（出现在系统提示词的"白名单页面动作"索引里）。
        path_template: 前端路径模板，``{resource_id}`` 会被替换成具体编号。
        resource_type: 这个动作关联的资源类型（``course`` / ``cohort`` / ``order``），
                       为 None 表示不需要资源编号（如"浏览课程列表"）。
        confirm_tools: 护栏要求本轮至少有其中一个工具，成功查询过 ``resource_id`` 相同的资源，
                       才允许生成这个动作；``resource_type`` 为 None 时忽略。
    """

    action_code: ActionCode
    label: str
    description: str
    path_template: str
    resource_type: str | None = None
    confirm_tools: tuple[str, ...] = ()

    def build(self, resource_id: str | None = None) -> dict[str, Any]:
        """生成前端要用的结构：``{label, description, href}``。"""
        return {
            "label": self.label,
            "description": self.description,
            "href": self.path_template.format(resource_id=resource_id),
        }


class ActionCatalog:
    """集中管理全部页面动作的定义。"""

    def __init__(self, definitions: list[ActionDefinition]):
        self.definitions = {d.action_code: d for d in definitions}

    def get_definition(self, action_code: str) -> ActionDefinition | None:
        """按编码查定义；不在白名单里（模型编造的编码）返回 None，不抛异常。"""
        return self.definitions.get(action_code)

    def render_index(self) -> str:
        """渲染成给模型看的索引文本：每行一个 ``- {编码}: {说明}``。"""
        return "\n".join(f"- {d.action_code}: {d.description}" for d in self.definitions.values())


# SPEC-05 §7 的 10 个页面动作
ACTION_CATALOG = ActionCatalog(
    [
        ActionDefinition(
            action_code=ActionCode.BROWSE_COURSES,
            label="浏览课程",
            description="进入课程列表",
            path_template="/courses",
        ),
        ActionDefinition(
            action_code=ActionCode.OPEN_COURSE_DETAIL,
            label="查看课程详情",
            description="进入课程详情查看班次",
            path_template="/courses/{resource_id}",
            resource_type="course",
            confirm_tools=("get_course",),
        ),
        ActionDefinition(
            action_code=ActionCode.BROWSE_ENROLLMENTS,
            label="查看我的学习",
            description="进入我的学习",
            path_template="/me",
        ),
        ActionDefinition(
            action_code=ActionCode.OPEN_ENROLLMENT_DETAIL,
            label="查看班次学习详情",
            description="进入班次页面查看课次与作业",
            path_template="/me/enrollments/{resource_id}",
            resource_type="cohort",
            confirm_tools=("get_enrollment", "get_study_progress"),
        ),
        ActionDefinition(
            action_code=ActionCode.BROWSE_ORDERS,
            label="查看我的订单",
            description="进入订单列表",
            path_template="/me/orders",
        ),
        ActionDefinition(
            action_code=ActionCode.OPEN_ORDER_DETAIL,
            label="查看订单详情",
            description="进入订单详情",
            path_template="/me/orders/{resource_id}",
            resource_type="order",
            confirm_tools=("get_order",),
        ),
        ActionDefinition(
            action_code=ActionCode.APPLY_REFUND,
            label="申请退费",
            description="进入订单页面填写退费申请",
            path_template="/me/orders/{resource_id}/refund",
            resource_type="order",
            confirm_tools=("get_order",),
        ),
        ActionDefinition(
            action_code=ActionCode.VIEW_REFUNDS,
            label="查看退费进度",
            description="进入订单页面查看退费记录",
            path_template="/me/orders/{resource_id}?section=refunds",
            resource_type="order",
            # M3 评测集 E-08 发现：学员问"退费到哪一步了"的自然路径是先 list_refund_requests
            # （直接返回退费记录本身，带着 order_id），不一定会额外调 get_order 去确认同一个
            # 订单——原来只认 get_order 会让模型在"已经查到退费记录、只是想给个查看入口"时
            # 两次重试都修不好，必然失败。退费记录本身就是对这个订单的有效确认，一并放行。
            confirm_tools=("get_order", "list_refund_requests"),
        ),
        ActionDefinition(
            action_code=ActionCode.VIEW_TICKETS,
            label="查看我的工单",
            description="进入工单列表",
            path_template="/me/tickets",
        ),
        ActionDefinition(
            action_code=ActionCode.CREATE_SERVICE_TICKET,
            label="提交服务工单",
            description="进入新建工单页面（P1）",
            path_template="/me/tickets/new",
        ),
    ]
)
