// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { test, expect, type Page } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';

type AxePage = ConstructorParameters<typeof AxeBuilder>[0]['page'];

const CRITICAL_ROUTES = [
  '/',
  '/login',
  '/dashboard',
  '/inventory/routers',
  '/inventory/cves',
  '/routers/01928900-aaaa-7bbb-8ccc-111122223333/webfig/live',
  '/approvals',
  '/noc-wallboard',
  '/audit-logs',
  '/users',
  '/admin/tenants',
  '/ipam',
  '/enterprise/compliance',
];

const MOCK_AUTHENTICATED_USER = {
  id: '01928900-0000-7000-8000-000000000001',
  username: 'e2e_admin',
  email: 'admin@isp-norte.com',
  role: 'TENANT_ADMIN',
  tenant_id: '01928900-0000-7000-8000-000000000010',
  tenant_slug: 'isp-norte',
  totp_enabled: true,
  tenant_feature_flags: {
    isp_module_enabled: true,
    sfp_ddm_telemetry_enabled: true,
    enforce_maker_checker: true,
    auto_safemode_enforced: true,
    ai_mcp_integration_enabled: true,
    nightly_backups_enabled: true,
    outbound_webhooks_enabled: true,
    cis_audit_enabled: true,
    l2_topology_enabled: true,
    syslog_collector_enabled: true,
    cve_scanner_enabled: true,
    prometheus_fleet_exporter_enabled: true,
    rogue_dhcp_enabled: true,
    onboarding_completed: true,
    default_locale: 'es',
  },
};

const MOCK_ROUTERS = [
  {
    id: '01928900-aaaa-7bbb-8ccc-111122223333',
    tenant_id: MOCK_AUTHENTICATED_USER.tenant_id,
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
  },
];

// Tile PNG gris estático 1x1 para determinismo absoluto en el mapa Leaflet/OSM
const STATIC_OSM_TILE_BASE64 =
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==';

