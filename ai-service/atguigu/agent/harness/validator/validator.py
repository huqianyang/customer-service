"""Validator：护栏校验的总入口，按 reply_type 分派到各自的校验逻辑。

在整体架构里的位置：``AgentExecutor``（run/executor.py）每次拿到模型的结构化输出后
都调用 ``Validator.validate(...)``；通过则返回给 customer-service 的最终 dict，
失败则抛 ``ValidateOutputError``，executor 把错误信息包成 SystemMessage 喂回去，
让模型在同一个 Run 里再试一次（最多 ``AGENT_MAX_ATTEMPTS`` 次）。

对应 SPEC：SPEC-05 §8.1。

⚠ ``ValidateOutputError`` 定义在本文件最顶部、在 import answer.py / action.py 之前——
这两个文件要从本模块导入这个异常类，而本模块又要导入它们来调用校验函数，
形成了一个"你中有我"的循环引用。Python 的导入机制允许这样：只要被导入的名字
在执行到那条 import 语句之前已经在本模块的命名空间里定义好，对方就能正常拿到它。
把这个类放在文件最开头、紧跟在不会引发循环的基础 import 之后，就是为了保证这一点。
"""

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


class ValidateOutputError(ValueError):
    """护栏校验失败时抛出；错误信息会原样喂给模型，提示它怎么修正。"""


from atguigu.agent.harness.rules.skill import SkillCode
from atguigu.agent.harness.tools.catalog import TOOL_CATALOG, ToolCategory
from atguigu.agent.harness.validator.action import validate_page_action
from atguigu.agent.harness.validator.answer import validate_answer
from atguigu.agent.llm.output import AgentOutput
from atguigu.app.models.enums import ReplyType, ToolResultCode
from atguigu.app.models.models import AgentToolCall

# DECLINE 的固定文案（SPEC-05 §8.1）
DECLINE_TEXT = "暂时无法查询到可靠的课程、报名、学习或订单信息，请稍后重试，或发送\"转人工\"由学习顾问为你处理。"

# 禁用说法：AI 只读，不能让学员误以为写操作已经办好（SPEC-05 §8.1 ④）
FORBIDDEN_PHRASES = ("已为你提交", "已帮你退", "已为你取消", "已经帮你办理", "稍后为你处理")

# CLARIFY 候选最多给几个（SPEC-05 §8.4）
MAX_CLARIFY_CHOICES = 5

# 能产生 CLARIFY 候选的工具，按优先级顺序尝试（"按本轮调用顺序取第一个命中的"，
# 这里的顺序只是决定"都没调用过时"不会报错，真正的先后仍按工具调用的时间顺序）
CLARIFY_SOURCE_TOOLS = ("list_enrollments", "list_orders", "search_courses")


