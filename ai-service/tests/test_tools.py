"""工具定义测试：参数归一化、路径拼接、审计记录、异常兜底、load_skill 的状态更新。

不启动真实的 Agent / 大模型：用一个最小的 ``FakeRuntime`` 替身（只提供工具函数实际用到的
``.context`` 和 ``.tool_call_id``），通过 ``.coroutine`` 直接调用 ``@tool`` 包装前的原始协程函数——
``.ainvoke`` 会按 ``ToolRuntime`` 的严格类型校验参数，拒绝我们的替身对象，``.coroutine`` 跳过这层校验。
再 monkeypatch ``EduClient.get_json`` 返回预设数据，这样不依赖真实 edu-service 也能测通路。
"""

from dataclasses import dataclass

import pytest

from atguigu.agent.harness.run.context import AgentRuntimeContext
from atguigu.agent.harness.tools import definitions as defs
from atguigu.agent.harness.tools.executor import tool_executor
from atguigu.app.models.models import AgentToolCall, AgentTrace
from atguigu.infrastructure.client import EduClient


@dataclass
class FakeRuntime:
    """最小的 ToolRuntime 替身：工具函数只用到 ``.context`` 和 ``.tool_call_id``。"""

    context: AgentRuntimeContext
    tool_call_id: str = "call_1"


async def make_trace(session) -> str:
    """建一条 AgentTrace 并**提交**（不是只 flush）。

    ``ToolExecutor.execute_tool`` 为了不干扰外层的 Agent 推理事务，审计记录是在它自己
    新开的一个数据库会话里写的（见 harness/tools/executor.py 的说明）——这个会话看到的是
    已提交到数据库的数据，本测试会话里只 flush 还没 commit 的 trace，另一个连接是看不到的，
    所以这里必须真正提交。
    """
    trace = AgentTrace(conversation_id="conv_x", model_name="deepseek-chat", prompt_version="edu-support-v1")
    session.add(trace)
    await session.commit()
    return trace.id


async def latest_call(session) -> AgentToolCall:
    from sqlalchemy import select

    return (await session.scalars(select(AgentToolCall).order_by(AgentToolCall.id.desc()))).first()


def fake_runtime(trace_id: str) -> FakeRuntime:
    return FakeRuntime(context=AgentRuntimeContext(access_token="student-token", trace_id=trace_id))


@pytest.fixture
def fake_edu(monkeypatch):
    """monkeypatch EduClient.get_json：记录被请求的路径/参数，返回预设的响应。"""
    calls: list[tuple[str, dict | None]] = []
    response = {"success": True, "code": "OK", "message": "ok", "data": {}}

    async def fake_get_json(self, path, query_params=None):
        calls.append((path, query_params))
        return response

    monkeypatch.setattr(EduClient, "get_json", fake_get_json)
    return calls, response


async def test_get_order_normalizes_resource_id_and_builds_path(session, fake_edu):
    """资源编号归一化（去空格、转大写、- 转 _），拼出的路径与记录的参数都用归一化后的值。"""
    calls, _ = fake_edu
    trace_id = await make_trace(session)
    await defs.get_order.coroutine(order_id=" order-0002 ", runtime=fake_runtime(trace_id))

    assert calls == [("/orders/ORDER_0002", None)]
    call = await latest_call(session)
    assert (call.tool_name, call.arguments, call.success) == ("get_order", {"order_id": "ORDER_0002"}, True)


async def test_search_courses_passes_query_params(session, fake_edu):
    calls, _ = fake_edu
    trace_id = await make_trace(session)
    await defs.search_courses.coroutine(query="编程入门", runtime=fake_runtime(trace_id))
    assert calls == [("/courses", {"query": "编程入门"})]


async def test_optional_cohort_id_omitted_sends_no_query_params(session, fake_edu):
    """list_homeworks 不传 cohort_id 时，查询参数应为 None（不是 {"cohort_id": None}）。"""
    calls, _ = fake_edu
    trace_id = await make_trace(session)
    await defs.list_homeworks.coroutine(runtime=fake_runtime(trace_id))
    assert calls == [("/me/homeworks", None)]

    calls.clear()
    await defs.list_homeworks.coroutine(cohort_id="cohort_0003", runtime=fake_runtime(trace_id))
    assert calls == [("/me/homeworks", {"cohort_id": "COHORT_0003"})]


