# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import asyncio
import hashlib
import json
import logging
import secrets
import time
from collections import OrderedDict
from datetime import UTC, datetime
from typing import Any

from src.core.config import settings
from src.redis_layer.client import get_redis_client

logger = logging.getLogger(__name__)

SESSION_TTL_SECONDS = 28800  # 8 horas
_PRIVILEGED_ROLES = {"SUPERADMIN_GLOBAL", "TENANT_ADMIN", "SUPERVISOR"}
_MAX_LOCAL_RT_LOCKS = 4096
_LOCAL_RT_LOCKS: OrderedDict[str, asyncio.Lock] = OrderedDict()


def _get_rt_family_lock(rt_key: str) -> asyncio.Lock:
    lock = _LOCAL_RT_LOCKS.get(rt_key)
    if lock is not None:
        _LOCAL_RT_LOCKS.move_to_end(rt_key)
        return lock
    lock = asyncio.Lock()
    if len(_LOCAL_RT_LOCKS) >= _MAX_LOCAL_RT_LOCKS:
        for oldest_key, oldest_lock in list(_LOCAL_RT_LOCKS.items()):
            if not oldest_lock.locked():
                _LOCAL_RT_LOCKS.pop(oldest_key, None)
                break
    _LOCAL_RT_LOCKS[rt_key] = lock
    return lock


def get_role_idle_timeout_seconds(role: str) -> int:
    """Devuelve 600s (10 min) para roles administrativos (V-222390) y 900s (15 min) para operadores (V-222389)."""
    if str(role).upper() in _PRIVILEGED_ROLES:
        return settings.ROSGRID_ADMIN_IDLE_TIMEOUT_SECONDS
    return settings.ROSGRID_USER_IDLE_TIMEOUT_SECONDS


def compute_token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


async def create_session(
    tenant_id: str,
    user_id: str,
    username: str,
    full_name: str,
    role: str,
    ip_address: str,
    user_agent: str,
) -> tuple[str, str, str]:
    session_id = secrets.token_hex(16)
    family_id = secrets.token_hex(16)
    initial_rt = secrets.token_urlsafe(32)
    initial_rt_hash = compute_token_hash(initial_rt)

    redis = get_redis_client()
    now_epoch = int(time.time())
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_epoch))

    session_mapping = {
        "session_id": session_id,
        "user_id": user_id,
        "username": username,
        "full_name": full_name,
        "role": role,
        "ip_address": ip_address,
        "user_agent": user_agent,
        "current_router_id": "",
        "current_router_name": "",
        "current_view_path": "/dashboard",
        "created_at": now_iso,
        "last_activity_at": now_iso,
        "idle_timeout_seconds": str(get_role_idle_timeout_seconds(role)),
        "refresh_family_id": family_id,
    }

    sess_key = f"rg:{tenant_id}:sess:{session_id}"
    rt_key = f"rg:{tenant_id}:rt_family:{family_id}"
    user_sess_key = f"rg:{tenant_id}:user_sessions:{user_id}"
    active_sess_key = f"rg:{tenant_id}:active_sessions"

    pipe = redis.pipeline()
    pipe.hset(sess_key, mapping=session_mapping)  # type: ignore[arg-type]
    pipe.expire(sess_key, SESSION_TTL_SECONDS)

    pipe.hset(
        rt_key,
        mapping={
            "current_rt_hash": initial_rt_hash,
            "used_rt_hashes": json.dumps([]),
            "user_id": user_id,
            "session_id": session_id,
        },
    )
    pipe.expire(rt_key, SESSION_TTL_SECONDS)

    pipe.sadd(user_sess_key, session_id)
    pipe.expire(user_sess_key, SESSION_TTL_SECONDS)

    current_active_ttl = await redis.ttl(active_sess_key) if hasattr(redis, "ttl") else -2
    pipe.set(f"rg:sess_idx:{session_id}", tenant_id, ex=SESSION_TTL_SECONDS)
    pipe.zadd(active_sess_key, {session_id: float(now_epoch)})
    if not isinstance(current_active_ttl, int) or current_active_ttl < SESSION_TTL_SECONDS:
        pipe.expire(active_sess_key, SESSION_TTL_SECONDS)
    await pipe.execute()
    await purge_expired_active_sessions(tenant_id, user_id)

    return session_id, family_id, initial_rt


