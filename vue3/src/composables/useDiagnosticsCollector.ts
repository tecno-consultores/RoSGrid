/* eslint-disable sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { ref } from 'vue';
import { http } from '@/api/httpClient';

export type DiagnosticEventCategory =
  | 'HTTP_ERROR'
  | 'VUE_EXCEPTION'
  | 'UNHANDLED_REJECTION'
  | 'API_LATENCY'
  | 'MANUAL_NOTE';

export interface UiDiagnosticEventItem {
  timestamp: string;
  category: DiagnosticEventCategory;
  message: string;
  route: string;
  status_code?: number | null;
  url?: string | null;
  latency_ms?: number | null;
}

export interface UiErrorTelemetryRecordResponse {
  recorded: boolean;
  buffered_count: number;
  forwarded_to_siem: boolean;
}

const MAX_RING_BUFFER_ITEMS = 100;
const uiDiagnosticBuffer = ref<UiDiagnosticEventItem[]>([]);
let listenersAttached = false;

function isNavigatorOffline(): boolean {
  return typeof navigator !== 'undefined' && navigator.onLine === false;
}

function shouldPostTelemetry(statusCode?: number | null, urlStr?: string | null): boolean {
  const isSilentStatus = statusCode === 0 || statusCode === 401;
  const isExcludedUrl = Boolean(
    urlStr &&
      (urlStr.includes('/api/v1/auth/') || urlStr.includes('/api/v1/system/diagnostics/ui-error')),
  );
  return !isNavigatorOffline() && !isSilentStatus && !isExcludedUrl;
}

function postTelemetrySilently(entry: UiDiagnosticEventItem): void {
  http
    .post('/api/v1/system/diagnostics/ui-error', entry, { skipAuthRefresh: true })
    .catch(() => {});
}

export function pushDiagnosticEvent(
  event: Omit<UiDiagnosticEventItem, 'timestamp' | 'route'> & { route?: string },
): UiDiagnosticEventItem {
  const currentRoute =
    event.route || (typeof window !== 'undefined' ? window.location.pathname : '/');
  const entry: UiDiagnosticEventItem = {
    timestamp: new Date().toISOString(),
    category: event.category,
    message: String(event.message || 'Unknown UI diagnostic event').slice(0, 1000),
    route: currentRoute,
    status_code: event.status_code ?? null,
    url: event.url ?? null,
    latency_ms: event.latency_ms ?? null,
  };
  uiDiagnosticBuffer.value = [entry, ...uiDiagnosticBuffer.value].slice(0, MAX_RING_BUFFER_ITEMS);
  return entry;
}

export function clearDiagnosticsBuffer(): void {
  uiDiagnosticBuffer.value = [];
}

export function captureVueAppError(err: unknown, info?: string): UiDiagnosticEventItem {
  const baseMessage =
    err instanceof Error
      ? err.message
      : typeof err === 'string'
        ? err
        : 'Unexpected Vue application error';
  const fullMessage = info ? `${baseMessage} [${info}]` : baseMessage;
  const statusCode = (err as { status?: number } | null)?.status ?? null;
  const entry = pushDiagnosticEvent({
    category: 'VUE_EXCEPTION',
    message: fullMessage,
    status_code: statusCode,
  });
  if (shouldPostTelemetry(statusCode, null)) {
    postTelemetrySilently(entry);
  }
  return entry;
}

function attachGlobalDiagnosticListeners(): void {
  if (listenersAttached || typeof window === 'undefined') {
    return;
  }
  listenersAttached = true;

  window.addEventListener('rosgrid:api-health-event', (evt: Event) => {
    const custom = evt as CustomEvent<{
      ok: boolean;
      status?: number;
      latencyMs?: number;
      url?: string;
    }>;
    const detail = custom.detail;
    const urlStr = String(detail?.url || '');
    if (detail && !detail.ok && !urlStr.includes('/api/v1/system/diagnostics/ui-error')) {
      const statusCode = detail.status ?? 0;
      const entry = pushDiagnosticEvent({
        category: 'HTTP_ERROR',
        message: `HTTP ${statusCode} en ${detail.url ?? '/api'}`,
        status_code: statusCode,
        url: detail.url ?? null,
        latency_ms: detail.latencyMs ?? null,
      });
      if (shouldPostTelemetry(statusCode, urlStr)) {
        postTelemetrySilently(entry);
      }
    }
  });

  window.addEventListener('error', (evt: ErrorEvent) => {
    if (evt?.message) {
      const entry = pushDiagnosticEvent({
        category: 'VUE_EXCEPTION',
        message: evt.message,
        url: evt.filename || null,
      });
      if (shouldPostTelemetry(null, evt.filename)) {
        postTelemetrySilently(entry);
      }
    }
  });

  window.addEventListener('unhandledrejection', (evt: PromiseRejectionEvent) => {
    const reason = evt?.reason;
    const message =
      reason instanceof Error
        ? reason.message
        : typeof reason === 'string'
          ? reason
          : 'Unhandled promise rejection';
    const statusCode = (reason as { status?: number } | null)?.status ?? null;
    const entry = pushDiagnosticEvent({
      category: 'UNHANDLED_REJECTION',
      message,
      status_code: statusCode,
    });
    if (shouldPostTelemetry(statusCode, null)) {
      postTelemetrySilently(entry);
    }
  });
}

export function useDiagnosticsCollector() {
  attachGlobalDiagnosticListeners();

  function clearDiagnosticBuffer() {
    clearDiagnosticsBuffer();
  }

  async function reportDiagnosticEventToBackend(item: UiDiagnosticEventItem) {
    const res = await http.post<UiErrorTelemetryRecordResponse>(
      '/api/v1/system/diagnostics/ui-error',
      item,
    );
    return res.data;
  }

  return {
    uiDiagnosticBuffer,
    pushDiagnosticEvent,
    clearDiagnosticBuffer,
    reportDiagnosticEventToBackend,
  };
}
