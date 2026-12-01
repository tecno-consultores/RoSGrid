<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  /* eslint-disable sonarjs/no-duplicate-string */
  import type { WebFigDynamic } from '@/types';
  import { computed, defineAsyncComponent, onMounted, ref, watch } from 'vue';
  import { useRoute, useRouter } from 'vue-router';
  import { useI18n } from '@/composables/useI18n';
  import { useManagedTimers } from '@/composables/useManagedTimers';
  import { http } from '@/api/httpClient';
  import { useAuthStore } from '@/stores/useAuthStore';
  import { useInventoryStore } from '@/stores/useInventoryStore';
  import type {
    CapsmanOverviewResponse,
    CisAuditResponse,
    CisAutoHardenResponse,
    CisDirectiveResult,
    CisPoliciesConfigRequest,
    CisPoliciesConfigResponse,
    CisPolicyRule,
    ConfigDriftCheckResponse,
    ConfigDriftRevertResponse,
    DhcpSnoopingState,
    GoldenConfigTemplate,
    RogueDhcpAlertItem,
    RogueDhcpIsolatePortResponse,
    SdwanMultiWanFailoverResponse,
    SdwanSpokeTunnel,
    SdwanTopologyResponse,
    SlaMetricItem,
    SlaReportSummary,
    WifiClientItem,
    WifiSsidProfile,
    TenantFeatureFlags,
  } from '@/types';

  import DiagnosticsAndSiemPanel from '@/components/operations/DiagnosticsAndSiemPanel.vue';
  import NotificationChannelsPanel from '@/components/operations/NotificationChannelsPanel.vue';
  import CapsmanProvisioningModal from '@/components/wifi/CapsmanProvisioningModal.vue';
  import CapsmanQuickSetupModal from '@/components/wifi/CapsmanQuickSetupModal.vue';
  import CapsmanSecurityProfilesModal from '@/components/wifi/CapsmanSecurityProfilesModal.vue';
  import CapsmanSsidModal from '@/components/wifi/CapsmanSsidModal.vue';
  import RgConfirmModal from '@/components/common/RgConfirmModal.vue';

  const FleetCveMatrix = defineAsyncComponent(() => import('@/views/FleetCveMatrix.vue'));
  const ImmutableAuditLogsView = defineAsyncComponent(
    () => import('@/views/ImmutableAuditLogsView.vue'),
  );

  const route = useRoute();
  const router = useRouter();
  const { t } = useI18n();
  const authStore = useAuthStore();
  const inventoryStore = useInventoryStore();
  const { setManagedTimeout } = useManagedTimers();

  type TabType =
    | 'drift'
    | 'cis'
    | 'cves'
    | 'audit'
    | 'sdwan'
    | 'switching'
    | 'sla'
    | 'wifi'
    | 'notifications'
    | 'diagnostics';

  interface TabDef {
    id: TabType;
    flag?: keyof TenantFeatureFlags;
    actionKey?: string;
    allowedRoles?: string[];
  }

  const allTabs: TabDef[] = [
    {
      id: 'drift',
      flag: 'config_drift_monitoring_enabled',
      actionKey: 'ENTERPRISE_CIS_DRIFT_COMPLIANCE',
    },
    {
      id: 'cis',
      flag: 'cis_audit_enabled',
      actionKey: 'ENTERPRISE_CIS_DRIFT_COMPLIANCE',
    },
    {
      id: 'cves',
      flag: 'cve_scanner_enabled',
      actionKey: 'TOPOLOGY_L2_CVE_SYSLOG_MCP',
    },
    { id: 'audit', actionKey: 'AUDIT_LOGS_QUERY' },
    {
      id: 'sdwan',
      flag: 'sdwan_orchestrator_enabled',
      actionKey: 'ENTERPRISE_SDWAN_SLA_ROGUEDHCP',
    },
    {
      id: 'switching',
      flag: 'rogue_dhcp_enabled',
      actionKey: 'ENTERPRISE_SDWAN_SLA_ROGUEDHCP',
    },
    {
      id: 'sla',
      flag: 'sla_tracker_enabled',
      actionKey: 'ENTERPRISE_SDWAN_SLA_ROGUEDHCP',
    },
    {
      id: 'wifi',
      flag: 'capsman_wifi_enabled',
      actionKey: 'WIFI_CAPSMAN_PROVISIONING',
    },
    {
      id: 'notifications',
      flag: 'outbound_webhooks_enabled',
      allowedRoles: ['SUPERADMIN_GLOBAL', 'TENANT_ADMIN', 'SUPERVISOR'],
    },
    {
      id: 'diagnostics',
      allowedRoles: ['SUPERADMIN_GLOBAL', 'TENANT_ADMIN'],
    },
  ];

  const availableTabs = computed(() => {
    return allTabs.filter((tab) => {
      if (tab.flag && !authStore.isFeatureEnabled(tab.flag)) {
        return false;
      }
      if (!authStore.user) {
        return !tab.allowedRoles && !tab.actionKey;
      }
      const activeRole = authStore.currentRole || authStore.user?.role;
      if (tab.allowedRoles && (!activeRole || !tab.allowedRoles.includes(activeRole))) {
        return false;
      }
      return !tab.actionKey || authStore.canUseUserFeature(tab.actionKey, false);
    });
  });

  function isTabAllowed(tabId: TabType): boolean {
    return availableTabs.value.some((t) => t.id === tabId);
  }

  const canWriteCompliance = computed(
    () =>
      Boolean(authStore.user) &&
      authStore.canUseUserFeature('ENTERPRISE_CIS_DRIFT_COMPLIANCE', true),
  );
  const canWriteSdwanSlaSwitching = computed(
    () =>
      Boolean(authStore.user) &&
      authStore.canUseUserFeature('ENTERPRISE_SDWAN_SLA_ROGUEDHCP', true),
  );
  const canWriteWifi = computed(
    () => Boolean(authStore.user) && authStore.canUseUserFeature('WIFI_CAPSMAN_PROVISIONING', true),
  );

  const TRAFFIC_READ_ROLES = new Set<string>([
    'SUPERADMIN_GLOBAL',
    'TENANT_ADMIN',
    'SUPERVISOR',
    'SUPPORT_L1',
    'SUPPORT_L2',
    'SUPPORT_L3',
    'NOC_MONITOR',
  ]);

  const TRAFFIC_WRITE_ROLES = new Set<string>([
    'SUPERADMIN_GLOBAL',
    'TENANT_ADMIN',
    'SUPERVISOR',
    'SUPPORT_L2',
    'SUPPORT_L3',
  ]);

  const canReadTrafficAnomalies = computed(() => {
    if (!authStore.user || !authStore.isFeatureEnabled('ipfix_analytics_enabled')) {
      return false;
    }
    const activeRole = authStore.currentRole || authStore.user.role;
    if (!activeRole || !TRAFFIC_READ_ROLES.has(activeRole)) {
      return false;
    }
    return authStore.canUseUserFeature('BGP_LOOKING_GLASS_IPFIX', false);
  });

  const canMitigateTrafficAnomalies = computed(() => {
    if (!canReadTrafficAnomalies.value) {
      return false;
    }
    const activeRole = authStore.currentRole || authStore.user?.role;
    if (!activeRole || !TRAFFIC_WRITE_ROLES.has(activeRole)) {
      return false;
    }
    return authStore.canUseUserFeature('BGP_LOOKING_GLASS_IPFIX', true);
  });

  const initialQueryTab = route?.query?.tab as TabType | undefined;
  const activeTab = ref<TabType>(
    initialQueryTab && availableTabs.value.some((t) => t.id === initialQueryTab)
      ? initialQueryTab
      : availableTabs.value[0]?.id || 'cves',
  );

  watch(activeTab, (newTab) => {
    if (router && route && route.query?.tab !== newTab) {
      router.replace({ query: { ...route.query, tab: newTab } }).catch(() => {});
    }
  });

  watch(
    () => route?.query?.tab,
    (newTab) => {
      if (
        newTab &&
        typeof newTab === 'string' &&
        availableTabs.value.some((t) => t.id === newTab)
      ) {
        activeTab.value = newTab as TabType;
      }
    },
  );

  watch(
    availableTabs,
    (tabs) => {
      if (tabs.length > 0 && !tabs.some((t) => t.id === activeTab.value)) {
        activeTab.value = tabs[0].id;
      }
    },
    { immediate: true },
  );

  const selectedRouterId = ref<string>('');
  const isLoading = ref<boolean>(false);
  const actionLoading = ref<boolean>(false);
  const errorMessage = ref<string>('');
  const successMessage = ref<string>('');

  // 1. Config Drift State
  const goldenTemplates = ref<GoldenConfigTemplate[]>([]);
  const driftResult = ref<ConfigDriftCheckResponse | null>(null);
  const selectedTemplateId = ref<string>('');

  // 2. CIS Hardening State
  const cisAudit = ref<CisAuditResponse | null>(null);
  const showCisPolicyModal = ref(false);
  const cisPoliciesConfig = ref<CisPoliciesConfigResponse | null>(null);
  const editingPolicies = ref<CisPolicyRule[]>([]);
  const selectedCisProfile = ref<string>('CORPORATE');
  const savingPolicies = ref(false);
  const cisFilterProfile = ref<'ALL' | 'ISP' | 'CORPORATE' | 'ENABLED' | 'DISABLED'>('ALL');
  const remediationTargetDirective = ref<CisDirectiveResult | null>(null);

  const filteredDirectives = computed(() => {
    const list = cisAudit.value?.directives || [];
    if (cisFilterProfile.value === 'ISP') {
      return list.filter((d) => d.profile_target === 'ALL' || d.profile_target === 'ISP');
    }
    if (cisFilterProfile.value === 'CORPORATE') {
      return list.filter((d) => d.profile_target === 'ALL' || d.profile_target === 'CORPORATE');
    }
    if (cisFilterProfile.value === 'ENABLED') {
      return list.filter((d) => d.enabled !== false);
    }
    if (cisFilterProfile.value === 'DISABLED') {
      return list.filter((d) => d.enabled === false);
    }
    return list;
  });

  function recalculateLocalScore() {
    if (!cisAudit.value?.directives) return;
    const active = cisAudit.value.directives.filter((d) => d.enabled !== false);
    const totalActiveWeight = active.reduce((acc, cur) => acc + (cur.weight || 0), 0) || 1;
    const earned = active.filter((d) => d.passed).reduce((acc, cur) => acc + (cur.weight || 0), 0);
    const score = Math.min(100, Math.round((earned / totalActiveWeight) * 100));
    cisAudit.value.security_score = score;
    cisAudit.value.compliance_grade =
      score >= 90 ? 'A' : score >= 75 ? 'B' : score >= 60 ? 'C' : 'F';
    cisAudit.value.total_directives = active.length;
    cisAudit.value.passed_directives = active.filter((d) => d.passed).length;
    cisAudit.value.failed_directives = Math.max(
      0,
      active.length - cisAudit.value.passed_directives,
    );
  }

  async function toggleDirectiveEnabled(d: CisDirectiveResult) {
    d.enabled = d.enabled === false ? true : false;
    recalculateLocalScore();
    if (cisPoliciesConfig.value?.rules) {
      const match = cisPoliciesConfig.value.rules.find((r) => r.code === d.code);
      if (match) {
        match.enabled = d.enabled;
      }
      try {
        await http.put<CisPoliciesConfigResponse>('/api/v1/compliance/cis-policies', {
          profile: cisPoliciesConfig.value.profile,
          rules: cisPoliciesConfig.value.rules,
        });
      } catch (err: unknown) {
        errorMessage.value = extractComplianceError(
          err,
          t('enterprise.err_sync_cis_directive', 'Error sincronizando directiva CIS.'),
        );
      }
    }
  }

  function openRemediationModal(d: CisDirectiveResult) {
    remediationTargetDirective.value = d;
  }

  async function confirmApplyDirective() {
    if (!remediationTargetDirective.value) return;
    const code = remediationTargetDirective.value.code;
    remediationTargetDirective.value = null;
    await handleApplySingleDirective(code);
  }

  // 3. SD-WAN State
  const sdwanTopology = ref<SdwanTopologyResponse | null>(null);
  const sdwanSpokes = ref<SdwanSpokeTunnel[]>([]);
  const newSpoke = ref({
    spoke_name: '',
    hub_router_id: '',
    spoke_router_id: '',
    routing_protocol: 'BGP',
    multi_wan_failover_enabled: true,
  });
  const multiWanForm = ref({
    primary_wan_interface: 'ether1-fiber',
    backup_wan_interface: 'lte1',
    check_host: '9.9.9.9',
    failover_threshold_ms: 80,
  });

  // 4. Switching & Rogue DHCP State
  const snoopingBridges = ref<DhcpSnoopingState[]>([]);
  const rogueAlerts = ref<RogueDhcpAlertItem[]>([]);
  const selectedBridgeForSnooping = ref<DhcpSnoopingState | null>(null);
  const snoopingForm = ref<{
    bridge_name: string;
    enabled: boolean;
    add_dhcp_option82: boolean;
    all_ports: string[];
    trusted_ports: string[];
    manual_trusted_port: string;
  }>({
    bridge_name: '',
    enabled: true,
    add_dhcp_option82: false,
    all_ports: [],
    trusted_ports: [],
    manual_trusted_port: '',
  });

  function openSnoopingConfigModal(bridge: DhcpSnoopingState) {
    const allPorts = Array.from(
      new Set([...(bridge.trusted_ports || []), ...(bridge.untrusted_ports || [])]),
    );
    selectedBridgeForSnooping.value = bridge;
    snoopingForm.value = {
      bridge_name: bridge.bridge_name,
      enabled: !bridge.dhcp_snooping_enabled ? true : bridge.dhcp_snooping_enabled,
      add_dhcp_option82: Boolean(bridge.add_dhcp_option82),
      all_ports: allPorts,
      trusted_ports: [...(bridge.trusted_ports || [])],
      manual_trusted_port: '',
    };
  }

  function toggleTrustedPortInForm(portName: string) {
    const idx = snoopingForm.value.trusted_ports.indexOf(portName);
    if (idx >= 0) {
      snoopingForm.value.trusted_ports.splice(idx, 1);
    } else {
      snoopingForm.value.trusted_ports.push(portName);
    }
  }

  function addManualTrustedPort() {
    const p = snoopingForm.value.manual_trusted_port.trim();
    if (!p) return;
    if (!snoopingForm.value.all_ports.includes(p)) {
      snoopingForm.value.all_ports.push(p);
    }
    if (!snoopingForm.value.trusted_ports.includes(p)) {
      snoopingForm.value.trusted_ports.push(p);
    }
    snoopingForm.value.manual_trusted_port = '';
  }

  async function handleSaveBridgeSnooping() {
    if (!selectedRouterId.value || !selectedBridgeForSnooping.value) return;
    actionLoading.value = true;
    errorMessage.value = '';
    const untrusted = snoopingForm.value.all_ports.filter(
      (p) => !snoopingForm.value.trusted_ports.includes(p),
    );
    try {
      const res = await http.post<DhcpSnoopingState>('/api/v1/switching/dhcp-snooping/enable', {
        router_id: selectedRouterId.value,
        bridge_name: snoopingForm.value.bridge_name,
        enabled: snoopingForm.value.enabled,
        add_dhcp_option82: snoopingForm.value.add_dhcp_option82,
        trusted_ports: snoopingForm.value.trusted_ports,
        untrusted_ports: untrusted,
      });
      const target = snoopingBridges.value.find((b) => b.bridge_name === res.data.bridge_name);
      if (target) {
        target.dhcp_snooping_enabled = res.data.dhcp_snooping_enabled;
        target.add_dhcp_option82 = res.data.add_dhcp_option82;
        target.trusted_ports = res.data.trusted_ports;
        target.untrusted_ports = res.data.untrusted_ports;
      }
      successMessage.value = t('enterprise.switching_saved_msg', {
        state: res.data.dhcp_snooping_enabled
          ? t('enterprise.switching_enabled_word')
          : t('enterprise.switching_disabled_word'),
        bridge: res.data.bridge_name,
        count: (res.data.trusted_ports || []).length,
      });
      selectedBridgeForSnooping.value = null;
    } catch (err: unknown) {
      const e = err as {
        detail?: string;
        response?: { data?: { detail?: string } };
        message?: string;
      };
      errorMessage.value =
        e.detail || e.response?.data?.detail || e.message || t('enterprise.err_dhcp_snooping');
    } finally {
      actionLoading.value = false;
    }
  }

  function navigateToBulkDhcpSnooping(bridgeName?: string) {
    router.push({
      path: '/bulk-ops',
      query: {
        template: 'SEGURIDAD_L2_DHCP_SNOOPING_Y_OPTION82',
        bridge: bridgeName || snoopingBridges.value[0]?.bridge_name || 'bridge1',
        from: 'switching',
      },
    });
  }

  // 5. SLA State
  interface SlaDiscoveredTargetItem {
    target_host: string;
    target_name: string;
    category: 'ROUTER_GATEWAY' | 'ROUTER_DNS' | 'PUBLIC_REFERENCE';
    recommended_threshold_ms: number;
    interface?: string | null;
  }

  const DEFAULT_SLA_TARGETS: SlaDiscoveredTargetItem[] = [
    {
      target_host: '9.9.9.9',
      target_name: 'Quad9-Primary-DNS (Anycast Security)',
      category: 'PUBLIC_REFERENCE',
      recommended_threshold_ms: 40,
    },
    {
      target_host: '149.112.112.112',
      target_name: 'Quad9-Secondary-DNS',
      category: 'PUBLIC_REFERENCE',
      recommended_threshold_ms: 40,
    },
    {
      target_host: '1.1.1.1',
      target_name: 'Cloudflare-Primary-DNS',
      category: 'PUBLIC_REFERENCE',
      recommended_threshold_ms: 40,
    },
    {
      target_host: '8.8.8.8',
      target_name: 'Google-Primary-DNS',
      category: 'PUBLIC_REFERENCE',
      recommended_threshold_ms: 45,
    },
    {
      target_host: '208.67.222.222',
      target_name: 'Cisco-OpenDNS',
      category: 'PUBLIC_REFERENCE',
      recommended_threshold_ms: 45,
    },
  ];

  const slaMetrics = ref<SlaMetricItem[]>([]);
  const slaDiscoveredTargets = ref<SlaDiscoveredTargetItem[]>([...DEFAULT_SLA_TARGETS]);
  const selectedSlaPresetHost = ref<string>('9.9.9.9');
  const slaProbeForm = ref({
    target_host: '9.9.9.9',
    target_name: 'Quad9-Primary-DNS (Anycast Security)',
    sla_threshold_ms: 40,
    count: 10,
  });
  const slaReport = ref<SlaReportSummary | null>(null);

  function handleSlaPresetChange() {
    if (selectedSlaPresetHost.value === 'CUSTOM') {
      slaProbeForm.value.target_host = '';
      slaProbeForm.value.target_name = t('enterprise.sla_custom_link_name');
      return;
    }
    const found = slaDiscoveredTargets.value.find(
      (item) => item.target_host === selectedSlaPresetHost.value,
    );
    if (found) {
      slaProbeForm.value.target_host = found.target_host;
      slaProbeForm.value.target_name = found.target_name;
      slaProbeForm.value.sla_threshold_ms = found.recommended_threshold_ms;
    }
  }

  // 6. Wi-Fi CAPsMAN State
  const capsmanOverview = ref<CapsmanOverviewResponse | null>(null);
  const wifiSsids = ref<WifiSsidProfile[]>([]);
  const wifiClients = ref<WifiClientItem[]>([]);
  const showQuickSetupModal = ref(false);
  const showSecProfilesModal = ref(false);
  const showProvisioningModal = ref(false);
  const showSsidModal = ref(false);
  const selectedSsidForEdit = ref<WifiSsidProfile | null>(null);
  const isTogglingCapsman = ref(false);
  const isReprovisioning = ref(false);

  function extractComplianceError(rawErr: unknown, fallback: string): string {
    if (rawErr && typeof rawErr === 'object') {
      const err = rawErr as {
        detail?: string;
        response?: { data?: { detail?: string; message?: string } };
        message?: string;
      };
      return (
        err.detail ||
        err.response?.data?.detail ||
        err.response?.data?.message ||
        err.message ||
        fallback
      );
    }
    return fallback;
  }

  async function handleToggleCapsman(enabled: boolean) {
    if (!selectedRouterId.value) return;
    isTogglingCapsman.value = true;
    try {
      const res = await http.post<{ message?: string }>(
        `/api/v1/wifi/capsman/${selectedRouterId.value}/manager/toggle`,
        {
          enabled,
          require_peer_certificate: false,
          auto_certificates: true,
        },
      );
      successMessage.value = res.data?.message || t('enterprise.msg_capsman_toggled');
      await loadWifiTab();
    } catch (rawErr: unknown) {
      errorMessage.value = extractComplianceError(rawErr, t('enterprise.err_toggle_capsman'));
    } finally {
      isTogglingCapsman.value = false;
    }
  }

  async function handleReprovisionFleet() {
    if (!selectedRouterId.value) return;
    isReprovisioning.value = true;
    try {
      const res = await http.post<{ message?: string }>(
        `/api/v1/wifi/capsman/${selectedRouterId.value}/reprovision`,
      );
      successMessage.value = res.data?.message || t('enterprise.msg_reprovision_sent');
      await loadWifiTab();
    } catch (rawErr: unknown) {
      errorMessage.value = extractComplianceError(rawErr, t('enterprise.err_reprovision_fleet'));
    } finally {
      isReprovisioning.value = false;
    }
  }

  function handleOpenNewSsid() {
    selectedSsidForEdit.value = null;
    showSsidModal.value = true;
  }

  function handleEditSsid(ssid: WifiSsidProfile) {
    selectedSsidForEdit.value = ssid;
    showSsidModal.value = true;
  }

  async function handleToggleSsidDisabled(ssid: WifiSsidProfile) {
    if (!selectedRouterId.value) return;
    const nextDisabled = !ssid.disabled;
    try {
      await http.patch(
        `/api/v1/wifi/capsman/${selectedRouterId.value}/configurations/${encodeURIComponent(ssid.id)}`,
        { disabled: nextDisabled },
      );
      successMessage.value = nextDisabled
        ? t('enterprise.msg_ssid_disabled', { name: ssid.name })
        : t('enterprise.msg_ssid_enabled', { name: ssid.name });
      await loadWifiTab();
    } catch (rawErr: unknown) {
      errorMessage.value = extractComplianceError(rawErr, t('enterprise.err_toggle_ssid'));
    }
  }

  type CompliancePendingConfirm =
    | { kind: 'delete-ssid'; ssid: WifiSsidProfile }
    | { kind: 'kick-client'; client: WifiClientItem };

  const pendingConfirm = ref<CompliancePendingConfirm | null>(null);
  const isConfirmBusy = ref(false);

  const confirmModalTitle = computed(() => {
    if (!pendingConfirm.value) return '';
    return pendingConfirm.value.kind === 'delete-ssid'
      ? t('enterprise.confirm_delete_ssid_title')
      : t('enterprise.confirm_kick_client_title');
  });

  const confirmModalMessage = computed(() => {
    if (!pendingConfirm.value) return '';
    if (pendingConfirm.value.kind === 'delete-ssid') {
      return t('enterprise.confirm_delete_ssid_msg', { name: pendingConfirm.value.ssid.name });
    }
    const { client } = pendingConfirm.value;
    return t('enterprise.confirm_kick_client_msg', {
      mac: client.mac_address,
      target: client.hostname || client.ssid,
    });
  });

  function handleDeleteSsid(ssid: WifiSsidProfile) {
    pendingConfirm.value = { kind: 'delete-ssid', ssid };
  }

  function handleKickClient(client: WifiClientItem) {
    pendingConfirm.value = { kind: 'kick-client', client };
  }

  async function executeDeleteSsid(ssid: WifiSsidProfile) {
    try {
      await http.delete(
        `/api/v1/wifi/capsman/${selectedRouterId.value}/configurations/${encodeURIComponent(ssid.id)}`,
      );
      successMessage.value = t('enterprise.msg_ssid_deleted', { name: ssid.name });
      await loadWifiTab();
    } catch (rawErr: unknown) {
      errorMessage.value = extractComplianceError(rawErr, t('enterprise.err_delete_ssid'));
    }
  }

  async function executeKickClient(client: WifiClientItem) {
    try {
      await http.delete(
        `/api/v1/wifi/clients/${selectedRouterId.value}/${encodeURIComponent(client.mac_address)}`,
      );
      successMessage.value = t('enterprise.msg_client_kicked', { mac: client.mac_address });
      await loadWifiTab();
    } catch (rawErr: unknown) {
      errorMessage.value = extractComplianceError(rawErr, t('enterprise.err_kick_client'));
    }
  }

  async function confirmPendingAction() {
    if (!pendingConfirm.value) return;
    isConfirmBusy.value = true;
    try {
      if (pendingConfirm.value.kind === 'delete-ssid') {
        await executeDeleteSsid(pendingConfirm.value.ssid);
      } else {
        await executeKickClient(pendingConfirm.value.client);
      }
    } finally {
      isConfirmBusy.value = false;
      pendingConfirm.value = null;
    }
  }

  const routersList = computed(() => inventoryStore.routers);

  // Auto-seleccionar primer router disponible
  watch(
    () => inventoryStore.routers,
    (routers) => {
      if (routers && routers.length > 0 && !selectedRouterId.value) {
        selectedRouterId.value = routers[0].id;
      }
    },
    { immediate: true },
  );

  watch([selectedRouterId, activeTab], ([newRouterId, newTab], [oldRouterId, oldTab]) => {
    if (!newRouterId) return;
    if (newRouterId !== oldRouterId || newTab !== oldTab) {
      loadTabData();
    }
  });

  async function loadDriftTab() {
    const [tplRes, driftRes] = await Promise.all([
      http.get<GoldenConfigTemplate[]>('/api/v1/compliance/golden-templates'),
      http.get<ConfigDriftCheckResponse>(
        `/api/v1/compliance/config-drift/${selectedRouterId.value}`,
      ),
    ]);
    goldenTemplates.value = tplRes.data || [];
    driftResult.value = driftRes.data;
  }

  async function loadCisPolicies() {
    try {
      const res = await http.get<CisPoliciesConfigResponse>('/api/v1/compliance/cis-policies');
      cisPoliciesConfig.value = res.data;
      selectedCisProfile.value = res.data?.profile || 'CORPORATE';
      editingPolicies.value = JSON.parse(JSON.stringify(res.data?.rules || []));
    } catch (err) {
      console.error('Error cargando políticas CIS:', err);
    }
  }

  function openCisPolicyModal() {
    loadCisPolicies();
    showCisPolicyModal.value = true;
  }

  function applyProfilePreset(preset: 'CORPORATE' | 'ISP' | 'DATACENTER') {
    selectedCisProfile.value = preset;
    editingPolicies.value.forEach((rule) => {
      const target = rule.profile_target;
      if (preset === 'CORPORATE') {
        rule.enabled = target === 'ALL' || target === 'CORPORATE';
      } else if (preset === 'ISP') {
        rule.enabled = (target === 'ALL' || target === 'ISP') && rule.code !== 'CIS-1.10';
      } else if (preset === 'DATACENTER') {
        rule.enabled = true;
      }
    });
  }

  async function saveCisPolicies() {
    savingPolicies.value = true;
    try {
      const payload: CisPoliciesConfigRequest = {
        profile: selectedCisProfile.value,
        rules: editingPolicies.value,
      };
      const res = await http.put<CisPoliciesConfigResponse>(
        '/api/v1/compliance/cis-policies',
        payload,
      );
      cisPoliciesConfig.value = res.data;
      showCisPolicyModal.value = false;
      successMessage.value = t('enterprise.msg_cis_policies_saved');
      setManagedTimeout(() => {
        successMessage.value = '';
      }, 4000);
      if (selectedRouterId.value) {
        await loadCisTab();
      }
    } catch (err: unknown) {
      errorMessage.value = extractComplianceError(
        err,
        t('enterprise.err_save_cis_policies', 'Error guardando políticas CIS.'),
      );
    } finally {
      savingPolicies.value = false;
    }
  }

  async function loadCisTab() {
    const [auditRes] = await Promise.all([
      http.get<CisAuditResponse>(`/api/v1/compliance/cis-audit/${selectedRouterId.value}`),
      loadCisPolicies(),
    ]);
    cisAudit.value = auditRes.data;
  }

  async function loadSdwanTab() {
    const tenantId = authStore.user?.tenant_id;
    if (tenantId) {
      const topoRes = await http.get<SdwanTopologyResponse>(`/api/v1/sdwan/topology/${tenantId}`);
      sdwanTopology.value = topoRes.data;
      sdwanSpokes.value = topoRes.data?.tunnels || [];
    }
  }

  async function loadSwitchingTab() {
    const [bridgesRes, alertsRes] = await Promise.all([
      http.get<DhcpSnoopingState[]>(`/api/v1/switching/dhcp-snooping/${selectedRouterId.value}`),
      http.get<RogueDhcpAlertItem[]>(
        `/api/v1/switching/rogue-dhcp/alerts/${selectedRouterId.value}`,
      ),
    ]);
    snoopingBridges.value = bridgesRes.data || [];
    rogueAlerts.value = alertsRes.data || [];
  }

  async function loadSlaTab() {
    const [metricsRes, targetsRes] = await Promise.all([
      http.get<SlaMetricItem[]>(`/api/v1/sla/metrics/${selectedRouterId.value}?limit=20`),
      http
        .get<SlaDiscoveredTargetItem[]>(`/api/v1/sla/targets/${selectedRouterId.value}`)
        .catch(() => ({ data: DEFAULT_SLA_TARGETS })),
    ]);
    slaMetrics.value = metricsRes.data || [];
    const targets =
      Array.isArray(targetsRes.data) && targetsRes.data.length > 0
        ? targetsRes.data
        : [...DEFAULT_SLA_TARGETS];
    slaDiscoveredTargets.value = targets;
    if (
      selectedSlaPresetHost.value !== 'CUSTOM' &&
      !targets.some((t) => t.target_host === selectedSlaPresetHost.value)
    ) {
      selectedSlaPresetHost.value = '9.9.9.9';
      handleSlaPresetChange();
    }
    await loadTrafficAnomalies();
  }

  const trafficAnomalies = ref<WebFigDynamic[]>([]);
  const isMitigatingTraffic = ref(false);

  async function loadTrafficAnomalies() {
    if (!selectedRouterId.value || !canReadTrafficAnomalies.value) {
      trafficAnomalies.value = [];
      return;
    }
    try {
      const res = await http.get<{ items?: WebFigDynamic[] }>(
        `/api/v1/traffic-flow/anomalies?router_id=${selectedRouterId.value}`,
      );
      trafficAnomalies.value = res.data?.items || [];
    } catch {
      trafficAnomalies.value = [];
    }
  }

  async function handleMitigateAnomaly(targetIp?: string) {
    if (!selectedRouterId.value || !canMitigateTrafficAnomalies.value) return;
    const ip = targetIp || trafficAnomalies.value[0]?.ip_address || trafficAnomalies.value[0]?.ip;
    if (!ip || ip === '0.0.0.0') {
      errorMessage.value = t('enterprise.err_no_anomaly_ip');
      return;
    }
    isMitigatingTraffic.value = true;
    try {
      await http.post('/api/v1/traffic-flow/mitigate', {
        router_id: selectedRouterId.value,
        target_ip: ip,
        action: 'fast_drop',
        duration_seconds: 300,
        comment: t('enterprise.mitigate_comment'),
      });
      successMessage.value = t('enterprise.msg_anomaly_mitigated', { ip: String(ip) });
      await loadTrafficAnomalies();
    } catch (err: unknown) {
      const e = err as { message?: string; detail?: string };
      errorMessage.value = e.detail || e.message || t('enterprise.err_mitigate_anomaly');
    } finally {
      isMitigatingTraffic.value = false;
    }
  }

  async function loadWifiTab() {
    const [overviewRes, ssidsRes, clientsRes] = await Promise.all([
      http.get<CapsmanOverviewResponse>(`/api/v1/wifi/capsman/${selectedRouterId.value}/overview`),
      http.get<WifiSsidProfile[]>(`/api/v1/wifi/capsman/${selectedRouterId.value}/ssids`),
      http.get<WifiClientItem[]>(`/api/v1/wifi/clients/${selectedRouterId.value}`),
    ]);
    capsmanOverview.value = overviewRes.data;
    wifiSsids.value = ssidsRes.data || [];
    wifiClients.value = clientsRes.data || [];
  }

  async function loadTabData() {
    errorMessage.value = '';
    successMessage.value = '';
    if (!availableTabs.value.some((t) => t.id === activeTab.value)) {
      if (availableTabs.value.length > 0) {
        activeTab.value = availableTabs.value[0].id;
      }
      return;
    }
    if (
      activeTab.value === 'notifications' ||
      activeTab.value === 'cves' ||
      activeTab.value === 'audit' ||
      activeTab.value === 'diagnostics'
    ) {
      isLoading.value = false;
      return;
    }
    if (!selectedRouterId.value) return;

    isLoading.value = true;
    try {
      switch (activeTab.value) {
        case 'drift':
          await loadDriftTab();
          break;
        case 'cis':
          await loadCisTab();
          break;
        case 'sdwan':
          await loadSdwanTab();
          break;
        case 'switching':
          await loadSwitchingTab();
          break;
        case 'sla':
          await loadSlaTab();
          break;
        case 'wifi':
          await loadWifiTab();
          break;
      }
    } catch (err: unknown) {
      const e = err as { message?: string; detail?: string };
      errorMessage.value = e.detail || e.message || t('enterprise.err_sync_enterprise');
    } finally {
      isLoading.value = false;
    }
  }

  // 1. Revert Config Drift
  async function handleRevertDrift() {
    if (!selectedRouterId.value) return;
    actionLoading.value = true;
    errorMessage.value = '';
    try {
      const res = await http.post<ConfigDriftRevertResponse>(
        '/api/v1/compliance/config-drift/revert',
        {
          router_id: selectedRouterId.value,
          template_id: selectedTemplateId.value || undefined,
          enforce_safemode: true,
        },
      );
      successMessage.value = `${res.data.remediation_summary} (WORM Audit ID: ${res.data.audit_log_id})`;
      await loadTabData();
    } catch (err: unknown) {
      const e = err as { message?: string; detail?: string };
      errorMessage.value = e.detail || e.message || t('enterprise.err_revert_drift');
    } finally {
      actionLoading.value = false;
    }
  }

  // 2. Auto-Harden CIS
  async function handleAutoHarden() {
    if (!selectedRouterId.value) return;
    actionLoading.value = true;
    errorMessage.value = '';
    try {
      const res = await http.post<CisAutoHardenResponse>(
        `/api/v1/compliance/cis-audit/${selectedRouterId.value}/auto-harden`,
        {
          router_id: selectedRouterId.value,
        },
      );
      successMessage.value = t('enterprise.msg_autoharden_done', {
        score: res.data.new_security_score,
        count: res.data.applied_directives_count,
      });
      await loadTabData();
    } catch (err: unknown) {
      const e = err as { message?: string; detail?: string };
      errorMessage.value = e.detail || e.message || t('enterprise.err_autoharden');
    } finally {
      actionLoading.value = false;
    }
  }

  const applyingDirectiveCode = ref<string | null>(null);

  async function handleApplySingleDirective(directiveCode: string) {
    if (!selectedRouterId.value) return;
    applyingDirectiveCode.value = directiveCode;
    errorMessage.value = '';
    successMessage.value = '';
    try {
      const res = await http.post<CisAutoHardenResponse>(
        `/api/v1/compliance/cis-audit/${selectedRouterId.value}/auto-harden`,
        {
          router_id: selectedRouterId.value,
          directive_codes_to_apply: [directiveCode],
        },
      );
      successMessage.value = t('enterprise.msg_directive_applied', {
        code: directiveCode,
        score: res.data.new_security_score,
      });
      if (cisAudit.value && cisAudit.value.directives) {
        const d = cisAudit.value.directives.find((item) => item.code === directiveCode);
        if (d && !d.passed) {
          d.passed = true;
          d.finding = t('enterprise.msg_directive_finding_remediated');
          cisAudit.value.passed_directives = (cisAudit.value.passed_directives || 0) + 1;
          cisAudit.value.failed_directives = Math.max(
            0,
            (cisAudit.value.failed_directives || 1) - 1,
          );
          cisAudit.value.security_score = res.data.new_security_score;
        }
      }
    } catch (err: unknown) {
      const e = err as { message?: string; detail?: string };
      errorMessage.value =
        e.detail || e.message || t('enterprise.err_apply_directive', { code: directiveCode });
    } finally {
      applyingDirectiveCode.value = null;
    }
  }

  // 3. Provision SD-WAN Spoke
  async function handleProvisionSpoke() {
    if (!newSpoke.value.spoke_name) {
      errorMessage.value = t('enterprise.err_spoke_name_required');
      return;
    }
    actionLoading.value = true;
    errorMessage.value = '';
    try {
      await http.post('/api/v1/sdwan/provision-spoke', {
        hub_router_id: newSpoke.value.hub_router_id || selectedRouterId.value,
        spoke_router_id: newSpoke.value.spoke_router_id || selectedRouterId.value,
        spoke_name: newSpoke.value.spoke_name,
        routing_protocol: newSpoke.value.routing_protocol,
        multi_wan_failover_enabled: newSpoke.value.multi_wan_failover_enabled,
      });
      successMessage.value = t('enterprise.msg_spoke_provisioned', {
        name: newSpoke.value.spoke_name,
      });
      newSpoke.value.spoke_name = '';
      await loadTabData();
    } catch (err: unknown) {
      const e = err as { message?: string; detail?: string };
      errorMessage.value = e.detail || e.message || t('enterprise.err_provision_spoke');
    } finally {
      actionLoading.value = false;
    }
  }

  // Multi-WAN Failover Deploy
  async function handleDeployMultiWan() {
    if (!selectedRouterId.value) return;
    actionLoading.value = true;
    try {
      const res = await http.post<SdwanMultiWanFailoverResponse>(
        '/api/v1/sdwan/multi-wan-failover',
        {
          router_id: selectedRouterId.value,
          ...multiWanForm.value,
        },
      );
      successMessage.value = t('enterprise.msg_multiwan_deployed', {
        id: res.data.netwatch_script_id,
      });
    } catch (err: unknown) {
      const e = err as { message?: string; detail?: string };
      errorMessage.value = e.detail || e.message || t('enterprise.err_deploy_multiwan');
    } finally {
      actionLoading.value = false;
    }
  }

  // 4. Isolate Rogue DHCP Port
  async function handleIsolatePort(interfaceName: string) {
    if (!selectedRouterId.value) return;
    actionLoading.value = true;
    try {
      const res = await http.post<RogueDhcpIsolatePortResponse>(
        '/api/v1/switching/rogue-dhcp/isolate-port',
        {
          router_id: selectedRouterId.value,
          interface_name: interfaceName,
          reason: t('enterprise.rogue_dhcp_reason'),
        },
      );
      successMessage.value = t('enterprise.switching_port_isolated_msg', {
        port: res.data.interface_name,
      });
      await loadTabData();
    } catch (err: unknown) {
      const e = err as { message?: string; detail?: string };
      errorMessage.value = e.detail || e.message || t('enterprise.err_isolate_port');
    } finally {
      actionLoading.value = false;
    }
  }

  // 5. Trigger Immediate SLA Probe
  async function handleTriggerProbe() {
    if (!selectedRouterId.value) return;
    actionLoading.value = true;
    try {
      await http.post('/api/v1/sla/probes/run', {
        router_id: selectedRouterId.value,
        ...slaProbeForm.value,
      });
      successMessage.value = t('enterprise.msg_sla_probe_done');
      await loadTabData();
    } catch (err: unknown) {
      const e = err as { message?: string; detail?: string };
      errorMessage.value = e.detail || e.message || t('enterprise.err_sla_probe');
    } finally {
      actionLoading.value = false;
    }
  }

  async function handleQuickBaselineProbe() {
    if (!selectedRouterId.value) return;
    actionLoading.value = true;
    errorMessage.value = '';
    try {
      const gwTarget = slaDiscoveredTargets.value.find((t) => t.category === 'ROUTER_GATEWAY');
      const quad9Target =
        slaDiscoveredTargets.value.find((t) => t.target_host === '9.9.9.9') ||
        DEFAULT_SLA_TARGETS[0];
      const batch = gwTarget ? [gwTarget, quad9Target] : [quad9Target];
      for (const item of batch) {
        await http.post('/api/v1/sla/probes/run', {
          router_id: selectedRouterId.value,
          target_host: item.target_host,
          target_name: item.target_name,
          sla_threshold_ms: item.recommended_threshold_ms,
          count: 10,
        });
      }
      successMessage.value = t('enterprise.msg_sla_baseline_done');
      await loadTabData();
    } catch (err: unknown) {
      const e = err as { message?: string; detail?: string };
      errorMessage.value = e.detail || e.message || t('enterprise.err_sla_baseline');
    } finally {
      actionLoading.value = false;
    }
  }

  // Export SLA Report
  async function handleExportSlaReport() {
    actionLoading.value = true;
    try {
      const res = await http.get<SlaReportSummary>(
        `/api/v1/sla/reports/export?router_id=${selectedRouterId.value}`,
      );
      const report = res.data;
      slaReport.value = report;
      const dataStr =
        'data:text/json;charset=utf-8,' + encodeURIComponent(JSON.stringify(report, null, 2));
      const downloadAnchor = document.createElement('a');
      downloadAnchor.setAttribute('href', dataStr);
      downloadAnchor.setAttribute(
        'download',
        `SLA_Report_${selectedRouterId.value}_${new Date().toISOString().slice(0, 10)}.json`,
      );
      document.body.appendChild(downloadAnchor);
      downloadAnchor.click();
      downloadAnchor.remove();
      successMessage.value = t('enterprise.msg_sla_exported');
    } catch (err: unknown) {
      const e = err as { message?: string; detail?: string };
      errorMessage.value = e.detail || e.message || t('enterprise.err_sla_export');
    } finally {
      actionLoading.value = false;
    }
  }

  function getDirectiveCodeKey(code: string): string {
    return code.replace(/[^a-zA-Z0-9]/g, '_');
  }

  function getDirectiveTitle(d: { code: string; title: string }): string {
    const key = `cis_directives.${getDirectiveCodeKey(d.code)}.title`;
    return t(key, d.title);
  }

  function getDirectiveRationale(d: { code: string; rationale?: string }): string {
    if (!d.rationale) return '';
    const key = `cis_directives.${getDirectiveCodeKey(d.code)}.rationale`;
    return t(key, d.rationale);
  }

  function getDirectiveFinding(d: {
    code: string;
    finding: string;
    passed: boolean;
    enabled?: boolean;
  }): string {
    if (d.enabled === false) {
      return t(
        'cis_directives.finding_disabled_by_policy',
        d.finding ||
          'Directiva desactivada por política del operador (excluida del cálculo de puntuación).',
      );
    }
    const codeKey = getDirectiveCodeKey(d.code);
    if (d.passed) {
      return t(`cis_directives.${codeKey}.finding_passed`, d.finding);
    }
    if (d.code === 'CIS-1.1' && d.finding && d.finding.includes(':')) {
      const servicesPart = d.finding.split(':').slice(1).join(':').trim();
      const prefix = t(
        'cis_directives.CIS_1_1.finding_failed_prefix',
        'Servicios inseguros activos en el router:',
      );
      return `${prefix} ${servicesPart}`;
    }
    return t(`cis_directives.${codeKey}.finding_failed`, d.finding);
  }

  onMounted(() => {
    if (inventoryStore.routers.length === 0) {
      inventoryStore.fetchRouters();
    } else if (!selectedRouterId.value) {
      selectedRouterId.value = inventoryStore.routers[0].id;
    } else {
      loadTabData();
    }
  });
