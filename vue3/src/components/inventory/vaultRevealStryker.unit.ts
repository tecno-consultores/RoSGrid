// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { setActivePinia, createPinia } from 'pinia';
import VaultRevealModal from './VaultRevealModal.vue';
import RgStepUp2FAModal from '@/components/common/RgStepUp2FAModal.vue';
import { useAuthStore } from '@/stores/useAuthStore';
import { http } from '@/api/httpClient';
import { useI18n } from '@/composables/useI18n';
import type { RouterItem } from '@/types';

const SEL_STEPUP_FORM = '.stepup-form';
const SEL_REASON = '#consult-reason';
const SEL_TOTP = '#vault-totp';
const SEL_BTN_REVEAL = '.btn-reveal';
const SEL_BTN_ROTATE = '.btn-op--rotate';
const SEL_BTN_REPIN = '.btn-op--repin';
const SEL_CONFIRM_ACCEPT = '.btn-confirm-accept';
const SEL_STEPUP_MODAL = '.rg-stepup-modal';
const SEL_STEPUP_TOTP = '.rg-stepup-modal #totp-input';
const SEL_STEPUP_SUBMIT = '.rg-stepup-modal form';
const SEL_BANNER_ERR = '.banner--error';
const SEL_BANNER_OK = '.banner--success';
const SEL_TIMER_SECS = '.timer-seconds';
const SEL_BTN_COPY = '.btn-copy';
const SEL_REVEALED = '.revealed-box';
const SEL_STEPUP_ERR = '.stepup-error';
const ROUTER_ID = 'r-stryker-vault';
const PROP_CLIPBOARD = 'clipboard';
const EVT_KEYDOWN = 'keydown';
const EVT_CLICK = 'click';
const EVT_SUBMIT = 'submit';
const EVT_CLOSE = 'close';
const KEY_ESCAPE = 'Escape';
const USER_ADMIN = 'rosgrid_admin';
const LABEL_COPY = 'Copiar';
const LABEL_COPIED = '✓ Copiado';
const SECRET_COPY = 'SecretToCopy#99';
const ERR_TOTP_EXPIRED = 'TOTP expirado en vault';
const ERR_ROTATE_TOTP = 'TOTP rotate inválido';
const ERR_SSL_TIMEOUT = 'SSL pin timeout';
const MSG_PURGED = 'El secreto fue purgado automáticamente de la memoria RAM (30s cumplidos).';

const sampleRouter: RouterItem = {
  id: ROUTER_ID,
  tenant_id: 't-1',
  display_name: 'CCR-Vault-Stryker',
  ip_address: '10.77.0.1',
  api_port: 8728,
  ros_version: '7.18',
  admin_state: 'PRODUCTION',
  is_reachable: true,
};

function setupAdminAuth(): void {
  useAuthStore().setAuth({
    id: 'adm-vault',
    username: 'vault_admin',
    email: 'vault@rosgrid.local',
    tenant_id: 't-1',
    tenant_slug: 'corp',
    role: 'TENANT_ADMIN',
    totp_enabled: true,
  });
}

