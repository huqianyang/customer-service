"""建表：按 ORM 模型在数据库里创建表和索引（幂等）。

在整体架构里的位置：
    服务启动时（app/app.py 的 lifespan）调用一次；也可以单独运行：
    ``uv run python -m atguigu.infrastructure.init_db``（SPEC-01 §7.2）。

``create_all`` 只创建缺失的表，**不会修改已有表的结构**。改了模型字段后，开发环境直接删库重建即可。
"""

from atguigu.app.models.models import Base
from atguigu.common.event_loop import run_async
from atguigu.infrastructure.db import async_engine


async def init_database() -> None:
    """创建当前服务 ORM 模型声明的全部表和索引。

    ``Base.metadata`` 会自动收集所有继承 Base 的模型类（import models 的那一刻它们就登记进去了），
    ``create_all`` 遍历它建表。它是同步函数，所以用 ``run_sync`` 放到异步连接里执行。
    """
    async with async_engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)


if __name__ == "__main__":
    run_async(init_database())
