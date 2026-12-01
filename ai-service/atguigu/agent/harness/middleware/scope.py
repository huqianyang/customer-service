"""SkillScopeMiddleware：每次模型调用前，只暴露当前 Skill 允许的工具。

在整体架构里的位置：
    ``create_agent`` 每次要调用大模型之前都会经过这里（``awrap_model_call`` 是
    LangChain 框架约定的固定钩子名）。它读取 ``request.state`` 里的 ``active_skill_code``，
    据此从全部工具里筛出"这一轮模型真正能看到的"那几个，再放行请求。

为什么要收窄：工具一多，模型选错、同时调用多个不相关工具的概率就会上升；
每轮只给模型看 2～5 个工具，选择更准，也更符合"先 load_skill 再查询"的设计意图。

对应 SPEC：SPEC-05 §4 末尾——"允许工具 = load_skill + 当前 Skill.tools"，
且 ``model_settings={"parallel_tool_calls": False}``（关闭并行工具调用，配合护栏逐条校验）。
"""

from collections.abc import Awaitable, Callable

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse

from atguigu.agent.harness.rules.skill import SKILL_CATALOG
from atguigu.agent.harness.run.context import AgentRuntimeContext, AgentRuntimeState
from atguigu.agent.llm.output import AgentOutput

# 没有加载任何 Skill 时，模型仍然必须能看到 load_skill，否则连"选技能"这一步都做不了
ALWAYS_VISIBLE_TOOLS = ("load_skill",)


class SkillScopeMiddleware(AgentMiddleware[AgentRuntimeContext, AgentRuntimeState, AgentOutput]):
    """按当前 Skill 收窄模型可见的工具集合。"""

    async def awrap_model_call(
        self,
        request: ModelRequest[AgentRuntimeContext],
        handler: Callable[[ModelRequest[AgentRuntimeContext]], Awaitable[ModelResponse[AgentOutput]]],
    ) -> ModelResponse[AgentOutput]:
        """固定钩子方法名，框架在每次模型调用前自动调用。"""
        allowed_names = list(ALWAYS_VISIBLE_TOOLS)

        skill_code = request.state.get("active_skill_code")
        if skill_code is not None:
            definition = SKILL_CATALOG.get_definition(skill_code)
            if definition is not None:  # 状态里存的 skill_code 理论上一定合法（load_skill 才会写入它）
                allowed_names.extend(definition.tools)

        visible_tools = [tool for tool in request.tools if tool.name in allowed_names]
        return await handler(request.override(tools=visible_tools, model_settings={"parallel_tool_calls": False}))
