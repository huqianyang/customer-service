"""业务接口统一返回体（SPEC-02 §0.2）。ai-service 的 ToolResult 直接校验这个结构。"""

from typing import Any


def tool_result(
    success: bool,
    code: str,
    message: str,
    data: Any = None,
    retryable: bool = False,
) -> dict:
    return {
        "success": success,
        "code": code,
        "message": message,
        "data": data,
        "retryable": retryable,
    }


def ok(message: str, data: Any = None, code: str = "OK") -> dict:
    return tool_result(True, code, message, data)


def fail(code: str, message: str, data: Any = None, retryable: bool = False) -> dict:
    return tool_result(False, code, message, data, retryable)
