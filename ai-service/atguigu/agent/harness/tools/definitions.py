"""工具定义：Agent 能调用的全部工具，每个都是 ``@tool async def``。

在整体架构里的位置：
    这是模型唯一能触达 edu-service 数据的入口。SkillScopeMiddleware 会按
    ``active_skill_code`` 过滤出当前可见的子集（见 harness/middleware/scope.py），
    系统提示词只告诉模型"有哪些 Skill"，具体工具列表要 ``load_skill`` 之后才可见。

⚠ 本文件和 rules/skill.py、rules/action.py 一样是"在线教育"领域强绑定的文件
（CLAUDE.md：姊妹项目复用框架时替换这几个文件即可）。

对应 SPEC：SPEC-05 §5。

写法上的几条约定（贯穿全部工具）：
    - 参数用 ``Annotated[类型, "给模型看的说明"]``：模型只看得到函数签名转成的 JSON Schema
      和 docstring，看不到函数体，所以参数说明和 docstring 写得好不好直接决定模型会不会用、
      怎么用这个工具；
    - 资源编号先过 ``normalize_resource_id``（去空格、转大写、``-`` 转 ``_``）：学员打字难免有
      ``order_0002`` / ``ORDER-0002`` 这类变体，统一成 ``ORDER_0002`` 再传给 edu-service；
    - 真正发请求都通过 ``EduClient(runtime.context.access_token).get_json(...)``，
      再交给 ``tool_executor.execute_tool(...)`` 记录审计、兜底异常——工具函数本身只负责
      "拼路径、拼参数"，不处理错误（executor 已经处理了）；
    - 没有查询参数、或参数全是 None 时传 ``{}`` 而不是 ``None``：审计记录里的 arguments
      始终是一个可读的 dict，护栏收集证据时也不用判断 None。
"""

from typing import Annotated

from langchain.tools import ToolRuntime, tool
from langchain_core.messages import ToolMessage
from langgraph.types import Command

from atguigu.agent.harness.rules.skill import SKILL_CATALOG
from atguigu.agent.harness.run.context import AgentRuntimeContext, AgentRuntimeState
from atguigu.agent.harness.tools.executor import tool_executor
from atguigu.app.services.knowledge import KnowledgeService
from atguigu.common.utils import normalize_resource_id
from atguigu.infrastructure.client import EduClient

# ═════════════════ course_service ═════════════════


@tool
async def search_courses(
    query: Annotated[str, "课程名称、方向、分类或学员描述的学习需求"],
    runtime: ToolRuntime[AgentRuntimeContext],
) -> str:
    """根据学员需求搜索在售课程。

    学员询问某类课程或想找课、但没有课程编号时调用。
    返回课程名、分类、授课方式、价格和评分。
    """
    client = EduClient(runtime.context.access_token)
    params = {"query": query}
    return await tool_executor.execute_tool(
        trace_id=runtime.context.trace_id,
        tool_call_id=runtime.tool_call_id,
        tool_name="search_courses",
        tool_arguments=params,
        operation=lambda: client.get_json("/courses", query_params=params),
    )


@tool
async def get_course(
    course_id: Annotated[str, "课程编号，例如 COURSE_0001"],
    runtime: ToolRuntime[AgentRuntimeContext],
) -> str:
    """查询一门课程的详情、简介和课程模块。

    已知课程编号时调用。
    """
    client = EduClient(runtime.context.access_token)
    normalized = normalize_resource_id(course_id)
    return await tool_executor.execute_tool(
        trace_id=runtime.context.trace_id,
        tool_call_id=runtime.tool_call_id,
        tool_name="get_course",
        tool_arguments={"course_id": normalized},
        operation=lambda: client.get_json(f"/courses/{normalized}"),
    )


@tool
async def list_course_cohorts(
    course_id: Annotated[str, "课程编号，例如 COURSE_0001"],
    runtime: ToolRuntime[AgentRuntimeContext],
) -> str:
    """查询一门课程的班次、开课结课日期、授课方式和名额。"""
    client = EduClient(runtime.context.access_token)
    normalized = normalize_resource_id(course_id)
    return await tool_executor.execute_tool(
        trace_id=runtime.context.trace_id,
        tool_call_id=runtime.tool_call_id,
        tool_name="list_course_cohorts",
        tool_arguments={"course_id": normalized},
        operation=lambda: client.get_json(f"/courses/{normalized}/cohorts"),
    )


# ═════════════════ enrollment_service / study_service ═════════════════


@tool
async def list_enrollments(runtime: ToolRuntime[AgentRuntimeContext]) -> str:
    """查询当前学员已报名的全部班次及报名状态。

    学员问"我的班""我报的课"但没指明班次时调用。
    """
    client = EduClient(runtime.context.access_token)
    return await tool_executor.execute_tool(
        trace_id=runtime.context.trace_id,
        tool_call_id=runtime.tool_call_id,
        tool_name="list_enrollments",
        tool_arguments={},
        operation=lambda: client.get_json("/me/enrollments"),
    )