describe('VaultRevealModal.vue — Cobertura Quirúrgica Stryker (Track B)', () => {
  const originalClipboard = navigator.clipboard;

  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    vi.useFakeTimers();
    useI18n().setLocale('es');
    setupAdminAuth();
  });

  afterEach(() => {
    Object.defineProperty(navigator, PROP_CLIPBOARD, {
      value: originalClipboard,
      writable: true,
      configurable: true,
    });
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('Escape con Step-Up abierto cierra solo Step-Up sin emitir close', async () => {
    const wrapper = mount(VaultRevealModal, {
      props: { isOpen: false, router: sampleRouter },
    });

    // Escape cuando isOpen es false no emite close
    window.dispatchEvent(new KeyboardEvent(EVT_KEYDOWN, { key: KEY_ESCAPE }));
    expect(wrapper.emitted(EVT_CLOSE)).toBeUndefined();

    await wrapper.setProps({ isOpen: true });
    await wrapper.find(SEL_BTN_ROTATE).trigger(EVT_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EVT_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_STEPUP_MODAL).exists()).toBe(true);

    // Tecla distinta a Escape no cierra Step-Up ni modal
    window.dispatchEvent(new KeyboardEvent(EVT_KEYDOWN, { key: 'Enter' }));
    expect(wrapper.find(SEL_STEPUP_MODAL).exists()).toBe(true);
    expect(wrapper.emitted(EVT_CLOSE)).toBeUndefined();

    // Escape cierra únicamente el submodal Step-Up y NO emite 'close' del modal principal
    window.dispatchEvent(new KeyboardEvent(EVT_KEYDOWN, { key: KEY_ESCAPE }));
    await wrapper.vm.$nextTick();
    expect(wrapper.find(SEL_STEPUP_MODAL).exists()).toBe(false);
    expect(wrapper.emitted(EVT_CLOSE)).toBeUndefined();

    // Segundo Escape ahora sí emite close exactamente una vez
    window.dispatchEvent(new KeyboardEvent(EVT_KEYDOWN, { key: KEY_ESCAPE }));
    expect(wrapper.emitted(EVT_CLOSE)).toHaveLength(1);
    wrapper.unmount();
  });

  it('cubre TTL 15s vs undefined (30s), finally en reveal y response.data.detail', async () => {
    const wrapper = mount(VaultRevealModal, {
      props: { isOpen: true, router: sampleRouter },
    });

    // Error e.response.data.detail y limpieza isLoading en finally
    const postSpy = vi.spyOn(http, 'post').mockRejectedValueOnce({
      response: { data: { detail: ERR_TOTP_EXPIRED } },
    });
    await wrapper.find(SEL_REASON).setValue('Auditoría');
    await wrapper.find(SEL_TOTP).setValue('123456');
    await wrapper.find(SEL_STEPUP_FORM).trigger(EVT_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_ERR).text()).toBe(ERR_TOTP_EXPIRED);
    expect(wrapper.find(SEL_BTN_REVEAL).text()).toBe('🔓 Revelar Credenciales (30s)');

    // display_ttl_seconds = 15 purga exactamente a los 15s
    postSpy.mockResolvedValueOnce({
      status: 200,
      headers: new Headers(),
      data: {
        router_id: ROUTER_ID,
        api_username: USER_ADMIN,
        current_password: 'Pwd15Seconds#1', // qa-secret-fixture-ok
        display_ttl_seconds: 15,
      },
    });
    await wrapper.find(SEL_STEPUP_FORM).trigger(EVT_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_TIMER_SECS).text()).toBe('15s');

    await vi.advanceTimersByTimeAsync(14000);
    expect(wrapper.find(SEL_TIMER_SECS).text()).toBe('1s');
    await vi.advanceTimersByTimeAsync(1000);
    expect(wrapper.find(SEL_REVEALED).exists()).toBe(false);
    expect(wrapper.find(SEL_BANNER_OK).text()).toBe(MSG_PURGED);

    // display_ttl_seconds = undefined usa 30s por defecto y empieza timer desde 30s
    postSpy.mockResolvedValueOnce({
      status: 200,
      headers: new Headers(),
      data: {
        router_id: ROUTER_ID,
        api_username: USER_ADMIN,
        current_password: 'Pwd30Default#2', // qa-secret-fixture-ok
      },
    });
    await wrapper.find(SEL_REASON).setValue('Segunda');
    await wrapper.find(SEL_TOTP).setValue('654321');
    await wrapper.find(SEL_STEPUP_FORM).trigger(EVT_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_TIMER_SECS).text()).toBe('30s');
    await vi.advanceTimersByTimeAsync(29000);
    expect(wrapper.find(SEL_TIMER_SECS).text()).toBe('1s');
    await vi.advanceTimersByTimeAsync(1000);
    expect(wrapper.find(SEL_REVEALED).exists()).toBe(false);
    expect(wrapper.find(SEL_BANNER_OK).text()).toBe(MSG_PURGED);

    wrapper.unmount();
  });

  it('copyToClipboard maneja texto vacío, clipboard ausente y timer exacto de 2500ms', async () => {
    const wrapper = mount(VaultRevealModal, {
      props: { isOpen: true, router: sampleRouter },
    });

    // 1. current_password vacío no intenta copiar
    vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      headers: new Headers(),
      data: { router_id: ROUTER_ID, api_username: 'svc', current_password: '' },
    });
    await wrapper.find(SEL_REASON).setValue('Copy test');
    await wrapper.find(SEL_TOTP).setValue('111222');
    await wrapper.find(SEL_STEPUP_FORM).trigger(EVT_SUBMIT);
    await flushPromises();

    const writeMock = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, PROP_CLIPBOARD, {
      value: { writeText: writeMock },
      writable: true,
      configurable: true,
    });
    await wrapper.find(SEL_BTN_COPY).trigger(EVT_CLICK);
    expect(writeMock).not.toHaveBeenCalled();

    // 2. Sin navigator.clipboard no falla ni cambia a Copiado
    await wrapper.setProps({ isOpen: false });
    await wrapper.setProps({ isOpen: true });
    vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      headers: new Headers(),
      data: {
        router_id: ROUTER_ID,
        api_username: 'svc',
        current_password: SECRET_COPY, // qa-secret-fixture-ok
      },
    });
    await wrapper.find(SEL_REASON).setValue('Copy ok');
    await wrapper.find(SEL_TOTP).setValue('333444');
    await wrapper.find(SEL_STEPUP_FORM).trigger(EVT_SUBMIT);
    await flushPromises();

    Object.defineProperty(navigator, PROP_CLIPBOARD, {
      value: undefined,
      writable: true,
      configurable: true,
    });
    await wrapper.find(SEL_BTN_COPY).trigger(EVT_CLICK);
    expect(wrapper.find(SEL_BTN_COPY).text()).toBe(LABEL_COPY);

    // 3. Con clipboard activo restaura botón exactamente a los 2500ms
    Object.defineProperty(navigator, PROP_CLIPBOARD, {
      value: { writeText: writeMock },
      writable: true,
      configurable: true,
    });
    await wrapper.find(SEL_BTN_COPY).trigger(EVT_CLICK);
    await flushPromises();
    expect(writeMock).toHaveBeenCalledWith(SECRET_COPY);
    expect(wrapper.find(SEL_BTN_COPY).text()).toBe(LABEL_COPIED);

    await vi.advanceTimersByTimeAsync(2499);
    expect(wrapper.find(SEL_BTN_COPY).text()).toBe(LABEL_COPIED);
    await vi.advanceTimersByTimeAsync(1);
    expect(wrapper.find(SEL_BTN_COPY).text()).toBe(LABEL_COPY);
    wrapper.unmount();
  });

  it('cubre router=null en confirmación, rotateStepUpError y finally en rotate/repin', async () => {
    const wrapper = mount(VaultRevealModal, {
      props: { isOpen: true, router: sampleRouter },
    });
    const postSpy = vi.spyOn(http, 'post');

    // Si router pasa a null antes de confirmar acción pendiente, no ejecuta rotación ni repin
    await wrapper.find(SEL_BTN_ROTATE).trigger(EVT_CLICK);
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(true);
    await wrapper.setProps({ router: null });
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EVT_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_STEPUP_MODAL).exists()).toBe(false);
    expect(postSpy).not.toHaveBeenCalled();

    // Fallo en rotate-now limpia isOperating en finally y @close limpia error
    await wrapper.setProps({ router: sampleRouter });
    postSpy.mockRejectedValueOnce({ detail: ERR_ROTATE_TOTP });
    await wrapper.find(SEL_BTN_ROTATE).trigger(EVT_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EVT_CLICK);
    await flushPromises();
    await wrapper.find(SEL_STEPUP_TOTP).setValue('000111');
    await wrapper.find(SEL_STEPUP_SUBMIT).trigger(EVT_SUBMIT);
    await flushPromises();

    expect(wrapper.find(SEL_STEPUP_ERR).text()).toBe(ERR_ROTATE_TOTP);
    expect((wrapper.find(SEL_BTN_ROTATE).element as HTMLButtonElement).disabled).toBe(false);

    // Emitir close desde RgStepUp2FAModal limpia rotateStepUpError
    wrapper.findComponent(RgStepUp2FAModal).vm.$emit(EVT_CLOSE);
    await wrapper.vm.$nextTick();
    await wrapper.find(SEL_BTN_ROTATE).trigger(EVT_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EVT_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_STEPUP_ERR).exists()).toBe(false);
    wrapper.findComponent(RgStepUp2FAModal).vm.$emit(EVT_CLOSE);

    // Re-pin fallido con error.message limpia isOperating en finally
    postSpy.mockRejectedValueOnce({ message: ERR_SSL_TIMEOUT });
    await wrapper.find(SEL_BTN_REPIN).trigger(EVT_CLICK);
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EVT_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_ERR).text()).toBe(ERR_SSL_TIMEOUT);
    expect((wrapper.find(SEL_BTN_REPIN).element as HTMLButtonElement).disabled).toBe(false);

    // Watch isOpen=true limpia banners de error/éxito previos
    await wrapper.setProps({ isOpen: false });
    await wrapper.setProps({ isOpen: true });
    expect(wrapper.find(SEL_BANNER_ERR).exists()).toBe(false);
    expect(wrapper.find(SEL_BANNER_OK).exists()).toBe(false);
    wrapper.unmount();
  });
});
