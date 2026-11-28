<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  /* eslint-disable security/detect-object-injection, sonarjs/no-duplicate-string */
  import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue';
  import { useI18n } from '@/composables/useI18n';
  import type { TenantFeatureFlags } from '@/types';

  const { t } = useI18n();

  const props = defineProps<{
    modelValue: TenantFeatureFlags;
    isSaving?: boolean;
    tenantName?: string;
  }>();

  const emit = defineEmits<{
    (e: 'update:modelValue', value: TenantFeatureFlags): void;
    (e: 'save'): void;
  }>();

  // Modal de Radio de Impacto (Blast Radius Shield)
  const isImpactModalOpen = ref(false);
  const pendingCriticalFlag = ref<keyof TenantFeatureFlags | null>(null);

  // Banner Informativo de Modo Contingencia (Hito 26.3)
  const isContingencyBannerVisible = ref(false);

  interface FeatureDefinition {
    key: keyof TenantFeatureFlags;
    label: string;
    description: string;
    icon: string;
    severity: 'LOW' | 'OPS' | 'CRITICAL';
    requires?: keyof TenantFeatureFlags;
    routePath?: string;
  }

  interface FeatureQuadrant {
    id: string;
    title: string;
    icon: string;
    features: FeatureDefinition[];
  }

  const quadrants = computed<FeatureQuadrant[]>(() => [
    {
      id: 'isp',
      title: t('tenants_mgmt.feature_flags_grid.q_isp_title'),
      icon: '🌐',
      features: [
        {
          key: 'isp_module_enabled',
          label: t('tenants_mgmt.feature_flags_grid.f_isp_label'),
          description: t('tenants_mgmt.feature_flags_grid.f_isp_desc'),
          icon: '📡',
          severity: 'OPS',
          routePath: '/subscribers/map',
        },
        {
          key: 'bgp_looking_glass_enabled',
          label: t('tenants_mgmt.feature_flags_grid.f_bgp_label'),
          description: t('tenants_mgmt.feature_flags_grid.f_bgp_desc'),
          icon: '🔍',
          severity: 'OPS',
          requires: 'isp_module_enabled',
        },
        {
          key: 'capsman_wifi_enabled',
          label: t('tenants_mgmt.feature_flags_grid.f_wifi_label'),
          description: t('tenants_mgmt.feature_flags_grid.f_wifi_desc'),
          icon: '📶',
          severity: 'OPS',
          routePath: '/enterprise/compliance?tab=wifi',
        },
        {
          key: 'sdwan_orchestrator_enabled',
          label: t('tenants_mgmt.feature_flags_grid.f_sdwan_label'),
          description: t('tenants_mgmt.feature_flags_grid.f_sdwan_desc'),
          icon: '🛡️',
          severity: 'OPS',
          routePath: '/enterprise/compliance?tab=sdwan',
        },
      ],
    },
    {
      id: 'security',
      title: t('tenants_mgmt.feature_flags_grid.q_security_title'),
      icon: '🛡️',
      features: [
        {
          key: 'cis_audit_enabled',
          label: t('tenants_mgmt.feature_flags_grid.f_cis_label'),
          description: t('tenants_mgmt.feature_flags_grid.f_cis_desc'),
          icon: '📜',
          severity: 'OPS',
          routePath: '/enterprise/compliance?tab=cis',
        },
        {
          key: 'config_drift_monitoring_enabled',
          label: t('tenants_mgmt.feature_flags_grid.f_drift_label'),
          description: t('tenants_mgmt.feature_flags_grid.f_drift_desc'),
          icon: '⚖️',
          severity: 'OPS',
          routePath: '/enterprise/compliance?tab=drift',
        },
        {
          key: 'rogue_dhcp_enabled',
          label: t('tenants_mgmt.feature_flags_grid.f_rogue_label'),
          description: t('tenants_mgmt.feature_flags_grid.f_rogue_desc'),
          icon: '🚨',
          severity: 'OPS',
          routePath: '/enterprise/compliance?tab=switching',
        },
        {
          key: 'enforce_maker_checker',
          label: t('tenants_mgmt.feature_flags_grid.f_mc_label'),
          description: t('tenants_mgmt.feature_flags_grid.f_mc_desc'),
          icon: '👥',
          severity: 'CRITICAL',
          routePath: '/approvals',
        },
        {
          key: 'auto_safemode_enforced',
          label: t('tenants_mgmt.feature_flags_grid.f_sm_label'),
          description: t('tenants_mgmt.feature_flags_grid.f_sm_desc'),
          icon: '🔒',
          severity: 'CRITICAL',
        },
      ],
    },
    {
      id: 'telemetry',
      title: t('tenants_mgmt.feature_flags_grid.q_telemetry_title'),
      icon: '📡',
      features: [
        {
          key: 'syslog_collector_enabled',
          label: t('tenants_mgmt.feature_flags_grid.f_syslog_label'),
          description: t('tenants_mgmt.feature_flags_grid.f_syslog_desc'),
          icon: '📟',
          severity: 'CRITICAL',
          routePath: '/inventory',
        },
        {
          key: 'sfp_ddm_telemetry_enabled',
          label: t('tenants_mgmt.feature_flags_grid.f_sfp_label'),
          description: t('tenants_mgmt.feature_flags_grid.f_sfp_desc'),
          icon: '💡',
          severity: 'LOW',
        },
        {
          key: 'prometheus_fleet_exporter_enabled',
          label: t('tenants_mgmt.feature_flags_grid.f_prom_label'),
          description: t('tenants_mgmt.feature_flags_grid.f_prom_desc'),
          icon: '📊',
          severity: 'LOW',
        },
        {
          key: 'ipfix_analytics_enabled',
          label: t('tenants_mgmt.feature_flags_grid.f_ipfix_label'),
          description: t('tenants_mgmt.feature_flags_grid.f_ipfix_desc'),
          icon: '📈',
          severity: 'OPS',
        },
        {
          key: 'cve_scanner_enabled',
          label: t('tenants_mgmt.feature_flags_grid.f_cve_label'),
          description: t('tenants_mgmt.feature_flags_grid.f_cve_desc'),
          icon: '🛡️',
          routePath: '/enterprise/compliance?tab=cves',
          severity: 'LOW',
        },
      ],
    },
    {
      id: 'automation',
      title: t('tenants_mgmt.feature_flags_grid.q_automation_title'),
      icon: '⚙️',
      features: [
        {
          key: 'l2_topology_enabled',
          label: t('tenants_mgmt.feature_flags_grid.f_l2_label'),
          description: t('tenants_mgmt.feature_flags_grid.f_l2_desc'),
          icon: '🗺️',
          severity: 'OPS',
          routePath: '/topology/l2',
        },
        {
          key: 'nightly_backups_enabled',
          label: t('tenants_mgmt.feature_flags_grid.f_backups_label'),
          description: t('tenants_mgmt.feature_flags_grid.f_backups_desc'),
          icon: '📦',
          severity: 'OPS',
          routePath: '/backups',
        },
        {
          key: 'sla_tracker_enabled',
          label: t('tenants_mgmt.feature_flags_grid.f_sla_label'),
          description: t('tenants_mgmt.feature_flags_grid.f_sla_desc'),
          icon: '⏱️',
          severity: 'OPS',
          routePath: '/enterprise/compliance?tab=sla',
          requires: 'isp_module_enabled',
        },
        {
          key: 'outbound_webhooks_enabled',
          label: t('tenants_mgmt.feature_flags_grid.f_webhooks_label'),
          description: t('tenants_mgmt.feature_flags_grid.f_webhooks_desc'),
          icon: '🔗',
          severity: 'OPS',
        },
        {
          key: 'ai_mcp_integration_enabled',
          label: t('tenants_mgmt.feature_flags_grid.f_mcp_label'),
          description: t('tenants_mgmt.feature_flags_grid.f_mcp_desc'),
          icon: '🤖',
          severity: 'OPS',
        },
      ],
    },
  ]);

  const pendingCriticalFeature = computed(() => {
    if (!pendingCriticalFlag.value) return null;
    for (const q of quadrants.value) {
      const found = q.features.find((f) => f.key === pendingCriticalFlag.value);
      if (found) return found;
    }
    return null;
  });

  const activeCount = computed(() => {
    const allKeys = quadrants.value.flatMap((q) => q.features.map((f) => f.key));
    return allKeys.filter((k) => props.modelValue[k] === true).length;
  });

  const totalCount = computed(() => {
    return quadrants.value.reduce((acc, q) => acc + q.features.length, 0);
  });

  function isEnabled(key: keyof TenantFeatureFlags): boolean {
    return Boolean(props.modelValue[key]);
  }

  // Grafo de Dependencias Activo (DAG Hard Lock - Hito 26.1):
  // Si isp_module_enabled se apaga, apagar en cascada bgp_looking_glass_enabled y sla_tracker_enabled
  watch(
    () => props.modelValue.isp_module_enabled,
    (ispEnabled) => {
      if (
        !ispEnabled &&
        (props.modelValue.bgp_looking_glass_enabled || props.modelValue.sla_tracker_enabled)
      ) {
        emit('update:modelValue', {
          ...props.modelValue,
          bgp_looking_glass_enabled: false,
          sla_tracker_enabled: false,
        });
      }
    },
  );

  function toggleFeature(feat: FeatureDefinition): void {
    // Si la feature requiere otra que no está activa, bloquear activación (Hard Lock)
    if (feat.requires && !isEnabled(feat.requires)) {
      return;
    }

    const current = isEnabled(feat.key);

    // Si se va a apagar una flag crítica, requerir confirmación
    if (current && feat.severity === 'CRITICAL') {
      pendingCriticalFlag.value = feat.key;
      isImpactModalOpen.value = true;
      return;
    }

    applyToggle(feat.key, !current);
  }

  function confirmDisableCritical(): void {
    if (pendingCriticalFlag.value) {
      applyToggle(pendingCriticalFlag.value, false);
    }
    isImpactModalOpen.value = false;
    pendingCriticalFlag.value = null;
  }

  function cancelDisableCritical(): void {
    isImpactModalOpen.value = false;
    pendingCriticalFlag.value = null;
  }

  function handleEscapeImpactModal(e: KeyboardEvent): void {
    if (e.key === 'Escape' && isImpactModalOpen.value) {
      cancelDisableCritical();
    }
  }

  onMounted(() => {
    if (typeof window !== 'undefined') {
      window.addEventListener('keydown', handleEscapeImpactModal);
    }
  });

  onBeforeUnmount(() => {
    if (typeof window !== 'undefined') {
      window.removeEventListener('keydown', handleEscapeImpactModal);
    }
  });

  function applyToggle(key: keyof TenantFeatureFlags, value: boolean): void {
    const updated = { ...props.modelValue, [key]: value };

    // Si se apaga una dependencia padre, apagar en cascada las dependientes
    if (!value) {
      for (const q of quadrants.value) {
        for (const f of q.features) {
          if (f.requires === key) {
            (updated as unknown as Record<keyof TenantFeatureFlags, boolean>)[f.key] = false;
          }
        }
      }
    }

    emit('update:modelValue', updated);
  }

  // Presets / Arquetipos en 1 Clic (Hito 26.3)
  function applyPreset(presetType: 'CORP' | 'ISP' | 'NOC' | 'ALL' | 'CONTINGENCY'): void {
    const current = { ...props.modelValue };

    if (presetType === 'CORP') {
      current.isp_module_enabled = false;
      current.bgp_looking_glass_enabled = false;
      current.sfp_ddm_telemetry_enabled = false;
      current.ipfix_analytics_enabled = false;
      current.capsman_wifi_enabled = false;
      current.cis_audit_enabled = true;
      current.auto_safemode_enforced = true;
      current.enforce_maker_checker = true;
      current.syslog_collector_enabled = true;
      current.l2_topology_enabled = true;
      current.nightly_backups_enabled = true;
      current.cve_scanner_enabled = true;
      current.prometheus_fleet_exporter_enabled = true;
      current.ai_mcp_integration_enabled = true;
      current.rogue_dhcp_enabled = true;
      current.sla_tracker_enabled = false; // Requiere ISP
    } else if (presetType === 'ISP') {
      current.isp_module_enabled = true;
      current.bgp_looking_glass_enabled = true;
      current.sfp_ddm_telemetry_enabled = true;
      current.ipfix_analytics_enabled = true;
      current.capsman_wifi_enabled = true;
      current.rogue_dhcp_enabled = true;
      current.syslog_collector_enabled = true;
      current.l2_topology_enabled = true;
      current.nightly_backups_enabled = true;
      current.outbound_webhooks_enabled = true;
      current.prometheus_fleet_exporter_enabled = true;
      current.cve_scanner_enabled = true;
      current.auto_safemode_enforced = true;
      current.ai_mcp_integration_enabled = true;
      current.sla_tracker_enabled = true;
    } else if (presetType === 'NOC') {
      // Mínimo operativo
      for (const q of quadrants.value) {
        for (const f of q.features) {
          (current as unknown as Record<keyof TenantFeatureFlags, boolean>)[f.key] = false;
        }
      }
      current.syslog_collector_enabled = true;
      current.l2_topology_enabled = true;
      current.nightly_backups_enabled = true;
      current.cve_scanner_enabled = true;
      current.prometheus_fleet_exporter_enabled = true;
    } else if (presetType === 'ALL') {
      for (const q of quadrants.value) {
        for (const f of q.features) {
          (current as unknown as Record<keyof TenantFeatureFlags, boolean>)[f.key] = true;
        }
      }
    } else if (presetType === 'CONTINGENCY') {
      // Modo Contingencia NOC / Bajo Consumo (Hito 26.3)
      current.syslog_collector_enabled = false;
      current.ipfix_analytics_enabled = false;
      current.prometheus_fleet_exporter_enabled = false;
      current.sfp_ddm_telemetry_enabled = false;
      current.config_drift_monitoring_enabled = false;
      current.sdwan_orchestrator_enabled = false;

      // Preservar núcleo y gobernanza
      current.isp_module_enabled = true;
      current.cis_audit_enabled = true;
      current.enforce_maker_checker = true;
      current.auto_safemode_enforced = true;
      current.l2_topology_enabled = true;
      current.nightly_backups_enabled = true;

      isContingencyBannerVisible.value = true;
    }

    emit('update:modelValue', current);
  }

  function updateNumericFlag(
    key: 'cpu_warning_threshold_pct' | 'cpu_critical_threshold_pct' | 'cpu_sustained_cycles',
    rawValue: string,
    min: number,
    max: number,
  ): void {
    const parsed = Number.parseInt(rawValue, 10);
    if (Number.isNaN(parsed)) return;
    const clamped = Math.max(min, Math.min(max, parsed));
    emit('update:modelValue', {
      ...props.modelValue,
      [key]: clamped,
    });
  }
