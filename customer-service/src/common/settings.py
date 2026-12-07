"""
模块：主要映射.env文件的key,value
"""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field

ENV_FILE_PATH = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    """
    配置类
    """
    database_url: str = Field(description="PgSQL数据库的url地址信息")
    redis_url: str = Field(description="教育客服 Redis 连接地址")
    jwt_secret: str = Field(description="jwt加密、解密时对应的秘钥")
    jwt_algorithm: str = Field("HS256", description="jwt加密、解密时对应的算法")
    api_host: str = Field("127.0.0.1", description="customer-service服务的域名/ip")
    api_port: int = Field(8100, description="customer-service服务端口")
    cors_origins: list[str] = Field(
        ["http://localhost:5183",
         "http://127.0.0.1:5183",
         "http://localhost:5184",
         "http://127.0.0.1:5184"], description="跨域允许的源")

    edu_base_url: str = "http://192.168.88.88:8101"
    edu_service_token: str = Field(min_length=1, description="虚拟机教育API的内部令牌")
    demo_login_enabled: bool = False

    conversation_idle_timeout_minutes: int = Field(30, description="AI模式下会话的有效时间")
    message_merge_delay_ms: int = Field(30, description="AI模式下消息的防抖时间窗口阈值")

    internal_service_token: str = Field(description="服务内部访问令牌")
    ai_worker_poll_interval_ms: int = Field(100, description="Woker领取Turn时间")
    ai_timeout_seconds: int = Field(30, description="请求AI Service的http超时时间")
    ai_service_url: str = Field("http://127.0.0.1:8102", description="AI Service服务地址")
    ai_worker_max_attempts: int = Field(3, description="当前轮次重试AI Service调用次数")
    ai_worker_retry_delay_seconds: int = Field(2, description="重试延时")
    # 变量名字必须叫model_config
    model_config = SettingsConfigDict(env_file=ENV_FILE_PATH, extra="ignore")


@lru_cache  # 1. 缓存【key,value】缓存的key:方法对象 缓存的value：方法的返回值    {"ox1234","0x22234"},lru：最近最少未使用的淘汰走
def get_settings() -> Settings:
    """
    职责：返回Settings 实例对象
    :return:
    """
    return Settings()
