// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import CorporateIpv6ManagerModal from './CorporateIpv6ManagerModal.vue';
import { useIpamStore } from '@/stores/useIpamStore';
import { useI18n } from '@/composables/useI18n';
import { http } from '@/api/httpClient';

describe('CorporateIpv6ManagerModal.vue — Gestor de Asignación IPv6 Corporativo', () => {
  const { setLocale } = useI18n();
  const SUPERNET_ID = 'pfx-v6-super-1';
  const SUPERNET_PREFIX = '2803:cafe::/32';
  const NEXT_V6_BLOCK = '2803:cafe:1::/48';
  const ROLE_CORP = 'CUSTOMER_CORPORATE';
  const SEL_PREVIEW_CIDR = '.preview-cidr';
  const SEL_CORP_SUPERNET = '#corp-supernet';
  const SEL_CORP_CLIENT = '#corp-client';

  beforeEach(() => {
    setLocale('es');
    setActivePinia(createPinia());
    vi.restoreAllMocks();
  });

  afterEach(() => {
    setLocale('es');
  });

  it('renderiza título del modal y previsualización de prefijo calculado', () => {
    const wrapper = mount(CorporateIpv6ManagerModal);
    expect(wrapper.find('#corp-modal-title').text()).toContain('Gestor de Asignación IPv6');
    expect(wrapper.find('.preview-box').exists()).toBe(true);
  });

  it('emite close al hacer click en el botón de cerrar', async () => {
    const wrapper = mount(CorporateIpv6ManagerModal);
    const closeBtn = wrapper.find('.btn-close');
    await closeBtn.trigger('click');
    expect(wrapper.emitted('close')).toBeTruthy();
  });

  it('permite registrar una asignación IPv6 corporativa', async () => {
    const ipamStore = useIpamStore();
    ipamStore.vrfs = [{ id: 'vrf-01', name: 'default', rd: '65000:1', tenant_id: 't-1' } as never];
    ipamStore.prefixes = [
      {
        id: SUPERNET_ID,
        vrf_id: 'vrf-01',
        prefix: SUPERNET_PREFIX,
        ip_family: 'IPv6',
        role: ROLE_CORP,
      } as never,
    ];
    const getSpy = vi.spyOn(http, 'get').mockResolvedValueOnce({
      status: 200,
      data: {
        prefix_id: SUPERNET_ID,
        next_available: NEXT_V6_BLOCK,
        ip_family: 'IPv6',
        is_subnet: true,
        message: 'Siguiente subred disponible',
      },
      headers: new Headers(),
    });
    const createSpy = vi.spyOn(ipamStore, 'createPrefix').mockResolvedValue({} as never);

    const wrapper = mount(CorporateIpv6ManagerModal);
    // Botón deshabilitado sin supernet base seleccionada ni cliente
    const submitBtn = wrapper.find('button[type="submit"]');
    expect((submitBtn.element as HTMLButtonElement).disabled).toBe(true);
    expect(wrapper.find(SEL_PREVIEW_CIDR).text()).toBe('');

    await wrapper.find(SEL_CORP_CLIENT).setValue('Banco Central');
    await wrapper.find('#corp-contract').setValue('RIF-J-0000000-1');
    await wrapper.find(SEL_CORP_SUPERNET).setValue(SUPERNET_ID);
    await flushPromises();

    expect(getSpy).toHaveBeenCalledWith(
      `/api/v1/ipam/prefixes/${SUPERNET_ID}/next-available?prefix_length=48`,
    );
    expect(wrapper.find(SEL_PREVIEW_CIDR).text()).toBe(NEXT_V6_BLOCK);
    expect(wrapper.find(SEL_PREVIEW_CIDR).text()).not.toContain(':b4800:');
    await wrapper.find('form').trigger('submit');

    expect(createSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        vrf_id: 'vrf-01',
        parent_id: SUPERNET_ID,
        prefix: NEXT_V6_BLOCK,
      }),
    );
    expect(wrapper.emitted('close')).toBeTruthy();
  });

  it('envía parent_id de la supernet y prioriza su vrf_id sobre vrfs[0]', async () => {
    const ipamStore = useIpamStore();
    ipamStore.vrfs = [{ id: 'vrf-01', name: 'default', rd: '65000:1', tenant_id: 't-1' } as never];
    const CORP_SUPER_ID = 'pfx-v6-corp-44';
    const CORP_VRF_ID = 'vrf-corp-02';
    ipamStore.prefixes = [
      {
        id: CORP_SUPER_ID,
        vrf_id: CORP_VRF_ID,
        prefix: '2001:db8:e100::/44',
        ip_family: 'IPv6',
        role: ROLE_CORP,
      } as never,
    ];
    vi.spyOn(http, 'get').mockRejectedValueOnce(new Error('offline'));
    const createSpy = vi.spyOn(ipamStore, 'createPrefix').mockResolvedValue({} as never);

    const wrapper = mount(CorporateIpv6ManagerModal);
    await wrapper.find(SEL_CORP_CLIENT).setValue('Corp V6 Client');
    await wrapper.find(SEL_CORP_SUPERNET).setValue(CORP_SUPER_ID);
    await flushPromises();

    await wrapper.find('form').trigger('submit');
    await flushPromises();

    expect(createSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        vrf_id: CORP_VRF_ID,
        parent_id: CORP_SUPER_ID,
        prefix: '2001:db8:e100::/48',
      }),
    );
    expect(wrapper.emitted('close')).toBeTruthy();
  });

  it('usa cálculo aritmético RFC 4291 válido como fallback si next-available falla', async () => {
    const ipamStore = useIpamStore();
    ipamStore.vrfs = [{ id: 'vrf-01', name: 'default', rd: '65000:1', tenant_id: 't-1' } as never];
    ipamStore.prefixes = [
      {
        id: SUPERNET_ID,
        vrf_id: 'vrf-01',
        prefix: SUPERNET_PREFIX,
        ip_family: 'IPv6',
        role: ROLE_CORP,
      } as never,
      {
        id: 'pfx-v6-child-0',
        vrf_id: 'vrf-01',
        prefix: '2803:cafe::/48',
        ip_family: 'IPv6',
        role: ROLE_CORP,
      } as never,
    ];
    vi.spyOn(http, 'get').mockRejectedValueOnce(new Error('offline'));

    const wrapper = mount(CorporateIpv6ManagerModal);
    await wrapper.find(SEL_CORP_SUPERNET).setValue(SUPERNET_ID);
    await flushPromises();

    // Salta la colisión 2803:cafe::/48 hacia el siguiente bloque válido RFC 4291
    expect(wrapper.find(SEL_PREVIEW_CIDR).text()).toBe(NEXT_V6_BLOCK);
  });

  it('renderiza en inglés bajo setLocale("en") y muestra banner de error reactivo si createPrefix falla', async () => {
    const ipamStore = useIpamStore();
    ipamStore.vrfs = [{ id: 'vrf-01', name: 'default', rd: '65000:1', tenant_id: 't-1' } as never];
    ipamStore.prefixes = [
      {
        id: SUPERNET_ID,
        vrf_id: 'vrf-01',
        prefix: SUPERNET_PREFIX,
        ip_family: 'IPv6',
        role: ROLE_CORP,
      } as never,
    ];
    vi.spyOn(http, 'get').mockRejectedValueOnce(new Error('offline'));
    vi.spyOn(ipamStore, 'createPrefix').mockRejectedValueOnce({ detail: 'Conflicto de supernet' });

    const errWrapper = mount(CorporateIpv6ManagerModal);
    await errWrapper.find(SEL_CORP_CLIENT).setValue('Acme Corp');
    await errWrapper.find(SEL_CORP_SUPERNET).setValue(SUPERNET_ID);
    await flushPromises();
    await errWrapper.find('form').trigger('submit');
    await flushPromises();
    expect(errWrapper.find('.alert-banner--error[role="alert"]').text()).toContain(
      'Conflicto de supernet',
    );
    expect(errWrapper.emitted('close')).toBeFalsy();

    setLocale('en');
    const wrapper = mount(CorporateIpv6ManagerModal);
    expect(wrapper.find('#corp-modal-title').text()).toContain('Corporate IPv6 Allocation Manager');
    expect(wrapper.text()).toContain('Delegate Corporate Block');
  });
});
