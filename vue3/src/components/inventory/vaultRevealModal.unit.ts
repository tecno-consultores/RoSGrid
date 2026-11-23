/* eslint-disable sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { setActivePinia, createPinia } from 'pinia';
import VaultRevealModal from './VaultRevealModal.vue';
import { useAuthStore } from '@/stores/useAuthStore';
import { http } from '@/api/httpClient';
import { useI18n } from '@/composables/useI18n';
import type { RouterItem } from '@/types';

const sampleRouter: RouterItem = {
  id: 'r-vault-1',
  tenant_id: 't-1',
  display_name: 'CCR2004-Vault-Core',
  ip_address: '10.0.0.1',
  api_port: 8728,
  ros_version: '7.18',
  admin_state: 'PRODUCTION',
  is_reachable: true,
};

describe('VaultRevealModal.vue — Bóveda Criptográfica con Step-Up 2FA y Purga 30s', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    vi.useFakeTimers();

    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'admin-1',
      username: 'root_admin',
      email: 'root@rosgrid.local',
      tenant_id: 't-corp',
      tenant_slug: 'corp',
      role: 'TENANT_ADMIN',
      totp_enabled: true,
    });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('no renderiza nada cuando isOpen es false', () => {
    const wrapper = mount(VaultRevealModal, {
      props: {
        isOpen: false,
        router: sampleRouter,
      },
    });
    expect(wrapper.find('.rg-modal-backdrop').exists()).toBe(false);
  });

  it('bloquea el acceso si el rol no es SUPERADMIN_GLOBAL ni TENANT_ADMIN', () => {
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'user-op',
      username: 'operador_l1',
      email: 'op@rosgrid.local',
      tenant_id: 't-corp',
      tenant_slug: 'corp',
      role: 'SUPPORT_L1',
      totp_enabled: true,
    });

    const wrapper = mount(VaultRevealModal, {
      props: {
        isOpen: true,
        router: sampleRouter,
      },
    });

    expect(wrapper.find('.banner--error').text()).toContain('Acceso denegado');
    expect(wrapper.find('.stepup-box').exists()).toBe(false);
  });

  it('valida campos obligatorios y permite verificar Step-Up 2FA para desbloquear secreto temporal por 30s', async () => {
    const wrapper = mount(VaultRevealModal, {
      props: {
        isOpen: true,
        router: sampleRouter,
      },
    });

    expect(wrapper.find('#vault-modal-title').text()).toContain('Bóveda Criptográfica');
    expect(wrapper.find('.stepup-box').exists()).toBe(true);

    // Validación sin datos
    await wrapper.find('.stepup-form').trigger('submit');
    expect(wrapper.find('.banner--error').text()).toContain('El motivo y el código TOTP');

    vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      data: {
        router_id: 'r-vault-1',
        api_username: 'rosgrid_admin',
        current_password: 'SecretMikrotikKey#2026', // qa-secret-fixture-ok
        previous_password: 'PreviousSecret#123', // qa-secret-fixture-ok
        auto_purge_seconds: 30,
      },
      headers: new Headers(),
    });

    await wrapper.find('#consult-reason').setValue('Revisión de BGP urgente');
    await wrapper.find('#vault-totp').setValue('123456');
    await wrapper.find('.stepup-form').trigger('submit');
    await flushPromises();

    // Ahora debe estar en estado desbloqueado
    expect(wrapper.find('.revealed-box').exists()).toBe(true);
    expect(wrapper.find('.secret-text').text()).toBe('SecretMikrotikKey#2026');
    expect(wrapper.find('.secret-text--prev').text()).toBe('PreviousSecret#123');

    // Copiar al portapapeles
    Object.assign(navigator, {
      clipboard: { writeText: vi.fn().mockResolvedValue(undefined) },
    });
    await wrapper.find('.btn-copy').trigger('click');
    await flushPromises();
    expect(wrapper.find('.btn-copy').text()).toContain('Copiado');

    // Avanzar reloj 2.6 segundos para restablecer botón de copiado
    vi.advanceTimersByTime(2600);
    await wrapper.vm.$nextTick();
    expect(wrapper.find('.btn-copy').text()).toBe('Copiar');

    // Avanzar el reloj exactamente 30 segundos para validar autodestrucción en memoria RAM
    vi.advanceTimersByTime(30000);
    await flushPromises();

    // Debe volver al estado bloqueado y purgar contraseñas y vaultData
    expect(wrapper.find('.revealed-box').exists()).toBe(false);
    expect(wrapper.text()).toContain('30s cumplidos');
  });

  it('permite rotar clave API y re-anclar certificado SSL, manejando cancelaciones y errores', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(false);

    const wrapper = mount(VaultRevealModal, {
      props: {
        isOpen: true,
        router: sampleRouter,
      },
    });

    // Cancelar confirmación
    await wrapper.find('.btn-op--rotate').trigger('click');
    expect(wrapper.emitted('rotated')).toBeFalsy();

    await wrapper.find('.btn-op--repin').trigger('click');
    expect(wrapper.emitted('repinned')).toBeFalsy();

    // Confirmar rotación con error tras ingresar Step-Up 2FA
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    vi.spyOn(http, 'post').mockRejectedValueOnce({
      message: 'Fallo al rotar clave',
    });

    await wrapper.find('.btn-op--rotate').trigger('click');
    await flushPromises();
    const rotateTotpInputsErr = wrapper.findAll('#totp-input');
    expect(rotateTotpInputsErr.length).toBeGreaterThan(0);
    await rotateTotpInputsErr[rotateTotpInputsErr.length - 1].setValue('654321');
    const stepupFormsErr = wrapper.findAll('.rg-stepup-modal form');
    await stepupFormsErr[stepupFormsErr.length - 1].trigger('submit');
    await flushPromises();
    expect(wrapper.find('.stepup-error').text()).toContain('Fallo al rotar clave');
    expect(wrapper.find('.banner--error').text()).toContain('Fallo al rotar clave');

    // Confirmar rotación con éxito enviando totp_code de 6 dígitos
    const postSpy = vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      data: { success: true },
      headers: new Headers(),
    });

    await wrapper.find('.btn-op--rotate').trigger('click');
    await flushPromises();
    const rotateTotpInputsOk = wrapper.findAll('#totp-input');
    await rotateTotpInputsOk[rotateTotpInputsOk.length - 1].setValue('123456');
    const stepupFormsOk = wrapper.findAll('.rg-stepup-modal form');
    await stepupFormsOk[stepupFormsOk.length - 1].trigger('submit');
    await flushPromises();
    expect(wrapper.emitted('rotated')).toBeTruthy();
    expect(postSpy).toHaveBeenCalledWith('/api/v1/inventory/routers/r-vault-1/vault/rotate-now', {
      totp_code: '123456',
    });

    // Re-pin SSL con rechazo
    vi.spyOn(http, 'post').mockRejectedValueOnce({
      message: 'Fallo al re-anclar SSL',
    });
    await wrapper.find('.btn-op--repin').trigger('click');
    await flushPromises();
    expect(wrapper.find('.banner--error').text()).toContain('Fallo al re-anclar SSL');

    // Re-pin SSL exitoso
    const repinSpy = vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      data: { success: true },
      headers: new Headers(),
    });

    await wrapper.find('.btn-op--repin').trigger('click');
    await flushPromises();
    expect(wrapper.emitted('repinned')).toBeTruthy();
    expect(repinSpy).toHaveBeenCalledWith('/api/v1/inventory/routers/r-vault-1/repin-ssl');

    // Cerrar modal
    await wrapper.find('.btn-close').trigger('click');
    expect(wrapper.emitted('close')).toBeTruthy();

    // Cambiar isOpen a false y luego a true para cubrir watcher completo
    await wrapper.setProps({ isOpen: false });
    await wrapper.setProps({ isOpen: true });
    wrapper.unmount();
  });

  it('maneja error en http.post al desbloquear y maneja error de portapapeles tras desbloqueo', async () => {
    const wrapper = mount(VaultRevealModal, {
      props: {
        isOpen: true,
        router: sampleRouter,
      },
    });

    vi.spyOn(http, 'post').mockRejectedValueOnce(new Error('API offline'));

    await wrapper.find('#consult-reason').setValue('Auditoría');
    await wrapper.find('#vault-totp').setValue('654321');
    await wrapper.find('.stepup-form').trigger('submit');
    await flushPromises();

    // Muestra error y no se desbloquea
    expect(wrapper.find('.banner--error').text()).toContain('API offline');
    expect(wrapper.find('.revealed-box').exists()).toBe(false);

    // Ahora simular éxito
    vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      headers: new Headers(),
      data: {
        api_username: 'rosgrid_admin',
        current_password: 'RealSecurePassword123!', // qa-secret-fixture-ok
        auto_purge_seconds: 30,
      },
    });
    await wrapper.find('.stepup-form').trigger('submit');
    await flushPromises();

    expect(wrapper.find('.revealed-box').exists()).toBe(true);
    expect(wrapper.find('.secret-text').text()).toContain('RealSecurePassword123!');

    // Simular fallo en clipboard
    Object.assign(navigator, {
      clipboard: { writeText: vi.fn().mockRejectedValue(new Error('Clipboard blocked')) },
    });
    await wrapper.find('.btn-copy').trigger('click');
    await flushPromises();

    // Purgar manualmente vía timer
    vi.advanceTimersByTime(35000);
    await flushPromises();
    expect(wrapper.find('.revealed-box').exists()).toBe(false);
  });

  it('maneja router nulo y fallbacks de detalle y genéricos en rotación y re-pin', async () => {
    const wrapper = mount(VaultRevealModal, {
      props: {
        isOpen: true,
        router: null,
      },
    });

    expect(wrapper.find('.modal-subtitle').exists()).toBe(false);
    expect(wrapper.text()).toContain('rosgrid_svc');

    // Reabrir con router válido para errores específicos
    await wrapper.setProps({ router: sampleRouter });
    vi.spyOn(window, 'confirm').mockReturnValue(true);

    // Error con detail en rotación tras Step-Up 2FA
    vi.spyOn(http, 'post').mockRejectedValueOnce({
      detail: 'Detalle de fallo en rotación',
    });
    await wrapper.find('.btn-op--rotate').trigger('click');
    await flushPromises();
    await wrapper.find('.rg-stepup-modal #totp-input').setValue('222333');
    await wrapper.find('.rg-stepup-modal form').trigger('submit');
    await flushPromises();
    expect(wrapper.find('.stepup-error').text()).toContain('Detalle de fallo en rotación');

    // Error genérico en rotación
    vi.spyOn(http, 'post').mockRejectedValueOnce({});
    await wrapper.find('.btn-op--rotate').trigger('click');
    await flushPromises();
    await wrapper.find('.rg-stepup-modal #totp-input').setValue('333444');
    await wrapper.find('.rg-stepup-modal form').trigger('submit');
    await flushPromises();
    expect(wrapper.find('.stepup-error').text()).toContain('Error al rotar la clave de la API.');

    // Error con detail en re-pin
    vi.spyOn(http, 'post').mockRejectedValueOnce({
      detail: 'Detalle de fallo en re-pin',
    });
    await wrapper.find('.btn-op--repin').trigger('click');
    await flushPromises();
    expect(wrapper.find('.banner--error').text()).toContain('Detalle de fallo en re-pin');

    // Error genérico en re-pin
    vi.spyOn(http, 'post').mockRejectedValueOnce({});
    await wrapper.find('.btn-op--repin').trigger('click');
    await flushPromises();
    expect(wrapper.find('.banner--error').text()).toContain('Error al re-anclar certificado SSL.');
  });

  it('cierra con Escape y traduce títulos al conmutar a inglés', async () => {
    const { setLocale } = useI18n();
    setLocale('en');

    const wrapper = mount(VaultRevealModal, {
      props: {
        isOpen: true,
        router: sampleRouter,
      },
    });
    await wrapper.vm.$nextTick();

    expect(wrapper.text()).toContain('🔐 MikroTik Cryptographic Vault (Step-Up 2FA)');
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(wrapper.emitted('close')).toHaveLength(1);

    setLocale('es');
    wrapper.unmount();
  });
});
