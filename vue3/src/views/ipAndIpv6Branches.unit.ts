// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { mount, flushPromises, type VueWrapper } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { http, type ApiResponse } from '@/api/httpClient';
import { useI18n } from '@/composables/useI18n';
import IpAddressesAndDhcpView from './IpAddressesAndDhcpView.vue';
import Ipv6DualStackView from './Ipv6DualStackView.vue';

let mockRouterId = 'r-01';
const mockPush = vi.fn();

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { routerId: mockRouterId }, path: '/routers/r-01/webfig/ip' }),
  useRouter: () => ({ push: mockPush }),
}));

const EV_CLICK = 'click';
const EV_SUBMIT = 'submit.prevent';
const SEL_TAB = 'nav.nav-tabs .tab-btn';
const SEL_HDR_CYAN = '.header-actions .btn-cyan';
const SEL_MODAL_FORM = '.modal-window form';
const SEL_MODAL_CANCEL = '.modal-window .btn-outline';
const SEL_ROW_CYAN = 'tbody tr .actions-col .btn-cyan';
const SEL_ROW_DEL = 'tbody tr .actions-col .btn-danger';
const SEL_CONFIRM_ACCEPT = '.btn-confirm-accept';
const SEL_CONFIRM_CANCEL = '.btn-confirm-cancel';
const SEL_ALERT_ERR = '.alert-danger';
const SEL_ALERT_OK = '.alert-success';
const SEL_EMPTY_CELL = 'tbody .empty-cell';
const SEL_STATUS_DOWN = '.status-down';
const SEL_HDR_WARN = '.header-actions .btn-warning';
const ST_SEARCHING = 'searching';

const IFACE_ETH1 = 'ether1';
const IFACE_BR1 = 'bridge1';
const IP_10 = '10.10.10.1';
const MAC_A = '00:11:22:33:44:55';
const ERR_MSG = 'Fallo de red simulado';
const REFRESH_EVENT = 'rosgrid:webfig-refresh';

function okRes<T>(data: T, status = 200): ApiResponse<never> {
  return { status, data, headers: new Headers() } as ApiResponse<never>;
}

function mcNoDetail(status = 202): ApiResponse<never> {
  return {
    status,
    isMakerCheckerIntercepted: true,
    data: { status: 'AWAITING_APPROVAL' },
    headers: new Headers(),
  } as ApiResponse<never>;
}

async function triggerAndConfirm(wrapper: VueWrapper, accept: boolean): Promise<void> {
  const btn = accept ? SEL_CONFIRM_ACCEPT : SEL_CONFIRM_CANCEL;
  await wrapper.find(btn).trigger(EV_CLICK);
  await flushPromises();
}

