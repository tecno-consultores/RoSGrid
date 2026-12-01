# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Worker 2: Despachador Multi-Canal de Alertas (Telegram, SMTP, Webhook firmado y Wallboard NOC)."""

import asyncio
import hashlib
import hmac
import html
import json
import logging
import re
import smtplib
import ssl
import uuid
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime
from email.message import EmailMessage
from typing import Any, cast

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import is_dev_environment, settings
from src.core.crypto import decrypt_aes_gcm
from src.core.ssrf import (
    is_safe_outbound_url,
    is_safe_outbound_url_async,
    is_safe_smtp_target,
)
from src.db.session import async_session_maker, set_tenant_context
from src.models.core import Tenant, TenantStatusEnum
from src.models.operations import AlertChannelTypeEnum, NotificationChannel
from src.redis_layer.client import get_redis_client

logger = logging.getLogger(__name__)

_EVENT_SUBSCRIPTION_ALIASES: dict[str, frozenset[str]] = {
    "ROUTER_DOWN": frozenset({"ROUTER_DOWN", "ROUTER_OFFLINE"}),
    "ROUTER_OFFLINE": frozenset({"ROUTER_DOWN", "ROUTER_OFFLINE"}),
    "ROUTER_UP": frozenset({"ROUTER_UP", "ROUTER_ONLINE"}),
    "ROUTER_ONLINE": frozenset({"ROUTER_UP", "ROUTER_ONLINE"}),
    "HIGH_CPU": frozenset({"HIGH_CPU", "DEGRADED_HIGH_LOAD"}),
    "DEGRADED_HIGH_LOAD": frozenset({"HIGH_CPU", "DEGRADED_HIGH_LOAD"}),
    "CPU_RECOVERED": frozenset({"CPU_RECOVERED", "HIGH_CPU", "DEGRADED_HIGH_LOAD"}),
    "SSL_MISMATCH": frozenset({"SSL_MISMATCH"}),
}


def _is_channel_subscribed_to_event(event_name: str, subscribed_events: list[str] | set[str]) -> bool:
    """Evalúa coincidencia de suscripción considerando alias homologados de eventos (CC = 3)."""
    if not event_name or not subscribed_events:
        return False
    accepted = _EVENT_SUBSCRIPTION_ALIASES.get(event_name, frozenset({event_name}))
    return bool(accepted.intersection(subscribed_events))


def _format_cpu_detail_line(alert: dict[str, Any], *, html_mode: bool = False) -> str:
    cpu_val = alert.get("cpu_load_pct")
    if cpu_val is None:
        return ""
    thr_val = alert.get("cpu_threshold_pct")
    suffix = f" (umbral: {html.escape(str(thr_val))}%)" if thr_val is not None else ""
    if html_mode:
        return f"• <b>CPU:</b> {html.escape(str(cpu_val))}%{suffix}\n"
    plain_suffix = f" (umbral: {thr_val}%)" if thr_val is not None else ""
    return f"CPU: {cpu_val}%{plain_suffix}"


def _decrypt_config(tenant_id: uuid.UUID, ch: NotificationChannel) -> dict[str, Any]:
    aad = f"{tenant_id}:{ch.id}".encode()
    raw = decrypt_aes_gcm(ch.config_ciphertext, ch.config_iv, ch.config_tag, aad)
    return cast(dict[str, Any], json.loads(raw.decode("utf-8")))


def _redact_secret_urls(message: str) -> str:
    """Enmascara tokens de bots de Telegram o secretos en URLs antes de registrar en logs."""
    sanitized = re.sub(r"bot[0-9A-Za-z_:\-]+", "bot***", message)
    return re.sub(r"([?&](?:token|key|secret)=)[^&\s]+", r"\1***", sanitized, flags=re.IGNORECASE)