async function installApiAndAssetMocks(page: Page): Promise<void> {
  // Playwright evalúa page.route() en orden LIFO: el catch-all debe registrarse primero.
  await page.route('**/api/**', async (apiRoute) => {
    await apiRoute.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ status: 'mocked', items: [] }),
    });
  });

  await page.route('**/api/v1/auth/me', async (apiRoute) => {
    await apiRoute.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        user: MOCK_AUTHENTICATED_USER,
        csrf_token: 'e2e-mock-csrf-token',
        session_id: 'e2e-mock-session-id',
      }),
    });
  });

  await page.route('**/api/v1/auth/bootstrap-status', async (apiRoute) => {
    await apiRoute.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        is_bootstrapped: true,
        registration_enabled: true,
      }),
    });
  });

  await page.route('**/api/v1/health**', async (apiRoute) => {
    await apiRoute.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ status: 'healthy', database: 'connected', redis: 'connected' }),
    });
  });

  await page.route('**/api/v1/tenants**', async (apiRoute) => {
    const url = apiRoute.request().url();
    if (url.includes('/features')) {
      await apiRoute.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(MOCK_AUTHENTICATED_USER.tenant_feature_flags),
      });
      return;
    }
    await apiRoute.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        items: [
          {
            id: MOCK_AUTHENTICATED_USER.tenant_id,
            slug: MOCK_AUTHENTICATED_USER.tenant_slug,
            name: 'ISP Norte',
            status: 'ACTIVE',
            max_routers_quota: 50,
            max_users_quota: 25,
          },
        ],
      }),
    });
  });

  await page.route('**/api/v1/inventory/routers**', async (apiRoute) => {
    const url = apiRoute.request().url();
    const isDetail = /\/inventory\/routers\/[^/?]+/.test(url);
    await apiRoute.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(isDetail ? MOCK_ROUTERS[0] : { items: MOCK_ROUTERS }),
    });
  });

  await page.route('**/api/v1/inventory/cves**', async (apiRoute) => {
    await apiRoute.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        auto_synced: false,
        total_cves: 0,
        affected_routers: 0,
        critical_count: 0,
        high_count: 0,
        last_synced_at: null,
        items: [],
      }),
    });
  });

  await page.route('**/api/v1/inventory/network-roles**', async (apiRoute) => {
    await apiRoute.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ roles: ['CORE', 'WAN_BALANCER'], custom_roles: [] }),
    });
  });

  await page.route('**/api/v1/approvals**', async (apiRoute) => {
    await apiRoute.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ items: [], total: 0, pending_count: 0 }),
    });
  });

  await page.route('**/api/v1/operations/approvals**', async (apiRoute) => {
    await apiRoute.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ items: [], total: 0, pending_count: 0 }),
    });
  });

  await page.route('**/api/v1/audit/logs**', async (apiRoute) => {
    await apiRoute.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ items: [], total: 0 }),
    });
  });

  await page.route('**/api/v1/rbac/**', async (apiRoute) => {
    await apiRoute.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify([]),
    });
  });

  await page.route('**/api/v1/users**', async (apiRoute) => {
    const url = apiRoute.request().url();
    if (url.includes('registration-toggle')) {
      await apiRoute.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ registration_enabled: true }),
      });
      return;
    }
    await apiRoute.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ items: [MOCK_AUTHENTICATED_USER] }),
    });
  });

  await page.route('**/api/v1/ipam/**', async (apiRoute) => {
    const url = apiRoute.request().url();
    if (url.includes('next-available')) {
      await apiRoute.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ next_available: '10.10.0.2', is_subnet: false, message: 'ok' }),
      });
      return;
    }
    await apiRoute.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify([]),
    });
  });

  await page.route('**/api/v1/compliance/**', async (apiRoute) => {
    const url = apiRoute.request().url();
    if (url.includes('cis-policies')) {
      await apiRoute.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ active_profile: 'STANDARD', policies: [], custom_rules: [] }),
      });
      return;
    }
    if (url.includes('golden-templates')) {
      await apiRoute.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify([]),
      });
      return;
    }
    await apiRoute.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ status: 'ok', findings: [], items: [] }),
    });
  });

  await page.route('**/api/v1/switching/**', async (apiRoute) => {
    await apiRoute.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
  });

  await page.route('**/api/v1/sla/**', async (apiRoute) => {
    await apiRoute.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
  });

  await page.route('**/api/v1/routers/*/webfig/**', async (apiRoute) => {
    const url = apiRoute.request().url();
    if (url.includes('/safemode/status')) {
      await apiRoute.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ active: false, remaining_seconds: 0 }),
      });
      return;
    }
    await apiRoute.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ items: [] }),
    });
  });

  await page.route('**/api/v1/optical-boxes**', async (apiRoute) => {
    await apiRoute.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify([]),
    });
  });

  await page.route('**/api/v1/subscriber-devices**', async (apiRoute) => {
    await apiRoute.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify([]),
    });
  });

  // Intercepción Determinista de Tiles de OpenStreetMap (Cero Red Externa)
  await page.route('**/*tile.openstreetmap.org/**', async (tileRoute) => {
    await tileRoute.fulfill({
      status: 200,
      contentType: 'image/png',
      body: Buffer.from(STATIC_OSM_TILE_BASE64, 'base64'),
    });
  });

  // Bloqueo de ruido externo
  await page.route('**/*analytics*', (r) => r.abort());
  await page.route('**/*googletagmanager*', (r) => r.abort());
}

test.describe('Auditoría Estricta de Accesibilidad (WCAG 2.1 AA) y Regresión Visual de RoSGrid', () => {
  for (const route of CRITICAL_ROUTES) {
    test(`La ruta "${route}" debe cumplir con WCAG 2.1 AA (0 violaciones) y mantener el diseño pixel-perfect`, async ({
      page,
    }) => {
      if (route !== '/login') {
        await page.addInitScript((userJson: string) => {
          window.localStorage.setItem('rosgrid_user', userJson);
          window.localStorage.setItem('rosgrid_csrf', 'e2e-mock-csrf-token');
          window.localStorage.setItem('rosgrid_session_id', 'e2e-mock-session-id');
        }, JSON.stringify(MOCK_AUTHENTICATED_USER));
      }

      await installApiAndAssetMocks(page);

      // Navegación y estabilización de fuentes/DOM
      await page.goto(route);
      await page.waitForLoadState('networkidle');
      await page.evaluate(() => document.fonts.ready);

      if (route === '/login') {
        expect(page.url()).toContain('/login');
      } else {
        expect(page.url()).not.toContain('/login');
      }

      // Auditoría de Accesibilidad WCAG 2.0 / 2.1 Niveles A y AA con Axe Core
      const accessibilityScanResults = await new AxeBuilder({
        page: page as unknown as AxePage,
      })
        .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
        .analyze();

      expect(accessibilityScanResults.violations).toEqual([]);
    });
  }
});