def _is_long_lived_service_session(sess_data: dict[Any, Any]) -> bool:
    role_val = _decode_redis_field(sess_data.get("role") or sess_data.get(b"role")).upper()
    is_sa = (
        _decode_redis_field(sess_data.get("is_service_account") or sess_data.get(b"is_service_account")).lower()
        in ("true", "1")
        or role_val == "SERVICE_ACCOUNT"
    )
    raw_idle = _decode_redis_field(sess_data.get("idle_timeout_seconds") or sess_data.get(b"idle_timeout_seconds"))
    return is_sa or raw_idle == "0"


async def _should_evict_active_session(redis: Any, tenant_id: str, sid: str) -> bool:
    sess_key = f"rg:{tenant_id}:sess:{sid}"
    hgetall_fn = getattr(redis, "hgetall", None)
    if callable(hgetall_fn):
        raw_h = hgetall_fn(sess_key)
        sess_data = await raw_h if asyncio.iscoroutine(raw_h) else raw_h
        if isinstance(sess_data, dict) and sess_data:
            return not _is_long_lived_service_session(sess_data)
        return True
    exists_fn = getattr(redis, "exists", None)
    if callable(exists_fn):
        raw_ex = exists_fn(sess_key)
        return not bool(await raw_ex if asyncio.iscoroutine(raw_ex) else raw_ex)
    return True


async def _maybe_await_call(fn: Any, *args: Any) -> Any:
    if not callable(fn):
        return None
    res = fn(*args)
    return await res if asyncio.iscoroutine(res) else res


async def purge_expired_active_sessions(tenant_id: str, user_id: str | None = None) -> int:
    """Purga miembros expirados de active_sessions preservando SERVICE_ACCOUNT y limpia índices huérfanos."""
    redis = get_redis_client()
    active_sess_key = f"rg:{tenant_id}:active_sessions"
    cutoff = float(int(time.time()) - SESSION_TTL_SECONDS)
    removed = 0
    zrangebyscore = getattr(redis, "zrangebyscore", None)
    zrem = getattr(redis, "zrem", None)
    delete_fn = getattr(redis, "delete", None)
    if callable(zrangebyscore) and callable(zrem):
        candidates = await _maybe_await_call(zrangebyscore, active_sess_key, "-inf", cutoff)
        for raw_sid in candidates or ():
            sid = _decode_redis_field(raw_sid)
            if sid and await _should_evict_active_session(redis, tenant_id, sid):
                rem_count = await _maybe_await_call(zrem, active_sess_key, sid)
                await _maybe_await_call(delete_fn, f"rg:sess_idx:{sid}")
                removed += int(rem_count) if isinstance(rem_count, int) else 1
    else:
        zremrange = getattr(redis, "zremrangebyscore", None)
        if callable(zremrange):
            res = await _maybe_await_call(zremrange, active_sess_key, "-inf", cutoff)
            removed = int(res) if res is not None else 0
    if user_id:
        user_sess_key = f"rg:{tenant_id}:user_sessions:{user_id}"
        members = await redis.smembers(user_sess_key)
        for raw_sid in members:
            sid = raw_sid.decode("utf-8") if isinstance(raw_sid, bytes) else str(raw_sid)
            if not await redis.exists(f"rg:{tenant_id}:sess:{sid}"):
                await redis.srem(user_sess_key, sid)
                await _maybe_await_call(zrem, active_sess_key, sid)
                await _maybe_await_call(delete_fn, f"rg:sess_idx:{sid}")
    return removed


def _decode_redis_field(val: Any, default: str = "") -> str:
    if val is None:
        return default
    return val.decode("utf-8") if isinstance(val, bytes) else str(val)


def _parse_activity_epoch(raw_val: Any) -> float | None:
    text = _decode_redis_field(raw_val).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.timestamp()
    except ValueError:
        return None


