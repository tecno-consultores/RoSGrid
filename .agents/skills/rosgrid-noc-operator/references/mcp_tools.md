# RoSGrid MCP Tools Catalog (`/api/v1/mcp`)

This document details the input parameters, schemas, and governance directives for all **36 MCP tools** (30 Read-Only/Audit/Grounding/Composite + 6 Maker-Checker Mutations), **12 MCP Prompts** (`prompts/list`, `prompts/get`), and **4 MCP Resources** (`resources/list`, `resources/read`) exposed by the RoSGrid MCP v2 server (`POST /api/v1/mcp`) exclusively for `SERVICE_ACCOUNT` tokens with a non-empty `allowed_cidr_list`. Differentiated KeyDB rate limits: `60 req/min` reads (`ROSGRID_MCP_READ_RATE_LIMIT_PER_MIN`) and `15 req/min` mutations (`ROSGRID_MCP_MUTATION_RATE_LIMIT_PER_MIN`).

---

## 1. Observability & Fleet Inventory (Read-Only)

### `rosgrid_list_inventory`
- **Description:** Lists authorized MikroTik routers for the tenant with ID, name, identity, model, RouterOS v7 version, KeyDB health status, and TOFU SSL certificate state.
- **Parameters:**
  - `status_filter` (string, optional): Filter by status (e.g. `ONLINE`, `OFFLINE`, `DEGRADED_HIGH_LOAD`).
  - `role_filter` (string, optional): Filter by label or role (e.g. `CORE_BGP`, `DISTRIBUTION`, `ACCESS_PPPOE`).

### `rosgrid_get_router_health`
- **Description:** Queries ephemeral KeyDB state and `/rest/system/resource` + `/rest/system/health`, returning CPU%, RAM%, disk space, Uptime, Temperature (°C), and Voltage (V).
- **Parameters:**
  - `router_id` (string UUID, required): Router identifier.

### `rosgrid_check_sfp_optical_ddm`
- **Description:** Queries DDM optical diagnostics for SFP/SFP+/QSFP transceivers (`sfp_rx_power_dbm`, `sfp_tx_power_dbm`, `sfp_temperature_c`, `sfp_voltage_v`, `sfp_tx_bias_ma`, `sfp_wavelength_nm`, `link_status`, `rate`, `sfp_module_present`, `sfp_rx_loss`, `sfp_tx_fault`) and classifies optical health: `OPTIMAL`, `WARNING_LOW_LIGHT` (`< -22.0 dBm`), `CRITICAL_LOW_LIGHT` (`< -27.0 dBm`), `WARNING_HIGH_POWER` (`> -3.0 dBm`), or `NO_SIGNAL_OR_UNSUPPORTED` (`None`/non-finite).
- **Parameters:**
  - `router_id` (string UUID, required): Router identifier.
  - `interface_name` (string, optional): Specific SFP interface name (e.g. `sfp-sfpplus1`). When omitted, auto-discovers up to 16 SFP/SFP+/QSFP/combo interfaces from `/interface/ethernet` and returns `auto_discovered`, `total_sfp_interfaces`, `alerts_count`, and `interfaces[]` (or `status: "NO_SFP_INTERFACES_FOUND"`).

---

## 2. Routing & Network Diagnostics (Read-Only)

### `rosgrid_inspect_routing_bgp_ospf`
- **Description:** Summarizes RouterOS v7 BGP sessions (state `established`, received prefix count, uptime) and active OSPF adjacencies.
- **Parameters:**
  - `router_id` (string UUID, required): Router identifier.
  - `protocol` (string enum: `["bgp", "ospf", "all"]`, optional, default `all`).

### `rosgrid_query_bgp_looking_glass`
- **Description:** Queries FIB routing table or advertised prefixes to a specific BGP neighbor without interactive SSH.
- **Parameters:**
  - `router_id` (string UUID, required): Router identifier.
  - `query_type` (string enum: `["route", "advertised"]`, optional, default `route`).
  - `prefix` (string, optional): IPv4/IPv6 prefix or CIDR (e.g. `1.1.1.0/24`).
  - `peer_session` (string, optional): BGP peer name or IP.
  - `refresh` (boolean, optional, default `false`): If `true`, bypasses KeyDB cache and directly queries the router.

