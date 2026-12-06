// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { defineComponent } from 'vue';
import { mount } from '@vue/test-utils';
import { setActivePinia, createPinia } from 'pinia';
import { registerTenantResetHandler, runTenantResetHandlers } from './sessionResetRegistry';
import { useFieldOpsStore } from './useFieldOpsStore';
import { useVersionCheckStore } from './useVersionCheckStore';
import { useIpamStore } from './useIpamStore';
import { useAuthStore } from './useAuthStore';
import {
  useIdleSessionGuard,
  getIdleTimeoutSecondsForRole,
  isUserIdle,
  isWarningVisible,
  resetIdleGuardState,
  type UseIdleSessionGuardOptions,
} from '@/composables/useIdleSessionGuard';
import { http, type ApiResponse } from '@/api/httpClient';
import type {
  CustomerService,
  FiberCutIncident,
  FieldOrder,
  IPAMAddress,
  IPAMPrefix,
  IPAMVrf,
  OpticalBoxDetailItem,
  OpticalBoxItem,
  SubscriberDeviceItem,
  SubscriberLiveCandidatesResponse,
  UserInfo,
} from '@/types';

const TENANT_ID = 't-boost';
const ROUTER_ID = 'r-boost';
const DEVICE_ID = 'dev-boost';
const BOX_ID = 'box-boost';
const PREFIX_ID = 'pfx-boost';
const SVC_ID = 'svc-boost';
const VRF_ID = 'vrf-new';
const NAP_CODE = 'NAP-BOOST-01';
const CIDR_BOOST = '10.220.0.0/24';
const ST_ONLINE = 'ONLINE';
const ST_OFFLINE = 'OFFLINE';
const ST_ACTIVE = 'ACTIVE';
const ST_CERTIFIED = 'CERTIFIED';
const VER_NEXT = '1.4.1';
const FAM_V4 = 'IPv4';
const ISO_TS = '2026-11-29T12:00:00Z';
const OFFICIAL_REL_URL = 'https://github.com/tecno-consultores/RoSGrid/releases';
const BC_CHANNEL_NAME = 'rosgrid-activity';
const GLOBAL_BC = 'BroadcastChannel';
const ROLE_L2 = 'SUPPORT_L2';
const ROLE_TA = 'TENANT_ADMIN';

function apiRes(
  data: unknown,
  status = 200,
  isMakerCheckerIntercepted = false,
): ApiResponse<never> {
  return { data: data as never, status, headers: new Headers(), isMakerCheckerIntercepted };
}

function makeOrder(id: string, svcId: string, status: FieldOrder['status']): FieldOrder {
  return {
    id,
    tenant_id: TENANT_ID,
    customer_service_id: svcId,
    status,
    created_at: ISO_TS,
    updated_at: ISO_TS,
  };
}

function makeBox(id: string, code: string): OpticalBoxItem {
  return {
    id,
    tenant_id: TENANT_ID,
    router_id: ROUTER_ID,
    box_code: code,
    capacity_ports: 8,
    splitter_ratio: '1:8',
    installation_type: 'POLE',
    latitude: 10.5,
    longitude: -66.9,
    status: ST_ACTIVE,
    occupied_ports_count: 1,
    available_ports_count: 7,
    created_at: ISO_TS,
    updated_at: ISO_TS,
  };
}

function makeSubscriber(id: string): SubscriberDeviceItem {
  return {
    id,
    tenant_id: TENANT_ID,
    router_id: ROUTER_ID,
    service_type: 'PPPOE',
    auth_backend: 'LOCAL_SECRET',
    onu_mode: 'ROUTER',
    status: ST_ACTIVE,
    created_at: ISO_TS,
    updated_at: ISO_TS,
  };
}

