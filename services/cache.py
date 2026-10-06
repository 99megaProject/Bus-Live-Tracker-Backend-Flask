"""
Thin wrapper around the Upstash Redis connection.

Upstash exposes a standard Redis-protocol URL (rediss://...) from its
dashboard "Connect" tab, so plain redis-py works fine and avoids pulling
in the separate REST SDK. Kept separate from database.py because it's a
different kind of store (fast, ephemeral, key-based) with a different
purpose: sessions now, live GPS/ETA cache later.
"""

# import redis
# from config import Config


# class Cache:
#     _client: redis.Redis = None

#     @classmethod
#     def get_client(cls) -> redis.Redis:
#         if cls._client is None:
#             cls._client = redis.from_url(Config.UPSTASH_REDIS_URL, decode_responses=True)
#         return cls._client

#     @classmethod
#     def set(cls, key: str, value: str, ex: int | None = None):
#         return cls.get_client().set(key, value, ex=ex)

#     @classmethod
#     def get(cls, key: str):
#         return cls.get_client().get(key)

#     @classmethod
#     def delete(cls, key: str):
#         return cls.get_client().delete(key)



"""
Advanced wrapper around the Upstash Redis connection supporting 
standard key-value operations and RedisJSON for nested data querying.
"""

import json
import redis
from config import Config


class Cache:
  _client: redis.Redis = None

  @classmethod
  def get_client(cls) -> redis.Redis:
    if cls._client is None:
      # Initialized with decode_responses=True[cite: 1]
      cls._client = redis.from_url(Config.UPSTASH_REDIS_URL, decode_responses=True)
    return cls._client

  # --- Standard String Operations (Existing) ---

  @classmethod
  def set(cls, key: str, value: str, ex: int | None = None):
    return cls.get_client().set(key, value, ex=ex)

  @classmethod
  def get(cls, key: str):
    return cls.get_client().get(key)

  @classmethod
  def delete(cls, key: str):
    return cls.get_client().delete(key)

  # --- Advanced JSON / Nested Data Operations (New) ---

  @classmethod
  def json_set(
      cls, key: str, path: str, value: dict | list, ex: int | None = None
  ):
    """Stores or updates a JSON object/list at a specific JSONPath (e.g., '$').

    Optionally sets an expiration time (ex) in seconds.
    """
    client = cls.get_client()
    json_str = json.dumps(value)
    res = client.execute_command("JSON.SET", key, path, json_str)
    if ex is not None:
      client.expire(key, ex)
    return res

  @classmethod
  def json_get(cls, key: str, path: str = "$"):
    """Fetches nested data directly from Redis using a JSONPath expression.

    Examples:
      - Cache.json_get("bus:HP12G5301", "$.curr_info")
      - Cache.json_get("bus:HP12G5301", "$.route_info.stops[0]")
    """
    client = cls.get_client()
    raw_result = client.execute_command("JSON.GET", key, path)

    if raw_result is None:
      return None

    try:
      parsed = json.loads(raw_result)
      print('trying second methon in json load cahce in cache file')
      # RedisJSON paths starting with '$' return results wrapped inside a list.
      # If it's a single-element list, unwrap it for clean Python dict/list returns.
      if isinstance(parsed, list) and len(parsed) == 1 and path.startswith("$"):
        return parsed[0]
      return parsed
    except (json.JSONDecodeError, TypeError):
      return raw_result
