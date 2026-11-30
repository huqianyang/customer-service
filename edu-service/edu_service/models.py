"""ORM 模型（SPEC-03 §1.2）。

M1.2 先只放认证需要的 users；其余表在 M1.3 补齐。
"""

from datetime import UTC, datetime

from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from edu_service.database import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # user_001 / agent_001 / admin_001
    name: Mapped[str] = mapped_column(String(80))
    learner_identity: Mapped[str | None] = mapped_column(String(40))
    learning_goal: Mapped[str | None] = mapped_column(String(40))
    grade: Mapped[str | None] = mapped_column(String(40))
    education_level: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
