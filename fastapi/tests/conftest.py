# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

from __future__ import annotations

import fnmatch
import time
from collections.abc import AsyncGenerator
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from src.main import app


class FakePipeline:
    def __init__(self, fake_redis: "FakeAsyncRedis"):
        self.fake_redis = fake_redis
        self.commands: list[Any] = []

    def hset(
        self, name: str, key: str | None = None, value: str | None = None, mapping: dict[str, Any] | None = None
    ) -> "FakePipeline":
        self.commands.append(("hset", (name, key, value, mapping)))
        return self

    def expire(self, name: str, time_sec: int) -> "FakePipeline":
        self.commands.append(("expire", (name, time_sec)))
        return self

    def delete(self, *names: str) -> "FakePipeline":
        self.commands.append(("delete", names))
        return self

    def sadd(self, name: str, *values: Any) -> "FakePipeline":
        self.commands.append(("sadd", (name, values)))
        return self

    def srem(self, name: str, *values: Any) -> "FakePipeline":
        self.commands.append(("srem", (name, values)))
        return self

    def zadd(self, name: str, mapping: dict[Any, float]) -> "FakePipeline":
        self.commands.append(("zadd", (name, mapping)))
        return self

    def zrem(self, name: str, *members: Any) -> "FakePipeline":
        self.commands.append(("zrem", (name, members)))
        return self

    def lpush(self, name: str, *values: Any) -> "FakePipeline":
        self.commands.append(("lpush", (name, values)))
        return self

    def ltrim(self, name: str, start: int, stop: int) -> "FakePipeline":
        self.commands.append(("ltrim", (name, start, stop)))
        return self

    def set(self, name: str, value: Any, ex: int | None = None) -> "FakePipeline":
        self.commands.append(("set", (name, value, ex)))
        return self

    def exists(self, *names: str) -> "FakePipeline":
        self.commands.append(("exists", names))
        return self

    def llen(self, name: str) -> "FakePipeline":
        self.commands.append(("llen", (name,)))
        return self

    def hgetall(self, name: str) -> "FakePipeline":
        self.commands.append(("hgetall", (name,)))
        return self

    def publish(self, channel: str, message: str) -> "FakePipeline":
        self.commands.append(("publish", (channel, message)))
        return self

    async def execute(self) -> list[Any]:
        results = []
        for cmd, args in self.commands:
            if cmd == "hset":
                name, key, val, mapping = args
                res = await self.fake_redis.hset(name, key=key, value=val, mapping=mapping)
                results.append(res)
            elif cmd == "expire":
                name, time_sec = args
                await self.fake_redis.expire(name, time_sec)
                results.append(True)
            elif cmd == "delete":
                for n in args:
                    await self.fake_redis.delete(n)
                results.append(1)
            elif cmd == "sadd":
                name, vals = args
                for v in vals:
                    await self.fake_redis.sadd(name, v)
                results.append(len(vals))
            elif cmd == "srem":
                name, vals = args
                for v in vals:
                    await self.fake_redis.srem(name, v)
                results.append(1)
            elif cmd == "zadd":
                name, m = args
                await self.fake_redis.zadd(name, m)
                results.append(len(m))
            elif cmd == "zrem":
                name, members = args
                for mem in members:
                    await self.fake_redis.zrem(name, mem)
                results.append(1)
            elif cmd == "lpush":
                name, vals = args
                res = await self.fake_redis.lpush(name, *vals)
                results.append(res)
            elif cmd == "ltrim":
                name, start, stop = args
                res = await self.fake_redis.ltrim(name, start, stop)
                results.append(res)
            elif cmd == "publish":
                results.append(1)
            elif cmd == "set":
                name, val, ex = args
                await self.fake_redis.set(name, val, ex=ex)
                results.append(True)
            elif cmd == "exists":
                res = await self.fake_redis.exists(*args)
                results.append(res)
            elif cmd == "llen":
                (name,) = args
                res = await self.fake_redis.llen(name)
                results.append(res)
            elif cmd == "hgetall":
                (name,) = args
                res = await self.fake_redis.hgetall(name)
                results.append(res)
        self.commands.clear()
        return results


