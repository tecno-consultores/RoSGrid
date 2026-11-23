# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Pruebas unitarias para Bridge VLAN Filtering (/interface/bridge/vlan), Subinterfaces VLAN (/interface/vlan) y Firewall parity."""

import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from src.api.v1.webfig_firewall import list_rules
from src.api.v1.webfig_interfaces import (
    create_bridge_vlan,
    create_vlan,
    delete_bridge_vlan,
    delete_vlan,
    update_bridge_vlan,
)
from src.schemas.webfig_l1_net import (
    BridgeVlanCreateRequest,
    BridgeVlanUpdateRequest,
    VlanCreateRequest,
)


@pytest.fixture
def mock_claims() -> dict:
    return {
        "sub": str(uuid.uuid4()),
        "tid": str(uuid.uuid4()),
        "rol": "SUPERADMIN_GLOBAL",
    }


@pytest.mark.asyncio
async def test_create_bridge_vlan_safe_mode(mock_claims: dict):
    router_id = uuid.uuid4()
    payload = BridgeVlanCreateRequest(
        bridge="bridge-lan",
        vlan_ids="10,20,30",
        tagged="ether1,bridge-lan",
        untagged="ether2",
        comment="VLANs Corporativas",
        disabled=False,
    )
    mock_db = AsyncMock()
    mock_db.add = MagicMock()
    mock_db_exec = MagicMock()
    mock_db_exec.scalar_one_or_none.return_value = None
    mock_db.execute.return_value = mock_db_exec
    mock_client = AsyncMock()
    mock_client.put.return_value = {"ret": "*1"}

    with (
        patch("src.api.v1.webfig_interfaces.get_router_and_client", return_value=(AsyncMock(), mock_client)),
        patch("src.api.v1.webfig_interfaces.execute_safe_mutation", new_callable=AsyncMock) as mock_safe,
    ):
        mock_safe.return_value = {"status": "success", "action": "create", "menu": "interface/bridge/vlan"}
        res = await create_bridge_vlan(
            router_id=router_id,
            payload=payload,
            claims=mock_claims,
            db=mock_db,
        )
        assert res["status"] == "success"
        assert res["menu"] == "interface/bridge/vlan"
        mock_safe.assert_awaited_once()


@pytest.mark.asyncio
async def test_update_and_delete_bridge_vlan(mock_claims: dict):
    router_id = uuid.uuid4()
    item_id = "*A1"
    patch_payload = BridgeVlanUpdateRequest(
        vlan_ids="10-50",
        tagged="ether1,sfp-sfpplus1",
        comment="Rango Expandido",
    )
    mock_db = AsyncMock()
    mock_db.add = MagicMock()
    mock_db_exec = MagicMock()
    mock_db_exec.scalar_one_or_none.return_value = None
    mock_db.execute.return_value = mock_db_exec
    mock_client = AsyncMock()
    mock_client.get.return_value = {"vlan-ids": "10"}

    with (
        patch("src.api.v1.webfig_interfaces.get_router_and_client", return_value=(AsyncMock(), mock_client)),
        patch("src.api.v1.webfig_interfaces.execute_safe_mutation", new_callable=AsyncMock) as mock_safe,
    ):
        mock_safe.return_value = {"status": "success", "action": "set"}
        res_update = await update_bridge_vlan(
            router_id=router_id,
            item_id=item_id,
            payload=patch_payload,
            claims=mock_claims,
            db=mock_db,
        )
        assert res_update["status"] == "success"

        mock_safe.return_value = {"status": "success", "action": "delete"}
        res_del = await delete_bridge_vlan(
            router_id=router_id,
            item_id=item_id,
            claims=mock_claims,
            db=mock_db,
        )
        assert res_del["status"] == "success"


