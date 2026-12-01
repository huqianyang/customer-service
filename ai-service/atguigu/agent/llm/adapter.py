"""大模型客户端适配器：把配置翻译成统一的 ``ChatOpenAI`` 实例。

在整体架构里的位置：``agent.py`` 的 ``build_agent()`` 用它拿到模型客户端传给 ``create_agent``。

为什么用 ``ChatOpenAI`` 接 DeepSeek / 通义千问：两家都提供"OpenAI 兼容"的 Chat Completions
接口（CLAUDE.md 已定决策），不用为每家单独装一个 SDK；差异只在 ``base_url`` 和各家私有的
"关闭深度思考"参数，通过 ``extra_body`` 透传。
"""

from typing import Any

from langchain_openai import ChatOpenAI

from atguigu.common.settings import get_settings


def get_model_client() -> ChatOpenAI:
    """构造统一的模型客户端。"""
    settings = get_settings()

    model_kwargs: dict[str, Any] = {
        "model": settings.llm_model,
        "api_key": settings.llm_api_key,
        "base_url": settings.llm_base_url,
        "timeout": settings.llm_timeout_seconds,
        "use_responses_api": False,  # 强制走 Chat Completions，防止新版 LangChain 猜成 Responses API 端点
    }

    # 各家"关闭/开启深度思考"的私有参数名不一样，这里按 provider 翻译
    extra_body: dict[str, Any] = {}
    if settings.llm_provider == "deepseek":
        extra_body["thinking"] = {"type": settings.llm_thinking_mode}
    elif settings.llm_provider == "qwen":
        extra_body["enable_thinking"] = settings.llm_thinking_mode == "enabled"

    return ChatOpenAI(**model_kwargs, extra_body=extra_body)
