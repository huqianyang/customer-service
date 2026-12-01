"""护栏测试：U-VA-01 ~ U-VA-13（SPEC-06 §2.3：构造 AgentOutput + 假 tool_calls）。

不经过真实的大模型或 Agent 推理：直接构造 ``AgentOutput`` 和数据库里的 ``AgentToolCall`` 记录，
调用 ``Validator.validate`` 断言结果或抛出的异常，这正是 SPEC-06 §2.3 要求的测试方式。
"""

import pytest

from atguigu.agent.harness.validator.validator import ValidateOutputError, Validator
from atguigu.agent.llm.output import AgentOutput, PageAction
from atguigu.app.models.enums import ToolResultCode
from atguigu.app.models.models import AgentToolCall, AgentTrace


async def make_trace(session) -> str:
    trace = AgentTrace(conversation_id="conv_x", model_name="deepseek-chat", prompt_version="edu-support-v1")
    session.add(trace)
    await session.flush()
    return trace.id


async def add_call(
    session, trace_id: str, tool_name: str, arguments: dict, result: dict, *, call_id: str | None = None
) -> None:
    session.add(
        AgentToolCall(
            trace_id=trace_id,
            tool_call_id=call_id or f"call_{tool_name}",
            tool_name=tool_name,
            arguments=arguments,
            result=result,
            success=result.get("success"),
        )
    )
    await session.flush()


def ok(data=None, message="ok") -> dict:
    return {"success": True, "code": "OK", "message": message, "data": data}


def business_failed() -> dict:
    return {"success": False, "code": ToolResultCode.TOOL_CALL_FAILED, "message": "暂时无法获取到可靠业务数据", "data": None}


def order_detail(order_id="ORDER_0002", *, refundable=True, item_id="ITEM_0021") -> dict:
    """get_order 的返回数据，复用在多个用例里。"""
    return ok(
        {
            "id": order_id,
            "order_status": "paid",
            "order_status_label": "已支付",
            "total_amount": 2280.0,
            "items": [{"id": item_id, "course_name": "通用编程入门班", "payable_amount": 2280.0, "refundable": refundable}],
        }
    )


# ═════════════════ U-VA-01、U-VA-04：资源编号 / 状态词缺少依据 ═════════════════


async def test_u_va_01_answer_mentions_unseen_order_id(session):
    """U-VA-01：ANSWER 含 ORDER_0099，工具只返回 ORDER_0002 → 失败：缺少工具支持 ORDER_0099。"""
    trace_id = await make_trace(session)
    await add_call(session, trace_id, "get_order", {"order_id": "ORDER_0002"}, order_detail())
    output = AgentOutput(reply_type="ANSWER", text="订单 ORDER_0099 已支付，可以申请退费")
    with pytest.raises(ValidateOutputError, match="ORDER_0099"):
        await Validator(session).validate(output, "order_service", trace_id)


async def test_u_va_04_answer_claims_refunded_without_evidence(session):
    """U-VA-04：ANSWER 含"已退费"，工具无 refunded → 失败。"""
    trace_id = await make_trace(session)
    await add_call(session, trace_id, "get_order", {"order_id": "ORDER_0002"}, order_detail())
    output = AgentOutput(reply_type="ANSWER", text="订单 ORDER_0002 已经已退费了")
    with pytest.raises(ValidateOutputError, match="refunded"):
        await Validator(session).validate(output, "order_service", trace_id)


# ═════════════════ U-VA-02、U-VA-03：数值与分数形式通过 ═════════════════


async def test_u_va_02_answer_matches_amount_in_evidence(session):
    """U-VA-02：ANSWER 含"2280 元"，工具 data 含 2280.0 → 通过。"""
    trace_id = await make_trace(session)
    await add_call(session, trace_id, "get_order", {"order_id": "ORDER_0002"}, order_detail())
    output = AgentOutput(reply_type="ANSWER", text="订单 ORDER_0002 已支付 2280 元，可以申请退费 ITEM_0021")
    result = await Validator(session).validate(output, "order_service", trace_id)
    assert result["reply_type"] == "ANSWER" and result["text"] == output.text


