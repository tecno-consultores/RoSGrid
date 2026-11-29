<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
  import { http, extractApiErrorMessage } from '@/api/httpClient';
  import { useAuthStore } from '@/stores/useAuthStore';
  import { useI18n } from '@/composables/useI18n';
  import type { TenantFeatureFlags } from '@/types';

  const authStore = useAuthStore();
  const { t } = useI18n();

  const emit = defineEmits<{
    (e: 'completed'): void;
    (e: 'close'): void;
  }>();

  const isSuperAdmin = computed(() => authStore.currentRole === 'SUPERADMIN_GLOBAL');

  type Archetype = 'CORPORATE' | 'ISP' | 'CUSTOM';
  const selectedArchetype = ref<Archetype>('CORPORATE');
  const saving = ref(false);
  const errorMessage = ref('');

  // Formulario reactivo de feature flags (19 flags booleanos oficiales Spec 45 DAG)
  const form = ref<TenantFeatureFlags>({
    isp_module_enabled: false,
    bgp_looking_glass_enabled: false,
    sfp_ddm_telemetry_enabled: false,
    ipfix_analytics_enabled: false,
    enforce_maker_checker: true,
    auto_safemode_enforced: true,
    ai_mcp_integration_enabled: true,
    nightly_backups_enabled: true,
    outbound_webhooks_enabled: true,
    config_drift_monitoring_enabled: true,
    cis_audit_enabled: true,
    sdwan_orchestrator_enabled: true,
    capsman_wifi_enabled: true,
    sla_tracker_enabled: false,
    mass_outage_threshold: 3,
    default_locale: 'es',
    l2_topology_enabled: true,
    syslog_collector_enabled: true,
    cve_scanner_enabled: true,
    prometheus_fleet_exporter_enabled: true,
    rogue_dhcp_enabled: true,
    onboarding_completed: true,
  });

  const tenantOpsForm = ref({
    onboarding_completed: true,
    cpu_warning_threshold_pct: authStore.tenantFeatures?.cpu_warning_threshold_pct ?? 75,
    cpu_critical_threshold_pct: authStore.tenantFeatures?.cpu_critical_threshold_pct ?? 90,
    cpu_sustained_cycles: authStore.tenantFeatures?.cpu_sustained_cycles ?? 3,
    hq_latitude:
      authStore.tenantFeatures?.hq_latitude != null
        ? authStore.tenantFeatures.hq_latitude
        : 10.4806,
    hq_longitude:
      authStore.tenantFeatures?.hq_longitude != null
        ? authStore.tenantFeatures.hq_longitude
        : -66.9036,
    default_locale: authStore.tenantFeatures?.default_locale || 'es',
  });

  function handleDismiss() {
    if (!saving.value) {
      emit('close');
    }
  }

  function onWindowKeydown(e: KeyboardEvent) {
    if (e.key === 'Escape') {
      handleDismiss();
    }
  }

  onMounted(() => {
    if (typeof window !== 'undefined') {
      window.addEventListener('keydown', onWindowKeydown);
    }
  });

  onBeforeUnmount(() => {
    if (typeof window !== 'undefined') {
      window.removeEventListener('keydown', onWindowKeydown);
    }
  });

  function selectArchetype(archetype: Archetype) {
    selectedArchetype.value = archetype;
    if (archetype === 'CORPORATE') {
      form.value.isp_module_enabled = false;
      form.value.bgp_looking_glass_enabled = false;
      form.value.sfp_ddm_telemetry_enabled = false;
      form.value.ipfix_analytics_enabled = false;
      form.value.config_drift_monitoring_enabled = true;
      form.value.cis_audit_enabled = true;
      form.value.rogue_dhcp_enabled = true;
      form.value.sdwan_orchestrator_enabled = true;
      form.value.capsman_wifi_enabled = true;
      form.value.sla_tracker_enabled = false;
      form.value.l2_topology_enabled = true;
      form.value.syslog_collector_enabled = true;
      form.value.cve_scanner_enabled = true;
      form.value.prometheus_fleet_exporter_enabled = true;
      form.value.nightly_backups_enabled = true;
      form.value.outbound_webhooks_enabled = true;
      form.value.ai_mcp_integration_enabled = true;
      form.value.auto_safemode_enforced = true;
      form.value.enforce_maker_checker = true;
    } else if (archetype === 'ISP') {
      form.value.isp_module_enabled = true;
      form.value.bgp_looking_glass_enabled = true;
      form.value.sfp_ddm_telemetry_enabled = true;
      form.value.ipfix_analytics_enabled = true;
      form.value.config_drift_monitoring_enabled = true;
      form.value.cis_audit_enabled = true;
      form.value.rogue_dhcp_enabled = true;
      form.value.sdwan_orchestrator_enabled = true;
      form.value.capsman_wifi_enabled = false;
      form.value.sla_tracker_enabled = true;
      form.value.l2_topology_enabled = true;
      form.value.syslog_collector_enabled = true;
      form.value.cve_scanner_enabled = true;
      form.value.prometheus_fleet_exporter_enabled = true;
      form.value.nightly_backups_enabled = true;
      form.value.outbound_webhooks_enabled = true;
      form.value.ai_mcp_integration_enabled = true;
      form.value.auto_safemode_enforced = true;
      form.value.enforce_maker_checker = false;
    }
  }

  watch(
    () => form.value.isp_module_enabled,
    (ispEnabled) => {
      if (!ispEnabled) {
        form.value.bgp_looking_glass_enabled = false;
        form.value.sla_tracker_enabled = false;
      }
    },
  );

  const tenantName = computed(
    () => authStore.user?.tenant_slug || t('onboarding.default_tenant', 'Tenant Principal'),
  );

  const selectedArchetypeLabel = computed(() => {
    if (selectedArchetype.value === 'CORPORATE') {
      return t('onboarding.arch_corporate_short', 'Corporativo');
    }
    if (selectedArchetype.value === 'ISP') {
      return t('onboarding.arch_isp_short', 'ISP');
    }
    return t('onboarding.arch_custom_short', 'Personalizado');
  });

  async function handleCompleteOnboarding() {
    const tid = authStore.user?.tenant_id;
    if (!tid) return;

    saving.value = true;
    errorMessage.value = '';

    try {
      const opsPayload: Partial<TenantFeatureFlags> = {
        onboarding_completed: Boolean(tenantOpsForm.value.onboarding_completed),
        cpu_warning_threshold_pct: Number(tenantOpsForm.value.cpu_warning_threshold_pct),
        cpu_critical_threshold_pct: Number(tenantOpsForm.value.cpu_critical_threshold_pct),
        cpu_sustained_cycles: Number(tenantOpsForm.value.cpu_sustained_cycles),
        hq_latitude:
          tenantOpsForm.value.hq_latitude != null ? Number(tenantOpsForm.value.hq_latitude) : null,
        hq_longitude:
          tenantOpsForm.value.hq_longitude != null
            ? Number(tenantOpsForm.value.hq_longitude)
            : null,
        default_locale: tenantOpsForm.value.default_locale === 'en' ? 'en' : 'es',
      };

      const payload: Partial<TenantFeatureFlags> = isSuperAdmin.value
        ? {
            ...form.value,
            ...opsPayload,
            bgp_looking_glass_enabled: form.value.isp_module_enabled
              ? form.value.bgp_looking_glass_enabled
              : false,
            sla_tracker_enabled: form.value.isp_module_enabled
              ? form.value.sla_tracker_enabled
              : false,
            onboarding_completed: true,
          }
        : {
            ...opsPayload,
            onboarding_completed: true,
          };

      const res = await http.patch<TenantFeatureFlags>(`/api/v1/tenants/${tid}/features`, payload);
      authStore.updateTenantFeatures(res.data || payload);
      emit('completed');
    } catch (rawErr: unknown) {
      console.error('Error completando onboarding:', rawErr);
      errorMessage.value = extractApiErrorMessage(
        rawErr,
        t('onboarding.err_persist', 'Error al persistir la configuración inicial del tenant.'),
      );
    } finally {
      saving.value = false;
    }
  }