describe('IpAddressesAndDhcpView & Ipv6DualStackView — Cobertura de Ramas', () => {
  beforeEach(() => {
    mockRouterId = 'r-01';
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    mockPush.mockReset();
    useI18n().setLocale('es');
  });

  afterEach(() => {
    useI18n().setLocale('es');
  });

  it('IpAddressesAndDhcpView — estados vacíos, routerId vacío y respuestas undefined', async () => {
    mockRouterId = '';
    const getSpy = vi.spyOn(http, 'get').mockResolvedValue(okRes(undefined));

    const wrapper = mount(IpAddressesAndDhcpView);
    await flushPromises();
    expect(wrapper.find(SEL_EMPTY_CELL).exists()).toBe(true);

    const tabs = wrapper.findAll(SEL_TAB);
    await tabs.at(1)?.trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_EMPTY_CELL).exists()).toBe(true);

    await wrapper.find('#subtab-dhcp-networks').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_EMPTY_CELL).exists()).toBe(true);

    await wrapper.find('#subtab-dhcp-leases').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_EMPTY_CELL).exists()).toBe(true);

    await tabs.at(2)?.trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_EMPTY_CELL).exists()).toBe(true);

    await tabs.at(3)?.trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_EMPTY_CELL).exists()).toBe(true);

    await tabs.at(4)?.trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.text()).toContain('Sin configurar');
    expect(wrapper.find(SEL_EMPTY_CELL).exists()).toBe(true);

    await tabs.at(5)?.trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_EMPTY_CELL).exists()).toBe(true);

    getSpy.mockRejectedValueOnce({ message: ERR_MSG });
    await wrapper.find('#btn-webfig-refresh').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ALERT_ERR).text()).toContain(ERR_MSG);

    getSpy.mockRejectedValueOnce({});
    window.dispatchEvent(new CustomEvent(REFRESH_EVENT, { detail: { forceRefresh: false } }));
    await flushPromises();
    expect(wrapper.find(SEL_ALERT_ERR).exists()).toBe(true);

    wrapper.unmount();
  });

  it('IpAddressesAndDhcpView — snake_case, .id, flags disabled/static y Wizard 202', async () => {
    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/ip/addresses')) {
        return okRes({
          items: [
            { '.id': '*ip2', address: '10.10.10.2/24', interface: IFACE_ETH1, disabled: 'true' },
            { id: '*ip3', address: '10.10.10.3/24', interface: IFACE_BR1, disabled: true },
          ],
        });
      }
      if (url.includes('/dhcp-servers')) {
        return okRes({
          items: [
            {
              '.id': '*srv2',
              name: 'srv-2',
              interface: IFACE_BR1,
              address_pool: 'pool-2',
              lease_time: '1h',
              disabled: 'true',
            },
          ],
        });
      }
      if (url.includes('/dhcp-server/networks')) {
        return okRes({
          items: [
            {
              '.id': '*net2',
              address: '10.20.0.0/24',
              dns_server: '1.1.1.1',
              ntp_server: IP_10,
            },
          ],
        });
      }
      if (url.includes('/dhcp-server/leases')) {
        return okRes({
          items: [
            {
              '.id': '*lea2',
              address: '10.20.0.10',
              mac_address: MAC_A,
              host_name: 'pc-static',
              rate_limit: '5M/5M',
              dynamic: false,
            },
            { '.id': '*lea3', address: '10.20.0.11', dynamic: 'false' },
          ],
        });
      }
      if (url.includes('/dhcp-clients')) {
        return okRes({
          items: [
            {
              '.id': '*cli2',
              interface: IFACE_ETH1,
              add_default_route: 'no',
              use_peer_dns: false,
              use_peer_ntp: 'no',
              default_route_distance: 5,
              disabled: 'true',
            },
          ],
        });
      }
      if (url.includes('/ip/pools')) {
        return okRes({ items: [{ '.id': '*pl2', name: 'pl2', ranges: '10.0.0.2-10.0.0.9' }] });
      }
      if (url.includes('/ip/dns')) {
        return okRes({
          config: {
            servers: '9.9.9.9',
            allow_remote_requests: true,
            cache_size: '1024KiB',
            max_udp_packet_size: 2048,
            use_doh_server: 'https://doh.local/dns-query',
            verify_doh_cert: true,
          },
          static_records: [{ '.id': '*dns2', name: 'gw.corp', address: IP_10, disabled: 'true' }],
        });
      }
      if (url.includes('/ip/arp')) {
        return okRes({
          items: [
            {
              '.id': '*arp2',
              address: IP_10,
              mac_address: MAC_A,
              interface: IFACE_BR1,
              dynamic: false,
            },
            { '.id': '*arp3', address: '10.10.10.99', interface: IFACE_ETH1, dynamic: 'false' },
          ],
        });
      }
      return okRes([]);
    });

    const postSpy = vi.spyOn(http, 'post').mockResolvedValue(okRes({ ret: '*ok' }));
    const patchSpy = vi.spyOn(http, 'patch').mockResolvedValue(okRes({ ok: true }));
    const delSpy = vi.spyOn(http, 'delete').mockResolvedValue(okRes({ ok: true }));

    const wrapper = mount(IpAddressesAndDhcpView);
    await flushPromises();

    expect(wrapper.find(SEL_STATUS_DOWN).exists()).toBe(true);
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    patchSpy.mockRejectedValueOnce({});
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ALERT_ERR).exists()).toBe(true);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);

    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    postSpy.mockRejectedValueOnce({ message: ERR_MSG });
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ALERT_ERR).text()).toContain(ERR_MSG);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);

    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    delSpy.mockRejectedValueOnce({});
    await triggerAndConfirm(wrapper, true);
    expect(wrapper.find(SEL_ALERT_ERR).exists()).toBe(true);

    // Tab DHCP Server + Wizard 202 en paso 3 (L705) y fallback catch
    const tabs = wrapper.findAll(SEL_TAB);
    await tabs.at(1)?.trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_STATUS_DOWN).exists()).toBe(true);
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);

    await wrapper.find('#btn-dhcp-wizard').trigger(EV_CLICK);
    postSpy
      .mockResolvedValueOnce(okRes({ id: 'p' }))
      .mockResolvedValueOnce(okRes({ id: 'n' }))
      .mockResolvedValueOnce(mcNoDetail());
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ALERT_OK).exists()).toBe(true);

    await wrapper.find('#btn-dhcp-wizard').trigger(EV_CLICK);
    postSpy.mockRejectedValueOnce({});
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ALERT_ERR).exists()).toBe(true);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);

    // Subpestaña Networks y Leases
    await wrapper.find('#subtab-dhcp-networks').trigger(EV_CLICK);
    await flushPromises();
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);

    await wrapper.find('#subtab-dhcp-leases').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.findAll('tbody tr .actions-col .btn-cyan')).toHaveLength(2);
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);

    await wrapper.find('#btn-create-dhcp-lease').trigger(EV_CLICK);
    await wrapper.find('.modal-backdrop').trigger(EV_CLICK);
    expect(wrapper.find('#modal-create-lease-title').exists()).toBe(false);

    // DHCP Client, Pools, DNS (_safemode & INTERCEPTED_FOR_APPROVAL) y ARP static
    await tabs.at(2)?.trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.text()).toContain(ST_SEARCHING);
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);

    await tabs.at(3)?.trigger(EV_CLICK);
    await flushPromises();
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);

    await tabs.at(4)?.trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.text()).toContain('1024KiB');
    postSpy.mockResolvedValueOnce(okRes({ _safemode: { active: true } }, 200));
    await wrapper.find(SEL_HDR_WARN).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ALERT_OK).exists()).toBe(true);

    postSpy.mockResolvedValueOnce(okRes({ status: 'INTERCEPTED_FOR_APPROVAL' }, 200));
    await wrapper.find(SEL_HDR_WARN).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ALERT_OK).exists()).toBe(true);

    postSpy.mockRejectedValueOnce({});
    await wrapper.find(SEL_HDR_WARN).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ALERT_ERR).exists()).toBe(true);

    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);

    await tabs.at(5)?.trigger(EV_CLICK);
    await flushPromises();
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    wrapper.unmount();
  });

  it('Ipv6DualStackView — vacíos, .id/snake_case/flags y 202/catch fallbacks', async () => {
    const getSpy = vi.spyOn(http, 'get').mockResolvedValue(okRes(undefined));
    const wrapperEmpty = mount(Ipv6DualStackView);
    await flushPromises();
    expect(wrapperEmpty.find(SEL_EMPTY_CELL).exists()).toBe(true);

    const emptyTabs = wrapperEmpty.findAll(SEL_TAB);
    for (const tab of emptyTabs.slice(1)) {
      await tab.trigger(EV_CLICK);
      await flushPromises();
      expect(wrapperEmpty.find(SEL_EMPTY_CELL).exists()).toBe(true);
    }

    getSpy.mockRejectedValueOnce({ message: ERR_MSG });
    await wrapperEmpty.find('#btn-webfig-refresh').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapperEmpty.find(SEL_ALERT_ERR).text()).toContain(ERR_MSG);

    getSpy.mockRejectedValueOnce({});
    window.dispatchEvent(new CustomEvent(REFRESH_EVENT, { detail: { forceRefresh: false } }));
    await flushPromises();
    expect(wrapperEmpty.find(SEL_ALERT_ERR).exists()).toBe(true);
    wrapperEmpty.unmount();

    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/ipv6/addresses')) {
        return okRes({
          items: [
            {
              '.id': '*v6a2',
              address: 'fd00::1/64',
              interface: IFACE_ETH1,
              advertise: false,
              'eui-64': 'true',
              comment: 'Interna',
              disabled: 'true',
            },
            {
              id: '*v6a3',
              address: 'fd00::2/64',
              interface: IFACE_BR1,
              advertise: 'yes',
              eui_64: true,
              disabled: true,
            },
          ],
        });
      }
      if (url.includes('/ipv6/dhcp-clients')) {
        return okRes({
          items: [
            {
              '.id': '*v6c2',
              interface: IFACE_ETH1,
              pool_name: 'pd-pool',
              pool_prefix_length: 56,
              add_default_route: 'no',
              disabled: 'true',
              status: ST_SEARCHING,
            },
            { '.id': '*v6c3', interface: IFACE_BR1 },
          ],
        });
      }
      if (url.includes('/ipv6/dhcp-servers')) {
        return okRes({
          items: [
            {
              '.id': '*v6s2',
              name: 'srv6-2',
              interface: IFACE_BR1,
              address_pool: 'pd-pool',
              lease_time: '12h',
              disabled: 'true',
            },
          ],
        });
      }
      if (url.includes('/ipv6/pools')) {
        return okRes({
          items: [
            { '.id': '*v6p2', name: 'p6-2', prefix: 'fd00:1::/48', prefix_length: 60 },
            { id: '*v6p3', name: 'p6-3', prefix: 'fd00:2::/48' },
          ],
        });
      }
      if (url.includes('/ipv6/neighbors')) {
        return okRes({
          items: [
            {
              '.id': '*n2',
              address: 'fe80::2',
              mac_address: MAC_A,
              interface: IFACE_ETH1,
              status: 'stale',
            },
            { id: '*n3', address: 'fe80::3', interface: IFACE_BR1 },
          ],
        });
      }
      return okRes({ items: [] });
    });

    const postSpy = vi.spyOn(http, 'post').mockResolvedValue(mcNoDetail());
    const patchSpy = vi.spyOn(http, 'patch').mockResolvedValue(mcNoDetail());
    const delSpy = vi.spyOn(http, 'delete').mockResolvedValue(mcNoDetail());

    const wrapper = mount(Ipv6DualStackView);
    await flushPromises();
    expect(wrapper.find(SEL_STATUS_DOWN).exists()).toBe(true);
    expect(wrapper.text()).toContain('Interna');

    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ALERT_OK).exists()).toBe(true);

    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ALERT_OK).exists()).toBe(true);

    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await triggerAndConfirm(wrapper, true);
    expect(wrapper.find(SEL_ALERT_OK).exists()).toBe(true);

    const tabs = wrapper.findAll(SEL_TAB);
    await tabs.at(1)?.trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.text()).toContain('/56');
    expect(wrapper.text()).toContain(ST_SEARCHING);
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    patchSpy.mockRejectedValueOnce({});
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ALERT_ERR).exists()).toBe(true);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);

    await tabs.at(2)?.trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_STATUS_DOWN).exists()).toBe(true);
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ALERT_OK).exists()).toBe(true);

    await tabs.at(3)?.trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.text()).toContain('/60');
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ALERT_OK).exists()).toBe(true);

    await tabs.at(4)?.trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.text()).toContain('stale');
    expect(wrapper.text()).toContain('reachable');
    expect(postSpy).toHaveBeenCalled();
    expect(delSpy).toHaveBeenCalled();
    wrapper.unmount();
  });
});
