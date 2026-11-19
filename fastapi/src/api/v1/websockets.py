# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Endpoints WebSocket: Telemetría Efímera WinBox y Eventos Globales del Tenant con Kill-Switch."""

import asyncio
import inspect
import json
import logging
import uuid
from contextlib import suppress
from typing import Any
from urllib.parse import urlsplit

import jwt
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, WebSocketException
from sqlalchemy import select

from src.core.config import settings
from src.db.session import async_session_maker
from src.models.core import SystemRoleEnum, UserRouterPermission
from src.redis_layer.client import get_redis_client
from src.redis_layer.sessions import cancel_session_closing
from src.services.telemetry_multiplexer import (
    cancel_poller_task,
    ensure_poller_active,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ws/v1", tags=["WebSockets"])

_GLOBAL_ACCESS_ROLES = {
    SystemRoleEnum.SUPERADMIN_GLOBAL.value,
    SystemRoleEnum.TENANT_ADMIN.value,
    SystemRoleEnum.SUPERVISOR.value,
    SystemRoleEnum.INVENTORY_MANAGER.value,
    SystemRoleEnum.AUDITOR.value,
    SystemRoleEnum.NOC_MONITOR.value,
}


async def _verify_ws_origin(ws: WebSocket) -> None:
    """Valida la cabecera Origin contra la lista blanca configurada para mitigar CSWSH."""
    cors_origins = settings.cors_origins_list
    if cors_origins == ["*"] and settings.ROSGRID_ENV != "production":
        return

    origin: str | None = None
    if hasattr(ws, "headers") and hasattr(ws.headers, "get"):
        raw_o = ws.headers.get("origin")
        if isinstance(raw_o, str):
            origin = raw_o.strip()

    if not origin:
        if settings.ROSGRID_ENV == "production":
            await ws.close(code=4403, reason="Origen ausente en entorno de producción")
            raise WebSocketDisconnect(code=4403)
        return

    if "*" in cors_origins:
        if settings.ROSGRID_ENV == "production":
            host_hdr = ""
            if hasattr(ws, "headers") and hasattr(ws.headers, "get"):
                raw_h = ws.headers.get("host")
                if isinstance(raw_h, str):
                    host_hdr = raw_h.strip()
            if not host_hdr:
                await ws.close(code=4403, reason="Cabecera Host requerida en producción (CSWSH)")
                raise WebSocketDisconnect(code=4403)
            parsed_origin = urlsplit(origin)
            parsed_host = urlsplit(f"//{host_hdr}")
            if parsed_origin.hostname != parsed_host.hostname:
                await ws.close(code=4403, reason="Origen comodín no permitido en producción (CSWSH)")
                raise WebSocketDisconnect(code=4403)
        return

    if origin not in cors_origins:
        await ws.close(code=4403, reason="Origen no autorizado (CSWSH)")
        raise WebSocketDisconnect(code=4403)


async def _extract_ws_claims(ws: WebSocket) -> dict[str, Any]:
    token = ws.cookies.get("__Host-rg_at") or ws.cookies.get("rg_at")
    if not token:
        await ws.close(code=4401, reason="No autenticado (falta cookie de sesión)")
        raise WebSocketDisconnect(code=4401)

    try:
        payload = jwt.decode(token, settings.ROSGRID_JWT_SECRET_KEY, algorithms=["HS256"])
    except Exception as exc:
        logger.debug("Fallo al decodificar JWT en WebSocket: %s", exc)
        await ws.close(code=4401, reason="Token inválido o expirado")
        raise WebSocketDisconnect(code=4401) from exc

    tenant_id = payload.get("tid")
    session_id = payload.get("sid")
    role = payload.get("rol")
    scope = payload.get("scope")

    if role == SystemRoleEnum.SERVICE_ACCOUNT.value or scope == "mcp_only":
        await ws.close(code=1008, reason="Cuentas de servicio o tokens MCP no autorizados en WebSockets")
        raise WebSocketDisconnect(code=1008)

    if not tenant_id or not session_id:
        await ws.close(code=4401, reason="Token malformado")
        raise WebSocketDisconnect(code=4401)

    redis = get_redis_client()
    sess_alive = await redis.exists(f"rg:{tenant_id}:sess:{session_id}")
    if not sess_alive:
        await ws.close(code=4401, reason="Sesión revocada o expirada")
        raise WebSocketDisconnect(code=4401)

    await cancel_session_closing(str(tenant_id), str(session_id))

    return payload


async def _verify_ws_router_permission(claims: dict[str, Any], router_id: uuid.UUID) -> None:
    role = claims.get("rol")
    raw_tid = claims.get("tid")
    if not raw_tid:
        if role in _GLOBAL_ACCESS_ROLES or claims.get("all_r", False):
            return
        allowed_r_ids = [str(r) for r in claims.get("r_ids", [])]
        if str(router_id) not in allowed_r_ids:
            raise PermissionError("Permiso insuficiente para monitorear este router")
        return

    tenant_uuid = uuid.UUID(str(raw_tid))

    # Aislamiento multi-tenant estricto: Verificar que el router pertenezca al tenant del solicitante (salvo SUPERADMIN_GLOBAL)
    if role != SystemRoleEnum.SUPERADMIN_GLOBAL.value:
        from src.models.inventory import Router

        try:
            async with async_session_maker() as session:
                from sqlalchemy.ext.asyncio import AsyncSession

                from src.db.session import set_tenant_context

                if type(session) is AsyncSession:
                    await set_tenant_context(session, tenant_uuid, is_superadmin=False)
                stmt_r = select(Router.id).where(Router.id == router_id, Router.tenant_id == tenant_uuid)
                res_r = await session.execute(stmt_r)
                r_exists = res_r.scalar_one_or_none()
                if r_exists is None:
                    raise PermissionError("Router no encontrado en el tenant actual")
        except PermissionError:
            raise
        except Exception as exc:
            raise PermissionError("No se pudo verificar pertenencia de tenant del router en BD") from exc

    if role in _GLOBAL_ACCESS_ROLES or claims.get("all_r", False):
        return

    raw_sub = claims.get("sub")
    if not raw_sub:
        allowed_r_ids = [str(r) for r in claims.get("r_ids", [])]
        if str(router_id) not in allowed_r_ids:
            raise PermissionError("Permiso insuficiente para monitorear este router")
        return

    user_id = uuid.UUID(str(raw_sub))
    async with async_session_maker() as session:
        from sqlalchemy.ext.asyncio import AsyncSession

        from src.db.session import set_tenant_context

        if type(session) is AsyncSession:
            await set_tenant_context(session, tenant_uuid, is_superadmin=False)
        stmt = select(UserRouterPermission).where(
            UserRouterPermission.tenant_id == tenant_uuid,
            UserRouterPermission.user_id == user_id,
            UserRouterPermission.router_id == router_id,
            UserRouterPermission.can_read.is_(True),
        )
        perm = (await session.execute(stmt)).scalar_one_or_none()
        if not perm:
            raise PermissionError("Permiso insuficiente para monitorear este router")


def _classify_session_kill_event(ev: dict[str, Any], sid: str, uid: str) -> tuple[bool, bool]:
    """Determina si el evento es SESSION_KILLED y si aplica exactamente a la sesión/usuario actual."""
    ev_name = ev.get("event_name") or ev.get("event")
    if ev_name != "SESSION_KILLED":
        return False, False
    payload = ev.get("payload")
    p: dict[str, Any] = payload if isinstance(payload, dict) else ev
    if p.get("killed_by") == "SUPERADMIN_TENANT_SWITCH":
        return True, False
    target_sid = p.get("target_session_id")
    if target_sid:
        return True, str(target_sid) == str(sid)
    target_uid = p.get("target_user_id")
    if target_uid:
        return True, str(target_uid) == str(uid)
    return True, False


async def _handle_telemetry_msg(ws: WebSocket, channel: str, raw_data: str, sid: str, uid: str) -> bool:
    if "events" in channel:
        try:
            event = json.loads(raw_data)
            is_kill, is_target = _classify_session_kill_event(event, sid, uid)
            if is_kill and is_target:
                await ws.close(code=4401, reason="Sesión revocada por Kill-Switch")
                return False
        except Exception as exc:
            logger.debug("Error processing telemetry websocket event: %s", exc)
        return True

    await ws.send_text(raw_data)
    return True


async def _is_ws_session_alive(redis: Any, tenant_id: uuid.UUID, session_id: str) -> bool:
    """Revalida existencia de la sesión activa en Redis dentro del loop WebSocket (CC = 4)."""
    exists_fn = getattr(redis, "exists", None)
    if not callable(exists_fn):
        return True
    try:
        res = exists_fn(f"rg:{tenant_id}:sess:{session_id}")
        alive = await res if inspect.isawaitable(res) else res
    except Exception:
        return False
    return bool(alive)


async def _poll_ws_iteration(ws: WebSocket, redis: Any, tenant_id: uuid.UUID, session_id: str, tick: int) -> bool:
    if tick % 25 == 0 and not await _is_ws_session_alive(redis, tenant_id, session_id):
        await ws.close(code=4401, reason="Sesión expirada o revocada por Kill-Switch")
        return False
    return True


async def _watch_ws_disconnect(ws: WebSocket, disconnected: asyncio.Event) -> None:
    """Detecta desconexiones del cliente sin bloquear el bucle de suscripción Pub/Sub."""
    if not isinstance(ws, WebSocket):
        return
    try:
        while not disconnected.is_set():
            event = await ws.receive()
            if isinstance(event, dict) and event.get("type") == "websocket.disconnect":
                disconnected.set()
                return
    except (WebSocketDisconnect, RuntimeError):
        disconnected.set()


async def _cancel_task_quietly(task: asyncio.Task[None] | None) -> None:
    """Cancela una tarea auxiliar sin propagar CancelledError ni excepciones residuales."""
    if task is None:
        return
    task.cancel()
    with suppress(asyncio.CancelledError, Exception):
        await task


async def _close_ws_pubsub(pubsub: Any, *channels: str) -> None:
    """Desuscribe canales y libera siempre la conexión Pub/Sub hacia el pool."""
    with suppress(Exception):
        if channels:
            unsub_res = pubsub.unsubscribe(*channels)
            if inspect.isawaitable(unsub_res):
                await unsub_res
    with suppress(Exception):
        aclose_fn = getattr(pubsub, "aclose", None)
        close_fn = getattr(pubsub, "close", None)
        target_fn = (
            aclose_fn
            if callable(aclose_fn) and inspect.iscoroutinefunction(aclose_fn)
            else (close_fn if callable(close_fn) else aclose_fn)
        )
        if callable(target_fn):
            close_res = target_fn()
            if inspect.isawaitable(close_res):
                await close_res


async def _cleanup_telemetry_subscription(
    redis: Any,
    subs_key: str,
    sess_key: str,
    conn_id: str,
    tenant_id: uuid.UUID,
    router_id: uuid.UUID,
) -> None:
    """Limpia marcadores de suscripción del router en KeyDB al cerrar el WebSocket."""
    with suppress(Exception):
        await redis.srem(subs_key, conn_id)
        await redis.hdel(sess_key, "current_router_id")
        remaining = await redis.scard(subs_key)
        if remaining <= 0:
            cancel_poller_task(tenant_id, router_id)


async def _process_tenant_event_msg(ws: WebSocket, raw_str: str, session_id: str, user_id: str) -> bool:
    """Evalúa un evento global de tenant y verifica Kill-Switch antes de reenviarlo."""
    try:
        ev = json.loads(raw_str)
        is_kill, is_target = _classify_session_kill_event(ev, session_id, user_id)
        if is_kill:
            if is_target:
                await ws.send_text(raw_str)
                await ws.close(code=4401, reason="Sesión revocada por Kill-Switch")
                return False
            return True
    except Exception as exc:
        logger.debug("Error checking kill switch event: %s", exc)
    try:
        await ws.send_text(raw_str)
        return True
    except Exception:
        return False


@router.websocket("/routers/{router_id}/live-telemetry")
async def router_live_telemetry_ws(ws: WebSocket, router_id: uuid.UUID) -> None:
    """Canal WebSocket para telemetría efímera en vivo (estilo WinBox) con Cero Almacenamiento."""
    try:
        await _verify_ws_origin(ws)
        await ws.accept()
        claims = await _extract_ws_claims(ws)
    except WebSocketDisconnect:
        return
    try:
        await _verify_ws_router_permission(claims, router_id)
    except (PermissionError, WebSocketException):
        await ws.close(code=4403, reason="Sin permiso de lectura sobre este router")
        return

    tenant_id = uuid.UUID(claims["tid"])
    session_id = str(claims["sid"])
    user_id = str(claims["sub"])
    conn_id = str(uuid.uuid4())

    redis = get_redis_client()
    subs_key = f"rg:{tenant_id}:ws_subs:{router_id}"
    sess_key = f"rg:{tenant_id}:sess:{session_id}"
    telem_ch = f"rg:pubsub:telemetry:{tenant_id}:{router_id}"
    event_ch = f"rg:pubsub:events:{tenant_id}"

    await redis.hset(sess_key, "current_router_id", str(router_id))
    await redis.sadd(subs_key, conn_id)
    if hasattr(redis, "expire"):
        exp_res = redis.expire(subs_key, 3600)
        if inspect.isawaitable(exp_res):
            await exp_res
    ensure_poller_active(tenant_id, router_id)

    pubsub: Any = None
    disconnected = asyncio.Event()
    disconnect_task: asyncio.Task[None] | None = None

    try:
        pubsub = redis.pubsub()
        await pubsub.subscribe(telem_ch, event_ch)
        disconnect_task = asyncio.create_task(_watch_ws_disconnect(ws, disconnected))
        tick = 0
        while not disconnected.is_set():
            tick += 1
            if not await _poll_ws_iteration(ws, redis, tenant_id, session_id, tick):
                break
            msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.5)
            if disconnected.is_set():
                break
            if msg and msg.get("data"):
                raw_str = msg["data"] if isinstance(msg["data"], str) else msg["data"].decode("utf-8")
                keep_going = await _handle_telemetry_msg(ws, msg.get("channel", ""), raw_str, session_id, user_id)
                if not keep_going:
                    break
            await asyncio.sleep(0.01)
    except (WebSocketDisconnect, RuntimeError):
        logger.debug("WebSocket live-telemetry disconnected: conn=%s", conn_id)
    finally:
        await _cancel_task_quietly(disconnect_task)
        if pubsub is not None:
            await _close_ws_pubsub(pubsub, telem_ch, event_ch)
        await _cleanup_telemetry_subscription(redis, subs_key, sess_key, conn_id, tenant_id, router_id)