async def _dispatch_telegram(config: dict[str, Any], alert: dict[str, Any]) -> None:
    bot_token = config.get("bot_token")
    chat_id = config.get("chat_id")
    if not bot_token or not chat_id:
        return

    custom_msg = alert.get("custom_message")
    if custom_msg:
        esc_msg = html.escape(str(custom_msg))
        esc_ch = html.escape(str(alert.get("channel_name", "Telegram")))
        esc_time = html.escape(str(alert.get("timestamp_iso", "")))
        text = (
            f"🚨 <b>Prueba de Alerta RoSGrid</b>\n"
            f"• <b>Mensaje:</b> {esc_msg}\n"
            f"• <b>Canal:</b> {esc_ch}\n"
            f"• <b>Hora:</b> {esc_time}"
        )
    else:
        esc_ev = html.escape(_resolve_alert_event_name(alert))
        esc_r = html.escape(str(alert.get("router_display_name", "")))
        esc_st = html.escape(str(alert.get("operational_status", "")))
        esc_time = html.escape(str(alert.get("timestamp_iso", "")))
        cpu_line = _format_cpu_detail_line(alert, html_mode=True)
        text = (
            f"🚨 <b>Alerta RoSGrid</b>\n"
            f"• <b>Evento:</b> <code>{esc_ev}</code>\n"
            f"• <b>Router:</b> {esc_r}\n"
            f"• <b>Estado:</b> {esc_st}\n"
            f"{cpu_line}"
            f"• <b>Hora:</b> {esc_time}"
        )
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"})
            if hasattr(resp, "raise_for_status") and callable(resp.raise_for_status):
                status_res = resp.raise_for_status()
                if asyncio.iscoroutine(status_res):
                    await status_res
    except httpx.HTTPError as exc:
        raise RuntimeError(_redact_secret_urls(str(exc))) from None


def _resolve_smtp_recipients(config: dict[str, Any]) -> list[str]:
    """Extrae la lista de destinatarios desde 'to_emails', 'to_addresses' o fallback a 'from_email'/'smtp_user'."""
    raw_to = config.get("to_emails") or config.get("to_addresses") or []
    if isinstance(raw_to, str):
        recipients = [addr.strip() for addr in raw_to.split(",") if addr.strip()]
    elif isinstance(raw_to, list):
        recipients = [str(addr).strip() for addr in raw_to if str(addr).strip()]
    else:
        recipients = []
    if not recipients:
        fallback = str(config.get("from_email") or config.get("smtp_user") or "").strip()
        if "@" in fallback:
            recipients = [fallback]
    return recipients


def _dispatch_smtp_sync(config: dict[str, Any], alert: dict[str, Any]) -> None:
    host = str(config.get("smtp_host") or "localhost").strip()
    port = int(config.get("smtp_port") or 587)
    user = str(config.get("smtp_user") or "").strip()
    pwd = str(config.get("smtp_password") or "")
    from_addr = str(config.get("from_email") or user or "noreply@rosgrid.local").strip()
    to_addrs = _resolve_smtp_recipients(config)

    if not to_addrs:
        raise ValueError("No se especificaron destinatarios de correo ('to_emails').")
    if not is_safe_smtp_target(host, port, allow_localhost_fallback=is_dev_environment()):
        raise ValueError("Destino o puerto SMTP bloqueado por política de seguridad Anti-SSRF.")

    if "gmail.com" in host.lower() or "googlemail.com" in host.lower():
        pwd_no_spaces = pwd.replace(" ", "")
        if len(pwd_no_spaces) == 16:
            pwd = pwd_no_spaces

    msg = EmailMessage()
    custom_msg = alert.get("custom_message")
    event_name = _resolve_alert_event_name(alert)
    msg["Subject"] = (
        f"[RoSGrid] Prueba de Canal SMTP: {alert.get('channel_name', 'NOC')}"
        if custom_msg
        else f"[RoSGrid] Alerta: {event_name} - {alert.get('router_display_name')}"
    )
    msg["From"] = from_addr
    msg["To"] = ", ".join(to_addrs)
    body_lines = [
        f"Mensaje: {custom_msg}" if custom_msg else f"Evento: {event_name}",
        f"Router: {alert.get('router_display_name', 'N/A')}",
        f"Estado: {alert.get('operational_status', 'TEST')}",
    ]
    cpu_line = _format_cpu_detail_line(alert, html_mode=False)
    if cpu_line:
        body_lines.append(cpu_line)
    body_lines.append(f"Timestamp: {alert.get('timestamp_iso', '')}")
    msg.set_content("\n".join(body_lines) + "\n")

    ssl_ctx = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=12, context=ssl_ctx) as server:
            server.ehlo()
            if user and pwd:
                server.login(user, pwd)
            server.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=12) as server:
            server.ehlo()
            if config.get("use_tls", True):
                server.starttls(context=ssl_ctx)
                server.ehlo()
            if user and pwd:
                server.login(user, pwd)
            server.send_message(msg)


