"""通用小工具：当前时间、带前缀的唯一 ID、资源编号归一化。"""

from datetime import UTC, datetime
from uuid import uuid4


def get_utcnow() -> datetime:
    """当前 UTC 时间（带时区）。数据库时间列的默认值来源。"""
    return datetime.now(UTC)


def get_uid(prefix: str) -> str:
    """生成带业务前缀的唯一 ID，如 ``trace_…``、``tool_…``、``kb_…``。"""
    return f"{prefix}_{uuid4().hex}"


def normalize_resource_id(resource_id: str) -> str:
    """统一业务编号格式：去首尾空格、转大写、连字符转下划线。

    学员在聊天里打字难免有"order_0002""ORDER-0002""order 0002"这样的变体，
    工具调用 edu-service 之前统一成 ``ORDER_0002`` 这种标准形式，edu-service 才找得到。
    """
    return resource_id.strip().upper().replace("-", "_")
