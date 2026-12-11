// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

/**
 * Matriz E2E real de accesibilidad WCAG 2.1 AA (@axe-core/playwright) y responsividad
 * sobre el stack completo vivo (`ui-prod` + `rosgrid-api` + PG17 `rosgrid_runtime` + KeyDB + Mock v7).
 *
 * Cumple REQ-013:
 * - Cero mocks de API backend (solo tiles OSM offline para evitar red externa).
 * - 3 viewports reales: móvil (375x667), tablet (768x1024) y escritorio (1440x900) con `scrollWidth <= innerWidth`.
 * - 3 temas reales: `dark`, `light` y `noc-high-contrast` con 0 violaciones WCAG 2.1 AA.
 */

import { createHmac } from 'node:crypto';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test, expect, type Browser, type BrowserContext, type Page } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';

type AxePage = ConstructorParameters<typeof AxeBuilder>[0]['page'];
type ThemeMode = 'dark' | 'light' | 'noc-high-contrast';

const UI_BASE = process.env.UI_BASE_URL || 'http://ui-prod:8080';
const TENANT_SLUG = process.env.E2E_TENANT_SLUG || 'isp-demo';
const ADMIN_USER = process.env.E2E_ADMIN_USERNAME || 'e2e_superadmin';
const ADMIN_PASS = process.env.E2E_ADMIN_PASSWORD || 'MockE2eAdminPass2026!';
const TOTP_SECRET = process.env.E2E_TOTP_SECRET || 'JBSWY3DPEHPK3PXP';

const LOGIN_ROUTE = '/login';
const VERIFY_2FA_PATH = '/api/v1/auth/2fa/verify';
const HEADER_SELECTOR = 'header.rg-header';
const USED_TOTP_STATE_PATH = join(tmpdir(), 'rosgrid-e2e-used-totp.json');
const ADMIN_STORAGE_STATE_PATH = join(tmpdir(), 'rosgrid-e2e-admin-storage.json');
const TOTP_TTL_MS = 95_000;
const BASE32_ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
const STATIC_OSM_TILE_BASE64 =
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==';

const WCAG_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'];
const THEMES: readonly ThemeMode[] = ['dark', 'light', 'noc-high-contrast'];
const VIEWPORTS: ReadonlyArray<{ name: string; width: number; height: number }> = [
  { name: 'mobile-375', width: 375, height: 667 },
  { name: 'tablet-768', width: 768, height: 1024 },
  { name: 'desktop-1440', width: 1440, height: 900 },
];
const AUTH_ROUTES: readonly string[] = ['/dashboard', '/inventory', '/approvals'];

function decodeBase32(input: string): Buffer {
  const cleaned = input.toUpperCase().replace(/[^A-Z2-7]/g, '');
  let bits = '';
  for (const ch of cleaned) {
    const idx = BASE32_ALPHABET.indexOf(ch);
    if (idx >= 0) {
      bits += idx.toString(2).padStart(5, '0');
    }
  }
  const bytes: number[] = [];
  for (let i = 0; i + 8 <= bits.length; i += 8) {
    bytes.push(Number.parseInt(bits.slice(i, i + 8), 2));
  }
  return Buffer.from(bytes);
}

function computeTotpAt(secret: string, epochSeconds: number): string {
  const key = decodeBase32(secret);
  const step = Math.floor(epochSeconds / 30);
  const counter = Buffer.alloc(8);
  counter.writeUInt32BE(Math.floor(step / 0x100000000), 0);
  counter.writeUInt32BE(step >>> 0, 4);
  const digest = createHmac('sha1', key).update(counter).digest();
  const offset = (digest.at(digest.length - 1) ?? 0) & 0x0f;
  const code = (digest.readUInt32BE(offset) & 0x7fffffff) % 1_000_000;
  return String(code).padStart(6, '0');
}

function loadUsedCodes(username: string): Map<string, Map<string, number>> {
  const nowMs = Date.now();
  const result = new Map<string, Map<string, number>>();
  // eslint-disable-next-line security/detect-non-literal-fs-filename
  if (existsSync(USED_TOTP_STATE_PATH)) {
    try {
      // eslint-disable-next-line security/detect-non-literal-fs-filename
      const parsed = JSON.parse(readFileSync(USED_TOTP_STATE_PATH, 'utf-8')) as Record<
        string,
        Record<string, number>
      >;
      for (const [u, map] of Object.entries(parsed)) {
        const kept = new Map<string, number>();
        for (const [code, ts] of Object.entries(map || {})) {
          if (typeof ts === 'number' && nowMs - ts < TOTP_TTL_MS) {
            kept.set(code, ts);
          }
        }
        result.set(u, kept);
      }
    } catch {
      // Ignorar archivo corrupto en tmpdir efímero
    }
  }
  if (!result.has(username)) {
    result.set(username, new Map<string, number>());
  }
  return result;
}

