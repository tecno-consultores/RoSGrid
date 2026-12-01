// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { defineComponent, h, KeepAlive, ref } from 'vue';
import { mount, flushPromises } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { http } from '@/api/httpClient';
import { useI18n } from '@/composables/useI18n';
import { useInventoryStore } from '@/stores/useInventoryStore';
import RscGitDiffViewer from './RscGitDiffViewer.vue';
import WireGuardVpnView from './WireGuardVpnView.vue';

let mockRouteParams: Record<string, string> = { routerId: 'r-01' };
let mockRoutePath = '/routers/r-01/webfig/backups';

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: mockRouteParams, path: mockRoutePath }),
  useRouter: () => ({ push: vi.fn() }),
}));

const EV_CLICK = 'click';
const EV_SUBMIT = 'submit.prevent';
const EV_KEYDOWN = 'keydown';
const SEL_MODAL_CLOSE = '.btn-close';
const SEL_MODAL_SEC = '.modal-footer .btn-secondary';
const SEL_BANNER_OK = '.banner--success';
const SEL_BANNER_ERR = '.banner--error';
const SEL_DIFF_ERR = '.alert--error';
const SEL_DIFF_BTN = '.diff-header-actions .btn--primary';
const SEL_HDR_PRIMARY = '.header-actions .btn-primary';
const SEL_EDIT_IFACE = 'button[title="Editar interfaz de túnel WireGuard"]';
const SEL_DEL_IFACE = 'button[title="Eliminar interfaz de túnel WireGuard"]';
const SEL_EDIT_PEER = 'button[title="Editar Peer WireGuard"]';
const URL_BACKUPS = '/api/v1/routers/r-01/backups';
const URL_DIFF = '/api/v1/routers/r-01/backups/diff';
const URL_WG = '/api/v1/routers/r-01/webfig/interfaces/wireguard';
const URL_WG_PEERS = '/api/v1/routers/r-01/webfig/interfaces/wireguard/peers';
const TS_ISO = '2026-11-10T10:00:00Z';

