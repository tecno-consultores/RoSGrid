# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Endpoints de Cumplimiento Normativo Corporativo: Config Drift & Auditoría CIS Benchmark (Hito 20.1 & 20.3)."""

import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import (
    build_audit_actor,
    commit_or_handle_integrity,
    flush_or_handle_integrity,
    get_current_user_claims,
    require_action,
    require_feature,
    require_roles,
)
from src.api.v1.backups import export_router_rsc
from src.api.v1.webfig_common import execute_safe_mutation, get_router_and_client
from src.core.audit import write_audit_log
from src.db.session import get_tenant_db_session
from src.models.core import SystemRoleEnum, Tenant
from src.models.inventory import Router
from src.models.operations import GoldenConfigTemplate
from src.redis_layer.client import get_redis_client
from src.schemas.enterprise import (
    CisAuditResponse,
    CisAutoHardenRequest,
    CisAutoHardenResponse,
    CisPoliciesConfigRequest,
    CisPoliciesConfigResponse,
    CisPolicyRule,
    ConfigDriftCheckResponse,
    ConfigDriftRevertRequest,
    ConfigDriftRevertResponse,
    GoldenTemplateCreateRequest,
    GoldenTemplateResponse,
)
from src.services.compliance.baselines import (
    DEFAULT_BASELINE_TEMPLATES,
    compute_config_drift_diff,
)
from src.services.compliance.baselines import (
    normalize_rsc_content as _normalize_rsc_content,
)
from src.services.compliance.cis_catalog import (
    CIS_CATALOG_BASE,
    CIS_DIRECTIVES_DEF,
    get_tenant_cis_policies,
)
from src.services.compliance.cis_catalog import (
    build_default_cis_rules as _build_default_cis_rules,
)
from src.services.compliance.cis_evaluator import (
    compute_cis_score_and_grade,
    evaluate_cis_rules,
)
from src.services.compliance.cis_hardening import (
    CIS_REMEDIATION_HANDLERS,
    apply_cis_hardening_directives,
    resolve_harden_secrets,
)
from src.services.compliance.cis_probes import (
    CisRouterTelemetryState,
    collect_cis_router_state,
)
from src.services.compliance.drift_revert import (
    apply_bridge_set as _apply_bridge_set,
)
from src.services.compliance.drift_revert import (
    apply_collection_add as _apply_collection_add,
)
from src.services.compliance.drift_revert import (
    apply_ip_service_set as _apply_ip_service_set,
)
from src.services.compliance.drift_revert import (
    apply_revert_baseline,
)
from src.services.compliance.drift_revert import (
    compute_revert_status as _compute_revert_status,
)
from src.services.compliance.drift_revert import (
    execute_baseline_directive as _execute_baseline_directive,
)
from src.services.compliance.drift_revert import (
    join_rsc_continuations as _join_rsc_continuations,
)
from src.services.compliance.drift_revert import (
    parse_baseline_commands as _parse_baseline_commands,
)
from src.services.compliance.drift_revert import (
    parse_cli_directive as _parse_cli_directive,
)
from src.services.compliance.drift_revert import (
    resolve_revert_telemetry as _resolve_revert_telemetry,
)
from src.services.compliance.drift_revert import (
    split_cli_args as _split_cli_args,
)
from src.services.compliance.drift_revert import (
    strip_cli_selectors as _strip_cli_selectors,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/compliance", tags=["Enterprise Compliance & CIS Hardening"])

_COMPLIANCE_READ_ROLES = (
    SystemRoleEnum.SUPERADMIN_GLOBAL,
    SystemRoleEnum.TENANT_ADMIN,
    SystemRoleEnum.SUPERVISOR,
    SystemRoleEnum.SUPPORT_L3,
    SystemRoleEnum.SUPPORT_L2,
    SystemRoleEnum.AUDITOR,
    SystemRoleEnum.NOC_MONITOR,
)

_COMPLIANCE_WRITE_ROLES = (
    SystemRoleEnum.SUPERADMIN_GLOBAL,
    SystemRoleEnum.TENANT_ADMIN,
    SystemRoleEnum.SUPERVISOR,
    SystemRoleEnum.SUPPORT_L3,
)


def _to_golden_template_response(item: GoldenConfigTemplate) -> GoldenTemplateResponse:
    return GoldenTemplateResponse(
        id=item.id,
        tenant_id=item.tenant_id,
        name=item.name,
        network_role=item.network_role,
        baseline_rsc_content=item.baseline_rsc_content,
        enforce_strict_firewall=item.enforce_strict_firewall,
        enforce_ntp_dns=item.enforce_ntp_dns,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def _build_default_golden_responses(tenant_id: uuid.UUID) -> list[GoldenTemplateResponse]:
    now_utc = datetime.now(UTC)
    return [
        GoldenTemplateResponse(
            id=uuid.uuid5(tenant_id, role),
            tenant_id=tenant_id,
            name=f"Baseline-{role}-Default",
            network_role=role,
            baseline_rsc_content=rsc,
            enforce_strict_firewall=True,
            enforce_ntp_dns=True,
            created_at=now_utc,
            updated_at=now_utc,
        )
        for role, rsc in DEFAULT_BASELINE_TEMPLATES.items()
    ]


@router.get(
    "/golden-templates",
    response_model=list[GoldenTemplateResponse],
    summary="Listar plantillas de configuración homologadas del tenant",
    dependencies=[
        Depends(require_roles(*_COMPLIANCE_READ_ROLES)),
        Depends(require_action("ENTERPRISE_CIS_DRIFT_COMPLIANCE", allow_read_only=True)),
    ],
)
async def list_golden_templates(
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> list[GoldenTemplateResponse]:
    tenant_id = uuid.UUID(str(claims["tid"]))
    stmt = (
        select(GoldenConfigTemplate)
        .where(GoldenConfigTemplate.tenant_id == tenant_id)
        .order_by(GoldenConfigTemplate.name)
    )
    items = list((await db.execute(stmt)).scalars().all())
    if not items:
        return _build_default_golden_responses(tenant_id)
    return [_to_golden_template_response(item) for item in items]


@router.post(
    "/golden-templates",
    response_model=GoldenTemplateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Crear nueva plantilla de configuración homologada",
    dependencies=[
        Depends(require_roles(*_COMPLIANCE_WRITE_ROLES)),
        Depends(require_action("ENTERPRISE_CIS_DRIFT_COMPLIANCE")),
    ],
)
async def create_golden_template(
    payload: GoldenTemplateCreateRequest,
    request: Request = None,  # type: ignore[assignment]
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> GoldenTemplateResponse:
    tenant_id = uuid.UUID(str(claims["tid"]))
    clean_name = payload.name.strip()
    dup_stmt = select(GoldenConfigTemplate.id).where(
        GoldenConfigTemplate.tenant_id == tenant_id,
        GoldenConfigTemplate.name == clean_name,
    )
    if (await db.execute(dup_stmt)).scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Ya existe una plantilla homologada con el nombre '{clean_name}'",
        )
    now = datetime.now(UTC)
    template = GoldenConfigTemplate(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        name=clean_name,
        network_role=payload.network_role.strip().upper(),
        baseline_rsc_content=payload.baseline_rsc_content.strip(),
        enforce_strict_firewall=payload.enforce_strict_firewall,
        enforce_ntp_dns=payload.enforce_ntp_dns,
        created_at=now,
        updated_at=now,
    )
    db.add(template)
    await flush_or_handle_integrity(
        db, conflict_detail=f"Ya existe una plantilla homologada con el nombre '{clean_name}'"
    )
    actor = build_audit_actor(claims, request)
    actor["tenant_id"] = tenant_id
    await write_audit_log(
        session=db,
        **actor,
        event_category="COMPLIANCE",
        event_action="GOLDEN_TEMPLATE_CREATED",
        after_state={"id": str(template.id), "name": template.name, "network_role": template.network_role},
        status_code=201,
    )
    await commit_or_handle_integrity(
        db, conflict_detail=f"Ya existe una plantilla homologada con el nombre '{clean_name}'"
    )
    await db.refresh(template)
    return _to_golden_template_response(template)


async def _fetch_tenant_router(db: AsyncSession, router_id: uuid.UUID, tenant_id: uuid.UUID) -> Router:
    stmt = select(Router).where(Router.id == router_id, Router.tenant_id == tenant_id)
    router_obj = (await db.execute(stmt)).scalar_one_or_none()
    if not router_obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Router no encontrado")
    return router_obj


def _extract_router_role_str(router_obj: Router) -> str:
    return router_obj.network_role.value if hasattr(router_obj.network_role, "value") else str(router_obj.network_role)


async def _fetch_live_router_export(
    router_id: uuid.UUID, router_name: str, claims: dict[str, Any], db: AsyncSession
) -> str:
    _, client = await get_router_and_client(router_id, claims, db)
    try:
        return await export_router_rsc(client)
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Fallo al obtener export directo del router %s: %s", router_id, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"No se pudo obtener /export real del router '{router_name}': {exc}",
        ) from exc
    finally:
        if client is not None and hasattr(client, "close"):
            await client.close()


@router.get(
    "/config-drift/{router_id}",
    response_model=ConfigDriftCheckResponse,
    summary="Analizar desviación de configuración de un router respecto a la plantilla homologada",
    dependencies=[
        Depends(require_roles(*_COMPLIANCE_READ_ROLES)),
        Depends(require_action("ENTERPRISE_CIS_DRIFT_COMPLIANCE", allow_read_only=True)),
        Depends(require_feature("config_drift_monitoring_enabled")),
    ],
)
async def check_config_drift(
    router_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> ConfigDriftCheckResponse:
    tenant_id = uuid.UUID(str(claims["tid"]))
    router_obj = await _fetch_tenant_router(db, router_id, tenant_id)
    role_str = _extract_router_role_str(router_obj)

    t_stmt = (
        select(GoldenConfigTemplate)
        .where(
            GoldenConfigTemplate.tenant_id == tenant_id,
            GoldenConfigTemplate.network_role == role_str,
        )
        .order_by(GoldenConfigTemplate.updated_at.desc(), GoldenConfigTemplate.created_at.desc())
        .limit(1)
    )
    template = (await db.execute(t_stmt)).scalar_one_or_none()
    baseline_name = template.name if template else f"Baseline-{role_str}-Default"
    baseline_content = (
        template.baseline_rsc_content
        if template
        else DEFAULT_BASELINE_TEMPLATES.get(role_str, DEFAULT_BASELINE_TEMPLATES["BRANCH"])
    )

    active_rsc = await _fetch_live_router_export(router_id, router_obj.display_name, claims, db)
    drift_detected, added_lines, removed_lines, diff_unified = compute_config_drift_diff(
        baseline_content, active_rsc, baseline_name, router_obj.display_name
    )

    return ConfigDriftCheckResponse(
        router_id=router_obj.id,
        router_name=router_obj.display_name,
        network_role=role_str,
        drift_detected=drift_detected,
        baseline_template_name=baseline_name,
        added_lines=added_lines,
        removed_lines=removed_lines,
        diff_unified=diff_unified,
        total_drift_lines=len(added_lines) + len(removed_lines),
        checked_at=datetime.now(UTC).isoformat(),
    )


async def _resolve_revert_baseline_content(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    role_str: str,
    template_id: uuid.UUID | None,
) -> str:
    default_rsc = DEFAULT_BASELINE_TEMPLATES.get(role_str, DEFAULT_BASELINE_TEMPLATES["BRANCH"])
    if not template_id:
        return default_rsc
    t_stmt = select(GoldenConfigTemplate).where(
        GoldenConfigTemplate.id == template_id, GoldenConfigTemplate.tenant_id == tenant_id
    )
    tpl = (await db.execute(t_stmt)).scalar_one_or_none()
    return tpl.baseline_rsc_content if tpl else default_rsc


@router.post(
    "/config-drift/revert",
    response_model=ConfigDriftRevertResponse,
    summary="Remediación en 1 clic: Revertir configuración a la plantilla homologada",
    dependencies=[
        Depends(require_roles(*_COMPLIANCE_WRITE_ROLES)),
        Depends(require_action("ENTERPRISE_CIS_DRIFT_COMPLIANCE")),
        Depends(require_feature("config_drift_monitoring_enabled")),
    ],
)
async def revert_config_drift(
    payload: ConfigDriftRevertRequest,
    request: Request,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> ConfigDriftRevertResponse:
    tenant_id = uuid.UUID(str(claims["tid"]))
    router_obj = await _fetch_tenant_router(db, payload.router_id, tenant_id)
    role_str = _extract_router_role_str(router_obj)
    baseline_content = await _resolve_revert_baseline_content(db, tenant_id, role_str, payload.template_id)

    _, client = await get_router_and_client(router_obj.id, claims, db, require_write=True)
    try:

        async def _apply_revert() -> dict[str, Any]:
            return await apply_revert_baseline(client, baseline_content)

        safe_res = await execute_safe_mutation(
            client=client,
            menu="/compliance",
            action="revert",
            coro_fn=_apply_revert,
            allow_noop=True,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Fallo al ejecutar Safe Mode en auto-revert: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"No se pudo revertir la configuración del router bajo Safe Mode: {exc}",
        ) from exc
    finally:
        if client is not None and hasattr(client, "close"):
            await client.close()

    applied_cmds, skipped_cmds, unsupported_cmds, status_str = _resolve_revert_telemetry(safe_res)
    actor = build_audit_actor(claims, request)
    log_entry = await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=actor["actor_user_id"],
        actor_username=actor["actor_username"],
        actor_role=actor["actor_role"],
        actor_ip=actor["actor_ip"],
        actor_user_agent=actor["actor_user_agent"],
        event_category="CONFIG_DRIFT_REMEDIATION",
        event_action="REVERT_TO_GOLDEN_BASELINE",
        router_id=router_obj.id,
        router_display_name=router_obj.display_name,
        before_state={"status": "DRIFT_DETECTED"},
        after_state={
            "status": status_str,
            "role": role_str,
            "applied_commands": applied_cmds,
            "skipped_commands": skipped_cmds,
            "unsupported_commands_count": len(unsupported_cmds),
        },
        status_code=200,
    )
    await db.commit()

    return ConfigDriftRevertResponse(
        router_id=router_obj.id,
        status=status_str,
        executed_safemode=True,
        audit_log_id=str(log_entry.id),
        remediation_summary=(
            f"Configuración revertida a la plantilla homologada {role_str} bajo Safe Mode (60s): "
            f"{applied_cmds} aplicados, {skipped_cmds} omitidos, {len(unsupported_cmds)} no soportados."
        ),
        applied_commands=applied_cmds,
        skipped_commands=skipped_cmds,
        unsupported_commands=unsupported_cmds,
    )


_CIS_CACHE_TTL_SECONDS = 86400


async def get_tenant_cis_policies_helper(
    tenant_id: uuid.UUID, db: AsyncSession | None = None
) -> CisPoliciesConfigResponse:
    """Recupera la política CIS del tenant delegando en el servicio modular con soporte PG17 + KeyDB L2."""
    return await get_tenant_cis_policies(tenant_id, redis_factory=get_redis_client, db=db)


@router.get(
    "/cis-catalog",
    response_model=list[CisPolicyRule],
    summary="Obtener catálogo maestro completo de las 36 directivas CIS con referencias normativas",
    dependencies=[
        Depends(require_roles(*_COMPLIANCE_READ_ROLES)),
        Depends(require_action("ENTERPRISE_CIS_DRIFT_COMPLIANCE", allow_read_only=True)),
        Depends(require_feature("cis_audit_enabled")),
    ],
)
async def get_cis_catalog() -> list[CisPolicyRule]:
    """Devuelve las 36 directivas del catálogo con metadatos normativos y enlaces oficiales."""
    return _build_default_cis_rules("DATACENTER")


@router.get(
    "/cis-policies",
    response_model=CisPoliciesConfigResponse,
    summary="Obtener configuración y directivas de endurecimiento CIS de la empresa/tenant",
    dependencies=[
        Depends(require_roles(*_COMPLIANCE_READ_ROLES)),
        Depends(require_action("ENTERPRISE_CIS_DRIFT_COMPLIANCE", allow_read_only=True)),
        Depends(require_feature("cis_audit_enabled")),
    ],
)
async def get_cis_policies(
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> CisPoliciesConfigResponse:
    db_session = db if isinstance(db, AsyncSession) else None
    return await get_tenant_cis_policies_helper(uuid.UUID(str(claims["tid"])), db=db_session)


@router.put(
    "/cis-policies",
    response_model=CisPoliciesConfigResponse,
    summary="Actualizar y personalizar directivas de endurecimiento CIS para la empresa (ISP o Corporativo)",
    dependencies=[
        Depends(require_roles(*_COMPLIANCE_WRITE_ROLES)),
        Depends(require_action("ENTERPRISE_CIS_DRIFT_COMPLIANCE")),
        Depends(require_feature("cis_audit_enabled")),
    ],
)
async def update_cis_policies(
    payload: CisPoliciesConfigRequest,
    request: Request,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> CisPoliciesConfigResponse:
    tenant_id = uuid.UUID(str(claims["tid"]))
    redis = get_redis_client()
    now_str = datetime.now(UTC).isoformat()
    doc_data = {"profile": payload.profile, "updated_at": now_str, "rules": [r.model_dump() for r in payload.rules]}
    if isinstance(db, AsyncSession):
        tenant_row = (await db.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one_or_none()
        if tenant_row is not None:
            tenant_row.cis_policies_config_json = doc_data
    try:
        await redis.set(
            f"rg:{tenant_id}:cis_policies_config",
            json.dumps(doc_data, ensure_ascii=False),
            ex=_CIS_CACHE_TTL_SECONDS,
        )
    except Exception as exc:
        logger.warning("No se pudo actualizar caché L2 KeyDB de políticas CIS: %s", exc)

    actor = build_audit_actor(claims, request)
    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=actor["actor_user_id"],
        actor_username=actor["actor_username"],
        actor_role=actor["actor_role"],
        actor_ip=actor["actor_ip"],
        actor_user_agent=actor["actor_user_agent"],
        event_category="COMPLIANCE_CIS",
        event_action="UPDATE_CIS_POLICIES",
        before_state={},
        after_state={"profile": payload.profile, "rules_count": len(payload.rules)},
        status_code=200,
    )
    await db.commit()
    return CisPoliciesConfigResponse(
        tenant_id=tenant_id, profile=payload.profile, updated_at=now_str, rules=payload.rules
    )


async def _load_applied_cis_codes(
    tenant_id: uuid.UUID,
    router_id: uuid.UUID,
    db: AsyncSession | None = None,
) -> set[str]:
    cache_key = f"rg:{tenant_id}:router:{router_id}:cis_applied"
    try:
        members = await get_redis_client().smembers(cache_key)
        if members:
            return {m.decode() if isinstance(m, bytes) else str(m) for m in members}
    except Exception as exc:
        logger.debug("Error leyendo KeyDB cis_applied: %s", exc)

    from src.db.session import async_session_maker, set_tenant_context

    pg_codes: list[str] = []
    try:
        if isinstance(db, AsyncSession):
            raw_pg = (
                await db.execute(
                    select(Router.cis_applied_state_json).where(Router.id == router_id, Router.tenant_id == tenant_id)
                )
            ).scalar_one_or_none()
            if isinstance(raw_pg, list):
                pg_codes = [str(c) for c in raw_pg if isinstance(c, str)]
        else:
            async with async_session_maker() as session:
                await set_tenant_context(session, tenant_id, is_superadmin=False)
                raw_pg = (
                    await session.execute(
                        select(Router.cis_applied_state_json).where(
                            Router.id == router_id, Router.tenant_id == tenant_id
                        )
                    )
                ).scalar_one_or_none()
                if isinstance(raw_pg, list):
                    pg_codes = [str(c) for c in raw_pg if isinstance(c, str)]
    except Exception as exc:
        logger.debug("Lectura PG17 de cis_applied omitida para router %s: %s", router_id, exc)

    if pg_codes:
        try:
            redis = get_redis_client()
            await redis.sadd(cache_key, *pg_codes)
            if hasattr(redis, "expire"):
                await redis.expire(cache_key, _CIS_CACHE_TTL_SECONDS)
        except Exception as exc:
            logger.debug("No se pudo rehidratar caché KeyDB cis_applied: %s", exc)
    return set(pg_codes)


async def _probe_cis_state_for_router(
    router_id: uuid.UUID, claims: dict[str, Any], db: AsyncSession
) -> CisRouterTelemetryState:
    client: Any = None
    try:
        _, client = await get_router_and_client(router_id, claims, db)
        return await collect_cis_router_state(client, router_id)
    except HTTPException:
        raise
    except Exception as exc:
        logger.debug("Sondeo en vivo de RouterOS en CIS audit para %s: %s (fail-closed)", router_id, exc)
        return CisRouterTelemetryState.unreachable_state()
    finally:
        if client is not None and hasattr(client, "close"):
            await client.close()


@router.get(
    "/cis-audit/{router_id}",
    response_model=CisAuditResponse,
    summary="Consultar o ejecutar escaneo de seguridad CIS Hardening para RouterOS (Security Score 0-100)",
    dependencies=[
        Depends(require_roles(*_COMPLIANCE_READ_ROLES)),
        Depends(require_action("ENTERPRISE_CIS_DRIFT_COMPLIANCE", allow_read_only=True)),
        Depends(require_feature("cis_audit_enabled")),
    ],
)
@router.post(
    "/cis-audit/{router_id}",
    response_model=CisAuditResponse,
    summary="Ejecutar escaneo de seguridad CIS Hardening para RouterOS (Security Score 0-100)",
    dependencies=[
        Depends(require_roles(*_COMPLIANCE_READ_ROLES)),
        Depends(require_action("ENTERPRISE_CIS_DRIFT_COMPLIANCE", allow_read_only=True)),
        Depends(require_feature("cis_audit_enabled")),
    ],
)
async def run_cis_audit(
    router_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> CisAuditResponse:
    tenant_id = uuid.UUID(str(claims["tid"]))
    router_obj = await _fetch_tenant_router(db, router_id, tenant_id)
    tenant_policies = await get_tenant_cis_policies_helper(tenant_id, db=db)
    applied_codes = await _load_applied_cis_codes(tenant_id, router_id, db=db)
    state = await _probe_cis_state_for_router(router_id, claims, db)
    results, earned_weight, active_weight, passed_count, rules_count = evaluate_cis_rules(
        tenant_policies.rules, applied_codes, state
    )
    total_score, grade = compute_cis_score_and_grade(earned_weight, active_weight)

    return CisAuditResponse(
        router_id=router_obj.id,
        router_name=router_obj.display_name,
        security_score=total_score,
        compliance_grade=grade,
        total_directives=rules_count,
        passed_directives=passed_count,
        failed_directives=max(0, rules_count - passed_count),
        directives=results,
        audited_at=datetime.now(UTC).isoformat(),
    )


async def _persist_cis_applied_codes(
    tenant_id: uuid.UUID,
    router_id: uuid.UUID,
    target_codes: list[str],
    db: AsyncSession | None = None,
) -> None:
    if not target_codes:
        return
    if isinstance(db, AsyncSession):
        router_row = (
            await db.execute(select(Router).where(Router.id == router_id, Router.tenant_id == tenant_id))
        ).scalar_one_or_none()
        if router_row is not None:
            existing = router_row.cis_applied_state_json if isinstance(router_row.cis_applied_state_json, list) else []
            router_row.cis_applied_state_json = sorted({*existing, *target_codes})
    try:
        redis = get_redis_client()
        cache_key = f"rg:{tenant_id}:router:{router_id}:cis_applied"
        await redis.sadd(cache_key, *target_codes)
        if hasattr(redis, "expire"):
            await redis.expire(cache_key, _CIS_CACHE_TTL_SECONDS)
    except Exception as exc:
        logger.warning("No se pudo persistir en KeyDB cis_applied: %s", exc)


async def _resolve_post_harden_audit_score(
    router_id: uuid.UUID,
    db: AsyncSession,
    claims: dict[str, Any],
) -> tuple[int, bool]:
    """Re-ejecuta run_cis_audit real tras auto-hardening sin fabricar puntuaciones."""
    try:
        reaudit = await run_cis_audit(router_id, db=db, claims=claims)
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Re-auditoría CIS post-hardening diferida para %s: %s", router_id, exc)
        return 0, True
    unreachable = (
        reaudit.total_directives > 0
        and reaudit.passed_directives == 0
        and any("inalcanzable" in d.finding.lower() for d in reaudit.directives)
    )
    if unreachable:
        return 0, True
    return reaudit.security_score, False


@router.post(
    "/cis-audit/{router_id}/auto-harden",
    response_model=CisAutoHardenResponse,
    summary="Endurecer Router Automáticamente (Auto-Hardening) bajo Safe Mode (60s)",
    dependencies=[
        Depends(require_roles(*_COMPLIANCE_WRITE_ROLES)),
        Depends(require_action("ENTERPRISE_CIS_DRIFT_COMPLIANCE")),
        Depends(require_feature("cis_audit_enabled")),
    ],
)
async def auto_harden_router(
    router_id: uuid.UUID,
    payload: CisAutoHardenRequest,
    request: Request,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> CisAutoHardenResponse:
    tenant_id = uuid.UUID(str(claims["tid"]))
    router_obj = await _fetch_tenant_router(db, router_id, tenant_id)
    tenant_policies = await get_tenant_cis_policies_helper(tenant_id, db=db)
    enabled_rules_map = {r.code: r for r in tenant_policies.rules if r.enabled}
    target_codes = (
        [c for c in payload.directive_codes_to_apply if c in enabled_rules_map]
        if payload.directive_codes_to_apply
        else list(enabled_rules_map.keys())
    )
    secrets_cfg = resolve_harden_secrets(
        target_codes,
        payload.backup_encryption_password,
        payload.ospf_auth_key,
        bgp_md5_key=getattr(payload, "bgp_md5_key", None),
    )

    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    harden_result: dict[str, Any] = {}
    try:

        async def _apply_cis() -> dict[str, Any]:
            return await apply_cis_hardening_directives(client, target_codes, secrets_cfg)

        raw_res = await execute_safe_mutation(
            client=client,
            menu="/compliance",
            action="auto_harden",
            coro_fn=_apply_cis,
            allow_noop=True,
        )
        if isinstance(raw_res, dict):
            harden_result = raw_res
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Fallo al ejecutar Safe Mode en CIS auto-harden: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"No se pudo ejecutar auto-endurecimiento CIS bajo Safe Mode: {exc}",
        ) from exc
    finally:
        if client is not None and hasattr(client, "close"):
            await client.close()

    if "applied_codes" in harden_result:
        raw_applied = harden_result.get("applied_codes", [])
        succeeded_codes = [c for c in raw_applied if isinstance(c, str) and c in enabled_rules_map]
    else:
        succeeded_codes = [c for c in target_codes if c in CIS_REMEDIATION_HANDLERS and c in enabled_rules_map]
    await _persist_cis_applied_codes(tenant_id, router_id, succeeded_codes, db=db)
    new_score, pending_reaudit = await _resolve_post_harden_audit_score(router_id, db, claims)
    applied_cmds = [enabled_rules_map[c].remediation_cmd for c in succeeded_codes]
    precondition_codes = harden_result.get("precondition_required_codes", [])
    actor = build_audit_actor(claims, request)
    log_entry = await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=actor["actor_user_id"],
        actor_username=actor["actor_username"],
        actor_role=actor["actor_role"],
        actor_ip=actor["actor_ip"],
        actor_user_agent=actor["actor_user_agent"],
        event_category="CIS_HARDENING",
        event_action="AUTO_HARDEN_ROUTER",
        router_id=router_obj.id,
        router_display_name=router_obj.display_name,
        before_state={"security_score": 0},
        after_state={
            "security_score": new_score,
            "pending_reaudit": pending_reaudit,
            "directives_applied": len(applied_cmds),
            "precondition_required_codes": precondition_codes,
        },
        status_code=200,
    )
    await db.commit()

    return CisAutoHardenResponse(
        router_id=router_obj.id,
        new_security_score=new_score,
        applied_directives_count=len(applied_cmds),
        executed_under_safemode=True,
        remediation_script="\n".join(applied_cmds),
        audit_log_id=str(log_entry.id),
        generated_backup_password=secrets_cfg.backup_password,
        generated_ospf_auth_key=secrets_cfg.ospf_auth_key,
    )


__all__ = [
    "CIS_CATALOG_BASE",
    "CIS_DIRECTIVES_DEF",
    "DEFAULT_BASELINE_TEMPLATES",
    "_apply_bridge_set",
    "_apply_collection_add",
    "_apply_ip_service_set",
    "_build_default_cis_rules",
    "_compute_revert_status",
    "_execute_baseline_directive",
    "_join_rsc_continuations",
    "_normalize_rsc_content",
    "_parse_baseline_commands",
    "_parse_cli_directive",
    "_resolve_revert_telemetry",
    "_split_cli_args",
    "_strip_cli_selectors",
    "auto_harden_router",
    "check_config_drift",
    "create_golden_template",
    "get_cis_catalog",
    "get_cis_policies",
    "get_tenant_cis_policies_helper",
    "list_golden_templates",
    "revert_config_drift",
    "router",
    "run_cis_audit",
    "update_cis_policies",
]
