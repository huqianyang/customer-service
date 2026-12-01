"""状态与业务码的枚举（SPEC-04 §…、SPEC-02 §4 末尾"ai-service 工具层额外使用"）。"""

from enum import StrEnum


class AgentTraceStatus(StrEnum):
    """一次 Run 的执行状态。"""

    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class ToolResultCode(StrEnum):
    """ai-service 工具层额外使用的业务码（edu-service 的业务码见 edu-service 的 common/result.py）。"""

    KNOWLEDGE_SEARCH_COMPLETED = "KNOWLEDGE_SEARCH_COMPLETED"
    TOOL_CALL_FAILED = "TOOL_CALL_FAILED"  # 调用 edu-service 超时 / 网络错误


class ReplyType(StrEnum):
    """Agent 本轮回复的业务类型（SPEC-05 §3 三）。"""

    ANSWER = "ANSWER"
    CLARIFY = "CLARIFY"
    DECLINE = "DECLINE"
    REQUEST_HANDOFF = "REQUEST_HANDOFF"
