// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import CapsmanSecurityProfilesModal from './CapsmanSecurityProfilesModal.vue';
import CapsmanSsidModal from './CapsmanSsidModal.vue';
import CapsmanQuickSetupModal from './CapsmanQuickSetupModal.vue';
import CapsmanProvisioningModal from './CapsmanProvisioningModal.vue';
import { http } from '@/api/httpClient';

const EV_CLICK = 'click';
const EV_CLOSE = 'close';
const EV_KEYDOWN = 'keydown';
const KEY_ESC = 'Escape';
const SEL_ALERT = '.rg-alert-danger';
const SEL_CLOSE = '.rg-btn-close';
const SEL_MC_BADGE = '.rg-safe-mode-badge';
const SEL_FOOTER_CLOSE = '.rg-modal-footer .rg-btn-secondary';
const SEL_TB_SEC = '.rg-toolbar .rg-btn-secondary';
const SEL_SAVE_SEC = '#btn-save-sec-profile';
const SEL_SEC_PASS = '#new-sec-pass';
const SEL_BTN_DEL = '.rg-btn-danger-sm';
const SEL_CONFIRM_ACC = '.btn-confirm-accept';
const SEL_SAVE_SSID = '#btn-save-ssid';
const SEL_GUEST_PASS = '#guest-pass';
const SEL_GUEST_SSID = '#guest-ssid';
const SEL_DEPLOY_WIZ = '#btn-deploy-wizard';
const ROUTER_ID = 'r-wifi-1';
const URL_BASE = `/api/v1/wifi/capsman/${ROUTER_ID}`;
const PASS_VALID = 'SecretPass123!';

function mcRes(detail: string) {
  return {
    status: 202,
    isMakerCheckerIntercepted: true,
    data: { detail },
    headers: new Headers(),
  } as never;
}

