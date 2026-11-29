/* eslint-disable security/detect-object-injection, sonarjs/cognitive-complexity */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

export interface RequestOptions extends RequestInit {
  idempotencyKey?: string;
  skipAuthRefresh?: boolean;
  csrfToken?: string | null;
  passivePoll?: boolean;
  responseType?: 'json' | 'text' | 'blob';
}

export interface ApiResponse<T = unknown> {
  data: T;
  status: number;
  headers: Headers;
  isMakerCheckerIntercepted?: boolean;
}

function extractDetailFromPayload(data: unknown): string | undefined {
  if (!data || typeof data !== 'object') return undefined;
  const record = data as Record<string, unknown>;
  if ('detail' in record) {
    const d = record.detail;
    if (typeof d === 'string' && d.trim()) {
      return d;
    }
    if (Array.isArray(d)) {
      const joined = (d as Array<Record<string, unknown>>)
        .map((item) => (typeof item?.msg === 'string' ? item.msg : JSON.stringify(item)))
        .join(', ');
      if (joined) return joined;
    }
    if (d && typeof d === 'object') {
      const detailObj = d as Record<string, unknown>;
      if (typeof detailObj.message === 'string' && detailObj.message.trim()) {
        return detailObj.message;
      }
    }
  }
  if (typeof record.message === 'string' && record.message.trim()) {
    return record.message;
  }
  if (typeof record.error === 'string' && record.error.trim()) {
    return record.error;
  }
  return undefined;
}

export class ApiError extends Error {
  public readonly detail?: string;

  constructor(
    public readonly status: number,
    public readonly statusText: string,
    public readonly data: unknown,
    message?: string,
  ) {
    const detailMsg = extractDetailFromPayload(data);
    super(message || detailMsg || `HTTP ${status}: ${statusText}`);
    this.name = 'ApiError';
    this.detail = detailMsg;
  }
}

export function extractApiErrorMessage(err: unknown, fallback: string): string {
  if (!err) return fallback;
  if (typeof err === 'string') {
    return err.trim() || fallback;
  }
  if (err instanceof ApiError) {
    if (err.detail && err.detail.trim()) return err.detail;
    const dataDetail = extractDetailFromPayload(err.data);
    if (dataDetail) return dataDetail;
    return err.message?.trim() || fallback;
  }
  if (typeof err === 'object') {
    const record = err as Record<string, unknown>;
    const direct = extractDetailFromPayload(record);
    if (direct) return direct;
    const dataNested = extractDetailFromPayload(record.data);
    if (dataNested) return dataNested;
    if (record.response && typeof record.response === 'object') {
      const resp = record.response as Record<string, unknown>;
      const respData = extractDetailFromPayload(resp.data);
      if (respData) return respData;
    }
  }
  if (err instanceof Error && err.message.trim()) {
    return err.message;
  }
  return fallback;
}

// ---------------------------------------------------------------------------
// Helpers Interceptores
// ---------------------------------------------------------------------------

let fallbackMemoryCsrfToken: string | null = null;

export function readCsrfCookie(): string | null {
  if (typeof document === 'undefined') return null;
  const match = document.cookie.match(/(?:^|;\s*)rg_csrf=([^;]*)/);
  return match ? decodeURIComponent(match[1]) : null;
}

function getSafeLocalStorage(): Storage | null {
  try {
    if (
      typeof window !== 'undefined' &&
      window.localStorage &&
      typeof window.localStorage.getItem === 'function'
    ) {
      return window.localStorage;
    }
    if (typeof localStorage !== 'undefined' && typeof localStorage.getItem === 'function') {
      return localStorage;
    }
  } catch {
    // Ignora acceso bloqueado a storage
  }
  return null;
}

function readStoredCsrfToken(): string | null {
  const storage = getSafeLocalStorage();
  if (!storage) return fallbackMemoryCsrfToken;
  try {
    return storage.getItem('rosgrid_csrf');
  } catch {
    return fallbackMemoryCsrfToken;
  }
}

function syncRefreshedCsrfToken(token: string): void {
  const storage = getSafeLocalStorage();
  if (storage) {
    try {
      storage.setItem('rosgrid_csrf', token);
    } catch {
      fallbackMemoryCsrfToken = token;
    }
  } else {
    fallbackMemoryCsrfToken = token;
  }
  if (typeof window !== 'undefined') {
    window.dispatchEvent(
      new CustomEvent('rosgrid:csrf-refreshed', { detail: { csrfToken: token } }),
    );
  }
}

