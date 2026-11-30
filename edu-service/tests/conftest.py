"""测试公共夹具：真实 PostgreSQL 的 edu_test 库，每个测试会话 drop + create（SPEC-06 §1）。

需要先 docker compose up -d 起本地 PostgreSQL。M1.11 会在这里补全种子数据。
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from edu_service.common.config import get_settings
from edu_service.database import Base, get_db
from edu_service.main import create_app
from edu_service.models import User

TEST_DB_NAME = "edu_test"


def _recreate_test_database() -> None:
    base_url = make_url(get_settings().edu_database_url)
    admin = create_engine(base_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB_NAME} WITH (FORCE)"))
        conn.execute(text(f"CREATE DATABASE {TEST_DB_NAME}"))
    admin.dispose()


@pytest.fixture(scope="session")
def test_engine():
    _recreate_test_database()
    url = make_url(get_settings().edu_database_url).set(database=TEST_DB_NAME)
    engine = create_engine(url, pool_pre_ping=True)
    Base.metadata.create_all(engine)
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
    yield engine
    engine.dispose()


@pytest.fixture()
def app(test_engine) -> FastAPI:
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
    return TestClient(app, raise_server_exceptions=False)
