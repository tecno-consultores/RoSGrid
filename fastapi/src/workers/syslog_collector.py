# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import asyncio
import ipaddress
import json
import logging
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any, cast

from src.core.config import is_dev_environment
from src.core.ssrf import extract_host_from_target
from src.redis_layer.client import get_redis_client
from src.schemas.syslog import SyslogEvent

logger = logging.getLogger(__name__)

SYSLOG_RINGBUFFER_MAXLEN = 500
SYSLOG_KEY_TTL_SECONDS = 86400  # 24 horas de auto-limpieza en RAM ante inactividad
SYSLOG_MAX_DATAGRAM_BYTES = 2048  # Límite estricto por datagrama UDP para proteger KeyDB volatile-lru (REQ-010)
_SYSLOG_MAX_CONCURRENT_TASKS = 64
_SYSLOG_TASK_SEMAPHORE = asyncio.Semaphore(_SYSLOG_MAX_CONCURRENT_TASKS)
_ROUTER_DISPLAY_NAMES: dict[uuid.UUID, str] = {}
_TENANT_NAT_WHITELISTS: dict[uuid.UUID, tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]] = {}

CRITICAL_PATTERNS = [
    re.compile(r"interface,warning.*link down", re.IGNORECASE),
    re.compile(r"route,bgp,warning.*state changed", re.IGNORECASE),
    re.compile(r"system,error,critical.*login failure", re.IGNORECASE),
    re.compile(r"dhcp,critical.*exhausted", re.IGNORECASE),
    re.compile(r"system,critical.*out of memory", re.IGNORECASE),
]


BSD_SYSLOG_PATTERN = re.compile(
    r"^(?:<(?P<pri>\d+)>)?\s*"
    r"(?:(?P<bsd_time>[A-Z][a-z]{2}\s+\d+\s+\d+:\d+:\d+)\s+)?"
    r"(?:(?P<host>[^\s:,]+)\s+)?"
    r"(?:(?P<topics>[a-zA-Z0-9_\-]+(?:,[a-zA-Z0-9_\-]+)+)[:\s]+)?"
    r"(?P<msg>.*)$"
)


def parse_syslog_message(raw_text: str) -> SyslogEvent:
    """Parsea un mensaje Syslog estilo BSD emitido por MikroTik RouterOS v7 acotado a <= 2048 bytes (REQ-010)."""
    bounded_bytes = raw_text.encode("utf-8", errors="replace")[:SYSLOG_MAX_DATAGRAM_BYTES]
    clean = bounded_bytes.decode("utf-8", errors="ignore").strip()
    m = BSD_SYSLOG_PATTERN.match(clean)
    if m:
        pri = int(m.group("pri")) if m.group("pri") else 13
        topics = m.group("topics") or ""
        message = m.group("msg") or clean
    else:
        match_pri = re.match(r"^<(\d+)>?(.*)$", clean)
        pri = int(match_pri.group(1)) if match_pri else 13
        message = match_pri.group(2).strip() if match_pri else clean
        topics = ""

    severity_code = pri & 0x07
    facility_code = pri >> 3

    severity_map = {
        0: "emergency",
        1: "alert",
        2: "critical",
        3: "error",
        4: "warning",
        5: "notice",
        6: "info",
        7: "debug",
    }
    severity = severity_map.get(severity_code, "info")

    if not topics:
        msg_lower = message.lower()
        if "logged in" in msg_lower or "logged out" in msg_lower:
            topics = "system,info,account"
        elif "filter rule" in msg_lower or "firewall" in msg_lower:
            topics = "system,info"
        elif "link down" in msg_lower or "link up" in msg_lower:
            topics = "interface,warning"
        elif "bgp" in msg_lower:
            topics = "route,bgp"
        elif "ospf" in msg_lower:
            topics = "route,ospf"
        elif "dhcp" in msg_lower:
            topics = "dhcp"

    is_critical = any(p.search(clean) for p in CRITICAL_PATTERNS) or severity_code <= 2

    return SyslogEvent(
        timestamp=datetime.now(timezone.utc),
        facility=f"local{facility_code}" if facility_code >= 16 else "daemon",
        severity=severity,
        topics=topics,
        message=message,
        is_critical=is_critical,
        raw=clean,
    )