export function generateUuidV7(): string {
  const bytes = new Uint8Array(16);
  if (typeof crypto !== 'undefined' && crypto.getRandomValues) {
    crypto.getRandomValues(bytes);
  }
  const now = Date.now();
  const high = Math.floor(now / 0x100000000);
  const low = now & 0xffffffff;

  bytes[0] = (high >> 8) & 0xff;
  bytes[1] = high & 0xff;
  bytes[2] = (low >> 24) & 0xff;
  bytes[3] = (low >> 16) & 0xff;
  bytes[4] = (low >> 8) & 0xff;
  bytes[5] = low & 0xff;

  bytes[6] = 0x70 | (bytes[6] & 0x0f);
  bytes[8] = 0x80 | (bytes[8] & 0x3f);

  const hex: string[] = [];
  for (let i = 0; i < 16; i++) {
    hex.push(bytes[i].toString(16).padStart(2, '0'));
  }
  return [
    hex.slice(0, 4).join(''),
    hex.slice(4, 6).join(''),
    hex.slice(6, 8).join(''),
    hex.slice(8, 10).join(''),
    hex.slice(10, 16).join(''),
  ].join('-');
}

function isMutableMethod(method?: string): boolean {
  if (!method) return false;
  const m = method.toUpperCase();
  return m === 'POST' || m === 'PUT' || m === 'PATCH' || m === 'DELETE';
}

const IDEMPOTENCY_HEADER = 'Idempotency-Key';
const CSRF_HEADER = 'X-CSRF-Token';
const MIME_JSON = 'application/json';

function buildHeaders(method: string, options: RequestOptions, csrfToken?: string | null): Headers {
  const headers = new Headers(options.headers || {});
  if (!headers.has('Content-Type') && !(options.body instanceof FormData)) {
    headers.set('Content-Type', MIME_JSON);
  }
  if (!headers.has('Accept')) {
    headers.set('Accept', MIME_JSON);
  }
  if (options.passivePoll) {
    headers.set('X-RoSGrid-Passive-Poll', '1');
  }
  if (isMutableMethod(method)) {
    const token = csrfToken || readCsrfCookie() || readStoredCsrfToken();
    if (token) headers.set(CSRF_HEADER, token);
    if (!headers.has(IDEMPOTENCY_HEADER)) {
      headers.set(IDEMPOTENCY_HEADER, options.idempotencyKey || generateUuidV7());
    }
  }
  return headers;
}

// ---------------------------------------------------------------------------
// Singleton Refresh Token Handler
// ---------------------------------------------------------------------------

export function getBaseUrl(): string {
  if (typeof import.meta !== 'undefined' && import.meta.env?.VITE_API_BASE_URL) {
    return String(import.meta.env.VITE_API_BASE_URL).replace(/\/+$/, '');
  }
  return '';
}

function getAllowedOrigins(baseUrl: string): Set<string> {
  const allowedOrigins = new Set<string>();
  if (typeof window !== 'undefined' && window.location?.origin) {
    allowedOrigins.add(window.location.origin);
  }
  if (baseUrl.startsWith('http://') || baseUrl.startsWith('https://')) {
    allowedOrigins.add(new URL(baseUrl).origin);
  }
  return allowedOrigins;
}

export function resolveUrl(path: string): string {
  const baseUrl = getBaseUrl();
  if (path.startsWith('http://') || path.startsWith('https://')) {
    try {
      const parsed = new URL(path);
      const allowedOrigins = getAllowedOrigins(baseUrl);
      if (allowedOrigins.size > 0 && !allowedOrigins.has(parsed.origin)) {
        throw new Error(`Origen externo no autorizado en httpClient: ${parsed.origin}`);
      }
    } catch (err) {
      if (err instanceof Error && err.message.startsWith('Origen externo')) {
        throw err;
      }
      throw new Error('URL absoluta inválida en httpClient');
    }
    return path;
  }
  const normalizedPath = path.startsWith('/') ? path : '/' + path;
  return `${baseUrl}${normalizedPath}`;
}

