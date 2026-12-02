import logging
import os
from urllib.parse import urlparse

import redis
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

load_dotenv()


def validate_redis_url(redis_url: str | None, *, require_tls: bool = False) -> str:
    url_value = (redis_url or "").strip()
    if not url_value:
        raise RuntimeError("REDIS_URL is required. Set the Upstash TCP connection URL.")

    parsed_url = urlparse(url_value)
    if parsed_url.scheme not in {"redis", "rediss"} or not parsed_url.hostname:
        raise RuntimeError("REDIS_URL must be a Redis TCP URL such as rediss://default:token@host:6379.")
    if require_tls and parsed_url.scheme != "rediss":
        raise RuntimeError("Upstash requires TLS. On Render, REDIS_URL must use the rediss:// scheme.")
    return url_value


REDIS_URL = validate_redis_url(
    os.getenv("REDIS_URL"),
    require_tls=os.getenv("RENDER", "").lower() == "true",
)


def get_redis_client() -> redis.Redis:
    """
    Returns a shared Redis client instance.
    decode_responses=True ensures we work with strings directly.
    """
    return redis.Redis.from_url(
        REDIS_URL,
        decode_responses=True,
        socket_connect_timeout=5,
        socket_timeout=5,
        health_check_interval=30,
    )


redis_client = get_redis_client()
