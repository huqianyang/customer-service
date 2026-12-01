"""上下文构建测试：U-CT-01 ~ U-CT-05（SPEC-06 §2.4，规则见 SPEC-05 §2）。"""

from langchain_core.messages import HumanMessage

from atguigu.agent.harness.run.context import build_messages
from atguigu.app.schemas import AgentRunRequest
from atguigu.common.settings import get_settings


def text_msg(role: str, text: str) -> dict:
    return {"role": role, "type": "text", "content": {"text": text}}


def obj_msg(role: str, **content) -> dict:
    return {"role": role, "type": "object", "content": content}


def payload(messages: list[dict], history: list[dict]) -> AgentRunRequest:
    return AgentRunRequest(conversation_id="conv_x", messages=messages, history=history)


def test_u_ct_01_only_last_30_history_messages():
    """U-CT-01：40 条历史 → 只取最后 30 条。"""
    history = [text_msg("USER" if i % 2 == 0 else "AI", f"第{i}条") for i in range(40)]
    messages = build_messages(payload([text_msg("USER", "最新一句")], history))
    assert get_settings().history_message_limit == 30
    # 历史 30 条 + 当前 1 条 = 31；第一条历史应当是原始列表的第 10 条（40 条取最后 30 条）
    assert len(messages) == 31
    assert messages[0].content == "第10条"
    assert messages[-2].content == "第39条"


def test_u_ct_02_truncate_by_character_budget():
    """U-CT-02：历史总字数 20000 → 从新到旧截到 ≤12000。"""
    assert get_settings().history_character_budget == 12000
    history = [text_msg("USER", "甲" * 2000) for _ in range(10)]  # 共 20000 字
    messages = build_messages(payload([text_msg("USER", "最新")], history))
    history_messages = messages[:-1]  # 最后一条是本轮消息
    total_chars = sum(len(m.content) for m in history_messages)
    assert total_chars <= 12000
    assert len(history_messages) == 6  # 每条 2000 字，最多能装下 6 条（12000）


def test_u_ct_03_drop_until_first_user_message():
    """U-CT-03：截取后首条是 AI → 丢弃到第一条 USER 为止。"""
    # 构造一个场景：按条数/字符截断后恰好从一条 AI 消息开始
    history = [text_msg("AI", "这是被截掉前缀后留下的第一条，是 AI"), text_msg("USER", "然后学员问了这句")]
    messages = build_messages(payload([text_msg("USER", "最新")], history))
    assert len(messages) == 2  # AI 开头的那条被丢弃，只剩 USER + 当前消息
    assert isinstance(messages[0], HumanMessage)
    assert messages[0].content == "然后学员问了这句"


def test_u_ct_03_no_user_message_at_all_keeps_history_as_is():
    """极端情况：历史里完全没有 USER 消息（理论上不会发生）。

    "从第一条 USER 消息开始"这条规则的前提是"找得到 USER 消息"；找不到时没有更合理的截断点，
    保留原样比整段丢弃更安全（函数要能优雅处理，不崩溃、不误删）。
    """
    history = [text_msg("AI", "第一句"), text_msg("AI", "第二句")]
    messages = build_messages(payload([text_msg("USER", "最新")], history))
    assert len(messages) == 3  # 两条历史 + 当前消息，都保留
    assert [m.content for m in messages] == ["第一句", "第二句", "最新"]


def test_u_ct_04_multiple_current_messages_are_merged():
    """U-CT-04：本轮 3 条消息 → 合并为编号列表文本。"""
    messages = build_messages(payload([text_msg("USER", "第一句"), text_msg("USER", "第二句"), text_msg("USER", "第三句")], []))
    assert len(messages) == 1
    assert messages[0].content == (
        "当前用户连续发送了多条消息，请作为一个整体理解：\n1.第一句\n2.第二句\n3.第三句"
    )


def test_single_current_message_is_used_as_is():
    """本轮只有 1 条消息时不做合并包装，直接用原文。"""
    messages = build_messages(payload([text_msg("USER", "就这一句")], []))
    assert messages[0].content == "就这一句"


def test_u_ct_05_object_message_is_described_as_json():
    """U-CT-05：object 消息 → "用户选择了对象：" + json(content)。"""
    messages = build_messages(payload([obj_msg("USER", object_type="cohort", object_id="COHORT_0003", label="通用编程入门班 · 学习中")], []))
    assert messages[0].content == (
        '用户选择了对象：{"object_type": "cohort", "object_id": "COHORT_0003", "label": "通用编程入门班 · 学习中"}'
    )


def test_history_ai_and_human_roles_map_to_ai_message():
    """AI / HUMAN 历史消息都映射到 AIMessage（人工客服的话在模型看来也是"客服这边说过的话"）。"""
    history = [text_msg("USER", "我要转人工"), text_msg("AI", "正在为您转接"), text_msg("HUMAN", "您好，我是客服")]
    messages = build_messages(payload([text_msg("USER", "还在吗")], history))
    assert [type(m).__name__ for m in messages] == ["HumanMessage", "AIMessage", "AIMessage", "HumanMessage"]


def test_ai_history_only_keeps_text_not_structured_fields():
    """AI 历史消息只取 content.text，不回放 page_action/choices 等结构化字段。"""
    history = [
        text_msg("USER", "我想退课"),
        {
            "role": "AI",
            "type": "text",
            "content": {
                "reply_type": "ANSWER",
                "text": "可以申请退费",
                "page_action": {"label": "申请退费", "href": "/me/orders/ORDER_0002/refund"},
            },
        },
    ]
    messages = build_messages(payload([text_msg("USER", "好的")], history))
    assert messages[1].content == "可以申请退费"
    assert "page_action" not in messages[1].content and "href" not in messages[1].content


def test_empty_history_only_current_message():
    """没有历史时，只有当前这一条消息。"""
    messages = build_messages(payload([text_msg("USER", "你好")], []))
    assert len(messages) == 1 and isinstance(messages[0], HumanMessage)