async def test_list_orders_has_no_arguments(session, fake_edu):
    """没有参数的工具（list_orders）审计记录的 arguments 是空字典，不是 None。"""
    trace_id = await make_trace(session)
    await defs.list_orders.coroutine(runtime=fake_runtime(trace_id))
    call = await latest_call(session)
    assert call.arguments == {}


async def test_tool_call_failure_is_recorded_and_does_not_raise(session, monkeypatch):
    """edu-service 连不上时：工具不抛异常，审计记录 success=False、code=TOOL_CALL_FAILED。"""

    async def boom(self, path, query_params=None):
        raise ConnectionError("edu-service 连不上")

    monkeypatch.setattr(EduClient, "get_json", boom)
    trace_id = await make_trace(session)
    result = await defs.get_order.coroutine(order_id="ORDER_0002", runtime=fake_runtime(trace_id))

    import json

    parsed = json.loads(result)
    assert (parsed["success"], parsed["code"]) == (False, "TOOL_CALL_FAILED")
    call = await latest_call(session)
    assert call.success is False and call.result["code"] == "TOOL_CALL_FAILED"


async def test_malformed_edu_response_is_also_tool_call_failed(session, monkeypatch):
    """edu-service 返回的内容不符合 ToolResult 的形状（比如少了必填字段）时同样兜底成失败，不崩溃。"""

    async def bad_shape(self, path, query_params=None):
        return {"not": "a valid tool result"}

    monkeypatch.setattr(EduClient, "get_json", bad_shape)
    trace_id = await make_trace(session)
    result = await defs.get_course.coroutine(course_id="COURSE_0001", runtime=fake_runtime(trace_id))
    import json

    assert json.loads(result)["code"] == "TOOL_CALL_FAILED"


async def test_load_skill_updates_state_and_returns_guidance():
    """load_skill：合法编码 → Command 更新 active_skill_code，消息里带上该 Skill 的使用规则。"""
    from langgraph.types import Command

    result = await defs.load_skill.coroutine(skill_code="refund_service", runtime=fake_runtime("trace_x"))
    assert isinstance(result, Command)
    assert result.update["active_skill_code"] == "refund_service"
    message = result.update["messages"][0]
    assert "refund_service" in message.content and "apply_refund" in message.content
    assert message.tool_call_id == "call_1"


async def test_load_skill_unknown_code_does_not_raise():
    """SPEC-05 §5：不存在的 skill_code 返回提示信息，不抛异常、不更新 active_skill_code。"""
    from langgraph.types import Command

    result = await defs.load_skill.coroutine(skill_code="nonexistent", runtime=fake_runtime("trace_x"))
    assert isinstance(result, Command)
    assert "active_skill_code" not in result.update
    assert "不存在该 Skill" in result.update["messages"][0].content
    assert "refund_service" in result.update["messages"][0].content  # 列出了可用的编码


async def test_search_knowledge_uses_knowledge_service(session):
    """search_knowledge 不经过 EduClient，直接走 KnowledgeService（本期返回全部知识内容）。"""
    from atguigu.app.models.models import KnowledgeChunk

    session.add(KnowledgeChunk(file_name="课程退费规则.pdf", content="全额退费规则……"))
    await session.commit()

    trace_id = await make_trace(session)
    result = await defs.search_knowledge.coroutine(query="退费规则", runtime=fake_runtime(trace_id))
    import json

    parsed = json.loads(result)
    assert parsed["code"] == "KNOWLEDGE_SEARCH_COMPLETED"
    assert "全额退费规则" in parsed["data"][0]


async def test_tool_executor_is_the_same_singleton_used_by_all_tools():
    """所有工具共用同一个 ToolExecutor 实例（审计逻辑只有一份实现）。"""
    import inspect

    source = inspect.getsource(defs)
    assert source.count("tool_executor.execute_tool(") >= 17
    assert tool_executor is defs.tool_executor