class FakeAsyncRedis:
    def __init__(self) -> None:
        self.strings: dict[str, str] = {}
        self.hashes: dict[str, dict[str, str]] = {}
        self.sets: dict[str, set[str]] = {}
        self.zsets: dict[str, dict[str, float]] = {}
        self.lists: dict[str, list[str]] = {}
        self.expirations: dict[str, float] = {}

    def _purge_if_expired(self, name: str) -> None:
        exp = self.expirations.get(name)
        if exp is not None and time.monotonic() >= exp:
            self.strings.pop(name, None)
            self.hashes.pop(name, None)
            self.sets.pop(name, None)
            self.zsets.pop(name, None)
            self.lists.pop(name, None)
            self.expirations.pop(name, None)

    async def lpush(self, name: str, *values: Any) -> int:
        if name not in self.lists:
            self.lists[name] = []
        for v in values:
            self.lists[name].insert(0, str(v))
        return len(self.lists[name])

    async def ltrim(self, name: str, start: int, stop: int) -> bool:
        if name in self.lists:
            lst = self.lists[name]
            if stop == -1:
                self.lists[name] = lst[start:]
            else:
                self.lists[name] = lst[start : stop + 1]
        return True

    async def lrange(self, name: str, start: int, stop: int) -> list[str]:
        if name not in self.lists:
            return []
        lst = self.lists[name]
        if stop == -1:
            return lst[start:]
        return lst[start : stop + 1]

    async def get(self, name: str) -> str | None:
        self._purge_if_expired(name)
        return self.strings.get(name)

    async def getdel(self, name: str) -> str | None:
        self._purge_if_expired(name)
        val = self.strings.pop(name, None)
        self.expirations.pop(name, None)
        return val

    async def set(
        self,
        name: str,
        value: Any,
        ex: int | None = None,
        px: int | None = None,
        nx: bool = False,
        xx: bool = False,
    ) -> bool:
        self._purge_if_expired(name)
        if nx and name in self.strings:
            return False
        if xx and name not in self.strings:
            return False
        self.strings[name] = str(value)
        if ex is not None:
            self.expirations[name] = time.monotonic() + float(ex)
        elif px is not None:
            self.expirations[name] = time.monotonic() + (float(px) / 1000.0)
        return True

    async def incr(self, name: str, amount: int = 1) -> int:
        self._purge_if_expired(name)
        val = int(self.strings.get(name, 0)) + amount
        self.strings[name] = str(val)
        return val

    async def decr(self, name: str, amount: int = 1) -> int:
        self._purge_if_expired(name)
        val = int(self.strings.get(name, 0)) - amount
        self.strings[name] = str(val)
        return val

    async def ttl(self, name: str) -> int:
        self._purge_if_expired(name)
        if name not in self.strings and name not in self.hashes:
            return -2
        exp = self.expirations.get(name)
        if exp is None:
            return -1
        rem = int(exp - time.monotonic())
        return max(rem, 0)

    async def hset(
        self,
        name: str,
        key: str | None = None,
        value: str | None = None,
        mapping: dict[str, Any] | None = None,
    ) -> int:
        self._purge_if_expired(name)
        if name not in self.hashes:
            self.hashes[name] = {}
        count = 0
        if mapping:
            for k, v in mapping.items():
                self.hashes[name][str(k)] = str(v)
                count += 1
        if key is not None and value is not None:
            self.hashes[name][str(key)] = str(value)
            count += 1
        return count

    async def hincrby(self, name: str, key: str, amount: int = 1) -> int:
        self._purge_if_expired(name)
        if name not in self.hashes:
            self.hashes[name] = {}
        cur = int(self.hashes[name].get(str(key), 0)) + amount
        self.hashes[name][str(key)] = str(cur)
        return cur

    async def hget(self, name: str, key: str) -> str | None:
        self._purge_if_expired(name)
        return self.hashes.get(name, {}).get(str(key))

    async def hgetall(self, name: str) -> dict[str, str]:
        self._purge_if_expired(name)
        return dict(self.hashes.get(name, {}))

    async def hdel(self, name: str, *keys: str) -> int:
        self._purge_if_expired(name)
        h = self.hashes.get(name)
        if not h:
            return 0
        removed = 0
        for k in keys:
            if str(k) in h:
                del h[str(k)]
                removed += 1
        return removed

    async def delete(self, *names: str) -> int:
        count = 0
        for n in names:
            self.expirations.pop(n, None)
            if n in self.strings:
                del self.strings[n]
                count += 1
            if n in self.hashes:
                del self.hashes[n]
                count += 1
            if n in self.sets:
                del self.sets[n]
                count += 1
            if n in self.zsets:
                del self.zsets[n]
                count += 1
            if n in self.lists:
                del self.lists[n]
                count += 1
        return count

    async def expire(self, name: str, time_sec: int) -> bool:
        self._purge_if_expired(name)
        if name in self.strings or name in self.hashes or name in self.sets or name in self.zsets or name in self.lists:
            self.expirations[name] = time.monotonic() + float(time_sec)
            return True
        return False

    async def exists(self, *names: str) -> int:
        count = 0
        for n in names:
            self._purge_if_expired(n)
            if n in self.strings or n in self.hashes or n in self.sets or n in self.zsets or n in self.lists:
                count += 1
        return count

    async def eval(self, script: str, numkeys: int, *keys_and_args: Any) -> Any:
        keys = [str(k) for k in keys_and_args[:numkeys]]
        args = [str(a) for a in keys_and_args[numkeys:]]
        if not keys:
            return 0
        primary = keys[0]
        self._purge_if_expired(primary)
        script_norm = script.lower().replace("'", '"')
        if "get" in script_norm and "keys[1]" in script_norm and "argv[1]" in script_norm and "==" in script_norm:
            expected = args[0] if args else None
            current = self.strings.get(primary)
            if current is None or expected is None or current != expected:
                return 0
            return await self.delete(primary)
        existed = (
            primary in self.strings
            or primary in self.hashes
            or primary in self.sets
            or primary in self.zsets
            or primary in self.lists
        )
        await self.delete(*keys)
        return 1 if existed else 0

    async def llen(self, name: str) -> int:
        return len(self.lists.get(name, []))

    async def sadd(self, name: str, *values: Any) -> int:
        if name not in self.sets:
            self.sets[name] = set()
        c = 0
        for v in values:
            if str(v) not in self.sets[name]:
                self.sets[name].add(str(v))
                c += 1
        return c

    async def srem(self, name: str, *values: Any) -> int:
        if name not in self.sets:
            return 0
        c = 0
        for v in values:
            if str(v) in self.sets[name]:
                self.sets[name].remove(str(v))
                c += 1
        return c

    async def smembers(self, name: str) -> set[str]:
        return set(self.sets.get(name, set()))

    async def scard(self, name: str) -> int:
        return len(self.sets.get(name, set()))

    def pubsub(self) -> Any:
        class FakePubSub:
            async def subscribe(self, *channels: str) -> None:
                pass

            async def unsubscribe(self, *channels: str) -> None:
                pass

            async def get_message(self, *args: Any, **kwargs: Any) -> dict[str, Any] | None:
                return None

            async def close(self) -> None:
                pass

        return FakePubSub()

    async def zadd(self, name: str, mapping: dict[Any, float]) -> int:
        if name not in self.zsets:
            self.zsets[name] = {}
        for k, v in mapping.items():
            self.zsets[name][str(k)] = float(v)
        return len(mapping)

    async def zrem(self, name: str, *members: Any) -> int:
        if name not in self.zsets:
            return 0
        c = 0
        for m in members:
            if str(m) in self.zsets[name]:
                del self.zsets[name][str(m)]
                c += 1
        return c

    async def zrange(self, name: str, start: int, end: int) -> list[str]:
        items = self.zsets.get(name, {})
        sorted_members = sorted(items.keys(), key=lambda k: items[k])
        if end == -1:
            return sorted_members[start:]
        return sorted_members[start : end + 1]

    async def zrangebyscore(self, name: str, min: float | str, max: float | str) -> list[str]:
        items = self.zsets.get(name, {})
        min_val = float("-inf") if str(min) == "-inf" else float(min)
        max_val = float("inf") if str(max) in ("+inf", "inf") else float(max)
        filtered = [k for k, v in items.items() if min_val <= v <= max_val]
        return sorted(filtered, key=lambda k: items[k])

    async def zremrangebyscore(self, name: str, min: float | str, max: float | str) -> int:
        items = self.zsets.get(name)
        if not items:
            return 0
        min_val = float("-inf") if str(min) == "-inf" else float(min)
        max_val = float("inf") if str(max) in ("+inf", "inf") else float(max)
        to_del = [k for k, v in items.items() if min_val <= v <= max_val]
        for k in to_del:
            del items[k]
        return len(to_del)

    async def keys(self, pattern: str) -> list[str]:
        all_keys = (
            list(self.strings.keys()) + list(self.hashes.keys()) + list(self.sets.keys()) + list(self.zsets.keys())
        )
        return [k for k in all_keys if fnmatch.fnmatch(k, pattern)]

    async def publish(self, channel: str, message: str) -> int:
        return 1

    async def ping(self) -> bool:
        return True

    def pipeline(self) -> FakePipeline:
        return FakePipeline(self)

    async def aclose(self) -> None:
        self.strings.clear()
        self.hashes.clear()
        self.sets.clear()
        self.zsets.clear()


