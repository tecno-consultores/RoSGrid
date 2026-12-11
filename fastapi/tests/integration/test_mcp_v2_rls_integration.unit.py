# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Suite de Integración Real MCP v2 (Spec 119) sobre PostgreSQL 17 `FORCE RLS` + `UserRouterPermission` + KeyDB.

Valida sin mocks de DB ni KeyDB:
- Aislamiento multi-tenant y `UserRouterPermission` (`has_all_routers_access=False`) en `#24`, `#26`, `#27`,
  `#31` (`sdwan_tunnels`, `sla_history`, `optical_boxes`), `#35`, `#36` y `resources/read`.
- Búsqueda por `OpticalBox.box_code` en `#24` y resolución `IPAMAddress` (`INET` `/24` y `/32`) en `#35`.
- Bloqueo `403` de `rosgrid://tenant/topology/l2` cuando `Tenant.l2_topology_enabled=False`.
- Buckets reales separados en KeyDB (`mcp:ratelimit:read:` vs `mcp:ratelimit:mut:`).
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
import redis.asyncio as aioredis
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from src.api.v1.auth import create_jwt_access_token
from src.core.audit import write_audit_log
from src.core.config import settings
from src.core.crypto import hash_password
from src.db.session import set_tenant_context
from src.main import app
from src.models.core import (
    SystemRoleEnum,
    Tenant,
    TenantStatusEnum,
    User,
    UserRouterPermission,
)
from src.models.inventory import (
    MaintenanceWindow,
    Router,
    RouterAdminStateEnum,
    SSLTrustStatusEnum,
)
from src.models.ipam import (
    CustomerServiceStatusEnum,
    CustomerServiceTypeEnum,
    IPAddressStatusEnum,
    IPAMAddress,
    IPAMPrefix,
    IPAMVrf,
    IPFamilyEnum,
    IPPrefixRoleEnum,
    IPPrefixStatusEnum,
    OpticalBox,
    SubscriberDevice,
)
from src.models.operations import (
    ApprovalRequest,
    ApprovalStatusEnum,
    CriticalActionTypeEnum,
    RouterBackup,
    SdwanSpokeTunnel,
    SlaProbeMetric,
)
from src.redis_layer.sessions import create_session

pytestmark = pytest.mark.integration


def _db_url() -> str:
    return os.environ.get(
        "ROSGRID_DATABASE_URL",
        "postgresql+asyncpg://rosgrid_runtime:cambiar_en_entorno_local@rosgrid_db:5432/rosgrid",
    )


def _make_router(tid: uuid.UUID, name: str, suffix: str) -> Router:
    return Router(
        id=uuid.uuid4(),
        tenant_id=tid,
        display_name=name,
        api_base_url=f"https://10.240.{suffix}.1:443",
        api_port=443,
        network_role="BRAS_PPPOE",
        admin_state=RouterAdminStateEnum.PRODUCTION,
        physical_location="POP-CENTRAL",
        online_since_date=date(2026, 1, 1),
        serial_number=f"SN-{uuid.uuid4().hex[:10].upper()}",
        ros_identity=name,
        ros_version="7.18.2",
        ssl_trust_status=SSLTrustStatusEnum.TRUSTED_PINNED,
        ssl_sha256_fingerprint="a" * 64,
        is_reachable=True,
    )


