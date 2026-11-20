/* eslint-disable sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import RouterContextHeader from './RouterContextHeader.vue';
import { useInventoryStore } from '@/stores/useInventoryStore';
import { useWebFigStore } from '@/stores/useWebFigStore';
import { useI18n } from '@/composables/useI18n';
import type { RouterItem, TelemetryPoint } from '@/types';

const mockPush = vi.fn();

vi.mock('vue-router', () => ({
  useRouter: () => ({
    push: mockPush,
  }),
}));

const baseRouter: RouterItem = {
  id: 'r-01',
  tenant_id: 't-1',
  display_name: 'Core-BGP-01',
  ros_identity: 'MK-CORE-01',
  ip_address: '10.0.0.1',
  api_port: 8728,
  network_role: 'CORE',
  model: 'CCR2004-1G-12S+2XS',
  serial_number: 'SN-2004-XYZ',
  ros_version: '7.16.1',
  is_reachable: true,
  admin_state: 'PRODUCTION',
  ssl_trust_status: 'TRUSTED_PINNED',
};

const altRouter: RouterItem = {
  ...baseRouter,
  id: 'r-02',
  display_name: 'Edge-Peering-02',
  ros_identity: 'Edge-Peering-02',
  ip_address: '10.0.0.2',
  is_reachable: false,
};

describe('RouterContextHeader.vue — Identidad, Telemetría y Safe Mode', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    mockPush.mockReset();
    const { setLocale } = useI18n();
    setLocale('es');
  });

  it('muestra identidad, métricas de telemetría con alerta CPU > 80% y conmuta router', async () => {
    const inventoryStore = useInventoryStore();
    inventoryStore.routers = [baseRouter, altRouter];

    const telemetry: TelemetryPoint = {
      timestampEpoch: Math.floor(Date.now() / 1000),
      timestampIso: '2026-01-01T00:00:00Z',
      cpuLoadPct: 87.4,
      freeMemoryPct: 62.1,
      temperatureC: 49,
      rxBps: 1000,
      txBps: 2000,
    };

    const wrapper = mount(RouterContextHeader, {
      props: {
        router: baseRouter,
        latestTelemetry: telemetry,
      },
    });

    expect(wrapper.find('.status-indicator--online').exists()).toBe(true);
    expect(wrapper.text()).toContain('Core-BGP-01');
    expect(wrapper.text()).toContain('MK-CORE-01');
    expect(wrapper.text()).toContain('SN-2004-XYZ');
    expect(wrapper.text()).toContain('v7.16.1');
    expect(wrapper.text()).toContain('87%');
    expect(wrapper.text()).toContain('62%');
    expect(wrapper.text()).toContain('49°C');
    expect(wrapper.find('.chip-warning').exists()).toBe(true);

    const select = wrapper.find('#header-router-switcher');
    await select.setValue('r-02');
    expect(mockPush).toHaveBeenCalledWith('/routers/r-02/webfig/live');
  });

  it('emite toggle-safemode y soporta estado pendiente Maker-Checker', async () => {
    const webFigStore = useWebFigStore();
    const dismissSpy = vi.spyOn(webFigStore, 'dismissMakerCheckerPending');

    const wrapper = mount(RouterContextHeader, {
      props: {
        router: null,
        latestTelemetry: null,
      },
    });

    expect(wrapper.find('section.router-context-header').exists()).toBe(true);
    expect(wrapper.find('[role="banner"]').exists()).toBe(false);
    expect(wrapper.text()).toContain('—');
    expect(wrapper.text()).not.toContain('14d 06:32:11');
    expect(wrapper.text()).not.toContain('38°C');

    await wrapper.find('.safemode-badge').trigger('click');
    expect(wrapper.emitted('toggle-safemode')).toHaveLength(1);

    webFigStore.notifyMakerCheckerPending('Esperando Supervisor');
    await wrapper.vm.$nextTick();

    const mcBadge = wrapper.find('.safemode-badge--pending');
    expect(mcBadge.exists()).toBe(true);
    await mcBadge.trigger('click');
    expect(dismissSpy).toHaveBeenCalledTimes(1);
  });
});
