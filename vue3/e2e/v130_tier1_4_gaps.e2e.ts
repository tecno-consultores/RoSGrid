// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { test, expect, type Page, type Route } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';

type AxePage = ConstructorParameters<typeof AxeBuilder>[0]['page'];

const MIME_JSON = 'application/json';
const MOCK_CSRF = 'e2e-v130-csrf-token';
const MOCK_SESSION_ID = 'e2e-v130-session-id';
const MOCK_TENANT_ID = '01928900-0000-7000-8000-000000000010';
const MOCK_TENANT_SLUG = 'isp-norte';
const MOCK_ROUTER_ID = '01928900-aaaa-7bbb-8ccc-111122223333';
const MOCK_ROUTER_NAME = 'CCR2004-Core-E2E';
const MOCK_SAFEMODE_JOB = 'rosgrid-safemode-e2e1';
const SEL_BTN_CHANGE_IDENTITY = '#btn-change-identity';
const SEL_INPUT_IDENTITY = '#input-router-identity';
const SEL_BTN_CONFIRM_IDENTITY = '#btn-confirm-identity';
const ROUTE_DASHBOARD = '/dashboard';
const ROUTE_APPROVALS = '/approvals';
const ROUTE_WEBFIG_LIVE = `/routers/${MOCK_ROUTER_ID}/webfig/live`;
const ROUTE_WEBFIG_L2_CONTAINER = `/routers/${MOCK_ROUTER_ID}/webfig/layer2/container`;
const ROUTE_TENANT_MODULES = `/admin/tenants/${MOCK_TENANT_ID}/modules`;
const AXE_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'];
const DEFAULT_METHOD_POST = 'POST';

const STATIC_OSM_TILE_BASE64 =
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==';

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

const CANONICAL_19_FLAG_KEYS: ReadonlyArray<keyof TenantFeatureFlags> = [
  'isp_module_enabled',
  'bgp_looking_glass_enabled',
  'sfp_ddm_telemetry_enabled',
  'ipfix_analytics_enabled',
  'enforce_maker_checker',
  'auto_safemode_enforced',
  'ai_mcp_integration_enabled',
  'nightly_backups_enabled',
  'outbound_webhooks_enabled',
  'config_drift_monitoring_enabled',
  'cis_audit_enabled',
  'sdwan_orchestrator_enabled',
  'capsman_wifi_enabled',
  'sla_tracker_enabled',
  'l2_topology_enabled',
  'syslog_collector_enabled',
  'cve_scanner_enabled',
  'prometheus_fleet_exporter_enabled',
  'rogue_dhcp_enabled',
];

