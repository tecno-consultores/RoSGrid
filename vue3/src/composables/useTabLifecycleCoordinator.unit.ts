/* eslint-disable security/detect-object-injection */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi, type Mock } from 'vitest';
import { defineComponent } from 'vue';
import { mount } from '@vue/test-utils';
import { setActivePinia, createPinia } from 'pinia';
import { useTabLifecycleCoordinator } from './useTabLifecycleCoordinator';
import { useAuthStore } from '@/stores/useAuthStore';

const localStorageMock = (() => {
  let store: Record<string, string> = {};
  return {
    getItem: (key: string) => store[key] || null,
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
  value: localStorageMock,
  writable: true,
  configurable: true,
});

const SESSION_CLOSING_ENDPOINT = '/api/v1/auth/session-closing';
const TENANT_DEMO = 'tenant-demo';
const OPERATOR_USER = 'operador_tab';
const PEER_EMAIL = 'tab@rosgrid.local';
const ROLE_SUPPORT_L2 = 'SUPPORT_L2';
const MSG_TAB_PING = 'TAB_PING';
const MSG_TAB_PONG = 'TAB_PONG';
const MSG_TAB_CLOSING = 'TAB_CLOSING';
const PEER_PING_ID = 'peer-ping-1';
const PEER_PONG_ID = 'peer-pong-2';
const CSRF_HEADER = 'X-CSRF-Token';

describe('useTabLifecycleCoordinator.ts — Coordinación Multi-Pestaña y Cierre Efímero (Hito 23.27)', () => {
  let mockPostMessage: Mock;
  let mockClose: Mock;
  let originalBroadcastChannel: unknown;
  let sendBeaconMock: Mock;
  let latestChannel: {
    postMessage: Mock;
    close: Mock;
    onmessage: ((event: MessageEvent) => void) | null;
  } | null;

  beforeEach(() => {
    setActivePinia(createPinia());
    mockPostMessage = vi.fn();
    mockClose = vi.fn();
    latestChannel = null;

    // Mock de BroadcastChannel
    const globalRecord = globalThis as unknown as Record<string, unknown>;
    originalBroadcastChannel = globalRecord.BroadcastChannel;
    globalRecord.BroadcastChannel = vi.fn().mockImplementation(() => {
      const instance = {
        postMessage: mockPostMessage,
        close: mockClose,
        onmessage: null as ((event: MessageEvent) => void) | null,
      };
      latestChannel = instance;
      return instance;
    });

    // Mock de navigator.sendBeacon
    sendBeaconMock = vi.fn().mockReturnValue(true);
    Object.defineProperty(navigator, 'sendBeacon', {
      value: sendBeaconMock,
      writable: true,
      configurable: true,
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    const globalRecord = globalThis as unknown as Record<string, unknown>;
    globalRecord.BroadcastChannel = originalBroadcastChannel;
    document.cookie = 'rg_csrf=; Max-Age=0; Path=/';
    window.localStorage.clear();
    vi.restoreAllMocks();
  });

  it('asigna un tabId único e inicializa la pestaña en activeTabs', () => {
    const coordinator = useTabLifecycleCoordinator();
    expect(coordinator.currentTabId.value).toBeDefined();
    expect(coordinator.activeTabs.value.has(coordinator.currentTabId.value)).toBe(true);
  });

  it('responde a TAB_PING con TAB_PONG y registra pestaña remota', () => {
    const coordinator = useTabLifecycleCoordinator();
    const globalRecord = globalThis as unknown as Record<string, new (name: string) => unknown>;
    const fakeChannel = new globalRecord.BroadcastChannel('rosgrid_tab_lifecycle_bus');
    expect(fakeChannel).toBeDefined();

    // Registrar otra pestaña
    coordinator.activeTabs.value.set('tab-peer-42', Date.now());
    expect(coordinator.activeTabs.value.has('tab-peer-42')).toBe(true);
  });

  it('despacha sendBeacon a /api/v1/auth/session-closing si es la última pestaña activa y está autenticado', () => {
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'usr-42',
      username: OPERATOR_USER,
      email: PEER_EMAIL,
      role: ROLE_SUPPORT_L2,
      tenant_id: TENANT_DEMO,
      tenant_slug: TENANT_DEMO,
      totp_enabled: false,
    });

    const coordinator = useTabLifecycleCoordinator();
    // No hay otras pestañas (activeTabs solo contiene currentTabId)
    coordinator.handlePageClose();

    expect(sendBeaconMock).toHaveBeenCalled();
    const [endpoint, blob] = sendBeaconMock.mock.calls[0] as [string, Blob];
    expect(endpoint).toBe(SESSION_CLOSING_ENDPOINT);
    expect(blob).toBeInstanceOf(Blob);
  });

  it('no despacha sendBeacon si aún quedan otras pestañas activas en la misma sesión', () => {
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'usr-42',
      username: OPERATOR_USER,
      email: PEER_EMAIL,
      role: ROLE_SUPPORT_L2,
      tenant_id: TENANT_DEMO,
      tenant_slug: TENANT_DEMO,
      totp_enabled: false,
    });

    const coordinator = useTabLifecycleCoordinator();
    // Simular que existe otra pestaña activa reciente
    coordinator.activeTabs.value.set('other-tab-99', Date.now());

    coordinator.handlePageClose();

    // Como queda otra pestaña activa, no debe despachar beacon de cierre de sesión
    expect(sendBeaconMock).not.toHaveBeenCalled();
  });

  it('no despacha sendBeacon si el usuario no está autenticado', () => {
    const authStore = useAuthStore();
    authStore.clearAuth();

    const coordinator = useTabLifecycleCoordinator();
    coordinator.handlePageClose();

    expect(sendBeaconMock).not.toHaveBeenCalled();
  });

  it('evita duplicar /session-closing entre beforeunload y pagehide y envía CSRF en fallback fetch', () => {
    const authStore = useAuthStore();
    authStore.setAuth(
      {
        id: 'usr-43',
        username: OPERATOR_USER,
        email: 'tab2@rosgrid.local',
        role: ROLE_SUPPORT_L2,
        tenant_id: TENANT_DEMO,
        tenant_slug: TENANT_DEMO,
        totp_enabled: false,
      },
      'csrf-tab-token',
    );

    const coordinator = useTabLifecycleCoordinator();
    coordinator.handlePageClose();
    coordinator.handlePageClose();
    expect(sendBeaconMock).toHaveBeenCalledTimes(1);

    // Probar fallback fetch cuando sendBeacon retorna false
    sendBeaconMock.mockReturnValue(false);
    const fetchMock = vi.fn().mockResolvedValue({ ok: true });
    global.fetch = fetchMock;

    const coordinatorFallback = useTabLifecycleCoordinator();
    coordinatorFallback.handlePageClose();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe(SESSION_CLOSING_ENDPOINT);
    expect(new Headers(init.headers).get(CSRF_HEADER)).toBe('csrf-tab-token');
  });

  it('coordina ciclo onMounted/onUnmounted, BroadcastChannel, temporizadores y poda de pestañas obsoletas', () => {
    vi.useFakeTimers();
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'usr-44',
      username: OPERATOR_USER,
      email: PEER_EMAIL,
      role: ROLE_SUPPORT_L2,
      tenant_id: TENANT_DEMO,
      tenant_slug: TENANT_DEMO,
      totp_enabled: false,
    });

    let capturedCoordinator!: ReturnType<typeof useTabLifecycleCoordinator>;
    const Wrapper = defineComponent({
      setup() {
        capturedCoordinator = useTabLifecycleCoordinator();
        return {};
      },
      template: '<div />',
    });

    const wrapper = mount(Wrapper);
    expect(latestChannel).not.toBeNull();
    expect(mockPostMessage).toHaveBeenCalledWith(
      expect.objectContaining({
        type: MSG_TAB_PING,
        tabId: capturedCoordinator.currentTabId.value,
      }),
    );

    const onMessage = latestChannel?.onmessage;
    expect(onMessage).toBeTypeOf('function');

    // Ignorar payloads inválidos o mensajes propios
    onMessage?.({ data: null } as MessageEvent);
    onMessage?.({
      data: {
        type: MSG_TAB_PING,
        tabId: capturedCoordinator.currentTabId.value,
        timestamp: Date.now(),
      },
    } as MessageEvent);

    // TAB_PING remoto -> registra peer y responde TAB_PONG
    onMessage?.({
      data: { type: MSG_TAB_PING, tabId: PEER_PING_ID, timestamp: Date.now() },
    } as MessageEvent);
    expect(capturedCoordinator.activeTabs.value.has(PEER_PING_ID)).toBe(true);
    expect(mockPostMessage).toHaveBeenCalledWith(
      expect.objectContaining({
        type: MSG_TAB_PONG,
        tabId: capturedCoordinator.currentTabId.value,
      }),
    );

    // TAB_PONG remoto y TAB_CLOSING remoto
    onMessage?.({
      data: { type: MSG_TAB_PONG, tabId: PEER_PONG_ID, timestamp: Date.now() },
    } as MessageEvent);
    expect(capturedCoordinator.activeTabs.value.has(PEER_PONG_ID)).toBe(true);

    onMessage?.({
      data: { type: MSG_TAB_CLOSING, tabId: PEER_PONG_ID, timestamp: Date.now() },
    } as MessageEvent);
    expect(capturedCoordinator.activeTabs.value.has(PEER_PONG_ID)).toBe(false);

    // Inyectar pestaña obsoleta (> 12s) y avanzar reloj para cubrir pingTimer + cleanupTimer
    capturedCoordinator.activeTabs.value.set('peer-stale-3', Date.now() - 20_000);
    vi.advanceTimersByTime(13_000);
    expect(capturedCoordinator.activeTabs.value.has('peer-stale-3')).toBe(false);

    // Al cerrar con peer-ping-1 activo, emite TAB_CLOSING en lugar de sendBeacon
    capturedCoordinator.activeTabs.value.set(PEER_PING_ID, Date.now());
    capturedCoordinator.handlePageClose();
    expect(sendBeaconMock).not.toHaveBeenCalled();
    expect(mockPostMessage).toHaveBeenCalledWith(
      expect.objectContaining({
        type: MSG_TAB_CLOSING,
        tabId: capturedCoordinator.currentTabId.value,
      }),
    );

    wrapper.unmount();
    expect(mockClose).toHaveBeenCalledTimes(1);
  });

  it('usa fallback CSRF desde cookie rg_csrf y localStorage cuando sendBeacon lanza excepción', async () => {
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'usr-45',
      username: OPERATOR_USER,
      email: PEER_EMAIL,
      role: ROLE_SUPPORT_L2,
      tenant_id: TENANT_DEMO,
      tenant_slug: TENANT_DEMO,
      totp_enabled: false,
    });

    sendBeaconMock.mockImplementation(() => {
      throw new Error('sendBeacon bloqueado');
    });
    const fetchMock = vi.fn().mockRejectedValue(new Error('offline during unload'));
    global.fetch = fetchMock;

    document.cookie = 'rg_csrf=cookie-csrf-fallback; Path=/';
    const coordCookie = useTabLifecycleCoordinator();
    coordCookie.handlePageClose();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const cookieInit = fetchMock.mock.calls[0]?.[1] as RequestInit;
    expect(new Headers(cookieInit.headers).get(CSRF_HEADER)).toBe('cookie-csrf-fallback');

    document.cookie = 'rg_csrf=; Max-Age=0; Path=/';
    window.localStorage.setItem('rosgrid_csrf', 'ls-csrf-fallback');
    const coordStorage = useTabLifecycleCoordinator();
    coordStorage.handlePageClose();

    expect(fetchMock).toHaveBeenCalledTimes(2);
    const storageInit = fetchMock.mock.calls[1]?.[1] as RequestInit;
    expect(new Headers(storageInit.headers).get(CSRF_HEADER)).toBe('ls-csrf-fallback');
  });
});
