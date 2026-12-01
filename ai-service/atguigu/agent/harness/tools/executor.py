"""ToolExecutor：统一执行一次工具调用，记录审计，返回给大模型的 JSON 字符串。

在整体架构里的位置：
    每个 ``@tool`` 函数（definitions.py）内部真正做事的地方都是调用
    ``tool_executor.execute_tool(...)``，而不是自己直接 await EduClient。这样
    "调用 edu-service → 记录到 agent_tool_calls → 失败兜底" 这套逻辑只写一份。

对应 SPEC：SPEC-05 §1（工具执行：ToolExecutor 审计）、SPEC-02 §4 末尾（TOOL_CALL_FAILED）。

为什么失败不向外抛异常：工具调用失败（edu-service 超时、网络错误、4xx/5xx）是常见情况，
应该让大模型看到"查不到，换个方式处理"而不是让整个 Agent 崩溃；所以这里统一兜底成
``TOOL_CALL_FAILED``，护栏也认得这个码（§8.1：success=false 的业务结果仍算"有依据"，
但 TOOL_CALL_FAILED 不算，§8.1 的"成功"定义里专门排除了它）。

为什么单独开一个数据库会话：工具调用发生在 Agent 推理过程中（可能是并发的多个工具调用，
虽然本项目通过 ``parallel_tool_calls=False`` 关闭了并行），不和外层 Run 的主事务共用会话，
记录失败不会影响主流程，也不用操心会话的生命周期跨越了好几次 await。
"""

import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import BaseModel

from atguigu.app.models.enums import ToolResultCode
from atguigu.app.models.models import AgentToolCall
from atguigu.infrastructure.db import async_session_factory

logger = logging.getLogger(__name__)


class ToolResult(BaseModel):
    """edu-service 统一返回体的最小子集（SPEC-02 §0.2）：工具只关心这四个字段。"""

    success: bool
    code: str
    message: str
    data: Any = None


class ToolExecutor:
    """执行一次工具调用并记录审计。"""

    async def execute_tool(
        self,
        trace_id: str,
        tool_call_id: str,
        tool_name: str,
        tool_arguments: dict[str, Any],
        operation: Callable[[], Awaitable[Any]],
    ) -> str:
        """执行 ``operation``（真正调 edu-service 的那个异步调用），记录结果，返回 JSON 字符串。

        参数:
            trace_id: 本次 Run 的 AgentTrace 编号。
            tool_call_id: 大模型那一侧生成的工具调用 ID（原样记录，供排查对应关系）。
            tool_name: 工具名（如 ``get_order``）。
            tool_arguments: 调用参数（原始值，未必是 edu-service 要的查询参数形态）。
            operation: 真正发请求的协程工厂，调用它得到 edu-service 的 JSON 响应。
        返回: ``ToolResult`` 的 JSON 字符串——这就是大模型在 ToolMessage 里看到的内容。
        """
        start = time.perf_counter()
        try:
            raw_result = await operation()
            tool_result = ToolResult.model_validate(raw_result)
        except Exception:
            logger.exception("工具【%s】调用失败", tool_name)
            tool_result = ToolResult(
                success=False,
                code=ToolResultCode.TOOL_CALL_FAILED,
                message="暂时无法获取到可靠业务数据",
            )
        latency_ms = int((time.perf_counter() - start) * 1000)

        await self._save_tool_call(trace_id, tool_call_id, tool_name, tool_arguments, tool_result, latency_ms)
        return json.dumps(tool_result.model_dump(), ensure_ascii=False)

    async def _save_tool_call(
        self,
        trace_id: str,
        tool_call_id: str,
        tool_name: str,
        tool_arguments: dict[str, Any],
        tool_result: ToolResult,
        latency_ms: int,
    ) -> None:
        async with async_session_factory() as session:
            session.add(
                AgentToolCall(
                    trace_id=trace_id,
                    tool_call_id=tool_call_id,
                    tool_name=tool_name,
                    arguments=tool_arguments,
                    result=tool_result.model_dump(),
                    success=tool_result.success,
                    latency_ms=latency_ms,
                )
            )
            await session.commit()


# 模块级单例：所有工具共用同一个执行器实例
tool_executor = ToolExecutor()