async def _seed_mcp_rls_fixture() -> dict[str, Any]:
    """Crea 2 tenants, 2 routers en Tenant A (R1 autorizado, R2 prohibido) + 1 router en Tenant B."""
    engine = create_async_engine(_db_url(), echo=False)
    tag = uuid.uuid4().hex[:8]
    tid_a = uuid.uuid4()
    tid_b = uuid.uuid4()
    admin_a_id = uuid.uuid4()
    sa_a_id = uuid.uuid4()
    now = datetime.now(UTC)

    r_a1 = _make_router(tid_a, f"R-A1-{tag}", "10")
    r_a2 = _make_router(tid_a, f"R-A2-{tag}", "20")
    r_b1 = _make_router(tid_b, f"R-B1-{tag}", "30")

    vrf_a = IPAMVrf(id=uuid.uuid4(), tenant_id=tid_a, name=f"vrf-a-{tag}")
    pfx_a = IPAMPrefix(
        id=uuid.uuid4(),
        tenant_id=tid_a,
        vrf_id=vrf_a.id,
        prefix="100.64.55.0/24",
        ip_family=IPFamilyEnum.IPv4,
        role=IPPrefixRoleEnum.CGNAT,
        status=IPPrefixStatusEnum.ACTIVE,
        is_pool=True,
        utilization_pct=Decimal("25.00"),
    )
    ip_a1 = IPAMAddress(
        id=uuid.uuid4(),
        tenant_id=tid_a,
        prefix_id=pfx_a.id,
        address="100.64.55.10/24",
        ip_family=IPFamilyEnum.IPv4,
        status=IPAddressStatusEnum.ALLOCATED,
        router_id=r_a1.id,
    )
    ip_a2 = IPAMAddress(
        id=uuid.uuid4(),
        tenant_id=tid_a,
        prefix_id=pfx_a.id,
        address="100.64.55.20/32",
        ip_family=IPFamilyEnum.IPv4,
        status=IPAddressStatusEnum.ALLOCATED,
        router_id=r_a2.id,
    )
    box_a1 = OpticalBox(
        id=uuid.uuid4(),
        tenant_id=tid_a,
        router_id=r_a1.id,
        box_code=f"NAP-A1-{tag}",
        capacity_ports=16,
        splitter_ratio="1:16",
        latitude=Decimal("10.480600"),
        longitude=Decimal("-66.903600"),
    )
    box_a2 = OpticalBox(
        id=uuid.uuid4(),
        tenant_id=tid_a,
        router_id=r_a2.id,
        box_code=f"NAP-A2-{tag}",
        capacity_ports=16,
        splitter_ratio="1:16",
        latitude=Decimal("10.490600"),
        longitude=Decimal("-66.913600"),
    )
    sub_a1 = SubscriberDevice(
        id=uuid.uuid4(),
        tenant_id=tid_a,
        router_id=r_a1.id,
        service_type=CustomerServiceTypeEnum.PPPOE,
        endpoint_identifier=f"sub_a1_{tag}",
        ipv4_address_id=ip_a1.id,
        optical_box=None,  # Solo FK optical_box_id (prueba join OpticalBox.box_code)
        optical_box_id=box_a1.id,
        status=CustomerServiceStatusEnum.ACTIVE,
        last_reachability_status="ONLINE",
    )
    sub_a2 = SubscriberDevice(
        id=uuid.uuid4(),
        tenant_id=tid_a,
        router_id=r_a2.id,
        service_type=CustomerServiceTypeEnum.PPPOE,
        endpoint_identifier=f"sub_a2_{tag}",
        ipv4_address_id=ip_a2.id,
        optical_box_id=box_a2.id,
        status=CustomerServiceStatusEnum.ACTIVE,
        last_reachability_status="OFFLINE",
    )

    try:
        async with AsyncSession(engine, expire_on_commit=False) as s:
            async with s.begin():
                await set_tenant_context(s, tid_a, is_superadmin=True)
                s.add_all(
                    [
                        Tenant(
                            id=tid_a,
                            slug=f"mcpa-{tag}",
                            name=f"Tenant MCP A {tag}",
                            status=TenantStatusEnum.ACTIVE,
                            ai_mcp_integration_enabled=True,
                            isp_module_enabled=True,
                            sla_tracker_enabled=True,
                            sdwan_orchestrator_enabled=True,
                            l2_topology_enabled=False,  # Deshabilitado para validar bloqueo 403 en resource L2
                        ),
                        Tenant(
                            id=tid_b,
                            slug=f"mcpb-{tag}",
                            name=f"Tenant MCP B {tag}",
                            status=TenantStatusEnum.ACTIVE,
                            ai_mcp_integration_enabled=True,
                        ),
                    ]
                )
                await s.flush()
                s.add_all(
                    [
                        User(
                            id=admin_a_id,
                            tenant_id=tid_a,
                            username=f"adm_a_{tag}",
                            email=f"adm_a_{tag}@mcp.test",
                            full_name="Admin A",
                            password_hash=hash_password("AdminMcpPass2026!"),
                            role=SystemRoleEnum.TENANT_ADMIN,
                            is_active=True,
                            has_all_routers_access=True,
                        ),
                        User(
                            id=sa_a_id,
                            tenant_id=tid_a,
                            username=f"sa_a_{tag}",
                            email=f"sa_a_{tag}@mcp.test",
                            full_name="Restricted SA A",
                            password_hash=hash_password("SaMcpPass2026!"),
                            role=SystemRoleEnum.SERVICE_ACCOUNT,
                            is_active=True,
                            has_all_routers_access=False,
                            allowed_cidr_list=["127.0.0.1/32", "10.0.0.0/8"],
                        ),
                    ]
                )
                await s.flush()
                s.add_all([r_a1, r_a2, r_b1])
                await s.flush()
                s.add(
                    UserRouterPermission(
                        tenant_id=tid_a,
                        user_id=sa_a_id,
                        router_id=r_a1.id,
                        can_read=True,
                    )
                )
                s.add_all([vrf_a, box_a1, box_a2])
                await s.flush()
                s.add(pfx_a)
                await s.flush()
                s.add_all([ip_a1, ip_a2])
                await s.flush()
                s.add_all([sub_a1, sub_a2])
                await s.flush()
                s.add_all(
                    [
                        RouterBackup(
                            id=uuid.uuid4(),
                            tenant_id=tid_a,
                            router_id=r_a1.id,
                            ros_version_at_backup="7.18.2",
                            rsc_sha256_hash="1" * 64,
                            rsc_size_bytes=2048,
                            rsc_ciphertext=b"ct1",
                            rsc_iv=b"0123456789ab",
                            rsc_tag=b"0123456789abcdef",
                        ),
                        RouterBackup(
                            id=uuid.uuid4(),
                            tenant_id=tid_a,
                            router_id=r_a2.id,
                            ros_version_at_backup="7.18.2",
                            rsc_sha256_hash="2" * 64,
                            rsc_size_bytes=2048,
                            rsc_ciphertext=b"ct2",
                            rsc_iv=b"0123456789cd",
                            rsc_tag=b"0123456789abcdef",
                        ),
                        ApprovalRequest(
                            id=uuid.uuid4(),
                            tenant_id=tid_a,
                            router_id=r_a1.id,
                            action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
                            status=ApprovalStatusEnum.PENDING,
                            summary="Allowed R1 Approval",
                            requester_justification="Test",
                            ros_rest_method="POST",
                            ros_rest_path="/ip/firewall/filter",
                            request_payload={"tcp-md5-key": "SECRET_A1"},
                            requested_by=admin_a_id,
                            expires_at=now + timedelta(hours=2),
                        ),
                        ApprovalRequest(
                            id=uuid.uuid4(),
                            tenant_id=tid_a,
                            router_id=r_a2.id,
                            action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
                            status=ApprovalStatusEnum.PENDING,
                            summary="Forbidden R2 Approval",
                            requester_justification="Test",
                            ros_rest_method="POST",
                            ros_rest_path="/ip/firewall/filter",
                            request_payload={},
                            requested_by=admin_a_id,
                            expires_at=now + timedelta(hours=2),
                        ),
                        ApprovalRequest(
                            id=uuid.uuid4(),
                            tenant_id=tid_a,
                            router_id=None,
                            action_type=CriticalActionTypeEnum.BULK_MULTI_ROUTER_EXECUTION,
                            status=ApprovalStatusEnum.PENDING,
                            summary="Admin Global Approval Must Stay Hidden",
                            requester_justification="Test",
                            ros_rest_method="POST",
                            ros_rest_path="/system/package",
                            request_payload={},
                            requested_by=admin_a_id,
                            expires_at=now + timedelta(hours=2),
                        ),
                        MaintenanceWindow(
                            id=uuid.uuid4(),
                            tenant_id=tid_a,
                            router_id=r_a1.id,
                            title="Maint R1",
                            reason="Allowed",
                            starts_at=now - timedelta(minutes=10),
                            ends_at=now + timedelta(hours=2),
                            is_cancelled=False,
                            created_by=admin_a_id,
                        ),
                        MaintenanceWindow(
                            id=uuid.uuid4(),
                            tenant_id=tid_a,
                            router_id=r_a2.id,
                            title="Maint R2 Forbidden",
                            reason="Hidden",
                            starts_at=now - timedelta(minutes=10),
                            ends_at=now + timedelta(hours=2),
                            is_cancelled=False,
                            created_by=admin_a_id,
                        ),
                        SdwanSpokeTunnel(
                            id=uuid.uuid4(),
                            tenant_id=tid_a,
                            hub_router_id=r_a1.id,
                            spoke_router_id=r_a1.id,
                            spoke_name=f"AllowedSpoke-{tag}",
                            interface_name="wg0",
                            allocated_subnet="10.200.1.0/30",
                            hub_endpoint="198.51.100.1:51820",
                            spoke_public_key="pub1",
                            routing_protocol="OSPF",
                            status="ACTIVE",
                        ),
                        SdwanSpokeTunnel(
                            id=uuid.uuid4(),
                            tenant_id=tid_a,
                            hub_router_id=r_a2.id,
                            spoke_router_id=r_a2.id,
                            spoke_name=f"ForbiddenSpoke-{tag}",
                            interface_name="wg1",
                            allocated_subnet="10.200.2.0/30",
                            hub_endpoint="198.51.100.2:51820",
                            spoke_public_key="pub2",
                            routing_protocol="OSPF",
                            status="ACTIVE",
                        ),
                        SlaProbeMetric(
                            id=uuid.uuid4(),
                            tenant_id=tid_a,
                            router_id=r_a1.id,
                            target_host="1.1.1.1",
                            target_name="CF-R1",
                            uptime_percent=99.9,
                            avg_latency_ms=10.0,
                            p95_latency_ms=15.0,
                            jitter_ms=1.0,
                            packet_loss_pct=0.0,
                            compliance_status="COMPLIANT",
                            recorded_at=now - timedelta(minutes=5),
                        ),
                        SlaProbeMetric(
                            id=uuid.uuid4(),
                            tenant_id=tid_a,
                            router_id=r_a2.id,
                            target_host="8.8.8.8",
                            target_name="GG-R2-FORBIDDEN",
                            uptime_percent=95.0,
                            avg_latency_ms=90.0,
                            p95_latency_ms=120.0,
                            jitter_ms=10.0,
                            packet_loss_pct=5.0,
                            compliance_status="BREACHED",
                            recorded_at=now - timedelta(minutes=5),
                        ),
                    ]
                )
                await s.flush()
                await write_audit_log(
                    session=s,
                    tenant_id=tid_a,
                    actor_username=f"adm_a_{tag}",
                    actor_role=SystemRoleEnum.TENANT_ADMIN.value,
                    actor_ip="127.0.0.1",
                    event_category="AUTH_ADMIN",
                    event_action="TENANT_SECRET_ADMIN_EVENT",
                    actor_user_id=admin_a_id,
                    router_id=None,
                    after_state={"community": "SNMP_LEAK"},
                    status_code=200,
                )
                await write_audit_log(
                    session=s,
                    tenant_id=tid_a,
                    actor_username=f"adm_a_{tag}",
                    actor_role=SystemRoleEnum.TENANT_ADMIN.value,
                    actor_ip="127.0.0.1",
                    event_category="ROUTER_OP",
                    event_action="ALLOWED_R1_EVENT",
                    actor_user_id=admin_a_id,
                    router_id=r_a1.id,
                    after_state={"ok": True},
                    status_code=200,
                )
    finally:
        await engine.dispose()

    return {
        "tag": tag,
        "tid_a": tid_a,
        "tid_b": tid_b,
        "sa_a_id": sa_a_id,
        "sa_a_username": f"sa_a_{tag}",
        "slug_a": f"mcpa-{tag}",
        "r_a1": r_a1,
        "r_a2": r_a2,
        "r_b1": r_b1,
        "box_a1_code": box_a1.box_code,
        "sub_a1": sub_a1,
    }


