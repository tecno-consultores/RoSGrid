// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, vi, afterEach } from 'vitest';
import { mount } from '@vue/test-utils';
import { defineComponent } from 'vue';
import { TelemetryRingBuffer, useTelemetryRingBuffer, MAX_POINTS } from './useTelemetryRingBuffer';
import type { TelemetryPoint } from '@/types';

function createSamplePoint(i: number): TelemetryPoint {
  return {
    timestampEpoch: 1700000000 + i * 2,
    timestampIso: new Date(1700000000000 + i * 2000).toISOString(),
    cpuLoadPct: (i * 7) % 100,
    freeMemoryPct: 60 - ((i * 3) % 40),
    rxBps: i * 1024,
    txBps: i * 512,
    temperatureC: 40 + (i % 10),
  };
}

describe('TelemetryRingBuffer — Clase Pura en Memoria RAM', () => {
  it('inicializa con capacidad por defecto y personalizada', () => {
    const defaultBuffer = new TelemetryRingBuffer<number>();
    expect(defaultBuffer.maxCapacity()).toBe(5400);
    expect(defaultBuffer.length()).toBe(0);
    expect(defaultBuffer.toArray()).toEqual([]);

    const customBuffer = new TelemetryRingBuffer<number>(5);
    expect(customBuffer.maxCapacity()).toBe(5);
  });

  it('inserta elementos sin superar la capacidad y rota de manera circular', () => {
    const buffer = new TelemetryRingBuffer<number>(3);
    buffer.push(10);
    buffer.push(20);
    expect(buffer.length()).toBe(2);
    expect(buffer.toArray()).toEqual([10, 20]);

    buffer.push(30);
    expect(buffer.length()).toBe(3);
    expect(buffer.toArray()).toEqual([10, 20, 30]);

    // Sobrepasar capacidad: debe expulsar el 10 y quedar [20, 30, 40]
    buffer.push(40);
    expect(buffer.length()).toBe(3);
    expect(buffer.toArray()).toEqual([20, 30, 40]);

    buffer.push(50);
    expect(buffer.toArray()).toEqual([30, 40, 50]);
  });

  it('obtiene los N elementos más recientes correctamente', () => {
    const buffer = new TelemetryRingBuffer<number>(4);
    expect(buffer.getRecent(2)).toEqual([]);

    buffer.push(1);
    buffer.push(2);
    buffer.push(3);
    expect(buffer.getRecent(2)).toEqual([2, 3]);
    expect(buffer.getRecent(10)).toEqual([1, 2, 3]);
    expect(buffer.getRecent(0)).toEqual([]);

    buffer.push(4);
    buffer.push(5); // [2, 3, 4, 5]
    expect(buffer.getRecent(2)).toEqual([4, 5]);
    expect(buffer.getRecent(4)).toEqual([2, 3, 4, 5]);
  });

  it('limpia el buffer por completo', () => {
    const buffer = new TelemetryRingBuffer<number>(3);
    buffer.push(1);
    buffer.push(2);
    buffer.clear();
    expect(buffer.length()).toBe(0);
    expect(buffer.toArray()).toEqual([]);
  });
});

function mountRingBuffer(capacity: number) {
  const TestComponent = defineComponent({
    setup() {
      return useTelemetryRingBuffer(capacity);
    },
    template: '<div>{{ rawPoints.length }}</div>',
  });
  return mount(TestComponent);
}

