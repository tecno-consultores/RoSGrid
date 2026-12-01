// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { http } from '@/api/httpClient';
import { useAuthStore } from '@/stores/useAuthStore';
import {
  useManagedTimers,
  type ManagedIntervalHandle,
  type ManagedTimerHandle,
} from '@/composables/useManagedTimers';

export const PRIVILEGED_IDLE_TIMEOUT_SECONDS = 600;
export const STANDARD_IDLE_TIMEOUT_SECONDS = 900;
export const IDLE_WARNING_LEAD_SECONDS = 60;
const ACTIVITY_THROTTLE_MS = 1000;
const ACTIVITY_CHANNEL_NAME = 'rosgrid-activity';
const ACTIVITY_EVENTS = ['pointerdown', 'keydown', 'wheel', 'touchstart'] as const;

const PRIVILEGED_ROLES = new Set(['SUPERADMIN_GLOBAL', 'TENANT_ADMIN', 'SUPERVISOR']);

interface ActivityBroadcastMessage {
  type: 'ACTIVITY' | 'LOGOUT';
  timestamp: number;
}

export interface UseIdleSessionGuardOptions {
  currentPath?: () => string;
  navigateToLogin?: (targetUrl: string) => unknown;
}

export const isUserIdle = ref(false);
export const isWarningVisible = ref(false);
export const remainingSeconds = ref(IDLE_WARNING_LEAD_SECONDS);
export const isExtending = ref(false);
export const isPassivePollingPaused = computed(() => isUserIdle.value || isWarningVisible.value);

export function getIdleTimeoutSecondsForRole(role: string | null | undefined): number {
  if (role && PRIVILEGED_ROLES.has(role)) {
    return PRIVILEGED_IDLE_TIMEOUT_SECONDS;
  }
  return STANDARD_IDLE_TIMEOUT_SECONDS;
}

export function resetIdleGuardState(): void {
  isUserIdle.value = false;
  isWarningVisible.value = false;
  remainingSeconds.value = IDLE_WARNING_LEAD_SECONDS;
  isExtending.value = false;
}

function redirectToLogin(
  targetUrl: string,
  navigateToLogin?: (targetUrl: string) => unknown,
): void {
  if (navigateToLogin) {
    void Promise.resolve(navigateToLogin(targetUrl)).catch(() => {});
    return;
  }
  if (typeof window !== 'undefined' && window.location) {
    try {
      window.location.href = targetUrl;
    } catch {
      // Fallback para JSDOM donde window.location.href puede lanzar error de navegación
    }
  }
}

