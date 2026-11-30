"""配置：全部来自环境变量或 edu-service/.env（SPEC-01 §6.1）。"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    edu_database_url: str = (
        "postgresql+psycopg://customer_service:customer_service@127.0.0.1:5432/edu"
    )
    jwt_secret: str = "edu-secret"  # 三个服务必须一致
    jwt_algorithm: str = "HS256"
    seed_random: int = 20261128  # 造数随机种子
    cors_origins: list[str] = ["http://localhost:5173", "http://localhost:5174"]
    api_host: str = "127.0.0.1"
    api_port: int = 8001

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()
