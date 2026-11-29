// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { test, expect, type Page, type Route } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';

type AxePage = ConstructorParameters<typeof AxeBuilder>[0]['page'];

const MIME_JSON = 'application/json';
const MOCK_CSRF = 'e2e-mock-csrf-token';
const MOCK_SESSION_ID = 'e2e-mock-session-id';
const MOCK_TENANT_ID = '01928900-0000-7000-8000-000000000010';
const MOCK_TENANT_SLUG = 'isp-norte';
const MOCK_ROUTER_ID = 'r1';

const STATIC_OSM_TILE_BASE64 =
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==';

const ROLES = {
  SUPERADMIN_GLOBAL: 'SUPERADMIN_GLOBAL',
  TENANT_ADMIN: 'TENANT_ADMIN',
  SUPERVISOR: 'SUPERVISOR',
  SUPPORT_L3: 'SUPPORT_L3',
  SUPPORT_L2: 'SUPPORT_L2',
  SUPPORT_L1: 'SUPPORT_L1',
  FIELD_TECH: 'FIELD_TECH',
  INVENTORY_MANAGER: 'INVENTORY_MANAGER',
  AUDITOR: 'AUDITOR',
  NOC_MONITOR: 'NOC_MONITOR',
  SERVICE_ACCOUNT: 'SERVICE_ACCOUNT',
} as const;

const CANONICAL_ROLES: readonly string[] = [
  ROLES.SUPERADMIN_GLOBAL,
  ROLES.TENANT_ADMIN,
  ROLES.SUPERVISOR,
  ROLES.SUPPORT_L3,
  ROLES.SUPPORT_L2,
  ROLES.SUPPORT_L1,
  ROLES.FIELD_TECH,
  ROLES.INVENTORY_MANAGER,
  ROLES.AUDITOR,
  ROLES.NOC_MONITOR,
  ROLES.SERVICE_ACCOUNT,
];

const LEGACY_FORBIDDEN_ROLES: readonly string[] = ['SECURITY_OFFICER', 'BILLING_ADMIN', 'GUEST'];

const ROUTES = {
  ROOT: '/',
  LOGIN: '/login',
  DASHBOARD: '/dashboard',
  INVENTORY: '/inventory',
  USERS: '/users',
  SESSIONS: '/sessions',
  APPROVALS: '/approvals',
  AUDIT_LOGS: '/audit-logs',
  BACKUPS: '/backups',
  BULK_OPS: '/bulk-ops',
  FIELD_OPS: '/field-ops',
  SUBSCRIBERS_MAP: '/subscribers/map',
  TOPOLOGY_L2: '/topology/l2',
  MAINTENANCE_WINDOWS: '/inventory/maintenance-windows',
  COMPLIANCE: '/enterprise/compliance',
  NOC_WALLBOARD: '/noc-wallboard',
  TENANTS: '/admin/tenants',
  IPAM: '/ipam',
  WEBFIG_LIVE: `/routers/${MOCK_ROUTER_ID}/webfig/live`,
  WEBFIG_INTERFACES: `/routers/${MOCK_ROUTER_ID}/webfig/interfaces`,
  WEBFIG_BRIDGE: `/routers/${MOCK_ROUTER_ID}/webfig/bridge`,
  WEBFIG_IP: `/routers/${MOCK_ROUTER_ID}/webfig/ip`,
  WEBFIG_FIREWALL: `/routers/${MOCK_ROUTER_ID}/webfig/firewall`,
  WEBFIG_ROUTING: `/routers/${MOCK_ROUTER_ID}/webfig/routing`,
  WEBFIG_PPP: `/routers/${MOCK_ROUTER_ID}/webfig/ppp`,
  WEBFIG_LAYER2_CERT: `/routers/${MOCK_ROUTER_ID}/webfig/layer2/certificate`,
  WEBFIG_BACKUPS: `/routers/${MOCK_ROUTER_ID}/webfig/backups`,
  WEBFIG_SYSLOG: `/routers/${MOCK_ROUTER_ID}/webfig/syslog`,
} as const;

const CRITICAL_EXPANDED_ROUTES: readonly string[] = [
  ROUTES.BACKUPS,
  ROUTES.BULK_OPS,
  ROUTES.SESSIONS,
  ROUTES.FIELD_OPS,
  ROUTES.SUBSCRIBERS_MAP,
  ROUTES.TOPOLOGY_L2,
  ROUTES.MAINTENANCE_WINDOWS,
  ROUTES.COMPLIANCE,
  ROUTES.WEBFIG_BRIDGE,
  ROUTES.WEBFIG_FIREWALL,
  ROUTES.WEBFIG_ROUTING,
  ROUTES.WEBFIG_INTERFACES,
];

const SELECTORS = {
  SHELL: '.rg-shell',
  PROFILE_TRIGGER: '#user-profile-trigger',
  USER_DROPDOWN: '.user-dropdown-menu',
  LANG_RADIOS: '.dropdown-section--lang button[role="radio"]',
  BTN_MCP: '.btn-mcp',
  BTN_MCP_MENU: '.btn-mcp-token-menu',
  GLOBAL_FOOTER: 'footer.rg-global-footer',
  ALERT_DIALOG: '[role="alertdialog"][aria-modal="true"]',
  CONFIRM_CANCEL: '.btn-confirm-cancel',
  CONFIRM_ACCEPT: '.btn-confirm-accept',
  FILTER_ROLE: '#filter-role',
  TAB_ROLES: '#tab-roles',
  PANEL_ROLES: '#tabpanel-roles',
  ROLE_CHIP: '.role-chip',
  TILE_CARD: '.tiling-grid .tile-card',
  NAV_RAIL: 'nav.rg-rail',
  MAIN_CONTENT: '#main-content',
  WEBFIG_LAYOUT: '.webfig-layout',
  ROUTER_HEADER: '.router-context-header',
  DELETE_BTN_DANGER: '.btn-table-action--danger',
  DELETE_BTN_ICON: '.btn-table-action--delete',
  WIFI_DELETE_BTN: '.rg-btn-danger-sm',
  MCP_TOTP_INPUT: '#mcp-totp-code',
  SECTION_COUNT: '.section-count',
} as const;

const AXE_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'];

const COMPLIANCE_TABS = ['drift', 'cis', 'sdwan', 'switching', 'sla', 'wifi'] as const;

interface TenantFeatureFlags {
  isp_module_enabled: boolean;
  bgp_looking_glass_enabled: boolean;
  sfp_ddm_telemetry_enabled: boolean;
  ipfix_analytics_enabled: boolean;
  enforce_maker_checker: boolean;
  auto_safemode_enforced: boolean;
  ai_mcp_integration_enabled: boolean;
  nightly_backups_enabled: boolean;
  outbound_webhooks_enabled: boolean;
  config_drift_monitoring_enabled: boolean;
  cis_audit_enabled: boolean;
  sdwan_orchestrator_enabled: boolean;
  capsman_wifi_enabled: boolean;
  sla_tracker_enabled: boolean;
  l2_topology_enabled: boolean;
  syslog_collector_enabled: boolean;
  cve_scanner_enabled: boolean;
  prometheus_fleet_exporter_enabled: boolean;
  rogue_dhcp_enabled: boolean;
  onboarding_completed: boolean;
  default_locale: string;
}

interface MockUser {
  id: string;
  username: string;
  full_name?: string;
  email: string;
  role: string;
  tenant_id: string;
  tenant_slug: string;
  totp_enabled: boolean;
  is_active: boolean;
  has_all_routers_access: boolean;
  feature_flags_override?: Record<string, string>;
  tenant_feature_flags: TenantFeatureFlags;
}

interface MockSessionItem {
  session_id: string;
  user_id: string;
  username: string;
  full_name?: string;
  role: string | null;
  ip_address: string;
  user_agent: string;
  created_at: string;
  last_active_at: string;
  seconds_since_active: number;
  is_service_account: boolean;
}

interface MockSetupOptions {
  user: MockUser;
  usersList?: MockUser[];
  sessionsList?: MockSessionItem[];
  bandwidthProfilesList?: Array<Record<string, unknown>>;
  bgpSessionsList?: Array<Record<string, unknown>>;
  onWifiDelete?: (url: string) => void;
  onFirewallDelete?: (url: string) => void;
  onBridgeDelete?: (url: string) => void;
  onTemplateDelete?: (url: string) => void;
  onMcpTokenPost?: (url: string) => void;
}

interface RuntimeGuards {
  consoleErrors: string[];
  pageErrors: string[];
  dialogs: string[];
}

