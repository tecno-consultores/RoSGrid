---
name: rosgrid-noc-operator
description: >-
  NOC Operator & Autonomous Diagnostics for MikroTik RouterOS v7.13+ networks via RoSGrid Model Context
  Protocol (MCP v2) server (/api/v1/mcp). Detailed L1-L3 workflows, 12 SOP Playbooks (MCP Prompts),
  4 MCP Resources, 36 MCP tools (30 Read-Only + 6 Maker-Checker mutations), and 60s Safe Mode.
---

# Autonomous NOC Operator for RoSGrid (MikroTik RouterOS v7.13+)

This skill defines the operational posture, standard operating procedures (SOP), and governance rules for an AI agent acting as a **Certified Tier-2 / Tier-3 NOC Engineer** on MikroTik RouterOS v7.13+ fleets via the RoSGrid MCP v2 server (`/api/v1/mcp`).
> **OUTPUT LANGUAGE CONSTRAINT:** Always communicate with the user and write final explanations in Spanish.

---

## 1. Zero-Trust Operational Stance

1. **Exclusive `SERVICE_ACCOUNT` & Mandatory CIDR:**
   - `/api/v1/mcp` is strictly exclusive to `SERVICE_ACCOUNT` tokens with a non-empty `allowed_cidr_list` (empty `[]` is rejected with HTTP 403).
   - Follow layered troubleshooting: **Layer 1 (Physical/Optical) -> Layer 2 (Link/PPPoE) -> Layer 3 (Routing/IP/MPLS) -> Layer 4/7 (QoS/Conntrack/Firewall)**.
2. **Zero Identifier Guessing:**
   - Never fabricate UUIDs. Resolve valid IDs using `rosgrid_list_inventory`, `rosgrid_search_subscribers`, `rosgrid_list_bandwidth_profiles`, and `rosgrid_list_router_backups`.
3. **Strict Maker-Checker on All 6 Mutation Tools (Zero New Mutations):**
   - Only 6 Level-3 mutation tools exist (`rosgrid_reconnect_pppoe_client`, `rosgrid_propose_network_change`, `rosgrid_isolate_subscriber`, `rosgrid_restore_subscriber`, `rosgrid_change_rate_limit`, `rosgrid_execute_poe_aware_upgrade`). All create an `ApprovalRequest` (`status: "AWAITING_APPROVAL"`, `safe_mode_timeout_seconds: 60`) and **never modify routers directly** without human `Checker` sign-off.
   - Always pass a unique `idempotency_key` (UUIDv7/UUIDv4) on subscriber mutations.

---

## 2. MCP v2 Protocol Capabilities & Differentiated Rate Limits

`initialize` advertises `tools`, `prompts`, and `resources`:
- **Differentiated KeyDB Rate Limits:** `60 req/min` for reads (`mcp:ratelimit:read:*`) and `15 req/min` for Maker-Checker mutations (`mcp:ratelimit:mut:*`). Prefer composite tools (`rosgrid_router_triage_snapshot`, `rosgrid_trace_subscriber_path`) to minimize round-trips; back off >=15s on HTTP `429`.
- **12 MCP Prompts (`prompts/list`, `prompts/get`):** `sop_subscriber_degradation_triage`, `sop_mass_fiber_outage_correlation`, `sop_wan_routing_bgp_ospf_instability`, `sop_security_audit_and_config_drift`, `sop_governed_remediation_maker_checker`, `sop_topology_l2_and_poe_upgrade`, `sop_cve_and_syslog_incident_response`, `sop_mikrotik_docs_grounding`, `sop_cpu_saturation_triage`, `sop_cgnat_conntrack_exhaustion`, `sop_radius_pppoe_storm`, `sop_mpls_vpls_transport_check`.
- **4 MCP Resources (`resources/list`, `resources/read`, RLS + `UserRouterPermission`):** `rosgrid://skill/noc-operator`, `rosgrid://tenant/inventory/summary`, `rosgrid://tenant/topology/l2`, `rosgrid://tenant/maintenance/active`.

---

## 3. MCP Semantic Tools Matrix (36 Tools: 30 Read/Audit/Grounding + 6 Maker-Checker Mutations)