</script>

<template>
  <div
    class="enterprise-compliance-view"
    role="region"
    :aria-label="t('enterprise.title', 'Gestión de Flota & Cumplimiento Normativo')"
  >
    <!-- Header Corporativo -->
    <header class="view-header">
      <div class="header-titles">
        <h1 class="tactical-heading">
          <span class="icon" aria-hidden="true">🛡️</span>
          {{ t('enterprise.title', 'Gestión de Flota & Cumplimiento Normativo') }}
        </h1>
        <p class="tactical-subtitle">
          {{
            t(
              'enterprise.subtitle',
              'Config Drift, Auditoría CIS Hardening, SD-WAN WireGuard, Rogue DHCP, SLA & Wi-Fi',
            )
          }}
        </p>
      </div>

      <!-- Selector de Router & Safe Mode Status -->
      <div class="header-controls">
        <div
          class="safemode-badge"
          :title="
            t(
              'enterprise.safemode_title',
              'Todas las mutaciones están protegidas bajo Safe Mode de 60s',
            )
          "
        >
          <span class="indicator-dot pulse"></span>
          <span>{{ t('enterprise.safemode_notice', 'Safe Mode (60s) Activo') }}</span>
        </div>

        <div class="router-selector-box">
          <label for="compliance-router-select" class="sr-only">{{
            t('enterprise.select_router_fleet', 'Seleccionar Router de la Flota')
          }}</label>
          <select
            id="compliance-router-select"
            v-model="selectedRouterId"
            class="tactical-select"
            :aria-label="t('enterprise.select_router_fleet', 'Seleccionar router de la flota')"
          >
            <option value="" disabled>
              {{ t('enterprise.select_router_placeholder', 'Seleccione un equipo...') }}
            </option>
            <option v-for="r in routersList" :key="r.id" :value="r.id">
              {{ r.display_name }} ({{ r.ip_address }}) [{{ r.network_role }}]
            </option>
          </select>
        </div>
      </div>
    </header>

    <!-- Feedback Banners -->
    <div v-if="errorMessage" class="alert-banner alert-error" role="alert" aria-live="assertive">
      <span class="alert-icon">⚠️</span>
      <span>{{ errorMessage }}</span>
    </div>
    <div v-if="successMessage" class="alert-banner alert-success" role="status" aria-live="polite">
      <span class="alert-icon">✅</span>
      <span>{{ successMessage }}</span>
    </div>

    <!-- Barra de Pestañas Tácticas (Módulos dinámicos por Feature Flags + RBAC) -->
    <nav
      class="tactical-tabs-nav"
      role="tablist"
      :aria-label="t('enterprise.tabs_aria', 'Módulos de Cumplimiento')"
    >
      <button
        v-if="isTabAllowed('drift')"
        id="tab-btn-drift"
        type="button"
        class="tab-btn"
        :class="{ active: activeTab === 'drift' }"
        :aria-selected="activeTab === 'drift'"
        role="tab"
        aria-controls="panel-drift"
        @click="activeTab = 'drift'"
      >
        <span class="tab-icon">📑</span>
        <span>{{ t('enterprise.tab_drift', 'Config Drift & Baselines') }}</span>
      </button>

      <button
        v-if="isTabAllowed('cis')"
        id="tab-btn-cis"
        type="button"
        class="tab-btn"
        :class="{ active: activeTab === 'cis' }"
        :aria-selected="activeTab === 'cis'"
        role="tab"
        aria-controls="panel-cis"
        @click="activeTab = 'cis'"
      >
        <span class="tab-icon">🔒</span>
        <span>{{ t('enterprise.tab_cis', 'CIS Hardening') }}</span>
      </button>

      <button
        v-if="isTabAllowed('cves')"
        id="tab-btn-cves"
        type="button"
        class="tab-btn"
        :class="{ active: activeTab === 'cves' }"
        :aria-selected="activeTab === 'cves'"
        role="tab"
        aria-controls="panel-cves"
        @click="activeTab = 'cves'"
      >
        <span class="tab-icon">🛡️</span>
        <span>{{ t('enterprise.tab_cves', 'Matriz de CVEs') }}</span>
      </button>

      <button
        v-if="isTabAllowed('audit')"
        id="tab-btn-audit"
        type="button"
        class="tab-btn"
        :class="{ active: activeTab === 'audit' }"
        :aria-selected="activeTab === 'audit'"
        role="tab"
        aria-controls="panel-audit"
        @click="activeTab = 'audit'"
      >
        <span class="tab-icon">📜</span>
        <span>{{ t('enterprise.tab_audit', 'Auditoría WORM') }}</span>
      </button>

      <button
        v-if="isTabAllowed('sdwan')"
        id="tab-btn-sdwan"
        type="button"
        class="tab-btn"
        :class="{ active: activeTab === 'sdwan' }"
        :aria-selected="activeTab === 'sdwan'"
        role="tab"
        aria-controls="panel-sdwan"
        @click="activeTab = 'sdwan'"
      >
        <span class="tab-icon">🌐</span>
        <span>{{ t('enterprise.tab_sdwan', 'SD-WAN Hub & Spoke') }}</span>
      </button>

      <button
        v-if="isTabAllowed('switching')"
        id="tab-btn-switching"
        type="button"
        class="tab-btn"
        :class="{ active: activeTab === 'switching' }"
        :aria-selected="activeTab === 'switching'"
        role="tab"
        aria-controls="panel-switching"
        @click="activeTab = 'switching'"
      >
        <span class="tab-icon">⚡</span>
        <span>{{ t('enterprise.tab_switching', 'Seguridad L2 & Rogue DHCP') }}</span>
      </button>

      <button
        v-if="isTabAllowed('sla')"
        id="tab-btn-sla"
        type="button"
        class="tab-btn"
        :class="{ active: activeTab === 'sla' }"
        :aria-selected="activeTab === 'sla'"
        role="tab"
        aria-controls="panel-sla"
        @click="activeTab = 'sla'"
      >
        <span class="tab-icon">⏱️</span>
        <span>{{ t('enterprise.tab_sla', 'Telemetría de SLA') }}</span>
      </button>

      <button
        v-if="isTabAllowed('wifi')"
        id="tab-btn-wifi"
        type="button"
        class="tab-btn"
        :class="{ active: activeTab === 'wifi' }"
        :aria-selected="activeTab === 'wifi'"
        role="tab"
        aria-controls="panel-wifi"
        @click="activeTab = 'wifi'"
      >
        <span class="tab-icon">📶</span>
        <span>{{ t('enterprise.tab_wifi', 'Wi-Fi CAPsMAN') }}</span>
      </button>

      <button
        v-if="isTabAllowed('notifications')"
        id="tab-btn-notifications"
        type="button"
        class="tab-btn"
        :class="{ active: activeTab === 'notifications' }"
        :aria-selected="activeTab === 'notifications'"
        role="tab"
        aria-controls="panel-notifications"
        @click="activeTab = 'notifications'"
      >
        <span class="tab-icon">🔔</span>
        <span>{{ t('enterprise.tab_notifications', 'Canales de Alerta & Notificación') }}</span>
      </button>

      <button
        v-if="isTabAllowed('diagnostics')"
        id="tab-btn-diagnostics"
        type="button"
        class="tab-btn"
        :class="{ active: activeTab === 'diagnostics' }"
        :aria-selected="activeTab === 'diagnostics'"
        role="tab"
        aria-controls="panel-diagnostics"
        @click="activeTab = 'diagnostics'"
      >
        <span class="tab-icon">🩺</span>
        <span>{{ t('enterprise.tab_diagnostics', 'Diagnóstico & SIEM') }}</span>
      </button>
    </nav>

    <!-- Contenedor Principal de Pestañas -->
    <div class="tab-content-container">
      <div v-if="isLoading" class="loading-state" aria-busy="true">
        <div class="tactical-spinner"></div>
        <p>
          {{ t('enterprise.syncing_state', 'Sincronizando estado técnico con RouterOS v7...') }}
        </p>
      </div>

      <!-- ================================================================= -->
      <!-- TAB 1: Config Drift & Baselines (Sub-tarea 20.1)                  -->
      <!-- ================================================================= -->
      <section
        v-else-if="activeTab === 'drift'"
        id="panel-drift"
        role="tabpanel"
        aria-labelledby="tab-btn-drift"
        class="tab-panel"
      >
        <div class="panel-action-bar">
          <div class="drift-summary-meta">
            <span class="meta-item">
              <strong>{{ t('enterprise.drift_master_template', 'Plantilla Maestra:') }}</strong>
              {{
                driftResult?.baseline_template_name ||
                t('enterprise.drift_default', 'Predeterminada')
              }}
            </span>
            <span class="meta-item">
              <strong>{{ t('enterprise.drift_status', 'Estado:') }}</strong>
              <span
                class="badge"
                :class="driftResult?.drift_detected ? 'badge-danger' : 'badge-success'"
              >
                {{
                  driftResult?.drift_detected
                    ? t('enterprise.drift_detected', 'DESVIACIÓN DETECTADA')
                    : t('enterprise.drift_clean', 'CONFIGURACIÓN HOMOLOGADA')
                }}
              </span>
            </span>
            <span class="meta-item">
              <strong>{{ t('enterprise.drift_unauth_lines', 'Líneas no autorizadas:') }}</strong>
              {{ driftResult?.total_drift_lines || 0 }}
            </span>
          </div>

          <button
            v-if="canWriteCompliance"
            id="btn-revert-drift"
            type="button"
            class="tactical-btn btn-danger"
            :disabled="actionLoading || !driftResult?.drift_detected"
            @click="handleRevertDrift"
          >
            <span>🔄</span>
            {{ t('enterprise.revert_drift', 'Revertir a Plantilla Homologada') }}
          </button>
        </div>

        <!-- Visor de Git Diff Unificado -->
        <div
          class="git-diff-viewer"
          :aria-label="t('enterprise.drift_diff_title', 'Diferencias de configuración')"
        >
          <div class="diff-header">
            <span>{{
              t('enterprise.drift_diff_title', 'Diferencias contra Línea Base Golden Template')
            }}</span>
            <span class="diff-sub">{{
              t(
                'enterprise.drift_diff_legend',
                'Verde: Añadido en router | Rojo: Faltante según estándar',
              )
            }}</span>
          </div>
          <pre class="diff-pre"><code><span
            v-for="(line, lineIdx) in (driftResult?.diff_unified || '').split('\n')"
            :key="lineIdx"
            :class="line.startsWith('+') ? 'diff-line-add' : line.startsWith('-') ? 'diff-line-del' : 'diff-line-ctx'"
          >{{ line }}
