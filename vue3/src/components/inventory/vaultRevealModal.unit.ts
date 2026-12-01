/* eslint-disable sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { setActivePinia, createPinia } from 'pinia';
import VaultRevealModal from './VaultRevealModal.vue';
import { useAuthStore } from '@/stores/useAuthStore';
import { http, type ApiResponse } from '@/api/httpClient';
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
        display_ttl_seconds: 30,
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
    const wrapper = mount(VaultRevealModal, {
      props: {
        isOpen: true,
        router: sampleRouter,
      },
    });

    // Cancelar confirmación en RgConfirmModal
    await wrapper.find('.btn-op--rotate').trigger('click');
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(true);
    await wrapper.find('.btn-confirm-cancel').trigger('click');
    expect(wrapper.emitted('rotated')).toBeFalsy();

    await wrapper.find('.btn-op--repin').trigger('click');
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(true);
    await wrapper.find('.btn-confirm-cancel').trigger('click');
    expect(wrapper.emitted('repinned')).toBeFalsy();

    // Confirmar rotación con error tras ingresar Step-Up 2FA
    vi.spyOn(http, 'post').mockRejectedValueOnce({
      message: 'Fallo al rotar clave',
    });

    await wrapper.find('.btn-op--rotate').trigger('click');
    await wrapper.find('.btn-confirm-accept').trigger('click');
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
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();
    const rotateTotpInputsOk = wrapper.findAll('#totp-input');
    await rotateTotpInputsOk[rotateTotpInputsOk.length - 1].setValue('123456');
    const stepupFormsOk = wrapper.findAll('.rg-stepup-modal form');
    await stepupFormsOk[stepupFormsOk.length - 1].trigger('submit');
    await flushPromises();
    expect(wrapper.emitted('rotated')).toBeTruthy();
    expect(postSpy).toHaveBeenCalledWith(
      '/api/v1/inventory/routers/r-vault-1/vault/rotate-now',
      { totp_code: '123456' },
      { skipAuthRefresh: true },
    );

    // Re-pin SSL con rechazo
    vi.spyOn(http, 'post').mockRejectedValueOnce({
      message: 'Fallo al re-anclar SSL',
    });
    await wrapper.find('.btn-op--repin').trigger('click');
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();
    expect(wrapper.find('.banner--error').text()).toContain('Fallo al re-anclar SSL');

    // Re-pin SSL exitoso
    const repinSpy = vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      data: { success: true },
      headers: new Headers(),
    });

    await wrapper.find('.btn-op--repin').trigger('click');
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();
    expect(wrapper.emitted('repinned')).toBeTruthy();
    expect(repinSpy).toHaveBeenCalledWith(
      '/api/v1/inventory/routers/r-vault-1/repin-ssl',
      undefined,
      { skipAuthRefresh: true },
    );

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
        display_ttl_seconds: 30,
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

    // Error con detail en rotación tras Step-Up 2FA
    vi.spyOn(http, 'post').mockRejectedValueOnce({
      detail: 'Detalle de fallo en rotación',
    });
    await wrapper.find('.btn-op--rotate').trigger('click');
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();
    await wrapper.find('.rg-stepup-modal #totp-input').setValue('222333');
    await wrapper.find('.rg-stepup-modal form').trigger('submit');
    await flushPromises();
    expect(wrapper.find('.stepup-error').text()).toContain('Detalle de fallo en rotación');

    // Error genérico en rotación
    vi.spyOn(http, 'post').mockRejectedValueOnce({});
    await wrapper.find('.btn-op--rotate').trigger('click');
    await wrapper.find('.btn-confirm-accept').trigger('click');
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
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();
    expect(wrapper.find('.banner--error').text()).toContain('Detalle de fallo en re-pin');

    // Error genérico en re-pin
    vi.spyOn(http, 'post').mockRejectedValueOnce({});
    await wrapper.find('.btn-op--repin').trigger('click');
    await wrapper.find('.btn-confirm-accept').trigger('click');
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

  it('autoriza SUPERADMIN_GLOBAL, verifica estado inicial limpio, purga RAM/inputs al cerrar y maneja submodal Escape', async () => {
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'sa-1',
      username: 'superadmin',
      email: 'sa@rosgrid.local',
      tenant_id: 't-corp',
      tenant_slug: 'corp',
      role: 'SUPERADMIN_GLOBAL',
      totp_enabled: true,
    });

    const wrapper = mount(VaultRevealModal, {
      props: {
        isOpen: true,
        router: sampleRouter,
      },
    });

    expect(wrapper.find('.banner--error').exists()).toBe(false);
    expect(wrapper.find('.banner--success').exists()).toBe(false);
    expect(wrapper.find('.rg-stepup-modal').exists()).toBe(false);
    expect((wrapper.find('#consult-reason').element as HTMLInputElement).value).toBe('');
    expect((wrapper.find('#vault-totp').element as HTMLInputElement).value).toBe('');
    expect(wrapper.find('.btn-reveal').attributes('disabled')).toBeDefined();

    // Motivo solo espacios + TOTP de 6 dígitos dispara validación obligatoria sin llamar http.post
    const postSpy = vi.spyOn(http, 'post');
    await wrapper.find('#consult-reason').setValue('   ');
    await wrapper.find('#vault-totp').setValue('123456');
    await wrapper.find('.stepup-form').trigger('submit');
    expect(wrapper.find('.banner--error').text()).toContain('El motivo y el código TOTP');
    expect(postSpy).not.toHaveBeenCalled();

    // Envío válido: verifica estado en vuelo, URL, payload con trim() y limpieza de error previo
    const vaultPayload = {
      router_id: 'r-vault-1',
      api_username: 'rosgrid_admin',
      current_password: 'SecretValueOne#2026', // qa-secret-fixture-ok
      previous_password: 'PrevValueOne#2026', // qa-secret-fixture-ok
      display_ttl_seconds: 3,
    };
    let resolveReveal!: (v: ApiResponse<unknown>) => void;
    postSpy.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveReveal = resolve;
        }),
    );

    await wrapper.find('#consult-reason').setValue('  Auditoría BGP  ');
    await wrapper.find('#vault-totp').setValue('654321');
    expect(wrapper.find('.btn-reveal').attributes('disabled')).toBeUndefined();
    await wrapper.find('.stepup-form').trigger('submit');
    await wrapper.vm.$nextTick();
    expect(wrapper.find('.banner--error').exists()).toBe(false);
    expect(wrapper.find('.btn-reveal').text()).toContain('Verificando...');
    expect(wrapper.find('.btn-reveal').attributes('disabled')).toBeDefined();

    resolveReveal({ status: 200, headers: new Headers(), data: vaultPayload });
    await flushPromises();

    expect(postSpy).toHaveBeenCalledWith(
      '/api/v1/inventory/routers/r-vault-1/vault/reveal',
      {
        reason: 'Auditoría BGP',
        totp_code: '654321',
      },
      { skipAuthRefresh: true },
    );
    expect(wrapper.find('.timer-seconds').text()).toBe('3s');
    expect(wrapper.find('.btn-copy').text()).toBe('Copiar');

    // Verificar argumento exacto de clipboard
    const writeTextMock = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText: writeTextMock } });
    await wrapper.find('.btn-copy').trigger('click');
    await flushPromises();
    expect(writeTextMock).toHaveBeenCalledWith('SecretValueOne#2026');

    // Al avanzar 2s aún queda 1s (> 1 boundary) sin purgar
    vi.advanceTimersByTime(2000);
    await wrapper.vm.$nextTick();
    expect(wrapper.find('.timer-seconds').text()).toBe('1s');
    expect(wrapper.find('.revealed-box').exists()).toBe(true);

    // Al avanzar 1s más se purga en memoria RAM tanto vaultData como inputs
    vi.advanceTimersByTime(1000);
    await flushPromises();
    expect(vaultPayload.current_password).toBe('');
    expect(vaultPayload.previous_password).toBe('');
    expect(wrapper.find('.revealed-box').exists()).toBe(false);
    expect((wrapper.find('#consult-reason').element as HTMLInputElement).value).toBe('');
    expect((wrapper.find('#vault-totp').element as HTMLInputElement).value).toBe('');

    // Abrir rotación Step-Up y presionar Escape: cierra el submodal (Enter no afecta)
    await wrapper.find('.btn-op--rotate').trigger('click');
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();
    expect(wrapper.find('.rg-stepup-modal').exists()).toBe(true);
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
    expect(wrapper.find('.rg-stepup-modal').exists()).toBe(true);
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    await wrapper.vm.$nextTick();
    expect(wrapper.find('.rg-stepup-modal').exists()).toBe(false);
    expect(wrapper.emitted('close')).toHaveLength(1);

    // Al cerrar con isOpen=false y avanzar timers no aparece mensaje tardío de purga
    postSpy.mockResolvedValueOnce({
      status: 200,
      headers: new Headers(),
      data: { api_username: 'rosgrid_admin', current_password: 'TempPassValue#2026' }, // qa-secret-fixture-ok
    });
    await wrapper.find('#consult-reason').setValue('Nueva consulta');
    await wrapper.find('#vault-totp').setValue('111222');
    await wrapper.find('.stepup-form').trigger('submit');
    await flushPromises();
    expect(wrapper.find('.timer-seconds').text()).toBe('30s');

    await wrapper.setProps({ isOpen: false });
    vi.advanceTimersByTime(35000);
    await flushPromises();
    await wrapper.setProps({ isOpen: true });
    expect(wrapper.find('.banner--success').exists()).toBe(false);
    expect(wrapper.find('.banner--error').exists()).toBe(false);

    // Escape cuando isOpen es false no emite close adicional
    await wrapper.setProps({ isOpen: false });
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(wrapper.emitted('close')).toHaveLength(1);

    const removeSpy = vi.spyOn(window, 'removeEventListener');
    wrapper.unmount();
    expect(removeSpy).toHaveBeenCalledWith('keydown', expect.any(Function));
    removeSpy.mockRestore();
  });

  it('cubre fallbacks de error en reveal/repin, deshabilitado durante operación, confirm textos y router null', async () => {
    const wrapper = mount(VaultRevealModal, {
      props: {
        isOpen: true,
        router: null,
      },
    });

    const postSpy = vi.spyOn(http, 'post');
    await wrapper.find('.stepup-form').trigger('submit');
    await wrapper.find('.btn-op--rotate').trigger('click');
    await wrapper.find('.btn-op--repin').trigger('click');
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(false);
    expect(postSpy).not.toHaveBeenCalled();

    await wrapper.setProps({ router: sampleRouter });

    // Fallbacks en reveal: detail, response.data.detail y fallback genérico
    await wrapper.find('#consult-reason').setValue('Test fallos');
    await wrapper.find('#vault-totp').setValue('112233');
    postSpy.mockRejectedValueOnce({ detail: 'Detail directo reveal' });
    await wrapper.find('.stepup-form').trigger('submit');
    await flushPromises();
    expect(wrapper.find('.banner--error').text()).toBe('Detail directo reveal');

    postSpy.mockRejectedValueOnce({ response: { data: { detail: 'Nested detail reveal' } } });
    await wrapper.find('.stepup-form').trigger('submit');
    await flushPromises();
    expect(wrapper.find('.banner--error').text()).toBe('Nested detail reveal');

    postSpy.mockRejectedValueOnce({});
    await wrapper.find('.stepup-form').trigger('submit');
    await flushPromises();
    expect(wrapper.find('.banner--error').text()).toContain(
      'Código 2FA incorrecto o error al consultar la bóveda.',
    );

    // Re-pin con response.data.detail, estado isOperating en vuelo y éxito
    let resolveRepin!: (v: ApiResponse<unknown>) => void;
    postSpy.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveRepin = resolve;
        }),
    );
    await wrapper.find('.btn-op--repin').trigger('click');
    expect(wrapper.find('[role="alertdialog"]').text()).toContain(
      '¿Confirmas el Re-Pinning del certificado SSL TOFU de este router?',
    );
    await wrapper.find('.btn-confirm-accept').trigger('click');
    expect(wrapper.find('.btn-op--rotate').attributes('disabled')).toBeDefined();
    expect(wrapper.find('.btn-op--repin').attributes('disabled')).toBeDefined();
    resolveRepin({ status: 200, headers: new Headers(), data: { ok: true } });
    await flushPromises();
    expect(wrapper.find('.banner--success').text()).toBe(
      'Certificado SSL re-anclado (Pinned) correctamente.',
    );

    postSpy.mockRejectedValueOnce({ response: { data: { detail: 'Error anidado repin' } } });
    await wrapper.find('.btn-op--repin').trigger('click');
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();
    expect(wrapper.find('.banner--error').text()).toBe('Error anidado repin');

    // Rotación verifica texto de confirm y mensaje de éxito
    postSpy.mockResolvedValueOnce({ status: 200, headers: new Headers(), data: { ok: true } });
    await wrapper.find('.btn-op--rotate').trigger('click');
    expect(wrapper.find('[role="alertdialog"]').text()).toContain(
      '¿Deseas rotar inmediatamente la clave API de este router en MikroTik y actualizar la Bóveda?',
    );
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();
    await wrapper.find('.rg-stepup-modal #totp-input').setValue('998877');
    await wrapper.find('.rg-stepup-modal form').trigger('submit');
    await flushPromises();
    expect(wrapper.find('.banner--success').text()).toBe(
      'Rotación de clave API ejecutada exitosamente.',
    );
    wrapper.unmount();
  });
});
