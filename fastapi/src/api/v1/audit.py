# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Consola Forense de Auditoría Inmutable, Verificación WORM y Exportación Firmada."""

import csv
import hashlib
import io
import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import require_action, require_roles
from src.core.audit import GENESIS_AUDIT_HASH, compute_audit_record_hash
from src.db.session import get_tenant_db_session
from src.models.core import SystemRoleEnum
from src.models.operations import AuditLog
from src.schemas.audit import (
    AuditLogListResponse,
    AuditLogResponse,
    AuditVerifyIntegrityResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/audit/logs", tags=["Audit Console"])

_AUDITOR_ROLES = (
    SystemRoleEnum.SUPERADMIN_GLOBAL,
    SystemRoleEnum.TENANT_ADMIN,
    SystemRoleEnum.SUPERVISOR,
    SystemRoleEnum.AUDITOR,
)


def _apply_audit_filters(
    stmt: Any,
    actor_user_id: uuid.UUID | None,
    router_id: uuid.UUID | None,
    category: str | None,
    action: str | None,
) -> Any:
    if actor_user_id:
        stmt = stmt.where(AuditLog.actor_user_id == actor_user_id)
    if router_id:
        stmt = stmt.where(AuditLog.router_id == router_id)
    if category:
        stmt = stmt.where(AuditLog.event_category == category)
    if action:
        stmt = stmt.where(AuditLog.event_action == action)
    return stmt


def _apply_date_filters(
    stmt: Any,
    date_from: datetime | None,
    date_to: datetime | None,
    status_code: int | None,
) -> Any:
    if date_from:
        stmt = stmt.where(AuditLog.created_at >= date_from)
    if date_to:
        stmt = stmt.where(AuditLog.created_at <= date_to)
    if status_code:
        stmt = stmt.where(AuditLog.status_code == status_code)
    return stmt


def _verify_single_audit_record(record: AuditLog, expected_prev: str) -> bool:
    if record.prev_record_hash != expected_prev:
        return False
    raw_role = record.actor_role
    role_str = raw_role.value if hasattr(raw_role, "value") else (str(raw_role) if raw_role else None)
    seq_val = getattr(record, "seq_num", None)
    seq_num = int(seq_val) if seq_val is not None else 0
    payload = {
        "tenant_id": str(record.tenant_id),
        "actor_user_id": str(record.actor_user_id) if record.actor_user_id else None,
        "actor_username": record.actor_username,
        "actor_role": role_str,
        "actor_ip": str(record.actor_ip) if record.actor_ip is not None else None,
        "event_category": record.event_category,
        "event_action": record.event_action,
        "router_id": str(record.router_id) if record.router_id else None,
        "ros_rest_method": getattr(record, "ros_rest_method", None),
        "ros_rest_endpoint": getattr(record, "ros_rest_endpoint", None),
        "idempotency_key": getattr(record, "idempotency_key", None),
        "status_code": record.status_code,
        "error_message": getattr(record, "error_message", None),
        "before_state": record.before_state,
        "after_state": record.after_state,
        "seq_num": seq_num,
    }
    rec_hash = compute_audit_record_hash(expected_prev, payload)
    return rec_hash == record.record_sha256_hash


_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _sanitize_csv_cell(value: Any) -> str:
    """Neutraliza inyección de fórmulas en celdas CSV/Excel prefijando apóstrofe."""
    raw = "" if value is None else str(value)
    if raw.startswith(_CSV_FORMULA_PREFIXES):
        return f"'{raw}"
    return raw


def _build_export_csv(records: list[AuditLog]) -> str:
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "id",
            "created_at",
            "actor_username",
            "actor_role",
            "actor_ip",
            "event_category",
            "event_action",
            "router_display_name",
            "status_code",
            "record_sha256_hash",
        ]
    )
    for r in records:
        role_str = r.actor_role.value if hasattr(r.actor_role, "value") else str(r.actor_role)
        writer.writerow(
            [
                _sanitize_csv_cell(r.id),
                _sanitize_csv_cell(r.created_at.isoformat()),
                _sanitize_csv_cell(r.actor_username),
                _sanitize_csv_cell(role_str),
                _sanitize_csv_cell(r.actor_ip),
                _sanitize_csv_cell(r.event_category),
                _sanitize_csv_cell(r.event_action),
                _sanitize_csv_cell(r.router_display_name or ""),
                r.status_code,
                _sanitize_csv_cell(r.record_sha256_hash),
            ]
        )
    return output.getvalue()


