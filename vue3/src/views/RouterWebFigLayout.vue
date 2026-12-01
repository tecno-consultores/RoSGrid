<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  /* eslint-disable sonarjs/cognitive-complexity */
  import {
    ref,
    computed,
    onMounted,
    onBeforeUnmount,
    onActivated,
    onDeactivated,
    watch,
  } from 'vue';
  import { onBeforeRouteLeave, useRoute } from 'vue-router';
  import { useWebFigStore } from '@/stores/useWebFigStore';
  import { useLiveTelemetryStore } from '@/stores/useLiveTelemetryStore';
  import { useInventoryStore } from '@/stores/useInventoryStore';
  import { useAuthStore } from '@/stores/useAuthStore';
  import { http, resolveWsUrl } from '@/api/httpClient';
  import type { RouterItem, TelemetryPoint } from '@/types';
  import RouterContextHeader from '@/components/webfig/RouterContextHeader.vue';
  import RouterSidebarMenu from '@/components/webfig/RouterSidebarMenu.vue';
  import RgConfirmModal from '@/components/common/RgConfirmModal.vue';
  import { useContextualHelp } from '@/composables/useContextualHelp';
  import { useI18n } from '@/composables/useI18n';
  import { useManagedTimers, type ManagedTimerHandle } from '@/composables/useManagedTimers';

  const route = useRoute();
  const webFigStore = useWebFigStore();
  const liveTelemetryStore = useLiveTelemetryStore();
  const inventoryStore = useInventoryStore();
  const authStore = useAuthStore();
  const { openHelp, currentHelpEntry } = useContextualHelp();
  const { t } = useI18n();
  const { setManagedTimeout, clearManagedTimeout } = useManagedTimers();

  const isMobileSidebarOpen = ref(false);
  const routerId = computed(() => String(route.params.routerId || ''));

  let wsInstance: WebSocket | null = null;
  let wsReconnectTimer: ManagedTimerHandle | null = null;
  let wsReconnectAttempts = 0;
  let isUnmounting = false;
  let routerFetchAbortController: AbortController | null = null;
  const isTelemetryWsConnected = ref(false);

  const currentRouter = computed<RouterItem | null>(() => {
    if (webFigStore.currentRouter && webFigStore.currentRouter.id === routerId.value) {
      return webFigStore.currentRouter;
    }
    return (
      inventoryStore.routers.find((r) => r.id === routerId.value) ||
      webFigStore.currentRouter ||
      null
    );
  });

  async function loadRouterData() {
    if (!routerId.value) return;
    if (routerFetchAbortController) {
      routerFetchAbortController.abort();
    }
    const controller = new AbortController();
    routerFetchAbortController = controller;
    try {
      const res = await http.get<RouterItem>(`/api/v1/inventory/routers/${routerId.value}`, {
        signal: controller.signal,
      });
      if (!controller.signal.aborted && res.data) {
        webFigStore.setCurrentRouter(res.data);
        inventoryStore.updateRouter(res.data);
      }
    } catch {
      // Si falla o se aborta la consulta, no se inyectan datos simulados
    }
  }

  function connectTelemetryWebSocket() {
    disconnectTelemetryWebSocket();
    if (!routerId.value) return;

    if (typeof window !== 'undefined' && 'WebSocket' in window) {
      try {
        wsInstance = new WebSocket(resolveWsUrl(`/ws/v1/routers/${routerId.value}/live-telemetry`));

        wsInstance.onmessage = (event) => {
          try {
            const data = JSON.parse(event.data);
            if (
              data &&
              (data.type === 'TELEMETRY_TICK' ||
                data.cpuLoadPct !== undefined ||
                data.system !== undefined)
            ) {
              let totalRx = 0;
              let totalTx = 0;
              const interfacesTrafficMap = new Map<string, { rxBps: number; txBps: number }>();
              if (Array.isArray(data.interfaces)) {
                for (const iface of data.interfaces) {
                  const rxVal = Number(iface.rx_bps || iface.rxBps || 0);
                  const txVal = Number(iface.tx_bps || iface.txBps || 0);
                  totalRx += rxVal;
                  totalTx += txVal;
                  const ifaceName = typeof iface.name === 'string' ? iface.name : '';
                  if (ifaceName) {
                    interfacesTrafficMap.set(ifaceName, { rxBps: rxVal, txBps: txVal });
                  }
                }
              }
              const interfacesTraffic = Object.fromEntries(interfacesTrafficMap);
              const freeMemPct = Number(
                data.system?.free_memory_pct ??
                  data.freeMemoryPct ??
                  100 - Number(data.system?.memory_used_pct ?? data.memoryUsedPct ?? 0),
              );
              const normalizedPoint: TelemetryPoint = {
                timestampEpoch: Date.now(),
                timestampIso: data.timestamp_iso || data.timestampIso || new Date().toISOString(),
                cpuLoadPct: Math.round(Number(data.system?.cpu_load_pct ?? data.cpuLoadPct ?? 0)),
                freeMemoryPct: Math.max(0, Math.min(100, Math.round(freeMemPct))),
                rxBps: data.rxBps !== undefined ? Number(data.rxBps) : totalRx,
                txBps: data.txBps !== undefined ? Number(data.txBps) : totalTx,
                temperatureC:
                  data.system?.temperature_c != null
                    ? Math.round(Number(data.system.temperature_c))
                    : (data.temperatureC ?? null),
                ...(interfacesTrafficMap.size > 0 ? { interfacesTraffic } : {}),
              };
              liveTelemetryStore.pushTelemetryPoint(normalizedPoint);
            }
          } catch {
            // Ignorar errores de deserialización
          }
        };

        wsInstance.onopen = () => {
          wsReconnectAttempts = 0;
          isTelemetryWsConnected.value = true;
        };

        wsInstance.onerror = () => {
          isTelemetryWsConnected.value = false;
        };

        wsInstance.onclose = (event?: CloseEvent) => {
          isTelemetryWsConnected.value = false;
          wsInstance = null;
          if (event?.code === 4401 || event?.code === 4403) {
            disconnectTelemetryWebSocket();
            authStore.handleSessionRevoked('SESSION_KILLED');
            return;
          }
          if (!isUnmounting && routerId.value && wsReconnectAttempts < 10) {
            const baseDelay = Math.min(30000, 1000 * Math.pow(2, wsReconnectAttempts));
            const jitter = Math.floor(Math.random() * 400);
            wsReconnectAttempts += 1;
            wsReconnectTimer = setManagedTimeout(() => {
              connectTelemetryWebSocket();
            }, baseDelay + jitter);
          }
        };
      } catch {
        // Excepción de constructor WebSocket
      }
    }
  }

  function disconnectTelemetryWebSocket() {
    clearManagedTimeout(wsReconnectTimer);
    wsReconnectTimer = null;
    if (wsInstance) {
      wsInstance.onclose = null;
      if (typeof wsInstance.close === 'function') {
        wsInstance.close();
      }
      wsInstance = null;
    }
    isTelemetryWsConnected.value = false;
  }

  async function handleToggleSafeMode(): Promise<void> {
    if (webFigStore.isSafeModeActive) {
      await webFigStore.confirmSafeModeChanges();
    } else {
      webFigStore.startSafeModeCountdown(60);
    }
  }

  watch(
    routerId,
    (newId, oldId) => {
      if (newId && newId !== oldId) {
        liveTelemetryStore.resetChartsBuffer();
        webFigStore.clearRouterWorkspace();
        loadRouterData();
        connectTelemetryWebSocket();
      }
    },
    { immediate: true },
  );

  function handleBeforeUnload(ev: BeforeUnloadEvent): void {
    if (webFigStore.isSafeModeActive) {
      ev.preventDefault();
      ev.returnValue = '';
    }
  }

  const isLeaveConfirmOpen = ref(false);
  let resolveLeaveConfirm: ((allow: boolean) => void) | null = null;

  function confirmLeaveWebFig(allow: boolean): void {
    isLeaveConfirmOpen.value = false;
    if (resolveLeaveConfirm) {
      const resolver = resolveLeaveConfirm;
      resolveLeaveConfirm = null;
      resolver(allow);
    }
  }

  onBeforeRouteLeave((to) => {
    if (webFigStore.isSafeModeActive && !to.path.includes(`/routers/${routerId.value}/webfig`)) {
      return new Promise<boolean>((resolve) => {
        resolveLeaveConfirm = resolve;
        isLeaveConfirmOpen.value = true;
      });
    }
    return true;
  });

  onMounted(() => {
    isUnmounting = false;
    if (typeof window !== 'undefined') {
      window.addEventListener('beforeunload', handleBeforeUnload);
    }
    if (inventoryStore.routers.length === 0) {
      void inventoryStore.fetchRouters();
    }
  });

  onActivated(() => {
    isUnmounting = false;
    if (routerId.value) {
      connectTelemetryWebSocket();
    }
  });

  onDeactivated(() => {
    disconnectTelemetryWebSocket();
  });

  onBeforeUnmount(() => {
    confirmLeaveWebFig(false);
    isUnmounting = true;
    if (routerFetchAbortController) {
      routerFetchAbortController.abort();
      routerFetchAbortController = null;
    }
    if (typeof window !== 'undefined') {
      window.removeEventListener('beforeunload', handleBeforeUnload);
    }
    disconnectTelemetryWebSocket();
    liveTelemetryStore.resetChartsBuffer();
    if (!webFigStore.isSafeModeActive) {
      webFigStore.clearRouterWorkspace();
    }
  });
