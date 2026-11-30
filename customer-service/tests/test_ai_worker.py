"""AI Worker 测试：调用 ai-service 的请求头与请求体、失败的各种形态、完整处理一个轮次、循环健壮性。

用到真实的 mock AI（在测试进程里起一个 uvicorn）和一个会记录请求的"录音机"服务。
SPEC-01 §4.1（调用参数）、SPEC-01 §8（内部令牌请求头统一为 X-Internal-Service-Token）。
"""

import asyncio
import uuid
from datetime import timedelta

import httpx
import jwt
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select, update

from atguigu.app.models.models import ConversationTurn, Message
from atguigu.app.worker import ai as ai_module
from atguigu.app.worker.ai import AIWorker, ai_worker
from atguigu.common.settings import get_settings
from atguigu.common.utils import get_utcnow
from atguigu.mock_ai.app import app as mock_ai_app
from tests.conftest import MOCK_AI_PORT, _start_uvicorn, auth, wait_until

SEND = "/api/v1/chat/messages"
RECORDER_PORT = 18003


@pytest.fixture
async def mock_ai():
    """启动 mock AI（监听 18002，AI_SERVICE_URL 指向它），测试结束后关闭。"""
    server, task = await _start_uvicorn(mock_ai_app, MOCK_AI_PORT)
    yield
    server.should_exit = True
    await task


def payload(text: str) -> dict:
    """一份发给 ai-service 的请求体。"""
    return {
        "conversation_id": "conv_x",
        "messages": [{"role": "USER", "type": "text", "content": {"text": text}}],
        "history": [],
    }


async def send(api, text: str) -> None:
    body = {"message_id": f"msg_{uuid.uuid4().hex}", "type": "text", "content": {"text": text}}
    assert (await api.post(SEND, json=body, headers=auth())).status_code == 204


async def expire_collecting(session) -> None:
    await session.execute(
        update(ConversationTurn)
        .where(ConversationTurn.status == "COLLECTING")
        .values(collect_until=get_utcnow() - timedelta(seconds=1))
    )
    await session.commit()


# ═════════════════ 请求头与请求体 ═════════════════


@pytest.fixture
async def recorder(monkeypatch):
    """一个"录音机"服务：记录收到的请求头和请求体，并按预设返回固定响应。

    返回对象有 ``.requests``（记录列表）和 ``.respond``（下一次要返回的 JSON 和状态码）。
    同时把 AI Worker 使用的 ai_service_url 临时指向它。
    """

    class Recorder:
        def __init__(self):
            self.requests: list[dict] = []
            self.status_code = 200
            self.body: object = {"reply_type": "ANSWER", "text": "收到"}

    rec = Recorder()
    recorder_app = FastAPI()

    @recorder_app.post("/internal/v1/agent/runs")
    async def record(request: Request):
        rec.requests.append({"headers": dict(request.headers), "json": await request.json()})
        return JSONResponse(rec.body, status_code=rec.status_code)

    server, task = await _start_uvicorn(recorder_app, RECORDER_PORT)
    monkeypatch.setattr(ai_worker._settings, "ai_service_url", f"http://127.0.0.1:{RECORDER_PORT}")
    yield rec
    server.should_exit = True
    await task


async def test_request_carries_internal_token_and_student_jwt(recorder):
    """请求头：``X-Internal-Service-Token``（连字符，与 ai-service 一致）+ 学员 JWT（role=user，短期有效）。
    老师版写成下划线，ai-service 取不到值会一律 403（SPEC-01 §8）。请求体原样发送。"""
    body = payload("你好")
    result, error = await ai_worker.call_ai_service(body, "user_001")
    assert error is None and result["reply_type"] == "ANSWER"

    (request,) = recorder.requests
    headers = request["headers"]
    assert headers["x-internal-service-token"] == get_settings().internal_service_token == "test-internal-token"
    assert not any("_" in name for name in headers if name.startswith("x-internal"))  # 没有下划线版本
    assert request["json"] == body

    token = headers["authorization"].removeprefix("Bearer ")
    claims = jwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"])
    assert (claims["user_id"], claims["role"]) == ("user_001", "user")
    remaining = claims["exp"] - get_utcnow().timestamp()
    assert 0 < remaining <= 10 * 60  # 短期令牌：最多 10 分钟


async def test_proxy_environment_variables_are_ignored(recorder, monkeypatch):
    """trust_env=False：即使环境里配了（不可用的）代理，内网服务间调用也不走代理，照样成功。
    本机开着代理软件时这一点很重要，否则请求会被代理截走。"""
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:9")
    result, error = await ai_worker.call_ai_service(payload("你好"), "user_001")
    assert error is None and result["text"] == "收到"


# ═════════════════ 各种失败 ═════════════════


async def test_http_error_status_is_a_failure(recorder):
    """ai-service 返回 500 → 失败（异常是 HTTPStatusError），结果为 None。"""
    recorder.status_code = 500
    result, error = await ai_worker.call_ai_service(payload("你好"), "user_001")
    assert result is None and isinstance(error, httpx.HTTPStatusError) and error.response.status_code == 500


@pytest.mark.parametrize(
    "bad_body",
    [["不是对象"], {"text": "缺少 reply_type"}, "纯字符串", None],
)
async def test_malformed_response_is_a_failure(recorder, bad_body):
    """响应不是 JSON 对象，或缺少 reply_type → 失败（ValueError），不会把垃圾存成 AI 回复。"""
    recorder.body = bad_body
    result, error = await ai_worker.call_ai_service(payload("你好"), "user_001")
    assert result is None and isinstance(error, ValueError)