### `rosgrid_run_live_diagnostic`
- **Description:** Executes bounded Ping or Traceroute from the router to a target host, returning raw probes and a structured `summary` (min/avg/max RTT, jitter, packet loss %, or responding/timeout hops).
- **Parameters:**
  - `router_id` (string UUID, required): Router identifier.
  - `tool` (string enum: `["ping", "traceroute"]`, required).
  - `target` (string, required): Destination IP or FQDN.
  - `count` (integer, optional, range 1-5, default 4): Number of probes.
  - `vrf` (string, optional): RouterOS v7 VRF routing table name (`vrf`).
  - `src_address` (string, optional): Valid IPv4/IPv6 source address (`src-address`).
  - `interface` (string, optional): Outgoing interface name.
  - `size` (integer, optional, range 28-1500): Packet payload size in bytes.
  - `do_not_fragment` (boolean, optional): Sets DF-bit (`do-not-fragment=yes|no`) for MTU diagnostics.
  - `max_hops` (integer, optional, range 1-30): Maximum hop limit for `traceroute`.
  - `ip_version` (string enum: `["ipv4", "ipv6"]`, optional): Validates IP family consistency for `target` and `src_address`.

### `rosgrid_run_360_diagnostics`
- **Description:** Comprehensive 360° diagnostics suite: multi-MTU Ping (64B, 512B, 1472B DF-bit to diagnose MTU/fragmentation), disconnect logs from `/log`, and dynamic-interface Torch active flow sampling (returning `torch_interface_resolved`).
- **Parameters:**
  - `router_id` (string UUID, required): Router identifier.
  - `target_ip` (string, required): Subscriber or CPE IP address.
  - `device_serial` (string, optional): ONU or CPE serial number.
  - `interface` (string, optional): Interface name for Torch sampling; when omitted, dynamically resolved via `/ppp/active` -> `/ip/route/check` -> first running interface.

---

## 3. Outside Plant & Outage Correlation (Read-Only)

### `rosgrid_detect_mass_outage`
- **Description:** Spatial correlation engine detecting mass fiber cuts by clustering offline ONUs by PON port, OLT, or NAP box.
- **Parameters:**
  - `threshold_onus` (integer, optional, min 1, default 3): Minimum down ONUs in same cluster to declare outage.
  - `tenant_id` (string UUID, optional).

---

## 4. Configuration Drift, Diff, Topology, CVEs & Security Audits (Read-Only)

### `rosgrid_compare_config_diff`
- **Description:** Runs Git-style `unified_diff` across `.rsc` backups or against `LIVE` running configuration.
- **Parameters:**
  - `router_id` (string UUID, required): Router identifier.
  - `base_backup_id` (string UUID, required): Origin backup ID.
  - `target_backup_id` (string UUID or `"LIVE"`, optional): Target backup ID or live config.

### `rosgrid_check_config_drift`
- **Description:** Audits configuration drift by comparing running router state against the approved corporate Golden Baseline.
- **Parameters:**
  - `router_id` (string UUID, required): Router identifier.

### `rosgrid_run_cis_audit`
- **Description:** Executes automated live CIS Benchmark security audit for RouterOS v7, evaluating all **36 critical security directives** (`16 Base + 10 ISP + 10 CORP`, with granular `evidence[]`) and computing the Security Score (0-100).
- **Parameters:**
  - `router_id` (string UUID, required): Router identifier.

### `rosgrid_get_l2_topology`
- **Description:** Queries Layer 2 physical interconnection graph discovered via MNDP, LLDP, and CDP. Returns verified port-to-port links, link state, and negotiated speed.
- **Parameters:**
  - `router_id` (string UUID, optional): Filters direct adjacencies for that router when specified.
  - `refresh` (boolean, optional, default `false`): Force live probe bypassing the 60s KeyDB cache.

### `rosgrid_check_fleet_cves`
- **Description:** Proactively evaluates active RouterOS versions against the local sovereign CVE vulnerability catalog.
- **Parameters:**
  - `router_id` (string UUID, optional): Filter by specific router ID; if omitted, evaluates the entire fleet.