@pytest.mark.asyncio
async def test_create_and_delete_interface_vlan(mock_claims: dict):
    router_id = uuid.uuid4()
    payload = VlanCreateRequest(
        name="vlan100-mgmt",
        vlan_id=100,
        interface="bridge-lan",
        mtu=1500,
        comment="Management VLAN",
    )
    mock_db = AsyncMock()
    mock_db.add = MagicMock()
    mock_db_exec = MagicMock()
    mock_db_exec.scalar_one_or_none.return_value = None
    mock_db.execute.return_value = mock_db_exec
    mock_client = AsyncMock()

    with (
        patch("src.api.v1.webfig_interfaces.get_router_and_client", return_value=(AsyncMock(), mock_client)),
        patch("src.api.v1.webfig_interfaces.execute_safe_mutation", new_callable=AsyncMock) as mock_safe,
    ):
        mock_safe.return_value = {"status": "success", "action": "create", "menu": "interface/vlan"}
        res_create = await create_vlan(
            router_id=router_id,
            payload=payload,
            claims=mock_claims,
            db=mock_db,
        )
        assert res_create["status"] == "success"

        mock_safe.return_value = {"status": "success", "action": "delete"}
        res_del = await delete_vlan(
            router_id=router_id,
            item_id="*VLAN1",
            claims=mock_claims,
            db=mock_db,
        )
        assert res_del["status"] == "success"


@pytest.mark.asyncio
async def test_firewall_list_rules_address_lists_and_connections_delegation(mock_claims: dict):
    router_id = uuid.uuid4()
    mock_db = AsyncMock()

    with (
        patch("src.api.v1.webfig_firewall.list_address_lists", new_callable=AsyncMock) as mock_addr,
        patch("src.api.v1.webfig_firewall.list_connections", new_callable=AsyncMock) as mock_conn,
    ):
        mock_addr.return_value = [{"list": "blocklist", "address": "192.168.1.50"}]
        mock_conn.return_value = [{"protocol": "tcp", "src-address": "10.0.0.2", "dst-address": "8.8.8.8"}]

        # Test address-list call
        res_addr = await list_rules(
            router_id=router_id,
            proto="ip",
            table_type="address-list",
            refresh=False,
            claims=mock_claims,
            db=mock_db,
        )
        assert len(res_addr) == 1
        assert res_addr[0]["list"] == "blocklist"
        mock_addr.assert_awaited_once()

        # Test connections call
        res_conn = await list_rules(
            router_id=router_id,
            proto="ip",
            table_type="connections",
            refresh=False,
            claims=mock_claims,
            db=mock_db,
        )
        assert len(res_conn) == 1
        assert res_conn[0]["protocol"] == "tcp"
        mock_conn.assert_awaited_once()


@pytest.mark.asyncio
async def test_firewall_support_l2_maker_checker_interception():
    from fastapi.responses import JSONResponse

    from src.api.v1.webfig_firewall import (
        create_address_list,
        create_rule,
        delete_address_list,
        delete_rule,
        update_rule,
    )
    from src.schemas.webfig_firewall import (
        AddressListCreateRequest,
        FirewallRuleCreateRequest,
        FirewallRuleUpdateRequest,
    )

    router_id = uuid.uuid4()
    l2_claims = {
        "sub": str(uuid.uuid4()),
        "tid": str(uuid.uuid4()),
        "rol": "SUPPORT_L2",
    }
    mock_db = AsyncMock()
    mock_db.add = MagicMock()
    mock_exec_res = MagicMock()
    mock_exec_res.scalar_one_or_none.return_value = None
    mock_exec_res.scalars.return_value.all.return_value = []
    mock_db.execute.return_value = mock_exec_res
    fake_router = MagicMock(id=router_id)
    fake_client = AsyncMock()
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=None)

    # Sin permiso de escritura sobre el router debe fallar 403 ANTES de interceptar en Maker-Checker
    with (
        patch(
            "src.api.v1.webfig_firewall.get_router_and_client",
            AsyncMock(side_effect=HTTPException(status_code=403, detail="Permiso insuficiente")),
        ),
        pytest.raises(HTTPException) as exc_fw_403,
    ):
        await create_rule(
            router_id=router_id,
            proto="ip",
            table_type="filter",
            payload=FirewallRuleCreateRequest(chain="input", action="accept", comment="L2 rule"),
            claims=l2_claims,
            db=mock_db,
        )
    assert exc_fw_403.value.status_code == 403

    with patch("src.api.v1.webfig_firewall.get_router_and_client", AsyncMock(return_value=(fake_router, fake_client))):
        res_create = await create_rule(
            router_id=router_id,
            proto="ip",
            table_type="filter",
            payload=FirewallRuleCreateRequest(chain="input", action="accept", comment="L2 rule"),
            claims=l2_claims,
            db=mock_db,
        )
        assert isinstance(res_create, JSONResponse)
        assert res_create.status_code == 202

        res_update = await update_rule(
            router_id=router_id,
            proto="ip",
            table_type="filter",
            rule_id="*1",
            payload=FirewallRuleUpdateRequest(disabled=True),
            claims=l2_claims,
            db=mock_db,
        )
        assert isinstance(res_update, JSONResponse)
        assert res_update.status_code == 202

        res_del = await delete_rule(
            router_id=router_id,
            proto="ip",
            table_type="filter",
            rule_id="*1",
            claims=l2_claims,
            db=mock_db,
        )
        assert isinstance(res_del, JSONResponse)
        assert res_del.status_code == 202

        res_al_create = await create_address_list(
            router_id=router_id,
            proto="ip",
            payload=AddressListCreateRequest(list="bogons", address="10.99.0.0/16"),
            claims=l2_claims,
            db=mock_db,
        )
        assert isinstance(res_al_create, JSONResponse)
        assert res_al_create.status_code == 202

        res_al_del = await delete_address_list(
            router_id=router_id,
            proto="ip",
            item_id="*AL1",
            claims=l2_claims,
            db=mock_db,
        )
        assert isinstance(res_al_del, JSONResponse)
        assert res_al_del.status_code == 202


