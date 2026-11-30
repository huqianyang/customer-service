"""Mock AI 测试：关键词规则（SPEC-06 §4）、内部令牌校验（与真实 ai-service 一致，A-A-01 同款）。

直接用 ASGITransport 调用 mock AI 的 app，不需要启动服务器。
"""

import time

import httpx
import pytest

from atguigu.mock_ai import app as mock_module
from atguigu.mock_ai.app import app as mock_app

RUNS = "/internal/v1/agent/runs"
TOKEN = {"X-Internal-Service-Token": "test-internal-token"}  # conftest 里设置的内部令牌


@pytest.fixture
async def mock():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=mock_app), base_url="http://mock") as c:
        yield c


def body(*texts: str) -> dict:
    """一份请求体：本轮学员消息按顺序给出。"""
    return {
        "conversation_id": "conv_x",
        "messages": [{"role": "USER", "type": "text", "content": {"text": t}} for t in texts],
        "history": [],
    }


async def test_plain_message_gets_answer(mock):
    """普通消息 → ANSWER；字段齐全（page_action、choices、handoff_summary 为空），与 ai-service 的输出结构一致。"""
    r = await mock.post(RUNS, json=body("你好"), headers=TOKEN)
    assert r.status_code == 200
    data = r.json()
    assert data["reply_type"] == "ANSWER" and "你好" in data["text"]
    assert (data["page_action"], data["choices"], data["handoff_summary"]) == (None, None, None)


async def test_keyword_transfer_to_human(mock):
    """含"转人工" → REQUEST_HANDOFF，带转接话术和给客服的摘要。"""
    data = (await mock.post(RUNS, json=body("我要转人工"), headers=TOKEN)).json()
    assert data["reply_type"] == "REQUEST_HANDOFF"
    assert data["text"] and data["handoff_summary"]


async def test_keyword_error_returns_500(mock):
    """含"错误" → HTTP 500（用来测试 Worker 的重试与失败处理）。"""
    assert (await mock.post(RUNS, json=body("触发错误"), headers=TOKEN)).status_code == 500


async def test_keyword_slow_waits_then_answers(mock, monkeypatch):
    """含"慢" → 等一会儿再返回普通回复（真实是 3 秒，这里压到 0.3 秒验证"确实等了、且结果是 ANSWER"）。"""
    monkeypatch.setattr(mock_module, "SLOW_SECONDS", 0.3)
    start = time.monotonic()
    data = (await mock.post(RUNS, json=body("太慢了"), headers=TOKEN)).json()
    assert time.monotonic() - start >= 0.3 and data["reply_type"] == "ANSWER"


async def test_only_the_last_message_decides(mock):
    """只看最后一条学员消息：先说"转人工"再说"你好"→ 普通回复；反过来才转人工。"""
    assert (await mock.post(RUNS, json=body("转人工", "你好"), headers=TOKEN)).json()["reply_type"] == "ANSWER"
    assert (await mock.post(RUNS, json=body("你好", "转人工"), headers=TOKEN)).json()["reply_type"] == "REQUEST_HANDOFF"


async def test_object_message_without_text_is_answered(mock):
    """点卡片产生的对象消息没有 text：按空文字处理，普通回复，不会因为缺字段崩溃。"""
    request = {
        "conversation_id": "conv_x",
        "messages": [{"role": "USER", "type": "object", "content": {"object_type": "cohort", "object_id": "COHORT_0003"}}],
        "history": [],
    }
    assert (await mock.post(RUNS, json=request, headers=TOKEN)).json()["reply_type"] == "ANSWER"


async def test_empty_messages_does_not_crash(mock):
    """messages 为空也不崩溃（返回普通回复）。"""
    request = {"conversation_id": "conv_x", "messages": [], "history": []}
    assert (await mock.post(RUNS, json=request, headers=TOKEN)).json()["reply_type"] == "ANSWER"


@pytest.mark.parametrize(
    "headers",
    [
        {},  # 没带令牌
        {"X-Internal-Service-Token": "wrong"},  # 令牌不对
        {"X-Internal_Service_Token": "test-internal-token"},  # 老师代码的下划线写法：对方读不到，必须被拒
    ],
)
async def test_internal_token_is_required(mock, headers):
    """内部令牌缺失 / 不对 / 请求头名字写成下划线 → 403。这样 Worker 把头名字写错的 bug 在阶段 2 就会暴露。"""
    r = await mock.post(RUNS, json=body("你好"), headers=headers)
    assert r.status_code == 403


async def test_mock_health(mock):
    assert (await mock.get("/health")).json() == {"status": "ok", "service": "mock-ai"}