@pytest.fixture(autouse=True)
def configure_test_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    import socket as _socket

    from src.core.config import settings

    monkeypatch.setattr(settings, "ROSGRID_ENV", "qa_unit")
    _orig_getaddrinfo = _socket.getaddrinfo

    def _safe_test_getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
        h = str(host or "").strip().lower().rstrip(".")
        if h.endswith((".example.com", ".local")):
            return [(_socket.AF_INET, _socket.SOCK_STREAM, _socket.IPPROTO_TCP, "", ("93.184.215.14", int(port or 0)))]
        return _orig_getaddrinfo(host, port, *args, **kwargs)

    monkeypatch.setattr(_socket, "getaddrinfo", _safe_test_getaddrinfo)


@pytest.fixture(autouse=True)
def fake_redis(monkeypatch: pytest.MonkeyPatch) -> FakeAsyncRedis:
    fake = FakeAsyncRedis()
    monkeypatch.setattr("src.main.get_redis_client", lambda: fake)
    monkeypatch.setattr("src.redis_layer.client.get_redis_client", lambda: fake)
    monkeypatch.setattr("src.redis_layer.sessions.get_redis_client", lambda: fake)
    monkeypatch.setattr("src.redis_layer.idempotency.get_redis_client", lambda: fake)
    monkeypatch.setattr("src.api.deps.get_redis_client", lambda: fake)
    monkeypatch.setattr("src.api.v1.auth.get_redis_client", lambda: fake)
    monkeypatch.setattr("src.api.v1.sessions.get_redis_client", lambda: fake)
    monkeypatch.setattr("src.api.v1.inventory.get_redis_client", lambda: fake)
    monkeypatch.setattr("src.api.v1.vault.get_redis_client", lambda: fake)
    monkeypatch.setattr("src.api.v1.users.get_redis_client", lambda: fake)
    monkeypatch.setattr("src.api.v1.tenants.get_redis_client", lambda: fake)
    monkeypatch.setattr("src.api.v1.websockets.get_redis_client", lambda: fake)
    monkeypatch.setattr("src.services.telemetry_multiplexer.get_redis_client", lambda: fake)
    monkeypatch.setattr("src.workers.syslog_collector.get_redis_client", lambda: fake)
    monkeypatch.setattr("src.services.topology_l2.get_redis_client", lambda: fake)
    monkeypatch.setattr("src.api.v1.fleet_metrics.get_redis_client", lambda: fake)
    monkeypatch.setattr("src.api.v1.webfig_queues.get_redis_client", lambda: fake)
    monkeypatch.setattr("src.services.diagnostic_governor.get_redis_client", lambda: fake)
    monkeypatch.setattr("src.workers.session_lifecycle_worker.get_redis_client", lambda: fake)
    monkeypatch.setattr("src.workers.runner.get_redis_client", lambda: fake)
    monkeypatch.setattr("src.workers.telemetry_beacon_worker.get_redis_client", lambda: fake)
    monkeypatch.setattr("src.services.diagnostics_and_siem.get_redis_client", lambda: fake)
    monkeypatch.setattr("src.services.cve_matcher.get_redis_client", lambda: fake)
    return fake


