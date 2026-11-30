"""配置：集中读取环境变量和 customer-service/.env 文件。

在整体架构里的位置：
    所有模块都通过 ``get_settings()`` 拿配置，不直接读环境变量。
    数据库、Redis、JWT、两个 Worker、调用 ai-service 的参数都在这里。

对应 SPEC：SPEC-01 §6.2（customer-service 配置项）、§8（与老师代码的差异）。

读取规则（pydantic-settings 提供）：
    优先级从高到低：真实环境变量 > customer-service/.env 文件 > 下面写的默认值。
    环境变量名不区分大小写，字段 ``database_url`` 对应环境变量 ``DATABASE_URL``。
    本地开发不建 .env 也能直接跑（默认值指向 docker compose 起的本地库和 Redis）；
    服务器上由用户自己创建 .env 或在编排里传环境变量，覆盖密钥等敏感项。
"""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# .env 放在 customer-service/ 目录（本文件在 customer-service/atguigu/common/，往上数两级）。
# 用相对本文件的路径而不是相对当前工作目录，从哪个目录启动都能找到。
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    """customer-service 的全部配置项。每个字段都有默认值，所以没有 .env 也能启动。"""

    # ── 数据库与 Redis ──
    # 对话库连接串。"+psycopg" 指定 psycopg 3 驱动（它同时支持同步和异步，SQLAlchemy 异步引擎也用它）。
    # 默认值对应 compose.yml 里 postgres 容器映射到宿主机 5432 的 customer_service 库。
    database_url: str = Field(
        "postgresql+psycopg://customer_service:customer_service@127.0.0.1:5432/customer_service",
        description="对话库（PostgreSQL）连接串",
    )
    # 是否把执行的 SQL 打印到日志。开发调试时临时打开；默认关闭（老师代码写死了开启，生产里会刷屏）。
    db_echo: bool = Field(False, description="打印 SQL 日志，仅调试用")
    # Redis 地址：实时推送用它做发布/订阅。老师代码把 IP 写死在 redis.py 里，这里改成配置（SPEC-01 §8）。
    redis_url: str = Field("redis://127.0.0.1:6379/0", description="Redis 连接串")

    # ── 认证 ──
    # JWT 密钥与算法：必须和 edu-service、ai-service 一致，否则 edu-service 签发的令牌在这里验签失败。
    jwt_secret: str = Field("edu-secret", description="JWT 签名密钥（三个后端必须一致）")
    jwt_algorithm: str = Field("HS256", description="JWT 签名算法")
    # 内部服务令牌：AI Worker 调 ai-service 时放在请求头 X-Internal-Service-Token 里，
    # 用来证明"我是 customer-service 而不是浏览器"。必须与 ai-service 的配置一致。
    internal_service_token: str = Field("customer-internal-token", description="服务间内部令牌")

    # ── 监听地址与跨域 ──
    # 默认只监听本机；容器里要改成 0.0.0.0（镜像里已设置）。
    # 端口 8000 是 SPEC 规定的 customer-service 端口；老师代码默认 8001，会和业务服务冲突（SPEC-01 §8）。
    api_host: str = Field("127.0.0.1", description="监听地址")
    api_port: int = Field(8000, description="监听端口")
    cors_origins: list[str] = Field(
        ["http://localhost:5173", "http://localhost:5174"],
        description="允许跨域访问的前端地址（学员端 5173、管理端 5174）",
    )

    # ── 会话与轮次 ──
    # AI 模式下，会话空闲超过这么多分钟，学员再发消息/拉历史就会开新会话（SPEC-04 C2）。
    # 排队（QUEUED）和人工（HUMAN）模式不超时。
    conversation_idle_timeout_minutes: int = Field(30, description="AI 模式会话空闲超时（分钟）")
    # 轮次的消息合并窗口：学员连发几条消息，只要在首条消息后这么多毫秒内，就合并成一轮交给 AI（SPEC-04 T1）。
    message_merge_delay_ms: int = Field(800, description="轮次消息合并窗口（毫秒）")

    # ── AI Worker ──
    # Worker 没领到轮次时，隔多久再去数据库看一次（毫秒）。
    ai_worker_poll_interval_ms: int = Field(100, description="AI Worker 轮询间隔（毫秒）")
    # ai-service 的地址。阶段 2 指向 mock AI（同样 8002 端口），阶段 3 换成真实 ai-service。
    ai_service_url: str = Field("http://127.0.0.1:8002", description="ai-service 地址")
    # 调用 ai-service 的超时（秒）；连接超时固定 5 秒（见 worker/ai.py）。大模型回复可能较慢，所以读超时给到 30 秒。
    ai_timeout_seconds: int = Field(30, description="调用 ai-service 的读取超时（秒）")
    # 一个轮次最多调用几次 ai-service（含第一次）；用完仍失败就标记 FAILED 并告诉学员（SPEC-04 T4/T5）。
    ai_worker_max_attempts: int = Field(3, description="单个轮次最多尝试次数")
    # 失败后重试前等待多少秒（SPEC-04 T4）。
    ai_worker_retry_delay_seconds: int = Field(2, description="失败重试前的等待（秒）")

    # ── Realtime Worker ──
    # 实时事件发布 Worker 的轮询间隔（毫秒）；SPEC-01 §4.2 规定 100ms。
    realtime_worker_poll_interval_ms: int = Field(100, description="Realtime Worker 轮询间隔（毫秒）")

    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")


@lru_cache
def get_settings() -> Settings:
    """返回全局唯一的配置对象。

    ``lru_cache`` 让它只构造一次：每次调用返回同一个实例，不会反复读取 .env 文件。
    """
    return Settings()  # type: ignore[call-arg]