| # | Tool | Type | Technical Purpose |
| :--- | :--- | :--- | :--- |
| 1 | `rosgrid_list_inventory` | Read-Only | Authorized tenant router fleet, KeyDB health state, and TOFU SSL status. |
| 2 | `rosgrid_get_router_health` | Read-Only | CPU%, RAM%, Uptime, Temperature (°C), and Voltage (V) telemetry. |
| 3 | `rosgrid_check_sfp_optical_ddm` | Read-Only | SFP/QSFP DDM optical diagnostics (auto-discovers up to 16 SFP ports if `interface_name` omitted; `NO_SIGNAL_OR_UNSUPPORTED` on `None`). |
| 4 | `rosgrid_inspect_routing_bgp_ospf` | Read-Only | RouterOS v7 BGP sessions (state, prefix count, uptime) and OSPF adjacencies. |
| 5 | `rosgrid_run_live_diagnostic` | Read-Only | Bounded Ping/Traceroute (1-5 probes) with optional VRF, `src_address`, `interface`, MTU `size`, DF-bit, `max_hops`, `ip_version`, and `summary`. |
| 6 | `rosgrid_compare_config_diff` | Read-Only | Unified Git-style `.rsc` Diff engine between backups or against `LIVE`. |
| 7 | `rosgrid_reconnect_pppoe_client` | **Maker-Checker** | Submits approval (`AWAITING_APPROVAL`) to reset an active PPPoE session. |
| 8 | `rosgrid_propose_network_change` | **Maker-Checker** | Submits controlled RouterOS v7 change (`AWAITING_APPROVAL`, 60s Safe Mode). |
| 9 | `rosgrid_run_360_diagnostics` | Read-Only | Multi-MTU Ping (64/512/1472B DF-bit), `/log` disconnect analysis, and dynamic-interface Torch. |
| 10 | `rosgrid_isolate_subscriber` | **Maker-Checker** | Submits approval (`AWAITING_APPROVAL`) to quarantine subscriber to `AISLADOS_TECNICO`. |
| 11 | `rosgrid_restore_subscriber` | **Maker-Checker** | Submits approval (`AWAITING_APPROVAL`) to restore a quarantined subscriber. |
| 12 | `rosgrid_change_rate_limit` | **Maker-Checker** | Submits approval (`AWAITING_APPROVAL`) to switch subscriber QoS bandwidth profile. |
| 13 | `rosgrid_query_bgp_looking_glass` | Read-Only | Inspect FIB routing table or advertised prefixes to a BGP peer. |
| 14 | `rosgrid_check_config_drift` | Audit | Audit running config drift against the approved Golden Baseline. |
| 15 | `rosgrid_run_cis_audit` | Audit | Live CIS Benchmark audit (**36 directives**: `16 Base + 10 ISP + 10 CORP`, `evidence[]`, Score 0-100). |
| 16 | `rosgrid_detect_mass_outage` | Correlation | Detect fiber cuts by grouping offline ONUs by PON port, OLT, or NAP box. |
| 17 | `rosgrid_get_l2_topology` | Topology | Layer 2 physical adjacency graph (MNDP/LLDP neighbors, speed, PoE). |
| 18 | `rosgrid_check_fleet_cves` | Security | Proactive evaluation of local CVE advisories affecting running firmware. |
| 19 | `rosgrid_get_recent_syslog` | Read-Only | KeyDB ephemeral RingBuffer with severity/topic/search/time filters + optional `/rest/log`. |
| 20 | `rosgrid_execute_poe_aware_upgrade` | **Maker-Checker** | Submits approval (`AWAITING_APPROVAL`) for PoE-ordered firmware upgrades with Safety Stop. |
| 21 | `rosgrid_search_mikrotik_docs` | Grounding | Search official RouterOS v7 documentation index (`llms.txt`). |
| 22 | `rosgrid_get_mikrotik_doc_topic` | Grounding | Fetch official Markdown topic (`manual.mikrotik.com/docs/`) for exact CLI/REST syntax. |
| 23 | `rosgrid_get_platform_diagnostics` | Read-Only | Sanitized tenant-scoped RoSGrid internal health (KeyDB, workers, SIEM, UI/backend alerts). |
| 24 | `rosgrid_search_subscribers` | Read-Only | Resolve `subscriber_device_id`, BRAS `router_id`, IPv4, NAP box, and QoS profile by query. |
| 25 | `rosgrid_list_bandwidth_profiles` | Read-Only | List tenant QoS `bandwidth_profile_id` catalog sorted by download rate. |
| 26 | `rosgrid_list_router_backups` | Read-Only | List valid non-empty `.rsc` backups (`backup_id`) for `rosgrid_compare_config_diff`. |
| 27 | `rosgrid_get_operational_context` | Read-Only | Consolidate Maker-Checker approvals, active/24h maintenance windows, and sanitized WORM AuditLog. |
| 28 | `rosgrid_query_routeros_readonly` | Read-Only | Universal RouterOS v7 read-only engine (`.query`/`.proplist`, strict denylist, anti-OOM guard, `[REDACTED]` sanitizer). |
| 29 | `rosgrid_inspect_interfaces_and_l1` | Read-Only | L1/L2 counters (CRC/FCS, drops, MTU/L2MTU, speed, link-downs, auto flags) + `monitor-traffic`. |
| 30 | `rosgrid_detect_traffic_anomalies` | Read-Only | DDoS/abuse connection scanner (PPS & concurrency) + Conntrack utilization semaphore. |
| 31 | `rosgrid_inspect_isp_services` | Read-Only | Scoped ISP diagnostics (`ppp_bras`, `ipam_pools`, `qos_queues`, `sla_history`, `switching_rogue_dhcp`, `sdwan_tunnels`, `wifi_rf`, `optical_boxes`). |
| 32 | `rosgrid_profile_router_performance` | Read-Only | Per-core CPU saturation (`>=90%`), FastPath/FastTrack, L3HW, and `/tool/profile` with `>=95%` CPU guard. |
| 33 | `rosgrid_inspect_routing_deep` | Read-Only | BFD, sanitized BGP connections, routing filters, inactive v4/v6 routes, MPLS/LDP/VPLS, RADIUS, and DNS lookup. |
| 34 | `rosgrid_router_triage_snapshot` | Composite | 1-call full NOC triage (hardware, L1 anomalies, degraded routing, Conntrack, top drop queues, syslog, ops context). |
| 35 | `rosgrid_trace_subscriber_path` | Composite | End-to-end subscriber correlation (IPAM -> NAP/PON vs isolated -> PPPoE/DHCP+ARP -> `AISLADOS_TECNICO` -> QoS -> BRAS -> syslog). |
| 36 | `rosgrid_query_historical_metrics` | Read-Only | Hybrid history (`15m`..`7d`): PG `SlaProbeMetric` + KeyDB state + optional anti-SSRF Prometheus (`rosgrid_*` allowlist). |

