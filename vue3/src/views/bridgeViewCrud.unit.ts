// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { defineComponent, h, KeepAlive, ref } from 'vue';
import { mount, flushPromises, type VueWrapper } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { http, type ApiResponse } from '@/api/httpClient';
import { useI18n } from '@/composables/useI18n';
import BridgeView from './BridgeView.vue';

const EV_CLICK = 'click';
const EV_SUBMIT = 'submit.prevent';
const M_PATCH = 'patch';
const M_DELETE = 'delete';
const BR_MAIN = 'bridge1';
const BR_ALT = 'bridge2';
const IF_ETH1 = 'ether1';
const IF_ETH2 = 'ether2';
const SEL_MODAL_CHK = '.modal-card input[type="checkbox"]';

const SEL_MODAL_BACKDROP = '.modal-backdrop';
const SEL_MODAL_FORM = 'form.modal-form';
const SEL_BTN_CLOSE = '.btn-close';
const SEL_BTN_CANCEL_MODAL = '.modal-footer .btn-secondary';
const SEL_BTN_PRIMARY_HDR = '.header-actions .btn-primary';
const SEL_ROW_EDIT = 'tbody tr .btn-table-action';
const SEL_ROW_DELETE = 'tbody tr .btn-table-action--delete';
const SEL_ALERT_DIALOG = '[role="alertdialog"]';
const SEL_CONFIRM_ACCEPT = '.btn-confirm-accept';
const SEL_CONFIRM_CANCEL = '.btn-confirm-cancel';
const SEL_BANNER_ERROR = '.banner--error';
const SEL_BANNER_OK = '.banner--success';

const URL_BRIDGE = '/api/v1/routers/r-01/webfig/interfaces/bridge';
const URL_PORTS = '/api/v1/routers/r-01/webfig/interfaces/bridge/ports';
const URL_VLANS = '/api/v1/routers/r-01/webfig/interfaces/bridge/vlans';
const URL_HOSTS = '/api/v1/routers/r-01/webfig/interfaces/bridge/hosts';
const URL_IFACE_VLAN = '/api/v1/routers/r-01/webfig/interfaces/vlan';

