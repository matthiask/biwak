import os
import uuid

from django.test import SimpleTestCase

from biwak.redis_url import channels_redis_url


class ChannelsRedisURLTest(SimpleTestCase):
    def test_from_the_cache_url(self):
        for cache_url, expected in [
            ("hiredis://redis:6379/1/?key_prefix=biwak", "redis://redis:6379/1"),
            ("hiredis://redis:6379/1", "redis://redis:6379/1"),
            ("hiredis://redis:6379/", "redis://redis:6379"),
            ("hiredis://redis:6379", "redis://redis:6379"),
            ("redis://redis:6379/2/?key_prefix=x", "redis://redis:6379/2"),
            ("redis://redis:6379", "redis://redis:6379"),
            ("redis://:secret@redis:6379/3", "redis://:secret@redis:6379/3"),
            ("rediss://redis:6380/0", "rediss://redis:6380/0"),
        ]:
            with self.subTest(cache_url=cache_url):
                self.assertEqual(channels_redis_url(cache_url=cache_url), expected)

    def test_redis_url_overrides(self):
        self.assertEqual(
            channels_redis_url(
                redis_url="redis://other:6379/5", cache_url="hiredis://redis:6379/1"
            ),
            "redis://other:6379/5",
        )

    def test_neither(self):
        self.assertEqual(channels_redis_url(), "")


class ChannelLayerTimeoutTest(SimpleTestCase):
    def test_reads_outlast_the_blocking_pop(self):
        """redis-py 8 times out reads after 5 seconds by default, as long
        as channels_redis blocks on BZPOPMIN waiting for messages: every
        websocket without traffic died after 5 seconds (and the page
        reconnected, every 6 seconds)"""
        from channels_redis.core import RedisChannelLayer

        from biwak.redis_url import channel_layer

        config = channel_layer("redis://redis:6379/1")
        layer = RedisChannelLayer(**config["CONFIG"])
        pool = layer.create_pool(0)
        timeout = pool.connection_kwargs.get("socket_timeout")
        self.assertIsNotNone(timeout)
        self.assertGreater(timeout, layer.brpop_timeout)
        self.assertEqual(pool.connection_kwargs["host"], "redis")
        self.assertEqual(config["CONFIG"]["prefix"], "biwak")


def _local_redis():
    """The Redis CI and the local containers run (``CACHE_URL``'s), or None"""
    import redis

    url = channels_redis_url(cache_url=os.environ.get("CACHE_URL", "")) or (
        "redis://localhost:6379/0"
    )
    try:
        redis.Redis.from_url(url, socket_connect_timeout=1).ping()
    except redis.RedisError:
        return None
    return url


class ChannelLayerReconnectTest(SimpleTestCase):
    async def test_a_dead_connection_after_a_redis_restart(self):
        """After Redis restarted, the layer's pooled connections were dead
        and each one failed a websocket's ``group_add`` once, for minutes
        (issue #14): redis-py doesn't retry unless told to. Killing the
        layer's connections stands in for the restart (only its own, named:
        other tests use the same Redis)."""
        import redis
        from channels_redis.core import RedisChannelLayer

        from biwak.redis_url import channel_layer

        url = _local_redis()
        if url is None:
            self.skipTest("No Redis")
        config = channel_layer(url)["CONFIG"]
        name = f"biwak-test-{uuid.uuid4().hex}"
        config["hosts"][0]["client_name"] = name
        config["prefix"] = name
        layer = RedisChannelLayer(**config)
        channel = await layer.new_channel()
        await layer.group_add("g", channel)
        server = redis.Redis.from_url(url)
        killed = [c for c in server.client_list() if c["name"] == name]
        self.assertTrue(killed)
        for client in killed:
            server.client_kill_filter(_id=client["id"])
        await layer.group_add("g", channel)
        await layer.group_discard("g", channel)
        await layer.flush()
