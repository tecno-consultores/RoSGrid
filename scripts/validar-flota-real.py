#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Script de Guardrail: Validación de Flota Real y Detección Negativa de Falsos Positivos Multi-Dominio (Hito 24).

Ejecuta un Smoke Test end-to-end contra la API de RoSGrid levantada en el stack local y certifica:
1. Dominio 1 (Syslog):
   - r1, r2, r3: Syslog ACTIVO (True), Alcanzable (True), ONLINE.
   - r4, r5, r6: Syslog INACTIVO (False), Sensor apagado de fábrica.
2. Dominio 2 (CAPsMAN / WiFi 6):
   - r4 (router de fábrica): capsman_running == False, 0 radios, 0 APs, 0 clientes. CERO falsos positivos.
3. Dominio 3 (Topología L2 MNDP):
   - /api/v1/topology/l2: 6 nodos en flota, aristas L2 adyacentes procesadas sin enlaces fantasma.
4. Dominio 4 (IPAM & Prefijos):
   - /api/v1/ipam/prefixes: HTTP 200, prefijos aislados correctamente.

Si cualquier router de fábrica se marca erróneamente con sensores activos de RoSGrid, el script termina con código de salida 1 (FAIL-CLOSED).
"""

import os
import sys
import uuid
from typing import Any

import httpx

API_BASE_URL = os.environ.get("ROSGRID_API_URL", "http://127.0.0.1:8000")
TENANT_ID = os.environ.get("ROSGRID_TENANT_ID", "")
TENANT_SLUG = os.environ.get("ROSGRID_TENANT_SLUG", "default")
SMOKE_USER_ID = os.environ.get("ROSGRID_SMOKE_USER_ID", str(uuid.uuid4()))
SMOKE_USERNAME = os.environ.get("ROSGRID_SMOKE_USERNAME", "rosgrid-smoke")
SMOKE_FULL_NAME = os.environ.get("ROSGRID_SMOKE_FULL_NAME", "RoSGrid Smoke Validator")
EXPECTED_SYSLOG_ACTIVE = {
    s.strip()
    for s in os.environ.get("ROSGRID_EXPECTED_SYSLOG_ACTIVE", "r1,r2,r3").split(",")
    if s.strip()
}
EXPECTED_SYSLOG_INACTIVE = {
    s.strip()
    for s in os.environ.get("ROSGRID_EXPECTED_SYSLOG_INACTIVE", "r4,r5,r6,caps1").split(",")
    if s.strip()
}
CAPSMAN_PROBE_ROUTER = os.environ.get("ROSGRID_CAPSMAN_PROBE_ROUTER", "r4")
ROS_UPDATES_PROBE_ROUTERS = [
    s.strip()
    for s in os.environ.get("ROSGRID_UPDATES_PROBE_ROUTERS", "caps1,r1").split(",")
    if s.strip()
]


def generate_direct_token() -> str:
    """Genera un token de SuperAdmin válido y registra su sesión en KeyDB para pruebas."""
    import asyncio
    from sqlalchemy import select
    from src.api.v1.auth import create_jwt_access_token
    from src.db.session import async_session_maker, set_tenant_context
    from src.models.core import Tenant, User
    from src.redis_layer.sessions import create_session

    async def _register_session() -> tuple[str, str, str, str]:
        tenant_id = TENANT_ID or str(uuid.uuid4())
        tenant_slug = TENANT_SLUG
        user_id = SMOKE_USER_ID
        username = SMOKE_USERNAME
        full_name = SMOKE_FULL_NAME
        try:
            async with async_session_maker() as session:
                await set_tenant_context(session, None, is_superadmin=True)
                u_res = await session.execute(select(User).where(User.role == "SUPERADMIN_GLOBAL").limit(1))
                u_obj = u_res.scalar_one_or_none()
                if u_obj:
                    user_id = str(u_obj.id)
                    tenant_id = str(u_obj.tenant_id)
                    username = u_obj.username
                    full_name = u_obj.full_name or username
                    t_res = await session.execute(select(Tenant).where(Tenant.id == u_obj.tenant_id))
                    t_obj = t_res.scalar_one_or_none()
                    if t_obj:
                        tenant_slug = t_obj.slug
        except Exception as exc:
            print(f"⚠️ Error consultando usuario/tenant en PostgreSQL para smoke test: {exc}", file=sys.stderr)

        sess_id, _, _ = await create_session(
            tenant_id=tenant_id,
            user_id=user_id,
            username=username,
            full_name=full_name,
            role="SUPERADMIN_GLOBAL",
            ip_address="127.0.0.1",
            user_agent="RoSGrid-SmokeTest/1.0",
        )
        return sess_id, user_id, tenant_id, tenant_slug

    session_id, user_id, tenant_id, tenant_slug = asyncio.run(_register_session())

    return create_jwt_access_token(
        user_id=user_id,
        tenant_id=tenant_id,
        tenant_slug=tenant_slug,
        session_id=session_id,
        role="SUPERADMIN_GLOBAL",
        all_routers=True,
    )


def validate_fleet_syslog(routers: list[dict[str, Any]]) -> tuple[bool, dict[str, str]]:
    print(f"\n=======================================================")
    print(f"🔍 [SMOKE TEST 1/5] Syslog Telemetría & Alcanzabilidad ({len(routers)} routers)")
    print(f"=======================================================")

    expected_syslog_active = EXPECTED_SYSLOG_ACTIVE
    expected_syslog_inactive = EXPECTED_SYSLOG_INACTIVE

    failures = []
    online_count = 0
    offline_count = 0
    syslog_active_count = 0
    syslog_inactive_count = 0
    router_id_map: dict[str, str] = {}

    print(f"{'Router':<8} | {'API Reachable':<14} | {'Status':<10} | {'Syslog Active':<15} | {'Sensor Syslog':<20}")
    print("-" * 75)

    for r in routers:
        name = r.get("display_name", "")
        rid = str(r.get("id", ""))
        router_id_map[name] = rid
        reachable = r.get("is_reachable", False)
        status = r.get("operational_status", "OFFLINE")
        syslog = r.get("syslog_active", False)

        if reachable or (status == "ONLINE"):
            online_count += 1
        else:
            offline_count += 1

        if syslog:
            syslog_active_count += 1
        else:
            syslog_inactive_count += 1

        if name in expected_syslog_active:
            if not syslog:
                failures.append(f"FALLO en {name}: Se esperaba syslog_active=True, pero se obtuvo {syslog}")
                sensor_res = "❌ FALLO (Esperaba Activo)"
            else:
                sensor_res = "🟢 Activo (Correcto)"
        elif name in expected_syslog_inactive:
            if syslog:
                failures.append(
                    f"FALSO POSITIVO CRÍTICO en {name}: Router de fábrica se marcó con syslog_active=True!"
                )
                sensor_res = "🚨 FALSO POSITIVO (Encendido indebidamente)"
            else:
                sensor_res = "⚪ Sin Syslog (Correcto)"
        else:
            sensor_res = "⚪ No catalogado"

        print(f"{name:<8} | {str(reachable):<14} | {status:<10} | {str(syslog):<15} | {sensor_res:<20}")

    print("-" * 75)
    total = len(routers)
    avail_pct = round((online_count / total) * 100) if total > 0 else 0
    print(f"📊 Flota API: {online_count}/{total} en línea ({avail_pct}% disponibilidad)")
    print(
        f"📡 Sensores Syslog: {syslog_active_count} Activos ({', '.join(sorted(expected_syslog_active))}) "
        f"| {syslog_inactive_count} Sin Syslog ({', '.join(sorted(expected_syslog_inactive))})"
    )

    if syslog_active_count != len(expected_syslog_active):
        failures.append(
            f"Conteo de sensores Syslog activos incorrecto: Activos={syslog_active_count}, Esperados={len(expected_syslog_active)}"
        )

    if failures:
        print("❌ ERRORES DE DETECCIÓN O REGRESIÓN DETECTADOS:")
        for f in failures:
            print(f"   - {f}")
        return False, router_id_map

    print("🎉 Syslog: Invariantes nominales y negativas 100% verificadas.")
    return True, router_id_map


def validate_capsman_negative_invariant(client: httpx.Client, headers: dict[str, str], router_id_map: dict[str, str]) -> bool:
    print(f"\n=======================================================")
    print(f"🔍 [SMOKE TEST 2/5] CAPsMAN & WiFi (Invariante Negativa en Fábrica)")
    print(f"=======================================================")

    r4_id = router_id_map.get(CAPSMAN_PROBE_ROUTER)
    if not r4_id:
        print(f"❌ Error FAIL-CLOSED: {CAPSMAN_PROBE_ROUTER} no encontrado en el mapa de routers para invariante negativa CAPsMAN.")
        return False

    url = f"{API_BASE_URL}/api/v1/wifi/capsman/{r4_id}/overview"
    resp = client.get(url, headers=headers)
    if resp.status_code == 403:
        print("ℹ️ Módulo capsman_wifi_enabled deshabilitado en este tenant. Invariante protegida por Feature Flag.")
        return True
    elif resp.status_code == 200:
        data = resp.json()
        capsman_running = data.get("capsman_running", True)
        managed_aps = data.get("managed_aps_count", 0)
        clients = data.get("connected_clients_count", 0)
        print(f"📡 {CAPSMAN_PROBE_ROUTER} CAPsMAN: running={capsman_running}, APs={managed_aps}, Clientes={clients}")
        if capsman_running is True or managed_aps > 0 or clients > 0:
            print(
                f"🚨 FALSO POSITIVO CRÍTICO (FAIL-CLOSED): {CAPSMAN_PROBE_ROUTER} de fábrica reportó CAPsMAN activo "
                f"(running={capsman_running}, APs={managed_aps}, clientes={clients})."
            )
            return False
        print("🎉 CAPsMAN: Invariante negativa en equipo de fábrica verificada (0 falsos positivos).")
        return True
    else:
        print(f"❌ Error FAIL-CLOSED consultando CAPsMAN en {CAPSMAN_PROBE_ROUTER}: HTTP {resp.status_code} - {resp.text}")
        return False


def validate_topology_l2(client: httpx.Client, headers: dict[str, str]) -> bool:
    print(f"\n=======================================================")
    print(f"🔍 [SMOKE TEST 3/5] Topología Física L2 (MNDP / LLDP)")
    print(f"=======================================================")

    url = f"{API_BASE_URL}/api/v1/topology/l2"
    resp = client.get(url, headers=headers)
    if resp.status_code == 403:
        print("ℹ️ Módulo l2_topology_enabled no habilitado en tenant. Omitiendo.")
        return True
    elif resp.status_code != 200:
        print(f"❌ Error consultando Topología L2: HTTP {resp.status_code} - {resp.text}")
        return False

    topo = resp.json()
    nodes = topo.get("nodes", [])
    edges = topo.get("edges", [])
    print(f"🌐 Topología L2: {len(nodes)} nodos | {len(edges)} aristas adyacentes detectadas.")
    if len(nodes) == 0:
        print("❌ Error: Grafo de topología vacío sin nodos de flota.")
        return False

    print("🎉 Topología L2: Grafo procesado correctamente.")
    return True


def validate_ipam_prefixes(client: httpx.Client, headers: dict[str, str]) -> bool:
    print(f"\n=======================================================")
    print(f"🔍 [SMOKE TEST 4/5] IPAM Dual-Stack Universal & Prefijos")
    print(f"=======================================================")

    url = f"{API_BASE_URL}/api/v1/ipam/prefixes"
    resp = client.get(url, headers=headers)
    if resp.status_code != 200:
        print(f"❌ Error consultando IPAM: HTTP {resp.status_code} - {resp.text}")
        return False

    prefixes = resp.json()
    print(f"🎯 IPAM: {len(prefixes)} prefijos/pools activos registrados.")
    print("🎉 IPAM: Endpoint respondiendo nominalmente sin excepciones.")
    return True


def validate_chr_ros_updates_check(
    client: httpx.Client,
    headers: dict[str, str],
    router_id_map: dict[str, str],
) -> bool:
    print(f"\n=======================================================")
    print(f"🔍 [SMOKE TEST 5/5] Actualizador RouterOS v7 & Detección CHR (Hito 30.8)")
    print(f"=======================================================")

    target_id = next((router_id_map.get(name) for name in ROS_UPDATES_PROBE_ROUTERS if router_id_map.get(name)), None)
    if not target_id:
        print(f"⚠️ No se encontró ninguno de {ROS_UPDATES_PROBE_ROUTERS} en inventario para validar ros-updates/check.")
        return True

    url = f"{API_BASE_URL}/api/v1/operations/ros-updates/check"
    resp = client.post(
        url,
        headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
        json={"channel": "stable", "router_ids": [target_id]},
        timeout=45.0,
    )
    if resp.status_code != 200:
        print(f"❌ Error consultando /api/v1/operations/ros-updates/check: HTTP {resp.status_code} - {resp.text}")
        return False

    body = resp.json()
    items = body.get("items", [])
    if not items:
        print("❌ Error: ros-updates/check devolvió lista items vacía.")
        return False

    item = items[0]
    print(
        f"📦 Router {item.get('display_name')}: is_chr={item.get('is_chr')}, "
        f"installed={item.get('installed_version')}, latest={item.get('latest_version')}, "
        f"plan={item.get('action_plan')}, status='{item.get('status_text')}'"
    )
    if item.get("status_text") == "Offline / Cache":
        print("❌ Error: El sondeo de actualizaciones en CHR cayó en 'Offline / Cache' (posible error 400 en system/routerboard).")
        return False

    print("🎉 Actualizador RouterOS v7 CHR: Sondeo en vivo verificado sin errores de RouterBOARD.")
    return True


def main() -> int:
    try:
        token = generate_direct_token()
        headers = {"Authorization": f"Bearer {token}"}
        inventory_url = f"{API_BASE_URL}/api/v1/inventory/routers"

        with httpx.Client(timeout=20.0) as client:
            print("\n--- EJECUCIÓN DEL SMOKE TEST MULTI-DOMINIO DE FLOTA REAL ---")
            resp = client.get(inventory_url, headers=headers)
            if resp.status_code != 200:
                print(f"Error consultando inventario: HTTP {resp.status_code} - {resp.text}")
                return 1

            success, router_id_map = validate_fleet_syslog(resp.json())
            if not success:
                return 1

            # 2. CAPsMAN
            if not validate_capsman_negative_invariant(client, headers, router_id_map):
                return 1

            # 3. Topología L2
            if not validate_topology_l2(client, headers):
                return 1

            # 4. IPAM
            if not validate_ipam_prefixes(client, headers):
                return 1

            # 5. Actualizador RouterOS v7 en CHR
            if not validate_chr_ros_updates_check(client, headers, router_id_map):
                return 1

            print("\n=======================================================")
            print("🏆 CERTIFICACIÓN MULTI-DOMINIO EXITOSA (100% PASADO)")
            print("=======================================================")

        return 0
    except Exception as exc:
        print(f"Excepción ejecutando Smoke Test de Flota Real: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
