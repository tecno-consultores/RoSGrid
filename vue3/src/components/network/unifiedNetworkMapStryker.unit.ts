// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi, type Mock } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { reactive } from 'vue';
import L from 'leaflet';
import UnifiedNetworkMap from './UnifiedNetworkMap.vue';
import type {
  OperationalStatusResponse,
  OpticalBoxItem,
  RouterItem,
  SubscriberDeviceItem,
  TopologyEdge,
} from '@/types';
import { useAuthStore } from '@/stores/useAuthStore';
import { useFieldOpsStore } from '@/stores/useFieldOpsStore';
import { useNocEventsStore } from '@/stores/useNocEventsStore';
import { http } from '@/api/httpClient';

const TENANT_ID = 't-1';
const TS_ISO = '2026-01-01T00:00:00Z';
const URL_L2 = '/api/v1/topology/l2';
const TILE_URL = 'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png';
const ENV_MOCK_MAP = 'VITE_FORCE_MOCK_MAP';

const COLOR_GREEN = '#10B981';
const COLOR_AMBER = '#F59E0B';
const COLOR_RED = '#EF4444';
const COLOR_CYAN = '#00F0FF';
const COLOR_DROP = '#38BDF8';
const COLOR_POE = '#FACC15';
const COLOR_DATA = '#06B6D4';

const MODE_SUBS = 'subscribers';
const MODE_INV = 'inventory';
const MODE_WALL = 'wallboard';

const ST_ONLINE = 'ONLINE';
const ST_OFFLINE = 'OFFLINE';
const ST_MAINT = 'MAINTENANCE';
const ST_PROD = 'PRODUCTION';
const ST_DECOMM = 'DECOMMISSIONED';
const ST_PROV = 'PROVISIONING';
const ST_ACTIVE = 'ACTIVE';

const LBL_ONLINE = 'ONLINE / OPERATIVO';
const LBL_OFFLINE = 'CAÍDO / SIN ALCANCE';
const LBL_MAINT = 'EN MANTENIMIENTO / PROVISIÓN';
const BADGE_ONLINE = 'badge-online';
const BADGE_OFFLINE = 'badge-offline';
const BADGE_WARN = 'badge-warning';
const PULSE_DANGER = 'router-pulse-danger';
const PULSE_WARN = 'router-pulse-warning';

const PIN_CONTAINER = 'rg-map-pin-container';
const PIN_MULTI = 'rg-map-pin--multi';
const BOX_CONTAINER = 'rg-box-marker-container';
const SUB_CONTAINER = 'rg-sub-marker-container';
const SUB_PULSE_RCA = 'sub-rca-pulse';
const FN_POLYLINE = 'polyline';
const ID_R_CORE = 'r-core';

const EV_CLICK = 'click';
const EV_ZOOMSTART = 'zoomstart';
const EV_KEYDOWN = 'keydown';
const EV_SELECT_ROUTER = 'select-router';
const EV_SELECT_SUB = 'select-subscriber';

const SEL_ROU_BTN = '.btn-layer-routers';
const SEL_BOX_BTN = '.btn-layer-boxes';
const SEL_SUB_BTN = '.btn-layer-subs';
const SEL_L2_BTN = '#btn-layer-l2-links';
const SEL_FIT_BTN = '#btn-map-fit-bounds';
const SEL_FILTER = '.rg-select-filter';
const SEL_RCA_FOCUS = '.btn-rca-focus';
const SEL_ROUTER_CARD = '.router-detail-card';
const SEL_L2_CARD = '.l2-edge-detail-card';
const SEL_LOCK_BANNER = '.operational-lock-banner';
const SEL_LEAFLET = '.unified-leaflet-container';
const SEL_ACTIVE_CLS = 'btn-layer-toggle--active';

const DASH_SPIDER = '3, 4';
const DASH_FEEDER = '4, 4';
const DASH_DROP = '2, 4';
const DASH_L2 = '6, 6';

const ID_R_LAT0 = 'r-lat0';
const ID_R_LNG0 = 'r-lng0';
const ID_R_ZERO = 'r-zero';
const ID_B_LAT0 = 'b-lat0';
const ID_B_ZERO = 'b-zero';
const CODE_NAP_LNG0 = 'NAP-LNG0';

const ID_R_OFF = 'r-off';
const ID_R_MAINT = 'r-maint';
const ID_R_NAN = 'r-nan';
const ID_R_GRP1 = 'r-grp1';
const ID_R_DOWN = 'r-down';
const ID_R_OTHER = 'r-other';
const ID_B_NEAR = 'box-near';
const ID_SUB_ALONE = 'sub-standalone';

const LBL_R_OFF = 'R-OFF';
const LBL_R_MAINT = 'R-MAINT';
const LBL_R_MREACH = 'R-MREACH';
const LBL_NAP_FAR = 'NAP-FAR';
const LBL_NAP_NEAR = 'NAP-NEAR';
const LBL_NAP_FULL = 'NAP-FULL';
const LBL_NAP_DEF = 'NAP-DEF';
const LBL_NAP_INV = 'NAP-INV';
const LBL_NAP_W1 = 'NAP-W1';
const LBL_VIP = 'Cliente VIP';
const LBL_CLI_ALONE = 'CLI-ALONE';
const LBL_CLI_A1 = 'CLI-A-1';
const LBL_SUB_W1 = 'SUB-W1';

interface MapMountProps {
  mode?: typeof MODE_SUBS | typeof MODE_INV | typeof MODE_WALL;
  allowWebfig?: boolean;
  routers?: RouterItem[];
  opticalBoxes?: OpticalBoxItem[];
  subscribers?: SubscriberDeviceItem[];
  selectedId?: string | null;
  centerCoordinates?: [number, number];
  zoomLevel?: number;
}

interface LocationGroupExposed {
  lat: number;
  lng: number;
  routers: RouterItem[];
}

interface MapVmExposed {
  activeRouter: RouterItem | null;
  activeLocationGroup: LocationGroupExposed | null;
  activeL2Edge: TopologyEdge | null;
  showL2Links: boolean;
  l2Edges: TopologyEdge[];
  toggleL2Links: () => Promise<void>;
  loadL2TopologyEdges: () => Promise<void>;
  buildLocationGroups: (routers: RouterItem[]) => LocationGroupExposed[];
  getDistanceMeters: (lat1: number, lon1: number, lat2: number, lon2: number) => number;
  getGroupStatus: (routers: RouterItem[]) => {
    color: string;
    label: string;
    badgeClass: string;
    pulseClass: string;
  };
  renderAllLayers: () => void;
  spiderfyGroup: (grp: LocationGroupExposed) => void;
  clearSpiderLayer: () => void;
  resolveSubscriberBaseCoords: (s: SubscriberDeviceItem) => [number, number] | null;
  getSubscriberColor: (sub: SubscriberDeviceItem) => string;
  hasInitialAutoCentered: boolean;
  collectAllValidCoordinates: () => Array<[number, number]>;
  fitMapToActiveNodes: (force?: boolean) => void;
}

