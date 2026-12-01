"""页面动作校验：动作码必须在白名单、资源编号必须被本轮工具确认过、业务状态必须允许。

在整体架构里的位置：被 validator.py 在校验 ANSWER 的 ``page_action`` 字段时调用。

对应 SPEC：SPEC-05 §8.3。这一层拦的是"模型自己编了一个 href"或者"没查过订单就生成
申请退费按钮"这种情况——page_action 最终会变成前端的一个可点按钮，必须非常保守。
"""

from typing import Any

from atguigu.agent.harness.rules.action import ACTION_CATALOG, ActionCode
from atguigu.agent.harness.validator.validator import ValidateOutputError
from atguigu.agent.llm.output import PageAction
from atguigu.app.models.models import AgentToolCall


def validate_page_action(
    page_action: PageAction | None, successful_calls: list[AgentToolCall]
) -> dict[str, Any] | None:
    """校验并转换 page_action；没有动作时直接返回 None（单纯查询信息的回复很常见）。

    参数:
        page_action: 模型输出的动作（可能为 None）。
        successful_calls: 本轮成功的 BUSINESS 工具调用。
    返回: 校验通过后生成的 ``{"label", "description", "href"}``；没有动作则 None。
    抛出: ``ValidateOutputError``——动作码不在白名单、缺资源编号、没有确认工具、
          或 apply_refund 指向的订单当前没有可退费的明细。
    """
    if page_action is None:
        return None

    definition = ACTION_CATALOG.get_definition(page_action.action_code)
    if definition is None:
        raise ValidateOutputError("不符合白名单要求的页面动作")

    if definition.resource_type is None:
        return definition.build()

    resource_id = page_action.resource_id
    if not resource_id:
        raise ValidateOutputError("该页面动作必须提供资源编号")

    confirming_call = next(
        (
            call
            for call in successful_calls
            if call.tool_name in definition.confirm_tools and resource_id in _confirmed_resource_ids(call)
        ),
        None,
    )
    if confirming_call is None:
        tools = "/".join(definition.confirm_tools)
        raise ValidateOutputError(f"生成页面动作前必须先用 {tools} 确认 {resource_id}")

    if page_action.action_code == ActionCode.APPLY_REFUND:
        _validate_apply_refund(confirming_call, resource_id)

    return definition.build(resource_id)


def _confirmed_resource_ids(call: AgentToolCall) -> set[str]:
    """这次工具调用确认过哪些资源编号（可能不止一个）。

    大多数确认工具（``get_order`` / ``get_enrollment`` / ``get_course``）是按单个编号查的，
    编号就是调用参数本身（几个工具的参数名不一样：``course_id`` / ``cohort_id`` /
    ``order_id``，这里按已知的几种取第一个存在的值）。
    ``list_refund_requests`` 是例外：它不接受 order_id 参数、一次性返回该学员的全部退费
    记录，这次调用"确认"的是返回列表里出现过的每一个 order_id（M3 评测集 E-08 发现：
    学员问"退费到哪一步了"时模型通常只调这一个工具，原来要求必须另外调一次 get_order
    才算确认，会让模型两次重试都修不好）。
    """
    for key in ("course_id", "cohort_id", "order_id"):
        if key in call.arguments:
            return {call.arguments[key]}
    if call.tool_name == "list_refund_requests":
        records = (call.result or {}).get("data") or []
        return {r["order_id"] for r in records if "order_id" in r}
    return set()


def _validate_apply_refund(get_order_call: AgentToolCall, order_id: str) -> None:
    """apply_refund 的额外条件：该订单的明细里至少有一个 refundable=true（SPEC-05 §8.3）。"""
    items = (get_order_call.result or {}).get("data", {}).get("items", [])
    if not any(item.get("refundable") for item in items):
        raise ValidateOutputError(
            f"订单 {order_id} 当前没有可退费的明细，不能生成申请退费动作，请把 refund_block_reason 告诉学员"
        )
