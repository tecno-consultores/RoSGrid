/* eslint-disable security/detect-object-injection */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { defineStore } from 'pinia';
import { ref, shallowRef, triggerRef } from 'vue';
import type { RouterItem, RouterTabItem } from '@/types';
import { registerTenantResetHandler } from './sessionResetRegistry';

export const MAX_OPEN_TABS = 5;

const DEFAULT_DASHBOARD_TAB: RouterTabItem = {
  tabId: 'RouterLiveDashboard',
  routeName: 'RouterLiveDashboard',
  label: 'Dashboard en Vivo',
  icon: '📊',
  closable: false,
};

export const useWebFigStore = defineStore('webfig', () => {
  const currentRouter = shallowRef<RouterItem | null>(null);

  // Cola FIFO/LRU de hasta 5 pestañas activas
  const openRouterTabs = ref<RouterTabItem[]>([DEFAULT_DASHBOARD_TAB]);
  const activeTabId = ref<string>('RouterLiveDashboard');

  // Estado Safe Mode (Dead Man's Switch a 60s) & Gobernanza Maker-Checker (En Espera)
  const isSafeModeActive = ref<boolean>(false);
  const safeModeCountdownSeconds = ref<number>(60);
  const safeModeJobName = ref<string | null>(null);
  const safeModeSummary = ref<string>('');
  const safeModeRollbackCli = ref<string>('');
  const safeModeLiveVerified = ref<boolean>(false);
  const safeModeVerifyLatencyMs = ref<number | null>(null);
  const isSafeModeBusy = ref<boolean>(false);
  const safeModeError = ref<string | null>(null);
  const safeModeRevertedNotice = ref<string>('');
  const isMakerCheckerPending = ref<boolean>(false);
  const makerCheckerMessage = ref<string>('');
  const makerCheckerApprovalId = ref<string | null>(null);
  let safeModeTimer: ReturnType<typeof setInterval> | null = null;
  let isConfirmingSafeMode = false;

  function setCurrentRouter(router: RouterItem | null): void {
    currentRouter.value = router;
    triggerRef(currentRouter);
  }

  function openOrFocusTab(tab: RouterTabItem): void {
    const existingIndex = openRouterTabs.value.findIndex(
      (t) =>
        t.tabId === tab.tabId ||
        (t.routeName === tab.routeName && t.routeName === 'RouterLiveDashboard'),
    );
    if (existingIndex !== -1) {
      activeTabId.value = openRouterTabs.value[existingIndex].tabId;
      return;
    }

    // Si excede el límite máximo (5 pestañas), expulsar la primera pestaña cerrable (FIFO)
    if (openRouterTabs.value.length >= MAX_OPEN_TABS) {
      const closableIndex = openRouterTabs.value.findIndex((t) => t.closable);
      if (closableIndex !== -1) {
        openRouterTabs.value.splice(closableIndex, 1);
      }
    }

    openRouterTabs.value.push(tab);
    activeTabId.value = tab.tabId;
  }

  function closeTab(tabId: string): void {
    const idx = openRouterTabs.value.findIndex((t) => t.tabId === tabId);
    if (idx === -1) return;

    const tab = openRouterTabs.value[idx];
    if (!tab.closable) return;

    openRouterTabs.value.splice(idx, 1);

    // Si la pestaña cerrada era la activa, enfocar la anterior o el Dashboard
    if (activeTabId.value === tabId) {
      const nextTab = openRouterTabs.value[Math.max(0, idx - 1)];
      activeTabId.value = nextTab ? nextTab.tabId : DEFAULT_DASHBOARD_TAB.tabId;
    }
  }

  function emitWebFigForceRefresh(): void {
    if (typeof window !== 'undefined') {
      window.dispatchEvent(
        new CustomEvent('rosgrid:webfig-refresh', { detail: { forceRefresh: true } }),
      );
    }
  }

  function startSafeModeCountdown(
    initialSeconds = 60,
    meta?: { job_name?: string; summary?: string; rollback_cli?: string },
  ): void {
    isMakerCheckerPending.value = false;
    makerCheckerMessage.value = '';
    makerCheckerApprovalId.value = null;
    safeModeError.value = null;
    safeModeRevertedNotice.value = '';
    safeModeLiveVerified.value = false;
    safeModeVerifyLatencyMs.value = null;
    safeModeJobName.value = meta?.job_name || null;
    safeModeSummary.value = meta?.summary || '';
    safeModeRollbackCli.value = meta?.rollback_cli || '';
    isSafeModeActive.value = true;
    safeModeCountdownSeconds.value = initialSeconds;

    if (safeModeTimer) {
      clearInterval(safeModeTimer);
    }

    safeModeTimer = setInterval(() => {
      if (safeModeCountdownSeconds.value > 1) {
        safeModeCountdownSeconds.value -= 1;
      } else if (isConfirmingSafeMode) {
        safeModeCountdownSeconds.value = 0;
      } else {
        safeModeCountdownSeconds.value = 0;
        void rollbackSafeModeChanges(true);
      }
    }, 1000);
  }

  function stopSafeMode(): void {
    isSafeModeActive.value = false;
    safeModeCountdownSeconds.value = 60;
    safeModeJobName.value = null;
    safeModeSummary.value = '';
    safeModeRollbackCli.value = '';
    safeModeLiveVerified.value = false;
    safeModeVerifyLatencyMs.value = null;
    safeModeError.value = null;
    if (safeModeTimer) {
      clearInterval(safeModeTimer);
      safeModeTimer = null;
    }
  }

  async function loadHttpClient() {
    return import('@/api/httpClient');
  }

  async function confirmSafeModeChanges(): Promise<void> {
    const rid = currentRouter.value?.id;
    isSafeModeBusy.value = true;
    safeModeError.value = null;
    isConfirmingSafeMode = true;
    try {
      if (rid) {
        const { http } = await loadHttpClient();
        await http.post(`/api/v1/routers/${rid}/webfig/system/safemode/confirm`);
      }
      stopSafeMode();
      emitWebFigForceRefresh();
    } catch (err: unknown) {
      const httpMod = await loadHttpClient();
      const extractor = (httpMod as { extractApiErrorMessage?: (e: unknown, fb: string) => string })
        .extractApiErrorMessage;
      const fallback = 'No se pudieron confirmar los cambios de Safe Mode.';
      safeModeError.value =
        typeof extractor === 'function'
          ? extractor(err, fallback)
          : err instanceof Error
            ? err.message
            : fallback;
      console.error('Error al confirmar cambios de Safe Mode:', err);
      throw err;
    } finally {
      isConfirmingSafeMode = false;
      isSafeModeBusy.value = false;
    }
  }

  async function rollbackSafeModeChanges(expiredAutomatically = false): Promise<void> {
    const rid = currentRouter.value?.id;
    const prevSummary = safeModeSummary.value;
    if (safeModeTimer) {
      clearInterval(safeModeTimer);
      safeModeTimer = null;
    }
    isSafeModeBusy.value = true;
    try {
      if (rid) {
        const { http } = await loadHttpClient();
        await http.post(`/api/v1/routers/${rid}/webfig/system/safemode/rollback`);
      }
    } catch {
      // El scheduler en RouterOS ejecuta el rollback de forma autónoma
    } finally {
      isSafeModeBusy.value = false;
      stopSafeMode();
      const summarySuffix = prevSummary ? ` (${prevSummary})` : '';
      safeModeRevertedNotice.value = expiredAutomatically
        ? `⏱️ Tiempo de Safe Mode (60s) agotado sin confirmación: Se revirtió automáticamente en el router${summarySuffix}.`
        : `↩️ Cambio revertido manualmente en el router MikroTik${summarySuffix}.`;
      emitWebFigForceRefresh();
    }
  }

  async function verifySafeModeOnRouter(): Promise<void> {
    const rid = currentRouter.value?.id;
    if (!rid) return;
    isSafeModeBusy.value = true;
    safeModeError.value = null;
    try {
      const { http } = await loadHttpClient();
      const res = await http.post<{
        verified?: boolean;
        latency_ms?: number;
        job_name?: string;
        summary?: string;
        rollback_cli?: string;
      }>(`/api/v1/routers/${rid}/webfig/system/safemode/verify`);
      safeModeLiveVerified.value = Boolean(res.data?.verified ?? true);
      safeModeVerifyLatencyMs.value = res.data?.latency_ms ?? null;
      if (res.data?.job_name) safeModeJobName.value = res.data.job_name;
      if (res.data?.summary) safeModeSummary.value = res.data.summary;
      if (res.data?.rollback_cli) safeModeRollbackCli.value = res.data.rollback_cli;
      emitWebFigForceRefresh();
    } catch (err: unknown) {
      safeModeLiveVerified.value = false;
      const httpMod = await loadHttpClient();
      const extractor = (httpMod as { extractApiErrorMessage?: (e: unknown, fb: string) => string })
        .extractApiErrorMessage;
      const fallback = 'No se pudo verificar el estado de Safe Mode en el router.';
      safeModeError.value =
        typeof extractor === 'function'
          ? extractor(err, fallback)
          : err instanceof Error
            ? err.message
            : fallback;
    } finally {
      isSafeModeBusy.value = false;
    }
  }

  function dismissSafeModeRevertedNotice(): void {
    safeModeRevertedNotice.value = '';
  }

  function notifyMakerCheckerPending(message?: string, approvalId?: string | null): void {
    stopSafeMode();
    isMakerCheckerPending.value = true;
    makerCheckerMessage.value =
      message ||
      'Operación enviada a Maker-Checker. En espera de aprobación humana por Nivel 3, Supervisor o Administrador (sin cuenta regresiva de 60s).';
    makerCheckerApprovalId.value = approvalId || null;
  }

  function dismissMakerCheckerPending(): void {
    isMakerCheckerPending.value = false;
    makerCheckerMessage.value = '';
    makerCheckerApprovalId.value = null;
  }

  function handleMutationResponse(res: unknown, fallbackSeconds = 60): boolean {
    const r = res as {
      status?: number;
      isMakerCheckerIntercepted?: boolean;
      data?: {
        status?: string;
        detail?: string;
        approval_request_id?: string;
        _safemode?: {
          job_name?: string;
          expires_in?: number;
          summary?: string;
          rollback_cli?: string;
        };
      };
    } | null;
    const isIntercepted =
      r?.status === 202 ||
      r?.isMakerCheckerIntercepted === true ||
      r?.data?.status === 'INTERCEPTED_FOR_APPROVAL' ||
      r?.data?.status === 'AWAITING_APPROVAL';

    if (isIntercepted) {
      notifyMakerCheckerPending(r?.data?.detail, r?.data?.approval_request_id);
      return true;
    }

    dismissMakerCheckerPending();
    const smMeta = r?.data?._safemode;
    startSafeModeCountdown(smMeta?.expires_in || fallbackSeconds, smMeta);
    return false;
  }

  if (typeof window !== 'undefined') {
    window.addEventListener('rosgrid:maker-checker-intercepted', ((ev: CustomEvent) => {
      const detail = ev?.detail as { detail?: string; approval_request_id?: string } | undefined;
      notifyMakerCheckerPending(detail?.detail, detail?.approval_request_id);
    }) as EventListener);
  }

  function clearRouterWorkspace(): void {
    currentRouter.value = null;
    triggerRef(currentRouter);
    openRouterTabs.value = [DEFAULT_DASHBOARD_TAB];
    activeTabId.value = DEFAULT_DASHBOARD_TAB.tabId;
    safeModeRevertedNotice.value = '';
    stopSafeMode();
    dismissMakerCheckerPending();
  }

  function resetState(): void {
    clearRouterWorkspace();
    isSafeModeBusy.value = false;
    safeModeError.value = null;
  }

  registerTenantResetHandler(resetState);

  return {
    currentRouter,
    openRouterTabs,
    activeTabId,
    isSafeModeActive,
    safeModeCountdownSeconds,
    safeModeJobName,
    safeModeSummary,
    safeModeRollbackCli,
    safeModeLiveVerified,
    safeModeVerifyLatencyMs,
    isSafeModeBusy,
    safeModeError,
    safeModeRevertedNotice,
    isMakerCheckerPending,
    makerCheckerMessage,
    makerCheckerApprovalId,
    setCurrentRouter,
    openOrFocusTab,
    closeTab,
    startSafeModeCountdown,
    stopSafeMode,
    confirmSafeModeChanges,
    rollbackSafeModeChanges,
    verifySafeModeOnRouter,
    dismissSafeModeRevertedNotice,
    notifyMakerCheckerPending,
    dismissMakerCheckerPending,
    handleMutationResponse,
    clearRouterWorkspace,
    resetState,
  };
});