describe('RscGitDiffViewer & WireGuardVpnView — Cobertura de Ramas', () => {
  beforeEach(() => {
    mockRouteParams = { routerId: 'r-01' };
    mockRoutePath = '/routers/r-01/webfig/backups';
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    useI18n().setLocale('es');
    globalThis.URL.createObjectURL = vi.fn(() => 'blob:mock-dl');
    globalThis.URL.revokeObjectURL = vi.fn();
  });

  afterEach(() => {
    useI18n().setLocale('es');
  });

  it('RscGitDiffViewer — Myers/LCS, unified parser, teclado n/p y KeepAlive', async () => {
    const getSpy = vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/backups/diff')) {
        return {
          status: 200,
          headers: new Headers(),
          data: {
            base_content: [
              '/ip address',
              'add address=192.168.88.1/24 interface=bridge1',
              'add address=10.0.0.1/24 interface=ether2',
              '/system identity set name=Core',
            ].join('\n'),
            target_content: [
              '/ip address',
              'add address=192.168.88.1/24 interface=bridge1',
              'add address=10.0.0.2/24 interface=ether2',
              'add address=172.16.0.1/24 interface=ether3',
              '/system identity set name=Core',
            ].join('\n'),
            unified_diff_text: '',
          },
        } as never;
      }
      if (url.includes('/download')) {
        return { status: 200, headers: new Headers(), data: '/system note\n' } as never;
      }
      if (url === URL_BACKUPS) {
        return {
          status: 200,
          headers: new Headers(),
          data: {
            items: [
              {
                id: 'bk-1',
                ros_version_at_backup: '7.18',
                rsc_sha256_hash: 'abcdef1234567890',
                diff_lines_added: 2,
                diff_lines_removed: 1,
                rsc_size_bytes: 1200,
                created_at: TS_ISO,
                has_binary_backup: true,
              },
              { id: 'bk-2', created_at: TS_ISO, has_binary_backup: false },
            ],
          },
        } as never;
      }
      return { status: 200, headers: new Headers(), data: {} } as never;
    });

    const showRef = ref(true);
    const HostComp = defineComponent({
      setup() {
        return () =>
          h(KeepAlive, null, {
            default: () => (showRef.value ? h(RscGitDiffViewer) : h('div', 'hidden')),
          });
      },
    });
    const host = mount(HostComp);
    await flushPromises();
    const wrapper = host.findComponent(RscGitDiffViewer);

    expect(wrapper.find('h2#diff-title').exists()).toBe(true);
    expect(wrapper.findAll('.diff-row--removed').length).toBeGreaterThan(0);
    expect(wrapper.findAll('.diff-row--added').length).toBeGreaterThan(0);

    // Navegar diferencias en modo split (teclas n y p) e ignorar si es un input
    window.dispatchEvent(new KeyboardEvent(EV_KEYDOWN, { key: 'n' }));
    await flushPromises();
    window.dispatchEvent(new KeyboardEvent(EV_KEYDOWN, { key: 'p' }));
    await flushPromises();
    const dummyInput = document.createElement('input');
    const evIgnored = new KeyboardEvent(EV_KEYDOWN, { key: 'n' });
    Object.defineProperty(evIgnored, 'target', { value: dummyInput });
    window.dispatchEvent(evIgnored);

    // Cambiar a modo unified y probar unified_diff_text con hunk válido e inválido
    await wrapper.findAll('.btn-toggle').at(1)?.trigger(EV_CLICK);
    expect(wrapper.find('.diff-unified-container').exists()).toBe(true);

    getSpy.mockResolvedValueOnce({
      status: 200,
      headers: new Headers(),
      data: {
        unified_diff_text: [
          '--- a/cfg.rsc',
          '+++ b/cfg.rsc',
          '@@ -1,2 +1,3 @@',
          ' /ip dns',
          '-set servers=8.8.8.8',
          '+set servers=1.1.1.1',
          '+set allow-remote-requests=yes',
          '@@ -10 +10 @@',
          '@@ bad-hunk',
        ].join('\n'),
      },
    } as never);
    await wrapper.findAll('.backup-card .btn-text').at(1)?.trigger(EV_CLICK);
    await flushPromises();
    window.dispatchEvent(new KeyboardEvent(EV_KEYDOWN, { key: 'n' }));
    await flushPromises();

    // Seleccionar tarjeta con teclado (enter y space)
    const cards = wrapper.findAll('.backup-card');
    await cards.at(1)?.trigger('keydown.enter');
    await cards.at(0)?.trigger('keydown.space');

    // Descargar .backup binario (habilitado en bk-1) y simular error en descarga
    const dlBtns = cards.at(0)?.findAll('.btn-icon');
    await dlBtns?.at(1)?.trigger(EV_CLICK);
    await flushPromises();
    expect(getSpy).toHaveBeenCalledWith(expect.stringContaining('format=backup'), {
      responseType: 'blob',
    });

    getSpy.mockRejectedValueOnce({ detail: 'Download error' });
    await dlBtns?.at(0)?.trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_DIFF_ERR).text()).toContain('Download error');

    // Trigger backup deduplicado + error con response.data.detail y fallback vacío
    const postSpy = vi
      .spyOn(http, 'post')
      .mockResolvedValueOnce({
        status: 200,
        headers: new Headers(),
        data: { status: 'IDENTICAL_SKIPPED_DEDUPLICATED' },
      } as never)
      .mockRejectedValueOnce({ response: { data: { detail: 'Timeout ROS' } } })
      .mockRejectedValueOnce({});

    await wrapper.find(SEL_DIFF_BTN).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find('.alert--success').text()).toContain('deduplicación');

    await wrapper.find(SEL_DIFF_BTN).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_DIFF_ERR).text()).toContain('Timeout ROS');

    await wrapper.find(SEL_DIFF_BTN).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_DIFF_ERR).exists()).toBe(true);
    expect(postSpy).toHaveBeenCalled();

    // KeepAlive deactivate & reactivate
    showRef.value = false;
    await flushPromises();
    showRef.value = true;
    await flushPromises();
    host.unmount();
  });

  it('RscGitDiffViewer — sin routerId, búsqueda batch, FAILED (L1103) y errores', async () => {
    mockRouteParams = {};
    mockRoutePath = '/backups-diff';
    const invStore = useInventoryStore();
    invStore.routers = [
      {
        id: 'r-a',
        display_name: 'Alpha-Core',
        ip_address: '',
        api_base_url: 'https://10.1.1.1:443/rest',
        operational_status: 'ONLINE',
        admin_state: 'PRODUCTION',
      } as never,
      {
        id: 'r-b',
        display_name: 'Beta-Edge',
        ip_address: '10.1.1.2',
        operational_status: 'OFFLINE',
        admin_state: 'PRODUCTION',
      } as never,
    ];

    const getSpy = vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes(URL_DIFF)) {
        throw new Error('Diff fail');
      }
      return { status: 200, headers: new Headers(), data: { items: [] } } as never;
    });

    const wrapper = mount(RscGitDiffViewer);
    await flushPromises();

    // Cambiar router en select y probar error en loadBackups
    getSpy.mockRejectedValueOnce({ message: 'Load bk fail' });
    await wrapper.find('.diff-header-actions select.form-select').setValue('r-b');
    await flushPromises();
    expect(wrapper.find(SEL_DIFF_ERR).text()).toContain('Load bk fail');

    // Abrir modal batch, filtrar por búsqueda, ejecutar batch con FAILED y luego catch
    await wrapper.find('#btn-open-batch-backup').trigger(EV_CLICK);
    await wrapper.find('#batch-backup-search').setValue('Beta');
    expect(wrapper.findAll('.batch-router-item')).toHaveLength(1);
    await wrapper.find('#batch-backup-search').setValue('');
    await wrapper.find('#btn-batch-select-all').trigger(EV_CLICK);

    const postSpy = vi
      .spyOn(http, 'post')
      .mockResolvedValueOnce({
        status: 200,
        headers: new Headers(),
        data: {
          total_requested: 2,
          created_count: 1,
          deduplicated_count: 0,
          failed_count: 1,
          results: [
            { router_id: 'r-a', display_name: 'Alpha-Core', status: 'CREATED', message: 'OK' },
            {
              router_id: 'r-b',
              display_name: 'Beta-Edge',
              status: 'FAILED',
              message: 'Timeout SSH',
            },
          ],
        },
      } as never)
      .mockRejectedValueOnce({ detail: 'Batch failed' });

    await wrapper.find('#btn-execute-batch-backup').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find('.batch-results-summary').text()).toContain('1 Fallidos');
    expect(wrapper.find('.batch-results-list').text()).toContain('Timeout SSH');

    await wrapper.find('#btn-execute-batch-backup').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_DIFF_ERR).text()).toContain('Batch failed');
    expect(postSpy).toHaveBeenCalled();

    await wrapper.find('.batch-modal-backdrop').trigger(EV_CLICK);
    expect(wrapper.find('#modal-batch-backup').exists()).toBe(false);
    wrapper.unmount();
  });

  it('WireGuardVpnView — editar/eliminar iface (L733/L744) y peer (L686/L813)', async () => {
    const getSpy = vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/wireguard/peers')) {
        return {
          status: 200,
          headers: new Headers(),
          data: {
            items: [
              {
                interface: 'wg1',
                public_key: 'pk-peer-1',
                allowed_address: '10.0.0.2/32',
                endpoint_address: '198.51.100.1',
                endpoint_port: 51820,
                disabled: 'true',
              },
            ],
          },
        } as never;
      }
      return {
        status: 200,
        headers: new Headers(),
        data: {
          items: [
            {
              name: 'wg1',
              listen_port: 13232,
              mtu: 1420,
              public_key: 'pk-iface-1',
              running: 'false',
              disabled: 'true',
              comment: 'WAN WG',
            },
          ],
        },
      } as never;
    });

    const mcRes = {
      status: 202,
      isMakerCheckerIntercepted: true,
      data: { detail: 'MC Pendiente' },
      headers: new Headers(),
    };
    const postSpy = vi.spyOn(http, 'post').mockResolvedValue(mcRes as never);
    const patchSpy = vi
      .spyOn(http, 'patch')
      .mockResolvedValueOnce({ status: 200, headers: new Headers(), data: { ok: true } } as never)
      .mockResolvedValueOnce(mcRes as never)
      .mockRejectedValueOnce({ detail: 'Patch fail' });
    const delSpy = vi
      .spyOn(http, 'delete')
      .mockResolvedValueOnce({ status: 200, headers: new Headers(), data: { ok: true } } as never)
      .mockRejectedValueOnce({ detail: 'Del fail' });

    const wrapper = mount(WireGuardVpnView);
    await flushPromises();
    expect(wrapper.text()).toContain('Detenida');

    // Editar interfaz: abrir, probar close/cancel/backdrop, editar listen_port y mtu (L733, L744)
    await wrapper.find(SEL_EDIT_IFACE).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CLOSE).trigger(EV_CLICK);
    await wrapper.find(SEL_EDIT_IFACE).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_SEC).trigger(EV_CLICK);
    await wrapper.find(SEL_EDIT_IFACE).trigger(EV_CLICK);
    await wrapper.find('#edit-wg-port').setValue(13235);
    await wrapper.find('#edit-wg-mtu').setValue(1400);
    await wrapper.find('#edit-wg-comment').setValue('Editada');
    await wrapper.find('form').trigger(EV_SUBMIT);
    await flushPromises();
    expect(patchSpy).toHaveBeenCalledWith(
      `${URL_WG}/wg1`,
      expect.objectContaining({ listen_port: 13235, mtu: 1400 }),
    );
    expect(wrapper.find(SEL_BANNER_OK).exists()).toBe(true);

    // 202 MC en update iface + backdrop close
    await wrapper.find(SEL_EDIT_IFACE).trigger(EV_CLICK);
    await wrapper.find('form').trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_OK).text()).toContain('MC Pendiente');

    await wrapper.find(SEL_EDIT_IFACE).trigger(EV_CLICK);
    await wrapper.find('form').trigger(EV_SUBMIT);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_ERR).text()).toContain('Patch fail');
    await wrapper.find('.modal-backdrop').trigger(EV_CLICK);

    // Eliminar interfaz: cancelar y confirmar (200 y luego error catch)
    await wrapper.find(SEL_DEL_IFACE).trigger(EV_CLICK);
    await wrapper.find('.btn-confirm-cancel').trigger(EV_CLICK);
    await wrapper.find(SEL_DEL_IFACE).trigger(EV_CLICK);
    await wrapper.find('.btn-confirm-accept').trigger(EV_CLICK);
    await flushPromises();
    expect(delSpy).toHaveBeenCalledWith(`${URL_WG}/wg1`);

    await wrapper.find(SEL_DEL_IFACE).trigger(EV_CLICK);
    await wrapper.find('.btn-confirm-accept').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_ERR).text()).toContain('Del fail');

    // Crear interfaz: cancel y backdrop
    await wrapper.find(SEL_HDR_PRIMARY).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_SEC).trigger(EV_CLICK);
    await wrapper.find(SEL_HDR_PRIMARY).trigger(EV_CLICK);
    await wrapper.find('.modal-backdrop').trigger(EV_CLICK);

    // Cambiar a Peers: crear con endpoint_port (L686) y editar peer con endpoint_port (L813)
    const tabs = wrapper.findAll('.tab-btn');
    await tabs.at(1)?.trigger(EV_CLICK);
    await flushPromises();

    await wrapper.find(SEL_HDR_PRIMARY).trigger(EV_CLICK);
    await wrapper.find('#peer-pubkey').setValue('pk-new=');
    await wrapper.find('#peer-eport').setValue(51825);
    await wrapper.find('form').trigger(EV_SUBMIT);
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith(
      URL_WG_PEERS,
      expect.objectContaining({ endpoint_port: 51825 }),
    );

    await wrapper.find(SEL_EDIT_PEER).trigger(EV_CLICK);
    await wrapper.find('#edit-peer-eport').setValue(51829);
    patchSpy.mockResolvedValueOnce({ status: 200, headers: new Headers(), data: {} } as never);
    await wrapper.find('form').trigger(EV_SUBMIT);
    await flushPromises();
    expect(patchSpy).toHaveBeenLastCalledWith(
      `${URL_WG_PEERS}/wg1-pk-peer-1`,
      expect.objectContaining({ endpoint_port: 51829 }),
    );

    await wrapper.find(SEL_EDIT_PEER).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_SEC).trigger(EV_CLICK);
    await wrapper.find(SEL_EDIT_PEER).trigger(EV_CLICK);
    await wrapper.find(SEL_MODAL_CLOSE).trigger(EV_CLICK);

    // Refresh y loadData catch + volver a tab interfaces
    getSpy.mockRejectedValueOnce({ message: 'WG err' });
    await wrapper.find('#btn-webfig-refresh').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_ERR).text()).toContain('WG err');

    await tabs.at(0)?.trigger(EV_CLICK);
    await flushPromises();
    wrapper.unmount();
  });
});