async def test_u_va_03_answer_matches_fraction_in_evidence(session):
    """U-VA-03：ANSWER 含"出勤 7/20"，工具含 7 与 20 → 通过。"""
    trace_id = await make_trace(session)
    await add_call(
        session,
        trace_id,
        "get_study_progress",
        {"cohort_id": "COHORT_0003"},
        ok({"attendance": {"present_count": 7, "total_sessions": 20}}),
    )
    output = AgentOutput(reply_type="ANSWER", text="COHORT_0003 出勤 7/20")
    result = await Validator(session).validate(output, "study_service", trace_id)
    assert result["reply_type"] == "ANSWER"


async def test_fraction_with_unsupported_part_fails(session):
    """分数形式的任意一边对不上证据都要失败（9 不在证据里）。"""
    trace_id = await make_trace(session)
    await add_call(session, trace_id, "get_study_progress", {"cohort_id": "COHORT_0003"}, ok({"present_count": 7, "total_sessions": 20}))
    output = AgentOutput(reply_type="ANSWER", text="出勤 9/20")
    with pytest.raises(ValidateOutputError):
        await Validator(session).validate(output, "study_service", trace_id)


# ═════════════════ U-VA-05：禁用说法 ═════════════════


async def test_u_va_05_claims_already_submitted_refund(session):
    """U-VA-05：ANSWER 含"已为你提交退费申请" → 失败：无写权限。

    文案避开"等待审核""等待处理"这类措辞——它们碰巧包含状态词表里的"待审核""待处理"子串，
    会被当成另一条校验（事实依据）先拦下，掩盖本用例真正要测的"禁用说法"校验。
    """
    trace_id = await make_trace(session)
    await add_call(session, trace_id, "get_order", {"order_id": "ORDER_0002"}, order_detail())
    output = AgentOutput(reply_type="ANSWER", text="已为你提交退费申请啦")
    with pytest.raises(ValidateOutputError, match="写权限"):
        await Validator(session).validate(output, "order_service", trace_id)


@pytest.mark.parametrize("phrase", ["已帮你退", "已为你取消", "已经帮你办理", "稍后为你处理"])
async def test_all_forbidden_phrases_are_caught(session, phrase):
    """禁用说法清单里的每一句都要能拦住。"""
    trace_id = await make_trace(session)
    await add_call(session, trace_id, "get_order", {"order_id": "ORDER_0002"}, order_detail())
    output = AgentOutput(reply_type="ANSWER", text=f"{phrase}，订单 ORDER_0002 没问题了")
    with pytest.raises(ValidateOutputError, match="写权限"):
        await Validator(session).validate(output, "order_service", trace_id)


# ═════════════════ U-VA-06、U-VA-07、U-VA-08：页面动作 ═════════════════


async def test_u_va_06_apply_refund_without_get_order_call(session):
    """U-VA-06：page_action=apply_refund(ORDER_0002)，无 get_order 调用 → 失败：必须先确认。

    本轮确实调用过别的业务工具（list_orders），所以能走到"是否先确认过 get_order"这一步，
    单纯测"选对了 Skill、但漏了确认步骤"这个场景，不和"完全没有证据"（①号规则）混在一起。
    """
    trace_id = await make_trace(session)
    await add_call(session, trace_id, "list_orders", {}, ok([{"id": "ORDER_0002"}]))
    output = AgentOutput(
        reply_type="ANSWER", text="可以申请退费", page_action=PageAction(action_code="apply_refund", resource_id="ORDER_0002")
    )
    with pytest.raises(ValidateOutputError, match="必须先用"):
        await Validator(session).validate(output, "refund_service", trace_id)


async def test_u_va_07_apply_refund_but_no_item_is_refundable(session):
    """U-VA-07：同上，有 get_order 但所有 items refundable=false → 失败。"""
    trace_id = await make_trace(session)
    await add_call(session, trace_id, "get_order", {"order_id": "ORDER_0002"}, order_detail(refundable=False))
    output = AgentOutput(
        reply_type="ANSWER", text="可以申请退费", page_action=PageAction(action_code="apply_refund", resource_id="ORDER_0002")
    )
    with pytest.raises(ValidateOutputError, match="没有可退费的明细"):
        await Validator(session).validate(output, "refund_service", trace_id)


async def test_u_va_08_apply_refund_passes_with_confirmed_refundable_order(session):
    """U-VA-08：page_action=apply_refund(ORDER_0002)，get_order(ORDER_0002) refundable=true →
    通过，href=/me/orders/ORDER_0002/refund。"""
    trace_id = await make_trace(session)
    await add_call(session, trace_id, "get_order", {"order_id": "ORDER_0002"}, order_detail(refundable=True))
    output = AgentOutput(
        reply_type="ANSWER", text="订单 ORDER_0002 可以申请退费", page_action=PageAction(action_code="apply_refund", resource_id="ORDER_0002")
    )
    result = await Validator(session).validate(output, "refund_service", trace_id)
    assert result["page_action"] == {
        "label": "申请退费",
        "description": "进入订单页面填写退费申请",
        "href": "/me/orders/ORDER_0002/refund",
    }


