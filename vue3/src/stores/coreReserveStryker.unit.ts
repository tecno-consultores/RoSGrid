// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { setActivePinia, createPinia } from 'pinia';
import { useAuthStore } from './useAuthStore';
import { useWebFigStore } from './useWebFigStore';
import { TelemetryRingBuffer } from '@/composables/useTelemetryRingBuffer';
import { escapeHtml, isSafeUrl, sanitizeHtml } from '@/utils/security';
import { http } from '@/api/httpClient';
import type { RouterItem, TelemetryPoint, UserInfo } from '@/types';

const STORAGE_USER_KEY = 'rosgrid_user';
const STORAGE_CSRF_KEY = 'rosgrid_csrf';
const STORAGE_SID_KEY = 'rosgrid_session_id';
const EVT_KILL_SWITCH = 'rosgrid:kill-switch';
const REASON_KILLED = 'SESSION_KILLED';
const EVT_STORAGE = 'storage';
const PROP_LOCATION = 'location';
const PROP_LOCAL_STORAGE = 'localStorage';
const TENANT_A = 'tenant-a';
const TEXT_PLAIN = 'Texto plano';
const MC_DETAIL = 'Requiere doble firma';
const MC_APPR_ID = 'ap-await-1';
const JOB_VERIFY = 'job-verify-9';
const SUM_BRIDGE = 'Bridge VLAN';
const CLI_ROLLBACK = '/interface/bridge/remove 0';
const CSRF_SYNC = 'csrf-sync';
const SID_SYNC = 'sid-sync';

const baseUser: UserInfo = {
  id: 'u-res-1',
  username: 'reserve_admin',
  email: 'res@rosgrid.local',
  role: 'TENANT_ADMIN',
  tenant_id: TENANT_A,
  tenant_slug: 'alfa',
  totp_enabled: true,
};

const sampleRouter: RouterItem = {
  id: 'r-wf-res',
  tenant_id: TENANT_A,
  display_name: 'CCR-Reserve',
  ip_address: '10.90.0.1',
  api_port: 443,
  ros_version: '7.18',
  admin_state: 'PRODUCTION',
  is_reachable: true,
};

function createMemoryStorage(): Storage {
  const data = new Map<string, string>();
  return {
    get length() {
      return data.size;
    },
    clear: () => data.clear(),
    getItem: (key: string) => data.get(key) ?? null,
    key: (idx: number) => Array.from(data.keys()).at(idx) ?? null,
    removeItem: (key: string) => {
      data.delete(key);
    },
    setItem: (key: string, value: string) => {
      data.set(key, String(value));
    },
  };
}

function makePoint(idx: number): TelemetryPoint {
  return {
    timestampEpoch: 1700000000 + idx,
    timestampIso: '2026-11-29T00:00:00Z',
    cpuLoadPct: idx,
    freeMemoryPct: 80,
  };
}

type ListenerEntry = { type: string; listener: EventListenerOrEventListenerObject };

