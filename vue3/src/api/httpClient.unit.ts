/* eslint-disable security/detect-object-injection, sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import {
  generateUuidV7,
  readCsrfCookie,
  fetchWithInterceptors,
  http,
  ApiError,
  resolveUrl,
  extractApiErrorMessage,
} from './httpClient';

function createMockResponse(data: unknown, status = 200, statusText = 'OK', isJson = true) {
  const bodyText = typeof data === 'string' ? data : JSON.stringify(data);
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText,
    headers: new Headers({
      ...(isJson ? { 'content-type': 'application/json' } : {}),
    }),
    json: () => Promise.resolve(data),
    text: () => Promise.resolve(bodyText),
  };
}

const storageMock = (() => {
  let store: Record<string, string> = {};
  return {
    getItem: (key: string) => store[key] ?? null,
    setItem: (key: string, value: string) => {
      store[key] = String(value);
    },
    clear: () => {
      store = {};
    },
    removeItem: (key: string) => {
      delete store[key];
    },
  };
})();

Object.defineProperty(window, 'localStorage', {
  value: storageMock,
  writable: true,
  configurable: true,
});

describe('httpClient — Zero Trust & Interceptores', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    document.cookie = 'rg_csrf=; Max-Age=0; Path=/';
    document.cookie = 'foo=; Max-Age=0; Path=/';
    window.localStorage.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  describe('generateUuidV7', () => {
    it('genera un UUIDv7 válido con timestamp monotónico y formato RFC 4122 / 9562', () => {
      const id1 = generateUuidV7();
      const id2 = generateUuidV7();

      // Formato: 8-4-4-4-12
      const regex = /^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
      expect(id1).toMatch(regex);
      expect(id2).toMatch(regex);
      expect(id1).not.toBe(id2);
    });
  });

  describe('readCsrfCookie', () => {
    it('retorna null cuando no existe cookie rg_csrf', () => {
      document.cookie = 'other=value; foo=bar';
      expect(readCsrfCookie()).toBeNull();
    });

    it('extrae el token CSRF correctamente desde document.cookie', () => {
      document.cookie = 'rg_csrf=secret-csrf-token-12345; Path=/';
      expect(readCsrfCookie()).toBe('secret-csrf-token-12345');
    });
  });

  describe('fetchWithInterceptors', () => {
    it('inyecta Content-Type y Accept application/json por defecto', async () => {
      const mockFetch = vi.fn().mockResolvedValue(createMockResponse({ status: 'ok' }));
      global.fetch = mockFetch;

      const res = await fetchWithInterceptors<{ status: string }>('/api/v1/test', {
        method: 'GET',
      });

      expect(res.data).toEqual({ status: 'ok' });
      expect(mockFetch).toHaveBeenCalledOnce();

      const callArgs = mockFetch.mock.calls[0];
      const headers = callArgs[1].headers as Headers;
      expect(headers.get('Accept')).toBe('application/json');
    });

    it('inyecta X-CSRF-Token e Idempotency-Key en métodos mutables (POST, PUT, DELETE)', async () => {
      document.cookie = 'rg_csrf=csrf-token-test';
      const mockFetch = vi.fn().mockResolvedValue(createMockResponse({ created: true }));
      global.fetch = mockFetch;

      await fetchWithInterceptors('/api/v1/resource', {
        method: 'POST',
        body: JSON.stringify({ name: 'Router1' }),
      });

      const callArgs = mockFetch.mock.calls[0];
      const headers = callArgs[1].headers as Headers;
      expect(headers.get('X-CSRF-Token')).toBe('csrf-token-test');
      expect(headers.get('Idempotency-Key')).toBeTruthy();
      expect(headers.get('Idempotency-Key')).toMatch(
        /^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i,
      );
    });

    it('reutiliza la Idempotency-Key provista en las opciones', async () => {
      const fixedKey = '018f67e5-1234-7abc-8901-123456789abc';
      const mockFetch = vi.fn().mockResolvedValue(createMockResponse({ success: true }));
      global.fetch = mockFetch;

      await fetchWithInterceptors('/api/v1/resource', {
        method: 'PUT',
        idempotencyKey: fixedKey,
        body: JSON.stringify({ name: 'Updated' }),
      });

      const callArgs = mockFetch.mock.calls[0];
      const headers = callArgs[1].headers as Headers;
      expect(headers.get('Idempotency-Key')).toBe(fixedKey);
    });

    it('captura status 202 Accepted y dispara evento rosgrid:maker-checker-intercepted', async () => {
      const makerCheckerPayload = {
        approval_id: 'app-999',
        status: 'PENDING_APPROVAL',
        risk_level: 'HIGH',
      };
      const mockFetch = vi
        .fn()
        .mockResolvedValue(createMockResponse(makerCheckerPayload, 202, 'Accepted'));
      global.fetch = mockFetch;

      const eventSpy = vi.fn();
      window.addEventListener('rosgrid:maker-checker-intercepted', eventSpy);

      const res = await fetchWithInterceptors('/api/v1/critical-op', {
        method: 'POST',
      });

      expect(res.status).toBe(202);
      expect(res.isMakerCheckerIntercepted).toBe(true);
      expect(res.data).toEqual(makerCheckerPayload);
      expect(eventSpy).toHaveBeenCalledOnce();

      window.removeEventListener('rosgrid:maker-checker-intercepted', eventSpy);
    });

    it('gestiona rotación de token en 401 con reintento transparente', async () => {
      let callCount = 0;
      const mockFetch = vi.fn().mockImplementation((url: string) => {
        if (url === '/api/v1/auth/refresh') {
          return Promise.resolve(createMockResponse({ refreshed: true }, 200));
        }
        callCount++;
        if (callCount === 1) {
          return Promise.resolve(
            createMockResponse({ detail: 'token_expired' }, 401, 'Unauthorized'),
          );
        }
        return Promise.resolve(createMockResponse({ data: 'secret' }, 200));
      });
      global.fetch = mockFetch;

      const res = await fetchWithInterceptors<{ data: string }>('/api/v1/protected', {
        method: 'GET',
      });

      expect(res.status).toBe(200);
      expect(res.data).toEqual({ data: 'secret' });
      // Se llamó: 1era petición (401) + refresh (200) + reintento (200)
      expect(mockFetch).toHaveBeenCalledTimes(3);
    });

    it('dispara redirección, purga localStorage y lanza ApiError cuando la rotación de token falla (401)', async () => {
      window.localStorage.setItem(
        'rosgrid_user',
        JSON.stringify({ id: 'usr-1', username: 'admin' }),
      );
      window.localStorage.setItem('rosgrid_csrf', 'stale-csrf');
      window.localStorage.setItem('rosgrid_session_id', 'stale-sid');

      const mockFetch = vi.fn().mockImplementation((url: string) => {
        if (url === '/api/v1/auth/refresh') {
          return Promise.resolve(
            createMockResponse({ error: 'invalid_refresh' }, 401, 'Unauthorized'),
          );
        }
        return Promise.resolve(
          createMockResponse({ detail: 'token_expired' }, 401, 'Unauthorized'),
        );
      });
      global.fetch = mockFetch;

      const expiredSpy = vi.fn();
      window.addEventListener('rosgrid:session-expired', expiredSpy);

      await expect(fetchWithInterceptors('/api/v1/protected')).rejects.toThrow(ApiError);
      expect(expiredSpy).toHaveBeenCalledOnce();
      expect(window.localStorage.getItem('rosgrid_user')).toBeNull();
      expect(window.localStorage.getItem('rosgrid_csrf')).toBeNull();
      expect(window.localStorage.getItem('rosgrid_session_id')).toBeNull();

      window.removeEventListener('rosgrid:session-expired', expiredSpy);
    });

    it('maneja error cuando refresh lanza una excepción de red', async () => {
      let callCount = 0;
      global.fetch = vi.fn().mockImplementation((url: string) => {
        if (url === '/api/v1/auth/refresh') {
          return Promise.reject(new Error('Network failure during refresh'));
        }
        callCount++;
        return Promise.resolve(createMockResponse({ detail: 'expired' }, 401, 'Unauthorized'));
      });

      await expect(fetchWithInterceptors('/api/v1/need-auth')).rejects.toThrow(ApiError);
      expect(callCount).toBeGreaterThanOrEqual(1);
    });

    it('procesa respuestas que no sean application/json usando response.text()', async () => {
      const mockFetch = vi
        .fn()
        .mockResolvedValue(createMockResponse('plain text raw payload', 200, 'OK', false));
      global.fetch = mockFetch;

      const res = await fetchWithInterceptors('/api/v1/plain');
      expect(res.data).toBe('plain text raw payload');
    });

    it('captura errores de red y lanza ApiError con status 0', async () => {
      global.fetch = vi.fn().mockRejectedValue(new Error('Failed to fetch'));

      await expect(fetchWithInterceptors('/api/v1/net-fail')).rejects.toThrow(ApiError);
    });

    it('lanza ApiError si la respuesta no es OK y no es 401 recuperable', async () => {
      const mockFetch = vi
        .fn()
        .mockResolvedValue(createMockResponse({ detail: 'Router not found' }, 404, 'Not Found'));
      global.fetch = mockFetch;

      await expect(fetchWithInterceptors('/api/v1/unknown')).rejects.toThrow(ApiError);
    });

    it('no dispara rotación de refresh token en 401 sobre /api/v1/auth/2fa/confirm-enrollment y preserva el detail real', async () => {
      const mockFetch = vi
        .fn()
        .mockResolvedValue(
          createMockResponse({ detail: 'Código 2FA inválido' }, 401, 'Unauthorized'),
        );
      global.fetch = mockFetch;

      await expect(
        fetchWithInterceptors('/api/v1/auth/2fa/confirm-enrollment', { method: 'POST' }),
      ).rejects.toMatchObject({
        status: 401,
        detail: 'Código 2FA inválido',
      });
      expect(mockFetch).toHaveBeenCalledTimes(1);
    });
  });

  describe('http convenience methods', () => {
    it('http.get, http.post, http.put, http.patch, http.delete funcionan adecuadamente con JSON y FormData', async () => {
      const mockFetch = vi.fn().mockResolvedValue(createMockResponse({ success: true }));
      global.fetch = mockFetch;

      await http.get('/api/test');
      await http.post('/api/test', { a: 1 });
      await http.put('/api/test', { b: 2 });
      await http.patch('/api/test', { c: 3 });
      await http.delete('/api/test');

      // Test con FormData en POST, PUT, PATCH
      const fd = new FormData();
      fd.append('file', 'backup.rsc');
      await http.post('/api/upload', fd);
      await http.put('/api/upload', fd);
      await http.patch('/api/upload', fd);

      // Petición con método indefinido para cubrir fallback
      await fetchWithInterceptors('/api/no-method', { method: undefined });

      expect(mockFetch).toHaveBeenCalledTimes(9);
    });
  });

  describe('resolveUrl', () => {
    it('mantiene URLs absolutas del mismo origen o base URL autorizada y bloquea orígenes externos', () => {
      const origin = window.location.origin;
      expect(resolveUrl(`${origin}/v1/auth`)).toBe(`${origin}/v1/auth`);
      expect(() => resolveUrl('https://evil.example.com/v1/auth')).toThrow(
        'Origen externo no autorizado en httpClient',
      );
    });

    it('resuelve rutas relativas con o sin barra inicial', () => {
      expect(resolveUrl('/api/v1/auth/login')).toContain('/api/v1/auth/login');
      expect(resolveUrl('api/v1/auth/login')).toContain('/api/v1/auth/login');
    });

    it('prefija base URL remota cuando VITE_API_BASE_URL está configurada', () => {
      const envRef = import.meta.env as Record<string, string | undefined>;
      const original = envRef.VITE_API_BASE_URL;
      try {
        envRef.VITE_API_BASE_URL = 'http://api.backend:8000';
        expect(resolveUrl('/health')).toBe('http://api.backend:8000/health');
      } finally {
        if (original === undefined) {
          delete envRef.VITE_API_BASE_URL;
        } else {
          envRef.VITE_API_BASE_URL = original;
        }
      }
    });
  });

  describe('401 Refresh Idempotency & CSRF Sync + extractApiErrorMessage', () => {
    it('prioriza cookie rg_csrf sobre localStorage, preserva Idempotency-Key y sincroniza CSRF rotado tras refresh 401', async () => {
      document.cookie = 'rg_csrf=authoritative-cookie-csrf; Path=/';
      window.localStorage.setItem('rosgrid_csrf', 'stale-stored-csrf');
      const capturedKeys: Array<string | null> = [];
      const capturedCsrfs: Array<string | null> = [];
      const capturedRefreshCsrfs: Array<string | undefined> = [];
      let callCount = 0;

      global.fetch = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
        if (url === '/api/v1/auth/refresh') {
          const reqHeaders = init?.headers as Record<string, string> | undefined;
          capturedRefreshCsrfs.push(reqHeaders?.['X-CSRF-Token']);
          return Promise.resolve(
            createMockResponse({ csrf_token: 'rotated-csrf-token-999' }, 200), // qa-secret-fixture-ok
          );
        }
        const headers = init?.headers as Headers;
        capturedKeys.push(headers.get('Idempotency-Key'));
        capturedCsrfs.push(headers.get('X-CSRF-Token'));
        callCount++;
        if (callCount === 1) {
          return Promise.resolve(createMockResponse({ detail: 'expired' }, 401, 'Unauthorized'));
        }
        return Promise.resolve(createMockResponse({ ok: true }, 200));
      });

      const csrfEventSpy = vi.fn();
      window.addEventListener('rosgrid:csrf-refreshed', csrfEventSpy);

      const res = await http.post('/api/v1/inventory/routers', { display_name: 'R1' });
      expect(res.status).toBe(200);
      expect(capturedKeys).toHaveLength(2);
      expect(capturedKeys[0]).toBeTruthy();
      expect(capturedKeys[1]).toBe(capturedKeys[0]);
      expect(capturedCsrfs[0]).toBe('authoritative-cookie-csrf');
      expect(capturedCsrfs[1]).toBe('rotated-csrf-token-999');
      expect(capturedRefreshCsrfs).toEqual(['authoritative-cookie-csrf']);
      expect(window.localStorage.getItem('rosgrid_csrf')).toBe('rotated-csrf-token-999');
      expect(csrfEventSpy).toHaveBeenCalledOnce();

      // Cuando la cookie rg_csrf no está presente, hace fallback a localStorage en POST y en /refresh
      document.cookie = 'rg_csrf=; Max-Age=0; Path=/';
      window.localStorage.setItem('rosgrid_csrf', 'fallback-stored-csrf');
      callCount = 0;
      capturedCsrfs.length = 0;
      const resFallback = await http.post('/api/v1/inventory/routers', { display_name: 'R2' });
      expect(resFallback.status).toBe(200);
      expect(capturedCsrfs[0]).toBe('fallback-stored-csrf');
      expect(capturedCsrfs[1]).toBe('rotated-csrf-token-999');
      expect(capturedRefreshCsrfs).toEqual(['authoritative-cookie-csrf', 'fallback-stored-csrf']);

      window.removeEventListener('rosgrid:csrf-refreshed', csrfEventSpy);
    });

    it('extractApiErrorMessage normaliza ApiError, objetos FastAPI, Error, string y fallback', () => {
      expect(
        extractApiErrorMessage(
          new ApiError(422, 'Unprocessable', { detail: 'Campo inválido' }),
          'Fallback',
        ),
      ).toBe('Campo inválido');
      expect(
        extractApiErrorMessage({ response: { data: { detail: 'Error anidado' } } }, 'Fallback'),
      ).toBe('Error anidado');
      expect(extractApiErrorMessage(new Error('Network down'), 'Fallback')).toBe('Network down');
      expect(extractApiErrorMessage('Error plano', 'Fallback')).toBe('Error plano');
      expect(extractApiErrorMessage(null, 'Fallback seguro')).toBe('Fallback seguro');
      expect(
        extractApiErrorMessage(
          new ApiError(422, 'Validation', { detail: [{ msg: 'campo A' }, { code: 'B' }] }),
          'Fallback',
        ),
      ).toContain('campo A');
      expect(extractApiErrorMessage({ message: 'msg directa' }, 'Fallback')).toBe('msg directa');
      expect(extractApiErrorMessage({ error: 'err directa' }, 'Fallback')).toBe('err directa');
      expect(extractApiErrorMessage({ data: { message: 'en data' } }, 'Fallback')).toBe('en data');
      expect(extractApiErrorMessage('   ', 'Fallback vacío')).toBe('Fallback vacío');
      expect(extractApiErrorMessage(new Error('   '), 'Fallback error')).toBe('Fallback error');
      expect(extractApiErrorMessage(new ApiError(400, 'Bad Request', {}), 'Fallback')).toBe(
        'HTTP 400: Bad Request',
      );
    });

    it('soporta put/patch/delete, FormData, HTTP 202 Maker-Checker, errores de red y rechazo SSRF en resolveUrl', async () => {
      document.cookie = 'rg_csrf=csrf-ok; Path=/';
      const mcSpy = vi.fn();
      window.addEventListener('rosgrid:maker-checker-intercepted', mcSpy);

      global.fetch = vi
        .fn()
        .mockResolvedValueOnce(
          createMockResponse({ status: 'INTERCEPTED_FOR_APPROVAL', approval_id: 'ap-1' }, 202),
        )
        .mockResolvedValueOnce(createMockResponse({ updated: true }, 200))
        .mockResolvedValueOnce(createMockResponse('', 204, 'No Content', false))
        .mockRejectedValueOnce(new Error('socket hangup'));

      const form = new FormData();
      form.append('file', 'data');
      const rPut = await http.put('/api/v1/inventory/routers/1', form);
      expect(rPut.isMakerCheckerIntercepted).toBe(true);
      expect(mcSpy).toHaveBeenCalledOnce();

      const rPatch = await http.patch('/api/v1/operations/notification-channels/1', {
        name: 'NOC-new',
      });
      expect(rPatch.status).toBe(200);

      const rDel = await http.delete('/api/v1/inventory/routers/1');
      expect(rDel.status).toBe(204);

      await expect(http.get('/api/v1/inventory/routers')).rejects.toMatchObject({
        name: 'ApiError',
        status: 0,
      });

      expect(() => resolveUrl('https://evil.example.com/steal')).toThrow(
        'Origen externo no autorizado',
      );
      expect(() => resolveUrl('http://[::invalid')).toThrow('URL absoluta inválida en httpClient');
      window.removeEventListener('rosgrid:maker-checker-intercepted', mcSpy);
    });
  });

  describe('Cobertura exhaustiva de encabezados, UUIDv7, Refresh concurrente y Health Events', () => {
    afterEach(() => {
      vi.resetModules();
    });

    it('inicializa constantes CSRF/Idempotency desde módulo fresco y preserva headers personalizados', async () => {
      vi.resetModules();
      const freshMod = await import('./httpClient');
      document.cookie = 'foo=1; Path=/';
      document.cookie = 'rg_csrf=cookie%20token; Path=/';
      const cookieSpy = vi
        .spyOn(document, 'cookie', 'get')
        .mockReturnValueOnce('foo=1;rg_csrf=abc%201');
      expect(freshMod.readCsrfCookie()).toBe('abc 1');
      cookieSpy.mockRestore();

      const mockFetch = vi.fn().mockResolvedValue(createMockResponse({ ok: true }, 200));
      global.fetch = mockFetch;

      await freshMod.http.post(
        '/api/v1/inventory/routers',
        { a: 1 },
        {
          headers: {
            'Content-Type': 'text/plain',
            Accept: 'text/plain',
            'Idempotency-Key': 'custom-idem-1',
          },
        },
      );

      const init = mockFetch.mock.calls[0][1] as RequestInit;
      const headers = init.headers as Headers;
      expect(init.credentials).toBe('include');
      expect(headers.get('X-CSRF-Token')).toBe('cookie token');
      expect(headers.get('Idempotency-Key')).toBe('custom-idem-1');
      expect(headers.get('Content-Type')).toBe('text/plain');
      expect(headers.get('Accept')).toBe('text/plain');

      // En GET no debe añadir X-CSRF-Token ni Idempotency-Key, sí Content-Type y Accept JSON
      await freshMod.http.get('/api/v1/inventory/routers');
      const getHeaders = mockFetch.mock.calls[1][1].headers as Headers;
      expect(getHeaders.get('X-CSRF-Token')).toBeNull();
      expect(getHeaders.get('Idempotency-Key')).toBeNull();
      expect(getHeaders.get('Content-Type')).toBe('application/json');
      expect(getHeaders.get('Accept')).toBe('application/json');
    });

    it('cubre extractDetailFromPayload, ApiError y extractApiErrorMessage en todos los bordes', () => {
      expect(extractApiErrorMessage(12345, 'FB')).toBe('FB');
      expect(extractApiErrorMessage({ detail: '   ', message: 'MsgTrim' }, 'FB')).toBe('MsgTrim');
      expect(extractApiErrorMessage({ detail: [] }, 'FB')).toBe('FB');
      expect(extractApiErrorMessage({ detail: [null, { msg: 'A' }, { code: 'B' }] }, 'FB')).toBe(
        'null, A, {"code":"B"}',
      );
      expect(extractApiErrorMessage({ error: '   ' }, 'FB')).toBe('FB');
      expect(extractApiErrorMessage({ response: 'not-object' }, 'FB')).toBe('FB');
      expect(extractApiErrorMessage({ response: { data: {} } }, 'FB')).toBe('FB');
      expect(
        extractApiErrorMessage(new ApiError(500, 'ISE', { detail: 'fromData' }, '  '), 'FB'),
      ).toBe('fromData');
      expect(extractApiErrorMessage(new ApiError(500, 'ISE', {}, '   '), 'FB')).toBe('FB');
      expect(new ApiError(502, 'Bad Gateway', {}).message).toBe('HTTP 502: Bad Gateway');
      expect(new ApiError(502, 'Bad Gateway', {}, 'OverrideMsg').message).toBe('OverrideMsg');
    });

    it('verifica timestamp UUIDv7, FormData sin Content-Type, PATCH/DELETE mutables y fallback en memoria cuando localStorage falla', async () => {
      const uuid = generateUuidV7();
      const tsHex = uuid.replace(/-/g, '').slice(0, 12);
      const tsMs = Number.parseInt(tsHex, 16);
      expect(Math.abs(Date.now() - tsMs)).toBeLessThan(5000);

      // Bloquear localStorage para cubrir catch y fallbackMemoryCsrfToken
      const originalStorage = window.localStorage;
      Object.defineProperty(window, 'localStorage', {
        value: {
          getItem: () => {
            throw new Error('blocked');
          },
          setItem: () => {
            throw new Error('blocked');
          },
          removeItem: () => {
            throw new Error('blocked');
          },
        },
        configurable: true,
      });

      try {
        let step = 0;
        const observedCsrf: Array<string | null> = [];
        const observedRefreshCsrf: Array<string | undefined> = [];
        const csrfEvents: Array<CustomEvent> = [];
        const onCsrf = (ev: Event) => csrfEvents.push(ev as CustomEvent);
        window.addEventListener('rosgrid:csrf-refreshed', onCsrf);

        const mockFetch = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
          if (url === '/api/v1/auth/refresh') {
            const rh = init?.headers as Record<string, string>;
            observedRefreshCsrf.push(rh['X-CSRF-Token']);
            return Promise.resolve(
              createMockResponse({ csrf_token: 'mem-rotated-csrf-123' }, 200), // qa-secret-fixture-ok
            );
          }
          const h = init?.headers as Headers;
          observedCsrf.push(h.get('X-CSRF-Token'));
          step++;
          if (step === 1) {
            return Promise.resolve(createMockResponse({ detail: 'exp' }, 401, 'Unauthorized'));
          }
          return Promise.resolve(createMockResponse({ ok: true }, 200));
        });
        global.fetch = mockFetch;

        const form = new FormData();
        form.append('k', 'v');
        await fetchWithInterceptors('/api/v1/form', {
          method: 'post',
          body: form,
          headers: { 'X-CSRF-Token': 'stale-inline-csrf' },
        });

        expect(mockFetch.mock.calls[0][1].method).toBe('POST');
        expect((mockFetch.mock.calls[0][1].headers as Headers).has('Content-Type')).toBe(false);
        expect(observedRefreshCsrf).toEqual([undefined]);
        expect(csrfEvents[0].detail).toEqual({ csrfToken: 'mem-rotated-csrf-123' }); // qa-secret-fixture-ok

        // Segunda mutación sin cookie lee fallbackMemoryCsrfToken tras fallo de localStorage
        await http.patch('/api/v1/operations/notification-channels/1', { x: 1 });
        expect(observedCsrf[observedCsrf.length - 1]).toBe('mem-rotated-csrf-123');
        await http.delete('/api/v1/inventory/routers/1');
        const lastDelCall = mockFetch.mock.calls[mockFetch.mock.calls.length - 1];
        const delHeaders = lastDelCall[1].headers as Headers;
        expect(delHeaders.get('Idempotency-Key')).toBeTruthy();

        window.removeEventListener('rosgrid:csrf-refreshed', onCsrf);
      } finally {
        Object.defineProperty(window, 'localStorage', {
          value: originalStorage,
          configurable: true,
        });
      }
    });

    it('deduplica refresh concurrente, corta bucle en segundo 401, emite health/mutation-failed y limpia URLs con slashes', async () => {
      const envRef = import.meta.env as Record<string, string | undefined>;
      const prevBase = envRef.VITE_API_BASE_URL;
      envRef.VITE_API_BASE_URL = 'https://api.example.org///';
      try {
        expect(resolveUrl('/ping')).toBe('https://api.example.org/ping');
        expect(resolveUrl('https://api.example.org/ping')).toBe('https://api.example.org/ping');
      } finally {
        if (prevBase === undefined) delete envRef.VITE_API_BASE_URL;
        else envRef.VITE_API_BASE_URL = prevBase;
      }

      // Dos peticiones 401 concurrentes comparten 1 único POST /api/v1/auth/refresh
      let refreshCount = 0;
      const reqCounts: Record<string, number> = {};
      const mockFetch = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
        if (url === '/api/v1/auth/refresh') {
          refreshCount++;
          expect(init?.method).toBe('POST');
          expect(init?.credentials).toBe('include');
          expect((init?.headers as Record<string, string>).Accept).toBe('application/json');
          return Promise.resolve(createMockResponse({}, 200));
        }
        reqCounts[url] = (reqCounts[url] || 0) + 1;
        if (reqCounts[url] === 1) {
          return Promise.resolve(createMockResponse({ detail: 'exp' }, 401, 'Unauthorized'));
        }
        return Promise.resolve(createMockResponse({ ok: true }, 200));
      });
      global.fetch = mockFetch;

      const csrfSpy = vi.fn();
      window.addEventListener('rosgrid:csrf-refreshed', csrfSpy);
      await Promise.all([http.get('/api/v1/inventory/routers'), http.get('/api/v1/tenants')]);
      expect(refreshCount).toBe(1);
      expect(csrfSpy).not.toHaveBeenCalled();
      window.removeEventListener('rosgrid:csrf-refreshed', csrfSpy);

      // Si el reintento vuelve a responder 401 no entra en recursión (skipAuthRefresh: true)
      let calls401 = 0;
      global.fetch = vi.fn().mockImplementation((url: string) => {
        if (url === '/api/v1/auth/refresh') {
          return Promise.resolve(createMockResponse({ csrf_token: 'new-c' }, 200)); // qa-secret-fixture-ok
        }
        calls401++;
        return Promise.resolve(createMockResponse({ detail: 'still 401' }, 401, 'Unauthorized'));
      });
      await expect(http.get('/api/v1/inventory/routers')).rejects.toMatchObject({ status: 401 });
      expect(calls401).toBe(2);

      // Eventos api-health-event, content-length: '0', 200 INTERCEPTED_FOR_APPROVAL y mutation-failed
      const healthEvents: Array<CustomEvent> = [];
      const mutFailEvents: Array<CustomEvent> = [];
      const onHealth = (ev: Event) => healthEvents.push(ev as CustomEvent);
      const onMutFail = (ev: Event) => mutFailEvents.push(ev as CustomEvent);
      window.addEventListener('rosgrid:api-health-event', onHealth);
      window.addEventListener('rosgrid:mutation-failed', onMutFail);

      const jsonSpy = vi.fn();
      global.fetch = vi
        .fn()
        .mockResolvedValueOnce({
          ok: true,
          status: 200,
          statusText: 'OK',
          headers: new Headers({ 'content-length': '0', 'content-type': 'application/json' }),
          json: jsonSpy,
          text: () => Promise.resolve(''),
        })
        .mockResolvedValueOnce(
          createMockResponse({ status: 'INTERCEPTED_FOR_APPROVAL', id: 'm1' }, 200),
        )
        .mockResolvedValueOnce(createMockResponse({ detail: 'fail post' }, 500, 'ISE'))
        .mockResolvedValueOnce(createMockResponse({ detail: 'fail get' }, 500, 'ISE'))
        .mockRejectedValueOnce(new Error('net down'));

      const emptyRes = await http.get('/api/v1/inventory/routers');
      expect(emptyRes.data).toBeUndefined();
      expect(jsonSpy).not.toHaveBeenCalled();
      expect(emptyRes.isMakerCheckerIntercepted).toBe(false);
      expect(healthEvents[0].detail.ok).toBe(true);
      expect(healthEvents[0].detail.status).toBe(200);
      expect(healthEvents[0].detail.url).toBe('/api/v1/inventory/routers');
      expect(healthEvents[0].detail.latencyMs).toBeGreaterThanOrEqual(0);
      expect(healthEvents[0].detail.latencyMs).toBeLessThan(5000);

      const mcRes = await http.get('/api/v1/inventory/routers');
      expect(mcRes.isMakerCheckerIntercepted).toBe(true);

      await expect(http.post('/api/v1/inventory/routers', { x: 1 })).rejects.toMatchObject({
        status: 500,
      });
      expect(mutFailEvents).toHaveLength(1);
      expect(mutFailEvents[0].detail).toEqual({ detail: 'fail post' });

      await expect(http.get('/api/v1/inventory/routers')).rejects.toMatchObject({ status: 500 });
      expect(mutFailEvents).toHaveLength(1);

      await expect(http.get('/api/v1/inventory/routers')).rejects.toMatchObject({
        status: 0,
        statusText: 'NetworkError',
        message: 'net down',
      });
      const netEv = healthEvents[healthEvents.length - 1].detail;
      expect(netEv).toEqual({
        ok: false,
        status: 0,
        latencyMs: null,
        url: '/api/v1/inventory/routers',
      });

      window.removeEventListener('rosgrid:api-health-event', onHealth);
      window.removeEventListener('rosgrid:mutation-failed', onMutFail);
    });

    it('soporta passivePoll (X-RoSGrid-Passive-Poll), STEP_UP_2FA_INVALID sin refresh y detail {code, message}', async () => {
      const fetchCalls: Array<{ url: string; headers: Headers }> = [];
      let refreshCalled = false;

      global.fetch = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
        if (url === '/api/v1/auth/refresh') {
          refreshCalled = true;
          return Promise.resolve(createMockResponse({ csrf_token: 'new-c' }, 200));
        }
        fetchCalls.push({ url, headers: new Headers(init?.headers) });
        if (url === '/api/v1/stepup-test') {
          const errorBody = JSON.stringify({
            detail: { code: 'STEP_UP_2FA_INVALID', message: 'TOTP incorrecto' },
          });
          const stepUpResponse = new Response(errorBody, {
            status: 401,
            statusText: 'Unauthorized',
            headers: {
              'content-type': 'application/json',
              'X-Auth-Error-Code': 'STEP_UP_2FA_INVALID',
            },
          });
          return Promise.resolve(stepUpResponse);
        }
        return Promise.resolve(createMockResponse({ ok: true }, 200));
      });

      await http.get('/api/v1/sessions/active', { passivePoll: true });
      expect(fetchCalls[0].headers.get('X-RoSGrid-Passive-Poll')).toBe('1');

      const stepUpRequest = http.post('/api/v1/stepup-test', { totp_code: '000000' });
      await expect(stepUpRequest).rejects.toMatchObject({
        status: 401,
        message: 'TOTP incorrecto',
        detail: 'TOTP incorrecto',
      });
      expect(refreshCalled).toBe(false);
    });
  });
});