@tool
async def get_enrollment(
    cohort_id: Annotated[str, "班次编号，例如 COHORT_0003"],
    runtime: ToolRuntime[AgentRuntimeContext],
) -> str:
    """查询当前学员在某个班次的报名状态、报名时间和结课时间。"""
    client = EduClient(runtime.context.access_token)
    normalized = normalize_resource_id(cohort_id)
    return await tool_executor.execute_tool(
        trace_id=runtime.context.trace_id,
        tool_call_id=runtime.tool_call_id,
        tool_name="get_enrollment",
        tool_arguments={"cohort_id": normalized},
        operation=lambda: client.get_json(f"/me/enrollments/{normalized}"),
    )


@tool
async def get_study_progress(
    cohort_id: Annotated[str, "班次编号，例如 COHORT_0003"],
    runtime: ToolRuntime[AgentRuntimeContext],
) -> str:
    """查询某个班次的学习进度汇总：出勤、视频、作业、考试。"""
    client = EduClient(runtime.context.access_token)
    normalized = normalize_resource_id(cohort_id)
    return await tool_executor.execute_tool(
        trace_id=runtime.context.trace_id,
        tool_call_id=runtime.tool_call_id,
        tool_name="get_study_progress",
        tool_arguments={"cohort_id": normalized},
        operation=lambda: client.get_json(f"/me/enrollments/{normalized}/progress"),
    )


@tool
async def list_homeworks(
    runtime: ToolRuntime[AgentRuntimeContext],
    cohort_id: Annotated[str | None, "班次编号，可选；不提供则查全部班次的作业"] = None,
) -> str:
    """查询作业及提交、批改状态和分数。"""
    client = EduClient(runtime.context.access_token)
    normalized = normalize_resource_id(cohort_id) if cohort_id else None
    params = {"cohort_id": normalized} if normalized else {}
    return await tool_executor.execute_tool(
        trace_id=runtime.context.trace_id,
        tool_call_id=runtime.tool_call_id,
        tool_name="list_homeworks",
        tool_arguments=params,
        operation=lambda: client.get_json("/me/homeworks", query_params=params or None),
    )


@tool
async def list_exams(
    runtime: ToolRuntime[AgentRuntimeContext],
    cohort_id: Annotated[str | None, "班次编号，可选；不提供则查全部班次的考试"] = None,
) -> str:
    """查询考试及提交状态和成绩。"""
    client = EduClient(runtime.context.access_token)
    normalized = normalize_resource_id(cohort_id) if cohort_id else None
    params = {"cohort_id": normalized} if normalized else {}
    return await tool_executor.execute_tool(
        trace_id=runtime.context.trace_id,
        tool_call_id=runtime.tool_call_id,
        tool_name="list_exams",
        tool_arguments=params,
        operation=lambda: client.get_json("/me/exams", query_params=params or None),
    )


@tool
async def list_video_history(
    runtime: ToolRuntime[AgentRuntimeContext],
    cohort_id: Annotated[str | None, "班次编号，可选；不提供则查全部班次的观看记录"] = None,
) -> str:
    """查询视频观看记录和播放进度。"""
    client = EduClient(runtime.context.access_token)
    normalized = normalize_resource_id(cohort_id) if cohort_id else None
    params = {"cohort_id": normalized} if normalized else {}
    return await tool_executor.execute_tool(
        trace_id=runtime.context.trace_id,
        tool_call_id=runtime.tool_call_id,
        tool_name="list_video_history",
        tool_arguments=params,
        operation=lambda: client.get_json("/me/video-history", query_params=params or None),
    )


# ═════════════════ order_service / refund_service ═════════════════


@tool
async def list_orders(runtime: ToolRuntime[AgentRuntimeContext]) -> str:
    """查询当前学员的订单列表，含明细、金额、状态、是否可退费。只读，不执行任何订单操作。"""
    client = EduClient(runtime.context.access_token)
    return await tool_executor.execute_tool(
        trace_id=runtime.context.trace_id,
        tool_call_id=runtime.tool_call_id,
        tool_name="list_orders",
        tool_arguments={},
        operation=lambda: client.get_json("/orders"),
    )


@tool
async def get_order(
    order_id: Annotated[str, "订单编号，例如 ORDER_0002"],
    runtime: ToolRuntime[AgentRuntimeContext],
) -> str:
    """查询一个订单的详情、明细状态、是否可退费及不可退原因。

    生成订单或退费页面动作前必须调用。
    """
    client = EduClient(runtime.context.access_token)
    normalized = normalize_resource_id(order_id)
    return await tool_executor.execute_tool(
        trace_id=runtime.context.trace_id,
        tool_call_id=runtime.tool_call_id,
        tool_name="get_order",
        tool_arguments={"order_id": normalized},
        operation=lambda: client.get_json(f"/orders/{normalized}"),
    )