async def _increment_syslog_critical_counter(redis: Any, tenant_id: uuid.UUID, router_id: uuid.UUID) -> None:
    """Incrementa el contador de eventos críticos Syslog en rg:{tenant_id}:router:{router_id}:syslog_stats."""
    stats_key = f"rg:{tenant_id}:router:{router_id}:syslog_stats"
    if hasattr(redis, "hincrby"):
        await redis.hincrby(stats_key, "syslog_critical_events_total", 1)
    else:
        cur_raw = await redis.hget(stats_key, "syslog_critical_events_total")
        cur_val = int(cur_raw) if cur_raw is not None else 0
        await redis.hset(stats_key, "syslog_critical_events_total", str(cur_val + 1))
    await redis.expire(stats_key, SYSLOG_KEY_TTL_SECONDS)


async def push_event_to_ringbuffer(
    tenant_id: uuid.UUID,
    router_id: uuid.UUID,
    event: SyslogEvent,
    *,
    router_display_name: str | None = None,
) -> None:
    """Inserta el evento en el RingBuffer en memoria de KeyDB con límite estricto de 500 elementos."""
    async with _SYSLOG_TASK_SEMAPHORE:
        try:
            redis = get_redis_client()
            key = f"rg:{tenant_id}:router:{router_id}:syslog:ring"
            active_key = f"rg:{tenant_id}:router:{router_id}:syslog:active"
            conf_key = f"rg:{tenant_id}:router:{router_id}:syslog:configured"
            payload = event.model_dump_json()

            pipeline = redis.pipeline()
            pipeline.lpush(key, payload)
            pipeline.ltrim(key, 0, SYSLOG_RINGBUFFER_MAXLEN - 1)
            pipeline.expire(key, SYSLOG_KEY_TTL_SECONDS)
            pipeline.set(active_key, "1", ex=3600)
            pipeline.set(conf_key, "1", ex=86400)
            pipeline.set(f"rg:{tenant_id}:router:{router_id}:syslog:heartbeat", "1", ex=90)

            if event.is_critical:
                resolved_name = (
                    router_display_name or _ROUTER_DISPLAY_NAMES.get(router_id) or f"Router-{str(router_id)[:8]}"
                ).strip()
                ts_iso = event.timestamp.isoformat()
                inner_alert = {
                    "event_name": "SYSLOG_CRITICAL_EVENT",
                    "tenant_id": str(tenant_id),
                    "router_id": str(router_id),
                    "router_display_name": resolved_name,
                    "severity": event.severity,
                    "message": event.message,
                    "operational_status": "DEGRADED",
                    "timestamp_iso": ts_iso,
                }
                alert_payload = json.dumps(
                    {
                        "type": "SYSLOG_CRITICAL_EVENT",
                        "tenant_id": str(tenant_id),
                        "router_id": str(router_id),
                        "timestamp": ts_iso,
                        "payload": dict(inner_alert),
                        **inner_alert,
                    }
                )
                pipeline.publish(f"rg:pubsub:alerts:{tenant_id}", alert_payload)

            await pipeline.execute()
            if event.is_critical:
                await _increment_syslog_critical_counter(redis, tenant_id, router_id)
        except Exception as exc:
            logger.warning("Fallo al escribir Syslog en RingBuffer KeyDB: %s", exc)


async def get_router_syslog_events(
    tenant_id: uuid.UUID,
    router_id: uuid.UUID,
    limit: int = 30,
) -> list[SyslogEvent]:
    """Recupera los últimos N eventos Syslog almacenados en el RingBuffer de KeyDB."""
    try:
        redis = get_redis_client()
        key = f"rg:{tenant_id}:router:{router_id}:syslog:ring"
        raw_items = await redis.lrange(key, 0, max(0, limit - 1))
        return [SyslogEvent.model_validate_json(item) for item in raw_items]
    except Exception as exc:
        logger.warning("Fallo al consultar Syslog RingBuffer de KeyDB: %s", exc)
        return []


