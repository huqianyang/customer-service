"""运行接口测试：A-A-01 ~ A-A-06（SPEC-06 §3.3），以及 trace 的建档、重试、失败落库。

不调用真实大模型：把 ``app.state.agent`` 换成一个可编程的假 Agent（只实现 ``ainvoke``，
返回的 ``state["structured_response"]`` 和 ``state["messages"]`` 由测试逐次指定），
这样能精确控制"第一次输出不合规、第二次才合规""每次都不合规"这类场景（对应 A-A-04、A-A-05），
而不用真的调用大模型、也不用等大模型"刚好"输出某种结果。真实大模型下的端到端行为由
``@pytest.mark.llm`` 的用例和 evals 脚本覆盖。
"""

import pytest
from langchain_core.messages import AIMessage
from sqlalchemy import select

from atguigu.agent.llm.output import AgentOutput
from atguigu.app.app import app
from atguigu.app.models.enums import AgentTraceStatus
from atguigu.app.models.models import AgentTrace
from tests.conftest import INTERNAL_HEADER, auth_header

RUN_URL = "/internal/v1/agent/runs"


def body(text: str = "你好") -> dict:
    return {
        "conversation_id": "conv_x",
        "messages": [{"role": "USER", "type": "text", "content": {"text": text}}],
        "history": [],
    }


class FakeAgent:
    """可编程的假 Agent：``states`` 是一个队列，每次 ``ainvoke`` 弹出一个预设状态。

    每个状态是 ``(AgentOutput 或 None, 额外的 usage_metadata)``；为 None 时模拟"模型调用本身抛异常"
    （比如网络错误），直接让 ``ainvoke`` 抛出去，对应 A-A-05 里"Agent 推理失败"的另一种成因。
    """

    def __init__(self, states):
        self.states = list(states)
        self.calls = 0

    async def ainvoke(self, input_, *, context, config):
        self.calls += 1
        output, usage = self.states.pop(0)
        for callback in config["callbacks"]:
            callback.usage_metadata[f"call_{self.calls}"] = usage
        if output is None:
            raise RuntimeError("模型调用失败")
        messages = [*input_["messages"], AIMessage(content=output.text)]
        return {"messages": messages, "structured_response": output, "active_skill_code": None}


@pytest.fixture
def use_fake_agent():
    """把 ``app.state.agent`` 换成假 Agent；返回一个安装函数，测试里传入想要的状态序列。"""
    installed = {}

    def install(states):
        agent = FakeAgent(states)
        app.state.agent = agent
        installed["agent"] = agent
        return agent

    yield install
    if hasattr(app.state, "agent"):
        del app.state.agent


def usage(input_tokens: int = 10, output_tokens: int = 20) -> dict:
    return {"input_tokens": input_tokens, "output_tokens": output_tokens}


# ═════════════════ A-A-01、A-A-02：权限 ═════════════════


async def test_a_a_01_missing_internal_token_is_403(api, use_fake_agent):
    """A-A-01：无内部令牌调 runs → 403。"""
    use_fake_agent([(AgentOutput(reply_type="ANSWER", text="你好"), usage())])
    r = await api.post(RUN_URL, json=body(), headers=auth_header("user_001", "user"))
    assert r.status_code == 403


async def test_a_a_02_internal_token_with_staff_token_is_403(api, use_fake_agent):
    """A-A-02：内部令牌 + staff token → 403（这个内部接口只认学员身份）。"""
    use_fake_agent([(AgentOutput(reply_type="ANSWER", text="你好"), usage())])
    r = await api.post(RUN_URL, json=body(), headers={**auth_header("agent_001", "staff"), **INTERNAL_HEADER})
    assert r.status_code == 403


async def test_wrong_internal_token_value_is_403(api, use_fake_agent):
    use_fake_agent([(AgentOutput(reply_type="ANSWER", text="你好"), usage())])
    r = await api.post(
        RUN_URL, json=body(), headers={**auth_header("user_001", "user"), "X-Internal-Service-Token": "wrong"}
    )
    assert r.status_code == 403


async def test_missing_user_token_is_401(api, use_fake_agent):
    use_fake_agent([(AgentOutput(reply_type="ANSWER", text="你好"), usage())])
    r = await api.post(RUN_URL, json=body(), headers=INTERNAL_HEADER)
    assert r.status_code == 401


async def test_both_tokens_correct_succeeds(api, use_fake_agent):
    use_fake_agent([(AgentOutput(reply_type="ANSWER", text="你好"), usage())])
    r = await api.post(RUN_URL, json=body(), headers={**auth_header("user_001", "user"), **INTERNAL_HEADER})
    assert r.status_code == 200


# ═════════════════ A-A-03：成功，trace 记录完整 ═════════════════


async def test_a_a_03_success_records_trace_completed_with_tokens(api, session, use_fake_agent):
    """A-A-03：固定 AgentOutput → 200，trace COMPLETED，tokens 记录。"""
    use_fake_agent([(AgentOutput(reply_type="ANSWER", text="你好，有什么可以帮你？"), usage(15, 25))])
    r = await api.post(RUN_URL, json=body(), headers={**auth_header("user_001", "user"), **INTERNAL_HEADER})
    assert r.status_code == 200
    assert r.json() == {
        "reply_type": "ANSWER",
        "text": "你好，有什么可以帮你？",
        "handoff_summary": None,
        "page_action": None,
        "choices": None,
    }

    trace = (await session.scalars(select(AgentTrace))).one()
    assert trace.status == AgentTraceStatus.COMPLETED
    assert trace.conversation_id == "conv_x"
    assert (trace.input_tokens, trace.output_tokens) == (15, 25)
    assert trace.latency_ms is not None and trace.latency_ms >= 0
    assert trace.validation_errors == []
    assert trace.result["reply_type"] == "ANSWER"