vi.mock('vue-router', () => ({
  useRoute: () => ({
    params: { routerId: 'r-01' },
    path: '/routers/r-01/webfig/bridge',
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

function mockBridgeGets() {
  return vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
    if (url.includes('/bridge/ports')) {
      return okRes([
        {
          '.id': '*bp1',
          interface: IF_ETH2,
          bridge: BR_MAIN,
          pvid: 10,
          'frame-types': 'admit-all',
          'ingress-filtering': 'true',
          hw: true,
          trusted: true,
          disabled: false,
          comment: 'Port trunk',
        },
        {
          id: '*bp2',
          interface: 'ether3',
          bridge: BR_MAIN,
          ingress_filtering: false,
          disabled: 'true',
        },
      ]);
    }
    if (url.includes('/bridge/vlans')) {
      return okRes([
        {
          '.id': '*bv1',
          bridge: BR_MAIN,
          'vlan-ids': '10,20',
          tagged: IF_ETH1,
          untagged: IF_ETH2,
          'current-tagged': IF_ETH1,
          'current-untagged': IF_ETH2,
          comment: 'VLAN datos',
          disabled: false,
        },
      ]);
    }
    if (url.includes('/bridge/hosts')) {
      return okRes([
        {
          '.id': '*bh1',
          'mac-address': '00:11:22:33:44:55',
          vid: 10,
          interface: IF_ETH2,
          bridge: BR_MAIN,
          age: '10s',
          dynamic: 'true',
          local: 'false',
        },
      ]);
    }
    return okRes({
      items: [
        {
          '.id': '*b1',
          name: BR_MAIN,
          'mac-address': 'AA:BB:CC:DD:EE:01',
          'vlan-filtering': 'true',
          'protocol-mode': 'rstp',
          mtu: 1500,
          running: true,
          disabled: false,
          comment: 'Core bridge',
        },
        {
          id: '*b2',
          name: BR_ALT,
          vlan_filtering: false,
          disabled: 'true',
        },
      ],
    });
  });
}

async function exerciseModalDismiss(wrapper: VueWrapper, openerSelector: string) {
  await wrapper.find(openerSelector).trigger(EV_CLICK);
  expect(wrapper.find(SEL_MODAL_BACKDROP).exists()).toBe(true);
  await wrapper.find(SEL_BTN_CLOSE).trigger(EV_CLICK);
  expect(wrapper.find(SEL_MODAL_BACKDROP).exists()).toBe(false);

  await wrapper.find(openerSelector).trigger(EV_CLICK);
  await wrapper.find(SEL_BTN_CANCEL_MODAL).trigger(EV_CLICK);
  expect(wrapper.find(SEL_MODAL_BACKDROP).exists()).toBe(false);

  await wrapper.find(openerSelector).trigger(EV_CLICK);
  await wrapper.find(SEL_MODAL_BACKDROP).trigger(EV_CLICK);
  expect(wrapper.find(SEL_MODAL_BACKDROP).exists()).toBe(false);
}

describe('BridgeView.vue — Cobertura completa CRUD, Modales, 202 y Errores', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    useI18n().setLocale('es');
  });

  afterEach(() => {
    useI18n().setLocale('es');
  });

  it('cubre creación, edición, borrado, cierre, catch y 202 en Bridges', async () => {
    mockBridgeGets();
    const wrapper = mount(BridgeView);
    await flushPromises();

    expect(wrapper.text()).toContain(BR_MAIN);
    expect(wrapper.text()).toContain(BR_ALT);

    // Cierre de modal Crear Bridge (btn-close, cancelar, backdrop)
    await exerciseModalDismiss(wrapper, SEL_BTN_PRIMARY_HDR);

    // Crear Bridge: rellenar todos los v-model + error + 202 + éxito
    await wrapper.find(SEL_BTN_PRIMARY_HDR).trigger(EV_CLICK);
    await wrapper.find('#bridge-name').setValue('bridge-lan');
    await wrapper.find('#bridge-protocol').setValue('mstp');
    const createChk = wrapper.find(SEL_MODAL_CHK);
    await createChk.setValue(true);
    await wrapper.find('#bridge-comment').setValue('LAN Principal');

    const postSpy = vi
      .spyOn(http, 'post')
      .mockRejectedValueOnce({ detail: 'Fallo creando bridge' })
      .mockResolvedValueOnce(mcRes('Bridge en Maker-Checker'))
      .mockResolvedValueOnce(okRes({ id: '*b3' }, 201));

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_ERROR).text()).toContain('Fallo creando bridge');

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_OK).text()).toContain('Bridge en Maker-Checker');

    await wrapper.find(SEL_BTN_PRIMARY_HDR).trigger(EV_CLICK);
    await wrapper.find('#bridge-name').setValue('bridge-lan-2');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(postSpy).toHaveBeenLastCalledWith(
      URL_BRIDGE,
      expect.objectContaining({ name: 'bridge-lan-2' }),
    );

    // Editar Bridge: cierre por backdrop, cancelar, btn-close y envío completo
    await exerciseModalDismiss(wrapper, SEL_ROW_EDIT);
    await wrapper.find(SEL_ROW_EDIT).trigger(EV_CLICK);
    await wrapper.find('#edit-bridge-name').setValue('bridge1-edit');
    await wrapper.find('#edit-bridge-protocol').setValue('stp');
    await wrapper.find('#edit-bridge-mtu').setValue(9000);
    const editChks = wrapper.findAll(SEL_MODAL_CHK);
    await editChks[0].setValue(false);
    await editChks[1].setValue(true);
    await wrapper.find('#edit-bridge-comment').setValue('Actualizado');

    const patchSpy = vi
      .spyOn(http, M_PATCH)
      .mockRejectedValueOnce(new Error('Fallo editando bridge'))
      .mockResolvedValueOnce(mcRes('Edición Bridge 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_ERROR).text()).toContain('Fallo editando bridge');

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_OK).text()).toContain('Edición Bridge 202');
    expect(patchSpy).toHaveBeenLastCalledWith(
      `${URL_BRIDGE}/*b1`,
      expect.objectContaining({ mtu: 9000, disabled: true }),
    );

    await wrapper.find(SEL_ROW_EDIT).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_OK).exists()).toBe(true);

    // Eliminar Bridge: cancelar + catch + 202 + éxito
    const delSpy = vi
      .spyOn(http, M_DELETE)
      .mockRejectedValueOnce({ detail: 'No se pudo borrar bridge' })
      .mockResolvedValueOnce(mcRes('Borrado Bridge 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));

    await wrapper.find(SEL_ROW_DELETE).trigger(EV_CLICK);
    expect(wrapper.find(SEL_ALERT_DIALOG).exists()).toBe(true);
    await wrapper.find(SEL_CONFIRM_CANCEL).trigger(EV_CLICK);
    expect(delSpy).not.toHaveBeenCalled();

    await wrapper.find(SEL_ROW_DELETE).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_ERROR).text()).toContain('No se pudo borrar bridge');

    await wrapper.find(SEL_ROW_DELETE).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_OK).text()).toContain('Borrado Bridge 202');

    await wrapper.find(SEL_ROW_DELETE).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(delSpy).toHaveBeenLastCalledWith(`${URL_BRIDGE}/*b1`);

    wrapper.unmount();
  });

  it('cubre CRUD completo, v-model, cierre, errores catch y 202 en pestaña Puertos', async () => {
    mockBridgeGets();
    const wrapper = mount(BridgeView);
    await flushPromises();

    const tabs = wrapper.findAll('.tab-btn');
    await tabs[1].trigger(EV_CLICK);
    await flushPromises();

    // Crear Puerto: dismiss + todos los v-model + error + 202
    await exerciseModalDismiss(wrapper, SEL_BTN_PRIMARY_HDR);
    await wrapper.find(SEL_BTN_PRIMARY_HDR).trigger(EV_CLICK);
    await wrapper.find('#port-iface').setValue('ether4');
    await wrapper.find('#port-bridge').setValue(BR_MAIN);
    await wrapper.find('#port-pvid').setValue(20);
    await wrapper.find('#port-frame-types').setValue('admit-only-vlan-tagged');
    await wrapper.find(SEL_MODAL_CHK).setValue(true);

    const postSpy = vi
      .spyOn(http, 'post')
      .mockRejectedValueOnce({ detail: 'Error agregando puerto' })
      .mockResolvedValueOnce(mcRes('Puerto 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_ERROR).text()).toContain('Error agregando puerto');

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_OK).text()).toContain('Puerto 202');

    await wrapper.find(SEL_BTN_PRIMARY_HDR).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(postSpy).toHaveBeenLastCalledWith(
      URL_PORTS,
      expect.objectContaining({ interface: 'ether4', pvid: 20 }),
    );

    // Editar Puerto: dismiss + todos los v-model + error + 202
    await exerciseModalDismiss(wrapper, SEL_ROW_EDIT);
    await wrapper.find(SEL_ROW_EDIT).trigger(EV_CLICK);
    await wrapper.find('#edit-port-iface').setValue(IF_ETH2);
    await wrapper.find('#edit-port-bridge').setValue(BR_ALT);
    await wrapper.find('#edit-port-pvid').setValue(30);
    await wrapper
      .find('#edit-port-frame-types')
      .setValue('admit-only-untagged-and-priority-tagged');
    await wrapper.find(SEL_MODAL_CHK).setValue(false);
    await wrapper.find('#edit-port-comment').setValue('Puerto access');

    const patchSpy = vi
      .spyOn(http, M_PATCH)
      .mockRejectedValueOnce(new Error('Fallo actualizando puerto'))
      .mockResolvedValueOnce(mcRes('Edit Port 202'));

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_ERROR).text()).toContain('Fallo actualizando puerto');

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(patchSpy).toHaveBeenCalledWith(
      `${URL_PORTS}/*bp1`,
      expect.objectContaining({ pvid: 30, hw: false }),
    );

    // Eliminar Puerto: error + 202
    const delSpy = vi
      .spyOn(http, M_DELETE)
      .mockRejectedValueOnce({ detail: 'Fallo eliminando puerto' })
      .mockResolvedValueOnce(mcRes('Del Port 202'));

    await wrapper.find(SEL_ROW_DELETE).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_ERROR).text()).toContain('Fallo eliminando puerto');

    await wrapper.find(SEL_ROW_DELETE).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(delSpy).toHaveBeenCalledWith(`${URL_PORTS}/*bp1`);
    expect(wrapper.find(SEL_BANNER_OK).text()).toContain('Del Port 202');

    wrapper.unmount();
  });

  it('cubre VLANs, Subinterfaz 802.1Q, Hosts, loadData catch y KeepAlive/refresh', async () => {
    const getSpy = mockBridgeGets();

    const HostComp = defineComponent({
      setup() {
        const show = ref(true);
        return () =>
          h('div', [
            h('button', { class: 'toggle-keepalive', onClick: () => (show.value = !show.value) }),
            h(KeepAlive, () => (show.value ? h(BridgeView) : null)),
          ]);
      },
    });
    const hostWrapper = mount(HostComp);
    await flushPromises();

    const wrapper = hostWrapper.findComponent(BridgeView);
    const tabs = wrapper.findAll('.tab-btn');

    // Pestaña VLANs
    await tabs[2].trigger(EV_CLICK);
    await flushPromises();

    // Crear VLAN: dismiss + v-model + catch + 202 + 200
    await exerciseModalDismiss(wrapper, SEL_BTN_PRIMARY_HDR);
    await wrapper.find(SEL_BTN_PRIMARY_HDR).trigger(EV_CLICK);
    await wrapper.find('#vlan-bridge').setValue(BR_MAIN);
    await wrapper.find('#vlan-ids').setValue('100-110');
    await wrapper.find('#vlan-tagged').setValue(IF_ETH1);
    await wrapper.find('#vlan-untagged').setValue(IF_ETH2);
    await wrapper.find('#vlan-comment').setValue('Trunk clientes');

    const postSpy = vi
      .spyOn(http, 'post')
      .mockRejectedValueOnce({ detail: 'Error creando VLAN' })
      .mockResolvedValueOnce(mcRes('VLAN 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_ERROR).text()).toContain('Error creando VLAN');

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_OK).text()).toContain('VLAN 202');

    await wrapper.find(SEL_BTN_PRIMARY_HDR).trigger(EV_CLICK);
    await wrapper.find('#vlan-ids').setValue('200');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(postSpy).toHaveBeenLastCalledWith(
      URL_VLANS,
      expect.objectContaining({ vlan_ids: '200' }),
    );

    // Editar VLAN: dismiss + v-model + catch + 202 + 200
    await exerciseModalDismiss(wrapper, SEL_ROW_EDIT);
    await wrapper.find(SEL_ROW_EDIT).trigger(EV_CLICK);
    await wrapper.find('#edit-vlan-ids').setValue('10,20,30');
    await wrapper.find('#edit-vlan-tagged').setValue('ether1,sfp1');
    await wrapper.find('#edit-vlan-untagged').setValue('ether3');
    await wrapper.find('#edit-vlan-comment').setValue('VLAN editada');

    const patchSpy = vi
      .spyOn(http, M_PATCH)
      .mockRejectedValueOnce({ detail: 'Error editando VLAN' })
      .mockResolvedValueOnce(mcRes('Edit VLAN 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_ERROR).text()).toContain('Error editando VLAN');

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_OK).text()).toContain('Edit VLAN 202');
    expect(patchSpy).toHaveBeenLastCalledWith(
      `${URL_VLANS}/*bv1`,
      expect.objectContaining({ comment: 'VLAN editada' }),
    );

    await wrapper.find(SEL_ROW_EDIT).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_OK).exists()).toBe(true);

    // Eliminar VLAN: cancel + catch + 202 + 200
    const delSpy = vi
      .spyOn(http, M_DELETE)
      .mockRejectedValueOnce({ detail: 'Error borrando VLAN' })
      .mockResolvedValueOnce(mcRes('Del VLAN 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));

    await wrapper.find(SEL_ROW_DELETE).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_CANCEL).trigger(EV_CLICK);
    expect(delSpy).not.toHaveBeenCalled();

    await wrapper.find(SEL_ROW_DELETE).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_ERROR).text()).toContain('Error borrando VLAN');

    await wrapper.find(SEL_ROW_DELETE).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_OK).text()).toContain('Del VLAN 202');

    await wrapper.find(SEL_ROW_DELETE).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(delSpy).toHaveBeenLastCalledWith(`${URL_VLANS}/*bv1`);

    // Subinterfaz 802.1Q: dismiss + v-model + catch + 202 + 200
    const subIfaceOpener = '.header-actions .btn-secondary';
    await exerciseModalDismiss(wrapper, subIfaceOpener);
    await wrapper.find(subIfaceOpener).trigger(EV_CLICK);
    await wrapper.find('#iface-vlan-name').setValue('vlan300');
    await wrapper.find('#iface-vlan-id').setValue(300);
    await wrapper.find('#iface-vlan-parent').setValue(BR_MAIN);
    await wrapper.find('#iface-vlan-mtu').setValue(1496);
    await wrapper.find('#iface-vlan-comment').setValue('Mgmt');

    postSpy
      .mockRejectedValueOnce({ detail: 'Error subinterfaz VLAN' })
      .mockResolvedValueOnce(mcRes('Iface VLAN 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_ERROR).text()).toContain('Error subinterfaz VLAN');

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_OK).text()).toContain('Iface VLAN 202');
    expect(postSpy).toHaveBeenLastCalledWith(
      URL_IFACE_VLAN,
      expect.objectContaining({ name: 'vlan300', vlan_id: 300 }),
    );

    await wrapper.find(subIfaceOpener).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_OK).exists()).toBe(true);

    // Pestaña Hosts + evento refresh + loadData catch + botón refresh
    await tabs[3].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.text()).toContain('00:11:22:33:44:55');

    getSpy.mockRejectedValueOnce({ detail: 'Fallo carga hosts' });
    await wrapper.find('#btn-webfig-refresh').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_ERROR).text()).toContain('Fallo carga hosts');

    window.dispatchEvent(
      new CustomEvent('rosgrid:webfig-refresh', { detail: { forceRefresh: true } }),
    );
    await flushPromises();
    expect(getSpy).toHaveBeenLastCalledWith(`${URL_HOSTS}?refresh=true`);

    await hostWrapper.find('.toggle-keepalive').trigger(EV_CLICK);
    await hostWrapper.find('.toggle-keepalive').trigger(EV_CLICK);
    await flushPromises();
    hostWrapper.unmount();
  });
});
