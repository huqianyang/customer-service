"""结构化输出：大模型必须按这个 Schema 回复。

在整体架构里的位置：
    ``create_agent(..., response_format=AgentOutput, ...)``。LangChain 拿到这个
    Pydantic 模型后会转成 JSON Schema 发给模型，模型的最终回复必须符合它的字段约束，
    推理结束后可以直接从 ``state["structured_response"]`` 拿到一个 ``AgentOutput`` 实例。

对应 SPEC：SPEC-05 §6。``PageAction.action_code`` 的取值范围 = ``ActionCode``，
这意味着模型在生成这一步就被限定了，不可能自己编一个不存在的动作码。
"""

from pydantic import BaseModel, Field

from atguigu.agent.harness.rules.action import ActionCode
from atguigu.app.models.enums import ReplyType


class PageAction(BaseModel):
    """Agent 建议学员前往页面完成的操作。"""

    action_code: ActionCode = Field(description="服务端允许的页面动作编码")
    resource_id: str | None = Field(
        default=None,
        description="资源编号，须与本轮查询工具确认过的编号一致；列表页（无 resource_type 的动作）不提供",
    )


class AgentOutput(BaseModel):
    """大模型必须返回的结构化结果（SPEC-02 §3.1 响应体）。"""

    reply_type: ReplyType = Field(description="本轮回复类型")
    text: str = Field(description="直接展示给学员的完整回复")
    handoff_summary: str | None = Field(
        default=None, description="仅 REQUEST_HANDOFF 时提供，给学习顾问看的一句话摘要"
    )
    page_action: PageAction | None = Field(
        default=None, description="仅学员需要去页面办理或查看时提供；单纯查询信息时不提供"
    )
