// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { defineComponent, h, KeepAlive, ref, type Component } from 'vue';
import { mount, flushPromises } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { http, type ApiResponse } from '@/api/httpClient';
import { useI18n } from '@/composables/useI18n';
import IpAddressesAndDhcpView from './IpAddressesAndDhcpView.vue';
import Ipv6DualStackView from './Ipv6DualStackView.vue';

const EV_CLICK = 'click';
const EV_SUBMIT = 'submit.prevent';
const M_PATCH = 'patch';
const M_DELETE = 'delete';
const POOL_V2 = 'pool-v2';
const SEL_BTN_CREATE_LEASE = '#btn-create-dhcp-lease';
const SEL_BTN_WIZARD = '#btn-dhcp-wizard';
const CLS_TOGGLE_KA = 'toggle-ka';
const SEL_TOGGLE_KA = '.toggle-ka';

const SEL_NAV_TAB = 'nav.nav-tabs .tab-btn';
const SEL_HDR_CYAN = '.header-actions .btn-cyan';
const SEL_MODAL_FORM = '.modal-window form';
const SEL_MODAL_CANCEL = '.modal-window .btn-outline';
const SEL_MODAL_CHK = '.modal-window input[type="checkbox"]';
const SEL_ROW_CYAN = 'tbody tr .actions-col .btn-cyan';
const SEL_ROW_DEL = 'tbody tr .actions-col .btn-danger';
const SEL_ROW_ALL = 'tbody tr .actions-col button';
const SEL_ERR = '.alert-danger';
const SEL_OK = '.alert-success';
const SEL_CONFIRM_ACCEPT = '.btn-confirm-accept';
const SEL_CONFIRM_CANCEL = '.btn-confirm-cancel';

const URL_BASE = '/api/v1/routers/r-01/webfig';
const URL_IP_ADDR = `${URL_BASE}/ip/addresses`;
const URL_DHCP_SRV = `${URL_BASE}/ip/dhcp-servers`;
const URL_DHCP_NET = `${URL_BASE}/ip/dhcp-server/networks`;
const URL_DHCP_LEASE = `${URL_BASE}/ip/dhcp-server/leases`;
const URL_DHCP_CLI = `${URL_BASE}/ip/dhcp-clients`;
const URL_POOLS = `${URL_BASE}/ip/pools`;
const URL_DNS = `${URL_BASE}/ip/dns`;
const URL_DNS_STATIC = `${URL_DNS}/static`;
const URL_ARP = `${URL_BASE}/ip/arp`;
const URL_V6_ADDR = `${URL_BASE}/ipv6/addresses`;
const URL_V6_CLI = `${URL_BASE}/ipv6/dhcp-clients`;
const URL_V6_SRV = `${URL_BASE}/ipv6/dhcp-servers`;
const URL_V6_POOL = `${URL_BASE}/ipv6/pools`;

const IF_ETH1 = 'ether1';
const IF_ETH2 = 'ether2';
const IF_BR1 = 'bridge1';
const IP_GW = '192.168.88.1';
const IP_CLIENT = '192.168.88.50';
const MAC_SAMPLE = '00:11:22:33:44:55';

vi.mock('vue-router', () => ({
  useRoute: () => ({
    params: { routerId: 'r-01' },
    path: '/routers/r-01/webfig/ip',
  }),
  useRouter: () => ({
    push: vi.fn(),
  }),
}));

function okRes<T>(data: T, status = 200): ApiResponse<never> {
  return { status, data, headers: new Headers() } as ApiResponse<never>;
}

function mcRes(detail: string): ApiResponse<never> {
  return {
    status: 202,
    isMakerCheckerIntercepted: true,
    data: { status: 'AWAITING_APPROVAL', detail },
    headers: new Headers(),
  } as ApiResponse<never>;
}