</script>

<template>
  <div class="features-grid-container">
    <!-- Barra Superior Táctica de Métricas y Presets -->
    <div class="tactical-header-card">
      <div class="metrics-row">
        <div class="metric-pill">
          <span class="pill-label">{{ t('tenants_mgmt.feature_flags_grid.active_modules') }}</span>
          <span class="pill-value font-mono">{{ activeCount }} / {{ totalCount }}</span>
        </div>
        <div class="metric-pill">
          <span class="pill-label">{{ t('tenants_mgmt.feature_flags_grid.tenant_label') }}</span>
          <span class="pill-value font-mono">{{
            tenantName || t('tenants_mgmt.feature_flags_grid.tenant_current')
          }}</span>
        </div>
        <div class="actions-group">
          <button
            type="button"
            class="btn-save-features"
            :disabled="isSaving"
            @click="emit('save')"
          >
            {{ isSaving ? t('common.saving') : t('tenants_mgmt.feature_flags_grid.btn_save') }}
          </button>
        </div>
      </div>

      <!-- Selector de Arquetipos en 1 Clic -->
      <div class="presets-row">
        <span class="presets-title">{{ t('tenants_mgmt.feature_flags_grid.presets_title') }}</span>
        <div class="presets-buttons">
          <button type="button" class="btn-preset" @click="applyPreset('CORP')">
            {{ t('tenants_mgmt.feature_flags_grid.preset_corp') }}
          </button>
          <button type="button" class="btn-preset" @click="applyPreset('ISP')">
            {{ t('tenants_mgmt.feature_flags_grid.preset_isp') }}
          </button>
          <button type="button" class="btn-preset" @click="applyPreset('NOC')">
            {{ t('tenants_mgmt.feature_flags_grid.preset_noc') }}
          </button>
          <button type="button" class="btn-preset" @click="applyPreset('ALL')">
            {{ t('tenants_mgmt.feature_flags_grid.preset_all') }}
          </button>
          <button
            type="button"
            class="btn-preset btn-preset--contingency"
            @click="applyPreset('CONTINGENCY')"
          >
            {{ t('tenants_mgmt.feature_flags_grid.preset_contingency') }}
          </button>
        </div>
      </div>
      <!-- Umbrales Configurables de Alertas de CPU del Tenant -->
      <div class="cpu-thresholds-row">
        <span class="presets-title">{{
          t('tenants_mgmt.feature_flags_grid.cpu_thresholds_title', 'Umbrales CPU del Tenant:')
        }}</span>
        <div class="cpu-thresholds-inputs">
          <label class="cpu-field-label" for="tenant-cpu-warn">
            <span>{{ t('inventory.cpu_warning_label', 'Warning (%)') }}</span>
            <input
              id="tenant-cpu-warn"
              type="number"
              min="30"
              max="98"
              class="cpu-num-input font-mono"
              :value="props.modelValue.cpu_warning_threshold_pct ?? 75"
              @input="
                updateNumericFlag(
                  'cpu_warning_threshold_pct',
                  ($event.target as HTMLInputElement).value,
                  30,
                  98,
                )
              "
            />
          </label>
          <label class="cpu-field-label" for="tenant-cpu-crit">
            <span>{{ t('inventory.cpu_critical_label', 'Crítico (%)') }}</span>
            <input
              id="tenant-cpu-crit"
              type="number"
              min="31"
              max="99"
              class="cpu-num-input font-mono"
              :value="props.modelValue.cpu_critical_threshold_pct ?? 90"
              @input="
                updateNumericFlag(
                  'cpu_critical_threshold_pct',
                  ($event.target as HTMLInputElement).value,
                  31,
                  99,
                )
              "
            />
          </label>
          <label class="cpu-field-label" for="tenant-cpu-cycles">
            <span>{{ t('inventory.cpu_cycles_label', 'Ciclos (x30s)') }}</span>
            <input
              id="tenant-cpu-cycles"
              type="number"
              min="1"
              max="20"
              class="cpu-num-input font-mono"
              :value="props.modelValue.cpu_sustained_cycles ?? 4"
              @input="
                updateNumericFlag(
                  'cpu_sustained_cycles',
                  ($event.target as HTMLInputElement).value,
                  1,
                  20,
                )
              "
            />
          </label>
        </div>
      </div>
    </div>

    <!-- Banner Informativo de Modo Contingencia (Hito 26.3) -->
    <div v-if="isContingencyBannerVisible" class="contingency-banner" role="alert">
      <span class="contingency-icon" aria-hidden="true">⚠️</span>
      <span class="contingency-text">
        {{ t('tenants_mgmt.contingency_banner') }}
      </span>
      <button
        type="button"
        class="btn-close-contingency"
        :aria-label="t('tenants_mgmt.feature_flags_grid.aria_close_warning')"
        @click="isContingencyBannerVisible = false"
      >
        ✕
      </button>
    </div>

    <!-- 4 Cuadrantes de Dominio Táctico -->
    <div class="quadrants-grid">
      <section v-for="q in quadrants" :key="q.id" class="quadrant-card">
        <div class="quadrant-header">
          <span class="quadrant-icon">{{ q.icon }}</span>
          <h3 class="quadrant-title">{{ q.title }}</h3>
        </div>

        <div class="cards-list">
          <div
            v-for="feat in q.features"
            :key="feat.key"
            class="feature-item-card"
            :class="{
              'feature-item-card--active': isEnabled(feat.key),
              'feature-item-card--disabled': feat.requires && !isEnabled(feat.requires),
            }"
          >
            <div class="card-top">
              <span class="feat-icon">{{ feat.icon }}</span>
              <div class="feat-info">
                <span class="feat-label">{{ feat.label }}</span>
                <span class="feat-key font-mono">{{ feat.key }}</span>
              </div>
              <span
                class="severity-badge"
                :class="`severity-badge--${feat.severity.toLowerCase()}`"
              >
                {{
                  feat.severity === 'CRITICAL'
                    ? t('tenants_mgmt.feature_flags_grid.sev_critical')
                    : feat.severity === 'OPS'
                      ? t('tenants_mgmt.feature_flags_grid.sev_ops')
                      : t('tenants_mgmt.feature_flags_grid.sev_low')
                }}
              </span>
            </div>

            <p class="feat-desc">{{ feat.description }}</p>

            <!-- Alerta de Dependencia (DAG Hard Lock - Hito 26.1) -->
            <div
              v-if="feat.requires && !isEnabled(feat.requires)"
              class="dependency-alert"
              :title="
                feat.requires === 'isp_module_enabled'
                  ? t('tenants_mgmt.feature_flags_grid.requires_isp_title')
                  : t('tenants_mgmt.feature_flags_grid.requires_other_title', {
                      dep: feat.requires,
                    })
              "
            >
              {{ t('tenants_mgmt.feature_flags_grid.requires_prefix') }}
              <strong>{{
                feat.requires === 'isp_module_enabled'
                  ? t('tenants_mgmt.feature_flags_grid.isp_module_short')
                  : feat.requires
              }}</strong>
            </div>

            <div class="card-bottom">
              <router-link
                v-if="isEnabled(feat.key) && feat.routePath"
                :to="feat.routePath"
                class="context-link"
              >
                {{ t('tenants_mgmt.feature_flags_grid.go_to_module') }}
              </router-link>
              <span v-else class="context-placeholder"></span>

              <label
                class="switch-toggle"
                :class="{ 'switch-toggle--disabled': feat.requires && !isEnabled(feat.requires) }"
                :title="
                  feat.requires && !isEnabled(feat.requires)
                    ? t('tenants_mgmt.feature_flags_grid.switch_locked_title')
                    : t('tenants_mgmt.feature_flags_grid.switch_toggle_title', {
                        label: feat.label,
                      })
                "
              >
                <input
                  type="checkbox"
                  :checked="isEnabled(feat.key)"
                  :disabled="Boolean(feat.requires && !isEnabled(feat.requires))"
                  :aria-label="feat.label"
                  @change="toggleFeature(feat)"
                />
                <span class="slider"></span>
              </label>
            </div>
          </div>
        </div>
      </section>
    </div>

    <!-- Modal de Radio de Impacto (Blast Radius Shield) -->
    <div v-if="isImpactModalOpen" class="impact-modal-backdrop" @click.self="cancelDisableCritical">
      <div
        class="impact-modal-card"
        role="dialog"
        aria-modal="true"
        aria-labelledby="impact-modal-title"
      >
        <div class="impact-modal-header">
          <span class="impact-icon">⚠️</span>
          <h4 id="impact-modal-title" class="impact-title">
            {{ t('tenants_mgmt.feature_flags_grid.impact_title') }}
          </h4>
        </div>

        <p class="impact-text">
          {{ t('tenants_mgmt.feature_flags_grid.impact_text_prefix') }}
          <strong>{{ t('tenants_mgmt.feature_flags_grid.impact_text_bold') }}</strong
          >:
        </p>

        <div class="impact-target-box">
          <span class="target-title">{{ pendingCriticalFeature?.label }}</span>
          <span class="target-desc">{{ pendingCriticalFeature?.description }}</span>
        </div>

        <p class="impact-warning">
          {{ t('tenants_mgmt.feature_flags_grid.impact_warning') }}
        </p>

        <div class="impact-modal-actions">
          <button type="button" class="btn-cancel" @click="cancelDisableCritical">
            {{ t('common.cancel') }}
          </button>
          <button type="button" class="btn-confirm-danger" @click="confirmDisableCritical">
            {{ t('tenants_mgmt.feature_flags_grid.confirm_disable_btn') }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
  .features-grid-container {
    display: flex;
    flex-direction: column;
    gap: 16px;
  }

  /* Encabezado Táctico */
  .tactical-header-card {
    background: var(--rg-bg-surface, #0f172a);
    border: 1px solid var(--rg-border-panel, #1e293b);
    border-radius: 8px;
    padding: 14px 18px;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }

  .metrics-row {
    display: flex;
    align-items: center;
    gap: 16px;
    flex-wrap: wrap;
  }

  .metric-pill {
    display: flex;
    align-items: center;
    gap: 8px;
    background: rgba(15, 23, 42, 0.6);
    border: 1px solid rgba(148, 163, 184, 0.2);
    padding: 6px 12px;
    border-radius: 6px;
  }

  .pill-label {
    font-size: 11px;
    color: var(--rg-text-muted, #94a3b8);
    text-transform: uppercase;
  }

  .pill-value {
    font-size: 13px;
    font-weight: 700;
    color: var(--rg-accent-cyan, #06b6d4);
  }

  .actions-group {
    margin-left: auto;
  }

  .btn-save-features {
    padding: 7px 16px;
    background: var(--rg-accent-cyan, #06b6d4);
    color: #0b0f19;
    border: none;
    border-radius: 6px;
    font-weight: 700;
    font-size: 12px;
    cursor: pointer;
    transition: all 0.2s ease;
  }

  .btn-save-features:hover {
    box-shadow: 0 0 12px rgba(6, 182, 212, 0.4);
    filter: brightness(1.1);
  }

  .btn-save-features:disabled {
    opacity: 0.6;
    cursor: not-allowed;
  }

  /* Fila de Arquetipos */
  .presets-row {
    display: flex;
    align-items: center;
    gap: 12px;
    padding-top: 10px;
    border-top: 1px solid rgba(255, 255, 255, 0.05);
    flex-wrap: wrap;
  }

  .cpu-thresholds-row {
    display: flex;
    align-items: center;
    gap: 12px;
    padding-top: 10px;
    border-top: 1px solid rgba(255, 255, 255, 0.05);
    flex-wrap: wrap;
  }

  .cpu-thresholds-inputs {
    display: flex;
    align-items: center;
    gap: 12px;
    flex-wrap: wrap;
  }

  .cpu-field-label {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 12px;
    color: var(--rg-text-secondary, #cbd5e1);
  }

  .cpu-num-input {
    width: 64px;
    padding: 4px 6px;
    border-radius: 4px;
    background: var(--rg-bg-canvas, #0b0f19);
    border: 1px solid var(--rg-border-grid, #334155);
    color: var(--rg-text-primary, #f8fafc);
    font-size: 12px;
  }

  .presets-title {
    font-size: 11px;
    color: var(--rg-text-muted, #94a3b8);
    font-weight: 600;
    text-transform: uppercase;
  }

  .presets-buttons {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
  }

  .btn-preset {
    padding: 4px 10px;
    background: rgba(30, 41, 59, 0.8);
    border: 1px solid rgba(148, 163, 184, 0.25);
    border-radius: 4px;
    color: var(--rg-text-primary, #f1f5f9);
    font-size: 11px;
    cursor: pointer;
    transition: all 0.15s ease;
  }

  .btn-preset:hover {
    background: rgba(6, 182, 212, 0.15);
    border-color: var(--rg-accent-cyan, #06b6d4);
    color: var(--rg-accent-cyan, #06b6d4);
  }

  .btn-preset--contingency {
    background: rgba(239, 68, 68, 0.15);
    border-color: rgba(239, 68, 68, 0.5);
    color: #fca5a5;
  }

  .btn-preset--contingency:hover {
    background: rgba(239, 68, 68, 0.3);
    border-color: #ef4444;
    color: #ffffff;
    box-shadow: 0 0 10px rgba(239, 68, 68, 0.4);
  }

  /* Banner de Contingencia */
  .contingency-banner {
    display: flex;
    align-items: center;
    gap: 12px;
    background: rgba(239, 68, 68, 0.12);
    border: 1px solid rgba(239, 68, 68, 0.4);
    border-radius: 8px;
    padding: 10px 16px;
    color: #fecaca;
    font-size: 13px;
  }

  .contingency-icon {
    font-size: 18px;
  }

  .contingency-text {
    flex: 1;
    font-weight: 500;
  }

  .btn-close-contingency {
    background: transparent;
    border: none;
    color: #fca5a5;
    font-size: 14px;
    cursor: pointer;
    padding: 2px 6px;
    border-radius: 4px;
    transition: background 0.15s ease;
  }

  .btn-close-contingency:hover {
    background: rgba(239, 68, 68, 0.3);
    color: #ffffff;
  }

  /* Hard Lock Disabled State */
  .switch-toggle--disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }

  .switch-toggle--disabled .slider {
    cursor: not-allowed;
    background-color: #1e293b;
  }

  /* Grid de Cuadrantes */
  .quadrants-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 340px), 1fr));
    gap: 16px;
  }

  .quadrant-card {
    background: var(--rg-bg-surface, #0f172a);
    border: 1px solid var(--rg-border-panel, #1e293b);
    border-radius: 8px;
    padding: 14px;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }

  .quadrant-header {
    display: flex;
    align-items: center;
    gap: 8px;
    padding-bottom: 8px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.05);
  }

  .quadrant-icon {
    font-size: 16px;
  }

  .quadrant-title {
    font-size: 13px;
    font-weight: 700;
    color: var(--rg-text-primary, #f1f5f9);
    margin: 0;
  }

  .cards-list {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }

  .feature-item-card {
    background: rgba(15, 23, 42, 0.6);
    border: 1px solid rgba(148, 163, 184, 0.15);
    border-radius: 6px;
    padding: 10px 12px;
    display: flex;
    flex-direction: column;
    gap: 8px;
    transition: all 0.2s ease;
  }

  .feature-item-card--active {
    border-color: rgba(6, 182, 212, 0.35);
    background: rgba(6, 182, 212, 0.04);
  }

  .feature-item-card--disabled {
    opacity: 0.5;
  }

  .card-top {
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .feat-icon {
    font-size: 16px;
  }

  .feat-info {
    display: flex;
    flex-direction: column;
    flex: 1;
    min-width: 0;
  }

  .feat-label {
    font-size: 12px;
    font-weight: 600;
    color: var(--rg-text-primary, #f1f5f9);
  }

  .feat-key {
    font-size: 10px;
    color: var(--rg-text-muted, #94a3b8);
  }

  .severity-badge {
    font-size: 9px;
    font-weight: 700;
    padding: 2px 6px;
    border-radius: 4px;
    text-transform: uppercase;
  }

  .severity-badge--low {
    background: rgba(148, 163, 184, 0.2);
    color: #94a3b8;
  }

  .severity-badge--ops {
    background: rgba(234, 179, 8, 0.2);
    color: #eab308;
  }

  .severity-badge--critical {
    background: rgba(239, 68, 68, 0.2);
    color: #ef4444;
  }

  .feat-desc {
    font-size: 11px;
    color: var(--rg-text-muted, #94a3b8);
    margin: 0;
    line-height: 1.4;
  }

  .dependency-alert {
    font-size: 10px;
    color: #eab308;
    background: rgba(234, 179, 8, 0.1);
    padding: 4px 8px;
    border-radius: 4px;
  }

  .card-bottom {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding-top: 4px;
  }

  .context-link {
    font-size: 11px;
    color: var(--rg-accent-cyan, #06b6d4);
    text-decoration: none;
    transition: underline 0.15s ease;
  }

  .context-link:hover {
    text-decoration: underline;
  }

  .context-placeholder {
    width: 1px;
  }

  /* Switch Táctico */
  .switch-toggle {
    position: relative;
    display: inline-block;
    width: 36px;
    height: 20px;
  }

  .switch-toggle input {
    opacity: 0;
    width: 0;
    height: 0;
  }

  .slider {
    position: absolute;
    cursor: pointer;
    top: 0;
    left: 0;
    right: 0;
    bottom: 0;
    background-color: #334155;
    transition: 0.2s ease;
    border-radius: 20px;
  }

  .slider:before {
    position: absolute;
    content: '';
    height: 14px;
    width: 14px;
    left: 3px;
    bottom: 3px;
    background-color: #ffffff;
    transition: 0.2s ease;
    border-radius: 50%;
  }

  input:checked + .slider {
    background-color: var(--rg-accent-cyan, #06b6d4);
  }

  input:checked + .slider:before {
    transform: translateX(16px);
  }

  input:disabled + .slider {
    opacity: 0.5;
    cursor: not-allowed;
  }

  /* Modal de Impacto */
  .impact-modal-backdrop {
    position: fixed;
    top: 0;
    left: 0;
    right: 0;
    bottom: 0;
    background: rgba(0, 0, 0, 0.7);
    display: flex;
    align-items: center;
    justify-content: center;
    z-index: 1200;
  }

  .impact-modal-card {
    background: var(--rg-bg-surface, #0f172a);
    border: 1px solid rgba(239, 68, 68, 0.4);
    border-radius: 8px;
    padding: 20px;
    width: min(440px, calc(100% - 24px));
    max-width: 90vw;
    box-shadow: 0 10px 30px rgba(0, 0, 0, 0.8);
    display: flex;
    flex-direction: column;
    gap: 12px;
  }

  .impact-modal-header {
    display: flex;
    align-items: center;
    gap: 10px;
  }

  .impact-icon {
    font-size: 24px;
  }

  .impact-title {
    font-size: 15px;
    font-weight: 700;
    color: #ef4444;
    margin: 0;
  }

  .impact-text {
    font-size: 12px;
    color: var(--rg-text-primary, #f1f5f9);
    margin: 0;
  }

  .impact-target-box {
    background: rgba(239, 68, 68, 0.1);
    border: 1px solid rgba(239, 68, 68, 0.3);
    border-radius: 6px;
    padding: 10px;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }

  .target-title {
    font-size: 13px;
    font-weight: 700;
    color: var(--rg-text-primary, #f1f5f9);
  }

  .target-desc {
    font-size: 11px;
    color: var(--rg-text-muted, #94a3b8);
  }

  .impact-warning {
    font-size: 11px;
    color: #eab308;
    margin: 0;
    line-height: 1.4;
  }

  .impact-modal-actions {
    display: flex;
    justify-content: flex-end;
    gap: 10px;
    padding-top: 10px;
  }

  .btn-cancel {
    padding: 6px 14px;
    background: transparent;
    border: 1px solid rgba(148, 163, 184, 0.3);
    border-radius: 5px;
    color: var(--rg-text-muted, #94a3b8);
    font-size: 12px;
    cursor: pointer;
  }

  .btn-confirm-danger {
    padding: 6px 14px;
    background: #ef4444;
    border: none;
    border-radius: 5px;
    color: #ffffff;
    font-size: 12px;
    font-weight: 700;
    cursor: pointer;
  }

  .btn-confirm-danger:hover {
    background: #dc2626;
  }
</style>
