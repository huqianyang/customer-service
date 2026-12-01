"""数据库连接：SQLAlchemy 2.0 异步引擎、会话工厂、FastAPI 依赖。

与 customer-service/atguigu/infrastructure/db.py 结构一致（同样的四层：引擎 → 会话工厂 →
会话 → FastAPI 依赖），这里的库是 ``ai_customer_service``。
"""

import logging
from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from atguigu.common.settings import get_settings

logger = logging.getLogger(__name__)

async_engine: AsyncEngine = create_async_engine(
    get_settings().ai_database_url,
    echo=get_settings().db_echo,
    pool_pre_ping=True,
)

# expire_on_commit=False：异步场景下避免 commit 后隐式重新查询触发 MissingGreenlet
async_session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
    async_engine, expire_on_commit=False
)


async def get_async_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI 依赖：为每个请求提供一个数据库会话，请求结束后自动关闭。"""
    async with async_session_factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