# ============================================================================
# ENDPOINTS
# ============================================================================


def serialize_audit_log_record(r: AuditLog) -> AuditLogResponse:
    """Serializa un registro ORM AuditLog hacia el esquema AuditLogResponse."""
    return AuditLogResponse(
        id=r.id,
        tenant_id=r.tenant_id,
        actor_user_id=r.actor_user_id,
        actor_username=r.actor_username,
        actor_role=r.actor_role.value if hasattr(r.actor_role, "value") else str(r.actor_role),
        actor_ip=str(r.actor_ip) if r.actor_ip is not None else "",
        actor_user_agent=getattr(r, "actor_user_agent", None),
        event_category=r.event_category,
        event_action=r.event_action,
        router_id=r.router_id,
        router_display_name=r.router_display_name,
        ros_rest_method=getattr(r, "ros_rest_method", None),
        ros_rest_endpoint=getattr(r, "ros_rest_endpoint", None),
        idempotency_key=getattr(r, "idempotency_key", None),
        before_state=r.before_state,
        after_state=r.after_state,
        status_code=r.status_code,
        error_message=getattr(r, "error_message", None),
        prev_record_hash=getattr(r, "prev_record_hash", None) or "GENESIS",
        record_sha256_hash=r.record_sha256_hash,
        created_at=r.created_at,
    )


