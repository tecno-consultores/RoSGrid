// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { setActivePinia, createPinia } from 'pinia';
import { useNocEventsStore } from './useNocEventsStore';
import { useAuthStore } from './useAuthStore';
import { http } from '@/api/httpClient';
import type { UserInfo } from '@/types';

const WS_TEST_URL = 'ws://localhost:8000/ws/v1/tenant/events';
const EVT_SESSION_KILLED = 'SESSION_KILLED';
const EVT_TENANT_SWITCHED = 'rosgrid:tenant-switched';
const EVT_SESSION_EXPIRED = 'rosgrid:session-expired';
const EVT_DEVICE_STATUS = 'rosgrid:device-status-changed';
const EVT_MAKER_CHECKER = 'rosgrid:maker-checker-updated';
const EVT_MC_RESOLVED = 'MAKER_CHECKER_RESOLVED';
const EVT_DEV_CHANGED = 'DEVICE_STATUS_CHANGED';
const SWITCH_KILLED_BY = 'SUPERADMIN_TENANT_SWITCH';
const DEFAULT_KILL_REASON = 'Sesión finalizada por el Administrador';
const AUDIT_LOGS_URL = '/api/v1/audit/logs';
const STR_CRYPTO = 'crypto';
const STR_WEBSOCKET = 'WebSocket';
const STR_OUTAGE = 'ROUTER_OUTAGE';
const STR_LOGIN_OK = 'LOGIN_SUCCESSFUL';
const UID_100 = 'uid-100';
const METH_RANDOM = 'random';
const SEV_WARNING = 'WARNING';
const UUID_FIXED = 'uuid-exact-0001';
const EVT_PING_OK = 'PING_OK';
const FALLBACK_EVT_ID = 'evt-1700000000123-4fzzzxkx';
const DEV_FLAT_ID = 'dev-flat-1';
const STATUS_OFFLINE = 'OFFLINE';
const ROUTER_FLAT = 'r-flat';
const ONT_9 = 'ONT-9';
const TS_SAMPLE = '2026-11-29T10:00:00Z';
const SID_MINE = 'sid-mine';
const SID_ANY = 'sid-any';
const REASON_BY_P = 'Revocado por p';
const REASON_BY_ROOT = 'Revocado por raiz';

const sampleUser: UserInfo = {
  id: UID_100,
  username: 'noc_op',
  email: 'noc@rosgrid.local',
  role: 'TENANT_ADMIN',
  tenant_id: 'tid-10',
  tenant_slug: 'corp',
  totp_enabled: true,
};

class ControlledWebSocket {
  static instances: ControlledWebSocket[] = [];
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;

  public readyState = 0;
  public onopen: (() => void) | null = null;
  public onmessage: ((event: MessageEvent) => void) | null = null;
  public onclose: ((ev?: CloseEvent) => void) | null = null;
  public onerror: (() => void) | null = null;
  public closeCalls = 0;

  constructor(public url: string) {
    ControlledWebSocket.instances.push(this);
  }

  public emitOpen(): void {
    this.readyState = ControlledWebSocket.OPEN;
    this.onopen?.();
  }

  public close(): void {
    this.closeCalls += 1;
    this.readyState = ControlledWebSocket.CLOSED;
    this.onclose?.({ code: 1000 } as CloseEvent);
  }
}

type WindowListenerEntry = { type: string; listener: EventListenerOrEventListenerObject };

