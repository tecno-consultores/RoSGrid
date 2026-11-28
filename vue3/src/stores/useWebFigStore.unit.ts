/* eslint-disable sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { setActivePinia, createPinia } from 'pinia';
import { useWebFigStore, MAX_OPEN_TABS } from './useWebFigStore';
import type { RouterTabItem } from '@/types';

// Mock del cliente HTTP para interceptar confirm, rollback y verify
vi.mock('@/api/httpClient', () => ({
  extractApiErrorMessage: vi.fn((err: unknown, fallback: string) =>
    err instanceof Error ? err.message : fallback,
  ),
  http: {
    post: vi.fn().mockResolvedValue({
      data: {
        verified: true,
        latency_ms: 15.4,
        job_name: 'rosgrid-safemode-abc',
        summary: 'Ajuste de MTU',
      },
    }),
  },
}));

describe('useWebFigStore — Pestañas en RAM (Cola máx 5) y Safe Mode 60s 2 Fases', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.clearAllMocks();
  });

  it('inicia con pestaña Dashboard por defecto y Safe Mode inactivo', () => {
    const store = useWebFigStore();
    expect(store.openRouterTabs.length).toBe(1);
    expect(store.activeTabId).toBe('RouterLiveDashboard');
    expect(store.isSafeModeActive).toBe(false);
    expect(store.safeModeCountdownSeconds).toBe(60);
  });

  it('abre pestaña y la enfoca', () => {
    const store = useWebFigStore();
    const tab: RouterTabItem = {
      tabId: 'interfaces-sfp',
      routeName: 'InterfacesAndSfp',
      label: 'Interfaces & SFP',
      icon: '🔌',
      closable: true,
    };
    store.openOrFocusTab(tab);

    expect(store.openRouterTabs.length).toBe(2);
    expect(store.activeTabId).toBe('interfaces-sfp');

    // Re-enfocar la misma pestaña no añade duplicados
    store.openOrFocusTab(tab);
    expect(store.openRouterTabs.length).toBe(2);
  });

  it('limita la cola a un máximo de 5 pestañas expulsando la primera cerrable (FIFO)', () => {
    const store = useWebFigStore();
    for (let i = 1; i <= 5; i++) {
      store.openOrFocusTab({
        tabId: `tab-${i}`,
        routeName: `Route-${i}`,
        label: `Pestaña ${i}`,
        icon: '📁',
        closable: true,
      });
    }

    expect(store.openRouterTabs.length).toBe(MAX_OPEN_TABS);
    // tab-1 debe haber sido expulsada al intentar agregar más de 5 pestañas
    expect(store.openRouterTabs.some((t) => t.tabId === 'tab-1')).toBe(false);
  });

  it('permite cerrar pestaña y re-enfoca pestaña adyacente', () => {
    const store = useWebFigStore();
    const tab1: RouterTabItem = {
      tabId: 't1',
      routeName: 'R1',
      label: 'T1',
      icon: '1',
      closable: true,
    };
    const tab2: RouterTabItem = {
      tabId: 't2',
      routeName: 'R2',
      label: 'T2',
      icon: '2',
      closable: true,
    };
    store.openOrFocusTab(tab1);
    store.openOrFocusTab(tab2);

    expect(store.activeTabId).toBe('t2');
    store.closeTab('t2');

    expect(store.openRouterTabs.some((t) => t.tabId === 't2')).toBe(false);
    expect(store.activeTabId).toBe('t1');

    // Intentar cerrar pestaña inexistente y pestaña no cerrable (dashboard)
    store.closeTab('non-existent-tab');
    store.closeTab('RouterLiveDashboard');
    expect(store.openRouterTabs.some((t) => t.tabId === 'RouterLiveDashboard')).toBe(true);
  });

  it('activa Safe Mode con Dead Man Switch de 60s y cuenta regresiva con auto-rollback', async () => {
    const store = useWebFigStore();
    store.setCurrentRouter({
      id: 'r-test-1',
      tenant_id: 't-1',
      display_name: 'CHR-Test',
      ip_address: '10.0.0.1',
      api_port: 8728,
      ros_version: '7.15',
      admin_state: 'PRODUCTION',
      is_reachable: true,
    });

    store.startSafeModeCountdown(2, {
      job_name: 'rosgrid-safemode-auto',
      summary: 'Cambio de prueba',
    });

    expect(store.isSafeModeActive).toBe(true);
    expect(store.safeModeCountdownSeconds).toBe(2);
    expect(store.safeModeJobName).toBe('rosgrid-safemode-auto');

    // Avanzar el reloj hasta expirar la cuenta regresiva
    await vi.advanceTimersByTimeAsync(3000);

    expect(store.isSafeModeActive).toBe(false);
    expect(store.safeModeRevertedNotice).toContain('Tiempo de Safe Mode (60s) agotado');
  });

  it('asigna y limpia el router actual y limpia el espacio de trabajo', () => {
    const store = useWebFigStore();
    store.setCurrentRouter({
      id: 'r-1',
      tenant_id: 't-1',
      display_name: 'CCR',
      ip_address: '10.0.0.1',
      api_port: 8728,
      ros_version: '7.15',
      admin_state: 'PRODUCTION',
      is_reachable: true,
    });
    expect(store.currentRouter?.display_name).toBe('CCR');

    store.clearRouterWorkspace();
    expect(store.currentRouter).toBeNull();
    expect(store.openRouterTabs.length).toBe(1);
    expect(store.activeTabId).toBe('RouterLiveDashboard');
  });

  it('confirma cambios llamando al endpoint /safemode/confirm y emite refresco', async () => {
    const store = useWebFigStore();
    store.setCurrentRouter({
      id: 'r-confirm-1',
      tenant_id: 't-1',
      display_name: 'CCR-1',
      ip_address: '10.0.0.1',
      api_port: 8728,
      ros_version: '7.15',
      admin_state: 'PRODUCTION',
      is_reachable: true,
    });

    store.startSafeModeCountdown(60, { job_name: 'job-to-confirm' });
    expect(store.isSafeModeActive).toBe(true);

    const refreshSpy = vi.fn();
    window.addEventListener('rosgrid:webfig-refresh', refreshSpy);

    await store.confirmSafeModeChanges();

    expect(store.isSafeModeActive).toBe(false);
    expect(refreshSpy).toHaveBeenCalled();
    window.removeEventListener('rosgrid:webfig-refresh', refreshSpy);
  });

  it('revierte cambios manualmente llamando a /safemode/rollback y muestra aviso', async () => {
    const store = useWebFigStore();
    store.setCurrentRouter({
      id: 'r-rollback-1',
      tenant_id: 't-1',
      display_name: 'CCR-1',
      ip_address: '10.0.0.1',
      api_port: 8728,
      ros_version: '7.15',
      admin_state: 'PRODUCTION',
      is_reachable: true,
    });

    store.startSafeModeCountdown(60, { summary: 'VLAN 100 eliminada' });
    await store.rollbackSafeModeChanges(false);

    expect(store.isSafeModeActive).toBe(false);
    expect(store.safeModeRevertedNotice).toContain('Cambio revertido manualmente');
    expect(store.safeModeRevertedNotice).toContain('VLAN 100 eliminada');

    store.dismissSafeModeRevertedNotice();
    expect(store.safeModeRevertedNotice).toBe('');
  });

  it('verifica cambios en vivo en el router llamando a /safemode/verify', async () => {
    const store = useWebFigStore();
    store.setCurrentRouter({
      id: 'r-verify-1',
      tenant_id: 't-1',
      display_name: 'CCR-1',
      ip_address: '10.0.0.1',
      api_port: 8728,
      ros_version: '7.15',
      admin_state: 'PRODUCTION',
      is_reachable: true,
    });

    store.startSafeModeCountdown(60);
    await store.verifySafeModeOnRouter();

    expect(store.safeModeLiveVerified).toBe(true);
    expect(store.safeModeVerifyLatencyMs).toBe(15.4);
    expect(store.safeModeJobName).toBe('rosgrid-safemode-abc');
  });

  it('handleMutationResponse captura metadatos de _safemode de la respuesta del backend', () => {
    const store = useWebFigStore();
    store.handleMutationResponse({
      status: 200,
      data: {
        success: true,
        _safemode: {
          job_name: 'rosgrid-safemode-meta',
          expires_in: 60,
          summary: 'Cambio de comentario en interfaz',
          rollback_cli: '/interface/set ether1 comment="antiguo"',
        },
      },
    });

    expect(store.isSafeModeActive).toBe(true);
    expect(store.safeModeJobName).toBe('rosgrid-safemode-meta');
    expect(store.safeModeSummary).toBe('Cambio de comentario en interfaz');
    expect(store.safeModeRollbackCli).toBe('/interface/set ether1 comment="antiguo"');
  });

  it('conserva activo el banner Safe Mode y propaga error cuando confirmSafeModeChanges falla', async () => {
    const store = useWebFigStore();
    store.setCurrentRouter({
      id: 'r-fail-1',
      tenant_id: 't-1',
      display_name: 'CCR-Fail',
      ip_address: '10.0.0.99',
      api_port: 443,
      ros_version: '7.16',
      admin_state: 'PRODUCTION',
      is_reachable: true,
    });
    store.startSafeModeCountdown(60, { job_name: 'job-keep-alive' });

    const { http } = await import('@/api/httpClient');
    const failMsg = 'Router unreachable 502';
    vi.mocked(http.post).mockRejectedValueOnce(new Error(failMsg));

    await expect(store.confirmSafeModeChanges()).rejects.toThrow(failMsg);
    expect(store.isSafeModeActive).toBe(true);
    expect(store.isSafeModeBusy).toBe(false);
    expect(store.safeModeError).toContain(failMsg);

    // Un evento ajeno rosgrid:mutation-failed NO cancela una sesión Safe Mode activa de otra mutación
    window.dispatchEvent(new CustomEvent('rosgrid:mutation-failed'));
    expect(store.isSafeModeActive).toBe(true);

    // Mientras confirma Safe Mode, el countdown no dispara rollback al llegar a 0
    vi.useFakeTimers();
    let resolveConfirm!: () => void;
    vi.mocked(http.post).mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveConfirm = () =>
            resolve({ status: 200, data: { status: 'CONFIRMED' }, headers: new Headers() });
        }),
    );
    store.startSafeModeCountdown(1, { job_name: 'job-in-confirm' });
    const confirmPromise = store.confirmSafeModeChanges();
    await vi.advanceTimersByTimeAsync(1500);
    expect(store.safeModeCountdownSeconds).toBe(0);
    expect(http.post).toHaveBeenCalledTimes(2); // 1 del fallo previo + 1 confirm actual (0 rollbacks)
    resolveConfirm();
    await confirmPromise;
    expect(store.isSafeModeActive).toBe(false);
    vi.useRealTimers();

    store.startSafeModeCountdown(60);
    store.resetState();
    expect(store.isSafeModeActive).toBe(false);
    expect(store.currentRouter).toBeNull();
    expect(store.isSafeModeBusy).toBe(false);
    expect(store.safeModeError).toBeNull();
  });

  it('cubre valores iniciales completos, openOrFocusTab por Dashboard y cierre de pestaña inactiva', () => {
    const store = useWebFigStore();
    expect(store.safeModeRollbackCli).toBe('');
    expect(store.safeModeLiveVerified).toBe(false);
    expect(store.makerCheckerMessage).toBe('');
    expect(store.makerCheckerApprovalId).toBeNull();
    expect(store.safeModeSummary).toBe('');
    expect(store.safeModeError).toBeNull();
    expect(store.safeModeRevertedNotice).toBe('');

    // Re-enfocar Dashboard con tabId distinto al coincidir routeName === 'RouterLiveDashboard'
    store.openOrFocusTab({
      tabId: 'tab-x',
      routeName: 'Interfaces',
      label: 'Interfaces',
      icon: '🔌',
      closable: true,
    });
    expect(store.activeTabId).toBe('tab-x');
    store.openOrFocusTab({
      tabId: 'dash-alt',
      routeName: 'RouterLiveDashboard',
      label: 'Dashboard Alt',
      icon: '📊',
      closable: true,
    });
    expect(store.openRouterTabs).toHaveLength(2);
    expect(store.activeTabId).toBe('RouterLiveDashboard');

    // Dos pestañas distintas con mismo routeName !== 'RouterLiveDashboard' se agregan ambas
    store.openOrFocusTab({
      tabId: 'tab-x-2',
      routeName: 'Interfaces',
      label: 'Interfaces 2',
      icon: '🔌',
      closable: true,
    });
    expect(store.openRouterTabs).toHaveLength(3);

    // Cerrar pestaña inactiva mantiene la pestaña activa actual
    store.closeTab('tab-x');
    expect(store.activeTabId).toBe('tab-x-2');
    expect(store.openRouterTabs.some((t) => t.tabId === 'tab-x')).toBe(false);

    // Con 5 pestañas no cerrables, agregar otra no elimina ninguna existente
    const storeFixed = useWebFigStore();
    storeFixed.resetState();
    for (let i = 1; i <= 4; i++) {
      storeFixed.openOrFocusTab({
        tabId: `fixed-${i}`,
        routeName: `Fixed-${i}`,
        label: `Fixed ${i}`,
        icon: '🔒',
        closable: false,
      });
    }
    expect(storeFixed.openRouterTabs).toHaveLength(5);
    storeFixed.openOrFocusTab({
      tabId: 'fixed-5',
      routeName: 'Fixed-5',
      label: 'Fixed 5',
      icon: '🔒',
      closable: false,
    });
    expect(storeFixed.openRouterTabs).toHaveLength(6);
  });

  it('startSafeModeCountdown reinicia estado previo, evita timers duplicados, respeta 1s restante y stopSafeMode detiene', async () => {
    const store = useWebFigStore();
    store.setCurrentRouter({
      id: 'r-timer-1',
      tenant_id: 't-1',
      display_name: 'CCR-Timer',
      ip_address: '10.0.0.5',
      api_port: 443,
      ros_version: '7.16',
      admin_state: 'PRODUCTION',
      is_reachable: true,
    });

    store.notifyMakerCheckerPending('Esperando', 'apr-1');
    store.startSafeModeCountdown();
    expect(store.isMakerCheckerPending).toBe(false);
    expect(store.makerCheckerMessage).toBe('');
    expect(store.makerCheckerApprovalId).toBeNull();
    expect(store.safeModeError).toBeNull();
    expect(store.safeModeRevertedNotice).toBe('');
    expect(store.safeModeLiveVerified).toBe(false);
    expect(store.safeModeVerifyLatencyMs).toBeNull();
    expect(store.safeModeSummary).toBe('');
    expect(store.safeModeRollbackCli).toBe('');
    expect(store.safeModeCountdownSeconds).toBe(60);

    // Llamar dos veces seguidas debe limpiar el intervalo anterior (solo decrementa 1 por segundo)
    store.startSafeModeCountdown(2, {
      job_name: 'job-2s',
      summary: 'S',
      rollback_cli: '/undo',
    });
    expect(store.safeModeSummary).toBe('S');
    expect(store.safeModeRollbackCli).toBe('/undo');
    await vi.advanceTimersByTimeAsync(1000);
    expect(store.safeModeCountdownSeconds).toBe(1);
    expect(store.isSafeModeActive).toBe(true);

    // stopSafeMode limpia todo y cancela el intervalo
    store.stopSafeMode();
    expect(store.isSafeModeActive).toBe(false);
    expect(store.safeModeSummary).toBe('');
    expect(store.safeModeRollbackCli).toBe('');
    expect(store.safeModeLiveVerified).toBe(false);
    expect(store.safeModeCountdownSeconds).toBe(60);
    await vi.advanceTimersByTimeAsync(5000);
    expect(store.safeModeRevertedNotice).toBe('');
  });

  it('confirmSafeModeChanges, rollbackSafeModeChanges y verifySafeModeOnRouter cubren endpoints, busys, errores y early returns', async () => {
    const store = useWebFigStore();
    const { http, extractApiErrorMessage } = await import('@/api/httpClient');

    // Sin router actual: confirm y rollback no llaman HTTP; verify retorna inmediatamente
    await store.verifySafeModeOnRouter();
    expect(http.post).not.toHaveBeenCalled();

    store.startSafeModeCountdown(10);
    await store.confirmSafeModeChanges();
    expect(http.post).not.toHaveBeenCalled();
    expect(store.isSafeModeActive).toBe(false);

    await store.rollbackSafeModeChanges();
    expect(http.post).not.toHaveBeenCalled();
    expect(store.safeModeRevertedNotice).toBe(
      '↩️ Cambio revertido manualmente en el router MikroTik.',
    );

    store.setCurrentRouter({
      id: 'r-ops-1',
      tenant_id: 't-1',
      display_name: 'CCR-Ops',
      ip_address: '10.0.0.8',
      api_port: 443,
      ros_version: '7.16',
      admin_state: 'PRODUCTION',
      is_reachable: true,
    });

    // Verificar detalle de CustomEvent en confirm y URL exacta
    const refreshEvents: Array<CustomEvent> = [];
    const refreshSpy = (ev: Event) => refreshEvents.push(ev as CustomEvent);
    window.addEventListener('rosgrid:webfig-refresh', refreshSpy);
    let resolveConfirm!: () => void;
    let markConfirmCalled!: () => void;
    const confirmCalled = new Promise<void>((res) => {
      markConfirmCalled = res;
    });
    vi.mocked(http.post).mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveConfirm = () => resolve({ status: 200, data: {}, headers: new Headers() });
          markConfirmCalled();
        }),
    );
    const confirmP = store.confirmSafeModeChanges();
    expect(store.isSafeModeBusy).toBe(true);
    await confirmCalled;
    resolveConfirm();
    await confirmP;
    expect(store.isSafeModeBusy).toBe(false);
    expect(http.post).toHaveBeenCalledWith(
      '/api/v1/routers/r-ops-1/webfig/system/safemode/confirm',
    );
    expect(refreshEvents[0].detail).toEqual({ forceRefresh: true });
    window.removeEventListener('rosgrid:webfig-refresh', refreshSpy);

    // Error no-Error en confirmSafeModeChanges usa extractor + fallback y libera isConfirmingSafeMode
    const consoleSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    vi.mocked(http.post).mockRejectedValueOnce({});
    await expect(store.confirmSafeModeChanges()).rejects.toEqual({});
    expect(extractApiErrorMessage).toHaveBeenCalledWith(
      {},
      'No se pudieron confirmar los cambios de Safe Mode.',
    );
    expect(store.safeModeError).toBe('No se pudieron confirmar los cambios de Safe Mode.');
    expect(consoleSpy).toHaveBeenCalledWith('Error al confirmar cambios de Safe Mode:', {});
    consoleSpy.mockRestore();

    // Tras fallar confirm, un nuevo countdown de 1s sí dispara auto-rollback (isConfirmingSafeMode = false)
    store.startSafeModeCountdown(1);
    await vi.advanceTimersByTimeAsync(1100);
    expect(store.isSafeModeActive).toBe(false);
    expect(http.post).toHaveBeenCalledWith(
      '/api/v1/routers/r-ops-1/webfig/system/safemode/rollback',
    );

    // Rollback tolera rechazo HTTP y cancela timer activo para no duplicar
    vi.mocked(http.post).mockRejectedValueOnce(new Error('timeout'));
    store.startSafeModeCountdown(2, { summary: 'Prueba rollback' });
    await store.rollbackSafeModeChanges(false);
    expect(store.isSafeModeBusy).toBe(false);
    expect(store.safeModeRevertedNotice).toContain('Cambio revertido manualmente');
    expect(store.safeModeRevertedNotice).toContain('(Prueba rollback)');
    const callsBeforeWait = vi.mocked(http.post).mock.calls.length;
    await vi.advanceTimersByTimeAsync(4000);
    expect(vi.mocked(http.post).mock.calls.length).toBe(callsBeforeWait);

    // verifySafeModeOnRouter éxito con campos parciales, verified:false y error en catch
    vi.mocked(http.post).mockResolvedValueOnce({
      status: 200,
      headers: new Headers(),
      data: {
        verified: false,
        rollback_cli: '/ip/address/remove 0',
      },
    });
    store.startSafeModeCountdown(60, {
      job_name: 'keep-job',
      summary: 'keep-summary',
    });
    await store.verifySafeModeOnRouter();
    expect(http.post).toHaveBeenCalledWith('/api/v1/routers/r-ops-1/webfig/system/safemode/verify');
    expect(store.safeModeLiveVerified).toBe(false);
    expect(store.safeModeVerifyLatencyMs).toBeNull();
    expect(store.safeModeJobName).toBe('keep-job');
    expect(store.safeModeSummary).toBe('keep-summary');
    expect(store.safeModeRollbackCli).toBe('/ip/address/remove 0');

    vi.mocked(http.post).mockResolvedValueOnce({
      status: 200,
      headers: new Headers(),
      data: {},
    });
    await store.verifySafeModeOnRouter();
    expect(store.safeModeLiveVerified).toBe(true);

    vi.mocked(http.post).mockRejectedValueOnce(new Error('Verify 502'));
    await store.verifySafeModeOnRouter();
    expect(store.safeModeLiveVerified).toBe(false);
    expect(store.safeModeError).toBe('Verify 502');
    expect(store.isSafeModeBusy).toBe(false);

    vi.mocked(http.post).mockRejectedValueOnce({});
    await store.verifySafeModeOnRouter();
    expect(store.safeModeError).toBe('No se pudo verificar el estado de Safe Mode en el router.');
  });

  it('notifyMakerCheckerPending, dismiss, handleMutationResponse y listener Maker-Checker cubren todas las variantes', () => {
    const store = useWebFigStore();

    store.notifyMakerCheckerPending();
    expect(store.isMakerCheckerPending).toBe(true);
    expect(store.makerCheckerMessage).toContain('Maker-Checker');
    expect(store.makerCheckerApprovalId).toBeNull();

    store.dismissMakerCheckerPending();
    expect(store.isMakerCheckerPending).toBe(false);
    expect(store.makerCheckerMessage).toBe('');
    expect(store.makerCheckerApprovalId).toBeNull();

    expect(
      store.handleMutationResponse({
        status: 202,
        data: { detail: 'Requiere aprobación', approval_request_id: 'ap-202' },
      }),
    ).toBe(true);
    expect(store.makerCheckerMessage).toBe('Requiere aprobación');
    expect(store.makerCheckerApprovalId).toBe('ap-202');

    expect(
      store.handleMutationResponse({
        status: 200,
        isMakerCheckerIntercepted: true,
        data: { approval_request_id: 'ap-flag' },
      }),
    ).toBe(true);
    expect(store.makerCheckerApprovalId).toBe('ap-flag');

    expect(
      store.handleMutationResponse({
        status: 200,
        data: { status: 'INTERCEPTED_FOR_APPROVAL', detail: 'Por status' },
      }),
    ).toBe(true);
    expect(store.makerCheckerMessage).toBe('Por status');

    // Respuesta normal sin _safemode usa fallbackSeconds y limpia pending
    expect(store.handleMutationResponse(null, 45)).toBe(false);
    expect(store.isMakerCheckerPending).toBe(false);
    expect(store.isSafeModeActive).toBe(true);
    expect(store.safeModeCountdownSeconds).toBe(45);

    // Evento global rosgrid:maker-checker-intercepted actualiza estado del store
    window.dispatchEvent(
      new CustomEvent('rosgrid:maker-checker-intercepted', {
        detail: { detail: 'Interceptado por evento', approval_request_id: 'ap-ev' },
      }),
    );
    expect(store.isMakerCheckerPending).toBe(true);
    expect(store.makerCheckerMessage).toBe('Interceptado por evento');
    expect(store.makerCheckerApprovalId).toBe('ap-ev');

    store.clearRouterWorkspace();
    expect(store.safeModeRevertedNotice).toBe('');
    expect(store.isMakerCheckerPending).toBe(false);
  });
});