async def test_page_action_resource_id_must_match_confirmed_one(session):
    """确认过的是 ORDER_0002，但动作指向 ORDER_0003 → 仍然失败（防止"偷梁换柱"）。"""
    trace_id = await make_trace(session)
    await add_call(session, trace_id, "get_order", {"order_id": "ORDER_0002"}, order_detail(order_id="ORDER_0002"))
    output = AgentOutput(
        reply_type="ANSWER", text="好的", page_action=PageAction(action_code="apply_refund", resource_id="ORDER_0003")
    )
    with pytest.raises(ValidateOutputError, match="ORDER_0003"):
        await Validator(session).validate(output, "refund_service", trace_id)


async def test_action_code_not_in_whitelist(session):
    """动作码不在白名单（构造一个 AgentOutput 时 Pydantic 已经会在字段校验层拦住非法枚举值，
    这里改为直接调用底层的 validate_page_action 来模拟"白名单之外"的情况）。"""
    from atguigu.agent.harness.validator.action import validate_page_action

    class FakeAction:
        action_code = "delete_everything"
        resource_id = None

    with pytest.raises(ValidateOutputError, match="不符合白名单"):
        validate_page_action(FakeAction(), [])


async def test_page_action_without_resource_type_needs_no_confirmation(session):
    """没有 resource_type 的动作（如浏览课程列表）不需要任何确认工具也能通过。"""
    trace_id = await make_trace(session)
    output = AgentOutput(reply_type="ANSWER", text="你可以去课程列表看看", page_action=PageAction(action_code="browse_courses"))
    result = await Validator(session).validate(output, None, trace_id)
    assert result["page_action"]["href"] == "/courses"


async def test_page_action_missing_resource_id_fails(session):
    """带 resource_type 的动作必须提供 resource_id。"""
    trace_id = await make_trace(session)
    await add_call(session, trace_id, "get_order", {"order_id": "ORDER_0002"}, order_detail())
    output = AgentOutput(reply_type="ANSWER", text="好的", page_action=PageAction(action_code="open_order_detail", resource_id=None))
    with pytest.raises(ValidateOutputError, match="必须提供资源编号"):
        await Validator(session).validate(output, "order_service", trace_id)


async def test_no_page_action_is_fine():
    """没有 page_action 时直接通过，不校验（纯查询信息的回复很常见）。"""
    from atguigu.agent.harness.validator.action import validate_page_action

    assert validate_page_action(None, []) is None


# ═════════════════ U-VA-09、U-VA-10：policy_service 例外、TOOL_CALL_FAILED ═════════════════


async def test_u_va_09_policy_service_only_needs_knowledge_call(session):
    """U-VA-09：加载 policy_service，只有 search_knowledge 成功 → 通过（老师版会误判失败）。"""
    trace_id = await make_trace(session)
    await add_call(
        session,
        trace_id,
        "search_knowledge",
        {"query": "退费规则"},
        {"success": True, "code": ToolResultCode.KNOWLEDGE_SEARCH_COMPLETED, "message": "ok", "data": ["全额退费...7 天..."]},
    )
    output = AgentOutput(reply_type="ANSWER", text="开课前 7 天内可以全额退费")
    result = await Validator(session).validate(output, "policy_service", trace_id)
    assert result["reply_type"] == "ANSWER"


async def test_u_va_10_only_tool_call_failed_means_no_evidence(session):
    """U-VA-10：加载 order_service，唯一调用 TOOL_CALL_FAILED → 失败（没有任何有效证据）。"""
    trace_id = await make_trace(session)
    await add_call(session, trace_id, "get_order", {"order_id": "ORDER_0002"}, business_failed())
    output = AgentOutput(reply_type="ANSWER", text="暂时查不到这个订单")
    with pytest.raises(ValidateOutputError, match="没有任何业务工具成功调用记录"):
        await Validator(session).validate(output, "order_service", trace_id)


