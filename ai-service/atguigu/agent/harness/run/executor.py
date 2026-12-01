"""AgentExecutor：执行一轮 AI 回复的完整流程（建 trace → 推理 → 护栏 → 记录结果）。

在整体架构里的位置：``POST /internal/v1/agent/runs`` 的路由直接调用 ``start_run``；
它是 customer-service 的 AI Worker 唯一打交道的对象（SPEC-05 §1 的运行流程图）。

对应 SPEC：SPEC-05 §1。
"""

import time
from typing import Any

from fastapi import HTTPException
from langchain_core.callbacks import UsageMetadataCallbackHandler
from langchain_core.messages import BaseMessage, SystemMessage
from sqlalchemy.ext.asyncio import AsyncSession

from atguigu.agent.harness.run.context import AgentRuntimeContext, build_messages
from atguigu.agent.harness.validator.validator import ValidateOutputError, Validator
from atguigu.app.models.enums import AgentTraceStatus
from atguigu.app.models.models import AgentTrace
from atguigu.app.schemas import AgentRunRequest
from atguigu.common.settings import get_settings


class AgentExecutor:
    """封装一次 Run 的建档、推理重试、护栏校验、结果落库。"""

    def __init__(self, session: AsyncSession, agent: Any):
        self._settings = get_settings()
        self._session = session
        self._agent = agent
        self._validator = Validator(session)

    async def start_run(self, payload: AgentRunRequest, access_token: str) -> dict[str, Any]:
        """执行一轮 AI 回复，返回最终要交给 customer-service 的结构化结果。

        参数:
            payload: ``AgentRunRequest``（本轮消息 + 历史）。
            access_token: 学员自己的 JWT（工具调用 edu-service 时要用）。
        抛出: HTTP 500——Agent 推理或护栏校验最终失败（customer-service 会据此重试整个 Run）。
        """
        trace = AgentTrace(
            conversation_id=payload.conversation_id,
            status=AgentTraceStatus.RUNNING,
            model_name=self._settings.llm_model,
            prompt_version=self._settings.prompt_version,
        )
        # 先提交才能拿到 trace.id（工具审计要引用它），所以这里单独 commit 一次
        self._session.add(trace)
        await self._session.commit()

        runtime_context = AgentRuntimeContext(access_token=access_token, trace_id=trace.id)
        started_at = time.perf_counter()
        try:
            result, input_tokens, output_tokens = await self._run_with_retries(runtime_context, payload, trace)
        except Exception as exc:
            trace.status = AgentTraceStatus.FAILED
            trace.result = {"text": f"Agent 执行失败，原因是 {exc}"}
            trace.latency_ms = int((time.perf_counter() - started_at) * 1000)
            await self._session.commit()
            raise HTTPException(status_code=500, detail="AI 服务调用失败了") from exc

        trace.status = AgentTraceStatus.COMPLETED
        trace.result = result
        trace.input_tokens = input_tokens
        trace.output_tokens = output_tokens
        trace.latency_ms = int((time.perf_counter() - started_at) * 1000)
        await self._session.commit()
        return result

    async def _run_with_retries(
        self, runtime_context: AgentRuntimeContext, payload: AgentRunRequest, trace: AgentTrace
    ) -> tuple[dict[str, Any], int, int]:
        """推理 + 护栏校验，失败则把错误原因作为 SystemMessage 喂回去重试（SPEC-05 §1）。"""
        messages: list[BaseMessage] = build_messages(payload)
        callback = UsageMetadataCallbackHandler()
        state: dict[str, Any] = {}
        validated: dict[str, Any] = {}

        for attempt in range(1, self._settings.agent_max_attempts + 1):
            state = await self._agent.ainvoke(
                {"messages": messages},
                context=runtime_context,
                config={"callbacks": [callback]},
            )
            try:
                validated = await self._validator.validate(
                    state["structured_response"], state.get("active_skill_code"), runtime_context.trace_id
                )
                break
            except ValidateOutputError as exc:
                trace.validation_errors = [*trace.validation_errors, {"attempt": attempt, "error": str(exc)}]
                if attempt == self._settings.agent_max_attempts:
                    raise
                messages = [*state["messages"], SystemMessage(content=f"上次的回复未通过校验:{exc},请修正后重新回复")]

        input_tokens, output_tokens = self._summarize_tokens(callback)
        return validated, input_tokens, output_tokens

    @staticmethod
    def _summarize_tokens(callback: UsageMetadataCallbackHandler) -> tuple[int, int]:
        """汇总整个重试过程里全部模型调用的 token 用量。"""
        all_usage = list(callback.usage_metadata.values())
        input_tokens = sum(u.get("input_tokens", 0) for u in all_usage)
        output_tokens = sum(u.get("output_tokens", 0) for u in all_usage)
        return input_tokens, output_tokens
