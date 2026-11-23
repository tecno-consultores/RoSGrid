/* eslint-disable sonarjs/no-duplicate-string, security/detect-object-injection */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { http } from '@/api/httpClient';
import { useAuthStore } from '@/stores/useAuthStore';
import { useWebFigStore } from '@/stores/useWebFigStore';
import { useInventoryStore } from '@/stores/useInventoryStore';
import ConfigTemplateEditorModal from '@/components/operations/ConfigTemplateEditorModal.vue';
import RgFirewallRuleModal from '@/components/webfig/RgFirewallRuleModal.vue';
import SubscribersMapView from '@/views/SubscribersMapView.vue';
import FirewallRulesView from '@/views/FirewallRulesView.vue';
import LiveToolsDiagnosticsView from '@/views/LiveToolsDiagnosticsView.vue';
import NocWallboardView from '@/views/NocWallboardView.vue';
import EnterpriseComplianceView from '@/views/EnterpriseComplianceView.vue';
import RouterInventoryView from '@/views/RouterInventoryView.vue';
import IpAddressesAndDhcpView from '@/views/IpAddressesAndDhcpView.vue';
import Ipv6DualStackView from '@/views/Ipv6DualStackView.vue';
import PppAndQueuesView from '@/views/PppAndQueuesView.vue';
import DynamicLayer2ResourceView from '@/views/DynamicLayer2ResourceView.vue';

const mockPush = vi.fn().mockResolvedValue(undefined);
const mockReplace = vi.fn().mockResolvedValue(undefined);
const mockRouteState: {
  params: Record<string, string>;
  query: Record<string, string>;
  path: string;
} = {
  params: { routerId: 'r-ola2-1', rosPath: 'system/identity' },
  query: {},
  path: '/routers/r-ola2-1/webfig/ip',
};

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: mockPush, replace: mockReplace }),
  useRoute: () => mockRouteState,
}));