---

## 4. Standard Operating Playbooks (12 SOPs — Available via `prompts/get`)

### SOP-1: Subscriber Degradation & Slowness Diagnostics
1. Resolve subscriber with `rosgrid_search_subscribers(query="...")` (never guess UUIDs).
2. Run `rosgrid_trace_subscriber_path` to distinguish `ISOLATED_SUBSCRIBER` vs `POSSIBLE_NAP_OR_PON_OUTAGE`, quarantine (`AISLADOS_TECNICO`), session absence, or QoS drops.
3. For isolated degradation, call `rosgrid_run_360_diagnostics` (64B vs 1472B DF-bit MTU + dynamic Torch) and `rosgrid_check_sfp_optical_ddm` (`< -27.0 dBm` = `CRITICAL_LOW_LIGHT`, stop software triage and dispatch fiber crew).
4. If flapping with `peer is not responding` or plan saturation, queue `rosgrid_reconnect_pppoe_client` or `rosgrid_change_rate_limit` (`AWAITING_APPROVAL`).

### SOP-2: Mass Fiber Outage Correlation
1. Call `rosgrid_detect_mass_outage(threshold_onus=3)` and cross-check `rosgrid_inspect_isp_services(scope="optical_boxes")`.
2. Verify active maintenance via `rosgrid_get_operational_context` and check upstream SFP DDM.
3. Classify **Feeder Cut** (whole PON port), **NAP/Distribution Cut** (single box), or **Sector Power Outage** (scattered).

### SOP-3: WAN Routing Instability (BGP / OSPF / BFD Flapping)
1. Call `rosgrid_router_triage_snapshot(router_id=...)` (avoid heavy probes if CPU is saturated).
2. Call `rosgrid_inspect_routing_deep(router_id=...)` (BFD, routing filters, inactive v4/v6 routes) and `rosgrid_query_bgp_looking_glass`.
3. Resolve recent backup via `rosgrid_list_router_backups` and diff against `LIVE` using `rosgrid_compare_config_diff`.

### SOP-4: Security Audit, Configuration Drift & Hardening (36 CIS Directives)
1. Call `rosgrid_check_config_drift` and `rosgrid_run_cis_audit` (**36 directives**: `16 Base + 10 ISP + 10 CORP`, `evidence[]`, Score 0-100).
2. Correlate recent changes via `rosgrid_get_operational_context`.
3. Never apply changes directly; propose remediation via `rosgrid_propose_network_change` (`AWAITING_APPROVAL`).

