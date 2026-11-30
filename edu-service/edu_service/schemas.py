"""请求体 Pydantic 模型。"""

from typing import Literal

from pydantic import BaseModel


class DemoLoginRequest(BaseModel):
    user_id: str
    role: Literal["user", "staff", "admin"]
