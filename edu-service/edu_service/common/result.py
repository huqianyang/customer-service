"""业务接口统一返回体。

在整体架构里的位置：
    edu-service 的业务接口（课程、我的学习、订单、退费、工单）都用它包装响应；
    ai-service 的 ``ToolResult`` 直接按同样的结构校验 edu-service 的返回，
    所以这里的字段名和含义是三个服务之间的"契约"，不能随意改。

对应 SPEC：SPEC-02 §0.2（统一返回体）、§4（业务码总表）。

为什么业务失败也返回 HTTP 200：对 AI 来说，"订单不存在""不满足退费条件"
是需要读懂并转述给用户的正常结果，而不是网络层错误；统一 200 + success=false + code，
AI 工具层就不用区分 HTTP 状态码和业务失败两套逻辑。
"""

from typing import Any


def tool_result(
    success: bool,
    code: str,
    message: str,
    data: Any = None,
    retryable: bool = False,
) -> dict:
    """组装统一返回体（返回 dict，由 FastAPI 序列化成 JSON）。

    参数:
        success: 业务是否成功。
        code: ``"OK"`` 或业务码（如 ``ORDER_NOT_FOUND``，完整列表见 SPEC-02 §4）。
        message: 给人看的说明，AI 会直接转述给学员，所以要写成完整的中文句子。
        data: 业务数据（对象或数组）；失败时为 None 或补充信息。
        retryable: 是否值得重试。只有"服务端临时错误"（如 INTERNAL_ERROR）才为 True，
                   业务规则不满足（如不能退费）重试没有意义，为 False。
    """
    return {
        "success": success,
        "code": code,
        "message": message,
        "data": data,
        "retryable": retryable,
    }


def money(value) -> float:
    """金额转成 JSON 数字（SPEC-02 §0.4：金额是 JSON number）。

    数据库里金额是 Decimal（精确），序列化给前端时才转成 float；``2280.00`` 会输出成 ``2280.0``，
    保留两位小数的显示由前端负责。所有计算都应在转换之前用 Decimal 完成，不要对 float 做金额运算。
    """
    return float(value)


def ok(message: str, data: Any = None, code: str = "OK") -> dict:
    """成功响应的快捷写法。``code`` 默认 ``OK``，
    少数成功场景有专门的码（如重复取消返回 ``ALREADY_CANCELLED``，仍然 success=true）。"""
    return tool_result(True, code, message, data)


def fail(code: str, message: str, data: Any = None, retryable: bool = False) -> dict:
    """失败响应的快捷写法。注意：HTTP 状态码仍是 200，失败信息只在 body 里（见模块说明）。"""
    return tool_result(False, code, message, data, retryable)