</script>

<template>
  <div
    class="onboarding-backdrop"
    role="dialog"
    aria-modal="true"
    aria-labelledby="onboarding-modal-title"
    tabindex="-1"
    @keydown.esc="handleDismiss"
  >
    <div class="onboarding-card">
      <header class="onboarding-header">
        <div class="header-icon-wrap">
          <span class="header-icon" aria-hidden="true">🌐</span>
        </div>
        <div>
          <h2 id="onboarding-modal-title" class="onboarding-title">
            {{ t('onboarding.title', 'Configuración Inicial de Despliegue — RoSGrid') }}
          </h2>
          <p class="onboarding-subtitle">
            {{
              t(
                'onboarding.subtitle_prefix',
                'Bienvenido, Administrador. Configura los módulos y políticas operativas activas para',
              )
            }}
            <strong>{{ tenantName }}</strong
            >.
          </p>
        </div>
      </header>

      <div class="onboarding-body">
        <div v-if="errorMessage" class="onboarding-alert-error" role="alert">
          <span>⚠️</span>
          <span>{{ errorMessage }}</span>
        </div>

        <section v-if="isSuperAdmin" class="archetype-section">
          <h3 class="section-title">
            {{ t('onboarding.step1_title', '1. Selecciona el Tipo de Operación de tu Red') }}
          </h3>
          <div
            class="archetype-grid"
            role="radiogroup"
            :aria-label="t('onboarding.archetype_group_aria', 'Arquetipo de red')"
          >
            <!-- Corporación -->
            <button
              type="button"
              class="archetype-card"
              :class="{ 'is-selected': selectedArchetype === 'CORPORATE' }"
              role="radio"
              :aria-checked="selectedArchetype === 'CORPORATE'"
              @click="selectArchetype('CORPORATE')"
            >
              <div class="archetype-badge">
                {{ t('onboarding.badge_recommended', 'Recomendado') }}
              </div>
              <span class="archetype-emoji" aria-hidden="true">🏢</span>
              <strong class="archetype-name">{{
                t('onboarding.corp_name', 'Corporativo / Empresa')
              }}</strong>
              <p class="archetype-desc">
                {{
                  t(
                    'onboarding.corp_desc',
                    'Ideal para sucursales, campus y oficinas. Optimizado para seguridad de control plane, Wi-Fi CAPsMAN, túneles SD-WAN, auditoría WORM y Drift.',
                  )
                }}
              </p>
              <ul class="feature-bullets">
                <li>{{ t('onboarding.corp_b1', '✓ CIS Hardening & WORM') }}</li>
                <li>{{ t('onboarding.corp_b2', '✓ Config Drift & Baselines') }}</li>
                <li>{{ t('onboarding.corp_b3', '✓ Wi-Fi CAPsMAN & SD-WAN') }}</li>
                <li>{{ t('onboarding.corp_b4', '✓ Matriz de CVEs en Flota') }}</li>
              </ul>
            </button>

            <!-- ISP -->
            <button
              type="button"
              class="archetype-card"
              :class="{ 'is-selected': selectedArchetype === 'ISP' }"
              role="radio"
              :aria-checked="selectedArchetype === 'ISP'"
              @click="selectArchetype('ISP')"
            >
              <div class="archetype-badge">
                {{ t('onboarding.badge_providers', 'Proveedores') }}
              </div>
              <span class="archetype-emoji" aria-hidden="true">🌐</span>
              <strong class="archetype-name">{{
                t('onboarding.isp_name', 'Proveedor ISP / WISP')
              }}</strong>
              <p class="archetype-desc">
                {{
                  t(
                    'onboarding.isp_desc',
                    'Optimizado para distribución de ancho de banda masivo, gestión de clientes, Looking Glass BGP, telemetría óptica SFP DDM y analítica IPFIX.',
                  )
                }}
              </p>
              <ul class="feature-bullets">
                <li>{{ t('onboarding.isp_b1', '✓ Gestión de Clientes ISP & Planes') }}</li>
                <li>{{ t('onboarding.isp_b2', '✓ BGP Looking Glass & Prefix Limits') }}</li>
                <li>{{ t('onboarding.isp_b3', '✓ Telemetría Óptica SFP DDM') }}</li>
                <li>{{ t('onboarding.isp_b4', '✓ Analítica de Flujo IPFIX') }}</li>
              </ul>
            </button>

            <!-- Personalizado -->
            <button
              type="button"
              class="archetype-card"
              :class="{ 'is-selected': selectedArchetype === 'CUSTOM' }"
              role="radio"
              :aria-checked="selectedArchetype === 'CUSTOM'"
              @click="selectArchetype('CUSTOM')"
            >
              <span class="archetype-emoji" aria-hidden="true">⚙️</span>
              <strong class="archetype-name">{{
                t('onboarding.custom_name', 'Personalizado')
              }}</strong>
              <p class="archetype-desc">
                {{
                  t(
                    'onboarding.custom_desc',
                    'Configura manualmente cada módulo y feature flag de la plataforma para adaptar exactamente el ecosistema a requerimientos específicos.',
                  )
                }}
              </p>
              <ul class="feature-bullets">
                <li>{{ t('onboarding.custom_b1', '✓ Ajuste fino de 19 módulos') }}</li>
                <li>{{ t('onboarding.custom_b2', '✓ Configuración de Gobernanza') }}</li>
                <li>{{ t('onboarding.custom_b3', '✓ Safe Mode & Maker-Checker') }}</li>
                <li>{{ t('onboarding.custom_b4', '✓ Monitoreo y Telemetría') }}</li>
              </ul>
            </button>
          </div>
        </section>

        <!-- Detalle de Feature Flags (exclusivo SUPERADMIN_GLOBAL) -->
        <section v-if="isSuperAdmin && selectedArchetype === 'CUSTOM'" class="custom-flags-section">
          <h3 class="section-title">
            {{ t('onboarding.step2_title', '2. Personalización Fina de Feature Flags') }}
          </h3>
          <div class="flags-grid">
            <label class="flag-item">
              <input v-model="form.isp_module_enabled" type="checkbox" class="tactical-checkbox" />
              <div>
                <strong>{{
                  t('onboarding.flag_isp_title', 'Módulo de Clientes ISP & Suscripciones')
                }}</strong>
                <small>{{
                  t(
                    'onboarding.flag_isp_desc',
                    'Habilita la administración de abonados y planes de velocidad',
                  )
                }}</small>
              </div>
            </label>

            <label class="flag-item">
              <input
                v-model="form.bgp_looking_glass_enabled"
                type="checkbox"
                class="tactical-checkbox"
                :disabled="!form.isp_module_enabled"
              />
              <div>
                <strong>{{ t('onboarding.flag_bgp_title', 'BGP Looking Glass') }}</strong>
                <small>{{
                  t('onboarding.flag_bgp_desc', 'Consultas en vivo de tablas BGP y estado de peers')
                }}</small>
              </div>
            </label>

            <label class="flag-item">
              <input
                v-model="form.sfp_ddm_telemetry_enabled"
                type="checkbox"
                class="tactical-checkbox"
              />
              <div>
                <strong>{{ t('onboarding.flag_sfp_title', 'Telemetría Óptica SFP DDM') }}</strong>
                <small>{{
                  t('onboarding.flag_sfp_desc', 'Monitoreo de potencia óptica Rx/Tx y temperatura')
                }}</small>
              </div>
            </label>

            <label class="flag-item">
              <input
                v-model="form.ipfix_analytics_enabled"
                type="checkbox"
                class="tactical-checkbox"
              />
              <div>
                <strong>{{ t('onboarding.flag_ipfix_title', 'Analítica IPFIX / NetFlow') }}</strong>
                <small>{{
                  t(
                    'onboarding.flag_ipfix_desc',
                    'Recopilación y visualización de flujos de tráfico L3/L4',
                  )
                }}</small>
              </div>
            </label>

            <label class="flag-item">
              <input v-model="form.cis_audit_enabled" type="checkbox" class="tactical-checkbox" />
              <div>
                <strong>{{ t('onboarding.flag_cis_title', 'Auditoría CIS Hardening') }}</strong>
                <small>{{
                  t(
                    'onboarding.flag_cis_desc',
                    'Escaneo y auto-endurecimiento de directivas CIS en routers',
                  )
                }}</small>
              </div>
            </label>

            <label class="flag-item">
              <input
                v-model="form.config_drift_monitoring_enabled"
                type="checkbox"
                class="tactical-checkbox"
              />
              <div>
                <strong>{{ t('onboarding.flag_drift_title', 'Monitoreo de Config Drift') }}</strong>
                <small>{{
                  t(
                    'onboarding.flag_drift_desc',
                    'Detección de desvíos contra plantillas homologadas Golden',
                  )
                }}</small>
              </div>
            </label>

            <label class="flag-item">
              <input
                v-model="form.sdwan_orchestrator_enabled"
                type="checkbox"
                class="tactical-checkbox"
              />
              <div>
                <strong>{{
                  t('onboarding.flag_sdwan_title', 'Orquestador SD-WAN WireGuard')
                }}</strong>
                <small>{{
                  t(
                    'onboarding.flag_sdwan_desc',
                    'Topologías Hub-and-Spoke automáticas y túneles cifrados',
                  )
                }}</small>
              </div>
            </label>

            <label class="flag-item">
              <input
                v-model="form.capsman_wifi_enabled"
                type="checkbox"
                class="tactical-checkbox"
              />
              <div>
                <strong>{{ t('onboarding.flag_wifi_title', 'Gestor Wi-Fi CAPsMAN') }}</strong>
                <small>{{
                  t(
                    'onboarding.flag_wifi_desc',
                    'Aprovisionamiento de SSIDs centralizado y monitoreo de APs',
                  )
                }}</small>
              </div>
            </label>

            <label class="flag-item">
              <input v-model="form.rogue_dhcp_enabled" type="checkbox" class="tactical-checkbox" />
              <div>
                <strong>{{
                  t('tenants_mgmt.feature_flags_grid.f_rogue_label', 'Rogue DHCP & DHCP Snooping')
                }}</strong>
                <small>{{
                  t(
                    'tenants_mgmt.feature_flags_grid.f_rogue_desc',
                    'Inspección de DHCP Snooping en bridges L2 y aislamiento de puertos intrusos.',
                  )
                }}</small>
              </div>
            </label>

            <label class="flag-item">
              <input
                v-model="form.sla_tracker_enabled"
                type="checkbox"
                class="tactical-checkbox"
                :disabled="!form.isp_module_enabled"
              />
              <div>
                <strong>{{
                  t(
                    'tenants_mgmt.feature_flags_grid.f_sla_label',
                    'Sondas SLA para Enlaces Dedicados',
                  )
                }}</strong>
                <small>{{
                  t(
                    'tenants_mgmt.feature_flags_grid.f_sla_desc',
                    'Sondeos de latencia, jitter RFC 3550 y reportes auditables para penalizaciones de carrier.',
                  )
                }}</small>
              </div>
            </label>

            <label class="flag-item">
              <input v-model="form.l2_topology_enabled" type="checkbox" class="tactical-checkbox" />
              <div>
                <strong>{{
                  t('tenants_mgmt.feature_flags_grid.f_l2_label', 'Topología L2 (MNDP / LLDP)')
                }}</strong>
                <small>{{
                  t(
                    'tenants_mgmt.feature_flags_grid.f_l2_desc',
                    'Descubrimiento continuo de adyacencias y renderizado dinámico en Canvas 2D.',
                  )
                }}</small>
              </div>
            </label>

            <label class="flag-item">
              <input
                v-model="form.syslog_collector_enabled"
                type="checkbox"
                class="tactical-checkbox"
              />
              <div>
                <strong>{{
                  t('tenants_mgmt.feature_flags_grid.f_syslog_label', 'Colector Syslog UDP en Vivo')
                }}</strong>
                <small>{{
                  t(
                    'tenants_mgmt.feature_flags_grid.f_syslog_desc',
                    'Recepción y correlación en tiempo real de datagramas UDP 514/5514 con RingBuffer en KeyDB.',
                  )
                }}</small>
              </div>
            </label>

            <label class="flag-item">
              <input v-model="form.cve_scanner_enabled" type="checkbox" class="tactical-checkbox" />
              <div>
                <strong>{{
                  t('tenants_mgmt.feature_flags_grid.f_cve_label', 'Matriz de Vulnerabilidades CVE')
                }}</strong>
                <small>{{
                  t(
                    'tenants_mgmt.feature_flags_grid.f_cve_desc',
                    'Cruce local semver de versiones de RouterOS contra base de vulnerabilidades.',
                  )
                }}</small>
              </div>
            </label>

            <label class="flag-item">
              <input
                v-model="form.prometheus_fleet_exporter_enabled"
                type="checkbox"
                class="tactical-checkbox"
              />
              <div>
                <strong>{{
                  t(
                    'tenants_mgmt.feature_flags_grid.f_prom_label',
                    'Exportador Prometheus de Flota',
                  )
                }}</strong>
                <small>{{
                  t(
                    'tenants_mgmt.feature_flags_grid.f_prom_desc',
                    'Exposición de métricas agregadas en /api/v1/metrics/fleet para Grafana corporativo.',
                  )
                }}</small>
              </div>
            </label>

            <label class="flag-item">
              <input
                v-model="form.nightly_backups_enabled"
                type="checkbox"
                class="tactical-checkbox"
              />
              <div>
                <strong>{{
                  t('tenants_mgmt.feature_flags_grid.f_backups_label', 'Respaldos Automáticos WORM')
                }}</strong>
                <small>{{
                  t(
                    'tenants_mgmt.feature_flags_grid.f_backups_desc',
                    'Snapshots .rsc cifrados con AES-256-GCM y versionado Git de diferencias de config.',
                  )
                }}</small>
              </div>
            </label>

            <label class="flag-item">
              <input
                v-model="form.outbound_webhooks_enabled"
                type="checkbox"
                class="tactical-checkbox"
              />
              <div>
                <strong>{{
                  t(
                    'tenants_mgmt.feature_flags_grid.f_webhooks_label',
                    'Webhooks Salientes Firmados',
                  )
                }}</strong>
                <small>{{
                  t(
                    'tenants_mgmt.feature_flags_grid.f_webhooks_desc',
                    'Despacho de eventos de red hacia sistemas externos con firma HMAC-SHA256.',
                  )
                }}</small>
              </div>
            </label>

            <label class="flag-item">
              <input
                v-model="form.ai_mcp_integration_enabled"
                type="checkbox"
                class="tactical-checkbox"
              />
              <div>
                <strong>{{
                  t('tenants_mgmt.feature_flags_grid.f_mcp_label', 'Servidor MCP para Agentes IA')
                }}</strong>
                <small>{{
                  t(
                    'tenants_mgmt.feature_flags_grid.f_mcp_desc',
                    'Acceso a herramientas semánticas de diagnóstico para agentes Hermes y Claude.',
                  )
                }}</small>
              </div>
            </label>

            <label class="flag-item">
              <input
                v-model="form.enforce_maker_checker"
                type="checkbox"
                class="tactical-checkbox"
              />
              <div>
                <strong>{{
                  t('onboarding.flag_mc_title', 'Gobernanza Maker-Checker (4 Ojos)')
                }}</strong>
                <small>{{
                  t(
                    'onboarding.flag_mc_desc',
                    'Requiere aprobación de segundo operador para comandos críticos',
                  )
                }}</small>
              </div>
            </label>

            <label class="flag-item">
              <input
                v-model="form.auto_safemode_enforced"
                type="checkbox"
                class="tactical-checkbox"
              />
              <div>
                <strong>{{
                  t('onboarding.flag_sm_title', 'Safe Mode Automático (60 segundos)')
                }}</strong>
                <small>{{
                  t(
                    'onboarding.flag_sm_desc',
                    'Protección contra cortes de conectividad accidental',
                  )
                }}</small>
              </div>
            </label>
          </div>
        </section>

        <!-- Parámetros operativos autorizados para TENANT_ADMIN (y SUPERADMIN_GLOBAL) -->
        <section class="tenant-ops-section">
          <h3 class="section-title">
            {{
              t(
                'onboarding.tenant_ops_title',
                'Parámetros Operativos del Tenant (CPU, Sede GPS y Regional)',
              )
            }}
          </h3>
          <div class="flags-grid">
            <label class="ops-field">
              <span>{{ t('onboarding.cpu_warn_label', 'Umbral CPU Warning (%)') }}</span>
              <input
                id="onb-cpu-warn"
                v-model.number="tenantOpsForm.cpu_warning_threshold_pct"
                type="number"
                min="30"
                max="98"
                class="ops-input"
              />
            </label>
            <label class="ops-field">
              <span>{{ t('onboarding.cpu_crit_label', 'Umbral CPU Crítico (%)') }}</span>
              <input
                id="onb-cpu-crit"
                v-model.number="tenantOpsForm.cpu_critical_threshold_pct"
                type="number"
                min="31"
                max="99"
                class="ops-input"
              />
            </label>
            <label class="ops-field">
              <span>{{ t('onboarding.cpu_cycles_label', 'Ciclos Sostenidos CPU') }}</span>
              <input
                id="onb-cpu-cycles"
                v-model.number="tenantOpsForm.cpu_sustained_cycles"
                type="number"
                min="1"
                max="20"
                class="ops-input"
              />
            </label>
            <label class="ops-field">
              <span>{{ t('onboarding.default_locale_label', 'Idioma Base del Tenant') }}</span>
              <select
                id="onb-default-locale"
                v-model="tenantOpsForm.default_locale"
                class="ops-input"
              >
                <option value="es">Español (es)</option>
                <option value="en">English (en)</option>
              </select>
            </label>
            <label class="ops-field">
              <span>{{ t('onboarding.hq_lat_label', 'Latitud Sede Principal (HQ)') }}</span>
              <input
                id="onb-hq-lat"
                v-model.number="tenantOpsForm.hq_latitude"
                type="number"
                step="0.000001"
                min="-90"
                max="90"
                class="ops-input"
              />
            </label>
            <label class="ops-field">
              <span>{{ t('onboarding.hq_lng_label', 'Longitud Sede Principal (HQ)') }}</span>
              <input
                id="onb-hq-lng"
                v-model.number="tenantOpsForm.hq_longitude"
                type="number"
                step="0.000001"
                min="-180"
                max="180"
                class="ops-input"
              />
            </label>
          </div>
          <label class="flag-item onboarding-complete-check">
            <input
              id="onb-completed-checkbox"
              v-model="tenantOpsForm.onboarding_completed"
              type="checkbox"
              class="tactical-checkbox"
            />
            <div>
              <strong>{{
                t('onboarding.confirm_completed_label', 'Marcar onboarding inicial como completado')
              }}</strong>
            </div>
          </label>
        </section>
      </div>

      <footer class="onboarding-footer">
        <div class="footer-note text-subtle text-xs">
          {{
            t(
              'onboarding.footer_note_prefix',
              'Podrás modificar estas configuraciones posteriormente desde',
            )
          }}
          <em>{{ t('onboarding.footer_note_path', 'Administración → Tenants') }}</em
          >.
        </div>
        <button
          id="btn-confirm-onboarding"
          type="button"
          class="onboarding-submit-btn"
          :disabled="saving"
          @click="handleCompleteOnboarding"
        >
          <span v-if="saving">{{
            t('onboarding.applying_btn', '⏳ Aplicando configuración...')
          }}</span>
          <span v-else-if="isSuperAdmin"
            >🚀 {{ t('onboarding.start_with_profile', { profile: selectedArchetypeLabel }) }}</span
          >
          <span v-else>{{ t('onboarding.save_tenant_ops', 'Guardar Parámetros Operativos') }}</span>
        </button>
      </footer>
    </div>
  </div>
