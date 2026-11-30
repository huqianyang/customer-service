"""Mock AI：开发期的"替身 AI"，阶段 2 用它代替真实的 ai-service（SPEC-01 §2、SPEC-06 §4）。

在整体架构里的位置：
    customer-service 的 AI Worker 调用的是 ``POST {AI_SERVICE_URL}/internal/v1/agent/runs``。
    真实的 ai-service 要到阶段 3 才有，这里用一个按关键词返回固定结果的假服务顶替，
    这样阶段 2 就能把"发消息 → AI 回复 → 转人工 → 接入 → 结束"整条链路跑通并自动化测试。
    接口地址、请求头、请求体、响应格式都和真实 ai-service 一致，阶段 3 只需把 AI_SERVICE_URL 指过去。

规则（只看**最后一条**学员消息的文字，SPEC-06 §4）：

    ===================  =============================================
    文字里包含             返回
    ===================  =============================================
    "错误"                HTTP 500（用来测试 Worker 的重试与失败处理）
    "慢"                  等 3 秒再返回普通回复（用来测试"运行期间学员又发消息"）
    "转人工"              reply_type=REQUEST_HANDOFF，带 handoff_summary
    其他                  reply_type=ANSWER 的普通回复
    ===================  =============================================

和真实 ai-service 一样会校验内部令牌：缺失或不对返回 403（SPEC-06 A-A-01），
所以请求头名字写错的问题在阶段 2 就能暴露，不用等到阶段 3。

启动：``uv run python -m atguigu.mock_ai.app``（默认 127.0.0.1:8002，可用 MOCK_AI_HOST / MOCK_AI_PORT 修改）。
"""

import asyncio
import os
from typing import Any

import uvicorn
from fastapi import FastAPI, Header, HTTPException

from atguigu.common.settings import get_settings

app = FastAPI(title="Mock AI Service")

SLOW_SECONDS = 3  # "慢"：模拟大模型响应慢的秒数


def _last_text(request: dict[str, Any]) -> str:
    """取本轮最后一条学员消息的文字；对象消息（点卡片）没有 text，按空串处理。"""
    messages = request.get("messages") or []
    if not messages:
        return ""
    content = messages[-1].get("content") or {}
    return str(content.get("text", ""))


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "mock-ai"}


@app.post("/internal/v1/agent/runs")
async def start_run(
    request: dict[str, Any],
    x_internal_service_token: str | None = Header(default=None),
) -> dict[str, Any]:
    """按关键词模拟 AI 的响应（扁平结构：reply_type / text / handoff_summary / page_action / choices）。

    ``x_internal_service_token`` 参数对应请求头 ``X-Internal-Service-Token``：
    FastAPI 会自动把参数名里的下划线换成连字符、并忽略大小写来匹配请求头。
    """
    if x_internal_service_token != get_settings().internal_service_token:
        raise HTTPException(status_code=403, detail="内部服务令牌不正确")

    text = _last_text(request)

    if "错误" in text:
        raise HTTPException(status_code=500, detail="模拟的 AI 服务内部错误")

    if "慢" in text:
        await asyncio.sleep(SLOW_SECONDS)

    if "转人工" in text:
        return {
            "reply_type": "REQUEST_HANDOFF",
            "text": "已收到您的请求，正在为您安排人工客服，请稍候。",
            "handoff_summary": "用户主动申请人工服务，请客服查看历史会话并接入处理。",
            "page_action": None,
            "choices": None,
        }
    return {
        "reply_type": "ANSWER",
        "text": f"模拟 AI 回复：您好，请问有什么可以帮助您？（您说的是：{text}）",
        "handoff_summary": None,
        "page_action": None,
        "choices": None,
    }


if __name__ == "__main__":
    uvicorn.run(
        app,
        host=os.environ.get("MOCK_AI_HOST", "127.0.0.1"),
        port=int(os.environ.get("MOCK_AI_PORT", "8002")),
    )
