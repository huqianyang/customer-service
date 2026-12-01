"""配置：集中读取环境变量和 ai-service/.env 文件。

在整体架构里的位置：
    所有模块都通过 ``get_settings()`` 拿配置，不直接读环境变量。数据库、内部令牌、
    JWT、调用 edu-service 的参数、大模型参数、上下文预算都在这里。

对应 SPEC：SPEC-01 §6.3（ai-service 配置项）。

读取规则（pydantic-settings 提供）：
    优先级从高到低：真实环境变量 > ai-service/.env 文件 > 下面写的默认值。
    环境变量名不区分大小写，字段 ``llm_api_key`` 对应环境变量 ``LLM_API_KEY``。

⚠ ``llm_api_key`` 是敏感信息：由用户自己填进 ai-service/.env，代码里不打印、不记录它的值。
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# .env 放在 ai-service/ 目录（本文件在 ai-service/atguigu/common/，往上数两级）
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    """ai-service 的全部配置项。除 ``llm_api_key`` 外都有能直接跑的默认值。"""

    # ── 数据库 ──
    ai_database_url: str = Field(
        "postgresql+psycopg://customer_service:customer_service@127.0.0.1:5432/ai_customer_service",
        description="ai-service 库（PostgreSQL，含 pgvector）连接串",
    )
    db_echo: bool = Field(False, description="打印 SQL 日志，仅调试用")

    # ── 认证 ──
    # 必须和 edu-service、customer-service 一致，否则验签会失败
    jwt_secret: str = Field("edu-secret", description="JWT 签名密钥（三个后端必须一致）")
    jwt_algorithm: str = Field("HS256", description="JWT 签名算法")
    # 只允许 customer-service 用这个令牌调内部接口；必须和 customer-service 的配置一致（SPEC-01 §8：
    # 两端的请求头名字统一为 X-Internal-Service-Token，不要再出现老师代码里下划线/连字符不一致的问题）
    internal_service_token: str = Field("customer-internal-token", description="服务间内部令牌")

    # ── 监听地址与跨域 ──
    api_host: str = Field("127.0.0.1", description="监听地址")
    api_port: int = Field(8002, description="监听端口")
    # 管理端（admin-frontend）调用观测、知识库接口
    cors_origins: list[str] = Field(
        ["http://localhost:5174"], description="允许跨域访问的前端地址（管理端 5174）"
    )

    # ── edu-service 客户端 ──
    edu_base_url: str = Field("http://127.0.0.1:8001/api/v1", description="edu-service 接口地址")
    edu_timeout_seconds: float = Field(8.0, description="调用 edu-service 的超时秒数")

    # ── 大模型 ──
    llm_provider: Literal["deepseek", "qwen"] = Field("deepseek", description="大模型提供商")
    llm_model: str = Field("deepseek-flash", description="大模型名称")
    llm_api_key: str = Field("", description="大模型 API Key（敏感，不打印）")
    llm_base_url: str = Field("https://api.deepseek.com", description="大模型接口基础地址")
    llm_thinking_mode: Literal["disabled", "enabled"] = Field("disabled", description="是否开启深度思考")
    llm_timeout_seconds: float = Field(30.0, description="调用大模型的超时秒数")

    # ── 上下文预算（SPEC-05 §2） ──
    history_message_limit: int = Field(30, description="注入上下文的最大历史消息条数")
    history_character_budget: int = Field(12000, description="注入上下文的最大历史字符预算")

    # ── Agent ──
    prompt_version: str = Field("edu-support-v1", description="当前系统提示词版本号")
    agent_max_attempts: int = Field(2, description="Agent 推理 + 护栏校验的最大尝试次数")

    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")


@lru_cache
def get_settings() -> Settings:
    """返回全局唯一的配置对象（只构造一次，反复调用不会重新读 .env）。"""
    return Settings()  # type: ignore[call-arg]