</template>

<style scoped>
  .onboarding-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(2, 5, 11, 0.88);
    backdrop-filter: blur(8px);
    z-index: 9999;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 1.5rem;
    animation: fadeIn 0.25s ease-out;
  }

  .onboarding-card {
    background: #080f1d;
    border: 1px solid #1a2a40;
    box-shadow:
      0 20px 50px rgba(0, 0, 0, 0.7),
      0 0 30px rgba(0, 229, 255, 0.1);
    border-radius: 12px;
    width: 100%;
    max-width: 920px;
    max-height: 92vh;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }

  .onboarding-header {
    display: flex;
    align-items: center;
    gap: 1.25rem;
    padding: 1.5rem 2rem;
    background: var(--rg-bg-elevated, #050a14);
    border-bottom: 1px solid var(--rg-border, #1a2a40);
  }

  .header-icon-wrap {
    width: 52px;
    height: 52px;
    background: rgba(0, 229, 255, 0.1);
    border: 1px solid rgba(0, 229, 255, 0.3);
    border-radius: 10px;
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
  }

  .header-icon {
    font-size: 1.75rem;
  }

  .onboarding-title {
    font-size: 1.25rem;
    font-weight: 700;
    color: #e2e8f0;
    margin: 0;
  }

  .onboarding-subtitle {
    font-size: 0.85rem;
    color: #94a3b8;
    margin: 0.25rem 0 0 0;
  }

  .onboarding-subtitle strong {
    color: #00e5ff;
  }

  .onboarding-body {
    padding: 1.75rem 2rem;
    overflow-y: auto;
    flex: 1;
  }

  .onboarding-alert-error {
    background: rgba(239, 68, 68, 0.15);
    border: 1px solid #ef4444;
    color: #fca5a5;
    padding: 0.75rem 1rem;
    border-radius: 6px;
    font-size: 0.85rem;
    display: flex;
    align-items: center;
    gap: 0.5rem;
    margin-bottom: 1.25rem;
  }

  .section-title {
    font-size: 0.95rem;
    font-weight: 700;
    color: #cbd5e1;
    margin: 0 0 1rem 0;
  }

  .archetype-grid {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 1rem;
    margin-bottom: 1.5rem;
  }

  .archetype-card {
    background: #04070e;
    border: 1px solid #1a2a40;
    border-radius: 8px;
    padding: 1.25rem;
    text-align: left;
    cursor: pointer;
    position: relative;
    display: flex;
    flex-direction: column;
    transition: all 0.2s ease;
  }

  .archetype-card:hover {
    border-color: #00e5ff;
    transform: translateY(-2px);
    background: #070e1b;
  }

  .archetype-card.is-selected {
    border-color: #00e5ff;
    background: rgba(0, 229, 255, 0.05);
    box-shadow: 0 0 15px rgba(0, 229, 255, 0.2);
  }

  .archetype-badge {
    position: absolute;
    top: 10px;
    right: 10px;
    font-size: 0.65rem;
    font-weight: 700;
    text-transform: uppercase;
    background: rgba(0, 229, 255, 0.15);
    color: #00e5ff;
    border: 1px solid rgba(0, 229, 255, 0.3);
    padding: 0.15rem 0.4rem;
    border-radius: 4px;
  }

  .archetype-emoji {
    font-size: 2rem;
    margin-bottom: 0.75rem;
  }

  .archetype-name {
    font-size: 0.95rem;
    color: #e2e8f0;
    margin-bottom: 0.4rem;
  }

  .archetype-desc {
    font-size: 0.75rem;
    color: #94a3b8;
    line-height: 1.35;
    margin-bottom: 0.75rem;
    flex: 1;
  }

  .feature-bullets {
    list-style: none;
    padding: 0;
    margin: 0;
    font-size: 0.75rem;
    color: #38bdf8;
    display: flex;
    flex-direction: column;
    gap: 0.25rem;
    border-top: 1px solid #1a2a40;
    padding-top: 0.6rem;
  }

  .custom-flags-section {
    background: #04070e;
    border: 1px solid #1a2a40;
    border-radius: 8px;
    padding: 1.25rem;
    margin-top: 1rem;
  }

  .flags-grid {
    display: grid;
    grid-template-columns: repeat(2, 1fr);
    gap: 0.75rem;
  }

  .flag-item {
    display: flex;
    align-items: flex-start;
    gap: 0.6rem;
    background: #080f1d;
    border: 1px solid #1a2a40;
    border-radius: 6px;
    padding: 0.6rem 0.75rem;
    cursor: pointer;
    font-size: 0.8rem;
  }

  .flag-item strong {
    display: block;
    color: #e2e8f0;
  }

  .flag-item small {
    display: block;
    color: #94a3b8;
    font-size: 0.7rem;
    line-height: 1.2;
    margin-top: 0.15rem;
  }

  .tactical-checkbox {
    width: 1.1rem;
    height: 1.1rem;
    cursor: pointer;
    accent-color: #00e5ff;
    margin-top: 0.1rem;
  }

  .tenant-ops-section {
    margin-top: 1.25rem;
  }

  .ops-field {
    display: flex;
    flex-direction: column;
    gap: 0.3rem;
    font-size: 0.8rem;
    color: #cbd5e1;
  }

  .ops-input {
    background: #050a14;
    border: 1px solid #1e293b;
    border-radius: 6px;
    color: #f8fafc;
    padding: 0.45rem 0.65rem;
    font-size: 0.85rem;
  }

  .onboarding-complete-check {
    margin-top: 0.75rem;
  }

  .onboarding-footer {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 1.25rem 2rem;
    background: #050a14;
    border-top: 1px solid #1a2a40;
  }

  .onboarding-submit-btn {
    background: #00e5ff;
    color: #04070e;
    font-weight: 700;
    font-size: 0.9rem;
    padding: 0.65rem 1.5rem;
    border: none;
    border-radius: 6px;
    cursor: pointer;
    transition: all 0.2s ease;
  }

  .onboarding-submit-btn:hover:not(:disabled) {
    background: #38bdf8;
    box-shadow: 0 0 15px rgba(0, 229, 255, 0.4);
  }

  .onboarding-submit-btn:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  @keyframes fadeIn {
    from {
      opacity: 0;
    }
    to {
      opacity: 1;
    }
  }

  @media (max-width: 768px) {
    .archetype-grid {
      grid-template-columns: 1fr;
    }
    .flags-grid {
      grid-template-columns: 1fr;
    }
    .onboarding-footer {
      flex-direction: column;
      gap: 1rem;
      align-items: stretch;
    }
    .onboarding-submit-btn {
      width: 100%;
    }
  }
</style>
