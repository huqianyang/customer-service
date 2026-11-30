"""状态与角色的枚举（SPEC-04 §1–§3）。

继承 ``StrEnum``：枚举成员本身就是字符串，可以直接和数据库里存的字符串比较、直接写入数据库列，
不需要 ``.value``。例如 ``ConversationMode.AI == "AI"`` 为真。
"""

from enum import StrEnum


class ConversationMode(StrEnum):
    """会话模式（SPEC-04 §1）。

    AI       AI 在回复学员（默认）；
    QUEUED   AI 请求转人工，等待客服接入（排队中）；
    HUMAN    客服已接入，人工在回复；
    CLOSED   会话已结束（AI 模式空闲超时后关闭）。
    """

    AI = "AI"
    QUEUED = "QUEUED"
    HUMAN = "HUMAN"
    CLOSED = "CLOSED"


class MessageRole(StrEnum):
    """消息角色：USER 学员发的，AI 是智能客服回复，HUMAN 是人工客服回复。"""

    USER = "USER"
    AI = "AI"
    HUMAN = "HUMAN"


class TurnStatus(StrEnum):
    """轮次状态（SPEC-04 §2）。

    COLLECTING  正在收集学员消息（合并窗口内）；
    RUNNING     已被 AI Worker 领取，正在调用 ai-service；
    COMPLETED   AI 成功回复；
    FAILED      重试用尽仍失败，已告知学员；
    SUPERSEDED  运行期间学员又发了新消息，本轮结果作废。
    """

    COLLECTING = "COLLECTING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    SUPERSEDED = "SUPERSEDED"


class HandoffStatus(StrEnum):
    """转人工工单状态（SPEC-04 §3）：WAITING 排队中，ACTIVE 客服已接入，RESOLVED 已结束。"""

    WAITING = "WAITING"
    ACTIVE = "ACTIVE"
    RESOLVED = "RESOLVED"