function buildFeatureFlags(overrides: Partial<TenantFeatureFlags> = {}): TenantFeatureFlags {
  return {
    isp_module_enabled: true,
    bgp_looking_glass_enabled: true,
    sfp_ddm_telemetry_enabled: true,
    ipfix_analytics_enabled: true,
    enforce_maker_checker: true,
    auto_safemode_enforced: true,
    ai_mcp_integration_enabled: true,
    nightly_backups_enabled: true,
    outbound_webhooks_enabled: true,
    config_drift_monitoring_enabled: true,
    cis_audit_enabled: true,
    sdwan_orchestrator_enabled: true,
    capsman_wifi_enabled: true,
    sla_tracker_enabled: true,
    l2_topology_enabled: true,
    syslog_collector_enabled: true,
    cve_scanner_enabled: true,
    prometheus_fleet_exporter_enabled: true,
    rogue_dhcp_enabled: true,
    onboarding_completed: true,
    default_locale: 'es',
    ...overrides,
  };
}

function buildMockUser(role: string, overrides: Partial<MockUser> = {}): MockUser {
  const safeName = role ? role.toLowerCase() : 'anonymous';
  return {
    id: `01928900-0000-7000-8000-${safeName.padEnd(12, '0').slice(0, 12)}`,
    username: `e2e_${safeName}`,
    full_name: `E2E ${role || 'Unknown'}`,
    email: `${safeName}@${MOCK_TENANT_SLUG}.com`,
    role,
    tenant_id: MOCK_TENANT_ID,
    tenant_slug: MOCK_TENANT_SLUG,
    totp_enabled: true,
    is_active: true,
    has_all_routers_access: true,
    tenant_feature_flags: buildFeatureFlags(),
    ...overrides,
  };
}

const MOCK_ROUTER = {
  id: MOCK_ROUTER_ID,
  tenant_id: MOCK_TENANT_ID,
  display_name: 'RB4011-Borde-Naguanagua',
  ros_identity: 'MK-BORDE-01',
  ip_address: '10.10.0.1',
  api_port: 443,
  network_role: 'WAN_BALANCER',
  admin_state: 'PRODUCTION',
  operational_status: 'ONLINE',
  is_reachable: true,
  physical_location: 'Naguanagua, Carabobo',
  latitude: 10.2645,
  longitude: -68.0102,
  serial_number: 'D4460B123456',
  ros_version: '7.16.1',
  ssl_trust_status: 'TRUSTED_PINNED',
};

function buildRbacActionsPayload(): Array<{ key: string; label: string; category: string }> {
  return [
    { key: 'TENANT_MANAGEMENT', label: 'Tenant Mgmt', category: 'Admin' },
    { key: 'USER_MANAGEMENT', label: 'User Mgmt', category: 'Admin' },
    { key: 'AUDIT_LOGS_QUERY', label: 'Audit Logs', category: 'Admin' },
    { key: 'APPROVE_MAKER_CHECKER', label: 'Maker-Checker', category: 'Ops' },
    { key: 'ENTERPRISE_CIS_DRIFT_COMPLIANCE', label: 'CIS & Drift', category: 'Enterprise' },
    { key: 'WIFI_CAPSMAN_PROVISIONING', label: 'Wi-Fi CAPsMAN', category: 'Enterprise' },
  ];
}

function buildRbacRolesPayload() {
  return CANONICAL_ROLES.map((role, idx) => ({
    role,
    title: role,
    description: `Canonical role ${role}`,
    level: idx,
    is_system_reserved: role === ROLES.SUPERADMIN_GLOBAL,
    has_custom_overrides: role === ROLES.SUPPORT_L2,
    permissions: {
      TENANT_MANAGEMENT: role === ROLES.SUPERADMIN_GLOBAL ? 'ALLOW' : 'DENY',
      USER_MANAGEMENT: role === ROLES.TENANT_ADMIN ? 'ALLOW' : 'READ_ONLY',
      AUDIT_LOGS_QUERY: 'ALLOW',
      APPROVE_MAKER_CHECKER: role === ROLES.TENANT_ADMIN ? 'ALLOW' : 'DENY',
      ENTERPRISE_CIS_DRIFT_COMPLIANCE: 'ALLOW',
      WIFI_CAPSMAN_PROVISIONING: 'ALLOW',
    },
  }));
}

async function jsonResponse(route: Route, body: unknown, status = 200): Promise<void> {
  await route.fulfill({
    status,
    contentType: MIME_JSON,
    body: JSON.stringify(body),
  });
}

async function injectAuthSession(page: Page, user: MockUser, locale = 'es'): Promise<void> {
  await page.addInitScript(
    (payload: { userJson: string; csrf: string; sessionId: string; loc: string }) => {
      window.localStorage.setItem('rosgrid_user', payload.userJson);
      window.localStorage.setItem('rosgrid_csrf', payload.csrf);
      window.localStorage.setItem('rosgrid_session_id', payload.sessionId);
      window.localStorage.setItem('rosgrid_locale', payload.loc);

      class StubAuditWebSocket {
        static readonly CONNECTING = 0;
        static readonly OPEN = 1;
        static readonly CLOSING = 2;
        static readonly CLOSED = 3;
        url: string;
        readyState = 1;
        onopen: ((ev: Event) => void) | null = null;
        onmessage: ((ev: MessageEvent<string>) => void) | null = null;
        onclose: ((ev: CloseEvent) => void) | null = null;
        onerror: ((ev: Event) => void) | null = null;
        constructor(url: string) {
          this.url = url;
          setTimeout(() => this.onopen?.(new Event('open')), 20);
        }
        send(): void {
          // noop
        }
        close(): void {
          this.readyState = 3;
        }
      }
      if (window.WebSocket) {
        (window as unknown as { WebSocket: unknown }).WebSocket = StubAuditWebSocket;
      }
    },
    {
      userJson: JSON.stringify(user),
      csrf: MOCK_CSRF,
      sessionId: MOCK_SESSION_ID,
      loc: locale,
    },
  );
}

function attachRuntimeGuards(page: Page): RuntimeGuards {
  const guards: RuntimeGuards = {
    consoleErrors: [],
    pageErrors: [],
    dialogs: [],
  };
  page.on('console', (msg) => {
    if (msg.type() === 'error') {
      const text = msg.text();
      if (text.includes('Cross-Origin-Opener-Policy header has been ignored')) {
        return;
      }
      guards.consoleErrors.push(text);
    }
  });
  page.on('pageerror', (err) => {
    guards.pageErrors.push(err.message);
  });
  page.on('dialog', async (dialog) => {
    guards.dialogs.push(`${dialog.type()}:${dialog.message()}`);
    await dialog.dismiss();
  });
  return guards;
}

async function assertZeroAxeViolations(page: Page): Promise<void> {
  const results = await new AxeBuilder({ page: page as unknown as AxePage })
    .withTags(AXE_TAGS)
    .analyze();
  expect(results.violations).toEqual([]);
}

const BRIDGE_LAN_NAME = 'bridge-lan';
const IFACE_WAN = 'ether1';
const IFACE_LAN = 'ether2';

const DEFAULT_BANDWIDTH_PROFILES: ReadonlyArray<Record<string, unknown>> = [
  {
    id: 'bp-1',
    name: 'Plan-100M',
    rate_down_kbps: 102400,
    rate_up_kbps: 51200,
    priority: 8,
    queue_type: 'pcq-download-default',
  },
];

const DEFAULT_BGP_SESSIONS: ReadonlyArray<Record<string, unknown>> = [
  {
    id: '*bgp1',
    name: 'peer-upstream-1',
    remote_address: '198.51.100.1',
    remote_as: 65001,
    state: 'established',
    prefixes_received: 1200,
    uptime: '5d 02:10:00',
  },
];

