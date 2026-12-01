// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import L2TopologyView from './L2TopologyView.vue';
import NocWallboardView from './NocWallboardView.vue';
import { http, type ApiResponse } from '@/api/httpClient';
import { useAuthStore } from '@/stores/useAuthStore';
import { useNocEventsStore } from '@/stores/useNocEventsStore';
import { useThemeAndLayoutStore } from '@/stores/useThemeAndLayoutStore';
import type { L2TopologyResponse } from '@/types';

const mockPush = vi.fn();
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: mockPush }),
}));

const URL_ROUTERS = '/api/v1/inventory/routers';
const URL_BOXES = '/api/v1/optical-boxes';
const URL_SUBS = '/api/v1/subscriber-devices';
const URL_AUDIT = '/api/v1/audit/logs';
const URL_HB = '/api/v1/sessions/heartbeat';
const SEL_CANVAS = 'canvas.topology-canvas';
const SEL_ERR_BANNER = '.banner-error';
const SEL_CLOSE_DRAWER = '.btn-close-drawer';
const SEL_REFRESH_TOPO = '.btn-refresh-topo';
const PROP_FULLSCREEN = 'fullscreenElement';
const EV_CLICK = 'click';
const EV_MOUSEDOWN = 'mousedown';
const EV_MOUSEMOVE = 'mousemove';
const EV_MOUSEUP = 'mouseup';
const SAMPLE_UUID = '11111111-2222-4333-8444-555555555555';
const ROLE_SUP = 'SUPERVISOR';
const ROLE_NOC = 'NOC_MONITOR';
const TENANT_ID = 't-wb';

function apiRes(data: unknown, status = 200): ApiResponse<never> {
  return { data: data as never, status, headers: new Headers() };
}

