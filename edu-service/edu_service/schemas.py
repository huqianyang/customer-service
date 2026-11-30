"""请求体的 Pydantic 模型。

在整体架构里的位置：
    路由函数把它声明为参数类型，FastAPI 就会自动把请求 JSON 解析并校验成这个对象；
    校验失败会触发 main.py 里的 422 处理器（业务接口转成 ``VALIDATION_ERROR``）。
    后面模块的请求体（取消订单、提交退费、新建工单）也都加在这个文件里。

对应 SPEC：SPEC-02 §1（各接口的请求字段）。
"""

from typing import Literal

from pydantic import BaseModel


class DemoLoginRequest(BaseModel):
    """演示登录请求体：``POST /api/v1/auth/demo-token``（SPEC-02 §1.1）。

    属性:
        user_id: 演示账号，如 ``user_001`` / ``agent_001`` / ``admin_001``。
        role: 想以什么角色登录。必须和账号前缀对应，否则接口返回 403；
              取值不在三种角色内时，Pydantic 校验直接失败（422）。
    """

    user_id: str
    role: Literal["user", "staff", "admin"]