export function resolveWsUrl(wsPath: string): string {
  const normalizedPath = wsPath.startsWith('/') ? wsPath : `/${wsPath}`;
  const baseUrl = getBaseUrl();
  if (baseUrl && (baseUrl.startsWith('http://') || baseUrl.startsWith('https://'))) {
    const wsBase = baseUrl.replace(/^http:\/\//i, 'ws://').replace(/^https:\/\//i, 'wss://');
    return `${wsBase}${normalizedPath}`;
  }
  if (typeof window !== 'undefined') {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    return `${protocol}//${window.location.host}${normalizedPath}`;
  }
  return normalizedPath;
}

interface RefreshRotationResult {
  ok: boolean;
  csrfToken: string | null;
}

let refreshPromiseSingleton: Promise<RefreshRotationResult> | null = null;

async function executeRefreshTokenRotation(): Promise<RefreshRotationResult> {
  try {
    const csrfToken = readCsrfCookie() || readStoredCsrfToken();
    const headers: Record<string, string> = { Accept: MIME_JSON };
    if (csrfToken) {
      headers[CSRF_HEADER] = csrfToken;
    }
    const res = await fetch(resolveUrl('/api/v1/auth/refresh'), {
      method: 'POST',
      credentials: 'include',
      headers,
    });
    let nextToken: string | null = null;
    if (res.ok) {
      let rotatedToken: string | null = null;
      if (typeof res.json === 'function') {
        try {
          const body = (await res.json()) as { csrf_token?: unknown } | null;
          if (body?.csrf_token) {
            rotatedToken = String(body.csrf_token);
          }
        } catch {
          // Ignora si la respuesta no contiene JSON
        }
      }
      nextToken = rotatedToken || readCsrfCookie();
      if (nextToken) {
        syncRefreshedCsrfToken(nextToken);
      }
    }
    return { ok: res.ok, csrfToken: nextToken };
  } catch {
    return { ok: false, csrfToken: null };
  }
}

async function requestTokenRefresh(): Promise<RefreshRotationResult> {
  if (!refreshPromiseSingleton) {
    refreshPromiseSingleton = executeRefreshTokenRotation().finally(() => {
      refreshPromiseSingleton = null;
    });
  }
  return refreshPromiseSingleton;
}

function notifyMakerChecker(payload: unknown): void {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('rosgrid:maker-checker-intercepted', { detail: payload }));
  }
}

export function clearPersistedSessionStorage(): void {
  fallbackMemoryCsrfToken = null;
  const storage = getSafeLocalStorage();
  if (storage) {
    try {
      storage.removeItem('rosgrid_user');
      storage.removeItem('rosgrid_csrf');
      storage.removeItem('rosgrid_session_id');
    } catch {
      // Ignora fallos de storage en contextos restringidos
    }
  }
}

function triggerSessionExpiredRedirect(): void {
  clearPersistedSessionStorage();
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('rosgrid:session-expired'));
    if (window.location.pathname !== '/login') {
      try {
        window.location.href = '/login?reason=session_expired';
      } catch {
        // Fallback para entornos de prueba JSDOM donde window.location.href arroja error de navegación
      }
    }
  }
}

// ---------------------------------------------------------------------------
// Cliente Core HTTP
// ---------------------------------------------------------------------------

function emitHealthEvent(ok: boolean, status: number, latencyMs: number | null, url: string): void {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(
      new CustomEvent('rosgrid:api-health-event', {
        detail: { ok, status, latencyMs, url },
      }),
    );
  }
}

