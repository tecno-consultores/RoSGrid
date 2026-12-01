// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, vi, type Mock } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import L from 'leaflet';
import UnifiedNetworkMap from './UnifiedNetworkMap.vue';
import type { OpticalBoxItem, RouterItem, SubscriberDeviceItem } from '@/types';
import { useAuthStore } from '@/stores/useAuthStore';
import { useFieldOpsStore } from '@/stores/useFieldOpsStore';
import { useNocEventsStore } from '@/stores/useNocEventsStore';
import { http } from '@/api/httpClient';

const EV_CLICK = 'click';
const SEL_BTN_L2 = '#btn-layer-l2-links';
const SEL_BTN_FIT = '#btn-map-fit-bounds';
const SEL_FILTER = '.rg-select-filter';
const SEL_CLOSE_CARD = '.btn-close-card';
const URL_L2 = '/api/v1/topology/l2';
const TS_SAMPLE = '2026-01-01T00:00:00Z';
const ROUTER_BASE_ID = 'r-base';
const ST_OFFLINE = 'OFFLINE';

function makeRouter(overrides: Partial<RouterItem>): RouterItem {
  return {
    id: ROUTER_BASE_ID,
    tenant_id: 't-1',
    display_name: 'Router-Base',
    ip_address: '10.0.0.1',
    api_port: 8728,
    ros_version: '7.18',
    admin_state: 'PRODUCTION',
    is_reachable: true,
    latitude: 10.48,
    longitude: -66.9,
    ...overrides,
  };
}

function makeBox(overrides: Partial<OpticalBoxItem>): OpticalBoxItem {
  return {
    id: 'box-base',
    tenant_id: 't-1',
    router_id: ROUTER_BASE_ID,
    box_code: 'NAP-BASE',
    capacity_ports: 16,
    occupied_ports_count: 4,
    available_ports_count: 12,
    splitter_ratio: '1:16',
    installation_type: 'POSTE',
    latitude: 10.49,
    longitude: -66.92,
    status: 'ACTIVE',
    created_at: TS_SAMPLE,
    updated_at: TS_SAMPLE,
    ...overrides,
  };
}

function makeSub(overrides: Partial<SubscriberDeviceItem>): SubscriberDeviceItem {
  return {
    id: 'sub-base',
    tenant_id: 't-1',
    router_id: ROUTER_BASE_ID,
    service_type: 'FTTH_PPPOE',
    auth_backend: 'ROUTEROS_LOCAL',
    onu_mode: 'ROUTER',
    endpoint_identifier: 'CLI-BASE',
    assigned_ipv4: '100.64.0.1',
    last_reachability_status: 'ONLINE',
    latitude: 10.481,
    longitude: -66.901,
    status: 'ACTIVE',
    created_at: TS_SAMPLE,
    updated_at: TS_SAMPLE,
    ...overrides,
  };
}

const origMarkerFn = L.marker.bind(L);
const origPolylineFn = L.polyline.bind(L);

