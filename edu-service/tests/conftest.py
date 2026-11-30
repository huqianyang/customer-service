"""测试公共夹具（pytest fixture）。

在整体架构里的位置：
    pytest 会自动加载本文件，这里定义的夹具所有测试文件都能直接在参数里使用。
    对应 SPEC-06 §1：接口测试用**真实 PostgreSQL** 的测试库 ``edu_test``，
    每个测试会话开始前 drop + create，保证从干净状态开始；不碰开发用的 ``edu`` 库。

运行前提：本地 PostgreSQL 已启动（``docker compose up -d``）。
M1.11 会在这里补全完整的种子数据；目前只放认证需要的 4 个基础用户。

夹具之间的关系：
    test_engine（整个测试会话一次）──┬─> db（每个测试一个、测完回滚）
                                    └─> app ──> client
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from edu_service.common.config import get_settings
from edu_service.database import get_db, init_db
from edu_service.main import create_app
from edu_service.models import User

# 测试库名（SPEC-06 §1）。和开发库 edu 分开，测试怎么删建都不影响开发数据。
TEST_DB_NAME = "edu_test"


def _recreate_test_database() -> None:
    """删除并重建 edu_test 库。

    DROP / CREATE DATABASE 不能在事务里执行，所以连接要用 AUTOCOMMIT；
    也不能连着要删的库本身去删它，所以先连到系统库 ``postgres`` 上操作。
    ``WITH (FORCE)`` 会踢掉还连着该库的其他连接（上次测试异常退出时可能残留），
    否则 DROP 会因"库正在被使用"而失败。
    """
    base_url = make_url(get_settings().edu_database_url)
    admin = create_engine(base_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB_NAME} WITH (FORCE)"))
        conn.execute(text(f"CREATE DATABASE {TEST_DB_NAME}"))
    admin.dispose()


@pytest.fixture(scope="session")
def test_engine():
    """测试库的数据库引擎。scope="session"：整个 pytest 运行期间只建一次库、建一次表。

    建好 21 张表后，插入 4 个基础用户（学员 2 个、客服 1 个、管理员 1 个），
    供认证、权限类测试使用。这些数据会一直保留到测试结束；
    需要改数据的测试请用下面的 ``db`` 夹具（测完会回滚）。
    """
    _recreate_test_database()
    url = make_url(get_settings().edu_database_url).set(database=TEST_DB_NAME)
    engine = create_engine(url, pool_pre_ping=True)
    init_db(engine)  # 建全部表（和生产启动时用的是同一个函数）
    with sessionmaker(bind=engine)() as db:
        db.add_all(
            [
                User(id="user_001", name="李明", learner_identity="职场人"),
                User(id="user_002", name="王芳", learner_identity="在校生"),
                User(id="agent_001", name="客服小张"),
                User(id="admin_001", name="管理员"),
            ]
        )
        db.commit()
    yield engine  # yield 之前是准备，之后是收尾
    engine.dispose()  # 关闭连接池


@pytest.fixture()
def db(test_engine):
    """每个测试独享的数据库会话，测试结束后**整体回滚**，不留下任何数据。

    原理：先在一条连接上开启外层事务，再让 Session 加入这个事务（join_transaction_mode=
    "create_savepoint"，即 Session 自己的 commit/rollback 只作用于保存点）。
    测试结束时回滚外层事务，这个测试写过的所有数据就都消失了，下一个测试看到的仍是干净的基础数据。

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
    return app


@pytest.fixture()
def client(app) -> TestClient:
    """HTTP 测试客户端：不起真实服务器，直接在进程内调用 app。

    raise_server_exceptions=False：路由里抛出未处理异常时，不让测试直接崩溃，
    而是像真实服务一样走 main.py 里的异常处理器、返回响应，这样才能测 INTERNAL_ERROR。
    注意：不使用 ``with TestClient(...)``，所以不会触发 lifespan（不会对真实 edu 库建表）。
    """
    return TestClient(app, raise_server_exceptions=False)
