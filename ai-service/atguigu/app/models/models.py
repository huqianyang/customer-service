"""ORM 模型：ai_customer_service 库的全部表。

在整体架构里的位置：
    ai-service **不存业务数据**（课程、订单都在 edu-service），只存两类东西：
    一次 Run 的执行审计（agent_traces、agent_tool_calls）和知识库内容（knowledge_chunks）。
    这是"三个后端各用自己的库，不跨库查询"的体现（SPEC-01 §1 服务边界原则）。

对应 SPEC：SPEC-03 §3（ai_customer_service 库）。

建模约定：只声明外键，不声明 relationship()，原因同 customer-service——
异步下显式查询更直观，也避免 relationship 懒加载触发隐式查询。
"""

from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSON
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from atguigu.app.models.enums import AgentTraceStatus
from atguigu.common.utils import get_uid, get_utcnow


class Base(DeclarativeBase):
    """所有 ORM 模型的基类；继承它的类会登记到 ``Base.metadata``，``create_all`` 据此建表。"""


class AgentTrace(Base):
    """一次 Run（一轮 AI 处理）的执行轨迹和最终结果，供"运行观测""Run 审计"两个管理页使用。"""

    __tablename__ = "agent_traces"

    id: Mapped[str] = mapped_column(String(80), primary_key=True, default=lambda: get_uid("trace"))
    conversation_id: Mapped[str] = mapped_column(String(80), index=True)  # 属于哪个会话（customer-service 的 id）
    status: Mapped[str] = mapped_column(String(30), default=AgentTraceStatus.RUNNING, index=True)
    model_name: Mapped[str] = mapped_column(String(120))  # 用的哪个大模型
    prompt_version: Mapped[str] = mapped_column(String(80))  # 系统提示词版本，便于事后追溯"当时的提示词是哪版"
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)  # 最终的 AgentOutput（dict）
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 本项目新增（SPEC-03 §3）：每次护栏失败都追加一条 {"attempt": 1, "error": "…"}，Run 详情页展示，
    # 排查"AI 为什么这么答 / 为什么失败"时能看到完整的重试过程，不只是最后一次的结果
    validation_errors: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=get_utcnow)


class AgentToolCall(Base):
    """一次工具调用的参数、结果、是否成功、耗时——护栏校验的"证据"就来自这张表。"""

    __tablename__ = "agent_tool_calls"

    id: Mapped[str] = mapped_column(String(80), primary_key=True, default=lambda: get_uid("tool"))
    trace_id: Mapped[str] = mapped_column(ForeignKey("agent_traces.id"), index=True)
    tool_call_id: Mapped[str] = mapped_column(String(120))  # 大模型那一侧生成的调用 ID
    tool_name: Mapped[str] = mapped_column(String(80), index=True)
    arguments: Mapped[dict[str, Any]] = mapped_column(JSON)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)  # 统一返回体（含 success/code/data）
    success: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=get_utcnow)


class KnowledgeChunk(Base):
    """管理员上传的 PDF 规则文档解析出的内容，``search_knowledge`` 工具据此回答规则类问题。"""

    __tablename__ = "knowledge_chunks"

    id: Mapped[str] = mapped_column(String(80), primary_key=True, default=lambda: get_uid("kb"))
    file_name: Mapped[str] = mapped_column(String(200), index=True)
    content: Mapped[str] = mapped_column(Text)
    # P1：向量检索列，本期只建列、不写入、不查询（SPEC-03 §3："本期不写"）。
    # 1024 维是预留给常见中文 embedding 模型（如 bge-large-zh）的输出维度。
    embedding: Mapped[list[float] | None] = mapped_column(Vector(1024), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=get_utcnow)