@pytest.mark.asyncio
async def test_mcp_v2_restricted_service_account_rls_and_router_isolation(
    fake_redis: aioredis.Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Prueba real en PG17 FORCE RLS + KeyDB que un SERVICE_ACCOUNT (all_r=False) jamás filtra routers ajenos."""
    monkeypatch.setattr(settings, "ROSGRID_MCP_ENABLED", True)
    fx = await _seed_mcp_rls_fixture()
    tid_a: uuid.UUID = fx["tid_a"]
    sa_id: uuid.UUID = fx["sa_a_id"]
    r_a1: Router = fx["r_a1"]
    r_a2: Router = fx["r_a2"]

    sid, fid, _ = await create_session(
        tenant_id=str(tid_a),
        user_id=str(sa_id),
        username=fx["sa_a_username"],
        full_name="Restricted SA A",
        role=SystemRoleEnum.SERVICE_ACCOUNT.value,
        ip_address="127.0.0.1",
        user_agent="pytest-mcp-rls",
    )
    token = create_jwt_access_token(
        user_id=str(sa_id),
        tenant_id=str(tid_a),
        tenant_slug=fx["slug_a"],
        session_id=sid,
        role=SystemRoleEnum.SERVICE_ACCOUNT.value,
        all_routers=False,
        preferred_username=fx["sa_a_username"],
    )
    headers = {"Authorization": f"Bearer {token}"}

    async def _rpc(client: AsyncClient, req_id: str, method: str, params: dict[str, Any]) -> Any:
        return await client.post(
            "/api/v1/mcp",
            headers=headers,
            json={"jsonrpc": "2.0", "id": req_id, "method": method, "params": params},
        )

    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. #24 search_subscribers por OpticalBox.box_code (solo ve R1, nunca R2)
            r_sub = await _rpc(
                client,
                "s1",
                "tools/call",
                {"name": "rosgrid_search_subscribers", "arguments": {"optical_box": fx["box_a1_code"]}},
            )
            assert r_sub.status_code == 200, f"status={r_sub.status_code} body={r_sub.text}"
            sub_data = json.loads(r_sub.json()["result"]["content"][0]["text"])["data"]
            assert sub_data["total"] == 1
            assert sub_data["subscribers"][0]["router_id"] == str(r_a1.id)
            assert sub_data["subscribers"][0]["assigned_ipv4"] == "100.64.55.10"

            r_sub_all = await _rpc(client, "s2", "tools/call", {"name": "rosgrid_search_subscribers", "arguments": {}})
            sub_all_data = json.loads(r_sub_all.json()["result"]["content"][0]["text"])["data"]
            assert {s["router_id"] for s in sub_all_data["subscribers"]} == {str(r_a1.id)}

            # 2. #26 list_router_backups: R1 -> 200, R2 -> 403
            r_bkp_ok = await _rpc(
                client,
                "b1",
                "tools/call",
                {"name": "rosgrid_list_router_backups", "arguments": {"router_id": str(r_a1.id)}},
            )
            assert r_bkp_ok.status_code == 200
            assert json.loads(r_bkp_ok.json()["result"]["content"][0]["text"])["data"]["total"] == 1

            r_bkp_deny = await _rpc(
                client,
                "b2",
                "tools/call",
                {"name": "rosgrid_list_router_backups", "arguments": {"router_id": str(r_a2.id)}},
            )
            assert r_bkp_deny.status_code == 403

            # 3. #27 get_operational_context: NO filtra R2 ni aprobaciones/auditoría global de admin
            r_ctx = await _rpc(client, "c1", "tools/call", {"name": "rosgrid_get_operational_context", "arguments": {}})
            assert r_ctx.status_code == 200
            ctx_data = json.loads(r_ctx.json()["result"]["content"][0]["text"])["data"]
            assert [a["summary"] for a in ctx_data["approvals"]] == ["Allowed R1 Approval"]
            assert ctx_data["approvals"][0]["request_payload"]["tcp-md5-key"] == "[REDACTED]"
            assert [m["title"] for m in ctx_data["maintenance_windows"]] == ["Maint R1"]
            audit_actions = [e["event_action"] for e in ctx_data["recent_audit_events"]]
            assert "ALLOWED_R1_EVENT" in audit_actions
            assert "TENANT_SECRET_ADMIN_EVENT" not in audit_actions

            # 4. #31 sdwan_tunnels, sla_history y optical_boxes sin router_id: SOLO R1 (nunca R2)
            r_sdw = await _rpc(
                client,
                "i1",
                "tools/call",
                {"name": "rosgrid_inspect_isp_services", "arguments": {"scope": "sdwan_tunnels"}},
            )
            sdw_data = json.loads(r_sdw.json()["result"]["content"][0]["text"])["data"]
            assert [t["spoke_name"] for t in sdw_data["sdwan_tunnels"]] == [f"AllowedSpoke-{fx['tag']}"]

            r_sla = await _rpc(
                client,
                "i2",
                "tools/call",
                {"name": "rosgrid_inspect_isp_services", "arguments": {"scope": "sla_history"}},
            )
            sla_data = json.loads(r_sla.json()["result"]["content"][0]["text"])["data"]
            assert [p["target_name"] for p in sla_data["probes"]] == ["CF-R1"]

            r_box = await _rpc(
                client,
                "i3",
                "tools/call",
                {"name": "rosgrid_inspect_isp_services", "arguments": {"scope": "optical_boxes"}},
            )
            box_data = json.loads(r_box.json()["result"]["content"][0]["text"])["data"]
            assert [b["box_code"] for b in box_data["optical_boxes"]] == [fx["box_a1_code"]]

            # 4b. Ownership multi-tenant estricto (404 para router de Tenant B y 403 para R2 sin permiso en #24/#31)
            r_b1: Router = fx["r_b1"]
            for tool_name, base_args in (
                ("rosgrid_search_subscribers", {}),
                ("rosgrid_inspect_isp_services", {"scope": "sla_history"}),
                ("rosgrid_inspect_isp_services", {"scope": "optical_boxes"}),
            ):
                r_foreign = await _rpc(
                    client,
                    f"own404-{tool_name}-{base_args.get('scope', 'sub')}",
                    "tools/call",
                    {"name": tool_name, "arguments": {**base_args, "router_id": str(r_b1.id)}},
                )
                assert r_foreign.status_code == 404, f"{tool_name}({base_args}) devolvió {r_foreign.status_code}"
                r_unauth = await _rpc(
                    client,
                    f"own403-{tool_name}-{base_args.get('scope', 'sub')}",
                    "tools/call",
                    {"name": tool_name, "arguments": {**base_args, "router_id": str(r_a2.id)}},
                )
                assert r_unauth.status_code == 403, f"{tool_name}({base_args}) devolvió {r_unauth.status_code}"

            # 4c. Ownership multi-tenant estricto con all_r=True (404 para router de Tenant B y UUID inexistente)
            sid_all, fid_all, _ = await create_session(
                tenant_id=str(tid_a),
                user_id=str(sa_id),
                username=fx["sa_a_username"],
                full_name="All-Routers SA A",
                role=SystemRoleEnum.SERVICE_ACCOUNT.value,
                ip_address="127.0.0.1",
                user_agent="pytest-mcp-rls-all",
            )
            token_all = create_jwt_access_token(
                user_id=str(sa_id),
                tenant_id=str(tid_a),
                tenant_slug=fx["slug_a"],
                session_id=sid_all,
                role=SystemRoleEnum.SERVICE_ACCOUNT.value,
                all_routers=True,
                preferred_username=fx["sa_a_username"],
            )
            headers_all = {"Authorization": f"Bearer {token_all}"}
            missing_rid = str(uuid.uuid4())
            try:
                for target_rid in (str(r_b1.id), missing_rid):
                    for tool_name, base_args in (
                        ("rosgrid_check_fleet_cves", {}),
                        ("rosgrid_get_recent_syslog", {}),
                        ("rosgrid_search_subscribers", {}),
                        ("rosgrid_list_router_backups", {}),
                        ("rosgrid_get_operational_context", {}),
                        ("rosgrid_inspect_isp_services", {"scope": "sla_history"}),
                        ("rosgrid_inspect_isp_services", {"scope": "optical_boxes"}),
                        ("rosgrid_inspect_isp_services", {"scope": "sdwan_tunnels"}),
                        ("rosgrid_query_historical_metrics", {"window": "1h", "metric": "sla"}),
                    ):
                        r_all_404 = await client.post(
                            "/api/v1/mcp",
                            headers=headers_all,
                            json={
                                "jsonrpc": "2.0",
                                "id": f"all404-{tool_name}-{base_args.get('scope', 'x')}",
                                "method": "tools/call",
                                "params": {"name": tool_name, "arguments": {**base_args, "router_id": target_rid}},
                            },
                        )
                        assert r_all_404.status_code == 404, (
                            f"all_r=True {tool_name}({base_args}, {target_rid}) devolvió {r_all_404.status_code}"
                        )
            finally:
                await fake_redis.delete(f"rg:{tid_a}:rt_family:{fid_all}")

            # 5. #36 query_historical_metrics sin router_id: solo SlaProbeMetric de R1
            r_hist = await _rpc(
                client,
                "h1",
                "tools/call",
                {"name": "rosgrid_query_historical_metrics", "arguments": {"window": "1h", "metric": "sla"}},
            )
            hist_data = json.loads(r_hist.json()["result"]["content"][0]["text"])["data"]
            assert hist_data["sla_history"]["samples_count"] == 1
            assert hist_data["sla_history"]["recent_samples"][0]["router_id"] == str(r_a1.id)

            # 6. resources/read inventory & maintenance -> solo R1; topology/l2 -> 403 (l2_topology_enabled=False)
            r_res_inv = await _rpc(client, "r1", "resources/read", {"uri": "rosgrid://tenant/inventory/summary"})
            assert r_res_inv.status_code == 200
            inv_json = json.loads(r_res_inv.json()["result"]["contents"][0]["text"])
            assert [r["id"] for r in inv_json["routers"]] == [str(r_a1.id)]

            r_res_mnt = await _rpc(client, "r2", "resources/read", {"uri": "rosgrid://tenant/maintenance/active"})
            assert r_res_mnt.status_code == 200
            mnt_json = json.loads(r_res_mnt.json()["result"]["contents"][0]["text"])
            assert [w["title"] for w in mnt_json["windows"]] == ["Maint R1"]

            r_res_l2 = await _rpc(client, "r3", "resources/read", {"uri": "rosgrid://tenant/topology/l2"})
            assert r_res_l2.status_code == 403

            # 7. #35 resolución de abonado en PG17 con INET /24 (R1) vs /32 en router prohibido (R2)
            from fastapi import HTTPException

            from src.services.mcp_tools.tier3_diagnostics import _resolve_target_subscriber

            engine_chk = create_async_engine(_db_url(), echo=False)
            restricted_claims = {
                "tid": str(tid_a),
                "sub": str(sa_id),
                "rol": SystemRoleEnum.SERVICE_ACCOUNT.value,
                "all_r": False,
            }
            try:
                async with AsyncSession(engine_chk, expire_on_commit=False) as check_db:
                    await set_tenant_context(check_db, tid_a, is_superadmin=False)
                    resolved_a1 = await _resolve_target_subscriber(
                        check_db, tid_a, sa_id, restricted_claims, {"target_ip": "100.64.55.10"}
                    )
                    assert resolved_a1.id == fx["sub_a1"].id
                    with pytest.raises(HTTPException) as exc_r2_sub:
                        await _resolve_target_subscriber(
                            check_db, tid_a, sa_id, restricted_claims, {"target_ip": "100.64.55.20"}
                        )
                    assert exc_r2_sub.value.status_code == 404
            finally:
                await engine_chk.dispose()

            # 8. Rate limit real en KeyDB registró clave mcp:ratelimit:read:<tid>:<uid>
            read_bucket_val = await fake_redis.get(f"mcp:ratelimit:read:{tid_a}:{sa_id}")
            assert read_bucket_val is not None and int(read_bucket_val) >= 10
    finally:
        await fake_redis.delete(
            f"rg:{tid_a}:rt_family:{fid}",
            f"rg:{tid_a}:user_sessions:{sa_id}",
            f"mcp:ratelimit:read:{tid_a}:{sa_id}",
            f"mcp:ratelimit:mut:{tid_a}:{sa_id}",
        )
