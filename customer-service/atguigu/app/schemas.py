"""请求体与身份的 Pydantic 模型。

在整体架构里的位置：
    路由函数把它们声明为参数类型，FastAPI 就会自动把请求 JSON 解析并校验成对象；
    校验失败时返回 HTTP 422（customer-service 不使用 edu-service 那种统一返回体）。

对应 SPEC：SPEC-02 §2.1（聊天消息的字段约束）、§2.2（顾问回复）。
"""

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

# 对象消息允许引用的对象类型（SPEC-02 §2.1）
OBJECT_TYPES = ("cohort", "order", "course")
# 文本消息、顾问回复的最大长度（SPEC-02 §2.1、§2.2）
MAX_TEXT_LENGTH = 2000


class ChatMessageRequest(BaseModel):
    """学员发送消息的请求体：``POST /api/v1/chat/messages``。

    属性:
        message_id: 前端生成的 uuid；同一个 message_id 重复提交会被忽略（幂等）。
        type: ``text`` 普通文字；``object`` 点选卡片（候选班次、侧栏卡片等）产生的对象消息。
        content: type=text 时 ``{"text": "..."}``；
                 type=object 时 ``{"object_type": "cohort|order|course", "object_id": "...", "label": "..."}``。
    """

    message_id: str = Field(min_length=1, max_length=80)
    type: Literal["text", "object"]
    content: dict[str, Any]

    @model_validator(mode="after")
    def check_content(self):
        """按 type 校验 content 的内容（SPEC-02 §2.1 字段约束表）。"""
        if self.type == "text":
            text = self.content.get("text")
            if not isinstance(text, str) or not text.strip():
                raise ValueError("文本消息必须提供非空的 content.text")
            if len(text) > MAX_TEXT_LENGTH:
                raise ValueError(f"content.text 最长 {MAX_TEXT_LENGTH} 字")
        else:
            if self.content.get("object_type") not in OBJECT_TYPES:
                raise ValueError(f"content.object_type 必须是 {'/'.join(OBJECT_TYPES)} 之一")
            object_id = self.content.get("object_id")
            if not isinstance(object_id, str) or not object_id:
                raise ValueError("对象消息必须提供 content.object_id")
        return self


class CurrentUser(BaseModel):
    """当前登录用户：解析 JWT 得到的"我是谁"。

    属性:
        user_id: 账号，如 ``user_001``。
        role: ``user`` 学员 / ``staff`` 客服 / ``admin`` 管理员。
    """

    user_id: str
    role: Literal["user", "staff", "admin"]


class ReplyRequest(BaseModel):
    """顾问回复的请求体：``POST /api/v1/handoffs/{id}/messages``，文字 1~2000 字。"""

    text: str = Field(min_length=1, max_length=MAX_TEXT_LENGTH)