function mockIpDhcpGets() {
  return vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
    if (url.includes('/ip/addresses')) {
      return okRes([
        {
          id: '*1',
          address: '192.168.88.1/24',
          network: '192.168.88.0',
          interface: IF_BR1,
          disabled: false,
        },
      ]);
    }
    if (url.includes('/dhcp-server/leases')) {
      return okRes([
        {
          id: '*l1',
          address: IP_CLIENT,
          'mac-address': MAC_SAMPLE,
          'host-name': 'laptop',
          dynamic: true,
        },
      ]);
    }
    if (url.includes('/dhcp-servers')) {
      return okRes([
        {
          id: '*s1',
          name: 'dhcp-lan',
          interface: IF_BR1,
          'address-pool': 'pool-lan',
          'lease-time': '12h',
          disabled: false,
        },
      ]);
    }
    if (url.includes('/dhcp-server/networks')) {
      return okRes([
        {
          id: '*n1',
          address: '192.168.88.0/24',
          gateway: IP_GW,
          'dns-server': '8.8.8.8',
          domain: 'lan.corp',
          'ntp-server': IP_GW,
          comment: 'LAN',
        },
      ]);
    }
    if (url.includes('/dhcp-clients')) {
      return okRes([
        {
          id: '*c1',
          interface: IF_ETH1,
          address: '203.0.113.5/24',
          gateway: '203.0.113.1',
          status: 'bound',
          'add-default-route': 'yes',
          'use-peer-dns': true,
          'use-peer-ntp': true,
          'default-route-distance': 1,
        },
      ]);
    }
    if (url.includes('/ip/pools')) {
      return okRes([{ id: '*p1', name: 'pool-lan', ranges: '192.168.88.10-192.168.88.254' }]);
    }
    if (url.includes('/ip/dns')) {
      return okRes({
        config: { servers: '8.8.8.8', 'allow-remote-requests': 'yes', 'verify-doh-cert': false },
        static_records: [{ id: '*d1', name: 'router.lan', address: IP_GW, ttl: '1d' }],
      });
    }
    if (url.includes('/ip/arp')) {
      return okRes([
        {
          id: '*a1',
          address: IP_CLIENT,
          'mac-address': MAC_SAMPLE,
          interface: IF_BR1,
          dynamic: true,
        },
      ]);
    }
    return okRes([]);
  });
}

function mockIpv6Gets() {
  return vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
    if (url.includes('/ipv6/addresses')) {
      return okRes([
        {
          id: '*v6_1',
          address: '2001:db8:acad::1/64',
          interface: IF_BR1,
          advertise: true,
          'eui-64': false,
          disabled: false,
        },
      ]);
    }
    if (url.includes('/ipv6/dhcp-clients')) {
      return okRes([
        {
          id: '*v6_c1',
          interface: IF_ETH1,
          request: 'prefix',
          'pool-name': 'pool-v6-pd',
          'pool-prefix-length': 64,
          prefix: '2800:bf0:80::/56',
          status: 'bound',
        },
      ]);
    }
    if (url.includes('/ipv6/dhcp-servers')) {
      return okRes([
        {
          id: '*v6_s1',
          name: 'dhcp6-lan',
          interface: IF_BR1,
          'address-pool': 'pool-v6-pd',
          'lease-time': '24h',
          disabled: false,
        },
      ]);
    }
    if (url.includes('/ipv6/pools')) {
      return okRes([
        {
          id: '*v6_p1',
          name: 'pool-v6-static',
          prefix: '2001:db8:cafe::/48',
          'prefix-length': 64,
        },
      ]);
    }
    return okRes([]);
  });
}

function mountKeepAliveHost(targetView: Component) {
  const HostComp = defineComponent({
    setup() {
      const show = ref(true);
      return () =>
        h('div', [
          h('button', { class: CLS_TOGGLE_KA, onClick: () => (show.value = !show.value) }),
          h(KeepAlive, () => (show.value ? h(targetView) : null)),
        ]);
    },
  });
  return mount(HostComp);
}

