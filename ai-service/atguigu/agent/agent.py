"""组装 Agent：模型、工具、中间件、结构化输出、系统提示词、运行时状态。

在整体架构里的位置：app/app.py 的 lifespan 里调用一次 ``build_agent()``，
挂在 ``app.state.agent`` 上，整个进程生命周期内复用同一个 Agent 实例
（``create_agent`` 的返回值是无状态的"编译好的图"，可以安全地被多个请求并发调用）。

对应 SPEC：SPEC-05 §1。
"""

from langchain.agents import create_agent

from atguigu.agent.harness.middleware.scope import SkillScopeMiddleware
from atguigu.agent.harness.run.context import AgentRuntimeState
from atguigu.agent.harness.tools.catalog import TOOL_CATALOG
from atguigu.agent.llm.adapter import get_model_client
from atguigu.agent.llm.output import AgentOutput
from atguigu.agent.llm.prompt import build_system_prompt


def build_agent():
    """构造并返回编译好的 Agent。"""
    return create_agent(
        model=get_model_client(),
        tools=TOOL_CATALOG.get_agent_tools(),
        middleware=[SkillScopeMiddleware()],
        response_format=AgentOutput,
        system_prompt=build_system_prompt(),
        state_schema=AgentRuntimeState,
        name="在线教育学习顾问",
    )