@router.get(
    "",
    response_model=AuditLogListResponse,
    dependencies=[Depends(require_action("AUDIT_LOGS_QUERY", allow_read_only=True))],
)
async def list_audit_logs(
    actor_user_id: uuid.UUID | None = Query(default=None),
    router_id: uuid.UUID | None = Query(default=None),
    category: str | None = Query(default=None),
    action: str | None = Query(default=None),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    status_code: int | None = Query(default=None, ge=100, le=599),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=2_147_483_647),
    claims: dict[str, Any] = Depends(require_roles(*_AUDITOR_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> AuditLogListResponse:
    """Consulta la consola de auditoría inmutable con filtros forenses avanzados."""
    tenant_id = uuid.UUID(claims["tid"])
    stmt = select(AuditLog).where(AuditLog.tenant_id == tenant_id)
    stmt = _apply_audit_filters(stmt, actor_user_id, router_id, category, action)
    stmt = _apply_date_filters(stmt, date_from, date_to, status_code)

    count_stmt = select(func.count()).select_from(stmt.subquery())
    total = (await db.execute(count_stmt)).scalar() or 0

    stmt = (
        stmt.order_by(desc(AuditLog.seq_num), desc(AuditLog.created_at), desc(AuditLog.id)).limit(limit).offset(offset)
    )
    records = (await db.execute(stmt)).scalars().all()

    items = [serialize_audit_log_record(r) for r in records]
    return AuditLogListResponse(total=total, limit=limit, offset=offset, items=items)


@router.post(
    "/verify-integrity",
    response_model=AuditVerifyIntegrityResponse,
    dependencies=[Depends(require_action("AUDIT_LOGS_QUERY"))],
)
async def verify_audit_integrity(
    claims: dict[str, Any] = Depends(require_roles(*_AUDITOR_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> AuditVerifyIntegrityResponse:
    """Verifica matemáticamente la integridad de la cadena WORM encadenada por SHA-256."""
    tenant_id = uuid.UUID(claims["tid"])
    stmt = (
        select(AuditLog)
        .where(AuditLog.tenant_id == tenant_id)
        .order_by(AuditLog.seq_num.asc(), AuditLog.created_at.asc(), AuditLog.id.asc())
    )
    records = (await db.execute(stmt)).scalars().all()

    expected_prev = GENESIS_AUDIT_HASH
    verified_count = 0

    for rec in records:
        is_intact = _verify_single_audit_record(rec, expected_prev)
        if not is_intact:
            logger.critical("Violación forense WORM en registro de auditoría ID: %s", rec.id)
            return AuditVerifyIntegrityResponse(
                integrity_status="COMPROMISED",
                verified_records_count=verified_count,
                corrupted_record_id=rec.id,
                message=f"Violación criptográfica detectada en el registro de auditoría {rec.id}",
            )
        expected_prev = rec.record_sha256_hash
        verified_count += 1

    return AuditVerifyIntegrityResponse(
        integrity_status="VERIFIED_INTACT",
        verified_records_count=verified_count,
        message=f"Cadena WORM 100% íntegra y verificada ({verified_count} registros evaluados)",
    )


@router.get("/export", dependencies=[Depends(require_action("AUDIT_LOGS_QUERY", allow_read_only=True))])
async def export_audit_logs(
    export_format: str = Query(default="json", alias="format"),
    actor_user_id: uuid.UUID | None = Query(default=None),
    router_id: uuid.UUID | None = Query(default=None),
    category: str | None = Query(default=None),
    action: str | None = Query(default=None),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    status_code: int | None = Query(default=None, ge=100, le=599),
    claims: dict[str, Any] = Depends(require_roles(*_AUDITOR_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Response:
    """Exporta el rango filtrado en formato CSV o JSON firmado con su hash SHA-256 en cabecera."""
    tenant_id = uuid.UUID(claims["tid"])
    stmt = select(AuditLog).where(AuditLog.tenant_id == tenant_id)
    stmt = _apply_audit_filters(stmt, actor_user_id, router_id, category, action)
    stmt = _apply_date_filters(stmt, date_from, date_to, status_code)
    stmt = stmt.order_by(desc(AuditLog.seq_num), desc(AuditLog.created_at), desc(AuditLog.id)).limit(5000)
    records = list((await db.execute(stmt)).scalars().all())

    if export_format.lower() == "csv":
        content_str = "\ufeff" + _build_export_csv(records)
        media_type = "text/csv; charset=utf-8"
        filename = f"rosgrid_audit_export_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}.csv"
        digest = hashlib.sha256(content_str.encode("utf-8")).hexdigest()
    else:
        raw_list = [
            {
                "id": str(r.id),
                "created_at": r.created_at.isoformat(),
                "actor_username": r.actor_username,
                "actor_role": r.actor_role.value if hasattr(r.actor_role, "value") else str(r.actor_role),
                "actor_ip": str(r.actor_ip) if r.actor_ip is not None else "",
                "event_category": r.event_category,
                "event_action": r.event_action,
                "router_name": r.router_display_name or "N/A",
                "status_code": r.status_code,
                "record_sha256_hash": r.record_sha256_hash,
            }
            for r in records
        ]
        records_json_str = json.dumps(raw_list, sort_keys=True)
        digest = hashlib.sha256(records_json_str.encode("utf-8")).hexdigest()
        signed_export = {
            "$schema": "https://rosgrid.net/schemas/audit-export-v1.json",
            "title": "RoSGrid Signed Immutable Audit Log Report (WORM Compliance)",
            "version": "1.0",
            "exported_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "total_records": len(records),
            "cryptographic_signature": {
                "algorithm": "SHA-256",
                "payload_sha256_digest": digest,
            },
            "records": raw_list,
        }
        content_str = json.dumps(signed_export, indent=2)
        media_type = "application/json; charset=utf-8"
        filename = f"rosgrid_audit_export_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}.json"

    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "X-Audit-Digest": digest,
    }
    return Response(content=content_str, media_type=media_type, headers=headers)
