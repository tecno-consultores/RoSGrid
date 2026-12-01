// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import SubscribersMapView from './SubscribersMapView.vue';
import { useAuthStore } from '@/stores/useAuthStore';
import { useFieldOpsStore } from '@/stores/useFieldOpsStore';
import { ApiError, http } from '@/api/httpClient';

vi.mock('@/components/network/UnifiedNetworkMap.vue', () => ({
  default: {
    name: 'UnifiedNetworkMap',
    template: '<div class="mock-unified-network-map"></div>',
    props: ['routers', 'opticalBoxes', 'subscribers', 'selectedId', 'mode'],
    emits: ['select-subscriber', 'select-box', 'select-router', 'diagnose-subscriber'],
  },
}));

const EV_CLICK = 'click';
const URL_ROUTERS = '/api/v1/inventory/routers';
const URL_SUBS = '/api/v1/subscriber-devices';
const URL_SYNC = '/api/v1/subscriber-devices/sync-dhcp';
const SEL_MAP_COMP = 'UnifiedNetworkMap';
const SEL_BANNER = '.tactical-feedback-banner';
const SEL_CLOSE_FB = '.btn-close-feedback';
const SEL_DRAWER = '.onu-detail-drawer';
const SEL_SEARCH = '.rg-search-input';
const ERR_NET = 'Fallo de red';
const CSV_MIME = 'text/csv';
const NOW_ISO = '2026-01-01T00:00:00Z';
const EV_SELECT_BOX = 'select-box';
const EV_CHANGE = 'change';
const SVC_FTTH = 'FTTH_PPPOE';
const AUTH_INT = 'INTERNAL';
const ST_ONLINE = 'ONLINE';
const ST_ACTIVE = 'ACTIVE';
const SEL_BTN_SYNC = '#btn-sync-dhcp-clients';
const ONU_A_ID = 'onu-a';
const PROP_FILES = 'files';