class SyslogUdpProtocol(asyncio.DatagramProtocol):
    """Protocolo UDP asíncrono para ingesta de eventos Syslog en puerto no privilegiado."""

    def __init__(
        self,
        ip_router_map: dict[str, tuple[uuid.UUID, uuid.UUID]],
        name_router_map: dict[str, tuple[uuid.UUID, uuid.UUID]] | None = None,
        ip_tenant_map: dict[tuple[str, uuid.UUID], uuid.UUID] | None = None,
        router_name_map: dict[uuid.UUID, str] | None = None,
        tenant_nat_whitelist: dict[uuid.UUID, tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]] | None = None,
    ) -> None:
        self.ip_router_map = ip_router_map
        self.name_router_map = name_router_map or {}
        self.ip_tenant_map = ip_tenant_map if ip_tenant_map is not None else self._build_ip_tenant_index(ip_router_map)
        self.router_name_map = router_name_map if router_name_map is not None else _ROUTER_DISPLAY_NAMES
        self.tenant_nat_whitelist = tenant_nat_whitelist if tenant_nat_whitelist is not None else _TENANT_NAT_WHITELISTS
        self.transport: asyncio.DatagramTransport | None = None
        self._bg_tasks: set[asyncio.Task[None]] = set()

    @staticmethod
    def _build_ip_tenant_index(
        ip_map: dict[str, tuple[uuid.UUID, uuid.UUID]],
    ) -> dict[tuple[str, uuid.UUID], uuid.UUID]:
        return {(ip, tid): rid for ip, (tid, rid) in ip_map.items()}

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = cast(asyncio.DatagramTransport, transport)

    _DOCKER_BRIDGE_NETWORK = ipaddress.ip_network("172.16.0.0/12")

    @classmethod
    def _is_docker_bridge_ip(cls, src_ip: str) -> bool:
        try:
            return ipaddress.ip_address(src_ip) in cls._DOCKER_BRIDGE_NETWORK
        except ValueError:
            return False

    def _is_ip_in_tenant_nat_whitelist(self, src_ip: str, tenant_id: uuid.UUID) -> bool:
        nets = self.tenant_nat_whitelist.get(tenant_id, ())
        if not nets:
            return False
        try:
            ip_obj = ipaddress.ip_address(src_ip)
        except ValueError:
            return False
        return any(ip_obj in net for net in nets)

    def _is_authorized_for_tenant(self, src_ip: str, tenant_id: uuid.UUID) -> bool:
        if (src_ip, tenant_id) in self.ip_tenant_map or self._is_ip_in_tenant_nat_whitelist(src_ip, tenant_id):
            return True
        return is_dev_environment() and (src_ip in ("127.0.0.1", "::1") or self._is_docker_bridge_ip(src_ip))

    def _resolve_target(self, src_ip: str, clean: str) -> tuple[uuid.UUID, uuid.UUID] | None:
        """Resuelve (tenant_id, router_id) exigiendo IP real o whitelist NAT explícita por tenant."""
        mapping = self.ip_router_map.get(src_ip)
        if mapping:
            return mapping
        if not self.name_router_map:
            return None
        for token in re.findall(r"[a-zA-Z0-9_\-\.]+", clean[:150]):
            candidate = self.name_router_map.get(token.lower())
            if candidate is not None and self._is_authorized_for_tenant(src_ip, candidate[0]):
                return candidate
        return None

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        src_ip = addr[0]
        bounded_data = data[:SYSLOG_MAX_DATAGRAM_BYTES]
        clean = bounded_data.decode("utf-8", errors="replace").strip()
        mapping = self._resolve_target(src_ip, clean)
        if not mapping:
            logger.debug("Descarte Syslog: no se encontró mapeo único para origen %s: %s", src_ip, clean[:80])
            return

        if not hasattr(self, "_bg_tasks"):
            self._bg_tasks = set()
        if len(self._bg_tasks) >= _SYSLOG_MAX_CONCURRENT_TASKS:
            logger.warning(
                "Saturación de cola Syslog UDP (%d tareas activas); descartando paquete", len(self._bg_tasks)
            )
            return

        tenant_id, router_id = mapping
        try:
            event = parse_syslog_message(clean)
            r_name = self.router_name_map.get(router_id)
            coro = (
                push_event_to_ringbuffer(tenant_id, router_id, event, router_display_name=r_name)
                if r_name
                else push_event_to_ringbuffer(tenant_id, router_id, event)
            )
            task = asyncio.create_task(coro)
            self._bg_tasks.add(task)
            task.add_done_callback(self._bg_tasks.discard)
        except Exception as exc:
            logger.debug("Error procesando datagrama Syslog de %s: %s", src_ip, exc)


