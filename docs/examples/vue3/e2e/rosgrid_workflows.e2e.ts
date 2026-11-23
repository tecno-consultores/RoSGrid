// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { test, expect, type Page } from '@playwright/test';

const MOCK_USER = {
  id: '01928900-0000-7000-8000-000000000001',
  username: 'e2e_admin',
  email: 'admin@isp-norte.com',
  role: 'TENANT_ADMIN',
  tenant_id: '01928900-0000-7000-8000-000000000010',
  tenant_slug: 'isp-norte',
  totp_enabled: true,
  tenant_feature_flags: {
    isp_module_enabled: true,
    enforce_maker_checker: true,
    auto_safemode_enforced: true,
    onboarding_completed: true,
    default_locale: 'es',
  },
};

const STATIC_OSM_TILE_BASE64 =
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==';

async function installWorkflowMocks(page: Page): Promise<void> {
  // Playwright evalúa page.route() en orden LIFO: el catch-all debe registrarse primero.
  await page.route('**/api/**', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ status: 'ok', items: [] }),
    });
  });

  await page.route('**/api/v1/auth/**', async (route) => {
    const url = route.request().url();
    if (url.includes('/bootstrap-status')) {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          is_bootstrapped: true,
          registration_enabled: true,
        }),
      });
    } else if (url.includes('/login')) {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          next_step: 'VERIFY_2FA_TOTP',
          challenge_id: 'chal-e2e-001',
          tenant_slug: 'isp-norte',
        }),
      });
    } else if (
      url.includes('/2fa/verify') ||
      url.includes('/verify-2fa') ||
      url.includes('/auth/me')
    ) {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          user: MOCK_USER,
          csrf_token: 'e2e-mock-csrf-token',
          session_id: 'e2e-mock-session-id',
        }),
      });
    } else {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ status: 'ok' }),
      });
    }
  });

  await page.route('**/api/v1/tenants/*/features', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(MOCK_USER.tenant_feature_flags),
    });
  });

  await page.route('**/api/v1/inventory/routers**', async (route) => {
    const mockRouter = {
      id: '01928900-aaaa-7bbb-8ccc-111122223333',
      tenant_id: MOCK_USER.tenant_id,
      display_name: 'RB4011-Borde-Naguanagua',
      ros_identity: 'MK-BORDE-01',
      ip_address: '10.10.0.1',
      api_port: 443,
      network_role: 'WAN_BALANCER',
      admin_state: 'PRODUCTION',
      operational_status: 'ONLINE',
      is_reachable: true,
      ros_version: '7.16.1',
      ssl_trust_status: 'TRUSTED_PINNED',
    };
    const isDetail = /\/inventory\/routers\/[^/?]+/.test(route.request().url());
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(isDetail ? mockRouter : { items: [mockRouter] }),
    });
  });

  await page.route('**/api/v1/ipam/**', async (route) => {
    await route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
  });

  await page.route('**/api/v1/compliance/**', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ active_profile: 'STANDARD', policies: [], findings: [], items: [] }),
    });
  });

  await page.route('**/api/v1/routers/*/webfig/**', async (route) => {
    const url = route.request().url();
    if (url.includes('/safemode/status')) {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ active: false, remaining_seconds: 0 }),
      });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ items: [] }),
    });
  });

  await page.route('**/api/v1/optical-boxes**', async (route) => {
    await route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
  });

  await page.route('**/api/v1/subscriber-devices**', async (route) => {
    await route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
  });

  await page.route('**/*tile.openstreetmap.org/**', async (tileRoute) => {
    await tileRoute.fulfill({
      status: 200,
      contentType: 'image/png',
      body: Buffer.from(STATIC_OSM_TILE_BASE64, 'base64'),
    });
  });
}