### `rosgrid_get_recent_syslog`
- **Description:** Reads recent Syslog events from the volatile KeyDB RingBuffer (up to 500 events per router in RAM) with severity/topic/text/time filtering and optional `/rest/log` local router read.
- **Parameters:**
  - `router_id` (string UUID, required): Router identifier.
  - `limit` (integer, optional, range 1-500, default `50`): Number of recent entries to return.
  - `severity_min` (string enum: `["debug", "info", "notice", "warning", "error", "critical"]`, optional): Minimum severity threshold.
  - `topic_contains` (string, optional): Substring filter on Syslog topics (e.g. `bgp`, `ppp`, `interface`).
  - `search_text` (string, optional): Case-insensitive substring search across topics and message body.
  - `since_minutes` (integer, optional, range 1-10080): Restrict KeyDB events to the last N minutes.
  - `include_router_local_log` (boolean, optional, default `false`): Also fetches and normalizes `/rest/log` directly from the router (degrades gracefully with `router_local_log_error` if router is unreachable).

---

## 5. Official MikroTik Documentation & Grounding (`llms.txt` — Read-Only)

### `rosgrid_search_mikrotik_docs`
- **Description:** Searches the official MikroTik RouterOS v7 documentation index (`https://manual.mikrotik.com/llms.txt`). Returns titles, categories, snippets, and clean Markdown URLs.
- **Parameters:**
  - `query` (string, required): RouterOS v7 command, menu, or concept.
  - `category` (string, optional): Optional documentation category filter.
  - `max_results` (integer, optional, range 1-10, default `5`): Maximum number of results to return.

### `rosgrid_get_mikrotik_doc_topic`
- **Description:** Retrieves the official Markdown documentation page from MikroTik (`https://manual.mikrotik.com/docs/*.md`) with anti-SSRF validation.
- **Parameters:**
  - `doc_path_or_url` (string, required): Full URL or relative path under `https://manual.mikrotik.com/docs/`.
  - `max_characters` (integer, optional, range 256-32000, default `8000`): Maximum character limit to return.

### `rosgrid_get_platform_diagnostics`
- **Description:** Queries a structured, `[REDACTED]`-sanitized summary of RoSGrid internal platform health (KeyDB, workers, frontend UI telemetry errors, SIEM status, and backend alerts) strictly scoped to the `SERVICE_ACCOUNT` tenant (Read-Only).
- **Parameters:**
  - `max_events` (integer, optional, range 1-50, default 25): Maximum recent error or alert events to return.
  - `min_level` (string enum: `["WARNING", "ERROR", "CRITICAL"]`, optional, default `"WARNING"`): Minimum severity level for backend alerts.

---

## 6. Governed Level-3 Mutations (All 6 Require Maker-Checker `AWAITING_APPROVAL` + 60s Safe Mode)

> **STRICT ZERO-TRUST INVARIANT (Spec 113):** None of the 6 tools below touches the router directly when called by an AI agent. Every call inserts an `ApprovalRequest` (`status: "AWAITING_APPROVAL"`, `safe_mode_timeout_seconds: 60`) and executes only after a human `Checker` approves it in `POST /api/v1/operations/approvals/{approval_id}/approve`.

### `rosgrid_reconnect_pppoe_client`
- **Description:** Queues an `ApprovalRequest` (`AWAITING_APPROVAL`) to terminate a subscriber's active PPPoE session in `/ppp/active` for clean LCP renegotiation.
- **Parameters:**
  - `router_id` (string UUID, required): Router identifier.
  - `pppoe_username` (string, required): Subscriber PPPoE username.
  - `reason` (string, required): Technical reason for reset.

### `rosgrid_isolate_subscriber`
- **Description:** Queues an `ApprovalRequest` (`AWAITING_APPROVAL`) to quarantine a subscriber into `AISLADOS_TECNICO` and switch QoS to 64k/64k.
- **Parameters:**
  - `subscriber_device_id` (string UUID, required): Subscriber device or service ID.
  - `reason` (string, optional): Reason for isolation.
  - `idempotency_key` (string UUID, optional): Idempotency key.

### `rosgrid_restore_subscriber`
- **Description:** Queues an `ApprovalRequest` (`AWAITING_APPROVAL`) to restore a quarantined subscriber to its nominal bandwidth/QoS profile.
- **Parameters:**
  - `subscriber_device_id` (string UUID, required): Subscriber device ID.
  - `idempotency_key` (string UUID, optional): Idempotency key.

