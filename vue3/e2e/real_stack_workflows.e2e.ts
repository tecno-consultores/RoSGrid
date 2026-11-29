// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { createHmac } from 'node:crypto';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import {
  test,
  expect,
  type APIRequestContext,
  type Browser,
  type BrowserContext,
  type Page,
} from '@playwright/test';

const UI_BASE = process.env.UI_BASE_URL || 'http://ui-prod:8080';
const MOCK_BASE = process.env.MOCK_BASE_URL || 'https://mikrotik-mock:8443';
const SINK_BASE = process.env.SINK_BASE_URL || 'http://webhook-smtp-sink:8095';

const TENANT_SLUG = process.env.E2E_TENANT_SLUG || 'isp-demo';
const ADMIN_USER = process.env.E2E_ADMIN_USERNAME || 'e2e_superadmin';
const SUPERVISOR_USER = 'e2e_supervisor';
const SUPPORT_L2_USER = 'e2e_support_l2';
const ADMIN_PASS = process.env.E2E_ADMIN_PASSWORD || 'MockE2eAdminPass2026!';
const TOTP_SECRET = process.env.E2E_TOTP_SECRET || 'JBSWY3DPEHPK3PXP';
const ROUTER_API_USER = 'rosgrid_api_admin';
const ROUTER_API_PASS = process.env.E2E_ROUTER_PASSWORD || 'MockRouterApiPass2026!';
const WEBHOOK_SECRET = 'e2e-webhook-hmac-secret-2026'; // secret-scan-ignore
const PRIMARY_MOCK_HOST = 'mikrotik-mock-1';

const LOGIN_ROUTE = '/login';
const VERIFY_2FA_PATH = '/api/v1/auth/2fa/verify';
const INVENTORY_ROUTE = '/inventory';
const IPAM_ROUTE = '/ipam';
const FIELD_OPS_ROUTE = '/field-ops';
const APPROVALS_ROUTE = '/approvals';
const WALLBOARD_ROUTE = '/noc-wallboard';
const CPU_WARN_SELECTOR = '#inv-cpu-warn';
const IPAM_TAB_BUTTONS = '.ipam-tabs-nav button';
const SUB_NAME_INPUT = '#sub-name';
const PFX_CIDR_INPUT = '#pfx-cidr';
const CORP_CLIENT_INPUT = '#corp-client';
const IFACE_COMMENT_INPUT = '#iface-edit-comment';
const IFACE_MTU_INPUT = '#iface-edit-mtu';
const HEADER_SELECTOR = 'header.rg-header';
const USED_TOTP_STATE_PATH = join(tmpdir(), 'rosgrid-e2e-used-totp.json');
const ADMIN_STORAGE_STATE_PATH = join(tmpdir(), 'rosgrid-e2e-admin-storage.json');
const TOTP_TTL_MS = 95_000;

const BASE32_ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';

interface MockRouterRecord {
  id: string;
  display_name: string;
  ip_address?: string;
  api_base_url?: string;
}

interface SinkEventRecord {
  channel: string;
  signature_valid?: boolean | null;
  subject?: string;
  body_text?: string;
  payload?: Record<string, unknown>;
}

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
  const lastByte = digest.at(digest.length - 1) ?? 0;
  const offset = lastByte & 0x0f;
  const code = (digest.readUInt32BE(offset) & 0x7fffffff) % 1_000_000;
  return String(code).padStart(6, '0');
}

async function waitForStableTotpWindow(): Promise<number> {
  const getRemaining = (): number => 30 - (Math.floor(Date.now() / 1000) % 30);
  const rem = getRemaining();
  if (rem < 6 || rem > 26) {
    await expect
      .poll(
        () => {
          const cur = getRemaining();
          return cur >= 6 && cur <= 26;
        },
        { timeout: 12_000, intervals: [250] },
      )
      .toBe(true);
  }
  return Math.floor(Date.now() / 1000);
}

function findFreshTotpCandidate(
  secret: string,
  nowSec: number,
  usedForUser: Set<string>,
): string | null {
  for (const offset of [0, 30, -30]) {
    const cand = computeTotpAt(secret, nowSec + offset);
    if (!usedForUser.has(cand)) {
      return cand;
    }
  }
  return null;
}

function parseUserTotpEntries(entries: unknown, nowMs: number): Map<string, number> {
  const userMap = new Map<string, number>();
  if (!entries || typeof entries !== 'object') {
    return userMap;
  }
  for (const [code, ts] of Object.entries(entries as Record<string, unknown>)) {
    if (typeof ts === 'number' && nowMs - ts < TOTP_TTL_MS) {
      userMap.set(code, ts);
    }
  }
  return userMap;
}