describe('IpAddressesAndDhcpView & Ipv6DualStackView — Edit, Catch, 202 y Refresh', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    useI18n().setLocale('es');
  });

  afterEach(() => {
    useI18n().setLocale('es');
  });

  it('IpAddressesAndDhcpView — cubre Addresses, Servers, Networks, Leases y Wizard', async () => {
    mockIpDhcpGets();
    const wrapper = mount(IpAddressesAndDhcpView);
    await flushPromises();

    // Addresses: crear cancel/catch/202 + editar (v-model + cancel + catch + 202 + 200)
    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    const postSpy = vi
      .spyOn(http, 'post')
      .mockRejectedValueOnce({ detail: 'Err crear IP' })
      .mockResolvedValueOnce(mcRes('IP 202'));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err crear IP');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('IP 202');

    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find('#edit-addr-val').setValue('10.0.1.1/24');
    await wrapper.find('#edit-addr-iface').setValue(IF_ETH2);
    await wrapper.find('#edit-addr-comment').setValue('DMZ edit');
    await wrapper.find(SEL_MODAL_CHK).setValue(true);

    const patchSpy = vi
      .spyOn(http, M_PATCH)
      .mockRejectedValueOnce({ detail: 'Err edit IP' })
      .mockResolvedValueOnce(mcRes('Edit IP 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err edit IP');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Edit IP 202');
    expect(patchSpy).toHaveBeenLastCalledWith(
      `${URL_IP_ADDR}/*1`,
      expect.objectContaining({ address: '10.0.1.1/24', disabled: true }),
    );
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).exists()).toBe(true);

    const delSpy = vi
      .spyOn(http, M_DELETE)
      .mockRejectedValueOnce({ detail: 'Err del IP' })
      .mockResolvedValueOnce(mcRes('Del IP 202'));
    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err del IP');
    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Del IP 202');

    // DHCP Server tab -> Servers: edit modal + catch + 202
    const tabs = wrapper.findAll(SEL_NAV_TAB);
    await tabs[1].trigger(EV_CLICK);
    await flushPromises();

    await wrapper.find('#btn-create-dhcp-server').trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find('#btn-create-dhcp-server').trigger(EV_CLICK);
    await wrapper.find('#srv-comment').setValue('Srv comment');
    postSpy
      .mockRejectedValueOnce({ detail: 'Err crear srv' })
      .mockResolvedValueOnce(mcRes('Srv 202'));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err crear srv');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Srv 202');

    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find('#edit-srv-name').setValue('dhcp-lan-v2');
    await wrapper.find('#edit-srv-iface').setValue(IF_ETH2);
    await wrapper.find('#edit-srv-pool').setValue(POOL_V2);
    await wrapper.find('#edit-srv-lease').setValue('24h');
    await wrapper.find('#edit-srv-comment').setValue('Actualizado');
    await wrapper.find(SEL_MODAL_CHK).setValue(true);

    patchSpy
      .mockRejectedValueOnce({ detail: 'Err edit srv' })
      .mockResolvedValueOnce(mcRes('Edit Srv 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err edit srv');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Edit Srv 202');
    expect(patchSpy).toHaveBeenLastCalledWith(
      `${URL_DHCP_SRV}/*s1`,
      expect.objectContaining({ name: 'dhcp-lan-v2', disabled: true }),
    );
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).exists()).toBe(true);

    delSpy
      .mockRejectedValueOnce({ detail: 'Err del srv' })
      .mockResolvedValueOnce(mcRes('Del Srv 202'));
    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err del srv');
    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Del Srv 202');

    // Networks subtab: create cancel/v-model/catch/202 + edit all v-models/catch/202 + delete catch/202
    await wrapper.find('#subtab-dhcp-networks').trigger(EV_CLICK);
    await flushPromises();
    await wrapper.find('#btn-create-dhcp-network').trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find('#btn-create-dhcp-network').trigger(EV_CLICK);
    await wrapper.find('#net-ntp').setValue(IP_GW);
    await wrapper.find('#net-comment').setValue('Net LAN');
    postSpy
      .mockRejectedValueOnce({ detail: 'Err crear net' })
      .mockResolvedValueOnce(mcRes('Net 202'));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err crear net');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Net 202');

    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find('#edit-net-addr').setValue('192.168.89.0/24');
    await wrapper.find('#edit-net-gw').setValue('192.168.89.1');
    await wrapper.find('#edit-net-dns').setValue('1.1.1.1');
    await wrapper.find('#edit-net-domain').setValue('corp.local');
    await wrapper.find('#edit-net-ntp').setValue('192.168.89.1');
    await wrapper.find('#edit-net-comment').setValue('Net Edit');
    patchSpy
      .mockRejectedValueOnce({ detail: 'Err edit net' })
      .mockResolvedValueOnce(mcRes('Edit Net 202'));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err edit net');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(patchSpy).toHaveBeenLastCalledWith(
      `${URL_DHCP_NET}/*n1`,
      expect.objectContaining({ domain: 'corp.local' }),
    );

    delSpy
      .mockRejectedValueOnce({ detail: 'Err del net' })
      .mockResolvedValueOnce(mcRes('Del Net 202'));
    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err del net');
    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Del Net 202');

    // Leases subtab: create backdrop/cancel/catch/202 + edit lease + make-static + delete
    await wrapper.find('#subtab-dhcp-leases').trigger(EV_CLICK);
    await flushPromises();
    await wrapper.find(SEL_BTN_CREATE_LEASE).trigger(EV_CLICK);
    await wrapper.find('.modal-backdrop').trigger(EV_CLICK);
    await wrapper.find(SEL_BTN_CREATE_LEASE).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_BTN_CREATE_LEASE).trigger(EV_CLICK);
    postSpy
      .mockRejectedValueOnce({ detail: 'Err crear lease' })
      .mockResolvedValueOnce(mcRes('Lease 202'));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err crear lease');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Lease 202');

    await wrapper.findAll(SEL_ROW_ALL)[0].trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.findAll(SEL_ROW_ALL)[0].trigger(EV_CLICK);
    await wrapper.find('#edit-lease-addr').setValue('192.168.88.77');
    await wrapper.find('#edit-lease-mac').setValue('AA:BB:CC:DD:EE:11');
    await wrapper.find('#edit-lease-server').setValue('dhcp-lan');
    await wrapper.find('#edit-lease-rate').setValue('20M/20M');
    await wrapper.find('#edit-lease-comment').setValue('VIP');
    patchSpy
      .mockRejectedValueOnce({ detail: 'Err edit lease' })
      .mockResolvedValueOnce(mcRes('Edit Lease 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err edit lease');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Edit Lease 202');
    expect(patchSpy).toHaveBeenLastCalledWith(
      `${URL_DHCP_LEASE}/*l1`,
      expect.objectContaining({ rate_limit: '20M/20M' }),
    );
    await wrapper.findAll(SEL_ROW_ALL)[0].trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).exists()).toBe(true);

    postSpy
      .mockRejectedValueOnce({ detail: 'Err static lease' })
      .mockResolvedValueOnce(mcRes('Static Lease 202'));
    await wrapper.findAll(SEL_ROW_ALL)[1].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err static lease');
    await wrapper.findAll(SEL_ROW_ALL)[1].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Static Lease 202');

    delSpy
      .mockRejectedValueOnce({ detail: 'Err del lease' })
      .mockResolvedValueOnce(mcRes('Del Lease 202'));
    await wrapper.findAll(SEL_ROW_ALL)[2].trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err del lease');
    await wrapper.findAll(SEL_ROW_ALL)[2].trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Del Lease 202');

    // DHCP Wizard: cancel + 202 en paso 1, paso 2 y catch
    await wrapper.find(SEL_BTN_WIZARD).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_BTN_WIZARD).trigger(EV_CLICK);
    postSpy.mockResolvedValueOnce(mcRes('Wizard Pool 202'));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Wizard Pool 202');

    await wrapper.find(SEL_BTN_WIZARD).trigger(EV_CLICK);
    postSpy
      .mockResolvedValueOnce(okRes({ ok: true }))
      .mockResolvedValueOnce(mcRes('Wizard Net 202'));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Wizard Net 202');

    await wrapper.find(SEL_BTN_WIZARD).trigger(EV_CLICK);
    postSpy.mockRejectedValueOnce({ detail: 'Err wizard' });
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err wizard');

    wrapper.unmount();
  });

  it('IpAddressesAndDhcpView — cubre Clients, Pools, DNS, ARP y KeepAlive', async () => {
    const getSpy = mockIpDhcpGets();
    const hostWrapper = mountKeepAliveHost(IpAddressesAndDhcpView);
    await flushPromises();

    const wrapper = hostWrapper.findComponent(IpAddressesAndDhcpView);
    const tabs = wrapper.findAll(SEL_NAV_TAB);
    const postSpy = vi.spyOn(http, 'post');
    const patchSpy = vi.spyOn(http, M_PATCH);
    const delSpy = vi.spyOn(http, M_DELETE);

    // Tab DHCP Client
    await tabs[2].trigger(EV_CLICK);
    await flushPromises();
    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    const cliChks = wrapper.findAll(SEL_MODAL_CHK);
    await cliChks[0].setValue(false);
    await cliChks[1].setValue(false);
    postSpy
      .mockRejectedValueOnce({ detail: 'Err crear cli' })
      .mockResolvedValueOnce(mcRes('Cli 202'));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err crear cli');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Cli 202');

    // Edit Client (todos los v-model + checkboxes + cancel + catch + 202)
    await wrapper.findAll(SEL_ROW_ALL)[0].trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.findAll(SEL_ROW_ALL)[0].trigger(EV_CLICK);
    await wrapper.find('#edit-cli-iface').setValue(IF_ETH2);
    const editCliChks = wrapper.findAll(SEL_MODAL_CHK);
    await editCliChks[0].setValue(false);
    await editCliChks[1].setValue(false);
    await editCliChks[2].setValue(false);
    await editCliChks[3].setValue(true);
    await wrapper.find('#edit-cli-dist').setValue(2);
    await wrapper.find('#edit-cli-comment').setValue('WAN 2');
    patchSpy
      .mockRejectedValueOnce({ detail: 'Err edit cli' })
      .mockResolvedValueOnce(mcRes('Edit Cli 202'));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err edit cli');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(patchSpy).toHaveBeenLastCalledWith(
      `${URL_DHCP_CLI}/*c1`,
      expect.objectContaining({ default_route_distance: 2, disabled: true }),
    );

    // Renew, Release, Delete Client catch + 202
    postSpy
      .mockRejectedValueOnce({ detail: 'Err renew' })
      .mockResolvedValueOnce(mcRes('Renew 202'))
      .mockRejectedValueOnce({ detail: 'Err release' })
      .mockResolvedValueOnce(mcRes('Release 202'));
    await wrapper.findAll(SEL_ROW_ALL)[1].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err renew');
    await wrapper.findAll(SEL_ROW_ALL)[1].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Renew 202');

    await wrapper.findAll(SEL_ROW_ALL)[2].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err release');
    await wrapper.findAll(SEL_ROW_ALL)[2].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Release 202');

    delSpy
      .mockRejectedValueOnce({ detail: 'Err del cli' })
      .mockResolvedValueOnce(mcRes('Del Cli 202'));
    await wrapper.findAll(SEL_ROW_ALL)[3].trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err del cli');
    await wrapper.findAll(SEL_ROW_ALL)[3].trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Del Cli 202');

    // Tab Pools: cancel, catch, 202
    await tabs[3].trigger(EV_CLICK);
    await flushPromises();
    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    postSpy.mockRejectedValueOnce({ detail: 'Err pool' }).mockResolvedValueOnce(mcRes('Pool 202'));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err pool');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Pool 202');

    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find('#edit-pool-name').setValue(POOL_V2);
    await wrapper.find('#edit-pool-ranges').setValue('10.0.0.10-10.0.0.50');
    await wrapper.find('#edit-pool-next').setValue('none');
    patchSpy
      .mockRejectedValueOnce({ detail: 'Err edit pool' })
      .mockResolvedValueOnce(mcRes('Edit Pool 202'));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err edit pool');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(patchSpy).toHaveBeenLastCalledWith(
      `${URL_POOLS}/*p1`,
      expect.objectContaining({ name: POOL_V2 }),
    );

    delSpy
      .mockRejectedValueOnce({ detail: 'Err del pool' })
      .mockResolvedValueOnce(mcRes('Del Pool 202'));
    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err del pool');
    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Del Pool 202');

    // Tab DNS: flush cache, edit DNS settings, static create/edit/delete
    await tabs[4].trigger(EV_CLICK);
    await flushPromises();

    postSpy
      .mockRejectedValueOnce({ detail: 'Err flush' })
      .mockResolvedValueOnce(mcRes('Flush 202'));
    await wrapper.find('.header-actions .btn-warning').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err flush');
    await wrapper.find('.header-actions .btn-warning').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Flush 202');

    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    const dnsChks = wrapper.findAll(SEL_MODAL_CHK);
    await dnsChks[0].setValue(false);
    await wrapper.find('#edit-dns-cache').setValue('4096KiB');
    await wrapper.find('#edit-dns-udp').setValue(2048);
    await wrapper.find('#edit-dns-doh').setValue('https://dns.quad9.net/dns-query');
    await dnsChks[1].setValue(true);
    patchSpy.mockRejectedValueOnce({ detail: 'Err dns' }).mockResolvedValueOnce(mcRes('DNS 202'));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err dns');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(patchSpy).toHaveBeenLastCalledWith(
      URL_DNS,
      expect.objectContaining({ cache_size: '4096KiB', verify_doh_cert: true }),
    );

    await wrapper.find('#btn-add-dns-static-inline').trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find('#btn-add-dns-static-inline').trigger(EV_CLICK);
    await wrapper.find('#dns-static-name').setValue('gw.lan');
    await wrapper.find('#dns-static-addr').setValue(IP_GW);
    await wrapper.find('#dns-static-ttl').setValue('2d');
    await wrapper.find('#dns-static-comment').setValue('GW');
    postSpy
      .mockRejectedValueOnce({ detail: 'Err dns static' })
      .mockResolvedValueOnce(mcRes('DNS Static 202'));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err dns static');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('DNS Static 202');

    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find('#edit-dns-static-name').setValue('gw2.lan');
    await wrapper.find('#edit-dns-static-addr').setValue('192.168.88.2');
    await wrapper.find('#edit-dns-static-ttl').setValue('12h');
    patchSpy
      .mockRejectedValueOnce({ detail: 'Err edit static' })
      .mockResolvedValueOnce(mcRes('Edit Static 202'));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err edit static');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(patchSpy).toHaveBeenLastCalledWith(
      `${URL_DNS_STATIC}/*d1`,
      expect.objectContaining({ name: 'gw2.lan' }),
    );

    delSpy
      .mockRejectedValueOnce({ detail: 'Err del static' })
      .mockResolvedValueOnce(mcRes('Del Static 202'));
    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err del static');
    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Del Static 202');

    // Tab ARP: crear + editar + fijar estático + eliminar
    await tabs[5].trigger(EV_CLICK);
    await flushPromises();

    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    await wrapper.find('#arp-addr').setValue('192.168.88.60');
    await wrapper.find('#arp-mac').setValue('11:22:33:44:55:66');
    await wrapper.find('#arp-iface').setValue(IF_BR1);
    await wrapper.find('#arp-comment').setValue('Impresora');
    postSpy
      .mockRejectedValueOnce({ detail: 'Err crear arp' })
      .mockResolvedValueOnce(mcRes('ARP 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err crear arp');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('ARP 202');
    expect(postSpy).toHaveBeenLastCalledWith(
      URL_ARP,
      expect.objectContaining({ interface: IF_BR1 }),
    );
    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).exists()).toBe(true);

    await wrapper.findAll(SEL_ROW_ALL)[1].trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.findAll(SEL_ROW_ALL)[1].trigger(EV_CLICK);
    await wrapper.find('#edit-arp-addr').setValue('192.168.88.51');
    await wrapper.find('#edit-arp-mac').setValue('AA:BB:CC:11:22:99');
    await wrapper.find('#edit-arp-iface').setValue(IF_ETH2);
    await wrapper.find('#edit-arp-comment').setValue('ARP Edit');
    patchSpy
      .mockRejectedValueOnce({ detail: 'Err edit arp' })
      .mockResolvedValueOnce(mcRes('Edit ARP 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err edit arp');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Edit ARP 202');
    expect(patchSpy).toHaveBeenLastCalledWith(
      `${URL_ARP}/*a1`,
      expect.objectContaining({ comment: 'ARP Edit' }),
    );
    await wrapper.findAll(SEL_ROW_ALL)[1].trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).exists()).toBe(true);

    postSpy
      .mockRejectedValueOnce({ detail: 'Err pin arp' })
      .mockResolvedValueOnce(mcRes('Pin ARP 202'));
    await wrapper.findAll(SEL_ROW_ALL)[0].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err pin arp');
    await wrapper.findAll(SEL_ROW_ALL)[0].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Pin ARP 202');

    delSpy
      .mockRejectedValueOnce({ detail: 'Err del arp' })
      .mockResolvedValueOnce(mcRes('Del ARP 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));
    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err del arp');
    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Del ARP 202');
    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();

    // loadData catch, botón refresh, rosgrid:webfig-refresh y KeepAlive
    getSpy.mockRejectedValueOnce({ detail: 'Fallo carga IP' });
    await wrapper.find('#btn-webfig-refresh').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Fallo carga IP');

    window.dispatchEvent(new CustomEvent('rosgrid:webfig-refresh'));
    await flushPromises();
    expect(getSpy).toHaveBeenCalled();

    await hostWrapper.find(SEL_TOGGLE_KA).trigger(EV_CLICK);
    await hostWrapper.find(SEL_TOGGLE_KA).trigger(EV_CLICK);
    await flushPromises();
    hostWrapper.unmount();
  });

  it('Ipv6DualStackView — cubre edición, checkboxes, cancel, catch, 202 y Refresh', async () => {
    const getSpy = mockIpv6Gets();
    const hostWrapper = mountKeepAliveHost(Ipv6DualStackView);
    await flushPromises();

    const wrapper = hostWrapper.findComponent(Ipv6DualStackView);
    const tabs = wrapper.findAll(SEL_NAV_TAB);
    const postSpy = vi.spyOn(http, 'post');
    const patchSpy = vi.spyOn(http, M_PATCH);
    const delSpy = vi.spyOn(http, M_DELETE);

    // 1. Direcciones IPv6: crear (checkboxes + cancel + catch + 202) + editar (todos v-model + cancel + catch + 202 + 200)
    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    const v6Chks = wrapper.findAll(SEL_MODAL_CHK);
    await v6Chks[0].setValue(false);
    await v6Chks[1].setValue(true);
    postSpy
      .mockRejectedValueOnce({ detail: 'Err crear v6' })
      .mockResolvedValueOnce(mcRes('V6 Addr 202'));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err crear v6');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('V6 Addr 202');

    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find('#edit-v6-addr').setValue('2001:db8:acad::2/64');
    await wrapper.find('#edit-v6-iface').setValue('ether3');
    await wrapper.find(SEL_MODAL_CHK).setValue(false);
    await wrapper.find('#edit-v6-comment').setValue('SLAAC Off');
    patchSpy
      .mockRejectedValueOnce({ detail: 'Err edit v6' })
      .mockResolvedValueOnce(mcRes('Edit V6 Addr 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err edit v6');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Edit V6 Addr 202');
    expect(patchSpy).toHaveBeenLastCalledWith(
      `${URL_V6_ADDR}/*v6_1`,
      expect.objectContaining({ comment: 'SLAAC Off', advertise: false }),
    );
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).exists()).toBe(true);

    delSpy
      .mockRejectedValueOnce({ detail: 'Err del v6' })
      .mockResolvedValueOnce(mcRes('Del V6 Addr 202'));
    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err del v6');
    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Del V6 Addr 202');

    // 2. DHCPv6 Client: crear cancel/catch/202 + editar + delete catch/202
    await tabs[1].trigger(EV_CLICK);
    await flushPromises();
    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    postSpy
      .mockRejectedValueOnce({ detail: 'Err crear v6 cli' })
      .mockResolvedValueOnce(mcRes('V6 Cli 202'));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err crear v6 cli');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('V6 Cli 202');

    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find('#edit-v6-cli-iface').setValue('ether2');
    await wrapper.find('#edit-v6-cli-pool').setValue('pool-v6-wan2');
    await wrapper.find('#edit-v6-cli-len').setValue(56);
    patchSpy
      .mockRejectedValueOnce({ detail: 'Err edit v6 cli' })
      .mockResolvedValueOnce(mcRes('Edit V6 Cli 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err edit v6 cli');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Edit V6 Cli 202');
    expect(patchSpy).toHaveBeenLastCalledWith(
      `${URL_V6_CLI}/*v6_c1`,
      expect.objectContaining({ pool_prefix_length: 56 }),
    );
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).exists()).toBe(true);

    delSpy
      .mockRejectedValueOnce({ detail: 'Err del v6 cli' })
      .mockResolvedValueOnce(mcRes('Del V6 Cli 202'));
    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err del v6 cli');
    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Del V6 Cli 202');

    // 3. DHCPv6 Server: crear cancel/catch/202 + editar + delete catch/202
    await tabs[2].trigger(EV_CLICK);
    await flushPromises();
    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    postSpy
      .mockRejectedValueOnce({ detail: 'Err crear v6 srv' })
      .mockResolvedValueOnce(mcRes('V6 Srv 202'));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err crear v6 srv');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('V6 Srv 202');

    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find('#edit-v6-srv-name').setValue('dhcp6-corp');
    await wrapper.find('#edit-v6-srv-iface').setValue('vlan20');
    await wrapper.find('#edit-v6-srv-pool').setValue('pool-v6-corp');
    patchSpy
      .mockRejectedValueOnce({ detail: 'Err edit v6 srv' })
      .mockResolvedValueOnce(mcRes('Edit V6 Srv 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err edit v6 srv');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Edit V6 Srv 202');
    expect(patchSpy).toHaveBeenLastCalledWith(
      `${URL_V6_SRV}/*v6_s1`,
      expect.objectContaining({ name: 'dhcp6-corp' }),
    );
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).exists()).toBe(true);

    delSpy
      .mockRejectedValueOnce({ detail: 'Err del v6 srv' })
      .mockResolvedValueOnce(mcRes('Del V6 Srv 202'));
    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err del v6 srv');
    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Del V6 Srv 202');

    // 4. Pools IPv6: crear cancel/catch/202 + editar + delete catch/202
    await tabs[3].trigger(EV_CLICK);
    await flushPromises();
    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    postSpy
      .mockRejectedValueOnce({ detail: 'Err crear v6 pool' })
      .mockResolvedValueOnce(mcRes('V6 Pool 202'));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err crear v6 pool');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('V6 Pool 202');

    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find('#edit-v6-p-name').setValue('pool-v6-edit');
    await wrapper.find('#edit-v6-p-prefix').setValue('2001:db8:f00d::/48');
    await wrapper.find('#edit-v6-p-len').setValue(60);
    patchSpy
      .mockRejectedValueOnce({ detail: 'Err edit v6 pool' })
      .mockResolvedValueOnce(mcRes('Edit V6 Pool 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err edit v6 pool');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Edit V6 Pool 202');
    expect(patchSpy).toHaveBeenLastCalledWith(
      `${URL_V6_POOL}/*v6_p1`,
      expect.objectContaining({ prefix_length: 60 }),
    );
    await wrapper.find(SEL_ROW_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).exists()).toBe(true);

    delSpy
      .mockRejectedValueOnce({ detail: 'Err del v6 pool' })
      .mockResolvedValueOnce(mcRes('Del V6 Pool 202'));
    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Err del v6 pool');
    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Del V6 Pool 202');

    // loadData catch, botón refresh, rosgrid:webfig-refresh, KeepAlive
    getSpy.mockRejectedValueOnce({ detail: 'Fallo carga IPv6' });
    await wrapper.find('#btn-webfig-refresh').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Fallo carga IPv6');

    window.dispatchEvent(new CustomEvent('rosgrid:webfig-refresh'));
    await flushPromises();
    expect(getSpy).toHaveBeenCalled();

    await hostWrapper.find(SEL_TOGGLE_KA).trigger(EV_CLICK);
    await hostWrapper.find(SEL_TOGGLE_KA).trigger(EV_CLICK);
    await flushPromises();
    hostWrapper.unmount();
  });
});