async def validate_and_touch_session_activity(
    tenant_id: str,
    session_id: str,
    role: str,
    *,
    current_view_path: str | None = None,
    touch_activity: bool = True,
    redis_client: Any = None,
) -> tuple[bool, str | None]:
    """Valida idle_timeout_seconds (600s admin / 900s operador) y renueva last_activity_at en KeyDB."""
    redis = redis_client if redis_client is not None else get_redis_client()
    sess_key = f"rg:{tenant_id}:sess:{session_id}"
    hgetall_fn = getattr(redis, "hgetall", None)
    sess_data: Any = None
    if callable(hgetall_fn):
        raw_h = hgetall_fn(sess_key)
        sess_data = await raw_h if asyncio.iscoroutine(raw_h) else raw_h
    if not isinstance(sess_data, dict) or not sess_data:
        exists_fn = getattr(redis, "exists", None)
        if callable(exists_fn):
            raw_ex = exists_fn(sess_key)
            if await raw_ex if asyncio.iscoroutine(raw_ex) else raw_ex:
                return True, None
        return False, "Sesión expirada o revocada por Kill-Switch"

    resolved_role = _decode_redis_field(sess_data.get("role") or sess_data.get(b"role"), role) or role
    is_service_acct = _is_long_lived_service_session(sess_data) or resolved_role.upper() == "SERVICE_ACCOUNT"
    raw_idle = _decode_redis_field(sess_data.get("idle_timeout_seconds") or sess_data.get(b"idle_timeout_seconds"))
    if raw_idle.isdigit():
        idle_limit = int(raw_idle)
    elif is_service_acct:
        idle_limit = 0
    else:
        idle_limit = get_role_idle_timeout_seconds(resolved_role)

    last_epoch = _parse_activity_epoch(sess_data.get("last_activity_at") or sess_data.get(b"last_activity_at"))
    now_epoch = time.time()
    if idle_limit > 0 and last_epoch is not None and (now_epoch - last_epoch) > float(idle_limit):
        await kill_session(
            tenant_id,
            session_id,
            killed_by="IDLE_TIMEOUT",
            reason=f"Sesión expirada por inactividad STIG ({idle_limit}s)",
        )
        return False, "Sesión expirada por inactividad (timeout STIG excedido)"

    if not touch_activity:
        return True, None

    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(now_epoch)))
    touch_mapping: dict[str, str] = {
        "last_activity_at": now_iso,
        "idle_timeout_seconds": str(idle_limit),
    }
    if current_view_path:
        touch_mapping["current_view_path"] = current_view_path[:128]
    hset_fn = getattr(redis, "hset", None)
    if callable(hset_fn):
        res_set = hset_fn(sess_key, mapping=touch_mapping)
        if asyncio.iscoroutine(res_set):
            await res_set
    return True, None


async def get_session(tenant_id: str, session_id: str) -> dict[str, str] | None:
    redis = get_redis_client()
    sess_key = f"rg:{tenant_id}:sess:{session_id}"
    data = await redis.hgetall(sess_key)
    if not data:
        return None
    return {str(k): str(v) for k, v in data.items()}


async def kill_session(
    tenant_id: str,
    session_id: str,
    killed_by: str = "SYSTEM",
    reason: str = "Revocación manual",
    notify_ws: bool = True,
) -> bool:
    redis = get_redis_client()
    sess_key = f"rg:{tenant_id}:sess:{session_id}"
    session_data = await redis.hgetall(sess_key)
    if not session_data:
        return False

    user_id = str(session_data.get("user_id", ""))
    family_id = str(session_data.get("refresh_family_id", ""))

    pipe = redis.pipeline()
    pipe.delete(sess_key)
    pipe.delete(f"rg:sess_idx:{session_id}")
    if family_id:
        pipe.delete(f"rg:{tenant_id}:rt_family:{family_id}")
    if user_id:
        pipe.srem(f"rg:{tenant_id}:user_sessions:{user_id}", session_id)
    pipe.zrem(f"rg:{tenant_id}:active_sessions", session_id)

    if notify_ws:
        target_info = {
            "target_session_id": session_id,
            "target_user_id": user_id,
            "reason": reason,
            "killed_by": killed_by,
        }
        event_payload = json.dumps(
            {
                "event": "SESSION_KILLED",
                "event_name": "SESSION_KILLED",
                **target_info,
                "payload": target_info,
            }
        )
        pipe.publish(f"rg:pubsub:events:{tenant_id}", event_payload)

    await pipe.execute()
    return True