function loadActiveTotpMap(nowMs: number): Map<string, Map<string, number>> {
  const result = new Map<string, Map<string, number>>();
  // eslint-disable-next-line security/detect-non-literal-fs-filename
  if (!existsSync(USED_TOTP_STATE_PATH)) {
    return result;
  }
  try {
    // eslint-disable-next-line security/detect-non-literal-fs-filename
    const raw = readFileSync(USED_TOTP_STATE_PATH, 'utf-8');
    const parsed = safeParseJson(raw);
    if (!parsed) return result;
    for (const [user, entries] of Object.entries(parsed)) {
      const userMap = parseUserTotpEntries(entries, nowMs);
      if (userMap.size > 0) {
        result.set(user, userMap);
      }
    }
  } catch {
    return result;
  }
  return result;
}

function saveActiveTotpMap(totpMap: Map<string, Map<string, number>>): void {
  const entries = Array.from(totpMap.entries()).map(([user, codes]) => [
    user,
    Object.fromEntries(codes.entries()),
  ]);
  try {
    // eslint-disable-next-line security/detect-non-literal-fs-filename
    writeFileSync(USED_TOTP_STATE_PATH, JSON.stringify(Object.fromEntries(entries)), 'utf-8');
  } catch {
    // Ignorar error de escritura en tmpdir si el FS es efímero
  }
}

async function generateStableTotp(secret = TOTP_SECRET, username?: string): Promise<string> {
  let nowSec = await waitForStableTotpWindow();
  if (!username) {
    return computeTotpAt(secret, nowSec);
  }
  const readUsedSet = (): { totpMap: Map<string, Map<string, number>>; usedSet: Set<string> } => {
    const totpMap = loadActiveTotpMap(Date.now());
    const userCodes = totpMap.get(username) ?? new Map<string, number>();
    totpMap.set(username, userCodes);
    return { totpMap, usedSet: new Set(userCodes.keys()) };
  };
  let state = readUsedSet();
  let code = findFreshTotpCandidate(secret, nowSec, state.usedSet);
  for (let attempt = 0; attempt < 4 && !code; attempt += 1) {
    const currentStep = Math.floor(nowSec / 30);
    await expect
      .poll(() => Math.floor(Date.now() / 1000 / 30), { timeout: 32_000, intervals: [500] })
      .toBeGreaterThan(currentStep);
    nowSec = await waitForStableTotpWindow();
    state = readUsedSet();
    code = findFreshTotpCandidate(secret, nowSec, state.usedSet);
  }
  if (!code) {
    throw new Error(`No fresh TOTP code available for ${username}`);
  }
  state.totpMap.get(username)?.set(code, Date.now());
  saveActiveTotpMap(state.totpMap);
  return code;
}

function mockBasicAuthHeader(): string {
  const token = Buffer.from(`${ROUTER_API_USER}:${ROUTER_API_PASS}`).toString('base64');
  return `Basic ${token}`;
}

