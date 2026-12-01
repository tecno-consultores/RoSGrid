// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { defineComponent, h, KeepAlive, ref } from 'vue';
import { mount, flushPromises } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { http, type ApiResponse } from '@/api/httpClient';
import { useI18n } from '@/composables/useI18n';
import RoutingBgpOspfView from './RoutingBgpOspfView.vue';

const EV_CLICK = 'click';
const EV_SUBMIT = 'submit.prevent';

const PEER_1 = 'peer-1';
const IF_ETH1 = 'ether1';
const TBL_WAN2 = 'to_wan2';
const TBL_WAN3 = 'to_wan3';
const AREA_BB = 'backbone';
const IP_REM = '198.51.100.1';
const BFD_200MS = '200ms';
const SEL_BTN = 'button';
const SEL_ROW_ACT = 'tbody tr .actions-col button';

const SEL_SUBTAB = '.btn-subtab';
const SEL_MODAL_FORM = '.modal-window form';
const SEL_MODAL_CANCEL = '.modal-window .btn-outline';
const SEL_HDR_CYAN = '.header-actions .btn-cyan';
const SEL_HDR_OUTLINE = '.header-actions .btn-outline';
const SEL_ROW_EDIT = 'tbody tr .btn-icon';
const SEL_ROW_DEL = 'tbody tr .btn-danger';
const SEL_BTN_ICON = '.btn-icon';
const SEL_BTN_DANGER = '.btn-danger';
const SEL_FILTER_FORM = '.modal-box form';
const SEL_ERR = '.alert-danger';
const SEL_OK = '.alert-success';
const SEL_CONFIRM_ACCEPT = '.btn-confirm-accept';
const SEL_CONFIRM_CANCEL = '.btn-confirm-cancel';

const URL_BASE = '/api/v1/routers/r-01/webfig';
const URL_BGP_CONN = `${URL_BASE}/routing/bgp/connections`;
const URL_ROUTES = `${URL_BASE}/ip/routes`;
const URL_TABLES = `${URL_BASE}/routing/tables`;
const URL_RULES = `${URL_BASE}/routing/rules`;
const URL_FILTERS = `${URL_BASE}/routing/filters/rules`;

