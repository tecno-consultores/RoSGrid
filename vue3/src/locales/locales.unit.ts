// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { mount, flushPromises, type VueWrapper } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import esDict from './es.json';
import enDict from './en.json';
import { useI18n } from '@/composables/useI18n';
import { http } from '@/api/httpClient';
import { useIpamStore } from '@/stores/useIpamStore';
import { useFieldOpsStore } from '@/stores/useFieldOpsStore';
import { useInventoryStore } from '@/stores/useInventoryStore';
import IpAddressesAndDhcpView from '@/views/IpAddressesAndDhcpView.vue';
import Ipv6DualStackView from '@/views/Ipv6DualStackView.vue';
import PppAndQueuesView from '@/views/PppAndQueuesView.vue';
import RoutingBgpOspfView from '@/views/RoutingBgpOspfView.vue';
import BridgeView from '@/views/BridgeView.vue';
import FirewallRulesView from '@/views/FirewallRulesView.vue';
import InterfacesAndSfpView from '@/views/InterfacesAndSfpView.vue';
import IpamManagementView from '@/views/IpamManagementView.vue';
import BulkOperationsAndUpdatesView from '@/views/BulkOperationsAndUpdatesView.vue';
import EnterpriseComplianceView from '@/views/EnterpriseComplianceView.vue';
import UsersAndPermissionsView from '@/views/UsersAndPermissionsView.vue';
import LiveToolsDiagnosticsView from '@/views/LiveToolsDiagnosticsView.vue';
import RouterSyslogTerminalView from '@/views/RouterSyslogTerminalView.vue';
import { useAuthStore } from '@/stores/useAuthStore';

vi.mock('vue-router', () => ({
  useRoute: () => ({
    params: { routerId: 'r-i18n-1' },
    query: {},
    path: '/routers/r-i18n-1/webfig/ip',
  }),
  useRouter: () => ({
    push: vi.fn().mockResolvedValue(undefined),
    replace: vi.fn().mockResolvedValue(undefined),
  }),
}));
import IpamIpGridModal from '@/components/ipam/IpamIpGridModal.vue';
import IpamPrefixTable from '@/components/ipam/IpamPrefixTable.vue';
import ConfigTemplateEditorModal from '@/components/operations/ConfigTemplateEditorModal.vue';
import FiberCutAlertBanner from '@/components/operations/FiberCutAlertBanner.vue';
import RgFirewallRuleModal from '@/components/webfig/RgFirewallRuleModal.vue';
import RgLayer2QueryBuilder from '@/components/webfig/RgLayer2QueryBuilder.vue';
import RgLayer2RpcActionModal from '@/components/webfig/RgLayer2RpcActionModal.vue';
import RgLayer2RscExportDiffModal from '@/components/webfig/RgLayer2RscExportDiffModal.vue';
import RgSimpleQueueModal from '@/components/webfig/RgSimpleQueueModal.vue';
import type { IPAMPrefix } from '@/types';

const RAW_KEY_PATTERN = /\b(?:ipam|bulk_ops|mass_outage|webfig|shell|common)\.[a-z0-9_]+/;
const SAMPLE_ISO_TS = '2026-01-01T00:00:00Z';
const MODAL_TITLE_SEL = '.modal-title';
const SUBTAB_BTN_SEL = '.subtabs-bar .btn-subtab';
const TAB_BTN_SEL = '.nav-tabs .tab-btn';
const HEADER_CYAN_BTN_SEL = '.header-actions .btn-cyan';
const ARIA_LABEL_ATTR = 'aria-label';

function flattenEntries(obj: unknown, prefix = ''): Map<string, string> {
  const result = new Map<string, string>();
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) {
    return result;
  }
  for (const [k, v] of Object.entries(obj as Record<string, unknown>)) {
    const fullKey = prefix ? `${prefix}.${k}` : k;
    if (typeof v === 'string') {
      result.set(fullKey, v);
    } else if (v && typeof v === 'object' && !Array.isArray(v)) {
      for (const [subKey, subVal] of flattenEntries(v, fullKey)) {
        result.set(subKey, subVal);
      }
    }
  }
  return result;
}