async def _purge_user_idempotency_cache(redis: Any, tenant_id: str, user_id: str) -> None:
    """Purga respuestas cacheadas de idempotencia del usuario al ejecutar Kill-Switch global (REQ-007)."""
    pattern = f"rg:{tenant_id}:idemp:{user_id}:*"
    keys_to_delete: list[str] = []
    try:
        if hasattr(redis, "scan_iter"):
            async for raw_key in redis.scan_iter(match=pattern, count=200):
                keys_to_delete.append(_decode_redis_field(raw_key))
        elif hasattr(redis, "keys"):
            raw_keys = await _maybe_await_call(redis.keys, pattern)
            if raw_keys:
                keys_to_delete.extend(_decode_redis_field(k) for k in raw_keys)
        if keys_to_delete and hasattr(redis, "delete"):
            await _maybe_await_call(redis.delete, *keys_to_delete)
    except Exception as exc:
        logger.debug("Purga de caché de idempotencia omitida para %s:%s: %s", tenant_id, user_id, exc)


async def kill_all_user_sessions(
    tenant_id: str, user_id: str, killed_by: str = "SYSTEM", reason: str = "Kill-Switch global de usuario"
) -> int:
    redis = get_redis_client()
    await purge_expired_active_sessions(tenant_id, user_id)
    user_sess_key = f"rg:{tenant_id}:user_sessions:{user_id}"
    session_ids = await redis.smembers(user_sess_key)
    count = 0
    for sid in session_ids:
        if await kill_session(tenant_id, str(sid), killed_by=killed_by, reason=reason):
            count += 1
    await _purge_user_idempotency_cache(redis, tenant_id, user_id)
    return count


_MAX_USED_RT_HASHES = 16


def _prune_used_hashes(
    used_hashes: list[str],
    used_hashes_timed: dict[str, Any],
) -> tuple[list[str], dict[str, Any]]:
    """Poda el historial de hashes de refresh tokens a los últimos 16 elementos."""
    pruned_list = used_hashes[-_MAX_USED_RT_HASHES:]
    allowed = set(pruned_list)
    pruned_timed = {k: v for k, v in used_hashes_timed.items() if k in allowed}
    return pruned_list, pruned_timed