class Validator:
    """护栏校验器，绑定一次 Run 的数据库会话。"""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def validate(self, agent_output: AgentOutput, skill_code: str | None, trace_id: str) -> dict[str, Any]:
        """按 reply_type 校验，返回最终要交给 customer-service 的 dict。

        参数:
            agent_output: 模型的结构化输出。
            skill_code: 本轮（如果加载过）的 Skill 编码，来自 Agent 状态。
            trace_id: 本次 Run 的 AgentTrace 编号，用来查这一轮的全部工具调用记录。
        抛出: ``ValidateOutputError``——具体原因见各条校验规则的说明。
        """
        tool_calls = (
            await self._session.scalars(
                select(AgentToolCall).where(AgentToolCall.trace_id == trace_id).order_by(AgentToolCall.created_at)
            )
        ).all()

        if agent_output.reply_type == ReplyType.ANSWER:
            return self._validate_answer(agent_output, skill_code, tool_calls)
        if agent_output.reply_type == ReplyType.REQUEST_HANDOFF:
            return self._validate_handoff(agent_output)
        if agent_output.reply_type == ReplyType.CLARIFY:
            return self._validate_clarify(agent_output, tool_calls)
        return self._build_output(ReplyType.DECLINE, DECLINE_TEXT)  # 其余一律按 DECLINE 处理，文案固定

    def _validate_answer(
        self, agent_output: AgentOutput, skill_code: str | None, tool_calls: list[AgentToolCall]
    ) -> dict[str, Any]:
        business_calls = [c for c in tool_calls if TOOL_CATALOG.get_category(c.tool_name) == ToolCategory.BUSINESS]
        successful_business_calls = [c for c in business_calls if (c.result or {}).get("code") != ToolResultCode.TOOL_CALL_FAILED]
        knowledge_calls = [c for c in tool_calls if TOOL_CATALOG.get_category(c.tool_name) == ToolCategory.KNOWLEDGE]
        successful_knowledge_calls = [c for c in knowledge_calls if (c.result or {}).get("success")]

        # ① 已加载 Skill 却没有任何"有效证据"调用 → 失败。
        # policy_service 只有知识工具，没有 BUSINESS 工具，所以它的"有效证据"是成功的 search_knowledge
        # 调用，而不是业务工具（老师版没有这条例外，会把 policy_service 的每一轮都误判成失败）。
        if skill_code is not None:
            has_evidence = (
                bool(successful_knowledge_calls) if skill_code == SkillCode.POLICY_SERVICE else bool(successful_business_calls)
            )
            if not has_evidence:
                raise ValidateOutputError("已经加载了技能，但是没有任何业务工具成功调用记录")

        # ② 文本事实校验
        validate_answer(
            agent_output.text,
            successful_business_calls,
            knowledge_used=bool(successful_knowledge_calls),
            skill_code=skill_code,
        )

        # ③ 页面动作校验
        page_action = validate_page_action(agent_output.page_action, successful_business_calls)

        # ④ 禁用说法：不得声称已经办好写操作
        if any(phrase in agent_output.text for phrase in FORBIDDEN_PHRASES):
            raise ValidateOutputError("你没有写权限，不能声称已办理，请改为引导学员到页面操作")

        return self._build_output(ReplyType.ANSWER, agent_output.text, page_action=page_action)

    def _validate_handoff(self, agent_output: AgentOutput) -> dict[str, Any]:
        if not agent_output.handoff_summary:
            raise ValidateOutputError("请求转人工必须提供 handoff_summary")
        return self._build_output(
            ReplyType.REQUEST_HANDOFF, agent_output.text, handoff_summary=agent_output.handoff_summary
        )

    def _validate_clarify(self, agent_output: AgentOutput, tool_calls: list[AgentToolCall]) -> dict[str, Any]:
        # 候选为空也允许通过（纯文字追问，比如"请问是哪个订单呢？"不一定查过工具）
        choices = self._build_clarify_choices(tool_calls)
        return self._build_output(ReplyType.CLARIFY, agent_output.text, choices=choices)

    @staticmethod
    def _build_clarify_choices(tool_calls: list[AgentToolCall]) -> list[dict[str, Any]] | None:
        """从本轮调用过的来源工具里，按调用顺序取第一个成功的，生成候选卡片（SPEC-05 §8.4）。"""
        for call in tool_calls:
            if call.tool_name not in CLARIFY_SOURCE_TOOLS or not (call.result or {}).get("success"):
                continue
            items = (call.result or {}).get("data") or []
            if call.tool_name == "list_enrollments":
                choices = [
                    {
                        "object_type": "cohort",
                        "object_id": item["cohort_id"],
                        "label": f"{item['course_name']} · {item['cohort_name']}",
                        "description": item["enroll_status_label"],
                    }
                    for item in items
                ]
            elif call.tool_name == "list_orders":
                choices = [
                    {
                        "object_type": "order",
                        "object_id": order["id"],
                        "label": f"{order['id']} · {'、'.join(i['course_name'] for i in order['items'])}",
                        "description": f"{order['total_amount']} 元 · {order['order_status_label']}",
                    }
                    for order in items
                ]
            else:  # search_courses
                choices = [
                    {
                        "object_type": "course",
                        "object_id": course["id"],
                        "label": course["name"],
                        "description": f"{'、'.join(course['delivery_mode_labels'])} · {course['sale_price']} 元",
                    }
                    for course in items
                ]
            return choices[:MAX_CLARIFY_CHOICES] or None
        return None

    @staticmethod
    def _build_output(
        reply_type: ReplyType,
        text: str,
        *,
        handoff_summary: str | None = None,
        page_action: dict[str, Any] | None = None,
        choices: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """统一的输出结构（SPEC-02 §3.1 响应体）。"""
        return {
            "reply_type": reply_type,
            "text": text,
            "handoff_summary": handoff_summary,
            "page_action": page_action,
            "choices": choices,
        }