async function installWebFigMocks(page: Page, options: MockSetupOptions): Promise<void> {
  const fwRules = [
    {
      id: '*1',
      chain: 'input',
      action: 'accept',
      protocol: 'tcp',
      dst_port: '443',
      bytes: 2048,
      packets: 12,
      comment: 'Allow HTTPS',
      disabled: false,
    },
  ];
  const bridges = [
    {
      id: '*b1',
      name: BRIDGE_LAN_NAME,
      mtu: 1500,
      protocol_mode: 'rstp',
      vlan_filtering: true,
      running: true,
      disabled: false,
    },
  ];
  const bridgePorts = [
    {
      id: '*bp1',
      interface: IFACE_LAN,
      bridge: BRIDGE_LAN_NAME,
      pvid: 1,
      frame_types: 'admit-all',
      ingress_filtering: false,
      priority: '0x80',
      disabled: false,
    },
  ];
  const bridgeVlans = [
    {
      id: '*bv1',
      bridge: BRIDGE_LAN_NAME,
      vlan_ids: '10',
      tagged: IFACE_WAN,
      untagged: IFACE_LAN,
      current_tagged: IFACE_WAN,
      current_untagged: IFACE_LAN,
    },
  ];
  const bridgeHosts = [
    {
      id: '*bh1',
      mac_address: 'AA:BB:CC:DD:EE:01',
      vid: 10,
      interface: IFACE_LAN,
      bridge: BRIDGE_LAN_NAME,
      age: '5s',
      dynamic: true,
      local: false,
    },
  ];
  const webFigGetRoutes: ReadonlyArray<readonly [string, unknown]> = [
    ['/safemode/status', { active: false, remaining_seconds: 0 }],
    ['/firewall/', fwRules],
    ['/interfaces/bridge/ports', bridgePorts],
    ['/interfaces/bridge/vlans', bridgeVlans],
    ['/interfaces/bridge/hosts', bridgeHosts],
    ['/interfaces/bridge', bridges],
    [
      '/interfaces',
      [{ id: '*i1', name: IFACE_WAN, type: 'ether', running: true, disabled: false }],
    ],
    ['/routing/bgp/sessions', options.bgpSessionsList ?? DEFAULT_BGP_SESSIONS],
  ];

  await page.route('**/api/v1/routers/*/webfig/**', async (route) => {
    const url = route.request().url();
    const method = route.request().method();

    if (method === 'DELETE' && url.includes('/firewall/')) {
      options.onFirewallDelete?.(url);
      await jsonResponse(route, { status: 'deleted' });
      return;
    }
    if (method === 'DELETE' && url.includes('/interfaces/bridge')) {
      options.onBridgeDelete?.(url);
      await jsonResponse(route, { status: 'deleted' });
      return;
    }
    const matched = webFigGetRoutes.find(([segment]) => url.includes(segment));
    await jsonResponse(route, matched ? matched[1] : []);
  });
}

async function installComplianceMocks(page: Page, options: MockSetupOptions): Promise<void> {
  let ssids = [
    {
      id: '*w1',
      name: 'cfg-corp',
      ssid: 'RoSGrid-Corp',
      security_type: 'WPA3-PSK',
      vlan_id: 10,
      client_isolation: true,
      disabled: false,
    },
  ];

  await page.route('**/api/v1/compliance/**', async (route) => {
    const url = route.request().url();
    if (url.includes('cis-policies')) {
      await jsonResponse(route, { active_profile: 'CORPORATE', profile: 'CORPORATE', rules: [] });
      return;
    }
    if (url.includes('cis-audit')) {
      await jsonResponse(route, { score_percent: 95, directives: [] });
      return;
    }
    if (url.includes('golden-templates')) {
      await jsonResponse(route, []);
      return;
    }
    if (url.includes('config-drift')) {
      await jsonResponse(route, { drift_detected: false, total_drift_lines: 0, diffs: [] });
      return;
    }
    await jsonResponse(route, { status: 'ok', findings: [], items: [] });
  });

  await page.route('**/api/v1/sdwan/**', async (route) => {
    await jsonResponse(route, { total_spokes: 0, tunnels: [] });
  });
  await page.route('**/api/v1/switching/**', async (route) => {
    await jsonResponse(route, []);
  });
  await page.route('**/api/v1/sla/**', async (route) => {
    await jsonResponse(route, []);
  });
  await page.route('**/api/v1/traffic-flow/**', async (route) => {
    await jsonResponse(route, { items: [] });
  });
  await page.route('**/api/v1/wifi/**', async (route) => {
    const url = route.request().url();
    const method = route.request().method();
    if (method === 'DELETE') {
      options.onWifiDelete?.(url);
      ssids = [];
      await jsonResponse(route, { status: 'deleted' });
      return;
    }
    if (url.includes('/overview')) {
      await jsonResponse(route, {
        capsman_running: true,
        managed_aps_count: 1,
        active_radios_count: 2,
        connected_clients_count: 0,
      });
      return;
    }
    if (url.includes('/ssids')) {
      await jsonResponse(route, ssids);
      return;
    }
    await jsonResponse(route, []);
  });
}

async function installCoreMocks(page: Page, options: MockSetupOptions): Promise<void> {
  // LIFO order: register catch-all first
  await page.route('**/api/**', async (route) => {
    await jsonResponse(route, { status: 'mocked', items: [] });
  });

  await page.route('**/api/v1/auth/me', async (route) => {
    await jsonResponse(route, {
      user: options.user,
      csrf_token: MOCK_CSRF,
      session_id: MOCK_SESSION_ID,
    });
  });

  await page.route('**/api/v1/auth/bootstrap-status', async (route) => {
    await jsonResponse(route, { is_bootstrapped: true, registration_enabled: true });
  });

  await page.route('**/api/v1/health**', async (route) => {
    await jsonResponse(route, { status: 'healthy', database: 'connected', redis: 'connected' });
  });

  await page.route(/\/api\/v1\/tenants(\/|\?|$)/, async (route) => {
    if (route.request().url().includes('/features')) {
      await jsonResponse(route, options.user.tenant_feature_flags);
      return;
    }
    await jsonResponse(route, {
      items: [
        {
          id: MOCK_TENANT_ID,
          slug: MOCK_TENANT_SLUG,
          name: 'ISP Norte',
          status: 'ACTIVE',
          max_routers_quota: 50,
          max_users_quota: 25,
        },
      ],
    });
  });

  await page.route(/\/api\/v1\/inventory\/routers(\/|\?|$)/, async (route) => {
    const isDetail = /\/inventory\/routers\/[^/?]+/.test(route.request().url());
    await jsonResponse(route, isDetail ? MOCK_ROUTER : [MOCK_ROUTER]);
  });

  await page.route('**/api/v1/inventory/cves**', async (route) => {
    await jsonResponse(route, {
      auto_synced: false,
      total_cves: 0,
      affected_routers: 0,
      critical_count: 0,
      high_count: 0,
      items: [],
    });
  });

  await page.route(/\/api\/v1\/users(\/|\?|$)/, async (route) => {
    const url = route.request().url();
    if (url.includes('/mcp-token') && route.request().method() === 'POST') {
      options.onMcpTokenPost?.(url);
      await jsonResponse(route, {
        token: 'rg_mcp_e2e_secret_token_value', // secret-scan-ignore
        expires_at: '2027-11-20T00:00:00Z',
        tenant_slug: MOCK_TENANT_SLUG,
      });
      return;
    }
    if (url.includes('registration-toggle')) {
      await jsonResponse(route, { registration_enabled: true });
      return;
    }
    await jsonResponse(route, options.usersList ?? [options.user]);
  });

  await page.route('**/api/v1/rbac/**', async (route) => {
    const url = route.request().url();
    if (url.includes('/actions')) {
      await jsonResponse(route, buildRbacActionsPayload());
      return;
    }
    if (url.includes('/roles') && route.request().method() === 'GET') {
      await jsonResponse(route, buildRbacRolesPayload());
      return;
    }
    await jsonResponse(route, { status: 'ok' });
  });

  await page.route('**/api/v1/sessions/**', async (route) => {
    if (route.request().url().includes('/active')) {
      await jsonResponse(route, { items: options.sessionsList ?? [] });
      return;
    }
    await jsonResponse(route, { status: 'ok' });
  });

  await page.route('**/api/v1/operations/**', async (route) => {
    const url = route.request().url();
    if (url.includes('/templates') && route.request().method() === 'DELETE') {
      options.onTemplateDelete?.(url);
      await jsonResponse(route, { status: 'deleted' });
      return;
    }
    if (url.includes('/templates')) {
      await jsonResponse(route, [
        {
          id: 'tpl-1',
          name: 'CLIENTE_NTP',
          category: 'SYSTEM',
          description: 'NTP Client',
          variables_schema: [],
        },
      ]);
      return;
    }
    await jsonResponse(route, { items: [], total: 0, pending_count: 0 });
  });

  await page.route('**/api/v1/approvals**', async (route) => {
    await jsonResponse(route, { items: [], total: 0, pending_count: 0 });
  });

  await page.route('**/api/v1/audit/logs**', async (route) => {
    await jsonResponse(route, { items: [], total: 0 });
  });

  await page.route('**/api/v1/backups**', async (route) => {
    await jsonResponse(route, []);
  });

  await page.route('**/api/v1/routers/*/backups**', async (route) => {
    await jsonResponse(route, {
      router_id: MOCK_ROUTER_ID,
      retention_days: 30,
      items: [],
    });
  });

  await page.route('**/api/v1/bandwidth-profiles**', async (route) => {
    await jsonResponse(route, options.bandwidthProfilesList ?? DEFAULT_BANDWIDTH_PROFILES);
  });

  await page.route('**/api/v1/ipam/**', async (route) => {
    await jsonResponse(route, []);
  });

  await page.route('**/api/v1/topology/l2**', async (route) => {
    await jsonResponse(route, { nodes: [], edges: [], total_nodes: 0, total_edges: 0 });
  });

  await page.route('**/api/v1/field-ops/**', async (route) => {
    await jsonResponse(route, []);
  });

  await page.route('**/api/v1/optical-boxes**', async (route) => {
    await jsonResponse(route, []);
  });

  await page.route('**/api/v1/subscriber-devices**', async (route) => {
    await jsonResponse(route, []);
  });

  await page.route('**/api/v1/inventory/maintenance-windows**', async (route) => {
    await jsonResponse(route, []);
  });

  await installComplianceMocks(page, options);
  await installWebFigMocks(page, options);

  await page.route('**/*tile.openstreetmap.org/**', async (tileRoute) => {
    await tileRoute.fulfill({
      status: 200,
      contentType: 'image/png',
      body: Buffer.from(STATIC_OSM_TILE_BASE64, 'base64'),
    });
  });

  await page.route('**/*analytics*', (r) => r.abort());
  await page.route('**/*googletagmanager*', (r) => r.abort());
}

