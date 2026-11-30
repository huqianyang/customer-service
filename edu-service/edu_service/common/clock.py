"""时钟：把"现在是几点"做成一个可以被替换的依赖。

在整体架构里的位置：
    业务规则里有大量"和现在比较"的判断——班次是未开班还是已结课（SPEC-02 §1.2）、
    课次"已上"还是"待上课"（SPEC-04 §8）、退费按开课与否计算（SPEC-04 §5）。
    如果每处都直接调 ``datetime.now()``，测试就没法固定"现在"，期望值会随真实时间漂移。
    所以所有路由通过 ``Depends(get_now)`` 拿"现在"，测试里用
    ``app.dependency_overrides[get_now]`` 把它固定成种子数据的日期。

时区：平台面向国内学员，"今天"按北京时间算（SPEC-02 §0.4 示例带 +08:00）。
"""

from datetime import date, datetime, timedelta, timezone

# 北京时间（UTC+8）。种子数据、班次日期、"今天"的判断统一用它。
CST = timezone(timedelta(hours=8))


def get_now() -> datetime:
    """FastAPI 依赖：返回带时区的当前时间（北京时间）。测试里会被替换成固定时间。"""
    return datetime.now(CST)


def iso(value: datetime | None) -> str | None:
    """时间戳转成接口输出格式：带 +08:00 的 ISO 8601 字符串（SPEC-02 §0.4），空值原样返回 None。

    数据库里存的是 UTC，读出来的时区取决于连接设置；统一换算成北京时间再输出，
    前端、AI 看到的时间就始终是同一种写法，例如 ``2026-11-02T10:21:00+08:00``。
    """
    return value.astimezone(CST).isoformat() if value is not None else None


def today_of(now: datetime) -> date:
    """把"现在"换算成北京时间的日期（班次起止日期是按北京时间的"天"来算的）。"""
    return now.astimezone(CST).date()
