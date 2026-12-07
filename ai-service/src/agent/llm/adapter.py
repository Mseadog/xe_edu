"""
适配不用提供商的模型：
要求模型返回的都不是纯文本，都是结构化对象。（必选）
"""
from langchain_deepseek import ChatDeepSeek
from langchain_openai import ChatOpenAI
from typesafe_sdk import AsyncTypeSafeClient

from src.common.settings import get_settings


def get_primary_model_client():
    """由本机配置选择主模型，Agent与回复校验使用同一提供商配置。"""
    settings = get_settings()
    options = dict(model=settings.llm_model, api_key=settings.llm_api_key,
                   base_url=settings.llm_base_url, timeout=settings.llm_timeout_seconds,
                   max_retries=settings.llm_max_retries)
    if settings.llm_provider == 'qwen':
        return ChatOpenAI(**options)
    return ChatDeepSeek(**options, extra_body={'thinking': {'type': 'disabled'}})

def get_qwen_model_client():
    """
    职责：返回ChatOpen模型客户端[model="qwen3.8-max-0902"](备用模型)
    下游直接处理结构化数据最方便。
    不要单独关闭思考模式:qwen3.8-max-0902

    """
    return ChatOpenAI(
        model=get_settings().llm_fallback_model,
        api_key=get_settings().llm_fallback_api_key,  # type:ignore
        base_url=get_settings().llm_fallback_base_url,
        timeout=get_settings().llm_timeout_seconds,
        max_retries=get_settings().llm_fallback_max_retries
    )


def get_jev_client() -> AsyncTypeSafeClient:
    """获取 TypeSafe Jev 模型客户端实例"""
    settings = get_settings()
    return AsyncTypeSafeClient(
        api_key=settings.typesafe_api_key,
        base_url=settings.typesafe_base_url,
        model=settings.typesafe_model,
    )
