"""同步 SQLAlchemy 引擎与会话（SPEC-01 §3：edu-service 用同步 Session）。"""

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from edu_service.common.config import get_settings


class Base(DeclarativeBase):
    pass


# create_engine 不会立刻连库，第一次查询时才连接
engine = create_engine(get_settings().edu_database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
