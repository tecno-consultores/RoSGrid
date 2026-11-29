// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { defineStore } from 'pinia';
import { computed, shallowRef, triggerRef } from 'vue';
import type { TelemetryPoint } from '@/types';
import { TelemetryRingBuffer, MAX_POINTS } from '@/composables/useTelemetryRingBuffer';
import { registerTenantResetHandler } from './sessionResetRegistry';

export { TelemetryRingBuffer, MAX_POINTS };

export const useLiveTelemetryStore = defineStore('liveTelemetry', () => {
  // Almacenamiento 100% en memoria RAM mediante shallowRef para evitar Proxies anidados
  const ringBuffer = new TelemetryRingBuffer<TelemetryPoint>(MAX_POINTS);
  const telemetryPoints = shallowRef<TelemetryPoint[]>([]);

  const latestPoint = computed<TelemetryPoint | null>(() => {
    const pts = telemetryPoints.value;
    return pts.length > 0 ? pts[pts.length - 1] : null;
  });

  function pushTelemetryPoint(point: TelemetryPoint): void {
    ringBuffer.push(point);
    telemetryPoints.value = ringBuffer.toArray();
    triggerRef(telemetryPoints);
  }

  function resetChartsBuffer(): void {
    ringBuffer.clear();
    telemetryPoints.value = [];
    triggerRef(telemetryPoints);
  }

  function resetState(): void {
    resetChartsBuffer();
  }

  registerTenantResetHandler(resetState);

  return {
    telemetryPoints,
    latestPoint,
    pushTelemetryPoint,
    resetChartsBuffer,
    resetState,
  };
});