_ROTATE_RT_LUA = """
local rt_key = KEYS[1]
if redis.call('EXISTS', rt_key) == 0 then
    return {'ERR', 'EXPIRED_FAMILY'}
end
local received_hash = ARGV[1]
local new_hash = ARGV[2]
local grace_hash = ARGV[3]
local now_ts = tonumber(ARGV[4])
local grace_sec = tonumber(ARGV[5])
local ttl_sec = tonumber(ARGV[6])
local max_used = tonumber(ARGV[7])

local current_hash = redis.call('HGET', rt_key, 'current_rt_hash') or ''
local active_grace = redis.call('HGET', rt_key, 'grace_rt_hash') or ''
local used_raw = redis.call('HGET', rt_key, 'used_rt_hashes') or '[]'
local timed_raw = redis.call('HGET', rt_key, 'used_rt_hashes_timed') or '{}'

local ok_u, used_list = pcall(cjson.decode, used_raw)
if not ok_u or type(used_list) ~= 'table' then used_list = {} end
local ok_t, timed_map = pcall(cjson.decode, timed_raw)
if not ok_t or type(timed_map) ~= 'table' then timed_map = {} end

local in_used = timed_map[received_hash] ~= nil
if not in_used then
    for _, h in ipairs(used_list) do
        if h == received_hash then in_used = true break end
    end
end

if in_used then
    local rot_ts = tonumber(timed_map[received_hash])
    if rot_ts ~= nil and grace_sec > 0 and (now_ts - rot_ts) <= grace_sec then
        redis.call('HSET', rt_key, 'grace_rt_hash', grace_hash)
        redis.call('EXPIRE', rt_key, ttl_sec)
        return {'GRACE', 'OK'}
    end
    local sid = redis.call('HGET', rt_key, 'session_id') or ''
    return {'ERR', 'REUSE_DETECTED', sid}
end

if received_hash ~= current_hash and (active_grace == '' or received_hash ~= active_grace) then
    return {'ERR', 'HASH_MISMATCH'}
end

local function append_used(h)
    if h ~= '' then
        table.insert(used_list, h)
        timed_map[h] = now_ts
    end
end
append_used(received_hash)
if active_grace ~= '' and active_grace ~= received_hash then
    append_used(active_grace)
elseif current_hash ~= '' and current_hash ~= received_hash then
    append_used(current_hash)
end

while #used_list > max_used do
    table.remove(used_list, 1)
end
local allowed = {}
for _, h in ipairs(used_list) do allowed[h] = true end
local pruned_timed = {}
for k, v in pairs(timed_map) do
    if allowed[k] then pruned_timed[k] = v end
end

redis.call('HSET', rt_key,
    'current_rt_hash', new_hash,
    'last_issued_rt_hash', new_hash,
    'grace_rt_hash', '',
    'used_rt_hashes', cjson.encode(used_list),
    'used_rt_hashes_timed', cjson.encode(pruned_timed)
)
redis.call('EXPIRE', rt_key, ttl_sec)
return {'OK', 'OK'}
"""


async def _handle_token_reuse(
    tenant_id: str,
    family_id: str,
    family_data: dict[Any, Any],
    received_hash: str,
    used_hashes_timed: dict[str, Any],
    grace_period_seconds: int,
) -> tuple[bool, str | None, str | None]:
    now = int(time.time())
    rotation_ts = used_hashes_timed.get(received_hash)
    if rotation_ts is not None and grace_period_seconds > 0 and (now - int(rotation_ts) <= grace_period_seconds):
        last_issued_hash = family_data.get("last_issued_rt_hash")
        if last_issued_hash:
            redis = get_redis_client()
            rt_key = f"rg:{tenant_id}:rt_family:{family_id}"
            grace_token = secrets.token_urlsafe(32)
            grace_hash = compute_token_hash(grace_token)
            # Preservar current_rt_hash intacto; emitir alias de gracia efímero
            pipe = redis.pipeline()
            pipe.hset(rt_key, mapping={"grace_rt_hash": grace_hash})
            pipe.expire(rt_key, SESSION_TTL_SECONDS)
            await pipe.execute()
            return True, None, grace_token

    session_id = str(family_data.get("session_id", ""))
    await kill_session(tenant_id, session_id, killed_by="SECURITY_ROBOT", reason="Reúso de Refresh Token detectado")
    return False, "REUSE_DETECTED", None


async def _rotate_rt_with_lua(
    redis: Any,
    tenant_id: str,
    rt_key: str,
    received_hash: str,
    grace_period_seconds: int,
) -> tuple[bool, str | None, str | None]:
    new_token = secrets.token_urlsafe(32)
    new_hash = compute_token_hash(new_token)
    grace_token = secrets.token_urlsafe(32)
    grace_hash = compute_token_hash(grace_token)
    script_fn = redis.register_script(_ROTATE_RT_LUA)
    raw_res = await script_fn(
        keys=[rt_key],
        args=[
            received_hash,
            new_hash,
            grace_hash,
            int(time.time()),
            grace_period_seconds,
            SESSION_TTL_SECONDS,
            _MAX_USED_RT_HASHES,
        ],
    )
    tag = _decode_redis_field(raw_res[0]) if raw_res else "ERR"
    code = _decode_redis_field(raw_res[1]) if len(raw_res) > 1 else "ERROR"
    if tag == "OK":
        return True, None, new_token
    if tag == "GRACE":
        return True, None, grace_token
    if code == "REUSE_DETECTED":
        sid = _decode_redis_field(raw_res[2]) if len(raw_res) > 2 else ""
        if sid:
            await kill_session(tenant_id, sid, killed_by="SECURITY_ROBOT", reason="Reúso de Refresh Token detectado")
    return False, code, None