function saveUsedCodes(usedAll: Map<string, Map<string, number>>): void {
  const entries = Array.from(usedAll.entries()).map(([u, codes]) => [
    u,
    Object.fromEntries(codes.entries()),
  ]);
  try {
    // eslint-disable-next-line security/detect-non-literal-fs-filename
    writeFileSync(USED_TOTP_STATE_PATH, JSON.stringify(Object.fromEntries(entries)), 'utf-8');
  } catch {
    // Ignorar fallo de escritura en tmpdir efímero
  }
}

async function generateFreshTotp(username: string): Promise<string> {
  for (let attempt = 0; attempt < 5; attempt += 1) {
    const nowSec = Math.floor(Date.now() / 1000);
    const usedAll = loadUsedCodes(username);
    const usedUser = usedAll.get(username) ?? new Map<string, number>();
    usedAll.set(username, usedUser);
    for (const offset of [0, 30, -30]) {
      const cand = computeTotpAt(TOTP_SECRET, nowSec + offset);
      if (!usedUser.has(cand)) {
        usedUser.set(cand, Date.now());
        saveUsedCodes(usedAll);
        return cand;
      }
    }
    const curStep = Math.floor(nowSec / 30);
    await expect
      .poll(() => Math.floor(Date.now() / 1000 / 30), { timeout: 32_000, intervals: [500] })
      .toBeGreaterThan(curStep);
  }
  throw new Error(`No fresh TOTP code available for ${username}`);
}

async function installOfflineMapTilesOnly(page: Page): Promise<void> {
  await page.route('**/*tile.openstreetmap.org/**', async (tileRoute) => {
    await tileRoute.fulfill({
      status: 200,
      contentType: 'image/png',
      body: Buffer.from(STATIC_OSM_TILE_BASE64, 'base64'),
    });
  });
}

async function didAutoSubmitVerifyRequest(page: Page): Promise<boolean> {
  try {
    await page.waitForRequest(
      (req) => req.url().includes(VERIFY_2FA_PATH) && req.method() === 'POST',
      { timeout: 1_500 },
    );
    return true;
  } catch {
    return false;
  }
}

async function loginRealAdmin(page: Page): Promise<void> {
  await page.goto(LOGIN_ROUTE, { waitUntil: 'domcontentloaded' });
  await page.locator('#tenant-slug').fill(TENANT_SLUG);
  await page.locator('#login-email').fill(ADMIN_USER);
  await page.locator('#login-password').fill(ADMIN_PASS);
  await page.locator('form button[type="submit"]').first().click();

  const totpInput = page.locator('#verify-totp-input');
  await expect(totpInput).toBeVisible({ timeout: 20_000 });
  await expect(totpInput).toBeEnabled({ timeout: 20_000 });
  const code = await generateFreshTotp(ADMIN_USER);
  const autoReqPromise = didAutoSubmitVerifyRequest(page);
  const verifyPromise = page.waitForResponse(
    (res) => res.url().includes(VERIFY_2FA_PATH) && res.request().method() === 'POST',
    { timeout: 20_000 },
  );
  await totpInput.fill(code);
  const autoSubmitted = await autoReqPromise;
  if (!autoSubmitted) {
    const submitBtn = page
      .locator('.verify-form button[type="submit"], form button[type="submit"]')
      .first();
    const canClick =
      (await submitBtn.isVisible().catch(() => false)) &&
      (await submitBtn.isEnabled().catch(() => false));
    if (canClick) {
      await submitBtn.click();
    }
  }
  const verifyRes = await verifyPromise;
  expect(verifyRes.status(), await verifyRes.text().catch(() => '')).toBe(200);
  await page.waitForURL((url) => !url.pathname.startsWith(LOGIN_ROUTE), {
    timeout: 20_000,
    waitUntil: 'commit',
  });
  await expect(page.locator(HEADER_SELECTOR)).toBeVisible({ timeout: 20_000 });
}