describe('SubscribersMapView.vue — Cobertura de Ramas', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    globalThis.URL.createObjectURL = vi.fn(() => 'blob:mock-csv');
    globalThis.URL.revokeObjectURL = vi.fn();
  });

  it('cubre ZeroMetrics, búsqueda, chips, KPIs, refresco y errores carga/sync', async () => {
    const authStore = useAuthStore();
    authStore.updateTenantFeatures({ isp_module_enabled: true });

    const getSpy = vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes(URL_ROUTERS)) {
        return {
          status: 200,
          headers: new Headers(),
          data: [
            { id: 'r-0', display_name: 'R-Zero', latitude: 0, longitude: 0, is_reachable: true },
          ],
        } as never;
      }
      return {
        status: 200,
        headers: new Headers(),
        data: [
          {
            id: 'sub-opt',
            tenant_id: 't-1',
            router_id: 'r-0',
            service_type: SVC_FTTH,
            auth_backend: AUTH_INT,
            onu_mode: 'ROUTER',
            onu_serial_number: 'SER-OPT',
            customer_code: 'C-01',
            endpoint_identifier: 'EP-01',
            assigned_ipv4: '10.1.0.1',
            pon_port: 'pon-1',
            optical_box: 'NAP-1',
            ping_latency_ms: 10,
            packet_loss_pct: 0,
            last_reachability_status: ST_ONLINE,
            status: ST_ACTIVE,
            created_at: NOW_ISO,
            updated_at: NOW_ISO,
          },
          {
            id: 'sub-deg',
            tenant_id: 't-1',
            router_id: 'r-0',
            service_type: SVC_FTTH,
            auth_backend: AUTH_INT,
            onu_mode: 'BRIDGE',
            device_serial: 'SER-DEG',
            endpoint_identifier: 'EP-02',
            assigned_ipv4: '10.1.0.2',
            ping_latency_ms: 55,
            packet_loss_pct: 2,
            last_reachability_status: ST_ONLINE,
            status: ST_ACTIVE,
            created_at: NOW_ISO,
            updated_at: NOW_ISO,
          },
          {
            id: 'sub-down',
            tenant_id: 't-1',
            router_id: 'r-0',
            service_type: SVC_FTTH,
            auth_backend: AUTH_INT,
            onu_mode: 'BRIDGE',
            endpoint_identifier: 'EP-03',
            last_reachability_status: 'OFFLINE',
            status: 'SUSPENDED',
            created_at: NOW_ISO,
            updated_at: NOW_ISO,
          },
        ],
      } as never;
    });

    const wrapper = mount(SubscribersMapView, { global: { stubs: { RouterLink: true } } });
    await flushPromises();

    // KPI counts: total=3, optimal=1, degraded=1, down=1
    const kpis = wrapper.findAll('.kpi-card');
    expect(kpis.at(0)?.text()).toContain('3');
    expect(kpis.at(1)?.text()).toContain('1');
    expect(kpis.at(2)?.text()).toContain('1');
    expect(kpis.at(3)?.text()).toContain('1');

    // KPI click y keydown enter/space
    await kpis.at(2)?.trigger('keydown.enter');
    await kpis.at(3)?.trigger(EV_CLICK);
    await kpis.at(0)?.trigger('keydown.space');

    // Filter chips
    const chips = wrapper.findAll('.chip-btn');
    await chips.at(1)?.trigger(EV_CLICK);
    await chips.at(2)?.trigger(EV_CLICK);
    await chips.at(3)?.trigger(EV_CLICK);
    await chips.at(0)?.trigger(EV_CLICK);

    // Search query & clear button
    await wrapper.find(SEL_SEARCH).setValue('SER-DEG');
    expect(wrapper.find('.btn-clear-search').exists()).toBe(true);
    await wrapper.find('.btn-clear-search').trigger(EV_CLICK);
    expect((wrapper.find(SEL_SEARCH).element as HTMLInputElement).value).toBe('');

    // Botón refrescar mapa manual + error de red silencioso
    getSpy.mockRejectedValueOnce(new Error('Routers err'));
    getSpy.mockRejectedValueOnce(new Error('Subs err'));
    await wrapper.find('#btn-subscribers-map-refresh').trigger(EV_CLICK);
    await flushPromises();

    // Sync DHCP: mensaje vacío (usa fallback i18n) y errores (Error y no-Error)
    const postSpy = vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      headers: new Headers(),
      data: { message: '', routers_polled: 1, leases_found: 0, created_count: 0, updated_count: 0 },
    } as never);
    await wrapper.find(SEL_BTN_SYNC).trigger(EV_CLICK);
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith(URL_SYNC);
    expect(wrapper.find(SEL_BANNER).exists()).toBe(true);
    await wrapper.find(SEL_CLOSE_FB).trigger(EV_CLICK);
    expect(wrapper.find(SEL_BANNER).exists()).toBe(false);

    postSpy.mockRejectedValueOnce(new Error(ERR_NET));
    await wrapper.find(SEL_BTN_SYNC).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER).text()).toContain(ERR_NET);

    postSpy.mockRejectedValueOnce('raw-fail');
    await wrapper.find(SEL_BTN_SYNC).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER).text()).toContain('Error al sincronizar');

    wrapper.unmount();
  });

  it('cubre drawers de ONU y Caja NAP, ping caché/error, coordenadas y select-router', async () => {
    const authStore = useAuthStore();
    authStore.updateTenantFeatures({ isp_module_enabled: true });
    const fieldStore = useFieldOpsStore();

    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes(URL_ROUTERS)) {
        return {
          status: 200,
          headers: new Headers(),
          data: [{ id: 'r-1', display_name: 'R-1', latitude: 10.5, longitude: -66.9 }],
        } as never;
      }
      if (url.includes(URL_SUBS)) {
        return {
          status: 200,
          headers: new Headers(),
          data: [
            {
              id: ONU_A_ID,
              tenant_id: 't-1',
              router_id: 'r-1',
              service_type: SVC_FTTH,
              auth_backend: AUTH_INT,
              onu_mode: 'ROUTER',
              onu_mac_address: 'AA:BB:CC:DD:EE:01',
              endpoint_identifier: 'CLI-A',
              assigned_ipv4: '100.64.1.1',
              latitude: 10.51,
              longitude: -66.91,
              is_custom_coordinates: true,
              last_reachability_status: ST_ONLINE,
              status: ST_ACTIVE,
              created_at: NOW_ISO,
              updated_at: NOW_ISO,
            },
          ],
        } as never;
      }
      return { status: 200, headers: new Headers(), data: [] } as never;
    });

    const wrapper = mount(SubscribersMapView, { global: { stubs: { RouterLink: true } } });
    await flushPromises();

    const mapComp = wrapper.findComponent({ name: SEL_MAP_COMP });
    mapComp.vm.$emit('select-router', 'r-1');
    mapComp.vm.$emit('select-subscriber', ONU_A_ID);
    await flushPromises();
    expect(wrapper.find(SEL_DRAWER).exists()).toBe(true);

    // Ping con respuesta en caché y luego fallo catch
    const postSpy = vi
      .spyOn(http, 'post')
      .mockResolvedValueOnce({
        status: 200,
        headers: new Headers(),
        data: {
          device_id: ONU_A_ID,
          last_reachability_status: ST_ONLINE,
          ping_latency_ms: 15,
          packet_loss_pct: 0,
          message: 'OK Cache',
          is_cached: true,
          cache_ttl_remaining: 20,
          status: 'ROOT_CAUSE_SUPPRESSED',
          root_cause_device_name: 'Core',
          operational_lock: { technician_name: 'Luis' },
        },
      } as never)
      .mockRejectedValueOnce(new Error('ICMP timeout'));

    await wrapper.find('.drawer-ping-section button').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find('.ping-feedback-box').text()).toContain('Caché (20s)');

    await wrapper.find('.drawer-ping-section button').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find('.ping-feedback-box').text()).toContain('Timeout');
    expect(postSpy).toHaveBeenCalled();

    // Guardar coordenadas (éxito y error) y restablecer a router (éxito con null y error)
    const patchSpy = vi
      .spyOn(http, 'patch')
      .mockResolvedValueOnce({ status: 200, headers: new Headers(), data: {} } as never)
      .mockRejectedValueOnce(new Error('Save coord err'))
      .mockResolvedValueOnce({
        status: 200,
        headers: new Headers(),
        data: { latitude: null, longitude: null },
      } as never)
      .mockRejectedValueOnce(new Error('Reset coord err'));

    await wrapper.find('#sub-edit-lat').setValue(10.52);
    await wrapper.find('#sub-edit-lng').setValue(-66.92);
    await wrapper.find('.btn--save').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER).text()).toContain('Coordenadas personalizadas');

    await wrapper.find('.btn--save').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER).text()).toContain('Save coord err');

    await wrapper.find('.btn--reset').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER).text()).toContain('restablecidas');

    await wrapper.find('.btn--reset').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER).text()).toContain('Reset coord err');
    expect(patchSpy).toHaveBeenCalled();

    await wrapper.find('.btn-close-drawer').trigger(EV_CLICK);
    expect(wrapper.find(SEL_DRAWER).exists()).toBe(false);

    // Select box: error y luego éxito con lista vacía y luego con suscriptores + enter/space
    const boxSpy = vi
      .spyOn(fieldStore, 'fetchOpticalBoxDetail')
      .mockRejectedValueOnce(new Error('Box err'))
      .mockResolvedValueOnce({
        id: 'box-2',
        tenant_id: 't-1',
        router_id: 'r-1',
        box_code: 'NAP-EMPTY',
        capacity_ports: 8,
        splitter_ratio: '1:8',
        installation_type: 'POLE',
        latitude: 10.5,
        longitude: -66.9,
        status: ST_ACTIVE,
        occupied_ports_count: 0,
        available_ports_count: 8,
        ports: [],
        subscribers: [],
        created_at: NOW_ISO,
        updated_at: NOW_ISO,
      })
      .mockResolvedValueOnce({
        id: 'box-3',
        tenant_id: 't-1',
        router_id: 'r-1',
        box_code: 'NAP-3',
        capacity_ports: 8,
        splitter_ratio: '1:8',
        installation_type: 'POLE',
        latitude: 10.5,
        longitude: -66.9,
        status: ST_ACTIVE,
        occupied_ports_count: 1,
        available_ports_count: 7,
        ports: [],
        subscribers: [
          { id: ONU_A_ID, endpoint_identifier: 'CLI-A', device_serial: 'S-1' } as never,
        ],
        created_at: NOW_ISO,
        updated_at: NOW_ISO,
      });

    mapComp.vm.$emit(EV_SELECT_BOX, 'box-err');
    await flushPromises();
    expect(wrapper.find(SEL_BANNER).text()).toContain('Caja NAP');

    mapComp.vm.$emit(EV_SELECT_BOX, 'box-2');
    await flushPromises();
    expect(wrapper.find('.empty-connected').exists()).toBe(true);
    await wrapper.find('.btn-close-drawer').trigger(EV_CLICK);

    mapComp.vm.$emit(EV_SELECT_BOX, 'box-3');
    await flushPromises();
    await wrapper.find('.connected-sub-item').trigger('keydown.enter');
    expect(wrapper.find(SEL_DRAWER).exists()).toBe(true);
    expect(boxSpy).toHaveBeenCalledTimes(3);

    wrapper.unmount();
  });

  it('cubre modales CSV: plantillas error, 413, >500 filas y filas inválidas', async () => {
    const authStore = useAuthStore();
    authStore.currentRole = 'TENANT_ADMIN';

    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      headers: new Headers(),
      data: [],
    } as never);
    const wrapper = mount(SubscribersMapView, { global: { stubs: { RouterLink: true } } });
    await flushPromises();

    // Modal Clientes CSV
    await wrapper.find('#btn-import-subscribers-csv').trigger(EV_CLICK);
    const subModal = wrapper.find('#modal-import-subscribers-csv');

    vi.spyOn(http, 'get').mockRejectedValueOnce(new Error('Template fail'));
    await subModal.find('#btn-download-subscribers-csv-template').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER).text()).toContain('plantilla CSV de clientes');

    const okCsv = new File(['a,b'], 'ok.csv', { type: CSV_MIME });
    const subInput = subModal.find('#input-subscribers-csv-file');
    Object.defineProperty(subInput.element, PROP_FILES, { value: [okCsv], configurable: true });
    await subInput.trigger(EV_CHANGE);

    // 413 ApiError
    const postSpy = vi
      .spyOn(http, 'post')
      .mockRejectedValueOnce(new ApiError(413, 'Payload Too Large', {}))
      .mockResolvedValueOnce({
        status: 200,
        headers: new Headers(),
        data: {
          total_rows: 501,
          valid_rows_count: 0,
          invalid_rows_count: 1,
          can_proceed: false,
          rows: [
            {
              row_number: 2,
              endpoint_identifier: 'BAD-1',
              router_name: 'R1',
              is_valid: false,
              errors: ['IP inválida'],
            },
          ],
        },
      } as never);

    await subModal.find('#btn-run-subscribers-dry-run').trigger(EV_CLICK);
    await flushPromises();
    expect(subModal.find(SEL_BANNER).exists()).toBe(true);
    await subModal.find(SEL_CLOSE_FB).trigger(EV_CLICK);

    await subModal.find('#btn-run-subscribers-dry-run').trigger(EV_CLICK);
    await flushPromises();
    expect(subModal.find('.row--invalid').exists()).toBe(true);
    expect(subModal.find('#btn-commit-subscribers-csv').exists()).toBe(false);
    await subModal.find('.btn-close').trigger(EV_CLICK);

    // Modal Cajas NAP CSV
    await wrapper.find('#btn-import-optical-boxes-csv').trigger(EV_CLICK);
    const boxModal = wrapper.find('#modal-import-optical-boxes-csv');

    vi.spyOn(http, 'get').mockRejectedValueOnce(new Error('Box tpl fail'));
    await boxModal.find('#btn-download-optical-boxes-csv-template').trigger(EV_CLICK);
    await flushPromises();
    expect(boxModal.find(SEL_BANNER).text()).toContain('Cajas NAP');

    const bigFile = new File(['x'], 'big-boxes.csv', { type: CSV_MIME });
    Object.defineProperty(bigFile, 'size', { value: 2 * 1024 * 1024 + 5 });
    const boxInput = boxModal.find('#input-optical-boxes-csv-file');
    Object.defineProperty(boxInput.element, PROP_FILES, { value: [bigFile], configurable: true });
    await boxInput.trigger(EV_CHANGE);
    expect(boxModal.find(SEL_BANNER).text()).toContain('2 MB');

    await boxModal.find('#btn-run-optical-boxes-dry-run').trigger(EV_CLICK);
    await boxModal.find(SEL_CLOSE_FB).trigger(EV_CLICK);

    const validBoxesFile = new File(['box_code\nN1'], 'boxes.csv', { type: CSV_MIME });
    Object.defineProperty(boxInput.element, PROP_FILES, {
      value: [validBoxesFile],
      configurable: true,
    });
    await boxInput.trigger(EV_CHANGE);

    postSpy.mockResolvedValueOnce({
      status: 200,
      headers: new Headers(),
      data: {
        total_rows: 501,
        valid_rows_count: 1,
        invalid_rows_count: 1,
        can_proceed: true,
        rows: [
          {
            row_number: 2,
            box_code: 'N-BAD',
            router_name: 'R1',
            capacity_ports: 16,
            splitter_ratio: '1:16',
            installation_type: 'POLE',
            latitude: 10,
            longitude: -66,
            is_update: false,
            is_valid: false,
            errors: ['Bad row'],
          },
        ],
      },
    } as never);
    await boxModal.find('#btn-run-optical-boxes-dry-run').trigger(EV_CLICK);
    await flushPromises();
    expect(boxModal.find('.row--invalid').exists()).toBe(true);

    postSpy.mockRejectedValueOnce(new Error('Commit fail'));
    await boxModal.find('#btn-commit-optical-boxes-csv').trigger(EV_CLICK);
    await flushPromises();
    expect(boxModal.find(SEL_BANNER).text()).toContain('Commit fail');

    await boxModal.trigger(EV_CLICK);
    expect(wrapper.find('#modal-import-optical-boxes-csv').exists()).toBe(false);
    wrapper.unmount();
  });
});