function buildAll19Flags(overrides: Partial<TenantFeatureFlags> = {}): TenantFeatureFlags {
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

interface MockUser {
  id: string;
  username: string;
  full_name: string;
  email: string;
  role: string;
  tenant_id: string;
  tenant_slug: string;
  totp_enabled: boolean;
  is_active: boolean;
  has_all_routers_access: boolean;
  tenant_feature_flags: TenantFeatureFlags;
}

function buildAdminUser(role = 'TENANT_ADMIN'): MockUser {
  return {
    id: '01928900-0000-7000-8000-admin0000001',
    username: 'e2e_v130_admin',
    full_name: 'Admin V130 E2E',
    email: 'admin@isp-norte.com',
    role,
    tenant_id: MOCK_TENANT_ID,
    tenant_slug: MOCK_TENANT_SLUG,
    totp_enabled: true,
    is_active: true,
    has_all_routers_access: true,
    tenant_feature_flags: buildAll19Flags(),
  };
}

const MOCK_ROUTER = {
  id: MOCK_ROUTER_ID,
  tenant_id: MOCK_TENANT_ID,
  display_name: MOCK_ROUTER_NAME,
  ros_identity: MOCK_ROUTER_NAME,
  ip_address: '10.10.0.1',
  api_base_url: 'https://mikrotik-mock-1',
  api_port: 8443,
  network_role: 'CORE',
  admin_state: 'PRODUCTION',
  operational_status: 'ONLINE',
  last_reachability_status: 'ONLINE',
  is_reachable: true,
  physical_location: 'Caracas NOC',
  latitude: 10.4806,
  longitude: -66.9036,
  serial_number: 'E2E0001CCR',
  ros_version: '7.16.1',
  ssl_trust_status: 'TRUSTED_PINNED',
};

interface GapMockState {
  verifyCalls: number;
  confirmCalls: number;
  rollbackCalls: number;
  approveCalls: number;
  rejectCalls: number;
  vaultRevealCalls: number;
  identityPatchAsMakerChecker: boolean;
  approvalsList: Array<Record<string, unknown>>;
  routersList: Array<Record<string, unknown>>;
}

async function jsonResponse(route: Route, body: unknown, status = 200): Promise<void> {
  await route.fulfill({
    status,
    contentType: MIME_JSON,
    body: JSON.stringify(body),
  });
}

async function injectAuthAndWsStub(
  page: Page,
  user: MockUser,
  emitDuplicateWsEvents = false,
): Promise<void> {
  await page.addInitScript(
    (payload: {
      userJson: string;
      csrf: string;
      sessionId: string;
      emitDup: boolean;
      routerId: string;
      routerName: string;
    }) => {
      window.localStorage.setItem('rosgrid_user', payload.userJson);
      window.localStorage.setItem('rosgrid_csrf', payload.csrf);
      window.localStorage.setItem('rosgrid_session_id', payload.sessionId);
      window.localStorage.setItem('rosgrid_locale', 'es');

      const NativeWs = window.WebSocket;
      class MockNocWebSocket {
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
          setTimeout(() => {
            this.onopen?.(new Event('open'));
            if (payload.emitDup && url.includes('/ws/v1/tenant/events')) {
              const framePayload = {
                id: 'ws-dup-1',
                event: 'NOC_ROUTER_STATE_CHANGED',
                type: 'WARNING',
                router_id: payload.routerId,
                router_name: payload.routerName,
                summary: 'Flap detectado en enlace troncal sfp1',
                timestamp: new Date().toISOString(),
              };
              const frame = JSON.stringify(framePayload);
              this.onmessage?.(new MessageEvent('message', { data: frame }));
              const frame2 = JSON.stringify({ ...framePayload, id: 'ws-dup-2' });
              this.onmessage?.(new MessageEvent('message', { data: frame2 }));
            }
          }, 80);
        }
        send(): void {
          // noop
        }
        close(): void {
          this.readyState = 3;
        }
      }
      if (NativeWs) {
        (window as unknown as { WebSocket: unknown }).WebSocket = MockNocWebSocket;
      }
    },
    {
      userJson: JSON.stringify(user),
      csrf: MOCK_CSRF,
      sessionId: MOCK_SESSION_ID,
      emitDup: emitDuplicateWsEvents,
      routerId: MOCK_ROUTER_ID,
      routerName: MOCK_ROUTER_NAME,
    },
  );
}