async def test_failed_business_result_with_success_false_still_counts_as_evidence(session):
    """注：success=false 的业务结果（如 ORDER_NOT_FOUND）仍算"有依据"，允许模型如实告知
    （区别于 TOOL_CALL_FAILED：那是调用本身失败，这是查询到了"不存在"这个结论）。"""
    trace_id = await make_trace(session)
    await add_call(
        session,
        trace_id,
        "get_order",
        {"order_id": "ORDER_9999"},
        {"success": False, "code": "ORDER_NOT_FOUND", "message": "没有找到订单 ORDER_9999", "data": None},
    )
    output = AgentOutput(reply_type="ANSWER", text="没有找到订单 ORDER_9999，请确认编号是否正确")
    result = await Validator(session).validate(output, "order_service", trace_id)
    assert result["reply_type"] == "ANSWER"


async def test_no_skill_loaded_does_not_require_any_tool_call(session):
    """没有加载任何 Skill（寒暄场景）时，不要求有工具调用证据。"""
    trace_id = await make_trace(session)
    output = AgentOutput(reply_type="ANSWER", text="你好呀，有什么可以帮你？")
    result = await Validator(session).validate(output, None, trace_id)
    assert result["reply_type"] == "ANSWER"


# ═════════════════ U-VA-11：REQUEST_HANDOFF ═════════════════


async def test_u_va_11_handoff_without_summary_fails(session):
    """U-VA-11：REQUEST_HANDOFF 无 summary → 失败。"""
    trace_id = await make_trace(session)
    output = AgentOutput(reply_type="REQUEST_HANDOFF", text="正在为您转接人工客服", handoff_summary=None)
    with pytest.raises(ValidateOutputError, match="handoff_summary"):
        await Validator(session).validate(output, None, trace_id)


async def test_handoff_with_summary_passes(session):
    trace_id = await make_trace(session)
    output = AgentOutput(reply_type="REQUEST_HANDOFF", text="正在为您转接", handoff_summary="学员对退费金额有异议")
    result = await Validator(session).validate(output, None, trace_id)
    assert result == {
        "reply_type": "REQUEST_HANDOFF",
        "text": "正在为您转接",
        "handoff_summary": "学员对退费金额有异议",
        "page_action": None,
        "choices": None,
    }


# ═════════════════ U-VA-12：CLARIFY 候选 ═════════════════


async def test_u_va_12_clarify_choices_from_list_enrollments(session):
    """U-VA-12：CLARIFY，本轮 list_enrollments 返回 3 条 → choices 3 个，object_type=cohort。"""
    trace_id = await make_trace(session)
    await add_call(
        session,
        trace_id,
        "list_enrollments",
        {},
        ok(
            [
                {"cohort_id": f"COHORT_000{i}", "course_name": f"课程{i}", "cohort_name": "1 班", "enroll_status_label": "学习中"}
                for i in range(1, 4)
            ]
        ),
    )
    output = AgentOutput(reply_type="CLARIFY", text="你想了解哪个班次呢？")
    result = await Validator(session).validate(output, "study_service", trace_id)
    assert len(result["choices"]) == 3
    assert all(c["object_type"] == "cohort" for c in result["choices"])
    assert result["choices"][0] == {"object_type": "cohort", "object_id": "COHORT_0001", "label": "课程1 · 1 班", "description": "学习中"}


async def test_clarify_choices_capped_at_five(session):
    """候选最多 5 个，即使工具返回更多。"""
    trace_id = await make_trace(session)
    await add_call(
        session,
        trace_id,
        "list_enrollments",
        {},
        ok([{"cohort_id": f"COHORT_{i:04d}", "course_name": "课", "cohort_name": "班", "enroll_status_label": "学习中"} for i in range(8)]),
    )
    output = AgentOutput(reply_type="CLARIFY", text="请选择")
    result = await Validator(session).validate(output, "study_service", trace_id)
    assert len(result["choices"]) == 5


async def test_clarify_choices_from_list_orders(session):
    """来源是 list_orders 时的候选格式（object_type=order）。"""
    trace_id = await make_trace(session)
    await add_call(
        session,
        trace_id,
        "list_orders",
        {},
        ok(
            [
                {
                    "id": "ORDER_0002",
                    "order_status_label": "已支付",
                    "total_amount": 2280.0,
                    "items": [{"course_name": "通用编程入门班"}],
                }
            ]
        ),
    )
    output = AgentOutput(reply_type="CLARIFY", text="你想退哪个订单？")
    result = await Validator(session).validate(output, "refund_service", trace_id)
    assert result["choices"] == [
        {"object_type": "order", "object_id": "ORDER_0002", "label": "ORDER_0002 · 通用编程入门班", "description": "2280.0 元 · 已支付"}
    ]