def _extract_row_fields(row: Any) -> tuple[uuid.UUID, uuid.UUID, str, str | None, str | None] | None:
    if len(row) >= 5:
        return row[0], row[1], str(row[2] or ""), row[3], row[4]
    if len(row) >= 3:
        return row[0], row[1], str(row[2] or ""), None, None
    return None


def _index_syslog_row(
    row_fields: tuple[uuid.UUID, uuid.UUID, str, str | None, str | None],
    ip_candidates: dict[str, dict[uuid.UUID, uuid.UUID]],
    name_candidates: dict[str, list[tuple[uuid.UUID, uuid.UUID]]],
) -> None:
    r_id, t_id, base_url, d_name, r_ident = row_fields
    resolved_display = (d_name or r_ident or "").strip()
    if resolved_display:
        _ROUTER_DISPLAY_NAMES[r_id] = resolved_display
    if base_url:
        clean = extract_host_from_target(base_url).split("%", 1)[0].strip()
        if clean:
            try:
                clean = str(ipaddress.ip_address(clean))
            except ValueError:
                pass
            ip_candidates.setdefault(clean, {})[t_id] = r_id
    for label in (d_name, r_ident):
        if label:
            name_candidates.setdefault(label.strip().lower(), []).append((t_id, r_id))


def _parse_tenant_cidr_tuple(
    cidrs_raw: Any,
) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    if not isinstance(cidrs_raw, list):
        return ()
    nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for c in cidrs_raw:
        try:
            nets.append(ipaddress.ip_network(str(c).strip(), strict=False))
        except ValueError:
            continue
    return tuple(nets)


def _load_tenant_nat_whitelists() -> dict[uuid.UUID, tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]]:
    """Parsea whitelists NAT explícitas por tenant desde ROSGRID_SYSLOG_TENANT_NAT_WHITELIST (JSON)."""
    raw_cfg = os.getenv("ROSGRID_SYSLOG_TENANT_NAT_WHITELIST", "").strip()
    if not raw_cfg:
        return {}
    try:
        parsed = json.loads(raw_cfg)
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        logger.debug("Configuración Syslog de tenant inválida (fallback dict vacío): %s", exc)
        return {}
    if not isinstance(parsed, dict):
        return {}
    out: dict[uuid.UUID, tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]] = {}
    for tid_raw, cidrs_raw in parsed.items():
        try:
            tid_uuid = uuid.UUID(str(tid_raw))
        except ValueError:
            continue
        nets = _parse_tenant_cidr_tuple(cidrs_raw)
        if nets:
            out[tid_uuid] = nets
    return out