async def rotate_refresh_token(
    tenant_id: str,
    family_id: str,
    received_token: str,
    grace_period_seconds: int | None = None,
) -> tuple[bool, str | None, str | None]:
    redis = get_redis_client()
    rt_key = f"rg:{tenant_id}:rt_family:{family_id}"
    if grace_period_seconds is None:
        grace_period_seconds = settings.ROSGRID_REFRESH_TOKEN_GRACE_PERIOD_SECONDS
    received_hash = compute_token_hash(received_token)

    if getattr(type(redis), "__module__", "").startswith("redis.") and hasattr(redis, "register_script"):
        return await _rotate_rt_with_lua(redis, tenant_id, rt_key, received_hash, grace_period_seconds)

    async with _get_rt_family_lock(rt_key):
        family_data = await redis.hgetall(rt_key)
        if not family_data:
            return False, "EXPIRED_FAMILY", None

        current_hash = str(family_data.get("current_rt_hash", ""))
        active_grace_hash = str(family_data.get("grace_rt_hash", ""))
        used_hashes_str = str(family_data.get("used_rt_hashes", "[]"))
        used_hashes_timed_str = str(family_data.get("used_rt_hashes_timed", "{}"))

        try:
            used_hashes = json.loads(used_hashes_str)
        except json.JSONDecodeError:
            used_hashes = []

        try:
            used_hashes_timed = json.loads(used_hashes_timed_str)
        except json.JSONDecodeError:
            used_hashes_timed = {}

        if received_hash in used_hashes or received_hash in used_hashes_timed:
            return await _handle_token_reuse(
                tenant_id,
                family_id,
                family_data,
                received_hash,
                used_hashes_timed,
                grace_period_seconds,
            )

        if received_hash != current_hash and (not active_grace_hash or received_hash != active_grace_hash):
            return False, "HASH_MISMATCH", None

        now = int(time.time())
        new_token = secrets.token_urlsafe(32)
        new_token_hash = compute_token_hash(new_token)
        used_hashes.append(received_hash)
        used_hashes_timed[received_hash] = now
        if active_grace_hash and active_grace_hash != received_hash:
            used_hashes.append(active_grace_hash)
            used_hashes_timed[active_grace_hash] = now
        elif current_hash and current_hash != received_hash:
            used_hashes.append(current_hash)
            used_hashes_timed[current_hash] = now
        pruned_list, pruned_timed = _prune_used_hashes(used_hashes, used_hashes_timed)

        pipe = redis.pipeline()
        pipe.hset(
            rt_key,
            mapping={
                "current_rt_hash": new_token_hash,
                "last_issued_rt_hash": new_token_hash,
                "grace_rt_hash": "",
                "used_rt_hashes": json.dumps(pruned_list),
                "used_rt_hashes_timed": json.dumps(pruned_timed),
            },
        )
        pipe.expire(rt_key, SESSION_TTL_SECONDS)
        await pipe.execute()

        return True, None, new_token


CLOSING_GRACE_PERIOD_SECONDS = 35


async def mark_session_closing(
    tenant_id: str, session_id: str, grace_seconds: int = CLOSING_GRACE_PERIOD_SECONDS
) -> bool:
    """Marca una sesión en estado de cierre temporal (período de gracia ante cierre de pestaña/navegador).

    Crea una clave efímera rg:{tenant_id}:sess_closing:{session_id} con TTL de gracia (35s)
    y la registra en el Sorted Set rg:{tenant_id}:closing_sessions_zset.
    """
    redis = get_redis_client()
    sess_key = f"rg:{tenant_id}:sess:{session_id}"
    exists = await redis.exists(sess_key)
    if not exists:
        return False

    closing_key = f"rg:{tenant_id}:sess_closing:{session_id}"
    zset_key = f"rg:{tenant_id}:closing_sessions_zset"
    now_epoch = int(time.time())
    expires_at = now_epoch + grace_seconds

    pipe = redis.pipeline()
    pipe.set(closing_key, "1", ex=grace_seconds)
    pipe.hset(sess_key, mapping={"closing_deadline_epoch": str(expires_at)})
    pipe.zadd(zset_key, {session_id: float(expires_at)})
    pipe.sadd("rg:closing_tenants_set", tenant_id)
    pipe.expire("rg:closing_tenants_set", SESSION_TTL_SECONDS)
    await pipe.execute()
    return True