@pytest.mark.asyncio
async def test_webfig_vlan_l1_maker_checker_and_deduplication():
    import json
    from datetime import UTC, datetime, timedelta

    from fastapi.responses import JSONResponse

    from src.api.v1.webfig_interfaces import create_vlan
    from src.models.operations import ApprovalRequest, ApprovalStatusEnum, CriticalActionTypeEnum
    from src.schemas.webfig_l1_net import VlanCreateRequest

    router_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    user_id = uuid.uuid4()
    l1_claims = {
        "sub": str(user_id),
        "tid": str(tenant_id),
        "rol": "SUPPORT_L1",
    }

    from src.models.core import UserRouterPermission
    from src.models.inventory import Router, SSLTrustStatusEnum

    mock_db = AsyncMock()
    mock_db.add = MagicMock()
    mock_exec_res = MagicMock()
    mock_exec_res.scalar_one_or_none.return_value = None
    mock_exec_res.scalars.return_value.all.return_value = []
    mock_db.execute.return_value = mock_exec_res

    # Caso negativo: usuario L1 sin permiso asignado sobre router recibe 403 antes de Maker-Checker
    mock_no_perm = MagicMock()
    mock_no_perm.scalar_one_or_none.return_value = None
    mock_db.execute.return_value = mock_no_perm
    with pytest.raises(HTTPException) as exc_vlan_403:
        await create_vlan(
            router_id=router_id,
            payload=VlanCreateRequest(name="vlan20", vlan_id=20, interface="ether1", comment="VLAN L1"),
            claims=l1_claims,
            db=mock_db,
        )
    assert exc_vlan_403.value.status_code == 403

    l1_perm = UserRouterPermission(
        tenant_id=tenant_id,
        user_id=user_id,
        router_id=router_id,
        can_read=True,
        can_write_layer1=True,
        bypass_maker_checker=False,
    )
    router_stub = Router(
        id=router_id,
        tenant_id=tenant_id,
        display_name="r1-vlan-test",
        api_base_url="https://10.0.0.1",
        api_port=443,
        ssl_trust_status=SSLTrustStatusEnum.TRUSTED_PINNED,
        ssl_sha256_fingerprint="AA:BB",
    )
    mock_perm_res = MagicMock()
    mock_perm_res.scalar_one_or_none.return_value = l1_perm
    mock_router_res = MagicMock()
    mock_router_res.scalar_one_or_none.return_value = router_stub
    mock_empty_dup = MagicMock()
    mock_empty_dup.scalars.return_value.all.return_value = []
    mock_db.execute.side_effect = [mock_perm_res, mock_router_res, mock_perm_res, mock_empty_dup]

    with patch("src.api.v1.webfig_common._create_client_from_vault", return_value=AsyncMock()):
        res_vlan = await create_vlan(
            router_id=router_id,
            payload=VlanCreateRequest(name="vlan20", vlan_id=20, interface="ether1", comment="VLAN L1"),
            claims=l1_claims,
            db=mock_db,
        )
    assert isinstance(res_vlan, JSONResponse)
    assert res_vlan.status_code == 202
    assert mock_db.add.call_count == 1

    # Deduplicación cuando ya existe la misma petición en estado PENDING
    existing_req = ApprovalRequest(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        router_id=router_id,
        action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        status=ApprovalStatusEnum.PENDING,
        summary="Crear VLAN vlan20",
        requester_justification="VLAN L1",
        ros_rest_method="PUT",
        ros_rest_path="/interface/vlan",
        request_payload={"name": "vlan20", "vlan-id": 20, "interface": "ether1", "comment": "VLAN L1"},
        requested_by=user_id,
        expires_at=datetime.now(UTC) + timedelta(hours=24),
        created_at=datetime.now(UTC),
    )

    mock_dup_res = MagicMock()
    mock_dup_scalars = MagicMock()
    mock_dup_scalars.all.return_value = [existing_req]
    mock_dup_res.scalars.return_value = mock_dup_scalars
    mock_db.execute.side_effect = [mock_perm_res, mock_router_res, mock_perm_res, mock_dup_res]

    with patch("src.api.v1.webfig_common._create_client_from_vault", return_value=AsyncMock()):
        res_dup = await create_vlan(
            router_id=router_id,
            payload=VlanCreateRequest(name="vlan20", vlan_id=20, interface="ether1", comment="VLAN L1"),
            claims=l1_claims,
            db=mock_db,
        )
    assert isinstance(res_dup, JSONResponse)
    assert res_dup.status_code == 202
    dup_body = json.loads(res_dup.body.decode("utf-8"))
    assert dup_body["deduplicated"] is True
    assert dup_body["approval_request_id"] == str(existing_req.id)
    assert mock_db.add.call_count == 1


