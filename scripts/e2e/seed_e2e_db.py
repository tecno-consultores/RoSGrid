#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
"""Seeder idempotente PostgreSQL 17 + KeyDB para pruebas E2E Karate UI (Spec 116)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import pathlib
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.v1.bulk_and_updates import _DEFAULT_STARTER_TEMPLATES
from src.core.audit import write_audit_log
from src.core.crypto import encrypt_aes_gcm, hash_password
from src.db.session import async_session_maker, set_tenant_context
from src.models.core import SystemRoleEnum, Tenant, TenantStatusEnum, User
from src.models.inventory import (
    MaintenanceWindow,
    Router,
    RouterAdminStateEnum,
    RouterCredentialsVault,
    RouterTag,
    SSLTrustStatusEnum,
)
from src.models.ipam import (
    AuthBackendEnum,
    BandwidthProfile,
    CustomerServiceStatusEnum,
    CustomerServiceTypeEnum,
    FieldInstallationOrder,
    FieldOrderStatusEnum,
    IPAddressStatusEnum,
    IPAMAddress,
    IPAMPrefix,
    IPAMVrf,
    IPFamilyEnum,
    IPPrefixRoleEnum,
    IPPrefixStatusEnum,
    ONUModeEnum,
    OpticalBox,
    SubscriberDevice,
)
from src.models.operations import (
    AlertChannelTypeEnum,
    ApprovalRequest,
    ApprovalStatusEnum,
    ConfigTemplate,
    CriticalActionTypeEnum,
    GoldenConfigTemplate,
    NotificationChannel,
    RouterBackup,
    SlaProbeMetric,
)
from src.redis_layer.client import get_redis_client
from src.redis_layer.zero_metrics_monitor import write_monitoring_state_pipeline

TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")
ROUTER_IDS = (
    uuid.UUID("01928000-0000-7000-8000-000000000001"),
    uuid.UUID("01928900-aaaa-7bbb-8ccc-111122223333"),
    uuid.UUID("00000000-0000-0000-0000-000000000001"),
    uuid.UUID("a2388bbf-f35e-46d0-9626-e4e111757f1a"),
)
CERT_FP_FILE = pathlib.Path(os.environ.get("E2E_CERT_FP_PATH", "/tmp/e2e-shared/mikrotik_cert.sha256"))


def wait_for_cert_fingerprint(fp_path: pathlib.Path, timeout_sec: int = 45) -> str:
    """Espera a que el simulador HTTPS MikroTik publique su huella DER SHA-256."""
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if fp_path.is_file():
            val = fp_path.read_text(encoding="utf-8").strip().lower()
            if len(val) == 64:
                return val
        time.sleep(0.5)
    raise RuntimeError(f"Timeout esperando huella TLS en {fp_path}")


def _build_user(
    *,
    tenant_id: uuid.UUID,
    username: str,
    email: str,
    full_name: str,
    role: SystemRoleEnum,
    pass_plain: str,
    totp_b32: str,
    allowed_cidr_list: list[str] | None = None,
) -> User:
    user_id = uuid.uuid4()
    aad = f"{tenant_id}:{user_id}".encode()
    ct, iv, tag = encrypt_aes_gcm(totp_b32.encode("utf-8"), aad)
    backup_codes = [f"E2E1000{i}" for i in range(1, 9)]
    backup_hashes = [hashlib.sha256(code.encode("utf-8")).hexdigest() for code in backup_codes]
    return User(
        id=user_id,
        tenant_id=tenant_id,
        username=username,
        email=email,
        full_name=full_name,
        password_hash=hash_password(pass_plain),
        role=role,
        is_active=True,
        is_locked=False,
        failed_login_attempts=0,
        totp_enabled=True,
        totp_secret_ciphertext=ct,
        totp_secret_iv=iv,
        totp_secret_tag=tag,
        totp_recovery_codes_hashes=backup_hashes,
        has_all_routers_access=True,
        allowed_cidr_list=allowed_cidr_list or [],
    )


async def _ensure_additional_role_users(session: AsyncSession, admin_pass: str, totp_b32: str) -> list[User]:
    """Siembra de forma idempotente cuentas multi-rol (SERVICE_ACCOUNT, AUDITOR, NOC_MONITOR, SUPERVISOR)."""
    specs: list[tuple[str, str, str, SystemRoleEnum, list[str] | None]] = [
        (
            "e2e_service_account",
            "mcp-service@isp-demo.net",
            "Service Account MCP E2E",
            SystemRoleEnum.SERVICE_ACCOUNT,
            ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.1/32"],
        ),
        (
            "e2e_auditor",
            "auditor@isp-demo.net",
            "Auditor WORM E2E",
            SystemRoleEnum.AUDITOR,
            None,
        ),
        (
            "e2e_noc_monitor",
            "noc@isp-demo.net",
            "NOC Monitor E2E",
            SystemRoleEnum.NOC_MONITOR,
            None,
        ),
        (
            "e2e_supervisor",
            "supervisor@isp-demo.net",
            "Supervisor Maker-Checker E2E",
            SystemRoleEnum.SUPERVISOR,
            None,
        ),
        (
            "e2e_support_l2",
            "support-l2@isp-demo.net",
            "Soporte L2 E2E",
            SystemRoleEnum.SUPPORT_L2,
            None,
        ),
    ]
    res_u = await session.execute(select(User.username).where(User.tenant_id == TENANT_ID))
    existing_names = set(res_u.scalars().all())
    created: list[User] = []
    for uname, email, full_name, role, cidrs in specs:
        if uname in existing_names:
            continue
        user_obj = _build_user(
            tenant_id=TENANT_ID,
            username=uname,
            email=email,
            full_name=full_name,
            role=role,
            pass_plain=admin_pass,
            totp_b32=totp_b32,
            allowed_cidr_list=cidrs,
        )
        session.add(user_obj)
        created.append(user_obj)
    if created:
        await session.flush()
    return created


async def _seed_routers_and_vault(
    session: AsyncSession, cert_fp: str, creator_id: uuid.UUID, router_pass: str
) -> list[Router]:
    specs = [
        (
            ROUTER_IDS[0],
            "CCR2004-Core-01",
            "https://mikrotik-mock-1",
            "CORE",
            "10.480600",
            "-66.903600",
            "E2E0001CCR",
        ),
        (
            ROUTER_IDS[1],
            "RB4011-Borde-Naguanagua",
            "https://mikrotik-mock-2",
            "WAN_BALANCER",
            "10.264500",
            "-68.010200",
            "E2E0002RB4011",
        ),
        (
            ROUTER_IDS[2],
            "CRS326-Dist-01",
            "https://mikrotik-mock-3",
            "DISTRIBUTION",
            "10.491000",
            "-66.875000",
            "E2E0003CRS326",
        ),
        (
            ROUTER_IDS[3],
            "CCR2116-BNG-01",
            "https://mikrotik-mock-4",
            "BNG_PPPOE",
            "10.175000",
            "-67.992000",
            "E2E0004CCR2116",
        ),
    ]
    now = datetime.now(UTC)
    routers: list[Router] = []
    for rid, name, url, role_str, lat, lng, serial in specs:
        r = Router(
            id=rid,
            tenant_id=TENANT_ID,
            display_name=name,
            api_base_url=url,
            api_port=8443,
            network_role=role_str,
            admin_state=RouterAdminStateEnum.PRODUCTION,
            physical_location="Caracas / Carabobo NOC",
            latitude=Decimal(lat),
            longitude=Decimal(lng),
            online_since_date=now.date(),
            serial_number=serial,
            ros_identity=name,
            board_name="CCR2004-16G-2S+",
            model_name="CCR2004-16G-2S+",
            architecture_name="arm64",
            ros_version="7.16.1",
            firmware_version="7.16.1",
            upgrade_firmware_version="7.16.1",
            ssl_trust_status=SSLTrustStatusEnum.TRUSTED_PINNED,
            ssl_sha256_fingerprint=cert_fp,
            ssl_cert_subject="CN=mikrotik-mock",
            ssl_pinned_at=now,
            is_reachable=True,
            last_seen_at=now,
            last_discovery_sync_at=now,
            created_by=creator_id,
        )
        session.add(r)
        routers.append(r)
    await session.flush()

    for r in routers:
        aad = f"{TENANT_ID}:{r.id}".encode()
        ct, iv, tag = encrypt_aes_gcm(router_pass.encode("utf-8"), aad)
        session.add(
            RouterCredentialsVault(
                router_id=r.id,
                tenant_id=TENANT_ID,
                api_username="rosgrid-api",
                current_password_ciphertext=ct,
                current_password_iv=iv,
                current_password_tag=tag,
                updated_by=creator_id,
            )
        )
        session.add(RouterTag(tenant_id=TENANT_ID, router_id=r.id, tag_name="e2e-core"))
    await session.flush()
    return routers


async def _seed_network_and_ops(
    session: AsyncSession, routers: list[Router], admin_user: User, tech_user: User
) -> None:
    now = datetime.now(UTC)
    main_router = routers[0]

    vrf = IPAMVrf(tenant_id=TENANT_ID, name="VRF-FTTH-E2E", route_distinguisher="65001:100")
    session.add(vrf)
    await session.flush()

    prefix = IPAMPrefix(
        tenant_id=TENANT_ID,
        vrf_id=vrf.id,
        prefix="100.64.0.0/24",
        ip_family=IPFamilyEnum.IPv4,
        role=IPPrefixRoleEnum.CGNAT,
        status=IPPrefixStatusEnum.ACTIVE,
        is_pool=True,
        utilization_pct=Decimal("4.00"),
        description="Pool CGNAT Residencial E2E",
    )
    session.add(prefix)
    await session.flush()

    ip_obj = IPAMAddress(
        tenant_id=TENANT_ID,
        prefix_id=prefix.id,
        address="100.64.0.25",
        ip_family=IPFamilyEnum.IPv4,
        status=IPAddressStatusEnum.ALLOCATED,
        router_id=main_router.id,
        interface_name="bridge-lan",
        mac_address="AA:BB:CC:DD:EE:01",
    )
    session.add(ip_obj)

    bw = BandwidthProfile(
        tenant_id=TENANT_ID,
        name="Plan-50M-E2E",
        rate_down_kbps=51200,
        rate_up_kbps=51200,
    )
    session.add(bw)

    nap = OpticalBox(
        tenant_id=TENANT_ID,
        router_id=main_router.id,
        box_code="NAP-E2E-01",
        brand="Huawei",
        model="FAT-16B",
        capacity_ports=16,
        splitter_ratio="1:16",
        physical_location="Av. Principal E2E",
        latitude=Decimal("10.482000"),
        longitude=Decimal("-66.901000"),
    )
    session.add(nap)
    await session.flush()

    sub = SubscriberDevice(
        tenant_id=TENANT_ID,
        router_id=main_router.id,
        service_type=CustomerServiceTypeEnum.PPPOE,
        auth_backend=AuthBackendEnum.LOCAL_SECRET,
        endpoint_identifier="cliente_ftth_01",
        ipv4_address_id=ip_obj.id,
        bandwidth_profile_id=bw.id,
        onu_mode=ONUModeEnum.ROUTER,
        onu_mac_address="AA:BB:CC:DD:EE:02",
        device_serial="HWTC-E2E-0001",
        pon_port="0/1/1",
        optical_box="NAP-E2E-01",
        optical_box_id=nap.id,
        optical_box_port=1,
        rx_optical_power_dbm=Decimal("-18.50"),
        status=CustomerServiceStatusEnum.ACTIVE,
        last_reachability_status="ONLINE",
        last_seen_at=now,
        latitude=Decimal("10.482200"),
        longitude=Decimal("-66.900500"),
    )
    session.add(sub)
    await session.flush()

    session.add(
        FieldInstallationOrder(
            tenant_id=TENANT_ID,
            customer_service_id=sub.id,
            assigned_tech_id=tech_user.id,
            status=FieldOrderStatusEnum.ASSIGNED,
            onu_scanned_serial="HWTC-E2E-0001",
            onu_scanned_mac="AA:BB:CC:DD:EE:02",
            notes="Orden inicial E2E",
        )
    )

    rsc_v1 = "/system identity set name=CCR2004-Core-01\n/ip address add address=10.10.0.1/24 interface=ether1-wan\n"
    rsc_v2 = rsc_v1 + '/ip firewall filter add chain=input action=accept comment="E2E"\n'
    aad_b = f"{TENANT_ID}:{main_router.id}".encode()
    ct1, iv1, tag1 = encrypt_aes_gcm(rsc_v1.encode("utf-8"), aad_b)
    ct2, iv2, tag2 = encrypt_aes_gcm(rsc_v2.encode("utf-8"), aad_b)
    b1 = RouterBackup(
        tenant_id=TENANT_ID,
        router_id=main_router.id,
        backup_type="MANUAL",
        ros_version_at_backup="7.16.1",
        rsc_sha256_hash=hashlib.sha256(rsc_v1.encode("utf-8")).hexdigest(),
        rsc_size_bytes=len(rsc_v1),
        rsc_ciphertext=ct1,
        rsc_iv=iv1,
        rsc_tag=tag1,
        triggered_by=admin_user.id,
    )
    session.add(b1)
    await session.flush()
    session.add(
        RouterBackup(
            tenant_id=TENANT_ID,
            router_id=main_router.id,
            backup_type="MANUAL",
            ros_version_at_backup="7.16.1",
            rsc_sha256_hash=hashlib.sha256(rsc_v2.encode("utf-8")).hexdigest(),
            rsc_size_bytes=len(rsc_v2),
            rsc_ciphertext=ct2,
            rsc_iv=iv2,
            rsc_tag=tag2,
            diff_lines_added=1,
            parent_backup_id=b1.id,
            triggered_by=admin_user.id,
        )
    )

    session.add(
        ApprovalRequest(
            tenant_id=TENANT_ID,
            router_id=main_router.id,
            action_type=CriticalActionTypeEnum.ROUTER_REBOOT_OR_SHUTDOWN,
            status=ApprovalStatusEnum.PENDING,
            summary="Reinicio programado CCR2004-Core-01",
            requester_justification="Validación Maker-Checker E2E",
            ros_rest_method="POST",
            ros_rest_path="/system/reboot",
            request_payload={},
            requested_by=tech_user.id,
            expires_at=now + timedelta(hours=2),
        )
    )
    session.add(
        ConfigTemplate(
            tenant_id=TENANT_ID,
            name="E2E-Syslog-Custom",
            category="LOGGING",
            description="Plantilla E2E base para operaciones masivas",
            variables_schema=[
                {
                    "name": "remote_ip",
                    "label": "IP Remota",
                    "var_type": "string",
                    "default": "10.10.0.5",
                }
            ],
            rest_steps_template=[
                {
                    "method": "POST",
                    "path": "/system/logging",
                    "body": {"topics": "critical", "action": "memory"},
                }
            ],
            created_by=admin_user.id,
        )
    )
    for starter in _DEFAULT_STARTER_TEMPLATES:
        session.add(
            ConfigTemplate(
                tenant_id=TENANT_ID,
                name=starter["name"],
                category=starter["category"],
                description=starter["description"],
                variables_schema=starter["variables_schema"],
                rest_steps_template=starter["rest_steps_template"],
                requires_safemode=starter["requires_safemode"],
                created_by=admin_user.id,
            )
        )
    session.add(
        GoldenConfigTemplate(
            tenant_id=TENANT_ID,
            name="Golden-Core-E2E",
            network_role="CORE",
            baseline_rsc_content=rsc_v2,
        )
    )
    session.add(
        MaintenanceWindow(
            tenant_id=TENANT_ID,
            title="Ventana Nocturna E2E",
            reason="Actualización de fibra troncal",
            router_id=routers[1].id,
            starts_at=now + timedelta(hours=6),
            ends_at=now + timedelta(hours=8),
            created_by=admin_user.id,
        )
    )
    await _ensure_e2e_notification_channels(session)
    session.add(
        SlaProbeMetric(
            tenant_id=TENANT_ID,
            router_id=main_router.id,
            target_host="1.1.1.1",
            target_name="Cloudflare DNS",
            uptime_percent=99.98,
            avg_latency_ms=4.2,
            p95_latency_ms=7.1,
            p99_latency_ms=9.4,
            jitter_ms=0.8,
            packet_loss_pct=0.0,
            compliance_status="COMPLIANT",
        )
    )
    await write_audit_log(
        session=session,
        tenant_id=TENANT_ID,
        actor_username=admin_user.username,
        actor_role=admin_user.role,
        actor_ip="127.0.0.1",
        event_category="SYSTEM",
        event_action="E2E_CLUSTER_SEEDED",
        actor_user_id=admin_user.id,
        router_id=main_router.id,
        router_display_name=main_router.display_name,
        after_state={"routers": len(routers)},
        status_code=200,
    )


async def _ensure_e2e_notification_channels(session: AsyncSession) -> None:
    """Asegura de forma idempotente los canales Webhook + SMTP apuntando al receptor real E2E."""
    res_ch = await session.execute(select(NotificationChannel.name).where(NotificationChannel.tenant_id == TENANT_ID))
    existing_names = set(res_ch.scalars().all())
    subscribed = ["ROUTER_OFFLINE", "MAKER_CHECKER_REQUESTED", "HIGH_CPU", "DEGRADED_HIGH_LOAD", "CPU_RECOVERED"]

    if "Webhook NOC E2E" not in existing_names:
        ch_id = uuid.uuid4()
        webhook_url = os.environ.get("E2E_WEBHOOK_URL", "http://webhook-smtp-sink:8095/webhook")
        webhook_secret = os.environ.get("E2E_WEBHOOK_SECRET", "e2e-webhook-hmac-secret-2026")
        cfg_bytes = json.dumps({"webhook_url": webhook_url, "secret": webhook_secret}).encode("utf-8")
        ch_ct, ch_iv, ch_tag = encrypt_aes_gcm(cfg_bytes, f"{TENANT_ID}:{ch_id}".encode())
        session.add(
            NotificationChannel(
                id=ch_id,
                tenant_id=TENANT_ID,
                name="Webhook NOC E2E",
                channel_type=AlertChannelTypeEnum.GENERIC_WEBHOOK,
                is_enabled=True,
                config_ciphertext=ch_ct,
                config_iv=ch_iv,
                config_tag=ch_tag,
                subscribed_events=subscribed,
            )
        )

    if "SMTP NOC E2E" not in existing_names:
        smtp_id = uuid.uuid4()
        smtp_host = os.environ.get("E2E_SMTP_HOST", "webhook-smtp-sink")
        smtp_port = int(os.environ.get("E2E_SMTP_PORT", "1025"))
        smtp_cfg = json.dumps(
            {
                "smtp_host": smtp_host,
                "smtp_port": smtp_port,
                "use_tls": False,
                "from_email": "alerts@isp-demo.net",
                "to_emails": ["noc@isp-demo.net"],
            }
        ).encode("utf-8")
        s_ct, s_iv, s_tag = encrypt_aes_gcm(smtp_cfg, f"{TENANT_ID}:{smtp_id}".encode())
        session.add(
            NotificationChannel(
                id=smtp_id,
                tenant_id=TENANT_ID,
                name="SMTP NOC E2E",
                channel_type=AlertChannelTypeEnum.SMTP_EMAIL,
                is_enabled=True,
                config_ciphertext=s_ct,
                config_iv=s_iv,
                config_tag=s_tag,
                subscribed_events=subscribed,
            )
        )
    await session.flush()


async def run_seed() -> None:
    """Siembra base de datos PostgreSQL 17 y estado efímero KeyDB de forma idempotente."""
    cert_fp = wait_for_cert_fingerprint(CERT_FP_FILE)
    admin_pass = os.environ.get("E2E_ADMIN_PASSWORD", "MockE2eAdminPass2026!")
    totp_b32 = os.environ.get("E2E_TOTP_SECRET", "JBSWY3DPEHPK3PXP")
    router_pass = os.environ.get("E2E_ROUTER_PASSWORD", "MockRouterApiPass2026!")

    routers: list[Router] = []
    async with async_session_maker() as session:
        await set_tenant_context(session, None, is_superadmin=True)
        await session.execute(text("SELECT pg_advisory_xact_lock(948271609)"))
        existing = (await session.execute(select(Tenant).where(Tenant.id == TENANT_ID))).scalar_one_or_none()
        if existing is not None:
            res_r = await session.execute(select(Router).where(Router.tenant_id == TENANT_ID))
            routers = list(res_r.scalars().all())
            for r in routers:
                r.ssl_sha256_fingerprint = cert_fp
                r.ssl_trust_status = SSLTrustStatusEnum.TRUSTED_PINNED
            added_users = await _ensure_additional_role_users(session, admin_pass, totp_b32)
            await _ensure_e2e_notification_channels(session)
            await session.commit()
            print(
                f"[seed_e2e_db] Seed previo detectado; huellas TLS actualizadas ({cert_fp[:12]}...), "
                f"nuevos usuarios multi-rol={len(added_users)}; sincronizando claves KeyDB..."
            )
        else:
            tenant = Tenant(
                id=TENANT_ID,
                slug="isp-demo",
                name="ISP Demo QA",
                status=TenantStatusEnum.ACTIVE,
                isp_module_enabled=True,
                bgp_looking_glass_enabled=True,
                sfp_ddm_telemetry_enabled=True,
                ipfix_analytics_enabled=True,
                enforce_maker_checker=True,
                auto_safemode_enforced=True,
                ai_mcp_integration_enabled=True,
                nightly_backups_enabled=True,
                outbound_webhooks_enabled=True,
                config_drift_monitoring_enabled=True,
                cis_audit_enabled=True,
                sdwan_orchestrator_enabled=True,
                capsman_wifi_enabled=True,
                sla_tracker_enabled=True,
                l2_topology_enabled=True,
                syslog_collector_enabled=True,
                cve_scanner_enabled=True,
                prometheus_fleet_exporter_enabled=True,
                rogue_dhcp_enabled=True,
                onboarding_completed=True,
                hq_latitude=10.480600,
                hq_longitude=-66.903600,
            )
            branch_tenant = Tenant(
                id=uuid.UUID("00000000-0000-0000-0000-000000000002"),
                slug="isp-branch-e2e",
                name="ISP Branch QA",
                status=TenantStatusEnum.ACTIVE,
                isp_module_enabled=True,
                onboarding_completed=True,
            )
            session.add_all([tenant, branch_tenant])
            await session.flush()

            superadmin = _build_user(
                tenant_id=TENANT_ID,
                username="e2e_superadmin",
                email="superadmin@isp-demo.net",
                full_name="SuperAdmin E2E",
                role=SystemRoleEnum.SUPERADMIN_GLOBAL,
                pass_plain=admin_pass,
                totp_b32=totp_b32,
            )
            auth_tester = _build_user(
                tenant_id=TENANT_ID,
                username="e2e_auth_tester",
                email="authtest@isp-demo.net",
                full_name="Auth Tester E2E",
                role=SystemRoleEnum.TENANT_ADMIN,
                pass_plain=admin_pass,
                totp_b32=totp_b32,
            )
            tech_user = _build_user(
                tenant_id=TENANT_ID,
                username="e2e_field_tech",
                email="tech@isp-demo.net",
                full_name="Tecnico Campo E2E",
                role=SystemRoleEnum.FIELD_TECH,
                pass_plain=admin_pass,
                totp_b32=totp_b32,
            )
            session.add_all([superadmin, auth_tester, tech_user])
            await session.flush()
            await _ensure_additional_role_users(session, admin_pass, totp_b32)

            routers = await _seed_routers_and_vault(session, cert_fp, superadmin.id, router_pass)
            await _seed_network_and_ops(session, routers, superadmin, tech_user)
            await session.commit()

    redis_client: Any = get_redis_client()
    try:
        for r in routers:
            await write_monitoring_state_pipeline(
                redis_client,
                TENANT_ID,
                r.id,
                {"operational_status": "ONLINE"},
                router_telemetry_state={
                    "cpu_load_pct": "12",
                    "status": "ONLINE",
                    "uptime": "5d04h",
                },
            )
    finally:
        aclose_fn = getattr(redis_client, "aclose", None)
        if callable(aclose_fn):
            await aclose_fn()
    print(f"[seed_e2e_db] Seed E2E completado: tenant={TENANT_ID}, routers={len(routers)}, cert={cert_fp[:12]}...")


def main() -> int:
    try:
        asyncio.run(run_seed())
        return 0
    except (OSError, RuntimeError, ValueError, SQLAlchemyError) as exc:
        print(f"[seed_e2e_db] Error sembrando base E2E: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