interface MockLayerGroup {
  addTo: ReturnType<typeof vi.fn>;
  clearLayers: ReturnType<typeof vi.fn>;
  addLayer: ReturnType<typeof vi.fn>;
}

interface MarkerCall {
  coords: L.LatLngExpression;
  opts?: L.MarkerOptions;
  marker: L.Marker;
  html: string;
}

interface PolylineCall {
  latlngs: L.LatLngExpression[] | L.LatLngExpression[][];
  opts?: L.PolylineOptions;
  poly: L.Polyline;
}

function makeRouter(overrides: Partial<RouterItem>): RouterItem {
  return {
    id: ID_R_CORE,
    tenant_id: TENANT_ID,
    display_name: 'Router-Core',
    ip_address: '10.0.0.1',
    api_port: 8728,
    ros_version: '7.18',
    admin_state: ST_PROD,
    is_reachable: true,
    latitude: 10.4806,
    longitude: -66.9036,
    ...overrides,
  };
}

function makeBox(overrides: Partial<OpticalBoxItem>): OpticalBoxItem {
  return {
    id: 'box-base',
    tenant_id: TENANT_ID,
    router_id: ID_R_CORE,
    box_code: 'NAP-01',
    capacity_ports: 16,
    occupied_ports_count: 4,
    available_ports_count: 12,
    splitter_ratio: '1:16',
    installation_type: 'POSTE',
    latitude: 10.49,
    longitude: -66.92,
    status: ST_ACTIVE,
    created_at: TS_ISO,
    updated_at: TS_ISO,
    ...overrides,
  };
}

function makeSub(overrides: Partial<SubscriberDeviceItem>): SubscriberDeviceItem {
  return {
    id: 'sub-base',
    tenant_id: TENANT_ID,
    router_id: ID_R_CORE,
    service_type: 'FTTH_PPPOE',
    auth_backend: 'ROUTEROS_LOCAL',
    onu_mode: 'ROUTER',
    endpoint_identifier: 'CLI-BASE',
    assigned_ipv4: '100.64.0.1',
    last_reachability_status: ST_ONLINE,
    latitude: 10.485,
    longitude: -66.905,
    status: ST_ACTIVE,
    created_at: TS_ISO,
    updated_at: TS_ISO,
    ...overrides,
  };
}

function makeEdge(overrides: Partial<TopologyEdge>): TopologyEdge {
  return {
    id: 'edge-1',
    source_router_id: 'r-1',
    source_interface: 'ether1',
    target_router_id: 'r-2',
    target_interface: 'ether2',
    is_poe_delivering: true,
    poe_power_watts: 15,
    protocol: 'LLDP',
    ...overrides,
  };
}

function buildRenderRouters(): RouterItem[] {
  return [
    makeRouter({
      id: 'r-on',
      display_name: 'R-ON',
      is_reachable: true,
      admin_state: ST_PROD,
      latitude: 10.4806,
      longitude: -66.9036,
    }),
    makeRouter({
      id: ID_R_OFF,
      display_name: LBL_R_OFF,
      is_reachable: false,
      admin_state: ST_PROD,
      latitude: 10.49,
      longitude: -66.91,
    }),
    makeRouter({
      id: ID_R_MAINT,
      display_name: LBL_R_MAINT,
      is_reachable: false,
      admin_state: ST_MAINT,
      latitude: 10.5,
      longitude: -66.92,
    }),
    makeRouter({
      id: 'r-mreach',
      display_name: LBL_R_MREACH,
      is_reachable: true,
      admin_state: ST_MAINT,
      latitude: 10.51,
      longitude: -66.93,
    }),
    makeRouter({
      id: ID_R_GRP1,
      display_name: 'R-GRP1',
      is_reachable: true,
      admin_state: ST_DECOMM,
      latitude: 10.52,
      longitude: -66.94,
    }),
    makeRouter({
      id: 'r-grp2',
      display_name: 'R-GRP2',
      is_reachable: true,
      admin_state: ST_PROV,
      latitude: 10.52001,
      longitude: -66.94001,
    }),
    makeRouter({
      id: ID_R_NAN,
      display_name: 'R-NAN',
      latitude: Number.NaN,
      longitude: Number.NaN,
    }),
  ];
}

function buildRenderBoxes(): OpticalBoxItem[] {
  return [
    makeBox({
      id: 'box-far',
      box_code: LBL_NAP_FAR,
      capacity_ports: 10,
      occupied_ports_count: 7,
      latitude: 10.4806 + 0.00017,
      longitude: -66.9036,
    }),
    makeBox({
      id: ID_B_NEAR,
      box_code: LBL_NAP_NEAR,
      capacity_ports: 10,
      occupied_ports_count: 8,
      latitude: 10.4806,
      longitude: -66.9036,
    }),
    makeBox({
      id: 'box-full',
      box_code: LBL_NAP_FULL,
      capacity_ports: 10,
      occupied_ports_count: 10,
      latitude: 10.53,
      longitude: -66.95,
    }),
    makeBox({
      id: 'box-zero',
      box_code: LBL_NAP_DEF,
      capacity_ports: 0,
      occupied_ports_count: 0,
      latitude: 0,
      longitude: -66.96,
    }),
    makeBox({ id: 'box-inv', box_code: LBL_NAP_INV, latitude: 0, longitude: 0 }),
  ];
}

function buildRenderSubscribers(): SubscriberDeviceItem[] {
  const anchorSubs = Array.from({ length: 9 }, (_, idx) => {
    const reach = idx === 1 ? ST_OFFLINE : idx === 2 ? undefined : ST_ONLINE;
    return makeSub({
      id: `sub-a-${idx}`,
      router_id: idx === 0 ? ID_R_OFF : 'r-on',
      optical_box_id: idx === 0 ? ID_B_NEAR : undefined,
      customer_name: idx === 0 ? LBL_VIP : undefined,
      endpoint_identifier: `CLI-A-${idx}`,
      last_reachability_status: reach,
      latitude: 10.4806,
      longitude: -66.9036,
    });
  });
  const standaloneSub = makeSub({
    id: ID_SUB_ALONE,
    endpoint_identifier: LBL_CLI_ALONE,
    latitude: 10.4806 - 0.000181,
    longitude: -66.9036,
  });
  return [...anchorSubs, standaloneSub];
}

const origDivIconFn = L.divIcon.bind(L);
const origMarkerFn = L.marker.bind(L);
const origPolylineFn = L.polyline.bind(L);