</script>

<template>
  <div class="webfig-console-layout webfig-layout">
    <!-- Cabecera de contexto del router -->
    <RouterContextHeader
      :router="currentRouter"
      :latest-telemetry="liveTelemetryStore.latestPoint"
      @toggle-safemode="handleToggleSafeMode"
    />

    <!-- Contenido principal: Menú lateral siempre visible en Desktop + Router View con KeepAlive -->
    <div class="console-body">
      <RouterSidebarMenu
        :router-id="routerId"
        :is-open-mobile="isMobileSidebarOpen"
        @close-mobile="isMobileSidebarOpen = false"
      />

      <div
        id="webfig-main-view"
        class="console-view-container"
        role="region"
        aria-label="Módulo WebFig activo"
      >
        <div class="webfig-module-help-bar">
          <div class="webfig-module-help-left">
            <button
              id="btn-webfig-menu-inline"
              type="button"
              class="btn-webfig-menu-inline"
              :aria-label="t('webfig.sidebar_title', 'Menú RouterOS')"
              @click="isMobileSidebarOpen = !isMobileSidebarOpen"
            >
              <span aria-hidden="true">☰</span>
              <span class="menu-inline-label">{{ t('webfig.tab_menu_short', 'Menú') }}</span>
            </button>
            <span class="webfig-module-help-title">{{ currentHelpEntry.title }}</span>
          </div>
          <button
            id="btn-webfig-module-help"
            type="button"
            class="btn-webfig-module-help"
            :aria-label="
              t('webfig.open_module_guide', 'Abrir guía contextual de este módulo WebFig')
            "
            @click="openHelp()"
          >
            ❓ {{ t('webfig.module_guide', 'Guía del Módulo') }}
          </button>
        </div>

        <router-view v-slot="{ Component }">
          <keep-alive :max="5">
            <component
              :is="Component"
              :key="`${routerId}:${String(route.name)}:${String(route.params.rosPath || '')}`"
            />
          </keep-alive>
        </router-view>
      </div>
    </div>

    <RgConfirmModal
      :is-open="isLeaveConfirmOpen"
      :title="t('common.confirm', 'Confirmar')"
      :message="
        t(
          'webfig.safemode_leave_confirm',
          'Safe Mode (60s) está activo con cambios sin confirmar. ¿Salir de esta consola WebFig?',
        )
      "
      variant="warning"
      @confirm="confirmLeaveWebFig(true)"
      @cancel="confirmLeaveWebFig(false)"
    />
  </div>