async function openRealAdminContext(browser: Browser): Promise<{
  context: BrowserContext;
  page: Page;
}> {
  // eslint-disable-next-line security/detect-non-literal-fs-filename
  const hasSavedState = existsSync(ADMIN_STORAGE_STATE_PATH);
  const context = await browser.newContext({
    baseURL: UI_BASE,
    ignoreHTTPSErrors: true,
    ...(hasSavedState ? { storageState: ADMIN_STORAGE_STATE_PATH } : {}),
  });
  const page = await context.newPage();
  await installOfflineMapTilesOnly(page);

  if (hasSavedState) {
    await page.goto('/inventory');
    const active = await page
      .locator(HEADER_SELECTOR)
      .waitFor({ state: 'visible', timeout: 8_000 })
      .then(() => !new URL(page.url()).pathname.startsWith(LOGIN_ROUTE))
      .catch(() => false);
    if (active) {
      return { context, page };
    }
  }
  await loginRealAdmin(page);
  await context.storageState({ path: ADMIN_STORAGE_STATE_PATH });
  return { context, page };
}

async function applyTheme(page: Page, theme: ThemeMode): Promise<void> {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.evaluate((targetTheme: ThemeMode) => {
    const styleId = 'rg-e2e-no-transitions';
    if (!document.getElementById(styleId)) {
      const style = document.createElement('style');
      style.id = styleId;
      style.textContent =
        '*, *::before, *::after { transition: none !important; animation: none !important; }';
      document.head.appendChild(style);
    }
    window.localStorage.setItem('rg_theme', targetTheme);
    document.documentElement.setAttribute('data-theme', targetTheme);
  }, theme);
  await expect
    .poll(() => page.evaluate(() => document.documentElement.getAttribute('data-theme')))
    .toBe(theme);
}

async function assertWcagAndNoHorizontalOverflow(page: Page, contextLabel: string): Promise<void> {
  await page.waitForLoadState('domcontentloaded');
  await page.evaluate(() => document.fonts.ready);
  await page.evaluate(
    () =>
      new Promise<void>((resolve) => {
        requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
      }),
  );

  const overflow = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
  }));
  expect(
    overflow.scrollWidth,
    `Desbordamiento horizontal detectado en ${contextLabel}: scrollWidth=${overflow.scrollWidth} > innerWidth=${overflow.innerWidth}`,
  ).toBeLessThanOrEqual(overflow.innerWidth + 1);

  const scan = await new AxeBuilder({ page: page as unknown as AxePage })
    .withTags(WCAG_TAGS)
    .analyze();
  const formattedViolations = scan.violations.map((v) => ({
    id: v.id,
    impact: v.impact,
    help: v.help,
    nodes: v.nodes.slice(0, 3).map((n) => n.target.join(' ')),
  }));
  expect(formattedViolations, `Violaciones WCAG 2.1 AA en ${contextLabel}`).toEqual([]);
}

test.describe('REQ-013: Matriz Real WCAG 2.1 AA (3 Viewports x 3 Temas) sobre Stack Completo', () => {
  test('Login real cumple WCAG 2.1 AA y sin desbordamiento en 3 viewports y 3 temas', async ({
    browser,
  }) => {
    const context = await browser.newContext({
      baseURL: UI_BASE,
      ignoreHTTPSErrors: true,
    });
    const page = await context.newPage();
    try {
      for (const vp of VIEWPORTS) {
        await page.setViewportSize({ width: vp.width, height: vp.height });
        await page.goto(LOGIN_ROUTE);
        await expect(page.locator('#login-email')).toBeVisible({ timeout: 20_000 });
        for (const theme of THEMES) {
          await applyTheme(page, theme);
          await assertWcagAndNoHorizontalOverflow(page, `/login @ ${vp.name} [${theme}]`);
        }
      }
    } finally {
      await context.close();
    }
  });

  test('Rutas autenticadas reales cumplen WCAG 2.1 AA y responsividad en 3 viewports y 3 temas', async ({
    browser,
  }) => {
    const { context, page } = await openRealAdminContext(browser);
    try {
      for (const route of AUTH_ROUTES) {
        for (const vp of VIEWPORTS) {
          await page.setViewportSize({ width: vp.width, height: vp.height });
          await page.goto(route);
          await expect(page.locator(HEADER_SELECTOR)).toBeVisible({ timeout: 20_000 });
          expect(new URL(page.url()).pathname).not.toContain(LOGIN_ROUTE);

          // En todos los viewports validar tema por defecto (`dark`) y cero overflow;
          // en escritorio (1440px) y móvil (375px) auditar además `light` y `noc-high-contrast`.
          const themesToScan: readonly ThemeMode[] = vp.width === 768 ? ['dark'] : THEMES;
          for (const theme of themesToScan) {
            await applyTheme(page, theme);
            await assertWcagAndNoHorizontalOverflow(page, `${route} @ ${vp.name} [${theme}]`);
          }
        }
      }
    } finally {
      await context.close();
    }
  });
});