async function setupSession(
  page: Page,
  options: MockSetupOptions,
  locale = 'es',
): Promise<RuntimeGuards> {
  const guards = attachRuntimeGuards(page);
  await injectAuthSession(page, options.user, locale);
  await installCoreMocks(page, options);
  return guards;
}

async function switchLocaleViaMenu(page: Page, index: 0 | 1): Promise<void> {
  await page.locator(SELECTORS.PROFILE_TRIGGER).click();
  await expect(page.locator(SELECTORS.USER_DROPDOWN)).toBeVisible();
  await page.locator(SELECTORS.LANG_RADIOS).nth(index).click();
}

async function clickWebFigSidebar(page: Page, labelPattern: RegExp): Promise<void> {
  await page
    .locator('.router-sidebar .sidebar-nav button.nav-item', { hasText: labelPattern })
    .click();
}

function assertContainsAll(text: string, expected: readonly string[]): void {
  for (const token of expected) {
    expect(text).toContain(token);
  }
}

function assertExcludesAll(text: string, forbidden: readonly string[]): void {
  for (const token of forbidden) {
    expect(text).not.toContain(token);
  }
}

async function triggerAndCancelConfirmModal(
  page: Page,
  trigger: ReturnType<Page['locator']>,
): Promise<void> {
  await expect(trigger).toBeVisible();
  await trigger.click();
  await expect(page.locator(SELECTORS.ALERT_DIALOG)).toBeVisible();
  await page.locator(SELECTORS.CONFIRM_CANCEL).click();
  await expect(page.locator(SELECTORS.ALERT_DIALOG)).toHaveCount(0);
}

