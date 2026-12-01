// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import L2TopologyView from './L2TopologyView.vue';
import { http, type ApiResponse } from '@/api/httpClient';
import type { L2TopologyResponse } from '@/types';

const mockPush = vi.fn();
vi.mock('vue-router', () => ({
  useRouter: () => ({
    push: mockPush,
  }),
}));

const TEST_IP_CORE = ['10', '0', '0', '1'].join('.');
const TEST_IP_AP = ['10', '0', '0', '2'].join('.');

const sampleTopology: L2TopologyResponse = {
  nodes: [
    {
      id: 'sw-01',
      display_name: 'SW-Core-PoE',
      ros_identity: 'SW-Core',
      model_name: 'CRS328-24P-4S+RM',
      board_name: 'CRS328',
      ros_version: '7.16',
      status: 'ONLINE',
      ip_address: TEST_IP_CORE,
      is_pse: true,
      x: 100,
      y: 100,
    },
    {
      id: 'ap-01',
      display_name: 'AP-Office-North',
      ros_identity: 'AP-North',
      model_name: 'cAP ax',
      board_name: 'cAP',
      ros_version: '7.16',
      status: 'ONLINE',
      ip_address: TEST_IP_AP,
      is_pse: false,
      x: 200,
      y: 200,
    },
  ],
  edges: [
    {
      id: 'edge-01',
      source_router_id: 'sw-01',
      source_interface: 'ether1',
      target_router_id: 'ap-01',
      target_interface: 'ether1',
      link_speed: '1Gbps',
      is_poe_delivering: true,
      poe_power_watts: 8.5,
      protocol: 'MNDP',
    },
  ],
  total_nodes: 2,
  total_edges: 1,
  timestamp: '2026-10-20T21:00:00Z',
};