test.describe('Flujos de Negocio E2E Críticos de RoSGrid (docs/specs/28)', () => {
  test('1. Flujo Login Multi-Tenant y Paso a 2FA TOTP', async ({ page }) => {
    await installWorkflowMocks(page);

    await page.goto('/login');
    await page.waitForLoadState('domcontentloaded');

    await page.locator('#tenant-slug').fill('isp-norte');
    await page.locator('#login-email').fill('admin@isp-norte.com');
    await page.locator('#login-password').fill('ClaveSegura123!');
    await page.locator('button.btn-submit').click();

    const totpInput = page.locator('#verify-totp-input');
    await expect(totpInput).toBeVisible();
    await totpInput.fill('123456');

    await expect(page).not.toHaveURL(/\/login/);
    await expect(page.locator('.rg-shell')).toBeVisible();
  });

  test.describe('Rutas Protegidas Autenticadas', () => {
    test.beforeEach(async ({ page }) => {
      await page.addInitScript((userJson: string) => {
        window.localStorage.setItem('rosgrid_user', userJson);
        window.localStorage.setItem('rosgrid_csrf', 'e2e-mock-csrf-token');
        window.localStorage.setItem('rosgrid_session_id', 'e2e-mock-session-id');
      }, JSON.stringify(MOCK_USER));

      await installWorkflowMocks(page);
    });

    test('2. Flujo Dashboard y Renderizado de Vistas de Inventario', async ({ page }) => {
      await page.goto('/dashboard');
      await page.waitForLoadState('networkidle');
      await expect(page).not.toHaveURL(/\/login/);
      await expect(page.locator('.mission-hub')).toBeVisible();
      await expect(page.locator('.kpi-strip')).toBeVisible();

      await page.goto('/inventory/routers');
      await page.waitForLoadState('networkidle');
      await expect(page).not.toHaveURL(/\/login/);
      await expect(page.locator('.inventory-view')).toBeVisible();
      await expect(page.locator('.rg-table')).toBeVisible();
    });

    test('3. Flujo NOC Wallboard e Inmutabilidad de Auditoría', async ({ page }) => {
      await page.goto('/noc-wallboard');
      await page.waitForLoadState('networkidle');
      await expect(page).not.toHaveURL(/\/login/);
      await expect(page.locator('.noc-wallboard')).toBeVisible();
      await expect(page.locator('.kpi-strip')).toBeVisible();

      await page.goto('/audit-logs');
      await page.waitForLoadState('networkidle');
      await expect(page).not.toHaveURL(/\/login/);
      await expect(page.locator('.audit-view')).toBeVisible();
      await expect(page.locator('button.btn--verify')).toBeVisible();
    });

    test('4. Flujo WebFig v7 con Safe Mode y Landmark Único (Spec 117)', async ({ page }) => {
      await page.goto('/routers/01928900-aaaa-7bbb-8ccc-111122223333/webfig/live');
      await page.waitForLoadState('networkidle');
      await expect(page).not.toHaveURL(/\/login/);
      await expect(page.locator('.webfig-layout')).toBeVisible();
      await expect(page.locator('.router-context-header')).toBeVisible();
      await expect(page.getByRole('banner')).toHaveCount(1);
    });

    test('5. Navegación Maker-Checker, IPAM y Cumplimiento Normativo', async ({ page }) => {
      await page.goto('/approvals');
      await page.waitForLoadState('networkidle');
      await expect(page).not.toHaveURL(/\/login/);
      await expect(page.locator('#main-content')).toBeVisible();

      await page.goto('/ipam');
      await page.waitForLoadState('networkidle');
      await expect(page.locator('.ipam-management-view')).toBeVisible();

      await page.goto('/enterprise/compliance');
      await page.waitForLoadState('networkidle');
      await expect(page.locator('.enterprise-compliance-view')).toBeVisible();
    });

    test('6. Conmutación Dinámica de Temas Accesibles (Oscuro / Claro / NOC)', async ({ page }) => {
      await page.goto('/dashboard');
      await page.waitForLoadState('networkidle');
      await page.locator('#user-profile-trigger').click();
      const themeSection = page.locator('.dropdown-section--theme');
      await expect(themeSection).toBeVisible();

      const radios = themeSection.locator('button[role="radio"]');
      await expect(radios).toHaveCount(3);

      const THEME_ATTR = 'data-theme';
      await radios.nth(1).click();
      await expect(page.locator('html')).toHaveAttribute(THEME_ATTR, 'light');
      await radios.nth(2).click();
      await expect(page.locator('html')).toHaveAttribute(THEME_ATTR, 'noc-high-contrast');
      await radios.nth(0).click();
      await expect(page.locator('html')).toHaveAttribute(THEME_ATTR, 'dark');
    });
  });
});
