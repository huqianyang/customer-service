"""ToolCatalog：工具对象列表 + 工具名到分类的映射。

在整体架构里的位置：
    ``agent.py`` 用 ``TOOL_CATALOG.get_agent_tools()`` 把全部工具绑定给 Agent
    （真正在某一轮里能看到哪些，由 SkillScopeMiddleware 按 Skill 再过滤一次）；
    护栏（validator.py）用 ``get_category()`` 判断一次工具调用算不算"业务证据"。

对应 SPEC：SPEC-05 §8.1（成功的 BUSINESS 调用才算"有依据"）。
"""

from enum import StrEnum

from langchain_core.tools import BaseTool

from atguigu.agent.harness.tools.definitions import (
    get_course,
    get_enrollment,
    get_learning_summary,
    get_order,
    get_profile,
    get_study_progress,
    list_course_cohorts,
    list_enrollments,
    list_exams,
    list_homeworks,
    list_my_coupons,
    list_orders,
    list_payments,
    list_refund_requests,
    list_service_tickets,
    list_video_history,
    load_skill,
    search_courses,
    search_knowledge,
)


class ToolCategory(StrEnum):
    """工具的三种类别（SPEC-05 §5 最后一列）。"""

    BUSINESS = "BUSINESS"  # 查 edu-service 业务数据的工具，护栏靠它们判断"有没有依据"
    GUIDANCE = "GUIDANCE"  # load_skill：切换领域，不产生业务证据
    KNOWLEDGE = "KNOWLEDGE"  # search_knowledge：规则类证据，单独统计（见 validator/answer.py）


class ToolCatalog:
    """集中管理全部工具及其分类。"""

    def __init__(self, entries: list[tuple[BaseTool, ToolCategory]]):
        self.tools = [tool for tool, _ in entries]
        self.categories = {tool.name: category for tool, category in entries}

    def get_agent_tools(self) -> list[BaseTool]:
        """返回全部工具对象，交给 ``create_agent`` 绑定。"""
        return self.tools

    def get_category(self, tool_name: str) -> ToolCategory:
        """按工具名查分类。"""
        return self.categories[tool_name]


# SPEC-05 §5 的全部 19 个工具：17 个 BUSINESS + 1 个 GUIDANCE（load_skill）+ 1 个 KNOWLEDGE（search_knowledge）
TOOL_CATALOG = ToolCatalog(
    [
        (search_courses, ToolCategory.BUSINESS),
        (get_course, ToolCategory.BUSINESS),
        (list_course_cohorts, ToolCategory.BUSINESS),
        (list_enrollments, ToolCategory.BUSINESS),
        (get_enrollment, ToolCategory.BUSINESS),
        (get_study_progress, ToolCategory.BUSINESS),
        (list_homeworks, ToolCategory.BUSINESS),
        (list_exams, ToolCategory.BUSINESS),
        (list_video_history, ToolCategory.BUSINESS),
        (list_orders, ToolCategory.BUSINESS),
        (get_order, ToolCategory.BUSINESS),
        (list_payments, ToolCategory.BUSINESS),
        (list_refund_requests, ToolCategory.BUSINESS),
        (list_service_tickets, ToolCategory.BUSINESS),
        (get_profile, ToolCategory.BUSINESS),
        (get_learning_summary, ToolCategory.BUSINESS),
        (list_my_coupons, ToolCategory.BUSINESS),
        (load_skill, ToolCategory.GUIDANCE),
        (search_knowledge, ToolCategory.KNOWLEDGE),
    ]
)