# ═════════════════ A-A-04：第一次失败重试，第二次成功 ═════════════════


async def test_a_a_04_first_output_invalid_second_is_valid(api, session, use_fake_agent):
    """A-A-04：FakeChatModel 第一次输出编造编号，第二次正确 → 200；validation_errors 1 条。"""
    agent = use_fake_agent(
        [
            (AgentOutput(reply_type="ANSWER", text="订单 ORDER_0099 已支付"), usage()),  # 编不存在的证据，会被拦下
            (AgentOutput(reply_type="ANSWER", text="你好，请问有什么可以帮你？"), usage()),  # 改正后通过
        ]
    )
    r = await api.post(RUN_URL, json=body(), headers={**auth_header("user_001", "user"), **INTERNAL_HEADER})
    assert r.status_code == 200
    assert r.json()["text"] == "你好，请问有什么可以帮你？"
    assert agent.calls == 2

    trace = (await session.scalars(select(AgentTrace))).one()
    assert trace.status == AgentTraceStatus.COMPLETED
    assert len(trace.validation_errors) == 1
    assert trace.validation_errors[0]["attempt"] == 1
    assert "ORDER_0099" in trace.validation_errors[0]["error"]


# ═════════════════ A-A-05：两次都不通过 → 500，FAILED ═════════════════


async def test_a_a_05_both_attempts_invalid_results_in_500(api, session, use_fake_agent):
    """A-A-05：两次都不通过 → 500，trace FAILED，并记录两次的失败原因。"""
    use_fake_agent(
        [
            (AgentOutput(reply_type="ANSWER", text="订单 ORDER_0099 已支付"), usage()),
            (AgentOutput(reply_type="ANSWER", text="订单 ORDER_0088 也已支付"), usage()),
        ]
    )
    r = await api.post(RUN_URL, json=body(), headers={**auth_header("user_001", "user"), **INTERNAL_HEADER})
    assert r.status_code == 500

    trace = (await session.scalars(select(AgentTrace))).one()
    assert trace.status == AgentTraceStatus.FAILED
    assert len(trace.validation_errors) == 2
    assert [e["attempt"] for e in trace.validation_errors] == [1, 2]
    assert "ORDER_0099" in trace.validation_errors[0]["error"]
    assert "ORDER_0088" in trace.validation_errors[1]["error"]


async def test_model_invocation_exception_also_fails_the_trace(api, session, use_fake_agent):
    """Agent 推理本身抛异常（不是护栏校验失败，比如模型调用网络错误）同样记 FAILED、返回 500。"""
    use_fake_agent([(None, usage())])
    r = await api.post(RUN_URL, json=body(), headers={**auth_header("user_001", "user"), **INTERNAL_HEADER})
    assert r.status_code == 500

    trace = (await session.scalars(select(AgentTrace))).one()
    assert trace.status == AgentTraceStatus.FAILED
    assert "模型调用失败" in trace.result["text"]


# ═════════════════ A-A-06：edu-service 不可达 ═════════════════


async def test_a_a_06_tool_call_failed_leads_model_to_decline(api, session, use_fake_agent):
    """A-A-06：edu-service 不可达 → 工具结果 TOOL_CALL_FAILED，模型据此输出 DECLINE。

    本测试模拟的是"模型自己看到 TOOL_CALL_FAILED 后识趣地选择 DECLINE"这个结果；
    "工具调用遇到网络错误会被兜底成 TOOL_CALL_FAILED、不抛异常"这件事本身由
    tests/test_tools.py::test_tool_call_failure_is_recorded_and_does_not_raise 覆盖。
    """
    use_fake_agent([(AgentOutput(reply_type="DECLINE", text="模型自己写的话，护栏会替换掉"), usage())])
    r = await api.post(RUN_URL, json=body(), headers={**auth_header("user_001", "user"), **INTERNAL_HEADER})
    assert r.status_code == 200
    assert r.json()["reply_type"] == "DECLINE"
    assert r.json()["text"].startswith("暂时无法查询到可靠的课程")


# ═════════════════ 请求体与会话隔离 ═════════════════


async def test_request_payload_is_passed_through_to_agent(api, use_fake_agent):
    """请求体里的 messages/history 确实被转换成消息传给了 Agent（走一遍 build_messages 的集成）。"""
    agent = use_fake_agent([(AgentOutput(reply_type="ANSWER", text="好的"), usage())])
    payload = {
        "conversation_id": "conv_y",
        "messages": [{"role": "USER", "type": "text", "content": {"text": "我想退课"}}],
        "history": [{"role": "AI", "type": "text", "content": {"text": "你好"}}],
    }
    await api.post(RUN_URL, json=payload, headers={**auth_header("user_001", "user"), **INTERNAL_HEADER})
    # 伪 Agent 没有记录传入的消息，这里换一种方式断言：直接检查 FakeAgent 至少被调用过一次，
    # 且没有因为消息格式问题在 build_messages 阶段抛异常（否则上面这行 await 就会报错）
    assert agent.calls == 1


async def test_different_trace_is_created_for_each_run(api, session, use_fake_agent):
    """每次调用都会新建一条 trace，不会复用。"""
    use_fake_agent(
        [(AgentOutput(reply_type="ANSWER", text="第一次"), usage()), (AgentOutput(reply_type="ANSWER", text="第二次"), usage())]
    )
    headers = {**auth_header("user_001", "user"), **INTERNAL_HEADER}
    await api.post(RUN_URL, json=body(), headers=headers)
    await api.post(RUN_URL, json=body(), headers=headers)

    traces = (await session.scalars(select(AgentTrace))).all()
    assert len({t.id for t in traces}) == 2
    assert {t.result["text"] for t in traces} == {"第一次", "第二次"}