// =============================================================================
// TIER 1 — Isolated UI Feature Coverage (12 Tests)
// =============================================================================
test.describe('Tier 1 — Opaque-Box UI Feature Verification (R1 & R2 / Spec 118)', () => {
  test('T1-F10-03: Users management role selector & RBAC matrix list strictly the 11 canonical roles', async ({
    page,
  }) => {
    const admin = buildMockUser(ROLES.TENANT_ADMIN);
    await setupSession(page, { user: admin, usersList: [admin] });

    await page.goto(ROUTES.USERS);
    await page.waitForLoadState('networkidle');

    const optionValues = await page
      .locator(`${SELECTORS.FILTER_ROLE} option`)
      .evaluateAll((opts) => opts.map((o) => (o as HTMLOptionElement).value));

    expect(optionValues).toEqual(['ALL', ...CANONICAL_ROLES]);
    for (const forbidden of LEGACY_FORBIDDEN_ROLES) {
      expect(optionValues).not.toContain(forbidden);
    }

    await page.locator(SELECTORS.TAB_ROLES).click();
    await expect(page.locator(SELECTORS.PANEL_ROLES)).toBeVisible();
    await expect(page.locator(SELECTORS.ROLE_CHIP)).toHaveCount(CANONICAL_ROLES.length);

    const matrixText = (await page.locator(SELECTORS.PANEL_ROLES).textContent()) || '';
    for (const forbidden of LEGACY_FORBIDDEN_ROLES) {
      expect(matrixText).not.toContain(forbidden);
    }
  });

  test('T1-F10-04: AUDITOR accesses /audit-logs, /users & /approvals read-only while admin routes stay hidden and guarded', async ({
    page,
  }) => {
    const auditor = buildMockUser(ROLES.AUDITOR);
    await setupSession(page, { user: auditor, usersList: [auditor] });

    await page.goto(ROUTES.AUDIT_LOGS);
    await page.waitForLoadState('networkidle');
    await expect(page).toHaveURL(/\/audit-logs/);
    await expect(page.locator(SELECTORS.MAIN_CONTENT)).toBeVisible();
    await expect(page.locator(`${SELECTORS.NAV_RAIL} a[href="${ROUTES.APPROVALS}"]`)).toHaveCount(
      1,
    );
    await expect(page.locator(`${SELECTORS.NAV_RAIL} a[href="${ROUTES.TENANTS}"]`)).toHaveCount(0);

    await page.goto(ROUTES.USERS);
    await page.waitForLoadState('networkidle');
    await expect(page).toHaveURL(/\/users/);
    await expect(page.locator('.btn-create')).toHaveCount(0);
    await expect(page.locator(SELECTORS.BTN_MCP)).toHaveCount(0);

    await page.goto(ROUTES.APPROVALS);
    await page.waitForLoadState('networkidle');
    await expect(page).toHaveURL(/\/approvals/);
    await expect(page.locator('.approvals-view')).toBeVisible();
    await expect(page.locator('.btn-approve')).toHaveCount(0);
    await expect(page.locator('.btn-reject')).toHaveCount(0);

    await page.goto(ROUTES.TENANTS);
    await page.waitForLoadState('networkidle');
    await expect(page).not.toHaveURL(/\/admin\/tenants/);
  });

  test('T1-F10-05: NOC_MONITOR accesses /noc-wallboard and is redirected away from /users & /audit-logs', async ({
    page,
  }) => {
    const monitor = buildMockUser(ROLES.NOC_MONITOR);
    await setupSession(page, { user: monitor });

    await page.goto(ROUTES.NOC_WALLBOARD);
    await page.waitForLoadState('networkidle');
    await expect(page).toHaveURL(/\/noc-wallboard/);
    await expect(page.locator('.noc-wallboard')).toBeVisible();

    await page.goto(ROUTES.USERS);
    await page.waitForLoadState('networkidle');
    await expect(page).toHaveURL(/\/noc-wallboard/);

    await page.goto(ROUTES.AUDIT_LOGS);
    await page.waitForLoadState('networkidle');
    await expect(page).toHaveURL(/\/noc-wallboard/);
  });

  test('T1-F11-01: UsersAndPermissionsView renders .btn-mcp strictly for SERVICE_ACCOUNT rows only', async ({
    page,
  }) => {
    const admin = buildMockUser(ROLES.TENANT_ADMIN, { username: 'human_admin' });
    const superAdmin = buildMockUser(ROLES.SUPERADMIN_GLOBAL, { username: 'human_super' });
    const l3 = buildMockUser(ROLES.SUPPORT_L3, { username: 'human_l3' });
    const svc = buildMockUser(ROLES.SERVICE_ACCOUNT, { username: 'svc_ai_noc' });

    await setupSession(page, {
      user: admin,
      usersList: [admin, superAdmin, l3, svc],
    });

    await page.goto(ROUTES.USERS);
    await page.waitForLoadState('networkidle');

    const svcRow = page.locator('tbody tr', { hasText: '@svc_ai_noc' });
    const adminRow = page.locator('tbody tr', { hasText: '@human_admin' });
    const superRow = page.locator('tbody tr', { hasText: '@human_super' });
    const l3Row = page.locator('tbody tr', { hasText: '@human_l3' });

    await expect(svcRow).toBeVisible();
    await expect(svcRow.locator(SELECTORS.BTN_MCP)).toHaveCount(1);
    await expect(adminRow.locator(SELECTORS.BTN_MCP)).toHaveCount(0);
    await expect(superRow.locator(SELECTORS.BTN_MCP)).toHaveCount(0);
    await expect(l3Row.locator(SELECTORS.BTN_MCP)).toHaveCount(0);
  });

  test('T1-F11-02: RgResponsiveShell hides .btn-mcp-token-menu for human operator sessions', async ({
    page,
  }) => {
    const admin = buildMockUser(ROLES.TENANT_ADMIN);
    await setupSession(page, { user: admin });

    await page.goto(ROUTES.DASHBOARD);
    await page.waitForLoadState('networkidle');

    await page.locator(SELECTORS.PROFILE_TRIGGER).click();
    await expect(page.locator(SELECTORS.USER_DROPDOWN)).toBeVisible();
    await expect(page.locator(SELECTORS.BTN_MCP_MENU)).toHaveCount(0);
  });

  test('T1-F11-03: DashboardHomeView hides maker-checker & subscribers-map cards for INVENTORY_MANAGER', async ({
    page,
  }) => {
    const invMgr = buildMockUser(ROLES.INVENTORY_MANAGER);
    await setupSession(page, { user: invMgr });

    await page.goto(ROUTES.DASHBOARD);
    await page.waitForLoadState('networkidle');

    const cardsText = (await page.locator(SELECTORS.TILE_CARD).allTextContents()).join(' ');
    expect(cardsText).not.toMatch(/Maker-Checker|Aprobaciones Maker-Checker/i);
    expect(cardsText).not.toMatch(/Abonados FTTH|FTTH Subscribers Map/i);

    await expect(page.locator(`${SELECTORS.NAV_RAIL} a[href="${ROUTES.APPROVALS}"]`)).toHaveCount(
      0,
    );
    await expect(
      page.locator(`${SELECTORS.NAV_RAIL} a[href="${ROUTES.SUBSCRIBERS_MAP}"]`),
    ).toHaveCount(0);
  });

  test('T1-F11-04: Destructive actions open accessible RgConfirmModal without native window.confirm', async ({
    page,
  }) => {
    const admin = buildMockUser(ROLES.TENANT_ADMIN);
    const guards = await setupSession(page, { user: admin });

    await page.goto(`${ROUTES.COMPLIANCE}?tab=wifi`);
    await page.waitForLoadState('networkidle');

    const wifiDelete = page.locator(SELECTORS.WIFI_DELETE_BTN).first();
    await expect(wifiDelete).toBeVisible();
    await wifiDelete.click();

    await expect(page.locator(SELECTORS.ALERT_DIALOG)).toBeVisible();
    await page.locator(SELECTORS.CONFIRM_CANCEL).click();
    await expect(page.locator(SELECTORS.ALERT_DIALOG)).toHaveCount(0);

    await page.goto(ROUTES.WEBFIG_FIREWALL);
    await page.waitForLoadState('networkidle');

    const fwDelete = page.locator(SELECTORS.DELETE_BTN_DANGER).first();
    await expect(fwDelete).toBeVisible();
    await fwDelete.click();

    await expect(page.locator(SELECTORS.ALERT_DIALOG)).toBeVisible();
    expect(guards.dialogs).toEqual([]);
  });

  for (const route of CRITICAL_EXPANDED_ROUTES) {
    test(`T1-F11-05 (${route}): Expanded route renders cleanly and passes Axe WCAG 2.1 AA (0 violations)`, async ({
      page,
    }) => {
      const admin = buildMockUser(ROLES.TENANT_ADMIN);
      const guards = await setupSession(page, { user: admin });

      await page.goto(route);
      await page.waitForLoadState('networkidle');
      await page.evaluate(() => document.fonts.ready);

      expect(page.url()).not.toContain(ROUTES.LOGIN);
      await expect(page.locator(SELECTORS.MAIN_CONTENT)).toBeVisible();
      await assertZeroAxeViolations(page);
      expect(guards.pageErrors).toEqual([]);
    });
  }

  test('T1-F12-01: Switching locale to en translates RgResponsiveShell header, nav rail and footer', async ({
    page,
  }) => {
    const admin = buildMockUser(ROLES.TENANT_ADMIN);
    await setupSession(page, { user: admin }, 'es');

    await page.goto(ROUTES.DASHBOARD);
    await page.waitForLoadState('networkidle');

    await switchLocaleViaMenu(page, 1);

    await expect(page.locator('html')).toHaveAttribute('lang', 'en');
    const navText = (await page.locator(SELECTORS.NAV_RAIL).textContent()) || '';
    expect(navText).toContain('Inventory');
    expect(navText).not.toContain('Inventario');

    const footerText = (await page.locator(SELECTORS.GLOBAL_FOOTER).textContent()) || '';
    expect(footerText).not.toContain('Elaborado por');
    expect(footerText).not.toContain('Licencia');
    expect(footerText).toMatch(/developed by/i);
    expect(footerText).toMatch(/gnu gplv3 license/i);
  });

  test('T1-F12-02: Switching locale to en translates WebFig views (Firewall, Bridge, PPP & Queues)', async ({
    page,
  }) => {
    const admin = buildMockUser(ROLES.TENANT_ADMIN);
    await setupSession(page, { user: admin }, 'en');

    await page.goto(ROUTES.WEBFIG_FIREWALL);
    await page.waitForLoadState('networkidle');
    const fwText = (await page.locator(SELECTORS.MAIN_CONTENT).textContent()) || '';
    assertContainsAll(fwText, ['Packet Filtering', 'Filter by Chain:', 'All Chains', 'New Rule']);
    assertExcludesAll(fwText, [
      'Filtrado de Paquetes',
      'Filtrar por Cadena:',
      'Todas las Cadenas',
      'Reglas de Firewall',
      'Nueva Regla',
    ]);

    await page.goto(ROUTES.WEBFIG_BRIDGE);
    await page.waitForLoadState('networkidle');
    const bridgeText = (await page.locator(SELECTORS.MAIN_CONTENT).textContent()) || '';
    assertContainsAll(bridgeText, ['Layer 2', 'Member Ports', 'VLAN Table', 'Create Bridge']);
    assertExcludesAll(bridgeText, [
      'Gestor Bridge',
      'Puertos Miembro',
      'Tabla VLANs',
      'Crear Bridge',
    ]);

    await page.goto(ROUTES.WEBFIG_PPP);
    await page.waitForLoadState('networkidle');
    const pppText = (await page.locator(SELECTORS.MAIN_CONTENT).textContent()) || '';
    assertContainsAll(pppText, [
      'Bandwidth Control',
      'Active Sessions',
      'Secrets / Users',
      'PPPoE Servers',
      'Refresh',
    ]);
    assertExcludesAll(pppText, [
      'Control de Ancho de Banda',
      'Sesiones Activas',
      'Secretos / Usuarios',
      'Servidores PPPoE',
      'Refrescar',
    ]);
  });

  test('T1-F12-03: Modularized EnterpriseComplianceView preserves all domain tabs via ?tab= query', async ({
    page,
  }) => {
    const admin = buildMockUser(ROLES.TENANT_ADMIN);
    const guards = await setupSession(page, { user: admin });

    for (const tabId of COMPLIANCE_TABS) {
      await page.goto(`${ROUTES.COMPLIANCE}?tab=${tabId}`);
      await page.waitForLoadState('networkidle');

      await expect(page.locator(`#tab-btn-${tabId}`)).toHaveAttribute('aria-selected', 'true');
      await expect(page.locator(`section#panel-${tabId}[role="tabpanel"]`)).toBeVisible();
    }

    expect(guards.pageErrors).toEqual([]);
    expect(guards.consoleErrors).toEqual([]);
  });

  test('T1-F12-04: WebFig <KeepAlive :max="5"> preserves state across client-side sidebar navigation', async ({
    page,
  }) => {
    const admin = buildMockUser(ROLES.TENANT_ADMIN);
    const guards = await setupSession(page, { user: admin });

    await page.goto(ROUTES.WEBFIG_INTERFACES);
    await page.waitForLoadState('networkidle');
    await expect(page.locator(SELECTORS.WEBFIG_LAYOUT)).toBeVisible();
    await expect(page.locator(SELECTORS.ROUTER_HEADER)).toBeVisible();

    await clickWebFigSidebar(page, /Firewall/i);
    await expect(page).toHaveURL(/\/webfig\/firewall/);
    const chainSelect = page.locator('#filter-chain-select');
    await expect(chainSelect).toBeVisible();
    await chainSelect.selectOption('input');
    await expect(chainSelect).toHaveValue('input');

    await clickWebFigSidebar(page, /Routing v7/i);
    await expect(page).toHaveURL(/\/webfig\/routing/);
    await expect(page.locator(SELECTORS.WEBFIG_LAYOUT)).toBeVisible();

    await clickWebFigSidebar(page, /Bridge/i);
    await expect(page).toHaveURL(/\/webfig\/bridge/);
    await expect(page.locator(SELECTORS.WEBFIG_LAYOUT)).toBeVisible();

    await clickWebFigSidebar(page, /IP & DHCP/i);
    await expect(page).toHaveURL(/\/webfig\/ip/);
    await expect(page.locator(SELECTORS.WEBFIG_LAYOUT)).toBeVisible();

    await clickWebFigSidebar(page, /Firewall/i);
    await expect(page).toHaveURL(/\/webfig\/firewall/);
    await expect(page.locator('#filter-chain-select')).toHaveValue('input');

    expect(guards.pageErrors).toEqual([]);
  });
});