describe('UnifiedNetworkMap.vue — Suite Anti-Mutantes Stryker (Track A)', () => {
  let pinia: ReturnType<typeof createPinia>;
  let divIconCalls: L.DivIconOptions[];
  let markerCalls: MarkerCall[];
  let polylineCalls: PolylineCall[];
  let layerGroups: MockLayerGroup[];
  let zoomstartCallbacks: Array<() => void>;
  let mapClickCallbacks: Array<() => void>;
  let resizeCallbacks: Array<() => void>;
  let observeSpy: ReturnType<typeof vi.fn>;
  let disconnectSpy: ReturnType<typeof vi.fn>;
  let tileAddToSpy: ReturnType<typeof vi.fn>;
  let zoomAddToSpy: ReturnType<typeof vi.fn>;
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

  function mountMap(props: MapMountProps) {
    return mount(UnifiedNetworkMap, {
      props,
      global: { plugins: [pinia], stubs: { RouterLink: true } },
    });
  }

  function resetLayerRecords(): void {
    divIconCalls = [];
    markerCalls = [];
    polylineCalls = [];
  }

  beforeEach(() => {
    globalThis.localStorage?.clear?.();
    vi.restoreAllMocks();
    pinia = createPinia();
    setActivePinia(pinia);
    resetLayerRecords();
    layerGroups = [];
    zoomstartCallbacks = [];
    mapClickCallbacks = [];
    resizeCallbacks = [];
    observeSpy = vi.fn();
    disconnectSpy = vi.fn();
    tileAddToSpy = vi.fn();
    zoomAddToSpy = vi.fn();

    Object.defineProperty(navigator, 'webdriver', { value: false, configurable: true });

    class MockResizeObserver {
      constructor(cb: () => void) {
        resizeCallbacks.push(cb);
      }
      observe = observeSpy;
      disconnect = disconnectSpy;
    }
    vi.stubGlobal('ResizeObserver', MockResizeObserver);

    vi.spyOn(L, 'divIcon').mockImplementation((opts) => {
      if (opts) divIconCalls.push(opts);
      return origDivIconFn(opts);
    });

    vi.spyOn(L, 'marker').mockImplementation((coords, opts) => {
      const m = origMarkerFn(coords, opts);
      const html = String(
        (opts?.icon as { options?: { html?: string } } | undefined)?.options?.html || '',
      );
      markerCalls.push({ coords, opts, marker: m, html });
      return m;
    });

    vi.spyOn(L, FN_POLYLINE).mockImplementation((latlngs, opts) => {
      const p = origPolylineFn(latlngs, opts);
      polylineCalls.push({ latlngs, opts, poly: p });
      return p;
    });

    vi.spyOn(L, 'latLngBounds');
    vi.spyOn(L.DomEvent, 'stopPropagation').mockImplementation(() => L.DomEvent);

    mockMap = {
      setView: vi.fn().mockReturnThis(),
      fitBounds: vi.fn().mockReturnThis(),
      invalidateSize: vi.fn(),
      flyTo: vi.fn(),
      remove: vi.fn(),
      on: vi.fn((ev: string, fn: () => void) => {
        if (ev === EV_ZOOMSTART) zoomstartCallbacks.push(fn);
        if (ev === EV_CLICK) mapClickCallbacks.push(fn);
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
    vi.spyOn(L, 'layerGroup').mockImplementation(() => {
      const lg: MockLayerGroup = { addTo: vi.fn(), clearLayers: vi.fn(), addLayer: vi.fn() };
      lg.addTo.mockReturnValue(lg);
      layerGroups.push(lg);
      return lg as unknown as L.LayerGroup;
    });
    vi.spyOn(L, 'tileLayer').mockReturnValue({
      addTo: tileAddToSpy,
    } as unknown as L.TileLayer);
    vi.spyOn(L.control, 'zoom').mockReturnValue({
      addTo: zoomAddToSpy,
    } as unknown as L.Control.Zoom);
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it('valida matemática pura, grupos, estados y coordenadas vía vm', () => {
    const routers = [
      makeRouter({ id: ID_R_LAT0, latitude: 0, longitude: -66.9 }),
      makeRouter({ id: ID_R_LNG0, latitude: 10.48, longitude: 0 }),
      makeRouter({ id: ID_R_ZERO, latitude: 0, longitude: 0 }),
    ];
    const boxes = [
      makeBox({ id: ID_B_LAT0, box_code: 'NAP-LAT0', latitude: 0, longitude: -66.4 }),
      makeBox({ id: 'b-lng0', box_code: CODE_NAP_LNG0, latitude: 10.4, longitude: 0 }),
      makeBox({ id: ID_B_ZERO, box_code: 'NAP-ZERO', latitude: 0, longitude: 0 }),
    ];
    const wrapper = mountMap({ mode: MODE_INV, routers, opticalBoxes: boxes, subscribers: [] });
    const vm = wrapper.vm as unknown as MapVmExposed;

    // 1. getDistanceMeters
    expect(vm.getDistanceMeters(10.4806, -66.9036, 10.4806, -66.9036)).toBe(0);
    expect(vm.getDistanceMeters(10.0, -66.0, 10.001, -66.0)).toBeCloseTo(111.1949, 2);
    expect(vm.getDistanceMeters(10.4806, -66.9036, 10.4816, -66.9026)).toBeCloseTo(155.947, 2);
    expect(vm.getDistanceMeters(45.0, 10.0, 45.001, 10.001)).toBeCloseTo(136.185, 2);

    // 2. buildLocationGroups: inválidos, (0, lon)/(lat, 0) y frontera <= 25 vs > 25
    const invalidRouters = [
      makeRouter({ id: 'inv-1', latitude: undefined, longitude: -66 }),
      makeRouter({ id: 'inv-2', latitude: null as unknown as number, longitude: -66 }),
      makeRouter({ id: 'inv-3', latitude: '' as unknown as number, longitude: -66 }),
      makeRouter({ id: 'inv-4', latitude: 10, longitude: undefined }),
      makeRouter({ id: 'inv-5', latitude: 10, longitude: null as unknown as number }),
      makeRouter({ id: 'inv-6', latitude: 10, longitude: '' as unknown as number }),
      makeRouter({ id: 'inv-7', latitude: Number.NaN, longitude: -66 }),
      makeRouter({ id: 'inv-8', latitude: 10, longitude: Number.NaN }),
      makeRouter({ id: 'inv-9', latitude: 0, longitude: 0 }),
    ];
    expect(vm.buildLocationGroups(invalidRouters)).toHaveLength(0);
    expect(vm.buildLocationGroups([routers[0], routers[1]])).toHaveLength(2);

    const gA = makeRouter({ id: 'g-a', latitude: 10.4806, longitude: -66.9036 });
    const gIn = makeRouter({ id: 'g-in', latitude: 10.4806 + 0.000224, longitude: -66.9036 });
    const gOut = makeRouter({ id: 'g-out', latitude: 10.4806 + 0.000226, longitude: -66.9036 });
    const groupedIn = vm.buildLocationGroups([gA, gIn]);
    expect(groupedIn).toHaveLength(1);
    expect(groupedIn[0].routers).toHaveLength(2);
    expect(vm.buildLocationGroups([gA, gOut])).toHaveLength(2);

    // 3. getGroupStatus completo
    const rOk = makeRouter({ id: 's-ok', is_reachable: true, admin_state: ST_PROD });
    const rOff = makeRouter({ id: 's-off', is_reachable: false, admin_state: ST_PROD });
    const rDec = makeRouter({ id: 's-dec', is_reachable: true, admin_state: ST_DECOMM });
    const rMaint = makeRouter({ id: 's-m', is_reachable: true, admin_state: ST_MAINT });
    const rProv = makeRouter({ id: 's-p', is_reachable: true, admin_state: ST_PROV });
    const expectedAlertStatus = {
      color: COLOR_RED,
      label: 'ALERTAS / SIN ALCANCE',
      badgeClass: BADGE_OFFLINE,
      pulseClass: PULSE_DANGER,
    };
    const expectedWarnStatus = {
      color: COLOR_AMBER,
      label: 'MANTENIMIENTO / PROVISIÓN',
      badgeClass: BADGE_WARN,
      pulseClass: PULSE_WARN,
    };
    expect(vm.getGroupStatus([rOk, rOff])).toEqual(expectedAlertStatus);
    expect(vm.getGroupStatus([rOk, rDec])).toEqual(expectedAlertStatus);
    expect(vm.getGroupStatus([rOk, rMaint])).toEqual(expectedWarnStatus);
    expect(vm.getGroupStatus([rOk, rProv])).toEqual(expectedWarnStatus);
    expect(vm.getGroupStatus([rOk, makeRouter({ id: 's-ok2' })])).toEqual({
      color: COLOR_GREEN,
      label: LBL_ONLINE,
      badgeClass: BADGE_ONLINE,
      pulseClass: '',
    });

    // 4. getSubscriberColor fronteras
    const cOff = vm.getSubscriberColor(makeSub({ last_reachability_status: ST_OFFLINE }));
    const cSusp = vm.getSubscriberColor(
      makeSub({ last_reachability_status: ST_ONLINE, status: 'SUSPENDED' }),
    );
    const cPend = vm.getSubscriberColor(makeSub({ status: 'PENDING_INSTALL' }));
    const cLat39 = vm.getSubscriberColor(makeSub({ ping_latency_ms: 39, packet_loss_pct: 0 }));
    const cLat40 = vm.getSubscriberColor(makeSub({ ping_latency_ms: 40, packet_loss_pct: 0 }));
    const cLoss09 = vm.getSubscriberColor(makeSub({ ping_latency_ms: null, packet_loss_pct: 0.9 }));
    const cLoss1 = vm.getSubscriberColor(makeSub({ ping_latency_ms: null, packet_loss_pct: 1 }));
    const cNulls = vm.getSubscriberColor(makeSub({ ping_latency_ms: null, packet_loss_pct: null }));
    expect([cOff, cSusp, cPend, cLat39, cLat40, cLoss09, cLoss1, cNulls]).toEqual([
      COLOR_RED,
      COLOR_RED,
      COLOR_AMBER,
      COLOR_GREEN,
      COLOR_AMBER,
      COLOR_GREEN,
      COLOR_AMBER,
      COLOR_GREEN,
    ]);

    // 5. resolveSubscriberBaseCoords
    expect(vm.resolveSubscriberBaseCoords(makeSub({ latitude: 0, longitude: -66.5 }))).toEqual([
      0, -66.5,
    ]);
    expect(vm.resolveSubscriberBaseCoords(makeSub({ latitude: 10.5, longitude: 0 }))).toEqual([
      10.5, 0,
    ]);
    expect(
      vm.resolveSubscriberBaseCoords(
        makeSub({ latitude: 0, longitude: 0, optical_box_id: ID_B_LAT0 }),
      ),
    ).toEqual([0, -66.4]);
    expect(
      vm.resolveSubscriberBaseCoords(
        makeSub({ latitude: Number.NaN, longitude: Number.NaN, optical_box: CODE_NAP_LNG0 }),
      ),
    ).toEqual([10.4, 0]);
    expect(
      vm.resolveSubscriberBaseCoords(
        makeSub({ latitude: 0, longitude: 0, optical_box_id: ID_B_ZERO, router_id: ID_R_LAT0 }),
      ),
    ).toEqual([0, -66.9]);
    expect(
      vm.resolveSubscriberBaseCoords(
        makeSub({ latitude: undefined, longitude: undefined, router_id: ID_R_LNG0 }),
      ),
    ).toEqual([10.48, 0]);
    expect(
      vm.resolveSubscriberBaseCoords(makeSub({ latitude: 0, longitude: 0, router_id: ID_R_ZERO })),
    ).toBeNull();
    expect(
      vm.resolveSubscriberBaseCoords(
        makeSub({ latitude: Number.NaN, longitude: 10, router_id: 'r-missing' }),
      ),
    ).toBeNull();

    wrapper.unmount();
  });

  it('cubre spiderfyGroup (1, 4, 8), clearSpiderLayer, catch polyline y teclado', () => {
    const rList = Array.from({ length: 8 }, (_, idx) =>
      makeRouter({ id: `sp-${idx}`, display_name: `SP-${idx}`, latitude: 10.48, longitude: -66.9 }),
    );
    const wrapper = mountMap({ mode: MODE_WALL, routers: [rList[0]] });
    const vm = wrapper.vm as unknown as MapVmExposed;
    const spiderLayerMock = layerGroups.at(1);

    // count = 1: no proyecta ni desproyecta
    resetLayerRecords();
    mockMap.latLngToLayerPoint.mockClear();
    mockMap.layerPointToLatLng.mockClear();
    vm.spiderfyGroup({ lat: 10.48, lng: -66.9, routers: [rList[0]] });
    expect(mockMap.latLngToLayerPoint).not.toHaveBeenCalled();
    expect(mockMap.layerPointToLatLng).not.toHaveBeenCalled();
    expect(markerCalls).toHaveLength(1);
    expect(markerCalls[0].coords).toEqual(L.latLng(10.48, -66.9));

    // count = 4: radius = 45 + 4*5 = 65
    resetLayerRecords();
    mockMap.latLngToLayerPoint.mockClear();
    mockMap.layerPointToLatLng.mockClear();
    vm.spiderfyGroup({ lat: 10.48, lng: -66.9, routers: rList.slice(0, 4) });
    expect(mockMap.latLngToLayerPoint).toHaveBeenCalledWith(L.latLng(10.48, -66.9));
    expect(mockMap.layerPointToLatLng).toHaveBeenCalledTimes(4);
    const centerPt = L.point(-66.9 * 1000, -10.48 * 1000);
    expect(mockMap.layerPointToLatLng).toHaveBeenNthCalledWith(
      1,
      L.point(centerPt.x + 65 * Math.cos(-Math.PI / 2), centerPt.y + 65 * Math.sin(-Math.PI / 2)),
    );
    expect(mockMap.layerPointToLatLng).toHaveBeenNthCalledWith(
      2,
      L.point(centerPt.x + 65, centerPt.y),
    );
    expect(polylineCalls).toHaveLength(4);
    expect(polylineCalls[0].opts).toEqual({
      color: COLOR_CYAN,
      weight: 1.5,
      opacity: 0.8,
      dashArray: DASH_SPIDER,
    });
    expect(divIconCalls.at(-1)?.className).toBe(PIN_CONTAINER);
    expect(divIconCalls.at(-1)?.iconSize).toEqual([24, 24]);
    expect(divIconCalls.at(-1)?.iconAnchor).toEqual([12, 12]);
    expect(markerCalls[1].opts?.keyboard).toBe(false);

    // Click en marcador del spider llama a L.DomEvent.stopPropagation y selecciona router
    markerCalls[1].marker.fire(EV_CLICK, { originalEvent: new MouseEvent(EV_CLICK) });
    expect(L.DomEvent.stopPropagation).toHaveBeenCalledTimes(1);
    expect(vm.activeRouter?.id).toBe('sp-1');
    expect(vm.activeLocationGroup).toBeNull();
    expect(wrapper.emitted(EV_SELECT_ROUTER)).toContainEqual(['sp-1']);

    // count = 8: tope de radio en 75 (Math.min(75, 45 + 40) = 75)
    resetLayerRecords();
    mockMap.layerPointToLatLng.mockClear();
    vm.spiderfyGroup({ lat: 10.48, lng: -66.9, routers: rList });
    expect(mockMap.layerPointToLatLng).toHaveBeenNthCalledWith(
      1,
      L.point(centerPt.x, centerPt.y - 75),
    );
    expect(markerCalls).toHaveLength(8);

    // Catch de L.polyline en spiderfyGroup no impide agregar el marcador
    resetLayerRecords();
    vi.spyOn(L, FN_POLYLINE).mockImplementationOnce(() => {
      throw new Error('svg disabled');
    });
    vm.spiderfyGroup({ lat: 10.48, lng: -66.9, routers: [rList[0]] });
    expect(markerCalls).toHaveLength(1);

    // clearSpiderLayer + zoomstart + click en mapa
    spiderLayerMock?.clearLayers.mockClear();
    vm.clearSpiderLayer();
    zoomstartCallbacks.at(-1)?.();
    mapClickCallbacks.at(-1)?.();
    expect(spiderLayerMock?.clearLayers).toHaveBeenCalledTimes(3);

    // attachMarkerKeyboardSupport: sin element, fallback a rootEl, doble 'add', tecla ignorada
    const mNoEl = markerCalls[0].marker;
    (mNoEl as unknown as { getElement: () => undefined }).getElement = () => undefined;
    mNoEl.fire('add');

    const rootOnlyEl = document.createElement('div');
    const prevEmits = wrapper.emitted(EV_SELECT_ROUTER)?.length ?? 0;
    (mNoEl as unknown as { getElement: () => HTMLElement }).getElement = () => rootOnlyEl;
    mNoEl.fire('add');
    mNoEl.fire('add');
    expect(rootOnlyEl.dataset.keyboardBound).toBe('true');
    rootOnlyEl.dispatchEvent(new KeyboardEvent(EV_KEYDOWN, { key: 'Escape', bubbles: true }));
    expect(wrapper.emitted(EV_SELECT_ROUTER)?.length ?? 0).toBe(prevEmits);
    rootOnlyEl.dispatchEvent(new KeyboardEvent(EV_KEYDOWN, { key: 'Enter', bubbles: true }));
    expect(wrapper.emitted(EV_SELECT_ROUTER)?.length ?? 0).toBe(prevEmits + 1);

    wrapper.unmount();
  });

  it('verifica espías Leaflet en renderAllLayers: filtros, NAP, abonados y L2', async () => {
    const authStore = useAuthStore();
    authStore.tenantFeatures = { isp_module_enabled: true, l2_topology_enabled: true };

    const fieldStore = useFieldOpsStore();
    const deferredResolvers: Array<(val: OperationalStatusResponse | null) => void> = [];
    const deferredPromise = new Promise<OperationalStatusResponse | null>((res) => {
      deferredResolvers.push(res);
    });
    vi.spyOn(fieldStore, 'fetchOperationalStatus')
      .mockImplementationOnce(() => deferredPromise)
      .mockResolvedValueOnce({
        device_id: ID_SUB_ALONE,
        is_locked: false,
        is_locked_by_other: false,
      });

    const getSpy = vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      headers: new Headers(),
      data: {
        edges: [
          makeEdge({
            id: 'e-poe',
            source_router_id: 'r-on',
            target_router_id: ID_R_OFF,
            is_poe_delivering: true,
          }),
          makeEdge({
            id: 'e-data',
            source_router_id: ID_R_OFF,
            target_router_id: ID_R_MAINT,
            is_poe_delivering: false,
          }),
          makeEdge({ id: 'e-nan', source_router_id: 'r-on', target_router_id: ID_R_NAN }),
        ],
      },
    } as never);

    const wrapper = mountMap({
      mode: MODE_SUBS,
      routers: buildRenderRouters(),
      opticalBoxes: buildRenderBoxes(),
      subscribers: buildRenderSubscribers(),
    });
    await flushPromises();
    expect((wrapper.find(SEL_FILTER).element as HTMLSelectElement).value).toBe('ALL');

    resetLayerRecords();
    await wrapper.find(SEL_ROU_BTN).trigger(EV_CLICK);
    await flushPromises();

    // Pines individuales (ONLINE, OFFLINE, MAINT) y pin multi-router
    const rOnMarker = markerCalls.find((m) => m.html.includes('R-ON'));
    expect(rOnMarker?.html).toContain(`--pin-color: ${COLOR_GREEN}`);
    expect(rOnMarker?.html).toContain(LBL_ONLINE);
    expect(rOnMarker?.opts?.keyboard).toBe(false);

    const rOffMarker = markerCalls.find((m) => m.html.includes(LBL_R_OFF));
    expect(rOffMarker?.html).toContain(`--pin-color: ${COLOR_RED}`);
    expect(rOffMarker?.html).toContain(LBL_OFFLINE);
    expect(rOffMarker?.html).toContain(PULSE_DANGER);

    const rMaintMarker = markerCalls.find((m) => m.html.includes(LBL_R_MAINT));
    expect(rMaintMarker?.html).toContain(`--pin-color: ${COLOR_RED}`);
    expect(rMaintMarker?.html).toContain(LBL_OFFLINE);
    expect(rMaintMarker?.html).toContain(PULSE_DANGER);

    const rMreachMarker = markerCalls.find((m) => m.html.includes(LBL_R_MREACH));
    expect(rMreachMarker?.html).toContain(`--pin-color: ${COLOR_AMBER}`);
    expect(rMreachMarker?.html).toContain(LBL_MAINT);
    expect(rMreachMarker?.html).toContain(PULSE_WARN);

    const grpMarker = markerCalls.find((m) => m.html.includes(PIN_MULTI));
    expect(grpMarker?.html).toContain('Sitio con 2 routers: R-GRP1, R-GRP2');
    expect(grpMarker?.html).toContain('<span class="pin-count-badge">2</span>');
    expect(grpMarker?.html).toContain('2 Equipos (R-GRP1+)');
    const grpIconOpt = divIconCalls.find((d) => String(d.html).includes(PIN_MULTI));
    expect(grpIconOpt?.iconSize).toEqual([28, 28]);
    expect(grpIconOpt?.iconAnchor).toEqual([14, 14]);

    // Click en router individual limpia spiderLayer y muestra badge-offline
    layerGroups.at(1)?.clearLayers.mockClear();
    rOffMarker?.marker.fire(EV_CLICK);
    await flushPromises();
    expect(layerGroups.at(1)?.clearLayers).toHaveBeenCalledTimes(1);
    expect(wrapper.find(`${SEL_ROUTER_CARD} .${BADGE_OFFLINE}`).exists()).toBe(true);

    grpMarker?.marker.fire(EV_CLICK);
    await flushPromises();
    expect(wrapper.emitted(EV_SELECT_ROUTER)).toContainEqual([ID_R_GRP1]);

    // Cajas NAP: colores, coordenadas y feederLine
    const farBox = markerCalls.find((m) => m.html.includes(LBL_NAP_FAR));
    expect(farBox?.html).toContain(`--box-color: ${COLOR_GREEN}`);
    expect(farBox?.coords).toEqual([10.4806 + 0.00017, -66.9036]);

    const nearBox = markerCalls.find((m) => m.html.includes(LBL_NAP_NEAR));
    expect(nearBox?.html).toContain(`--box-color: ${COLOR_AMBER}`);
    const nearBoxCoords = nearBox?.coords as [number, number];
    expect(nearBoxCoords[0]).toBeCloseTo(10.4808125, 6);
    expect(nearBoxCoords[1]).toBeCloseTo(-66.9036569, 6);

    expect(markerCalls.find((m) => m.html.includes(LBL_NAP_FULL))?.html).toContain(
      `--box-color: ${COLOR_RED}`,
    );
    expect(markerCalls.find((m) => m.html.includes(LBL_NAP_DEF))?.html).toContain('0/16 puertos');
    expect(markerCalls.find((m) => m.html.includes(LBL_NAP_INV))).toBeUndefined();

    const boxIcon = divIconCalls.find((d) => d.className === BOX_CONTAINER);
    expect(boxIcon?.iconSize).toEqual([24, 24]);
    expect(boxIcon?.iconAnchor).toEqual([12, 12]);

    const feederPoly = polylineCalls.find((p) => p.opts?.color === COLOR_GREEN);
    expect(feederPoly?.opts).toEqual({
      color: COLOR_GREEN,
      weight: 1.5,
      opacity: 0.65,
      dashArray: DASH_FEEDER,
    });

    // Abonados: etiquetas, RCA pulse, SVG polygon, colisión subIndex=8 y dropLine
    const sub0Marker = markerCalls.find((m) => m.html.includes(LBL_VIP));
    expect(sub0Marker?.html).toContain(SUB_PULSE_RCA);
    expect(sub0Marker?.html).toContain(
      '<polygon points="10,2 19,18 1,18" fill="#10B981" stroke="#0B0F19"',
    );
    expect(markerCalls.find((m) => m.html.includes('CLI-A-2'))?.html).toContain(`(${ST_ONLINE})`);
    const sub8Coords = markerCalls.find((m) => m.html.includes('CLI-A-8'))?.coords as [
      number,
      number,
    ];
    expect(sub8Coords[0]).toBeCloseTo(10.480167, 5);
    expect(sub8Coords[1]).toBeCloseTo(-66.90335, 5);
    const aloneMarker = markerCalls.find((m) => m.html.includes(LBL_CLI_ALONE));
    expect(aloneMarker?.coords).toEqual([10.4806 - 0.000181, -66.9036]);

    const subIcon = divIconCalls.find((d) => d.className === SUB_CONTAINER);
    expect(subIcon?.iconSize).toEqual([22, 22]);
    expect(subIcon?.iconAnchor).toEqual([11, 11]);

    const dropPoly = polylineCalls.find(
      (p) => p.opts?.color === COLOR_DROP && p.opts?.dashArray === DASH_DROP,
    );
    expect(dropPoly?.opts).toEqual({
      color: COLOR_DROP,
      weight: 1.2,
      opacity: 0.55,
      dashArray: DASH_DROP,
    });
    const dropLatLngs = dropPoly?.latlngs as Array<[number, number]>;
    expect(dropLatLngs[0][0]).toBeCloseTo(10.4808125, 6);
    expect(dropLatLngs[0][1]).toBeCloseTo(-66.9036569, 6);

    // Race condition en clic de abonado
    sub0Marker?.marker.fire(EV_CLICK);
    aloneMarker?.marker.fire(EV_CLICK);
    await flushPromises();
    deferredResolvers.at(-1)?.(null);
    await flushPromises();
    expect(wrapper.emitted(EV_SELECT_SUB)).toContainEqual([ID_SUB_ALONE]);
    expect(wrapper.find(SEL_LOCK_BANNER).exists()).toBe(false);

    // Filtros ONLINE, OFFLINE, MAINTENANCE
    const select = wrapper.find(SEL_FILTER);
    resetLayerRecords();
    await select.setValue(ST_ONLINE);
    await flushPromises();
    expect(markerCalls.some((m) => m.html.includes('R-ON'))).toBe(true);
    expect(markerCalls.some((m) => m.html.includes(LBL_R_OFF))).toBe(false);
    expect(markerCalls.some((m) => m.html.includes(LBL_R_MREACH))).toBe(false);
    expect(markerCalls.some((m) => m.html.includes(LBL_CLI_A1))).toBe(false);

    resetLayerRecords();
    await select.setValue(ST_OFFLINE);
    await flushPromises();
    expect(markerCalls.some((m) => m.html.includes(LBL_R_OFF))).toBe(true);
    expect(markerCalls.some((m) => m.html.includes(LBL_R_MAINT))).toBe(false);
    expect(markerCalls.some((m) => m.html.includes(LBL_CLI_A1))).toBe(true);
    expect(markerCalls.some((m) => m.html.includes(LBL_CLI_ALONE))).toBe(false);

    resetLayerRecords();
    await select.setValue(ST_MAINT);
    await flushPromises();
    expect(markerCalls.some((m) => m.html.includes(LBL_R_MAINT))).toBe(true);
    expect(markerCalls.some((m) => m.html.includes(LBL_R_MREACH))).toBe(true);
    expect(markerCalls.some((m) => m.html.includes('CLI-'))).toBe(false);
    await select.setValue('ALL');

    // Enlaces L2: PoE vs Solo Datos, NaN ignorados, clic polilínea y fallo HTTP
    resetLayerRecords();
    await wrapper.find(SEL_L2_BTN).trigger(EV_CLICK);
    await flushPromises();
    expect(getSpy).toHaveBeenCalledWith(URL_L2);
    const poePoly = polylineCalls.find((p) => p.opts?.color === COLOR_POE);
    const dataPoly = polylineCalls.find((p) => p.opts?.color === COLOR_DATA);
    expect(poePoly?.opts).toEqual({
      color: COLOR_POE,
      weight: 4,
      opacity: 0.9,
      dashArray: undefined,
    });
    expect(dataPoly?.opts).toEqual({
      color: COLOR_DATA,
      weight: 3,
      opacity: 0.9,
      dashArray: DASH_L2,
    });
    expect(polylineCalls.filter((p) => p.opts?.opacity === 0.9)).toHaveLength(2);

    dataPoly?.poly.fire(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_L2_CARD).exists()).toBe(true);

    const vm = wrapper.vm as unknown as MapVmExposed;
    getSpy.mockRejectedValueOnce(new Error('network fail'));
    await vm.loadL2TopologyEdges();
    expect(vm.l2Edges).toHaveLength(3);

    getSpy.mockResolvedValueOnce({ status: 200, headers: new Headers(), data: null } as never);
    await vm.loadL2TopologyEdges();
    expect(vm.l2Edges).toEqual([]);
    expect(layerGroups.at(0)?.clearLayers).toHaveBeenCalled();
    expect(layerGroups.at(2)?.addLayer).toHaveBeenCalled();
    expect(layerGroups.at(3)?.addLayer).toHaveBeenCalled();
    expect(layerGroups.at(4)?.addLayer).toHaveBeenCalled();
    expect(layerGroups.at(5)?.addLayer).toHaveBeenCalled();

    // Catch de L.polyline para NAP y abonado no interrumpe renderizado
    vi.spyOn(L, FN_POLYLINE).mockImplementation(() => {
      throw new Error('no svg');
    });
    resetLayerRecords();
    vm.renderAllLayers();
    expect(markerCalls.some((m) => m.html.includes(LBL_NAP_NEAR))).toBe(true);
    expect(markerCalls.some((m) => m.html.includes(LBL_VIP))).toBe(true);

    wrapper.unmount();
  });

  it('cubre focusAffectedZone, initMap, fitMapToActiveNodes y unmount', async () => {
    const authStore = useAuthStore();
    authStore.tenantFeatures = {
      isp_module_enabled: true,
      hq_latitude: 8.5,
      hq_longitude: -62.5,
    };

    const rDown = makeRouter({
      id: ID_R_DOWN,
      display_name: 'R-DOWN',
      is_reachable: false,
      latitude: 10.4,
      longitude: -66.8,
    });
    const wEmpty = mountMap({
      mode: MODE_INV,
      routers: [rDown],
      subscribers: [],
      centerCoordinates: [10.4806, -67.2],
      zoomLevel: 10,
    });
    await flushPromises();
    expect(L.map).toHaveBeenCalledWith(wEmpty.find(SEL_LEAFLET).element, {
      zoomControl: false,
      attributionControl: false,
    });
    expect(L.control.zoom).toHaveBeenCalledWith({ position: 'bottomright' });
    expect(zoomAddToSpy).toHaveBeenCalledWith(mockMap);
    expect(L.tileLayer).toHaveBeenCalledWith(TILE_URL, { maxZoom: 19 });
    expect(tileAddToSpy).toHaveBeenCalledWith(mockMap);
    expect(layerGroups).toHaveLength(6);
    expect(observeSpy).toHaveBeenCalledWith(wEmpty.find(SEL_LEAFLET).element);
    expect(mockMap.setView).toHaveBeenCalledWith([10.4, -66.8], 14);

    // focusAffectedZone sin afectados
    await wEmpty.find(SEL_RCA_FOCUS).trigger(EV_CLICK);
    expect(mockMap.flyTo).not.toHaveBeenCalled();

    // fitMapToActiveNodes(false) cuando hasInitialAutoCentered es true no re-centra
    const vmEmpty = wEmpty.vm as unknown as MapVmExposed;
    expect(vmEmpty.hasInitialAutoCentered).toBe(true);
    mockMap.setView.mockClear();
    vmEmpty.fitMapToActiveNodes(false);
    expect(mockMap.setView).not.toHaveBeenCalled();

    // ResizeObserver antes y después de unmount
    resizeCallbacks.at(-1)?.();
    expect(mockMap.invalidateSize).toHaveBeenCalledTimes(1);
    wEmpty.unmount();
    expect(disconnectSpy).toHaveBeenCalledTimes(1);
    expect(mockMap.remove).toHaveBeenCalledTimes(1);
    mockMap.invalidateSize.mockClear();
    resizeCallbacks.at(-1)?.();
    expect(mockMap.invalidateSize).not.toHaveBeenCalled();

    // focusAffectedZone promedio exacto, fitBounds y collectAllValidCoordinates
    const subAff1 = makeSub({ id: 'sa-1', router_id: ID_R_DOWN, latitude: 10.4, longitude: -66.8 });
    const subAff2 = makeSub({ id: 'sa-2', router_id: ID_R_DOWN, latitude: 10.5, longitude: -66.9 });
    const subAffBad = makeSub({
      id: 'sa-bad',
      router_id: ID_R_DOWN,
      latitude: Number.NaN,
      longitude: 0,
    });
    const subOrphanBad = makeSub({
      id: 'sa-orphan',
      router_id: 'r-orphan',
      latitude: Number.NaN,
      longitude: 0,
    });
    const subOther = makeSub({
      id: 'sa-ok',
      router_id: ID_R_OTHER,
      latitude: 20.0,
      longitude: -70.0,
    });
    const wMulti = mountMap({
      mode: MODE_SUBS,
      routers: [rDown, makeRouter({ id: ID_R_OTHER, latitude: 0, longitude: -66.1 })],
      opticalBoxes: [makeBox({ id: 'b-1', latitude: 10.2, longitude: 0 })],
      subscribers: [subAff1, subAff2, subAffBad, subOrphanBad, subOther],
      centerCoordinates: [10.6, -66.9036],
    });
    await flushPromises();

    await wMulti.find(SEL_RCA_FOCUS).trigger(EV_CLICK);
    expect(mockMap.flyTo).toHaveBeenCalledWith([10.45, -66.85], 15, { animate: true });

    expect(L.latLngBounds).toHaveBeenCalled();
    expect(mockMap.fitBounds).toHaveBeenCalledWith(expect.anything(), {
      padding: [48, 48],
      maxZoom: 15,
    });

    mockMap.fitBounds.mockClear();
    await wMulti.find(SEL_FIT_BTN).trigger(EV_CLICK);
    expect(mockMap.fitBounds).toHaveBeenCalledTimes(1);

    const vmMulti = wMulti.vm as unknown as MapVmExposed;
    expect(vmMulti.collectAllValidCoordinates()).toHaveLength(5);
    await wMulti.find(SEL_ROU_BTN).trigger(EV_CLICK);
    expect(vmMulti.collectAllValidCoordinates()).toHaveLength(7);
    await wMulti.find(SEL_BOX_BTN).trigger(EV_CLICK);
    expect(vmMulti.collectAllValidCoordinates()).toHaveLength(6);
    await wMulti.find(SEL_SUB_BTN).trigger(EV_CLICK);
    expect(vmMulti.collectAllValidCoordinates()).toHaveLength(2);

    wMulti.unmount();
  });

  it('cubre guards headless, allowWebfig, isIspMode y canShowL2Topology', () => {
    vi.stubEnv(ENV_MOCK_MAP, 'true');
    const wHeadless = mountMap({ mode: MODE_INV, routers: [makeRouter({})] });
    expect(L.map).not.toHaveBeenCalled();
    const vmHeadless = wHeadless.vm as unknown as MapVmExposed;
    vmHeadless.clearSpiderLayer();
    vmHeadless.spiderfyGroup({ lat: 10.48, lng: -66.9, routers: [makeRouter({})] });
    vmHeadless.fitMapToActiveNodes(true);
    wHeadless.unmount();
    expect(disconnectSpy).not.toHaveBeenCalled();

    vi.stubEnv(ENV_MOCK_MAP, '');
    const getSpy = vi.spyOn(http, 'get');
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'u-svc',
      username: 'svc',
      email: 'svc@rosgrid.local',
      role: 'SERVICE_ACCOUNT',
      tenant_id: TENANT_ID,
      tenant_slug: 'corp',
      totp_enabled: false,
      tenant_feature_flags: { l2_topology_enabled: true, isp_module_enabled: true },
    });
    const wSvc = mountMap({ mode: MODE_INV, allowWebfig: false, opticalBoxes: [] });
    expect(L.map).toHaveBeenCalledTimes(1);
    expect(getSpy).not.toHaveBeenCalled();
    expect(wSvc.find(SEL_L2_BTN).exists()).toBe(false);
    expect(wSvc.find(SEL_BOX_BTN).exists()).toBe(true);
    expect(wSvc.find(SEL_BOX_BTN).classes()).not.toContain(SEL_ACTIVE_CLS);
    expect(wSvc.find(SEL_SUB_BTN).classes()).not.toContain(SEL_ACTIVE_CLS);
    wSvc.unmount();

    authStore.clearAuth();
    authStore.tenantFeatures = {};
    const wNoIsp = mountMap({ mode: MODE_INV, opticalBoxes: [] });
    expect(wNoIsp.find(SEL_BOX_BTN).exists()).toBe(false);
    wNoIsp.unmount();

    authStore.setAuth({
      id: 'u-noc',
      username: 'noc',
      email: 'noc@rosgrid.local',
      role: 'NOC_MONITOR',
      tenant_id: TENANT_ID,
      tenant_slug: 'corp',
      totp_enabled: false,
      features: { isp_module_enabled: true, l2_topology_enabled: true },
    });
    authStore.tenantFeatures = {};
    const wUserIsp = mountMap({ mode: MODE_INV, opticalBoxes: [] });
    expect(wUserIsp.find(SEL_BOX_BTN).exists()).toBe(true);
    expect(wUserIsp.find(SEL_L2_BTN).exists()).toBe(true);
    wUserIsp.unmount();

    authStore.tenantFeatures = { isp_module_enabled: false };
    const wWall = mountMap({ mode: MODE_WALL, opticalBoxes: [] });
    expect(wWall.find(SEL_BOX_BTN).exists()).toBe(true);
    wWall.unmount();
  });

  it('cubre watchers deep (props, lastDeviceStatusEvent, center y selectedId)', async () => {
    const authStore = useAuthStore();
    authStore.tenantFeatures = { isp_module_enabled: true, hq_latitude: 8.1, hq_longitude: -62.1 };
    const nocStore = useNocEventsStore();

    const rArr = reactive([makeRouter({ id: 'rw-1', display_name: 'RW-1', is_reachable: true })]);
    const bArr = reactive([
      makeBox({
        id: 'bw-1',
        box_code: LBL_NAP_W1,
        capacity_ports: 10,
        occupied_ports_count: 2,
        latitude: 10.55,
        longitude: -66.95,
      }),
    ]);
    const sArr = reactive([
      makeSub({
        id: 'sw-1',
        endpoint_identifier: LBL_SUB_W1,
        last_reachability_status: ST_ONLINE,
        latitude: 10.56,
        longitude: -66.96,
      }),
    ]);

    const wrapper = mountMap({
      mode: MODE_SUBS,
      routers: rArr,
      opticalBoxes: bArr,
      subscribers: sArr,
    });
    await wrapper.find(SEL_ROU_BTN).trigger(EV_CLICK);
    await flushPromises();

    // Mutación in-place de router, box y subscriber
    resetLayerRecords();
    rArr[0].is_reachable = false;
    await flushPromises();
    expect(markerCalls.find((m) => m.html.includes('RW-1'))?.html).toContain(COLOR_RED);

    resetLayerRecords();
    bArr[0].occupied_ports_count = 10;
    await flushPromises();
    expect(markerCalls.find((m) => m.html.includes(LBL_NAP_W1))?.html).toContain(COLOR_RED);

    resetLayerRecords();
    sArr[0].last_reachability_status = ST_OFFLINE;
    await flushPromises();
    expect(markerCalls.find((m) => m.html.includes(LBL_SUB_W1))?.html).toContain(COLOR_RED);

    // Watcher lastDeviceStatusEvent deep + null + reset por cambio de referencia
    resetLayerRecords();
    nocStore.lastDeviceStatusEvent = { deviceId: 'sw-1', status: ST_ONLINE };
    await flushPromises();
    expect(markerCalls.find((m) => m.html.includes(LBL_SUB_W1))?.html).toContain(COLOR_GREEN);

    resetLayerRecords();
    nocStore.lastDeviceStatusEvent.status = ST_OFFLINE;
    await flushPromises();
    expect(markerCalls.find((m) => m.html.includes(LBL_SUB_W1))?.html).toContain(COLOR_RED);

    nocStore.lastDeviceStatusEvent = null;
    await flushPromises();

    await wrapper.setProps({
      subscribers: [
        makeSub({
          id: 'sw-1',
          endpoint_identifier: LBL_SUB_W1,
          last_reachability_status: ST_ONLINE,
          latitude: 10.56,
          longitude: -66.96,
        }),
      ],
    });
    await flushPromises();
    resetLayerRecords();
    (wrapper.vm as unknown as MapVmExposed).renderAllLayers();
    expect(markerCalls.find((m) => m.html.includes(LBL_SUB_W1))?.html).toContain(COLOR_GREEN);

    // Con nodos válidos, cambiar tenantHqCoordinates no debe llamar setView
    mockMap.setView.mockClear();
    authStore.tenantFeatures = { isp_module_enabled: true, hq_latitude: 9.9, hq_longitude: -63.9 };
    await flushPromises();
    expect(mockMap.setView).not.toHaveBeenCalled();

    // Watcher selectedId: desconocido no sobrescribe router activo
    await wrapper.setProps({ selectedId: 'rw-1' });
    expect(wrapper.find(SEL_ROUTER_CARD).text()).toContain('RW-1');
    await wrapper.setProps({ selectedId: 'unknown-id' });
    expect(wrapper.find(SEL_ROUTER_CARD).text()).toContain('RW-1');
    wrapper.unmount();

    // Con coordenadas vacías, watcher deep de centerCoordinates sí llama setView
    const center = reactive<[number, number]>([10.4806, -66.9036]);
    const wCenter = mountMap({
      mode: MODE_INV,
      routers: [],
      opticalBoxes: [],
      subscribers: [],
      centerCoordinates: center,
    });
    mockMap.setView.mockClear();
    center[0] = 9.25;
    await flushPromises();
    expect(mockMap.setView).toHaveBeenCalledWith([9.25, -66.9036], 13);

    mockMap.setView.mockClear();
    center[0] = 10.4806;
    center[1] = -67.25;
    await flushPromises();
    expect(mockMap.setView).toHaveBeenCalledWith([10.4806, -67.25], 13);
    wCenter.unmount();
  });
});