@tool
async def list_payments(
    order_id: Annotated[str, "订单编号，例如 ORDER_0002"],
    runtime: ToolRuntime[AgentRuntimeContext],
) -> str:
    """查询订单支付记录。"""
    client = EduClient(runtime.context.access_token)
    normalized = normalize_resource_id(order_id)
    return await tool_executor.execute_tool(
        trace_id=runtime.context.trace_id,
        tool_call_id=runtime.tool_call_id,
        tool_name="list_payments",
        tool_arguments={"order_id": normalized},
        operation=lambda: client.get_json(f"/orders/{normalized}/payments"),
    )


@tool
async def list_refund_requests(
    runtime: ToolRuntime[AgentRuntimeContext],
    order_id: Annotated[str | None, "订单编号，可选；不提供则查全部退费申请"] = None,
) -> str:
    """查询退费申请及处理进度。"""
    client = EduClient(runtime.context.access_token)
    normalized = normalize_resource_id(order_id) if order_id else None
    params = {"order_id": normalized} if normalized else {}
    return await tool_executor.execute_tool(
        trace_id=runtime.context.trace_id,
        tool_call_id=runtime.tool_call_id,
        tool_name="list_refund_requests",
        tool_arguments=params,
        operation=lambda: client.get_json("/refund-requests", query_params=params or None),
    )


# ═════════════════ ticket_service / account_service（P1） ═════════════════


@tool
async def list_service_tickets(runtime: ToolRuntime[AgentRuntimeContext]) -> str:
    """查询当前学员的服务工单及状态。"""
    client = EduClient(runtime.context.access_token)
    return await tool_executor.execute_tool(
        trace_id=runtime.context.trace_id,
        tool_call_id=runtime.tool_call_id,
        tool_name="list_service_tickets",
        tool_arguments={},
        operation=lambda: client.get_json("/service-tickets"),
    )


@tool
async def get_profile(runtime: ToolRuntime[AgentRuntimeContext]) -> str:
    """查询学员档案（P1）。"""
    client = EduClient(runtime.context.access_token)
    return await tool_executor.execute_tool(
        trace_id=runtime.context.trace_id,
        tool_call_id=runtime.tool_call_id,
        tool_name="get_profile",
        tool_arguments={},
        operation=lambda: client.get_json("/me/profile"),
    )


@tool
async def get_learning_summary(runtime: ToolRuntime[AgentRuntimeContext]) -> str:
    """查询学习概览（P1）。"""
    client = EduClient(runtime.context.access_token)
    return await tool_executor.execute_tool(
        trace_id=runtime.context.trace_id,
        tool_call_id=runtime.tool_call_id,
        tool_name="get_learning_summary",
        tool_arguments={},
        operation=lambda: client.get_json("/me/learning-summary"),
    )


@tool
async def list_my_coupons(runtime: ToolRuntime[AgentRuntimeContext]) -> str:
    """查询优惠券（P1）。"""
    client = EduClient(runtime.context.access_token)
    return await tool_executor.execute_tool(
        trace_id=runtime.context.trace_id,
        tool_call_id=runtime.tool_call_id,
        tool_name="list_my_coupons",
        tool_arguments={},
        operation=lambda: client.get_json("/me/coupons"),
    )


# ═════════════════ GUIDANCE：切换 Skill ═════════════════


@tool
async def load_skill(
    skill_code: Annotated[str, "与学员当前问题最相关的 Skill 编码"],
    runtime: ToolRuntime[AgentRuntimeContext, AgentRuntimeState],
) -> Command:
    """加载或切换客服领域 Skill。

    处理课程、报名、学习、订单、退费、工单或规则问题前必须先调用；话题切换时重新加载。
    """
    definition = SKILL_CATALOG.get_definition(skill_code)
    if definition is None:
        # SPEC-05 §5：遇到不存在的 skill_code 不抛异常，而是告诉模型有哪些可选项，让它重新选
        available = "、".join(d.skill_code for d in SKILL_CATALOG.definitions.values())
        return Command(
            update={
                "messages": [
                    ToolMessage(
                        content=f"不存在该 Skill，可用：{available}",
                        tool_call_id=runtime.tool_call_id,
                    )
                ]
            }
        )
    guidance = "\n".join(f"- {g}" for g in definition.guidance)
    return Command(
        update={
            "active_skill_code": skill_code,
            "messages": [
                ToolMessage(
                    content=f"已加载技能 {skill_code}，请遵循以下规则：\n{guidance}" if guidance else f"已加载技能 {skill_code}",
                    tool_call_id=runtime.tool_call_id,
                )
            ],
        }
    )


# ═════════════════ KNOWLEDGE ═════════════════


@tool
async def search_knowledge(
    query: Annotated[str, "需要查询的平台规则或服务政策"],
    runtime: ToolRuntime[AgentRuntimeContext],
) -> str:
    """查询平台规则知识（退费规则、学习服务规则等）。不用于查询学员的实际业务数据。"""
    service = KnowledgeService()
    return await tool_executor.execute_tool(
        trace_id=runtime.context.trace_id,
        tool_call_id=runtime.tool_call_id,
        tool_name="search_knowledge",
        tool_arguments={"query": query},
        operation=service.search,
    )
