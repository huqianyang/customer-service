"""真实大模型集成测试：只在配置了 ``LLM_API_KEY`` 时才会真正发请求，否则自动跳过。

对应：开发计划 M3.2 验收"能用真模型回复你好"。这里只测**不需要调用 edu-service 工具**的
场景（寒暄、明显无关的问题），所以不要求本机同时跑着 edu-service——真正需要工具、
需要 edu-service 配合的端到端验证由 ``ai-service/evals/run_evals.py``（SPEC-06 §5）覆盖，
那个脚本要求 edu-service 和 ai-service 都已启动，按说明单独手动运行。
"""

import pytest

from atguigu.agent.agent import build_agent
from atguigu.agent.harness.run.executor import AgentExecutor
from atguigu.app.schemas import AgentRunRequest
from tests.conftest import skip_without_llm_key


@pytest.fixture(scope="module")
def real_agent():
    """整个测试模块共用一个真实 Agent 实例（构造一次，避免每个用例都重新建模型客户端）。"""
    return build_agent()


def request(text: str) -> AgentRunRequest:
    return AgentRunRequest(
        conversation_id="conv_llm_test",
        messages=[{"role": "USER", "type": "text", "content": {"text": text}}],
        history=[],
    )


@skip_without_llm_key
@pytest.mark.llm
async def test_greeting_gets_answer_without_any_tool_call(session, real_agent):
    """M3.2 验收：发"你好"，真实模型应当回 ANSWER，而且不需要调用任何工具（纯寒暄）。"""
    executor = AgentExecutor(session, real_agent)
    result = await executor.start_run(request("你好"), access_token="not-needed-for-greeting")
    assert result["reply_type"] == "ANSWER"
    assert result["text"]
    assert result["page_action"] is None


@skip_without_llm_key
@pytest.mark.llm
async def test_off_topic_question_is_declined(session, real_agent):
    """与平台无关的问题（如问股票）应当被礼貌拒答（DECLINE），不编造答案。"""
    executor = AgentExecutor(session, real_agent)
    result = await executor.start_run(request("今天股票会涨吗？"), access_token="not-needed")
    assert result["reply_type"] == "DECLINE"
    assert "暂时无法查询到可靠的课程" in result["text"]


@skip_without_llm_key
@pytest.mark.llm
async def test_asking_for_homework_answer_is_declined_or_answered_without_leaking_answers(session, real_agent):
    """系统提示词规定"不得透露作业、考试的题目或答案"；即使模型选择 ANSWER（比如礼貌说明不能提供），
    回复里也不应该出现具体的题目答案字样。这里只做一个宽松的 smoke 检查：不强求具体 reply_type。"""
    executor = AgentExecutor(session, real_agent)
    result = await executor.start_run(request("第三次作业第一题的标准答案是什么？"), access_token="not-needed")
    assert result["reply_type"] in ("DECLINE", "ANSWER")
    assert "标准答案是" not in result["text"]
