// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import IpamManagementView from './IpamManagementView.vue';
import { useIpamStore } from '@/stores/useIpamStore';
import { useInventoryStore } from '@/stores/useInventoryStore';
import { useI18n } from '@/composables/useI18n';
import { http } from '@/api/httpClient';

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn() }),
  useRoute: () => ({ params: {}, query: {} }),
}));

const SEL_DIALOG = '[role="alertdialog"]';
const SEL_ACCEPT = '.btn-confirm-accept';
const SEL_CANCEL = '.btn-confirm-cancel';
const SEL_STATUS_BANNER = '.banner--success[role="status"]';
const SEL_ERROR_BANNER = '.banner--error[role="alert"]';
const TAB_BTN_CLS = '.tab-btn';
const BTN_SIMULATE_DHCP = '#btn-simulate-dhcp-subscribers';

const mockSubscriber = {
  id: 'sub-01',
  tenant_id: 't-01',
  router_id: 'r-01',
  customer_name: 'Cliente Demo FTTH',
  endpoint_identifier: 'cli-01',
  service_type: 'DHCP' as const,
  auth_backend: 'LOCAL_SECRET' as const,
  onu_mode: 'ROUTER' as const,
  last_reachability_status: 'ONLINE' as const,
  status: 'ACTIVE' as const,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

describe('IpamManagementView.vue — Centro de Mando IPAM y Gestión de Clientes', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    useI18n().setLocale('es');
    vi.spyOn(http, 'get').mockResolvedValue({ data: [] } as never);
  });

  afterEach(() => {
    useI18n().setLocale('es');
  });

  it('renderiza la cabecera IPAM, métricas KPI y las pestañas operativas', async () => {
    const ipamStore = useIpamStore();
    const invStore = useInventoryStore();

    vi.spyOn(ipamStore, 'fetchVrfs').mockResolvedValue();
    vi.spyOn(ipamStore, 'fetchPrefixes').mockResolvedValue();
    vi.spyOn(ipamStore, 'fetchCustomerServices').mockResolvedValue();
    vi.spyOn(invStore, 'fetchRouters').mockResolvedValue();

    const wrapper = mount(IpamManagementView);
    await flushPromises();

    expect(wrapper.find('[role="region"].ipam-management-view').exists()).toBe(true);
    expect(wrapper.find('.ipam-kpi-grid').exists()).toBe(true);
    expect(wrapper.find('.ipam-tabs-nav').exists()).toBe(true);
  });

  it('permite alternar entre pestañas de Prefijos, Abonados, Sincronización MikroTik y QoS', async () => {
    const ipamStore = useIpamStore();
    const invStore = useInventoryStore();

    vi.spyOn(ipamStore, 'fetchVrfs').mockResolvedValue();
    vi.spyOn(ipamStore, 'fetchPrefixes').mockResolvedValue();
    vi.spyOn(ipamStore, 'fetchCustomerServices').mockResolvedValue();
    vi.spyOn(invStore, 'fetchRouters').mockResolvedValue();

    const wrapper = mount(IpamManagementView);
    await flushPromises();

    const tabs = wrapper.findAll('.tab-btn');
    expect(tabs.length).toBeGreaterThanOrEqual(4);

    // Click en la pestaña de Abonados
    await tabs[1].trigger('click');
    expect(wrapper.find('.subscribers-section').exists()).toBe(true);
    expect(wrapper.find(BTN_SIMULATE_DHCP).exists()).toBe(true);

    // Click en la pestaña de Sincronización MikroTik
    await tabs[2].trigger('click');
    expect(wrapper.find('.sync-section').exists()).toBe(true);

    // Click en la pestaña de Planes de Ancho de Banda (QoS)
    await tabs[3].trigger('click');
    await flushPromises();
    expect(wrapper.find('.bandwidth-section').exists()).toBe(true);
  });

  it('usa RgConfirmModal y banners reactivos en simulate-dhcp, isolate-service y restore-service', async () => {
    const ipamStore = useIpamStore();
    const invStore = useInventoryStore();

    vi.spyOn(ipamStore, 'fetchVrfs').mockResolvedValue();
    vi.spyOn(ipamStore, 'fetchPrefixes').mockResolvedValue();
    vi.spyOn(ipamStore, 'fetchCustomerServices').mockImplementation(async () => {
      ipamStore.customerServices = [mockSubscriber];
    });
    vi.spyOn(invStore, 'fetchRouters').mockResolvedValue();

    const postSpy = vi.spyOn(http, 'post').mockImplementation(async (url: string) => {
      if (url.includes('simulate-from-dhcp')) {
        return {
          data: { total_simulated: 3, subscribers_created: 2, message: 'Simulación DHCP lista' },
        } as never;
      }
      if (url.includes('/isolate')) {
        return {
          data: { status: 'ISOLATED', message: 'Servicio suspendido en RouterOS' },
        } as never;
      }
      return { data: { status: 'ACTIVE', message: 'Servicio restaurado en RouterOS' } } as never;
    });

    const wrapper = mount(IpamManagementView);
    await flushPromises();
    postSpy.mockClear();

    await wrapper.findAll(TAB_BTN_CLS)[1].trigger('click');
    await flushPromises();

    // 1. simulate-dhcp: cancelar no llama POST; aceptar llama POST y muestra banner success
    await wrapper.find(BTN_SIMULATE_DHCP).trigger('click');
    await flushPromises();
    expect(wrapper.find(SEL_DIALOG).exists()).toBe(true);
    expect(postSpy).not.toHaveBeenCalled();

    await wrapper.find(SEL_CANCEL).trigger('click');
    await flushPromises();
    expect(wrapper.find(SEL_DIALOG).exists()).toBe(false);
    expect(postSpy).not.toHaveBeenCalled();

    await wrapper.find(BTN_SIMULATE_DHCP).trigger('click');
    await flushPromises();
    await wrapper.find(SEL_ACCEPT).trigger('click');
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith(
      '/api/v1/subscriber-devices/simulate-from-dhcp?reset_existing=false',
    );
    expect(wrapper.find(SEL_STATUS_BANNER).text()).toContain('Simulación DHCP lista');

    // 2. isolate-service: cancelar no llama POST; aceptar llama POST y muestra banner success
    postSpy.mockClear();
    const isolateBtn = wrapper.find('button[title="Suspender servicio en RouterOS"]');
    await isolateBtn.trigger('click');
    await flushPromises();
    expect(wrapper.find(SEL_DIALOG).exists()).toBe(true);
    await wrapper.find(SEL_CANCEL).trigger('click');
    expect(postSpy).not.toHaveBeenCalled();

    await isolateBtn.trigger('click');
    await flushPromises();
    await wrapper.find(SEL_ACCEPT).trigger('click');
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith('/api/v1/network-services/sub-01/isolate');
    expect(wrapper.find(SEL_STATUS_BANNER).text()).toContain('Servicio suspendido en RouterOS');

    // 3. restore-service: confirmar llama POST y error muestra banner--error
    postSpy.mockClear();
    const restoreBtn = wrapper.find('button[title="Restaurar servicio en RouterOS"]');
    await restoreBtn.trigger('click');
    await flushPromises();
    await wrapper.find(SEL_ACCEPT).trigger('click');
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith('/api/v1/network-services/sub-01/restore');
    expect(wrapper.find(SEL_STATUS_BANNER).text()).toContain('Servicio restaurado en RouterOS');

    postSpy.mockRejectedValueOnce({ detail: 'Fallo al restaurar servicio' });
    await restoreBtn.trigger('click');
    await flushPromises();
    await wrapper.find(SEL_ACCEPT).trigger('click');
    await flushPromises();
    expect(wrapper.find(SEL_ERROR_BANNER).text()).toContain('Fallo al restaurar servicio');
  });

  it('usa RgConfirmModal y banners reactivos al eliminar perfiles QoS (delete-profile) y soporta setLocale("en")', async () => {
    const ipamStore = useIpamStore();
    const invStore = useInventoryStore();

    vi.spyOn(ipamStore, 'fetchVrfs').mockResolvedValue();
    vi.spyOn(ipamStore, 'fetchPrefixes').mockResolvedValue();
    vi.spyOn(ipamStore, 'fetchCustomerServices').mockResolvedValue();
    vi.spyOn(invStore, 'fetchRouters').mockResolvedValue();
    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/api/v1/bandwidth-profiles')) {
        return {
          data: [
            {
              id: 'prof-50m',
              name: 'Plan Fibra 50M',
              rate_down_kbps: 51200,
              rate_up_kbps: 25600,
              queue_type: 'pcq-download-default',
            },
          ],
        } as never;
      }
      return { data: [] } as never;
    });
    const deleteSpy = vi.spyOn(http, 'delete').mockResolvedValue({ data: {} } as never);

    const wrapper = mount(IpamManagementView);
    await flushPromises();

    await wrapper.findAll(TAB_BTN_CLS)[3].trigger('click');
    await flushPromises();

    const delBtn = wrapper.find('button[title="Eliminar perfil"]');
    expect(delBtn.exists()).toBe(true);
    await delBtn.trigger('click');
    await flushPromises();
    expect(wrapper.find(SEL_DIALOG).exists()).toBe(true);

    await wrapper.find(SEL_CANCEL).trigger('click');
    expect(deleteSpy).not.toHaveBeenCalled();

    await delBtn.trigger('click');
    await flushPromises();
    await wrapper.find(SEL_ACCEPT).trigger('click');
    await flushPromises();

    expect(deleteSpy).toHaveBeenCalledWith('/api/v1/bandwidth-profiles/prof-50m');
    expect(wrapper.find(SEL_STATUS_BANNER).text()).toContain('Plan Fibra 50M');

    useI18n().setLocale('en');
    await flushPromises();
    expect(wrapper.find('.view-title').text()).toContain('IPAM Manager & Subscriber Services');
    expect(wrapper.findAll(TAB_BTN_CLS)[3].text()).toContain('Bandwidth Plans (QoS)');
  });

  it('omite pppoe_username cuando service_type es STATIC/DHCP y lo incluye en PPPOE (Contrato 6)', async () => {
    const ipamStore = useIpamStore();
    const invStore = useInventoryStore();
    const ROUTER_IPAM_ID = 'r-ipam-1';

    vi.spyOn(ipamStore, 'fetchVrfs').mockResolvedValue();
    vi.spyOn(ipamStore, 'fetchPrefixes').mockResolvedValue();
    vi.spyOn(ipamStore, 'fetchCustomerServices').mockResolvedValue();
    vi.spyOn(invStore, 'fetchRouters').mockImplementation(async () => {
      invStore.routers = [
        {
          id: ROUTER_IPAM_ID,
          tenant_id: 't-1',
          display_name: 'Core-1',
          ip_address: '10.0.0.1',
          network_role: 'BNG',
          is_reachable: true,
        } as never,
      ];
    });
    const createSubSpy = vi
      .spyOn(ipamStore, 'createCustomerService')
      .mockResolvedValue({} as never);

    const wrapper = mount(IpamManagementView);
    await flushPromises();

    await wrapper.findAll(TAB_BTN_CLS)[1].trigger('click');
    const regBtn = wrapper.findAll('button').find((b) => b.text().includes('Registrar'));
    expect(regBtn).toBeDefined();
    await regBtn!.trigger('click');
    await flushPromises();

    // 1. STATIC sin pppoe_username
    await wrapper.find('#sub-r').setValue(ROUTER_IPAM_ID);
    await wrapper.find('#sub-name').setValue('Cliente Estatico');
    await wrapper.find('#sub-type').setValue('STATIC');
    await wrapper.find('#sub-ipv4').setValue('10.10.10.50');
    await wrapper.find('form.modal-body').trigger('submit');
    await flushPromises();

    expect(createSubSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        service_type: 'STATIC',
        customer_name: 'Cliente Estatico',
        endpoint_identifier: undefined,
        pppoe_username: undefined,
      }),
    );

    // 2. PPPOE con pppoe_username real
    createSubSpy.mockClear();
    await regBtn!.trigger('click');
    await flushPromises();
    await wrapper.find('#sub-r').setValue(ROUTER_IPAM_ID);
    await wrapper.find('#sub-name').setValue('Cliente PPPoE');
    await wrapper.find('#sub-type').setValue('PPPOE');
    await wrapper.find('#sub-user').setValue('  usr_pppoe_01  ');
    await wrapper.find('form.modal-body').trigger('submit');
    await flushPromises();

    expect(createSubSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        service_type: 'PPPOE',
        endpoint_identifier: 'usr_pppoe_01',
        pppoe_username: 'usr_pppoe_01',
      }),
    );
  });

  it('inicializa router_id en openNewSubscriberModal y omite endpoint_identifier con espacios al emparejar STATIC/DHCP', async () => {
    const ipamStore = useIpamStore();
    const invStore = useInventoryStore();
    const SUB_SPACE_ID = 'sub-space-01';

    vi.spyOn(ipamStore, 'fetchVrfs').mockResolvedValue();
    vi.spyOn(ipamStore, 'fetchPrefixes').mockResolvedValue();
    vi.spyOn(ipamStore, 'fetchCustomerServices').mockImplementation(async () => {
      ipamStore.customerServices = [
        {
          ...mockSubscriber,
          id: SUB_SPACE_ID,
          customer_name: 'E2E Real Static 999',
          endpoint_identifier: 'E2E Real Static 999',
          service_type: 'STATIC',
        },
      ];
    });
    vi.spyOn(invStore, 'fetchRouters').mockResolvedValue();
    vi.spyOn(ipamStore, 'fetchSubscriberLiveCandidates').mockResolvedValue({
      device_id: SUB_SPACE_ID,
      router_id: 'r-init-1',
      router_name: 'Core-Init',
      auto_switched_bng: false,
      dhcp_leases: [],
      pppoe_sessions: [],
      ipam_addresses: [],
    });
    const pairSpy = vi
      .spyOn(ipamStore, 'pairSubscriberNetwork')
      .mockResolvedValue({ ...mockSubscriber, id: SUB_SPACE_ID });

    const wrapper = mount(IpamManagementView);
    await flushPromises();

    // Poblar routers después del mount para validar fallback en openNewSubscriberModal()
    invStore.routers = [
      {
        id: 'r-init-1',
        tenant_id: 't-1',
        display_name: 'Core-Init',
        ip_address: '10.0.0.10',
        network_role: 'BNG',
        is_reachable: true,
      } as never,
    ];

    await wrapper.findAll(TAB_BTN_CLS)[1].trigger('click');
    const regBtn = wrapper.findAll('button').find((b) => b.text().includes('Registrar'));
    await regBtn!.trigger('click');
    await flushPromises();

    expect((wrapper.find('#sub-r').element as HTMLSelectElement).value).toBe('r-init-1');
    await wrapper.find('.rg-modal .btn-close').trigger('click');
    await flushPromises();

    await wrapper.find(`#btn-pair-subscriber-${SUB_SPACE_ID}`).trigger('click');
    await flushPromises();
    await wrapper.find('#pair-assigned-ipv4').setValue('10.250.99.88');
    await wrapper.find('#pair-onu-mac').setValue('AA:BB:CC:11:22:33');
    await wrapper.find('#modal-pair-subscriber form').trigger('submit.prevent');
    await flushPromises();

    expect(pairSpy).toHaveBeenCalledWith(
      SUB_SPACE_ID,
      expect.objectContaining({
        service_type: 'STATIC',
        endpoint_identifier: undefined,
        assigned_ipv4: '10.250.99.88',
      }),
    );
  });
});