async function handleWebFigRoute(route: Route, state: GapMockState): Promise<void> {
  const url = route.request().url();
  const method = route.request().method();

  if (url.includes('/safemode/status')) {
    await jsonResponse(route, { active: false, job_name: null, remaining_seconds: 0 });
    return;
  }
  if (url.includes('/safemode/verify') && method === DEFAULT_METHOD_POST) {
    state.verifyCalls += 1;
    await jsonResponse(route, {
      verified: true,
      latency_ms: 4.2,
      router_identity: MOCK_ROUTER_NAME,
      scheduler_armed: true,
      job_name: MOCK_SAFEMODE_JOB,
    });
    return;
  }
  if (url.includes('/safemode/confirm') && method === DEFAULT_METHOD_POST) {
    state.confirmCalls += 1;
    await jsonResponse(route, { status: 'CONFIRMED', job_name: MOCK_SAFEMODE_JOB });
    return;
  }
  if (url.includes('/safemode/rollback') && method === DEFAULT_METHOD_POST) {
    state.rollbackCalls += 1;
    await jsonResponse(route, { status: 'REVERTED', reverted: true, job_name: MOCK_SAFEMODE_JOB });
    return;
  }
  if (url.includes('/system/identity') && method === 'PATCH') {
    if (state.identityPatchAsMakerChecker) {
      await jsonResponse(
        route,
        {
          status: 'INTERCEPTED_FOR_APPROVAL',
          approval_request_id: 'app-mc-202',
          detail: 'Operación enviada a Maker-Checker (HTTP 202)',
        },
        202,
      );
      return;
    }
    await jsonResponse(route, {
      name: 'CCR2004-Renamed-E2E',
      _safemode: {
        job_name: MOCK_SAFEMODE_JOB,
        expires_in: 60,
        summary: 'Cambio de identidad de router',
        rollback_cli: `/system/identity set name="${MOCK_ROUTER_NAME}"`,
      },
    });
    return;
  }
  if (url.includes('/layer2/resource/container')) {
    await jsonResponse(route, {
      ros_path: 'container',
      is_singleton: false,
      supports_safe_mode: false,
      columns_schema: [],
      items: [],
      form_data: null,
      available_rpc_actions: [],
      schema_source: 'package_not_installed',
      is_server_filtered: false,
    });
    return;
  }
  if (url.includes('/layer2/catalog')) {
    await jsonResponse(route, {
      router_id: MOCK_ROUTER_ID,
      ros_version: '7.16.1',
      installed_packages: ['routeros', 'wifi-qcom'],
      menu_tree: [
        {
          group: 'MPLS & VPLS',
          items: [
            { label: 'MPLS Interfaces', ros_path: 'mpls/interface', supports_safe_mode: true },
          ],
        },
      ],
    });
    return;
  }
  if (url.includes('/system/live-status')) {
    await jsonResponse(route, {
      identity: MOCK_ROUTER_NAME,
      version: '7.16.1 (stable)',
      uptime: '5d04h12m',
      cpu_load: 12,
      free_memory_mb: 3072,
      total_memory_mb: 4096,
      board_name: 'CCR2004-16G-2S+',
    });
    return;
  }
  await jsonResponse(route, []);
}

async function installV130GapMocks(page: Page, user: MockUser, state: GapMockState): Promise<void> {
  // LIFO: catch-all primero
  await page.route('**/api/**', async (route) => {
    await jsonResponse(route, { status: 'mocked', items: [] });
  });

  await page.route('**/api/v1/auth/me', async (route) => {
    await jsonResponse(route, { user, csrf_token: MOCK_CSRF, session_id: MOCK_SESSION_ID });
  });

  await page.route('**/api/v1/health**', async (route) => {
    await jsonResponse(route, { status: 'healthy', database: 'connected', redis: 'connected' });
  });

  await page.route(/\/api\/v1\/tenants(\/|\?|$)/, async (route) => {
    const url = route.request().url();
    if (url.includes('/features/audit')) {
      await jsonResponse(route, []);
      return;
    }
    if (url.includes('/features')) {
      await jsonResponse(route, user.tenant_feature_flags);
      return;
    }
    await jsonResponse(route, [
      {
        id: MOCK_TENANT_ID,
        slug: MOCK_TENANT_SLUG,
        name: 'ISP Norte',
        status: 'ACTIVE',
        max_routers_quota: 50,
        max_users_quota: 25,
      },
    ]);
  });

  await page.route(/\/api\/v1\/inventory\/routers(\/|\?|$)/, async (route) => {
    const url = route.request().url();
    const method = route.request().method();
    if (url.includes('/vault/reveal') && method === DEFAULT_METHOD_POST) {
      state.vaultRevealCalls += 1;
      await jsonResponse(route, {
        router_id: MOCK_ROUTER_ID,
        api_username: 'rosgrid-api',
        current_password: 'RevealedE2eVaultPass!32Chars', // secret-scan-ignore
        previous_password: 'PreviousE2eVaultPass!32Chars', // secret-scan-ignore
        last_rotated_at: '2026-11-20T00:00:00Z',
        next_rotation_due_at: '2026-12-20T00:00:00Z',
        display_ttl_seconds: 30,
      });
      return;
    }
    const isDetail = /\/inventory\/routers\/[^/?]+$/.test(url);
    await jsonResponse(route, isDetail ? state.routersList[0] : state.routersList);
  });

  await page.route(/\/api\/v1\/operations\/approvals(\/|\?|$)/, async (route) => {
    const url = route.request().url();
    const method = route.request().method();
    if (url.includes('/approve') && method === DEFAULT_METHOD_POST) {
      state.approveCalls += 1;
      state.approvalsList = state.approvalsList.filter((a) => !url.includes(String(a.id)));
      await jsonResponse(route, { status: 'APPROVED_AND_EXECUTED' });
      return;
    }
    if (url.includes('/reject') && method === DEFAULT_METHOD_POST) {
      state.rejectCalls += 1;
      state.approvalsList = state.approvalsList.filter((a) => !url.includes(String(a.id)));
      await jsonResponse(route, { status: 'REJECTED' });
      return;
    }
    await jsonResponse(route, state.approvalsList);
  });

  await page.route('**/api/v1/routers/*/webfig/**', async (route) => {
    await handleWebFigRoute(route, state);
  });

  await page.route('**/*tile.openstreetmap.org/**', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'image/png',
      body: Buffer.from(STATIC_OSM_TILE_BASE64, 'base64'),
    });
  });
}