@pytest.fixture(autouse=True)
def fake_unit_rbac_db_session(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    if request.node.get_closest_marker("integration") is not None:
        return

    class _DummyExecResult:
        def fetchone(self) -> None:
            return None

        def scalar_one_or_none(self) -> None:
            return None

    class _DummySession:
        def __init__(self) -> None:
            self.info: dict[str, Any] = {}

        async def execute(self, *_args: Any, **_kwargs: Any) -> _DummyExecResult:
            return _DummyExecResult()

    class _DummySessionCtx:
        async def __aenter__(self) -> _DummySession:
            return _DummySession()

        async def __aexit__(self, *_args: Any) -> None:
            return None

    monkeypatch.setattr("src.db.session.async_session_maker", lambda: _DummySessionCtx())


@pytest.fixture(autouse=True)
async def _dispose_unit_db_engine(request: pytest.FixtureRequest) -> AsyncGenerator[None]:
    yield
    if request.node.get_closest_marker("integration") is not None:
        return
    try:
        from src.db.session import engine
        from src.redis_layer.client import close_redis_client

        await close_redis_client()
        await engine.dispose()
    except Exception:
        pass


@pytest.fixture
async def async_client() -> AsyncGenerator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


def make_asserting_audit_mock(return_value: Any = None) -> Any:
    """Crea un AsyncMock para write_audit_log que valida invariantes Anti-Silo y Anti-UUID en cada invocación."""
    import re
    import uuid
    from unittest.mock import AsyncMock, MagicMock

    uuid_re = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)

    async def _side_effect(*args: Any, **kwargs: Any) -> Any:
        event_category = kwargs.get("event_category") or (args[5] if len(args) > 5 else None)
        event_action = kwargs.get("event_action") or (args[6] if len(args) > 6 else None)
        actor_username = kwargs.get("actor_username") or (args[2] if len(args) > 2 else None)

        assert event_category and str(event_category).strip(), "write_audit_log invocado sin event_category"
        assert event_action and str(event_action).strip(), "write_audit_log invocado sin event_action"
        assert actor_username and str(actor_username).strip(), "write_audit_log invocado sin actor_username"
        assert not uuid_re.match(str(actor_username).strip()), (
            f"UUID crudo prohibido en actor_username ({actor_username}); debe pasarse username real"
        )

        import json

        from src.core.audit import sanitize_sensitive_data

        before_st = kwargs.get("before_state")
        after_st = kwargs.get("after_state")
        if before_st is not None:
            json.dumps(sanitize_sensitive_data(before_st))
        if after_st is not None:
            json.dumps(sanitize_sensitive_data(after_st))

        if return_value is not None:
            return return_value
        entry = MagicMock()
        entry.id = uuid.uuid4()
        entry.event_category = str(event_category)
        entry.event_action = str(event_action)
        entry.actor_username = str(actor_username)
        return entry

    return AsyncMock(side_effect=_side_effect)