</span></code></pre>
        </div>
      </section>

      <!-- ================================================================= -->
      <!-- TAB 2: CIS Hardening (Sub-tarea 20.3)                              -->
      <!-- ================================================================= -->
      <section
        v-else-if="activeTab === 'cis'"
        id="panel-cis"
        role="tabpanel"
        aria-labelledby="tab-btn-cis"
        class="tab-panel"
      >
        <!-- Banner de Perfil y Configuración de Políticas -->
        <div class="cis-policy-banner">
          <div class="policy-info">
            <span class="badge badge-info">
              {{ t('enterprise.active_profile', 'Perfil Activo:') }}
              {{ cisPoliciesConfig?.profile || 'CORPORATE' }}
            </span>
            <span class="policy-details text-subtle text-xs">
              {{ cisPoliciesConfig?.rules?.filter((r) => r.enabled).length ?? 10 }}
              {{
                t(
                  'enterprise.directives_enabled_policy',
                  'directivas habilitadas en la política de esta organización',
                )
              }}
            </span>
          </div>
          <button
            id="btn-open-cis-policies"
            type="button"
            class="tactical-btn btn-secondary"
            @click="openCisPolicyModal"
          >
            <span>⚙️</span>
            {{ t('enterprise.customize_policies', 'Personalizar Políticas de Empresa') }}
          </button>
        </div>

        <div class="cis-score-dashboard">
          <div class="score-card">
            <div class="score-number">{{ cisAudit?.security_score ?? '--' }}/100</div>
            <div class="score-grade" :class="'grade-' + (cisAudit?.compliance_grade || 'C')">
              {{ t('enterprise.grade', 'Grado') }} {{ cisAudit?.compliance_grade || 'C' }}
            </div>
            <p class="score-desc">
              {{ t('enterprise.cis_score_desc', 'Puntaje Global de Cumplimiento Normativo CIS') }}
            </p>
          </div>

          <div class="score-meta-card">
            <div class="metric-row">
              <span>{{ t('enterprise.cis_directives_eval', 'Directivas Evaluadas:') }}</span>
              <strong>{{ cisAudit?.total_directives || 10 }}</strong>
            </div>
            <div class="metric-row">
              <span>{{ t('enterprise.cis_directives_passed', 'Directivas Aprobadas:') }}</span>
              <strong class="text-success">{{ cisAudit?.passed_directives || 0 }}</strong>
            </div>
            <div class="metric-row">
              <span>{{
                t('enterprise.cis_directives_failed', 'Directivas Fallidas / Riesgo:')
              }}</span>
              <strong class="text-danger">{{ cisAudit?.failed_directives || 0 }}</strong>
            </div>
            <button
              id="btn-auto-harden"
              type="button"
              class="tactical-btn btn-primary"
              :disabled="actionLoading"
              @click="handleAutoHarden"
            >
              <span>🚀</span>
              {{ t('enterprise.auto_harden', 'Endurecer Router (Auto-Hardening)') }}
            </button>
          </div>
        </div>

        <!-- Barra de Filtros Tácticos por Perfil / Estado -->
        <div
          class="cis-filters-toolbar mb-3"
          role="group"
          :aria-label="t('enterprise.filter_cis_aria', 'Filtros de directivas CIS')"
        >
          <button
            id="filter-cis-all"
            type="button"
            class="filter-pill"
            :class="{ active: cisFilterProfile === 'ALL' }"
            @click="cisFilterProfile = 'ALL'"
          >
            📋 {{ t('enterprise.filter_all', 'Todos') }} ({{ cisAudit?.directives?.length || 36 }})
          </button>
          <button
            id="filter-cis-isp"
            type="button"
            class="filter-pill"
            :class="{ active: cisFilterProfile === 'ISP' }"
            @click="cisFilterProfile = 'ISP'"
          >
            🌐 {{ t('enterprise.filter_isp', 'Recomendados ISP') }} ({{
              (cisAudit?.directives || []).filter(
                (d) => d.profile_target === 'ALL' || d.profile_target === 'ISP',
              ).length
            }})
          </button>
          <button
            id="filter-cis-corporate"
            type="button"
            class="filter-pill"
            :class="{ active: cisFilterProfile === 'CORPORATE' }"
            @click="cisFilterProfile = 'CORPORATE'"
          >
            🏢 {{ t('enterprise.filter_corporate', 'Recomendados Empresa') }} ({{
              (cisAudit?.directives || []).filter(
                (d) => d.profile_target === 'ALL' || d.profile_target === 'CORPORATE',
              ).length
            }})
          </button>
          <button
            id="filter-cis-enabled"
            type="button"
            class="filter-pill"
            :class="{ active: cisFilterProfile === 'ENABLED' }"
            @click="cisFilterProfile = 'ENABLED'"
          >
            ✅ {{ t('enterprise.filter_enabled', 'Activas') }} ({{
              (cisAudit?.directives || []).filter((d) => d.enabled !== false).length
            }})
          </button>
          <button
            id="filter-cis-disabled"
            type="button"
            class="filter-pill"
            :class="{ active: cisFilterProfile === 'DISABLED' }"
            @click="cisFilterProfile = 'DISABLED'"
          >
            ⏸️ {{ t('enterprise.filter_disabled', 'Desactivadas') }} ({{
              (cisAudit?.directives || []).filter((d) => d.enabled === false).length
            }})
          </button>
        </div>

        <!-- Tabla de Directivas CIS Hardening -->
        <div class="tactical-table-wrapper">
          <table
            id="cis-directives-table"
            class="tactical-table cis-table"
            :aria-label="t('enterprise.tab_cis', 'Directivas CIS Hardening')"
          >
            <thead>
              <tr>
                <th scope="col" style="width: 70px">
                  {{ t('enterprise.cis_th_active', 'Activa') }}
                </th>
                <th scope="col" style="width: 110px">
                  {{ t('enterprise.cis_th_code', 'Código') }}
                </th>
                <th scope="col">{{ t('enterprise.cis_th_title', 'Directiva Técnica') }}</th>
                <th scope="col" style="min-width: 220px">
                  {{ t('enterprise.cis_th_standards', 'Referencias Normativas') }}
                </th>
                <th scope="col" style="width: 80px">{{ t('enterprise.cis_th_weight', 'Peso') }}</th>
                <th scope="col" style="width: 120px">
                  {{ t('enterprise.cis_th_status', 'Estado') }}
                </th>
                <th scope="col">{{ t('enterprise.cis_th_finding', 'Hallazgo Técnico') }}</th>
                <th scope="col">
                  {{ t('enterprise.cis_th_remediation', 'Remediación RouterOS v7') }}
                </th>
                <th scope="col" style="width: 130px">
                  {{ t('enterprise.cis_th_action', 'Acción') }}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="d in filteredDirectives"
                :key="d.code"
                :class="{ 'row-disabled': d.enabled === false }"
              >
                <!-- Switch de Activación Individual -->
                <td>
                  <input
                    type="checkbox"
                    class="tactical-checkbox cis-directive-toggle"
                    :checked="d.enabled !== false"
                    :aria-label="t('enterprise.aria_toggle_directive', { code: d.code })"
                    @change="toggleDirectiveEnabled(d)"
                  />
                </td>
                <td>
                  <div class="font-mono text-cyan font-bold">{{ d.code }}</div>
                  <span
                    class="badge badge-xs mt-1"
                    :class="
                      'badge-' +
                      (d.severity === 'CRITICAL'
                        ? 'danger'
                        : d.severity === 'HIGH'
                          ? 'warning'
                          : 'info')
                    "
                  >
                    {{ d.severity || 'HIGH' }}
                  </span>
                </td>
                <td>
                  <strong>{{ getDirectiveTitle(d) }}</strong>
                  <div class="text-subtle text-xs font-mono mt-0.5">{{ d.category }}</div>
                </td>
                <td>
                  <div v-if="d.standard_ref" class="text-xs text-subtle font-mono mb-1">
                    {{ d.standard_ref }}
                  </div>
                  <div class="links-row">
                    <a
                      v-if="d.standard_url"
                      :href="d.standard_url"
                      target="_blank"
                      rel="noopener noreferrer"
                      class="link-ref cis-standard-link"
                      :aria-label="t('enterprise.aria_open_standard', { code: d.code })"
                    >
                      <span>🔗</span> {{ t('enterprise.link_standard', 'Estándar') }}
                    </a>
                    <a
                      v-if="d.reference_url"
                      :href="d.reference_url"
                      target="_blank"
                      rel="noopener noreferrer"
                      class="link-ref link-mikrotik cis-reference-link"
                      :aria-label="t('enterprise.aria_open_mikrotik_docs', { code: d.code })"
                    >
                      <span>📖</span> {{ t('enterprise.link_mikrotik', 'MikroTik v7') }}
                    </a>
                  </div>
                </td>
                <td>{{ d.weight }} pts</td>
                <td>
                  <span v-if="d.enabled === false" class="badge badge-secondary">
                    {{ t('enterprise.status_disabled', 'DESACTIVADA') }}
                  </span>
                  <span v-else class="badge" :class="d.passed ? 'badge-success' : 'badge-danger'">
                    {{
                      d.passed
                        ? t('enterprise.cis_passed', 'APROBADO')
                        : t('enterprise.cis_failed', 'FALLIDO')
                    }}
                  </span>
                </td>
                <td class="text-subtle text-xs">
                  <div>{{ getDirectiveFinding(d) }}</div>
                  <ul
                    v-if="d.enabled !== false && !d.passed && d.evidence && d.evidence.length > 0"
                    class="cis-evidence-list"
                    :aria-label="
                      t('enterprise.cis_evidence_aria', 'Evidencia técnica del hallazgo')
                    "
                    data-testid="cis-evidence-list"
                  >
                    <li
                      v-for="(evItem, evIdx) in d.evidence"
                      :key="evIdx"
                      class="cis-evidence-chip font-mono"
                    >
                      {{ evItem }}
                    </li>
                  </ul>
                </td>
                <td>
                  <code class="remediation-snippet">{{ d.remediation_cmd }}</code>
                </td>
                <td class="action-cell">
                  <button
                    v-if="d.enabled !== false && !d.passed"
                    type="button"
                    class="btn-apply-remediation"
                    :disabled="actionLoading || applyingDirectiveCode === d.code"
                    :aria-label="t('enterprise.aria_remediate_directive', { code: d.code })"
                    @click="openRemediationModal(d)"
                  >
                    <span v-if="applyingDirectiveCode === d.code">{{
                      t('enterprise.applying', '⏳ Aplicando...')
                    }}</span>
                    <span v-else>{{ t('enterprise.btn_apply', '⚡ Auto-Remediar') }}</span>
                  </button>
                  <span
                    v-else-if="d.enabled !== false && d.passed"
                    class="text-success text-xs font-mono font-bold"
                  >
                    {{ t('enterprise.compliant', '✓ Cumplido') }}
                  </span>
                  <span v-else class="text-subtle text-xs font-mono">
                    {{ t('enterprise.status_inactive', '(Inactiva)') }}
                  </span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- Modal: Confirmación Asistida de Remediación con Safe Mode (60s) -->
        <div
          v-if="remediationTargetDirective"
          id="modal-remediate-directive"
          class="modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="modal-remediation-title"
        >
          <div class="modal-card remediation-modal">
            <header class="modal-header">
              <h3 id="modal-remediation-title">
                {{
                  t(
                    'enterprise.modal_remediate_title',
                    '⚡ Auto-Remediación Asistida — Safe Mode (60s)',
                  )
                }}
              </h3>
              <button
                type="button"
                class="btn-close"
                :aria-label="t('enterprise.modal_close', 'Cerrar modal de remediación')"
                @click="remediationTargetDirective = null"
              >
                ✕
              </button>
            </header>
            <div class="modal-body">
              <div class="remediation-directive-info mb-3">
                <span class="font-mono text-cyan font-bold">{{
                  remediationTargetDirective.code
                }}</span>
                <strong> — {{ getDirectiveTitle(remediationTargetDirective) }}</strong>
                <p v-if="remediationTargetDirective.rationale" class="text-subtle text-xs mt-1">
                  {{ getDirectiveRationale(remediationTargetDirective) }}
                </p>
              </div>

              <div class="safemode-shield-alert mb-3">
                <span class="shield-icon">🛡️</span>
                <div class="shield-text">
                  <strong>{{
                    t('enterprise.safemode_shield_title', 'Protección Safe Mode (60 segundos):')
                  }}</strong>
                  <p class="text-xs text-subtle mb-0">
                    {{
                      t(
                        'enterprise.safemode_shield_desc',
                        'La configuración se aplicará en una sesión transaccional temporal de RouterOS v7. Si la conectividad hacia RoSGrid se interrumpe durante 60 segundos, el router revertirá automáticamente todos los cambios para prevenir bloqueos de gestión.',
                      )
                    }}
                  </p>
                </div>
              </div>

              <div class="command-preview-card mb-3">
                <span class="label text-xs text-subtle font-mono">{{
                  t('enterprise.command_preview_label', 'COMANDO ROUTEROS V7 QUE SE EJECUTARÁ:')
                }}</span>
                <pre
                  class="command-code"
                ><code>{{ remediationTargetDirective.remediation_cmd }}</code></pre>
              </div>

              <div class="modal-actions-row">
                <button
                  type="button"
                  class="tactical-btn btn-secondary"
                  @click="remediationTargetDirective = null"
                >
                  {{ t('common.cancel', 'Cancelar') }}
                </button>
                <button
                  id="btn-confirm-safe-remediate"
                  type="button"
                  class="tactical-btn btn-primary"
                  :disabled="actionLoading"
                  @click="confirmApplyDirective"
                >
                  <span v-if="actionLoading">{{
                    t('enterprise.applying_safemode', '⏳ Aplicando bajo Safe Mode...')
                  }}</span>
                  <span v-else>{{
                    t('enterprise.btn_confirm_safe_remediate', '⚡ Confirmar y Aplicar (Safe Mode)')
                  }}</span>
                </button>
              </div>
            </div>
          </div>
        </div>

        <!-- Modal: Personalización de Políticas CIS de la Empresa -->
        <div
          v-if="showCisPolicyModal"
          class="modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="modal-cis-policies-title"
        >
          <div class="modal-card cis-policies-modal">
            <header class="modal-header">
              <h3 id="modal-cis-policies-title">
                {{
                  t(
                    'enterprise.modal_policies_title',
                    '⚙️ Políticas de Seguridad CIS Hardening — Personalización de Empresa',
                  )
                }}
              </h3>
              <button
                type="button"
                class="btn-close"
                :aria-label="t('enterprise.modal_close', 'Cerrar modal')"
                @click="showCisPolicyModal = false"
              >
                ✕
              </button>
            </header>

            <div class="modal-body">
              <p class="modal-intro text-subtle text-xs mb-3">
                {{
                  t(
                    'enterprise.modal_policies_intro',
                    'Selecciona una plantilla base según el tipo de infraestructura (ISP vs Corporativo) o ajusta individualmente las directivas, severidades y pesos ponderados de auditoría.',
                  )
                }}
              </p>

              <!-- Selector de Presets de Empresa -->
              <div
                class="profile-presets-row"
                role="group"
                :aria-label="t('enterprise.presets_aria', 'Perfiles predefinidos de empresa')"
              >
                <button
                  type="button"
                  class="preset-btn"
                  :class="{ active: selectedCisProfile === 'CORPORATE' }"
                  @click="applyProfilePreset('CORPORATE')"
                >
                  <span class="preset-icon">🏢</span>
                  <div class="preset-text">
                    <strong>{{
                      t('enterprise.preset_corp_title', 'Corporativo / Empresa')
                    }}</strong>
                    <small>{{
                      t(
                        'enterprise.preset_corp_desc',
                        'VLAN de gestión, puertos de acceso, servicios confinados',
                      )
                    }}</small>
                  </div>
                </button>
                <button
                  type="button"
                  class="preset-btn"
                  :class="{ active: selectedCisProfile === 'ISP' }"
                  @click="applyProfilePreset('ISP')"
                >
                  <span class="preset-icon">🌐</span>
                  <div class="preset-text">
                    <strong>{{ t('enterprise.preset_isp_title', 'Proveedor ISP / WISP') }}</strong>
                    <small>{{
                      t(
                        'enterprise.preset_isp_desc',
                        'BGP Prefix Limit, MD5, FastTrack selectivo QoS, Bogons',
                      )
                    }}</small>
                  </div>
                </button>
                <button
                  type="button"
                  class="preset-btn"
                  :class="{ active: selectedCisProfile === 'DATACENTER' }"
                  @click="applyProfilePreset('DATACENTER')"
                >
                  <span class="preset-icon">🖥️</span>
                  <div class="preset-text">
                    <strong>{{ t('enterprise.preset_dc_title', 'Data Center / Tránsito') }}</strong>
                    <small>{{
                      t(
                        'enterprise.preset_dc_desc',
                        'Seguridad estricta en todas las directivas (Máxima exigencia)',
                      )
                    }}</small>
                  </div>
                </button>
              </div>

              <!-- Tabla de directivas configurables -->
              <div class="directives-config-table-wrapper">
                <table
                  class="tactical-table policies-table"
                  :aria-label="
                    t('enterprise.modal_policies_title', 'Configuración de Directivas CIS')
                  "
                >
                  <thead>
                    <tr>
                      <th scope="col" style="width: 70px">
                        {{ t('enterprise.policies_th_active', 'Activa') }}
                      </th>
                      <th scope="col" style="width: 100px">
                        {{ t('enterprise.policies_th_code', 'Código') }}
                      </th>
                      <th scope="col">
                        {{ t('enterprise.policies_th_title', 'Directiva Técnica') }}
                      </th>
                      <th scope="col" style="width: 110px">
                        {{ t('enterprise.policies_th_severity', 'Severidad') }}
                      </th>
                      <th scope="col" style="width: 90px">
                        {{ t('enterprise.policies_th_weight', 'Peso') }}
                      </th>
                      <th scope="col">
                        {{
                          t('enterprise.policies_th_remediation', 'Comando RouterOS Remediación')
                        }}
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr
                      v-for="rule in editingPolicies"
                      :key="rule.code"
                      :class="{ 'row-disabled': !rule.enabled }"
                    >
                      <td>
                        <input
                          v-model="rule.enabled"
                          type="checkbox"
                          class="tactical-checkbox"
                          :aria-label="t('enterprise.aria_enable_directive', { code: rule.code })"
                        />
                      </td>
                      <td class="font-mono text-cyan font-bold">{{ rule.code }}</td>
                      <td>
                        <strong>{{ getDirectiveTitle(rule) }}</strong>
                        <div class="text-subtle text-xs font-mono">{{ rule.category }}</div>
                      </td>
                      <td>
                        <span
                          class="badge"
                          :class="
                            'badge-' +
                            (rule.severity === 'CRITICAL'
                              ? 'danger'
                              : rule.severity === 'HIGH'
                                ? 'warning'
                                : 'info')
                          "
                        >
                          {{ rule.severity }}
                        </span>
                      </td>
                      <td>
                        <input
                          v-model.number="rule.weight"
                          type="number"
                          min="1"
                          max="50"
                          class="tactical-input weight-input"
                          :disabled="!rule.enabled"
                          :aria-label="t('enterprise.aria_weight_directive', { code: rule.code })"
                        />
                      </td>
                      <td>
                        <input
                          v-model="rule.remediation_cmd"
                          type="text"
                          class="tactical-input font-mono text-xs"
                          :disabled="!rule.enabled"
                          :aria-label="t('enterprise.aria_remediation_cmd', { code: rule.code })"
                        />
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>

            <footer class="modal-footer">
              <div class="footer-summary">
                <span
                  >{{ t('enterprise.policies_enabled_count', 'Habilitadas:') }}
                  <strong
                    >{{ editingPolicies.filter((r) => r.enabled).length }}/{{
                      editingPolicies.length
                    }}</strong
                  ></span
                >
                <span class="ml-4"
                  >{{ t('enterprise.policies_total_weight', 'Peso Total:') }}
                  <strong
                    >{{
                      editingPolicies
                        .filter((r) => r.enabled)
                        .reduce((acc, r) => acc + (r.weight || 0), 0)
                    }}
                    pts</strong
                  ></span
                >
              </div>
              <div class="footer-actions">
                <button
                  type="button"
                  class="tactical-btn btn-secondary"
                  @click="showCisPolicyModal = false"
                >
                  {{ t('common.cancel', 'Cancelar') }}
                </button>
                <button
                  id="btn-save-cis-policies"
                  type="button"
                  class="tactical-btn btn-primary"
                  :disabled="savingPolicies"
                  @click="saveCisPolicies"
                >
                  <span v-if="savingPolicies">{{
                    t('enterprise.policies_saving', '💾 Guardando...')
                  }}</span>
                  <span v-else>{{
                    t('enterprise.policies_save_btn', '💾 Guardar Políticas del Tenant')
                  }}</span>
                </button>
              </div>
            </footer>
          </div>
        </div>
      </section>

      <!-- ================================================================= -->
      <!-- TAB: Matriz de CVEs & Vulnerabilidades de Flota                    -->
      <!-- ================================================================= -->
      <section
        v-else-if="activeTab === 'cves'"
        id="panel-cves"
        role="tabpanel"
        aria-labelledby="tab-btn-cves"
        class="tab-panel"
      >
        <FleetCveMatrix />
      </section>

      <!-- ================================================================= -->
      <!-- TAB: Auditoría Inmutable WORM & Registros de Seguridad             -->
      <!-- ================================================================= -->
      <section
        v-else-if="activeTab === 'audit'"
        id="panel-audit"
        role="tabpanel"
        aria-labelledby="tab-btn-audit"
        class="tab-panel"
      >
        <ImmutableAuditLogsView />
      </section>

      <!-- ================================================================= -->
      <!-- TAB 3: SD-WAN WireGuard Hub & Spoke (Sub-tarea 20.2)              -->
      <!-- ================================================================= -->
      <section
        v-else-if="activeTab === 'sdwan'"
        id="panel-sdwan"
        role="tabpanel"
        aria-labelledby="tab-btn-sdwan"
        class="tab-panel"
      >
        <div v-if="canWriteSdwanSlaSwitching" class="sdwan-grid">
          <!-- Formulario de Aprovisionamiento Spoke -->
          <div class="sdwan-card">
            <h2 class="card-title">
              {{ t('enterprise.spoke_provision_title', 'Aprovisionar Sucursal Spoke') }}
            </h2>
            <form class="tactical-form" @submit.prevent="handleProvisionSpoke">
              <div class="form-group">
                <label for="spoke-name-input">{{
                  t('enterprise.spoke_branch_name', 'Nombre de la Sucursal')
                }}</label>
                <input
                  id="spoke-name-input"
                  v-model="newSpoke.spoke_name"
                  type="text"
                  class="tactical-input"
                  :placeholder="
                    t('enterprise.sdwan_branch_placeholder', 'Ej: Sucursal-Valencia-Norte')
                  "
                  required
                />
              </div>

              <div class="form-group">
                <label for="spoke-proto-select">{{
                  t('enterprise.spoke_routing_proto', 'Protocolo de Enrutamiento')
                }}</label>
                <select
                  id="spoke-proto-select"
                  v-model="newSpoke.routing_protocol"
                  class="tactical-select"
                >
                  <option value="BGP">BGP (Border Gateway Protocol v7)</option>
                  <option value="OSPF">OSPFv3</option>
                  <option value="STATIC">
                    {{ t('enterprise.sdwan_static_routes', 'Rutas Estáticas / PBR') }}
                  </option>
                </select>
              </div>

              <button type="submit" class="tactical-btn btn-primary" :disabled="actionLoading">
                <span>➕</span>
                {{ t('enterprise.provision_spoke', 'Aprovisionar Spoke WireGuard') }}
              </button>
            </form>
          </div>

          <!-- Failover Multi-WAN PBR -->
          <div class="sdwan-card">
            <h2 class="card-title">
              {{
                t('enterprise.multiwan_policies_title', 'Políticas Multi-WAN & Netwatch Failover')
              }}
            </h2>
            <form class="tactical-form" @submit.prevent="handleDeployMultiWan">
              <div class="form-row">
                <div class="form-group">
                  <label for="wan-primary-input">{{
                    t('enterprise.wan_primary', 'WAN Primaria')
                  }}</label>
                  <input
                    id="wan-primary-input"
                    v-model="multiWanForm.primary_wan_interface"
                    type="text"
                    class="tactical-input"
                    required
                  />
                </div>
                <div class="form-group">
                  <label for="wan-backup-input">{{
                    t('enterprise.wan_backup', 'WAN Respaldo (LTE/Radio)')
                  }}</label>
                  <input
                    id="wan-backup-input"
                    v-model="multiWanForm.backup_wan_interface"
                    type="text"
                    class="tactical-input"
                    required
                  />
                </div>
              </div>

              <div class="form-row">
                <div class="form-group">
                  <label for="wan-check-host">{{
                    t('enterprise.wan_check_host', 'Host Sondeo (Netwatch)')
                  }}</label>
                  <input
                    id="wan-check-host"
                    v-model="multiWanForm.check_host"
                    type="text"
                    class="tactical-input"
                    required
                  />
                </div>
                <div class="form-group">
                  <label for="wan-threshold-ms">{{
                    t('enterprise.wan_threshold', 'Umbral Conmutación (ms)')
                  }}</label>
                  <input
                    id="wan-threshold-ms"
                    v-model="multiWanForm.failover_threshold_ms"
                    type="number"
                    class="tactical-input"
                    required
                  />
                </div>
              </div>

              <button type="submit" class="tactical-btn btn-secondary" :disabled="actionLoading">
                <span>⚡</span>
                {{ t('enterprise.deploy_failover', 'Desplegar Failover Multi-WAN') }}
              </button>
            </form>
          </div>
        </div>

        <!-- Lista de Túneles Spoke Activos -->
        <div class="tactical-table-wrapper" style="margin-top: 1.5rem">
          <table
            class="tactical-table"
            :aria-label="t('enterprise.sdwan_table_aria', 'Túneles SD-WAN Spoke')"
          >
            <thead>
              <tr>
                <th scope="col">{{ t('enterprise.sdwan_th_spoke', 'Sucursal Spoke') }}</th>
                <th scope="col">{{ t('enterprise.sdwan_th_interface', 'Interfaz') }}</th>
                <th scope="col">{{ t('enterprise.sdwan_th_subnet', 'Subred Punto a Punto') }}</th>
                <th scope="col">{{ t('enterprise.sdwan_th_hub', 'Endpoint Hub') }}</th>
                <th scope="col">{{ t('enterprise.sdwan_th_proto', 'Protocolo') }}</th>
                <th scope="col">{{ t('enterprise.sdwan_th_failover', 'Failover Multi-WAN') }}</th>
                <th scope="col">{{ t('enterprise.sdwan_th_status', 'Estado') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="s in sdwanSpokes" :key="s.id">
                <td class="font-bold text-cyan">{{ s.spoke_name }}</td>
                <td class="font-mono">{{ s.interface_name }}</td>
                <td class="font-mono">{{ s.allocated_subnet }}</td>
                <td class="font-mono text-subtle">{{ s.hub_endpoint }}</td>
                <td>
                  <span class="badge badge-info">{{ s.routing_protocol }}</span>
                </td>
                <td>
                  {{
                    s.multi_wan_failover_enabled
                      ? t('common.enabled', 'Habilitado')
                      : t('common.disabled', 'Deshabilitado')
                  }}
                </td>
                <td>
                  <span
                    class="badge"
                    :class="s.status === 'ACTIVE' ? 'badge-success' : 'badge-warning'"
                  >
                    {{ s.status }}
                  </span>
                </td>
              </tr>
              <tr v-if="sdwanSpokes.length === 0">
                <td colspan="7" class="text-center text-subtle">
                  {{
                    t(
                      'enterprise.sdwan_no_spokes',
                      'No hay túneles Spoke aprovisionados en el tenant actual.',
                    )
                  }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <!-- ================================================================= -->
      <!-- TAB 4: Seguridad L2 & Rogue DHCP (Sub-tarea 20.4 / Hito 28.4)     -->
      <!-- ================================================================= -->
      <section
        v-else-if="activeTab === 'switching'"
        id="panel-switching"
        role="tabpanel"
        aria-labelledby="tab-btn-switching"
        class="tab-panel"
      >
        <div
          class="panel-action-bar"
          style="
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 1rem;
            flex-wrap: wrap;
            gap: 0.75rem;
          "
        >
          <div>
            <span class="text-subtle text-xs">
              {{
                t(
                  'enterprise.switching_intro_desc',
                  'Configure DHCP Snooping individualmente por Bridge bajo Safe Mode (60s) o despliegue la política en toda la flota.',
                )
              }}
            </span>
          </div>
          <button
            id="btn-bulk-dhcp-snooping"
            type="button"
            class="tactical-btn btn-secondary"
            @click="navigateToBulkDhcpSnooping()"
          >
            <span>🚀</span>
            <span>{{
              t('enterprise.btn_bulk_dhcp_snooping', 'Desplegar en Flota (Acciones Masivas)')
            }}</span>
          </button>
        </div>

        <div class="snooping-cards-grid">
          <div v-for="b in snoopingBridges" :key="b.bridge_name" class="bridge-card">
            <div
              class="bridge-header"
              style="
                display: flex;
                justify-content: space-between;
                align-items: center;
                gap: 0.5rem;
                flex-wrap: wrap;
              "
            >
              <h2 class="bridge-name">Bridge: {{ b.bridge_name }}</h2>
              <div style="display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap">
                <span
                  class="badge"
                  :class="b.dhcp_snooping_enabled ? 'badge-success' : 'badge-danger'"
                >
                  DHCP Snooping:
                  {{
                    b.dhcp_snooping_enabled
                      ? t('common.status_active', 'ACTIVO')
                      : t('common.status_inactive', 'INACTIVO')
                  }}
                </span>
                <span v-if="b.add_dhcp_option82" class="badge badge-info">Option 82</span>
                <button
                  :id="`btn-toggle-snooping-${b.bridge_name}`"
                  type="button"
                  class="tactical-btn"
                  :class="b.dhcp_snooping_enabled ? 'btn-secondary' : 'btn-primary'"
                  style="padding: 0.25rem 0.65rem; font-size: 0.75rem"
                  @click="openSnoopingConfigModal(b)"
                >
                  <span v-if="b.dhcp_snooping_enabled">{{
                    t('enterprise.switching_btn_configure_disable', '⚙️ Configurar / Desactivar')
                  }}</span>
                  <span v-else>{{
                    t('enterprise.switching_btn_enable_snooping', '⚡ Activar DHCP Snooping')
                  }}</span>
                </button>
              </div>
            </div>

            <div class="ports-classification">
              <div>
                <span class="ports-title text-success">{{
                  t('enterprise.switching_trusted', 'Puertos Confiables (Trusted / Uplink):')
                }}</span>
                <div class="tags-group">
                  <span v-for="p in b.trusted_ports" :key="p" class="port-tag tag-trusted">
                    {{ p }}
                  </span>
                  <span v-if="b.trusted_ports.length === 0" class="text-subtle text-xs">{{
                    t('enterprise.switching_no_trusted_ports', 'Ningún puerto marcado como Trusted')
                  }}</span>
                </div>
              </div>

              <div>
                <span class="ports-title text-warning">{{
                  t('enterprise.switching_untrusted', 'Puertos de Acceso (Untrusted / Confinados):')
                }}</span>
                <div class="tags-group">
                  <span v-for="p in b.untrusted_ports" :key="p" class="port-tag tag-untrusted">
                    {{ p }}
                  </span>
                  <span v-if="b.untrusted_ports.length === 0" class="text-subtle text-xs">{{
                    t(
                      'enterprise.switching_no_untrusted_ports',
                      'Sin puertos Untrusted en este bridge',
                    )
                  }}</span>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- Modal Táctico de Activación / Configuración de DHCP Snooping por Bridge -->
        <div
          v-if="selectedBridgeForSnooping"
          id="modal-dhcp-snooping-config"
          class="modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="modal-snooping-title"
        >
          <div class="modal-card remediation-modal">
            <header class="modal-header">
              <h3 id="modal-snooping-title">
                🛡️ {{ t('enterprise.modal_snooping_title', 'Configurar DHCP Snooping — Bridge:') }}
                {{ snoopingForm.bridge_name }}
              </h3>
              <button
                type="button"
                class="btn-close"
                :aria-label="t('enterprise.modal_close', 'Cerrar modal de DHCP Snooping')"
                @click="selectedBridgeForSnooping = null"
              >
                ✕
              </button>
            </header>
            <div class="modal-body">
              <div class="safemode-shield-alert mb-3">
                <span class="shield-icon">⚠️</span>
                <div class="shield-text">
                  <strong>{{
                    t(
                      'enterprise.modal_snooping_golden_title',
                      'Regla de Oro en RouterOS v7 (Puertos Trusted):',
                    )
                  }}</strong>
                  <p class="text-xs text-subtle mb-0">
                    {{
                      t(
                        'enterprise.modal_snooping_golden_desc',
                        'Al activar dhcp-snooping=yes, el bridge descartará todos los mensajes DHCP Server (DHCPOFFER / DHCPACK) recibidos por puertos no confiables. Debe marcar como Trusted el puerto uplink o troncal donde reside su servidor DHCP legítimo.',
                      )
                    }}
                  </p>
                </div>
              </div>

              <div class="form-group mb-3">
                <label style="display: flex; align-items: center; gap: 0.5rem; cursor: pointer">
                  <input id="chk-snooping-enabled" v-model="snoopingForm.enabled" type="checkbox" />
                  <strong
                    >{{ t('enterprise.modal_snooping_enable_label', 'Habilitar DHCP Snooping en') }}
                    <code>{{ snoopingForm.bridge_name }}</code></strong
                  >
                  <span class="text-subtle text-xs">{{
                    t(
                      'enterprise.modal_snooping_enable_hint',
                      '(Filtra respuestas DHCP no autorizadas en Capa 2)',
                    )
                  }}</span>
                </label>
              </div>

              <div class="form-group mb-3">
                <label style="display: flex; align-items: center; gap: 0.5rem; cursor: pointer">
                  <input
                    id="chk-snooping-option82"
                    v-model="snoopingForm.add_dhcp_option82"
                    type="checkbox"
                    :disabled="!snoopingForm.enabled"
                  />
                  <span
                    ><strong>{{
                      t(
                        'enterprise.modal_snooping_opt82_label',
                        'Inyectar DHCP Option 82 (add-dhcp-option82=yes)',
                      )
                    }}</strong>
                    <span class="text-subtle text-xs">{{
                      t(
                        'enterprise.modal_snooping_opt82_hint',
                        '— Identifica circuito y puerto físico del suscriptor',
                      )
                    }}</span></span
                  >
                </label>
              </div>

              <div class="form-group mb-3">
                <label class="text-xs font-bold mb-1" style="display: block">
                  {{
                    t(
                      'enterprise.modal_snooping_trusted_title',
                      'Seleccione los Puertos Confiables (Trusted Ports / Uplink DHCP):',
                    )
                  }}
                </label>
                <div
                  v-if="snoopingForm.all_ports.length > 0"
                  class="tags-group"
                  style="display: flex; gap: 0.5rem; flex-wrap: wrap; margin-bottom: 0.5rem"
                >
                  <button
                    v-for="p in snoopingForm.all_ports"
                    :key="p"
                    type="button"
                    class="port-tag"
                    :class="
                      snoopingForm.trusted_ports.includes(p) ? 'tag-trusted' : 'tag-untrusted'
                    "
                    style="cursor: pointer; border: 1px solid currentColor"
                    @click="toggleTrustedPortInForm(p)"
                  >
                    {{
                      snoopingForm.trusted_ports.includes(p)
                        ? `${t('enterprise.modal_snooping_port_trusted', '✔ TRUSTED (Uplink / Servidor DHCP)')}: ${p}`
                        : `${t('enterprise.modal_snooping_port_untrusted', '🔒 UNTRUSTED (Puerto de Acceso Cliente)')}: ${p}`
                    }}
                  </button>
                </div>
                <p v-else class="text-xs text-subtle mb-2">
                  {{
                    t(
                      'enterprise.modal_snooping_no_ports',
                      'Este bridge aún no tiene puertos miembros registrados en /interface/bridge/port.',
                    )
                  }}
                </p>

                <div style="display: flex; gap: 0.5rem; align-items: center">
                  <label for="input-manual-trusted-port" class="sr-only">
                    {{
                      t(
                        'enterprise.modal_snooping_add_trunk_label',
                        'Nombre de interfaz trunk confiable',
                      )
                    }}
                  </label>
                  <input
                    id="input-manual-trusted-port"
                    v-model="snoopingForm.manual_trusted_port"
                    type="text"
                    class="tactical-input"
                    :aria-label="
                      t(
                        'enterprise.modal_snooping_add_trunk_label',
                        'Nombre de interfaz trunk confiable',
                      )
                    "
                    :placeholder="
                      t(
                        'enterprise.modal_snooping_add_trunk_placeholder',
                        'Nombre de interfaz (ej. sfp-sfpplus1)',
                      )
                    "
                  />
                  <button
                    type="button"
                    class="tactical-btn btn-secondary"
                    @click="addManualTrustedPort"
                  >
                    {{ t('enterprise.modal_snooping_btn_add_trusted', '+ Añadir Trusted') }}
                  </button>
                </div>
              </div>

              <div class="modal-actions-row">
                <button
                  type="button"
                  class="tactical-btn btn-secondary"
                  @click="selectedBridgeForSnooping = null"
                >
                  {{ t('common.cancel', 'Cancelar') }}
                </button>
                <button
                  id="btn-save-dhcp-snooping"
                  type="button"
                  class="tactical-btn btn-primary"
                  :disabled="actionLoading"
                  @click="handleSaveBridgeSnooping"
                >
                  <span v-if="actionLoading">{{
                    t('enterprise.applying_safemode', '⏳ Aplicando bajo Safe Mode...')
                  }}</span>
                  <span v-else>{{
                    t('enterprise.modal_snooping_btn_save', '⚡ Guardar y Aplicar (Safe Mode 60s)')
                  }}</span>
                </button>
              </div>
            </div>
          </div>
        </div>

        <!-- Alertas de Rogue DHCP -->
        <h2 class="section-subtitle" style="margin-top: 1.5rem">
          {{
            t(
              'enterprise.switching_rogue_title',
              'Servidores DHCP No Autorizados Detectados (Rogue DHCP)',
            )
          }}
        </h2>
        <div class="tactical-table-wrapper">
          <table
            class="tactical-table"
            :aria-label="t('enterprise.switching_rogue_aria', 'Alertas Rogue DHCP')"
          >
            <thead>
              <tr>
                <th scope="col">{{ t('enterprise.switching_th_alert', 'ID Alerta') }}</th>
                <th scope="col">{{ t('enterprise.switching_th_mac', 'MAC Atacante/Rogue') }}</th>
                <th scope="col">{{ t('enterprise.switching_th_ip', 'IP Ofrecida') }}</th>
                <th scope="col">{{ t('enterprise.switching_th_port', 'Puerto / Interfaz') }}</th>
                <th scope="col">{{ t('enterprise.switching_th_status', 'Estado') }}</th>
                <th scope="col">{{ t('enterprise.switching_th_action', 'Acción Inmediata') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="a in rogueAlerts" :key="a.id">
                <td class="font-mono text-subtle">{{ a.id }}</td>
                <td class="font-mono text-danger font-bold">{{ a.rogue_server_mac }}</td>
                <td class="font-mono">{{ a.rogue_server_ip }}</td>
                <td class="font-mono text-cyan">{{ a.interface_name }}</td>
                <td>
                  <span
                    class="badge"
                    :class="a.status === 'BLOCKED_BY_HARDWARE' ? 'badge-success' : 'badge-danger'"
                  >
                    {{ a.status }}
                  </span>
                </td>
                <td>
                  <button
                    type="button"
                    class="tactical-btn btn-sm btn-danger"
                    :disabled="actionLoading"
                    @click="handleIsolatePort(a.interface_name)"
                  >
                    <span>🚨</span>
                    {{ t('enterprise.isolate_port', 'Aislar Puerto') }}
                  </button>
                </td>
              </tr>
              <tr v-if="rogueAlerts.length === 0">
                <td colspan="6" class="text-center text-success">
                  {{
                    t(
                      'enterprise.switching_zero_rogue',
                      'Cero servidores DHCP no autorizados detectados en la red.',
                    )
                  }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <!-- ================================================================= -->
      <!-- TAB 5: Telemetría de SLA en Tiempo Real (Sub-tarea 20.5)          -->
      <!-- ================================================================= -->
      <section
        v-else-if="activeTab === 'sla'"
        id="panel-sla"
        role="tabpanel"
        aria-labelledby="tab-btn-sla"
        class="tab-panel"
      >
        <div class="panel-action-bar">
          <div class="sla-actions" style="display: flex; gap: 0.75rem; flex-wrap: wrap">
            <button
              id="btn-quick-baseline-sla"
              type="button"
              class="tactical-btn btn-secondary"
              :disabled="actionLoading"
              @click="handleQuickBaselineProbe"
            >
              <span>⚡</span>
              {{ t('enterprise.quick_baseline_sla', 'Sondear Gateway WAN + Quad9 (9.9.9.9)') }}
            </button>
            <button
              id="btn-export-sla"
              type="button"
              class="tactical-btn btn-secondary"
              :disabled="actionLoading"
              @click="handleExportSlaReport"
            >
              <span>📥</span>
              {{ t('enterprise.export_sla', 'Exportar Reporte Formal de SLA') }}
            </button>
          </div>
        </div>

        <!-- Tabla de Métricas de SLA -->
        <div class="tactical-table-wrapper">
          <table
            class="tactical-table"
            :aria-label="t('enterprise.sla_table_aria', 'Métricas de Cumplimiento de SLA')"
          >
            <thead>
              <tr>
                <th scope="col">{{ t('enterprise.sla_th_target', 'Destino / Gateway') }}</th>
                <th scope="col">{{ t('enterprise.sla_th_link', 'Nombre Enlace') }}</th>
                <th scope="col">{{ t('enterprise.sla_th_uptime', 'Uptime %') }}</th>
                <th scope="col">{{ t('enterprise.sla_th_latency', 'Latencia Media') }}</th>
                <th scope="col">P95 Latency</th>
                <th scope="col">P99 Latency</th>
                <th scope="col">{{ t('enterprise.sla_th_jitter', 'Jitter') }}</th>
                <th scope="col">{{ t('enterprise.sla_th_loss', 'Pérdida %') }}</th>
                <th scope="col">{{ t('enterprise.sla_th_threshold', 'Umbral SLA') }}</th>
                <th scope="col">{{ t('enterprise.sla_th_status', 'Estado Contrato') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="m in slaMetrics" :key="m.id">
                <td class="font-mono text-cyan">{{ m.target_host }}</td>
                <td>{{ m.target_name }}</td>
                <td class="font-bold">{{ m.uptime_percent }}%</td>
                <td>{{ m.avg_latency_ms }} ms</td>
                <td>{{ m.p95_latency_ms }} ms</td>
                <td>{{ m.p99_latency_ms }} ms</td>
                <td>{{ m.jitter_ms }} ms</td>
                <td>{{ m.packet_loss_pct }}%</td>
                <td>&lt;= {{ m.sla_threshold_ms }} ms</td>
                <td>
                  <span
                    class="badge"
                    :class="m.compliance_status === 'COMPLIANT' ? 'badge-success' : 'badge-danger'"
                  >
                    {{ m.compliance_status }}
                  </span>
                </td>
              </tr>
              <tr v-if="slaMetrics.length === 0">
                <td colspan="10" class="text-center text-subtle">
                  {{
                    t(
                      'enterprise.sla_no_metrics',
                      'No se han registrado ciclos de sondeo SLA para este router. Use "Sondear Gateway WAN + Quad9 (9.9.9.9)" o el formulario inferior.',
                    )
                  }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- Formulario de Ejecución de Sondeo Inmediato -->
        <div v-if="canWriteSdwanSlaSwitching" class="sla-form-card" style="margin-top: 1.5rem">
          <h2 class="card-title">
            {{ t('enterprise.sla_probe_title', 'Ejecutar Ciclo de Sondeo Inmediato') }}
          </h2>
          <form class="tactical-form form-inline" @submit.prevent="handleTriggerProbe">
            <div class="form-group">
              <label for="sla-target-preset">{{
                t('enterprise.sla_target_preset_label', 'Destino Sugerido / Gateway')
              }}</label>
              <select
                id="sla-target-preset"
                v-model="selectedSlaPresetHost"
                class="tactical-select"
                @change="handleSlaPresetChange"
              >
                <optgroup
                  v-if="slaDiscoveredTargets.some((item) => item.category === 'ROUTER_GATEWAY')"
                  :label="
                    t(
                      'enterprise.sla_optgroup_gateways',
                      '🌐 Gateways WAN Detectados en Router (/ip/route)',
                    )
                  "
                >
                  <option
                    v-for="gw in slaDiscoveredTargets.filter(
                      (item) => item.category === 'ROUTER_GATEWAY',
                    )"
                    :key="gw.target_host"
                    :value="gw.target_host"
                  >
                    {{ gw.target_host }} — {{ gw.target_name }}
                  </option>
                </optgroup>
                <optgroup
                  v-if="slaDiscoveredTargets.some((item) => item.category === 'ROUTER_DNS')"
                  :label="
                    t('enterprise.sla_optgroup_dns', '🖧 DNS Configurados en Router (/ip/dns)')
                  "
                >
                  <option
                    v-for="dns in slaDiscoveredTargets.filter(
                      (item) => item.category === 'ROUTER_DNS',
                    )"
                    :key="dns.target_host"
                    :value="dns.target_host"
                  >
                    {{ dns.target_host }} — {{ dns.target_name }}
                  </option>
                </optgroup>
                <optgroup
                  :label="
                    t('enterprise.sla_optgroup_public', '🛡️ Referencias Públicas DNS / Anycast')
                  "
                >
                  <option
                    v-for="pub in slaDiscoveredTargets.filter(
                      (item) => item.category === 'PUBLIC_REFERENCE',
                    )"
                    :key="pub.target_host"
                    :value="pub.target_host"
                  >
                    {{ pub.target_host }} — {{ pub.target_name }}
                  </option>
                </optgroup>
                <option value="CUSTOM">
                  {{ t('enterprise.sla_option_custom', '✍️ Otra IP / Host Personalizado...') }}
                </option>
              </select>
            </div>
            <div class="form-group">
              <label for="sla-target-host">{{
                t('enterprise.sla_target_host_label', 'Host / IP Destino')
              }}</label>
              <input
                id="sla-target-host"
                v-model="slaProbeForm.target_host"
                type="text"
                class="tactical-input"
                :readonly="selectedSlaPresetHost !== 'CUSTOM'"
                required
              />
            </div>
            <div class="form-group">
              <label for="sla-target-name">{{
                t('enterprise.sla_target_name_label', 'Nombre del Enlace')
              }}</label>
              <input
                id="sla-target-name"
                v-model="slaProbeForm.target_name"
                type="text"
                class="tactical-input"
              />
            </div>
            <div class="form-group">
              <label for="sla-threshold">{{
                t('enterprise.sla_threshold_label', 'Umbral Máximo (ms)')
              }}</label>
              <input
                id="sla-threshold"
                v-model="slaProbeForm.sla_threshold_ms"
                type="number"
                class="tactical-input"
                required
              />
            </div>
            <button type="submit" class="tactical-btn btn-primary" :disabled="actionLoading">
              <span>⏱️</span>
              {{ t('enterprise.sla_btn_probe', 'Ejecutar Sondeo Inmediato') }}
            </button>
          </form>
        </div>

        <!-- Panel de Anomalías de Tráfico & Mitigación en 1 Clic -->
        <div
          v-if="canReadTrafficAnomalies"
          class="traffic-anomalies-card"
          style="
            margin-top: 1.5rem;
            background: rgba(14, 23, 42, 0.7);
            border: 1px solid rgba(0, 229, 255, 0.2);
            border-radius: 8px;
            padding: 1.25rem;
          "
        >
          <div
            style="
              display: flex;
              justify-content: space-between;
              align-items: center;
              margin-bottom: 0.75rem;
              flex-wrap: wrap;
              gap: 8px;
            "
          >
            <div>
              <h3
                style="
                  margin: 0;
                  color: #00e5ff;
                  font-size: 1.1rem;
                  display: flex;
                  align-items: center;
                  gap: 8px;
                "
              >
                🚨
                {{
                  t(
                    'enterprise.sla_anomalies_title',
                    'Detección de Anomalías de Tráfico & Mitigación en 1 Clic',
                  )
                }}
              </h3>
              <p style="margin: 4px 0 0 0; font-size: 0.85rem; color: #94a3b8">
                {{
                  t(
                    'enterprise.sla_anomalies_subtitle',
                    'Monitoreo volumétrico en tiempo real con FastDrop automático para mitigar ataques DoS / anomalías.',
                  )
                }}
              </p>
            </div>
            <button
              v-if="canMitigateTrafficAnomalies"
              id="btn-mitigate-traffic-anomaly"
              type="button"
              class="tactical-btn btn-secondary"
              :disabled="isMitigatingTraffic || trafficAnomalies.length === 0"
              @click="handleMitigateAnomaly()"
            >
              <span>🛡️</span>
              {{
                isMitigatingTraffic
                  ? t('enterprise.sla_btn_mitigating', 'Mitigando...')
                  : t('enterprise.sla_btn_mitigate_fastdrop', 'Mitigar Anomalía (FastDrop 300s)')
              }}
            </button>
          </div>

          <div
            v-if="trafficAnomalies.length === 0"
            style="
              padding: 12px;
              background: rgba(15, 23, 42, 0.5);
              border-radius: 6px;
              color: #10b981;
              font-size: 0.9rem;
            "
          >
            {{
              t(
                'enterprise.sla_zero_anomalies',
                '✔ Cero anomalías volumétricas detectadas en el router en la ventana actual.',
              )
            }}
          </div>
          <div v-else class="tactical-table-wrapper">
            <table class="tactical-table font-tabular" style="width: 100%">
              <thead>
                <tr>
                  <th scope="col">{{ t('enterprise.sla_th_src_ip', 'IP Origen') }}</th>
                  <th scope="col">
                    {{ t('enterprise.sla_th_concurrent_conns', 'Conexiones Concurrentes') }}
                  </th>
                  <th scope="col">{{ t('enterprise.sla_th_traffic_rate', 'Tasa de Tráfico') }}</th>
                  <th scope="col">{{ t('enterprise.sla_th_severity', 'Severidad') }}</th>
                  <th v-if="canMitigateTrafficAnomalies" scope="col">
                    {{ t('enterprise.sla_th_anomaly_action', 'Acción') }}
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="a in trafficAnomalies" :key="String(a.ip_address || a.ip || '')">
                  <td class="font-mono text-cyan">{{ a.ip_address || a.ip }}</td>
                  <td class="font-mono">
                    {{ a.connection_count ?? a.conns_count ?? a.conns ?? '—' }}
                  </td>
                  <td class="font-mono">
                    {{
                      a.rate_mbps
                        ? `${a.rate_mbps} Mbps`
                        : a.estimated_pps != null
                          ? `${a.estimated_pps} pps`
                          : '—'
                    }}
                  </td>
                  <td>
                    <span class="badge badge-danger">{{
                      a.severity || t('enterprise.sla_anomaly_fallback', 'ANOMALÍA')
                    }}</span>
                    <span
                      v-if="a.anomaly_type"
                      class="text-xs text-muted"
                      style="margin-left: 0.35rem"
                      >({{ a.anomaly_type }})</span
                    >
                  </td>
                  <td v-if="canMitigateTrafficAnomalies">
                    <button
                      type="button"
                      class="btn-rg btn-rg--amber btn-sm"
                      :disabled="isMitigatingTraffic"
                      @click="handleMitigateAnomaly(String(a.ip_address || a.ip || ''))"
                    >
                      🛡️ FastDrop
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </section>

      <!-- ================================================================= -->
      <!-- TAB 6: Wi-Fi CAPsMAN / WiFiWave2 (Sub-tarea 20.6)                 -->
      <!-- ================================================================= -->
      <section
        v-else-if="activeTab === 'wifi'"
        id="panel-wifi"
        role="tabpanel"
        aria-labelledby="tab-btn-wifi"
        class="tab-panel"
      >
        <div class="wifi-overview-grid">
          <div class="wifi-stat-card">
            <div class="stat-number text-cyan">{{ capsmanOverview?.managed_aps_count || 0 }}</div>
            <div class="stat-label">
              {{ t('enterprise.wifi_stat_aps', 'Puntos de Acceso (APs) Gestionados') }}
            </div>
          </div>
          <div class="wifi-stat-card">
            <div class="stat-number text-success">
              {{ capsmanOverview?.active_radios_count || 0 }}
            </div>
            <div class="stat-label">
              {{ t('enterprise.wifi_stat_radios', 'Radios Activas (2.4GHz / 5GHz / 6GHz)') }}
            </div>
          </div>
          <div class="wifi-stat-card">
            <div class="stat-number text-primary">
              {{ capsmanOverview?.connected_clients_count || 0 }}
            </div>
            <div class="stat-label">
              {{ t('enterprise.wifi_stat_clients', 'Clientes Inalámbricos Conectados') }}
            </div>
          </div>
        </div>

        <!-- Barra de Operaciones Tácticas Wi-Fi -->
        <div
          v-if="canWriteWifi"
          class="wifi-action-toolbar"
          style="
            margin-top: 1.25rem;
            display: flex;
            flex-wrap: wrap;
            gap: 0.75rem;
            align-items: center;
          "
        >
          <button
            id="btn-wifi-quick-setup"
            type="button"
            class="rg-btn-primary"
            @click="showQuickSetupModal = true"
          >
            ⚡ {{ t('wifi.btn_quick_setup', 'Asistente Wi-Fi Rápido (1 Clic)') }}
          </button>
          <button
            id="btn-wifi-sec-profiles"
            type="button"
            class="rg-btn-secondary"
            @click="showSecProfilesModal = true"
          >
            🔐 {{ t('wifi.btn_sec_profiles', 'Perfiles WPA2 / WPA3') }}
          </button>
          <button
            id="btn-wifi-new-ssid"
            type="button"
            class="rg-btn-secondary"
            @click="handleOpenNewSsid"
          >
            ➕ {{ t('wifi.btn_new_ssid', 'Nueva Configuración SSID') }}
          </button>
          <button
            id="btn-wifi-provisioning"
            type="button"
            class="rg-btn-secondary"
            @click="showProvisioningModal = true"
          >
            📡 {{ t('wifi.btn_provisioning', 'Reglas de Aprovisionamiento') }}
          </button>
          <button
            id="btn-wifi-reprovision"
            type="button"
            class="rg-btn-secondary"
            :disabled="isReprovisioning"
            @click="handleReprovisionFleet"
          >
            🔄
            {{
              isReprovisioning
                ? t('common.loading', 'Reprovisionando...')
                : t('wifi.btn_reprovision', 'Forzar Reprovisión APs')
            }}
          </button>
          <button
            id="btn-wifi-toggle-capsman"
            type="button"
            class="rg-btn-secondary"
            :disabled="isTogglingCapsman"
            @click="handleToggleCapsman(!capsmanOverview?.capsman_running)"
          >
            📶
            {{
              capsmanOverview?.capsman_running
                ? t('wifi.btn_disable_capsman', 'Desactivar CAPsMAN')
                : t('wifi.btn_enable_capsman', 'Activar CAPsMAN')
            }}
          </button>
        </div>

        <div
          v-if="capsmanOverview && !capsmanOverview.capsman_running"
          class="alert-box alert-box--info"
          style="
            margin-top: 1.25rem;
            display: flex;
            align-items: center;
            gap: 0.75rem;
            padding: 0.85rem 1.25rem;
            border-radius: 6px;
            background: rgba(0, 210, 255, 0.08);
            border: 1px solid rgba(0, 210, 255, 0.25);
            color: #a5f3fc;
          "
        >
          <span style="font-size: 1.2rem">ℹ️</span>
          <span>{{
            t(
              'enterprise.wifi_capsman_inactive',
              'El controlador CAPsMAN / WiFi no se encuentra activo o no gestiona radios remotas en este equipo.',
            )
          }}</span>
        </div>

        <!-- Perfiles de SSIDs -->
        <h2 class="section-subtitle" style="margin-top: 1.5rem">
          {{ t('enterprise.wifi_ssids_title', 'Perfiles de Redes Inalámbricas (SSIDs)') }}
        </h2>
        <div class="tactical-table-wrapper">
          <table
            class="tactical-table"
            :aria-label="t('enterprise.wifi_ssids_aria', 'SSIDs CAPsMAN')"
          >
            <thead>
              <tr>
                <th scope="col">{{ t('enterprise.wifi_th_profile_name', 'Nombre Perfil') }}</th>
                <th scope="col">{{ t('enterprise.wifi_th_ssid', 'SSID Emitido') }}</th>
                <th scope="col">
                  {{ t('enterprise.wifi_th_sec_proto', 'Protocolo de Seguridad') }}
                </th>
                <th scope="col">{{ t('enterprise.wifi_th_vlan', 'VLAN') }}</th>
                <th scope="col">{{ t('enterprise.wifi_th_isolation', 'Aislamiento') }}</th>
                <th scope="col">
                  {{ t('enterprise.wifi_th_bandwidth', 'Perfil Ancho de Banda') }}
                </th>
                <th scope="col">{{ t('common.actions', 'Acciones') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="s in wifiSsids" :key="s.id" :class="{ 'row-disabled': s.disabled }">
                <td class="font-bold">
                  <span
                    v-if="s.disabled"
                    class="badge badge-danger"
                    style="margin-right: 0.35rem"
                    :title="t('common.disabled')"
                    >[X]</span
                  >
                  {{ s.name }}
                </td>
                <td class="font-mono text-cyan">{{ s.ssid }}</td>
                <td>
                  <span class="badge badge-info">{{ s.security_type }}</span>
                </td>
                <td class="font-mono">
                  {{ s.vlan_id ? `VLAN ${s.vlan_id}` : t('enterprise.wifi_native_vlan', 'Nativa') }}
                </td>
                <td>
                  {{
                    s.client_isolation
                      ? t('enterprise.wifi_isolated_yes', 'Sí (Aislado)')
                      : t('common.no', 'No')
                  }}
                </td>
                <td class="font-mono text-subtle">
                  {{ s.rate_limit_profile || t('enterprise.wifi_unlimited', 'Ilimitado') }}
                </td>
                <td>
                  <div style="display: flex; gap: 0.4rem">
                    <button
                      type="button"
                      class="rg-btn-secondary btn-toggle-ssid-state"
                      style="padding: 0.2rem 0.5rem; font-size: 0.75rem"
                      :aria-label="
                        t(
                          s.disabled
                            ? 'enterprise.aria_enable_ssid'
                            : 'enterprise.aria_disable_ssid',
                          {
                            name: s.name,
                          },
                        )
                      "
                      @click="handleToggleSsidDisabled(s)"
                    >
                      {{ s.disabled ? '▶️' : '⏸️' }}
                    </button>
                    <button
                      type="button"
                      class="rg-btn-secondary"
                      style="padding: 0.2rem 0.5rem; font-size: 0.75rem"
                      :aria-label="`${t('common.edit', 'Editar')} ${s.name}`"
                      @click="handleEditSsid(s)"
                    >
                      ✏️
                    </button>
                    <button
                      type="button"
                      class="rg-btn-danger-sm"
                      style="padding: 0.2rem 0.5rem; font-size: 0.75rem"
                      :aria-label="`${t('common.delete', 'Eliminar')} ${s.name}`"
                      @click="handleDeleteSsid(s)"
                    >
                      🗑️
                    </button>
                  </div>
                </td>
              </tr>
              <tr v-if="wifiSsids.length === 0">
                <td colspan="7" class="text-center text-subtle" style="padding: 1.5rem">
                  {{
                    t(
                      'enterprise.wifi_no_ssids',
                      'No se encontraron perfiles de SSIDs inalámbricos aprovisionados en el router.',
                    )
                  }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- Clientes WiFi Conectados -->
        <h2 class="section-subtitle" style="margin-top: 1.5rem">
          {{
            t(
              'enterprise.wifi_clients_title',
              'Clientes WiFi en Tiempo Real (Fast Roaming 802.11r/k/v)',
            )
          }}
        </h2>
        <div class="tactical-table-wrapper">
          <table
            class="tactical-table"
            :aria-label="t('enterprise.wifi_clients_aria', 'Clientes WiFi')"
          >
            <thead>
              <tr>
                <th scope="col">{{ t('enterprise.wifi_th_mac', 'MAC Address') }}</th>
                <th scope="col">
                  {{ t('enterprise.wifi_th_hostname', 'Hostname / Dispositivo') }}
                </th>
                <th scope="col">{{ t('enterprise.wifi_th_ap', 'AP Conectado') }}</th>
                <th scope="col">{{ t('enterprise.wifi_th_client_ssid', 'SSID') }}</th>
                <th scope="col">{{ t('enterprise.wifi_th_rssi', 'Señal RSSI (dBm)') }}</th>
                <th scope="col">{{ t('enterprise.wifi_th_snr', 'SNR') }}</th>
                <th scope="col">{{ t('enterprise.wifi_th_standard', 'Estándar Wi-Fi') }}</th>
                <th scope="col">{{ t('enterprise.wifi_th_fast_roaming', 'Fast Roaming') }}</th>
                <th scope="col">{{ t('common.actions', 'Acciones') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="c in wifiClients" :key="c.mac_address">
                <td class="font-mono font-bold">{{ c.mac_address }}</td>
                <td>{{ c.hostname || t('common.unknown', 'Desconocido') }}</td>
                <td class="text-cyan">{{ c.ap_name }}</td>
                <td>{{ c.ssid }}</td>
                <td
                  class="font-mono"
                  :class="c.signal_rssi_dbm > -65 ? 'text-success' : 'text-warning'"
                >
                  {{ c.signal_rssi_dbm }} dBm
                </td>
                <td class="font-mono">{{ c.snr_db }} dB</td>
                <td>
                  <span class="badge badge-secondary">{{ c.wifi_standard }}</span>
                </td>
                <td>
                  <span
                    class="badge"
                    :class="c.fast_roaming_supported ? 'badge-success' : 'badge-subtle'"
                  >
                    {{ c.fast_roaming_supported ? '802.11r/k/v OK' : 'Legacy' }}
                  </span>
                </td>
                <td>
                  <button
                    type="button"
                    class="rg-btn-danger-sm"
                    style="padding: 0.2rem 0.5rem; font-size: 0.75rem"
                    :aria-label="`${t('wifi.kick_client', 'Expulsar cliente')} ${c.mac_address}`"
                    @click="handleKickClient(c)"
                  >
                    🚫 Kick
                  </button>
                </td>
              </tr>
              <tr v-if="wifiClients.length === 0">
                <td colspan="9" class="text-center text-subtle" style="padding: 1.5rem">
                  {{
                    t(
                      'enterprise.wifi_no_clients',
                      'No hay clientes inalámbricos conectados en este momento.',
                    )
                  }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <!-- ================================================================= -->
      <!-- TAB 7: Canales de Notificación y Alertas                          -->
      <!-- ================================================================= -->
      <section
        v-else-if="activeTab === 'notifications'"
        id="panel-notifications"
        role="tabpanel"
        aria-labelledby="tab-btn-notifications"
        class="tab-pane"
      >
        <NotificationChannelsPanel />
      </section>

      <!-- ================================================================= -->
      <!-- TAB 8: Paquete de Diagnóstico 1-Click y Conector SIEM del ISP     -->
      <!-- ================================================================= -->
      <section
        v-else-if="activeTab === 'diagnostics'"
        id="panel-diagnostics"
        role="tabpanel"
        aria-labelledby="tab-btn-diagnostics"
        class="tab-pane"
      >
        <DiagnosticsAndSiemPanel />
      </section>
    </div>

    <!-- Wi-Fi CAPsMAN Modals -->
    <CapsmanQuickSetupModal
      :show="showQuickSetupModal"
      :router-id="selectedRouterId"
      @close="showQuickSetupModal = false"
      @saved="loadWifiTab"
    />
    <CapsmanSecurityProfilesModal
      :show="showSecProfilesModal"
      :router-id="selectedRouterId"
      @close="showSecProfilesModal = false"
      @updated="loadWifiTab"
    />
    <CapsmanProvisioningModal
      :show="showProvisioningModal"
      :router-id="selectedRouterId"
      :available-configs="wifiSsids"
      @close="showProvisioningModal = false"
      @updated="loadWifiTab"
    />
    <CapsmanSsidModal
      :show="showSsidModal"
      :router-id="selectedRouterId"
      :edit-item="selectedSsidForEdit"
      @close="showSsidModal = false"
      @saved="loadWifiTab"
    />
    <RgConfirmModal
      :is-open="Boolean(pendingConfirm)"
      :title="confirmModalTitle"
      :message="confirmModalMessage"
      variant="danger"
      :is-busy="isConfirmBusy"
      @confirm="confirmPendingAction"
      @cancel="pendingConfirm = null"
    />
  </div>
</template>

<style scoped>
  .enterprise-compliance-view {
    padding: 1.5rem;
    background: #04070e;
    color: #e2e8f0;
    min-height: calc(100vh - 60px);
    display: flex;
    flex-direction: column;
    gap: 1.25rem;
    font-family:
      -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
  }

  .view-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 1rem;
    background: #080f1d;
    border: 1px solid #1a2a40;
    padding: 1rem 1.25rem;
    border-radius: 8px;
  }

  .tactical-heading {
    margin: 0;
    font-size: 1.4rem;
    font-weight: 700;
    color: #00e5ff;
    display: flex;
    align-items: center;
    gap: 0.5rem;
  }

  .tactical-subtitle {
    margin: 0.25rem 0 0 0;
    font-size: 0.85rem;
    color: #94a3b8;
  }

  .header-controls {
    display: flex;
    align-items: center;
    gap: 1rem;
    flex-wrap: wrap;
  }

  .safemode-badge {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    background: rgba(0, 229, 255, 0.08);
    border: 1px solid #00e5ff;
    color: #00e5ff;
    padding: 0.35rem 0.75rem;
    border-radius: 9999px;
    font-size: 0.75rem;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.5px;
  }

  .indicator-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: #00e5ff;
  }

  .pulse {
    box-shadow: 0 0 0 rgba(0, 229, 255, 0.4);
    animation: pulse-ring 1.8s infinite;
  }

  @keyframes pulse-ring {
    0% {
      box-shadow: 0 0 0 0 rgba(0, 229, 255, 0.7);
    }
    70% {
      box-shadow: 0 0 0 8px rgba(0, 229, 255, 0);
    }
    100% {
      box-shadow: 0 0 0 0 rgba(0, 229, 255, 0);
    }
  }

  .tactical-select,
  .tactical-input {
    background: #02050b;
    border: 1px solid #1a2a40;
    color: #e2e8f0;
    padding: 0.5rem 0.75rem;
    border-radius: 4px;
    font-size: 0.85rem;
    outline: none;
    transition: border-color 0.2s;
  }

  .tactical-select:focus,
  .tactical-input:focus {
    border-color: #00e5ff;
    box-shadow: 0 0 0 1px #00e5ff;
  }

  /* Navigation Tabs */
  .tactical-tabs-nav {
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem;
    background: #080f1d;
    padding: 0.4rem;
    border-radius: 6px;
    border: 1px solid #1a2a40;
  }

  .tab-btn {
    background: transparent;
    border: none;
    color: #94a3b8;
    padding: 0.5rem 1rem;
    font-size: 0.85rem;
    font-weight: 600;
    cursor: pointer;
    border-radius: 4px;
    display: flex;
    align-items: center;
    gap: 0.4rem;
    transition: all 0.2s ease;
  }

  .tab-btn:hover {
    color: #e2e8f0;
    background: rgba(255, 255, 255, 0.05);
  }

  .tab-btn.active {
    background: #00e5ff;
    color: #04070e;
    font-weight: 700;
  }

  /* Banners */
  .alert-banner {
    padding: 0.75rem 1rem;
    border-radius: 6px;
    font-size: 0.85rem;
    display: flex;
    align-items: center;
    gap: 0.5rem;
  }

  .alert-error {
    background: rgba(239, 68, 68, 0.15);
    border: 1px solid #ef4444;
    color: #fca5a5;
  }

  .alert-success {
    background: rgba(34, 197, 94, 0.15);
    border: 1px solid #22c55e;
    color: #86efac;
  }

  /* Panel Action Bar */
  .panel-action-bar {
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 1rem;
    margin-bottom: 1rem;
  }

  .drift-summary-meta {
    display: flex;
    gap: 1.5rem;
    font-size: 0.85rem;
    flex-wrap: wrap;
  }

  .meta-item strong {
    color: #94a3b8;
    margin-right: 0.35rem;
  }

  /* Tactical Buttons */
  .tactical-btn {
    border: none;
    border-radius: 4px;
    padding: 0.5rem 1rem;
    font-size: 0.85rem;
    font-weight: 600;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    gap: 0.4rem;
    transition:
      background 0.2s,
      opacity 0.2s;
  }

  .tactical-btn:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .btn-primary {
    background: #00e5ff;
    color: #04070e;
  }

  .btn-primary:hover:not(:disabled) {
    background: #33ebff;
  }

  .btn-secondary {
    background: #1a2a40;
    color: #e2e8f0;
  }

  .btn-secondary:hover:not(:disabled) {
    background: #253b59;
  }

  .btn-danger {
    background: #ef4444;
    color: #ffffff;
  }

  .btn-danger:hover:not(:disabled) {
    background: #dc2626;
  }

  .btn-sm {
    padding: 0.3rem 0.6rem;
    font-size: 0.75rem;
  }

  /* Git Diff Viewer */
  .git-diff-viewer {
    background: #02050b;
    border: 1px solid #1a2a40;
    border-radius: 6px;
    overflow: hidden;
  }

  .diff-header {
    background: #080f1d;
    padding: 0.5rem 1rem;
    font-size: 0.75rem;
    color: #94a3b8;
    display: flex;
    justify-content: space-between;
    border-bottom: 1px solid #1a2a40;
  }

  .diff-pre {
    margin: 0;
    padding: 1rem;
    font-family: 'JetBrains Mono', monospace, Consolas;
    font-size: 0.8rem;
    overflow-x: auto;
    line-height: 1.5;
  }

  .diff-line-add {
    color: #4ade80;
    background: rgba(34, 197, 94, 0.1);
    display: block;
  }

  .diff-line-del {
    color: #f87171;
    background: rgba(239, 68, 68, 0.1);
    display: block;
  }

  .diff-line-ctx {
    color: #94a3b8;
    display: block;
  }

  /* CIS Filters Toolbar */
  .cis-filters-toolbar {
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem;
    align-items: center;
    background: #080f1d;
    padding: 0.6rem 0.8rem;
    border: 1px solid #1a2a40;
    border-radius: 6px;
  }

  .filter-pill {
    background: #0b1526;
    border: 1px solid #1e293b;
    color: #94a3b8;
    padding: 0.35rem 0.75rem;
    border-radius: 9999px;
    font-size: 0.75rem;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.2s ease;
    display: inline-flex;
    align-items: center;
    gap: 0.35rem;
  }

  .filter-pill:hover {
    border-color: #00e5ff;
    color: #e2e8f0;
  }

  .filter-pill.active {
    background: rgba(0, 229, 255, 0.15);
    border-color: #00e5ff;
    color: #00e5ff;
    box-shadow: 0 0 8px rgba(0, 229, 255, 0.25);
  }

  /* Links Normativos */
  .links-row {
    display: flex;
    flex-wrap: wrap;
    gap: 0.4rem;
    margin-top: 0.25rem;
  }

  .link-ref {
    display: inline-flex;
    align-items: center;
    gap: 0.25rem;
    font-size: 0.7rem;
    color: #38bdf8;
    text-decoration: none;
    background: rgba(56, 189, 248, 0.08);
    border: 1px solid rgba(56, 189, 248, 0.3);
    border-radius: 4px;
    padding: 0.15rem 0.45rem;
    transition: all 0.15s ease;
  }

  .link-ref:hover {
    background: rgba(56, 189, 248, 0.2);
    border-color: #38bdf8;
    color: #ffffff;
    text-decoration: underline;
  }

  .link-ref.link-mikrotik {
    color: #00e5ff;
    border-color: rgba(0, 229, 255, 0.3);
    background: rgba(0, 229, 255, 0.08);
  }

  .link-ref.link-mikrotik:hover {
    background: rgba(0, 229, 255, 0.2);
    border-color: #00e5ff;
    color: #ffffff;
  }

  .badge-xs {
    font-size: 0.65rem;
    padding: 0.1rem 0.35rem;
  }

  .row-disabled {
    opacity: 0.4;
    background: rgba(15, 23, 42, 0.5);
  }

  /* Modal de Remediación Asistida */
  .remediation-modal {
    max-width: 650px;
    width: 90vw;
  }

  .safemode-shield-alert {
    display: flex;
    gap: 0.75rem;
    background: rgba(16, 185, 129, 0.08);
    border: 1px solid rgba(16, 185, 129, 0.3);
    border-radius: 6px;
    padding: 0.75rem 1rem;
    align-items: flex-start;
  }

  .shield-icon {
    font-size: 1.5rem;
    line-height: 1;
  }

  .shield-text strong {
    color: #34d399;
    font-size: 0.85rem;
    display: block;
    margin-bottom: 0.25rem;
  }

  .command-preview-card {
    background: #02050b;
    border: 1px solid #1a2a40;
    border-radius: 6px;
    padding: 0.75rem;
  }

  .command-code {
    margin: 0.35rem 0 0 0;
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.8rem;
    color: #38bdf8;
    white-space: pre-wrap;
    word-break: break-all;
  }

  .modal-actions-row {
    display: flex;
    justify-content: flex-end;
    gap: 0.75rem;
    margin-top: 1.25rem;
  }

  /* CIS Policy Banner & Modal */
  .cis-policy-banner {
    display: flex;
    justify-content: space-between;
    align-items: center;
    background: #080f1d;
    border: 1px solid #1a2a40;
    border-radius: 6px;
    padding: 0.75rem 1.25rem;
    margin-bottom: 1.25rem;
  }

  .policy-info {
    display: flex;
    align-items: center;
    gap: 1rem;
  }

  .cis-policies-modal {
    max-width: 980px;
    width: 95vw;
    max-height: 90vh;
    display: flex;
    flex-direction: column;
  }

  .profile-presets-row {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 0.75rem;
    margin-bottom: 1.25rem;
  }

  .preset-btn {
    background: #060b14;
    border: 1px solid #1a2a40;
    border-radius: 6px;
    padding: 0.75rem 1rem;
    display: flex;
    align-items: center;
    gap: 0.75rem;
    cursor: pointer;
    text-align: left;
    transition: all 0.2s ease;
  }

  .preset-btn:hover {
    border-color: #00e5ff;
    background: #0a1322;
  }

  .preset-btn.active {
    border-color: #00e5ff;
    background: rgba(0, 229, 255, 0.08);
    box-shadow: 0 0 10px rgba(0, 229, 255, 0.15);
  }

  .preset-icon {
    font-size: 1.5rem;
  }

  .preset-text strong {
    display: block;
    color: #e2e8f0;
    font-size: 0.85rem;
  }

  .preset-text small {
    display: block;
    color: #94a3b8;
    font-size: 0.7rem;
    line-height: 1.2;
    margin-top: 0.2rem;
  }

  .directives-config-table-wrapper {
    max-height: 50vh;
    overflow-y: auto;
    border: 1px solid #1a2a40;
    border-radius: 6px;
  }

  .policies-table .row-disabled {
    opacity: 0.45;
  }

  .tactical-checkbox {
    width: 1.1rem;
    height: 1.1rem;
    cursor: pointer;
    accent-color: #00e5ff;
  }

  .weight-input {
    width: 65px;
    text-align: center;
  }

  .footer-summary {
    display: flex;
    align-items: center;
    font-size: 0.85rem;
    color: #94a3b8;
  }

  .footer-summary strong {
    color: #00e5ff;
  }

  /* CIS Score Dashboard */
  .cis-score-dashboard {
    display: grid;
    grid-template-columns: 240px 1fr;
    gap: 1.25rem;
    margin-bottom: 1.5rem;
  }

  .score-card {
    background: #080f1d;
    border: 1px solid #1a2a40;
    border-radius: 8px;
    padding: 1.5rem;
    text-align: center;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
  }

  .score-number {
    font-size: 2.5rem;
    font-weight: 800;
    color: #00e5ff;
  }

  .score-grade {
    font-size: 1.1rem;
    font-weight: 700;
    padding: 0.25rem 0.75rem;
    border-radius: 9999px;
    margin: 0.5rem 0;
  }

  .grade-A {
    background: rgba(34, 197, 94, 0.2);
    color: #4ade80;
    border: 1px solid #4ade80;
  }
  .grade-B {
    background: rgba(59, 130, 246, 0.2);
    color: #60a5fa;
    border: 1px solid #60a5fa;
  }
  .grade-C {
    background: rgba(234, 179, 8, 0.2);
    color: #facc15;
    border: 1px solid #facc15;
  }
  .grade-F {
    background: rgba(239, 68, 68, 0.2);
    color: #f87171;
    border: 1px solid #f87171;
  }

  .score-desc {
    margin: 0;
    font-size: 0.75rem;
    color: #94a3b8;
  }

  .score-meta-card {
    background: #080f1d;
    border: 1px solid #1a2a40;
    border-radius: 8px;
    padding: 1.25rem;
    display: flex;
    flex-direction: column;
    justify-content: space-around;
  }

  .metric-row {
    display: flex;
    justify-content: space-between;
    font-size: 0.9rem;
  }

  /* Tactical Table */
  .tactical-table-wrapper {
    overflow-x: auto;
    border: 1px solid #1a2a40;
    border-radius: 6px;
    background: #080f1d;
  }

  .tactical-table {
    width: 100%;
    border-collapse: collapse;
    font-size: 0.85rem;
    text-align: left;
  }

  .tactical-table th,
  .tactical-table td {
    padding: 0.75rem 1rem;
    border-bottom: 1px solid #1a2a40;
  }

  .tactical-table th {
    background: #02050b;
    color: #94a3b8;
    font-weight: 600;
  }

  .tactical-table tr:hover td {
    background: rgba(255, 255, 255, 0.02);
  }

  /* Badges */
  .badge {
    padding: 0.2rem 0.5rem;
    border-radius: 4px;
    font-size: 0.75rem;
    font-weight: 700;
    display: inline-block;
  }

  .badge-success {
    background: rgba(34, 197, 94, 0.2);
    color: #4ade80;
  }
  .badge-danger {
    background: rgba(239, 68, 68, 0.2);
    color: #f87171;
  }
  .badge-warning {
    background: rgba(234, 179, 8, 0.2);
    color: #facc15;
  }
  .badge-info {
    background: rgba(0, 229, 255, 0.2);
    color: #00e5ff;
  }
  .badge-secondary {
    background: #1a2a40;
    color: #94a3b8;
  }

  .remediation-snippet {
    font-family: monospace;
    font-size: 0.75rem;
    background: #02050b;
    color: #38bdf8;
    padding: 0.2rem 0.4rem;
    border-radius: 4px;
    border: 1px solid #1a2a40;
  }

  .action-cell {
    white-space: nowrap;
    text-align: center;
  }

  .btn-apply-remediation {
    background: rgba(16, 185, 129, 0.15);
    border: 1px solid #10b981;
    color: #34d399;
    padding: 4px 10px;
    border-radius: 4px;
    font-size: 0.75rem;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.2s;
    display: inline-flex;
    align-items: center;
    gap: 4px;
  }

  .btn-apply-remediation:hover:not(:disabled) {
    background: rgba(16, 185, 129, 0.3);
    color: #fff;
    box-shadow: 0 0 8px rgba(16, 185, 129, 0.4);
  }

  .btn-apply-remediation:disabled {
    opacity: 0.6;
    cursor: not-allowed;
  }

  /* SD-WAN & Grid Layouts */
  .sdwan-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
    gap: 1.25rem;
  }

  .sdwan-card,
  .bridge-card,
  .sla-form-card {
    background: #080f1d;
    border: 1px solid #1a2a40;
    border-radius: 8px;
    padding: 1.25rem;
  }

  .card-title {
    margin: 0 0 1rem 0;
    font-size: 1.05rem;
    color: #00e5ff;
    font-weight: 700;
  }

  .section-subtitle {
    margin: 0 0 0.75rem 0;
    font-size: 1rem;
    color: #e2e8f0;
    font-weight: 700;
  }

  .tactical-form {
    display: flex;
    flex-direction: column;
    gap: 0.75rem;
  }

  .form-row {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 0.75rem;
  }

  .form-group {
    display: flex;
    flex-direction: column;
    gap: 0.25rem;
  }

  .form-group label {
    font-size: 0.75rem;
    color: #94a3b8;
    font-weight: 600;
  }

  .form-inline {
    flex-direction: row;
    align-items: flex-end;
    flex-wrap: wrap;
  }

  /* Switching Cards */
  .snooping-cards-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
    gap: 1.25rem;
  }

  .bridge-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 1rem;
  }

  .bridge-name {
    margin: 0;
    font-size: 1.05rem;
    color: #00e5ff;
  }

  .ports-classification {
    display: flex;
    flex-direction: column;
    gap: 0.75rem;
  }

  .ports-title {
    font-size: 0.8rem;
    font-weight: 600;
    display: block;
    margin-bottom: 0.25rem;
  }

  .tags-group {
    display: flex;
    flex-wrap: wrap;
    gap: 0.35rem;
  }

  .port-tag {
    font-family: monospace;
    font-size: 0.75rem;
    padding: 0.15rem 0.45rem;
    border-radius: 4px;
  }

  .tag-trusted {
    background: rgba(34, 197, 94, 0.15);
    border: 1px solid #22c55e;
    color: #86efac;
  }

  .tag-untrusted {
    background: rgba(234, 179, 8, 0.15);
    border: 1px solid #eab308;
    color: #fef08a;
  }

  /* Wi-Fi Stats Grid */
  .wifi-overview-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
    gap: 1.25rem;
  }

  .wifi-stat-card {
    background: #080f1d;
    border: 1px solid #1a2a40;
    border-radius: 8px;
    padding: 1.25rem;
    text-align: center;
  }

  .stat-number {
    font-size: 2rem;
    font-weight: 800;
  }

  .stat-label {
    font-size: 0.75rem;
    color: #94a3b8;
    margin-top: 0.25rem;
  }

  /* Utilities */
  .font-mono {
    font-family: 'JetBrains Mono', monospace, Consolas;
  }
  .font-bold {
    font-weight: 700;
  }
  .text-cyan {
    color: #00e5ff;
  }
  .text-success {
    color: #4ade80;
  }
  .text-danger {
    color: #f87171;
  }
  .text-warning {
    color: #facc15;
  }
  .text-subtle {
    color: var(--rg-text-muted, #94a3b8);
  }
  .text-center {
    text-align: center;
  }

  .sr-only {
    position: absolute;
    width: 1px;
    height: 1px;
    padding: 0;
    margin: -1px;
    overflow: hidden;
    clip: rect(0, 0, 0, 0);
    border: 0;
  }

  .loading-state {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    padding: 3rem;
    gap: 1rem;
    color: #00e5ff;
  }

  .tactical-spinner {
    width: 36px;
    height: 36px;
    border: 3px solid rgba(0, 229, 255, 0.2);
    border-top-color: #00e5ff;
    border-radius: 50%;
    animation: spin 0.8s linear infinite;
  }

  @keyframes spin {
    to {
      transform: rotate(360deg);
    }
  }

  @media (max-width: 768px) {
    .enterprise-compliance-view {
      padding: 0.75rem;
    }
    .view-header {
      flex-direction: column;
      align-items: flex-start;
    }
    .cis-score-dashboard {
      grid-template-columns: 1fr;
    }
    .form-row {
      grid-template-columns: 1fr;
    }
  }

  .cis-evidence-list {
    list-style: none;
    margin: 0.4rem 0 0;
    padding: 0;
    display: flex;
    flex-wrap: wrap;
    gap: 0.3rem;
  }

  .cis-evidence-chip {
    display: inline-block;
    padding: 0.15rem 0.45rem;
    border-radius: 4px;
    background: var(--rg-bg-elevated, #1e293b);
    border: 1px solid rgba(239, 68, 68, 0.45);
    color: var(--rg-text-primary, #f8fafc);
    font-size: 0.7rem;
    line-height: 1.3;
  }
</style>
