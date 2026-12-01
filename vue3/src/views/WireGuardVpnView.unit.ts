/* eslint-disable sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { defineComponent, h, KeepAlive, ref } from 'vue';
import { mount, flushPromises } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import WireGuardVpnView from './WireGuardVpnView.vue';
import { http } from '@/api/httpClient';
import { useWebFigStore } from '@/stores/useWebFigStore';
import { useI18n } from '@/composables/useI18n';

vi.mock('vue-router', () => ({
  useRoute: () => ({
    params: { routerId: 'r-wg-1' },
    path: '/routers/r-wg-1/webfig/wireguard',
  }),
  useRouter: () => ({
    push: vi.fn(),
  }),
}));

describe('WireGuardVpnView.vue — Túneles WireGuard, Peers y KeepAlive', () => {
  beforeEach(() => {
    globalThis.localStorage?.clear?.();
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    useI18n().setLocale('es');
  });

  afterEach(() => {
    useI18n().setLocale('es');
  });

  it('carga interfaces y peers WireGuard normalizando campos MikroTik y ejecuta CRUD completo', async () => {
    const getSpy = vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/wireguard/peers')) {
        return {
          status: 200,
          data: [
            {
              '.id': '*P1',
              interface: 'wg0',
              'public-key': 'peer-pub-key-123',
              'allowed-address': '10.250.0.10/32',
              'endpoint-address': '203.0.113.50',
              'endpoint-port': '51820',
              'last-handshake': '12s',
              disabled: 'false',
            },
          ],
          headers: new Headers(),
        };
      }
      return {
        status: 200,
        data: [
          {
            '.id': '*I1',
            name: 'wg0',
            'listen-port': '13231',
            mtu: 1420,
            'public-key': 'iface-pub-key-xyz',
            running: 'true',
            disabled: 'false',
          },
        ],
        headers: new Headers(),
      };
    });

    const postSpy = vi.spyOn(http, 'post').mockResolvedValue({
      status: 200,
      data: { ret: '*I2' },
      headers: new Headers(),
    });
    const patchSpy = vi.spyOn(http, 'patch').mockResolvedValue({
      status: 200,
      data: { status: 'ok' },
      headers: new Headers(),
    });
    const deleteSpy = vi.spyOn(http, 'delete').mockResolvedValue({
      status: 200,
      data: { status: 'ok' },
      headers: new Headers(),
    });

    const wrapper = mount(WireGuardVpnView);
    await flushPromises();

    expect(getSpy).toHaveBeenCalledWith('/api/v1/routers/r-wg-1/webfig/interfaces/wireguard');
    expect(wrapper.text()).toContain('wg0');
    expect(wrapper.text()).toContain('iface-pub-key-xyz');

    // Crear interfaz WireGuard via modal
    const createIfaceBtn = wrapper
      .findAll('button')
      .find((b) => b.text().includes('Crear Interfaz WireGuard'));
    expect(createIfaceBtn).toBeDefined();
    await createIfaceBtn!.trigger('click');
    await wrapper.find('#wg-name').setValue('wg-branch');
    await wrapper.find('form').trigger('submit.prevent');
    await flushPromises();

    expect(postSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-wg-1/webfig/interfaces/wireguard',
      expect.objectContaining({ name: 'wg-branch' }),
    );
    expect(wrapper.text()).toContain('Interfaz WireGuard "wg-branch" creada exitosamente');

    // Cambiar a pestaña Peers y crear peer
    const peersTab = wrapper.findAll('.tab-btn')[1];
    await peersTab.trigger('click');
    await flushPromises();

    expect(getSpy).toHaveBeenCalledWith('/api/v1/routers/r-wg-1/webfig/interfaces/wireguard/peers');
    expect(wrapper.text()).toContain('peer-pub-key-123');
    expect(wrapper.text()).toContain('10.250.0.10/32');

    const addPeerBtn = wrapper
      .findAll('button')
      .find((b) => b.text().includes('Agregar Peer WireGuard'));
    await addPeerBtn!.trigger('click');
    await wrapper.find('#peer-pubkey').setValue('new-peer-key-456=');
    await wrapper.find('form').trigger('submit.prevent');
    await flushPromises();

    expect(postSpy).toHaveBeenCalledWith(
      '/api/v1/routers/r-wg-1/webfig/interfaces/wireguard/peers',
      expect.objectContaining({ public_key: 'new-peer-key-456=' }),
    );

    // Editar y eliminar peer desde botones de tabla
    await wrapper.find('button[title="Editar Peer WireGuard"]').trigger('click');
    await wrapper.find('#edit-peer-comment').setValue('Peer actualizado');
    await wrapper.find('form').trigger('submit.prevent');
    await flushPromises();
    expect(patchSpy).toHaveBeenCalled();

    await wrapper.find('button[title="Eliminar Peer WireGuard"]').trigger('click');
    await flushPromises();
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(true);
    await wrapper.find('.btn-confirm-cancel').trigger('click');
    await flushPromises();
    expect(deleteSpy).not.toHaveBeenCalled();

    await wrapper.find('button[title="Eliminar Peer WireGuard"]').trigger('click');
    await flushPromises();
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();
    expect(deleteSpy).toHaveBeenCalled();
    wrapper.unmount();
  });

  it('maneja intercepción Maker-Checker HTTP 202 y limpia listener en KeepAlive onDeactivated', async () => {
    const webFigStore = useWebFigStore();
    const spyMc = vi.spyOn(webFigStore, 'notifyMakerCheckerPending');

    const getSpy = vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: [],
      headers: new Headers(),
    });
    vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 202,
      data: { detail: 'Aprobación requerida por Supervisor' },
      isMakerCheckerIntercepted: true,
      headers: new Headers(),
    });

    const showWg = ref(true);
    const Host = defineComponent({
      setup() {
        return () =>
          h(KeepAlive, null, {
            default: () => (showWg.value ? h(WireGuardVpnView) : h('div', 'otro')),
          });
      },
    });

    const wrapper = mount(Host);
    await flushPromises();
    const initialCalls = getSpy.mock.calls.length;

    // Mientras está activa, rosgrid:webfig-refresh recarga
    window.dispatchEvent(
      new CustomEvent('rosgrid:webfig-refresh', { detail: { forceRefresh: true } }),
    );
    await flushPromises();
    expect(getSpy.mock.calls.length).toBe(initialCalls + 1);

    // Desactivar en KeepAlive debe remover listener
    showWg.value = false;
    await flushPromises();
    window.dispatchEvent(
      new CustomEvent('rosgrid:webfig-refresh', { detail: { forceRefresh: true } }),
    );
    await flushPromises();
    expect(getSpy.mock.calls.length).toBe(initialCalls + 1);

    // Reactivar en KeepAlive debe volver a enlazar exactamente 1 listener
    showWg.value = true;
    await flushPromises();
    window.dispatchEvent(
      new CustomEvent('rosgrid:webfig-refresh', { detail: { forceRefresh: true } }),
    );
    await flushPromises();
    expect(getSpy.mock.calls.length).toBe(initialCalls + 2);

    // Simular 202 Maker-Checker al crear interfaz
    const wgComp = wrapper.findComponent(WireGuardVpnView);
    const createBtn = wgComp
      .findAll('button')
      .find((b) => b.text().includes('Crear Interfaz WireGuard'));
    await createBtn!.trigger('click');
    await wgComp.find('#wg-name').setValue('wg-mc');
    await wgComp.find('form').trigger('submit.prevent');
    await flushPromises();

    expect(spyMc).toHaveBeenCalled();
    expect(wgComp.text()).toContain('Aprobación requerida por Supervisor');
  });

  it('traduce la vista WireGuard al inglés al activar setLocale("en")', async () => {
    useI18n().setLocale('en');
    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: [],
      headers: new Headers(),
    });

    const wrapper = mount(WireGuardVpnView);
    await flushPromises();

    expect(wrapper.text()).toContain('Modern WireGuard VPN (RouterOS v7)');
    expect(wrapper.text()).toContain('Tunnel Interfaces');
    expect(wrapper.text()).toContain('Peers & Public Keys');
    expect(wrapper.text()).toContain('+ Create WireGuard Interface');
    wrapper.unmount();
  });

  it('conserva Safe Mode ante error 422 y oculta botones de escritura para AUDITOR', async () => {
    const webFigStore = useWebFigStore();
    webFigStore.startSafeModeCountdown(55);
    const stopSpy = vi.spyOn(webFigStore, 'stopSafeMode');

    const { useAuthStore } = await import('@/stores/useAuthStore');
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'u-l2',
      username: 'ops_l2',
      email: 'ops@rosgrid.local',
      role: 'SUPPORT_L2',
      tenant_id: 't-1',
      tenant_slug: 'corp',
      totp_enabled: false,
    });

    vi.spyOn(http, 'get').mockResolvedValue({ status: 200, data: [], headers: new Headers() });
    vi.spyOn(http, 'post').mockRejectedValueOnce({ status: 422, detail: 'Puerto inválido' });

    const wrapper = mount(WireGuardVpnView);
    await flushPromises();

    const createBtn = wrapper.findAll('button').find((b) => b.text().includes('Crear'));
    expect(createBtn).toBeDefined();
    await createBtn!.trigger('click');
    await wrapper.find('#wg-name').setValue('wg-bad');
    await wrapper.find('form').trigger('submit.prevent');
    await flushPromises();

    expect(stopSpy).not.toHaveBeenCalled();
    expect(webFigStore.isSafeModeActive).toBe(true);
    expect(wrapper.text()).toContain('Puerto inválido');

    authStore.setAuth({
      id: 'u-aud',
      username: 'auditor',
      email: 'aud@rosgrid.local',
      role: 'AUDITOR',
      tenant_id: 't-1',
      tenant_slug: 'corp',
      totp_enabled: false,
    });
    await flushPromises();
    expect(wrapper.findAll('button').some((b) => b.text().includes('Crear'))).toBe(false);
    wrapper.unmount();
  });
});