// =============================================================================
// TIER 2 — Boundary, Negative & Corner Cases (9 Tests)
// =============================================================================
test.describe('Tier 2 — Boundary, Negative & Corner Cases (R1 & R2 / Spec 118)', () => {
  test('T2-F10-04: ActiveSessionsKillSwitchView maps empty/null session role to fail-closed NOC_MONITOR (never GUEST)', async ({
    page,
  }) => {
    const admin = buildMockUser(ROLES.TENANT_ADMIN);
    const nowIso = '2026-11-20T18:00:00Z';
    const sessionsList: MockSessionItem[] = [
      {
        session_id: 'sid-empty',
        user_id: 'u-empty',
        username: 'empty_role_op',
        role: '',
        ip_address: '10.10.1.20',
        user_agent: 'Mozilla/5.0 Linux',
        created_at: nowIso,
        last_active_at: nowIso,
        seconds_since_active: 5,
        is_service_account: false,
      },
      {
        session_id: 'sid-null',
        user_id: 'u-null',
        username: 'null_role_op',
        role: null,
        ip_address: '10.10.1.21',
        user_agent: 'Mozilla/5.0 Linux',
        created_at: nowIso,
        last_active_at: nowIso,
        seconds_since_active: 10,
        is_service_account: false,
      },
    ];

    await setupSession(page, { user: admin, sessionsList });

    await page.goto(ROUTES.SESSIONS);
    await page.waitForLoadState('networkidle');

    const tableText = (await page.locator('.sessions-view .rg-table').textContent()) || '';
    expect(tableText).toContain('empty_role_op');
    expect(tableText).toContain('null_role_op');
    expect(tableText).toContain(ROLES.NOC_MONITOR);
    expect(tableText).not.toContain('GUEST');
  });

  test('T2-F10-05: missing-role user redirects fail-closed to /noc-wallboard', async ({ page }) => {
    const degradedUser = buildMockUser('', { username: 'degraded_no_role' });
    await setupSession(page, { user: degradedUser });

    for (const blockedRoute of [ROUTES.DASHBOARD, ROUTES.INVENTORY, ROUTES.AUDIT_LOGS]) {
      await page.goto(blockedRoute);
      await page.waitForLoadState('networkidle');
      await expect(page).toHaveURL(/\/noc-wallboard/);
      await expect(page).not.toHaveURL(/\/inventory|\/dashboard|\/audit-logs/);
    }

    await expect(page.locator('.noc-wallboard')).toBeVisible();
  });

  test('T2-F11-04: RgConfirmModal Cancel button and Escape key abort destructive action without HTTP DELETE', async ({
    page,
  }) => {
    const admin = buildMockUser(ROLES.TENANT_ADMIN);
    let deleteCount = 0;
    const guards = await setupSession(page, {
      user: admin,
      onFirewallDelete: () => {
        deleteCount += 1;
      },
    });

    await page.goto(ROUTES.WEBFIG_FIREWALL);
    await page.waitForLoadState('networkidle');

    await page.locator(SELECTORS.DELETE_BTN_DANGER).first().click();
    await expect(page.locator(SELECTORS.ALERT_DIALOG)).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.locator(SELECTORS.ALERT_DIALOG)).toHaveCount(0);

    await page.locator(SELECTORS.DELETE_BTN_DANGER).first().click();
    await expect(page.locator(SELECTORS.ALERT_DIALOG)).toBeVisible();
    await page.locator(SELECTORS.CONFIRM_CANCEL).click();
    await expect(page.locator(SELECTORS.ALERT_DIALOG)).toHaveCount(0);

    expect(deleteCount).toBe(0);
    expect(guards.dialogs).toEqual([]);
  });

  test('T2-F11-05: SERVICE_ACCOUNT injected in UI has 0 interactive capabilities and is blocked from admin views', async ({
    page,
  }) => {
    const svcUser = buildMockUser(ROLES.SERVICE_ACCOUNT);
    await setupSession(page, { user: svcUser });

    const blockedRoutes: ReadonlyArray<readonly [string, RegExp]> = [
      [ROUTES.USERS, /\/users/],
      [ROUTES.TENANTS, /\/admin\/tenants/],
      [ROUTES.BULK_OPS, /\/bulk-ops/],
      [ROUTES.AUDIT_LOGS, /\/audit-logs/],
      [ROUTES.IPAM, /\/ipam/],
    ];
    for (const [blockedRoute, pattern] of blockedRoutes) {
      await page.goto(blockedRoute);
      await page.waitForLoadState('networkidle');
      await expect(page).not.toHaveURL(pattern);
    }

    await page.goto(ROUTES.DASHBOARD);
    await page.waitForLoadState('networkidle');
    for (const hiddenNav of [ROUTES.USERS, ROUTES.APPROVALS, ROUTES.BULK_OPS, ROUTES.IPAM]) {
      await expect(page.locator(`${SELECTORS.NAV_RAIL} a[href="${hiddenNav}"]`)).toHaveCount(0);
    }

    const cardsText = (await page.locator(SELECTORS.TILE_CARD).allTextContents()).join(' ');
    expect(cardsText).not.toMatch(
      /Maker-Checker|Bulk|Acciones Masivas|Users|Usuarios|Audit|Auditoría|IPAM|Backups|Respaldos/i,
    );
  });

  test('T2-F12-01: Unsupported locale value in localStorage safely falls back to es without crash', async ({
    page,
  }) => {
    const admin = buildMockUser(ROLES.TENANT_ADMIN);
    const guards = await setupSession(page, { user: admin }, 'fr');

    await page.goto(ROUTES.DASHBOARD);
    await page.waitForLoadState('networkidle');

    await expect(page.locator('html')).toHaveAttribute('lang', 'es');
    await expect(page.locator(SELECTORS.SHELL)).toBeVisible();
    expect(guards.pageErrors).toEqual([]);
  });

  test('T2-F12-02: Unknown ?tab=nonexistent on /enterprise/compliance gracefully falls back to a valid tab', async ({
    page,
  }) => {
    const admin = buildMockUser(ROLES.TENANT_ADMIN);
    const guards = await setupSession(page, { user: admin });

    await page.goto(`${ROUTES.COMPLIANCE}?tab=nonexistent_tab_xyz`);
    await page.waitForLoadState('networkidle');

    await expect(page.locator('.enterprise-compliance-view')).toBeVisible();
    await expect(page.locator('section[role="tabpanel"]').first()).toBeVisible();
    expect(guards.pageErrors).toEqual([]);
  });

  test('T2-F12-03: Modularized EnterpriseComplianceView hides tabs whose tenant feature flag is false', async ({
    page,
  }) => {
    const restrictedFlags = buildFeatureFlags({
      config_drift_monitoring_enabled: false,
      sdwan_orchestrator_enabled: false,
      sla_tracker_enabled: false,
      capsman_wifi_enabled: false,
    });
    const admin = buildMockUser(ROLES.TENANT_ADMIN, { tenant_feature_flags: restrictedFlags });
    await setupSession(page, { user: admin });

    await page.goto(ROUTES.COMPLIANCE);
    await page.waitForLoadState('networkidle');

    await expect(page.locator('#tab-btn-drift')).toHaveCount(0);
    await expect(page.locator('#tab-btn-sdwan')).toHaveCount(0);
    await expect(page.locator('#tab-btn-sla')).toHaveCount(0);
    await expect(page.locator('#tab-btn-wifi')).toHaveCount(0);
    await expect(page.locator('#tab-btn-cis')).toBeVisible();
  });

  test('T2-F12-04: Deep-link to disabled module routes (/backups, /field-ops) redirects safely', async ({
    page,
  }) => {
    const disabledFlags = buildFeatureFlags({
      nightly_backups_enabled: false,
      isp_module_enabled: false,
    });
    const admin = buildMockUser(ROLES.TENANT_ADMIN, { tenant_feature_flags: disabledFlags });
    const guards = await setupSession(page, { user: admin });

    await page.goto(ROUTES.BACKUPS);
    await page.waitForLoadState('networkidle');
    await expect(page).not.toHaveURL(/\/backups/);
    await expect(page).not.toHaveURL(/\/login/);

    await page.goto(ROUTES.FIELD_OPS);
    await page.waitForLoadState('networkidle');
    await expect(page).not.toHaveURL(/\/field-ops/);
    await expect(page).not.toHaveURL(/\/login/);

    expect(guards.pageErrors).toEqual([]);
  });

  test('T2-F12-06: Zero native browser alert()/confirm() dialogs fire across all 7 refactored views', async ({
    page,
  }) => {
    const admin = buildMockUser(ROLES.TENANT_ADMIN);
    const guards = await setupSession(page, { user: admin });

    // 1. EnterpriseComplianceView (Wi-Fi delete)
    await page.goto(`${ROUTES.COMPLIANCE}?tab=wifi`);
    await page.waitForLoadState('networkidle');
    await triggerAndCancelConfirmModal(page, page.locator(SELECTORS.WIFI_DELETE_BTN).first());

    // 2. FirewallRulesView (Rule delete)
    await page.goto(ROUTES.WEBFIG_FIREWALL);
    await page.waitForLoadState('networkidle');
    await triggerAndCancelConfirmModal(page, page.locator(SELECTORS.DELETE_BTN_DANGER).first());

    // 3. BridgeView (Bridge delete)
    await page.goto(ROUTES.WEBFIG_BRIDGE);
    await page.waitForLoadState('networkidle');
    await triggerAndCancelConfirmModal(page, page.locator(SELECTORS.DELETE_BTN_ICON).first());

    // 4. RbacRoleMatrixPanel (Factory reset on SUPPORT_L2 custom override)
    await page.goto(`${ROUTES.USERS}?tab=roles`);
    await page.waitForLoadState('networkidle');
    await page.locator(SELECTORS.ROLE_CHIP, { hasText: ROLES.SUPPORT_L2 }).click();
    await triggerAndCancelConfirmModal(page, page.locator('.btn-reset'));

    // 5. RoutingBgpOspfView (BGP session delete)
    await page.goto(ROUTES.WEBFIG_ROUTING);
    await page.waitForLoadState('networkidle');
    await triggerAndCancelConfirmModal(
      page,
      page.locator('.table-card button.btn-icon.btn-danger').first(),
    );

    // 6. BulkOperationsAndUpdatesView (Step 2 template delete)
    await page.goto(ROUTES.BULK_OPS);
    await page.waitForLoadState('networkidle');
    await page.locator('.step-footer button.btn--primary').click();
    await triggerAndCancelConfirmModal(
      page,
      page.locator('.tpl-action-buttons button.btn-danger-sm'),
    );

    // 7. IpamManagementView (Bandwidth QoS profile delete)
    await page.goto(ROUTES.IPAM);
    await page.waitForLoadState('networkidle');
    await page
      .locator('.ipam-tabs-nav button.tab-btn', { hasText: /Ancho de Banda|Bandwidth/i })
      .click();
    await triggerAndCancelConfirmModal(
      page,
      page.locator('.bandwidth-section button.btn-rg--red').first(),
    );

    expect(guards.dialogs).toEqual([]);
    expect(guards.pageErrors).toEqual([]);
  });
});