async def load_router_syslog_maps() -> tuple[
    dict[str, tuple[uuid.UUID, uuid.UUID]],
    dict[str, tuple[uuid.UUID, uuid.UUID]],
]:
    """Consulta la BD indexando routers por (ip, tenant_id) y respetando Tenant.syslog_collector_enabled."""
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession

    from src.db.session import async_session_maker, set_tenant_context
    from src.models.core import Tenant, TenantStatusEnum
    from src.models.inventory import Router, RouterAdminStateEnum

    _TENANT_NAT_WHITELISTS.clear()
    _TENANT_NAT_WHITELISTS.update(_load_tenant_nat_whitelists())

    ip_candidates: dict[str, dict[uuid.UUID, uuid.UUID]] = {}
    name_candidates: dict[str, list[tuple[uuid.UUID, uuid.UUID]]] = {}
    try:
        async with async_session_maker() as session:
            if isinstance(session, AsyncSession):
                await set_tenant_context(session, None, is_superadmin=True)
            stmt = (
                select(
                    Router.id,
                    Router.tenant_id,
                    Router.api_base_url,
                    Router.display_name,
                    Router.ros_identity,
                )
                .join(Tenant, Router.tenant_id == Tenant.id)
                .where(
                    Router.admin_state != RouterAdminStateEnum.RETIRED,
                    Tenant.status == TenantStatusEnum.ACTIVE,
                    Tenant.syslog_collector_enabled.is_(True),
                )
            )
            rows = (await session.execute(stmt)).all()
            for row in rows:
                parsed = _extract_row_fields(row)
                if parsed is not None:
                    _index_syslog_row(parsed, ip_candidates, name_candidates)
    except Exception as exc:
        logger.warning("Fallo al sincronizar mapas de routers para Syslog: %s", exc)

    ip_map: dict[str, tuple[uuid.UUID, uuid.UUID]] = {}
    for ip, tenant_routers in ip_candidates.items():
        # Solo mapear IP sin ambigüedad cuando pertenece a un único tenant
        if len(tenant_routers) == 1:
            t_id, r_id = next(iter(tenant_routers.items()))
            ip_map[ip] = (t_id, r_id)

    name_map: dict[str, tuple[uuid.UUID, uuid.UUID]] = {}
    for name, targets in name_candidates.items():
        if len({t_id for t_id, _ in targets}) == 1:
            name_map[name] = targets[0]

    return ip_map, name_map


async def load_ip_router_map() -> dict[str, tuple[uuid.UUID, uuid.UUID]]:
    """Mantiene compatibilidad con suites de pruebas unitarias existentes."""
    ip_map, _ = await load_router_syslog_maps()
    return ip_map


def _refresh_protocol_maps(
    protocol: Any,
    new_ip_map: dict[str, tuple[uuid.UUID, uuid.UUID]],
    new_name_map: dict[str, tuple[uuid.UUID, uuid.UUID]],
) -> None:
    if not (protocol and hasattr(protocol, "ip_router_map")):
        return
    protocol.ip_router_map.clear()
    protocol.ip_router_map.update(new_ip_map)
    if hasattr(protocol, "name_router_map"):
        protocol.name_router_map.clear()
        protocol.name_router_map.update(new_name_map)
    if hasattr(protocol, "ip_tenant_map"):
        protocol.ip_tenant_map = SyslogUdpProtocol._build_ip_tenant_index(new_ip_map)
    if hasattr(protocol, "router_name_map"):
        protocol.router_name_map = dict(_ROUTER_DISPLAY_NAMES)
    if hasattr(protocol, "tenant_nat_whitelist"):
        protocol.tenant_nat_whitelist = dict(_TENANT_NAT_WHITELISTS)
    logger.debug("Mapas Syslog refrescados: %d IPs, %d nombres.", len(new_ip_map), len(new_name_map))


async def syslog_collector_worker_loop() -> None:
    """Worker en segundo plano que escucha datagramas UDP 5514 y refresca el mapa de enrutadores."""
    from src.core.config import settings

    port = getattr(settings, "ROSGRID_SYSLOG_PORT", 5514)
    logger.info("=== Iniciando Colector Syslog UDP en 0.0.0.0:%d ===", port)

    ip_map, name_map = await load_router_syslog_maps()
    loop = asyncio.get_running_loop()

    transport = None
    protocol = None
    try:
        transport, protocol = await loop.create_datagram_endpoint(
            lambda: SyslogUdpProtocol(ip_map, name_map),
            local_addr=("0.0.0.0", port),
        )
        logger.info(
            "Colector Syslog escuchando en UDP 0.0.0.0:%d con %d IP(s) y %d nombre(s) mapeado(s).",
            port,
            len(ip_map),
            len(name_map),
        )
    except Exception as exc:
        logger.error("Error al enlazar socket UDP 0.0.0.0:%d para Syslog: %s", port, exc)
        raise

    try:
        while True:
            await asyncio.sleep(60)
            new_ip_map, new_name_map = await load_router_syslog_maps()
            _refresh_protocol_maps(protocol, new_ip_map, new_name_map)
    except asyncio.CancelledError:
        logger.info("Cerrando listener Syslog UDP 0.0.0.0:%d...", port)
        raise
    finally:
        if transport and not transport.is_closing():
            transport.close()
