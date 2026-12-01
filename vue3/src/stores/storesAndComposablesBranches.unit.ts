// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { setActivePinia, createPinia } from 'pinia';
import { useApiHeartbeatStore } from './useApiHeartbeatStore';
import { useLayer2ColumnProfiles } from '@/composables/useLayer2ColumnProfiles';
import {
  useDiagnosticsCollector,
  captureVueAppError,
  clearDiagnosticsBuffer,
} from '@/composables/useDiagnosticsCollector';
import { http } from '@/api/httpClient';

const MIME_JSON = 'application/json';
const PATH_ARP = '/ip/arp';
const EV_HEALTH = 'rosgrid:api-health-event';
const HDR_CT = 'content-type';
const ST_DISC = 'disconnected';
const COL_ADDR = 'address';

describe('Stores y Composables — Cobertura de Ramas', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    clearDiagnosticsBuffer();
  });

  it('useApiHeartbeatStore — 404 fallback, 500, 503, BroadcastChannel y bordes', async () => {
    const bcInstances: Array<{
      onmessage: ((ev: MessageEvent) => void) | null;
      postMessage: ReturnType<typeof vi.fn>;
      close: ReturnType<typeof vi.fn>;
    }> = [];
    const MockBC = vi.fn().mockImplementation(() => {
      const ch = {
        onmessage: null as ((ev: MessageEvent) => void) | null,
        postMessage: vi.fn(),
        close: vi.fn(),
      };
      bcInstances.push(ch);
      return ch;
    });
    vi.stubGlobal('BroadcastChannel', MockBC);

    const store = useApiHeartbeatStore();

    // 404 en /api/v1/health?force=true -> fallback /health?force=true 200 OK
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({ status: 404, headers: new Headers() })
      .mockResolvedValueOnce({
        status: 200,
        headers: new Headers({ [HDR_CT]: MIME_JSON }),
        json: async () => ({ status: 'healthy' }),
      });
    vi.stubGlobal('fetch', fetchMock);

    await store.checkHealth(true);
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining('/health?force=true'),
      expect.anything(),
    );
    expect(store.status).toBe('online');

    // 503 con fallo al parsear JSON -> fallback disconnected
    fetchMock.mockResolvedValueOnce({
      status: 503,
      headers: new Headers({ [HDR_CT]: MIME_JSON }),
      json: async () => {
        throw new Error('Bad JSON');
      },
    });
    await store.checkHealth(true);
    expect(store.status).toBe('degraded');
    expect(store.services).toEqual({ database: ST_DISC, redis: ST_DISC });

    // HTTP 500 con JSON
    fetchMock.mockResolvedValueOnce({
      status: 500,
      statusText: 'Internal Server Error',
      headers: new Headers({ [HDR_CT]: MIME_JSON }),
    });
    await store.checkHealth(true);
    expect(store.status).toBe('offline');
    expect(store.lastError).toContain('500');

    // Sin content-type y error desconocido sin message
    fetchMock.mockResolvedValueOnce({ status: 200, headers: new Headers() });
    await store.checkHealth(true);
    expect(store.lastError).toContain('Respuesta no válida');

    fetchMock.mockRejectedValueOnce({});
    await store.checkHealth(true);
    expect(store.lastError).toContain('Error desconocido');

    // handleApiActivity bordes: sin detail, ok:true sin latencyMs, status: 500
    store.handleApiActivity(new CustomEvent(EV_HEALTH));
    store.handleApiActivity(new CustomEvent(EV_HEALTH, { detail: { ok: true } }));
    store.handleApiActivity(new CustomEvent(EV_HEALTH, { detail: { ok: false, status: 500 } }));

    // startMonitoring + BroadcastChannel onmessage + doble startMonitoring + stopMonitoring
    fetchMock.mockResolvedValue({
      status: 200,
      headers: new Headers({ [HDR_CT]: MIME_JSON }),
      json: async () => ({ status: 'healthy' }),
    });
    store.startMonitoring(5000);
    store.startMonitoring(5000);
    bcInstances.at(-1)?.onmessage?.({
      data: {
        status: 'degraded',
        latencyMs: 99,
        lastCheckedIso: '2026-01-01T00:00:00Z',
        services: { database: 'connected', redis: ST_DISC },
      },
    } as MessageEvent);
    expect(store.latencyMs).toBe(99);
    store.stopMonitoring();
  });

  it('useLayer2ColumnProfiles — fallback memoria y JSON inválido', () => {
    const profiles = useLayer2ColumnProfiles();

    // JSON inválido y no-array
    profiles.writeRawProfileForTesting(profiles.getStorageKey(PATH_ARP, 't1'), '{bad-json');
    expect(profiles.loadSavedColumns(PATH_ARP, 't1')).toEqual([]);
    profiles.writeRawProfileForTesting(profiles.getStorageKey(PATH_ARP, 't1'), '{"a":1}');
    expect(profiles.loadSavedColumns(PATH_ARP, 't1')).toEqual([]);

    // Simular localStorage lanzando excepciones (seguro ante Node 26 donde es undefined)
    const propStorage = 'localStorage';
    const origStorageDesc = Object.getOwnPropertyDescriptor(window, propStorage);
    const getItemMock = vi.fn(() => {
      throw new Error('Storage disabled');
    });
    const setItemMock = vi.fn(() => {
      throw new Error('Quota exceeded');
    });
    const removeItemMock = vi.fn(() => {
      throw new Error('Remove denied');
    });
    Object.defineProperty(window, propStorage, {
      value: {
        getItem: getItemMock,
        setItem: setItemMock,
        removeItem: removeItemMock,
      },
      configurable: true,
    });

    try {
      profiles.saveColumnProfile(PATH_ARP, [COL_ADDR, '', COL_ADDR, 'mac'], 't2');
      expect(profiles.hasSavedProfile(PATH_ARP, 't2')).toBe(true);
      expect(profiles.loadSavedColumns(PATH_ARP, 't2')).toEqual([COL_ADDR, 'mac']);
      profiles.clearColumnProfile(PATH_ARP, 't2');
      expect(profiles.hasSavedProfile(PATH_ARP, 't2')).toBe(false);
      expect(setItemMock).toHaveBeenCalled();
      expect(getItemMock).toHaveBeenCalled();
      expect(removeItemMock).toHaveBeenCalled();
    } finally {
      if (origStorageDesc) {
        Object.defineProperty(window, propStorage, origStorageDesc);
      } else {
        Reflect.deleteProperty(window, propStorage);
      }
    }
  });

  it('useDiagnosticsCollector — offline, 401, string/obj errors y window events', async () => {
    const postSpy = vi.spyOn(http, 'post').mockResolvedValue({
      status: 200,
      headers: new Headers(),
      data: { recorded: true, buffered_count: 1, forwarded_to_siem: false },
    } as never);

    const { uiDiagnosticBuffer } = useDiagnosticsCollector();
    expect(uiDiagnosticBuffer.value).toEqual([]);

    // Error string y error con status 401 (no debe enviar POST)
    captureVueAppError('String error');
    expect(postSpy).toHaveBeenCalledTimes(1);

    captureVueAppError({ status: 401 }, 'Auth');
    expect(postSpy).toHaveBeenCalledTimes(1);

    // Simular navegador offline
    Object.defineProperty(navigator, 'onLine', { value: false, configurable: true });
    captureVueAppError(new Error('Offline error'));
    expect(postSpy).toHaveBeenCalledTimes(1);
    Object.defineProperty(navigator, 'onLine', { value: true, configurable: true });

    // Eventos globales window: error en ruta auth (excluida) y unhandledrejection
    window.dispatchEvent(
      new ErrorEvent('error', {
        message: 'Auth chunk failed',
        filename: 'https://host/api/v1/auth/refresh',
      }),
    );
    expect(postSpy).toHaveBeenCalledTimes(1);

    const rejEv = new Event('unhandledrejection');
    Object.defineProperty(rejEv, 'reason', { value: 'Promise string reject' });
    window.dispatchEvent(rejEv);
    expect(postSpy).toHaveBeenCalledTimes(2);
  });
});
