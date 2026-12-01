"""管理观测服务：运行指标、Run 列表、Run 详情。

在整体架构里的位置：管理端"运行观测""Run 审计"两个页面调用（routers/admin.py）。

对应 SPEC：SPEC-02 §3.2。
"""

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from atguigu.app.models.models import AgentToolCall, AgentTrace


class AdminService:
    """查询 AgentTrace / AgentToolCall 的只读汇总与明细。"""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_metrics(self) -> dict[str, Any]:
        """运行指标（SPEC-02 §3.2）：次数、平均耗时、输入/输出 token 总量。

        一次都没跑过时，``avg``/``sum`` 返回 NULL，这里统一兜底成 0，前端不用处理 null。
        """
        return {
            "agent_runs": await self._scalar(func.count(AgentTrace.id)) or 0,
            "average_latency_ms": round(await self._scalar(func.avg(AgentTrace.latency_ms)) or 0),
            "input_tokens": await self._scalar(func.sum(AgentTrace.input_tokens)) or 0,
            "output_tokens": await self._scalar(func.sum(AgentTrace.output_tokens)) or 0,
        }

    async def _scalar(self, expr):
        return await self.session.scalar(select(expr))

    async def list_runs(self, limit: int) -> list[dict[str, Any]]:
        """最近的 Run 列表，按时间倒序（SPEC-02 §3.2：``state`` = reply_type 或 FAILED）。"""
        traces = (
            await self.session.scalars(select(AgentTrace).order_by(AgentTrace.created_at.desc()).limit(limit))
        ).all()
        return [self._summarize(t) for t in traces]

    async def get_run(self, run_id: str) -> dict[str, Any] | None:
        """一个 Run 的详情 + 它的全部工具调用。Run 不存在返回 None（由路由转成 404）。"""
        trace = await self.session.get(AgentTrace, run_id)
        if trace is None:
            return None
        tool_calls = (
            await self.session.scalars(
                select(AgentToolCall).where(AgentToolCall.trace_id == run_id).order_by(AgentToolCall.created_at)
            )
        ).all()
        return {
            "run": {
                "id": trace.id,
                "state": self._state_of(trace),
                "prompt_version": trace.prompt_version,
                "outcome": trace.result,
                "input_tokens": trace.input_tokens,
                "output_tokens": trace.output_tokens,
                "validation_errors": trace.validation_errors,
            },
            "tool_calls": [
                {
                    "tool_call_id": c.tool_call_id,
                    "tool_name": c.tool_name,
                    "arguments": c.arguments,
                    "latency_ms": c.latency_ms,
                }
                for c in tool_calls
            ],
        }

    def _summarize(self, trace: AgentTrace) -> dict[str, Any]:
        return {
            "id": trace.id,
            "conversation_id": trace.conversation_id,
            "state": self._state_of(trace),
            "model_name": trace.model_name,
            "latency_ms": trace.latency_ms,
            "input_tokens": trace.input_tokens,
            "output_tokens": trace.output_tokens,
        }

    @staticmethod
    def _state_of(trace: AgentTrace) -> str:
        """``state`` = 成功时的 reply_type，失败时固定是 FAILED（SPEC-02 §3.2）。"""
        return (trace.result or {}).get("reply_type") or trace.status