@pytest.mark.asyncio
async def test_mikrotik_client_error_global_handler():
    from starlette.requests import Request

    from src.main import app
    from src.mikrotik.client import (
        MikrotikApiError,
        MikrotikAuthFailedError,
        MikrotikClientError,
        MikrotikConnectionError,
    )

    handler = app.exception_handlers[MikrotikClientError]
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/test",
        "query_string": b"",
        "headers": [],
    }
    req = Request(scope)

    res_api = await handler(req, MikrotikApiError(400, "failure: pool with such name exists"))
    assert res_api.status_code == 400

    res_auth = await handler(req, MikrotikAuthFailedError("Invalid credentials"))
    assert res_auth.status_code == 502

    res_conn = await handler(req, MikrotikConnectionError("No route to host"))
    assert res_conn.status_code == 502


@pytest.mark.asyncio
async def test_update_interface_invalidates_wireguard_vlan_and_bridge_caches(mock_claims: dict) -> None:
    """Certifica que update_interface invalida /interface, /interface/ethernet, /interface/vlan, /interface/bridge y /interface/wireguard (Spec 96)."""
    from src.api.v1.webfig_interfaces import update_interface
    from src.schemas.webfig_l1_net import UpdateInterfaceRequest

    router_id = uuid.uuid4()
    mock_db = AsyncMock()
    mock_db.add = MagicMock()
    mock_db_exec = MagicMock()
    mock_db_exec.scalar_one_or_none.return_value = None
    mock_db.execute.return_value = mock_db_exec
    mock_client = AsyncMock()
    mock_client.get.return_value = {".id": "*B", "name": "miprueba", "type": "wg", "mtu": "1420"}

    with (
        patch("src.api.v1.webfig_interfaces.get_router_and_client", return_value=(AsyncMock(), mock_client)),
        patch("src.api.v1.webfig_interfaces.execute_safe_mutation", new_callable=AsyncMock) as mock_safe,
        patch("src.api.v1.webfig_interfaces.invalidate_webfig_cache", new_callable=AsyncMock) as mock_inv,
    ):
        mock_safe.return_value = {"status": "success", "action": "set"}
        res = await update_interface(
            router_id=router_id,
            item_id="*B",
            payload=UpdateInterfaceRequest(comment="Túnel WG r1", mtu=1420),
            claims=mock_claims,
            db=mock_db,
        )
        assert res["status"] == "success"
        invalidated_paths = [call.args[3] for call in mock_inv.await_args_list]
        assert "/interface" in invalidated_paths
        assert "/interface/wireguard" in invalidated_paths
        assert "/interface/vlan" in invalidated_paths
        assert "/interface/bridge" in invalidated_paths


