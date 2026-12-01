"""请求体与身份的 Pydantic 模型。"""

from typing import Any, Literal

from pydantic import BaseModel


class CurrentUser(BaseModel):
    """当前登录用户：解析 JWT 得到的"我是谁"。

    比 customer-service 的同名类多一个 ``access_token``：工具（EduClient）要带着学员自己的
    令牌去调 edu-service，这里顺手把解析出来的原始令牌也存一份，调用方不用再从请求头里取一次。
    """

    user_id: str
    role: Literal["user", "staff", "admin"]
    access_token: str


class AgentRunRequest(BaseModel):
    """执行一轮 AI 回复的请求体：``POST /internal/v1/agent/runs``（SPEC-02 §3.1）。

    属性:
        conversation_id: 所属会话编号（customer-service 的 conversations.id）。
        messages: 本轮合并的学员消息（``[{"role","type","content"}]``）。
        history: 本轮之前最多 30 条历史消息，格式同上。
    """

    conversation_id: str
    messages: list[dict[str, Any]]
    history: list[dict[str, Any]]
