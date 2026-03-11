import redis.asyncio as redis

# 本地开发默认配置；后续可改成环境变量读取
REDIS_URL = "redis://127.0.0.1:6379/0"

redis_client = redis.from_url(
    REDIS_URL,
    encoding="utf-8",
    decode_responses=True
)


async def get_redis():
    return redis_client


async def ping_redis() -> bool:
    try:
        pong = await redis_client.ping()
        return bool(pong)
    except Exception:
        return False
        