### `rosgrid_change_rate_limit` *(compatible alias: `rosgrid_change_subscriber_rate_limit`)*
- **Description:** Queues an `ApprovalRequest` (`AWAITING_APPROVAL`) to modify a subscriber's bandwidth profile (Simple Queue / PCQ with Burst).
- **Parameters:**
  - `subscriber_device_id` (string UUID, required): Subscriber device ID.
  - `bandwidth_profile_id` (string UUID, required): New bandwidth profile ID.
  - `idempotency_key` (string UUID, optional): Idempotency key.

### `rosgrid_propose_network_change`
- **Description:** Submits a structural network mutation to the Maker-Checker authorization queue (`AWAITING_APPROVAL`), enforcing 60-second Safe Mode upon human approval.
- **Parameters:**
  - `router_id` (string UUID, required): Router identifier.
  - `category` (string, required): Change category (e.g. `FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE`, `ROUTING_BGP_OSPF_DEFAULT_CHANGE`).
  - `ros_path` (string, required): RouterOS REST path (e.g. `/ip/firewall/filter`).
  - `http_method` (string enum: `["POST", "PATCH", "DELETE", "PUT"]`, required).
  - `payload` (object, required): JSON object containing RouterOS v7 configuration attributes.
  - `justification` (string, required): Formal technical justification for the human approver.

### `rosgrid_execute_poe_aware_upgrade`
- **Description:** Queues an `ApprovalRequest` (`AWAITING_APPROVAL`) to run a mass firmware upgrade with PoE-aware topological ordering (PD devices before PSE switches) and 1% Safety Stop.
- **Parameters:**
  - `router_ids` (array of string UUID, required): Target router IDs.
  - `channel` (string enum: `["stable", "long-term", "testing", "development"]`, optional, default `"stable"`): Official RouterOS v7 update channel.
  - `target_version` (string, optional): Target RouterOS v7 version (e.g. `7.18.2`).
  - `auto_upgrade_firmware` (boolean, optional, default `true`): Automatically upgrade RouterBOOT firmware after reboot.
  - `poe_aware` (boolean, optional, default `true`): Process in inverse DAG topological stages avoiding power loss on dependent PDs.
  - `safety_stop_threshold_percent` (number, optional, range 0.1-100.0, default `1.0`): Failure percentage threshold to halt execution (also accepts alias `safety_stop_threshold_pct`).
  - `justification` (string, optional): Formal maintenance justification.

---

## 7. Discovery, Read-Only Universal, Tier-3 ISP & Composite Tools (#24–#36 — Read-Only)

