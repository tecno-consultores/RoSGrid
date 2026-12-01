/* eslint-disable sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { mount, flushPromises, type VueWrapper } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { useI18n } from '@/composables/useI18n';
import { http } from '@/api/httpClient';
import IpAddressesAndDhcpView from './IpAddressesAndDhcpView.vue';
import Ipv6DualStackView from './Ipv6DualStackView.vue';

const mockPush = vi.fn();
vi.mock('vue-router', () => ({
  useRoute: () => ({
    params: { routerId: 'r-01' },
    path: '/routers/r-01/webfig/ip',
  }),
  useRouter: () => ({
    push: mockPush,
  }),
}));

async function confirmModal(wrapper: VueWrapper, accept = true) {
  expect(wrapper.find('[role="alertdialog"]').exists()).toBe(true);
  const selector = accept ? '.btn-confirm-accept' : '.btn-confirm-cancel';
  await wrapper.find(selector).trigger('click');
  await flushPromises();
}

describe('WebFig Layer 3: IpAddressesAndDhcpView & Ipv6DualStackView', () => {
  const { setLocale } = useI18n();

  beforeEach(() => {
    setLocale('es');
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    mockPush.mockReset();
  });

  afterEach(() => {
    setLocale('es');
  });

  it('IpAddressesAndDhcpView — gestiona Direcciones IP, Leases, Asistente DHCP y DNS vía DOM', async () => {
    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/ip/addresses')) {
        return {
          status: 200,
          data: [
            {
              id: '*1',
              address: '192.168.88.1/24',
              network: '192.168.88.0',
              interface: 'bridge1',
              disabled: false,
            },
          ],
          headers: new Headers(),
        };
      }
      if (url.includes('/dhcp-server/leases')) {
        return {
          status: 200,
          data: [
            {
              id: '*l1',
              address: '192.168.88.50',
              'mac-address': '00:11:22:33:44:55',
              'host-name': 'laptop-user',
              dynamic: true,
            },
          ],
          headers: new Headers(),
        };
      }
      if (url.includes('/dhcp-servers')) {
        return {
          status: 200,
          data: [
            {
              id: '*s1',
              name: 'dhcp-lan',
              interface: 'bridge1',
              'address-pool': 'pool-lan',
              'lease-time': '12h',
              disabled: false,
            },
          ],
          headers: new Headers(),
        };
      }
      if (url.includes('/dhcp-server/networks')) {
        return {
          status: 200,
          data: [
            {
              id: '*n1',
              address: '192.168.88.0/24',
              gateway: '192.168.88.1',
              'dns-server': '8.8.8.8',
              domain: 'lan.corp',
              'ntp-server': '192.168.88.1',
              comment: 'LAN',
            },
          ],
          headers: new Headers(),
        };
      }
      if (url.includes('/dhcp-clients')) {
        return {
          status: 200,
          data: [
            {
              id: '*c1',
              interface: 'ether1',
              address: '203.0.113.5/24',
              gateway: '203.0.113.1',
              status: 'bound',
              'add-default-route': 'yes',
              'use-peer-dns': true,
              'use-peer-ntp': true,
              'default-route-distance': 1,
            },
          ],
          headers: new Headers(),
        };
      }
      if (url.includes('/pools')) {
        return {
          status: 200,
          data: [{ id: '*p1', name: 'pool-lan', ranges: '192.168.88.10-192.168.88.254' }],
          headers: new Headers(),
        };
      }
      if (url.includes('/dns')) {
        return {
          status: 200,
          data: {
            config: { servers: '8.8.8.8,1.1.1.1', 'allow-remote-requests': 'yes' },
            static_records: [{ id: '*d1', name: 'router.lan', address: '192.168.88.1', ttl: '1d' }],
          },
          headers: new Headers(),
        };
      }
      if (url.includes('/arp')) {
        return {
          status: 200,
          data: [
            {
              id: '*a1',
              address: '192.168.88.50',
              'mac-address': '00:11:22:33:44:55',
              interface: 'bridge1',
              dynamic: true,
            },
          ],
          headers: new Headers(),
        };
      }
      return { status: 200, data: [], headers: new Headers() };
    });

    const postSpy = vi.spyOn(http, 'post').mockResolvedValue({
      status: 200,
      data: { ret: '*1' },
      headers: new Headers(),
    });
    const patchSpy = vi.spyOn(http, 'patch').mockResolvedValue({
      status: 200,
      data: { status: 'ok' },
      headers: new Headers(),
    });
    const deleteSpy = vi.spyOn(http, 'delete').mockResolvedValue({
      status: 200,
      data: {},
      headers: new Headers(),
    });

    const wrapper = mount(IpAddressesAndDhcpView);
    await flushPromises();

    expect(wrapper.text()).toContain('192.168.88.1/24');

    // 1. Asignar Dirección IP vía modal y formulario DOM
    await wrapper.find('.header-actions .btn-cyan').trigger('click');
    await wrapper.find('#addr-val').setValue('10.0.0.1/24');
    await wrapper.find('#addr-iface').setValue('ether2');
    await wrapper.find('#addr-comment').setValue('DMZ');
    await wrapper.find('.modal-window form').trigger('submit.prevent');
    await flushPromises();

    expect(postSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/ip/addresses',
      expect.objectContaining({ address: '10.0.0.1/24', interface: 'ether2' }),
    );
    expect(wrapper.find('.alert-success').text()).toContain('10.0.0.1/24');

    // 2. Cancelar y confirmar eliminación de Dirección IP con RgConfirmModal
    const deleteAddrBtn = wrapper.find('tbody tr .actions-col .btn-danger');
    await deleteAddrBtn.trigger('click');
    await confirmModal(wrapper, false);
    expect(deleteSpy).not.toHaveBeenCalled();

    await deleteAddrBtn.trigger('click');
    await confirmModal(wrapper, true);
    expect(deleteSpy).toHaveBeenCalledWith('/api/v1/routers/r-01/webfig/ip/addresses/*1');

    // 3. Conmutar a Servidor DHCP (subpestaña Servidores por defecto)
    const mainTabs = wrapper.findAll('nav.nav-tabs .tab-btn');
    await mainTabs[1].trigger('click');
    await flushPromises();
    expect(mainTabs[1].classes()).toContain('tab-btn--active');

    await wrapper.find('#btn-create-dhcp-server').trigger('click');
    await wrapper.find('#srv-name').setValue('dhcp-wifi');
    await wrapper.find('#srv-iface').setValue('wlan1');
    await wrapper.find('#srv-pool').setValue('pool-wifi');
    await wrapper.find('#srv-lease').setValue('6h');
    await wrapper.find('.modal-window form').trigger('submit.prevent');
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/ip/dhcp-servers',
      expect.objectContaining({ name: 'dhcp-wifi', interface: 'wlan1' }),
    );

    await wrapper.find('tbody tr .actions-col .btn-danger').trigger('click');
    await confirmModal(wrapper, true);
    expect(deleteSpy).toHaveBeenCalledWith('/api/v1/routers/r-01/webfig/ip/dhcp-servers/*s1');

    // Subpestaña Redes DHCP: crear, editar y eliminar
    await wrapper.find('#subtab-dhcp-networks').trigger('click');
    await flushPromises();
    await wrapper.find('#btn-create-dhcp-network').trigger('click');
    await wrapper.find('#net-addr').setValue('10.10.10.0/24');
    await wrapper.find('#net-gw').setValue('10.10.10.1');
    await wrapper.find('#net-dns').setValue('8.8.8.8');
    await wrapper.find('.modal-window form').trigger('submit.prevent');
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/ip/dhcp-server/networks',
      expect.objectContaining({ address: '10.10.10.0/24', gateway: '10.10.10.1' }),
    );

    await wrapper.find('tbody tr .actions-col .btn-cyan').trigger('click');
    await wrapper.find('#edit-net-comment').setValue('LAN actualizada');
    await wrapper.find('.modal-window form').trigger('submit.prevent');
    await flushPromises();
    expect(patchSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/ip/dhcp-server/networks/*n1',
      expect.objectContaining({ comment: 'LAN actualizada' }),
    );

    await wrapper.find('tbody tr .actions-col .btn-danger').trigger('click');
    await confirmModal(wrapper, true);
    expect(deleteSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/ip/dhcp-server/networks/*n1',
    );

    // Subpestaña Concesiones (Leases): make-static y delete
    await wrapper.find('#subtab-dhcp-leases').trigger('click');
    await flushPromises();
    const leaseBtns = wrapper.findAll('tbody tr .actions-col button');
    await leaseBtns[1].trigger('click');
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/ip/dhcp-server/leases/*l1/make-static',
    );

    await leaseBtns[2].trigger('click');
    await confirmModal(wrapper, true);
    expect(deleteSpy).toHaveBeenCalledWith('/api/v1/routers/r-01/webfig/ip/dhcp-server/leases/*l1');

    // Asistente DHCP Setup Completo vía botón #btn-dhcp-wizard
    await wrapper.find('#btn-dhcp-wizard').trigger('click');
    await wrapper.find('#wiz-iface').setValue('bridge1');
    await wrapper.find('#wiz-net').setValue('192.168.99.0/24');
    await wrapper.find('#wiz-gw').setValue('192.168.99.1');
    await wrapper.find('#wiz-pool').setValue('192.168.99.10-192.168.99.200');
    await wrapper.find('#wiz-dns').setValue('8.8.8.8,1.1.1.1');
    await wrapper.find('.modal-window form').trigger('submit.prevent');
    await flushPromises();
    expect(wrapper.find('.alert-success').text()).toContain('bridge1');

    // 4. Clientes DHCP WAN: crear, editar, renovar, liberar, eliminar
    await mainTabs[2].trigger('click');
    await flushPromises();
    await wrapper.find('.header-actions .btn-cyan').trigger('click');
    await wrapper.find('#cli-iface').setValue('ether3');
    await wrapper.find('.modal-window form').trigger('submit.prevent');
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/ip/dhcp-clients',
      expect.objectContaining({ interface: 'ether3' }),
    );

    const cliBtns = wrapper.findAll('tbody tr .actions-col button');
    await cliBtns[0].trigger('click');
    await wrapper.find('#edit-cli-comment').setValue('WAN Fibra');
    await wrapper.find('.modal-window form').trigger('submit.prevent');
    await flushPromises();
    expect(patchSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/ip/dhcp-clients/*c1',
      expect.objectContaining({ comment: 'WAN Fibra' }),
    );

    await cliBtns[1].trigger('click');
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith('/api/v1/routers/r-01/webfig/ip/dhcp-clients/*c1/renew');

    await cliBtns[2].trigger('click');
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith('/api/v1/routers/r-01/webfig/ip/dhcp-clients/*c1/release');

    await cliBtns[3].trigger('click');
    await confirmModal(wrapper, true);
    expect(deleteSpy).toHaveBeenCalledWith('/api/v1/routers/r-01/webfig/ip/dhcp-clients/*c1');

    // 5. Pools IP: crear, editar y eliminar
    await mainTabs[3].trigger('click');
    await flushPromises();
    await wrapper.find('.header-actions .btn-cyan').trigger('click');
    await wrapper.find('#pool-name').setValue('pool-vpn');
    await wrapper.find('#pool-ranges').setValue('172.16.0.10-172.16.0.50');
    await wrapper.find('.modal-window form').trigger('submit.prevent');
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/ip/pools',
      expect.objectContaining({ name: 'pool-vpn' }),
    );

    await wrapper.find('tbody tr .actions-col .btn-cyan').trigger('click');
    await wrapper.find('#edit-pool-next').setValue('pool-fallback');
    await wrapper.find('.modal-window form').trigger('submit.prevent');
    await flushPromises();
    expect(patchSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/ip/pools/*p1',
      expect.objectContaining({ next_pool: 'pool-fallback' }),
    );

    await wrapper.find('tbody tr .actions-col .btn-danger').trigger('click');
    await confirmModal(wrapper, true);
    expect(deleteSpy).toHaveBeenCalledWith('/api/v1/routers/r-01/webfig/ip/pools/*p1');

    // 6. DNS: flush cache, editar settings, crear/editar/eliminar DNS estático
    await mainTabs[4].trigger('click');
    await flushPromises();
    await wrapper.find('.header-actions .btn-warning').trigger('click');
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith('/api/v1/routers/r-01/webfig/ip/dns/flush-cache');

    await wrapper.find('.header-actions .btn-cyan').trigger('click');
    await wrapper.find('#edit-dns-servers').setValue('9.9.9.9,1.1.1.1');
    await wrapper.find('.modal-window form').trigger('submit.prevent');
    await flushPromises();
    expect(patchSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/ip/dns',
      expect.objectContaining({ servers: '9.9.9.9,1.1.1.1' }),
    );

    await wrapper.find('.header-actions .btn-outline').trigger('click');
    await wrapper.find('#dns-static-name').setValue('noc.lan');
    await wrapper.find('#dns-static-addr').setValue('192.168.88.2');
    await wrapper.find('.modal-window form').trigger('submit.prevent');
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/ip/dns/static',
      expect.objectContaining({ name: 'noc.lan', address: '192.168.88.2' }),
    );

    await wrapper.find('tbody tr .actions-col .btn-cyan').trigger('click');
    await wrapper.find('#edit-dns-static-comment').setValue('Actualizado');
    await wrapper.find('.modal-window form').trigger('submit.prevent');
    await flushPromises();
    expect(patchSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/ip/dns/static/*d1',
      expect.objectContaining({ comment: 'Actualizado' }),
    );

    await wrapper.find('tbody tr .actions-col .btn-danger').trigger('click');
    await confirmModal(wrapper, true);
    expect(deleteSpy).toHaveBeenCalledWith('/api/v1/routers/r-01/webfig/ip/dns/static/*d1');

    // 7. ARP: fijar estático desde fila DOM
    await mainTabs[5].trigger('click');
    await flushPromises();
    await wrapper.find('tbody tr .actions-col .btn-cyan').trigger('click');
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/ip/arp',
      expect.objectContaining({
        address: '192.168.88.50',
        mac_address: '00:11:22:33:44:55',
        interface: 'bridge1',
      }),
    );

    wrapper.unmount();
  });

  it('Ipv6DualStackView — gestiona Direcciones IPv6, DHCPv6-PD, Servidores y Vecinos NDP vía DOM', async () => {
    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/ipv6/addresses')) {
        return {
          status: 200,
          data: [
            {
              id: '*v6_1',
              address: '2001:db8:acad::1/64',
              interface: 'bridge1',
              advertise: true,
              'eui-64': false,
              disabled: false,
            },
          ],
          headers: new Headers(),
        };
      }
      if (url.includes('/ipv6/dhcp-clients')) {
        return {
          status: 200,
          data: [
            {
              id: '*v6_c1',
              interface: 'ether1',
              request: 'prefix',
              'pool-name': 'pool-v6-delegated',
              'pool-prefix-length': 64,
              prefix: '2800:bf0:80::/56',
              status: 'bound',
            },
          ],
          headers: new Headers(),
        };
      }
      if (url.includes('/ipv6/dhcp-servers')) {
        return {
          status: 200,
          data: [
            {
              id: '*v6_s1',
              name: 'dhcp6-lan',
              interface: 'bridge1',
              'address-pool': 'pool-v6-delegated',
              'lease-time': '24h',
              disabled: false,
            },
          ],
          headers: new Headers(),
        };
      }
      if (url.includes('/ipv6/pools')) {
        return {
          status: 200,
          data: [
            {
              id: '*v6_p1',
              name: 'pool-v6-static',
              prefix: '2001:db8:cafe::/48',
              'prefix-length': 64,
            },
          ],
          headers: new Headers(),
        };
      }
      if (url.includes('/ipv6/neighbors')) {
        return {
          status: 200,
          data: [
            {
              id: '*neigh1',
              address: 'fe80::1',
              'mac-address': '00:aa:bb:cc:dd:ee',
              interface: 'ether1',
              status: 'reachable',
            },
          ],
          headers: new Headers(),
        };
      }
      if (url.includes('/ipv6/nd')) {
        return {
          status: 200,
          data: [{ id: '*nd1', interface: 'bridge1', 'ra-interval': '3m-10m' }],
          headers: new Headers(),
        };
      }
      return { status: 200, data: [], headers: new Headers() };
    });

    const postSpy = vi.spyOn(http, 'post').mockResolvedValue({
      status: 200,
      data: { ret: '*1' },
      headers: new Headers(),
    });
    const deleteSpy = vi.spyOn(http, 'delete').mockResolvedValue({
      status: 200,
      data: {},
      headers: new Headers(),
    });

    const wrapper = mount(Ipv6DualStackView);
    await flushPromises();

    expect(wrapper.text()).toContain('2001:db8:acad::1/64');

    // 1. Asignar IPv6 vía DOM
    await wrapper.find('.header-actions .btn-cyan').trigger('click');
    await wrapper.find('#v6-addr').setValue('2001:db8:beef::1/64');
    await wrapper.find('#v6-iface').setValue('ether2');
    await wrapper.find('.modal-window form').trigger('submit.prevent');
    await flushPromises();

    expect(postSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/ipv6/addresses',
      expect.objectContaining({ address: '2001:db8:beef::1/64', interface: 'ether2' }),
    );
    expect(wrapper.find('.alert-success').text()).toContain('2001:db8:beef::1/64');

    // 2. Eliminar IPv6 vía RgConfirmModal
    await wrapper.find('tbody tr .actions-col .btn-danger').trigger('click');
    await confirmModal(wrapper, true);
    expect(deleteSpy).toHaveBeenCalledWith('/api/v1/routers/r-01/webfig/ipv6/addresses/*v6_1');

    // 3. DHCPv6 Client & PD
    const v6Tabs = wrapper.findAll('nav.nav-tabs .tab-btn');
    await v6Tabs[1].trigger('click');
    await flushPromises();
    await wrapper.find('.header-actions .btn-cyan').trigger('click');
    await wrapper.find('#v6-cli-iface').setValue('ether2');
    await wrapper.find('#v6-cli-pool').setValue('pool-v6-isp2');
    await wrapper.find('#v6-cli-len').setValue('64');
    await wrapper.find('.modal-window form').trigger('submit.prevent');
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/ipv6/dhcp-clients',
      expect.objectContaining({ interface: 'ether2', pool_name: 'pool-v6-isp2' }),
    );

    await wrapper.find('tbody tr .actions-col .btn-danger').trigger('click');
    await confirmModal(wrapper, true);
    expect(deleteSpy).toHaveBeenCalledWith('/api/v1/routers/r-01/webfig/ipv6/dhcp-clients/*v6_c1');

    // 4. DHCPv6 Server
    await v6Tabs[2].trigger('click');
    await flushPromises();
    await wrapper.find('.header-actions .btn-cyan').trigger('click');
    await wrapper.find('#v6-srv-name').setValue('dhcp6-dmz');
    await wrapper.find('#v6-srv-iface').setValue('ether3');
    await wrapper.find('#v6-srv-pool').setValue('pool-v6-dmz');
    await wrapper.find('.modal-window form').trigger('submit.prevent');
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/ipv6/dhcp-servers',
      expect.objectContaining({ name: 'dhcp6-dmz', interface: 'ether3' }),
    );

    await wrapper.find('tbody tr .actions-col .btn-danger').trigger('click');
    await confirmModal(wrapper, true);
    expect(deleteSpy).toHaveBeenCalledWith('/api/v1/routers/r-01/webfig/ipv6/dhcp-servers/*v6_s1');

    // 5. Pools IPv6
    await v6Tabs[3].trigger('click');
    await flushPromises();
    await wrapper.find('.header-actions .btn-cyan').trigger('click');
    await wrapper.find('#v6-p-name').setValue('pool-v6-new');
    await wrapper.find('#v6-p-prefix').setValue('2001:db8:dead::/48');
    await wrapper.find('#v6-p-len').setValue('64');
    await wrapper.find('.modal-window form').trigger('submit.prevent');
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/ipv6/pools',
      expect.objectContaining({ name: 'pool-v6-new', prefix: '2001:db8:dead::/48' }),
    );

    await wrapper.find('tbody tr .actions-col .btn-danger').trigger('click');
    await confirmModal(wrapper, true);
    expect(deleteSpy).toHaveBeenCalledWith('/api/v1/routers/r-01/webfig/ipv6/pools/*v6_p1');

    // 6. Vecinos NDP
    await v6Tabs[4].trigger('click');
    await flushPromises();
    expect(wrapper.text()).toContain('fe80::1');
    expect(wrapper.text()).toContain('00:aa:bb:cc:dd:ee');

    // 7. Redirección a Firewall IPv6 (Spec 98) mediante botón de cabecera
    await wrapper.find('.header-actions .btn-outline').trigger('click');
    expect(mockPush).toHaveBeenCalledWith('/routers/r-01/webfig/firewall?proto=ipv6');

    wrapper.unmount();
  });

  it('IpAddressesAndDhcpView — abre Servidores DHCP por defecto con carga paralela y permite añadir concesión estática (Spec 97)', async () => {
    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/dhcp-servers')) {
        return {
          status: 200,
          data: [
            {
              '.id': '*1',
              name: 'dhcp-anillo',
              interface: 'bridge-anillo',
              'address-pool': 'pool-pcs',
              'lease-time': '30m',
              disabled: 'false',
            },
            {
              '.id': '*2',
              name: 'dhcp-aps',
              interface: 'vlan20-aps',
              'address-pool': 'pool-aps',
              'lease-time': '30m',
              disabled: 'false',
            },
            {
              '.id': '*3',
              name: 'dhcp-cctv',
              interface: 'vlan30-cctv',
              'address-pool': 'dhcp_pool2',
              'lease-time': '30m',
              comment: 'cctv',
              disabled: 'false',
            },
          ],
          headers: new Headers(),
        };
      }
      if (url.includes('/dhcp-server/networks')) {
        return {
          status: 200,
          data: [
            {
              '.id': '*1',
              address: '192.168.10.0/24',
              gateway: '192.168.10.254',
              'dns-server': '192.168.10.254',
              'ntp-server': '192.168.10.254',
              comment: 'pc',
            },
          ],
          headers: new Headers(),
        };
      }
      if (url.includes('/dhcp-server/leases')) {
        return { status: 200, data: [], headers: new Headers() };
      }
      return { status: 200, data: [], headers: new Headers() };
    });

    const postSpy = vi.spyOn(http, 'post').mockResolvedValue({
      status: 201,
      data: { ret: '*9' },
      headers: new Headers(),
    });

    const wrapper = mount(IpAddressesAndDhcpView);
    await flushPromises();

    await wrapper.findAll('nav.nav-tabs .tab-btn')[1].trigger('click');
    await flushPromises();

    // Por defecto debe abrir la subpestaña 'servers' y mostrar los 3 servidores DHCP de r1
    expect(wrapper.find('#subtab-dhcp-servers').classes()).toContain('subtab-btn--active');
    expect(wrapper.text()).toContain('dhcp-anillo');
    expect(wrapper.text()).toContain('dhcp-aps');
    expect(wrapper.text()).toContain('dhcp-cctv');
    expect(wrapper.text()).toContain('Servidores DHCP (3)');
    expect(wrapper.text()).toContain('Redes & Opciones (1)');

    // Cambiar a Concesiones Activas (Leases) y crear concesión estática vía formulario
    await wrapper.find('#subtab-dhcp-leases').trigger('click');
    await flushPromises();

    const addLeaseBtn = wrapper.find('#btn-create-dhcp-lease');
    expect(addLeaseBtn.exists()).toBe(true);
    await addLeaseBtn.trigger('click');
    await flushPromises();

    await wrapper.find('#new-lease-ip').setValue('192.168.10.50');
    await wrapper.find('#new-lease-mac').setValue('AA:BB:CC:11:22:33');
    await wrapper.find('#new-lease-server').setValue('dhcp-anillo');
    await wrapper.find('#new-lease-rate').setValue('10M/10M');
    await wrapper.find('#new-lease-comment').setValue('Cliente Estático');
    await wrapper.find('.modal-window form').trigger('submit.prevent');
    await flushPromises();

    expect(postSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-01/webfig/ip/dhcp-server/leases',
      expect.objectContaining({
        address: '192.168.10.50',
        mac_address: 'AA:BB:CC:11:22:33',
        server: 'dhcp-anillo',
      }),
    );

    wrapper.unmount();
  });

  it('IpAddressesAndDhcpView — soporta cambio de idioma en tiempo real a inglés (setLocale)', async () => {
    vi.spyOn(http, 'get').mockResolvedValue({ status: 200, data: [], headers: new Headers() });

    const wrapper = mount(IpAddressesAndDhcpView);
    await flushPromises();

    expect(wrapper.find('.view-title').text()).toContain('Módulo IP & Servicios DHCP');

    setLocale('en');
    await flushPromises();

    expect(wrapper.find('.view-title').text()).toContain('IP Module & DHCP Services');
    expect(wrapper.text()).toContain('IP Addresses');
    expect(wrapper.text()).not.toContain('webfig.ip_dhcp.');

    wrapper.unmount();
  });
});