export function useIdleSessionGuard(options: UseIdleSessionGuardOptions = {}) {
  const authStore = useAuthStore();
  const { setManagedTimeout, clearManagedTimeout, setManagedInterval, clearManagedInterval } =
    useManagedTimers();

  let warningTimer: ManagedTimerHandle | null = null;
  let countdownTimer: ManagedIntervalHandle | null = null;
  let activityChannel: BroadcastChannel | null = null;
  let lastThrottleAt = 0;
  let isExpiredOrLoggedOut = false;

  const activeRoutePath = computed<string>(() => {
    if (options.currentPath) {
      return options.currentPath() || '/';
    }
    if (typeof window !== 'undefined' && window.location?.pathname) {
      return window.location.pathname;
    }
    return '/';
  });

  const idleTimeoutSeconds = computed<number>(() =>
    getIdleTimeoutSecondsForRole(authStore.currentRole || authStore.user?.role),
  );

  const isGuardDisabled = computed<boolean>(() => {
    if (!authStore.isAuthenticated) {
      return true;
    }
    const role = authStore.currentRole || authStore.user?.role;
    return role === 'NOC_MONITOR' && activeRoutePath.value.startsWith('/noc-wallboard');
  });

  function clearAllTimers(): void {
    if (warningTimer !== null) {
      clearManagedTimeout(warningTimer);
      warningTimer = null;
    }
    if (countdownTimer !== null) {
      clearManagedInterval(countdownTimer);
      countdownTimer = null;
    }
  }

  function postChannelMessage(type: 'ACTIVITY' | 'LOGOUT'): void {
    if (!activityChannel) return;
    try {
      const payload: ActivityBroadcastMessage = { type, timestamp: Date.now() };
      activityChannel.postMessage(payload);
    } catch {
      // Ignora canal cerrado o bloqueado
    }
  }

  async function finalizeIdleExpiration(): Promise<void> {
    if (isExpiredOrLoggedOut) return;
    isExpiredOrLoggedOut = true;
    clearAllTimers();
    isWarningVisible.value = false;
    isUserIdle.value = true;
    postChannelMessage('LOGOUT');
    await authStore.logout();
    redirectToLogin('/login?reason=idle_timeout', options.navigateToLogin);
  }

  function startCountdown(): void {
    clearAllTimers();
    isWarningVisible.value = true;
    remainingSeconds.value = IDLE_WARNING_LEAD_SECONDS;

    countdownTimer = setManagedInterval(() => {
      if (remainingSeconds.value > 1) {
        remainingSeconds.value -= 1;
        return;
      }
      remainingSeconds.value = 0;
      void finalizeIdleExpiration();
    }, 1000);
  }

  function scheduleWarningTimer(): void {
    clearAllTimers();
    if (isGuardDisabled.value) {
      isWarningVisible.value = false;
      remainingSeconds.value = IDLE_WARNING_LEAD_SECONDS;
      return;
    }
    const leadSeconds = Math.min(IDLE_WARNING_LEAD_SECONDS, idleTimeoutSeconds.value);
    const delayMs = Math.max(0, (idleTimeoutSeconds.value - leadSeconds) * 1000);
    warningTimer = setManagedTimeout(() => {
      startCountdown();
    }, delayMs);
  }

  function resetActivityWindow(shouldBroadcast: boolean): void {
    if (isGuardDisabled.value) return;
    isExpiredOrLoggedOut = false;
    isUserIdle.value = false;
    isWarningVisible.value = false;
    remainingSeconds.value = IDLE_WARNING_LEAD_SECONDS;
    scheduleWarningTimer();
    if (shouldBroadcast) {
      postChannelMessage('ACTIVITY');
    }
  }

  function handleUserActivity(): void {
    if (isGuardDisabled.value || isWarningVisible.value || isUserIdle.value) {
      return;
    }
    const now = Date.now();
    if (now - lastThrottleAt < ACTIVITY_THROTTLE_MS) {
      return;
    }
    lastThrottleAt = now;
    resetActivityWindow(true);
  }

  function handleChannelMessage(event: MessageEvent<ActivityBroadcastMessage>): void {
    const data = event.data;
    if (!data || typeof data !== 'object') return;
    if (data.type === 'ACTIVITY') {
      lastThrottleAt = data.timestamp || Date.now();
      resetActivityWindow(false);
    } else if (data.type === 'LOGOUT') {
      clearAllTimers();
      isWarningVisible.value = false;
      isUserIdle.value = true;
      authStore.clearAuth();
      redirectToLogin('/login?reason=idle_timeout', options.navigateToLogin);
    }
  }

  async function continueSession(): Promise<void> {
    if (isExtending.value) return;
    isExtending.value = true;
    try {
      await http.get('/api/v1/auth/me');
      lastThrottleAt = Date.now();
      resetActivityWindow(true);
    } catch {
      // Si la sesión expiró en backend (401), httpClient redirige automáticamente
    } finally {
      isExtending.value = false;
    }
  }

  async function logoutNow(): Promise<void> {
    if (isExpiredOrLoggedOut) return;
    isExpiredOrLoggedOut = true;
    clearAllTimers();
    isWarningVisible.value = false;
    isUserIdle.value = true;
    postChannelMessage('LOGOUT');
    await authStore.logout();
    redirectToLogin('/login?reason=logged_out', options.navigateToLogin);
  }

  function attachListenersAndChannel(): void {
    if (typeof window !== 'undefined') {
      for (const evtName of ACTIVITY_EVENTS) {
        window.addEventListener(evtName, handleUserActivity, { passive: true });
      }
    }
    if (typeof BroadcastChannel !== 'undefined') {
      try {
        activityChannel = new BroadcastChannel(ACTIVITY_CHANNEL_NAME);
        activityChannel.onmessage = handleChannelMessage;
      } catch {
        activityChannel = null;
      }
    }
  }

  function detachListenersAndChannel(): void {
    clearAllTimers();
    if (typeof window !== 'undefined') {
      for (const evtName of ACTIVITY_EVENTS) {
        window.removeEventListener(evtName, handleUserActivity);
      }
    }
    if (activityChannel) {
      try {
        activityChannel.close();
      } catch {
        // Ignora error al cerrar canal
      }
      activityChannel = null;
    }
  }

  watch([isGuardDisabled, idleTimeoutSeconds], ([disabled]) => {
    if (disabled) {
      clearAllTimers();
      isWarningVisible.value = false;
      remainingSeconds.value = IDLE_WARNING_LEAD_SECONDS;
    } else if (!isUserIdle.value) {
      scheduleWarningTimer();
    }
  });

  onMounted(() => {
    resetIdleGuardState();
    isExpiredOrLoggedOut = false;
    lastThrottleAt = 0;
    attachListenersAndChannel();
    if (!isGuardDisabled.value) {
      scheduleWarningTimer();
    }
  });

  onBeforeUnmount(() => {
    detachListenersAndChannel();
    resetIdleGuardState();
  });

  return {
    isUserIdle,
    isWarningVisible,
    remainingSeconds,
    isExtending,
    isPassivePollingPaused,
    isGuardDisabled,
    idleTimeoutSeconds,
    continueSession,
    logoutNow,
    handleUserActivity,
    resetIdleGuardState,
  };
}