// =============================================================================
// TIER 3 — Cross-Feature Pairwise Combinations (5 Tests)
// =============================================================================
test.describe('Tier 3 — Cross-Feature Pairwise UI Interactions', () => {
  test('T3-03: Tenant Feature Flags + DashboardHomeView cards + Vue Router guard parity', async ({
    page,
  }) => {
    const flags = buildFeatureFlags({
      isp_module_enabled: false,
      nightly_backups_enabled: false,
    });
    const admin = buildMockUser(ROLES.TENANT_ADMIN, { tenant_feature_flags: flags });
    await setupSession(page, { user: admin });

    await page.goto(ROUTES.DASHBOARD);
    await page.waitForLoadState('networkidle');

    const cardsText = (await page.locator(SELECTORS.TILE_CARD).allTextContents()).join(' ');
    expect(cardsText).not.toMatch(/Abonados FTTH|FTTH Subscribers Map/i);
    expect(cardsText).not.toMatch(/Operaciones de Campo|Field Operations/i);
    expect(cardsText).not.toMatch(/Respaldos RSC|RSC Backups/i);

    await page.goto(ROUTES.FIELD_OPS);
    await page.waitForLoadState('networkidle');
    await expect(page).not.toHaveURL(/\/field-ops/);

    await page.goto(ROUTES.BACKUPS);
    await page.waitForLoadState('networkidle');
    await expect(page).not.toHaveURL(/\/backups/);
  });

  test('T3-04: i18n es/en switch + EnterpriseComplianceView Wi-Fi tab + RgConfirmModal delete flow', async ({
    page,
  }) => {
    const admin = buildMockUser(ROLES.TENANT_ADMIN);
    let wifiDeleted = false;
    const guards = await setupSession(page, {
      user: admin,
      onWifiDelete: () => {
        wifiDeleted = true;
      },
    });

    await page.goto(`${ROUTES.COMPLIANCE}?tab=wifi`);
    await page.waitForLoadState('networkidle');

    await switchLocaleViaMenu(page, 1);
    await expect(page.locator('html')).toHaveAttribute('lang', 'en');

    await page.locator(SELECTORS.WIFI_DELETE_BTN).first().click();
    const modal = page.locator(SELECTORS.ALERT_DIALOG);
    await expect(modal).toBeVisible();

    const modalText = (await modal.textContent()) || '';
    expect(modalText).toMatch(/confirm|delete/i);
    expect(modalText).not.toContain('Cancelar');

    await modal.locator(SELECTORS.CONFIRM_ACCEPT).click();
    await expect(modal).toHaveCount(0);
    expect(wifiDeleted).toBe(true);
    expect(guards.dialogs).toEqual([]);
  });

  test('T3-11: 11-Role User.role + UsersAndPermissionsView + RgMcpTokenModal Step-Up 2FA', async ({
    page,
  }) => {
    const admin = buildMockUser(ROLES.TENANT_ADMIN, { username: 'admin_issuer' });
    const svc = buildMockUser(ROLES.SERVICE_ACCOUNT, { username: 'svc_hermes' });
    let tokenRequested = false;

    await setupSession(page, {
      user: admin,
      usersList: [admin, svc],
      onMcpTokenPost: () => {
        tokenRequested = true;
      },
    });

    await page.goto(ROUTES.USERS);
    await page.waitForLoadState('networkidle');

    const adminRow = page.locator('tbody tr', { hasText: '@admin_issuer' });
    const svcRow = page.locator('tbody tr', { hasText: '@svc_hermes' });
    await expect(adminRow.locator(SELECTORS.BTN_MCP)).toHaveCount(0);
    await expect(svcRow.locator(SELECTORS.BTN_MCP)).toHaveCount(1);

    await svcRow.locator(SELECTORS.BTN_MCP).click();
    const mcpDialog = page.locator('.mcp-token-modal[role="dialog"][aria-modal="true"]');
    await expect(mcpDialog).toBeVisible();

    await page.locator(SELECTORS.MCP_TOTP_INPUT).fill('123456');
    await mcpDialog.locator('button[type="submit"]').click();

    await expect.poll(() => tokenRequested).toBe(true);
  });

  test('T3-12: AUDITOR RBAC parity + RgResponsiveShell sidebar + en locale + Axe A11y', async ({
    page,
  }) => {
    const auditor = buildMockUser(ROLES.AUDITOR);
    await setupSession(page, { user: auditor, usersList: [auditor] }, 'en');

    await page.goto(ROUTES.AUDIT_LOGS);
    await page.waitForLoadState('networkidle');

    await expect(page.locator(`${SELECTORS.NAV_RAIL} a[href="${ROUTES.APPROVALS}"]`)).toHaveCount(
      1,
    );
    await expect(page.locator(`${SELECTORS.NAV_RAIL} a[href="${ROUTES.BULK_OPS}"]`)).toHaveCount(0);
    await expect(page.locator(`${SELECTORS.NAV_RAIL} a[href="${ROUTES.TENANTS}"]`)).toHaveCount(0);

    const auditHeading = (await page.locator(SELECTORS.MAIN_CONTENT).textContent()) || '';
    expect(auditHeading).toMatch(/Immutable Audit Logs|WORM/i);
    await assertZeroAxeViolations(page);

    await page.goto(`${ROUTES.COMPLIANCE}?tab=audit`);
    await page.waitForLoadState('networkidle');
    await expect(page.locator('section#panel-audit')).toBeVisible();
    await assertZeroAxeViolations(page);
  });

  test('T3-14: WebFig <KeepAlive :max="5"> + RgConfirmModal + es/en switch + Axe A11y', async ({
    page,
  }) => {
    const admin = buildMockUser(ROLES.TENANT_ADMIN);
    let fwDeleted = false;
    const guards = await setupSession(
      page,
      {
        user: admin,
        onFirewallDelete: () => {
          fwDeleted = true;
        },
      },
      'es',
    );

    await page.goto(ROUTES.WEBFIG_INTERFACES);
    await page.waitForLoadState('networkidle');
    await clickWebFigSidebar(page, /Bridge/i);
    await expect(page).toHaveURL(/\/webfig\/bridge/);
    await clickWebFigSidebar(page, /Firewall/i);
    await expect(page).toHaveURL(/\/webfig\/firewall/);
    await clickWebFigSidebar(page, /Routing v7/i);
    await expect(page).toHaveURL(/\/webfig\/routing/);
    await clickWebFigSidebar(page, /Firewall/i);
    await expect(page).toHaveURL(/\/webfig\/firewall/);

    await switchLocaleViaMenu(page, 1);
    await expect(page.locator('html')).toHaveAttribute('lang', 'en');

    await page.locator(SELECTORS.DELETE_BTN_DANGER).first().click();
    const modal = page.locator(SELECTORS.ALERT_DIALOG);
    await expect(modal).toBeVisible();
    await assertZeroAxeViolations(page);

    await modal.locator(SELECTORS.CONFIRM_CANCEL).click();
    await expect(modal).toHaveCount(0);
    expect(fwDeleted).toBe(false);
    expect(guards.dialogs).toEqual([]);
  });
});