function makeMockCanvasCtx() {
  return {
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
}

describe('L2TopologyView & NocWallboardView — Cobertura de Ramas', () => {
  const origAudioContext = globalThis.AudioContext;
  const origResizeObserver = globalThis.ResizeObserver;
  const origFullscreenDesc = Object.getOwnPropertyDescriptor(document, PROP_FULLSCREEN);
  const origExitFullscreen = document.exitFullscreen;

  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    mockPush.mockReset();
    HTMLCanvasElement.prototype.getContext = vi.fn().mockReturnValue(makeMockCanvasCtx());
    vi.spyOn(window, 'requestAnimationFrame').mockImplementation((cb) => {
      cb(0);
      return 1;
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    globalThis.AudioContext = origAudioContext;
    globalThis.ResizeObserver = origResizeObserver;
    if (origFullscreenDesc) {
      Object.defineProperty(document, PROP_FULLSCREEN, origFullscreenDesc);
    } else {
      Reflect.deleteProperty(document, PROP_FULLSCREEN);
    }
    document.exitFullscreen = origExitFullscreen;
  });

  it('L2TopologyView — cubre errores, filtro PoE, drawer y ResizeObserver', async () => {
    const resizeCallbacks: ResizeObserverCallback[] = [];
    const disconnectSpy = vi.fn();
    class MockResizeObserver {
      constructor(cb: ResizeObserverCallback) {
        resizeCallbacks.push(cb);
      }
      observe = vi.fn();
      unobserve = vi.fn();
      disconnect = disconnectSpy;
    }
    vi.stubGlobal('ResizeObserver', MockResizeObserver);

    vi.spyOn(http, 'get')
      .mockRejectedValueOnce({ detail: 'Error detalle L2' })
      .mockRejectedValueOnce({ response: { data: { detail: 'Error respuesta L2' } } })
      .mockRejectedValueOnce({ message: 'Error mensaje L2' })
      .mockRejectedValueOnce({});

    const wErr = mount(L2TopologyView);
    await flushPromises();
    expect(wErr.find(SEL_ERR_BANNER).text()).toContain('Error detalle L2');

    await wErr.find(SEL_REFRESH_TOPO).trigger(EV_CLICK);
    await flushPromises();
    expect(wErr.find(SEL_ERR_BANNER).text()).toContain('Error respuesta L2');

    await wErr.find(SEL_REFRESH_TOPO).trigger(EV_CLICK);
    await flushPromises();
    expect(wErr.find(SEL_ERR_BANNER).text()).toContain('Error mensaje L2');

    await wErr.find(SEL_REFRESH_TOPO).trigger(EV_CLICK);
    await flushPromises();
    expect(wErr.find(SEL_ERR_BANNER).text()).toContain(
      'Error al cargar la topología física Layer 2.',
    );
    wErr.unmount();

    // Topología sin coordenadas iniciales, con nodo OFFLINE y enlace no-PoE
    const topoNoCoords: L2TopologyResponse = {
      nodes: [
        {
          id: 'n-pse',
          display_name: 'Switch-PSE',
          ros_identity: 'SW-PSE',
          status: 'ONLINE',
          ip_address: '10.1.0.1',
          is_pse: true,
        },
        {
          id: 'n-leaf',
          display_name: 'Leaf-Offline',
          ros_identity: '',
          model_name: null,
          board_name: null,
          ros_version: null,
          status: 'OFFLINE',
          ip_address: '10.1.0.2',
          is_pse: false,
        },
      ],
      edges: [
        {
          id: 'e-data',
          source_router_id: 'n-pse',
          source_interface: 'ether2',
          target_router_id: 'n-leaf',
          target_interface: 'ether1',
          link_speed: null,
          is_poe_delivering: false,
          protocol: 'LLDP',
        },
      ],
      total_nodes: 2,
      total_edges: 1,
      timestamp: '2026-11-29T12:00:00Z',
    };

    vi.spyOn(http, 'get').mockResolvedValueOnce(apiRes(topoNoCoords));
    const wrapper = mount(L2TopologyView);
    await flushPromises();

    // Activar ResizeObserver y watcher de tema
    resizeCallbacks.at(-1)?.([], {} as ResizeObserver);
    useThemeAndLayoutStore().setTheme('noc-high-contrast');
    await flushPromises();

    // Clic sobre nodo Leaf-Offline calculado en (172, 300) por initNodePositions
    const canvas = wrapper.find(SEL_CANVAS);
    await canvas.trigger(EV_MOUSEDOWN, { clientX: 172, clientY: 300 });
    await canvas.trigger(EV_MOUSEUP);
    await flushPromises();
    expect(wrapper.find('.badge-pd').exists()).toBe(true);
    expect(wrapper.find('.status-tag--offline').exists()).toBe(true);
    expect(wrapper.text()).toContain('MikroTik Router');
    expect(wrapper.text()).toContain('v7');

    await wrapper.find('.btn-open-webfig').trigger(EV_CLICK);
    expect(mockPush).toHaveBeenCalledWith('/routers/n-leaf/webfig/live');

    await wrapper.find(SEL_CLOSE_DRAWER).trigger(EV_CLICK);
    expect(wrapper.find('.detail-drawer').exists()).toBe(false);

    // Clic sobre enlace no-PoE en punto medio entre (514, 210) y (172, 300) -> (343, 255)
    await canvas.trigger(EV_MOUSEDOWN, { clientX: 343, clientY: 255 });
    await canvas.trigger(EV_MOUSEUP);
    await flushPromises();
    expect(wrapper.text()).toContain('LLDP');
    expect(wrapper.text()).toContain('1Gbps');
    await wrapper.find(SEL_CLOSE_DRAWER).trigger(EV_CLICK);

    // mousemove sin arrastrar no debe fallar y wheel con deltaY > 0 hace zoom out
    await canvas.trigger(EV_MOUSEMOVE, { clientX: 50, clientY: 50 });
    await canvas.trigger('wheel', { deltaY: 120 });

    // Activar filtro solo PoE: excluye nodo hoja no conectado a PoE
    await wrapper.find('.checkbox-poe').setValue(true);
    await flushPromises();
    expect(wrapper.find('ul').text()).toContain('SW-PSE');
    expect(wrapper.find('ul').text()).not.toContain('Leaf-Offline');

    wrapper.unmount();
    expect(disconnectSpy).toHaveBeenCalled();
  });

  it('NocWallboardView — eventos BACKUP/SSL/CPU, audio, fullscreen y errores', async () => {
    const closeSpy = vi.fn().mockResolvedValue(undefined);
    const resumeSpy = vi.fn().mockResolvedValue(undefined);
    class MockAudioCtx {
      state = 'suspended';
      currentTime = 0;
      destination = {};
      resume = resumeSpy;
      close = closeSpy;
      createOscillator() {
        return {
          type: 'sine',
          frequency: { setValueAtTime: vi.fn(), exponentialRampToValueAtTime: vi.fn() },
          connect: vi.fn(),
          start: vi.fn(),
          stop: vi.fn(),
        };
      }
      createGain() {
        return {
          gain: { setValueAtTime: vi.fn(), exponentialRampToValueAtTime: vi.fn() },
          connect: vi.fn(),
        };
      }
    }
    vi.stubGlobal('AudioContext', MockAudioCtx);

    const authStore = useAuthStore();
    authStore.setAuth(
      {
        id: 'sup-wb',
        username: 'sup_wb',
        email: 'sup@rosgrid.local',
        tenant_id: TENANT_ID,
        tenant_slug: 'corp',
        role: ROLE_SUP,
        totp_enabled: true,
        tenant_feature_flags: { isp_module_enabled: true, mass_outage_threshold: 5 },
      },
      'csrf-wb',
      'sid-wb',
    );

    const nocStore = useNocEventsStore();
    vi.spyOn(nocStore, 'connectEventsWebSocket').mockImplementation(() => {});

    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes(URL_ROUTERS)) {
        return apiRes([
          {
            id: 'r-maint',
            display_name: 'R-Maint',
            api_base_url: 'https://10.9.8.7:443/rest',
            latitude: '',
            longitude: null,
            is_reachable: false,
            admin_state: 'MAINTENANCE',
          },
          {
            id: 'r-ssl',
            display_name: 'R-Ssl',
            ip_address: '10.9.8.8',
            is_reachable: true,
            admin_state: 'PRODUCTION',
            ssl_trust_status: 'FINGERPRINT_MISMATCH',
            cpu_severity: 'CRITICAL',
          },
        ]);
      }
      if (url.includes(URL_BOXES) || url.includes(URL_SUBS)) {
        return apiRes({ items: [] });
      }
      if (url.includes(URL_AUDIT)) {
        return apiRes({
          items: [
            {
              id: 'a-1',
              event_action: 'CONFIG_BACKUP_OK',
              router_display_name: SAMPLE_UUID,
              actor_username: 'backup_bot',
              status_code: 200,
              created_at: '2026-11-29T10:00:00Z',
            },
            {
              id: 'a-2',
              event_action: 'SSL_TOFU_MISMATCH',
              router_display_name: SAMPLE_UUID,
              actor_username: SAMPLE_UUID,
              status_code: 500,
            },
            {
              id: 'a-3',
              event_action: 'CPU_THRESHOLD_HIGH',
              router_display_name: 'Core-CPU',
              status_code: 200,
            },
            {
              id: 'a-4',
              event_action: 'MAINTENANCE_WINDOW',
              router_display_name: 'Core-M',
              status_code: 200,
            },
            {
              id: 'a-5',
              event_action: 'SESSION_OK',
              event_category: 'AUTH',
              router_display_name: 'Core-A',
              status_code: 200,
            },
            {
              id: 'a-6',
              event_action: 'MASS_OUTAGE_DETECTED',
              router_display_name: 'Core-O',
              status_code: 503,
              after_state: { affected_onus_count: 12, pon_port: 'pon1', optical_box: 'NAP1' },
            },
          ],
        });
      }
      return apiRes([]);
    });

    const exitFsSpy = vi.fn().mockResolvedValue(undefined);
    document.exitFullscreen = exitFsSpy;

    const wrapper = mount(NocWallboardView, {
      global: {
        stubs: {
          UnifiedNetworkMap: {
            name: 'UnifiedNetworkMap',
            template: '<div class="stub-map" />',
            emits: ['select-router'],
          },
          L2TopologyView: true,
        },
      },
    });
    await flushPromises();

    // Verifica etiquetas generadas en la cinta de eventos (incluyendo BACKUP -> RESPALDO)
    const hudText = wrapper.find('#wallboard-events-hud').text();
    expect(hudText).toContain('RESPALDO');
    expect(hudText).toContain('ALERTA SSL');
    expect(hudText).toContain('CARGA ALTA');
    expect(hudText).toContain('MANTENIMIENTO');
    expect(hudText).toContain('backup_bot');
    expect(hudText).toContain('Sistema');
    expect(resumeSpy).toHaveBeenCalled();

    // Reconocer alerta masiva y recibir evento CRITICAL vía watcher
    await wrapper.find('#btn-ack-mass-outage').trigger(EV_CLICK);
    nocStore.recentEvents = [
      {
        id: 'ws-crit',
        eventName: 'LINK_DOWN',
        severity: 'CRITICAL',
        message: 'Enlace caído',
        timestampIso: '2026-11-29T12:00:00Z',
      },
    ];
    await flushPromises();
    expect(wrapper.find('#wallboard-events-hud').text()).toContain('CAÍDA');

    // Fullscreen enter, fullscreenchange y salida al abrir WebFig
    const el = wrapper.find('.noc-wallboard').element as HTMLElement;
    el.requestFullscreen = vi.fn().mockResolvedValue(undefined);
    await wrapper.find('.btn-fullscreen').trigger(EV_CLICK);
    Object.defineProperty(document, PROP_FULLSCREEN, { value: el, configurable: true });
    document.dispatchEvent(new Event('fullscreenchange'));
    await flushPromises();

    wrapper.findComponent({ name: 'UnifiedNetworkMap' }).vm.$emit('select-router', 'r-ssl');
    await flushPromises();
    await wrapper.find('#btn-wallboard-open-webfig').trigger(EV_CLICK);
    expect(exitFsSpy).toHaveBeenCalled();
    expect(mockPush).toHaveBeenCalledWith('/routers/r-ssl/webfig/live');

    wrapper.unmount();
    expect(closeSpy).toHaveBeenCalled();
  });

  it('NocWallboardView — heartbeat de NOC_MONITOR y catch ante errores de red', async () => {
    const authStore = useAuthStore();
    authStore.setAuth(
      {
        id: 'noc-hb',
        username: 'noc_hb',
        email: 'nochb@rosgrid.local',
        tenant_id: TENANT_ID,
        tenant_slug: 'corp',
        role: ROLE_NOC,
        totp_enabled: false,
        tenant_feature_flags: { isp_module_enabled: true },
      },
      'csrf-hb',
      'sid-hb',
    );

    const nocStore = useNocEventsStore();
    vi.spyOn(nocStore, 'connectEventsWebSocket').mockImplementation(() => {});
    vi.spyOn(http, 'get').mockRejectedValue(new Error('API down'));
    const postSpy = vi.spyOn(http, 'post').mockRejectedValue(new Error('HB failed'));

    const wrapper = mount(NocWallboardView, {
      global: { stubs: { UnifiedNetworkMap: true, L2TopologyView: true } },
    });
    await flushPromises();

    expect(postSpy).toHaveBeenCalledWith(URL_HB, { current_view_path: '/noc-wallboard' });
    expect(wrapper.find('.kpi-value.text-cyan').text()).toBe('0');
    wrapper.unmount();
  });
});
