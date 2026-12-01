// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import {
  ApiError,
  clearPersistedSessionStorage,
  extractApiErrorMessage,
  fetchWithInterceptors,
  getBaseUrl,
  http,
  resolveUrl,
  resolveWsUrl,
} from './httpClient';

const MIME_JSON = 'application/json';
const URL_PROTECTED = '/api/v1/protected';
const URL_REFRESH = '/api/v1/auth/refresh';
const URL_ROUTERS = '/api/v1/inventory/routers';
const STR_FALLBACK = 'FALLBACK_ERR';
const STR_UNAUTHORIZED = 'Unauthorized';
const STR_CSRF_HEADER = 'X-CSRF-Token';
const STR_IDEM_HEADER = 'Idempotency-Key';
const STR_PASSIVE_HEADER = 'X-RoSGrid-Passive-Poll';
const EVT_HEALTH = 'rosgrid:api-health-event';
const EVT_MUT_FAIL = 'rosgrid:mutation-failed';
const EVT_MC = 'rosgrid:maker-checker-intercepted';
const EVT_CSRF = 'rosgrid:csrf-refreshed';
const EVT_EXPIRED = 'rosgrid:session-expired';
const ERR_INVALID_URL = 'URL absoluta inválida en httpClient';
const WS_PATH_WITH_SLASH = '/ws/v1/tenant/events';
const WS_PATH_NO_SLASH = 'ws/v1/tenant/events';
const PROP_LOCATION = 'location';
const PROP_LOCAL_STORAGE = 'localStorage';
const HDR_CONTENT_TYPE = 'content-type';
const ORIGIN_LOCAL = 'http://localhost';
const PATH_INVENTORY = '/inventory';
const URL_LOGIN = 'http://localhost/login';
const URL_PING = 'https://api.rosgrid.test/v1/ping';
const WS_NOC_LOCAL = 'ws://noc.local:5173/ws/v1/tenant/events';
const WSS_NOC_PROD = 'wss://noc.prod.io/ws/v1/tenant/events';
const CSRF_GLOBAL_LS = 'csrf-from-global-ls';
const CSRF_MEM_ONLY = 'csrf-mem-only';
const CSRF_ROTATED = 'fresh-rotated-token';
const CSRF_STALE_HDR = 'stale-header-csrf';
const MIME_OCTET = 'application/octet-stream';
const STATUS_AWAITING = 'AWAITING_APPROVAL';
const APPR_ID = 'ap-200';
const URL_EXPORT_RSC = '/api/v1/export.rsc';
const ERR_BAD_REQ = 'Bad Request';
const ERR_DET_OBJ = 'Detalle objeto';
const ERR_UNPROC = 'Unprocessable';
const ERR_PLAIN = 'Error plano';
const ERR_RESP = 'Resp err';
const ERR_DIRECT = 'Fallo directo';
const ERR_PUT = 'err put';

function makeJsonResponse(
  data: unknown,
  status = 200,
  statusText = 'OK',
  extraHeaders: Record<string, string> = {},
) {
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText,
    headers: new Headers({ [HDR_CONTENT_TYPE]: MIME_JSON, ...extraHeaders }),
    json: () => Promise.resolve(data),
    text: () => Promise.resolve(JSON.stringify(data)),
    blob: () => Promise.resolve(new Blob([JSON.stringify(data)])),
  };
}

function setApiBaseUrl(value: string | undefined): () => void {
  const envRef = import.meta.env as Record<string, string | undefined>;
  const prev = envRef.VITE_API_BASE_URL;
  if (value === undefined) {
    delete envRef.VITE_API_BASE_URL;
  } else {
    envRef.VITE_API_BASE_URL = value;
  }
  return () => {
    if (prev === undefined) {
      delete envRef.VITE_API_BASE_URL;
    } else {
      envRef.VITE_API_BASE_URL = prev;
    }
  };
}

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