def _resolve_alert_event_name(alert: dict[str, Any]) -> str:
    return str(alert.get("type") or alert.get("event_name") or alert.get("event") or "").strip()


def _normalize_alert_envelope(tenant_id: uuid.UUID, raw_alert: dict[str, Any]) -> dict[str, Any]:
    """Normaliza un mensaje Pub/Sub de alerta al envelope canónico Contrato 10 manteniendo compatibilidad."""
    inner_raw = raw_alert.get("payload")
    inner_payload: dict[str, Any] = dict(inner_raw) if isinstance(inner_raw, dict) else {}
    event_type = _resolve_alert_event_name(raw_alert) or _resolve_alert_event_name(inner_payload)
    router_id = raw_alert.get("router_id") or inner_payload.get("router_id")
    ts = str(
        raw_alert.get("timestamp")
        or raw_alert.get("timestamp_iso")
        or inner_payload.get("timestamp")
        or inner_payload.get("timestamp_iso")
        or datetime.now(UTC).isoformat()
    )
    merged: dict[str, Any] = {**inner_payload, **raw_alert}
    canonical_payload = inner_payload if inner_payload else {k: v for k, v in raw_alert.items() if k != "payload"}
    merged["type"] = event_type
    merged["tenant_id"] = str(raw_alert.get("tenant_id") or tenant_id)
    merged["router_id"] = str(router_id) if router_id is not None else None
    merged["payload"] = canonical_payload
    merged["timestamp"] = ts
    if event_type and not merged.get("event_name"):
        merged["event_name"] = event_type
    if not merged.get("timestamp_iso"):
        merged["timestamp_iso"] = ts
    return merged


def _build_webhook_envelope(alert: dict[str, Any]) -> dict[str, Any]:
    event_type = _resolve_alert_event_name(alert)
    ts = str(alert.get("timestamp") or alert.get("timestamp_iso") or datetime.now(UTC).isoformat())
    inner = alert.get("payload")
    payload_dict: dict[str, Any] = (
        dict(inner)
        if isinstance(inner, dict)
        else {k: v for k, v in alert.items() if k not in {"type", "tenant_id", "router_id", "payload", "timestamp"}}
    )
    return {
        "type": event_type,
        "event": event_type,
        "tenant_id": alert.get("tenant_id"),
        "router_id": alert.get("router_id"),
        "payload": payload_dict,
        "timestamp": ts,
    }


def is_safe_webhook_url(url: str) -> bool:
    """Verifica que la URL no apunte a esquemas no válidos o direcciones IP privadas / locales (Anti-SSRF)."""
    return is_safe_outbound_url(
        url,
        allow_private_cidrs=settings.outbound_allowed_cidrs_list,
        resolve_dns=True,
    )


async def _dispatch_webhook(config: dict[str, Any], alert: dict[str, Any], *, raise_on_ssrf: bool = False) -> bool:
    webhook_url = config.get("webhook_url")
    secret = config.get("secret", "").encode("utf-8")
    if not webhook_url:
        return False
    if not await is_safe_outbound_url_async(
        str(webhook_url),
        allow_private_cidrs=settings.outbound_allowed_cidrs_list,
    ):
        logger.warning("Despacho de webhook cancelado por validación de seguridad SSRF: %s", webhook_url)
        if raise_on_ssrf:
            raise ValueError("URL de webhook bloqueada por política Anti-SSRF")
        return False

    body = json.dumps(_build_webhook_envelope(alert)).encode("utf-8")
    sig = hmac.new(secret, body, hashlib.sha256).hexdigest()
    headers = {
        "Content-Type": "application/json",
        "X-RoSGrid-Signature": f"sha256={sig}",
        "X-RoSGrid-Signature-256": sig,
    }
    auth_header = str(config.get("auth_header") or "").strip()
    if auth_header:
        headers["Authorization"] = auth_header

    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(webhook_url, content=body, headers=headers)
        if hasattr(resp, "raise_for_status") and callable(resp.raise_for_status):
            status_res = resp.raise_for_status()
            if asyncio.iscoroutine(status_res):
                await status_res
    return True


