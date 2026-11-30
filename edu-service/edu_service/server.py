"""服务启动入口：``uv run python -m edu_service.server``。

对应 SPEC：SPEC-01 §7.2（本地启动顺序）。
监听地址和端口来自配置（默认 127.0.0.1:8001），不在代码里写死，
这样容器里可以通过环境变量改成 0.0.0.0（M1.12）。
"""

import uvicorn

from edu_service.common.config import get_settings


def main() -> None:
    """用 uvicorn 启动 FastAPI 应用。

    这里传的是字符串 ``"edu_service.main:app"``（模块路径:变量名）而不是 app 对象，
    这样以后需要热重载（reload）或多进程时 uvicorn 才能重新导入应用。
    """
    settings = get_settings()
    uvicorn.run("edu_service.main:app", host=settings.api_host, port=settings.api_port)


# 只有直接运行本文件（python -m edu_service.server）时才启动；被别的模块 import 时不会启动。
if __name__ == "__main__":
    main()
