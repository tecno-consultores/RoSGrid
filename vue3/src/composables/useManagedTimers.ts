// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { getCurrentInstance, onBeforeUnmount } from 'vue';

export type ManagedTimerHandle = ReturnType<typeof setTimeout>;
export type ManagedIntervalHandle = ReturnType<typeof setInterval>;

export interface ManagedTimersApi {
  setManagedTimeout: (callback: () => void, delayMs: number) => ManagedTimerHandle;
  clearManagedTimeout: (handle: ManagedTimerHandle | null | undefined) => void;
  setManagedInterval: (callback: () => void, intervalMs: number) => ManagedIntervalHandle;
  clearManagedInterval: (handle: ManagedIntervalHandle | null | undefined) => void;
  clearAllTimers: () => void;
  activeTimeoutCount: () => number;
  activeIntervalCount: () => number;
}

/**
 * Composable de registro centralizado para setTimeout y setInterval.
 * Limpia todos los temporizadores pendientes automaticamente en onBeforeUnmount
 * para prevenir fugas de memoria y callbacks huerfanos tras desmontar vistas o modales.
 */
export function useManagedTimers(): ManagedTimersApi {
  const timeouts = new Set<ManagedTimerHandle>();
  const intervals = new Set<ManagedIntervalHandle>();

  function clearManagedTimeout(handle: ManagedTimerHandle | null | undefined): void {
    if (handle == null) return;
    clearTimeout(handle);
    timeouts.delete(handle);
  }

  function clearManagedInterval(handle: ManagedIntervalHandle | null | undefined): void {
    if (handle == null) return;
    clearInterval(handle);
    intervals.delete(handle);
  }

  function setManagedTimeout(callback: () => void, delayMs: number): ManagedTimerHandle {
    const handle = setTimeout(() => {
      timeouts.delete(handle);
      callback();
    }, delayMs);
    timeouts.add(handle);
    return handle;
  }

  function setManagedInterval(callback: () => void, intervalMs: number): ManagedIntervalHandle {
    const handle = setInterval(callback, intervalMs);
    intervals.add(handle);
    return handle;
  }

  function clearAllTimers(): void {
    for (const handle of timeouts) {
      clearTimeout(handle);
    }
    timeouts.clear();
    for (const handle of intervals) {
      clearInterval(handle);
    }
    intervals.clear();
  }

  if (getCurrentInstance()) {
    onBeforeUnmount(() => {
      clearAllTimers();
    });
  }

  return {
    setManagedTimeout,
    clearManagedTimeout,
    setManagedInterval,
    clearManagedInterval,
    clearAllTimers,
    activeTimeoutCount: () => timeouts.size,
    activeIntervalCount: () => intervals.size,
  };
}
