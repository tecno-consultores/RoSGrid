// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { defineComponent, h, KeepAlive, ref } from 'vue';
import { mount, flushPromises, type VueWrapper } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { http, type ApiResponse } from '@/api/httpClient';
import { useI18n } from '@/composables/useI18n';
import RgDataTable from '@/components/common/RgDataTable.vue';
import PppAndQueuesView from './PppAndQueuesView.vue';

const EV_CLICK = 'click';
const EV_SUBMIT = 'submit.prevent';
const EV_MOVE_ROW = 'move-row';
const SVC_PPPOE = 'pppoe';
const IP_LOCAL = '10.10.0.1';
const PLAN_50M = 'plan-50m';
const SEL_TREE_DEL = 'table.rg-table tbody tr .btn-row-action--danger';

const SEL_MODAL_BACKDROP = '.modal-backdrop';
const SEL_MODAL_FORM = 'form.modal-form';
const SEL_BTN_CLOSE = '.btn-close';
const SEL_BTN_CANCEL = '.modal-footer .btn-secondary';
const SEL_BTN_PRIMARY_HDR = '.header-actions .btn-primary';
const SEL_SUBTAB = '.btn-subtab';
const SEL_ROW_ACT = 'tbody tr .row-actions-group button';
const SEL_CONFIRM_ACCEPT = '.btn-confirm-accept';
const SEL_CONFIRM_CANCEL = '.btn-confirm-cancel';
const SEL_ERR = '.banner--error';
const SEL_OK = '.banner--success';

const URL_BASE = '/api/v1/routers/r-01/webfig';
const URL_SECRETS = `${URL_BASE}/ppp/secrets`;
const URL_PROFILES = `${URL_BASE}/ppp/profiles`;
const URL_SERVERS = `${URL_BASE}/ppp/pppoe-servers`;
const URL_QUEUES = `${URL_BASE}/queues/simple`;
const URL_TREE = `${URL_BASE}/queues/tree`;

