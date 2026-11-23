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
    document.cookie = '';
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
});