describe('useTelemetryRingBuffer Composable', () => {
  it('acumula telemetría, calcula latestPoint y recorta según la ventana seleccionada', () => {
    const wrapper = mountRingBuffer(100);
    const vm = wrapper.vm;

    expect(vm.rawPoints.length).toBe(0);
    expect(vm.latestPoint).toBeNull();

    // Agregar 70 puntos
    for (let i = 0; i < 70; i++) {
      vm.addPoint(createSamplePoint(i));
    }

    expect(vm.rawPoints.length).toBe(70);
    expect(vm.latestPoint).not.toBeNull();
    expect(vm.latestPoint?.cpuLoadPct).toBe(createSamplePoint(69).cpuLoadPct);

    // Ventana 2m (límite 60)
    vm.setWindow('2m');
    expect(vm.selectedWindow).toBe('2m');
    expect(vm.windowPoints.length).toBe(60);

    // Ventana 15m (límite 450, pero solo hay 70)
    vm.setWindow('15m');
    expect(vm.windowPoints.length).toBe(70);

    // Ventanas 1h y 3h
    vm.setWindow('1h');
    expect(vm.windowPoints.length).toBe(70);
    vm.setWindow('3h');
    expect(vm.windowPoints.length).toBe(70);

    // Limpiar buffer
    vm.clearBuffer();
    expect(vm.rawPoints.length).toBe(0);
    expect(vm.windowPoints.length).toBe(0);
    expect(vm.latestPoint).toBeNull();

    wrapper.unmount();
  });

  it('cubre bordes de capacidad <= 0, getRecent negativo, clear+push, frontera exacta === 60 y onBeforeUnmount con datos', () => {
    expect(new TelemetryRingBuffer<number>(0).maxCapacity()).toBe(MAX_POINTS);
    expect(new TelemetryRingBuffer<number>(-5).maxCapacity()).toBe(MAX_POINTS);

    const buf = new TelemetryRingBuffer<number>(3);
    buf.push(1);
    buf.push(2);
    expect(buf.getRecent(-1)).toEqual([]);
    buf.clear();
    buf.push(99);
    expect(buf.length()).toBe(1);
    expect(buf.toArray()).toEqual([99]);
    expect(buf.getRecent(2)).toEqual([99]);

    const wrapper = mountRingBuffer(200);
    const vm = wrapper.vm;
    expect(vm.selectedWindow).toBe('15m');

    for (let i = 0; i < 60; i++) {
      vm.addPoint(createSamplePoint(i));
    }
    vm.setWindow('2m');
    expect(vm.windowPoints).toBe(vm.rawPoints);

    for (let i = 60; i < 70; i++) {
      vm.addPoint(createSamplePoint(i));
    }
    expect(vm.windowPoints).toHaveLength(60);
    expect(vm.windowPoints[0]).toEqual(createSamplePoint(10));
    expect(vm.windowPoints[59]).toEqual(createSamplePoint(69));

    // Clave inválida en WINDOW_POINTS_MAP cae al fallback 450
    vm.setWindow('invalid' as never);
    expect(vm.windowPoints).toHaveLength(70);

    // onBeforeUnmount limpia sin clearBuffer() previo
    wrapper.unmount();
    expect(vm.ringBuffer.length()).toBe(0);
    expect(vm.rawPoints).toEqual([]);
  });

  describe('Aislamiento de constantes top-level (WINDOW_POINTS_MAP)', () => {
    afterEach(() => {
      vi.resetModules();
    });

    it('verifica mapa completo de ventanas desde módulo fresco', async () => {
      vi.resetModules();
      const mod = await import('./useTelemetryRingBuffer');
      expect(mod.WINDOW_POINTS_MAP).toEqual({
        '2m': 60,
        '15m': 450,
        '1h': 1800,
        '3h': 5400,
      });
    });

    it('soporta loadBatch O(N) y pushBatch en RingBuffer sin degradación', () => {
      const buf = new TelemetryRingBuffer<TelemetryPoint>(5);
      const batch = Array.from({ length: 8 }, (_, idx) => createSamplePoint(idx));
      buf.pushBatch(batch);
      expect(buf.length()).toBe(5);
      expect(buf.getPoints()).toEqual(batch.slice(3));

      const wrapper = mountRingBuffer(10);
      const vm = wrapper.vm;
      vm.loadBatch(batch);
      expect(vm.rawPoints).toHaveLength(8);
      expect(vm.latestPoint).toEqual(batch[7]);
      wrapper.unmount();
    });
  });
});
