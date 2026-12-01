"""EduClient：以当前学员身份访问 edu-service 的只读接口。

在整体架构里的位置：
    每个业务工具（harness/tools/definitions.py）都通过它调 edu-service；
    带的是学员自己的 JWT（AI Worker 代学员签发的短期令牌），所以 edu-service 看到的
    就是"这个学员在查自己的数据"，天然满足"只能看自己的"这条权限规则，不需要在
    ai-service 这边再做一次归属校验。

对应 SPEC：SPEC-01 §4.1（AI 只读、超时 8s、``httpx.AsyncClient(trust_env=False)``）、
          PRD 已定决策（AI 只能调 edu-service 的 GET 接口，不触发任何写操作）。

命名沿用老师代码的结构（``EcommerceClient``），只是换了领域名字（SPEC-01 §8）。
"""

from typing import Any

import httpx

from atguigu.common.settings import get_settings


class EduClient:
    """用学员的 access_token 访问 edu-service；本类只提供 GET，物理上杜绝误调写接口。"""

    def __init__(self, access_token: str):
        self.access_token = access_token
        self._settings = get_settings()

    async def get_json(self, resource_path: str, query_params: dict[str, Any] | None = None) -> Any:
        """发送只读请求并返回解析后的 JSON。

        参数:
            resource_path: 相对 ``EDU_BASE_URL`` 的路径，如 ``/courses/COURSE_0001``。
            query_params: 查询参数；为 None 的值由调用方自己先过滤掉。
        返回: 解码后的 JSON（edu-service 的统一返回体 dict，或 /demo 之类的裸数据）。
        抛出: ``httpx.HTTPStatusError``（4xx/5xx）、连接或超时异常——调用方（ToolExecutor）
              会捕获并转成 ``TOOL_CALL_FAILED``，不会让异常一路冒泡到大模型那层。

        ``trust_env=False``：不读取系统代理环境变量。内网服务间调用不该走代理，
        本机开了代理软件时如果不关掉，这个请求会被代理截走而失败（SPEC-01 §4.1）。
        """
        url = f"{self._settings.edu_base_url}{resource_path}"
        headers = {"Authorization": f"Bearer {self.access_token}"}
        async with httpx.AsyncClient(timeout=self._settings.edu_timeout_seconds, trust_env=False) as client:
            response = await client.get(url, headers=headers, params=query_params)
            response.raise_for_status()
            return response.json()
