// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import ImmutableAuditLogsView from './ImmutableAuditLogsView.vue';
import CorporateIpv6ManagerModal from '@/components/ipam/CorporateIpv6ManagerModal.vue';
import { useIpamStore } from '@/stores/useIpamStore';
import { http } from '@/api/httpClient';

const EV_CLICK = 'click';
const EV_SUBMIT = 'submit.prevent';
const SEL_AUDIT_ERR = '.audit-error-banner';
const SEL_AUDIT_ROW = '.audit-row';
const SEL_BTN_VERIFY = '.btn--verify';
const SEL_CORP_ERR = '.alert-banner--error';
const SEL_CORP_SUPER = '#corp-supernet';
const SEL_CORP_CLIENT = '#corp-client';
const SUP_ID = 'pfx-sup-1';
const LOG_2_ID = 'log-2';
const ROLE_CORP = 'CUSTOMER_CORPORATE';

describe('ImmutableAuditLogsView & CorporateIpv6ManagerModal — Cobertura de Ramas', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    globalThis.URL.createObjectURL = vi.fn(() => 'blob:audit-file');
    globalThis.URL.revokeObjectURL = vi.fn();
  });

  it('ImmutableAuditLogsView — filtros, WORM COMPROMISED/EMPTY/catch y export', async () => {
    const getSpy = vi
      .spyOn(http, 'get')
      .mockRejectedValueOnce(new Error('Load err'))
      .mockResolvedValueOnce({
        status: 200,
        headers: new Headers(),
        data: [
          {
            id: 'log-1',
            actor_user_id: 'u1',
            actor_username: 'carlos',
            actor_role: 'TENANT_ADMIN',
            event_category: 'VAULT',
            event_action: 'REVEAL',
            router_id: 'r-1',
            router_display_name: 'RB5009-Core',
            actor_ip: '10.0.0.5',
            status_code: 200,
            idempotency_key: 'idk-1',
            prev_record_hash: '0000',
            record_sha256_hash: 'abcd1234efgh5678',
            created_at: '2026-11-01T12:00:00Z',
          },
          { id: LOG_2_ID, actor_username: '', created_at: '2026-11-01T12:01:00Z' },
        ],
      } as never)
      .mockResolvedValueOnce({
        status: 200,
        headers: new Headers(),
        data: { items: [{ id: 'log-1', record_sha256_hash: 'h1' }] },
      } as never)
      .mockResolvedValueOnce({
        status: 200,
        headers: new Headers(),
        data: { ok: true, rows: [] },
      } as never)
      .mockRejectedValueOnce(new Error('Export fail'));

    const wrapper = mount(ImmutableAuditLogsView);
    await flushPromises();
    expect(wrapper.find(SEL_AUDIT_ERR).text()).toContain('bitácora');

    // Recargar con datos reales
    await wrapper.find('#btn-refresh-audit-logs').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.findAll(SEL_AUDIT_ROW)).toHaveLength(2);

    // Filtrar por actor, categoría y router + inspeccionar fila y cerrar inspector
    await wrapper.find('#filter-actor').setValue('carlos');
    await wrapper.find('#filter-cat').setValue('VAULT');
    await wrapper.find('#filter-router').setValue('RB5009');
    expect(wrapper.findAll(SEL_AUDIT_ROW)).toHaveLength(1);

    await wrapper.find(SEL_AUDIT_ROW).trigger('keydown.enter');
    expect(wrapper.find('.inspector-panel').exists()).toBe(true);
    await wrapper.find('.inspector-panel .btn-close').trigger(EV_CLICK);
    expect(wrapper.find('.inspector-panel').exists()).toBe(false);

    // Verify WORM: COMPROMISED, EMPTY, catch
    const postSpy = vi
      .spyOn(http, 'post')
      .mockResolvedValueOnce({
        status: 200,
        headers: new Headers(),
        data: {
          integrity_status: 'COMPROMISED',
          verified_records_count: 1,
          corrupted_record_id: LOG_2_ID,
          message: 'Hash alterado',
        },
      } as never)
      .mockResolvedValueOnce({
        status: 200,
        headers: new Headers(),
        data: { integrity_status: 'EMPTY', verified_records_count: 0, message: '' },
      } as never)
      .mockRejectedValueOnce(new Error('Verify fail'));

    await wrapper.find(SEL_BTN_VERIFY).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find('.integrity-seal--compromised').text()).toContain(LOG_2_ID);

    await wrapper.find(SEL_BTN_VERIFY).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_AUDIT_ERR).text()).toContain('No existen registros');

    await wrapper.find(SEL_BTN_VERIFY).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_AUDIT_ERR).text()).toContain('criptográficamente');
    expect(postSpy).toHaveBeenCalled();

    // Reload ({ items }) + Export JSON (objeto) con categoría activa + Export catch
    await wrapper.find('#btn-refresh-audit-logs').trigger(EV_CLICK);
    await flushPromises();
    const exportBtns = wrapper.findAll('.audit-header-actions .btn--secondary');
    await exportBtns.at(1)?.trigger(EV_CLICK);
    await flushPromises();
    expect(getSpy).toHaveBeenCalledWith(expect.stringContaining('category=VAULT'));

    await exportBtns.at(0)?.trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_AUDIT_ERR).text()).toContain('exportar');
    wrapper.unmount();
  });

  it('CorporateIpv6ManagerModal — /52, /56, RFC4291 sin colisión, errores y Escape', async () => {
    const ipamStore = useIpamStore();
    ipamStore.vrfs = [];
    ipamStore.prefixes = [
      {
        id: SUP_ID,
        vrf_id: '',
        prefix: '2001:db8:a000::/36',
        ip_family: 'IPv6',
        role: ROLE_CORP,
      } as never,
      {
        id: 'pfx-bad',
        vrf_id: '',
        prefix: 'invalid-cidr',
        ip_family: 'IPv6',
        role: ROLE_CORP,
      } as never,
    ];

    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      headers: new Headers(),
      data: { is_subnet: false },
    } as never);

    const wrapper = mount(CorporateIpv6ManagerModal);
    await wrapper.find(SEL_CORP_SUPER).setValue(SUP_ID);
    await wrapper.find('#corp-len').setValue(52);
    await flushPromises();
    expect(wrapper.find('.preview-cidr').text()).toBe('2001:db8:a000::/52');

    // Cambiar a /56 y probar asignación con error { response.data.detail } y {}
    await wrapper.find('#corp-len').setValue(56);
    await flushPromises();
    expect(wrapper.find('.preview-cidr').text()).toBe('2001:db8:a000::/56');

    const createSpy = vi
      .spyOn(ipamStore, 'createPrefix')
      .mockRejectedValueOnce({ response: { data: { detail: 'VRF requerido' } } })
      .mockRejectedValueOnce({ message: 'Error de red' })
      .mockRejectedValueOnce({});

    // Sin clientName no envía
    await wrapper.find('form').trigger(EV_SUBMIT);
    expect(createSpy).not.toHaveBeenCalled();

    await wrapper.find(SEL_CORP_CLIENT).setValue('Cliente Uno');
    await wrapper.find('form').trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_CORP_ERR).text()).toContain('VRF requerido');

    await wrapper.find('form').trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_CORP_ERR).text()).toContain('Error de red');

    await wrapper.find('form').trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_CORP_ERR).exists()).toBe(true);

    // Escape key emite close
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(wrapper.emitted('close')).toBeTruthy();
    wrapper.unmount();
  });
});