</template>

<style scoped>
  .webfig-console-layout {
    display: flex;
    flex-direction: column;
    gap: 12px;
    min-height: calc(100vh - 80px);
    min-height: calc(100dvh - 80px);
    width: 100%;
  }

  .console-body {
    display: flex;
    gap: 14px;
    align-items: flex-start;
    flex: 1;
    min-width: 0;
  }

  .console-view-container {
    flex: 1;
    min-width: 0;
    max-width: 100%;
    overflow-x: hidden;
    background: var(--rg-bg-surface);
    border: 1px solid var(--rg-border-grid);
    border-radius: 8px;
    padding: 16px;
    box-shadow: 0 2px 4px rgba(0, 0, 0, 0.2);
  }

  .webfig-module-help-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
    margin-bottom: 10px;
    padding-bottom: 8px;
    border-bottom: 1px dashed var(--rg-border-grid);
  }

  .webfig-module-help-left {
    display: flex;
    align-items: center;
    gap: 10px;
    min-width: 0;
  }

  .btn-webfig-menu-inline {
    display: none;
    align-items: center;
    gap: 6px;
    padding: 4px 10px;
    background: var(--rg-bg-elevated);
    border: 1px solid var(--rg-border-panel);
    border-radius: 5px;
    color: var(--rg-accent-cyan);
    font-size: 0.78rem;
    font-weight: 600;
    cursor: pointer;
    flex-shrink: 0;
  }

  @media (max-width: 1024px) {
    .btn-webfig-menu-inline {
      display: inline-flex;
    }
  }

  .webfig-module-help-title {
    font-size: 0.75rem;
    font-family: var(--rg-font-mono);
    color: var(--rg-text-muted);
  }

  .btn-webfig-module-help {
    background: var(--rg-bg-canvas);
    border: 1px solid var(--rg-border-panel);
    color: var(--rg-accent-cyan);
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 0.75rem;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.15s ease;
  }

  .btn-webfig-module-help:hover {
    background: var(--rg-bg-elevated);
    border-color: var(--rg-accent-cyan);
  }

  @media (max-width: 1024px) {
    .console-body {
      flex-direction: column;
    }

    .console-view-container {
      padding: 12px;
      width: 100%;
    }
  }
</style>
