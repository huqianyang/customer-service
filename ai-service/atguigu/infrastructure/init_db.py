"""建表：按 ORM 模型在数据库里创建表和索引（幂等）。

启动时（app/app.py 的 lifespan）调用一次；也可单独运行：
``uv run python -m atguigu.infrastructure.init_db``。
"""

from atguigu.app.models.models import Base
from atguigu.common.event_loop import run_async
from atguigu.infrastructure.db import async_engine


async def init_database() -> None:
    """创建当前服务 ORM 模型声明的全部表和索引（``create_all`` 不改已有表结构）。"""
    async with async_engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)


if __name__ == "__main__":
    run_async(init_database())