async def cancel_session_closing(tenant_id: str, session_id: str) -> bool:
    """Cancela el período de gracia de cierre de sesión ante reactivación de pestañas."""
    redis = get_redis_client()
    sess_key = f"rg:{tenant_id}:sess:{session_id}"
    closing_key = f"rg:{tenant_id}:sess_closing:{session_id}"
    zset_key = f"rg:{tenant_id}:closing_sessions_zset"

    try:
        sess_exists = bool(await redis.exists(sess_key))
        pipeline_fn = getattr(redis, "pipeline", None)
        if callable(pipeline_fn):
            pipe = pipeline_fn()
            if asyncio.iscoroutine(pipe):
                pipe = await pipe
            if hasattr(pipe, "delete") and hasattr(pipe, "zrem") and hasattr(pipe, "execute"):
                pipe.delete(closing_key)
                pipe.zrem(zset_key, session_id)
                if sess_exists and hasattr(pipe, "hset"):
                    pipe.hset(sess_key, mapping={"closing_deadline_epoch": ""})
                res = pipe.execute()
                results = await res if asyncio.iscoroutine(res) else res
                return bool(results and len(results) > 0 and results[0] > 0)
        await redis.delete(closing_key)
        await redis.zrem(zset_key, session_id)
        if sess_exists:
            await redis.hset(sess_key, mapping={"closing_deadline_epoch": ""})
        return True
    except Exception as exc:
        logger.warning("Fallo cancelando período de gracia de sesión %s/%s: %s", tenant_id, session_id, exc)
        return False


async def is_session_closing(tenant_id: str, session_id: str) -> bool:
    """Verifica si una sesión se encuentra actualmente en período de gracia de cierre."""
    redis = get_redis_client()
    closing_key = f"rg:{tenant_id}:sess_closing:{session_id}"
    return bool(await redis.exists(closing_key))


def _parse_closing_deadline(sess_data: dict[Any, Any]) -> int | None:
    raw = str(sess_data.get("closing_deadline_epoch") or "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


async def sweep_expired_closing_sessions(tenant_id: str) -> list[str]:
    """Identifica y revoca sesiones cuyo período de gracia de cierre ha expirado en KeyDB."""
    redis = get_redis_client()
    zset_key = f"rg:{tenant_id}:closing_sessions_zset"
    now_epoch = int(time.time())

    expired_candidates = await redis.zrangebyscore(zset_key, min="-inf", max=now_epoch)
    if not expired_candidates:
        return []

    closed_sessions: list[str] = []
    for sid_raw in expired_candidates:
        sid = sid_raw.decode("utf-8") if isinstance(sid_raw, bytes) else str(sid_raw)
        sess_data = await redis.hgetall(f"rg:{tenant_id}:sess:{sid}")
        deadline_epoch = _parse_closing_deadline(sess_data) if sess_data else None
        if deadline_epoch is None:
            await redis.zrem(zset_key, sid)
            continue

        closing_key = f"rg:{tenant_id}:sess_closing:{sid}"
        is_still_closing = bool(await redis.exists(closing_key))
        if deadline_epoch <= now_epoch or not is_still_closing:
            await kill_session(
                tenant_id,
                sid,
                killed_by="SESSION_LIFECYCLE_WORKER",
                reason="Liberación automática por cierre de pestaña/navegador (Gracia 35s expirada)",
            )
            closed_sessions.append(sid)
            await redis.zrem(zset_key, sid)

    return closed_sessions
