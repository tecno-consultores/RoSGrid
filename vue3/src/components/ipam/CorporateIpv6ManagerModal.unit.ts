// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import CorporateIpv6ManagerModal from './CorporateIpv6ManagerModal.vue';
import { useIpamStore } from '@/stores/useIpamStore';
import { useI18n } from '@/composables/useI18n';

describe('CorporateIpv6ManagerModal.vue — Gestor de Asignación IPv6 Corporativo', () => {
  const { setLocale } = useI18n();

  beforeEach(() => {
    setLocale('es');
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    window.alert = vi.fn();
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
        id: 'pfx-v6-super-1',
        vrf_id: 'vrf-01',
        prefix: '2803:cafe::/32',
        ip_family: 'IPv6',
        role: 'CUSTOMER_CORPORATE',
      } as never,
    ];
    const createSpy = vi.spyOn(ipamStore, 'createPrefix').mockResolvedValue({} as never);

    const wrapper = mount(CorporateIpv6ManagerModal);
    // Botón deshabilitado sin supernet base seleccionada ni cliente
    const submitBtn = wrapper.find('button[type="submit"]');
    expect((submitBtn.element as HTMLButtonElement).disabled).toBe(true);
    expect(wrapper.find('.preview-cidr').text()).toBe('');

    await wrapper.find('#corp-client').setValue('Banco Central');
    await wrapper.find('#corp-contract').setValue('RIF-J-0000000-1');
    await wrapper.find('#corp-supernet').setValue('pfx-v6-super-1');
    expect(wrapper.find('.preview-cidr').text()).toBe('2803:cafe:b4800::/48');
    await wrapper.find('form').trigger('submit');

    expect(createSpy).toHaveBeenCalled();
    expect(wrapper.emitted('close')).toBeTruthy();
  });

  it('renderiza en inglés bajo setLocale("en")', () => {
    setLocale('en');
    const wrapper = mount(CorporateIpv6ManagerModal);
    expect(wrapper.find('#corp-modal-title').text()).toContain('Corporate IPv6 Allocation Manager');
    expect(wrapper.text()).toContain('Delegate Corporate Block');
  });
});