function extractPlaceholders(text: string): string[] {
  const matches = text.match(/\{([a-zA-Z0-9_]+)\}/g) || [];
  return [...new Set(matches)].sort();
}

async function verifyTabsInEnglish(
  wrapper: VueWrapper,
  tabSelector: string,
  modalBtnSelector?: string,
  reverse = false,
): Promise<void> {
  const buttons = reverse ? wrapper.findAll(tabSelector).reverse() : wrapper.findAll(tabSelector);
  for (const btn of buttons) {
    await btn.trigger('click');
    await flushPromises();
    if (modalBtnSelector) {
      const openBtn = wrapper.find(modalBtnSelector);
      if (openBtn.exists()) {
        await openBtn.trigger('click');
        await flushPromises();
      }
    }
    expect(wrapper.text()).not.toMatch(RAW_KEY_PATTERN);
  }
}

const samplePrefix: IPAMPrefix = {
  id: 'pfx-i18n-1',
  tenant_id: 't-1',
  vrf_id: 'vrf-1',
  prefix: '100.64.50.0/24',
  ip_family: 'IPv4',
  role: 'CUSTOMER_RESIDENTIAL',
  status: 'ACTIVE',
  is_pool: true,
  description: 'Pool i18n',
  utilization_pct: 12.5,
  created_at: SAMPLE_ISO_TS,
  updated_at: SAMPLE_ISO_TS,
};