vi.mock('vue-router', () => ({
  useRoute: () => ({
    params: { routerId: 'r-01' },
    path: '/routers/r-01/webfig/ppp',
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

function mockPppGets() {
  return vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
    if (url.includes('/ppp/secrets')) {
      return okRes([
        {
          '.id': '*s1',
          name: 'cli-01',
          service: SVC_PPPOE,
          profile: PLAN_50M,
          'local-address': IP_LOCAL,
          'remote-address': '10.10.0.2',
          'caller-id': 'AA:BB:CC:00:11:22',
          disabled: false,
          comment: 'Residencial',
        },
        {
          id: '*s2',
          name: 'cli-02',
          disabled: 'true',
        },
      ]);
    }
    if (url.includes('/ppp/profiles')) {
      return okRes([
        {
          '.id': '*p1',
          name: PLAN_50M,
          'local-address': IP_LOCAL,
          'remote-address': 'pool-pppoe',
          'rate-limit': '50M/50M',
          'dns-server': '1.1.1.1',
          'only-one': 'yes',
        },
      ]);
    }
    if (url.includes('/ppp/pppoe-servers')) {
      return okRes([
        {
          '.id': '*srv1',
          'service-name': 'pppoe-core',
          interface: 'ether2',
          'default-profile': PLAN_50M,
          'max-mtu': 1492,
          'one-session-per-host': 'yes',
          'keepalive-timeout': 15,
          disabled: false,
        },
        {
          id: '*srv2',
          service_name: 'pppoe-bkp',
          interface: 'ether3',
          one_session_per_host: false,
          keepalive_timeout: 'disabled',
          disabled: true,
        },
      ]);
    }
    if (url.includes('/queues/simple')) {
      return okRes([
        {
          '.id': '*q1',
          name: 'sq-gb',
          target: '10.10.0.2/32',
          max_limit: '50M/50M',
          bytes_in: 2500000000,
          bytes_out: 5000000,
          disabled: false,
        },
        {
          id: '*q2',
          name: 'sq-kb',
          target: '10.10.0.3/32',
          max_limit: '10M/10M',
          bytes_in: 500000,
          bytes_out: 0,
          disabled: true,
        },
      ]);
    }
    if (url.includes('/queues/tree')) {
      return okRes([
        {
          '.id': '*qt1',
          name: 'htb-down',
          parent: 'global',
          'packet-mark': 'pm-http',
          'limit-at': '10M',
          'max-limit': '100M',
          priority: 4,
        },
      ]);
    }
    if (url.includes('/queues/types')) {
      return okRes([{ '.id': '*qtp1', name: 'pcq-down', kind: 'pcq' }]);
    }
    return okRes([
      {
        '.id': '*a1',
        name: 'user-active',
        service: SVC_PPPOE,
        address: '10.10.0.2',
        uptime: '1h',
        'caller-id': 'AA:BB:CC:00:11:22',
      },
    ]);
  });
}

async function exerciseModalDismiss(wrapper: VueWrapper, openerSelector: string) {
  await wrapper.find(openerSelector).trigger(EV_CLICK);
  expect(wrapper.find(SEL_MODAL_BACKDROP).exists()).toBe(true);
  await wrapper.find(SEL_BTN_CLOSE).trigger(EV_CLICK);
  expect(wrapper.find(SEL_MODAL_BACKDROP).exists()).toBe(false);

  await wrapper.find(openerSelector).trigger(EV_CLICK);
  await wrapper.find(SEL_BTN_CANCEL).trigger(EV_CLICK);
  expect(wrapper.find(SEL_MODAL_BACKDROP).exists()).toBe(false);

  await wrapper.find(openerSelector).trigger(EV_CLICK);
  await wrapper.find(SEL_MODAL_BACKDROP).trigger(EV_CLICK);
  expect(wrapper.find(SEL_MODAL_BACKDROP).exists()).toBe(false);
}

describe('PppAndQueuesView.vue — Cobertura completa CRUD y Queues', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    useI18n().setLocale('es');
  });

  afterEach(() => {
    useI18n().setLocale('es');
  });

  it('cubre creación, edición, toggle, borrado, catch y 202 en Secretos y Perfiles', async () => {
    mockPppGets();
    const wrapper = mount(PppAndQueuesView);
    await flushPromises();

    const subtabs = wrapper.findAll(SEL_SUBTAB);
    await subtabs[1].trigger(EV_CLICK);
    await flushPromises();

    // Crear Secreto: dismiss + v-model + catch + 202 + 200
    await exerciseModalDismiss(wrapper, SEL_BTN_PRIMARY_HDR);
    await wrapper.find(SEL_BTN_PRIMARY_HDR).trigger(EV_CLICK);
    await wrapper.find('#sec-name').setValue('cli-nuevo');
    await wrapper.find('#sec-pwd').setValue('Secret123!');
    await wrapper.find('#sec-svc').setValue(SVC_PPPOE);
    await wrapper.find('#sec-prof').setValue(PLAN_50M);
    await wrapper.find('#sec-local').setValue(IP_LOCAL);
    await wrapper.find('#sec-remote').setValue('10.10.0.99');
    await wrapper.find('#sec-caller-id').setValue('11:22:33:44:55:66');

    const postSpy = vi
      .spyOn(http, 'post')
      .mockRejectedValueOnce({ detail: 'Error creando secreto' })
      .mockResolvedValueOnce(mcRes('Secreto 202'))
      .mockResolvedValueOnce(okRes({ id: '*s3' }, 201));

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error creando secreto');

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Secreto 202');

    await wrapper.find(SEL_BTN_PRIMARY_HDR).trigger(EV_CLICK);
    await wrapper.find('#sec-name').setValue('cli-ok');
    await wrapper.find('#sec-pwd').setValue('Pass123!');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(postSpy).toHaveBeenLastCalledWith(
      URL_SECRETS,
      expect.objectContaining({ name: 'cli-ok' }),
    );

    // Editar Secreto: dismiss + todos los v-model + password no vacío + catch + 202
    const editBtn = () => wrapper.findAll(SEL_ROW_ACT)[0];
    await exerciseModalDismiss(wrapper, SEL_ROW_ACT);
    await editBtn().trigger(EV_CLICK);
    await wrapper.find('#edit-sec-name').setValue('cli-01-edit');
    await wrapper.find('#edit-sec-pwd').setValue('NewPwd99');
    await wrapper.find('#edit-sec-svc').setValue('l2tp');
    await wrapper.find('#edit-sec-prof').setValue('plan-100m');
    await wrapper.find('#edit-sec-local').setValue('10.20.0.1');
    await wrapper.find('#edit-sec-remote').setValue('10.20.0.2');
    await wrapper.find('#edit-sec-caller-id').setValue('AA:AA:AA:AA:AA:AA');
    await wrapper.find('#edit-sec-comment').setValue('Editado');

    const patchSpy = vi
      .spyOn(http, 'patch')
      .mockRejectedValueOnce({ detail: 'Error editando secreto' })
      .mockResolvedValueOnce(mcRes('Edit Secreto 202'));

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error editando secreto');

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(patchSpy).toHaveBeenCalledWith(
      `${URL_SECRETS}/*s1`,
      expect.objectContaining({ password: 'NewPwd99', service: 'l2tp' }),
    );

    // Toggle & Delete Secreto catch + 202
    patchSpy
      .mockRejectedValueOnce({ detail: 'Error toggle secreto' })
      .mockResolvedValueOnce(mcRes('Toggle Secreto 202'));
    await wrapper.findAll(SEL_ROW_ACT)[1].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error toggle secreto');

    await wrapper.findAll(SEL_ROW_ACT)[1].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Toggle Secreto 202');

    const delSpy = vi
      .spyOn(http, 'delete')
      .mockRejectedValueOnce({ detail: 'Error borrando secreto' })
      .mockResolvedValueOnce(mcRes('Del Secreto 202'));
    await wrapper.findAll(SEL_ROW_ACT)[2].trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_CANCEL).trigger(EV_CLICK);
    expect(delSpy).not.toHaveBeenCalled();

    await wrapper.findAll(SEL_ROW_ACT)[2].trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error borrando secreto');

    await wrapper.findAll(SEL_ROW_ACT)[2].trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Del Secreto 202');

    // Pestaña Perfiles PPP: crear, editar, borrar
    await subtabs[2].trigger(EV_CLICK);
    await flushPromises();

    await exerciseModalDismiss(wrapper, SEL_BTN_PRIMARY_HDR);
    await wrapper.find(SEL_BTN_PRIMARY_HDR).trigger(EV_CLICK);
    await wrapper.find('#prof-name').setValue('plan-200m');
    await wrapper.find('#prof-rate').setValue('200M/200M');
    await wrapper.find('#prof-dns').setValue('9.9.9.9');
    await wrapper.find('#prof-only-one').setValue('default');

    postSpy
      .mockRejectedValueOnce({ detail: 'Error creando perfil' })
      .mockResolvedValueOnce(mcRes('Perfil 202'))
      .mockResolvedValueOnce(okRes({ id: '*p2' }));

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error creando perfil');

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Perfil 202');

    await wrapper.find(SEL_BTN_PRIMARY_HDR).trigger(EV_CLICK);
    await wrapper.find('#prof-name').setValue('plan-300m');
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(postSpy).toHaveBeenLastCalledWith(
      URL_PROFILES,
      expect.objectContaining({ name: 'plan-300m' }),
    );

    await exerciseModalDismiss(wrapper, SEL_ROW_ACT);
    await wrapper.findAll(SEL_ROW_ACT)[0].trigger(EV_CLICK);
    await wrapper.find('#edit-prof-name').setValue('plan-50m-v2');
    await wrapper.find('#edit-prof-local').setValue('10.30.0.1');
    await wrapper.find('#edit-prof-remote').setValue('pool-v2');
    await wrapper.find('#edit-prof-rate').setValue('60M/60M');
    await wrapper.find('#edit-prof-dns').setValue('8.8.4.4');
    await wrapper.find('#edit-prof-only-one').setValue('no');

    patchSpy
      .mockRejectedValueOnce({ detail: 'Error editando perfil' })
      .mockResolvedValueOnce(mcRes('Edit Perfil 202'));
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error editando perfil');

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(patchSpy).toHaveBeenLastCalledWith(
      `${URL_PROFILES}/*p1`,
      expect.objectContaining({ rate_limit: '60M/60M' }),
    );

    delSpy
      .mockRejectedValueOnce({ detail: 'Error borrando perfil' })
      .mockResolvedValueOnce(mcRes('Del Perfil 202'));
    await wrapper.findAll(SEL_ROW_ACT)[1].trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error borrando perfil');

    await wrapper.findAll(SEL_ROW_ACT)[1].trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Del Perfil 202');

    wrapper.unmount();
  });

  it('cubre Servidores PPPoE, Simple Queues (move-row, formatBytes) y Queue Tree', async () => {
    const getSpy = mockPppGets();
    const wrapper = mount(PppAndQueuesView);
    await flushPromises();

    const subtabs = wrapper.findAll(SEL_SUBTAB);

    // Pestaña Servidores PPPoE
    await subtabs[3].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.text()).toContain('pppoe-core');
    expect(wrapper.text()).toContain('pppoe-bkp');

    await exerciseModalDismiss(wrapper, SEL_BTN_PRIMARY_HDR);
    await wrapper.find(SEL_BTN_PRIMARY_HDR).trigger(EV_CLICK);
    await wrapper.find('#srv-name').setValue('pppoe-ftth');
    await wrapper.find('#srv-iface').setValue('vlan100');
    await wrapper.find('#srv-prof').setValue(PLAN_50M);
    await wrapper.find('#srv-mtu').setValue(1480);
    await wrapper.find('#srv-keepalive').setValue(30);
    await wrapper.find('#srv-one-session').setValue(false);

    const postSpy = vi
      .spyOn(http, 'post')
      .mockRejectedValueOnce({ detail: 'Error creando server' })
      .mockResolvedValueOnce(mcRes('Server 202'))
      .mockResolvedValueOnce(okRes({ id: '*srv3' }));

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error creando server');

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Server 202');

    await wrapper.find(SEL_BTN_PRIMARY_HDR).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(postSpy).toHaveBeenLastCalledWith(
      URL_SERVERS,
      expect.objectContaining({ service_name: 'pppoe-ftth', max_mtu: 1480 }),
    );

    // Editar Server: dismiss + v-model + catch + 202
    await exerciseModalDismiss(wrapper, SEL_ROW_ACT);
    await wrapper.findAll(SEL_ROW_ACT)[0].trigger(EV_CLICK);
    await wrapper.find('#edit-srv-name').setValue('pppoe-core-v2');
    await wrapper.find('#edit-srv-iface').setValue('ether5');
    await wrapper.find('#edit-srv-prof').setValue('default');
    await wrapper.find('#edit-srv-mtu').setValue(1492);
    await wrapper.find('#edit-srv-keepalive').setValue(20);
    await wrapper.find('#edit-srv-one-session').setValue(false);

    const patchSpy = vi
      .spyOn(http, 'patch')
      .mockRejectedValueOnce({ detail: 'Error editando server' })
      .mockResolvedValueOnce(mcRes('Edit Server 202'));

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error editando server');

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(patchSpy).toHaveBeenCalledWith(
      `${URL_SERVERS}/*srv1`,
      expect.objectContaining({ service_name: 'pppoe-core-v2', keepalive_timeout: 20 }),
    );

    // Toggle & Delete Server
    patchSpy
      .mockRejectedValueOnce({ detail: 'Error toggle server' })
      .mockResolvedValueOnce(mcRes('Toggle Server 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));
    await wrapper.findAll(SEL_ROW_ACT)[1].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error toggle server');

    await wrapper.findAll(SEL_ROW_ACT)[1].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Toggle Server 202');

    await wrapper.findAll(SEL_ROW_ACT)[1].trigger(EV_CLICK);
    await flushPromises();

    const delSpy = vi
      .spyOn(http, 'delete')
      .mockRejectedValueOnce({ detail: 'Error borrando server' })
      .mockResolvedValueOnce(mcRes('Del Server 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));

    await wrapper.findAll(SEL_ROW_ACT)[2].trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_CANCEL).trigger(EV_CLICK);
    expect(delSpy).not.toHaveBeenCalled();

    await wrapper.findAll(SEL_ROW_ACT)[2].trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error borrando server');

    await wrapper.findAll(SEL_ROW_ACT)[2].trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Del Server 202');

    await wrapper.findAll(SEL_ROW_ACT)[2].trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(delSpy).toHaveBeenLastCalledWith(`${URL_SERVERS}/*srv1`);

    // Pestaña Simple Queues: formatBytes (GB, MB, KB) + handleMoveSimpleQueue + errores
    await subtabs[4].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.text()).toContain('2.5 GB');
    expect(wrapper.text()).toContain('5.0 MB');
    expect(wrapper.text()).toContain('500 KB');

    const tableComp = wrapper.findComponent(RgDataTable);
    postSpy
      .mockRejectedValueOnce(new Error('Move err'))
      .mockResolvedValueOnce(mcRes('Move 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));

    const movePayload = { id: '*q1', destination: '0' };
    tableComp.vm.$emit(EV_MOVE_ROW, movePayload);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).exists()).toBe(true);

    tableComp.vm.$emit(EV_MOVE_ROW, movePayload);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Move 202');

    tableComp.vm.$emit(EV_MOVE_ROW, movePayload);
    await flushPromises();
    expect(postSpy).toHaveBeenLastCalledWith(`${URL_QUEUES}/move`, {
      numbers: '*q1',
      destination: '0',
    });

    // Toggle & Delete Simple Queue catch + 202
    patchSpy
      .mockRejectedValueOnce({ detail: 'Error toggle cola' })
      .mockResolvedValueOnce(mcRes('Toggle Cola 202'));
    await wrapper.findAll(SEL_ROW_ACT)[1].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error toggle cola');

    await wrapper.findAll(SEL_ROW_ACT)[1].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Toggle Cola 202');

    delSpy
      .mockRejectedValueOnce({ detail: 'Error borrando cola' })
      .mockResolvedValueOnce(mcRes('Del Cola 202'));
    await wrapper.findAll(SEL_ROW_ACT)[2].trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).text()).toContain('Error borrando cola');

    await wrapper.findAll(SEL_ROW_ACT)[2].trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Del Cola 202');

    // Pestaña Queue Tree: render, crear (dismiss + v-model + catch + 202 + 200), eliminar
    await subtabs[5].trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.text()).toContain('htb-down');
    expect(wrapper.text()).toContain('pcq-down');

    await exerciseModalDismiss(wrapper, SEL_BTN_PRIMARY_HDR);
    await wrapper.find(SEL_BTN_PRIMARY_HDR).trigger(EV_CLICK);
    await wrapper.find('#tree-name').setValue('htb-voip');
    await wrapper.find('#tree-parent').setValue('ether1');
    await wrapper.find('#tree-pmark').setValue('pm-sip');
    await wrapper.find('#tree-limit').setValue('2M');
    await wrapper.find('#tree-max').setValue('10M');

    postSpy
      .mockRejectedValueOnce(new Error('Tree err'))
      .mockResolvedValueOnce(mcRes('Tree 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).exists()).toBe(true);

    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Tree 202');

    await wrapper.find(SEL_BTN_PRIMARY_HDR).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_FORM).trigger(EV_SUBMIT);
    await flushPromises();
    expect(postSpy).toHaveBeenLastCalledWith(
      URL_TREE,
      expect.objectContaining({ name: 'htb-voip', parent: 'ether1' }),
    );

    // Eliminar Queue Tree: cancel + catch + 202 + 200
    delSpy
      .mockRejectedValueOnce(new Error('Del tree err'))
      .mockResolvedValueOnce(mcRes('Del Tree 202'))
      .mockResolvedValueOnce(okRes({ ok: true }));

    await wrapper.find(SEL_TREE_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_CANCEL).trigger(EV_CLICK);

    await wrapper.find(SEL_TREE_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR).exists()).toBe(true);

    await wrapper.find(SEL_TREE_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_OK).text()).toContain('Del Tree 202');

    await wrapper.find(SEL_TREE_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EV_CLICK);
    await flushPromises();
    expect(delSpy).toHaveBeenLastCalledWith(`${URL_TREE}/*qt1`);

    // Fallos individuales en /queues/tree y /queues/types
    getSpy
      .mockRejectedValueOnce(new Error('tree fail'))
      .mockRejectedValueOnce(new Error('type fail'));
    await wrapper.find('#btn-webfig-refresh').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.text()).toContain('No hay colas de árbol HTB configuradas en el router.');

    wrapper.unmount();
  });

  it('cubre ramas catch de loadPppData en las 6 pestañas y KeepAlive/refresh', async () => {
    const getSpy = mockPppGets();
    const HostComp = defineComponent({
      setup() {
        const show = ref(true);
        return () =>
          h('div', [
            h('button', { class: 'toggle-ka', onClick: () => (show.value = !show.value) }),
            h(KeepAlive, () => (show.value ? h(PppAndQueuesView) : null)),
          ]);
      },
    });
    const hostWrapper = mount(HostComp);
    await flushPromises();

    const wrapper = hostWrapper.findComponent(PppAndQueuesView);
    const subtabs = wrapper.findAll(SEL_SUBTAB);

    for (const tabBtn of subtabs.slice(0, 5)) {
      getSpy.mockRejectedValueOnce({ detail: 'Fallo carga PPP' });
      await tabBtn.trigger(EV_CLICK);
      await flushPromises();
      expect(wrapper.find(SEL_ERR).text()).toContain('Fallo carga PPP');
    }

    window.dispatchEvent(new CustomEvent('rosgrid:webfig-refresh'));
    await flushPromises();
    expect(getSpy).toHaveBeenCalled();

    await hostWrapper.find('.toggle-ka').trigger(EV_CLICK);
    await hostWrapper.find('.toggle-ka').trigger(EV_CLICK);
    await flushPromises();
    hostWrapper.unmount();
  });
});