@router.websocket("/tenant/events")
async def tenant_events_ws(ws: WebSocket) -> None:
    """Canal WebSocket global para eventos NOC, progreso de tareas masivas y Kill-Switch."""
    try:
        await _verify_ws_origin(ws)
        await ws.accept()
        claims = await _extract_ws_claims(ws)
    except WebSocketDisconnect:
        return
    if not claims.get("tid"):
        await ws.close(code=4403, reason="Tenant context required")
        return

    tenant_id = uuid.UUID(claims["tid"])
    session_id = str(claims["sid"])
    user_id = str(claims["sub"])

    redis = get_redis_client()
    event_ch = f"rg:pubsub:events:{tenant_id}"
    pubsub: Any = None
    disconnected = asyncio.Event()
    disconnect_task: asyncio.Task[None] | None = None

    try:
        pubsub = redis.pubsub()
        await pubsub.subscribe(event_ch)
        disconnect_task = asyncio.create_task(_watch_ws_disconnect(ws, disconnected))
        tick = 0
        while not disconnected.is_set():
            tick += 1
            if not await _poll_ws_iteration(ws, redis, tenant_id, session_id, tick):
                break
            msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.5)
            if disconnected.is_set():
                break
            if msg and msg.get("data"):
                raw_str = msg["data"] if isinstance(msg["data"], str) else msg["data"].decode("utf-8")
                if not await _process_tenant_event_msg(ws, raw_str, session_id, user_id):
                    break
            await asyncio.sleep(0.01)
    except (WebSocketDisconnect, RuntimeError):
        logger.debug("WebSocket tenant_events disconnected: session=%s", session_id)
    finally:
        await _cancel_task_quietly(disconnect_task)
        if pubsub is not None:
            await _close_ws_pubsub(pubsub, event_ch)
