# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Gobernador y Sistema Anti-Saturación para Diagnósticos de Red y Clientes.

Protege la CPU de los routers MikroTik RouterOS v7 y los recursos del backend RoSGrid:
1. Anti-Thundering Herd: Caché de resultados diagnósticos por 15 segundos en KeyDB.
2. Semáforo Concurrente por Router: Máximo 3 peticiones de diagnóstico en paralelo por equipo.
3. Cuota por Router: Máximo 30 diagnósticos por minuto por router MikroTik.
4. Cuota por Usuario: Máximo 60 diagnósticos por minuto por técnico/operador.
5. Circuit Breaker Táctico: Si un router acumula 3 fallas/timeouts consecutivos, abre el circuito
   por 30 segundos, respondiendo de inmediato sin saturar los sockets de red.
"""

import json
import logging
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any, Optional, cast

from fastapi import HTTPException, status

from src.redis_layer.client import get_redis_client

logger = logging.getLogger(__name__)


class DiagnosticGovernor:
    """Controlador central de tasa y concurrencia para diagnósticos sobre routers y abonados."""

    CACHE_TTL_SECONDS: int = 15
    MAX_CONCURRENT_PER_ROUTER: int = 3
    MAX_PER_MINUTE_PER_ROUTER: int = 30
    MAX_PER_MINUTE_PER_USER: int = 60
    CIRCUIT_BREAKER_FAILURES_THRESHOLD: int = 3
    CIRCUIT_BREAKER_COOLDOWN_SECONDS: int = 30

    @classmethod
    async def get_cached_ping(cls, tenant_id: uuid.UUID, device_id: uuid.UUID) -> Optional[dict[str, Any]]:
        """Recupera el resultado de un diagnóstico reciente desde la caché de KeyDB si existe."""
        try:
            redis = get_redis_client()
            cache_key = f"rg:{tenant_id}:diag:cache:{device_id}"
            raw = await redis.get(cache_key)
            if not raw:
                return None

            ttl = await redis.ttl(cache_key)
            ttl_remaining = max(1, ttl) if ttl and ttl > 0 else cls.CACHE_TTL_SECONDS
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                return None
            data = cast(dict[str, Any], parsed)
            data["is_cached"] = True
            data["cache_ttl_remaining"] = ttl_remaining
            return data
        except Exception as e:
            logger.debug(f"Aviso al consultar caché diagnóstica para {device_id}: {e}")
            return None

    @classmethod
    async def set_cached_ping(
        cls,
        tenant_id: uuid.UUID,
        device_id: uuid.UUID,
        data: dict[str, Any],
        ttl_seconds: int = 15,
    ) -> None:
        """Almacena el resultado de un diagnóstico en KeyDB con TTL corto."""
        try:
            redis = get_redis_client()
            cache_key = f"rg:{tenant_id}:diag:cache:{device_id}"
            payload = {
                "device_id": str(data.get("device_id")),
                "assigned_ipv4": data.get("assigned_ipv4"),
                "last_reachability_status": data.get("last_reachability_status"),
                "ping_latency_ms": str(data.get("ping_latency_ms"))
                if data.get("ping_latency_ms") is not None
                else None,
                "packet_loss_pct": str(data.get("packet_loss_pct"))
                if data.get("packet_loss_pct") is not None
                else None,
                "message": data.get("message"),
            }
            await redis.set(cache_key, json.dumps(payload), ex=ttl_seconds)
        except Exception as e:
            logger.debug(f"Aviso al almacenar en caché diagnóstica para {device_id}: {e}")

    @classmethod
    async def invalidate_cached_ping(cls, tenant_id: uuid.UUID, device_id: uuid.UUID) -> None:
        """Invalida la caché de diagnóstico previo para forzar una prueba inmediata (orden de NOC)."""
        try:
            redis = get_redis_client()
            cache_key = f"rg:{tenant_id}:diag:cache:{device_id}"
            await redis.delete(cache_key)
        except Exception as e:
            logger.debug(f"Aviso al invalidar caché diagnóstica para {device_id}: {e}")

    _INCR_EXPIRE_LUA = (
        "local cur = redis.call('INCR', KEYS[1]) "
        "if tonumber(cur) == 1 or redis.call('TTL', KEYS[1]) == -1 then "
        "redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1])) end "
        "return cur"
    )

    @classmethod
    async def _atomic_incr_with_ttl(cls, redis: Any, key: str, ttl_seconds: int) -> int:
        """Incrementa un contador y garantiza TTL atómico mediante script Lua en Redis/KeyDB."""
        if getattr(type(redis), "__module__", "").startswith("redis.") and hasattr(redis, "register_script"):
            script_fn = redis.register_script(cls._INCR_EXPIRE_LUA)
            res = await script_fn(keys=[key], args=[ttl_seconds])
            return int(res)
        val = int(await redis.incr(key))
        needs_ttl = val == 1
        if not needs_ttl and hasattr(redis, "ttl"):
            raw_ttl = await redis.ttl(key)
            if isinstance(raw_ttl, int) and raw_ttl == -1:
                needs_ttl = True
        if needs_ttl:
            await redis.expire(key, ttl_seconds)
        return val

    @classmethod
    async def check_user_rate_limit(cls, tenant_id: uuid.UUID, user_id: uuid.UUID) -> None:
        """Verifica que el usuario no exceda la tasa de diagnósticos permitida por minuto (fail-closed)."""
        try:
            redis = get_redis_client()
            key = f"rg:{tenant_id}:diag:rate:user:{user_id}"
            count = await cls._atomic_incr_with_ttl(redis, key, 60)
            if count > cls.MAX_PER_MINUTE_PER_USER:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Límite de solicitudes de diagnóstico excedido (máximo 60 por minuto). Reintente en un momento.",
                )
        except HTTPException:
            raise
        except Exception as e:
            logger.warning(f"Error crítico en verificación de rate limit de usuario (fail-closed): {e}")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Control de tasa de diagnósticos temporalmente no disponible.",
            ) from e

    @classmethod
    @asynccontextmanager
    async def acquire_router_slot(cls, tenant_id: uuid.UUID, router_id: uuid.UUID) -> AsyncGenerator[None, None]:
        """Adquiere un slot de concurrencia para el router MikroTik asegurando fail-closed ante fallos de KeyDB."""
        try:
            redis = get_redis_client()
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Control de concurrencia de diagnósticos temporalmente no disponible.",
            ) from e
        cb_key = f"rg:{tenant_id}:diag:cb:{router_id}"
        rate_key = f"rg:{tenant_id}:diag:rate:router:{router_id}"
        inflight_key = f"rg:{tenant_id}:diag:inflight:{router_id}"

        # 1. Comprobar Circuit Breaker
        try:
            cb_val = await redis.get(cb_key)
            if cb_val in ("OPEN", b"OPEN"):
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Circuito de diagnóstico abierto: el router MikroTik presentó fallas recientes. Enfriamiento activo por 30s.",
                )
        except HTTPException:
            raise
        except Exception as e:
            logger.warning(f"Error consultando circuit breaker (fail-closed): {e}")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Control de circuito de diagnósticos temporalmente no disponible.",
            ) from e

        # 2. Comprobar tasa por minuto en el router
        try:
            r_count = await cls._atomic_incr_with_ttl(redis, rate_key, 60)
            if r_count > cls.MAX_PER_MINUTE_PER_ROUTER:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="El router MikroTik ha alcanzado el límite de 30 diagnósticos por minuto para proteger su CPU.",
                )
        except HTTPException:
            raise
        except Exception as e:
            logger.warning(f"Error verificando tasa por router (fail-closed): {e}")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Control de tasa de router temporalmente no disponible.",
            ) from e

        # 3. Adquirir semáforo de concurrencia in-flight
        acquired = False
        try:
            inflight = await cls._atomic_incr_with_ttl(redis, inflight_key, 30)
            if inflight > cls.MAX_CONCURRENT_PER_ROUTER:
                await cls._release_inflight_slot(redis, inflight_key)
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="El router MikroTik se encuentra atendiendo diagnósticos concurrentes (máximo 3 en paralelo). Reintente en breve.",
                )
            acquired = True
        except HTTPException:
            raise
        except Exception as e:
            logger.warning(f"Error en semáforo in-flight (fail-closed): {e}")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Control de concurrencia de router temporalmente no disponible.",
            ) from e

        try:
            yield
        finally:
            if acquired:
                try:
                    await cls._release_inflight_slot(redis, inflight_key)
                except Exception as e:
                    logger.debug(f"Error liberando slot in-flight: {e}")

    @staticmethod
    async def _release_inflight_slot(redis: Any, inflight_key: str) -> None:
        """Libera de forma atómica y acotada (nunca negativa) un slot in-flight en KeyDB."""
        lua_release = (
            "local cur = tonumber(redis.call('GET', KEYS[1]) or '0') "
            "if cur <= 1 then redis.call('DEL', KEYS[1]) return 0 end "
            "return redis.call('DECR', KEYS[1])"
        )
        if getattr(type(redis), "__module__", "").startswith("redis.") and hasattr(redis, "register_script"):
            try:
                script_fn = redis.register_script(lua_release)
                res = await script_fn(keys=[inflight_key])
                if isinstance(res, int):
                    return
            except (AttributeError, NotImplementedError, TypeError):
                pass
        raw_val = await redis.get(inflight_key)
        if raw_val is None:
            return
        try:
            current = int(raw_val)
        except (TypeError, ValueError):
            current = 0
        if current <= 1:
            if hasattr(redis, "delete"):
                await redis.delete(inflight_key)
            return
        new_val = await redis.decr(inflight_key)
        if isinstance(new_val, int) and new_val <= 0 and hasattr(redis, "delete"):
            await redis.delete(inflight_key)

    @classmethod
    async def record_router_failure(cls, tenant_id: uuid.UUID, router_id: uuid.UUID) -> None:
        """Registra un fallo o timeout contra el router y activa el Circuit Breaker si se supera el umbral."""
        try:
            redis = get_redis_client()
            fail_key = f"rg:{tenant_id}:diag:fail:{router_id}"
            fails = await cls._atomic_incr_with_ttl(redis, fail_key, 60)
            if fails >= cls.CIRCUIT_BREAKER_FAILURES_THRESHOLD:
                cb_key = f"rg:{tenant_id}:diag:cb:{router_id}"
                await redis.set(cb_key, "OPEN", ex=cls.CIRCUIT_BREAKER_COOLDOWN_SECONDS)
                logger.warning(f"Circuit Breaker ACTIVADO para router {router_id} tras {fails} fallas consecutivas.")
        except Exception as e:
            logger.debug(f"Error registrando falla de router: {e}")

    @classmethod
    async def record_router_success(cls, tenant_id: uuid.UUID, router_id: uuid.UUID) -> None:
        """Limpia el contador de fallas ante una ejecución exitosa."""
        try:
            redis = get_redis_client()
            fail_key = f"rg:{tenant_id}:diag:fail:{router_id}"
            cb_key = f"rg:{tenant_id}:diag:cb:{router_id}"
            await redis.delete(fail_key, cb_key)
        except Exception as e:
            logger.debug(f"Error limpiando fallas de router: {e}")

    @classmethod
    async def check_root_cause_router_health(
        cls,
        tenant_id: uuid.UUID,
        router_id: uuid.UUID,
        router_name: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """Verifica si el router padre se encuentra caído o en estado Circuit Breaker abierto.
        Si está caído, retorna el contexto de Causa Raíz para suprimir diagnósticos inútiles."""
        try:
            redis = get_redis_client()
            cb_key = f"rg:{tenant_id}:diag:cb:{router_id}"
            cb_val = await redis.get(cb_key)
            if cb_val in ("OPEN", b"OPEN"):
                name = router_name or str(router_id)
                return {
                    "root_cause": "ROUTER_DOWN",
                    "root_cause_device_name": name,
                    "message": (
                        f"Diagnóstico omitido: El router de cabecera '{name}' se encuentra inalcanzable "
                        "o sin energía. Los abonados asociados están afectados por esta contingencia."
                    ),
                }
            return None
        except Exception as e:
            logger.debug(f"Aviso en verificación de Causa Raíz de router {router_id}: {e}")
            return None

    @classmethod
    async def acquire_device_operational_lock(
        cls,
        tenant_id: uuid.UUID,
        device_id: uuid.UUID,
        technician_id: str,
        technician_name: str,
        action: str = "DIAGNOSTICO_ACTIVO",
        ttl_seconds: int = 600,
    ) -> dict[str, Any]:
        """Adquiere o renueva la cerradura operativa efímera en KeyDB para un abonado (TTL 10m)."""
        try:
            redis = get_redis_client()
            lock_key = f"rg:{tenant_id}:device:lock:{device_id}"
            from datetime import datetime, timezone

            now_iso = datetime.now(timezone.utc).isoformat()
            payload = {
                "technician_id": str(technician_id),
                "technician_name": str(technician_name),
                "action": action,
                "locked_at": now_iso,
            }
            await redis.set(lock_key, json.dumps(payload), ex=ttl_seconds)
            return payload
        except Exception as e:
            logger.debug(f"Aviso registrando operational lock para {device_id}: {e}")
            return {}

    @classmethod
    async def get_device_operational_lock(
        cls,
        tenant_id: uuid.UUID,
        device_id: uuid.UUID,
        current_user_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Verifica si existe un técnico trabajando activamente sobre este abonado."""
        try:
            redis = get_redis_client()
            lock_key = f"rg:{tenant_id}:device:lock:{device_id}"
            raw = await redis.get(lock_key)
            if not raw:
                return {"is_locked": False}
            data = json.loads(raw)
            tech_id = str(data.get("technician_id", ""))
            is_other = (current_user_id is not None) and (tech_id != str(current_user_id))

            locked_at_str = data.get("locked_at")
            minutes_ago = 0
            if locked_at_str:
                try:
                    from datetime import datetime, timezone

                    dt = datetime.fromisoformat(locked_at_str)
                    minutes_ago = max(0, int((datetime.now(timezone.utc) - dt).total_seconds() // 60))
                except (ValueError, TypeError) as exc:
                    logger.debug("Timestamp locked_at inválido en lock diagnóstico (%s): %s", locked_at_str, exc)

            return {
                "is_locked": True,
                "is_locked_by_other": is_other,
                "technician_id": tech_id,
                "technician_name": data.get("technician_name", "Otro técnico"),
                "action": data.get("action", "ATENCION"),
                "locked_at": locked_at_str,
                "minutes_ago": minutes_ago,
                "message": f"En atención: {data.get('technician_name')} está trabajando en este servicio (hace {minutes_ago}m).",
            }
        except Exception as e:
            logger.debug(f"Aviso consultando operational lock para {device_id}: {e}")
            return {"is_locked": False}