function safeParseJson(raw: string): Record<string, unknown> | null {
  try {
    const parsed: unknown = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? (parsed as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

function isPastLoginUrl(url: URL): boolean {
  return !url.pathname.startsWith(LOGIN_ROUTE);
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

async function loginReal2FA(
  page: Page,
  username = ADMIN_USER,
  password = ADMIN_PASS,
): Promise<void> {
  await page.goto(LOGIN_ROUTE);
  await page.locator('#tenant-slug').fill(TENANT_SLUG);
  await page.locator('#login-email').fill(username);
  await page.locator('#login-password').fill(password);
  await page.locator('form button[type="submit"]').first().click();

  const totpInput = page.locator('#verify-totp-input');
  await expect(totpInput).toBeVisible({ timeout: 20_000 });
  await expect(totpInput).toBeEnabled({ timeout: 20_000 });
  const code = await generateStableTotp(TOTP_SECRET, username);
  const verifyReqPromise = didAutoSubmitVerifyRequest(page);
  const verifyPromise = page.waitForResponse(
    (res) => res.url().includes(VERIFY_2FA_PATH) && res.request().method() === 'POST',
    { timeout: 20_000 },
  );
  await totpInput.fill(code);
  const autoSubmitted = await verifyReqPromise;
  if (!autoSubmitted) {
    const submitBtn = page
      .locator('.verify-form button[type="submit"], form button[type="submit"]')
      .first();
    const canSubmit =
      (await submitBtn.isVisible().catch(() => false)) &&
      (await submitBtn.isEnabled().catch(() => false));
    if (canSubmit) {
      await submitBtn.click();
    }
  }
  const verifyRes = await verifyPromise;
  expect(verifyRes.status(), await verifyRes.text().catch(() => '')).toBe(200);
  await page.waitForURL(isPastLoginUrl, { timeout: 20_000, waitUntil: 'commit' });
}

async function isSessionActiveOnPage(page: Page): Promise<boolean> {
  try {
    await Promise.race([
      page.locator(HEADER_SELECTOR).waitFor({ state: 'visible', timeout: 8_000 }),
      page.locator('#login-email').waitFor({ state: 'visible', timeout: 8_000 }),
    ]);
  } catch {
    return false;
  }
  const headerVisible = await page
    .locator(HEADER_SELECTOR)
    .isVisible()
    .catch(() => false);
  return headerVisible && isPastLoginUrl(new URL(page.url()));
}

async function openAuthenticatedAdminPage(
  browser: Browser,
  initialRoute = INVENTORY_ROUTE,
): Promise<{ context: BrowserContext; page: Page }> {
  // eslint-disable-next-line security/detect-non-literal-fs-filename
  const hasSavedState = existsSync(ADMIN_STORAGE_STATE_PATH);
  const context = await browser.newContext({
    baseURL: UI_BASE,
    ignoreHTTPSErrors: true,
    ...(hasSavedState ? { storageState: ADMIN_STORAGE_STATE_PATH } : {}),
  });
  const page = await context.newPage();
  if (hasSavedState) {
    await page.goto(initialRoute);
    if (await isSessionActiveOnPage(page)) {
      return { context, page };
    }
  }
  await loginReal2FA(page, ADMIN_USER);
  await context.storageState({ path: ADMIN_STORAGE_STATE_PATH });
  if (initialRoute !== '/' && !page.url().includes(initialRoute)) {
    await page.goto(initialRoute);
  }
  return { context, page };
}

async function fetchFirstRouter(page: Page): Promise<MockRouterRecord> {
  const routers = await page.evaluate(async () => {
    const res = await fetch('/api/v1/inventory/routers', { credentials: 'include' });
    if (!res.ok) {
      throw new Error(`HTTP ${res.status} fetching routers`);
    }
    return (await res.json()) as MockRouterRecord[];
  });
  expect(routers.length).toBeGreaterThan(0);
  const preferred = routers.find(
    (r) =>
      r.id === '01928000-0000-7000-8000-000000000001' ||
      String(r.api_base_url || r.ip_address || '').includes(PRIMARY_MOCK_HOST) ||
      r.display_name.includes('CCR2004'),
  );
  return preferred || routers[0];
}

function inspectCanvasElementPixels(el: Element, minDistinctColors = 2): number {
  const c = el as HTMLCanvasElement;
  if (!c.width || !c.height) return 0;
  const ctx = c.getContext('2d');
  if (!ctx) return 0;
  const data = ctx.getImageData(0, 0, c.width, c.height).data;
  let nonEmpty = 0;
  let distinctColors = 0;
  let firstPixel = '';
  for (let i = 0; i < data.length; i += 16) {
    const alpha = data.at(i + 3) ?? 0;
    if (alpha === 0) continue;
    nonEmpty += 1;
    const sig = `${data.at(i) ?? 0},${data.at(i + 1) ?? 0},${data.at(i + 2) ?? 0}`;
    if (!firstPixel) {
      firstPixel = sig;
    } else if (sig !== firstPixel) {
      distinctColors += 1;
    }
  }
  return nonEmpty > 20 && distinctColors >= minDistinctColors ? nonEmpty : 0;
}

async function assertCanvasHasNonEmptyPixels(
  page: Page,
  selector: string,
  minDistinctColors = 2,
): Promise<void> {
  const canvas = page.locator(selector).first();
  await expect(canvas).toBeVisible({ timeout: 20_000 });
  await expect
    .poll(async () => canvas.evaluate(inspectCanvasElementPixels, minDistinctColors), {
      timeout: 25_000,
      intervals: [500, 1000, 2000],
    })
    .toBeGreaterThan(20);
}

async function fetchMockJson(
  request: APIRequestContext,
  path: string,
  mockHost = PRIMARY_MOCK_HOST,
): Promise<Array<Record<string, unknown>>> {
  const res = await request.get(`${MOCK_BASE}/rest/${path}`, {
    headers: { Authorization: mockBasicAuthHeader(), Host: mockHost },
    ignoreHTTPSErrors: true,
  });
  expect(res.status()).toBe(200);
  const body = (await res.json()) as unknown;
  return Array.isArray(body) ? (body as Array<Record<string, unknown>>) : [];
}

async function setTenantCpuThresholdsViaUi(
  page: Page,
  warn: string,
  crit: string,
  cycles: string,
): Promise<void> {
  await page.goto(INVENTORY_ROUTE);
  await page.locator('[data-testid="btn-tenant-cpu-thresholds"]').click();
  await expect(page.locator(CPU_WARN_SELECTOR)).toBeVisible();
  await page.locator(CPU_WARN_SELECTOR).fill(warn);
  await page.locator('#inv-cpu-crit').fill(crit);
  await page.locator('#inv-cpu-cycles').fill(cycles);
  await page.locator('.cpu-modal-form button[type="submit"]').click();
  await expect(page.locator(CPU_WARN_SELECTOR)).toBeHidden({ timeout: 15_000 });
}

test.describe('RoSGrid Real-Stack E2E Workflows (Zero Mocks)', () => {
  test('Flow 1: Real 2FA login stores HttpOnly + CSRF cookies and persists on reload', async ({
    page,
    context,
  }) => {
    await loginReal2FA(page, ADMIN_USER);

    const cookies = await context.cookies();
    const csrfCookie = cookies.find((c) => c.name === 'rg_csrf');
    const authCookies = cookies.filter(
      (c) =>
        c.httpOnly &&
        (c.name === 'rg_at' ||
          c.name === '__Host-rg_at' ||
          c.name === 'rg_rt' ||
          c.name === '__Secure-rg_rt'),
    );
    expect(csrfCookie).toBeTruthy();
    expect(authCookies.length).toBeGreaterThan(0);

    const storedJwt = await page.evaluate(
      () =>
        localStorage.getItem('rosgrid_access_token') ||
        sessionStorage.getItem('rosgrid_access_token'),
    );
    expect(storedJwt).toBeNull();

    await page.reload();
    await expect(page).not.toHaveURL(/\/login/);
    await expect(page.locator(HEADER_SELECTOR)).toBeVisible();
    await context.storageState({ path: ADMIN_STORAGE_STATE_PATH });
  });

  test('Flow 2: Inventory CPU thresholds, IPAM STATIC/IPv6 Corp, and FieldOps 360 persist', async ({
    browser,
  }) => {
    const suffix = String(Date.now()).slice(-6);
    const { context, page } = await openAuthenticatedAdminPage(browser, INVENTORY_ROUTE);
    try {
      // 2A. Inventario + Umbrales CPU persistidos en PostgreSQL
      await setTenantCpuThresholdsViaUi(page, '72', '88', '2');
      await page.reload();
      await page.locator('[data-testid="btn-tenant-cpu-thresholds"]').click();
      await expect(page.locator(CPU_WARN_SELECTOR)).toHaveValue('72');
      await expect(page.locator('#inv-cpu-crit')).toHaveValue('88');
      await expect(page.locator('#inv-cpu-cycles')).toHaveValue('2');
      await page.locator('.cpu-modal-actions button[type="button"]').click();

      // 2B. IPAM: crear abonado STATIC y verificar tras reload()
      await page.goto(IPAM_ROUTE);
      const tabsNav = page.locator(IPAM_TAB_BUTTONS);
      await tabsNav.nth(1).click();
      await page.locator('.subscribers-section .section-toolbar .btn-rg--cyan').click();
      await expect(page.locator(SUB_NAME_INPUT)).toBeVisible();
      const subName = `E2E Real Static ${suffix}`;
      await page.locator(SUB_NAME_INPUT).fill(subName);
      await page.locator('#sub-type').selectOption('STATIC');
      const ipLastOctet = (Number.parseInt(suffix.slice(-2), 10) % 180) + 40;
      await page.locator('#sub-ipv4').fill(`10.250.99.${ipLastOctet}`);
      await page.locator('#sub-serial').fill(`ONU-REAL-${suffix}`);
      const subMac = `AA:BB:CC:DD:${suffix.slice(0, 2)}:${suffix.slice(2, 4)}`;
      await page.locator('#sub-mac').fill(subMac);
      await page.locator('form button[type="submit"].btn-rg--cyan').click();
      await expect(page.locator(SUB_NAME_INPUT)).toBeHidden({ timeout: 15_000 });

      await page.reload();
      await page.locator(IPAM_TAB_BUTTONS).nth(1).click();
      await expect(page.locator('.subscribers-section')).toContainText(subName);

      // 2C. IPAM IPv6 Corporativo: crear supernet /44 si es necesario y asignar /48
      await page.locator(IPAM_TAB_BUTTONS).nth(0).click();
      const cidrV6 = `2001:db8:e${suffix.slice(0, 2)}0::/44`;
      await page.locator('.toolbar-actions button').nth(1).click();
      await expect(page.locator(PFX_CIDR_INPUT)).toBeVisible();
      await page.locator(PFX_CIDR_INPUT).fill(cidrV6);
      await page.locator('#pfx-family').selectOption('IPv6');
      await page.locator('#pfx-role').selectOption('CUSTOMER_CORPORATE');
      await page.locator('#pfx-desc').fill(`Supernet E2E ${suffix}`);
      await page.locator('.modal-body button[type="submit"].btn-rg--cyan').click();
      await expect(page.locator(PFX_CIDR_INPUT)).toBeHidden({ timeout: 15_000 });

      await page.locator('.toolbar-actions button.btn-rg--purple').click();
      await expect(page.locator(CORP_CLIENT_INPUT)).toBeVisible();
      const corpClient = `Corp-V6-${suffix}`;
      await page.locator(CORP_CLIENT_INPUT).fill(corpClient);
      await page.locator('#corp-contract').fill(`J-${suffix}-0`);
      const supernetSelect = page.locator('#corp-supernet');
      const supernetOpt = supernetSelect.locator('option', { hasText: cidrV6 }).first();
      await expect(supernetOpt).toBeAttached({ timeout: 10_000 });
      const supernetVal = await supernetOpt.getAttribute('value');
      expect(supernetVal).toBeTruthy();
      await supernetSelect.selectOption(supernetVal as string);
      await expect(page.locator('.preview-cidr')).toContainText('/');
      await page.locator('.rg-modal--corp button[type="submit"]').click();
      await expect(page.locator(CORP_CLIENT_INPUT)).toBeHidden({ timeout: 15_000 });

      await page.reload();
      await expect(page.locator('.ipam-prefix-table-container')).toContainText(corpClient);

      // 2D. Diagnóstico 360° en FieldOps
      await page.goto(FIELD_OPS_ROUTE);
      await page.locator('#tab-btn-diagnostics').click();
      const diagSelect = page.locator('#diag-target-select');
      await expect(diagSelect).toBeVisible();
      await expect
        .poll(async () => diagSelect.locator('option').count(), { timeout: 15_000 })
        .toBeGreaterThan(1);
      const firstOptVal = await diagSelect.locator('option').nth(1).getAttribute('value');
      if (firstOptVal) {
        await diagSelect.selectOption(firstOptVal);
      }
      await page.locator('#btn-run-diagnostics-360').click();
      await expect(page.locator('.ping-results-card')).toBeVisible({ timeout: 25_000 });
    } finally {
      await context.close();
    }
  });

  test('Flow 3: Maker-Checker (SUPPORT_L2 -> 202 -> SUPERVISOR approves with TOTP)', async ({
    browser,
    request,
  }) => {
    const marker = `E2E-MC-F3-${String(Date.now()).slice(-6)}`;
    const l2Context = await browser.newContext({ baseURL: UI_BASE, ignoreHTTPSErrors: true });
    const supContext = await browser.newContext({ baseURL: UI_BASE, ignoreHTTPSErrors: true });
    const l2Page = await l2Context.newPage();
    const supPage = await supContext.newPage();

    try {
      await loginReal2FA(l2Page, SUPPORT_L2_USER);
      const router = await fetchFirstRouter(l2Page);

      await l2Page.goto(`/routers/${router.id}/webfig/firewall`);
      await l2Page.locator('.btn-primary-action').click();
      await expect(l2Page.locator('#rule-comment')).toBeVisible();
      await l2Page.locator('#rule-chain').selectOption('forward');
      await l2Page.locator('#rule-action').selectOption('accept');
      await l2Page.locator('#rule-protocol').selectOption('tcp');
      await l2Page.locator('#rule-dst-port').fill('8443');
      await l2Page.locator('#rule-comment').fill(marker);

      const postPromise = l2Page.waitForResponse(
        (res) => res.url().includes('/webfig/firewall') && res.request().method() === 'POST',
      );
      await l2Page.locator('.modal-footer .btn-submit').click();
      const postRes = await postPromise;
      expect(postRes.status()).toBe(202);
      await expect(l2Page.locator('.rg-maker-checker-banner')).toBeVisible({ timeout: 15_000 });

      await loginReal2FA(supPage, SUPERVISOR_USER);
      await supPage.goto(APPROVALS_ROUTE);
      const targetCard = supPage.locator('.inbox-card', { hasText: marker }).first();
      await expect(targetCard).toBeVisible({ timeout: 15_000 });
      await targetCard.click();
      await supPage.locator('#review-comment').fill('Aprobado en prueba real E2E');
      const supTotp = await generateStableTotp(TOTP_SECRET, SUPERVISOR_USER);
      await supPage.locator('#approval-totp').fill(supTotp);

      const approvePromise = supPage.waitForResponse(
        (res) => res.url().includes('/approvals/') && res.request().method() === 'POST',
      );
      await supPage.locator('.btn-approve').click();
      const approveRes = await approvePromise;
      const approveRaw = await approveRes.text().catch(() => '');
      const approveJson = safeParseJson(approveRaw);
      expect(
        approveRes.status(),
        `POST /approvals/approve failed (${approveRes.status()}): ${approveRaw}`,
      ).toBe(200);
      expect(
        String(approveJson?.status || ''),
        `Deferred Maker-Checker execution failed: ${approveRaw}`,
      ).not.toBe('APPROVED_EXECUTION_FAILED');
      await expect(supPage.locator('.banner--success')).toBeVisible({ timeout: 15_000 });

      const rules = await fetchMockJson(request, 'ip/firewall/filter');
      const applied = rules.find((r) => String(r.comment || '').includes(marker));
      expect(applied).toBeTruthy();
    } finally {
      await l2Context.close();
      await supContext.close();
    }
  });

  test('Flow 4: Safe Mode arms scheduler and auto-reverts unconfirmed interface change', async ({
    browser,
    request,
  }) => {
    test.setTimeout(130_000);
    const { context, page } = await openAuthenticatedAdminPage(browser, INVENTORY_ROUTE);
    try {
      const router = await fetchFirstRouter(page);

      await page.goto(`/routers/${router.id}/webfig/interfaces`);
      const editBtn = page.locator('.row-actions-group .btn-table-action').first();
      await expect(editBtn).toBeVisible({ timeout: 15_000 });
      await editBtn.click();

      await expect(page.locator(IFACE_COMMENT_INPUT)).toBeVisible();
      const originalMtu = await page.locator(IFACE_MTU_INPUT).inputValue();
      const testMtu = originalMtu === '1480' ? '1492' : '1480';
      const tempComment = `E2E-SM-TEMP-${String(Date.now()).slice(-6)}`;
      await page.locator(IFACE_MTU_INPUT).fill(testMtu);
      await page.locator(IFACE_COMMENT_INPUT).fill(tempComment);

      const patchPromise = page.waitForResponse(
        (res) =>
          res.url().includes(`/api/v1/routers/${router.id}/webfig/interfaces`) &&
          res.request().method() === 'PATCH',
        { timeout: 20_000 },
      );
      await page.locator('form.modal-form button[type="submit"]').click();
      const patchRes = await patchPromise;
      const patchRaw = await patchRes.text().catch(() => '');
      const patchJson = safeParseJson(patchRaw);
      expect(
        patchRes.status(),
        `PATCH /webfig/interfaces failed with HTTP ${patchRes.status()}: ${patchRaw}`,
      ).toBe(200);
      expect(
        patchJson?._safemode,
        `Missing _safemode metadata in PATCH response: ${patchRaw}`,
      ).toBeTruthy();

      const activeBanner = page.locator(
        '.rg-safemode-banner:not(.rg-safemode-reverted-notice):not([role="alert"])',
      );
      await expect(activeBanner).toBeVisible({ timeout: 15_000 });

      const beforeExpiryIfaces = await fetchMockJson(request, 'interface');
      const hasTempIface = beforeExpiryIfaces.some(
        (row) => row.comment === tempComment && String(row.mtu) === testMtu,
      );
      expect(hasTempIface).toBe(true);

      const schedulers = await fetchMockJson(request, 'system/scheduler');
      const hasSafeModeScheduler = schedulers.some((s) =>
        String(s.name || '').includes('rosgrid-safemode-'),
      );
      expect(hasSafeModeScheduler).toBe(true);

      await expect(page.locator('.rg-safemode-reverted-notice')).toBeVisible({ timeout: 75_000 });

      await page.reload();
      const afterExpiryIfaces = await fetchMockJson(request, 'interface');
      const revertedIface = afterExpiryIfaces.find((row) => row.name === 'ether1-wan');
      expect(revertedIface).toBeTruthy();
      expect(String(revertedIface?.mtu || '')).toBe(originalMtu);
      expect(String(revertedIface?.mtu || '')).not.toBe(testMtu);
    } finally {
      await context.close();
    }
  });

  test('Flow 5: Step-Up Vault rejects wrong TOTP (401) keeping session and purges in 30s', async ({
    browser,
  }) => {
    test.setTimeout(90_000);
    const { context, page } = await openAuthenticatedAdminPage(browser, INVENTORY_ROUTE);
    try {
      const vaultBtn = page.locator('.btn-row-action--vault').first();
      await expect(vaultBtn).toBeVisible({ timeout: 15_000 });
      await vaultBtn.click();

      await expect(page.locator('#consult-reason')).toBeVisible();
      await page.locator('#consult-reason').fill('Auditoria Step-Up Vault E2E');

      const validNow = await generateStableTotp();
      const wrongTotp = validNow === '000000' ? '111111' : '000000';
      await page.locator('#vault-totp').fill(wrongTotp);

      const failResponse = page.waitForResponse(
        (res) => res.url().includes('/vault/reveal') && res.request().method() === 'POST',
      );
      await page.locator('.btn-reveal').click();
      const res401 = await failResponse;
      expect(res401.status()).toBe(401);

      await expect(page).toHaveURL(/\/inventory/);
      await expect(page.locator('.rg-vault-modal .banner--error')).toBeVisible();

      const validCode = await generateStableTotp(TOTP_SECRET, ADMIN_USER);
      await page.locator('#vault-totp').fill(validCode);
      await page.locator('.btn-reveal').click();

      await expect(page.locator('.revealed-box')).toBeVisible({ timeout: 15_000 });
      await expect(page.locator('.secret-text').first()).toContainText(ROUTER_API_PASS);
      await expect(page.locator('.timer-seconds')).toContainText('s');

      await expect(page.locator('.revealed-box')).toBeHidden({ timeout: 40_000 });
      await expect(page.locator('.stepup-box')).toBeVisible();
    } finally {
      await context.close();
    }
  });

  test('Flow 6: Real Leaflet panes/markers/popup and non-empty 2D Canvas pixels', async ({
    browser,
  }) => {
    const { context, page } = await openAuthenticatedAdminPage(browser, INVENTORY_ROUTE);
    try {
      const router = await fetchFirstRouter(page);

      // 6A. Leaflet real en Inventario (Modo Mapa)
      await page.goto(INVENTORY_ROUTE);
      await page.locator('.view-mode-toggle button').last().click();
      await expect(page.locator('.leaflet-container').first()).toBeVisible({ timeout: 20_000 });
      await expect(page.locator('.leaflet-pane').first()).toBeAttached({ timeout: 20_000 });
      await expect(page.locator('.leaflet-zoom-anim')).toHaveCount(0, { timeout: 15_000 });
      const marker = page.locator('.leaflet-marker-pane .leaflet-marker-icon').first();
      await expect(marker).toBeVisible({ timeout: 15_000 });
      await marker.click();
      await expect(page.locator('.leaflet-popup')).toBeVisible({ timeout: 15_000 });

      // 6B. Canvas telemetría en Live Dashboard
      await page.goto(`/routers/${router.id}/webfig/live`);
      await assertCanvasHasNonEmptyPixels(page, 'canvas.telemetry-canvas');

      // 6C. Canvas topología física Layer 2
      await page.goto('/topology/l2');
      await assertCanvasHasNonEmptyPixels(page, '.l2-topology-view canvas, canvas');

      // 6D. Canvas táctil de firma en FieldOps
      await page.goto(FIELD_OPS_ROUTE);
      await page.locator('#tab-btn-diagnostics').click();
      const sigCanvas = page.locator('#signature-canvas');
      await expect(sigCanvas).toBeVisible();
      await sigCanvas.scrollIntoViewIfNeeded();
      const box = await sigCanvas.boundingBox();
      expect(box).toBeTruthy();
      if (box) {
        await page.mouse.move(box.x + 25, box.y + 40);
        await page.mouse.down();
        await page.mouse.move(box.x + 160, box.y + 90, { steps: 10 });
        await page.mouse.up();
      }
      await assertCanvasHasNonEmptyPixels(page, '#signature-canvas', 0);
    } finally {
      await context.close();
    }
  });

  test('Flow 7: CPU spike triggers worker -> KeyDB PubSub -> WS + HMAC Webhook + SMTP', async ({
    browser,
    request,
  }) => {
    test.setTimeout(120_000);
    const { context, page } = await openAuthenticatedAdminPage(browser, INVENTORY_ROUTE);
    try {
      await setTenantCpuThresholdsViaUi(page, '70', '85', '1');

      const delRes = await request.delete(`${SINK_BASE}/__sink/events`);
      expect(delRes.status()).toBe(200);
      const cfgRes = await request.post(`${SINK_BASE}/__sink/config`, {
        data: { webhook_secret: WEBHOOK_SECRET, strict_signature: true },
      });
      expect(cfgRes.status()).toBe(200);

      await page.goto(WALLBOARD_ROUTE);
      await expect(page.locator('#wallboard-events-hud')).toBeVisible({ timeout: 20_000 });

      const spikeRes = await request.post(`${MOCK_BASE}/__mock/cpu-spike`, {
        data: { host: PRIMARY_MOCK_HOST, cpu_load: 96, cycles: 10, duration_seconds: 95 },
        ignoreHTTPSErrors: true,
      });
      expect(spikeRes.status()).toBe(200);

      try {
        await expect
          .poll(
            async () => {
              const evRes = await request.get(`${SINK_BASE}/__sink/events`);
              if (!evRes.ok()) return false;
              const json = (await evRes.json()) as { events?: SinkEventRecord[] };
              const events = json.events || [];
              const hasSignedWebhook = events.some(
                (ev) => ev.channel === 'webhook' && ev.signature_valid === true,
              );
              const hasSmtp = events.some(
                (ev) =>
                  ev.channel === 'smtp' &&
                  Boolean(ev.subject) &&
                  String(ev.body_text || '').length > 10,
              );
              return hasSignedWebhook && hasSmtp;
            },
            { timeout: 75_000, intervals: [2000, 3000, 5000] },
          )
          .toBe(true);

        await expect(page.locator('#wallboard-events-hud .event-item').first()).toBeVisible({
          timeout: 25_000,
        });
      } finally {
        await request.post(`${MOCK_BASE}/__mock/cpu-spike`, {
          data: { host: PRIMARY_MOCK_HOST, cpu_load: 15, cycles: 0, duration_seconds: 0 },
          ignoreHTTPSErrors: true,
        });
      }
    } finally {
      await context.close();
    }
  });

  test('Flow 8: Nginx blocks /stub_status, enforces 413, dedups headers, Cache-Control', async ({
    request,
  }) => {
    const stubRes = await request.get(`${UI_BASE}/stub_status`);
    const stubBody = await stubRes.text();
    expect(stubBody).not.toContain('Active connections:');

    const oversized = Buffer.alloc(4 * 1024 * 1024 + 128 * 1024, 'a');
    const largeRes = await request.post(`${UI_BASE}/api/v1/auth/login`, {
      data: oversized,
      headers: { 'Content-Type': 'application/json' },
    });
    expect(largeRes.status()).toBe(413);

    const apiHealth = await request.get(`${UI_BASE}/api/v1/health`);
    expect(apiHealth.status()).toBe(200);
    const headerNames = apiHealth.headersArray().map((h) => h.name.toLowerCase());
    const uniqueSecurityHeaders = [
      'x-frame-options',
      'x-content-type-options',
      'strict-transport-security',
      'content-security-policy',
    ];
    for (const secHeader of uniqueSecurityHeaders) {
      const count = headerNames.filter((n) => n === secHeader).length;
      expect(count).toBeLessThanOrEqual(1);
    }

    const indexRes = await request.get(`${UI_BASE}/index.html`);
    expect(indexRes.status()).toBe(200);
    const indexCache = (indexRes.headers()['cache-control'] || '').toLowerCase();
    expect(indexCache).toMatch(/no-store|no-cache/);

    const indexHtml = await indexRes.text();
    const assetMatch = /\/assets\/[^"']+\.js/.exec(indexHtml);
    expect(assetMatch).toBeTruthy();
    if (assetMatch) {
      const assetRes = await request.get(`${UI_BASE}${assetMatch[0]}`);
      expect(assetRes.status()).toBe(200);
      const assetCache = (assetRes.headers()['cache-control'] || '').toLowerCase();
      expect(assetCache).toContain('max-age=');
    }
  });
});
