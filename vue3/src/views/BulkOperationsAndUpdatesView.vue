<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  /* eslint-disable security/detect-object-injection */
  import {
    ref,
    computed,
    onMounted,
    onBeforeUnmount,
    onActivated,
    onDeactivated,
    watch,
  } from 'vue';
  import { useRoute } from 'vue-router';
  import { http, extractApiErrorMessage } from '@/api/httpClient';
  import { useInventoryStore } from '@/stores/useInventoryStore';
  import { useI18n } from '@/composables/useI18n';
  import { useMutationGovernance } from '@/composables/useMutationGovernance';
  import { useManagedTimers, type ManagedTimerHandle } from '@/composables/useManagedTimers';
  import RgStepUp2FAModal from '@/components/common/RgStepUp2FAModal.vue';
  import RgConfirmModal from '@/components/common/RgConfirmModal.vue';
  import ConfigTemplateEditorModal, {
    type TemplateItem,
    type TemplateStep,
  } from '@/components/operations/ConfigTemplateEditorModal.vue';

  const { t } = useI18n();
  const TPL_ROS_UPGRADE = 'ACTUALIZACION_ROUTEROS_Y_FIRMWARE';

  const route = useRoute();
  const { runGovernedMutation } = useMutationGovernance();
  const { setManagedTimeout, clearManagedTimeout } = useManagedTimers();

  interface FleetRouter {
    id: string;
    identity: string;
    ip_address: string;
    network_role: string;
    tag: string;
    ros_version: string;
    selected: boolean;
    board_name?: string;
    is_chr?: boolean;
    latest_version?: string | null;
    update_available?: boolean | null;
    current_firmware?: string | null;
    upgrade_firmware?: string | null;
    action_plan?: string;
    upgraded_in_session?: boolean;
  }

  interface ConfigTemplate {
    id: string;
    name: string;
    category: string;
    description: string;
    variables_schema: {
      key: string;
      label: string;
      default_val?: string;
      required?: boolean;
      var_type?: string;
      options?: string[];
    }[];
    ros_command_template?: string;
    rest_steps_template?: TemplateStep[];
    requires_safemode?: boolean;
  }

  interface BulkExecutionResult {
    id: string;
    router_id: string;
    identity: string;
    status: 'RUNNING' | 'SUCCESS' | 'ROLLED_BACK' | 'FAILED' | 'AWAITING_APPROVAL';
    progress: number;
    details: string;
  }

  const activeTab = ref<'templates' | 'updates'>('templates');

  // Asistente en 3 pasos
  const wizardStep = ref<1 | 2 | 3>(1);

  // Paso 1: Flota
  const filterRole = ref<string>('ALL');
  const filterTag = ref<string>('ALL');
  const fleetRouters = ref<FleetRouter[]>([]);

  const filteredFleet = computed(() => {
    return fleetRouters.value.filter((r) => {
      const matchRole = filterRole.value === 'ALL' || r.network_role === filterRole.value;
      const matchTag = filterTag.value === 'ALL' || r.tag === filterTag.value;
      return matchRole && matchTag;
    });
  });

  const selectedRoutersCount = computed(() => {
    return fleetRouters.value.filter((r) => r.selected).length;
  });

  const availableRoles = computed(() => {
    const roles = new Set<string>();
    fleetRouters.value.forEach((r) => {
      if (r.network_role) roles.add(r.network_role);
    });
    return Array.from(roles);
  });

  const availableTags = computed(() => {
    const tags = new Set<string>();
    fleetRouters.value.forEach((r) => {
      if (r.tag) tags.add(r.tag);
    });
    return Array.from(tags);
  });

  const inventoryStore = useInventoryStore();

  function syncFleetFromInventory() {
    if (inventoryStore.routers && inventoryStore.routers.length > 0) {
      fleetRouters.value = inventoryStore.routers.map((r) => {
        const ip =
          r.ip_address ||
          (r.api_base_url
            ? r.api_base_url
                .replace(/^https?:\/\//, '')
                .split('/')[0]
                .split(':')[0]
            : '');
        const role = r.network_role || 'CORE';
        const rawTags = (r as unknown as { tags?: Array<{ tag?: string } | string> }).tags;
        let tag = 'datacenter-central';
        if (Array.isArray(rawTags) && rawTags.length > 0) {
          tag =
            typeof rawTags[0] === 'object' && rawTags[0]?.tag ? rawTags[0].tag : String(rawTags[0]);
        }
        const rosVer = r.ros_version || 'v7';
        const identity =
          r.ros_identity && r.ros_identity !== r.display_name
            ? `${r.display_name} (${r.ros_identity})`
            : r.display_name;
        const boardName =
          (r as unknown as { board_name?: string; model_name?: string }).board_name ||
          (r as unknown as { model_name?: string }).model_name ||
          '';
        const isChr = boardName.toUpperCase().includes('CHR');
        return {
          id: r.id,
          identity,
          ip_address: ip,
          network_role: role,
          tag,
          ros_version: rosVer,
          selected: true,
          board_name: boardName,
          is_chr: isChr,
        };
      });
    } else {
      fleetRouters.value = [];
    }
  }

  watch(
    () => inventoryStore.routers,
    () => {
      syncFleetFromInventory();
    },
    { deep: true },
  );

  let skipNextActivatedReload = true;

  async function refreshBulkWorkspace() {
    await inventoryStore.fetchRouters(true);
    syncFleetFromInventory();
    await fetchTemplates();
  }

  function handleWebFigRefresh() {
    void refreshBulkWorkspace();
  }

  function attachBulkRefreshListener() {
    if (typeof window !== 'undefined') {
      window.addEventListener('rosgrid:webfig-refresh', handleWebFigRefresh);
    }
  }

  function detachBulkRefreshListener() {
    if (typeof window !== 'undefined') {
      window.removeEventListener('rosgrid:webfig-refresh', handleWebFigRefresh);
    }
  }

  onMounted(async () => {
    attachBulkRefreshListener();
    await inventoryStore.fetchRouters();
    syncFleetFromInventory();
    await fetchTemplates();
    if (route?.query?.tab === 'updates') {
      activeTab.value = 'updates';
    }
    const tplQuery = route?.query?.template;
    if (tplQuery) {
      const matched = templates.value.find((t) => t.name === tplQuery);
      if (matched) {
        onSelectTemplate(matched.id);
        wizardStep.value = 2;
        if (tplQuery === 'ACTUALIZACION_ROUTEROS_Y_FIRMWARE') {
          checkAvailableUpdatesForChannel(String(route.query.channel || 'stable'));
        }
      }
    }
  });

  onActivated(() => {
    attachBulkRefreshListener();
    if (skipNextActivatedReload) {
      skipNextActivatedReload = false;
      return;
    }
    void refreshBulkWorkspace();
  });

  onDeactivated(() => {
    detachBulkRefreshListener();
  });

  onBeforeUnmount(() => {
    detachBulkRefreshListener();
  });

  function toggleAllVisible(checked: boolean) {
    filteredFleet.value.forEach((r) => {
      r.selected = checked;
    });
  }

  function getVarInputId(v: { key: string; var_type?: string; options?: string[] }): string {
    if (
      v.key !== 'update_channel' &&
      v.key !== 'upgrade_firmware' &&
      v.var_type === 'select' &&
      Array.isArray(v.options) &&
      v.options.length > 0
    ) {
      return `tpl-var-${v.key}`;
    }
    return `var-${v.key}`;
  }

  // Paso 2: Plantillas y Variables
  const templates = ref<ConfigTemplate[]>([]);
  const selectedTemplateId = ref<string>('');
  const selectedTemplate = computed(() => {
    return templates.value.find((t) => t.id === selectedTemplateId.value) || null;
  });
  const templateVars = ref<Record<string, string>>({});
  const previewPayload = ref<string>('');

  async function fetchTemplates() {
    try {
      const res = await http.get<ConfigTemplate[]>('/api/v1/operations/templates');
      templates.value = Array.isArray(res.data) ? res.data : [];
      if (templates.value.length > 0 && !selectedTemplateId.value) {
        onSelectTemplate(templates.value[0].id);
      }
    } catch {
      templates.value = [];
    }
  }

  function onSelectTemplate(tplId: string) {
    selectedTemplateId.value = tplId;
    const tpl = templates.value.find((t) => t.id === tplId);
    if (tpl) {
      const vars: Record<string, string> = {};
      (tpl.variables_schema || []).forEach((v) => {
        vars[v.key] = v.default_val || '';
      });
      templateVars.value = vars;
      generatePreview();
    }
  }

  // Gestión de Plantillas
  const isTemplateModalOpen = ref(false);
  const templateToEdit = ref<TemplateItem | null>(null);

  function openCreateTemplateModal() {
    templateToEdit.value = null;
    isTemplateModalOpen.value = true;
  }

  function openEditTemplateModal() {
    const tpl = templates.value.find((t) => t.id === selectedTemplateId.value);
    if (tpl) {
      const cloned = structuredClone(tpl);
      templateToEdit.value = {
        id: cloned.id,
        name: cloned.name,
        category: cloned.category,
        description: cloned.description,
        variables_schema: cloned.variables_schema || [],
        rest_steps_template: cloned.rest_steps_template || [],
        requires_safemode: cloned.requires_safemode ?? true,
      };
      isTemplateModalOpen.value = true;
    }
  }

  function cloneSelectedTemplate() {
    const tpl = templates.value.find((t) => t.id === selectedTemplateId.value);
    if (tpl) {
      const cloned = structuredClone(tpl);
      templateToEdit.value = {
        name: `${cloned.name}_COPIA`,
        category: cloned.category,
        description: cloned.description,
        variables_schema: cloned.variables_schema || [],
        rest_steps_template: cloned.rest_steps_template || [],
        requires_safemode: cloned.requires_safemode ?? true,
      };
      isTemplateModalOpen.value = true;
    }
  }

  const bannerMessage = ref('');
  const bannerType = ref<'success' | 'error'>('success');
  let bannerTimer: ManagedTimerHandle | null = null;

  function setBanner(msg: string, type: 'success' | 'error' = 'success', durationMs = 5000) {
    clearManagedTimeout(bannerTimer);
    bannerMessage.value = msg;
    bannerType.value = type;
    if (type === 'success') {
      bannerTimer = setManagedTimeout(() => {
        bannerMessage.value = '';
        bannerTimer = null;
      }, durationMs);
    }
  }

  const pendingDeleteTemplate = ref<ConfigTemplate | null>(null);
  const isDeletingTemplate = ref(false);

  function deleteSelectedTemplate() {
    const tpl = templates.value.find((t) => t.id === selectedTemplateId.value);
    if (!tpl) return;
    pendingDeleteTemplate.value = tpl;
  }

  async function confirmDeleteTemplate() {
    const tpl = pendingDeleteTemplate.value;
    if (!tpl) return;
    isDeletingTemplate.value = true;
    try {
      await http.delete(`/api/v1/operations/templates/${tpl.id}`);
      selectedTemplateId.value = '';
      await fetchTemplates();
      setBanner(t('bulk_ops.msg_template_deleted', { name: tpl.name }), 'success');
    } catch (err: unknown) {
      setBanner(extractApiErrorMessage(err, t('bulk_ops.err_delete_template')), 'error');
    } finally {
      isDeletingTemplate.value = false;
      pendingDeleteTemplate.value = null;
    }
  }

  async function handleTemplateSaved(savedTpl: TemplateItem) {
    await fetchTemplates();
    if (savedTpl?.id) {
      onSelectTemplate(savedTpl.id);
    }
  }

  function getTemplateKey(name: string): string {
    const normalized = name.trim().toUpperCase();
    const mapping: Record<string, string> = {
      CLIENTE_NTP: 'cliente_ntp',
      DNS_CORPORATIVO_RESILIENTE: 'dns_corporativo_resiliente',
      SNMP_V2C_MONITOREO_NOC: 'snmp_v2c_monitoreo_noc',
      SYSLOG_CENTRALIZADO_ROSGRID: 'syslog_centralizado',
      ISP_BGP_RPKI_STRICT_VALIDATION: 'bgp_rpki',
      ISP_CGNAT_DETERMINISTIC_OVERLOAD: 'cgnat_rfc6598',
      ISP_IPV6_DUAL_STACK_PD: 'isp_ipv6_dual_stack_pd',
      COPP_CONTROL_PLANE_PROTECTION: 'copp_cpu',
      BCP38_ANTI_SPOOFING_FILTER: 'bcp38_urpf',
      TCP_MSS_CLAMPING_OPTIMIZER: 'tcp_mss_clamping_optimizer',
      ENTERPRISE_BRIDGE_VLAN_TRUNK_ACCESS: 'bridge_vlan',
      QOS_CAKE_SMART_QUEUE: 'cake_qos',
      SDWAN_WIREGUARD_SITE_TO_SITE: 'sdwan_wireguard',
      NIGHTLY_ENCRYPTED_BACKUP_SFTP: 'encrypted_sftp_backup',
      ACTUALIZACION_ROUTEROS_Y_FIRMWARE: 'actualizacion_routeros_y_firmware',
      SEGURIDAD_L2_DHCP_SNOOPING_Y_OPTION82: 'seguridad_l2_dhcp_snooping_y_option82',
      HUSO_HORARIO_SISTEMA: 'huso_horario_sistema',
    };
    if (mapping[normalized]) return mapping[normalized];
    return name.toLowerCase().replace(/[^a-z0-9_]/g, '_');
  }

  function getTemplateName(tpl: ConfigTemplate | TemplateItem | null | undefined): string {
    if (!tpl) return '';
    const key = getTemplateKey(tpl.name);
    const translated = t(`template_catalog.${key}.name`);
    return translated && translated !== `template_catalog.${key}.name` ? translated : tpl.name;
  }

  function getTemplateDescription(tpl: ConfigTemplate | TemplateItem | null | undefined): string {
    if (!tpl) return '';
    const key = getTemplateKey(tpl.name);
    const translated = t(`template_catalog.${key}.description`);
    return translated && translated !== `template_catalog.${key}.description`
      ? translated
      : tpl.description;
  }

  function formatParamCount(count: number): string {
    if (count === 1) {
      return t('bulk_ops.single_param', '1 parámetro');
    }
    return t('bulk_ops.multi_params', `${count} parámetros`, { count });
  }

  function formatFieldCount(count: number): string {
    if (count === 1) {
      return t('bulk_ops.single_field', '1 campo');
    }
    return t('bulk_ops.multi_fields', `${count} campos`, { count });
  }

  interface RenderedStep {
    method: string;
    endpoint: string;
    payload?: Record<string, unknown>;
    cli_command?: string;
  }

  function formatPayloadToParams(payload?: Record<string, unknown>): string {
    return Object.entries(payload || {})
      .map(([k, val]) => `${k}=${val}`)
      .join(' ');
  }

  function substituteVariables(templateText: string, vars: Record<string, string>): string {
    let result = templateText;
    Object.entries(vars).forEach(([k, v]) => {
      [k, k.toUpperCase(), k.toLowerCase()].forEach((varKey) => {
        result = result.replaceAll(`{{${varKey}}}`, v).replaceAll(`{{ ${varKey} }}`, v);
      });
    });
    return result;
  }

  const FALLBACK_COMMAND_MAP = new Map<string, (params: string) => string>([
    ['system/ntp/client:PATCH', (p) => `/system ntp client set ${p}`],
    ['system/clock:PATCH', (p) => `/system clock set ${p}`],
    ['system/clock/set:POST', (p) => `/system clock set ${p}`],
    ['system/ntp/client/servers:PUT', (p) => `/system ntp client servers add ${p}`],
    ['system/ntp/client/servers:POST', (p) => `/system ntp client servers add ${p}`],
    ['ip/dns:PATCH', (p) => `/ip dns set ${p}`],
    ['ip/dns/cache/flush:POST', () => '/ip dns cache flush'],
    ['system/logging/action:PUT', (p) => `/system logging action add ${p}`],
    ['system/logging/action:POST', (p) => `/system logging action add ${p}`],
    ['system/logging:PUT', (p) => `/system logging add ${p}`],
    ['system/logging:POST', (p) => `/system logging add ${p}`],
  ]);

  function formatFallbackRestStep(st: RenderedStep): string {
    const key = `${st.endpoint}:${st.method}`;
    const formatter = FALLBACK_COMMAND_MAP.get(key);
    if (formatter) {
      return formatter(formatPayloadToParams(st.payload));
    }
    if (st.endpoint === 'snmp' && st.method === 'PATCH') {
      return `/snmp set enabled=${String(st.payload?.enabled || 'yes')}`;
    }
    return `# ${st.method} /rest/${st.endpoint} ${JSON.stringify(st.payload || {})}`;
  }

  function formatStepToRosCli(st: RenderedStep, vars: Record<string, string>): string {
    if (st.cli_command) {
      return substituteVariables(st.cli_command, vars);
    }
    return formatFallbackRestStep(st);
  }

  function generatePreview() {
    const tpl = templates.value.find((t) => t.id === selectedTemplateId.value);
    if (!tpl) {
      previewPayload.value = '';
      return;
    }

    let renderedSteps: RenderedStep[] = [];
    try {
      const rawStr = substituteVariables(
        JSON.stringify(tpl.rest_steps_template || []),
        templateVars.value,
      );
      renderedSteps = JSON.parse(rawStr);
    } catch {
      renderedSteps = [];
    }

    const selectedRouters = fleetRouters.value.filter((r) => r.selected);
    const isAllChr = selectedRouters.length > 0 && selectedRouters.every((r) => r.is_chr);
    if (tpl.name === TPL_ROS_UPGRADE && isAllChr) {
      renderedSteps = renderedSteps.filter(
        (st) => !String(st.endpoint).toLowerCase().startsWith('system/routerboard'),
      );
    }

    const cliCommands = renderedSteps.map((st) => formatStepToRosCli(st, templateVars.value));

    const legacyCmd = tpl.ros_command_template
      ? substituteVariables(tpl.ros_command_template, templateVars.value)
      : '';

    const previewObj: Record<string, unknown> = {
      plantilla: tpl.name,
      categoria: tpl.category,
      routers_objetivo: selectedRoutersCount.value,
      safe_mode: tpl.requires_safemode ?? true,
      comandos_routeros_v7: legacyCmd ? legacyCmd.split('\n') : cliCommands,
      pasos_rest_api: renderedSteps,
    };
    if (tpl.name === TPL_ROS_UPGRADE && isAllChr) {
      previewObj.modo_hardware_detectado = 'CHR_SOLO_SISTEMA_OPERATIVO';
    }

    previewPayload.value = JSON.stringify(previewObj, null, 2);
  }

  // Paso 3: Ejecución Masiva
  const executing = ref(false);
  const progressPercent = ref(0);
  const executionResults = ref<BulkExecutionResult[]>([]);

  async function startBulkExecution() {
    wizardStep.value = 3;
    executing.value = true;
    progressPercent.value = 0;

    const selected = fleetRouters.value.filter((r) => r.selected);
    executionResults.value = selected.map((r) => ({
      id: `job-${r.id}`,
      router_id: r.id,
      identity: r.identity,
      status: 'RUNNING',
      progress: 0,
      details: t('bulk_ops.job_enqueuing'),
    }));

    const tpl = templates.value.find((t) => t.id === selectedTemplateId.value);
    try {
      const outcome = await runGovernedMutation({
        enableSafeMode: tpl?.requires_safemode !== false,
        execute: () =>
          http.post('/api/v1/operations/bulk-jobs', {
            job_type: 'TEMPLATE_ROLLOUT',
            title: t('bulk_ops.bulk_job_title_prefix', {
              name: tpl?.name || t('bulk_ops.default_template_label'),
            }),
            template_id: selectedTemplateId.value,
            execution_parameters: { variables: templateVars.value },
            target_router_ids: selected.map((r) => r.id),
          }),
      });
      progressPercent.value = 100;
      if (outcome.intercepted) {
        executionResults.value.forEach((job) => {
          job.status = 'AWAITING_APPROVAL';
          job.details = outcome.message;
          job.progress = 100;
        });
      } else {
        executionResults.value.forEach((job) => {
          job.status = 'SUCCESS';
          job.details = t('bulk_ops.job_enqueued');
          job.progress = 100;
        });
      }
    } catch (err: unknown) {
      const errorObj = err as {
        detail?: string;
        response?: { data?: { detail?: string } };
        message?: string;
      };
      progressPercent.value = 100;
      executionResults.value.forEach((job) => {
        job.status = 'FAILED';
        job.details =
          errorObj.detail ||
          errorObj.response?.data?.detail ||
          errorObj.message ||
          t('bulk_ops.err_execution_failed');
        job.progress = 0;
      });
    } finally {
      executing.value = false;
    }
  }

  async function seedDefaultTemplates() {
    try {
      const res = await http.post<ConfigTemplate[]>('/api/v1/operations/templates/seed-defaults');
      templates.value = Array.isArray(res.data) ? res.data : [];
      if (templates.value.length > 0 && !selectedTemplateId.value) {
        onSelectTemplate(templates.value[0].id);
      }
      setBanner(t('bulk_ops.msg_presets_synced'), 'success');
    } catch (err: unknown) {
      setBanner(extractApiErrorMessage(err, t('bulk_ops.err_seed_templates')), 'error');
    }
  }

  // Pestaña Updates de RouterOS (Adaptada con Canal Dinámico, Sondeo en Vivo y Auto-Detección CHR)
  const selectedUpdateChannel = ref<'stable' | 'long-term' | 'testing' | 'development'>('stable');
  const autoUpgradeFirmware = ref(true);
  const checkingChannelUpdates = ref(false);
  const channelCheckItems = ref<
    Array<{
      router_id: string;
      display_name: string;
      board_name?: string | null;
      is_chr: boolean;
      channel: string;
      installed_version?: string | null;
      latest_version?: string | null;
      update_available: boolean;
      status_text: string;
      current_firmware?: string | null;
      upgrade_firmware?: string | null;
      action_plan: string;
    }>
  >([]);
  const poeAware = ref(true);
  const safetyStopThreshold = ref(1.0);
  const updatingFleet = ref(false);
  const upgradingRouterId = ref<string | null>(null);
  const updateSuccess = ref<string | null>(null);

  type PendingRosUpdateRequest =
    { mode: 'single'; router: FleetRouter } | { mode: 'fleet'; routers: FleetRouter[] };

  const isUpdateStepUpOpen = ref(false);
  const updateStepUpError = ref('');
  const pendingUpdateRequest = ref<PendingRosUpdateRequest | null>(null);
  let updateBannerTimer: ManagedTimerHandle | null = null;

  function scheduleClearUpdateBanner(delayMs: number) {
    clearManagedTimeout(updateBannerTimer);
    updateBannerTimer = setManagedTimeout(() => {
      updateSuccess.value = null;
      updateBannerTimer = null;
    }, delayMs);
  }

  function closeUpdateStepUpModal() {
    isUpdateStepUpOpen.value = false;
    updateStepUpError.value = '';
    pendingUpdateRequest.value = null;
  }

  function isRouterUpToDate(router: FleetRouter): boolean {
    if (router.upgraded_in_session) return true;
    if (typeof router.update_available === 'boolean') return !router.update_available;
    if (router.latest_version) return router.ros_version === router.latest_version;
    return false;
  }

  function onTemplateUpdateChannelChange(val: string) {
    selectedUpdateChannel.value = (val || 'stable') as
      'stable' | 'long-term' | 'testing' | 'development';
    generatePreview();
    checkAvailableUpdatesForChannel(val);
  }

  async function checkAvailableUpdatesForChannel(channelArg?: string) {
    const ch = (channelArg || selectedUpdateChannel.value || 'stable') as
      'stable' | 'long-term' | 'testing' | 'development';
    selectedUpdateChannel.value = ch;
    checkingChannelUpdates.value = true;
    try {
      const selectedIds = fleetRouters.value.filter((r) => r.selected).map((r) => r.id);
      const res = await http.post<{ items?: typeof channelCheckItems.value }>(
        '/api/v1/operations/ros-updates/check',
        {
          router_ids: selectedIds,
          channel: ch,
        },
      );
      const items = Array.isArray(res.data?.items) ? res.data.items : [];
      channelCheckItems.value = items;
      items.forEach((item: (typeof channelCheckItems.value)[number]) => {
        const target = fleetRouters.value.find((r) => r.id === item.router_id);
        if (target) {
          if (item.installed_version) target.ros_version = item.installed_version;
          target.latest_version =
            item.latest_version || item.installed_version || target.ros_version;
          target.update_available = Boolean(item.update_available);
          target.is_chr = Boolean(item.is_chr);
          target.board_name = item.board_name || target.board_name;
          target.current_firmware = item.current_firmware || null;
          target.upgrade_firmware = item.upgrade_firmware || null;
          target.action_plan = item.action_plan;
          target.upgraded_in_session = false;
        }
      });
    } catch {
      // Silencioso en caso de entorno sin conectividad o mock básico
    } finally {
      checkingChannelUpdates.value = false;
    }
  }

  interface RosUpdateExecutionItemResult {
    router_id: string;
    display_name?: string;
    status: string;
    error?: string;
    installed_version?: string;
    target_version?: string;
  }

  function triggerRosUpdate(router: FleetRouter) {
    updateSuccess.value = null;
    updateStepUpError.value = '';
    pendingUpdateRequest.value = { mode: 'single', router };
    isUpdateStepUpOpen.value = true;
  }

  function triggerFleetPoeUpdate() {
    const pendingRouters = fleetRouters.value.filter((r) => !isRouterUpToDate(r) && r.selected);
    if (pendingRouters.length === 0) {
      updateSuccess.value = t('bulk_ops.err_no_routers_selected');
      scheduleClearUpdateBanner(5000);
      return;
    }
    updateSuccess.value = null;
    updateStepUpError.value = '';
    pendingUpdateRequest.value = { mode: 'fleet', routers: pendingRouters };
    isUpdateStepUpOpen.value = true;
  }

  async function executeSingleRosUpdate(router: FleetRouter, totpCode: string) {
    upgradingRouterId.value = router.id;
    updateSuccess.value = null;
    updateStepUpError.value = '';
    try {
      const res = await http.post<{ results?: RosUpdateExecutionItemResult[] }>(
        '/api/v1/operations/ros-updates/execute',
        {
          router_ids: [router.id],
          channel: selectedUpdateChannel.value,
          auto_upgrade_firmware: router.is_chr ? false : autoUpgradeFirmware.value,
          poe_aware: poeAware.value,
          safety_stop_threshold_percent: safetyStopThreshold.value,
          totp_code: totpCode,
        },
        { skipAuthRefresh: true },
      );
      const itemResult = Array.isArray(res.data?.results)
        ? (res.data.results.find((item) => item.router_id === router.id) ?? res.data.results[0])
        : undefined;
      closeUpdateStepUpModal();
      if (itemResult && itemResult.status !== 'UPGRADE_TRIGGERED') {
        updateSuccess.value = t('bulk_ops.err_single_update', {
          identity: router.identity,
          detail: itemResult.error || itemResult.status,
        });
        scheduleClearUpdateBanner(5000);
        return;
      }
      const modeLabel = router.is_chr
        ? t('bulk_ops.mode_chr_os_only')
        : t('bulk_ops.mode_rb_os_fw');
      updateSuccess.value = t('bulk_ops.msg_single_update_started', {
        identity: router.identity,
        mode: modeLabel,
        channel: selectedUpdateChannel.value,
      });
      if (itemResult?.target_version) {
        router.ros_version = itemResult.target_version;
      } else if (router.latest_version) {
        router.ros_version = router.latest_version;
      }
      router.update_available = false;
      router.upgraded_in_session = true;
      scheduleClearUpdateBanner(5000);
    } catch (err: unknown) {
      const detailMsg = extractApiErrorMessage(err, t('bulk_ops.err_connection_failed'));
      updateStepUpError.value = detailMsg;
      updateSuccess.value = t('bulk_ops.err_single_update', {
        identity: router.identity,
        detail: detailMsg,
      });
      scheduleClearUpdateBanner(5000);
    } finally {
      upgradingRouterId.value = null;
    }
  }

  async function executeFleetRosUpdate(pendingRouters: FleetRouter[], totpCode: string) {
    updatingFleet.value = true;
    updateSuccess.value = null;
    updateStepUpError.value = '';
    try {
      const res = await http.post<{ results?: RosUpdateExecutionItemResult[] }>(
        '/api/v1/operations/ros-updates/execute',
        {
          router_ids: pendingRouters.map((r) => r.id),
          channel: selectedUpdateChannel.value,
          auto_upgrade_firmware: autoUpgradeFirmware.value,
          poe_aware: poeAware.value,
          safety_stop_threshold_percent: safetyStopThreshold.value,
          totp_code: totpCode,
        },
        { skipAuthRefresh: true },
      );
      const resultsById = new Map<string, RosUpdateExecutionItemResult>();
      if (Array.isArray(res.data?.results)) {
        res.data.results.forEach((item) => {
          resultsById.set(item.router_id, item);
        });
      }
      let succeededCount = 0;
      const failedDescriptions: string[] = [];
      pendingRouters.forEach((r) => {
        const itemResult = resultsById.get(r.id);
        if (!itemResult || itemResult.status === 'UPGRADE_TRIGGERED') {
          if (itemResult?.target_version) {
            r.ros_version = itemResult.target_version;
          } else if (r.latest_version) {
            r.ros_version = r.latest_version;
          }
          r.update_available = false;
          r.upgraded_in_session = true;
          succeededCount += 1;
        } else {
          failedDescriptions.push(`${r.identity} (${itemResult.error || itemResult.status})`);
        }
      });
      closeUpdateStepUpModal();
      if (failedDescriptions.length > 0) {
        updateSuccess.value = t('bulk_ops.err_fleet_update_partial', {
          done: succeededCount,
          total: pendingRouters.length,
          details: failedDescriptions.join('; '),
        });
      } else {
        updateSuccess.value = t('bulk_ops.msg_fleet_update_started', {
          channel: selectedUpdateChannel.value,
          count: pendingRouters.length,
          threshold: safetyStopThreshold.value,
        });
      }
      scheduleClearUpdateBanner(7000);
    } catch (err: unknown) {
      const detailMsg = extractApiErrorMessage(err, t('bulk_ops.err_connection_failed'));
      updateStepUpError.value = detailMsg;
      updateSuccess.value = t('bulk_ops.err_fleet_update', { detail: detailMsg });
      scheduleClearUpdateBanner(7000);
    } finally {
      updatingFleet.value = false;
    }
  }

  async function handleRosUpdateStepUpSubmit(totpCode: string) {
    if (!pendingUpdateRequest.value) return;
    if (pendingUpdateRequest.value.mode === 'single') {
      await executeSingleRosUpdate(pendingUpdateRequest.value.router, totpCode);
    } else {
      await executeFleetRosUpdate(pendingUpdateRequest.value.routers, totpCode);
    }
  }

  const chrBadgeText = computed(() => t('bulk_ops.badge_chr_os_only'));
</script>

<template>
  <div class="bulk-view" role="region" aria-labelledby="bulk-title">
    <header class="bulk-header">
      <div>
        <h1 id="bulk-title" class="bulk-title">{{ t('bulk_ops.title') }}</h1>
        <p class="bulk-subtitle">
          {{ t('bulk_ops.subtitle') }}
        </p>
      </div>

      <!-- Pestañas Superiores y Acciones -->
      <div class="header-nav-wrap">
        <nav class="tabs-nav" :aria-label="t('bulk_ops.tabs_aria')">
          <button
            type="button"
            class="tab-btn"
            :class="{ 'tab-btn--active': activeTab === 'templates' }"
            @click="activeTab = 'templates'"
          >
            📋 {{ t('bulk_ops.tab_templates') }}
          </button>
          <button
            type="button"
            class="tab-btn"
            :class="{ 'tab-btn--active': activeTab === 'updates' }"
            @click="activeTab = 'updates'"
          >
            🚀 {{ t('bulk_ops.tab_updates') }}
          </button>
        </nav>

        <button
          id="btn-webfig-refresh"
          type="button"
          class="btn-manage-tpl"
          :title="t('bulk_ops.refresh_aria')"
          :aria-label="t('bulk_ops.refresh_aria')"
          @click="refreshBulkWorkspace"
        >
          ↻ {{ t('common.refresh') }}
        </button>
        <button
          type="button"
          class="btn-manage-tpl"
          :aria-label="t('bulk_ops.btn_new_template')"
          @click="openCreateTemplateModal"
        >
          ⚡ {{ t('bulk_ops.btn_new_template') }}
        </button>
      </div>
    </header>

    <div
      v-if="bannerMessage"
      class="alert"
      :class="bannerType === 'error' ? 'alert--error' : 'alert--success'"
      :role="bannerType === 'error' ? 'alert' : 'status'"
    >
      {{ bannerType === 'error' ? '⚠️' : '✅' }} {{ bannerMessage }}
    </div>

    <!-- Pestaña 1: Asistente de Plantillas en 3 Pasos -->
    <section
      v-if="activeTab === 'templates'"
      class="wizard-container"
      :aria-label="t('bulk_ops.wizard_aria')"
    >
      <!-- Indicador de Pasos -->
      <ol class="step-indicator">
        <li
          class="step-item"
          :class="{ 'step-item--active': wizardStep === 1, 'step-item--done': wizardStep > 1 }"
        >
          <span class="step-num">1</span>
          <span class="step-label">{{
            t('bulk_ops.step_1', { count: selectedRoutersCount })
          }}</span>
        </li>
        <li
          class="step-item"
          :class="{ 'step-item--active': wizardStep === 2, 'step-item--done': wizardStep > 2 }"
        >
          <span class="step-num">2</span>
          <span class="step-label">{{ t('bulk_ops.step_2') }}</span>
        </li>
        <li class="step-item" :class="{ 'step-item--active': wizardStep === 3 }">
          <span class="step-num">3</span>
          <span class="step-label">{{ t('bulk_ops.step_3') }}</span>
        </li>
      </ol>

      <!-- PASO 1: Selección de Flota -->
      <div v-if="wizardStep === 1" class="wizard-step-card">
        <div class="step-header">
          <h2 class="step-title">{{ t('bulk_ops.step_1_title') }}</h2>
          <div class="step-filters">
            <label class="filter-label">
              {{ t('bulk_ops.filter_role') }}
              <select v-model="filterRole" class="form-select">
                <option value="ALL">{{ t('bulk_ops.all_roles') }}</option>
                <option v-for="role in availableRoles" :key="role" :value="role">
                  {{ role }}
                </option>
              </select>
            </label>

            <label class="filter-label">
              {{ t('bulk_ops.filter_tag') }}
              <select v-model="filterTag" class="form-select">
                <option value="ALL">{{ t('bulk_ops.all_tags') }}</option>
                <option v-for="tag in availableTags" :key="tag" :value="tag">
                  {{ tag }}
                </option>
              </select>
            </label>
          </div>
        </div>

        <div class="table-scroll-wrapper">
          <table class="fleet-table">
            <thead>
              <tr>
                <th class="th-chk" scope="col">
                  <input
                    type="checkbox"
                    :aria-label="t('bulk_ops.th_select_all')"
                    @change="toggleAllVisible(($event.target as HTMLInputElement).checked)"
                  />
                </th>
                <th scope="col">{{ t('bulk_ops.th_identity') }}</th>
                <th scope="col">{{ t('bulk_ops.th_ip') }}</th>
                <th scope="col">{{ t('bulk_ops.th_role') }}</th>
                <th scope="col">{{ t('bulk_ops.th_tag') }}</th>
                <th scope="col">{{ t('bulk_ops.th_ros') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="r in filteredFleet" :key="r.id" :class="{ 'tr-selected': r.selected }">
                <td class="td-chk">
                  <input
                    v-model="r.selected"
                    type="checkbox"
                    :aria-label="t('bulk_ops.select_router_aria', { identity: r.identity })"
                  />
                </td>
                <td class="font-bold">{{ r.identity }}</td>
                <td class="font-mono">{{ r.ip_address }}</td>
                <td>
                  <span class="tag tag--role">{{ r.network_role }}</span>
                </td>
                <td>
                  <span class="tag tag--info">{{ r.tag }}</span>
                </td>
                <td class="font-mono">v{{ r.ros_version }}</td>
              </tr>
            </tbody>
          </table>
        </div>

        <div class="step-footer">
          <span>{{ t('bulk_ops.selected_count', { count: selectedRoutersCount }) }}</span>
          <button
            type="button"
            class="btn btn--primary"
            :disabled="selectedRoutersCount === 0"
            @click="
              wizardStep = 2;
              generatePreview();
            "
          >
            {{ t('bulk_ops.btn_next_config') }}
          </button>
        </div>
      </div>

      <!-- PASO 2: Selección de Plantilla y Previsualización -->
      <div v-if="wizardStep === 2" class="wizard-step-card">
        <div class="step-header-with-actions">
          <h2 class="step-title">{{ t('bulk_ops.step_2_title') }}</h2>
          <div class="tpl-action-buttons">
            <button
              type="button"
              class="btn-primary-sm"
              :title="t('bulk_ops.btn_new_template')"
              @click="openCreateTemplateModal"
            >
              {{ t('bulk_ops.btn_new_template') }}
            </button>
            <button
              type="button"
              class="btn-secondary-sm"
              :title="t('bulk_ops.btn_seed_presets')"
              @click="seedDefaultTemplates"
            >
              {{ t('bulk_ops.btn_seed_presets') }}
            </button>
            <button
              v-if="selectedTemplateId"
              type="button"
              class="btn-secondary-sm"
              :title="t('bulk_ops.btn_edit_template')"
              @click="openEditTemplateModal"
            >
              {{ t('bulk_ops.btn_edit_template') }}
            </button>
            <button
              v-if="selectedTemplateId"
              type="button"
              class="btn-secondary-sm"
              :title="t('bulk_ops.btn_clone_template')"
              @click="cloneSelectedTemplate"
            >
              {{ t('bulk_ops.btn_clone_template') }}
            </button>
            <button
              v-if="selectedTemplateId"
              type="button"
              class="btn-danger-sm"
              :title="t('bulk_ops.btn_delete_template')"
              @click="deleteSelectedTemplate"
            >
              {{ t('bulk_ops.btn_delete_template') }}
            </button>
          </div>
        </div>

        <div v-if="templates.length === 0" class="empty-state-banner">
          <p>
            {{
              t(
                'bulk_ops.templates_empty',
                'No existen plantillas Golden Config registradas para este Tenant.',
              )
            }}
          </p>
        </div>
        <div v-else class="templates-list-wrapper">
          <div
            class="templates-list-scroll"
            role="radiogroup"
            :aria-label="
              t('bulk_ops.templates_list_aria', 'Lista de plantillas Golden Config seleccionables')
            "
          >
            <div
              v-for="tpl in templates"
              :key="tpl.id"
              class="template-list-item template-card"
              :class="{
                'template-list-item--selected': selectedTemplateId === tpl.id,
                'template-card--selected': selectedTemplateId === tpl.id,
              }"
              role="radio"
              :aria-checked="selectedTemplateId === tpl.id"
              tabindex="0"
              @click="onSelectTemplate(tpl.id)"
              @keydown.space.prevent="onSelectTemplate(tpl.id)"
              @keydown.enter.prevent="onSelectTemplate(tpl.id)"
            >
              <div class="tpl-item-radio-wrapper">
                <input
                  :id="`tpl-radio-${tpl.id}`"
                  type="radio"
                  name="selected_golden_template"
                  :value="tpl.id"
                  :checked="selectedTemplateId === tpl.id"
                  class="tpl-radio-input"
                  :aria-label="t('bulk_ops.template_select_aria', { name: getTemplateName(tpl) })"
                  @change="onSelectTemplate(tpl.id)"
                  @click.stop
                />
              </div>
              <div class="tpl-item-content">
                <div class="tpl-item-header">
                  <label :for="`tpl-radio-${tpl.id}`" class="tpl-name cursor-pointer">
                    {{ getTemplateName(tpl) }}
                  </label>
                  <div class="tpl-item-badges">
                    <span class="tag tag--role">{{ tpl.category }}</span>
                    <span v-if="tpl.requires_safemode ?? true" class="badge badge--safe-sm">
                      Safe Mode
                    </span>
                    <span class="tag tag--info">
                      {{ formatParamCount((tpl.variables_schema || []).length) }}
                    </span>
                  </div>
                </div>
                <p class="tpl-desc">{{ getTemplateDescription(tpl) }}</p>
              </div>
            </div>
          </div>
        </div>

        <!-- Formulario dinámico de variables / Parámetros de la Plantilla -->
        <div class="template-variables-box">
          <div class="vars-box-header">
            <h3 class="vars-title">
              {{ t('bulk_ops.vars_title') }}
              <span v-if="selectedTemplate" class="vars-title-hint">
                — {{ getTemplateName(selectedTemplate) }}
              </span>
            </h3>
            <span
              v-if="selectedTemplate && (selectedTemplate.variables_schema || []).length > 0"
              class="badge badge--info font-mono"
            >
              {{ formatFieldCount((selectedTemplate.variables_schema || []).length) }}
            </span>
          </div>

          <!-- Si no hay plantilla seleccionada -->
          <div v-if="!selectedTemplateId" class="vars-empty-state">
            <p class="text-muted">{{ t('bulk_ops.vars_empty') }}</p>
          </div>

          <!-- Si la plantilla no requiere parámetros -->
          <div
            v-else-if="
              !selectedTemplate?.variables_schema || selectedTemplate.variables_schema.length === 0
            "
            class="vars-empty-state"
          >
            <p class="text-muted">
              {{
                t(
                  'bulk_ops.no_params_needed',
                  'Esta plantilla no requiere parámetros adicionales de configuración. Se ejecutará con sus comandos predefinidos.',
                )
              }}
            </p>
          </div>

          <!-- Si tiene variables a rellenar -->
          <div v-else class="vars-grid">
            <div v-for="v in selectedTemplate.variables_schema" :key="v.key" class="form-group">
              <label :for="getVarInputId(v)" class="form-label font-bold"> {{ v.label }}: </label>
              <select
                v-if="v.key === 'update_channel'"
                :id="getVarInputId(v)"
                v-model="templateVars[v.key]"
                class="form-select font-mono"
                @change="onTemplateUpdateChannelChange(templateVars[v.key])"
              >
                <option value="stable">{{ t('bulk_ops.channel_stable') }}</option>
                <option value="long-term">{{ t('bulk_ops.channel_long_term') }}</option>
                <option value="testing">{{ t('bulk_ops.channel_testing') }}</option>
                <option value="development">{{ t('bulk_ops.channel_development') }}</option>
              </select>
              <select
                v-else-if="v.key === 'upgrade_firmware'"
                :id="getVarInputId(v)"
                v-model="templateVars[v.key]"
                class="form-select font-mono"
                @change="generatePreview"
              >
                <option value="yes">
                  {{ t('bulk_ops.fw_upgrade_yes') }}
                </option>
                <option value="no">{{ t('bulk_ops.fw_upgrade_no') }}</option>
              </select>
              <select
                v-else-if="
                  v.var_type === 'select' && Array.isArray(v.options) && v.options.length > 0
                "
                :id="getVarInputId(v)"
                v-model="templateVars[v.key]"
                class="form-select font-mono"
                @change="generatePreview"
              >
                <option v-for="opt in v.options" :key="opt" :value="opt">
                  {{ opt }}
                </option>
              </select>
              <input
                v-else
                :id="getVarInputId(v)"
                v-model="templateVars[v.key]"
                type="text"
                class="form-input font-mono"
                :placeholder="
                  v.default_val
                    ? t('bulk_ops.var_placeholder_example', { val: v.default_val })
                    : t('bulk_ops.var_placeholder_enter', { label: v.label })
                "
                @input="generatePreview"
              />
            </div>
          </div>

          <!-- Panel de Sondeo en Vivo de Canal y Detección CHR (#channel-update-discovery-box) -->
          <div
            v-if="selectedTemplate?.name === 'ACTUALIZACION_ROUTEROS_Y_FIRMWARE'"
            id="channel-update-discovery-box"
            class="channel-discovery-box"
            style="
              margin-top: 1rem;
              padding: 1rem;
              border: 1px solid var(--rg-border, #333);
              border-radius: 6px;
              background: rgba(0, 0, 0, 0.2);
            "
          >
            <div
              style="
                display: flex;
                justify-content: space-between;
                align-items: center;
                margin-bottom: 0.75rem;
                flex-wrap: wrap;
                gap: 0.5rem;
              "
            >
              <div>
                <strong style="color: var(--rg-cyan, #00e5ff)">{{
                  t('bulk_ops.channel_status_title')
                }}</strong>
                <span class="text-muted" style="margin-left: 0.5rem; font-size: 0.85rem">
                  {{ t('bulk_ops.channel_badge_label', { channel: selectedUpdateChannel }) }}
                </span>
              </div>
              <button
                id="btn-check-channel-updates"
                type="button"
                class="btn btn--secondary-sm"
                :disabled="checkingChannelUpdates"
                @click="checkAvailableUpdatesForChannel(templateVars['update_channel'])"
              >
                <span v-if="checkingChannelUpdates">{{ t('bulk_ops.checking_updates') }}</span>
                <span v-else>{{ t('bulk_ops.btn_check_channel_updates') }}</span>
              </button>
            </div>
            <div
              v-if="channelCheckItems.length > 0"
              class="discovery-summary-grid"
              style="display: flex; gap: 1rem; margin-bottom: 0.75rem; flex-wrap: wrap"
            >
              <span class="badge badge--info">
                {{ chrBadgeText }}: {{ channelCheckItems.filter((i) => i.is_chr).length }}
              </span>
              <span class="badge badge--secondary">
                {{ t('bulk_ops.badge_rb_os_fw') }}:
                {{ channelCheckItems.filter((i) => !i.is_chr).length }}
              </span>
              <span class="badge badge--warning">
                {{ t('bulk_ops.badge_updates_available') }}
                {{ channelCheckItems.filter((i) => i.update_available).length }}
              </span>
            </div>
            <div v-if="channelCheckItems.length > 0" class="table-scroll-wrapper">
              <table class="fleet-table" style="font-size: 0.85rem">
                <thead>
                  <tr>
                    <th scope="col">{{ t('bulk_ops.th_device') }}</th>
                    <th scope="col">{{ t('bulk_ops.th_hardware') }}</th>
                    <th scope="col">{{ t('bulk_ops.th_installed_version') }}</th>
                    <th scope="col">{{ t('bulk_ops.th_available_version') }}</th>
                    <th scope="col">{{ t('bulk_ops.th_action_plan') }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="item in channelCheckItems" :key="item.router_id">
                    <td class="font-bold">{{ item.display_name }}</td>
                    <td>
                      <span v-if="item.is_chr" class="badge badge--info">{{ chrBadgeText }}</span>
                      <span v-else class="badge badge--secondary">{{
                        t('bulk_ops.badge_rb_os_fw_short')
                      }}</span>
                    </td>
                    <td class="font-mono">{{ item.installed_version || 'N/A' }}</td>
                    <td class="font-mono">
                      <span
                        v-if="item.update_available"
                        style="color: var(--rg-warning, #ffb300); font-weight: bold"
                      >
                        {{ item.latest_version }} ⬆️
                      </span>
                      <span v-else class="text-muted">{{
                        item.latest_version || item.installed_version
                      }}</span>
                    </td>
                    <td>
                      <span
                        class="badge"
                        :class="item.update_available ? 'badge--warning' : 'badge--success'"
                      >
                        {{ item.action_plan }}
                      </span>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </div>

        <!-- Previsualización -->
        <div v-if="selectedTemplateId" class="preview-box">
          <div class="preview-header">
            <span>{{ t('bulk_ops.preview_title') }}</span>
            <span v-if="selectedTemplate?.requires_safemode !== false" class="badge badge--safe">{{
              t('bulk_ops.safemode_60s_active')
            }}</span>
            <span v-else class="badge badge--warning">{{
              t('bulk_ops.backup_pre_upgrade_badge')
            }}</span>
          </div>
          <pre class="preview-code">{{ previewPayload }}</pre>
        </div>

        <div class="step-footer">
          <button type="button" class="btn btn--secondary" @click="wizardStep = 1">
            {{ t('bulk_ops.btn_prev_step') }}
          </button>
          <button
            type="button"
            class="btn btn--primary btn--run"
            :disabled="!selectedTemplateId || selectedRoutersCount === 0"
            @click="startBulkExecution"
          >
            {{ t('bulk_ops.btn_execute_bulk') }} ({{ selectedRoutersCount }}) ➔
          </button>
        </div>
      </div>

      <!-- PASO 3: Ejecución en Tiempo Real -->
      <div v-if="wizardStep === 3" class="wizard-step-card">
        <h2 class="step-title">
          {{ t('bulk_ops.step_3_title', 'Paso 3: Progreso de Ejecución') }}
        </h2>

        <div class="progress-container">
          <div class="progress-bar-bg">
            <div class="progress-bar-fill" :style="{ width: `${progressPercent}%` }"></div>
          </div>
          <span class="progress-text">{{
            t('bulk_ops.progress_completed', { percent: progressPercent })
          }}</span>
        </div>

        <div class="table-scroll-wrapper">
          <table class="fleet-table">
            <thead>
              <tr>
                <th scope="col">{{ t('bulk_ops.th_res_router', 'Router') }}</th>
                <th scope="col">{{ t('bulk_ops.th_res_status', 'Estado') }}</th>
                <th scope="col">{{ t('bulk_ops.th_res_progress', 'Progreso') }}</th>
                <th scope="col">{{ t('bulk_ops.th_res_details', 'Detalles / Rollback') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="res in executionResults" :key="res.id">
                <td class="font-bold">{{ res.identity }}</td>
                <td>
                  <span
                    class="badge"
                    :class="{
                      'badge--success': res.status === 'SUCCESS',
                      'badge--warning':
                        res.status === 'ROLLED_BACK' || res.status === 'AWAITING_APPROVAL',
                      'badge--info': res.status === 'RUNNING',
                    }"
                  >
                    {{ res.status }}
                  </span>
                </td>
                <td>{{ res.progress }}%</td>
                <td class="text-muted">{{ res.details }}</td>
              </tr>
            </tbody>
          </table>
        </div>

        <div class="step-footer">
          <button
            type="button"
            class="btn btn--secondary"
            :disabled="executing"
            @click="wizardStep = 1"
          >
            {{ t('bulk_ops.btn_new_bulk_op', 'Nueva Operación Masiva') }}
          </button>
        </div>
      </div>
    </section>

    <!-- Pestaña 2: Actualizador de RouterOS v7 (Canal Dinámico + Auto-Detección CHR + PoE-Aware) -->
    <section
      v-else
      class="updates-container"
      :aria-label="t('bulk_ops.updates_center_aria', 'Centro de actualizaciones RouterOS')"
    >
      <div
        v-if="updateSuccess"
        class="alert"
        :class="updateSuccess.startsWith('Error') ? 'alert--error' : 'alert--success'"
        :role="updateSuccess.startsWith('Error') ? 'alert' : 'status'"
      >
        {{ updateSuccess.startsWith('Error') ? '⚠️' : '✅' }} {{ updateSuccess }}
      </div>

      <div class="updates-header-card">
        <div>
          <h2 class="step-title">
            {{ t('bulk_ops.updates_title', 'Matriz de Versiones de RouterOS v7') }}
          </h2>
          <p class="text-muted">
            {{
              t(
                'bulk_ops.updates_desc',
                'RoSGrid genera un respaldo encriptado .rsc + .backup antes de iniciar cualquier actualización. En CHR actualiza solo el OS; en RouterBOARD actualiza OS + Firmware.',
              )
            }}
          </p>
        </div>

        <div
          class="target-version-selector"
          style="display: flex; gap: 0.75rem; align-items: flex-end; flex-wrap: wrap"
        >
          <label class="form-label">
            {{ t('bulk_ops.update_channel_label') }}
            <select
              id="select-fleet-update-channel"
              v-model="selectedUpdateChannel"
              class="form-select"
              @change="checkAvailableUpdatesForChannel(selectedUpdateChannel)"
            >
              <option value="stable">{{ t('bulk_ops.channel_stable') }}</option>
              <option value="long-term">{{ t('bulk_ops.channel_long_term') }}</option>
              <option value="testing">{{ t('bulk_ops.channel_testing') }}</option>
              <option value="development">{{ t('bulk_ops.channel_development') }}</option>
            </select>
          </label>

          <label class="toggle-poe-label" style="margin-bottom: 0.35rem">
            <input v-model="autoUpgradeFirmware" type="checkbox" class="checkbox-poe" />
            <span>{{ t('bulk_ops.auto_firmware_label') }}</span>
          </label>

          <button
            id="btn-check-fleet-updates"
            type="button"
            class="btn btn--secondary btn--sm"
            :disabled="checkingChannelUpdates"
            @click="checkAvailableUpdatesForChannel(selectedUpdateChannel)"
          >
            <span v-if="checkingChannelUpdates">{{ t('bulk_ops.checking_channel_short') }}</span>
            <span v-else>{{ t('bulk_ops.btn_check_available_updates') }}</span>
          </button>
        </div>
      </div>

      <!-- Tarjeta de Control PoE-Aware y Safety Stop -->
      <div class="poe-safety-card">
        <div class="poe-safety-options">
          <label class="toggle-poe-label">
            <input v-model="poeAware" type="checkbox" class="checkbox-poe" />
            <span class="font-bold">
              {{ t('bulk_ops.poe_aware_label') }}
            </span>
          </label>

          <div class="safety-stop-selector">
            <label class="form-label">
              {{ t('bulk_ops.safety_stop_label') }}
              <select v-model.number="safetyStopThreshold" class="form-select select-sm">
                <option :value="1.0">
                  {{ t('bulk_ops.safety_1_strict') }}
                </option>
                <option :value="2.0">{{ t('bulk_ops.safety_2') }}</option>
                <option :value="5.0">
                  {{ t('bulk_ops.safety_5_permissive') }}
                </option>
              </select>
            </label>
          </div>
        </div>

        <button
          type="button"
          class="btn btn--primary btn-poe-upgrade"
          :disabled="updatingFleet"
          :aria-label="t('bulk_ops.btn_update_poe')"
          @click="triggerFleetPoeUpdate"
        >
          <span v-if="updatingFleet">{{ t('bulk_ops.updating_poe_stages') }}</span>
          <span v-else>{{ t('bulk_ops.btn_update_poe') }}</span>
        </button>
      </div>

      <div class="table-scroll-wrapper">
        <table class="fleet-table">
          <thead>
            <tr>
              <th scope="col">{{ t('bulk_ops.th_device') }}</th>
              <th scope="col">{{ t('bulk_ops.th_ip') }}</th>
              <th scope="col">{{ t('bulk_ops.th_hardware_mode') }}</th>
              <th scope="col">{{ t('bulk_ops.th_current_version') }}</th>
              <th scope="col">{{ t('bulk_ops.th_target_version') }}</th>
              <th scope="col">{{ t('bulk_ops.th_diff') }}</th>
              <th scope="col">{{ t('bulk_ops.th_action') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="r in fleetRouters" :key="r.id">
              <td class="font-bold">{{ r.identity }}</td>
              <td class="font-mono">{{ r.ip_address }}</td>
              <td>
                <span
                  v-if="r.is_chr"
                  class="badge badge--info"
                  :title="t('bulk_ops.title_chr_os_only')"
                >
                  {{ chrBadgeText }}
                </span>
                <span v-else class="badge badge--secondary" :title="t('bulk_ops.title_rb_os_fw')">
                  {{ t('bulk_ops.badge_rb_os_fw_short') }}
                </span>
              </td>
              <td class="font-mono">
                {{ r.ros_version.startsWith('v') ? r.ros_version : `v${r.ros_version}` }}
              </td>
              <td class="font-mono">
                <span v-if="r.latest_version"
                  >{{
                    r.latest_version.startsWith('v') ? r.latest_version : `v${r.latest_version}`
                  }}
                  ({{ selectedUpdateChannel }})</span
                >
                <span v-else class="text-muted">{{
                  t('bulk_ops.channel_prefix', { channel: selectedUpdateChannel })
                }}</span>
              </td>
              <td>
                <span v-if="isRouterUpToDate(r)" class="badge badge--success">
                  {{ t('bulk_ops.status_updated', 'Actualizado') }}
                </span>
                <span v-else class="badge badge--warning">
                  {{ t('bulk_ops.status_pending', 'Pendiente de Upgrade') }}
                </span>
              </td>
              <td>
                <button
                  type="button"
                  class="btn btn--sm"
                  :class="isRouterUpToDate(r) ? 'btn--secondary' : 'btn--primary'"
                  :disabled="isRouterUpToDate(r) || upgradingRouterId === r.id"
                  @click="triggerRosUpdate(r)"
                >
                  <span v-if="upgradingRouterId === r.id">{{
                    t('bulk_ops.upgrading', '⏳ Actualizando...')
                  }}</span>
                  <span v-else>{{
                    t('bulk_ops.btn_upgrade_single', 'Actualizar con Backup')
                  }}</span>
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- Modal de Configuración de Plantillas Golden Config -->
    <ConfigTemplateEditorModal
      :is-open="isTemplateModalOpen"
      :template-to-edit="templateToEdit"
      @close="isTemplateModalOpen = false"
      @saved="handleTemplateSaved"
    />

    <!-- Modal Step-Up 2FA para Autorizar Actualización RouterOS -->
    <RgStepUp2FAModal
      :is-open="isUpdateStepUpOpen"
      :title="t('bulk_ops.stepup_update_title')"
      :description="t('bulk_ops.stepup_update_desc')"
      :error-message="updateStepUpError"
      @submit-totp="handleRosUpdateStepUpSubmit"
      @close="closeUpdateStepUpModal"
    />

    <RgConfirmModal
      :is-open="Boolean(pendingDeleteTemplate)"
      :title="t('bulk_ops.confirm_delete_template_title')"
      :message="
        t('bulk_ops.confirm_delete_template_msg', { name: pendingDeleteTemplate?.name || '' })
      "
      variant="danger"
      :is-busy="isDeletingTemplate"
      @confirm="confirmDeleteTemplate"
      @cancel="pendingDeleteTemplate = null"
    />
  </div>
</template>

<style scoped>
  .bulk-view {
    display: flex;
    flex-direction: column;
    gap: 1.25rem;
    padding: 1.25rem;
    color: #e2e8f0;
  }

  .bulk-header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    flex-wrap: wrap;
    gap: 1rem;
    border-bottom: 1px solid #1e293b;
    padding-bottom: 1rem;
  }

  .bulk-title {
    font-size: 1.35rem;
    font-weight: 700;
    color: #38bdf8;
    margin: 0;
  }

  .bulk-subtitle {
    font-size: 0.85rem;
    color: #94a3b8;
    margin: 0.25rem 0 0;
  }

  .tabs-nav {
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem;
  }

  .tab-btn {
    background: #0f172a;
    border: 1px solid #334155;
    color: #94a3b8;
    padding: 0.45rem 0.85rem;
    font-size: 0.85rem;
    border-radius: 4px;
    cursor: pointer;
  }

  .tab-btn--active {
    background: #0369a1;
    color: #ffffff;
    border-color: #38bdf8;
  }

  /* Step Indicator */
  .step-indicator {
    display: flex;
    flex-wrap: wrap;
    list-style: none;
    padding: 0;
    margin: 0 0 1rem;
    gap: 1rem;
  }

  .step-item {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    color: #94a3b8;
    font-size: 0.85rem;
    font-weight: 600;
  }

  .step-num {
    width: 24px;
    height: 24px;
    border-radius: 50%;
    background: #1e293b;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 0.75rem;
  }

  .step-item--active {
    color: #38bdf8;
  }

  .step-item--active .step-num {
    background: #0369a1;
    color: #ffffff;
  }

  .step-item--done {
    color: #4ade80;
  }

  .step-item--done .step-num {
    background: #15803d;
    color: #ffffff;
  }

  .wizard-step-card,
  .updates-container {
    background: #0f172a;
    border: 1px solid #1e293b;
    border-radius: 6px;
    padding: 1.25rem;
    display: flex;
    flex-direction: column;
    gap: 1.25rem;
  }

  .step-header,
  .updates-header-card {
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 1rem;
  }

  .poe-safety-card {
    background: #0f172a;
    border: 1px solid rgba(250, 204, 21, 0.3);
    border-radius: 6px;
    padding: 1rem 1.25rem;
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 1rem;
  }

  .poe-safety-options {
    display: flex;
    align-items: center;
    gap: 1.5rem;
    flex-wrap: wrap;
  }

  .toggle-poe-label {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    font-size: 0.85rem;
    color: #facc15;
    cursor: pointer;
  }

  .safety-stop-selector .select-sm {
    padding: 0.25rem 0.5rem;
    font-size: 0.8rem;
  }

  .btn-poe-upgrade {
    background-color: #0284c7;
    color: #ffffff;
    font-weight: 600;
    padding: 0.55rem 1.15rem;
    border-radius: 6px;
  }

  .btn-poe-upgrade:hover:not(:disabled) {
    background-color: #0369a1;
  }

  .step-title {
    font-size: 1.1rem;
    font-weight: 600;
    color: #f1f5f9;
    margin: 0;
  }

  .step-filters {
    display: flex;
    flex-wrap: wrap;
    gap: 1rem;
  }

  .filter-label,
  .form-label {
    display: flex;
    align-items: center;
    gap: 0.4rem;
    font-size: 0.8rem;
    color: #cbd5e1;
  }

  .form-select,
  .form-input {
    background: #1e293b;
    border: 1px solid #475569;
    color: #f1f5f9;
    padding: 0.35rem 0.6rem;
    border-radius: 4px;
    font-size: 0.8rem;
  }

  /* Fleet Table */
  .fleet-table {
    width: 100%;
    border-collapse: collapse;
    font-size: 0.85rem;
  }

  .fleet-table th {
    background: #182234;
    padding: 0.5rem 0.75rem;
    text-align: left;
    color: #94a3b8;
    border-bottom: 1px solid #334155;
  }

  .fleet-table td {
    padding: 0.5rem 0.75rem;
    border-bottom: 1px solid #1e293b;
  }

  .tr-selected {
    background: rgba(2, 132, 199, 0.1);
  }

  .th-chk,
  .td-chk {
    width: 36px;
    text-align: center;
  }

  .font-bold {
    font-weight: 600;
  }

  .font-mono {
    font-family: monospace;
  }

  .text-muted {
    color: #94a3b8;
    font-size: 0.8rem;
  }

  .tag {
    font-size: 0.7rem;
    padding: 0.15rem 0.45rem;
    border-radius: 3px;
    font-weight: 600;
  }

  .tag--role {
    background: #334155;
    color: #38bdf8;
  }

  .tag--info {
    background: #1e293b;
    color: #94a3b8;
    border: 1px solid #334155;
  }

  .badge {
    font-size: 0.75rem;
    padding: 0.15rem 0.5rem;
    border-radius: 4px;
    font-weight: 600;
  }

  .badge--safe {
    background: #082f49;
    color: #38bdf8;
    border: 1px solid rgba(56, 189, 248, 0.4);
  }

  .badge--success {
    background: #052e16;
    color: #4ade80;
    border: 1px solid rgba(34, 197, 94, 0.4);
  }

  .badge--warning {
    background: #422006;
    color: #facc15;
    border: 1px solid rgba(234, 179, 8, 0.4);
  }

  .badge--info {
    background: #082f49;
    color: #38bdf8;
    border: 1px solid rgba(56, 189, 248, 0.4);
  }

  /* Templates Scroll List */
  .templates-list-wrapper {
    width: 100%;
    background: #0d1522;
    border: 1px solid #334155;
    border-radius: 6px;
    overflow: hidden;
  }

  .templates-list-scroll {
    height: 220px;
    max-height: 220px;
    min-height: 220px;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    scrollbar-width: thin;
    scrollbar-color: #0284c7 #0f172a;
  }

  .templates-list-scroll::-webkit-scrollbar {
    width: 6px;
  }

  .templates-list-scroll::-webkit-scrollbar-track {
    background: #0f172a;
  }

  .templates-list-scroll::-webkit-scrollbar-thumb {
    background: #0284c7;
    border-radius: 3px;
  }

  .templates-list-scroll::-webkit-scrollbar-thumb:hover {
    background: #38bdf8;
  }

  .template-list-item {
    display: flex;
    align-items: center;
    gap: 0.85rem;
    padding: 0.75rem 1rem;
    background: transparent;
    border: none;
    border-bottom: 1px solid #1e293b;
    cursor: pointer;
    transition:
      background 0.15s ease,
      border-color 0.15s ease;
  }

  .template-list-item:last-child {
    border-bottom: none;
  }

  .template-list-item:hover {
    background: rgba(56, 189, 248, 0.06);
  }

  .template-list-item--selected,
  .template-card--selected {
    background: rgba(2, 132, 199, 0.14) !important;
    border-left: 3px solid #38bdf8;
  }

  .tpl-item-radio-wrapper {
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
  }

  .tpl-radio-input {
    appearance: none;
    width: 18px;
    height: 18px;
    border: 2px solid #64748b;
    border-radius: 50%;
    outline: none;
    cursor: pointer;
    background: #0f172a;
    position: relative;
    transition:
      border-color 0.15s ease,
      background 0.15s ease;
    display: grid;
    place-content: center;
  }

  .tpl-radio-input:hover {
    border-color: #38bdf8;
  }

  .tpl-radio-input:checked {
    border-color: #38bdf8;
    background: #0f172a;
  }

  .tpl-radio-input:checked::before {
    content: '';
    width: 8px;
    height: 8px;
    background-color: #38bdf8;
    border-radius: 50%;
    box-shadow: 0 0 6px rgba(56, 189, 248, 0.8);
  }

  .tpl-item-content {
    flex: 1;
    display: flex;
    flex-direction: column;
    gap: 0.25rem;
    min-width: 0;
  }

  .tpl-item-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 0.5rem;
    flex-wrap: wrap;
  }

  .tpl-item-badges {
    display: flex;
    align-items: center;
    gap: 0.5rem;
  }

  .badge--safe-sm {
    font-size: 0.65rem;
    padding: 0.1rem 0.35rem;
    border-radius: 3px;
    background: #082f49;
    color: #38bdf8;
    border: 1px solid rgba(56, 189, 248, 0.4);
    font-weight: 600;
  }

  .cursor-pointer {
    cursor: pointer;
  }

  .tpl-name {
    font-weight: 600;
    color: #f1f5f9;
  }

  .tpl-desc {
    font-size: 0.8rem;
    color: #94a3b8;
    margin: 0;
  }

  .template-variables-box {
    background: #182234;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 1rem 1.25rem;
  }

  .vars-box-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 0.85rem;
  }

  .vars-title {
    font-size: 0.95rem;
    font-weight: 600;
    color: #f1f5f9;
    margin: 0;
    display: flex;
    align-items: center;
    gap: 0.5rem;
  }

  .vars-title-hint {
    font-size: 0.85rem;
    font-weight: 400;
    color: #38bdf8;
  }

  .vars-empty-state {
    padding: 1rem 0.5rem;
    color: #94a3b8;
    font-size: 0.85rem;
    text-align: center;
  }

  .vars-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
    gap: 1rem;
  }

  .preview-box {
    background: #090d16;
    border: 1px solid #1e293b;
    border-radius: 4px;
    overflow: hidden;
  }

  .preview-header {
    background: #182234;
    padding: 0.4rem 0.75rem;
    font-size: 0.8rem;
    display: flex;
    justify-content: space-between;
    align-items: center;
    color: #94a3b8;
  }

  .preview-code {
    margin: 0;
    padding: 0.75rem;
    font-family: monospace;
    font-size: 0.8rem;
    color: #38bdf8;
    overflow-x: auto;
  }

  .progress-container {
    display: flex;
    align-items: center;
    gap: 1rem;
  }

  .progress-bar-bg {
    flex: 1;
    height: 12px;
    background: #1e293b;
    border-radius: 6px;
    overflow: hidden;
  }

  .progress-bar-fill {
    height: 100%;
    background: #0284c7;
    transition: width 0.3s ease;
  }

  .progress-text {
    font-size: 0.85rem;
    font-weight: 700;
    color: #38bdf8;
  }

  .step-footer {
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 0.75rem;
    border-top: 1px solid #1e293b;
    padding-top: 1rem;
  }

  .btn {
    display: inline-flex;
    align-items: center;
    gap: 0.5rem;
    padding: 0.5rem 1rem;
    font-size: 0.85rem;
    font-weight: 600;
    border-radius: 4px;
    cursor: pointer;
    border: 1px solid transparent;
  }

  .btn--sm {
    padding: 0.25rem 0.6rem;
    font-size: 0.75rem;
  }

  .btn--primary {
    background-color: #0369a1;
    color: #ffffff;
    border-color: #38bdf8;
  }

  .btn--primary:hover:not(:disabled) {
    background-color: #0369a1;
  }

  .btn--secondary {
    background-color: #1e293b;
    color: #cbd5e1;
    border-color: #475569;
  }

  .btn--secondary:hover:not(:disabled) {
    background-color: #334155;
  }

  .alert {
    padding: 0.75rem 1rem;
    border-radius: 4px;
    font-size: 0.85rem;
  }

  .alert--success {
    background-color: #052e16;
    border: 1px solid #16a34a;
    color: #4ade80;
  }

  .alert--error {
    background-color: #450a0a;
    border: 1px solid #dc2626;
    color: #fca5a5;
  }

  .header-nav-wrap {
    display: flex;
    align-items: center;
    gap: 1rem;
    flex-wrap: wrap;
  }

  .btn-manage-tpl {
    background: #083344;
    border: 1px solid #06b6d4;
    color: #22d3ee;
    padding: 0.5rem 1rem;
    border-radius: 6px;
    font-size: 0.85rem;
    font-weight: 700;
    cursor: pointer;
    font-family: monospace;
    transition: all 0.2s;
  }

  .btn-manage-tpl:hover {
    background: #0e7490;
    border-color: #22d3ee;
    color: #ffffff;
    transform: translateY(-1px);
  }

  .step-header-with-actions {
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 0.75rem;
    border-bottom: 1px solid #1e293b;
    padding-bottom: 0.75rem;
    margin-bottom: 0.75rem;
  }

  .tpl-action-buttons {
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem;
    align-items: center;
  }

  @media (max-width: 768px) {
    .bulk-view {
      padding: 0.75rem;
    }

    .wizard-step-card,
    .updates-container {
      padding: 0.85rem;
    }
  }

  .btn-primary-sm {
    background: #0369a1;
    color: #ffffff;
    border: none;
    padding: 0.35rem 0.75rem;
    border-radius: 4px;
    font-size: 0.8rem;
    font-weight: 700;
    cursor: pointer;
    font-family: monospace;
    transition: background-color 0.15s;
  }

  .btn-primary-sm:hover {
    background: #0369a1;
  }

  .btn-secondary-sm {
    background: #1e293b;
    color: #cbd5e1;
    border: 1px solid #475569;
    padding: 0.35rem 0.75rem;
    border-radius: 4px;
    font-size: 0.8rem;
    cursor: pointer;
    font-family: monospace;
    transition: background-color 0.15s;
  }

  .btn-secondary-sm:hover {
    background: #334155;
    color: #fff;
  }

  .btn-danger-sm {
    background: #450a0a;
    color: #fca5a5;
    border: 1px solid #dc2626;
    padding: 0.35rem 0.75rem;
    border-radius: 4px;
    font-size: 0.8rem;
    cursor: pointer;
    font-family: monospace;
    transition: all 0.15s;
  }

  .btn-danger-sm:hover {
    background: #991b1b;
    border-color: #ef4444;
    color: #ffffff;
  }
</style>