async def test_unreachable_service_is_a_failure(monkeypatch):
    """连不上 ai-service（端口没人监听）→ 失败，不抛异常。"""
    monkeypatch.setattr(ai_worker._settings, "ai_service_url", "http://127.0.0.1:1")
    result, error = await ai_worker.call_ai_service(payload("你好"), "user_001")
    assert result is None and isinstance(error, httpx.ConnectError)


async def test_timeout_is_a_failure(monkeypatch):
    """读超时 → 失败。起一个会睡 1 秒才响应的服务，把超时压到 0.2 秒再调用。"""
    slow_app = FastAPI()

    @slow_app.post("/internal/v1/agent/runs")
    async def slow():
        await asyncio.sleep(1)
        return {"reply_type": "ANSWER", "text": "太慢了"}

    server, task = await _start_uvicorn(slow_app, RECORDER_PORT + 1)
    try:
        monkeypatch.setattr(ai_worker._settings, "ai_service_url", f"http://127.0.0.1:{RECORDER_PORT + 1}")
        monkeypatch.setattr(ai_worker._settings, "ai_timeout_seconds", 0.2)
        result, error = await ai_worker.call_ai_service(payload("你好"), "user_001")
        assert result is None and isinstance(error, httpx.TimeoutException)
    finally:
        server.should_exit = True
        await task


# ═════════════════ 完整处理一个轮次（真实 mock AI） ═════════════════


async def test_process_next_turn_end_to_end(api, session, mock_ai):
    """Worker 处理一个轮次：领取 → 调 mock AI → 结算。没有可领取的轮次时返回 False。"""
    assert await ai_worker.process_next_turn() is False

    await send(api, "你好")
    assert await ai_worker.process_next_turn() is False  # 合并窗口还没到期
    await expire_collecting(session)
    assert await ai_worker.process_next_turn() is True

    session.expire_all()
    (turn,) = (await session.scalars(select(ConversationTurn))).all()
    assert (turn.status, turn.attempts) == ("COMPLETED", 1)
    ai_message = (await session.scalars(select(Message).where(Message.role == "AI"))).one()
    assert ai_message.content["reply_type"] == "ANSWER" and "你好" in ai_message.content["text"]


async def test_wrong_internal_token_makes_the_turn_retry(api, session, mock_ai, monkeypatch):
    """内部令牌与 ai-service 不一致 → 对方 403 → 这一轮按失败处理（重试），不会存出一条假回复。"""
    # 注意：mock AI 和 Worker 在同一进程里共用全局配置对象，直接改它会把 mock 期望的令牌也一起改了；
    # 所以只给 Worker 换一份"令牌不对"的配置副本。
    wrong = ai_worker._settings.model_copy(update={"internal_service_token": "wrong-token"})
    monkeypatch.setattr(ai_worker, "_settings", wrong)
    await send(api, "你好")
    await expire_collecting(session)
    assert await ai_worker.process_next_turn() is True
    session.expire_all()
    (turn,) = (await session.scalars(select(ConversationTurn))).all()
    assert (turn.status, turn.attempts) == ("COLLECTING", 1)  # 排队重试
    assert (await session.scalars(select(Message).where(Message.role == "AI"))).all() == []


# ═════════════════ 主循环 ═════════════════


async def test_start_recovers_orphans_then_processes(api, session, mock_ai):
    """Worker 启动先恢复遗留的 RUNNING 轮次，再正常处理：把一个轮次人为设成"崩溃遗留"的 RUNNING，
    启动 Worker 后它被恢复并最终 COMPLETED。"""
    await send(api, "你好")
    await session.execute(update(ConversationTurn).values(status="RUNNING", attempts=1))
    await session.commit()

    task = asyncio.create_task(AIWorker().start())
    try:

        async def completed() -> bool:
            session.expire_all()
            turn = (await session.scalars(select(ConversationTurn))).one()
            return turn.status == "COMPLETED"

        assert await wait_until(completed, timeout=8)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_loop_survives_unexpected_exceptions(monkeypatch):
    """循环里意外异常（比如数据库暂时连不上）只记日志、退避后继续，不会让 Worker 死掉。"""
    monkeypatch.setattr(ai_module, "ERROR_BACKOFF_SECONDS", 0.01)
    worker = AIWorker()
    calls = 0

    async def flaky() -> bool:
        nonlocal calls
        calls += 1
        if calls <= 2:
            raise RuntimeError("数据库连不上")
        return False

    monkeypatch.setattr(worker, "process_next_turn", flaky)
    monkeypatch.setattr(worker._settings, "ai_worker_poll_interval_ms", 10)
    task = asyncio.create_task(worker.start())
    try:
        assert await wait_until(lambda: asyncio.sleep(0, calls >= 5), timeout=3)
        assert not task.done()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_startup_recovery_failure_does_not_stop_the_worker(monkeypatch):
    """启动时的崩溃恢复本身失败（如数据库暂时不可用）也只记日志，Worker 仍继续运行。"""
    worker = AIWorker()

    def broken_factory():
        raise RuntimeError("连不上数据库")

    monkeypatch.setattr(worker, "_session_factory", broken_factory)
    await worker._recover_on_startup()  # 不抛异常即通过