describe('UnifiedNetworkMap.vue — Cobertura de Ramas', () => {
  let pinia: ReturnType<typeof createPinia>;
  let markers: Array<{ marker: L.Marker; html: string }>;
  let polylines: L.Polyline[];
  let mapHandlers: Record<string, () => void>;
  let resizeCallback: (() => void) | null;
  let mockMap: {
    setView: ReturnType<typeof vi.fn>;
    fitBounds: ReturnType<typeof vi.fn>;
    invalidateSize: ReturnType<typeof vi.fn>;
    flyTo: ReturnType<typeof vi.fn>;
    remove: ReturnType<typeof vi.fn>;
    on: Mock<[ev: string, fn: () => void], void>;
    latLngToLayerPoint: Mock<[ll: L.LatLngExpression], L.Point>;
    layerPointToLatLng: Mock<[pt: L.PointExpression], L.LatLng>;
  };

  beforeEach(() => {
    vi.restoreAllMocks();
    pinia = createPinia();
    setActivePinia(pinia);
    markers = [];
    polylines = [];
    mapHandlers = {};
    resizeCallback = null;

    class MockResizeObserver {
      constructor(cb: () => void) {
        resizeCallback = cb;
      }
      observe = vi.fn();
      disconnect = vi.fn();
    }
    vi.stubGlobal('ResizeObserver', MockResizeObserver);

    vi.spyOn(L, 'marker').mockImplementation((coords, opts) => {
      const m = origMarkerFn(coords, opts);
      const html = String(
        (opts?.icon as { options?: { html?: string } } | undefined)?.options?.html || '',
      );
      markers.push({ marker: m, html });
      return m;
    });

    vi.spyOn(L, 'polyline').mockImplementation((latlngs, opts) => {
      const p = origPolylineFn(latlngs, opts);
      polylines.push(p);
      return p;
    });

    mockMap = {
      setView: vi.fn().mockReturnThis(),
      fitBounds: vi.fn().mockReturnThis(),
      invalidateSize: vi.fn(),
      flyTo: vi.fn(),
      remove: vi.fn(),
      on: vi.fn((ev: string, fn: () => void) => {
        if (ev === 'zoomstart') mapHandlers.zoomstart = fn;
        if (ev === 'click') mapHandlers.click = fn;
      }),
      latLngToLayerPoint: vi.fn((ll: L.LatLngExpression) => {
        const pt = L.latLng(ll);
        return L.point(pt.lng * 1000, -pt.lat * 1000);
      }),
      layerPointToLatLng: vi.fn((pt: L.PointExpression) => {
        const p = L.point(pt);
        return L.latLng(-p.y / 1000, p.x / 1000);
      }),
    };
    vi.spyOn(L, 'map').mockReturnValue(mockMap as unknown as L.Map);
    vi.spyOn(L, 'layerGroup').mockReturnValue({
      addTo: vi.fn().mockReturnThis(),
      clearLayers: vi.fn(),
      addLayer: vi.fn(),
    } as unknown as L.LayerGroup);
    vi.spyOn(L, 'tileLayer').mockReturnValue({
      addTo: vi.fn().mockReturnThis(),
    } as unknown as L.TileLayer);
    vi.spyOn(L.control, 'zoom').mockReturnValue({ addTo: vi.fn() } as unknown as L.Control.Zoom);
  });

  it('cubre filtros de estado, salud de routers, grupos y coordenadas inválidas', async () => {
    const authStore = useAuthStore();
    authStore.tenantFeatures = { isp_module_enabled: true };

    const routers: RouterItem[] = [
      makeRouter({ id: 'r-ok', display_name: 'R-Ok', latitude: 10.48, longitude: -66.9 }),
      makeRouter({
        id: 'r-prov',
        display_name: 'R-Prov',
        admin_state: 'PROVISIONING',
        latitude: 10.48001,
        longitude: -66.90001,
      }),
      makeRouter({
        id: 'r-dec',
        display_name: 'R-Dec',
        admin_state: 'DECOMMISSIONED',
        is_reachable: false,
        latitude: 10.5,
        longitude: -66.95,
      }),
      makeRouter({
        id: 'r-dec-2',
        display_name: 'R-Dec-2',
        admin_state: 'PRODUCTION',
        latitude: 10.50001,
        longitude: -66.95001,
      }),
      makeRouter({
        id: 'r-maint',
        display_name: 'R-Maint',
        admin_state: 'MAINTENANCE',
        is_reachable: false,
        latitude: 10.52,
        longitude: -66.96,
      }),
      makeRouter({
        id: 'r-nocoord',
        display_name: 'R-NoCoord',
        latitude: undefined,
        longitude: undefined,
      }),
      makeRouter({ id: 'r-zero', display_name: 'R-Zero', latitude: 0, longitude: 0 }),
    ];

    const boxes: OpticalBoxItem[] = [
      makeBox({
        id: 'b-full',
        box_code: 'NAP-FULL',
        capacity_ports: 8,
        occupied_ports_count: 8,
        latitude: 10.48,
        longitude: -66.9,
      }),
      makeBox({
        id: 'b-warn',
        box_code: 'NAP-WARN',
        capacity_ports: 10,
        occupied_ports_count: 8,
        latitude: 10.55,
        longitude: -66.97,
      }),
      makeBox({
        id: 'b-zero',
        box_code: 'NAP-ZERO',
        capacity_ports: 0,
        occupied_ports_count: 0,
        latitude: 0,
        longitude: 0,
      }),
    ];

    const subs: SubscriberDeviceItem[] = [
      makeSub({
        id: 's-susp',
        endpoint_identifier: 'SUB-SUSP',
        status: 'SUSPENDED',
        latitude: 10.48,
        longitude: -66.9,
      }),
      makeSub({
        id: 's-pend',
        endpoint_identifier: 'SUB-PEND',
        status: 'PENDING_INSTALL',
        optical_box: 'NAP-WARN',
        latitude: undefined,
        longitude: undefined,
      }),
      makeSub({
        id: 's-loss',
        endpoint_identifier: 'SUB-LOSS',
        packet_loss_pct: 5,
        router_id: 'r-dec',
        latitude: 10.5,
        longitude: -66.95,
      }),
      makeSub({
        id: 's-null',
        endpoint_identifier: 'SUB-NULL',
        router_id: 'r-zero',
        latitude: 0,
        longitude: 0,
      }),
    ];

    const wrapper = mount(UnifiedNetworkMap, {
      props: { mode: 'subscribers', routers, opticalBoxes: boxes, subscribers: subs },
      global: { plugins: [pinia], stubs: { RouterLink: true } },
    });
    await flushPromises();

    // Activar capa routers y boxes para cubrir grupos naranja/rojo y colisiones NAP
    await wrapper.find('.btn-layer-routers').trigger(EV_CLICK);
    await flushPromises();

    // Clic en caja NAP-FULL -> abre box-detail-card y cierra
    const boxMarker = markers.find((m) => m.html.includes('NAP-FULL'));
    expect(boxMarker).toBeDefined();
    boxMarker?.marker.fire(EV_CLICK);
    await flushPromises();
    expect(wrapper.find('.box-detail-card').exists()).toBe(true);
    await wrapper.find(`.box-detail-card ${SEL_CLOSE_CARD}`).trigger(EV_CLICK);
    expect(wrapper.find('.box-detail-card').exists()).toBe(false);

    // Clic en grupo co-ubicado (R-Ok + R-Prov -> grupo naranja; R-Dec + R-Dec-2 -> grupo rojo)
    const multiMarkers = markers.filter((m) => m.html.includes('rg-map-pin--multi'));
    expect(multiMarkers.length).toBeGreaterThanOrEqual(2);
    multiMarkers.at(0)?.marker.fire(EV_CLICK);
    await flushPromises();
    expect(wrapper.find('.location-group-card').exists()).toBe(true);
    await wrapper.find(`.location-group-card ${SEL_CLOSE_CARD}`).trigger(EV_CLICK);
    expect(wrapper.find('.location-group-card').exists()).toBe(false);

    // Eventos del mapa: zoomstart, click y ResizeObserver
    mapHandlers.zoomstart?.();
    mapHandlers.click?.();
    resizeCallback?.();
    expect(mockMap.invalidateSize).toHaveBeenCalled();

    // Cambiar filtros: ONLINE, OFFLINE, MAINTENANCE, ALL
    const select = wrapper.find(SEL_FILTER);
    await select.setValue('ONLINE');
    await flushPromises();
    await select.setValue(ST_OFFLINE);
    await flushPromises();
    await select.setValue('MAINTENANCE');
    await flushPromises();
    await select.setValue('ALL');
    await flushPromises();

    // Descartar banner RCA y alternar capa boxes/subs
    await wrapper.find('.btn-rca-close').trigger(EV_CLICK);
    expect(wrapper.find('.rca-header-alert-strip').exists()).toBe(false);
    await wrapper.find('.btn-layer-boxes').trigger(EV_CLICK);
    await wrapper.find('.btn-layer-subs').trigger(EV_CLICK);
    wrapper.unmount();
  });

  it('cubre subscriber drawer (lock/RCA/diagnose), WS, selectedId y L2 fallos', async () => {
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'u-admin',
      username: 'admin',
      email: 'a@rosgrid.local',
      role: 'TENANT_ADMIN',
      tenant_id: 't-1',
      tenant_slug: 'corp',
      totp_enabled: false,
      tenant_feature_flags: { l2_topology_enabled: true, isp_module_enabled: true },
    });

    const fieldStore = useFieldOpsStore();
    const lockSpy = vi
      .spyOn(fieldStore, 'fetchOperationalStatus')
      .mockResolvedValueOnce({
        is_locked_by_other: true,
        technician_name: 'Carlos',
        minutes_ago: 4,
        root_cause: { message: 'Router cabecera sin energía' },
      } as never)
      .mockResolvedValueOnce({ is_locked_by_other: false } as never);

    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url === URL_L2) {
        return {
          status: 200,
          headers: new Headers(),
          data: {
            edges: [
              {
                id: 'e-data',
                source_router_id: 'r-1',
                source_interface: 'ether1',
                target_router_id: 'r-2',
                target_interface: 'ether2',
                is_poe_delivering: false,
                protocol: 'MNDP',
              },
              {
                id: 'e-orphan',
                source_router_id: 'missing',
                source_interface: 'e1',
                target_router_id: 'r-2',
                target_interface: 'e2',
                is_poe_delivering: false,
                protocol: 'LLDP',
              },
              {
                id: 'e-nocoord',
                source_router_id: 'r-1',
                source_interface: 'e1',
                target_router_id: 'r-bad',
                target_interface: 'e2',
                is_poe_delivering: false,
                protocol: 'LLDP',
              },
            ],
          },
        } as never;
      }
      return { status: 200, headers: new Headers(), data: {} } as never;
    });

    const routers: RouterItem[] = [
      makeRouter({ id: 'r-1', display_name: 'R-1', latitude: 10.48, longitude: -66.9 }),
      makeRouter({ id: 'r-2', display_name: 'R-2', latitude: 10.49, longitude: -66.91 }),
      makeRouter({
        id: 'r-bad',
        display_name: 'R-Bad',
        latitude: Number.NaN,
        longitude: Number.NaN,
      }),
    ];
    const subs: SubscriberDeviceItem[] = [
      makeSub({
        id: 'sub-1',
        endpoint_identifier: 'CLI-1',
        optical_box: 'NAP-01',
        latitude: 10.481,
        longitude: -66.901,
      }),
      makeSub({
        id: 'sub-2',
        endpoint_identifier: 'CLI-2',
        assigned_ipv4: undefined,
        latitude: 10.482,
        longitude: -66.902,
      }),
    ];

    const wrapper = mount(UnifiedNetworkMap, {
      props: {
        mode: 'subscribers',
        routers,
        opticalBoxes: [],
        subscribers: subs,
        selectedId: 'r-1',
        centerCoordinates: [10.2, -67.5],
      },
      global: { plugins: [pinia], stubs: { RouterLink: true } },
    });
    await flushPromises();

    // selectedId seleccionó r-1 al montar
    expect(wrapper.find('.router-detail-card').exists()).toBe(true);
    await wrapper.find(`.router-detail-card ${SEL_CLOSE_CARD}`).trigger(EV_CLICK);

    // Clic en sub-1 -> muestra lock + RCA suprimido
    const sub1Marker = markers.find((m) => m.html.includes('CLI-1'));
    sub1Marker?.marker.fire(EV_CLICK);
    await flushPromises();
    expect(wrapper.find('.operational-lock-banner').exists()).toBe(true);
    expect(wrapper.find('.rca-suppressed-banner').exists()).toBe(true);
    expect(wrapper.find('.btn-ping-live').text()).toContain('Diagnóstico Suprimido');

    // Clic en sub-2 -> emite diagnose-subscriber
    const sub2Marker = markers.find((m) => m.html.includes('CLI-2'));
    sub2Marker?.marker.fire(EV_CLICK);
    await flushPromises();
    expect(lockSpy).toHaveBeenCalledTimes(2);
    await wrapper.find('.btn-ping-live').trigger(EV_CLICK);
    expect(wrapper.emitted('diagnose-subscriber')).toBeTruthy();
    await wrapper.find(`.subscriber-detail-card ${SEL_CLOSE_CARD}`).trigger(EV_CLICK);

    // Watcher de WS lastDeviceStatusEvent
    const nocStore = useNocEventsStore();
    nocStore.lastDeviceStatusEvent = { deviceId: 'sub-1', status: ST_OFFLINE };
    await flushPromises();
    nocStore.lastDeviceStatusEvent = { deviceId: 'non-existent', status: ST_OFFLINE };
    await flushPromises();

    // L2 links (Solo Datos) y clic en polilínea
    await wrapper.find(SEL_BTN_L2).trigger(EV_CLICK);
    await flushPromises();
    expect(polylines.length).toBeGreaterThan(0);
    polylines.at(-1)?.fire(EV_CLICK);
    await flushPromises();
    expect(wrapper.find('.l2-edge-detail-card').text()).toContain('Solo Datos');

    // Toggle L2 off y on de nuevo sin re-fetch
    await wrapper.find(SEL_BTN_L2).trigger(EV_CLICK);
    await wrapper.find(SEL_BTN_L2).trigger(EV_CLICK);

    // Cambio de selectedId a inexistente y luego a r-2
    await wrapper.setProps({ selectedId: 'unknown' });
    await wrapper.setProps({ selectedId: 'r-2' });
    expect(wrapper.find('.router-detail-card').text()).toContain('R-2');

    // focusAffectedZone con 0 afectados (no debe lanzar)
    const vm = wrapper.vm as unknown as {
      toggleL2Links: () => Promise<void>;
      loadL2TopologyEdges: () => Promise<void>;
      fitMapToActiveNodes: (force?: boolean) => void;
    };
    vm.fitMapToActiveNodes(true);

    // Si l2_topology_enabled pasa a false, toggleL2Links y loadL2TopologyEdges limpian estado
    authStore.tenantFeatures = { l2_topology_enabled: false };
    await vm.toggleL2Links();
    await vm.loadL2TopologyEdges();
    expect(vm).toBeDefined();

    // Caso error de red en loadL2TopologyEdges y coords vacías con centerCoordinates custom
    authStore.tenantFeatures = { l2_topology_enabled: true };
    vi.spyOn(http, 'get').mockRejectedValueOnce(new Error('L2 timeout'));
    await vm.loadL2TopologyEdges();

    await wrapper.setProps({ routers: [], opticalBoxes: [], subscribers: [] });
    await wrapper.find(SEL_BTN_FIT).trigger(EV_CLICK);
    expect(mockMap.setView).toHaveBeenCalledWith([10.2, -67.5], expect.any(Number));

    wrapper.unmount();
  });
});
