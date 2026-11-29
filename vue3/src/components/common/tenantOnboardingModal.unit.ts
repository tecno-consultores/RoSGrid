// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import TenantOnboardingModal from './TenantOnboardingModal.vue';
import { http } from '@/api/httpClient';
import { useAuthStore } from '@/stores/useAuthStore';
import { useI18n } from '@/composables/useI18n';

const T_ID = '00000000-0000-0000-0000-000000000001';
const BTN_CONFIRM = '#btn-confirm-onboarding';

describe('TenantOnboardingModal.vue — Onboarding de Feature Flags', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();

    const authStore = useAuthStore();
    authStore.currentRole = 'SUPERADMIN_GLOBAL';
    authStore.user = {
      id: 'u-admin',
      email: 'admin@fibertel.net',
      username: 'admin_isp',
      tenant_id: T_ID,
      tenant_slug: 'fibertel-corp',
      role: 'SUPERADMIN_GLOBAL',
      totp_enabled: true,
      features: {},
    };
  });

  it('renderiza el modal con el título y las opciones de arquetipos', () => {
    const wrapper = mount(TenantOnboardingModal);
    expect(wrapper.text()).toContain('Configuración Inicial de Despliegue — RoSGrid');
    expect(wrapper.text()).toContain('fibertel-corp');
    expect(wrapper.text()).toContain('Corporativo / Empresa');
    expect(wrapper.text()).toContain('Proveedor ISP / WISP');
    expect(wrapper.text()).toContain('Personalizado');
  });

  it('permite seleccionar el arquetipo ISP y ajusta el perfil', async () => {
    const wrapper = mount(TenantOnboardingModal);
    const ispBtn = wrapper.findAll('.archetype-card')[1];
    await ispBtn.trigger('click');

    expect(ispBtn.classes()).toContain('is-selected');
    const submitBtn = wrapper.find(BTN_CONFIRM);
    expect(submitBtn.text()).toContain('Comenzar con Perfil ISP');
  });

  it('muestra sección de switches detallados al elegir Personalizado', async () => {
    const wrapper = mount(TenantOnboardingModal);
    const customBtn = wrapper.findAll('.archetype-card')[2];
    await customBtn.trigger('click');

    expect(wrapper.find('.custom-flags-section').exists()).toBe(true);
    expect(wrapper.text()).toContain('Personalización Fina de Feature Flags');
    expect(wrapper.text()).toContain('Módulo de Clientes ISP & Suscripciones');
    expect(wrapper.text()).toContain('19 módulos');

    const checkboxes = wrapper.findAll('.custom-flags-section input[type="checkbox"]');
    expect(checkboxes.length).toBe(19);
    expect((checkboxes[1].element as HTMLInputElement).disabled).toBe(true);
    await checkboxes[0].setValue(true);
    expect((checkboxes[1].element as HTMLInputElement).disabled).toBe(false);
  });

  it('envía la configuración y emite completed al confirmar', async () => {
    const wrapper = mount(TenantOnboardingModal);
    vi.spyOn(http, 'patch').mockResolvedValueOnce({
      data: {
        isp_module_enabled: false,
        onboarding_completed: true,
      },
    } as never);

    const submitBtn = wrapper.find(BTN_CONFIRM);
    await submitBtn.trigger('click');

    expect(http.patch).toHaveBeenCalledWith(
      `/api/v1/tenants/${T_ID}/features`,
      expect.objectContaining({
        isp_module_enabled: false,
        bgp_looking_glass_enabled: false,
        sla_tracker_enabled: false,
        rogue_dhcp_enabled: true,
        onboarding_completed: true,
      }),
    );
    expect(wrapper.emitted('completed')).toBeTruthy();
  });

  it('traduce arquetipos y cabecera al conmutar el idioma a inglés', async () => {
    const { setLocale } = useI18n();
    setLocale('en');

    const wrapper = mount(TenantOnboardingModal);
    await wrapper.vm.$nextTick();
    expect(wrapper.text()).toContain('Initial Deployment Setup — RoSGrid');
    expect(wrapper.text()).toContain('Corporate / Enterprise');

    setLocale('es');
  });

  it('oculta los 19 módulos licenciables para TENANT_ADMIN (D7), soporta lat=0/lng=0 y emite close con Escape', async () => {
    const authStore = useAuthStore();
    authStore.currentRole = 'TENANT_ADMIN';
    if (authStore.user) {
      authStore.user.role = 'TENANT_ADMIN';
    }

    const patchSpy = vi.spyOn(http, 'patch').mockResolvedValueOnce({
      data: { onboarding_completed: true },
    } as never);

    const wrapper = mount(TenantOnboardingModal);
    expect(wrapper.find('.archetype-section').exists()).toBe(false);
    expect(wrapper.find('.custom-flags-section').exists()).toBe(false);
    expect(wrapper.find('.tenant-ops-section').exists()).toBe(true);

    await wrapper.find('#onb-cpu-warn').setValue(72);
    await wrapper.find('#onb-cpu-crit').setValue(88);
    await wrapper.find('#onb-cpu-cycles').setValue(4);
    await wrapper.find('#onb-hq-lat').setValue(0);
    await wrapper.find('#onb-hq-lng').setValue(0);
    await wrapper.find('#onb-default-locale').setValue('en');

    await wrapper.find(BTN_CONFIRM).trigger('click');

    expect(patchSpy).toHaveBeenCalledTimes(1);
    const sentPayload = patchSpy.mock.calls[0][1] as Record<string, unknown>;
    expect(sentPayload.onboarding_completed).toBe(true);
    expect(sentPayload.cpu_warning_threshold_pct).toBe(72);
    expect(sentPayload.cpu_critical_threshold_pct).toBe(88);
    expect(sentPayload.hq_latitude).toBe(0);
    expect(sentPayload.hq_longitude).toBe(0);
    expect(sentPayload.default_locale).toBe('en');
    expect('isp_module_enabled' in sentPayload).toBe(false);

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(wrapper.emitted('close')).toBeTruthy();
    wrapper.unmount();
  });
});
