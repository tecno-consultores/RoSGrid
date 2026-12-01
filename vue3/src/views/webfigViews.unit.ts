/* eslint-disable sonarjs/cognitive-complexity, sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { h, KeepAlive, ref, type Component, type Ref } from 'vue';
import { mount, flushPromises } from '@vue/test-utils';
import { setActivePinia, createPinia } from 'pinia';
import { http } from '@/api/httpClient';
import { useI18n } from '@/composables/useI18n';

import RouterContextHeader from '@/components/webfig/RouterContextHeader.vue';
import RouterSidebarMenu from '@/components/webfig/RouterSidebarMenu.vue';
import RouterWebFigLayout from './RouterWebFigLayout.vue';
import RouterLiveDashboardView from './RouterLiveDashboardView.vue';
import InterfacesAndSfpView from './InterfacesAndSfpView.vue';
import FirewallRulesView from './FirewallRulesView.vue';
import RoutingBgpOspfView from './RoutingBgpOspfView.vue';
import PppAndQueuesView from './PppAndQueuesView.vue';
import LiveToolsDiagnosticsView from './LiveToolsDiagnosticsView.vue';
import DynamicLayer2ResourceView from './DynamicLayer2ResourceView.vue';
import BridgeView from './BridgeView.vue';
import WireGuardVpnView from './WireGuardVpnView.vue';
import Ipv6DualStackView from './Ipv6DualStackView.vue';
import type { RouterItem, TelemetryPoint } from '@/types';

const mockPush = vi.fn();
const mockReplace = vi.fn();
let mockRouteParam: Record<string, string> = { routerId: 'r-01', rosPath: 'mpls' };
let mockRouteQuery: Record<string, string> = {};

vi.mock('vue-router', () => ({
  useRoute: () => ({
    params: mockRouteParam,
    path: `/routers/${mockRouteParam.routerId || 'r-01'}/webfig/live`,
    query: mockRouteQuery,
  }),
  useRouter: () => ({
    push: mockPush,
    replace: mockReplace,
  }),
  onBeforeRouteLeave: vi.fn(),
  RouterView: { template: '<div class="router-view-stub">ROUTER_VIEW</div>' },
  RouterLink: { template: '<a><slot /></a>' },
}));

describe('WebFig Components and Views Unit Tests (Hito 13)', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    useI18n().setLocale('es');
    mockPush.mockClear();
    mockReplace.mockClear();
    mockRouteParam = { routerId: 'r-01', rosPath: 'mpls' };
    mockRouteQuery = {};

    // Canvas mock
    HTMLCanvasElement.prototype.getContext = vi.fn().mockReturnValue({
      clearRect: vi.fn(),
      beginPath: vi.fn(),
      moveTo: vi.fn(),
      lineTo: vi.fn(),
      stroke: vi.fn(),
      fill: vi.fn(),
      fillText: vi.fn(),
      closePath: vi.fn(),
      strokeStyle: '',
      fillStyle: '',
      lineWidth: 1,
      lineJoin: '',
      font: '',
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    useI18n().setLocale('es');
  });

  it('RouterContextHeader — renderiza métricas y cambia de router', async () => {
    const routerSample: RouterItem = {
      id: 'r-01',
      tenant_id: 't-1',
      display_name: 'Core Router',
      ros_identity: 'RB5009-Core',
      ip_address: '192.168.88.1',
      api_port: 443,
      ros_version: '7.16.1',
      model: 'RB5009UG+S+IN',
      serial_number: 'HE123456',
      is_reachable: true,
      admin_state: 'PRODUCTION',
      ssl_trust_status: 'TRUSTED_PINNED',
    };

    const telemetrySample: TelemetryPoint = {
      timestampEpoch: 1700000000,
      timestampIso: new Date().toISOString(),
      cpuLoadPct: 85,
      freeMemoryPct: 72,
      temperatureC: 41,
    };

    const { useInventoryStore } = await import('@/stores/useInventoryStore');
    const invStore = useInventoryStore();
    invStore.setRouters([
      routerSample,
      {
        ...routerSample,
        id: 'r-02',
        display_name: 'Secondary Router',
      },
    ]);

    const wrapper = mount(RouterContextHeader, {
      props: {
        router: routerSample,
        latestTelemetry: telemetrySample,
      },
    });

    expect(wrapper.text()).toContain('Core Router');
    expect(wrapper.text()).toContain('85%');
    expect(wrapper.text()).toContain('72%');

    // Cambiar de router en selector
    const select = wrapper.find('select');
    if (select.exists()) {
      await select.setValue('r-02');
      await select.trigger('change');
      expect(mockPush).toHaveBeenCalledWith('/routers/r-02/webfig/live');
    }

    // Toggle safemode via safemode-badge
    const safeModeBadge = wrapper.find('.safemode-badge');
    if (safeModeBadge.exists()) {
      await safeModeBadge.trigger('click');
      expect(wrapper.emitted('toggle-safemode')).toBeTruthy();
    }
  });

  it('RouterContextHeader — maneja router nulo o sin identidad', () => {
    const wrapper = mount(RouterContextHeader, {
      props: {
        router: null,
        latestTelemetry: null,
      },
    });
    expect(wrapper.text()).toContain('MikroTik RouterOS');
    expect(wrapper.text()).toContain('—');
    expect(wrapper.text()).not.toContain('00:00:00');
    expect(wrapper.text()).not.toContain('38°C');
  });

  it('RouterWebFigLayout — omite barra de pestañas redundante y expone toggle .btn-webfig-menu-inline en cabecera de módulo', async () => {
    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: { id: 'r-01', display_name: 'r111', ros_identity: 'r111' },
      headers: new Headers(),
    });

    const wrapper = mount(RouterWebFigLayout, {
      global: {
        stubs: { RouterView: true },
      },
    });
    await flushPromises();

    // Verifica que la barra de pestañas redundante fue eliminada
    expect(wrapper.find('.webfig-tabs-bar').exists()).toBe(false);
    expect(wrapper.find('.webfig-tab').exists()).toBe(false);

    // Verifica que el botón inline de menú móvil/tablet (<= 1024px) está integrado en la barra del módulo
    const inlineMenuBtn = wrapper.find('.btn-webfig-menu-inline');
    expect(inlineMenuBtn.exists()).toBe(true);

    const sidebar = wrapper.findComponent(RouterSidebarMenu);
    expect(sidebar.props('isOpenMobile')).toBe(false);

    await inlineMenuBtn.trigger('click');
    expect(sidebar.props('isOpenMobile')).toBe(true);

    // Verifica botón de guía contextual del módulo
    const helpBtn = wrapper.find('#btn-webfig-module-help');
    expect(helpBtn.exists()).toBe(true);
    await helpBtn.trigger('click');
  });

  it('RouterSidebarMenu — navega por todos los módulos nativos y de capa 2', async () => {
    vi.spyOn(http, 'get').mockResolvedValueOnce({
      status: 200,
      data: {
        items: [
          { ros_path: 'mpls', title: 'MPLS Protocol', category: 'Transport', is_singleton: false },
          { ros_path: 'snmp', title: 'SNMP', category: 'Management', is_singleton: true },
        ],
      },
      headers: new Headers(),
    });

    const wrapper = mount(RouterSidebarMenu, {
      props: {
        routerId: 'r-01',
        isOpenMobile: true,
      },
    });
    await flushPromises();

    const buttons = wrapper.findAll('.nav-item');
    expect(buttons.length).toBeGreaterThan(0);
    // Click en todos los botones para cubrir navigateTo y navigateToLayer2
    for (const btn of buttons) {
      await btn.trigger('click');
    }
    expect(mockPush).toHaveBeenCalled();

    // Cerrar menú móvil
    const closeMobileBtn = wrapper.find('.btn-close-sidebar');
    if (closeMobileBtn.exists()) {
      await closeMobileBtn.trigger('click');
      expect(wrapper.emitted('close-mobile')).toBeTruthy();
    }

    // Click en backdrop
    const backdrop = wrapper.find('.sidebar-backdrop');
    if (backdrop.exists()) {
      await backdrop.trigger('click');
    }
  });

  it('RouterSidebarMenu — maneja fallo en catálogo usando estático', async () => {
    vi.spyOn(http, 'get').mockRejectedValueOnce(new Error('Network fail'));
    const wrapper = mount(RouterSidebarMenu, {
      props: { routerId: 'r-01', isOpenMobile: false },
    });
    await flushPromises();
    expect(wrapper.find('aside').exists()).toBe(true);
    expect(wrapper.text()).toContain('Dashboard en Vivo');
    expect(wrapper.text()).toContain('Interfaces & SFP');
    expect(wrapper.findAll('button, a').length).toBeGreaterThan(3);
  });

  it('RouterSidebarMenu & RouterContextHeader — conmutan dinámicamente a inglés al cambiar el locale', async () => {
    const { setLocale } = useI18n();
    setLocale('en');

    const wrapperSidebar = mount(RouterSidebarMenu, {
      props: { routerId: 'r-01', isOpenMobile: false },
    });
    await flushPromises();

    expect(wrapperSidebar.text()).toContain('WebFig v7 Modules');
    expect(wrapperSidebar.text()).toContain('Live Dashboard');
    expect(wrapperSidebar.text()).toContain('Interfaces & SFP DDM');

    const wrapperHeader = mount(RouterContextHeader, {
      props: {
        router: {
          id: 'r-01',
          tenant_id: 't-01',
          display_name: 'Core-01',
          ip_address: '10.0.0.1',
          api_port: 8728,
          network_role: 'CORE',
          admin_state: 'PRODUCTION',
          ssl_trust_status: 'TRUSTED_PINNED',
          ros_version: '7.16',
          is_reachable: true,
          tags: [],
        },
        latestTelemetry: null,
      },
    });

    expect(wrapperHeader.text()).toContain('Switch Router...');
    expect(wrapperHeader.text()).toContain('Free RAM:');

    // Restaurar a español
    setLocale('es');
  });

  it('RouterWebFigLayout — coordina cabecera, tabs, mock telemetry tick y ciclo de vida', async () => {
    vi.useFakeTimers();

    class MockWebSocket {
      url: string;
      onopen: (() => void) | null = null;
      onmessage: ((ev: MessageEvent | { data: string }) => void) | null = null;
      onerror: ((ev: Event) => void) | null = null;
      onclose: (() => void) | null = null;
      constructor(url: string) {
        this.url = url;
        setTimeout(() => {
          if (this.onopen) this.onopen();
          if (this.onmessage) {
            this.onmessage({ data: JSON.stringify({ type: 'TELEMETRY_TICK', cpuLoadPct: 22 }) });
            this.onmessage({ data: JSON.stringify({ cpuLoadPct: 35 }) });
            this.onmessage({ data: JSON.stringify({ other: true }) });
            this.onmessage({ data: 'invalid json tick' });
          }
          if (this.onerror) {
            this.onerror(new Event('error'));
          }
          if (this.onclose) {
            this.onclose();
          }
        }, 10);
      }
      close() {
        if (this.onclose) this.onclose();
      }
    }
    vi.stubGlobal('WebSocket', MockWebSocket);

    vi.spyOn(http, 'get')
      .mockResolvedValueOnce({
        status: 200,
        data: {
          id: 'r-01',
          display_name: 'Core Router Test',
          ip_address: '192.168.88.1',
        },
        headers: new Headers(),
      })
      .mockResolvedValueOnce({
        status: 200,
        data: [],
        headers: new Headers(),
      });

    const wrapper = mount(RouterWebFigLayout, {
      global: {
        stubs: { RouterView: true },
      },
    });
    await flushPromises();

    // Avanzar temporizador simulado para ejecutar socket events y tick de mock telemetry
    vi.advanceTimersByTime(2500);
    await flushPromises();

    expect(wrapper.find('.webfig-console-layout').exists()).toBe(true);

    const { useWebFigStore } = await import('@/stores/useWebFigStore');
    const webFigStore = useWebFigStore();

    // Toggle safemode on (inicia 60s) mediante botón DOM en cabecera
    const safemodeBtn = wrapper.find('.safemode-badge');
    expect(safemodeBtn.exists()).toBe(true);
    await safemodeBtn.trigger('click');
    await flushPromises();
    expect(webFigStore.isSafeModeActive).toBe(true);

    // Toggle safemode off (confirma en backend y desactiva)
    vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      data: { status: 'confirmed' },
      headers: new Headers(),
    });
    await safemodeBtn.trigger('click');
    await flushPromises();
    expect(webFigStore.isSafeModeActive).toBe(false);

    // Unmount para probar disconnectWebSocket y limpieza de buffers
    wrapper.unmount();
    vi.useRealTimers();
  });

  it('RouterWebFigLayout — fallback sin WebSocket en window', async () => {
    const win = window as unknown as Record<string, unknown>;
    const originalWS = win.WebSocket;
    delete win.WebSocket;
    const wrapper = mount(RouterWebFigLayout, {
      global: { stubs: { RouterView: true } },
    });
    await flushPromises();
    expect(wrapper.find('.webfig-console-layout').exists()).toBe(true);
    expect(wrapper.find('#webfig-main-view').attributes('role')).toBe('region');
    expect(wrapper.find('#btn-webfig-module-help').exists()).toBe(true);
    wrapper.unmount();
    win.WebSocket = originalWS;
  });

  it('RouterWebFigLayout — fallback ante excepción de constructor WebSocket', async () => {
    vi.stubGlobal(
      'WebSocket',
      vi.fn().mockImplementation(() => {
        throw new Error('Blocked WS');
      }),
    );
    const wrapper = mount(RouterWebFigLayout, {
      global: { stubs: { RouterView: true } },
    });
    await flushPromises();
    expect(wrapper.find('.webfig-console-layout').exists()).toBe(true);
    expect(wrapper.find('.webfig-module-help-bar').exists()).toBe(true);
    expect(wrapper.find('#btn-webfig-menu-inline').exists()).toBe(true);
    wrapper.unmount();
  });

  it('RouterWebFigLayout — RouterContextHeader refleja inmediatamente cambios reactivos de webFigStore.currentRouter (Spec 67)', async () => {
    class MockWS {
      close = vi.fn();
    }
    vi.stubGlobal('WebSocket', MockWS);

    const { useWebFigStore } = await import('@/stores/useWebFigStore');
    const { useInventoryStore } = await import('@/stores/useInventoryStore');
    const webFigStore = useWebFigStore();
    const inventoryStore = useInventoryStore();

    const initialRouter: RouterItem = {
      id: 'r-01',
      tenant_id: 't-1',
      display_name: 'Initial-Display',
      ros_identity: 'Initial-Identity',
      ip_address: '10.0.0.1',
      api_port: 443,
      ros_version: '7.16.1',
      model: 'CCR2004',
      is_reachable: true,
      admin_state: 'PRODUCTION',
      ssl_trust_status: 'TRUSTED_PINNED',
    };

    inventoryStore.setRouters([initialRouter]);
    webFigStore.setCurrentRouter(initialRouter);

    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: initialRouter,
      headers: new Headers(),
    });

    const wrapper = mount(RouterWebFigLayout, {
      global: { stubs: { RouterView: true } },
    });
    await flushPromises();

    expect(wrapper.text()).toContain('Initial-Display');

    // Actualizar reactivamente webFigStore.currentRouter sin recargar
    webFigStore.setCurrentRouter({
      ...initialRouter,
      display_name: 'Updated-Live-Display',
      ros_identity: 'Updated-Live-Identity',
    });
    await flushPromises();

    expect(wrapper.text()).toContain('Updated-Live-Display');

    wrapper.unmount();
  });

  it('RouterWebFigLayout — carga inventoryStore.fetchRouters al montar si routers está vacío y omite si ya existe (Scenario 130)', async () => {
    class MockWS {
      close = vi.fn();
    }
    vi.stubGlobal('WebSocket', MockWS);

    const { useInventoryStore } = await import('@/stores/useInventoryStore');
    const inventoryStore = useInventoryStore();

    const routerPrimary: RouterItem = {
      id: '01928000-0000-7000-8000-000000000001',
      tenant_id: 't-1',
      display_name: 'CCR2004-Core-01',
      ros_identity: 'CCR2004-Core-01',
      ip_address: '10.0.0.1',
      api_port: 443,
      ros_version: '7.16.1',
      model: 'CCR2004',
      is_reachable: true,
      admin_state: 'PRODUCTION',
      ssl_trust_status: 'TRUSTED_PINNED',
    };
    const routerSecondary: RouterItem = {
      ...routerPrimary,
      id: '01928900-aaaa-7bbb-8ccc-111122223333',
      display_name: 'RB4011-Edge',
      ros_identity: 'RB4011-Edge',
      ip_address: '10.0.0.2',
    };

    const fetchRoutersSpy = vi
      .spyOn(inventoryStore, 'fetchRouters')
      .mockImplementation(async () => {
        inventoryStore.setRouters([routerPrimary, routerSecondary]);
      });

    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: routerPrimary,
      headers: new Headers(),
    });

    const wrapper = mount(RouterWebFigLayout, {
      global: { stubs: { RouterView: true } },
    });
    await flushPromises();

    expect(fetchRoutersSpy).toHaveBeenCalledTimes(1);
    const switcher = wrapper.find('#header-router-switcher');
    const targetOpt = switcher.find('option[value="01928900-aaaa-7bbb-8ccc-111122223333"]');
    expect(targetOpt.exists()).toBe(true);
    wrapper.unmount();

    // Si el inventario ya está poblado antes de montar, no repite fetchRouters()
    fetchRoutersSpy.mockClear();
    const wrapperSecond = mount(RouterWebFigLayout, {
      global: { stubs: { RouterView: true } },
    });
    await flushPromises();
    expect(fetchRoutersSpy).not.toHaveBeenCalled();
    wrapperSecond.unmount();
  });

  it('RouterLiveDashboardView — renderiza canvas determinista y cambia ventanas de tiempo', async () => {
    const { useLiveTelemetryStore } = await import('@/stores/useLiveTelemetryStore');
    const telStore = useLiveTelemetryStore();

    // Inyectar 3 puntos antes de montar para que onMounted llame drawCanvasCharts con length >= 2
    telStore.pushTelemetryPoint({
      timestampEpoch: 1700000000,
      timestampIso: new Date().toISOString(),
      cpuLoadPct: 35,
      freeMemoryPct: 65,
      rxBps: 1500000000, // 1.5 Gbps
      txBps: 800000000,
      temperatureC: 42,
    });
    telStore.pushTelemetryPoint({
      timestampEpoch: 1700000002,
      timestampIso: new Date().toISOString(),
      cpuLoadPct: 40,
      freeMemoryPct: 60,
      rxBps: 450, // 450 bps
      txBps: 50000, // 50 kbps
      temperatureC: 43,
    });
    telStore.pushTelemetryPoint({
      timestampEpoch: 1700000004,
      timestampIso: new Date().toISOString(),
      cpuLoadPct: 80,
      freeMemoryPct: 20,
      rxBps: 20000000, // 20 Mbps
      txBps: 10000000, // 10 Mbps
      temperatureC: 45,
    });

    const wrapper = mount(RouterLiveDashboardView);
    await flushPromises();

    // Empujar punto adicional tras montar para activar watch con drawCanvasCharts en modo determinista
    telStore.pushTelemetryPoint({
      timestampEpoch: 1700000006,
      timestampIso: new Date().toISOString(),
      cpuLoadPct: 55,
      freeMemoryPct: 45,
      rxBps: 450, // < 1000 bps para formatBps
      txBps: 0, // 0 bps para formatBps
      temperatureC: 43,
    });
    await flushPromises();

    const cpuTag = wrapper.find('#cpu-chart-scale-tag');
    const trafficTag = wrapper.find('#traffic-chart-scale-tag');
    expect(cpuTag.exists()).toBe(true);
    expect(trafficTag.exists()).toBe(true);

    const windowBtns = wrapper.findAll('.btn-window');
    for (const btn of windowBtns) {
      await btn.trigger('click');
      await flushPromises();
      expect(wrapper.find('#cpu-chart-scale-tag').text()).toContain('pts');
      expect(wrapper.find('#traffic-chart-scale-tag').text()).toContain('Escala:');
    }

    const ifaceSelect = wrapper.find('select');
    if (ifaceSelect.exists()) {
      await ifaceSelect.setValue('ether2-LAN');
      await ifaceSelect.trigger('change');
    }

    // Semáforo accesible WCAG 2.1 AA de severidad CPU
    const badge = wrapper.find('[data-testid="cpu-severity-badge"]');
    expect(badge.exists()).toBe(true);
    expect(badge.text()).toContain('Nominal');

    // Elevar CPU al umbral Elevada (78%) y luego Crítica (92%)
    telStore.pushTelemetryPoint({
      timestampEpoch: 1700000008,
      timestampIso: new Date().toISOString(),
      cpuLoadPct: 78,
      freeMemoryPct: 40,
      rxBps: 1000,
      txBps: 1000,
      temperatureC: 44,
    });
    await flushPromises();
    expect(wrapper.find('[data-testid="cpu-severity-badge"]').text()).toContain('Elevada');

    telStore.pushTelemetryPoint({
      timestampEpoch: 1700000010,
      timestampIso: new Date().toISOString(),
      cpuLoadPct: 92,
      freeMemoryPct: 30,
      rxBps: 1000,
      txBps: 1000,
      temperatureC: 46,
    });
    await flushPromises();
    expect(wrapper.find('[data-testid="cpu-severity-badge"]').text()).toContain('Crítica');

    wrapper.unmount();
  });

  it('RouterLiveDashboardView — reinicio de router envía { reason } y gestiona doble confirmación RgConfirmModal (Spec 73)', async () => {
    const postSpy = vi.spyOn(http, 'post').mockResolvedValue({
      status: 200,
      data: { status: 'REBOOT_INITIATED', reason: 'Reinicio manual desde Dashboard WebFig Live' },
      headers: new Headers(),
    });

    const wrapper = mount(RouterLiveDashboardView);
    await flushPromises();

    const btnReboot = wrapper.find('#btn-reboot-router');
    expect(btnReboot.exists()).toBe(true);

    // Cancelar en el paso 1 no dispara POST
    await btnReboot.trigger('click');
    await flushPromises();
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(true);
    await wrapper.find('.btn-confirm-cancel').trigger('click');
    await flushPromises();
    expect(postSpy).not.toHaveBeenCalled();

    // Paso 1 -> Paso 2 -> Confirmación final
    await btnReboot.trigger('click');
    await flushPromises();
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();
    expect(wrapper.find('[role="alertdialog"]').text()).toContain('CONFIRMACIÓN FINAL');

    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();

    expect(postSpy).toHaveBeenCalledWith(expect.stringContaining('/webfig/system/reboot'), {
      reason: 'Reinicio manual desde Dashboard WebFig Live',
    });

    const banner = wrapper.find('.banner--success');
    expect(banner.exists()).toBe(true);
    expect(banner.text()).toContain('Orden de reinicio enviada exitosamente');

    postSpy.mockRestore();
    wrapper.unmount();
  });

  it('RouterLiveDashboardView — reinicio de router interceptado por Maker-Checker maneja HTTP 202 (Spec 73)', async () => {
    const postSpy = vi.spyOn(http, 'post').mockResolvedValue({
      status: 202,
      data: {
        status: 'INTERCEPTED_FOR_APPROVAL',
        detail: 'Solicitud de reinicio enviada a la bandeja de aprobación Maker-Checker.',
      },
      headers: new Headers(),
    });

    const wrapper = mount(RouterLiveDashboardView);
    await flushPromises();

    const btnReboot = wrapper.find('#btn-reboot-router');
    await btnReboot.trigger('click');
    await flushPromises();
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();

    const banner = wrapper.find('.banner--success');
    expect(banner.exists()).toBe(true);
    expect(banner.text()).toContain('Maker-Checker');

    postSpy.mockRestore();
    wrapper.unmount();
  });

  it('RouterLiveDashboardView — modal cambiar identidad precarga datos y sincroniza webFigStore e inventoryStore reactivamente (Spec 67)', async () => {
    const { useWebFigStore } = await import('@/stores/useWebFigStore');
    const { useInventoryStore } = await import('@/stores/useInventoryStore');
    const webFigStore = useWebFigStore();
    const inventoryStore = useInventoryStore();

    const sampleRouter: RouterItem = {
      id: 'r-01',
      tenant_id: 't-1',
      display_name: 'Edge-Router-01',
      ros_identity: 'CCR2004-Old',
      ip_address: '192.168.88.1',
      api_port: 443,
      ros_version: '7.16.1',
      model: 'CCR2004',
      is_reachable: true,
      admin_state: 'PRODUCTION',
      ssl_trust_status: 'TRUSTED_PINNED',
    };

    webFigStore.setCurrentRouter(sampleRouter);
    inventoryStore.setRouters([sampleRouter]);

    const patchSpy = vi.spyOn(http, 'patch').mockResolvedValue({
      status: 200,
      data: {
        name: 'CCR2004-NewIdentity',
        ros_identity: 'CCR2004-NewIdentity',
        display_name: 'CCR2004-NewIdentity',
      },
      headers: new Headers(),
    });

    const wrapper = mount(RouterLiveDashboardView);
    await flushPromises();

    // Abrir modal de identidad
    const btnOpen = wrapper.find('#btn-change-identity');
    expect(btnOpen.exists()).toBe(true);
    await btnOpen.trigger('click');
    await flushPromises();

    // Verificar que el input precargó el identity vigente
    const inputIdentity = wrapper.find<HTMLInputElement>('#input-router-identity');
    expect(inputIdentity.exists()).toBe(true);
    expect(inputIdentity.element.value).toBe('CCR2004-Old');

    // Cambiar el valor del input
    await inputIdentity.setValue('CCR2004-NewIdentity');

    // Verificar presencia del checkbox de sincronización de display_name
    const chkSync = wrapper.find<HTMLInputElement>('#chk-sync-display-name');
    expect(chkSync.exists()).toBe(true);
    expect(chkSync.element.checked).toBe(true);

    // Enviar el formulario (sin doble disparador @click, vía submit del formulario)
    const btnSubmit = wrapper.find('#btn-confirm-identity');
    expect(btnSubmit.exists()).toBe(true);
    await wrapper.find('.modal-form').trigger('submit');
    await flushPromises();

    // Comprobar llamada HTTP PATCH
    expect(patchSpy).toHaveBeenCalledWith('/api/v1/routers/r-01/webfig/system/identity', {
      name: 'CCR2004-NewIdentity',
      sync_display_name: true,
    });

    // Comprobar actualización reactiva en stores
    expect(webFigStore.currentRouter?.ros_identity).toBe('CCR2004-NewIdentity');
    expect(webFigStore.currentRouter?.display_name).toBe('CCR2004-NewIdentity');

    const invRouter = inventoryStore.routers.find((r) => r.id === 'r-01');
    expect(invRouter?.ros_identity).toBe('CCR2004-NewIdentity');
    expect(invRouter?.display_name).toBe('CCR2004-NewIdentity');

    // Comprobar banner de éxito
    const successBanner = wrapper.find('#banner-identity-success');
    expect(successBanner.exists()).toBe(true);
    expect(successBanner.text()).toContain('CCR2004-NewIdentity');

    wrapper.unmount();
  });

  it('RouterLiveDashboardView — activa Safe Mode 60s y captura Maker-Checker HTTP 202 al cambiar identidad', async () => {
    const { useWebFigStore } = await import('@/stores/useWebFigStore');
    const webFigStore = useWebFigStore();
    webFigStore.stopSafeMode();
    webFigStore.dismissMakerCheckerPending();

    vi.spyOn(http, 'get').mockResolvedValue({ status: 200, data: [], headers: new Headers() });
    vi.spyOn(http, 'patch')
      .mockResolvedValueOnce({
        status: 200,
        data: {
          name: 'CCR2004-Safe',
          _safemode: { job_name: 'sm-id-1', expires_in: 60, summary: 'Identidad' },
        },
        headers: new Headers(),
      })
      .mockResolvedValueOnce({
        status: 202,
        isMakerCheckerIntercepted: true,
        data: { status: 'INTERCEPTED_FOR_APPROVAL', approval_request_id: 'appr-id-202' },
        headers: new Headers(),
      });

    const wrapper = mount(RouterLiveDashboardView);
    await flushPromises();

    await wrapper.find('#btn-change-identity').trigger('click');
    await wrapper.find('#input-router-identity').setValue('CCR2004-Safe');
    await wrapper.find('.modal-form').trigger('submit');
    await flushPromises();
    expect(webFigStore.isSafeModeActive).toBe(true);

    await wrapper.find('#btn-change-identity').trigger('click');
    await wrapper.find('#input-router-identity').setValue('CCR2004-MC');
    await wrapper.find('.modal-form').trigger('submit');
    await flushPromises();
    expect(webFigStore.isMakerCheckerPending).toBe(true);

    webFigStore.stopSafeMode();
    webFigStore.dismissMakerCheckerPending();
    wrapper.unmount();
  });

  it('RouterLiveDashboardView — sincronizar hardware actualiza webFigStore e inventoryStore reactivamente (Spec 67)', async () => {
    const { useWebFigStore } = await import('@/stores/useWebFigStore');
    const { useInventoryStore } = await import('@/stores/useInventoryStore');
    const webFigStore = useWebFigStore();
    const inventoryStore = useInventoryStore();

    const sampleRouter: RouterItem = {
      id: 'r-01',
      tenant_id: 't-1',
      display_name: 'Edge-OldName',
      ros_identity: 'Identity-Old',
      ip_address: '192.168.88.1',
      api_port: 443,
      ros_version: '7.16.1',
      model: 'CCR2004',
      is_reachable: true,
      admin_state: 'PRODUCTION',
      ssl_trust_status: 'TRUSTED_PINNED',
    };

    webFigStore.setCurrentRouter(sampleRouter);
    inventoryStore.setRouters([sampleRouter]);

    vi.spyOn(http, 'post').mockResolvedValue({
      status: 200,
      data: {
        ...sampleRouter,
        display_name: 'Identity-Synced',
        ros_identity: 'Identity-Synced',
        ros_version: '7.16.2',
      },
      headers: new Headers(),
    });

    const wrapper = mount(RouterLiveDashboardView);
    await flushPromises();

    const btnSync = wrapper.find('#btn-sync-discovery');
    expect(btnSync.exists()).toBe(true);
    await btnSync.trigger('click');
    await flushPromises();

    expect(webFigStore.currentRouter?.ros_identity).toBe('Identity-Synced');
    expect(inventoryStore.routers.find((r) => r.id === 'r-01')?.ros_identity).toBe(
      'Identity-Synced',
    );

    wrapper.unmount();
  });

  it('InterfacesAndSfpView — navega subpestañas y abre modal SFP DDM', async () => {
    vi.spyOn(http, 'post').mockResolvedValue({
      status: 200,
      data: {
        interface_name: 'sfp-plus1',
        tx_power_dbm: -2.4,
        rx_power_dbm: -18.2,
        optical_health: 'OPTIMAL',
        temperature_c: 41,
        voltage_v: 3.3,
        wavelength_nm: 1310,
      },
      headers: new Headers(),
    });

    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: {
        items: [
          {
            id: '*1',
            name: 'sfp-plus1',
            type: 'ether',
            is_sfp: true,
            mac_address: '00:0C:42:00:11:22',
            mtu: 1500,
            running: true,
            disabled: false,
            rx_bps: 1250000, // Mbps
            tx_bps: 450, // bps
          },
          {
            id: '*2',
            name: 'ether1',
            type: 'ether',
            is_sfp: false,
            running: true,
            disabled: false,
            rx_bps: 5000, // kbps
            tx_bps: 0, // 0 bps
          },
          { id: '*3', name: 'vlan10', type: 'vlan', running: true, disabled: false },
          { id: '*4', name: 'br0', type: 'bridge', running: true, disabled: false },
          { id: '*5', name: 'wg0', type: 'wireguard', running: true, disabled: false },
          { id: '*6', name: 'wlan1', type: 'wlan', running: true, disabled: false },
          { id: '*7', name: 'wifi1', type: 'wifi', running: true, disabled: false },
        ],
      },
      headers: new Headers(),
    });

    const wrapper = mount(InterfacesAndSfpView);
    await flushPromises();

    // Filtros de subpestañas
    const tabBtns = wrapper.findAll('.btn-subtab');
    expect(tabBtns.length).toBeGreaterThan(2);
    for (const btn of tabBtns) {
      await btn.trigger('click');
      await flushPromises();
    }

    // Regresar a tab sfp y abrir modal DDM
    await tabBtns[2].trigger('click'); // sfp
    await flushPromises();

    const ddmBtn = wrapper.find('.btn-ddm');
    if (ddmBtn.exists()) {
      await ddmBtn.trigger('click');
      await flushPromises();
      expect(wrapper.find('.rg-modal-backdrop').exists()).toBe(true);

      const closeModal = wrapper.find('.btn-close');
      if (closeModal.exists()) {
        await closeModal.trigger('click');
      }
    }
  });

  it('InterfacesAndSfpView — fallback ante error de red y health classes', async () => {
    vi.spyOn(http, 'get').mockRejectedValue(new Error('Network error'));
    const wrapper = mount(InterfacesAndSfpView);
    await flushPromises();
    expect(wrapper.exists()).toBe(true);

    // Abrir DDM con fallback mock
    const ddmBtn = wrapper.find('.btn-ddm');
    if (ddmBtn.exists()) {
      await ddmBtn.trigger('click');
      await flushPromises();
    }
  });

  it('InterfacesAndSfpView — muestra interfaces WireGuard con type="wg" nativo de RouterOS v7 y permite editarlas/eliminarlas (Spec 96)', async () => {
    const getSpy = vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: [
        {
          '.id': '*2',
          name: 'ether1',
          type: 'ether',
          'mac-address': '50:00:00:01:00:00',
          mtu: '1500',
          running: 'true',
          disabled: 'false',
        },
        {
          '.id': '*B',
          name: 'miprueba',
          type: 'wg',
          mtu: '1420',
          running: 'true',
          disabled: 'false',
        },
      ],
      headers: new Headers(),
    });
    const patchSpy = vi.spyOn(http, 'patch').mockResolvedValue({
      status: 200,
      data: { status: 'OK' },
      headers: new Headers(),
    });
    const deleteSpy = vi.spyOn(http, 'delete').mockResolvedValue({
      status: 200,
      data: { status: 'OK' },
      headers: new Headers(),
    });

    const wrapper = mount(InterfacesAndSfpView);
    await flushPromises();

    // Seleccionar la pestaña WireGuard
    const wgTabBtn = wrapper.findAll('.btn-subtab').find((b) => b.text() === 'WireGuard');
    expect(wgTabBtn).toBeDefined();
    await wgTabBtn!.trigger('click');
    await flushPromises();

    // Debe renderizar el túnel 'miprueba' aunque RouterOS v7 devuelva type: 'wg'
    expect(wrapper.text()).toContain('miprueba');
    expect(wrapper.text()).toContain('1420');

    // No debe mostrar el botón Cable Test sobre una interfaz WireGuard
    expect(wrapper.text()).not.toContain('Cable Test');

    // Editar la interfaz WireGuard debe llamar a /webfig/interfaces/wireguard/*B
    const editBtn = wrapper.find('button[aria-label="Editar interfaz"]');
    expect(editBtn.exists()).toBe(true);
    await editBtn.trigger('click');
    await flushPromises();

    const editForm = wrapper.find('.modal-form');
    expect(editForm.exists()).toBe(true);
    await editForm.trigger('submit.prevent');
    await flushPromises();

    expect(patchSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/interfaces/wireguard/*B',
      expect.objectContaining({ name: 'miprueba', mtu: 1420 }),
    );

    // Eliminar la interfaz WireGuard desde la pestaña WireGuard vía RgConfirmModal
    const delBtn = wrapper.find('button[aria-label="Eliminar interfaz WireGuard"]');
    expect(delBtn.exists()).toBe(true);
    await delBtn.trigger('click');
    await flushPromises();
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(true);
    await wrapper.find('.btn-confirm-cancel').trigger('click');
    await flushPromises();
    expect(deleteSpy).not.toHaveBeenCalled();

    await delBtn.trigger('click');
    await flushPromises();
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();

    expect(deleteSpy).toHaveBeenCalledWith('/api/v1/routers/r-01/webfig/interfaces/wireguard/*B');

    getSpy.mockRestore();
    patchSpy.mockRestore();
    deleteSpy.mockRestore();
    wrapper.unmount();
  });

  it('FirewallRulesView — gestiona reglas, modales, reseteo de contadores y Safe Mode', async () => {
    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: {
        items: [
          {
            id: '*1',
            chain: 'input',
            action: 'accept',
            bytes: 1000000001,
            packets: 200,
            disabled: false,
            dynamic: false,
            invalid: false,
          },
          {
            id: '*2',
            chain: 'forward',
            action: 'drop',
            bytes: 500, // B
            packets: 50,
            disabled: false,
            dynamic: false,
            invalid: false,
          },
          {
            id: '*3',
            chain: 'output',
            action: 'accept',
            bytes: 5000, // KB
            packets: 1,
            disabled: false,
            dynamic: false,
            invalid: false,
          },
        ],
      },
      headers: new Headers(),
    });

    const postSpyInit = vi.spyOn(http, 'post').mockResolvedValue({
      status: 200,
      data: { success: true },
      headers: new Headers(),
    });

    const patchSpy = vi.spyOn(http, 'patch').mockResolvedValue({
      status: 200,
      data: { success: true },
      headers: new Headers(),
    });

    const deleteSpy = vi.spyOn(http, 'delete').mockResolvedValue({
      status: 200,
      data: { success: true },
      headers: new Headers(),
    });

    const wrapper = mount(FirewallRulesView);
    await flushPromises();

    // Cambiar pestañas
    const tabs = wrapper.findAll('.btn-subtab');
    for (const btn of tabs) {
      await btn.trigger('click');
      await flushPromises();
    }
    await tabs[0].trigger('click');
    await flushPromises();

    // Filtro cadena
    const select = wrapper.find('#filter-chain-select');
    await select.setValue('all');
    await select.trigger('change');

    // Botón + Nueva Regla -> crear vía formulario modal DOM
    const btnNewRule = wrapper.find('.btn-primary-action');
    expect(btnNewRule.exists()).toBe(true);
    await btnNewRule.trigger('click');
    await flushPromises();
    expect(wrapper.find('#rule-modal-title').exists()).toBe(true);

    await wrapper.find('#rule-chain').setValue('forward');
    await wrapper.find('#rule-action').setValue('accept');
    await wrapper.find('#rule-comment').setValue('Test rule');
    await wrapper.find('form.modal-form').trigger('submit.prevent');
    await flushPromises();
    expect(postSpyInit).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/firewall/ip/filter',
      expect.objectContaining({ chain: 'forward', action: 'accept', comment: 'Test rule' }),
    );

    // Editar regla existente vía botón de fila
    const getFwRowBtns = () => wrapper.findAll('tbody tr .row-actions-group button');
    expect(getFwRowBtns().length).toBeGreaterThanOrEqual(4);
    await getFwRowBtns()[0].trigger('click');
    await flushPromises();
    expect(wrapper.find('#rule-modal-title').exists()).toBe(true);
    await wrapper.find('#rule-comment').setValue('Updated comment');
    await wrapper.find('form.modal-form').trigger('submit.prevent');
    await flushPromises();
    expect(patchSpy).toHaveBeenCalledWith(
      expect.stringContaining('/webfig/firewall/ip/filter/*1'),
      expect.objectContaining({ comment: 'Updated comment' }),
    );

    // Duplicar regla vía botón de fila y cerrar modal
    await getFwRowBtns()[2].trigger('click');
    await flushPromises();
    expect(wrapper.find('#rule-modal-title').exists()).toBe(true);
    await wrapper.find('form.modal-form .btn-cancel').trigger('click');
    await flushPromises();

    // Toggle regla vía botón de fila
    await getFwRowBtns()[1].trigger('click');
    await flushPromises();
    expect(patchSpy).toHaveBeenCalledTimes(2);

    // Eliminar regla vía botón de fila + RgConfirmModal (cancelar y confirmar)
    await getFwRowBtns()[3].trigger('click');
    await flushPromises();
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(true);
    expect(deleteSpy).not.toHaveBeenCalled();

    await wrapper.find('.btn-confirm-cancel').trigger('click');
    await flushPromises();
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(false);
    expect(deleteSpy).not.toHaveBeenCalled();

    await getFwRowBtns()[3].trigger('click');
    await flushPromises();
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();
    expect(deleteSpy).toHaveBeenCalledWith(expect.stringContaining('/webfig/firewall/'));
    expect(wrapper.find('.feedback-banner--success[role="status"]').exists()).toBe(true);

    // Reset de contadores vía RgConfirmModal
    const btnReset = wrapper
      .findAll('.btn-secondary-action')
      .find((b) => b.text().includes('Reset Contadores'));
    expect(btnReset).toBeDefined();
    await btnReset!.trigger('click');
    await flushPromises();
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(true);
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();
    expect(postSpyInit).toHaveBeenCalledWith(expect.stringContaining('/reset-counters'));
    expect(wrapper.find('.feedback-banner--success[role="status"]').exists()).toBe(true);

    // Reordenar mediante botón de flecha en RgDataTable (éxito y error fallback)
    const downArrows = wrapper.findAll('.btn-arrow');
    if (downArrows.length > 1) {
      await downArrows[1].trigger('click');
      await flushPromises();
      expect(postSpyInit).toHaveBeenCalledWith(
        expect.stringContaining('/move'),
        expect.objectContaining({ numbers: '*1', destination: '1' }),
      );

      postSpyInit.mockRejectedValueOnce(new Error('Move failed'));
      await downArrows[1].trigger('click');
      await flushPromises();
    }

    // Wizards NAT (Masquerade & Port Forwarding) vía DOM
    await tabs[1].trigger('click');
    await flushPromises();
    const wizardBtns = wrapper.findAll('.btn-wizard-action');
    expect(wizardBtns.length).toBe(2);

    await wizardBtns[0].trigger('click');
    await wrapper.find('#masq-wan').setValue('ether1');
    await wrapper.find('.modal-window form').trigger('submit.prevent');
    await flushPromises();
    expect(wrapper.find('.feedback-banner--success').text()).toContain('Masquerade');
    expect(postSpyInit).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/firewall/ip/nat',
      expect.objectContaining({
        chain: 'srcnat',
        out_interface: 'ether1',
        action: 'masquerade',
      }),
    );

    await wizardBtns[1].trigger('click');
    await wrapper.find('#pf-wan').setValue('ether1');
    await wrapper.find('#pf-proto').setValue('tcp');
    await wrapper.find('#pf-ext-port').setValue('8080');
    await wrapper.find('#pf-int-ip').setValue('192.168.88.50');
    await wrapper.find('#pf-int-port').setValue('80');
    await wrapper.find('.modal-window form').trigger('submit.prevent');
    await flushPromises();
    expect(wrapper.find('.feedback-banner--success').text()).toContain('Redirección de puertos');
    expect(postSpyInit).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/firewall/ip/nat',
      expect.objectContaining({
        chain: 'dstnat',
        dst_port: '8080',
        to_ports: '80',
        action: 'dst-nat',
      }),
    );

    // Verificar intercepción HTTP 202 Maker-Checker para operadores L2 vía DOM
    await tabs[0].trigger('click');
    await flushPromises();
    postSpyInit.mockResolvedValueOnce({
      status: 202,
      isMakerCheckerIntercepted: true,
      data: {
        status: 'INTERCEPTED_FOR_APPROVAL',
        detail: 'Solicitud enviada a la bandeja Maker-Checker para aprobación.',
      },
      headers: new Headers(),
    });
    await wrapper.find('.btn-primary-action').trigger('click');
    await wrapper.find('#rule-chain').setValue('input');
    await wrapper.find('#rule-action').setValue('accept');
    await wrapper.find('#rule-comment').setValue('L2 Maker-Checker Test');
    await wrapper.find('form.modal-form').trigger('submit.prevent');
    await flushPromises();
    expect(wrapper.find('.feedback-banner--success').text()).toContain('Maker-Checker');
  });

  it('FirewallRulesView — conmuta a IPv6 (#btn-fw-proto-ipv6) y permite ver, crear, editar y eliminar reglas en /webfig/firewall/ipv6/* (Spec 98)', async () => {
    const getSpy = vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: [
        {
          '.id': '*v6_1',
          chain: 'input',
          action: 'accept',
          protocol: 'icmpv6',
          'src-address': '2001:db8::/32',
          bytes: 1024,
          packets: 12,
          comment: 'Permitir ICMPv6 NDP',
          disabled: 'false',
        },
      ],
      headers: new Headers(),
    });
    const postSpy = vi.spyOn(http, 'post').mockResolvedValue({
      status: 201,
      data: { ret: '*v6_2' },
      headers: new Headers(),
    });
    const patchSpy = vi.spyOn(http, 'patch').mockResolvedValue({
      status: 200,
      data: { status: 'OK' },
      headers: new Headers(),
    });
    const deleteSpy = vi.spyOn(http, 'delete').mockResolvedValue({
      status: 200,
      data: { status: 'OK' },
      headers: new Headers(),
    });

    const wrapper = mount(FirewallRulesView);
    await flushPromises();

    // Conmutar a protocolo IPv6
    const btnIpv6 = wrapper.find('#btn-fw-proto-ipv6');
    expect(btnIpv6.exists()).toBe(true);
    await btnIpv6.trigger('click');
    await flushPromises();

    expect(getSpy).toHaveBeenCalledWith('/api/v1/routers/r-01/webfig/firewall/ipv6/filter');
    expect(wrapper.text()).toContain('Permitir ICMPv6 NDP');

    // Crear nueva regla IPv6 vía DOM
    await wrapper.find('.btn-primary-action').trigger('click');
    await wrapper.find('#rule-chain').setValue('forward');
    await wrapper.find('#rule-action').setValue('drop');
    await wrapper.find('#rule-protocol').setValue('icmpv6');
    await wrapper.find('#rule-src-addr').setValue('2001:db8:bad::/48');
    await wrapper.find('#rule-comment').setValue('Bloquear prefijo IPv6');
    await wrapper.find('form.modal-form').trigger('submit.prevent');
    await flushPromises();

    expect(postSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/firewall/ipv6/filter',
      expect.objectContaining({
        chain: 'forward',
        action: 'drop',
        protocol: 'icmpv6',
      }),
    );

    // Editar regla IPv6 existente vía botón de fila
    const v6RowBtns = wrapper.findAll('tbody tr .row-actions-group button');
    await v6RowBtns[0].trigger('click');
    await wrapper.find('#rule-chain').setValue('input');
    await wrapper.find('#rule-action').setValue('accept');
    await wrapper.find('#rule-comment').setValue('ICMPv6 Actualizado');
    await wrapper.find('form.modal-form').trigger('submit.prevent');
    await flushPromises();

    expect(patchSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/firewall/ipv6/filter/*v6_1',
      expect.objectContaining({ comment: 'ICMPv6 Actualizado' }),
    );

    // Eliminar regla IPv6 vía botón de fila + RgConfirmModal
    await v6RowBtns[3].trigger('click');
    await flushPromises();
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(true);
    expect(deleteSpy).not.toHaveBeenCalled();

    await wrapper.find('.btn-confirm-cancel').trigger('click');
    await flushPromises();
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(false);
    expect(deleteSpy).not.toHaveBeenCalled();

    await v6RowBtns[3].trigger('click');
    await flushPromises();
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();

    expect(deleteSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/firewall/ipv6/filter/*v6_1',
    );
    expect(wrapper.find('.feedback-banner--success[role="status"]').exists()).toBe(true);

    getSpy.mockRestore();
    postSpy.mockRestore();
    patchSpy.mockRestore();
    deleteSpy.mockRestore();
    wrapper.unmount();
  });

  it('FirewallRulesView — estructura fija de 2 filas (.header-top-row y .header-controls-row), Zero CLS con .subtabs-bar a la izquierda y sincronización de ?proto= en la URL (Spec 107 / Hito 30.30)', async () => {
    mockRouteQuery = { proto: 'ipv6' };
    const getSpy = vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: [],
      headers: new Headers(),
    });

    const wrapper = mount(FirewallRulesView);
    await flushPromises();

    // 1. Verificar estructura fija de 2 filas
    const viewHeader = wrapper.find('.view-header');
    expect(viewHeader.exists()).toBe(true);
    const topRow = viewHeader.find('.header-top-row');
    expect(topRow.exists()).toBe(true);
    const controlsRow = viewHeader.find('.header-controls-row');
    expect(controlsRow.exists()).toBe(true);

    // .proto-switcher está dentro de .header-top-row
    expect(topRow.find('.proto-switcher').exists()).toBe(true);

    // 2. .subtabs-bar está anclada a la izquierda dentro de .header-controls-row y precede a .header-actions
    const subtabsBar = controlsRow.find('.subtabs-bar');
    expect(subtabsBar.exists()).toBe(true);
    const headerActions = controlsRow.find('.header-actions');
    expect(headerActions.exists()).toBe(true);

    // Comprobar orden en el DOM: subtabs-bar precede a header-actions dentro de .header-controls-row
    const controlsChildren = controlsRow.element.children;
    expect(controlsChildren[0].classList.contains('subtabs-bar')).toBe(true);
    expect(controlsChildren[1].classList.contains('header-actions')).toBe(true);

    // 3. Conmutar a la pestaña NAT en IPv4 no altera el orden ni posición de .subtabs-bar
    const btnIp = wrapper.find('#btn-fw-proto-ip');
    await btnIp.trigger('click');
    await flushPromises();

    expect(mockReplace).toHaveBeenCalledWith({ query: {} });

    // Clic en pestaña NAT
    const natTabBtn = wrapper.findAll('.btn-subtab').find((btn) => btn.text().includes('NAT'));
    expect(natTabBtn).toBeDefined();
    await natTabBtn!.trigger('click');
    await flushPromises();

    // Los botones de wizard aparecen dentro de .header-actions sin desplazar .subtabs-bar
    expect(headerActions.text()).toContain('Masquerade');
    expect(headerActions.text()).toContain('Port Forwarding');
    expect(controlsRow.element.children[0].classList.contains('subtabs-bar')).toBe(true);

    // Conmutar a IPv6 sincroniza ?proto=ipv6
    const btnIpv6 = wrapper.find('#btn-fw-proto-ipv6');
    await btnIpv6.trigger('click');
    await flushPromises();

    expect(mockReplace).toHaveBeenCalledWith({ query: { proto: 'ipv6' } });

    getSpy.mockRestore();
    wrapper.unmount();
  });

  it('RoutingBgpOspfView — cambia entre pestañas BGP, OSPF, Rutas y PBR operando vía DOM', async () => {
    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes('routing/ospf')) {
        return {
          status: 200,
          data: {
            items: [
              {
                id: '*1',
                instance: 'default',
                router_id: '10.0.0.1',
                address: '10.0.0.2',
                interface: 'ether2',
                state: 'full',
                priority: 1,
              },
            ],
          },
          headers: new Headers(),
        };
      }
      if (url.includes('ip/routes')) {
        return {
          status: 200,
          data: {
            items: [
              {
                id: '*r1',
                dst_address: '10.50.0.0/16',
                gateway: '192.168.1.254',
                distance: 2,
                routing_table: 'main',
                check_gateway: 'ping',
                active: true,
                disabled: false,
              },
            ],
          },
          headers: new Headers(),
        };
      }
      return {
        status: 200,
        data: {
          items: [
            {
              id: '*1',
              name: 'peer-1',
              remote_address: '198.51.100.1',
              remote_as: 65001,
              state: 'established',
              uptime: '1d',
              prefixes_received: 10,
              prefixes_sent: 5,
            },
          ],
        },
        headers: new Headers(),
      };
    });

    const wrapper = mount(RoutingBgpOspfView);
    await flushPromises();

    const tabs = wrapper.findAll('.btn-subtab');
    for (const btn of tabs) {
      await btn.trigger('click');
      await flushPromises();
    }

    // Rutas Estáticas vía DOM
    await tabs[2].trigger('click');
    await flushPromises();
    await wrapper.find('.header-actions .btn-cyan').trigger('click');
    await wrapper.find('#route-dst').setValue('10.50.0.0/16');
    await wrapper.find('#route-gw').setValue('192.168.1.254');
    await wrapper.find('#route-dist').setValue('2');
    await wrapper.find('#route-check').setValue('ping');
    await wrapper.find('#route-table').setValue('main');
    await wrapper.find('#route-comm').setValue('Branch Office');
    const postSpy = vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      data: { ret: '*r1' },
      headers: new Headers(),
    });
    await wrapper.find('.modal-window form').trigger('submit.prevent');
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/ip/routes',
      expect.objectContaining({ dst_address: '10.50.0.0/16', gateway: '192.168.1.254' }),
    );
    expect(wrapper.find('.alert-success').text()).toContain('10.50.0.0/16');

    // Toggle & Delete Route vía botones de fila y RgConfirmModal
    const patchSpy = vi.spyOn(http, 'patch').mockResolvedValueOnce({
      status: 200,
      data: {},
      headers: new Headers(),
    });
    const routeBtns = wrapper.findAll('tbody tr .actions-col button');
    await routeBtns[1].trigger('click');
    await flushPromises();
    expect(patchSpy).toHaveBeenCalledWith('/api/v1/routers/r-01/webfig/ip/routes/*r1', {
      disabled: true,
    });

    const deleteRouteSpy = vi
      .spyOn(http, 'delete')
      .mockResolvedValueOnce({ status: 200, data: {}, headers: new Headers() });
    await routeBtns[2].trigger('click');
    await flushPromises();
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(true);
    expect(deleteRouteSpy).not.toHaveBeenCalled();

    await wrapper.find('.btn-confirm-cancel').trigger('click');
    await flushPromises();
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(false);
    expect(deleteRouteSpy).not.toHaveBeenCalled();

    await routeBtns[2].trigger('click');
    await flushPromises();
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();
    expect(deleteRouteSpy).toHaveBeenCalledWith('/api/v1/routers/r-01/webfig/ip/routes/*r1');
    expect(wrapper.find('.alert-box.alert-success[role="status"]').text()).toContain(
      '10.50.0.0/16',
    );

    // BGP Connection vía DOM
    await tabs[0].trigger('click');
    await flushPromises();
    await wrapper.find('.header-actions .btn-cyan').trigger('click');
    await wrapper.find('#bgp-name').setValue('peer-upstream');
    await wrapper.find('#bgp-rem-ip').setValue('203.0.113.10');
    await wrapper.find('#bgp-rem-as').setValue('65100');
    await wrapper.find('#bgp-loc-as').setValue('65000');
    vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      data: { ret: '*b1' },
      headers: new Headers(),
    });
    await wrapper.find('.modal-window form').trigger('submit.prevent');
    await flushPromises();
    expect(wrapper.find('.alert-success').text()).toContain('peer-upstream');

    // Policy Routing (Tabla + Regla PBR) vía DOM
    await tabs[3].trigger('click');
    await flushPromises();
    await wrapper.find('.header-actions .btn-cyan').trigger('click');
    await wrapper.find('#tbl-name').setValue('fib_wan2');
    vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      data: { ret: '*t1' },
      headers: new Headers(),
    });
    await wrapper.find('.modal-window form').trigger('submit.prevent');
    await flushPromises();

    await wrapper.find('.header-actions .btn-outline').trigger('click');
    await wrapper.find('#rul-src').setValue('192.168.1.50/32');
    await wrapper.find('#rul-tbl').setValue('fib_wan2');
    vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      data: { ret: '*ru1' },
      headers: new Headers(),
    });
    await wrapper.find('.modal-window form').trigger('submit.prevent');
    await flushPromises();
    expect(wrapper.find('.alert-success').exists()).toBe(true);
  });

  it('PppAndQueuesView — reconecta suscriptor PPPoE y visualiza/gestiona Simple Queues vía DOM', async () => {
    vi.useFakeTimers();

    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/ppp/secrets')) {
        return {
          status: 200,
          data: {
            items: [{ id: '*s1', name: 'sec-01', service: 'pppoe', disabled: false }],
          },
          headers: new Headers(),
        };
      }
      if (url.includes('/ppp/profiles')) {
        return {
          status: 200,
          data: { items: [{ id: '*p1', name: 'prof-01', rate_limit: '20M/20M' }] },
          headers: new Headers(),
        };
      }
      if (url.includes('/queues/simple')) {
        return {
          status: 200,
          data: {
            items: [
              {
                id: '*q1',
                name: 'queue-client-01',
                target: '192.168.88.50/32',
                max_limit: '50M/100M',
                disabled: false,
              },
            ],
          },
          headers: new Headers(),
        };
      }
      return {
        status: 200,
        data: {
          items: [
            {
              id: '*1',
              name: 'user-01@isp.net',
              service: 'pppoe',
              address: '10.10.10.2',
              caller_id: '00:11:22:33:44:55',
              uptime: '2h',
            },
          ],
        },
        headers: new Headers(),
      };
    });

    vi.spyOn(http, 'delete').mockResolvedValue({
      status: 200,
      data: { success: true },
      headers: new Headers(),
    });

    const wrapper = mount(PppAndQueuesView);
    await flushPromises();

    // Filtros de búsqueda (por usuario, dirección y MAC)
    const searchInput = wrapper.find('.search-input');
    expect(searchInput.exists()).toBe(true);
    await searchInput.setValue('user-01');
    await searchInput.setValue('10.10.10.2');
    await searchInput.setValue('00:11');
    await searchInput.setValue('');

    // Reconectar en 1 clic (éxito y fallo)
    const reconnectBtn = wrapper.find('.btn-row-action--danger');
    expect(reconnectBtn.exists()).toBe(true);
    await reconnectBtn.trigger('click');
    await flushPromises();

    vi.spyOn(http, 'delete').mockRejectedValueOnce(new Error('Reset timeout'));
    await reconnectBtn.trigger('click');
    await flushPromises();

    vi.advanceTimersByTime(4500);
    await flushPromises();

    // Cambiar a Simple Queues (tab índice 4)
    const subtabs = wrapper.findAll('.btn-subtab');
    await subtabs[4].trigger('click');
    await flushPromises();

    // Crear cola simple vía modal DOM
    await wrapper.find('.header-actions .btn-primary').trigger('click');
    await flushPromises();
    expect(wrapper.find('#queue-modal-title').exists()).toBe(true);
    await wrapper.find('#queue-name').setValue('queue-client-01');
    await wrapper.find('#queue-target').setValue('192.168.88.50/32');
    await wrapper.find('#queue-max-limit').setValue('50M/100M');
    const postQueueSpy = vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      data: { id: '*q1', name: 'queue-client-01' },
      headers: new Headers(),
    });
    await wrapper.find('form.modal-form').trigger('submit.prevent');
    await flushPromises();
    expect(postQueueSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/queues/simple',
      expect.objectContaining({ name: 'queue-client-01' }),
    );

    // Editar, toggle y eliminar cola simple vía botones de fila y RgConfirmModal
    const getQueueRowBtns = () => wrapper.findAll('tbody tr .row-actions-group button');
    await getQueueRowBtns()[0].trigger('click');
    await wrapper.find('#queue-max-limit').setValue('100M/200M');
    const patchSpy = vi.spyOn(http, 'patch').mockResolvedValue({
      status: 200,
      data: { id: '*q1', max_limit: '100M/200M' },
      headers: new Headers(),
    });
    await wrapper.find('form.modal-form').trigger('submit.prevent');
    await flushPromises();
    expect(patchSpy).toHaveBeenCalledWith(
      expect.stringContaining('/webfig/queues/simple/*q1'),
      expect.objectContaining({ max_limit: '100M/200M' }),
    );

    await getQueueRowBtns()[1].trigger('click');
    await flushPromises();
    expect(patchSpy).toHaveBeenCalledTimes(2);

    const deleteSpy = vi.spyOn(http, 'delete').mockResolvedValue({
      status: 200,
      data: { success: true },
      headers: new Headers(),
    });
    await getQueueRowBtns()[2].trigger('click');
    await flushPromises();
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(true);
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();
    expect(deleteSpy).toHaveBeenCalledWith('/api/v1/routers/r-01/webfig/queues/simple/*q1');

    // Toggle & Delete secret en pestaña Secretos PPP (tab índice 1)
    await subtabs[1].trigger('click');
    await flushPromises();
    const secretBtns = wrapper.findAll('tbody tr .row-actions-group button');
    await secretBtns[1].trigger('click');
    await flushPromises();
    await secretBtns[2].trigger('click');
    await flushPromises();
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();
    expect(deleteSpy).toHaveBeenCalledWith('/api/v1/routers/r-01/webfig/ppp/secrets/*s1');

    // Delete profile en pestaña Perfiles PPP (tab índice 2)
    await subtabs[2].trigger('click');
    await flushPromises();
    const profBtns = wrapper.findAll('tbody tr .row-actions-group button');
    await profBtns[1].trigger('click');
    await flushPromises();
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();
    expect(deleteSpy).toHaveBeenCalledWith('/api/v1/routers/r-01/webfig/ppp/profiles/*p1');

    vi.useRealTimers();
  });

  it('LiveToolsDiagnosticsView — ejecuta Ping, Traceroute, Torch y visualiza Logs con severidades', async () => {
    vi.spyOn(http, 'post').mockResolvedValue({
      status: 200,
      data: {
        rows: [
          { seq: 1, host: '8.8.8.8', size: 56, ttl: 64, time_ms: 12.4, status: 'echo reply' },
          { seq: 2, host: '8.8.8.8', size: 0, ttl: 0, time_ms: 10.1, status: 'echo reply' },
        ],
      },
      headers: new Headers(),
    });

    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: {
        items: [
          { id: '1', time: '19:00', topics: 'sys', message: 'crit error', severity: 'critical' },
          { id: '2', time: '19:01', topics: 'sys', message: 'warn alert', severity: 'warning' },
          { id: '3', time: '19:02', topics: 'sys', message: 'info log', severity: 'info' },
        ],
      },
      headers: new Headers(),
    });

    const wrapper = mount(LiveToolsDiagnosticsView);
    await flushPromises();

    // Modificar inputs para cubrir v-model handlers
    const targetInput = wrapper.find('#diag-target');
    if (targetInput.exists()) {
      await targetInput.setValue('1.1.1.1');
    }
    const countInput = wrapper.find('#diag-count');
    if (countInput.exists()) {
      await countInput.setValue(5);
    }

    // Iniciar Ping (éxito)
    const form = wrapper.find('form');
    if (form.exists()) {
      await form.trigger('submit.prevent');
      await flushPromises();

      // Probar error de ping para fallback mock
      vi.spyOn(http, 'post').mockRejectedValueOnce(new Error('Ping timeout'));
      await form.trigger('submit.prevent');
      await flushPromises();
    }

    // Cambiar a todas las pestañas para cubrir click handlers
    const subtabs = wrapper.findAll('.btn-subtab');
    expect(subtabs.length).toBe(4);
    await subtabs[0].trigger('click'); // ping
    await subtabs[1].trigger('click'); // traceroute
    await wrapper.find('form').trigger('submit.prevent');
    await flushPromises();

    await subtabs[2].trigger('click'); // torch
    const ifaceSelect = wrapper.find('#diag-iface');
    if (ifaceSelect.exists()) {
      await ifaceSelect.setValue('sfp-plus1-Trunk');
      await ifaceSelect.trigger('change');
    }
    await wrapper.find('form').trigger('submit.prevent');
    await flushPromises();

    await subtabs[3].trigger('click'); // logs
    await flushPromises();
    expect(wrapper.find('.logs-card').exists()).toBe(true);
  });

  it('DynamicLayer2ResourceView — gestiona recursos colección y singleton con Safe Mode', async () => {
    vi.useFakeTimers();

    vi.spyOn(http, 'get').mockResolvedValueOnce({
      status: 200,
      data: {
        ros_path: 'mpls',
        title: 'MPLS Protocol',
        is_singleton: false,
        columns_schema: [
          { key: 'name', label: 'Nombre', type: 'string' },
          { key: 'enabled', label: 'Habilitado', type: 'boolean_ros' },
          { key: 'mtu', label: 'MTU', type: 'integer' },
        ],
        items: [
          { id: '*1', name: 'mpls-instance-1', enabled: true, mtu: 1500 },
          { id: '*2', name: 'mpls-instance-2', enabled: false, mtu: 1500 },
        ],
      },
      headers: new Headers(),
    });

    vi.spyOn(http, 'post').mockResolvedValue({
      status: 200,
      data: { success: true },
      headers: new Headers(),
    });

    vi.spyOn(http, 'patch').mockResolvedValue({
      status: 200,
      data: { success: true },
      headers: new Headers(),
    });

    const wrapper = mount(DynamicLayer2ResourceView);
    await flushPromises();

    // Crear nuevo registro (post) y probar cancelar
    const createBtn = wrapper.find('.btn-primary');
    if (createBtn.exists()) {
      await createBtn.trigger('click');
      expect(wrapper.find('.rg-modal').exists()).toBe(true);

      // Cerrar modal vía botón close
      await wrapper.find('.btn-close').trigger('click');
      expect(wrapper.find('.rg-modal').exists()).toBe(false);

      // Abrir de nuevo y cancelar
      await createBtn.trigger('click');
      await wrapper.find('.btn-secondary').trigger('click');
      expect(wrapper.find('.rg-modal').exists()).toBe(false);

      // Abrir y manipular inputs para cubrir setter functions
      await createBtn.trigger('click');
      const nameField = wrapper.find('#modal-field-name');
      if (nameField.exists()) {
        await nameField.setValue('new-mpls-3');
      }
      const enabledField = wrapper.find('#modal-field-enabled');
      if (enabledField.exists()) {
        await enabledField.setValue(true);
      }
      const mtuField = wrapper.find('#modal-field-mtu');
      if (mtuField.exists()) {
        await mtuField.setValue(1514);
      }

      const modalForm = wrapper.find('form.modal-body');
      if (modalForm.exists()) {
        await modalForm.trigger('submit.prevent');
        await flushPromises();
      }
    }

    // Editar registro existente vía botón de acción en tabla (patch)
    const editRowBtn = wrapper.find('tbody tr .btn-table-action');
    if (editRowBtn.exists()) {
      await editRowBtn.trigger('click');
      await flushPromises();
      const modalForm = wrapper.find('form.modal-body');
      if (modalForm.exists()) {
        await modalForm.trigger('submit.prevent');
        await flushPromises();

        // Probar error fallback
        vi.spyOn(http, 'patch').mockRejectedValueOnce(new Error('Patch fail'));
        await modalForm.trigger('submit.prevent');
        await flushPromises();
      }
    }

    // Avanzar temporizador simulado para limpiar successMessage
    vi.advanceTimersByTime(4500);
    await flushPromises();

    // Modo singleton
    vi.spyOn(http, 'get').mockResolvedValueOnce({
      status: 200,
      data: {
        ros_path: 'snmp',
        title: 'SNMP Settings',
        is_singleton: true,
        columns_schema: [],
        items: [],
        form_data: { enabled: true, contact: 'noc@example.com' },
      },
      headers: new Headers(),
    });

    mockRouteParam = { routerId: 'r-01', rosPath: 'snmp' };
    const wrapperSingleton = mount(DynamicLayer2ResourceView);
    await flushPromises();

    // Manipular inputs singleton para cubrir setters
    const contactInput = wrapperSingleton.find('#field-contact');
    if (contactInput.exists()) {
      await contactInput.setValue('admin@rosgrid.net');
    }
    const enabledInput = wrapperSingleton.find('#field-enabled');
    if (enabledInput.exists()) {
      await enabledInput.setValue(false);
    }

    const singletonForm = wrapperSingleton.find('form.singleton-form');
    if (singletonForm.exists()) {
      await singletonForm.trigger('submit.prevent');
      await flushPromises();
    }

    // Modo ancho (> 8 columnas, ej. /certificate) con selector de columnas, filtro y eliminación
    vi.spyOn(http, 'get').mockResolvedValueOnce({
      status: 200,
      data: {
        ros_path: 'certificate',
        is_singleton: false,
        columns_schema: Array.from({ length: 12 }, (_, idx) => ({
          key: idx === 0 ? '.id' : idx === 1 ? 'name' : idx === 2 ? 'fingerprint' : `attr-${idx}`,
          label: idx === 0 ? 'ID' : idx === 1 ? 'Name' : idx === 2 ? 'Fingerprint' : `Attr ${idx}`,
          type: 'string',
        })),
        items: [
          {
            '.id': '*cert1',
            name: 'router-tls-cert',
            fingerprint: '9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08',
            'attr-3': 'val3',
          },
        ],
      },
      headers: new Headers(),
    });
    vi.spyOn(http, 'delete').mockResolvedValue({ status: 200, data: {}, headers: new Headers() });

    mockRouteParam = { routerId: 'r-01', rosPath: 'certificate' };
    const wrapperCert = mount(DynamicLayer2ResourceView);
    await flushPromises();

    // Debe activar Vista Compacta (8/12 columnas visibles) y truncar fingerprint > 42 chars
    expect(wrapperCert.text()).toContain('8/12 columnas visibles');
    const toggleModeBtn = wrapperCert.find('#btn-toggle-columns-mode');
    expect(toggleModeBtn.exists()).toBe(true);
    await toggleModeBtn.trigger('click');
    expect(wrapperCert.text()).toContain('12/12 columnas visibles');

    // Abrir selector de columnas y alternar una columna
    await wrapperCert.find('#btn-column-selector').trigger('click');
    const colChecks = wrapperCert.findAll('.column-picker-item input[type="checkbox"]');
    if (colChecks.length > 0) {
      await colChecks[0].trigger('change');
      await colChecks[0].trigger('change');
    }

    // Filtrar por texto
    const searchInput = wrapperCert.find('#layer2-search-input');
    await searchInput.setValue('router-tls-cert');
    expect(wrapperCert.text()).toContain('router-tls-cert');

    // Eliminar registro por .id vía RgConfirmModal
    const delBtn = wrapperCert.find('.btn-table-action--delete');
    expect(delBtn.exists()).toBe(true);
    await delBtn.trigger('click');
    await flushPromises();
    expect(wrapperCert.find('[role="alertdialog"]').exists()).toBe(true);
    await wrapperCert.find('.btn-confirm-accept').trigger('click');
    await flushPromises();

    vi.useRealTimers();
  });

  it('DynamicLayer2ResourceView — soporta acciones RPC, Query Builder, operaciones Bulk, exportación .rsc y Presets vía DOM (Spec 54)', async () => {
    const certPath = 'certificate';
    const sampleCert = 'router-tls-cert';
    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: {
        ros_path: certPath,
        is_singleton: false,
        schema_source: 'inspect',
        rpc_actions: [
          {
            action: 'add-acme',
            label: 'Emitir Certificado ACME',
            icon: '🔐',
            scope: 'menu',
            requires_safe_mode: true,
            requires_confirmation: false,
            params_schema: [
              { key: 'common-name', label: 'Dominio', type: 'string', required: true },
            ],
          },
          {
            action: 'sign',
            label: 'Firmar Certificado (CA)',
            icon: '✍️',
            scope: 'row',
            requires_safe_mode: true,
            requires_confirmation: true,
            params_schema: [],
          },
        ],
        columns_schema: [
          { key: '.id', label: 'ID', type: 'string' },
          { key: 'name', label: 'Name', type: 'string', description: 'Nombre único' },
          { key: 'common-name', label: 'Common Name', type: 'string' },
          { key: 'key-type', label: 'Key Type', type: 'enum', enum_options: ['rsa', 'prime256v1'] },
        ],
        items: [{ id: '*cert1', '.id': '*cert1', name: sampleCert, 'key-type': 'rsa' }],
      },
      headers: new Headers(),
    });

    mockRouteParam = { routerId: 'r-01', rosPath: certPath };
    const wrapperCert = mount(DynamicLayer2ResourceView);
    await flushPromises();

    expect(wrapperCert.text()).toContain('/console/inspect');

    // Guardar y resetear perfil de columnas
    await wrapperCert.find('#btn-column-selector').trigger('click');
    await wrapperCert.find('#btn-save-column-profile').trigger('click');
    await wrapperCert.find('#btn-reset-column-profile').trigger('click');

    // Abrir modal Crear y aplicar plantilla rápida en 1 clic
    await wrapperCert.find('.btn-primary').trigger('click');
    await wrapperCert.find('#btn-preset-cert-ca-root').trigger('click');
    const commonNameEl = wrapperCert.find('#modal-field-common-name').element as HTMLInputElement;
    expect(commonNameEl.value).toBe('RoSGrid Root CA');
    await wrapperCert.find('.btn-close').trigger('click');

    // Ejecutar acción RPC de menú vía modal DOM
    const postSpy = vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      data: { status: 'success', action: 'add-acme', result: {} },
      headers: new Headers(),
    });
    await wrapperCert.find('#btn-rpc-menu-add-acme').trigger('click');
    await flushPromises();
    expect(wrapperCert.find('#layer2-rpc-modal').exists()).toBe(true);
    await wrapperCert.find('#rpc-param-common-name').setValue('noc.example.com');
    await wrapperCert.find('#layer2-rpc-modal form.modal-body').trigger('submit.prevent');
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith(
      expect.stringContaining('/webfig/layer2/command/certificate'),
      expect.objectContaining({
        action: 'add-acme',
        params: expect.objectContaining({ 'common-name': 'noc.example.com' }),
      }),
    );

    // Ejecutar consulta Server-Side (.query / .proplist) vía RgLayer2QueryBuilder DOM
    await wrapperCert.find('#btn-toggle-query-builder').trigger('click');
    await flushPromises();
    await wrapperCert.find('#qb-select-field').setValue('name');
    await wrapperCert.find('#qb-select-operator').setValue('=');
    await wrapperCert.find('#qb-input-value').setValue(sampleCert);
    await wrapperCert.find('#btn-add-l2-filter').trigger('click');
    await wrapperCert.find('#chk-proplist-optimize').setValue(true);
    postSpy.mockResolvedValueOnce({
      status: 200,
      data: {
        ros_path: certPath,
        title: 'Certificate',
        is_singleton: false,
        columns_schema: [],
        items: [{ id: '*cert1', '.id': '*cert1', name: sampleCert }],
        active_proplist: ['.id', 'name'],
        active_query: [`name=${sampleCert}`],
      },
      headers: new Headers(),
    });
    await wrapperCert.find('#btn-apply-l2-query').trigger('click');
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith(
      expect.stringContaining('/webfig/layer2/query/certificate'),
      expect.objectContaining({
        filters: [expect.objectContaining({ field: 'name', operator: '=', value: sampleCert })],
      }),
    );

    // Ejecutar operación por lote (Bulk comment) seleccionando fila con checkbox DOM
    const rowCheckbox = wrapperCert.find('.rg-checkbox-row');
    expect(rowCheckbox.exists()).toBe(true);
    await rowCheckbox.trigger('change');
    await flushPromises();
    expect(wrapperCert.find('#layer2-bulk-bar').exists()).toBe(true);

    await wrapperCert.find('#input-bulk-comment').setValue('Auditado NOC');
    postSpy.mockResolvedValueOnce({
      status: 200,
      data: {
        status: 'success',
        ros_path: certPath,
        action: 'comment',
        total_requested: 1,
        succeeded_ids: ['*cert1'],
        failed_items: [],
        safe_mode_window_sec: 60,
      },
      headers: new Headers(),
    });
    await wrapperCert.find('#btn-bulk-comment').trigger('click');
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith(
      expect.stringContaining('/bulk'),
      expect.objectContaining({ action: 'comment', comment: 'Auditado NOC' }),
    );

    // Ejecutar exportación contextual .rsc y Diff
    postSpy.mockResolvedValueOnce({
      status: 200,
      data: {
        ros_path: certPath,
        exported_rsc: '/certificate\nadd name=router-tls-cert',
        baseline_rsc: '',
        unified_diff: '+add name=router-tls-cert',
        has_drift: true,
      },
      headers: new Headers(),
    });
    await wrapperCert.find('#btn-layer2-rsc-export').trigger('click');
    await flushPromises();
    expect(wrapperCert.find('#layer2-rsc-export-modal').exists()).toBe(true);
  });

  it('BridgeView — renderiza pestañas de bridges, puertos, vlans y hosts y maneja modales', async () => {
    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: [
        {
          name: 'bridge1',
          mac_address: '00:11:22:33:44:55',
          vlan_filtering: true,
          protocol_mode: 'rstp',
        },
      ],
      headers: new Headers(),
    });
    const postSpy = vi.spyOn(http, 'post').mockResolvedValue({
      status: 201,
      data: { status: 'success' },
      headers: new Headers(),
    });

    const wrapper = mount(BridgeView);
    await flushPromises();

    expect(wrapper.text()).toContain('Gestor Bridge & VLAN Switching');
    expect(wrapper.text()).toContain('Bridges');

    const tabs = wrapper.findAll('.tab-btn');
    expect(tabs.length).toBe(4);

    // Cambiar a pestaña puertos
    await tabs[1].trigger('click');
    await flushPromises();

    // Abrir modal de nuevo puerto y enviar con ingress_filtering
    const btnCreatePort = wrapper.find('.btn-primary');
    if (btnCreatePort.exists()) {
      await btnCreatePort.trigger('click');
      expect(wrapper.find('.modal-card').exists()).toBe(true);
      const portForm = wrapper.find('form.modal-form');
      if (portForm.exists()) {
        await portForm.trigger('submit.prevent');
        await flushPromises();
        expect(postSpy).toHaveBeenCalledWith(
          expect.stringContaining('/webfig/interfaces/bridge/ports'),
          expect.objectContaining({
            ingress_filtering: expect.any(Boolean),
          }),
        );
        expect(wrapper.find('.modal-card').exists()).toBe(false);
      }
    }

    // Cambiar a pestaña vlans
    await tabs[2].trigger('click');
    await flushPromises();

    // Cambiar a pestaña hosts
    await tabs[3].trigger('click');
    await flushPromises();

    // Volver a bridges y abrir modal de creación
    await tabs[0].trigger('click');
    await flushPromises();
    const btnCreate = wrapper.find('.btn-primary');
    if (btnCreate.exists()) {
      await btnCreate.trigger('click');
      expect(wrapper.find('.modal-card').exists()).toBe(true);
      const form = wrapper.find('form.modal-form');
      if (form.exists()) {
        await form.trigger('submit.prevent');
        await flushPromises();
        expect(postSpy).toHaveBeenCalledWith(
          expect.stringContaining('/webfig/interfaces/bridge'),
          expect.objectContaining({
            name: expect.any(String),
            protocol_mode: 'rstp',
          }),
        );
        // El modal debe haberse cerrado exitosamente
        expect(wrapper.find('.modal-card').exists()).toBe(false);
      }
    }
  });

  it('WireGuardVpnView — renderiza interfaces y peers y registra/edita/elimina túnel vía DOM', async () => {
    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/wireguard/peers')) {
        return {
          status: 200,
          data: [
            {
              id: '*wgp1',
              interface: 'wg0',
              public_key: 'peerkey=',
              allowed_address: '10.0.0.2/32',
              endpoint_address: '1.2.3.4',
              endpoint_port: 51820,
              persistent_keepalive: '25s',
              rx: '0',
              tx: '0',
              last_handshake: 'never',
              disabled: false,
              comment: 'Peer 1',
            },
          ],
          headers: new Headers(),
        };
      }
      return {
        status: 200,
        data: [
          {
            id: '*wg1',
            name: 'wg0',
            listen_port: 13231,
            mtu: 1420,
            public_key: 'abcdef1234567890=',
            running: true,
            disabled: false,
            comment: 'Túnel',
          },
        ],
        headers: new Headers(),
      };
    });
    vi.spyOn(http, 'post').mockResolvedValue({
      status: 201,
      data: { status: 'success' },
      headers: new Headers(),
    });

    const wrapper = mount(WireGuardVpnView);
    await flushPromises();

    expect(wrapper.text()).toContain('VPN Moderna WireGuard');
    expect(wrapper.text()).toContain('Interfaces de Túnel');

    const tabs = wrapper.findAll('.tab-btn');
    expect(tabs.length).toBe(2);

    // Crear túnel vía DOM
    await wrapper.find('.btn-primary').trigger('click');
    expect(wrapper.find('.modal-card').exists()).toBe(true);
    await wrapper.find('#wg-name').setValue('wg1');
    await wrapper.find('form.modal-form').trigger('submit.prevent');
    await flushPromises();

    // Editar y eliminar interfaz de túnel WireGuard vía DOM y RgConfirmModal
    const patchSpy = vi.spyOn(http, 'patch').mockResolvedValue({
      status: 200,
      data: { status: 'success' },
      headers: new Headers(),
    });
    const deleteSpy = vi.spyOn(http, 'delete').mockResolvedValue({
      status: 200,
      data: { status: 'success' },
      headers: new Headers(),
    });

    await wrapper.find('tbody tr .btn-table-action').trigger('click');
    await wrapper.find('#edit-wg-comment').setValue('Túnel Editado');
    await wrapper.find('form.modal-form').trigger('submit.prevent');
    await flushPromises();
    expect(patchSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/interfaces/wireguard/*wg1',
      expect.objectContaining({ comment: 'Túnel Editado' }),
    );

    await wrapper.find('tbody tr .btn-table-action--delete').trigger('click');
    await flushPromises();
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(true);
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();
    expect(deleteSpy).toHaveBeenCalledWith('/api/v1/routers/r-01/webfig/interfaces/wireguard/*wg1');

    // Pestaña peers: editar y eliminar peer vía DOM y RgConfirmModal
    await tabs[1].trigger('click');
    await flushPromises();
    await wrapper.find('tbody tr .btn-table-action').trigger('click');
    await wrapper.find('#edit-peer-comment').setValue('Peer Editado');
    await wrapper.find('form.modal-form').trigger('submit.prevent');
    await flushPromises();
    expect(patchSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/interfaces/wireguard/peers/*wgp1',
      expect.objectContaining({ comment: 'Peer Editado' }),
    );

    await wrapper.find('tbody tr .btn-table-action--delete').trigger('click');
    await flushPromises();
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();
    expect(deleteSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/interfaces/wireguard/peers/*wgp1',
    );
  });

  it('BridgeView y PppAndQueuesView — permiten sacar puertos de un bridge y editar secretos/perfiles/servidores PPPoE vía DOM', async () => {
    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/bridge/ports')) {
        return {
          status: 200,
          data: [
            {
              id: '*bp1',
              interface: 'ether2',
              bridge: 'bridge1',
              pvid: 10,
              frame_types: 'admit-all',
              ingress_filtering: true,
              hw: true,
              horizon: 'none',
              role: 'designated-port',
              disabled: false,
              comment: 'Trunk',
            },
          ],
          headers: new Headers(),
        };
      }
      if (url.includes('/ppp/secrets')) {
        return {
          status: 200,
          data: {
            items: [
              {
                id: '*sec1',
                name: 'user1',
                service: 'pppoe',
                profile: 'default',
                local_address: '10.0.0.1',
                remote_address: '10.0.0.2',
                caller_id: 'AA:BB:CC:11:22:33',
                disabled: false,
                comment: 'Cliente 1',
              },
            ],
          },
          headers: new Headers(),
        };
      }
      if (url.includes('/ppp/profiles')) {
        return {
          status: 200,
          data: {
            items: [
              {
                id: '*prof1',
                name: 'plan-100m',
                local_address: '10.0.0.1',
                remote_address: 'pool-pppoe',
                rate_limit: '100M/100M',
                dns_server: '1.1.1.1',
                only_one: 'yes',
              },
            ],
          },
          headers: new Headers(),
        };
      }
      if (url.includes('/ppp/pppoe-servers')) {
        return {
          status: 200,
          data: {
            items: [
              {
                id: '*srv1',
                service_name: 'pppoe-isp',
                interface: 'ether2',
                default_profile: 'plan-100m',
                max_mtu: 1480,
                max_mru: 1480,
                one_session_per_host: true,
                keepalive_timeout: 10,
                disabled: false,
              },
            ],
          },
          headers: new Headers(),
        };
      }
      return { status: 200, data: [], headers: new Headers() };
    });
    const patchSpy = vi
      .spyOn(http, 'patch')
      .mockResolvedValue({ status: 200, data: { status: 'success' }, headers: new Headers() });
    const deleteSpy = vi
      .spyOn(http, 'delete')
      .mockResolvedValue({ status: 200, data: { status: 'success' }, headers: new Headers() });

    // 1. BridgeView: pestaña Puertos, editar y sacar puerto vía DOM y RgConfirmModal
    const bridgeWrapper = mount(BridgeView);
    await flushPromises();
    await bridgeWrapper.findAll('.tab-btn')[1].trigger('click');
    await flushPromises();

    await bridgeWrapper.find('tbody tr .btn-table-action').trigger('click');
    await bridgeWrapper.find('#edit-port-comment').setValue('Trunk Editado');
    await bridgeWrapper.find('form.modal-form').trigger('submit.prevent');
    await flushPromises();
    expect(patchSpy).toHaveBeenCalledWith(
      expect.stringContaining('/webfig/interfaces/bridge/ports/*bp1'),
      expect.objectContaining({ comment: 'Trunk Editado' }),
    );

    await bridgeWrapper.find('tbody tr .btn-table-action--delete').trigger('click');
    await flushPromises();
    expect(bridgeWrapper.find('[role="alertdialog"]').exists()).toBe(true);
    expect(deleteSpy).not.toHaveBeenCalled();

    await bridgeWrapper.find('.btn-confirm-cancel').trigger('click');
    await flushPromises();
    expect(bridgeWrapper.find('[role="alertdialog"]').exists()).toBe(false);
    expect(deleteSpy).not.toHaveBeenCalled();

    await bridgeWrapper.find('tbody tr .btn-table-action--delete').trigger('click');
    await flushPromises();
    await bridgeWrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();
    expect(deleteSpy).toHaveBeenCalledWith(
      expect.stringContaining('/webfig/interfaces/bridge/ports/*bp1'),
    );
    expect(bridgeWrapper.find('.banner--success[role="status"]').exists()).toBe(true);

    // 2. PppAndQueuesView: editar secreto, perfil y servidor PPPoE vía DOM
    const pppWrapper = mount(PppAndQueuesView);
    await flushPromises();
    const pppTabs = pppWrapper.findAll('.btn-subtab');

    await pppTabs[1].trigger('click');
    await flushPromises();
    await pppWrapper.find('tbody tr .btn-row-action').trigger('click');
    expect((pppWrapper.find('#edit-sec-caller-id').element as HTMLInputElement).value).toBe(
      'AA:BB:CC:11:22:33',
    );
    await pppWrapper.find('form.modal-form').trigger('submit.prevent');
    await flushPromises();
    expect(patchSpy).toHaveBeenCalledWith(
      expect.stringContaining('/webfig/ppp/secrets/*sec1'),
      expect.any(Object),
    );

    await pppTabs[2].trigger('click');
    await flushPromises();
    await pppWrapper.find('tbody tr .btn-row-action').trigger('click');
    await pppWrapper.find('form.modal-form').trigger('submit.prevent');
    await flushPromises();
    expect(patchSpy).toHaveBeenCalledWith(
      expect.stringContaining('/webfig/ppp/profiles/*prof1'),
      expect.any(Object),
    );

    await pppTabs[3].trigger('click');
    await flushPromises();
    await pppWrapper.find('tbody tr .btn-row-action').trigger('click');
    expect((pppWrapper.find('#edit-srv-keepalive').element as HTMLInputElement).value).toBe('10');
    expect((pppWrapper.find('#edit-srv-one-session').element as HTMLInputElement).checked).toBe(
      true,
    );
    await pppWrapper.find('form.modal-form').trigger('submit.prevent');
    await flushPromises();
    expect(patchSpy).toHaveBeenCalledWith(
      expect.stringContaining('/webfig/ppp/pppoe-servers/*srv1'),
      expect.any(Object),
    );
  });

  it('Hito 28.17 — las vistas WebFig montan #btn-webfig-refresh y responden a rosgrid:webfig-refresh', async () => {
    const getSpy = vi
      .spyOn(http, 'get')
      .mockResolvedValue({ data: [], status: 200, headers: new Headers() });

    // 1. InterfacesAndSfpView
    const wInterfaces = mount(InterfacesAndSfpView);
    expect(wInterfaces.find('#btn-webfig-refresh').exists()).toBe(true);
    await wInterfaces.find('#btn-webfig-refresh').trigger('click');
    expect(getSpy).toHaveBeenCalledWith(expect.stringContaining('refresh=true'));

    // 2. FirewallRulesView
    const wFirewall = mount(FirewallRulesView);
    expect(wFirewall.find('#btn-webfig-refresh').exists()).toBe(true);

    // 3. DynamicLayer2ResourceView
    const wL2 = mount(DynamicLayer2ResourceView);
    expect(wL2.find('#btn-webfig-refresh').exists()).toBe(true);

    // 4. BridgeView
    const wBridge = mount(BridgeView);
    expect(wBridge.find('#btn-webfig-refresh').exists()).toBe(true);

    // 5. WireGuardVpnView
    const wWg = mount(WireGuardVpnView);
    expect(wWg.find('#btn-webfig-refresh').exists()).toBe(true);

    // 6. PppAndQueuesView
    const wPpp = mount(PppAndQueuesView);
    expect(wPpp.find('#btn-webfig-refresh').exists()).toBe(true);

    // 7. Evento rosgrid:webfig-refresh
    getSpy.mockClear();
    window.dispatchEvent(new CustomEvent('rosgrid:webfig-refresh'));
    await flushPromises();
    expect(getSpy).toHaveBeenCalledWith(expect.stringContaining('refresh=true'));
  });

  it('DynamicLayer2ResourceView — muestra banner informativo cuando schema_source es package_not_installed (Spec 99)', async () => {
    vi.spyOn(http, 'get').mockResolvedValueOnce({
      status: 200,
      data: {
        ros_path: 'container',
        title: 'Container',
        is_singleton: false,
        columns_schema: [{ key: 'name', label: 'Nombre', type: 'string' }],
        items: [],
        schema_source: 'package_not_installed',
      },
      headers: new Headers(),
    });

    const wrapper = mount(DynamicLayer2ResourceView);
    await flushPromises();

    const banner = wrapper.find('#layer2-package-not-installed-banner');
    expect(banner.exists()).toBe(true);
    expect(banner.text()).toContain('/system/package');
  });

  it('KeepAlive WebFig: FirewallRulesView y DynamicLayer2ResourceView solo recargan cuando están activas', async () => {
    mockRouteParam = { routerId: 'r-ka-1', rosPath: 'snmp' };
    const getSpy = vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/layer2/resource')) {
        return {
          status: 200,
          data: {
            ros_path: 'snmp',
            is_singleton: true,
            columns_schema: [],
            items: [],
            form_data: { enabled: true },
          },
          headers: new Headers(),
        };
      }
      return { status: 200, data: [], headers: new Headers() };
    });

    const mountKeepAliveHost = (targetComp: Component, visible: Ref<boolean>, idleLabel: string) =>
      mount({
        setup() {
          return () =>
            h(KeepAlive, null, {
              default: () => (visible.value ? h(targetComp) : h('div', idleLabel)),
            });
        },
      });

    const callsForKa = () =>
      getSpy.mock.calls.filter(([url]) => String(url).includes('r-ka-1')).length;

    const showFw = ref(true);
    const fwWrapper = mountKeepAliveHost(FirewallRulesView, showFw, 'idle-fw');
    await flushPromises();
    const afterFwMount = callsForKa();

    window.dispatchEvent(
      new CustomEvent('rosgrid:webfig-refresh', { detail: { forceRefresh: true } }),
    );
    await flushPromises();
    expect(callsForKa()).toBeGreaterThan(afterFwMount);

    const beforeDeactivate = callsForKa();
    showFw.value = false;
    await flushPromises();
    window.dispatchEvent(
      new CustomEvent('rosgrid:webfig-refresh', { detail: { forceRefresh: true } }),
    );
    await flushPromises();
    expect(callsForKa()).toBe(beforeDeactivate);

    showFw.value = true;
    await flushPromises();
    const beforeReactivateRefresh = callsForKa();
    window.dispatchEvent(
      new CustomEvent('rosgrid:webfig-refresh', { detail: { forceRefresh: true } }),
    );
    await flushPromises();
    expect(callsForKa()).toBeGreaterThan(beforeReactivateRefresh);
    fwWrapper.unmount();

    // DynamicLayer2ResourceView en KeepAlive
    const showL2 = ref(true);
    const l2Wrapper = mountKeepAliveHost(DynamicLayer2ResourceView, showL2, 'idle-l2');
    await flushPromises();
    const afterL2Mount = callsForKa();

    showL2.value = false;
    await flushPromises();
    window.dispatchEvent(
      new CustomEvent('rosgrid:webfig-refresh', { detail: { forceRefresh: true } }),
    );
    await flushPromises();
    expect(callsForKa()).toBe(afterL2Mount);

    showL2.value = true;
    await flushPromises();
    window.dispatchEvent(
      new CustomEvent('rosgrid:webfig-refresh', { detail: { forceRefresh: true } }),
    );
    await flushPromises();
    expect(callsForKa()).toBeGreaterThan(afterL2Mount);
    l2Wrapper.unmount();
  });

  it('RouterWebFigLayout — handleToggleSafeMode invoca confirmSafeModeChanges al desactivar Safe Mode activo', async () => {
    const { useWebFigStore } = await import('@/stores/useWebFigStore');
    const webFigStore = useWebFigStore();
    const confirmSpy = vi.spyOn(webFigStore, 'confirmSafeModeChanges').mockResolvedValueOnce();

    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: {
        id: 'r-01',
        tenant_id: 't-1',
        display_name: 'CCR-Safe',
        ip_address: '10.0.0.1',
        api_port: 8728,
        ros_version: '7.18',
        admin_state: 'PRODUCTION',
        is_reachable: true,
      },
      headers: new Headers(),
    });

    const wrapper = mount(RouterWebFigLayout, {
      global: { stubs: { RouterView: true } },
    });
    await flushPromises();

    // Activar Safe Mode tras clearRouterWorkspace del montaje inicial y pulsar badge DOM
    webFigStore.isSafeModeActive = true;
    await flushPromises();
    await wrapper.find('.safemode-badge').trigger('click');
    await flushPromises();
    expect(confirmSpy).toHaveBeenCalledTimes(1);
    wrapper.unmount();
  });

  it('RouterLiveDashboardView — elimina bucle requestAnimationFrame y limpia ringBuffer cuando resetChartsBuffer pone latestPoint en null', async () => {
    const rafSpy = vi.spyOn(window, 'requestAnimationFrame');
    const { useLiveTelemetryStore } = await import('@/stores/useLiveTelemetryStore');
    const telStore = useLiveTelemetryStore();
    telStore.pushTelemetryPoint({
      timestampEpoch: 1700000100,
      timestampIso: new Date().toISOString(),
      cpuLoadPct: 82,
      freeMemoryPct: 30,
      rxBps: 1500000,
      txBps: 900000,
      temperatureC: 44,
    });

    const wrapper = mount(RouterLiveDashboardView);
    await flushPromises();
    expect(rafSpy).not.toHaveBeenCalled();
    expect(wrapper.text()).toContain('82%');

    telStore.resetChartsBuffer();
    await flushPromises();

    expect(telStore.latestPoint).toBeNull();
    expect(wrapper.text()).toContain('0%');
    wrapper.unmount();
  });

  it('traduce vistas WebFig localizadas al inglés al activar setLocale("en")', async () => {
    useI18n().setLocale('en');
    vi.spyOn(http, 'get').mockResolvedValue({ status: 200, data: [], headers: new Headers() });

    const checks: Array<{ comp: Component; expected: string }> = [
      { comp: LiveToolsDiagnosticsView, expected: 'Router Diagnostic Tools & Logs' },
      { comp: InterfacesAndSfpView, expected: 'Network Interfaces & SFP Optical Diagnostics' },
      { comp: Ipv6DualStackView, expected: 'IPv6 Dual Stack & Prefix Delegation (PD)' },
      { comp: DynamicLayer2ResourceView, expected: 'Layer 2 Dynamic Engine' },
      { comp: PppAndQueuesView, expected: 'PPPoE & Bandwidth Control (Simple Queues)' },
      { comp: WireGuardVpnView, expected: 'Modern WireGuard VPN (RouterOS v7)' },
      { comp: BridgeView, expected: 'Bridge & VLAN Switching Manager (Layer 2)' },
      { comp: FirewallRulesView, expected: 'RouterOS v7 Firewall & Packet Filtering' },
      { comp: RoutingBgpOspfView, expected: 'Routing v7 — BGP, OSPF, Routes & PBR Protocols' },
    ];

    for (const item of checks) {
      const w = mount(item.comp, { global: { stubs: { RgDataTable: true } } });
      await flushPromises();
      expect(w.text()).toContain(item.expected);
      w.unmount();
    }
  });

  it('RouterWebFigLayout — cierre WebSocket 4401/4403 detiene reconexión y dispara SESSION_KILLED', async () => {
    const { useAuthStore } = await import('@/stores/useAuthStore');
    const authStore = useAuthStore();
    const revokedSpy = vi.spyOn(authStore, 'handleSessionRevoked');

    type MockWsLike = { onclose: ((ev?: CloseEvent) => void) | null; close: () => void };
    const createdSockets: MockWsLike[] = [];
    const OriginalWs = window.WebSocket;
    class LocalMockWs {
      onopen: (() => void) | null = null;
      onmessage: ((e: MessageEvent) => void) | null = null;
      onerror: (() => void) | null = null;
      onclose: ((ev?: CloseEvent) => void) | null = null;
      close = vi.fn();
      constructor() {
        createdSockets.push(this);
      }
    }
    vi.stubGlobal('WebSocket', LocalMockWs);

    vi.spyOn(http, 'get').mockResolvedValue({ status: 200, data: [], headers: new Headers() });
    const wrapper = mount(RouterWebFigLayout, {
      global: { stubs: { RouterView: true } },
    });
    await flushPromises();

    expect(createdSockets.length).toBeGreaterThanOrEqual(1);
    createdSockets[0].onclose?.({ code: 4403 } as CloseEvent);
    expect(revokedSpy).toHaveBeenCalledWith('SESSION_KILLED');

    wrapper.unmount();
    vi.stubGlobal('WebSocket', OriginalWs);
  });

  it('RouterLiveDashboardView — guardia anti-doble-envío bloquea PATCH duplicado en handleChangeIdentity', async () => {
    vi.spyOn(http, 'get').mockResolvedValue({ status: 200, data: [], headers: new Headers() });
    let resolvePatch!: (v: unknown) => void;
    const patchSpy = vi.spyOn(http, 'patch').mockImplementation(
      () =>
        new Promise((resolve) => {
          resolvePatch = resolve;
        }) as never,
    );

    const wrapper = mount(RouterLiveDashboardView);
    await flushPromises();

    await wrapper.find('#btn-change-identity').trigger('click');
    await wrapper.find('#input-router-identity').setValue('Core-SingleSubmit');

    await wrapper.find('.modal-form').trigger('submit');
    await wrapper.find('.modal-form').trigger('submit');
    expect(patchSpy).toHaveBeenCalledTimes(1);

    resolvePatch({ status: 200, data: { name: 'Core-SingleSubmit' }, headers: new Headers() });
    await flushPromises();
    wrapper.unmount();
  });
});