// =============================================================================
// TIER 4 — Real-World Browser Application Workflows (2 Tests)
// =============================================================================
test.describe('Tier 4 — Real-World Browser Workflows (Playwright + Axe)', () => {
  test('T4-07: Full Browser Admin & Compliance Bilingual Workflow (Playwright + Axe)', async ({
    page,
  }) => {
    const admin = buildMockUser(ROLES.TENANT_ADMIN, { username: 'e2e_admin_wf' });
    const svc = buildMockUser(ROLES.SERVICE_ACCOUNT, { username: 'e2e_svc_wf' });
    let wifiDeleted = false;

    const guards = await setupSession(page, {
      user: admin,
      usersList: [admin, svc],
      onWifiDelete: () => {
        wifiDeleted = true;
      },
    });

    // 1. Dashboard & user menu check (no .btn-mcp-token-menu)
    await page.goto(ROUTES.DASHBOARD);
    await page.waitForLoadState('networkidle');
    await expect(page.locator(SELECTORS.SHELL)).toBeVisible();

    await page.locator(SELECTORS.PROFILE_TRIGGER).click();
    await expect(page.locator(SELECTORS.BTN_MCP_MENU)).toHaveCount(0);
    await page.locator(SELECTORS.LANG_RADIOS).nth(1).click();
    await expect(page.locator('html')).toHaveAttribute('lang', 'en');
    expect((await page.locator(SELECTORS.GLOBAL_FOOTER).textContent()) || '').not.toContain(
      'Elaborado por',
    );

    // 2. Users RBAC check (11 canonical roles, .btn-mcp strictly on SERVICE_ACCOUNT)
    await page.goto(ROUTES.USERS);
    await page.waitForLoadState('networkidle');
    const roleOptions = await page
      .locator(`${SELECTORS.FILTER_ROLE} option`)
      .evaluateAll((opts) => opts.map((o) => (o as HTMLOptionElement).value));
    expect(roleOptions).toEqual(['ALL', ...CANONICAL_ROLES]);
    await expect(
      page.locator('tbody tr', { hasText: '@e2e_admin_wf' }).locator(SELECTORS.BTN_MCP),
    ).toHaveCount(0);
    await expect(
      page.locator('tbody tr', { hasText: '@e2e_svc_wf' }).locator(SELECTORS.BTN_MCP),
    ).toHaveCount(1);

    // 3. Enterprise Compliance across all 6 domain tabs + RgConfirmModal Wi-Fi delete + Axe
    for (const tabId of COMPLIANCE_TABS) {
      await page.goto(`${ROUTES.COMPLIANCE}?tab=${tabId}`);
      await page.waitForLoadState('networkidle');
      await expect(page.locator(`section#panel-${tabId}[role="tabpanel"]`)).toBeVisible();
    }

    await page.locator(SELECTORS.WIFI_DELETE_BTN).first().click();
    await expect(page.locator(SELECTORS.ALERT_DIALOG)).toBeVisible();
    await page.locator(SELECTORS.CONFIRM_ACCEPT).click();
    await expect.poll(() => wifiDeleted).toBe(true);

    await assertZeroAxeViolations(page);
    expect(guards.dialogs).toEqual([]);
    expect(guards.pageErrors).toEqual([]);
  });

  test('T4-08: Full Browser Restricted Role & WebFig Navigation Workflow (Playwright + Axe)', async ({
    page,
    browser,
  }) => {
    test.setTimeout(150_000);
    // 1. INVENTORY_MANAGER Dashboard/Sidebar alignment
    const invContext = await browser.newContext();
    const invPage = await invContext.newPage();
    const invMgr = buildMockUser(ROLES.INVENTORY_MANAGER, { username: 'e2e_inv_wf' });
    await setupSession(invPage, { user: invMgr });
    await invPage.goto(ROUTES.DASHBOARD);
    await invPage.waitForLoadState('networkidle');
    await expect(
      invPage.locator(`${SELECTORS.NAV_RAIL} a[href="${ROUTES.APPROVALS}"]`),
    ).toHaveCount(0);
    await expect(
      invPage.locator(`${SELECTORS.NAV_RAIL} a[href="${ROUTES.SUBSCRIBERS_MAP}"]`),
    ).toHaveCount(0);
    await invContext.close();

    // 2. NOC_MONITOR Wallboard lock & route guard
    const nocContext = await browser.newContext();
    const nocPage = await nocContext.newPage();
    const monitor = buildMockUser(ROLES.NOC_MONITOR, { username: 'e2e_noc_wf' });
    await setupSession(nocPage, { user: monitor });
    await nocPage.goto(ROUTES.USERS);
    await nocPage.waitForLoadState('networkidle');
    await expect(nocPage).toHaveURL(/\/noc-wallboard/);
    await nocContext.close();

    // 3. AUDITOR strictly read-only sidebar + WebFig navigation in English + Axe
    const auditor = buildMockUser(ROLES.AUDITOR, { username: 'e2e_auditor_wf' });
    const guards = await setupSession(
      page,
      {
        user: auditor,
        usersList: [auditor],
      },
      'en',
    );

    await page.goto(ROUTES.DASHBOARD);
    await page.waitForLoadState('networkidle');
    await expect(page.locator(`${SELECTORS.NAV_RAIL} a[href="${ROUTES.APPROVALS}"]`)).toHaveCount(
      1,
    );
    await expect(page.locator(`${SELECTORS.NAV_RAIL} a[href="${ROUTES.BULK_OPS}"]`)).toHaveCount(0);
    await expect(page.locator(`${SELECTORS.NAV_RAIL} a[href="${ROUTES.TENANTS}"]`)).toHaveCount(0);

    const allowedAuditorWebFigRoutes = [
      ROUTES.WEBFIG_LIVE,
      ROUTES.WEBFIG_LAYER2_CERT,
      ROUTES.WEBFIG_BACKUPS,
      ROUTES.WEBFIG_SYSLOG,
    ];
    for (const r of allowedAuditorWebFigRoutes) {
      await page.goto(r);
      await page.waitForLoadState('networkidle');
      await expect(page.locator(SELECTORS.WEBFIG_LAYOUT)).toBeVisible();
      await assertZeroAxeViolations(page);
    }

    await page.goto(ROUTES.WEBFIG_FIREWALL);
    await page.waitForLoadState('networkidle');
    await expect(page).toHaveURL(/\/inventory/);

    expect(guards.dialogs).toEqual([]);
    expect(guards.pageErrors).toEqual([]);

    // 4. SUPPORT_L3 authorized destructive WebFig RgConfirmModal Escape check
    const l3Context = await browser.newContext();
    const l3Page = await l3Context.newPage();
    const l3User = buildMockUser(ROLES.SUPPORT_L3, { username: 'e2e_l3_wf' });
    const l3Guards = await setupSession(l3Page, { user: l3User }, 'en');
    await l3Page.goto(ROUTES.WEBFIG_FIREWALL);
    await l3Page.waitForLoadState('networkidle');
    await l3Page.locator(SELECTORS.DELETE_BTN_DANGER).first().click();
    await expect(l3Page.locator(SELECTORS.ALERT_DIALOG)).toBeVisible();
    await l3Page.keyboard.press('Escape');
    await expect(l3Page.locator(SELECTORS.ALERT_DIALOG)).toHaveCount(0);
    expect(l3Guards.dialogs).toEqual([]);
    expect(l3Guards.pageErrors).toEqual([]);
    await l3Context.close();
  });
});