describe('Reserva Táctica Track B — RingBuffer, Security, WebFigStore y AuthStore', () => {
  const registered: ListenerEntry[] = [];
  const origAdd = window.addEventListener.bind(window);
  const origLocation = window.location;

  beforeEach(() => {
    setActivePinia(createPinia());
    globalThis.localStorage?.clear?.();
    vi.spyOn(window, 'addEventListener').mockImplementation(
      (type: string, listener: EventListenerOrEventListenerObject, opts?: unknown) => {
        if (
          type === EVT_STORAGE ||
          type === 'rosgrid:session-expired' ||
          type === 'rosgrid:csrf-refreshed' ||
          type === 'rosgrid:maker-checker-intercepted'
        ) {
          registered.push({ type, listener });
        }
        origAdd(type, listener, opts as boolean | AddEventListenerOptions | undefined);
      },
    );
  });

  afterEach(() => {
    for (const item of registered) {
      window.removeEventListener(item.type, item.listener);
    }
    registered.length = 0;
    Object.defineProperty(window, PROP_LOCATION, {
      value: origLocation,
      writable: true,
      configurable: true,
    });
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('TelemetryRingBuffer cubre vacío, fronteras getRecent y pushBatch', () => {
    const emptyBuf = new TelemetryRingBuffer<TelemetryPoint>(4);
    expect(emptyBuf.toArray()).toEqual([]);
    expect(emptyBuf.getRecent(0)).toEqual([]);
    expect(emptyBuf.getRecent(-1)).toEqual([]);

    // Exactamente capacity=4 en pushBatch no descarta el primero
    const exactFour = [makePoint(1), makePoint(2), makePoint(3), makePoint(4)];
    emptyBuf.pushBatch(exactFour);
    expect(emptyBuf.length()).toBe(4);
    expect(emptyBuf.toArray()).toEqual(exactFour);

    // Push extra deja head=1: getRecent(1) -> start=0, getRecent(2) -> start=-1 (+4=3)
    emptyBuf.push(makePoint(5));
    expect(emptyBuf.getRecent(1)).toEqual([makePoint(5)]);
    expect(emptyBuf.getRecent(2)).toEqual([makePoint(4), makePoint(5)]);

    // pushBatch null o [] es no-op
    emptyBuf.pushBatch([]);
    emptyBuf.pushBatch(null as unknown as TelemetryPoint[]);
    expect(emptyBuf.length()).toBe(4);

    // clear limpia estado y toArray queda vacío
    emptyBuf.clear();
    expect(emptyBuf.length()).toBe(0);
    expect(emptyBuf.toArray()).toEqual([]);
  });

  it('security.ts cubre URLs peligrosas, escapeHtml y sanitizeHtml', () => {
    expect(isSafeUrl('')).toBe(false);
    expect(isSafeUrl('   ')).toBe(false);
    expect(isSafeUrl('javascript:alert(1)')).toBe(false);
    expect(isSafeUrl('data:text/html,<script>1</script>')).toBe(false);
    expect(isSafeUrl('vbscript:msgbox(1)')).toBe(false);
    expect(isSafeUrl('file:///etc/passwd')).toBe(false);
    expect(isSafeUrl('//evil.example.com/path')).toBe(false);

    expect(escapeHtml(null)).toBe('');
    expect(escapeHtml(undefined)).toBe('');

    const dirty =
      '<script>evil()</script><style>body{}</style><embed src="x"><meta><base>' +
      '<a href="https://docs.rosgrid.test/ok" onclick="steal()">Link</a>' +
      '<a href="   ">EmptyHref</a>' +
      '<button type="submit" onmouseover="x()">Send</button>' +
      '<button type="hacked">BadBtn</button>' +
      '<span style="background-color: #10B981">Hex</span>' +
      '<span style="background-color: rgb(10, 20, 30)">Rgb</span>' +
      '<span style="color: red">UnsafeStyle</span>' +
      TEXT_PLAIN;

    const clean = sanitizeHtml(dirty);
    expect(clean).not.toContain('<script');
    expect(clean).not.toContain('<style');
    expect(clean).not.toContain('<embed');
    expect(clean).not.toContain('<meta');
    expect(clean).not.toContain('<base');
    expect(clean).not.toContain('onclick');
    expect(clean).not.toContain('onmouseover');
    expect(clean).toContain('href="https://docs.rosgrid.test/ok"');
    expect(clean).toContain('rel="noopener noreferrer"');
    expect(clean).toContain('<a>EmptyHref</a>');
    expect(clean).toContain('<button type="submit">Send</button>');
    expect(clean).toContain('<button>BadBtn</button>');
    expect(clean).toContain('style="background-color: #10B981"');
    expect(clean).toContain('style="background-color: rgb(10, 20, 30)"');
    expect(clean).toContain('<span>UnsafeStyle</span>');
    expect(clean).toContain(TEXT_PLAIN);
  });

  it('useWebFigStore cubre AWAITING_APPROVAL, verifySafeModeOnRouter y rollback', async () => {
    vi.useFakeTimers();
    const store = useWebFigStore();
    store.setCurrentRouter(sampleRouter);

    // handleMutationResponse con status AWAITING_APPROVAL
    const intercepted = store.handleMutationResponse({
      status: 200,
      data: {
        status: 'AWAITING_APPROVAL',
        detail: MC_DETAIL,
        approval_request_id: MC_APPR_ID,
      },
    });
    expect(intercepted).toBe(true);
    expect(store.isMakerCheckerPending).toBe(true);
    expect(store.makerCheckerMessage).toBe(MC_DETAIL);
    expect(store.makerCheckerApprovalId).toBe(MC_APPR_ID);

    // verifySafeModeOnRouter con verified=undefined -> true y metadatos completos
    const postSpy = vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      headers: new Headers(),
      data: {
        latency_ms: 42,
        job_name: JOB_VERIFY,
        summary: SUM_BRIDGE,
        rollback_cli: CLI_ROLLBACK,
      },
    });
    await store.verifySafeModeOnRouter();
    expect(store.safeModeLiveVerified).toBe(true);
    expect(store.safeModeVerifyLatencyMs).toBe(42);
    expect(store.safeModeJobName).toBe(JOB_VERIFY);
    expect(store.safeModeSummary).toBe(SUM_BRIDGE);
    expect(store.safeModeRollbackCli).toBe(CLI_ROLLBACK);

    // verifySafeModeOnRouter con rechazo no-Error {} usa fallback
    postSpy.mockRejectedValueOnce({});
    await store.verifySafeModeOnRouter();
    expect(store.safeModeLiveVerified).toBe(false);
    expect(store.safeModeError).toBe('No se pudo verificar el estado de Safe Mode en el router.');
    expect(store.isSafeModeBusy).toBe(false);

    // rollbackSafeModeChanges cancela timer activo
    postSpy.mockResolvedValue({ status: 200, headers: new Headers(), data: {} });
    store.startSafeModeCountdown(2);
    await store.rollbackSafeModeChanges(false);
    expect(store.isSafeModeActive).toBe(false);
    const callsAfterRollback = postSpy.mock.calls.length;
    await vi.advanceTimersByTimeAsync(5000);
    expect(postSpy.mock.calls.length).toBe(callsAfterRollback);
  });

  it('useAuthStore cubre storage, updateTenantFeatures, fallbacks y kill-switch', async () => {
    const origStorageDesc = Object.getOwnPropertyDescriptor(window, PROP_LOCAL_STORAGE);
    const memStorage = createMemoryStorage();
    Object.defineProperty(window, PROP_LOCAL_STORAGE, {
      value: memStorage,
      writable: true,
      configurable: true,
    });
    try {
      const auth = useAuthStore();
      auth.setAuth(baseUser, 'csrf-init', 'sid-init');

      // Evento storage para csrf y session_id
      window.dispatchEvent(
        new StorageEvent(EVT_STORAGE, { key: STORAGE_CSRF_KEY, newValue: CSRF_SYNC }),
      );
      window.dispatchEvent(
        new StorageEvent(EVT_STORAGE, { key: STORAGE_SID_KEY, newValue: SID_SYNC }),
      );
      expect(auth.csrfToken).toBe(CSRF_SYNC);
      expect(auth.sessionId).toBe(SID_SYNC);

      // Cambio de tenant en storage actualiza usuario y resetea stores
      const webFig = useWebFigStore();
      webFig.setCurrentRouter(sampleRouter);
      const tenantBUser: UserInfo = { ...baseUser, tenant_id: 'tenant-b', tenant_slug: 'beta' };
      memStorage.setItem(STORAGE_USER_KEY, JSON.stringify(tenantBUser));
      window.dispatchEvent(new StorageEvent(EVT_STORAGE, { key: STORAGE_USER_KEY }));
      expect(auth.tenantSlug).toBe('beta');
      expect(webFig.currentRouter).toBeNull();

      // Eliminación de rosgrid_user en storage limpia csrfToken y sessionId
      memStorage.removeItem(STORAGE_USER_KEY);
      window.dispatchEvent(new StorageEvent(EVT_STORAGE, { key: STORAGE_USER_KEY }));
      expect(auth.isAuthenticated).toBe(false);
      expect(auth.csrfToken).toBeNull();
      expect(auth.sessionId).toBeNull();

      // updateTenantFeatures actualiza tenantFeatures, user.features y user.tenant_feature_flags
      auth.setAuth(baseUser, 'csrf-2', 'sid-2');
      auth.updateTenantFeatures({ bgp_looking_glass_enabled: true });
      expect(auth.isFeatureEnabled('bgp_looking_glass_enabled')).toBe(true);
      expect(auth.user?.features?.bgp_looking_glass_enabled).toBe(true);

      // Fallback a user.tenant_feature_flags y user.features sin clave en tenantFeatures
      auth.tenantFeatures = {};
      auth.user = { ...baseUser, tenant_feature_flags: { custom_flag_a: true } as never };
      expect(auth.isFeatureEnabled('custom_flag_a')).toBe(true);
      auth.user = { ...baseUser, features: { sla_tracker_enabled: true } };
      expect(auth.isFeatureEnabled('sla_tracker_enabled')).toBe(true);
      expect(auth.isFeatureEnabled('unknown_flag')).toBe(false);

      // switchTenant sin user en respuesta retorna false
      vi.spyOn(http, 'post').mockResolvedValueOnce({
        status: 200,
        headers: new Headers(),
        data: {},
      });
      expect(await auth.switchTenant('t-empty')).toBe(false);

      // forceKillSwitchLogout y handleSessionRevoked con pathname distinto a /login
      const loc = { pathname: '/inventory', href: 'http://localhost/inventory' };
      Object.defineProperty(window, PROP_LOCATION, {
        value: loc,
        writable: true,
        configurable: true,
      });
      const killEvents: CustomEvent[] = [];
      const onKill = (ev: Event) => killEvents.push(ev as CustomEvent);
      origAdd(EVT_KILL_SWITCH, onKill);

      auth.handleSessionRevoked();
      expect(killEvents.at(0)?.detail).toEqual({ reason: REASON_KILLED });
      expect(loc.href).toBe('/login?reason=SESSION_KILLED');
      window.removeEventListener(EVT_KILL_SWITCH, onKill);
    } finally {
      if (origStorageDesc) {
        Object.defineProperty(window, PROP_LOCAL_STORAGE, origStorageDesc);
      } else {
        Reflect.deleteProperty(window, PROP_LOCAL_STORAGE);
      }
    }
  });
});
