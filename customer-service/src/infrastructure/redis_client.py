
from redis.asyncio.client import Redis

from src.common.settings import get_settings

redis_client = Redis.from_url(url=get_settings().redis_url, decode_responses=True)