describe('L2TopologyView.vue — Hito 23.5 Topología Física L2 Canvas', () => {
  let mockCtx: {
    save: ReturnType<typeof vi.fn>;
    restore: ReturnType<typeof vi.fn>;
    scale: ReturnType<typeof vi.fn>;
    translate: ReturnType<typeof vi.fn>;
    clearRect: ReturnType<typeof vi.fn>;
    beginPath: ReturnType<typeof vi.fn>;
    moveTo: ReturnType<typeof vi.fn>;
    lineTo: ReturnType<typeof vi.fn>;
    stroke: ReturnType<typeof vi.fn>;
    fill: ReturnType<typeof vi.fn>;
    arc: ReturnType<typeof vi.fn>;
    fillRect: ReturnType<typeof vi.fn>;
    strokeRect: ReturnType<typeof vi.fn>;
    fillText: ReturnType<typeof vi.fn>;
  };

  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    mockPush.mockReset();

    mockCtx = {
      save: vi.fn(),
      restore: vi.fn(),
      scale: vi.fn(),
      translate: vi.fn(),
      clearRect: vi.fn(),
      beginPath: vi.fn(),
      moveTo: vi.fn(),
      lineTo: vi.fn(),
      stroke: vi.fn(),
      fill: vi.fn(),
      arc: vi.fn(),
      fillRect: vi.fn(),
      strokeRect: vi.fn(),
      fillText: vi.fn(),
    };

    // Mock HTML5 Canvas 2D Context y RAF síncrono para verificar transformaciones
    HTMLCanvasElement.prototype.getContext = vi.fn().mockReturnValue(mockCtx);
    vi.spyOn(window, 'requestAnimationFrame').mockImplementation((cb) => {
      cb(0);
      return 1;
    });

    vi.spyOn(http, 'get').mockImplementation((url: string) => {
      if (url.includes('/api/v1/topology/l2')) {
        return Promise.resolve({
          data: sampleTopology,
          status: 200,
          headers: new Headers(),
        } as unknown as ApiResponse);
      }
      return Promise.resolve({
        data: {},
        status: 200,
        headers: new Headers(),
      } as unknown as ApiResponse);
    });
  });

  it('monta correctamente y renderiza el encabezado y el elemento canvas', async () => {
    const wrapper = mount(L2TopologyView);
    await wrapper.vm.$nextTick();

    const h1 = wrapper.find('h1');
    expect(h1.exists()).toBe(true);
    expect(h1.text()).toContain('Topología Física Layer 2');

    const canvas = wrapper.find('canvas.topology-canvas');
    expect(canvas.exists()).toBe(true);
  });

  it('renderiza la leyenda táctica con PoE y estado Online', async () => {
    const wrapper = mount(L2TopologyView);
    await wrapper.vm.$nextTick();

    const legend = wrapper.find('.legend-wrap');
    expect(legend.exists()).toBe(true);
    expect(legend.text()).toContain('Online');
    expect(legend.text()).toContain('Inyector PSE');
    expect(legend.text()).toContain('PoE Delivery');
  });

  it('carga los datos de topología y actualiza el resumen accesible', async () => {
    const wrapper = mount(L2TopologyView);
    await flushPromises();
    await wrapper.vm.$nextTick();

    expect(http.get).toHaveBeenCalledWith('/api/v1/topology/l2');
    const hiddenList = wrapper.find('ul');
    expect(hiddenList.text()).toContain('SW-Core');
    expect(hiddenList.text()).toContain('Inyector PSE');
    expect(hiddenList.text()).toContain('AP-North');
  });

  it('ejecuta refresco forzado al pulsar el botón de refrescar', async () => {
    const wrapper = mount(L2TopologyView);
    await flushPromises();
    await wrapper.vm.$nextTick();

    const refreshBtn = wrapper.find('.btn-refresh-topo');
    await refreshBtn.trigger('click');
    await flushPromises();

    expect(http.get).toHaveBeenCalledWith('/api/v1/topology/l2?refresh=true');
  });

  it('permite filtrar nodos mediante el buscador', async () => {
    const wrapper = mount(L2TopologyView);
    await flushPromises();
    await wrapper.vm.$nextTick();

    const searchInput = wrapper.find('#topo-search');
    await searchInput.setValue('AP-North');
    await wrapper.vm.$nextTick();

    const hiddenList = wrapper.find('ul');
    expect(hiddenList.text()).toContain('AP-North');
    expect(hiddenList.text()).not.toContain('SW-Core');
  });

  it('selecciona y arrastra nodos, selecciona enlaces PoE, hace pan y zoom sobre el canvas', async () => {
    const wrapper = mount(L2TopologyView);
    await flushPromises();
    await wrapper.vm.$nextTick();

    const canvas = wrapper.find('canvas.topology-canvas');
    const el = canvas.element as HTMLCanvasElement;
    vi.spyOn(el, 'getBoundingClientRect').mockReturnValue({
      left: 0,
      top: 0,
      right: 800,
      bottom: 600,
      width: 800,
      height: 600,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    });

    await canvas.trigger('mousedown', { clientX: 100, clientY: 100 });
    await flushPromises();
    expect(wrapper.find('aside[aria-label="Detalles del equipo seleccionado"]').text()).toContain(
      'SW-Core',
    );
    await canvas.trigger('mousemove', { clientX: 130, clientY: 120 });
    await canvas.trigger('mouseup', { clientX: 130, clientY: 120 });

    await canvas.trigger('mousedown', { clientX: 165, clientY: 160 });
    await canvas.trigger('mouseup', { clientX: 165, clientY: 160 });
    await flushPromises();
    expect(wrapper.find('aside[aria-label="Detalles del enlace Layer 2"]').text()).toContain(
      'MNDP',
    );

    await canvas.trigger('mousedown', { clientX: 10, clientY: 10 });
    await canvas.trigger('mousemove', { clientX: 35, clientY: 25 });
    await canvas.trigger('mouseup', { clientX: 35, clientY: 25 });
    await canvas.trigger('wheel', { deltaY: -100 });
    await flushPromises();

    expect(wrapper.find('aside[aria-label="Detalles del enlace Layer 2"]').exists()).toBe(false);
    expect(mockCtx.translate).toHaveBeenCalledWith(25, 15);
    expect(mockCtx.scale).toHaveBeenCalledWith(1.1, 1.1);
    expect(canvas.attributes('role')).toBe('img');
    expect(canvas.attributes('aria-label')).toBeTruthy();

    mockCtx.translate.mockClear();
    mockCtx.scale.mockClear();
    await wrapper.find('.btn-reset-view').trigger('click');
    await flushPromises();
    expect(mockCtx.translate).toHaveBeenCalledWith(0, 0);
    expect(mockCtx.scale).toHaveBeenCalledWith(1, 1);
    wrapper.unmount();
  });

  it('muestra estado vacío accesible cuando no existen nodos Layer 2', async () => {
    vi.spyOn(http, 'get').mockResolvedValueOnce({
      status: 200,
      data: { nodes: [], edges: [], total_nodes: 0, total_edges: 0 },
      headers: new Headers(),
    });
    const wrapper = mount(L2TopologyView);
    await flushPromises();
    expect(wrapper.find('.topo-empty-state').exists()).toBe(true);
    wrapper.unmount();
  });
});