describe('httpClient.ts — Cobertura Quirúrgica Stryker (Track B)', () => {
  const originalFetch = globalThis.fetch;
  const originalLocation = window.location;

  beforeEach(() => {
    vi.restoreAllMocks();
    document.cookie = 'rg_csrf=; Max-Age=0; Path=/';
    clearPersistedSessionStorage();
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
    Object.defineProperty(window, PROP_LOCATION, {
      value: originalLocation,
      writable: true,
      configurable: true,
    });
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('resolveWsUrl cubre path con/sin /, VITE_API_BASE_URL y location', () => {
    const restoreBase = setApiBaseUrl(undefined);
    try {
      expect(getBaseUrl()).toBe('');

      Object.defineProperty(window, PROP_LOCATION, {
        value: { protocol: 'http:', host: 'noc.local:5173', origin: 'http://noc.local:5173' },
        writable: true,
        configurable: true,
      });
      expect(resolveWsUrl(WS_PATH_WITH_SLASH)).toBe(WS_NOC_LOCAL);
      expect(resolveWsUrl(WS_PATH_NO_SLASH)).toBe(WS_NOC_LOCAL);

      Object.defineProperty(window, PROP_LOCATION, {
        value: { protocol: 'https:', host: 'noc.prod.io', origin: 'https://noc.prod.io' },
        writable: true,
        configurable: true,
      });
      expect(resolveWsUrl(WS_PATH_WITH_SLASH)).toBe(WSS_NOC_PROD);

      setApiBaseUrl('http://api.internal:8000///');
      expect(getBaseUrl()).toBe('http://api.internal:8000');
      expect(resolveWsUrl(WS_PATH_NO_SLASH)).toBe('ws://api.internal:8000/ws/v1/tenant/events');

      setApiBaseUrl('https://API.SECURE.IO/');
      expect(resolveWsUrl(WS_PATH_WITH_SLASH)).toBe('wss://API.SECURE.IO/ws/v1/tenant/events');

      // Esquema en mayúsculas o base relativa no http/https cae a window.location
      setApiBaseUrl('HTTPS://API.SECURE.IO/');
      expect(resolveWsUrl(WS_PATH_WITH_SLASH)).toBe(WSS_NOC_PROD);

      setApiBaseUrl('/proxy');
      expect(resolveWsUrl(WS_PATH_WITH_SLASH)).toBe(WSS_NOC_PROD);
    } finally {
      restoreBase();
    }
  });

  it('resolveUrl valida URLs malformadas, orígenes permitidos y externos', () => {
    const restoreBase = setApiBaseUrl('https://api.rosgrid.test///');
    try {
      expect(resolveUrl(URL_PING)).toBe(URL_PING);
      expect(resolveUrl('v1/ping')).toBe(URL_PING);
      expect(() => resolveUrl('https://evil.rosgrid.test/v1/ping')).toThrow(
        'Origen externo no autorizado en httpClient: https://evil.rosgrid.test',
      );
      expect(() => resolveUrl('http://[::malformed')).toThrow(ERR_INVALID_URL);
      expect(() => resolveUrl('https://invalid host/path')).toThrow(ERR_INVALID_URL);
    } finally {
      restoreBase();
    }
  });

  it('extractApiErrorMessage y ApiError cubren detail, error, data y fallbacks', () => {
    expect(
      extractApiErrorMessage(
        new ApiError(400, ERR_BAD_REQ, { detail: { message: ERR_DET_OBJ } }),
        STR_FALLBACK,
      ),
    ).toBe(ERR_DET_OBJ);
    expect(
      extractApiErrorMessage(
        new ApiError(400, ERR_BAD_REQ, { detail: { message: '   ' } }),
        STR_FALLBACK,
      ),
    ).toBe('HTTP 400: Bad Request');
    expect(
      extractApiErrorMessage(
        new ApiError(422, ERR_UNPROC, { detail: [{ msg: 'Uno' }, { field: 'dos' }] }),
        STR_FALLBACK,
      ),
    ).toBe('Uno, {"field":"dos"}');
    expect(extractApiErrorMessage({ error: ERR_PLAIN }, STR_FALLBACK)).toBe(ERR_PLAIN);
    expect(extractApiErrorMessage({ response: { data: { error: ERR_RESP } } }, STR_FALLBACK)).toBe(
      ERR_RESP,
    );
    expect(extractApiErrorMessage({ response: null }, STR_FALLBACK)).toBe(STR_FALLBACK);
    expect(extractApiErrorMessage(new Error(ERR_DIRECT), STR_FALLBACK)).toBe(ERR_DIRECT);
    expect(extractApiErrorMessage(new Error(''), STR_FALLBACK)).toBe(STR_FALLBACK);

    const apiWithEmptyMsg = new ApiError(500, 'ISE', { detail: 'Real' }, '');
    expect(apiWithEmptyMsg.message).toBe('Real');
    const apiWhitespace = new ApiError(500, 'ISE', { detail: '   ' }, '   ');
    expect(extractApiErrorMessage(apiWhitespace, STR_FALLBACK)).toBe(STR_FALLBACK);
  });

  it('usa fallback a globalStorage sin window.localStorage y memoria CSRF', async () => {
    const globalMem = createMemoryStorage();
    vi.stubGlobal(PROP_LOCAL_STORAGE, globalMem);
    vi.stubGlobal('window', {
      dispatchEvent: window.dispatchEvent.bind(window),
      location: { origin: ORIGIN_LOCAL, pathname: PATH_INVENTORY },
    });

    const refreshMock = vi.fn().mockImplementation((url: string) => {
      if (url === URL_REFRESH) {
        return Promise.resolve(makeJsonResponse({ csrf_token: CSRF_GLOBAL_LS }, 200));
      }
      return Promise.resolve(makeJsonResponse({ detail: 'exp' }, 401, STR_UNAUTHORIZED));
    });
    let callIdx = 0;
    globalThis.fetch = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
      if (url === URL_REFRESH) return refreshMock(url);
      callIdx += 1;
      if (callIdx === 1) return refreshMock(url);
      return Promise.resolve(makeJsonResponse({ ok: true, init }, 200));
    });

    await http.post(URL_ROUTERS, { name: 'R1' });
    expect(globalMem.getItem('rosgrid_csrf')).toBe(CSRF_GLOBAL_LS);

    // Sin window.localStorage ni globalStorage -> fallbackMemoryCsrfToken
    vi.stubGlobal(PROP_LOCAL_STORAGE, undefined);
    callIdx = 0;
    const seenCsrf: Array<string | null> = [];
    globalThis.fetch = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
      if (url === URL_REFRESH) {
        return Promise.resolve(makeJsonResponse({ csrf_token: CSRF_MEM_ONLY }, 200));
      }
      const h = init?.headers as Headers;
      seenCsrf.push(h.get(STR_CSRF_HEADER));
      callIdx += 1;
      if (callIdx === 1) {
        return Promise.resolve(makeJsonResponse({ detail: 'exp' }, 401, STR_UNAUTHORIZED));
      }
      return Promise.resolve(makeJsonResponse({ ok: true }, 200));
    });

    await http.post(URL_ROUTERS, { name: 'R2' });
    expect(seenCsrf.at(1)).toBe(CSRF_MEM_ONLY);

    await http.patch(URL_ROUTERS, { name: 'R3' });
    expect(seenCsrf.at(2)).toBe(CSRF_MEM_ONLY);

    clearPersistedSessionStorage();
    await http.delete(URL_ROUTERS);
    expect(seenCsrf.at(3)).toBeNull();
  });

  it('triggerSessionExpiredRedirect redirige fuera de /login y evita bucle en /login', async () => {
    const expiredEvents: Event[] = [];
    const onExpired = (ev: Event) => expiredEvents.push(ev);
    window.addEventListener(EVT_EXPIRED, onExpired);

    const locOutside = {
      pathname: PATH_INVENTORY,
      href: 'http://localhost/inventory',
      origin: ORIGIN_LOCAL,
    };
    Object.defineProperty(window, PROP_LOCATION, {
      value: locOutside,
      writable: true,
      configurable: true,
    });

    globalThis.fetch = vi.fn().mockImplementation(() => {
      return Promise.resolve(makeJsonResponse({ detail: 'expired' }, 401, STR_UNAUTHORIZED));
    });

    await expect(http.get(URL_PROTECTED)).rejects.toMatchObject({
      status: 401,
      message: 'Sesión expirada o revocada',
    });
    expect(locOutside.href).toBe('/login?reason=session_expired');
    expect(expiredEvents).toHaveLength(1);

    const locLogin = { pathname: '/login', href: URL_LOGIN, origin: ORIGIN_LOCAL };
    Object.defineProperty(window, PROP_LOCATION, {
      value: locLogin,
      writable: true,
      configurable: true,
    });

    await expect(http.get(URL_PROTECTED)).rejects.toMatchObject({ status: 401 });
    expect(locLogin.href).toBe(URL_LOGIN);
    expect(expiredEvents).toHaveLength(2);
    window.removeEventListener(EVT_EXPIRED, onExpired);
  });

  it('omite refresh en endpoints de auth y limpia X-CSRF-Token al reintentar', async () => {
    const authEndpoints = [
      '/api/v1/auth/login',
      '/api/v1/auth/2fa/verify',
      '/api/v1/auth/2fa/confirm-enrollment',
      '/api/v1/auth/bootstrap',
      '/api/v1/auth/register',
      URL_REFRESH,
      '/api/v1/system/diagnostics/ui-error',
    ];

    for (const endpoint of authEndpoints) {
      const fetchSpy = vi
        .fn()
        .mockResolvedValue(makeJsonResponse({ detail: 'bad auth' }, 401, STR_UNAUTHORIZED));
      globalThis.fetch = fetchSpy;
      await expect(http.post(endpoint, {})).rejects.toMatchObject({ status: 401 });
      expect(fetchSpy).toHaveBeenCalledTimes(1);
    }

    // Con headers personalizados incluyendo X-CSRF-Token obsoleto, el reintento usa token rotado
    let attempt = 0;
    const retryCsrf: Array<string | null> = [];
    globalThis.fetch = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
      if (url === URL_REFRESH) {
        return Promise.resolve(makeJsonResponse({ csrf_token: CSRF_ROTATED }, 200));
      }
      retryCsrf.push((init?.headers as Headers).get(STR_CSRF_HEADER));
      attempt += 1;
      if (attempt === 1) {
        return Promise.resolve(makeJsonResponse({ detail: 'exp' }, 401, STR_UNAUTHORIZED));
      }
      return Promise.resolve(makeJsonResponse({ ok: true }, 200));
    });

    await fetchWithInterceptors(URL_PROTECTED, {
      method: 'POST',
      headers: { [STR_CSRF_HEADER]: CSRF_STALE_HDR, 'X-Custom': 'keep' },
    });
    expect(retryCsrf).toEqual([CSRF_STALE_HDR, CSRF_ROTATED]);
  });

  it('cubre blob, 204, passivePoll, AWAITING_APPROVAL, health y mutation-failed', async () => {
    const healthEvents: CustomEvent[] = [];
    const mutFailEvents: CustomEvent[] = [];
    const mcEvents: CustomEvent[] = [];
    const csrfEvents: CustomEvent[] = [];
    const onHealth = (ev: Event) => healthEvents.push(ev as CustomEvent);
    const onMut = (ev: Event) => mutFailEvents.push(ev as CustomEvent);
    const onMc = (ev: Event) => mcEvents.push(ev as CustomEvent);
    const onCsrf = (ev: Event) => csrfEvents.push(ev as CustomEvent);

    window.addEventListener(EVT_HEALTH, onHealth);
    window.addEventListener(EVT_MUT_FAIL, onMut);
    window.addEventListener(EVT_MC, onMc);
    window.addEventListener(EVT_CSRF, onCsrf);

    const blobSample = new Blob(['binary-rsc'], { type: MIME_OCTET });
    const jsonSpy = vi.fn();

    globalThis.fetch = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        statusText: 'OK',
        headers: new Headers({ [HDR_CONTENT_TYPE]: MIME_OCTET }),
        blob: () => Promise.resolve(blobSample),
        json: jsonSpy,
        text: () => Promise.resolve(''),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 204,
        statusText: 'No Content',
        headers: new Headers(),
        json: jsonSpy,
        text: () => Promise.resolve(''),
      })
      .mockResolvedValueOnce(
        makeJsonResponse({ status: STATUS_AWAITING, approval_id: APPR_ID }, 200),
      )
      .mockResolvedValueOnce(makeJsonResponse({ detail: ERR_PUT }, 422, ERR_UNPROC))
      .mockResolvedValueOnce(makeJsonResponse({ detail: 'err get' }, 500, 'ISE'));

    const blobRes = await http.get<Blob>(URL_EXPORT_RSC, {
      responseType: 'blob',
      passivePoll: true,
      csrfToken: 'custom-opt-csrf',
    });
    expect(blobRes.data).toBe(blobSample);
    expect(jsonSpy).not.toHaveBeenCalled();

    const fetchMock = globalThis.fetch as ReturnType<typeof vi.fn>;
    const firstInit = fetchMock.mock.calls.at(0)?.at(1) as RequestInit;
    const firstHeaders = firstInit.headers as Headers;
    expect(firstHeaders.get(STR_PASSIVE_HEADER)).toBe('1');
    expect(firstHeaders.get(STR_IDEM_HEADER)).toBeNull();

    const noContentRes = await http.get('/api/v1/empty-204', { passivePoll: false });
    expect(noContentRes.data).toBeUndefined();
    const secondInit = fetchMock.mock.calls.at(1)?.at(1) as RequestInit;
    const secondHeaders = secondInit.headers as Headers;
    expect(secondHeaders.get(STR_PASSIVE_HEADER)).toBeNull();

    const awaitingRes = await http.post(URL_ROUTERS, { id: 'r1' });
    expect(awaitingRes.isMakerCheckerIntercepted).toBe(true);
    expect(mcEvents).toHaveLength(1);
    expect(mcEvents.at(0)?.detail).toEqual({
      status: STATUS_AWAITING,
      approval_id: APPR_ID,
    });

    await expect(http.put(URL_ROUTERS, { id: 'r1' })).rejects.toMatchObject({ status: 422 });
    expect(mutFailEvents).toHaveLength(1);
    expect(mutFailEvents.at(0)?.detail).toEqual({ detail: ERR_PUT });

    await expect(http.get(URL_ROUTERS)).rejects.toMatchObject({ status: 500 });
    expect(mutFailEvents).toHaveLength(1);

    expect(healthEvents).toHaveLength(5);
    expect(healthEvents.at(0)?.detail).toMatchObject({
      ok: true,
      status: 200,
      url: URL_EXPORT_RSC,
    });
    expect(healthEvents.at(0)?.detail.latencyMs).toBeGreaterThanOrEqual(0);
    expect(healthEvents.at(3)?.detail.ok).toBe(false);
    expect(csrfEvents).toHaveLength(0);

    window.removeEventListener(EVT_HEALTH, onHealth);
    window.removeEventListener(EVT_MUT_FAIL, onMut);
    window.removeEventListener(EVT_MC, onMc);
    window.removeEventListener(EVT_CSRF, onCsrf);
  });
});