export async function request<T = unknown>(
  url: string,
  options: RequestOptions = {},
): Promise<ApiResponse<T>> {
  const method = (options.method || 'GET').toUpperCase();
  const headers = buildHeaders(method, options, options.csrfToken);
  const effectiveIdempotencyKey = headers.get(IDEMPOTENCY_HEADER) || options.idempotencyKey;

  const init: RequestInit = {
    ...options,
    method,
    headers,
    credentials: 'include',
  };

  const nowFn = () => (typeof performance !== 'undefined' ? performance.now() : Date.now());
  const startTime = nowFn();
  let response: Response;
  try {
    response = await fetch(resolveUrl(url), init);
  } catch (netErr) {
    emitHealthEvent(false, 0, null, url);
    throw new ApiError(0, 'NetworkError', null, (netErr as Error).message);
  }

  emitHealthEvent(response.ok, response.status, Math.round(nowFn() - startTime), url);

  // Interceptor 3: Manejo 401 con Singleton Refresh
  const isAuthEndpoint =
    url.includes('/api/v1/auth/login') ||
    url.includes('/api/v1/auth/2fa/verify') ||
    url.includes('/api/v1/auth/2fa/confirm-enrollment') ||
    url.includes('/api/v1/auth/bootstrap') ||
    url.includes('/api/v1/auth/register') ||
    url.includes('/api/v1/auth/refresh') ||
    url.includes('/api/v1/system/diagnostics/ui-error');

  const isStepUp2FAInvalid = response.headers.get('X-Auth-Error-Code') === 'STEP_UP_2FA_INVALID';

  if (
    response.status === 401 &&
    !isAuthEndpoint &&
    !options.skipAuthRefresh &&
    !isStepUp2FAInvalid
  ) {
    const refreshResult = await requestTokenRefresh();
    if (refreshResult.ok) {
      const retryHeaders = options.headers ? new Headers(options.headers) : undefined;
      if (retryHeaders) {
        retryHeaders.delete(CSRF_HEADER);
      }
      return request<T>(url, {
        ...options,
        ...(retryHeaders ? { headers: retryHeaders } : {}),
        ...(effectiveIdempotencyKey ? { idempotencyKey: effectiveIdempotencyKey } : {}),
        ...(refreshResult.csrfToken ? { csrfToken: refreshResult.csrfToken } : {}),
        skipAuthRefresh: true,
      });
    }
    triggerSessionExpiredRedirect();
    throw new ApiError(401, 'Unauthorized', null, 'Sesión expirada o revocada');
  }

  let data: T;
  const contentType = response.headers.get('content-type') || '';
  if (response.status === 204 || response.headers.get('content-length') === '0') {
    data = undefined as unknown as T;
  } else if (options.responseType === 'blob') {
    data = (await response.blob()) as unknown as T;
  } else if (contentType.includes(MIME_JSON)) {
    data = (await response.json()) as T;
  } else {
    data = (await response.text()) as unknown as T;
  }

  // Interceptor 4: HTTP 202 Accepted (Maker-Checker)
  const payloadStatus =
    typeof data === 'object' && data !== null ? (data as Record<string, unknown>).status : null;
  const isIntercepted =
    response.status === 202 ||
    payloadStatus === 'INTERCEPTED_FOR_APPROVAL' ||
    payloadStatus === 'AWAITING_APPROVAL';

  if (isIntercepted) {
    notifyMakerChecker(data);
  }

  if (!response.ok && response.status !== 202) {
    if (isMutableMethod(method) && typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('rosgrid:mutation-failed', { detail: data }));
    }
    throw new ApiError(response.status, response.statusText, data);
  }

  return {
    data,
    status: response.status,
    headers: response.headers,
    isMakerCheckerIntercepted: Boolean(isIntercepted),
  };
}

export const httpClient = {
  get<T = unknown>(url: string, options?: RequestOptions): Promise<ApiResponse<T>> {
    return request<T>(url, { ...options, method: 'GET' });
  },
  post<T = unknown>(
    url: string,
    body?: unknown,
    options?: RequestOptions,
  ): Promise<ApiResponse<T>> {
    const payload = body instanceof FormData ? body : JSON.stringify(body);
    return request<T>(url, { ...options, method: 'POST', body: payload });
  },
  put<T = unknown>(url: string, body?: unknown, options?: RequestOptions): Promise<ApiResponse<T>> {
    const payload = body instanceof FormData ? body : JSON.stringify(body);
    return request<T>(url, { ...options, method: 'PUT', body: payload });
  },
  patch<T = unknown>(
    url: string,
    body?: unknown,
    options?: RequestOptions,
  ): Promise<ApiResponse<T>> {
    const payload = body instanceof FormData ? body : JSON.stringify(body);
    return request<T>(url, { ...options, method: 'PATCH', body: payload });
  },
  delete<T = unknown>(url: string, options?: RequestOptions): Promise<ApiResponse<T>> {
    return request<T>(url, { ...options, method: 'DELETE' });
  },
};

export { request as fetchWithInterceptors, httpClient as http };