describe('useNocEventsStore — Cobertura Quirúrgica Stryker (Track B)', () => {
  const registeredListeners: WindowListenerEntry[] = [];
  const origAddListener = window.addEventListener.bind(window);
  const originalCrypto = globalThis.crypto;

  beforeEach(() => {
    setActivePinia(createPinia());
    ControlledWebSocket.instances = [];
    vi.useFakeTimers();
    vi.stubGlobal(STR_WEBSOCKET, ControlledWebSocket);
    vi.spyOn(window, 'addEventListener').mockImplementation(
      (type: string, listener: EventListenerOrEventListenerObject, opts?: unknown) => {
        if (type === EVT_TENANT_SWITCHED || type === EVT_SESSION_EXPIRED) {
          registeredListeners.push({ type, listener });
        }
        origAddListener(type, listener, opts as boolean | AddEventListenerOptions | undefined);
      },
    );
  });

  afterEach(() => {
    for (const entry of registeredListeners) {
      window.removeEventListener(entry.type, entry.listener);
    }
    registeredListeners.length = 0;
    vi.stubGlobal(STR_CRYPTO, originalCrypto);
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it('genera ID con randomUUID, getRandomValues hex y Math.random sin crypto', () => {
    const store = useNocEventsStore();
    vi.stubGlobal(STR_CRYPTO, {
      randomUUID: () => UUID_FIXED,
    });
    store.handleIncomingEvent(JSON.stringify({ type: EVT_PING_OK }));
    expect(store.recentEvents.at(0)?.id).toBe(UUID_FIXED);
    expect(store.recentEvents.at(0)?.eventName).toBe(EVT_PING_OK);

    vi.stubGlobal(STR_CRYPTO, {
      getRandomValues: (arr: Uint8Array) => {
        for (let i = 0; i < arr.length; i += 1) {
          arr.set([i === 0 ? 0 : i === 1 ? 15 : 255], i);
        }
        return arr;
      },
    });
    store.handleIncomingEvent(JSON.stringify({}));
    const hexId = store.recentEvents.at(0)?.id || '';
    expect(hexId).toBe(`000f${'ff'.repeat(14)}`);
    expect(store.recentEvents.at(0)?.eventName).toBe('UNKNOWN');
    expect(store.recentEvents.at(0)?.severity).toBe('INFO');
    expect(store.recentEvents.at(0)?.message).toBe('Evento de red: UNKNOWN');
    expect(store.recentEvents.at(0)?.timestampIso).toMatch(/^\d{4}-\d{2}-\d{2}T/);

    vi.setSystemTime(1700000000123);
    vi.spyOn(Math, METH_RANDOM).mockReturnValue(0.1234567890123);
    vi.stubGlobal(STR_CRYPTO, {});
    store.handleIncomingEvent(JSON.stringify({ event: 'NO_TLS_EVT' }));
    expect(store.recentEvents.at(0)?.id).toBe(FALLBACK_EVT_ID);

    vi.stubGlobal(STR_CRYPTO, undefined);
    store.handleIncomingEvent(JSON.stringify({ event: 'NO_CRYPTO_EVT' }));
    expect(store.recentEvents.at(0)?.id).toBe(FALLBACK_EVT_ID);
  });

  it('procesa DEVICE_STATUS_CHANGED plano y eventos WARNING/CRITICAL con tope de 100', () => {
    const store = useNocEventsStore();
    const dispatched: CustomEvent[] = [];
    const onDev = (ev: Event) => dispatched.push(ev as CustomEvent);
    origAddListener(EVT_DEVICE_STATUS, onDev);

    store.handleIncomingEvent(
      JSON.stringify({
        event_name: EVT_DEV_CHANGED,
        device_id: DEV_FLAT_ID,
        status: STATUS_OFFLINE,
        router_id: ROUTER_FLAT,
        endpoint_identifier: ONT_9,
        last_seen_at: TS_SAMPLE,
      }),
    );

    expect(store.lastDeviceStatusEvent).toEqual({
      deviceId: DEV_FLAT_ID,
      status: STATUS_OFFLINE,
      routerId: ROUTER_FLAT,
      endpointIdentifier: ONT_9,
      lastSeenAt: TS_SAMPLE,
    });
    expect(dispatched).toHaveLength(1);
    expect(dispatched.at(0)?.detail).toEqual(store.lastDeviceStatusEvent);
    window.removeEventListener(EVT_DEVICE_STATUS, onDev);

    store.handleIncomingEvent(JSON.stringify({ event_name: 'WARN_ONLY', severity: SEV_WARNING }));
    expect(store.activeAlertsCount).toBe(1);

    for (let i = 0; i < 105; i += 1) {
      store.handleIncomingEvent(JSON.stringify({ id: `ev-${i}`, event_name: 'BULK_EVT' }));
    }
    expect(store.recentEvents).toHaveLength(100);
    expect(store.recentEvents.at(0)?.id).toBe('ev-104');
    expect(store.recentEvents.at(-1)?.id).toBe('ev-5');
  });

  it('evalúa matriz completa de SESSION_KILLED (anidado, switch, sid, uid y fallback)', () => {
    const store = useNocEventsStore();
    const authStore = useAuthStore();
    const killSpy = vi.spyOn(authStore, 'forceKillSwitchLogout').mockImplementation(() => {});

    // 1. payload.payload con SUPERADMIN_TENANT_SWITCH -> ignorado
    store.handleIncomingEvent(
      JSON.stringify({
        event_name: EVT_SESSION_KILLED,
        payload: { killed_by: SWITCH_KILLED_BY },
      }),
    );
    expect(killSpy).not.toHaveBeenCalled();

    // 2. targetSid coincide con authStore.sessionId -> usa razón por defecto
    authStore.setAuth(sampleUser, 'csrf-1', SID_MINE);
    store.handleIncomingEvent(
      JSON.stringify({
        event_name: EVT_SESSION_KILLED,
        payload: { target_session_id: SID_MINE },
      }),
    );
    expect(killSpy).toHaveBeenCalledTimes(1);
    expect(killSpy).toHaveBeenLastCalledWith(DEFAULT_KILL_REASON);
    expect(store.recentEvents).toHaveLength(0);

    // 3. payload no-objeto cae a raíz, targetSid distinto -> ignorado
    store.handleIncomingEvent(
      JSON.stringify({
        event_name: EVT_SESSION_KILLED,
        payload: 'scalar',
        target_session_id: 'sid-other',
      }),
    );
    expect(killSpy).toHaveBeenCalledTimes(1);

    // 4. Sin targetSid, targetUid distinto -> ignorado; coincidente -> logout con p.reason
    store.handleIncomingEvent(
      JSON.stringify({ event_name: EVT_SESSION_KILLED, target_user_id: 'uid-999' }),
    );
    expect(killSpy).toHaveBeenCalledTimes(1);

    store.handleIncomingEvent(
      JSON.stringify({
        event_name: EVT_SESSION_KILLED,
        payload: { target_user_id: UID_100, reason: REASON_BY_P },
      }),
    );
    expect(killSpy).toHaveBeenCalledTimes(2);
    expect(killSpy).toHaveBeenLastCalledWith(REASON_BY_P);

    // 5. targetSid presente sin authStore.sessionId: uid distinto ignorado, uid igual dispara
    authStore.setAuth(sampleUser, 'csrf-2', null);
    authStore.sessionId = null;
    store.handleIncomingEvent(
      JSON.stringify({
        event_name: EVT_SESSION_KILLED,
        target_session_id: SID_ANY,
        target_user_id: 'uid-other',
      }),
    );
    expect(killSpy).toHaveBeenCalledTimes(2);

    store.handleIncomingEvent(
      JSON.stringify({
        event_name: EVT_SESSION_KILLED,
        target_session_id: SID_ANY,
        target_user_id: UID_100,
        reason: REASON_BY_ROOT,
      }),
    );
    expect(killSpy).toHaveBeenCalledTimes(3);
    expect(killSpy).toHaveBeenLastCalledWith(REASON_BY_ROOT);
  });

  it('limita MAKER_CHECKER_RESOLVED a mínimo 0 y emite detalle exacto en evento', () => {
    const store = useNocEventsStore();
    const mcEvents: CustomEvent[] = [];
    const onMc = (ev: Event) => mcEvents.push(ev as CustomEvent);
    origAddListener(EVT_MAKER_CHECKER, onMc);

    store.handleIncomingEvent(JSON.stringify({ event_name: EVT_MC_RESOLVED, req_id: 'r0' }));
    expect(store.pendingApprovalsCount).toBe(0);
    expect(mcEvents.at(0)?.detail).toEqual({ event_name: EVT_MC_RESOLVED, req_id: 'r0' });

    store.setPendingApprovalsCount(2);
    store.handleIncomingEvent(JSON.stringify({ event_name: EVT_MC_RESOLVED, req_id: 'r1' }));
    expect(store.pendingApprovalsCount).toBe(1);
    window.removeEventListener(EVT_MAKER_CHECKER, onMc);
  });

  it('cubre ciclo WebSocket, cierres 4401/4403, backoff exponencial y tope 6', () => {
    const store = useNocEventsStore();
    const authStore = useAuthStore();
    const revokeSpy = vi.spyOn(authStore, 'handleSessionRevoked').mockImplementation(() => {});
    vi.spyOn(Math, METH_RANDOM).mockReturnValue(0);

    // Conectar sin wsUrl usa resolveWsUrl('/ws/v1/tenant/events')
    store.connectEventsWebSocket();
    expect(ControlledWebSocket.instances).toHaveLength(1);
    expect(ControlledWebSocket.instances.at(0)?.url).toContain('/ws/v1/tenant/events');

    // Guard en estado CONNECTING evita segundo socket
    store.connectEventsWebSocket(WS_TEST_URL);
    expect(ControlledWebSocket.instances).toHaveLength(1);

    // Cierre 4403 revoca sesión sin programar reconexión
    ControlledWebSocket.instances.at(0)?.onclose?.({ code: 4403 } as CloseEvent);
    expect(revokeSpy).toHaveBeenCalledWith(EVT_SESSION_KILLED);
    vi.advanceTimersByTime(60000);
    expect(ControlledWebSocket.instances).toHaveLength(1);

    // Cierre sin autenticación tampoco reconecta
    store.connectEventsWebSocket(WS_TEST_URL);
    ControlledWebSocket.instances.at(-1)?.emitOpen();
    expect(store.isConnected).toBe(true);
    ControlledWebSocket.instances.at(-1)?.onclose?.({ code: 1006 } as CloseEvent);
    expect(store.isConnected).toBe(false);
    vi.advanceTimersByTime(60000);
    expect(ControlledWebSocket.instances).toHaveLength(2);

    // Con autenticación verifica backoff exacto: 1s, 2s, 4s, 8s, 16s, 30s, 30s
    authStore.setAuth(sampleUser, 'csrf-ws', 'sid-ws');
    store.connectEventsWebSocket(WS_TEST_URL);
    const expectedDelays = [1000, 2000, 4000, 8000, 16000, 30000, 30000];
    for (const delay of expectedDelays) {
      const beforeCount = ControlledWebSocket.instances.length;
      ControlledWebSocket.instances.at(-1)?.onclose?.({ code: 1006 } as CloseEvent);
      vi.advanceTimersByTime(delay - 1);
      expect(ControlledWebSocket.instances).toHaveLength(beforeCount);
      vi.advanceTimersByTime(1);
      expect(ControlledWebSocket.instances).toHaveLength(beforeCount + 1);
    }

    // onopen reinicia reconnectAttempts a 0 (siguiente backoff vuelve a 1000ms)
    ControlledWebSocket.instances.at(-1)?.emitOpen();
    const afterOpenCount = ControlledWebSocket.instances.length;
    ControlledWebSocket.instances.at(-1)?.onclose?.({ code: 1006 } as CloseEvent);
    vi.advanceTimersByTime(1000);
    expect(ControlledWebSocket.instances).toHaveLength(afterOpenCount + 1);

    // Reemplazo de reconnectTimer si llegan dos cierres y anulación de onclose en disconnect
    const lastSock = ControlledWebSocket.instances.at(-1);
    lastSock?.onclose?.({ code: 1006 } as CloseEvent);
    lastSock?.onclose?.({ code: 1006 } as CloseEvent);
    store.disconnectEventsWebSocket();
    vi.advanceTimersByTime(60000);
    expect(ControlledWebSocket.instances).toHaveLength(afterOpenCount + 1);

    // disconnectEventsWebSocket sobre socket vivo anula onclose y cierra una vez
    store.connectEventsWebSocket(WS_TEST_URL);
    const liveSock = ControlledWebSocket.instances.at(-1);
    liveSock?.emitOpen();
    expect(store.isConnected).toBe(true);
    store.disconnectEventsWebSocket();
    expect(liveSock?.onclose).toBeNull();
    expect(liveSock?.closeCalls).toBe(1);
    expect(store.isConnected).toBe(false);
    vi.advanceTimersByTime(60000);
    expect(ControlledWebSocket.instances).toHaveLength(afterOpenCount + 2);
  });

  it('aplica jitter positivo en reconexión y limpia socket en onerror', () => {
    const store = useNocEventsStore();
    const authStore = useAuthStore();
    authStore.setAuth(sampleUser, 'csrf-jit', 'sid-jit');
    vi.spyOn(Math, METH_RANDOM).mockReturnValue(0.5);

    store.connectEventsWebSocket(WS_TEST_URL);
    const first = ControlledWebSocket.instances.at(0);
    first?.onerror?.();
    expect(first?.closeCalls).toBe(1);
    expect(store.isConnected).toBe(false);

    vi.advanceTimersByTime(1249);
    expect(ControlledWebSocket.instances).toHaveLength(1);
    vi.advanceTimersByTime(1);
    expect(ControlledWebSocket.instances).toHaveLength(2);
    store.disconnectEventsWebSocket();
  });

  it('cubre fetchRecentAuditLogs: slice 20, force, status 399 vs 400 e id=0', async () => {
    const store = useNocEventsStore();
    const logActions = [undefined, STR_OUTAGE, STR_LOGIN_OK];
    const bulkLogs = Array.from({ length: 25 }, (_, idx) => ({
      id: idx,
      event_action: idx < 3 ? logActions.at(idx) : 'TASK_FAILED',
      status_code: idx === 2 ? 399 : 200,
      actor_username: 'op',
    }));

    const getSpy = vi
      .spyOn(http, 'get')
      .mockResolvedValueOnce({ status: 200, headers: new Headers(), data: bulkLogs })
      .mockResolvedValueOnce({ status: 200, headers: new Headers(), data: {} })
      .mockResolvedValueOnce({
        status: 200,
        headers: new Headers(),
        data: {
          items: [
            { id: 0, event_action: STR_LOGIN_OK, status_code: 400 },
            { event_action: STR_LOGIN_OK, status_code: 399 },
          ],
        },
      });

    await store.fetchRecentAuditLogs();
    expect(getSpy).toHaveBeenCalledWith(AUDIT_LOGS_URL);
    expect(store.recentEvents).toHaveLength(20);
    expect(store.recentEvents.at(0)?.id).toBe('0');
    expect(store.recentEvents.at(0)?.eventName).toBe('AUDIT_LOG');
    expect(store.recentEvents.at(0)?.severity).toBe('INFO');
    expect(store.recentEvents.at(1)?.severity).toBe(SEV_WARNING);
    expect(store.recentEvents.at(2)?.severity).toBe('INFO');
    expect(store.recentEvents.at(3)?.severity).toBe(SEV_WARNING);

    // Con eventos existentes y force=false no reemplaza
    await store.fetchRecentAuditLogs(false);
    expect(store.recentEvents).toHaveLength(20);

    // Con force=true reemplaza y evalúa statusCode 400 vs 399
    await store.fetchRecentAuditLogs(true);
    expect(store.recentEvents).toHaveLength(2);
    expect(store.recentEvents.at(0)?.id).toBe('0');
    expect(store.recentEvents.at(0)?.severity).toBe(SEV_WARNING);
    expect(store.recentEvents.at(1)?.severity).toBe('INFO');
  });

  it('aplica debounce de 150ms en rosgrid:tenant-switched y valida resetState', () => {
    const store = useNocEventsStore();
    const authStore = useAuthStore();
    authStore.setAuth(sampleUser, 'csrf-ts', 'sid-ts');

    window.dispatchEvent(new CustomEvent(EVT_TENANT_SWITCHED));
    window.dispatchEvent(new CustomEvent(EVT_TENANT_SWITCHED));
    vi.advanceTimersByTime(149);
    expect(ControlledWebSocket.instances).toHaveLength(0);
    vi.advanceTimersByTime(1);
    expect(ControlledWebSocket.instances).toHaveLength(1);

    // Si pierde autenticación antes de los 150ms no reconecta
    window.dispatchEvent(new CustomEvent(EVT_TENANT_SWITCHED));
    authStore.clearAuth();
    vi.advanceTimersByTime(160);
    expect(ControlledWebSocket.instances).toHaveLength(1);

    store.setPendingApprovalsCount(4);
    store.handleIncomingEvent(
      JSON.stringify({ event_name: EVT_DEV_CHANGED, device_id: 'd-9', status: 'ONLINE' }),
    );
    store.resetState();
    expect(store.pendingApprovalsCount).toBe(0);
    expect(store.lastDeviceStatusEvent).toBeNull();
    expect(store.recentEvents).toEqual([]);
  });
});