function makeCustomerService(id: string, reachability: string): CustomerService {
  return {
    id,
    tenant_id: TENANT_ID,
    router_id: ROUTER_ID,
    customer_name: `Cliente ${id}`,
    service_type: 'DHCP',
    auth_backend: 'LOCAL_SECRET',
    onu_mode: 'ROUTER',
    last_reachability_status: reachability,
    last_seen_at: ISO_TS,
    status: ST_ACTIVE,
    created_at: ISO_TS,
    updated_at: ISO_TS,
  };
}

function makeUser(role: UserInfo['role']): UserInfo {
  return {
    id: 'usr-boost',
    username: 'boost_op',
    email: 'boost@rosgrid.local',
    tenant_id: TENANT_ID,
    tenant_slug: 'corp',
    role,
    totp_enabled: false,
  };
}

describe('Final Branches Boost — Stores & Composables', () => {
  const originalBroadcastChannel = globalThis.BroadcastChannel;

  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    resetIdleGuardState();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    globalThis.BroadcastChannel = originalBroadcastChannel;
    resetIdleGuardState();
  });

  it('sessionResetRegistry — aísla fallos de handlers y permite desregistrar callbacks', () => {
    const healthySpy = vi.fn();
    const removableSpy = vi.fn();

    const unsubFaulty = registerTenantResetHandler(() => {
      throw new Error('handler failure');
    });
    const unsubHealthy = registerTenantResetHandler(healthySpy);
    const unsubRemovable = registerTenantResetHandler(removableSpy);

    runTenantResetHandlers();
    expect(healthySpy).toHaveBeenCalledTimes(1);
    expect(removableSpy).toHaveBeenCalledTimes(1);

    unsubRemovable();
    runTenantResetHandlers();
    expect(healthySpy).toHaveBeenCalledTimes(2);
    expect(removableSpy).toHaveBeenCalledTimes(1);

    unsubFaulty();
    unsubHealthy();
  });

  it('useFieldOpsStore — cubre createOpticalBox, detalle NAP e instalaciones', async () => {
    const store = useFieldOpsStore();
    const createdBox = makeBox(BOX_ID, NAP_CODE);
    const detailBox: OpticalBoxDetailItem = { ...createdBox, ports: [], subscribers: [] };
    const twelveDevices = Array.from({ length: 12 }, (_, idx) => makeSubscriber(`sub-${idx}`));
    const incidentList: FiberCutIncident[] = [
      {
        id: 'inc-b1',
        tenant_id: TENANT_ID,
        router_id: ROUTER_ID,
        pon_port: 'pon-1/1',
        affected_onus_count: 4,
        status: 'DETECTED',
        incident_summary: 'Corte detectado',
        detected_at: ISO_TS,
        created_at: ISO_TS,
        updated_at: ISO_TS,
      },
    ];

    const getSpy = vi
      .spyOn(http, 'get')
      .mockResolvedValueOnce(apiRes({ invalid: true }))
      .mockRejectedValueOnce({})
      .mockResolvedValueOnce(apiRes([createdBox]))
      .mockResolvedValueOnce(apiRes({ nonArray: true }))
      .mockRejectedValueOnce({})
      .mockResolvedValueOnce(apiRes(detailBox))
      .mockResolvedValueOnce(apiRes(twelveDevices))
      .mockResolvedValueOnce(apiRes({ notArray: true }))
      .mockRejectedValueOnce(new Error('devices offline'));

    await store.fetchOrders();
    expect(store.orders).toEqual([]);
    await store.fetchOrders();
    expect(store.error).toBe('Error al cargar órdenes de campo');

    const boxesWithRouter = await store.fetchOpticalBoxes(ROUTER_ID);
    expect(boxesWithRouter).toHaveLength(1);
    expect(getSpy).toHaveBeenCalledWith(`/api/v1/optical-boxes?router_id=${ROUTER_ID}`);

    expect(await store.fetchOpticalBoxes()).toEqual([]);
    expect(await store.fetchOpticalBoxes()).toEqual([]);
    expect(store.error).toBe('Error al listar cajas NAP');

    const postSpy = vi
      .spyOn(http, 'post')
      .mockResolvedValueOnce(apiRes(createdBox, 201, false))
      .mockResolvedValueOnce(
        apiRes({ device_id: DEVICE_ID, last_reachability_status: ST_ONLINE, message: 'OK' }),
      )
      .mockResolvedValueOnce(apiRes(makeOrder('ord-b1', SVC_ID, ST_CERTIFIED)))
      .mockResolvedValueOnce(apiRes({ badPayload: true }))
      .mockRejectedValueOnce({});

    const insertedBox = await store.createOpticalBox({
      router_id: ROUTER_ID,
      box_code: NAP_CODE,
      latitude: 10.5,
      longitude: -66.9,
    });
    expect(insertedBox.id).toBe(BOX_ID);
    expect(store.opticalBoxes[0].id).toBe(BOX_ID);

    const loadedDetail = await store.fetchOpticalBoxDetail(BOX_ID);
    expect(loadedDetail.id).toBe(BOX_ID);
    expect(store.selectedOpticalBox?.box_code).toBe(NAP_CODE);

    const recentTen = await store.fetchRecentInstallations();
    expect(recentTen).toHaveLength(10);
    expect(await store.fetchRecentInstallations()).toEqual([]);
    expect(await store.fetchRecentInstallations()).toEqual([]);

    const pingDefault = await store.pingSubscriberLive(DEVICE_ID);
    expect(pingDefault.last_reachability_status).toBe(ST_ONLINE);
    expect(postSpy).toHaveBeenCalledWith(
      `/api/v1/subscriber-devices/${DEVICE_ID}/ping?force=false&extended=false`,
    );

    store.orders = [makeOrder('ord-existing', SVC_ID, 'ASSIGNED')];
    const certifiedByService = await store.certifyInstallation({
      customer_service_id: SVC_ID,
      onu_scanned_serial: 'SN-SVC-01',
    });
    expect(certifiedByService.status).toBe(ST_CERTIFIED);
    expect(store.orders[0].status).toBe(ST_CERTIFIED);

    store.incidents = incidentList;
    expect(await store.detectFiberCuts()).toEqual([]);
    expect(await store.detectFiberCuts()).toEqual([]);
    expect(store.error).toBe('Error en motor de detección de cortes');
  });

  it('useVersionCheckStore — cubre URL inválida en catch, fallos y payload parcial', async () => {
    const store = useVersionCheckStore();
    const auth = useAuthStore();
    auth.user = null;
    store.updateAvailable = true;

    expect(store.canSeeUpdateNotice).toBe(false);
    expect(store.canTriggerManualCheck).toBe(false);

    store.applyStatus({
      enabled: true,
      current_version: '',
      latest_version: null,
      update_available: true,
      release_url: 'http://[invalid-url',
      release_name: null,
      published_at: null,
      last_checked_at: null,
      last_status: undefined as unknown as string,
    });
    expect(store.currentVersion).toBe('1.4.1');
    expect(store.releaseUrl).toBe(OFFICIAL_REL_URL);
    expect(store.lastStatus).toBe('ok');

    store.applyStatus({
      enabled: true,
      current_version: VER_NEXT,
      latest_version: '1.5.0',
      update_available: false,
      release_url: 'http://github.com/tecno-consultores/RoSGrid/releases',
      release_name: 'R',
      published_at: null,
      last_checked_at: null,
      last_status: 'ok',
    });
    expect(store.releaseUrl).toBe(OFFICIAL_REL_URL);

    store.applyStatus({
      enabled: true,
      current_version: VER_NEXT,
      latest_version: null,
      update_available: false,
      release_url: null as unknown as string,
      release_name: null,
      published_at: null,
      last_checked_at: null,
      last_status: 'ok',
    });
    expect(store.releaseUrl).toBe(OFFICIAL_REL_URL);

    vi.spyOn(http, 'get')
      .mockResolvedValueOnce(apiRes(undefined))
      .mockRejectedValueOnce(new Error('network fail'));
    await store.fetchVersionStatus();
    await store.fetchVersionStatus();
    expect(store.currentVersion).toBe(VER_NEXT);

    vi.spyOn(http, 'post')
      .mockResolvedValueOnce(apiRes(undefined))
      .mockRejectedValueOnce(new Error('refresh fail'));
    await store.refreshVersionCheck();
    await store.refreshVersionCheck();
    expect(store.isRefreshing).toBe(false);
  });

  it('useIpamStore — cubre acciones, errores y ramas de filtrado/pairing restantes', async () => {
    const store = useIpamStore();
    const vrfNew: IPAMVrf = {
      id: VRF_ID,
      tenant_id: TENANT_ID,
      name: 'vrf-bng',
      created_at: ISO_TS,
      updated_at: ISO_TS,
    };
    const pfxNoDesc: IPAMPrefix = {
      id: PREFIX_ID,
      tenant_id: TENANT_ID,
      vrf_id: VRF_ID,
      prefix: CIDR_BOOST,
      ip_family: FAM_V4,
      role: 'INFRA_P2P',
      status: ST_ACTIVE,
      is_pool: false,
      utilization_pct: 5,
      created_at: ISO_TS,
      updated_at: ISO_TS,
    };
    const addrItem: IPAMAddress = {
      id: 'addr-1',
      tenant_id: TENANT_ID,
      prefix_id: PREFIX_ID,
      address: '10.220.0.10',
      ip_family: FAM_V4,
      status: 'ALLOCATED',
      created_at: ISO_TS,
      updated_at: ISO_TS,
    };
    const candidatesRes: SubscriberLiveCandidatesResponse = {
      device_id: DEVICE_ID,
      router_id: ROUTER_ID,
      router_name: 'Core-1',
      dhcp_leases: [],
      pppoe_sessions: [],
      ipam_addresses: [addrItem],
    };

    const getSpy = vi
      .spyOn(http, 'get')
      .mockResolvedValueOnce(apiRes({ bad: true }))
      .mockRejectedValueOnce(new Error('vrf boom'))
      .mockRejectedValueOnce('raw vrf err')
      .mockResolvedValueOnce(apiRes({ bad: true }))
      .mockRejectedValueOnce(new Error('pfx boom'))
      .mockRejectedValueOnce('raw pfx err')
      .mockResolvedValueOnce(
        apiRes({ next_available: '10.220.0.11', is_subnet: false, message: 'OK' }),
      )
      .mockResolvedValueOnce(apiRes([addrItem]))
      .mockResolvedValueOnce(apiRes({ bad: true }))
      .mockRejectedValueOnce(new Error('addr boom'))
      .mockRejectedValueOnce('raw addr err')
      .mockResolvedValueOnce(apiRes([makeCustomerService(DEVICE_ID, ST_ONLINE)]))
      .mockResolvedValueOnce(apiRes({ bad: true }))
      .mockRejectedValueOnce(new Error('svc boom'))
      .mockRejectedValueOnce('raw svc err')
      .mockResolvedValueOnce(apiRes(candidatesRes))
      .mockResolvedValueOnce(apiRes(candidatesRes))
      .mockResolvedValueOnce(apiRes([pfxNoDesc]))
      .mockResolvedValueOnce(apiRes([addrItem]));

    await store.fetchVrfs();
    expect(store.vrfs).toEqual([]);
    await store.fetchVrfs();
    expect(store.error).toBe('vrf boom');
    await store.fetchVrfs();
    expect(store.error).toBe('Error al cargar VRFs');

    await store.fetchPrefixes();
    expect(store.prefixes).toEqual([]);
    await store.fetchPrefixes();
    expect(store.error).toBe('pfx boom');
    await store.fetchPrefixes();
    expect(store.error).toBe('Error al cargar prefijos IPAM');

    const postSpy = vi
      .spyOn(http, 'post')
      .mockResolvedValueOnce(apiRes(vrfNew, 201, false))
      .mockResolvedValueOnce(apiRes(pfxNoDesc, 201, false))
      .mockResolvedValueOnce(
        apiRes({ synced_prefixes: 1, synced_ips: 1, message: 'Synced' }, 200, false),
      );

    const createdVrf = await store.createVrf({ name: 'vrf-bng' });
    expect(createdVrf.id).toBe(VRF_ID);
    expect(store.vrfs).toHaveLength(1);
    const createdPfx = await store.createPrefix({
      vrf_id: VRF_ID,
      prefix: CIDR_BOOST,
      ip_family: FAM_V4,
    });
    expect(createdPfx.id).toBe(PREFIX_ID);

    store.selectedPrefixId = 'unknown-id';
    expect(store.selectedPrefix).toBeNull();
    store.searchQuery = 'no-match';
    expect(store.filteredPrefixes).toEqual([]);
    store.searchQuery = '10.220';
    expect(store.filteredPrefixes).toHaveLength(1);

    const nextAv = await store.getNextAvailable(PREFIX_ID);
    expect(nextAv.next_available).toBe('10.220.0.11');

    await store.fetchAddresses(PREFIX_ID);
    expect(getSpy).toHaveBeenCalledWith(`/api/v1/ipam/addresses?prefix_id=${PREFIX_ID}`);
    expect(store.addresses).toHaveLength(1);
    await store.fetchAddresses();
    expect(store.addresses).toEqual([]);
    await store.fetchAddresses();
    expect(store.error).toBe('addr boom');
    await store.fetchAddresses();
    expect(store.error).toBe('Error al cargar direcciones IP');

    await store.fetchCustomerServices();
    expect(store.customerServices).toHaveLength(1);
    await store.fetchCustomerServices();
    expect(store.customerServices).toEqual([]);
    await store.fetchCustomerServices();
    expect(store.error).toBe('svc boom');
    await store.fetchCustomerServices();
    expect(store.error).toBe('Error al cargar servicios de clientes');

    await store.fetchSubscriberLiveCandidates(DEVICE_ID, 'bng-1');
    expect(getSpy).toHaveBeenCalledWith(
      `/api/v1/subscriber-devices/${DEVICE_ID}/live-candidates?bng_router_id=bng-1`,
    );
    await store.fetchSubscriberLiveCandidates(DEVICE_ID);
    expect(getSpy).toHaveBeenCalledWith(`/api/v1/subscriber-devices/${DEVICE_ID}/live-candidates`);

    store.customerServices = [
      makeCustomerService(DEVICE_ID, ST_OFFLINE),
      makeCustomerService('other-dev', ST_OFFLINE),
    ];
    vi.spyOn(http, 'patch').mockResolvedValueOnce(
      apiRes(makeCustomerService(DEVICE_ID, ST_ONLINE), 200, false),
    );
    const paired = await store.pairSubscriberNetwork(DEVICE_ID, { service_type: 'DHCP' });
    expect(paired.last_reachability_status).toBe(ST_ONLINE);
    expect(store.customerServices[0].last_reachability_status).toBe(ST_ONLINE);
    expect(store.customerServices[1].last_reachability_status).toBe(ST_OFFLINE);

    window.dispatchEvent(
      new CustomEvent('rosgrid:device-status-changed', { detail: { deviceId: DEVICE_ID } }),
    );
    expect(store.customerServices[0].last_reachability_status).toBe(ST_ONLINE);

    const syncRes = await store.syncMikrotikIpam(ROUTER_ID);
    expect(syncRes.synced_prefixes).toBe(1);
    expect(postSpy).toHaveBeenCalledWith(`/api/v1/ipam/sync-mikrotik/${ROUTER_ID}`);
  });

  it('useIdleSessionGuard — cubre fallos de BroadcastChannel y concurrencia', async () => {
    vi.useFakeTimers();
    expect(getIdleTimeoutSecondsForRole(null)).toBe(900);

    const authStore = useAuthStore();
    authStore.setAuth(makeUser(ROLE_L2), 'csrf-b', 'sid-b');

    const ThrowingChannel = vi.fn().mockImplementation(() => {
      throw new Error('BroadcastChannel blocked');
    });
    vi.stubGlobal(GLOBAL_BC, ThrowingChannel);

    let guardApi!: ReturnType<typeof useIdleSessionGuard>;
    let useDefaultOptions = false;
    const GuardHarness = defineComponent({
      setup() {
        const opts: UseIdleSessionGuardOptions = { currentPath: () => '' };
        guardApi = useDefaultOptions ? useIdleSessionGuard() : useIdleSessionGuard(opts);
        return {};
      },
      template: '<div />',
    });

    const wThrowing = mount(GuardHarness);
    expect(ThrowingChannel).toHaveBeenCalledWith(BC_CHANNEL_NAME);
    guardApi.handleUserActivity();
    wThrowing.unmount();

    const closeThrowMock = vi.fn(() => {
      throw new Error('close failed');
    });
    const postThrowMock = vi.fn(() => {
      throw new Error('post failed');
    });
    const channels: Array<{
      onmessage: ((ev: MessageEvent) => void) | null;
      postMessage: () => void;
      close: () => void;
    }> = [];
    const FaultyChannel = vi.fn().mockImplementation(() => {
      const ch = {
        onmessage: null as ((ev: MessageEvent) => void) | null,
        postMessage: postThrowMock,
        close: closeThrowMock,
      };
      channels.push(ch);
      return ch;
    });
    vi.stubGlobal(GLOBAL_BC, FaultyChannel);

    let resolveMe!: (val: ApiResponse<never>) => void;
    const getSpy = vi.spyOn(http, 'get').mockReturnValueOnce(
      new Promise((res) => {
        resolveMe = res;
      }),
    );
    const wFaulty = mount(GuardHarness);

    // Mensajes inválidos o de tipo desconocido y ACTIVITY sin timestamp
    channels.at(-1)?.onmessage?.({ data: 'invalid-string' } as MessageEvent);
    channels.at(-1)?.onmessage?.({ data: { type: 'OTHER', timestamp: 0 } } as MessageEvent);
    channels.at(-1)?.onmessage?.({ data: { type: 'ACTIVITY', timestamp: 0 } } as MessageEvent);

    // Cambio de rol mientras está activo (watch reschedules) vs mientras está idle
    authStore.user = makeUser(ROLE_TA);
    authStore.currentRole = ROLE_TA;
    await vi.advanceTimersByTimeAsync(0);
    expect(guardApi.idleTimeoutSeconds.value).toBe(600);

    isUserIdle.value = true;
    authStore.user = makeUser(ROLE_L2);
    authStore.currentRole = ROLE_L2;
    await vi.advanceTimersByTimeAsync(0);
    isUserIdle.value = false;

    // continueSession concurrente no dispara doble petición
    const pFirst = guardApi.continueSession();
    const pSecond = guardApi.continueSession();
    expect(getSpy).toHaveBeenCalledTimes(1);
    resolveMe(apiRes({ ok: true }));
    await Promise.all([pFirst, pSecond]);
    expect(postThrowMock).toHaveBeenCalled();

    // Expiración completa en ventana de 60s y logout idempotente
    const logoutSpy = vi.spyOn(authStore, 'logout').mockResolvedValue();
    await vi.advanceTimersByTimeAsync(840_000);
    expect(isWarningVisible.value).toBe(true);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(logoutSpy).toHaveBeenCalledTimes(1);
    await guardApi.logoutNow();
    expect(logoutSpy).toHaveBeenCalledTimes(1);

    wFaulty.unmount();
    expect(closeThrowMock).toHaveBeenCalled();

    // Entorno sin BroadcastChannel global y llamada sin opciones (window.location.pathname)
    vi.stubGlobal(GLOBAL_BC, undefined);
    useDefaultOptions = true;
    const wNoBc = mount(GuardHarness);
    expect(guardApi.idleTimeoutSeconds.value).toBe(900);
    wNoBc.unmount();
  });
});
