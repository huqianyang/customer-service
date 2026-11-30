"""数据库连接：SQLAlchemy 2.0 异步引擎、会话工厂、FastAPI 依赖。

在整体架构里的位置：
    ORM 模型（app/models）、各个 Service、两个 Worker 都通过这里拿数据库会话。
    对应 SPEC：SPEC-01 §3（customer-service 用 AsyncSession，edu-service 用同步 Session）。

四个层次（由大到小）：
    引擎 Engine      数据库连接池 + 方言，全局唯一，进程内只创建一次；
    会话工厂          生产会话的"工厂函数"，统一配置会话行为；
    会话 Session      一次数据库交互的工作单元（事务、连接、对象缓存都挂在它身上）；
    依赖 get_async_session   FastAPI 用的生成器，负责每个请求开会话、结束时关会话。

为什么 customer-service 用异步：它要同时处理 HTTP 请求、WebSocket 长连接、两个后台 Worker，
这些都在同一个事件循环里并发运行，数据库访问不能阻塞循环（SPEC-01 §4.3）。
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

# 创建异步引擎。create_async_engine 不会立刻连库，第一次执行查询时才建立连接，
# 所以数据库没启动时 import 本模块不会报错。
#   url：必须带异步可用的驱动前缀（postgresql+psycopg）；
#   echo：把 SQL 打到日志，默认关闭，调试时用 DB_ECHO=true 打开；
#   pool_pre_ping：每次从连接池取连接前先探测一下，连接被数据库重启或防火墙掐断后能自动换一条好的。
async_engine: AsyncEngine = create_async_engine(
    get_settings().database_url,
    echo=get_settings().db_echo,
    pool_pre_ping=True,
)

# 异步会话工厂：调用 ``async_session_factory()`` 得到一个 AsyncSession。
# expire_on_commit=False 是异步场景的关键配置：
#   默认 True 时，commit 后会话会把所有已加载对象的属性标记为"过期"，下次读属性要重新发 SQL；
#   异步下这种"隐式查询"发生在 await 之外，会抛 MissingGreenlet 错误。
#   设为 False 后 commit 之后对象的数据仍然可读，不触发隐式刷新。
async_session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
    async_engine, expire_on_commit=False
)


async def get_async_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI 依赖：为每个请求提供一个数据库会话，请求结束后自动关闭。

    ``async with`` 保证无论请求成功还是抛异常，会话最后都会关闭、连接归还连接池。
    出现异常时先回滚未提交的修改再把异常继续往外抛，交给 FastAPI 去转成 HTTP 响应
    （比如 409 冲突）；这里只负责"收拾现场"，不吞异常。
    """
    async with async_session_factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
