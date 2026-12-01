/* eslint-disable sonarjs/cognitive-complexity */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { defineStore } from 'pinia';
import { ref, shallowRef, triggerRef } from 'vue';
import type { NocEventItem } from '@/types';
import { formatEventMessage } from '@/utils/eventFormatter';
import { resolveWsUrl } from '@/api/httpClient';
import { useAuthStore } from './useAuthStore';
import { registerTenantResetHandler } from './sessionResetRegistry';
import { useManagedTimers, type ManagedTimerHandle } from '@/composables/useManagedTimers';

interface RawAuditLogEntry {
  id?: string | number;
  event_action?: string;
  event_category?: string;
  router_id?: string;
  router_display_name?: string;
  status_code?: number;
  actor_username?: string;
  created_at?: string;
}

function generateEventFallbackId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  if (typeof crypto !== 'undefined' && typeof crypto.getRandomValues === 'function') {
    const bytes = new Uint8Array(16);
    crypto.getRandomValues(bytes);
    return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
  }
  return `evt-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export const useNocEventsStore = defineStore('nocEvents', () => {
  const isConnected = ref<boolean>(false);
  const pendingApprovalsCount = ref<number>(0);
  const activeAlertsCount = ref<number>(0);
  const recentEvents = shallowRef<NocEventItem[]>([]);
  const lastDeviceStatusEvent = ref<{
    deviceId: string;
    status: string;
    routerId?: string;
    endpointIdentifier?: string;
    lastSeenAt?: string;
  } | null>(null);

  const { setManagedTimeout, clearManagedTimeout } = useManagedTimers();
  let socket: WebSocket | null = null;
  let reconnectTimer: ManagedTimerHandle | null = null;
  let reconnectAttempts = 0;

  function handleIncomingEvent(rawMessage: string): void {
    try {
      const payload = JSON.parse(rawMessage);
      const eventName = payload.event_name || payload.event || payload.type || 'UNKNOWN';

      // Captura reactiva de cambio de estado de abonados/clientes en tiempo real
      if (eventName === 'DEVICE_STATUS_CHANGED') {
        const p = payload.payload || payload;
        const statusDetail = {
          deviceId: p.device_id,
          status: p.status,
          routerId: p.router_id,
          endpointIdentifier: p.endpoint_identifier,
          lastSeenAt: p.last_seen_at,
        };
        lastDeviceStatusEvent.value = statusDetail;
        if (typeof window !== 'undefined') {
          window.dispatchEvent(
            new CustomEvent('rosgrid:device-status-changed', { detail: statusDetail }),
          );
        }
      }

      // Intercepción del Kill-Switch en vivo (solo si aplica a la sesión/usuario actual)
      if (eventName === 'SESSION_KILLED') {
        const p =
          payload?.payload && typeof payload.payload === 'object' ? payload.payload : payload;
        if (
          p?.killed_by === 'SUPERADMIN_TENANT_SWITCH' ||
          payload?.killed_by === 'SUPERADMIN_TENANT_SWITCH'
        ) {
          return;
        }
        const authStore = useAuthStore();
        const targetSid = p?.target_session_id || payload?.target_session_id;
        const targetUid = p?.target_user_id || payload?.target_user_id;

        if (targetSid && authStore.sessionId && String(targetSid) !== String(authStore.sessionId)) {
          return;
        }
        if (
          !targetSid &&
          targetUid &&
          authStore.user?.id &&
          String(targetUid) !== String(authStore.user.id)
        ) {
          return;
        }
        if (
          targetSid &&
          !authStore.sessionId &&
          targetUid &&
          authStore.user?.id &&
          String(targetUid) !== String(authStore.user.id)
        ) {
          return;
        }

        authStore.forceKillSwitchLogout(
          p?.reason || payload?.reason || 'Sesión finalizada por el Administrador',
        );
        return;
      }

      if (eventName === 'APPROVAL_NEEDED' || eventName === 'MAKER_CHECKER_REQUESTED') {
        pendingApprovalsCount.value += 1;
        if (typeof window !== 'undefined') {
          window.dispatchEvent(
            new CustomEvent('rosgrid:maker-checker-updated', { detail: payload }),
          );
        }
      } else if (eventName === 'MAKER_CHECKER_RESOLVED') {
        pendingApprovalsCount.value = Math.max(0, pendingApprovalsCount.value - 1);
        if (typeof window !== 'undefined') {
          window.dispatchEvent(
            new CustomEvent('rosgrid:maker-checker-updated', { detail: payload }),
          );
        }
      }

      const eventItem: NocEventItem = {
        id: payload.id || generateEventFallbackId(),
        eventName,
        routerId: payload.router_id,
        routerDisplayName: payload.router_display_name,
        severity: payload.severity || 'INFO',
        message: payload.message || payload.detail || `Evento de red: ${eventName}`,
        timestampIso: payload.timestamp_iso || new Date().toISOString(),
      };

      if (eventItem.severity === 'CRITICAL' || eventItem.severity === 'WARNING') {
        activeAlertsCount.value += 1;
      }

      // Mantener últimos 100 eventos en memoria
      const list = [eventItem, ...recentEvents.value].slice(0, 100);
      recentEvents.value = list;
      triggerRef(recentEvents);
    } catch {
      // Ignorar mensajes mal formateados
    }
  }

  function connectEventsWebSocket(wsUrl?: string): void {
    if (typeof window === 'undefined') return;
    const wsOpen = typeof WebSocket !== 'undefined' ? (WebSocket.OPEN ?? 1) : 1;
    const wsConnecting = typeof WebSocket !== 'undefined' ? (WebSocket.CONNECTING ?? 0) : 0;
    if (socket && (socket.readyState === wsOpen || socket.readyState === wsConnecting)) {
      return;
    }

    const targetUrl = wsUrl || resolveWsUrl('/ws/v1/tenant/events');

    try {
      socket = new WebSocket(targetUrl);

      socket.onopen = () => {
        isConnected.value = true;
        reconnectAttempts = 0;
      };

      socket.onmessage = (event: MessageEvent) => {
        handleIncomingEvent(event.data);
      };

      socket.onclose = (event?: CloseEvent) => {
        isConnected.value = false;
        socket = null;
        if (event?.code === 4401 || event?.code === 4403) {
          disconnectEventsWebSocket();
          useAuthStore().handleSessionRevoked('SESSION_KILLED');
          return;
        }
        const authStore = useAuthStore();
        if (!authStore.isAuthenticated) {
          return;
        }
        // Reintento con backoff exponencial y jitter
        const delayMs =
          Math.min(30000, 1000 * Math.pow(2, reconnectAttempts)) + Math.floor(Math.random() * 500);
        reconnectAttempts = Math.min(reconnectAttempts + 1, 6);
        if (reconnectTimer) {
          clearManagedTimeout(reconnectTimer);
        }
        reconnectTimer = setManagedTimeout(() => {
          reconnectTimer = null;
          connectEventsWebSocket(wsUrl);
        }, delayMs);
      };

      socket.onerror = () => {
        isConnected.value = false;
        if (socket) {
          socket.close();
        }
      };
    } catch {
      isConnected.value = false;
    }
  }

  function disconnectEventsWebSocket(): void {
    reconnectAttempts = 0;
    if (reconnectTimer) {
      clearManagedTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    if (socket) {
      socket.onclose = null;
      socket.close();
      socket = null;
    }
    isConnected.value = false;
  }

  async function fetchRecentAuditLogs(force = false): Promise<void> {
    try {
      const { http } = await import('@/api/httpClient');
      const res = await http.get<{ items?: RawAuditLogEntry[] } | RawAuditLogEntry[]>(
        '/api/v1/audit/logs',
      );
      const items = Array.isArray(res.data) ? res.data : res.data?.items || [];
      if (items.length > 0 && (recentEvents.value.length === 0 || force)) {
        const mapped: NocEventItem[] = items.slice(0, 20).map((log) => {
          const action = String(log.event_action || log.event_category || 'AUDIT_LOG');
          const statusCode = typeof log.status_code === 'number' ? log.status_code : 0;
          return {
            id: String(log.id ?? generateEventFallbackId()),
            eventName: action,
            routerId: log.router_id,
            routerDisplayName: log.router_display_name || undefined,
            severity:
              statusCode >= 400 || action.includes('OUTAGE') || action.includes('FAILED')
                ? 'WARNING'
                : 'INFO',
            message: formatEventMessage(action, log.actor_username),
            timestampIso: log.created_at || new Date().toISOString(),
          };
        });
        recentEvents.value = mapped;
        triggerRef(recentEvents);
      }
    } catch {
      // Ignorar fallback si falla la red
    }
  }

  function setPendingApprovalsCount(count: number): void {
    pendingApprovalsCount.value = Math.max(0, count);
  }

  function clearEvents(): void {
    recentEvents.value = [];
    activeAlertsCount.value = 0;
    triggerRef(recentEvents);
  }

  function resetState(): void {
    disconnectEventsWebSocket();
    clearEvents();
    pendingApprovalsCount.value = 0;
    lastDeviceStatusEvent.value = null;
  }

  registerTenantResetHandler(resetState);

  if (typeof window !== 'undefined') {
    window.addEventListener('rosgrid:tenant-switched', () => {
      disconnectEventsWebSocket();
      const authStore = useAuthStore();
      if (!authStore.isAuthenticated) {
        return;
      }
      if (reconnectTimer) {
        clearManagedTimeout(reconnectTimer);
      }
      reconnectTimer = setManagedTimeout(() => {
        reconnectTimer = null;
        if (useAuthStore().isAuthenticated) {
          connectEventsWebSocket();
        }
      }, 150);
    });
    window.addEventListener('rosgrid:session-expired', () => {
      disconnectEventsWebSocket();
    });
  }

  return {
    isConnected,
    pendingApprovalsCount,
    setPendingApprovalsCount,
    activeAlertsCount,
    recentEvents,
    handleIncomingEvent,
    connectEventsWebSocket,
    disconnectEventsWebSocket,
    fetchRecentAuditLogs,
    clearEvents,
    resetState,
    lastDeviceStatusEvent,
  };
});
