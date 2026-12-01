"""Skill 定义：按业务领域把工具分组，模型一次只看到当前领域的工具。

在整体架构里的位置：
    ``SkillScopeMiddleware``（harness/middleware/scope.py）在每次模型调用前读取
    ``active_skill_code``，只把该 Skill 的工具暴露给模型；``load_skill`` 工具负责切换它。
    系统提示词（llm/prompt.py）用 ``render_index()`` 把全部 Skill 的简介列给模型看。

为什么要分组：工具一多，模型选错工具、同时调用多个不相关工具的概率就会上升；
按业务场景分组后，模型在同一时刻只面对 2～5 个工具，选择更准，调用链路也更短。

⚠ **这是本项目唯一和"在线教育"领域强绑定的文件之一**（另一个是 action.py 和
tools/definitions.py）。CLAUDE.md 要求把领域相关内容集中放在固定文件里，姊妹项目
（finance-customer-service）复用整个框架时，只需要换掉这几个文件。

对应 SPEC：SPEC-05 §4。
"""

from dataclasses import dataclass
from enum import StrEnum


class SkillCode(StrEnum):
    """Agent 可以加载的技能编码（SPEC-05 §4 表的 skill_code 列）。"""

    COURSE_SERVICE = "course_service"  # 课程搜索、详情、班次
    ENROLLMENT_SERVICE = "enrollment_service"  # 我的班次、报名状态
    STUDY_SERVICE = "study_service"  # 学习进度：出勤、视频、作业、考试
    ORDER_SERVICE = "order_service"  # 订单、支付记录
    REFUND_SERVICE = "refund_service"  # 退费可否申请、进度
    TICKET_SERVICE = "ticket_service"  # 服务工单状态
    ACCOUNT_SERVICE = "account_service"  # 学员档案、学习概览、优惠券（P1）
    POLICY_SERVICE = "policy_service"  # 退费规则、学习服务规则


@dataclass(slots=True, frozen=True)
class SkillDefinition:
    """一个 Skill 的完整定义。

    属性:
        skill_code: 技能编码。
        description: 给模型看的一句话简介（出现在系统提示词的"可用 Skill"索引里）。
        guidance: 加载后注入对话的使用规则（``load_skill`` 返回的 ToolMessage 内容）。
        tools: 该 Skill 下可见的工具名（不含 ``load_skill`` 本身，它永远可见）。
    """

    skill_code: SkillCode
    description: str
    guidance: list[str]
    tools: list[str]


class SkillCatalog:
    """集中管理全部 Skill 的定义，供中间件按编码查询、给系统提示词渲染索引。"""

    def __init__(self, definitions: list[SkillDefinition]):
        self.definitions = {d.skill_code: d for d in definitions}

    def get_definition(self, skill_code: str) -> SkillDefinition | None:
        """按编码查定义；编码不存在（模型可能编造了一个）返回 None，不抛异常（SPEC-05 §5：
        ``load_skill`` 遇到不存在的 skill_code 要能优雅处理，老师版会直接 KeyError 崩溃）。"""
        return self.definitions.get(skill_code)

    def render_index(self) -> str:
        """渲染成给模型看的索引文本：每行一个 ``- {编码}: {简介}``。"""
        return "\n".join(f"- {d.skill_code}: {d.description}" for d in self.definitions.values())


# SPEC-05 §4 的 8 个 Skill，逐条对应表里的 description / tools / guidance
SKILL_CATALOG = SkillCatalog(
    [
        SkillDefinition(
            skill_code=SkillCode.COURSE_SERVICE,
            description="课程搜索、课程详情、授课方式、价格、可报名班次",
            guidance=[
                "没有课程编号时先用 search_courses 按关键词搜索。",
                "推荐课程最多列 3 门，写出课程名、授课方式和价格。",
                "学员问开班时间或班次时用 list_course_cohorts。",
                "要引导打开课程页面时必须先 get_course。",
            ],
            tools=["search_courses", "get_course", "list_course_cohorts"],
        ),
        SkillDefinition(
            skill_code=SkillCode.ENROLLMENT_SERVICE,
            description="我的班次、报名状态、报名与结课时间",
            guidance=[
                "学员没指明班次时先 list_enrollments：只有 1 个班次直接用它，多个班次回复 CLARIFY。",
                "已知班次编号用 get_enrollment。",
            ],
            tools=["list_enrollments", "get_enrollment"],
        ),
        SkillDefinition(
            skill_code=SkillCode.STUDY_SERVICE,
            description="学习进度：出勤、视频、作业、考试",
            guidance=[
                "没指明班次时同 enrollment_service 的规则：先 list_enrollments 确认班次。",
                "进度汇总用 get_study_progress；问具体作业/考试/视频时再用对应列表工具。",
                "所有数字必须来自工具结果。",
            ],
            tools=[
                "list_enrollments",
                "get_study_progress",
                "list_homeworks",
                "list_exams",
                "list_video_history",
            ],
        ),
        SkillDefinition(
            skill_code=SkillCode.ORDER_SERVICE,
            description="订单、订单明细、支付记录、订单页面跳转",
            guidance=[
                "没有订单编号时先 list_orders，多个订单需要学员选择时回复 CLARIFY。",
                "生成订单相关页面动作前必须先 get_order。",
            ],
            tools=["list_orders", "get_order", "list_payments"],
        ),
        SkillDefinition(
            skill_code=SkillCode.REFUND_SERVICE,
            description="退费可否申请、退费金额与进度、申请退费页面跳转",
            guidance=[
                "学员想退某门课但没给订单号时，先 list_orders 按课程名找到对应订单。",
                "生成 apply_refund 前必须先 get_order，且目标明细 refundable=true；refundable=false 时把 refund_block_reason 告诉学员，不生成动作。",
                "问退费进度用 list_refund_requests。",
                "只能引导跳转，不得说\"已为你提交\"。",
            ],
            tools=["list_orders", "get_order", "list_refund_requests"],
        ),
        SkillDefinition(
            skill_code=SkillCode.TICKET_SERVICE,
            description="服务工单状态（P1：新建工单跳转）",
            guidance=["退费工单的进度也可以用 list_service_tickets 查询。"],
            tools=["list_service_tickets"],
        ),
        SkillDefinition(
            skill_code=SkillCode.ACCOUNT_SERVICE,
            description="学员档案、学习概览、优惠券（P1）",
            guidance=[],
            tools=["get_profile", "get_learning_summary", "list_my_coupons"],
        ),
        SkillDefinition(
            skill_code=SkillCode.POLICY_SERVICE,
            description="退费规则、学习服务规则、平台通用说明",
            guidance=[
                "解释规则时引用知识库原文要点。",
                "知识库不能用来判断学员实际的退费进度或学习状态，涉及实际情况时切换到对应 Skill 查询。",
            ],
            tools=["search_knowledge"],
        ),
    ]
)
