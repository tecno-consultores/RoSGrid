/* eslint-disable sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { setActivePinia, createPinia } from 'pinia';
import { useFieldOpsStore } from './useFieldOpsStore';
import { http } from '@/api/httpClient';
import type {
  FiberCutIncident,
  FieldOrder,
  FieldVerifyResult,
  OperationalStatusResponse,
  OpticalBoxItem,
} from '@/types';

vi.mock('@/api/httpClient', () => ({
  http: {
    get: vi.fn(),
    post: vi.fn(),
  },
}));

describe('useFieldOpsStore — Operaciones de Campo y Detección de Cortes', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.resetAllMocks();
  });

  const sampleOrders: FieldOrder[] = [
    {
      id: 'ord-01',
      tenant_id: 't-1',
      customer_service_id: 'svc-01',
      status: 'ASSIGNED',
      notes: 'Instalación de ONU ZTE en Torre Residencial',
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    },
    {
      id: 'ord-02',
      tenant_id: 't-1',
      customer_service_id: 'svc-02',
      status: 'CERTIFIED',
      onu_scanned_serial: 'ZTEGC1234567',
      onu_scanned_mac: '48:8F:5A:11:22:33',
      tech_latitude: 10.480594,
      tech_longitude: -66.903603,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    },
  ];

  const sampleVerification: FieldVerifyResult = {
    customer_service_id: 'svc-01',
    session_active: true,
    connection_type: 'PPPOE',
    uptime_seconds: 120,
    assigned_ipv4: '100.64.10.155',
    assigned_ipv6_prefix: '2803:cafe:b001:5600::/56',
    detected_mac: '48:8F:5A:11:22:33',
    detected_mode: 'ROUTER',
    ping_success: true,
    ping_avg_ms: 1.4,
    ping_loss_pct: 0,
    traffic_rx_kbps: 250.0,
    traffic_tx_kbps: 45.0,
    status_summary: 'Sesión activa y latencia óptima',
  };

  const sampleIncidents: FiberCutIncident[] = [
    {
      id: 'inc-01',
      tenant_id: 't-1',
      router_id: 'r-01',
      pon_port: 'gpon-olt1/1/1',
      optical_box: 'NAP-04',
      affected_onus_count: 5,
      status: 'DETECTED',
      incident_summary: 'POSIBLE CORTE DE FIBRA ÓPTICA: 5 ONUs caídas en Puerto gpon-olt1/1/1',
      detected_at: new Date().toISOString(),
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    },
  ];

  it('inicia con listas vacías y sin verificación activa', () => {
    const store = useFieldOpsStore();
    expect(store.orders).toEqual([]);
    expect(store.incidents).toEqual([]);
    expect(store.activeVerification).toBeNull();
    expect(store.isVerifying).toBe(false);
  });

  it('fetchOrders actualiza la lista de órdenes', async () => {
    vi.mocked(http.get).mockResolvedValueOnce({
      status: 200,
      headers: new Headers(),
      data: sampleOrders,
    });

    const store = useFieldOpsStore();
    await store.fetchOrders(true);
    expect(store.orders).toHaveLength(2);
    expect(store.orders[0].id).toBe('ord-01');
  });

  it('verifySubscriberLive ejecuta diagnóstico y guarda resultado', async () => {
    vi.mocked(http.post).mockResolvedValueOnce({
      status: 200,
      headers: new Headers(),
      data: sampleVerification,
    });

    const store = useFieldOpsStore();
    const res = await store.verifySubscriberLive('svc-01', '48:8F:5A:11:22:33');

    expect(res.session_active).toBe(true);
    expect(res.detected_mode).toBe('ROUTER');
    expect(store.activeVerification?.assigned_ipv4).toBe('100.64.10.155');
  });

  it('detectFiberCuts detecta caídas masivas agrupadas por PON / NAP', async () => {
    vi.mocked(http.post).mockResolvedValueOnce({
      status: 200,
      headers: new Headers(),
      data: sampleIncidents,
    });

    const store = useFieldOpsStore();
    const incs = await store.detectFiberCuts(3);

    expect(incs).toHaveLength(1);
    expect(incs[0].affected_onus_count).toBe(5);
    expect(store.incidents[0].pon_port).toBe('gpon-olt1/1/1');
  });

  it('evita mutaciones ante Maker-Checker 202 y mantiene isLoading ante fetches concurrentes', async () => {
    const store = useFieldOpsStore();
    vi.mocked(http.post).mockResolvedValue({
      status: 202,
      headers: new Headers(),
      isMakerCheckerIntercepted: true,
      data: { status: 'INTERCEPTED_FOR_APPROVAL' },
    });

    await store.createOpticalBox({
      router_id: 'r-1',
      box_code: 'NAP-MC',
      latitude: 10.2,
      longitude: -68.0,
    });
    await store.registerSubscriberDevice({
      router_id: 'r-1',
      endpoint_identifier: 'CLI-MC',
      service_type: 'DHCP',
    });
    await store.createOrder({ customer_service_id: 'svc-mc' });
    await store.certifyInstallation({ onu_scanned_serial: 'SN-MC' });

    expect(store.opticalBoxes).toEqual([]);
    expect(store.recentInstallations).toEqual([]);
    expect(store.orders).toEqual([]);

    let resolveOrders!: (val: { status: number; headers: Headers; data: FieldOrder[] }) => void;
    let resolveBoxes!: (val: { status: number; headers: Headers; data: OpticalBoxItem[] }) => void;
    vi.mocked(http.get)
      .mockReturnValueOnce(
        new Promise((res) => {
          resolveOrders = res as typeof resolveOrders;
        }),
      )
      .mockReturnValueOnce(
        new Promise((res) => {
          resolveBoxes = res as typeof resolveBoxes;
        }),
      );

    const p1 = store.fetchOrders();
    const p2 = store.fetchOpticalBoxes();
    expect(store.isLoading).toBe(true);

    resolveOrders({ status: 200, headers: new Headers(), data: sampleOrders });
    await p1;
    expect(store.isLoading).toBe(true);

    resolveBoxes({ status: 200, headers: new Headers(), data: [] });
    await p2;
    expect(store.isLoading).toBe(false);

    store.resetState();
    expect(store.orders).toEqual([]);
    expect(store.opticalBoxes).toEqual([]);
    expect(store.activeVerification).toBeNull();
  });

  it('createOrder inserta orden nueva y certifyInstallation actualiza existente o agrega nueva', async () => {
    const store = useFieldOpsStore();
    const createdOrder: FieldOrder = {
      ...sampleOrders[0],
      id: 'ord-created-01',
      status: 'ASSIGNED',
    };
    const updatedOrder: FieldOrder = {
      ...createdOrder,
      status: 'CERTIFIED',
      onu_scanned_serial: 'HWTC99887766',
    };
    const insertedCertifiedOrder: FieldOrder = {
      ...sampleOrders[1],
      id: 'ord-inserted-02',
      customer_service_id: 'svc-99',
    };

    vi.mocked(http.post)
      .mockResolvedValueOnce({ status: 201, headers: new Headers(), data: createdOrder })
      .mockResolvedValueOnce({ status: 200, headers: new Headers(), data: updatedOrder })
      .mockResolvedValueOnce({ status: 200, headers: new Headers(), data: insertedCertifiedOrder });

    const resCreate = await store.createOrder({
      customer_service_id: 'svc-01',
      notes: 'Orden inicial',
    });
    expect(resCreate.id).toBe('ord-created-01');
    expect(store.orders).toHaveLength(1);

    const resUpdate = await store.certifyInstallation({
      order_id: 'ord-created-01',
      onu_scanned_serial: 'HWTC99887766',
    });
    expect(resUpdate.status).toBe('CERTIFIED');
    expect(store.orders).toHaveLength(1);
    expect(store.orders[0].status).toBe('CERTIFIED');

    const resInsert = await store.certifyInstallation({
      order_id: 'ord-inserted-02',
      customer_service_id: 'svc-99',
      onu_scanned_serial: 'ZTEG11223344',
    });
    expect(resInsert.id).toBe('ord-inserted-02');
    expect(store.orders).toHaveLength(2);
    expect(store.orders[0].id).toBe('ord-inserted-02');
  });

  it('fetchOperationalStatus y detectFiberCuts manejan éxito, 202 Maker-Checker y error de red', async () => {
    const store = useFieldOpsStore();
    const statusPayload: OperationalStatusResponse = {
      device_id: 'dev-100',
      is_locked: true,
      is_locked_by_other: false,
      technician_name: 'tecnico_campo',
      action: 'INSTALL',
      message: 'En sitio',
      root_cause: null,
    };

    vi.mocked(http.get)
      .mockResolvedValueOnce({ status: 200, headers: new Headers(), data: statusPayload })
      .mockRejectedValueOnce(new Error('device timeout'));

    const statusOk = await store.fetchOperationalStatus('dev-100');
    expect(statusOk?.is_locked).toBe(true);
    expect(await store.fetchOperationalStatus('dev-100')).toBeNull();

    vi.mocked(http.post)
      .mockResolvedValueOnce({ status: 200, headers: new Headers(), data: sampleIncidents })
      .mockResolvedValueOnce({
        status: 202,
        headers: new Headers(),
        isMakerCheckerIntercepted: true,
        data: { status: 'INTERCEPTED_FOR_APPROVAL' },
      })
      .mockRejectedValueOnce(new Error('Falla enlace OLT'));

    await store.detectFiberCuts(3);
    expect(store.incidents).toHaveLength(1);

    const mcIncidents = await store.detectFiberCuts(4);
    expect(mcIncidents).toHaveLength(1);

    const errIncidents = await store.detectFiberCuts(5);
    expect(errIncidents).toEqual([]);
    expect(store.error).toBe('Falla enlace OLT');
  });

  it('registerSubscriberDevice agrega dispositivo recién registrado y pingSubscriberLive actualiza isVerifying', async () => {
    const store = useFieldOpsStore();
    const createdDevice = {
      id: 'dev-new-01',
      tenant_id: 't-1',
      router_id: 'r-01',
      endpoint_identifier: 'PPPOE-CLI-01',
      service_type: 'PPPOE',
      operational_status: 'ONLINE' as const,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    };
    const pingRes = {
      device_id: 'dev-new-01',
      last_reachability_status: 'REACHABLE',
      ping_latency_ms: 2.3,
      packet_loss_pct: 0,
      message: 'Ping ICMP OK',
    };

    vi.mocked(http.post)
      .mockResolvedValueOnce({ status: 201, headers: new Headers(), data: createdDevice })
      .mockResolvedValueOnce({ status: 200, headers: new Headers(), data: pingRes });

    const dev = await store.registerSubscriberDevice({
      router_id: 'r-01',
      endpoint_identifier: 'PPPOE-CLI-01',
      service_type: 'PPPOE',
    });
    expect(dev.id).toBe('dev-new-01');
    expect(store.recentInstallations[0].id).toBe('dev-new-01');

    const ping = await store.pingSubscriberLive('dev-new-01', true, true);
    expect(ping.last_reachability_status).toBe('REACHABLE');
    expect(ping.ping_latency_ms).toBe(2.3);
    expect(store.isVerifying).toBe(false);
  });
});