- **`rosgrid_search_subscribers`** (`isp_module_enabled`): Searches tenant `SubscriberDevice` records by `query` (PPPoE, IPv4, ONU serial, MAC, PON, NAP), `router_id` (enforces tenant ownership `404` + `UserRouterPermission` `403`), `status`, `reachability_status`, `optical_box`, `limit` (1–50).
- **`rosgrid_list_bandwidth_profiles`** (`isp_module_enabled`): Lists tenant `BandwidthProfile` entries sorted by `rate_down_kbps` (`query`, `limit` 1–100).
- **`rosgrid_list_router_backups`**: Lists valid non-empty `.rsc` `RouterBackup` entries for a `router_id` (`limit` 1–50) to feed `rosgrid_compare_config_diff`.
- **`rosgrid_get_operational_context`**: Consolidates sanitized `ApprovalRequest` items, active/upcoming 24h `MaintenanceWindow` entries, and sanitized WORM `AuditLog` events (`router_id`, `approval_request_id`, `status`, `since_hours` 1–168, `limit` 1–30).
- **`rosgrid_query_routeros_readonly`**: Universal RouterOS v7 read-only engine (`router_id`, `ros_path`, `filters`, `proplist`, `limit` 1–100) with strict Zero-Trust denylist (`MCP_FORBIDDEN_ROS_PATHS`), high-cardinality anti-OOM guard (`HIGH_CARDINALITY_ROS_PATHS`), and recursive `[REDACTED]` sanitizer.
- **`rosgrid_inspect_interfaces_and_l1`**: L1/L2 counters (`rx-fcs-error`, drops, MTU/L2MTU, speed, `link-downs`, automatic flags `LINK_DOWN`/`CRC_ERRORS`/`PACKET_DROPS`/`SPEED_DEGRADED_100M`/`FLAPPING_HIGH_LINK_DOWNS`) and `monitor-traffic` sampling (`router_id`, `interface_names`, `include_traffic_sample`, `only_anomalies`).
- **`rosgrid_detect_traffic_anomalies`** (`ipfix_analytics_enabled`): DDoS/abuse scanner (`threshold_pps`, `threshold_conns`) + `/ip/firewall/connection/tracking` utilization semaphore (`OPTIMAL`/`WARNING >= 75%`/`CRITICAL >= 90%`).
- **`rosgrid_inspect_isp_services`**: Scoped read-only diagnostics (`scope`: `ppp_bras`, `ipam_pools`, `qos_queues`, `sla_history`, `switching_rogue_dhcp`, `sdwan_tunnels`, `wifi_rf`, `optical_boxes`; optional `router_id` with tenant ownership `404` + `UserRouterPermission` `403`, `limit` 1–100) with dynamic tenant feature flag checks and strict negative invariants.
- **`rosgrid_profile_router_performance`**: Per-core CPU saturation (`>= 90%`), FastPath/FastTrack, L3HW Offloading (CHR-safe), and bounded `/tool/profile` (`1..3s`) guarded automatically at CPU `>= 95%` unless `force_on_high_cpu=True`.
- **`rosgrid_inspect_routing_deep`** (`bgp_looking_glass_enabled`): BFD sessions, sanitized BGP connections, routing filters, inactive IPv4/IPv6 routes, MPLS/LDP/VPLS (`mpls_package_installed` graceful degradation), sanitized RADIUS + monitor stats, and RFC-validated optional `dns_test_domain` (`/tool/dns-lookup` with clean fallback to `POST ip/dns/cache/print` via `.query`).
- **`rosgrid_router_triage_snapshot`**: 1-call composite NOC snapshot (hardware/CPU cores, L1 anomalies, degraded BGP/OSPF/BFD, Conntrack, top 5 drop queues, critical syslog, maintenance/approvals/audit).
- **`rosgrid_trace_subscriber_path`** (`isp_module_enabled`): End-to-end subscriber correlation (`subscriber_device_id` | `pppoe_username` | `target_ip`) across IPAM, NAP/PON neighbor correlation (`ISOLATED_SUBSCRIBER` vs `POSSIBLE_NAP_OR_PON_OUTAGE`), server-side `.query`-filtered BRAS reads (`ppp/active`, `ip/dhcp-server/lease`, `ip/arp`, `ip/firewall/address-list`, `queue/simple` with safe GET fallback), `AISLADOS_TECNICO`, QoS queue, BRAS health, and syslog.
- **`rosgrid_query_historical_metrics`**: Hybrid history (`window`: `15m|1h|6h|24h|7d`, `metric`: `all|sla|cpu|memory|temperature|voltage|uptime|status|syslog_critical`, optional `router_id`) combining PostgreSQL `SlaProbeMetric`, KeyDB state, and optional anti-SSRF Prometheus (`ROSGRID_PROMETHEUS_QUERY_URL`) with closed `rosgrid_*` PromQL templates.

---

## 8. MCP v2 Prompts (12 SOPs) & Resources (4 URIs)

- **Prompts (`prompts/list`, `prompts/get`):** `sop_subscriber_degradation_triage`, `sop_mass_fiber_outage_correlation`, `sop_wan_routing_bgp_ospf_instability`, `sop_security_audit_and_config_drift`, `sop_governed_remediation_maker_checker`, `sop_topology_l2_and_poe_upgrade`, `sop_cve_and_syslog_incident_response`, `sop_mikrotik_docs_grounding`, `sop_cpu_saturation_triage`, `sop_cgnat_conntrack_exhaustion`, `sop_radius_pppoe_storm`, `sop_mpls_vpls_transport_check`.
- **Resources (`resources/list`, `resources/read`, RLS + `UserRouterPermission`):** `rosgrid://skill/noc-operator`, `rosgrid://tenant/inventory/summary`, `rosgrid://tenant/topology/l2`, `rosgrid://tenant/maintenance/active`.
