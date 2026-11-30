"""数据库连接：SQLAlchemy 引擎、会话工厂、建表入口。

在整体架构里的位置：
    models.py 的所有表都继承这里的 ``Base``；routers 通过 ``get_db`` 依赖拿到会话；
    main.py 的 lifespan 在启动时调用 ``init_db`` 建表。

对应 SPEC：SPEC-01 §3（edu-service 用同步 Session，customer / ai 两个服务用 AsyncSession）、
          SPEC-03 开头约定（建表由 create_all 完成）。

为什么 edu-service 用同步而不是异步：业务接口都是"查库 → 返回"，逻辑简单、并发量小；
同步写法更直观、更好调试。FastAPI 会把同步的 ``def`` 路由放到线程池里执行，不会卡住事件循环。
"""

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from edu_service.common.config import get_settings


class Base(DeclarativeBase):
    """所有 ORM 模型的基类。

    继承它的类会被登记到 ``Base.metadata`` 里，``create_all`` 据此知道要建哪些表。
    """


# 引擎 = 到数据库的连接池。create_engine 只是创建对象，不会立刻连库，
# 第一次真正执行查询时才建立连接，所以这里数据库没启动也不会在 import 时报错。
# pool_pre_ping=True：每次从连接池取连接前先发一个轻量探测，
#   数据库重启或连接被防火墙掐断后，能自动换一条好连接，避免请求报"连接已断开"。
engine = create_engine(get_settings().edu_database_url, pool_pre_ping=True)

# 会话工厂：每次调用 SessionLocal() 得到一个新的会话（一次"工作单元"）。
# expire_on_commit=False：提交事务后对象的属性不会被标记为过期，
#   这样提交之后还能直接读 order.id 之类的字段而不用再查一次库（返回响应时很常用）。
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def init_db(bind=None) -> None:
    """建表（幂等）：库里已存在的表不会被改动，只补建缺失的表。

    启动时由 main.py 的 lifespan 调用。注意 create_all **不会修改已有表的结构**，
    改了模型字段后，演示环境直接删库重建即可（M1.5 会提供 ``seed --reset``）。

    参数:
        bind: 要建表的引擎或连接；不传就用本模块的全局 ``engine``。
              测试里传入测试库的引擎，避免动到真实的 edu 库。
    """
    # 在函数内部才 import models：models.py 要 import 本文件的 Base，
    # 放在顶部会造成循环导入。import 的副作用是让所有模型类登记到 Base.metadata，
    # 不 import 的话 create_all 会以为没有任何表。
    from edu_service import models  # noqa: F401

    Base.metadata.create_all(bind or engine)


def get_db():
    """FastAPI 依赖：为每个请求提供一个数据库会话，请求结束后自动关闭。

    用法（在路由函数参数里声明）::

        def my_route(db: Annotated[Session, Depends(get_db)]): ...

    这是"生成器依赖"：yield 之前是请求开始时的准备，yield 的值注入给路由函数，
    yield 之后的 finally 在响应发出后执行，保证无论成功还是抛异常，会话都会被关闭、
    连接归还连接池。测试里用 ``app.dependency_overrides[get_db]`` 替换成测试库的会话。
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