describe('Locales Parity & Batch B Components setLocale("en") Verification', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    const { setLocale } = useI18n();
    setLocale('es');
  });

  afterEach(() => {
    const { setLocale } = useI18n();
    setLocale('es');
  });

  it('mantiene paridad profunda 1:1 de claves, cero valores vacíos e interpolaciones idénticas entre es.json y en.json', () => {
    const esFlat = flattenEntries(esDict);
    const enFlat = flattenEntries(enDict);

    const esKeys = [...esFlat.keys()].sort();
    const enKeys = [...enFlat.keys()].sort();

    expect(esKeys.length).toBeGreaterThan(3000);
    expect(esKeys).toEqual(enKeys);

    for (const [key, esVal] of esFlat.entries()) {
      const enVal = enFlat.get(key);
      expect(esVal.trim().length, `Empty es.json value at ${key}`).toBeGreaterThan(0);
      expect(enVal?.trim().length, `Empty en.json value at ${key}`).toBeGreaterThan(0);
      expect(extractPlaceholders(enVal || ''), `Placeholder mismatch at ${key}`).toEqual(
        extractPlaceholders(esVal),
      );
    }
  });

  it('todas las llamadas estáticas t("clave") en vue3/src/ existen como cadenas no vacías en es.json y en.json', () => {
    const esFlat = flattenEntries(esDict);
    const enFlat = flattenEntries(enDict);
    const sourceModules = import.meta.glob<string>(
      [
        '/src/**/*.vue',
        '/src/**/*.ts',
        '!/src/**/*.unit.ts',
        '!/src/**/*.spec.ts',
        '!/src/**/*.test.ts',
      ],
      { query: '?raw', import: 'default', eager: true },
    );

    const fileEntries = Object.entries(sourceModules);
    expect(fileEntries.length).toBeGreaterThan(80);

    const staticCallPattern = /\bt\(\s*['"]([a-zA-Z0-9_]+\.[a-zA-Z0-9_.]+)['"]/g;
    const missingKeys: string[] = [];

    for (const [filePath, rawSource] of fileEntries) {
      for (const match of rawSource.matchAll(staticCallPattern)) {
        const key = match[1];
        const esVal = esFlat.get(key);
        const enVal = enFlat.get(key);
        if (!esVal || esVal.trim().length === 0 || !enVal || enVal.trim().length === 0) {
          missingKeys.push(`${filePath}: ${key} (es=${Boolean(esVal)}, en=${Boolean(enVal)})`);
        }
      }
    }

    expect(missingKeys, `Missing i18n keys: ${missingKeys.join(', ')}`).toEqual([]);
  });

  it('traduce dinámicamente IpamIpGridModal e IpamPrefixTable al cambiar a "en"', async () => {
    const { setLocale } = useI18n();
    const ipamStore = useIpamStore();
    ipamStore.prefixes = [samplePrefix];
    ipamStore.vrfs = [];
    vi.spyOn(ipamStore, 'fetchAddresses').mockResolvedValue();
    vi.spyOn(ipamStore, 'fetchPrefixes').mockResolvedValue();
    vi.spyOn(ipamStore, 'fetchVrfs').mockResolvedValue();

    const gridWrapper = mount(IpamIpGridModal, { props: { prefix: samplePrefix } });
    const tableWrapper = mount(IpamPrefixTable);
    await flushPromises();

    expect(gridWrapper.find('#grid-modal-title').text()).toContain('Matriz Visual');
    expect(tableWrapper.find('button[aria-label="Añadir nuevo prefijo"]').exists()).toBe(true);

    setLocale('en');
    await flushPromises();

    expect(gridWrapper.find('#grid-modal-title').text()).toContain('Visual IP Address Matrix');
    expect(gridWrapper.text()).toContain('Close Matrix View');
    expect(gridWrapper.text()).not.toMatch(RAW_KEY_PATTERN);

    expect(tableWrapper.find('button[aria-label="Add new prefix"]').exists()).toBe(true);
    expect(tableWrapper.text()).toContain('DUAL-STACK IPAM MANAGER');
    expect(tableWrapper.text()).toContain('All VRFs');
    expect(tableWrapper.text()).not.toMatch(RAW_KEY_PATTERN);

    gridWrapper.unmount();
    tableWrapper.unmount();
  });

  it('traduce dinámicamente ConfigTemplateEditorModal y FiberCutAlertBanner al cambiar a "en"', async () => {
    const { setLocale } = useI18n();
    const fieldStore = useFieldOpsStore();
    fieldStore.incidents = [
      {
        id: 'inc-i18n',
        tenant_id: 't-1',
        router_id: 'r-1',
        pon_port: 'gpon-olt1/1/1',
        optical_box: 'NAP-01',
        affected_onus_count: 4,
        incident_summary: 'Fiber cut detected',
        detected_at: new Date().toISOString(),
      } as never,
    ];
    vi.spyOn(fieldStore, 'detectFiberCuts').mockResolvedValue(fieldStore.incidents);

    const tplWrapper = mount(ConfigTemplateEditorModal, { props: { isOpen: true } });
    const bannerWrapper = mount(FiberCutAlertBanner);
    await flushPromises();

    expect(tplWrapper.find('#template-editor-title').text()).toContain(
      'Nueva Plantilla Golden Config',
    );
    expect(bannerWrapper.text()).toContain('ALERTA CRÍTICA GPON / FIBRA');

    setLocale('en');
    await flushPromises();

    expect(tplWrapper.find('#template-editor-title').text()).toContain(
      'New Golden Config Template',
    );
    expect(tplWrapper.text()).toContain('Execution Steps');
    expect(tplWrapper.text()).not.toMatch(RAW_KEY_PATTERN);

    expect(bannerWrapper.text()).toContain('CRITICAL GPON / FIBER ALERT');
    expect(bannerWrapper.text()).toContain('Affected Subscribers: 4');
    expect(bannerWrapper.text()).not.toMatch(RAW_KEY_PATTERN);

    tplWrapper.unmount();
    bannerWrapper.unmount();
  });

  it('traduce dinámicamente los 5 modales/componentes WebFig Batch B al cambiar a "en"', async () => {
    const { setLocale } = useI18n();

    const fwWrapper = mount(RgFirewallRuleModal, {
      props: { isOpen: true, isEditing: false, tableType: 'filter', existingRules: [] },
    });
    const qbWrapper = mount(RgLayer2QueryBuilder, {
      props: {
        columnsSchema: [{ key: 'name', label: 'Name', type: 'string' }],
        filters: [{ field: 'name', operator: '=', value: 'ether1' }],
        proplistActive: true,
      },
    });
    const rpcWrapper = mount(RgLayer2RpcActionModal, {
      props: {
        isOpen: true,
        descriptor: {
          action: 'sign',
          label: 'Sign CA',
          icon: '✍️',
          scope: 'row',
          requires_safe_mode: true,
          requires_confirmation: true,
          params_schema: [],
        },
        targetRow: { '.id': '*1', name: 'ca-1' },
      },
    });
    const rscWrapper = mount(RgLayer2RscExportDiffModal, {
      props: {
        isOpen: true,
        exportData: {
          ros_path: 'certificate',
          exported_rsc: '/certificate',
          baseline_rsc: '/certificate',
          unified_diff: '',
          has_drift: false,
          backup_timestamp: SAMPLE_ISO_TS,
        },
      },
    });
    const queueWrapper = mount(RgSimpleQueueModal, {
      props: { isOpen: true, isEditing: false },
    });

    expect(fwWrapper.find(MODAL_TITLE_SEL).text()).toContain('Nueva Regla de Firewall');
    expect(qbWrapper.text()).toContain('+ Condición');
    expect(rpcWrapper.text()).toContain('Objetivo:');
    expect(rscWrapper.text()).toContain('Exportación Contextual');
    expect(queueWrapper.find(MODAL_TITLE_SEL).text()).toContain('Nueva Cola Simple');

    setLocale('en');
    await flushPromises();

    expect(fwWrapper.find(MODAL_TITLE_SEL).text()).toContain('New Firewall Rule');
    expect(fwWrapper.text()).not.toMatch(RAW_KEY_PATTERN);

    expect(qbWrapper.text()).toContain('+ Condition');
    expect(qbWrapper.text()).toContain('Clear');
    expect(qbWrapper.text()).not.toMatch(RAW_KEY_PATTERN);

    expect(rpcWrapper.text()).toContain('Target:');
    expect(rpcWrapper.text()).toContain('Requires confirmation');
    expect(rpcWrapper.text()).not.toMatch(RAW_KEY_PATTERN);

    expect(rscWrapper.text()).toContain('Contextual Export');
    expect(rscWrapper.text()).toContain('No changes vs Backup');
    expect(rscWrapper.text()).not.toMatch(RAW_KEY_PATTERN);

    expect(queueWrapper.find(MODAL_TITLE_SEL).text()).toContain('New Simple Queue');
    expect(queueWrapper.text()).toContain('1 Gbps Symmetric');
    expect(queueWrapper.text()).not.toMatch(RAW_KEY_PATTERN);

    fwWrapper.unmount();
    qbWrapper.unmount();
    rpcWrapper.unmount();
    rscWrapper.unmount();
    queueWrapper.unmount();
  });

  it('traduce dinámicamente todas las pestañas de las vistas WebFig (IP, IPv6, PPP/Colas y Routing) en "en"', async () => {
    const { setLocale } = useI18n();
    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/webfig/tools/logs')) {
        return {
          status: 200,
          data: [
            { id: '1', time: '10:00:00', topics: 'system,error', message: 'Link down' },
            { id: '2', time: '10:00:01', topics: 'system,warning', message: 'High CPU' },
            { id: '3', time: '10:00:02', topics: 'system,info', message: 'Login ok' },
          ],
          headers: new Headers(),
        };
      }
      if (url.includes('/syslog')) {
        return {
          status: 200,
          data: {
            router_id: 'r-i18n-1',
            hostname: 'RTR-CORE',
            total_events: 1,
            critical_count: 1,
            events: [
              {
                id: 's1',
                timestamp: SAMPLE_ISO_TS,
                severity: 'CRITICAL',
                facility: 'system',
                topics: 'system,critical',
                message: 'BGP flap',
              },
            ],
          },
          headers: new Headers(),
        };
      }
      return { status: 200, data: [], headers: new Headers() };
    });

    setLocale('en');

    const ipWrapper = mount(IpAddressesAndDhcpView);
    const ipv6Wrapper = mount(Ipv6DualStackView);
    const pppWrapper = mount(PppAndQueuesView);
    const routingWrapper = mount(RoutingBgpOspfView);
    const bridgeWrapper = mount(BridgeView);
    const fwViewWrapper = mount(FirewallRulesView);
    const ifaceWrapper = mount(InterfacesAndSfpView);
    const ipamViewWrapper = mount(IpamManagementView);
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'usr-i18n',
      username: 'superadmin',
      email: 'sa@rosgrid.local',
      role: 'SUPERADMIN_GLOBAL',
      tenant_id: 't-1',
      tenant_slug: 'demo',
      totp_enabled: true,
    });
    const bulkWrapper = mount(BulkOperationsAndUpdatesView);
    const complianceWrapper = mount(EnterpriseComplianceView);
    const usersWrapper = mount(UsersAndPermissionsView);
    const diagWrapper = mount(LiveToolsDiagnosticsView);
    const syslogWrapper = mount(RouterSyslogTerminalView);
    await flushPromises();

    await verifyTabsInEnglish(ipWrapper, TAB_BTN_SEL, HEADER_CYAN_BTN_SEL);
    await verifyTabsInEnglish(ipWrapper, SUBTAB_BTN_SEL, HEADER_CYAN_BTN_SEL);
    await verifyTabsInEnglish(ipv6Wrapper, TAB_BTN_SEL, HEADER_CYAN_BTN_SEL);
    await verifyTabsInEnglish(pppWrapper, SUBTAB_BTN_SEL, '.header-actions .btn-primary');
    await verifyTabsInEnglish(routingWrapper, SUBTAB_BTN_SEL, HEADER_CYAN_BTN_SEL);
    await verifyTabsInEnglish(bridgeWrapper, '.tabs-nav .tab-btn');
    await verifyTabsInEnglish(fwViewWrapper, SUBTAB_BTN_SEL);
    await verifyTabsInEnglish(ifaceWrapper, SUBTAB_BTN_SEL);
    await verifyTabsInEnglish(ipamViewWrapper, '.ipam-tabs-nav .tab-btn');
    await verifyTabsInEnglish(bulkWrapper, '.tabs-nav .tab-btn', undefined, true);
    await verifyTabsInEnglish(diagWrapper, SUBTAB_BTN_SEL);

    const nextStepBtn = bulkWrapper.find('.step-footer .btn--primary');
    if (nextStepBtn.exists()) {
      await nextStepBtn.trigger('click');
      await flushPromises();
      expect(bulkWrapper.text()).not.toMatch(RAW_KEY_PATTERN);
    }

    await verifyTabsInEnglish(complianceWrapper, '.tactical-tabs-nav .tab-btn');
    await verifyTabsInEnglish(usersWrapper, '.tab-btn');

    expect(pppWrapper.text()).toContain('PPPoE & Bandwidth Control');
    expect(routingWrapper.text()).toContain('Routing v7');
    expect(bridgeWrapper.text()).toContain('Bridge & VLAN Switching Manager');
    expect(ifaceWrapper.text()).toContain('Network Interfaces & SFP Optical Diagnostics');
    expect(ipamViewWrapper.text()).toContain('IPAM Manager & Subscriber Services');
    expect(usersWrapper.text()).toContain('User Management & RBAC Roles');
    expect(diagWrapper.text()).not.toMatch(RAW_KEY_PATTERN);
    expect(syslogWrapper.text()).not.toMatch(RAW_KEY_PATTERN);

    ipWrapper.unmount();
    ipv6Wrapper.unmount();
    pppWrapper.unmount();
    routingWrapper.unmount();
    bridgeWrapper.unmount();
    fwViewWrapper.unmount();
    ifaceWrapper.unmount();
    ipamViewWrapper.unmount();
    bulkWrapper.unmount();
    complianceWrapper.unmount();
    usersWrapper.unmount();
    diagWrapper.unmount();
    syslogWrapper.unmount();
  });

  it('renderiza en inglés IpamManagementView, BulkOperationsAndUpdatesView y EnterpriseComplianceView bajo setLocale("en")', async () => {
    const { setLocale } = useI18n();
    const ipamStore = useIpamStore();
    const invStore = useInventoryStore();
    const authStore = useAuthStore();

    authStore.setAuth({
      id: 'usr-i18n-en',
      username: 'superadmin',
      email: 'sa@rosgrid.local',
      role: 'SUPERADMIN_GLOBAL',
      tenant_id: 't-1',
      tenant_slug: 'demo',
      totp_enabled: true,
      tenant_feature_flags: {
        config_drift_monitoring_enabled: true,
        cis_audit_enabled: true,
        sdwan_orchestrator_enabled: true,
        sla_tracker_enabled: true,
        capsman_wifi_enabled: true,
        outbound_webhooks_enabled: true,
      },
    });
    invStore.setRouters([
      {
        id: 'r-en-1',
        tenant_id: 't-1',
        display_name: 'Core-EN-01',
        ip_address: '10.10.0.1',
        api_port: 443,
        network_role: 'CORE',
        admin_state: 'PRODUCTION',
        ros_version: '7.16',
        is_reachable: true,
      } as never,
    ]);
    ipamStore.customerServices = [
      {
        id: 'sub-en-1',
        tenant_id: 't-1',
        router_id: 'r-en-1',
        customer_name: 'Acme Fiber',
        endpoint_identifier: 'acme-1',
        service_type: 'DHCP',
        auth_backend: 'LOCAL_SECRET',
        onu_mode: 'ROUTER',
        last_reachability_status: 'ONLINE',
        status: 'ACTIVE',
        created_at: SAMPLE_ISO_TS,
        updated_at: SAMPLE_ISO_TS,
      },
    ];

    vi.spyOn(ipamStore, 'fetchVrfs').mockResolvedValue();
    vi.spyOn(ipamStore, 'fetchPrefixes').mockResolvedValue();
    vi.spyOn(ipamStore, 'fetchCustomerServices').mockResolvedValue();
    vi.spyOn(invStore, 'fetchRouters').mockResolvedValue();
    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/compliance/cis-policies')) {
        return {
          status: 200,
          data: {
            tenant_id: 't-1',
            profile: 'CORPORATE',
            updated_at: SAMPLE_ISO_TS,
            rules: [],
          },
          headers: new Headers(),
        };
      }
      if (url.includes('/compliance/cis-audit/')) {
        return {
          status: 200,
          data: {
            router_id: 'r-en-1',
            security_score: 70,
            compliance_grade: 'C',
            total_directives: 1,
            passed_directives: 0,
            failed_directives: 1,
            directives: [
              {
                code: 'CIS-1.1',
                title: 'Disable legacy services',
                passed: false,
                weight: 10,
                finding: 'Telnet enabled',
                remediation_cmd: '/ip service set telnet disabled=yes',
                standard_url: 'https://example.org/cis',
                reference_url: 'https://manual.mikrotik.com',
              },
            ],
          },
          headers: new Headers(),
        };
      }
      if (url.includes('/wifi/capsman/') && url.includes('/ssids')) {
        return {
          status: 200,
          data: [
            {
              id: 'ssid-dis',
              name: 'Guest-Disabled',
              ssid: 'Guest-Net',
              security_type: 'WPA2-PSK',
              disabled: true,
            },
          ],
          headers: new Headers(),
        };
      }
      return { status: 200, data: [], headers: new Headers() };
    });

    setLocale('en');

    const ipamWrapper = mount(IpamManagementView);
    const bulkWrapper = mount(BulkOperationsAndUpdatesView);
    const compWrapper = mount(EnterpriseComplianceView);
    await flushPromises();

    // 1. IpamManagementView EN checks
    expect(ipamWrapper.find('.ipam-management-view').attributes(ARIA_LABEL_ATTR)).toBe(
      'IPAM Manager & Subscriber Services',
    );
    expect(ipamWrapper.find('.ipam-tabs-nav').attributes(ARIA_LABEL_ATTR)).toBe('IPAM sections');
    await ipamWrapper.findAll('.tab-btn')[1].trigger('click');
    await flushPromises();
    expect(ipamWrapper.text()).toContain('Import / Simulate from DHCP');
    expect(ipamWrapper.text()).toContain('IPv4 / Paired Session');
    expect(ipamWrapper.find('button[title="Suspend service on RouterOS"]').exists()).toBe(true);
    await ipamWrapper.findAll('.tab-btn')[3].trigger('click');
    await flushPromises();
    expect(ipamWrapper.text()).toContain('Bandwidth & Quality of Service (QoS) Plans');
    expect(ipamWrapper.text()).toContain('New QoS Profile');
    expect(ipamWrapper.text()).not.toMatch(RAW_KEY_PATTERN);

    // 2. BulkOperationsAndUpdatesView EN checks
    expect(bulkWrapper.find('.tabs-nav').attributes(ARIA_LABEL_ATTR)).toBe(
      'Bulk operations sections',
    );
    expect(bulkWrapper.find('#btn-webfig-refresh').attributes(ARIA_LABEL_ATTR)).toBe(
      'Refresh fleet and templates',
    );
    await bulkWrapper.findAll('.tab-btn')[1].trigger('click');
    await flushPromises();
    expect(bulkWrapper.text()).toContain('Check Available Updates');
    expect(bulkWrapper.text()).toContain('Hardware / Mode');
    await bulkWrapper.find('.fleet-table .btn--primary').trigger('click');
    await flushPromises();
    expect(bulkWrapper.find('.rg-stepup-modal').text()).toContain(
      '2FA Authorization — RouterOS Upgrade',
    );
    expect(bulkWrapper.text()).not.toMatch(RAW_KEY_PATTERN);

    // 3. EnterpriseComplianceView EN checks
    await compWrapper.find('#tab-btn-cis').trigger('click');
    await flushPromises();
    expect(compWrapper.find('.cis-directive-toggle').attributes(ARIA_LABEL_ATTR)).toBe(
      'Toggle directive CIS-1.1 state',
    );
    expect(compWrapper.find('.cis-standard-link').attributes(ARIA_LABEL_ATTR)).toBe(
      'Open official standard for CIS-1.1 in new tab',
    );
    expect(compWrapper.find('.btn-apply-remediation').attributes(ARIA_LABEL_ATTR)).toBe(
      'Auto-remediate directive CIS-1.1 with Safe Mode',
    );
    await compWrapper.find('#tab-btn-wifi').trigger('click');
    await flushPromises();
    expect(compWrapper.find('span[title="Disabled"]').exists()).toBe(true);
    expect(compWrapper.find('.btn-toggle-ssid-state').attributes(ARIA_LABEL_ATTR)).toBe(
      'Enable Guest-Disabled',
    );
    expect(compWrapper.text()).not.toMatch(RAW_KEY_PATTERN);

    ipamWrapper.unmount();
    bulkWrapper.unmount();
    compWrapper.unmount();
  });
});
