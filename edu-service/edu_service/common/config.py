"""配置：集中读取环境变量和 .env 文件。

在整体架构里的位置：
    所有模块都通过 ``get_settings()`` 拿配置，不直接读环境变量。
    database.py（连库）、common/auth.py（JWT 密钥）、main.py（CORS）、server.py（监听地址）都依赖它。

对应 SPEC：SPEC-01 §6.1（edu-service 配置项）。

读取规则（pydantic-settings 提供）：
    优先级从高到低：真实环境变量 > edu-service/.env 文件 > 下面写的默认值。
    环境变量名不区分大小写，字段 ``edu_database_url`` 对应环境变量 ``EDU_DATABASE_URL``。
    本地开发不建 .env 也能直接跑（默认值指向 docker compose 起的本地库）；
    服务器上由用户自己创建 .env，覆盖密钥等敏感项。
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """edu-service 的全部配置项。每个字段都有默认值，所以没有 .env 也能启动。"""

    # 业务库连接串。格式：postgresql+驱动://用户:密码@主机:端口/库名
    # "+psycopg" 指定使用 psycopg 3 驱动（SPEC-01 §3）。
    # 默认值对应 compose.yml 里 postgres 容器映射到宿主机 5432 的 edu 库。
    # 容器化部署时（M1.12）由环境变量覆盖，把主机改成容器名 postgres。
    edu_database_url: str = (
        "postgresql+psycopg://customer_service:customer_service@127.0.0.1:5432/edu"
    )

    # JWT 签名密钥。⚠ 三个后端（edu / customer / ai）必须配成同一个值，
    # 否则 edu-service 签发的 token 到别的服务会验签失败（SPEC-01 §5.1）。
    # 默认值 "edu-secret" 只适合本地演示（只有 10 字节，PyJWT 会警告，建议 ≥32 字节），
    # 部署到服务器时务必在 .env 里换成长随机串。
    jwt_secret: str = "edu-secret"

    # JWT 签名算法。HS256 = 对称密钥的 HMAC-SHA256，三个服务共用同一个密钥即可互相验签。
    jwt_algorithm: str = "HS256"

    # 造种子数据时的随机数种子（M1.4 / M1.5 使用）。
    # 固定种子让每次重建出来的数据完全一样（班次日期、出勤记录等），测试才能写死期望值。
    seed_random: int = 20261128

    # 允许跨域访问的前端地址（CORS）。默认放行学员端 5173 和管理端 5174 的本地开发地址。
    # 在 .env 里写成 JSON 数组：CORS_ORIGINS=["http://localhost:5173"]
    cors_origins: list[str] = ["http://localhost:5173", "http://localhost:5174"]

    # uvicorn 监听地址与端口（server.py 使用）。
    # 本地默认只监听 127.0.0.1（仅本机可访问，更安全）；
    # 容器里要改成 0.0.0.0，否则宿主机访问不到容器内的服务（M1.12 会用到）。
    # 端口 8001 是 SPEC 规定的 edu-service 端口（customer-service 用 8000，ai-service 用 8002）。
    api_host: str = "127.0.0.1"
    api_port: int = 8001

    # env_file：从当前工作目录的 .env 读取；
    # extra="ignore"：.env 里出现本类没声明的变量时忽略，不报错（以后加配置项更平滑）。
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    """返回全局唯一的配置对象。

    ``lru_cache`` 让它只构造一次：每次调用返回同一个实例，不会反复读取 .env 文件。
    测试里如需改配置，要先 ``get_settings.cache_clear()``。
    """
    return Settings()
