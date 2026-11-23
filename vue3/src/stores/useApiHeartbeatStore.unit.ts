// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { setActivePinia, createPinia } from 'pinia';
import { useApiHeartbeatStore } from './useApiHeartbeatStore';

const API_HEALTH_EVENT = 'rosgrid:api-health-event';

describe('useApiHeartbeatStore — Monitoreo Ligero y Resiliente de API', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
  });

  afterEach(() => {
    vi.clearAllTimers();
  });

  it('inicializa con estado checking y métricas nulas', () => {
    const store = useApiHeartbeatStore();
    expect(store.status).toBe('checking');
    expect(store.latencyMs).toBeNull();
    expect(store.services).toBeNull();
    expect(store.isChecking).toBe(false);
  });

  it('marca estado online cuando /health responde 200 OK healthy', async () => {
    const store = useApiHeartbeatStore();

    global.fetch = vi.fn().mockResolvedValue({
      status: 200,
      ok: true,
      headers: new Headers({ 'content-type': 'application/json' }),
      json: async () => ({
        status: 'healthy',
        service: 'rosgrid-api',
        database: 'connected',
        redis: 'connected',
      }),
    });

    await store.checkHealth();

    expect(store.status).toBe('online');
    expect(store.isOnline).toBe(true);
    expect(store.isOffline).toBe(false);
    expect(store.services).toEqual({ database: 'connected', redis: 'connected' });
    expect(typeof store.latencyMs).toBe('number');
  });

  it('marca estado degraded cuando /health responde 200 pero status es unhealthy', async () => {
    const store = useApiHeartbeatStore();

    global.fetch = vi.fn().mockResolvedValue({
      status: 200,
      ok: true,
      headers: new Headers({ 'content-type': 'application/json' }),
      json: async () => ({
        status: 'unhealthy',
        database: 'connected',
        redis: 'disconnected',
      }),
    });

    await store.checkHealth();

    expect(store.status).toBe('degraded');
    expect(store.isDegraded).toBe(true);
  });

  it('marca estado degraded cuando /health responde 503 Service Unavailable', async () => {
    const store = useApiHeartbeatStore();

    global.fetch = vi.fn().mockResolvedValue({
      status: 503,
      ok: false,
      headers: new Headers({ 'content-type': 'application/json' }),
      json: async () => ({
        status: 'unhealthy',
        database: 'disconnected',
        redis: 'disconnected',
      }),
    });

    await store.checkHealth();

    expect(store.status).toBe('degraded');
    expect(store.isDegraded).toBe(true);
  });

  it('marca estado offline cuando fetch lanza un error de red o timeout', async () => {
    const store = useApiHeartbeatStore();

    global.fetch = vi.fn().mockRejectedValue(new Error('Failed to fetch / Connection refused'));

    await store.checkHealth();

    expect(store.status).toBe('offline');
    expect(store.isOffline).toBe(true);
    expect(store.latencyMs).toBeNull();
    expect(store.lastError).toContain('No se pudo conectar con el servidor');
  });

  it('captura limpiamente respuesta HTML inesperada sin romper con SyntaxError', async () => {
    const store = useApiHeartbeatStore();

    global.fetch = vi.fn().mockResolvedValue({
      status: 200,
      ok: true,
      headers: new Headers({ 'content-type': 'text/html; charset=utf-8' }),
      json: async () => {
        throw new Error('Unexpected token \'<\', "<!DOCTYPE "... is not valid JSON');
      },
    });

    await store.checkHealth();

    expect(store.status).toBe('offline');
    expect(store.lastError).toContain('Respuesta no válida');
  });

  it('diagnostica adecuadamente timeout por AbortError', async () => {
    const store = useApiHeartbeatStore();

    const abortError = new Error('The operation was aborted');
    abortError.name = 'AbortError';
    global.fetch = vi.fn().mockRejectedValue(abortError);

    await store.checkHealth();

    expect(store.status).toBe('offline');
    expect(store.lastError).toContain('Tiempo de espera agotado');
  });

  it('actualiza estado pasivamente al recibir evento rosgrid:api-health-event exitoso', () => {
    const store = useApiHeartbeatStore();

    const event = new CustomEvent(API_HEALTH_EVENT, {
      detail: { ok: true, status: 200, latencyMs: 16, url: '/api/v1/routers' },
    });

    store.handleApiActivity(event);

    expect(store.status).toBe('online');
    expect(store.latencyMs).toBe(16);
    expect(store.lastChecked).toBeInstanceOf(Date);
  });

  it('marca offline pasivamente al recibir evento de fallo de red (status: 0)', () => {
    const store = useApiHeartbeatStore();

    const event = new CustomEvent(API_HEALTH_EVENT, {
      detail: { ok: false, status: 0, latencyMs: null, url: '/api/v1/routers' },
    });

    store.handleApiActivity(event);

    expect(store.status).toBe('offline');
    expect(store.latencyMs).toBeNull();
  });

  it('inicia y detiene el monitoreo sin duplicar listeners', async () => {
    const store = useApiHeartbeatStore();
    global.fetch = vi.fn().mockResolvedValue({
      status: 200,
      ok: true,
      headers: new Headers({ 'content-type': 'application/json' }),
      json: async () => ({ status: 'healthy', database: 'connected', redis: 'connected' }),
    });

    store.startMonitoring(10000);
    expect(store.isChecking).toBe(true);

    await vi.waitFor(() => expect(store.isChecking).toBe(false));
    expect(store.status).toBe('online');

    // Simular actividad API activa con monitoreo encendido -> ejecuta resetIntervalTimer
    store.handleApiActivity(
      new CustomEvent(API_HEALTH_EVENT, {
        detail: { ok: true, status: 200, latencyMs: 12 },
      }),
    );
    expect(store.latencyMs).toBe(12);

    // Simular visibilitychange (oculta -> visible después de >45s)
    Object.defineProperty(document, 'hidden', { value: true, configurable: true });
    document.dispatchEvent(new Event('visibilitychange'));

    store.lastChecked = new Date(Date.now() - 60000);
    Object.defineProperty(document, 'hidden', { value: false, configurable: true });
    document.dispatchEvent(new Event('visibilitychange'));
    await vi.waitFor(() => expect(store.isChecking).toBe(false));

    store.stopMonitoring();
  });
});
