// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { defineStore } from 'pinia';
import { computed, shallowRef, triggerRef } from 'vue';
import type { TelemetryPoint } from '@/types';
import { registerTenantResetHandler } from './sessionResetRegistry';

export const MAX_POINTS = 5400; // 3 horas de telemetría a 1 tick cada 2s

export class TelemetryRingBuffer {
  private readonly slots: Array<TelemetryPoint | undefined>;
  private readonly maxCapacity: number;
  private head = 0;
  private count = 0;

  constructor(capacity = MAX_POINTS) {
    this.maxCapacity = Math.max(1, capacity);
    this.slots = new Array<TelemetryPoint | undefined>(this.maxCapacity);
  }

  public push(point: TelemetryPoint): void {
    const writeIdx = (this.head + this.count) % this.maxCapacity;
    this.slots.splice(writeIdx, 1, point);
    if (this.count < this.maxCapacity) {
      this.count += 1;
    } else {
      this.head = (this.head + 1) % this.maxCapacity;
    }
  }

  public getPoints(): TelemetryPoint[] {
    const result: TelemetryPoint[] = [];
    for (let i = 0; i < this.count; i += 1) {
      const item = this.slots.at((this.head + i) % this.maxCapacity);
      if (item !== undefined) {
        result.push(item);
      }
    }
    return result;
  }

  public clear(): void {
    this.slots.fill(undefined);
    this.head = 0;
    this.count = 0;
  }

  public length(): number {
    return this.count;
  }
}

export const useLiveTelemetryStore = defineStore('liveTelemetry', () => {
  // Almacenamiento 100% en memoria RAM mediante shallowRef para evitar Proxies anidados
  const ringBuffer = new TelemetryRingBuffer(MAX_POINTS);
  const telemetryPoints = shallowRef<TelemetryPoint[]>([]);

  const latestPoint = computed<TelemetryPoint | null>(() => {
    const pts = telemetryPoints.value;
    return pts.length > 0 ? pts[pts.length - 1] : null;
  });

  function pushTelemetryPoint(point: TelemetryPoint): void {
    ringBuffer.push(point);
    telemetryPoints.value = ringBuffer.getPoints();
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
