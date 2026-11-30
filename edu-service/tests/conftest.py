"""测试公共夹具（pytest fixture）。

在整体架构里的位置：
    pytest 会自动加载本文件，这里定义的夹具所有测试文件都能直接在参数里使用。
    对应 SPEC-06 §1：接口测试用**真实 PostgreSQL** 的测试库 ``edu_test``，
    每个测试会话开始前 drop + create，保证从干净状态开始；不碰开发用的 ``edu`` 库。

运行前提：本地 PostgreSQL 已启动（``docker compose up -d``）。

测试库里有什么：整个测试会话开始时导入一次**完整的演示种子数据**（和开发环境启动时导入的一样），
日期基准固定为 ``SEED_TODAY``，所以"已上 8/20""可退 1368.00"这类数字永远不变。
多数测试只读这份数据；要写数据的测试用 ``db`` 夹具（测完整体回滚）。

夹具之间的关系：
    test_engine（整个测试会话一次，含完整种子）──┬─> db（每个测试一个、测完回滚）
                                                └─> app ──> client
    scratch_engine（每个用到它的测试一个全新空库，测完删除）：用于必须"从零开始导入"的测试
"""

from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from edu_service.common.clock import get_now
from edu_service.common.config import get_settings
from edu_service.database import get_db, init_db
from edu_service.main import create_app
from edu_service.seed import seed_demo_data
from edu_service.seed.learning import now_of

# 测试库名（SPEC-06 §1）。和开发库 edu 分开，测试怎么删建都不影响开发数据。
TEST_DB_NAME = "edu_test"
# 一次性空库的库名，给必须从零导入的测试用
SCRATCH_DB_NAME = "edu_scratch"

# 种子数据的日期基准（"今天"）。与 PRD 的文档日期一致；所有依赖日期的断言都以它为准。
SEED_TODAY = date(2026, 11, 28)


def _admin_engine():
    """连到系统库 postgres 的引擎，用来删建别的库。

    DROP / CREATE DATABASE 不能在事务里执行，所以连接要用 AUTOCOMMIT；
    也不能连着要删的库本身去删它，所以连的是 postgres 库。
    """
    base_url = make_url(get_settings().edu_database_url)
    return create_engine(base_url.set(database="postgres"), isolation_level="AUTOCOMMIT")


def _recreate_database(name: str) -> None:
    """删除并重建一个库。``WITH (FORCE)`` 会踢掉还连着它的连接
    （上次测试异常退出时可能残留），否则 DROP 会因"库正在被使用"而失败。"""
    admin = _admin_engine()
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
        conn.execute(text(f"CREATE DATABASE {name}"))
    admin.dispose()


def _engine_for(name: str):
    url = make_url(get_settings().edu_database_url).set(database=name)
    return create_engine(url, pool_pre_ping=True)


@pytest.fixture(scope="session")
def test_engine():
    """测试库的数据库引擎。scope="session"：整个 pytest 运行期间只建一次库、导入一次种子。

    建好 21 张表后，导入完整种子数据（课程目录、班次、4 个账号、全部业务场景）。
    之后所有测试共享这份只读数据。
    """
    _recreate_database(TEST_DB_NAME)
    engine = _engine_for(TEST_DB_NAME)
    init_db(engine)  # 建全部表（和生产启动时用的是同一个函数）
    with Session(engine) as db:
        seed_demo_data(db, today=SEED_TODAY)
    yield engine  # yield 之前是准备，之后是收尾
    engine.dispose()  # 关闭连接池


@pytest.fixture()
def scratch_engine():
    """一个全新的空库（只建好表、没有任何数据），测完删除。

    用于必须"从零开始导入种子"的测试：验证导入统计、可重复性、幂等保护、重置命令。
    这些测试不能用 test_engine，因为它里面已经有数据了。
    """
    _recreate_database(SCRATCH_DB_NAME)
    engine = _engine_for(SCRATCH_DB_NAME)
    init_db(engine)
    yield engine
    engine.dispose()
    admin = _admin_engine()
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {SCRATCH_DB_NAME} WITH (FORCE)"))
    admin.dispose()


@pytest.fixture()
def db(test_engine):
    """每个测试独享的数据库会话，测试结束后**整体回滚**，不留下任何数据。

    原理：先在一条连接上开启外层事务，再让 Session 加入这个事务（join_transaction_mode=
    "create_savepoint"，即 Session 自己的 commit/rollback 只作用于保存点）。
    测试结束时回滚外层事务，这个测试写过的所有数据就都消失了，下一个测试看到的仍是原始的种子数据。

    用法提示：要验证"这条 SQL 会违反约束"时，把它包在 ``with db.begin_nested():`` 里，
    抛出 IntegrityError 后只回滚到该保存点，外层事务仍可继续使用。
    """
    conn = test_engine.connect()
    trans = conn.begin()
    session = Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)
    yield session
    session.close()
    trans.rollback()
    conn.close()


@pytest.fixture()
def app(test_engine) -> FastAPI:
    """一个全新的 FastAPI 应用，数据库依赖已替换为测试库。

    ``app.dependency_overrides[get_db]``：FastAPI 提供的测试钩子，
    让所有声明了 ``Depends(get_db)`` 的路由改用我们给的函数，从而连到 edu_test 而不是 edu。
    每个测试得到独立的 app，测试里往上挂的临时路由不会影响其他测试。
    """
    app = create_app()
    session_factory = sessionmaker(bind=test_engine, expire_on_commit=False)

    def override_get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    # 把"现在"固定在种子日期当天中午，班次状态、已上课次数等才不会随真实时间漂移
    app.dependency_overrides[get_now] = lambda: now_of(SEED_TODAY)
    return app


@pytest.fixture()
def write_client(app, db) -> TestClient:
    """给"会修改数据"的接口测试用的客户端：接口与测试共用 ``db`` 夹具的同一个事务。

    普通的 ``client`` 每个请求自己开会话并真实提交，写进测试库就收不回了，会污染其他测试。
    这里把 ``get_db`` 换成"直接返回 db 夹具的会话"：接口里的 commit 只提交到保存点，
    测试结束时外层事务整体回滚，数据库恢复原样；测试代码也能用同一个会话直接查看写入结果。
    """
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture()
def client(app) -> TestClient:
    """HTTP 测试客户端：不起真实服务器，直接在进程内调用 app。

    raise_server_exceptions=False：路由里抛出未处理异常时，不让测试直接崩溃，
    而是像真实服务一样走 main.py 里的异常处理器、返回响应，这样才能测 INTERNAL_ERROR。
    注意：不使用 ``with TestClient(...)``，所以不会触发 lifespan（不会对真实 edu 库建表导数据）。
    """
    return TestClient(app, raise_server_exceptions=False)
