import json
import threading
import time
from typing import Any

from flask import current_app

try:
    import redis
    _REDIS_ERRORS: tuple[type[BaseException], ...] = (redis.RedisError, OSError)
except ImportError:  # pragma: no cover - optional when running without redis
    redis = None
    _REDIS_ERRORS = (OSError,)


class CacheClient:
    """Cache and token-revocation store backed by Redis with an in-memory fallback."""

    def __init__(self, redis_url: str = ""):
        self._redis = None
        self._lock = threading.Lock()
        self._memory: dict[str, tuple[str, float]] = {}

        if redis_url and redis is not None:
            self._redis = redis.Redis.from_url(redis_url, decode_responses=True, socket_timeout=2)

    @property
    def using_redis(self) -> bool:
        return self._redis is not None

    def get_json(self, key: str) -> Any | None:
        raw = self.get(key)
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return None

    def set_json(self, key: str, value: Any, ttl_seconds: int = 60) -> None:
        self.set(key, json.dumps(value, default=str), ttl_seconds=ttl_seconds)

    def get(self, key: str) -> str | None:
        if self._redis is not None:
            try:
                return self._redis.get(key)
            except _REDIS_ERRORS:
                return None

        with self._lock:
            item = self._memory.get(key)
            if item is None:
                return None
            value, expires_at = item
            if expires_at and time.time() > expires_at:
                del self._memory[key]
                return None
            return value

    def set(self, key: str, value: str, ttl_seconds: int = 60) -> None:
        if self._redis is not None:
            try:
                self._redis.setex(key, ttl_seconds, value)
                return
            except _REDIS_ERRORS:
                return

        with self._lock:
            expires_at = time.time() + ttl_seconds if ttl_seconds > 0 else 0
            self._memory[key] = (value, expires_at)

    def delete(self, key: str) -> None:
        if self._redis is not None:
            try:
                self._redis.delete(key)
                return
            except _REDIS_ERRORS:
                return

        with self._lock:
            self._memory.pop(key, None)

    def ping(self) -> bool:
        if self._redis is None:
            return True
        try:
            return bool(self._redis.ping())
        except _REDIS_ERRORS:
            return False


def get_cache() -> CacheClient:
    return current_app.extensions["cache"]