async function assertZeroAxeViolations(page: Page): Promise<void> {
  const results = await new AxeBuilder({ page: page as unknown as AxePage })
    .withTags(AXE_TAGS)
    .analyze();
  expect(results.violations).toEqual([]);
}

function createInitialMockState(): GapMockState {
  return {
    verifyCalls: 0,
    confirmCalls: 0,
    rollbackCalls: 0,
    approveCalls: 0,
    rejectCalls: 0,
    vaultRevealCalls: 0,
    identityPatchAsMakerChecker: false,
    approvalsList: [
      {
        id: 'app-e2e-001',
        router_id: MOCK_ROUTER_ID,
        router_name: MOCK_ROUTER_NAME,
        action_type: 'FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE',
        status: 'PENDING',
        summary: 'Permitir monitoreo ICMP desde NOC',
        requester_justification: 'Diagnóstico continuo enlace troncal',
        requested_by: '01928900-0000-7000-8000-maker0000002',
        requested_by_username: 'e2e_support_l2',
        ros_rest_method: 'POST',
        ros_rest_path: '/ip/firewall/filter',
        request_payload: { chain: 'input', action: 'accept', protocol: 'icmp' },
        created_at: '2026-11-21T17:55:00Z',
      },
      {
        id: 'app-e2e-002',
        router_id: MOCK_ROUTER_ID,
        router_name: MOCK_ROUTER_NAME,
        action_type: 'ROUTER_REBOOT_OR_SHUTDOWN',
        status: 'PENDING',
        summary: 'Reinicio manual sin ventana',
        requester_justification: 'Solicitud de prueba para rechazo',
        requested_by: '01928900-0000-7000-8000-maker0000003',
        requested_by_username: 'e2e_support_l1',
        ros_rest_method: 'POST',
        ros_rest_path: '/system/reboot',
        request_payload: {},
        created_at: '2026-11-21T17:56:00Z',
      },
    ],
    routersList: [MOCK_ROUTER],
  };
}