async def _dispatch_to_channel(tenant_id: uuid.UUID, ch: NotificationChannel, alert: dict[str, Any]) -> None:
    event_name = _resolve_alert_event_name(alert)
    if not _is_channel_subscribed_to_event(event_name, ch.subscribed_events):
        return

    try:
        conf = _decrypt_config(tenant_id, ch)
    except Exception as exc:
        logger.error("Fallo al descifrar configuración del canal %s: %s", ch.name, _redact_secret_urls(str(exc)))
        return

    try:
        if ch.channel_type == AlertChannelTypeEnum.TELEGRAM_BOT:
            await _dispatch_telegram(conf, alert)
        elif ch.channel_type == AlertChannelTypeEnum.SMTP_EMAIL:
            await asyncio.to_thread(_dispatch_smtp_sync, conf, alert)
        elif ch.channel_type == AlertChannelTypeEnum.GENERIC_WEBHOOK:
            await _dispatch_webhook(conf, alert)
    except Exception as exc:
        logger.error("Fallo al despachar alerta a canal %s: %s", ch.name, _redact_secret_urls(str(exc)))


async def _process_alert_payload(tenant_id_str: str, raw_alert: str) -> None:
    try:
        tenant_id = uuid.UUID(tenant_id_str)
        parsed = json.loads(raw_alert)
        if not isinstance(parsed, dict):
            return
        alert = _normalize_alert_envelope(tenant_id, parsed)
    except Exception as exc:
        logger.error("Error decodificando alerta pub/sub: %s", exc)
        return

    channels: list[NotificationChannel] = []
    async with async_session_maker() as session:
        if isinstance(session, AsyncSession):
            await set_tenant_context(session, tenant_id, is_superadmin=False)
        stmt = (
            select(NotificationChannel)
            .join(Tenant, NotificationChannel.tenant_id == Tenant.id)
            .where(
                NotificationChannel.tenant_id == tenant_id,
                NotificationChannel.is_enabled.is_(True),
                Tenant.status == TenantStatusEnum.ACTIVE,
                Tenant.outbound_webhooks_enabled.is_(True),
            )
        )
        channels = list((await session.execute(stmt)).scalars().all())
        if isinstance(session, AsyncSession):
            session.expunge_all()

    for ch in channels:
        await _dispatch_to_channel(tenant_id, ch, alert)


async def _close_pubsub_safely(pubsub: Any) -> None:
    """Desuscribe y cierra un objeto Pub/Sub tolerando desconexiones de KeyDB."""
    if pubsub is None:
        return
    close_fn = getattr(pubsub, "aclose", None) or pubsub.close
    actions: tuple[Callable[[], Coroutine[Any, Any, Any]], ...] = (
        lambda: pubsub.punsubscribe("rg:pubsub:alerts:*"),
        close_fn,
    )
    for action in actions:
        try:
            await action()
        except Exception as exc:
            logger.debug("Error al cerrar recurso pubsub en alert_dispatcher_worker: %s", exc)


async def _consume_pubsub_alerts(pubsub: Any) -> None:
    """Consume mensajes de alertas desde una suscripción Pub/Sub activa."""
    while True:
        msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
        if msg and msg.get("data"):
            raw_ch = msg["channel"].decode("utf-8") if isinstance(msg["channel"], bytes) else msg["channel"]
            tid_str = raw_ch.split(":")[-1]
            raw_data = msg["data"].decode("utf-8") if isinstance(msg["data"], bytes) else msg["data"]
            await _process_alert_payload(tid_str, raw_data)
        await asyncio.sleep(0.01)


async def alert_dispatcher_worker_loop() -> None:
    """Escucha el bus de alertas en Redis y despacha notificaciones con reconexión automática."""
    logger.info("Iniciando Worker 2: Despachador Multi-Canal de Alertas...")
    backoff = 1.0
    try:
        while True:
            redis = get_redis_client()
            pubsub = None
            try:
                pubsub = redis.pubsub()
                await pubsub.psubscribe("rg:pubsub:alerts:*")
                backoff = 1.0
                await _consume_pubsub_alerts(pubsub)
            except Exception as exc:
                logger.error("Error en bus Pub/Sub de alertas; reconectando en %.1fs: %s", backoff, exc)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2.0, 30.0)
            finally:
                await _close_pubsub_safely(pubsub)
    except asyncio.CancelledError:
        pass