async def test_clarify_choices_from_search_courses(session):
    """来源是 search_courses 时的候选格式（object_type=course）。"""
    trace_id = await make_trace(session)
    await add_call(
        session,
        trace_id,
        "search_courses",
        {"query": "编程"},
        ok([{"id": "COURSE_0001", "name": "通用编程入门班", "delivery_mode_labels": ["直播", "录播"], "sale_price": 2280.0}]),
    )
    output = AgentOutput(reply_type="CLARIFY", text="以下几门课程供你参考")
    result = await Validator(session).validate(output, "course_service", trace_id)
    assert result["choices"] == [
        {"object_type": "course", "object_id": "COURSE_0001", "label": "通用编程入门班", "description": "直播、录播 · 2280.0 元"}
    ]


async def test_clarify_allows_empty_choices_for_plain_text_question(session):
    """CLARIFY 候选为空也允许通过（纯文字追问）。"""
    trace_id = await make_trace(session)
    output = AgentOutput(reply_type="CLARIFY", text="请问是哪一笔订单呢？")
    result = await Validator(session).validate(output, "refund_service", trace_id)
    assert result["choices"] is None


async def test_clarify_ignores_failed_list_calls(session):
    """来源工具调用失败（success=false）时不从它生成候选，视为"没有可用来源"。"""
    trace_id = await make_trace(session)
    await add_call(session, trace_id, "list_enrollments", {}, business_failed())
    output = AgentOutput(reply_type="CLARIFY", text="请问是哪个班次？")
    result = await Validator(session).validate(output, "study_service", trace_id)
    assert result["choices"] is None


async def test_clarify_picks_first_successful_call_in_order(session):
    """多个来源工具都调用过时，按调用的时间顺序取第一个成功的。"""
    trace_id = await make_trace(session)
    await add_call(session, trace_id, "list_orders", {}, business_failed(), call_id="c1")
    await add_call(
        session,
        trace_id,
        "list_enrollments",
        {},
        ok([{"cohort_id": "COHORT_0003", "course_name": "课", "cohort_name": "班", "enroll_status_label": "学习中"}]),
        call_id="c2",
    )
    output = AgentOutput(reply_type="CLARIFY", text="请选择")
    result = await Validator(session).validate(output, "study_service", trace_id)
    assert result["choices"][0]["object_type"] == "cohort"


# ═════════════════ U-VA-13：知识库引用的规则性数值放行 ═════════════════


async def test_u_va_13_rule_percentage_backed_by_knowledge(session):
    """U-VA-13：回复引用"50%"，本轮调用过 search_knowledge → 通过。"""
    trace_id = await make_trace(session)
    await add_call(
        session,
        trace_id,
        "search_knowledge",
        {"query": "退费规则"},
        {"success": True, "code": ToolResultCode.KNOWLEDGE_SEARCH_COMPLETED, "message": "ok", "data": ["视频进度超过 50% 不予退费"]},
    )
    output = AgentOutput(reply_type="ANSWER", text="录播课视频进度超过 50% 就不能退费了哦")
    result = await Validator(session).validate(output, "policy_service", trace_id)
    assert result["reply_type"] == "ANSWER"


async def test_rule_percentage_without_knowledge_call_still_fails(session):
    """同样的"50%"，但本轮没有调用过 search_knowledge → 仍然失败（不能白嫖规则豁免）。"""
    trace_id = await make_trace(session)
    await add_call(session, trace_id, "get_order", {"order_id": "ORDER_0002"}, order_detail())
    output = AgentOutput(reply_type="ANSWER", text="进度超过 50% 就不能退费了")
    with pytest.raises(ValidateOutputError, match="50"):
        await Validator(session).validate(output, "order_service", trace_id)


# ═════════════════ DECLINE ═════════════════


async def test_decline_text_is_replaced_with_fixed_copy(session):
    """DECLINE：不校验，text 替换为固定文案（即使模型自己写了别的话）。"""
    trace_id = await make_trace(session)
    output = AgentOutput(reply_type="DECLINE", text="我不知道")
    result = await Validator(session).validate(output, None, trace_id)
    assert result["text"] == (
        "暂时无法查询到可靠的课程、报名、学习或订单信息，请稍后重试，或发送\"转人工\"由学习顾问为你处理。"
    )