describe('Spec 117 Ola 2 — Confiabilidad, Telemetría Real, Safe Mode y Fail-Closed UI', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    mockRouteState.params = { routerId: 'r-ola2-1', rosPath: 'system/identity' };
    mockRouteState.query = {};
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('ConfigTemplateEditorModal — rompe recursión mutua entre syncRawToSteps y updatePreview en modo JSON', async () => {
    const wrapper = mount(ConfigTemplateEditorModal, {
      props: { isOpen: true, templateToEdit: null },
    });
    const rawBtn = wrapper.findAll('button').find((b) => b.text().includes('JSON'));
    if (rawBtn) {
      await rawBtn.trigger('click');
    }
    const vm = wrapper.vm as unknown as {
      rawJsonMode: boolean;
      rawJsonText: string;
      updatePreview: () => void;
      syncRawToSteps: () => void;
    };
    vm.rawJsonMode = true;
    vm.rawJsonText = JSON.stringify([
      { method: 'PATCH', endpoint: '/ip/dns', payload: { servers: '{{ dns }}' } },
    ]);
    expect(() => {
      vm.syncRawToSteps();
      vm.updatePreview();
    }).not.toThrow();
    wrapper.unmount();
  });

  it('RgFirewallRuleModal — muestra y envía to_addresses y to_ports cuando action es src-nat', async () => {
    const wrapper = mount(RgFirewallRuleModal, {
      props: {
        isOpen: true,
        isEditing: false,
        tableType: 'nat',
        proto: 'ip',
        initialRule: null,
        existingRules: [],
      },
    });
    await wrapper.find('#rule-action').setValue('src-nat');
    expect(wrapper.find('#rule-to-addr').exists()).toBe(true);
    expect(wrapper.find('#rule-to-ports').exists()).toBe(true);
    expect(wrapper.text()).toContain('IP Traducida');
    await wrapper.find('#rule-to-addr').setValue('203.0.113.10');
    await wrapper.find('#rule-to-ports').setValue('10000-20000');
    await wrapper.find('form').trigger('submit.prevent');
    const emitted = wrapper.emitted('save');
    expect(emitted).toBeTruthy();
    expect(emitted![0][0]).toMatchObject({
      action: 'src-nat',
      to_addresses: '203.0.113.10',
      to_ports: '10000-20000',
    });
    wrapper.unmount();
  });

  it('SubscribersMapView — no fabrica latencia/loss sintéticos y cancela setInterval si se desmonta durante await', async () => {
    let resolveSubs!: (val: unknown) => void;
    vi.spyOn(http, 'get').mockImplementation((url: string) => {
      if (url.includes('/api/v1/subscriber-devices')) {
        return new Promise((resolve) => {
          resolveSubs = resolve;
        }) as never;
      }
      return Promise.resolve({ status: 200, data: [], headers: new Headers() });
    });
    const intervalSpy = vi.spyOn(globalThis, 'setInterval');
    const wrapper = mount(SubscribersMapView, {
      global: { stubs: { UnifiedNetworkMap: true, RouterLink: true } },
    });
    wrapper.unmount();
    resolveSubs({
      status: 200,
      data: [
        { id: 'sub-real-1', endpoint_identifier: 'cli-real', last_reachability_status: 'ONLINE' },
      ],
      headers: new Headers(),
    });
    await flushPromises();
    expect(intervalSpy).not.toHaveBeenCalled();

    // Montaje completo verifica ausencia de 55ms/22ms fabricados
    vi.spyOn(http, 'get').mockImplementation((url: string) => {
      if (url.includes('/api/v1/subscriber-devices')) {
        return Promise.resolve({
          status: 200,
          data: [
            { id: 's-1', endpoint_identifier: 'cli-1', last_reachability_status: 'ONLINE' },
            { id: 's-2', endpoint_identifier: 'cli-2', last_reachability_status: 'ONLINE' },
          ],
          headers: new Headers(),
        });
      }
      return Promise.resolve({ status: 200, data: [], headers: new Headers() });
    });
    const mounted = mount(SubscribersMapView, {
      global: { stubs: { UnifiedNetworkMap: true, RouterLink: true } },
    });
    await flushPromises();
    const vm = mounted.vm as unknown as {
      onus: Array<{ ping_latency_ms: number | null; packet_loss_pct: number | null }>;
    };
    expect(vm.onus[0].ping_latency_ms).toBeNull();
    expect(vm.onus[1].ping_latency_ms).toBeNull();
    expect(vm.onus[0].packet_loss_pct).toBeNull();
    mounted.unmount();
  });

  it('FirewallRulesView — restaura orden previo al fallar reorder sin apagar Safe Mode activo', async () => {
    const webFigStore = useWebFigStore();
    webFigStore.startSafeModeCountdown(60, { job_name: 'sm-fw-keep' });

    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: [
        { '.id': '*1', id: '*1', chain: 'input', action: 'accept' },
        { '.id': '*2', id: '*2', chain: 'input', action: 'drop' },
      ],
      headers: new Headers(),
    });
    vi.spyOn(http, 'post').mockRejectedValueOnce({ detail: 'RouterOS move error' });

    const wrapper = mount(FirewallRulesView, {
      global: {
        stubs: { RgDataTable: true, RgFirewallRuleModal: true, RgTableActionsToolbar: true },
      },
    });
    await flushPromises();
    const vm = wrapper.vm as unknown as {
      rulesList: Array<{ id: string }>;
      handleReorder: (e: {
        fromIndex: number;
        toIndex: number;
        row: { id: string };
      }) => Promise<void>;
      errorMessage: string;
    };
    await vm.handleReorder({ fromIndex: 0, toIndex: 1, row: vm.rulesList[0] });
    expect(vm.rulesList.map((r) => r.id)).toEqual(['*1', '*2']);
    expect(vm.errorMessage).toContain('RouterOS move error');
    expect(webFigStore.isSafeModeActive).toBe(true);
    wrapper.unmount();
  });

  it('LiveToolsDiagnosticsView — muestra banner de error real ante fallo de herramienta', async () => {
    vi.spyOn(http, 'get').mockResolvedValue({ status: 200, data: [], headers: new Headers() });
    vi.spyOn(http, 'post').mockRejectedValueOnce({ detail: 'Permiso insuficiente' });

    const wrapper = mount(LiveToolsDiagnosticsView);
    await flushPromises();
    await wrapper.find('form').trigger('submit');
    await flushPromises();
    const errBanner = wrapper.find('#diag-error-banner');
    expect(errBanner.exists()).toBe(true);
    expect(errBanner.text()).toContain('Permiso insuficiente');
    wrapper.unmount();
  });

  it('NocWallboardView — envía heartbeat a /api/v1/sessions/heartbeat solo para NOC_MONITOR', async () => {
    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: { items: [] },
      headers: new Headers(),
    });
    const postSpy = vi
      .spyOn(http, 'post')
      .mockResolvedValue({ status: 200, data: { status: 'alive' }, headers: new Headers() });

    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'u-noc',
      username: 'wallboard',
      email: 'noc@local',
      role: 'NOC_MONITOR',
      tenant_id: 't-1',
      tenant_slug: 'isp',
      totp_enabled: false,
    });

    const wNoc = mount(NocWallboardView, {
      global: { stubs: { UnifiedNetworkMap: true, L2TopologyView: true } },
    });
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith('/api/v1/sessions/heartbeat', {
      current_view_path: '/noc-wallboard',
    });
    wNoc.unmount();

    postSpy.mockClear();
    authStore.setAuth({
      id: 'u-adm',
      username: 'admin',
      email: 'adm@local',
      role: 'TENANT_ADMIN',
      tenant_id: 't-1',
      tenant_slug: 'isp',
      totp_enabled: true,
    });
    const wAdm = mount(NocWallboardView, {
      global: { stubs: { UnifiedNetworkMap: true, L2TopologyView: true } },
    });
    await flushPromises();
    expect(postSpy).not.toHaveBeenCalledWith('/api/v1/sessions/heartbeat', expect.anything());
    wAdm.unmount();
  });

  it('EnterpriseComplianceView y RouterInventoryView — fail-closed sin usuario autenticado', async () => {
    const authStore = useAuthStore();
    authStore.clearAuth();
    vi.spyOn(http, 'get').mockResolvedValue({ status: 200, data: [], headers: new Headers() });

    const compWrapper = mount(EnterpriseComplianceView);
    const invWrapper = mount(RouterInventoryView, {
      global: {
        stubs: {
          RgDataTable: true,
          OsmRouterMap: true,
          CsvOnboardingWizardModal: true,
          VaultRevealModal: true,
          ManageNetworkRolesModal: true,
        },
      },
    });
    await flushPromises();

    expect(compWrapper.find('#tab-btn-diagnostics').exists()).toBe(false);
    expect(invWrapper.find('#btn-open-csv-import').exists()).toBe(false);
    compWrapper.unmount();
    invWrapper.unmount();
  });

  it('Vistas WebFig IP, IPv6, PPP y Layer2 — propagan HTTP 202 Maker-Checker sin disparar Safe Mode falso', async () => {
    vi.spyOn(http, 'get').mockResolvedValue({ status: 200, data: [], headers: new Headers() });
    const inv = useInventoryStore();
    inv.routers = [{ id: 'r-ola2-1', display_name: 'CCR-Test', ip_address: '10.0.0.1' } as never];
    const mcResponse = {
      status: 202,
      isMakerCheckerIntercepted: true,
      data: {
        status: 'INTERCEPTED_FOR_APPROVAL',
        approval_request_id: 'app-mc-1',
        detail: 'En cola Maker-Checker',
      },
      headers: new Headers(),
    };
    vi.spyOn(http, 'post').mockResolvedValue(mcResponse);
    vi.spyOn(http, 'patch').mockResolvedValue(mcResponse);
    vi.spyOn(http, 'delete').mockResolvedValue(mcResponse);

    const webFigStore = useWebFigStore();

    const wIp = mount(IpAddressesAndDhcpView, { global: { stubs: { RgDataTable: true } } });
    await flushPromises();
    await (wIp.vm as unknown as { handleCreateAddress: () => Promise<void> }).handleCreateAddress();
    expect(webFigStore.isMakerCheckerPending).toBe(true);
    expect(webFigStore.isSafeModeActive).toBe(false);
    wIp.unmount();

    webFigStore.dismissMakerCheckerPending();
    const wV6 = mount(Ipv6DualStackView, { global: { stubs: { RgDataTable: true } } });
    await flushPromises();
    await (wV6.vm as unknown as { handleCreateAddress: () => Promise<void> }).handleCreateAddress();
    expect(webFigStore.isMakerCheckerPending).toBe(true);
    expect(webFigStore.isSafeModeActive).toBe(false);
    wV6.unmount();

    webFigStore.dismissMakerCheckerPending();
    const wPpp = mount(PppAndQueuesView, {
      global: { stubs: { RgDataTable: true, RgSimpleQueueModal: true } },
    });
    await flushPromises();
    await (wPpp.vm as unknown as { handleCreateSecret: () => Promise<void> }).handleCreateSecret();
    expect(webFigStore.isMakerCheckerPending).toBe(true);
    expect(webFigStore.isSafeModeActive).toBe(false);
    wPpp.unmount();

    webFigStore.dismissMakerCheckerPending();
    const wL2 = mount(DynamicLayer2ResourceView, {
      global: {
        stubs: {
          RgDataTable: true,
          RgLayer2RpcActionModal: true,
          RgLayer2QueryBuilder: true,
          RgLayer2RscExportDiffModal: true,
        },
      },
    });
    await flushPromises();
    await (
      wL2.vm as unknown as {
        handleExecuteRpcAction: (p: {
          action: string;
          params: Record<string, unknown>;
          requires_safe_mode: boolean;
        }) => Promise<void>;
      }
    ).handleExecuteRpcAction({ action: 'sign', params: {}, requires_safe_mode: true });
    expect(webFigStore.isMakerCheckerPending).toBe(true);
    expect(webFigStore.isSafeModeActive).toBe(false);
    wL2.unmount();
  });
});