vi.mock('vue-router', () => ({
  useRoute: () => ({
    params: { routerId: 'r-01' },
    path: '/routers/r-01/webfig/routing',
    query: {},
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

function mockRoutingGets() {
  return vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
    if (url.includes('/looking-glass/route')) {
      return okRes({ prefix: '1.1.1.0/24', best: true, gateway: '203.0.113.1' });
    }
    if (url.includes('/looking-glass/advertised')) {
      return okRes({ peer: PEER_1, prefixes: ['192.0.2.0/24'] });
    }
    if (url.includes('/bgp/templates')) {
      return okRes([{ '.id': '*bt1', name: 'default-tpl', as: 65000 }]);
    }
    if (url.includes('/bgp/advertisements')) {
      return okRes([{ '.id': '*ba1', dst: '198.51.100.0/24', peer: PEER_1 }]);
    }
    if (url.includes('/ospf/neighbors')) {
      return okRes([
        {
          id: '*on1',
          instance: 'ospf-v2',
          router_id: '10.0.0.1',
          address: '10.0.0.2',
          interface: IF_ETH1,
          state: 'Full',
          priority: 1,
        },
      ]);
    }
    if (url.includes('/ospf/instances')) {
      return okRes([{ '.id': '*oi1', name: 'ospf-v2', 'router-id': '10.0.0.1' }]);
    }
    if (url.includes('/ospf/areas')) {
      return okRes([{ '.id': '*oa1', name: AREA_BB, 'area-id': '0.0.0.0' }]);
    }
    if (url.includes('/ospf/interface-templates')) {
      return okRes([{ '.id': '*oit1', interfaces: IF_ETH1, area: AREA_BB }]);
    }
    if (url.includes('/ip/routes')) {
      return okRes([
        {
          '.id': '*r1',
          'dst-address': '10.100.0.0/16',
          gateway: '192.168.1.1',
          distance: 1,
          'routing-table': 'main',
          'check-gateway': 'ping',
          comment: 'WAN1',
          active: true,
          disabled: false,
        },
      ]);
    }
    if (url.includes('/routing/tables')) {
      return okRes([{ '.id': '*tbl1', name: TBL_WAN2, fib: 'true', disabled: 'false' }]);
    }
    if (url.includes('/routing/rules')) {
      return okRes([
        {
          '.id': '*rul1',
          'src-address': '192.168.88.10/32',
          action: 'lookup-only-in-table',
          table: TBL_WAN2,
          comment: 'VIP',
        },
      ]);
    }
    if (url.includes('/routing/filters/rules')) {
      return okRes([
        { '.id': '*flt1', chain: 'bgp-in', rule: 'accept;', disabled: false },
        { '.id': '*flt2', chain: 'bgp-out', rule: 'reject;', disabled: true },
      ]);
    }
    if (url.includes('/routing/bfd/sessions')) {
      return okRes([
        {
          '.id': '*bfd1',
          address: IP_REM,
          interface: IF_ETH1,
          state: 'up',
          'tx-interval': BFD_200MS,
          'rx-interval': BFD_200MS,
          multiplier: 3,
        },
        { id: '*bfd2', 'dest-address': '198.51.100.2', state: 'down' },
      ]);
    }
    return okRes([
      {
        id: '*bgp1',
        name: PEER_1,
        remote_address: IP_REM,
        remote_as: 65001,
        state: 'established',
        prefixes_received: 12,
        uptime: '2d',
        disabled: false,
      },
    ]);
  });
}

describe('RoutingBgpOspfView.vue — Cobertura completa CRUD, LG, Filters, BFD, 202 y Catch', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    useI18n().setLocale('es');
  });

  afterEach(() => {
    useI18n().setLocale('es');
  });

  it('cubre BGP Looking Glass, edición/eliminación BGP, OSPF y filtros/BFD', async () => {
    const getSpy = mockRoutingGets();
    const wrapper = mount(RoutingBgpOspfView);
    await flushPromises();

    expect(wrapper.text()).toContain('default-tpl');
    expect(wrapper.text()).toContain('198.51.100.0/24');

    // BGP Looking Glass: route (éxito + error) y advertised (éxito + error)
    const lgPanel = wrapper.find('.looking-glass-panel');
    await lgPanel.find('input').setValue('8.8.8.0/24');
    await lgPanel.findAll(SEL_BTN)[2].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.text()).toContain('203.0.113.1');

    getSpy.mockRejectedValueOnce({ detail: 'LG route error' });
    await lgPanel.findAll(SEL_BTN)[2].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('LG route error');

    await lgPanel.findAll(SEL_BTN)[1].trigger(EV_CLICK);
    await lgPanel.find('input').setValue(PEER_1);
    await lgPanel.findAll(SEL_BTN)[2].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.text()).toContain('192.0.2.0/24');

    getSpy.mockRejectedValueOnce({ detail: 'LG adv error' });
    await lgPanel.findAll(SEL_BTN)[2].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('LG adv error');

    // Crear BGP: cancel + catch + 202
    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    expect(wrapper.find(SEL_MODAL_FORM).exists()).toBe(false);

    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    const postSpy = vi
      .spyOn(http, 'post')
      .mockRejectedValueOnce({ detail: 'Error creando BGP' })
      .mockResolvedValueOnce(mcRes('BGP 202'));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error creando BGP');

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('BGP 202');

    // Editar BGP: cancel + v-model + catch + 202 + 200
    await wrapper.find(SEL_ROW_EDIT).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);

    await wrapper.find(SEL_ROW_EDIT).trigger(EV_CLICK);
    await wrapper.find('#edit-bgp-rem-ip').setValue('203.0.113.5');
    await wrapper.find('#edit-bgp-rem-as').setValue(65200);

    const patchSpy = vi
      .spyOn(http, 'patch')
      .mockRejectedValueOnce({ detail: 'Error editando BGP' })
      .mockResolvedValueOnce(mcRes('Edit BGP 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error editando BGP');

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Edit BGP 202');
    expect(patchSpy).toHaveBeenLastCalledWith(
      `${URL_BGP_CONN}/*bgp1`,
      expect.objectContaining({ remote_as: 65200 }),
    );

    await wrapper.find(SEL_ROW_EDIT).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).exists()).toBe(true);

    // Eliminar BGP: cancel + catch + 202 + 200
    const delSpy = vi
      .spyOn(http, 'delete')
      .mockRejectedValueOnce({ detail: 'Error borrando BGP' })
      .mockResolvedValueOnce(mcRes('Del BGP 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));

    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_CANCEL).trigger(EV_CLICK);
    expect(delSpy).not.toHaveBeenCalled();

    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error borrando BGP');

    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Del BGP 202');

    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(delSpy).toHaveBeenLastCalledWith(`${URL_BGP_CONN}/*bgp1`);

    // OSPF + Filters + BFD
    const subtabs = wrapper.findAll(SEL_SUBTAB);
    await subtabs[1].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.text()).toContain('ospf-v2');
    expect(wrapper.text()).toContain(AREA_BB);

    await subtabs[4].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.text()).toContain('bgp-in');
    expect(wrapper.text()).toContain('bgp-out');

    // Crear Filter Rule: btn-close, cancel, v-model, catch, 202, 200
    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    await wrapper.find('.modal-box .btn-close').trigger(EV_CLICK);
    expect(wrapper.find('.modal-box').exists()).toBe(false);

    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    await wrapper.find('.modal-box .btn-outline').trigger(EV_CLICK);

    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    await wrapper.find('#filter-chain').setValue('ospf-in');
    await wrapper.find('#filter-rule').setValue('if (dst in 10.0.0.0/8) { accept; }');

    postSpy
      .mockRejectedValueOnce({ detail: 'Error creando filtro' })
      .mockResolvedValueOnce(mcRes('Filter 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));

    await wrapper.find(SEL_FILTER_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error creando filtro');

    await wrapper.find(SEL_FILTER_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Filter 202');

    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_FILTER_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(postSpy).toHaveBeenLastCalledWith(
      URL_FILTERS,
      expect.objectContaining({ chain: 'ospf-in' }),
    );

    // Borrar Filter Rule: cancel + catch + 202 + 200
    delSpy
      .mockRejectedValueOnce({ detail: 'Error borrando filtro' })
      .mockResolvedValueOnce(mcRes('Del Filter 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));

    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_CANCEL).trigger(EV_CLICK);

    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error borrando filtro');

    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Del Filter 202');

    await wrapper.find(SEL_ROW_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(delSpy).toHaveBeenLastCalledWith(`${URL_FILTERS}/*flt1`);

    // BFD
    await subtabs[5].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.text()).toContain(IP_REM);
    expect(wrapper.text()).toContain(BFD_200MS);

    wrapper.unmount();
  });

  it('cubre edición/eliminación de Rutas, Tablas FIB, Reglas PBR, catch y KeepAlive', async () => {
    const getSpy = mockRoutingGets();
    const HostComp = defineComponent({
      setup() {
        const show = ref(true);
        return () =>
          h('div', [
            h('button', { class: 'toggle-ka', onClick: () => (show.value = !show.value) }),
            h(KeepAlive, () => (show.value ? h(RoutingBgpOspfView) : null)),
          ]);
      },
    });
    const hostWrapper = mount(HostComp);
    await flushPromises();

    const wrapper = hostWrapper.findComponent(RoutingBgpOspfView);
    const subtabs = wrapper.findAll(SEL_SUBTAB);

    // Tab Routes
    await subtabs[2].trigger(EV_CLICK);
    await flushPromises();

    // Crear Ruta cancel + catch + 202
    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);

    const postSpy = vi
      .spyOn(http, 'post')
      .mockRejectedValueOnce({ detail: 'Error creando ruta' })
      .mockResolvedValueOnce(mcRes('Route 202'));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error creando ruta');

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Route 202');

    // Editar Ruta: cancel + v-model + catch + 202 + 200
    await wrapper.find(SEL_ROW_EDIT).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_ROW_EDIT).trigger(EV_CLICK);
    await wrapper.find('#edit-route-gw').setValue('192.168.2.1');
    await wrapper.find('#edit-route-dist').setValue(5);
    await wrapper.find('#edit-route-check').setValue('arp');
    await wrapper.find('#edit-route-table').setValue(TBL_WAN2);
    await wrapper.find('#edit-route-comm').setValue('Ruta Bkp');

    const patchSpy = vi
      .spyOn(http, 'patch')
      .mockRejectedValueOnce({ detail: 'Error editando ruta' })
      .mockResolvedValueOnce(mcRes('Edit Route 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error editando ruta');

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Edit Route 202');
    expect(patchSpy).toHaveBeenLastCalledWith(
      `${URL_ROUTES}/*r1`,
      expect.objectContaining({ gateway: '192.168.2.1', distance: 5 }),
    );

    await wrapper.find(SEL_ROW_EDIT).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).exists()).toBe(true);

    // Toggle & Delete Route errors/202
    patchSpy.mockRejectedValueOnce({ detail: 'Error toggle ruta' });
    await wrapper.findAll(SEL_ROW_ACT)[1].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error toggle ruta');

    const delSpy = vi
      .spyOn(http, 'delete')
      .mockRejectedValueOnce({ detail: 'Error borrando ruta' })
      .mockResolvedValueOnce(mcRes('Del Route 202'));
    await wrapper.findAll(SEL_ROW_ACT)[2].trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error borrando ruta');

    await wrapper.findAll(SEL_ROW_ACT)[2].trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Del Route 202');

    // Tab Policy Routing: Tablas FIB + Reglas PBR
    await subtabs[3].trigger(EV_CLICK);
    await flushPromises();

    // Crear Tabla cancel + catch + 202
    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_HDR_CYAN).trigger(EV_CLICK);
    postSpy
      .mockRejectedValueOnce({ detail: 'Error creando tabla' })
      .mockResolvedValueOnce(mcRes('Table 202'));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error creando tabla');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Table 202');

    // Editar Tabla FIB
    const pbrContainers = () => wrapper.findAll('.pbr-dashboard .table-container');
    await pbrContainers()[0].find(SEL_BTN_ICON).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await pbrContainers()[0].find(SEL_BTN_ICON).trigger(EV_CLICK);
    await wrapper.find('#edit-tbl-name').setValue(TBL_WAN3);
    await wrapper.find('#edit-tbl-comm').setValue('Fibra');

    patchSpy
      .mockRejectedValueOnce({ detail: 'Error editando tabla' })
      .mockResolvedValueOnce(mcRes('Edit Table 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error editando tabla');

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Edit Table 202');
    expect(patchSpy).toHaveBeenLastCalledWith(
      `${URL_TABLES}/*tbl1`,
      expect.objectContaining({ name: TBL_WAN3 }),
    );

    await pbrContainers()[0].find(SEL_BTN_ICON).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).exists()).toBe(true);

    // Eliminar Tabla FIB
    delSpy
      .mockRejectedValueOnce({ detail: 'Error borrando tabla' })
      .mockResolvedValueOnce(mcRes('Del Table 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));
    await pbrContainers()[0].find(SEL_BTN_DANGER).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_CANCEL).trigger(EV_CLICK);
    await pbrContainers()[0].find(SEL_BTN_DANGER).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error borrando tabla');
    await pbrContainers()[0].find(SEL_BTN_DANGER).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Del Table 202');
    await pbrContainers()[0].find(SEL_BTN_DANGER).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(delSpy).toHaveBeenLastCalledWith(`${URL_TABLES}/*tbl1`);

    // Crear Regla PBR cancel + catch + 202
    await wrapper.find(SEL_HDR_OUTLINE).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await wrapper.find(SEL_HDR_OUTLINE).trigger(EV_CLICK);
    postSpy
      .mockRejectedValueOnce({ detail: 'Error creando PBR' })
      .mockResolvedValueOnce(mcRes('Rule 202'));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error creando PBR');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Rule 202');

    // Editar Regla PBR
    await pbrContainers()[1].find(SEL_BTN_ICON).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CANCEL).trigger(EV_CLICK);
    await pbrContainers()[1].find(SEL_BTN_ICON).trigger(EV_CLICK);
    await wrapper.find('#edit-rul-src').setValue('192.168.88.20/32');
    await wrapper.find('#edit-rul-tbl').setValue(TBL_WAN3);

    patchSpy
      .mockRejectedValueOnce({ detail: 'Error editando PBR' })
      .mockResolvedValueOnce(mcRes('Edit PBR 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error editando PBR');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Edit PBR 202');
    expect(patchSpy).toHaveBeenLastCalledWith(
      `${URL_RULES}/*rul1`,
      expect.objectContaining({ table: TBL_WAN3 }),
    );
    await pbrContainers()[1].find(SEL_BTN_ICON).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).exists()).toBe(true);

    // Eliminar Regla PBR
    delSpy
      .mockRejectedValueOnce({ detail: 'Error borrando PBR' })
      .mockResolvedValueOnce(mcRes('Del PBR 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));
    await pbrContainers()[1].find(SEL_BTN_DANGER).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_CANCEL).trigger(EV_CLICK);
    await pbrContainers()[1].find(SEL_BTN_DANGER).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error borrando PBR');
    await pbrContainers()[1].find(SEL_BTN_DANGER).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Del PBR 202');
    await pbrContainers()[1].find(SEL_BTN_DANGER).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(delSpy).toHaveBeenLastCalledWith(`${URL_RULES}/*rul1`);

    // Refresh + loadRoutingData catch + KeepAlive
    getSpy.mockRejectedValueOnce({ detail: 'Fallo carga routing' });
    await wrapper.find('#btn-webfig-refresh').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Fallo carga routing');

    window.dispatchEvent(new CustomEvent('rosgrid:webfig-refresh'));
    await flushPromises();
    expect(getSpy).toHaveBeenCalled();

    await hostWrapper.find('.toggle-ka').trigger(EV_CLICK);
    await hostWrapper.find('.toggle-ka').trigger(EV_CLICK);
    await flushPromises();
    hostWrapper.unmount();
  });
});