test.describe('v1.3.0 Opaque-Box UI Gaps (Tiers 1–4 + WCAG 2.1 AA)', () => {
  test('T1-V130-UI-01: RgSafeModeBanner countdown, live verify, confirm, and rollback interactions', async ({
    page,
  }) => {
    const user = buildAdminUser('TENANT_ADMIN');
    const state = createInitialMockState();
    await injectAuthAndWsStub(page, user);
    await installV130GapMocks(page, user, state);

    await page.goto(ROUTE_WEBFIG_LIVE);
    await page.waitForLoadState('networkidle');

    // Trigger identity change -> activates 60s Safe Mode banner
    await page.locator(SEL_BTN_CHANGE_IDENTITY).click();
    await page.locator(SEL_INPUT_IDENTITY).fill('CCR2004-Renamed-E2E');
    await page.locator(SEL_BTN_CONFIRM_IDENTITY).click();

    const banner = page.locator('.rg-safemode-banner');
    await expect(banner).toBeVisible();
    await expect(banner).toHaveAttribute('role', 'status');

    // Verify in live router
    await page.locator('#btn-safemode-verify-live').click();
    await expect.poll(() => state.verifyCalls).toBe(1);

    // Confirm changes -> closes banner
    await page.locator('#btn-safemode-confirm').click();
    await expect.poll(() => state.confirmCalls).toBe(1);
    await expect(banner).toHaveCount(0);

    // Trigger second change -> rollback now
    await page.locator(SEL_BTN_CHANGE_IDENTITY).click();
    await page.locator(SEL_INPUT_IDENTITY).fill('CCR2004-Revert-E2E');
    await page.locator(SEL_BTN_CONFIRM_IDENTITY).click();
    await expect(banner).toBeVisible();

    await page.locator('#btn-safemode-rollback').click();
    await expect.poll(() => state.rollbackCalls).toBe(1);
    await expect(page.locator('#btn-safemode-confirm')).toHaveCount(0);
    await expect(page.locator('.rg-safemode-reverted-notice')).toBeVisible();
    await page.locator('#btn-safemode-dismiss-notice').click();
    await expect(banner).toHaveCount(0);
  });

  test('T3-V130-UI-01: Maker-Checker HTTP 202 interception and ApprovalsInboxView Approve/Reject flow', async ({
    page,
  }) => {
    const user = buildAdminUser('SUPERADMIN_GLOBAL');
    const state = createInitialMockState();
    state.identityPatchAsMakerChecker = true;
    await injectAuthAndWsStub(page, user);
    await installV130GapMocks(page, user, state);

    await page.goto(ROUTE_WEBFIG_LIVE);
    await page.waitForLoadState('networkidle');

    await page.locator(SEL_BTN_CHANGE_IDENTITY).click();
    await page.locator(SEL_INPUT_IDENTITY).fill('CCR2004-MC-202');
    await page.locator(SEL_BTN_CONFIRM_IDENTITY).click();
    // HTTP 202 Maker-Checker must NOT start 60s Safe Mode countdown
    await expect(page.locator('.rg-safemode-banner')).toHaveCount(0);

    await page.goto(ROUTE_APPROVALS);
    await page.waitForLoadState('networkidle');
    await expect(page.locator('.approvals-view')).toBeVisible();

    const approveButtons = page.locator('.btn-approve');
    const rejectButtons = page.locator('.btn-reject');
    await expect(approveButtons.first()).toBeVisible();
    await expect(rejectButtons.first()).toBeVisible();

    const inboxCards = page.locator('.inbox-card');

    // 1. Select second pending item (app-e2e-002) and reject with review comment
    await inboxCards.last().click();
    await page.locator('#review-comment').fill('Rechazado en prueba E2E');
    await rejectButtons.first().click();
    await expect.poll(() => state.rejectCalls).toBe(1);

    // 2. Approve the remaining pending item with Step-Up TOTP + review comment
    await expect(inboxCards.first()).toBeVisible();
    await inboxCards.first().click();
    await page.locator('#review-comment').fill('Aprobado en prueba E2E');
    const totpField = page.locator('#approval-totp');
    await expect(totpField).toBeVisible();
    await totpField.fill('123456');
    await approveButtons.first().click();

    await expect.poll(() => state.approveCalls).toBe(1);
    await assertZeroAxeViolations(page);
  });

  test('T1-V130-UI-02: Notification Center (Alt+N) [×N] dedup, Snooze 30m, and Mark All Read', async ({
    page,
  }) => {
    const user = buildAdminUser('TENANT_ADMIN');
    const state = createInitialMockState();
    await injectAuthAndWsStub(page, user, true);
    await installV130GapMocks(page, user, state);

    await page.goto(ROUTE_DASHBOARD);
    await page.waitForLoadState('networkidle');

    // Open Notification Center via Alt+N shortcut
    await page.keyboard.press('Alt+n');
    const popover = page.locator('#rg-notification-popover');
    await expect(popover).toBeVisible();

    // Verify dedup badge [×2] from duplicated WS events
    await expect(popover.locator('.notif-repeat-badge')).toContainText('2');

    // Toggle Snooze 30m
    const snoozeBtn = page.locator('#btn-notif-snooze-30m');
    await snoozeBtn.click();
    await expect(snoozeBtn).toContainText('🔕 30m');

    // Mark All Read keeps popover accessible without clearing Maker-Checker pinned items
    await page.locator('#btn-notif-mark-all-read').click();
    await assertZeroAxeViolations(page);
  });

  test('T1-V130-UI-03: Command Palette (Ctrl+K) navigation and Vault 30s reveal Step-Up modal', async ({
    page,
  }) => {
    const user = buildAdminUser('TENANT_ADMIN');
    const state = createInitialMockState();
    await injectAuthAndWsStub(page, user);
    await installV130GapMocks(page, user, state);

    await page.goto(ROUTE_DASHBOARD);
    await page.waitForLoadState('networkidle');

    // Open Command Palette via Ctrl+K and verify real navigation to Inventory
    await page.keyboard.press('Control+k');
    const paletteDialog = page.locator('[role="dialog"][aria-modal="true"]').first();
    await expect(paletteDialog).toBeVisible();
    const paletteInput = paletteDialog.locator('input').first();
    await paletteInput.fill('Inventario');
    const inventoryOption = paletteDialog
      .getByRole('option', { name: /Inventario/i })
      .or(paletteDialog.locator('button, a, li').filter({ hasText: /Inventario/i }))
      .first();
    await expect(inventoryOption).toBeVisible();
    await inventoryOption.click();
    await expect(page).toHaveURL(/\/inventory/);
    await page.waitForLoadState('networkidle');
    await expect(page.locator('.inventory-view')).toBeVisible();

    const tableToggle = page.locator('button.btn-toggle', { hasText: /Tabla|Table/i });
    if (await tableToggle.isVisible()) {
      await tableToggle.click();
    }

    const vaultBtn = page.getByRole('button', { name: /Bóveda|Vault/i }).first();
    await expect(vaultBtn).toBeVisible();
    await vaultBtn.click();

    const vaultDialog = page.locator('.rg-modal, [role="dialog"][aria-modal="true"]').last();
    await expect(vaultDialog).toBeVisible();

    const reasonInput = vaultDialog.locator('input[type="text"], textarea').first();
    await reasonInput.fill('Auditoría E2E Vault 30s');
    const totpInput = vaultDialog
      .locator('input[maxlength="6"], input[inputmode="numeric"]')
      .last();
    await totpInput.fill('123456');
    await vaultDialog.locator('button[type="submit"], button.btn-primary').first().click();

    await expect.poll(() => state.vaultRevealCalls).toBe(1);
    await expect(vaultDialog).toContainText('RevealedE2eVaultPass!32Chars');
    await expect(vaultDialog).toContainText('30');
    await assertZeroAxeViolations(page);
  });

  test('T2-V130-UI-01: WebFig L2 package_not_installed banner, 19 feature flags completeness, and WCAG 2.1 AA', async ({
    page,
  }) => {
    const user = buildAdminUser('SUPERADMIN_GLOBAL');
    expect(CANONICAL_19_FLAG_KEYS).toHaveLength(19);
    const state = createInitialMockState();
    await injectAuthAndWsStub(page, user);
    await installV130GapMocks(page, user, state);

    // 1. WebFig L2 graceful missing package degradation
    await page.goto(ROUTE_WEBFIG_L2_CONTAINER);
    await page.waitForLoadState('networkidle');
    await expect(page.locator('.layer2-view')).toBeVisible();

    const missingBanner = page.locator('#layer2-package-not-installed-banner');
    await expect(missingBanner).toBeVisible();
    await expect(missingBanner).toHaveAttribute('role', 'status');

    const newRecordBtn = page.getByRole('button', { name: /Nuevo Registro|New Record/i });
    await expect(newRecordBtn).toBeDisabled();
    await assertZeroAxeViolations(page);

    // 2. 19 Feature Flags Studio verification
    await page.goto(ROUTE_TENANT_MODULES);
    await page.waitForLoadState('networkidle');
    await expect(page.locator('.tenant-modules-studio')).toBeVisible();
    await expect(
      page
        .locator('.metric-pill', { hasText: /Módulos Activos|Active Modules/i })
        .locator('.pill-value'),
    ).toContainText('19 / 19');
    await assertZeroAxeViolations(page);
  });
});