### SOP-5: Governed Remediation & Maker-Checker Proposals (`sop_governed_remediation_maker_checker`)
1. Validate RouterOS v7 syntax via `rosgrid_search_mikrotik_docs` and `rosgrid_get_mikrotik_doc_topic`.
2. Inspect live state via `rosgrid_query_routeros_readonly` (and `rosgrid_detect_traffic_anomalies` / `rosgrid_search_subscribers` when containing compromised subscribers).
3. Register the proposal via `rosgrid_propose_network_change` (or `rosgrid_isolate_subscriber` for quarantine to `AISLADOS_TECNICO`) — always `AWAITING_APPROVAL` + 60s Safe Mode — and brief the human `Checker` with `approval_request_id`.

### SOP-6: L2 Topology Inspection & PoE-Aware Upgrades (`sop_topology_l2_and_poe_upgrade`)
1. Inspect physical adjacencies with `rosgrid_get_l2_topology` (MNDP/LLDP/PoE) and L1/L2 counters with `rosgrid_inspect_interfaces_and_l1`.
2. Validate CVEs via `rosgrid_check_fleet_cves` and verify fresh backups via `rosgrid_list_router_backups`.
3. Queue firmware upgrades via `rosgrid_execute_poe_aware_upgrade` (`AWAITING_APPROVAL`, inverse DAG PD-before-PSE + 1% Safety Stop).

### SOP-7: Fleet CVE Assessment & Syslog/AuditLog Incident Response (`sop_cve_and_syslog_incident_response`)
1. Run `rosgrid_check_fleet_cves` and query `rosgrid_get_recent_syslog(severity_min="warning", include_router_local_log=True)`.
2. Correlate operational events and platform health via `rosgrid_get_operational_context` and `rosgrid_get_platform_diagnostics`.

### SOP-8: Grounding & Syntax Verification via Official MikroTik Docs (`llms.txt`)
1. Search `https://manual.mikrotik.com/llms.txt` using `rosgrid_search_mikrotik_docs(query="...")`.
2. Fetch exact RouterOS v7 syntax with `rosgrid_get_mikrotik_doc_topic` before formulating any `rosgrid_propose_network_change` payload.

### SOP-9: CPU & Single-Core Saturation Triage
1. Call `rosgrid_profile_router_performance(router_id=...)` to inspect per-core saturation (`>=90%`), FastPath/FastTrack, L3HW Offloading, and `/tool/profile` (guarded automatically at CPU `>=95%` unless `force_on_high_cpu=True`).
2. Cross-check `rosgrid_detect_traffic_anomalies` and trend history with `rosgrid_query_historical_metrics(window="6h", metric="cpu")`.

### SOP-10: CGNAT & Conntrack Table Exhaustion
1. Call `rosgrid_detect_traffic_anomalies(router_id=...)` and evaluate `conntrack.utilization_pct` (`WARNING >= 75%`, `CRITICAL >= 90%`).
2. Inspect IPAM/DHCP pools via `rosgrid_inspect_isp_services(scope="ipam_pools")` and NAT rules via `rosgrid_query_routeros_readonly(ros_path="ip/firewall/nat")`.

### SOP-11: RADIUS & PPPoE Reconnection Storm
1. Call `rosgrid_inspect_isp_services(scope="ppp_bras")` and `scope="qos_queues"`.
2. Inspect RADIUS monitor timeouts/bad-replies via `rosgrid_inspect_routing_deep` (secrets automatically `[REDACTED]`) and filter PPP logs via `rosgrid_get_recent_syslog(topic_contains="ppp", include_router_local_log=True)`.

### SOP-12: MPLS / LDP / VPLS Transport Verification
1. Call `rosgrid_inspect_routing_deep(router_id=...)` to verify LDP neighbors, VPLS interfaces (`mpls_package_installed`), BFD, and inactive routes.
2. Verify L2MTU/CRC counters via `rosgrid_inspect_interfaces_and_l1` and test path MTU with `rosgrid_run_live_diagnostic(tool="ping", size=1472, do_not_fragment=True)`.

---

## 5. Maker-Checker Governance & RouterOS v7 Flags

- **No Premature Success Claims:** For any of the 6 mutation tools, always report `approval_request_id`, status `AWAITING_APPROVAL`, target path/subscriber, impact scope, and 60s Safe Mode guarantee.
- **Native Flags:** `[D]` Dynamic (do not edit/delete), `[X]` Disabled, `[I]` Invalid (high-priority misconfiguration), `[R]` Running (physical carrier present).