describe('WiFi CAPsMAN Modals — Cobertura de Ramas', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
  });

  it('CapsmanSecurityProfilesModal — validaciones, toggle pass, 202 y Escape', async () => {
    const getSpy = vi
      .spyOn(http, 'get')
      .mockRejectedValueOnce({ response: { data: { message: 'Msg sec fail' } } })
      .mockRejectedValueOnce('raw-err')
      .mockResolvedValueOnce({
        status: 200,
        headers: new Headers(),
        data: [
          {
            id: '*s1',
            name: 'sec-std',
            authentication_types: ['wpa2-psk'],
            passphrase_masked: '****',
            wps_disabled: true,
            ft_enabled: false,
          },
        ],
      } as never)
      .mockResolvedValue({ status: 200, headers: new Headers(), data: undefined } as never);

    const wrapper = mount(CapsmanSecurityProfilesModal, {
      props: { show: false, routerId: ROUTER_ID },
    });
    await wrapper.setProps({ show: true });
    await flushPromises();
    expect(wrapper.find(SEL_ALERT).text()).toContain('Msg sec fail');

    await wrapper.find(SEL_TB_SEC).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ALERT).exists()).toBe(true);

    await wrapper.find(SEL_TB_SEC).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.text()).toContain('Estándar');

    // Abrir formulario, validaciones nombre vacío y passphrase corta
    await wrapper.find('#btn-toggle-add-sec').trigger(EV_CLICK);
    await wrapper.find(SEL_SAVE_SEC).trigger(EV_CLICK);
    expect(wrapper.find(SEL_ALERT).exists()).toBe(true);

    await wrapper.find('#new-sec-name').setValue('sec-new');
    await wrapper.find(SEL_SEC_PASS).setValue('123');
    await wrapper.find(SEL_SAVE_SEC).trigger(EV_CLICK);
    expect(wrapper.find(SEL_ALERT).exists()).toBe(true);

    // Toggle visibilidad contraseña y checkboxes
    await wrapper.find('#btn-toggle-sec-pass').trigger(EV_CLICK);
    expect(wrapper.find(SEL_SEC_PASS).attributes('type')).toBe('text');
    await wrapper.find('#btn-toggle-sec-pass').trigger(EV_CLICK);
    const chks = wrapper.findAll('.rg-add-form .rg-checkbox');
    await chks.at(0)?.setValue(false);
    await chks.at(1)?.setValue(false);

    await wrapper.find(SEL_SEC_PASS).setValue(PASS_VALID);
    const postSpy = vi
      .spyOn(http, 'post')
      .mockRejectedValueOnce({ detail: 'Err create sec' })
      .mockResolvedValueOnce(mcRes('MC Sec Create'));

    await wrapper.find(SEL_SAVE_SEC).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ALERT).text()).toContain('Err create sec');

    await wrapper.find(SEL_SAVE_SEC).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_MC_BADGE).text()).toContain('MC Sec Create');
    expect(wrapper.text()).toContain('No hay perfiles configurados');

    // Re-cargar lista con elemento para probar delete cancel, error y 202
    getSpy.mockResolvedValue({
      status: 200,
      headers: new Headers(),
      data: [
        {
          id: '*s2',
          name: 'sec-2',
          authentication_types: ['wpa3-psk'],
          passphrase_masked: '****',
          wps_disabled: true,
          ft_enabled: true,
        },
      ],
    } as never);
    await wrapper.find(SEL_TB_SEC).trigger(EV_CLICK);
    await flushPromises();

    await wrapper.find(SEL_BTN_DEL).trigger(EV_CLICK);
    await wrapper.find('.btn-confirm-cancel').trigger(EV_CLICK);

    const delSpy = vi
      .spyOn(http, 'delete')
      .mockRejectedValueOnce({ detail: 'Err del sec' })
      .mockResolvedValueOnce(mcRes('MC Sec Del'));

    await wrapper.find(SEL_BTN_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACC).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ALERT).text()).toContain('Err del sec');

    await wrapper.find(SEL_BTN_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACC).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_MC_BADGE).text()).toContain('MC Sec Del');

    window.dispatchEvent(new KeyboardEvent(EV_KEYDOWN, { key: KEY_ESC }));
    await wrapper.find(SEL_CLOSE).trigger(EV_CLICK);
    await wrapper.find(SEL_FOOTER_CLOSE).trigger(EV_CLICK);
    expect(wrapper.emitted(EV_CLOSE)?.length).toBeGreaterThanOrEqual(3);
    expect(postSpy).toHaveBeenCalled();
    expect(delSpy).toHaveBeenCalled();
    wrapper.unmount();
  });

  it('CapsmanSsidModal — validaciones, checkboxes, PATCH y Escape', async () => {
    const wrapper = mount(CapsmanSsidModal, {
      props: { show: true, routerId: ROUTER_ID, editItem: null },
    });

    await wrapper.find(SEL_SAVE_SSID).trigger(EV_CLICK);
    expect(wrapper.find(SEL_ALERT).exists()).toBe(true);

    await wrapper.find('#ssid-cfg-name').setValue('cfg-main');
    await wrapper.find(SEL_SAVE_SSID).trigger(EV_CLICK);
    expect(wrapper.find(SEL_ALERT).exists()).toBe(true);

    await wrapper.find('#ssid-name').setValue('Main-WiFi');
    await wrapper.find('#ssid-client-iso').setValue(false);
    await wrapper.find('#ssid-hide').setValue(true);
    await wrapper.find('#ssid-disabled').setValue(true);

    const postSpy = vi.spyOn(http, 'post').mockRejectedValueOnce({ detail: 'Save SSID err' });
    await wrapper.find(SEL_SAVE_SSID).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ALERT).text()).toContain('Save SSID err');
    expect(postSpy).toHaveBeenCalled();

    await wrapper.setProps({
      editItem: {
        id: '*c1',
        name: 'cfg-edit',
        ssid: 'Edit-WiFi',
        security_profile: 'sec-1',
        client_isolation: false,
        hide_ssid: true,
        disabled: true,
        comment: 'Notas',
      } as never,
    });
    const patchSpy = vi
      .spyOn(http, 'patch')
      .mockResolvedValueOnce({ status: 200, headers: new Headers(), data: {} } as never);
    await wrapper.find('#ssid-sec-profile').setValue('');
    await wrapper.find(SEL_SAVE_SSID).trigger(EV_CLICK);
    await flushPromises();
    expect(patchSpy).toHaveBeenCalledWith(
      `${URL_BASE}/configurations/*c1`,
      expect.objectContaining({ security_profile: undefined }),
    );

    await wrapper.setProps({ editItem: null });
    window.dispatchEvent(new KeyboardEvent(EV_KEYDOWN, { key: KEY_ESC }));
    await wrapper.find(SEL_CLOSE).trigger(EV_CLICK);
    await wrapper.find(SEL_FOOTER_CLOSE).trigger(EV_CLICK);
    expect(wrapper.emitted(EV_CLOSE)?.length).toBeGreaterThanOrEqual(4);
    wrapper.unmount();
  });

  it('CapsmanQuickSetupModal — validaciones, guest deshabilitado y toggles', async () => {
    const wrapper = mount(CapsmanQuickSetupModal, {
      props: { show: true, routerId: ROUTER_ID },
    });

    // Toggle pass visibility
    await wrapper.find('#btn-toggle-corp-pass').trigger(EV_CLICK);
    expect(wrapper.find('#corp-pass').attributes('type')).toBe('text');
    await wrapper.find('#btn-toggle-guest-pass').trigger(EV_CLICK);
    expect(wrapper.find(SEL_GUEST_PASS).attributes('type')).toBe('text');

    // Empty corp SSID
    await wrapper.find('#corp-ssid').setValue('');
    await wrapper.find(SEL_DEPLOY_WIZ).trigger(EV_CLICK);
    expect(wrapper.find(SEL_ALERT).exists()).toBe(true);

    // Valid corp, empty guest SSID
    await wrapper.find('#corp-ssid').setValue('CorpNet');
    await wrapper.find('#corp-pass').setValue(PASS_VALID);
    await wrapper.find(SEL_GUEST_SSID).setValue('');
    await wrapper.find(SEL_DEPLOY_WIZ).trigger(EV_CLICK);
    expect(wrapper.find(SEL_ALERT).exists()).toBe(true);

    // Short guest passphrase
    await wrapper.find(SEL_GUEST_SSID).setValue('GuestNet');
    await wrapper.find(SEL_GUEST_PASS).setValue('123');
    await wrapper.find(SEL_DEPLOY_WIZ).trigger(EV_CLICK);
    expect(wrapper.find(SEL_ALERT).exists()).toBe(true);

    // Invalid guest VLAN
    await wrapper.find(SEL_GUEST_PASS).setValue(PASS_VALID);
    await wrapper.find('#guest-vlan').setValue(5000);
    await wrapper.find(SEL_DEPLOY_WIZ).trigger(EV_CLICK);
    expect(wrapper.find(SEL_ALERT).exists()).toBe(true);

    // Disable guest network + deploy error catch
    await wrapper.find('#enable-guest-toggle').setValue(false);
    expect(wrapper.find(SEL_GUEST_SSID).exists()).toBe(false);
    const postSpy = vi.spyOn(http, 'post').mockRejectedValueOnce({ detail: 'Deploy err' });
    await wrapper.find(SEL_DEPLOY_WIZ).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ALERT).text()).toContain('Deploy err');
    expect(postSpy).toHaveBeenCalled();

    window.dispatchEvent(new KeyboardEvent(EV_KEYDOWN, { key: KEY_ESC }));
    await wrapper.find(SEL_CLOSE).trigger(EV_CLICK);
    await wrapper.find(SEL_FOOTER_CLOSE).trigger(EV_CLICK);
    expect(wrapper.emitted(EV_CLOSE)?.length).toBeGreaterThanOrEqual(3);
    wrapper.unmount();
  });

  it('CapsmanProvisioningModal — 202 MC, fallbacks, errores y Escape', async () => {
    vi.spyOn(http, 'get')
      .mockRejectedValueOnce({ response: { data: { detail: 'Prov fetch err' } } })
      .mockResolvedValue({
        status: 200,
        headers: new Headers(),
        data: [
          {
            id: '*p1',
            name: 'prov-1',
            action: 'create-enabled',
            master_configuration: 'cfg-1',
            slave_configurations: [],
            supported_bands: [],
            identity_regex: '.*',
          },
        ],
      } as never);

    const wrapper = mount(CapsmanProvisioningModal, {
      props: { show: false, routerId: ROUTER_ID },
    });
    await wrapper.setProps({ show: true });
    await flushPromises();
    expect(wrapper.find(SEL_ALERT).text()).toContain('Prov fetch err');

    await wrapper.find('#btn-refresh-prov-rules').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.text()).toContain('Todas');

    // Abrir form, limpiar name e identity_regex para cubrir fallbacks
    await wrapper.find('#btn-toggle-add-prov').trigger(EV_CLICK);
    await wrapper.find('#prov-name').setValue('');
    await wrapper.find('#prov-action').setValue('none');
    await wrapper.find('#prov-master').setValue('cfg-main');
    await wrapper.find('#prov-regex').setValue('');
    await wrapper.find('#prov-comment').setValue('Regla APs');

    const postSpy = vi
      .spyOn(http, 'post')
      .mockRejectedValueOnce({ detail: 'Prov create err' })
      .mockResolvedValueOnce(mcRes('MC Prov Create'));

    await wrapper.find('#btn-save-prov-rule').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ALERT).text()).toContain('Prov create err');

    await wrapper.find('#btn-save-prov-rule').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_MC_BADGE).text()).toContain('MC Prov Create');

    // Delete cancel, error y 202 MC
    await wrapper.find(SEL_BTN_DEL).trigger(EV_CLICK);
    await wrapper.find('.btn-confirm-cancel').trigger(EV_CLICK);

    const delSpy = vi
      .spyOn(http, 'delete')
      .mockRejectedValueOnce({ detail: 'Prov del err' })
      .mockResolvedValueOnce(mcRes('MC Prov Del'));

    await wrapper.find(SEL_BTN_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACC).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ALERT).text()).toContain('Prov del err');

    await wrapper.find(SEL_BTN_DEL).trigger(EV_CLICK);
    await wrapper.find(SEL_CONFIRM_ACC).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_MC_BADGE).text()).toContain('MC Prov Del');

    window.dispatchEvent(new KeyboardEvent(EV_KEYDOWN, { key: KEY_ESC }));
    await wrapper.find(SEL_CLOSE).trigger(EV_CLICK);
    await wrapper.find(SEL_FOOTER_CLOSE).trigger(EV_CLICK);
    expect(wrapper.emitted(EV_CLOSE)?.length).toBeGreaterThanOrEqual(3);
    expect(postSpy).toHaveBeenCalled();
    expect(delSpy).toHaveBeenCalled();
    wrapper.unmount();
  });
});
