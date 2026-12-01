/* eslint-disable sonarjs/cognitive-complexity, sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import EnterpriseComplianceView from './EnterpriseComplianceView.vue';
import { http, type ApiResponse } from '@/api/httpClient';
import { useInventoryStore } from '@/stores/useInventoryStore';
import { useAuthStore } from '@/stores/useAuthStore';
import { useI18n } from '@/composables/useI18n';

const mockPush = vi.fn().mockResolvedValue({});
const mockReplace = vi.fn().mockResolvedValue({});
vi.mock('vue-router', () => ({
  useRouter: () => ({
    push: mockPush,
    replace: mockReplace,
  }),
  useRoute: () => ({
    query: {},
  }),
}));

const T_CORP = 't-corp-1';
const CORE_NAME = 'Core-CCR2004';
const SSID_NAME = 'CORP-SECURE-WIFI';

describe('EnterpriseComplianceView.vue — Hito 20 Suite Corporativa', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    useI18n().setLocale('es');
    mockReplace.mockReturnValue(Promise.resolve());
    mockPush.mockReturnValue(Promise.resolve());

    const authStore = useAuthStore();
    authStore.currentRole = 'SUPERADMIN_GLOBAL';
    authStore.user = {
      id: 'u-1',
      email: 'admin@corp.net',
      username: 'admin_corp',
      tenant_id: T_CORP,
      tenant_slug: 'corp-tenant',
      role: 'SUPERADMIN_GLOBAL',
      totp_enabled: true,
      features: {
        config_drift_monitoring_enabled: true,
        cis_audit_enabled: true,
        sdwan_orchestrator_enabled: true,
        sla_tracker_enabled: true,
        capsman_wifi_enabled: true,
        outbound_webhooks_enabled: true,
        cve_scanner_enabled: true,
        rogue_dhcp_enabled: true,
        ipfix_analytics_enabled: true,
      },
    };
    authStore.tenantFeatures = {
      config_drift_monitoring_enabled: true,
      cis_audit_enabled: true,
      sdwan_orchestrator_enabled: true,
      sla_tracker_enabled: true,
      capsman_wifi_enabled: true,
      outbound_webhooks_enabled: true,
      cve_scanner_enabled: true,
      rogue_dhcp_enabled: true,
      ipfix_analytics_enabled: true,
    };

    const inventoryStore = useInventoryStore();
    inventoryStore.routers = [
      {
        id: 'r-1',
        tenant_id: T_CORP,
        display_name: CORE_NAME,
        ip_address: '10.0.0.1',
        api_port: 443,
        network_role: 'CORE',
        admin_state: 'PRODUCTION',
        ros_version: '7.16',
        is_reachable: true,
      },
      {
        id: 'r-2',
        tenant_id: T_CORP,
        display_name: 'Branch-Maracaibo',
        ip_address: '10.0.0.2',
        api_port: 443,
        network_role: 'CORPORATE_CPE',
        admin_state: 'PRODUCTION',
        ros_version: '7.16',
        is_reachable: true,
      },
    ];

    // Mock API GET handler
    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      let data: unknown = {};
      if (url.includes('/compliance/golden-templates')) {
        data = [
          {
            id: 'tpl-1',
            tenant_id: T_CORP,
            name: 'Baseline-CORE-Strict',
            network_role: 'CORE',
            baseline_rsc_content: '/ip service set telnet disabled=yes',
            enforce_strict_firewall: true,
            enforce_ntp_dns: true,
            created_at: new Date().toISOString(),
            updated_at: new Date().toISOString(),
          },
        ];
      } else if (url.includes('/compliance/config-drift/')) {
        data = {
          router_id: 'r-1',
          router_name: CORE_NAME,
          network_role: 'CORE',
          drift_detected: true,
          baseline_template_name: 'Baseline-CORE-Strict',
          added_lines: ['/ip service set telnet disabled=no'],
          removed_lines: [],
          diff_unified:
            '--- golden\n+++ active\n@@ -1 +1 @@\n-/ip service set telnet disabled=yes\n+/ip service set telnet disabled=no',
          total_drift_lines: 1,
          checked_at: new Date().toISOString(),
        };
      } else if (url.includes('/compliance/cis-audit/')) {
        data = {
          router_id: 'r-1',
          router_name: CORE_NAME,
          security_score: 85,
          compliance_grade: 'B',
          total_directives: 10,
          passed_directives: 8,
          failed_directives: 2,
          directives: [
            {
              code: 'CIS-1.1',
              title: 'Deshabilitar servicios obsoletos',
              passed: false,
              weight: 15,
              finding: 'Telnet se encuentra activo',
              remediation_cmd: '/ip service set telnet disabled=yes',
            },
          ],
          audited_at: new Date().toISOString(),
        };
      } else if (url.includes('/compliance/cis-policies')) {
        data = {
          tenant_id: T_CORP,
          profile: 'CORPORATE',
          updated_at: new Date().toISOString(),
          rules: [
            {
              code: 'CIS-1.1',
              title: 'Deshabilitar servicios obsoletos',
              category: 'CONTROL_PLANE',
              weight: 15,
              severity: 'HIGH',
              enabled: true,
              remediation_cmd: '/ip service set telnet disabled=yes',
              profile_target: 'ALL',
            },
          ],
        };
      } else if (url.includes('/sdwan/topology/')) {
        data = {
          tenant_id: T_CORP,
          total_spokes: 2,
          active_spokes: 2,
          degraded_spokes: 0,
          down_spokes: 0,
          tunnels: [
            {
              id: 'tun-1',
              hub_router_id: 'r-1',
              spoke_router_id: 'r-2',
              spoke_name: 'Maracaibo-Branch',
              interface_name: 'wg-sdwan0',
              allocated_subnet: '10.250.0.0/31',
              hub_endpoint: '200.1.1.1:51820',
              spoke_public_key: 'mockPublicKey==',
              routing_protocol: 'BGP',
              multi_wan_failover_enabled: true,
              status: 'ACTIVE',
              created_at: new Date().toISOString(),
            },
          ],
        };
      } else if (url.includes('/switching/dhcp-snooping/')) {
        data = [
          {
            bridge_name: 'bridge1',
            dhcp_snooping_enabled: true,
            trusted_ports: ['sfp-sfpplus1'],
            untrusted_ports: ['ether2', 'ether3'],
          },
        ];
      } else if (url.includes('/switching/rogue-dhcp/alerts/')) {
        data = [
          {
            id: 'alert-01',
            router_id: 'r-1',
            bridge_name: 'bridge1',
            interface_name: 'ether4',
            rogue_server_mac: 'B8:69:F4:11:22:33',
            rogue_server_ip: '192.168.1.1',
            detected_at: new Date().toISOString(),
            status: 'ALERT_ACTIVE',
          },
        ];
      } else if (url.includes('/sla/metrics/')) {
        data = [
          {
            id: 'sla-1',
            router_id: 'r-1',
            target_host: '8.8.8.8',
            target_name: 'Google-DNS',
            uptime_percent: 99.98,
            avg_latency_ms: 14.5,
            p95_latency_ms: 22.0,
            p99_latency_ms: 35.0,
            jitter_ms: 2.1,
            packet_loss_pct: 0.0,
            sla_threshold_ms: 50.0,
            compliance_status: 'COMPLIANT',
            recorded_at: new Date().toISOString(),
          },
        ];
      } else if (url.includes('/sla/targets/')) {
        data = [
          {
            target_host: '10.250.3.1',
            target_name: 'Uplink Principal Fibra (ether1)',
            category: 'ROUTER_GATEWAY',
            recommended_threshold_ms: 25.0,
            interface: 'ether1',
          },
          {
            target_host: '9.9.9.9',
            target_name: 'Quad9-Primary-DNS (Anycast Security)',
            category: 'PUBLIC_REFERENCE',
            recommended_threshold_ms: 40.0,
          },
        ];
      } else if (url.includes('/sla/reports/export')) {
        data = {
          tenant_name: 'Corp Tenant',
          period: 'OCT-2026',
          total_targets_monitored: 1,
          global_uptime_percent: 99.98,
          total_contract_breaches: 0,
          total_downtime_minutes: 8.6,
          metrics: [],
          exported_at: new Date().toISOString(),
        };
      } else if (url.includes('/wifi/capsman/') && url.includes('/overview')) {
        data = {
          router_id: 'r-1',
          capsman_running: true,
          active_radios_count: 6,
          managed_aps_count: 3,
          connected_clients_count: 24,
        };
      } else if (url.includes('/wifi/capsman/') && url.includes('/ssids')) {
        data = [
          {
            id: 'ssid-1',
            name: 'Corp-Secure',
            ssid: SSID_NAME,
            security_type: 'WPA3-Enterprise 802.1X',
            vlan_id: 20,
            client_isolation: false,
            rate_limit_profile: '100M/50M',
          },
        ];
      } else if (url.includes('/wifi/clients/')) {
        data = [
          {
            mac_address: 'F4:D4:88:12:34:56',
            ip_address: '10.20.1.45',
            hostname: 'laptop-director',
            ap_name: 'AP-Piso2',
            ssid: SSID_NAME,
            signal_rssi_dbm: -58,
            snr_db: 42,
            wifi_standard: 'Wi-Fi 6 (802.11ax)',
            tx_rate_mbps: 866.7,
            rx_rate_mbps: 866.7,
            fast_roaming_supported: true,
            connected_duration_seconds: 3600,
          },
        ];
      } else if (url.includes('/cves/')) {
        data = {
          total_evaluated_routers: 2,
          vulnerable_routers_count: 0,
          critical_routers_count: 0,
          high_routers_count: 0,
          medium_routers_count: 0,
          last_sync_timestamp: new Date().toISOString(),
          is_cache_fresh: true,
          vulnerable_routers: [],
        };
      }
      return { data, status: 200, headers: new Headers() } as unknown as ApiResponse;
    });

    vi.spyOn(http, 'post').mockResolvedValue({
      data: {
        remediation_summary: 'Configuración revertida con éxito.',
        audit_log_id: 'worm-log-uuid-1234',
      },
      status: 200,
      headers: new Headers(),
    } as unknown as ApiResponse);
  });

  it('renderiza la vista con el header táctico, badge de Safe Mode y pestañas', async () => {
    const wrapper = mount(EnterpriseComplianceView);
    await vi.waitFor(() => {
      expect(wrapper.text()).toContain('Gestión de Flota & Cumplimiento Normativo');
    });
    expect(wrapper.text()).toContain('Safe Mode (60s)');
    expect(wrapper.find('#tab-btn-drift').exists()).toBe(true);
    expect(wrapper.find('#tab-btn-cis').exists()).toBe(true);
    expect(wrapper.find('#tab-btn-sdwan').exists()).toBe(true);
    expect(wrapper.find('#tab-btn-switching').exists()).toBe(true);
    expect(wrapper.find('#tab-btn-sla').exists()).toBe(true);
    expect(wrapper.find('#tab-btn-wifi').exists()).toBe(true);
  });

  it('permite alternar a la pestaña CIS Hardening y muestra el puntaje', async () => {
    const wrapper = mount(EnterpriseComplianceView);
    const cisTabBtn = wrapper.find('#tab-btn-cis');
    await cisTabBtn.trigger('click');

    await vi.waitFor(() => {
      expect(wrapper.text()).toContain('85/100');
      expect(wrapper.text()).toContain('Grado B');
      expect(wrapper.text()).toContain('CIS-1.1');
    });
  });

  it('permite abrir el modal de personalización de directivas CIS y guardar configuración', async () => {
    const wrapper = mount(EnterpriseComplianceView);
    const cisTabBtn = wrapper.find('#tab-btn-cis');
    await cisTabBtn.trigger('click');

    await vi.waitFor(() => {
      expect(wrapper.find('#btn-open-cis-policies').exists()).toBe(true);
    });

    const openPoliciesBtn = wrapper.find('#btn-open-cis-policies');
    await openPoliciesBtn.trigger('click');

    expect(wrapper.find('.cis-policies-modal').exists()).toBe(true);
    expect(wrapper.text()).toContain(
      'Políticas de Seguridad CIS Hardening — Personalización de Empresa',
    );

    const saveBtn = wrapper.find('#btn-save-cis-policies');
    expect(saveBtn.exists()).toBe(true);

    vi.spyOn(http, 'put').mockResolvedValueOnce({
      data: {
        tenant_id: T_CORP,
        profile: 'ISP',
        updated_at: new Date().toISOString(),
        rules: [],
      },
    } as never);

    await saveBtn.trigger('click');
    expect(http.put).toHaveBeenCalledWith(
      '/api/v1/compliance/cis-policies',
      expect.objectContaining({
        profile: expect.any(String),
      }),
    );
  });

  it('muestra el botón Aplicar en directivas CIS fallidas y permite ejecutar la remediación individual', async () => {
    const wrapper = mount(EnterpriseComplianceView);
    const cisTabBtn = wrapper.find('#tab-btn-cis');
    await cisTabBtn.trigger('click');

    await vi.waitFor(() => {
      expect(wrapper.find('.btn-apply-remediation').exists()).toBe(true);
    });

    const applyBtn = wrapper.find('.btn-apply-remediation');
    expect(applyBtn.text()).toContain('Aplicar');

    await applyBtn.trigger('click');

    await vi.waitFor(() => {
      expect(wrapper.find('#modal-remediate-directive').exists()).toBe(true);
    });
    const confirmBtn = wrapper.find('#btn-confirm-safe-remediate');
    expect(confirmBtn.exists()).toBe(true);
    await confirmBtn.trigger('click');

    expect(http.post).toHaveBeenCalledWith(
      expect.stringContaining('/auto-harden'),
      expect.objectContaining({
        directive_codes_to_apply: ['CIS-1.1'],
      }),
    );
  });

  it('permite alternar a la pestaña SD-WAN y lista túneles Spoke', async () => {
    const wrapper = mount(EnterpriseComplianceView);
    const sdwanTabBtn = wrapper.find('#tab-btn-sdwan');
    await sdwanTabBtn.trigger('click');

    await vi.waitFor(() => {
      expect(wrapper.text()).toContain('Maracaibo-Branch');
      expect(wrapper.text()).toContain('10.250.0.0/31');
    });
  });

  it('permite alternar a la pestaña Switching y muestra Rogue DHCP', async () => {
    const wrapper = mount(EnterpriseComplianceView);
    const switchTabBtn = wrapper.find('#tab-btn-switching');
    await switchTabBtn.trigger('click');

    await vi.waitFor(() => {
      expect(wrapper.text()).toContain('bridge1');
      expect(wrapper.text()).toContain('B8:69:F4:11:22:33');
    });
  });

  it('permite alternar a la pestaña SLA y Wi-Fi', async () => {
    const wrapper = mount(EnterpriseComplianceView);
    const slaTabBtn = wrapper.find('#tab-btn-sla');
    await slaTabBtn.trigger('click');

    await vi.waitFor(() => {
      expect(wrapper.text()).toContain('Google-DNS');
      expect(wrapper.text()).toContain('COMPLIANT');
    });

    const wifiTabBtn = wrapper.find('#tab-btn-wifi');
    await wifiTabBtn.trigger('click');

    await vi.waitFor(() => {
      expect(wrapper.text()).toContain(SSID_NAME);
      expect(wrapper.text()).toContain('F4:D4:88:12:34:56');
    });
  });

  it('muestra mensajes de estado vacío cuando no hay SSIDs ni clientes WiFi ni CAPsMAN activo', async () => {
    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      let data: unknown = [];
      if (url.includes('/wifi/capsman/') && url.includes('/overview')) {
        data = {
          router_id: 'r-1',
          capsman_running: false,
          active_radios_count: 0,
          managed_aps_count: 0,
          connected_clients_count: 0,
        };
      } else if (url.includes('/wifi/capsman/') && url.includes('/ssids')) {
        data = [];
      } else if (url.includes('/wifi/clients/')) {
        data = [];
      }
      return { data, status: 200, headers: new Headers() } as unknown as ApiResponse;
    });

    const wrapper = mount(EnterpriseComplianceView);
    const wifiTabBtn = wrapper.find('#tab-btn-wifi');
    await wifiTabBtn.trigger('click');

    await vi.waitFor(() => {
      expect(wrapper.text()).toContain('No se encontraron perfiles de SSIDs');
      expect(wrapper.text()).toContain('No hay clientes inalámbricos conectados en este momento');
      expect(wrapper.text()).toContain('El controlador CAPsMAN / WiFi no se encuentra activo');
    });
  });

  it('ejecuta reversión de config drift en 1 clic', async () => {
    vi.spyOn(http, 'post').mockResolvedValueOnce({
      data: {
        remediation_summary:
          'Configuración revertida a la plantilla homologada CORE bajo Safe Mode (60s).',
        audit_log_id: 'worm-log-uuid-1234',
      },
      status: 200,
      headers: new Headers(),
    } as unknown as ApiResponse);

    const wrapper = mount(EnterpriseComplianceView);
    await flushPromises();
    await vi.waitFor(() => {
      const btn = wrapper.find('#btn-revert-drift');
      expect(btn.exists()).toBe(true);
      expect(btn.attributes('disabled')).toBeUndefined();
    });

    const revertBtn = wrapper.find('#btn-revert-drift');
    await revertBtn.trigger('click');

    await vi.waitFor(() => {
      expect(http.post).toHaveBeenCalledWith(
        '/api/v1/compliance/config-drift/revert',
        expect.objectContaining({ router_id: 'r-1', enforce_safemode: true }),
      );
    });
  });

  it('oculta la pestaña Config Drift cuando el flag config_drift_monitoring_enabled es falso', async () => {
    const authStore = useAuthStore();
    authStore.tenantFeatures = {
      config_drift_monitoring_enabled: false,
      cis_audit_enabled: true,
      sdwan_orchestrator_enabled: true,
      sla_tracker_enabled: true,
      capsman_wifi_enabled: true,
      outbound_webhooks_enabled: true,
    };

    const wrapper = mount(EnterpriseComplianceView);
    await vi.waitFor(() => {
      expect(wrapper.find('#tab-btn-cis').exists()).toBe(true);
    });

    expect(wrapper.find('#tab-btn-drift').exists()).toBe(false);
    expect(wrapper.find('#panel-drift').exists()).toBe(false);
  });

  it('permite abrir el modal reactivo de DHCP Snooping y guardar configuración de puertos confiables y option 82 (Hito 28.4)', async () => {
    const wrapper = mount(EnterpriseComplianceView);
    const switchTabBtn = wrapper.find('#tab-btn-switching');
    await switchTabBtn.trigger('click');

    await vi.waitFor(() => {
      expect(wrapper.find('#btn-toggle-snooping-bridge1').exists()).toBe(true);
    });

    const openBtn = wrapper.find('#btn-toggle-snooping-bridge1');
    await openBtn.trigger('click');

    await vi.waitFor(() => {
      expect(wrapper.find('#modal-dhcp-snooping-config').exists()).toBe(true);
    });

    // Validar checkboxes y campos
    const chkOption82 = wrapper.find('#chk-snooping-option82');
    expect(chkOption82.exists()).toBe(true);

    vi.spyOn(http, 'post').mockResolvedValueOnce({
      data: {
        bridge_name: 'bridge1',
        dhcp_snooping_enabled: true,
        add_dhcp_option82: true,
        trusted_ports: ['sfp-sfpplus1'],
        untrusted_ports: ['ether2', 'ether3'],
      },
      status: 200,
      headers: new Headers(),
    } as unknown as ApiResponse);

    const saveBtn = wrapper.find('#btn-save-dhcp-snooping');
    await saveBtn.trigger('click');

    expect(http.post).toHaveBeenCalledWith(
      '/api/v1/switching/dhcp-snooping/enable',
      expect.objectContaining({
        router_id: 'r-1',
        bridge_name: 'bridge1',
        enabled: true,
      }),
    );
  });

  it('navega a Bulk Operations con la plantilla de DHCP Snooping al pulsar el botón masivo (Hito 28.4)', async () => {
    const wrapper = mount(EnterpriseComplianceView);
    const switchTabBtn = wrapper.find('#tab-btn-switching');
    await switchTabBtn.trigger('click');

    await vi.waitFor(() => {
      expect(wrapper.find('#btn-bulk-dhcp-snooping').exists()).toBe(true);
    });

    const bulkBtn = wrapper.find('#btn-bulk-dhcp-snooping');
    await bulkBtn.trigger('click');

    expect(mockPush).toHaveBeenCalledWith({
      path: '/bulk-ops',
      query: {
        template: 'SEGURIDAD_L2_DHCP_SNOOPING_Y_OPTION82',
        bridge: 'bridge1',
        from: 'switching',
      },
    });
  });

  it('permite seleccionar presets SLA de Quad9 y autodescubrimiento WAN o ingresar host personalizado (Hito 28.6)', async () => {
    const wrapper = mount(EnterpriseComplianceView);
    const slaTabBtn = wrapper.find('#tab-btn-sla');
    await slaTabBtn.trigger('click');

    await vi.waitFor(() => {
      expect(wrapper.find('#sla-target-preset').exists()).toBe(true);
    });

    const select = wrapper.find<HTMLSelectElement>('#sla-target-preset');
    expect(select.exists()).toBe(true);

    // Verificar opción Quad9
    expect(wrapper.text()).toContain('Quad9');

    // Cambiar a personalizado (CUSTOM)
    await select.setValue('CUSTOM');
    const hostInput = wrapper.find<HTMLInputElement>('#sla-target-host');
    expect(hostInput.element.readOnly).toBe(false);
  });

  it('ejecuta sondeo rápido de Gateway WAN y Quad9 con el botón táctico (Hito 28.6)', async () => {
    const wrapper = mount(EnterpriseComplianceView);
    const slaTabBtn = wrapper.find('#tab-btn-sla');
    await slaTabBtn.trigger('click');

    await vi.waitFor(() => {
      expect(wrapper.find('#btn-quick-baseline-sla').exists()).toBe(true);
    });

    vi.spyOn(http, 'post').mockResolvedValue({
      data: {
        id: 'metric-quick-1',
        router_id: 'r-1',
        target_host: '9.9.9.9',
        target_name: 'Quad9',
        compliance_status: 'COMPLIANT',
        avg_latency_ms: 15.0,
      },
      status: 200,
      headers: new Headers(),
    } as unknown as ApiResponse);

    const quickBtn = wrapper.find('#btn-quick-baseline-sla');
    await quickBtn.trigger('click');

    await vi.waitFor(() => {
      expect(http.post).toHaveBeenCalledWith(
        '/api/v1/sla/probes/run',
        expect.objectContaining({
          router_id: 'r-1',
        }),
      );
    });
  });

  it('oculta pestañas restringidas (drift, cis, audit, notifications) para SUPPORT_L1 evitando errores 403 al entrar (Hito 28.9)', async () => {
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'u-l1',
      email: 'l1@corp.net',
      username: 'prueba_l1',
      tenant_id: T_CORP,
      tenant_slug: 'corp-tenant',
      role: 'SUPPORT_L1',
      totp_enabled: false,
      tenant_feature_flags: {
        config_drift_monitoring_enabled: true,
        cis_audit_enabled: true,
        sdwan_orchestrator_enabled: true,
        sla_tracker_enabled: true,
        capsman_wifi_enabled: true,
        outbound_webhooks_enabled: true,
      },
    });

    const wrapper = mount(EnterpriseComplianceView, {
      global: {
        stubs: {
          FleetCveMatrix: { template: '<div id="cve-matrix-stub">CVE Matrix</div>' },
          ImmutableAuditLogsView: true,
          OutboundWebhooksConfigPanel: true,
        },
      },
    });

    expect(wrapper.find('#tab-btn-drift').exists()).toBe(false);
    expect(wrapper.find('#tab-btn-cis').exists()).toBe(false);
    expect(wrapper.find('#tab-btn-audit').exists()).toBe(false);
    expect(wrapper.find('#tab-btn-notifications').exists()).toBe(false);
    expect(wrapper.find('#tab-btn-diagnostics').exists()).toBe(false);
    expect(wrapper.find('#tab-btn-cves').exists()).toBe(true);
    expect(wrapper.find('#tab-btn-sdwan').exists()).toBe(true);
    expect(wrapper.find('#tab-btn-switching').exists()).toBe(true);
    expect(wrapper.find('#tab-btn-sla').exists()).toBe(true);
    expect(wrapper.find('#tab-btn-wifi').exists()).toBe(true);
    expect(wrapper.find('.alert-error').exists()).toBe(false);
  });

  it('muestra la pestaña Diagnóstico & SIEM para roles administrativos y renderiza DiagnosticsAndSiemPanel (Hito 29.3)', async () => {
    const wrapper = mount(EnterpriseComplianceView, {
      global: {
        stubs: {
          DiagnosticsAndSiemPanel: {
            template: '<div id="diagnostics-panel-stub">Panel Diagnóstico Stub</div>',
          },
          FleetCveMatrix: true,
          ImmutableAuditLogsView: true,
        },
      },
    });

    const diagTabBtn = wrapper.find('#tab-btn-diagnostics');
    expect(diagTabBtn.exists()).toBe(true);

    await diagTabBtn.trigger('click');
    await vi.waitFor(() => {
      expect(wrapper.find('#panel-diagnostics').exists()).toBe(true);
    });
    expect(wrapper.find('#diagnostics-panel-stub').exists()).toBe(true);
  });

  it('renderiza connection_count y estimated_pps (pps) en la tabla de anomalías de SLA y controla el botón superior FastDrop (Hito 30.14 - Spec 91)', async () => {
    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/traffic-flow/anomalies')) {
        return {
          data: {
            items: [
              {
                ip_address: '198.51.100.50',
                connection_count: 650,
                estimated_pps: 1200,
                protocols: ['tcp'],
                anomaly_type: 'HIGH_CONNECTION_COUNT',
                severity: 'CRITICAL',
              },
            ],
          },
          status: 200,
          headers: new Headers(),
        } as unknown as ApiResponse;
      }
      return { data: {}, status: 200, headers: new Headers() } as unknown as ApiResponse;
    });

    const wrapper = mount(EnterpriseComplianceView);
    const slaTabBtn = wrapper.find('#tab-btn-sla');
    await slaTabBtn.trigger('click');

    await vi.waitFor(() => {
      expect(wrapper.text()).toContain('198.51.100.50');
    });

    // Validar paridad de columnas sin guiones "—"
    expect(wrapper.text()).toContain('650');
    expect(wrapper.text()).toContain('1200 pps');
    expect(wrapper.text()).toContain('CRITICAL');
    expect(wrapper.text()).toContain('(HIGH_CONNECTION_COUNT)');

    // El botón superior no debe estar deshabilitado porque hay 1 anomalía
    const topMitigateBtn = wrapper.find<HTMLButtonElement>('#btn-mitigate-traffic-anomaly');
    expect(topMitigateBtn.element.disabled).toBe(false);

    // Ejecutar mitigación en 1 clic
    const postSpy = vi.spyOn(http, 'post').mockResolvedValue({
      data: { status: 'MITIGATED', target_ip: '198.51.100.50' },
      status: 200,
      headers: new Headers(),
    } as unknown as ApiResponse);

    await topMitigateBtn.trigger('click');
    expect(postSpy).toHaveBeenCalledWith(
      '/api/v1/traffic-flow/mitigate',
      expect.objectContaining({
        target_ip: '198.51.100.50',
        action: 'fast_drop',
        duration_seconds: 300,
      }),
    );
  });

  it('deshabilita el botón superior de mitigación y rechaza mitigar si no hay anomalías o IP es 0.0.0.0 (Hito 30.14 - Spec 91)', async () => {
    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/traffic-flow/anomalies')) {
        return {
          data: { items: [] },
          status: 200,
          headers: new Headers(),
        } as unknown as ApiResponse;
      }
      return { data: {}, status: 200, headers: new Headers() } as unknown as ApiResponse;
    });

    const wrapper = mount(EnterpriseComplianceView);
    const slaTabBtn = wrapper.find('#tab-btn-sla');
    await slaTabBtn.trigger('click');

    await vi.waitFor(() => {
      expect(wrapper.text()).toContain('Cero anomalías volumétricas detectadas');
    });

    const topMitigateBtn = wrapper.find<HTMLButtonElement>('#btn-mitigate-traffic-anomaly');
    expect(topMitigateBtn.element.disabled).toBe(true);

    const postSpy = vi.spyOn(http, 'post');
    // Intento forzado de llamada a la función interna no debe llamar a la API
    await (
      wrapper.vm as unknown as { handleMitigateAnomaly: (ip?: string) => Promise<void> }
    ).handleMitigateAnomaly('0.0.0.0');
    expect(postSpy).not.toHaveBeenCalled();
    expect(wrapper.text()).toContain('No hay ninguna IP anómala válida seleccionada para mitigar.');
  });

  it('traduce completamente al inglés CIS Hardening (incluyendo hallazgos d.finding), L2 Security & Rogue DHCP y SLA Telemetry al activar locale en (Hito 30.16 - Spec 93)', async () => {
    const { useI18n } = await import('@/composables/useI18n');
    const { setLocale } = useI18n();
    setLocale('en');

    try {
      const wrapper = mount(EnterpriseComplianceView);

      // 1. Verificar pestaña CIS Hardening en inglés
      await wrapper.find('#tab-btn-cis').trigger('click');
      await vi.waitFor(() => {
        expect(wrapper.text()).toContain('Overall CIS Security Compliance Score');
      });
      expect(wrapper.text()).toContain('Customize Enterprise Policies');
      expect(wrapper.text()).toContain('Active in Policy');
      expect(wrapper.text()).toContain('Official Standards');
      // El hallazgo técnico de CIS-1.1 / CIS-1.2 debe mostrarse traducido al inglés
      expect(wrapper.text()).not.toContain('Servicios inseguros activos en el router');

      // 2. Verificar pestaña L2 Security & Rogue DHCP en inglés
      await wrapper.find('#tab-btn-switching').trigger('click');
      await vi.waitFor(() => {
        expect(wrapper.text()).toContain('Deploy Across Fleet (Bulk Ops)');
      });
      expect(wrapper.text()).toContain(
        'Configure DHCP Snooping individually per Bridge under Safe Mode (60s)',
      );
      expect(wrapper.text()).toContain('Unauthorized DHCP Servers Detected (Rogue DHCP)');

      // 3. Verificar pestaña SLA Telemetry & Traffic Anomalies en inglés
      await wrapper.find('#tab-btn-sla').trigger('click');
      await vi.waitFor(() => {
        expect(wrapper.text()).toContain('Traffic Anomaly Detection & 1-Click Mitigation');
      });
      expect(wrapper.text()).toContain('Probe WAN Gateway + Quad9 (9.9.9.9)');
      expect(wrapper.text()).toContain('Suggested Target / Gateway');
      expect(wrapper.text()).toContain('Mitigate Anomaly (FastDrop 300s)');
    } finally {
      setLocale('es');
    }
  });

  afterEach(() => {
    useI18n().setLocale('es');
  });

  it('usa RgConfirmModal y banners reactivos para handleDeleteSsid y handleKickClient en la pestaña Wi-Fi', async () => {
    const deleteSpy = vi.spyOn(http, 'delete').mockResolvedValue({
      status: 200,
      data: { status: 'ok' },
      headers: new Headers(),
    });

    const wrapper = mount(EnterpriseComplianceView);
    await wrapper.find('#tab-btn-wifi').trigger('click');
    await flushPromises();

    // 1. handleDeleteSsid: cancelar no llama DELETE; aceptar llama DELETE y muestra banner success
    const delSsidBtn = wrapper.find('button[aria-label="Eliminar Corp-Secure"]');
    expect(delSsidBtn.exists()).toBe(true);
    await delSsidBtn.trigger('click');
    await flushPromises();

    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(true);
    expect(deleteSpy).not.toHaveBeenCalled();

    await wrapper.find('.btn-confirm-cancel').trigger('click');
    await flushPromises();
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(false);
    expect(deleteSpy).not.toHaveBeenCalled();

    await delSsidBtn.trigger('click');
    await flushPromises();
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();

    expect(deleteSpy).toHaveBeenCalledWith('/api/v1/wifi/capsman/r-1/configurations/ssid-1');
    expect(wrapper.find('.alert-banner.alert-success[role="status"]').text()).toContain(
      'Corp-Secure',
    );

    // 2. handleKickClient: cancelar no llama DELETE; aceptar llama DELETE; error muestra alert-error
    deleteSpy.mockClear();
    const kickBtn = wrapper.find('button[aria-label*="F4:D4:88:12:34:56"]');
    expect(kickBtn.exists()).toBe(true);
    await kickBtn.trigger('click');
    await flushPromises();

    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(true);
    await wrapper.find('.btn-confirm-cancel').trigger('click');
    await flushPromises();
    expect(deleteSpy).not.toHaveBeenCalled();

    await kickBtn.trigger('click');
    await flushPromises();
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();

    expect(deleteSpy).toHaveBeenCalledWith('/api/v1/wifi/clients/r-1/F4%3AD4%3A88%3A12%3A34%3A56');
    expect(wrapper.find('.alert-banner.alert-success[role="status"]').text()).toContain(
      'F4:D4:88:12:34:56',
    );

    deleteSpy.mockRejectedValueOnce({ detail: 'No se pudo expulsar cliente Wi-Fi' });
    await kickBtn.trigger('click');
    await flushPromises();
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();

    expect(wrapper.find('.alert-banner.alert-error[role="alert"]').text()).toContain(
      'No se pudo expulsar cliente Wi-Fi',
    );
  });

  it('respeta guardias cve_scanner_enabled, rogue_dhcp_enabled e ipfix_analytics_enabled y muestra error al guardar CIS', async () => {
    const authStore = useAuthStore();
    authStore.updateTenantFeatures({
      cve_scanner_enabled: false,
      rogue_dhcp_enabled: false,
      ipfix_analytics_enabled: false,
    });
    const getSpy = vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: {},
      headers: new Headers(),
    });
    vi.spyOn(http, 'put').mockRejectedValueOnce({ detail: 'Fallo al guardar políticas CIS' });

    const wrapper = mount(EnterpriseComplianceView);
    await flushPromises();

    expect(wrapper.find('#tab-btn-cves').exists()).toBe(false);
    expect(wrapper.find('#tab-btn-switching').exists()).toBe(false);

    await wrapper.find('#tab-btn-sla').trigger('click');
    await flushPromises();
    expect(wrapper.find('.traffic-anomalies-card').exists()).toBe(false);
    expect(getSpy.mock.calls.some((c) => String(c[0]).includes('/traffic-flow/anomalies'))).toBe(
      false,
    );

    await wrapper.find('#tab-btn-cis').trigger('click');
    await flushPromises();
    const policyBtn = wrapper.find('#btn-open-cis-policies');
    expect(policyBtn.exists()).toBe(true);
    await policyBtn.trigger('click');
    await flushPromises();
    const savePolicyBtn = wrapper.find('#btn-save-cis-policies');
    expect(savePolicyBtn.exists()).toBe(true);
    await savePolicyBtn.trigger('click');
    await flushPromises();
    expect(wrapper.text()).toContain('Fallo al guardar políticas CIS');
    wrapper.unmount();
  });

  it('alinea permisos RBAC de anomalías de tráfico con traffic_flow.py (AUDITOR bloqueado, SUPPORT_L1 solo lectura, SUPPORT_L2 mitiga)', async () => {
    const authStore = useAuthStore();
    authStore.updateTenantFeatures({
      ipfix_analytics_enabled: true,
      sla_tracker_enabled: true,
    });
    const getSpy = vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/traffic-flow/anomalies')) {
        return {
          status: 200,
          data: {
            items: [
              {
                ip_address: '198.51.100.77',
                pps: 145000,
                severity: 'HIGH',
                protocol: 'UDP',
              },
            ],
          },
          headers: new Headers(),
        };
      }
      if (url.includes('/inventory/routers')) {
        return {
          status: 200,
          data: [{ id: 'r-1', display_name: 'Core-1', ip_address: '10.0.0.1' }],
          headers: new Headers(),
        };
      }
      return { status: 200, data: [], headers: new Headers() };
    });

    // 1. AUDITOR: no debe consultar /traffic-flow/anomalies ni mostrar tarjeta de anomalías
    authStore.setAuth({
      id: 'u-aud',
      username: 'auditor_ro',
      email: 'auditor@rosgrid.local',
      role: 'AUDITOR',
      tenant_id: 't-1',
      tenant_slug: 'corp',
      totp_enabled: true,
      tenant_feature_flags: { ipfix_analytics_enabled: true, sla_tracker_enabled: true },
    });
    const wrapperAud = mount(EnterpriseComplianceView);
    await flushPromises();
    await wrapperAud.find('#tab-btn-sla').trigger('click');
    await flushPromises();
    expect(wrapperAud.find('.traffic-anomalies-card').exists()).toBe(false);
    expect(getSpy.mock.calls.some((c) => String(c[0]).includes('/traffic-flow/anomalies'))).toBe(
      false,
    );
    wrapperAud.unmount();

    // 2. SUPPORT_L1: consulta anomalías en modo solo lectura pero sin botones de mitigación FastDrop
    getSpy.mockClear();
    authStore.setAuth({
      id: 'u-l1',
      username: 'noc_l1',
      email: 'l1@rosgrid.local',
      role: 'SUPPORT_L1',
      tenant_id: 't-1',
      tenant_slug: 'corp',
      totp_enabled: true,
      tenant_feature_flags: { ipfix_analytics_enabled: true, sla_tracker_enabled: true },
    });
    const wrapperL1 = mount(EnterpriseComplianceView);
    await flushPromises();
    await wrapperL1.find('#tab-btn-sla').trigger('click');
    await flushPromises();
    expect(wrapperL1.find('.traffic-anomalies-card').exists()).toBe(true);
    expect(getSpy.mock.calls.some((c) => String(c[0]).includes('/traffic-flow/anomalies'))).toBe(
      true,
    );
    expect(wrapperL1.find('#btn-mitigate-traffic-anomaly').exists()).toBe(false);
    wrapperL1.unmount();

    // 3. SUPPORT_L2: consulta anomalías y expone botón de mitigación FastDrop
    getSpy.mockClear();
    authStore.setAuth({
      id: 'u-l2',
      username: 'noc_l2',
      email: 'l2@rosgrid.local',
      role: 'SUPPORT_L2',
      tenant_id: 't-1',
      tenant_slug: 'corp',
      totp_enabled: true,
      tenant_feature_flags: { ipfix_analytics_enabled: true, sla_tracker_enabled: true },
    });
    const wrapperL2 = mount(EnterpriseComplianceView);
    await flushPromises();
    await wrapperL2.find('#tab-btn-sla').trigger('click');
    await flushPromises();
    expect(wrapperL2.find('.traffic-anomalies-card').exists()).toBe(true);
    expect(wrapperL2.find('#btn-mitigate-traffic-anomaly').exists()).toBe(true);
    wrapperL2.unmount();
  });
});
