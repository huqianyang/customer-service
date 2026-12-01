"""Agent 运行时上下文与状态；聊天消息 → LangChain 消息对象的转换。

在整体架构里的位置：
    ``AgentRuntimeContext`` 是"本次调用的静态只读信息"（学员令牌、trace_id），
    通过 ``ToolRuntime[AgentRuntimeContext]`` 注入到每个工具函数里；
    ``AgentRuntimeState`` 是"会在对话过程中变化的状态"，目前只多了 ``active_skill_code``
    （``load_skill`` 工具通过 ``Command(update=...)`` 写入它，见 definitions.py）；
    ``build_messages`` 把 customer-service 传来的 payload（SPEC-02 §3.1）转成
    ``[HumanMessage, AIMessage, ...]`` 交给 ``agent.ainvoke``。

对应 SPEC：SPEC-05 §2（上下文构建规则）。
"""

import json
from dataclasses import dataclass
from typing import Any, NotRequired

from langchain.agents import AgentState
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

from atguigu.app.schemas import AgentRunRequest
from atguigu.common.settings import get_settings


@dataclass(slots=True, frozen=True)
class AgentRuntimeContext:
    """一次 Run 的只读上下文，贯穿整个工具调用链路。

    属性:
        access_token: 学员自己的 JWT，工具用它以学员身份调 edu-service。
        trace_id: 本次 Run 对应的 AgentTrace 编号，工具执行审计要写进哪条 trace。
    """

    access_token: str
    trace_id: str


class AgentRuntimeState(AgentState):
    """在一次 Run 内随对话推进而变化的状态。``NotRequired``：没加载过 Skill 时这个键不存在。"""

    active_skill_code: NotRequired[str]


def _format_message(message: dict[str, Any]) -> str:
    """把一条聊天消息（SPEC-02 §2.1 的 ``{type, content}``）转成给模型看的纯文本。

    文本消息直接取 ``content.text``；对象消息（学员点了候选卡片）没有自然语言文字，
    转成 ``"用户选择了对象：" + JSON``，模型据此知道学员选的是哪个资源（SPEC-05 §2）。
    """
    if message["type"] == "text":
        return str(message["content"].get("text", ""))
    return "用户选择了对象：" + json.dumps(message["content"], ensure_ascii=False)


def _build_history_messages(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按条数和字符预算截取历史（SPEC-05 §2）。

    规则：
      1. 先取最后 ``HISTORY_MESSAGE_LIMIT`` 条；
      2. 再从新到旧累加字符数，超过 ``HISTORY_CHARACTER_BUDGET`` 就不再往前取
         （所以结果仍是"最近的一段"，只是可能比条数上限更短）；
      3. 结果的第一条如果不是 USER（说明被截断在了 AI 消息中间），就丢弃到第一条 USER 消息为止，
         避免给模型一段"以 AI 开头、没头没尾"的对话。
      4. AI / HUMAN 历史消息（customer-service 那边存的是业务码里的 AI/HUMAN，这里统一映射到
         LangChain 的 AIMessage）只取 ``content.text``——不回放 page_action/choices 这些结构化字段，
         那些是给前端渲染按钮用的，不是说给模型听的话。
    """
    settings = get_settings()
    candidates = history[-settings.history_message_limit :]

    kept: list[dict[str, Any]] = []
    budget = settings.history_character_budget
    for message in reversed(candidates):
        length = len(_format_message(message))
        if length > budget:
            break
        budget -= length
        kept.append(message)
    kept.reverse()

    first_user_index = next((i for i, m in enumerate(kept) if m["role"] == "USER"), None)
    return kept if first_user_index is None else kept[first_user_index:]


def _build_current_message(messages: list[dict[str, Any]]) -> str:
    """把本轮（可能多条）学员消息合并成一条文本（SPEC-05 §2）。

    只有 1 条时直接用；多条时拼成编号列表，提示模型"作为一个整体理解"——
    学员连发好几句话往往是同一个意思分开打字，不是三个独立问题。
    """
    texts = [_format_message(m) for m in messages]
    if len(texts) == 1:
        return texts[0]
    items = "\n".join(f"{i}.{text}" for i, text in enumerate(texts, start=1))
    return f"当前用户连续发送了多条消息，请作为一个整体理解：\n{items}"


def build_messages(payload: AgentRunRequest) -> list[BaseMessage]:
    """把 ``AgentRunRequest`` 转成 ``agent.ainvoke`` 需要的消息列表。

    角色映射：USER → HumanMessage；AI / HUMAN → AIMessage（人工客服的话在模型看来
    也是"客服这边说过的话"，属于对话历史的一部分，用 AIMessage 承载）。
    """
    history_messages = _build_history_messages(payload.history)
    messages: list[BaseMessage] = [
        HumanMessage(content=_format_message(m))
        if m["role"] == "USER"
        else AIMessage(content=_format_message(m))
        for m in history_messages
    ]
    messages.append(HumanMessage(content=_build_current_message(payload.messages)))
    return messages
