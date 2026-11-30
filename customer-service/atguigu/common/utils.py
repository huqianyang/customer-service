"""通用小工具：当前时间、带前缀的唯一 ID、时间序列化。"""

from datetime import UTC, datetime, timedelta, timezone
from uuid import uuid4

# 北京时间（UTC+8）。接口输出的时间统一用它，和 edu-service 保持一致（SPEC-02 §0.4）。
CST = timezone(timedelta(hours=8))


def get_utcnow() -> datetime:
    """当前 UTC 时间（带时区）。数据库里的时间列一律存带时区的时间，这里是它们的默认值来源。"""
    return datetime.now(UTC)


def get_uid(prefix: str) -> str:
    """生成带业务前缀的唯一 ID，如 ``conv_3f2a…``、``msg_…``、``turn_…``、``handoff_…``。

    用 uuid4 的十六进制串，不会重复，也不需要查库取号；前缀让人一眼认出是什么对象。
    """
    return f"{prefix}_{uuid4().hex}"


def iso(value: datetime | None) -> str | None:
    """时间戳转成接口输出格式：带 +08:00 的 ISO 8601 字符串，空值原样返回 None。

    数据库读出来的时区取决于连接设置，统一换算成北京时间再输出，
    前端看到的时间就始终是同一种写法，例如 ``2026-11-02T10:21:00+08:00``。
    """
    return value.astimezone(CST).isoformat() if value is not None else None