@pytest.mark.asyncio
async def test_ipv6_firewall_rules_and_connections_crud(mock_claims: dict) -> None:
    """Certifica que webfig_firewall soporta proto='ipv6' para listar, crear, editar, eliminar y consultar conexiones en /ipv6/firewall/* (Spec 98)."""
    from src.api.v1.webfig_firewall import (
        create_rule,
        delete_rule,
        list_connections,
        list_rules,
        update_rule,
    )
    from src.schemas.webfig_firewall import (
        FirewallRuleCreateRequest,
        FirewallRuleUpdateRequest,
    )

    router_id = uuid.uuid4()
    mock_db = AsyncMock()
    mock_db.add = MagicMock()
    mock_db_exec = MagicMock()
    mock_db_exec.scalar_one_or_none.return_value = None
    mock_db.execute.return_value = mock_db_exec
    mock_client = AsyncMock()
    mock_client.get.return_value = {".id": "*v6_1", "chain": "forward", "action": "accept"}

    with (
        patch("src.api.v1.webfig_firewall.get_router_and_client", return_value=(AsyncMock(), mock_client)),
        patch("src.api.v1.webfig_firewall.cached_mikrotik_get", new_callable=AsyncMock) as mock_cached,
        patch("src.api.v1.webfig_firewall.execute_safe_mutation", new_callable=AsyncMock) as mock_safe,
        patch("src.api.v1.webfig_firewall.invalidate_webfig_cache", new_callable=AsyncMock),
    ):
        mock_cached.return_value = [{".id": "*v6_1", "chain": "input", "protocol": "icmpv6", "action": "accept"}]
        rules = await list_rules(
            router_id=router_id, proto="ipv6", table_type="filter", refresh=True, claims=mock_claims, db=mock_db
        )
        assert len(rules) == 1
        assert mock_cached.await_args.args[3] == "/ipv6/firewall/filter"

        mock_safe.return_value = {"ret": "*v6_2"}
        res_create = await create_rule(
            router_id=router_id,
            proto="ipv6",
            table_type="filter",
            payload=FirewallRuleCreateRequest(
                chain="input", action="accept", protocol="icmpv6", comment="Allow ICMPv6"
            ),
            claims=mock_claims,
            db=mock_db,
        )
        assert res_create["ret"] == "*v6_2"

        mock_safe.return_value = {"status": "updated"}
        res_upd = await update_rule(
            router_id=router_id,
            proto="ipv6",
            table_type="filter",
            rule_id="*v6_1",
            payload=FirewallRuleUpdateRequest(comment="Updated IPv6 rule"),
            claims=mock_claims,
            db=mock_db,
        )
        assert res_upd["status"] == "updated"

        mock_safe.return_value = {"status": "deleted"}
        res_del = await delete_rule(
            router_id=router_id,
            proto="ipv6",
            table_type="filter",
            rule_id="*v6_1",
            claims=mock_claims,
            db=mock_db,
        )
        assert res_del["status"] == "deleted"

        await list_connections(router_id=router_id, proto="ipv6", refresh=True, claims=mock_claims, db=mock_db)
        assert mock_cached.await_args.args[3] == "/ipv6/firewall/connection"
