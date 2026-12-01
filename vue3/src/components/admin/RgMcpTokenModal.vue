<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue';
  import { http, extractApiErrorMessage } from '@/api/httpClient';
  import { useI18n } from '@/composables/useI18n';
  import { useManagedTimers } from '@/composables/useManagedTimers';
  import type { UserManagementItem, McpTokenResponse } from '@/types';

  const { t } = useI18n();
  const { setManagedTimeout } = useManagedTimers();

  export type McpClientId =
    'claude-desktop' | 'claude-code' | 'codex' | 'cursor' | 'vscode' | 'hermes';

  const props = defineProps<{
    user: UserManagementItem | null;
    isOpen: boolean;
  }>();

  const emit = defineEmits<{
    (e: 'close'): void;
    (e: 'token-generated', res: McpTokenResponse): void;
  }>();

  const expiryDays = ref<number>(365);
  const totpCode = ref('');
  const isGenerating = ref(false);
  const errorMessage = ref('');
  const generatedTokenData = ref<McpTokenResponse | null>(null);
  const isCopied = ref(false);
  const isSkillCopied = ref(false);
  const isLlmsContextCopied = ref(false);
  const isDownloadingSkill = ref(false);
  const CLIENT_CLAUDE_DESKTOP: McpClientId = 'claude-desktop';
  const DEFAULT_LOCAL_ORIGIN = 'http://localhost:8000';
  const DEFAULT_CLAUDE_CONFIG_FILE = 'claude_desktop_config.json';

  const selectedMcpClient = ref<McpClientId>(CLIENT_CLAUDE_DESKTOP);

  const mcpClientsList: Array<{ id: McpClientId; label: string; configFile: string }> = [
    { id: CLIENT_CLAUDE_DESKTOP, label: 'Claude Desktop', configFile: DEFAULT_CLAUDE_CONFIG_FILE },
    { id: 'claude-code', label: 'Claude Code CLI', configFile: 'claude mcp add --transport http' },
    { id: 'codex', label: 'OpenAI Codex CLI', configFile: '~/.codex/config.toml' },
    { id: 'cursor', label: 'Cursor IDE', configFile: '.cursor/mcp.json' },
    { id: 'vscode', label: 'VS Code Copilot', configFile: '.vscode/mcp.json' },
    { id: 'hermes', label: 'Hermes Agent', configFile: '~/.hermes/config.yaml' },
  ];

  const mcpEndpointUrl = computed<string>(() => {
    const origin =
      typeof window !== 'undefined' && window.location?.origin
        ? window.location.origin
        : DEFAULT_LOCAL_ORIGIN;
    return `${origin}/api/v1/mcp`;
  });

  const tokenPreview = computed<string>(() => {
    const tok = generatedTokenData.value?.token;
    return tok ? `${tok.substring(0, 16)}...` : t('users_mgmt.mcp_modal.token_placeholder');
  });

  const activeClientSnippet = computed<string>(() => {
    const endpoint = mcpEndpointUrl.value;
    const token = tokenPreview.value;
    switch (selectedMcpClient.value) {
      case 'claude-code':
        return `claude mcp add --transport http rosgrid ${endpoint} \\\n  --header "Authorization: Bearer ${token}"`;
      case 'codex':
        return `[mcp_servers.rosgrid]\nurl = "${endpoint}"\nhttp_headers = { "Authorization" = "Bearer ${token}" }`;
      case 'cursor':
        return `{\n  "mcpServers": {\n    "rosgrid": {\n      "url": "${endpoint}",\n      "headers": {\n        "Authorization": "Bearer ${token}"\n      }\n    }\n  }\n}`;
      case 'vscode':
        return `{\n  "servers": {\n    "rosgrid": {\n      "type": "http",\n      "url": "${endpoint}",\n      "headers": {\n        "Authorization": "Bearer ${token}"\n      }\n    }\n  }\n}`;
      case 'hermes':
        return `mcp_servers:\n  rosgrid:\n    transport: streamable_http\n    url: "${endpoint}"\n    headers:\n      Authorization: "Bearer ${token}"`;
      case CLIENT_CLAUDE_DESKTOP:
      default:
        return `{\n  "mcpServers": {\n    "rosgrid": {\n      "command": "npx",\n      "args": [\n        "-y",\n        "@modelcontextprotocol/server-fetch",\n        "${endpoint}"\n      ],\n      "env": {\n        "AUTHORIZATION": "Bearer ${token}"\n      }\n    }\n  }\n}`;
    }
  });

  function buildLlmsTxtContext(): string {
    const origin =
      typeof window !== 'undefined' && window.location?.origin
        ? window.location.origin
        : DEFAULT_LOCAL_ORIGIN;
    const tenantSlug = generatedTokenData.value?.tenant_slug || 'default-tenant';
    return [
      '# RoSGrid NOC — LLM-Ready Context & MCP Server Index (llms.txt)',
      `> Multi-Tenant WebFig v7 Console & Autonomous NOC MCP Server (${origin}/api/v1/mcp) | Tenant: ${tenantSlug}`,
      '',
      '## Canonical MCP Endpoints',
      `- Streamable HTTP JSON-RPC 2.0: ${origin}/api/v1/mcp`,
      `- Dynamic System Prompt / Skill (SKILL.md): ${origin}/api/v1/mcp/skill`,
      '',
      '## 36 Registered MCP Tools (rosgrid_*) + 12 MCP Prompts + 4 MCP Resources',
      '- Read-Only / Discovery / Tier-3 ISP / Composite / Audit / Grounding (30 tools): `rosgrid_list_inventory`, `rosgrid_get_router_health`, `rosgrid_check_sfp_optical_ddm`, `rosgrid_inspect_routing_bgp_ospf`, `rosgrid_run_live_diagnostic`, `rosgrid_compare_config_diff`, `rosgrid_run_360_diagnostics`, `rosgrid_query_bgp_looking_glass`, `rosgrid_check_config_drift`, `rosgrid_run_cis_audit`, `rosgrid_detect_mass_outage`, `rosgrid_get_l2_topology`, `rosgrid_check_fleet_cves`, `rosgrid_get_recent_syslog`, `rosgrid_search_mikrotik_docs`, `rosgrid_get_mikrotik_doc_topic`, `rosgrid_get_platform_diagnostics`, `rosgrid_search_subscribers`, `rosgrid_list_bandwidth_profiles`, `rosgrid_list_router_backups`, `rosgrid_get_operational_context`, `rosgrid_query_routeros_readonly`, `rosgrid_inspect_interfaces_and_l1`, `rosgrid_detect_traffic_anomalies`, `rosgrid_inspect_isp_services`, `rosgrid_profile_router_performance`, `rosgrid_inspect_routing_deep`, `rosgrid_router_triage_snapshot`, `rosgrid_trace_subscriber_path`, `rosgrid_query_historical_metrics`',
      '- Maker-Checker Mutations (Safe Mode 60s / HTTP 202 - 6 tools): `rosgrid_reconnect_pppoe_client`, `rosgrid_propose_network_change`, `rosgrid_isolate_subscriber`, `rosgrid_restore_subscriber`, `rosgrid_change_rate_limit`, `rosgrid_execute_poe_aware_upgrade`',
      '- MCP Resources (`resources/read`, RLS): `rosgrid://skill/noc-operator`, `rosgrid://tenant/inventory/summary`, `rosgrid://tenant/topology/l2`, `rosgrid://tenant/maintenance/active`',
      '',
      '## 12 Autonomous NOC SOP Playbooks (`prompts/list`, `prompts/get`)',
      '1. SOP-01: Diagnóstico 360° de abonado y trazabilidad extremo a extremo.',
      '2. SOP-02: Correlación de cortes masivos de fibra óptica PON / cajas NAP.',
      '3. SOP-03: Inestabilidad WAN y flapping BGP/OSPF/BFD en RouterOS v7.',
      '4. SOP-04: Auditoría CIS Benchmark (36 directivas) y Config Drift `.rsc`.',
      '5. SOP-05: Flujo gobernado de propuesta de cambio Maker-Checker (`AWAITING_APPROVAL` + Safe Mode 60s).',
      '6. SOP-06: Inspección de topología L2 MNDP/LLDP/PoE y planificación de upgrades PoE-Aware.',
      '7. SOP-07: Evaluación CVE de flota y correlación forense con Syslog (`/rest/log`) y AuditLog.',
      '8. SOP-08: Grounding oficial MikroTik (`manual.mikrotik.com/llms.txt`).',
      '9. SOP-09: Triaje de saturación de CPU/single-core, FastTrack y L3HW.',
      '10. SOP-10: Agotamiento CGNAT/Conntrack, detección DDoS y pools IPAM.',
      '11. SOP-11: Tormentas de reconexión PPPoE, salud RADIUS y colas QoS.',
      '12. SOP-12: Verificación profunda de transporte MPLS/LDP/VPLS y MTU.',
      '',
      '# Agent Instructions',
      '- **ask**: "Always query the live RoSGrid MCP tools (`rosgrid_list_inventory`, `rosgrid_get_router_health`, `rosgrid_run_live_diagnostic`, `rosgrid_get_platform_diagnostics`) and read `/api/v1/mcp/skill` before proposing RouterOS v7 mutations."',
      '- **goal**: "Ensure zero-lockout network operations by enforcing 60-second Safe Mode, Maker-Checker HTTP 202 governance for L1/L2 operators, and UUID v4 `Idempotency-Key` headers on every state-modifying action."',
    ].join('\n');
  }

  async function handleCopyLlmsContext() {
    const contextText = buildLlmsTxtContext();
    try {
      if (typeof navigator !== 'undefined' && navigator.clipboard) {
        await navigator.clipboard.writeText(contextText);
      }
    } catch {
      // Ignorar fallo de permisos del portapapeles
    }
    isLlmsContextCopied.value = true;
    setManagedTimeout(() => {
      isLlmsContextCopied.value = false;
    }, 3000);
  }

  function resetState() {
    expiryDays.value = 365;
    totpCode.value = '';
    isGenerating.value = false;
    errorMessage.value = '';
    generatedTokenData.value = null;
    isCopied.value = false;
    isSkillCopied.value = false;
    isLlmsContextCopied.value = false;
    isDownloadingSkill.value = false;
    selectedMcpClient.value = CLIENT_CLAUDE_DESKTOP;
  }

  watch(
    () => props.isOpen,
    (val) => {
      if (val) {
        resetState();
      }
    },
  );

  async function handleGenerateToken() {
    if (!props.user) return;
    const cleanTotp = totpCode.value.replace(/\s+/g, '').trim();
    if (!/^\d{6}$/.test(cleanTotp)) {
      errorMessage.value = t('users_mgmt.mcp_modal.err_invalid_totp');
      return;
    }

    isGenerating.value = true;
    errorMessage.value = '';

    try {
      const idempotencyKey =
        typeof crypto !== 'undefined' && crypto.randomUUID
          ? crypto.randomUUID()
          : `idemp-mcp-${Date.now()}-${Math.random().toString(36).substring(2, 9)}`;

      const res = await http.post<McpTokenResponse>(
        `/api/v1/users/${props.user.id}/mcp-token`,
        { expiry_days: Number(expiryDays.value), totp_code: cleanTotp },
        { headers: { 'Idempotency-Key': idempotencyKey }, skipAuthRefresh: true },
      );

      generatedTokenData.value = res.data;
      emit('token-generated', res.data);
    } catch (err: unknown) {
      errorMessage.value = extractApiErrorMessage(err, t('users_mgmt.mcp_modal.err_generate'));
    } finally {
      isGenerating.value = false;
    }
  }

  async function handleCopyToken() {
    if (!generatedTokenData.value?.token) return;
    try {
      if (typeof navigator !== 'undefined' && navigator.clipboard) {
        await navigator.clipboard.writeText(generatedTokenData.value.token);
      }
      isCopied.value = true;
      setManagedTimeout(() => {
        isCopied.value = false;
      }, 3000);
    } catch {
      // Fallback si clipboard API no está disponible
      isCopied.value = true;
    }
  }

  async function handleCopySkill() {
    try {
      const res = await http.get<string>('/api/v1/mcp/skill');
      const skillText = typeof res.data === 'string' ? res.data : JSON.stringify(res.data);
      if (typeof navigator !== 'undefined' && navigator.clipboard) {
        await navigator.clipboard.writeText(skillText).catch(() => {});
      }
      isSkillCopied.value = true;
      setManagedTimeout(() => {
        isSkillCopied.value = false;
      }, 3000);
    } catch {
      if (typeof navigator !== 'undefined' && navigator.clipboard) {
        await navigator.clipboard
          .writeText(`${window.location.origin}/api/v1/mcp/skill`)
          .catch(() => {});
      }
      isSkillCopied.value = true;
      setManagedTimeout(() => {
        isSkillCopied.value = false;
      }, 3000);
    }
  }

  async function handleDownloadSkill() {
    isDownloadingSkill.value = true;
    errorMessage.value = '';
    try {
      const res = await http.get<Blob>('/api/v1/mcp/skill', { responseType: 'blob' });
      const blob =
        res.data instanceof Blob
          ? res.data
          : new Blob([typeof res.data === 'string' ? res.data : JSON.stringify(res.data ?? '')], {
              type: 'text/markdown;charset=utf-8',
            });
      const objectUrl = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = objectUrl;
      link.download = 'SKILL.md';
      link.setAttribute('download', 'SKILL.md');
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      setManagedTimeout(() => {
        URL.revokeObjectURL(objectUrl);
      }, 1000);
    } catch (err: unknown) {
      errorMessage.value = extractApiErrorMessage(err, 'Error al descargar SKILL.md.');
    } finally {
      setManagedTimeout(() => {
        isDownloadingSkill.value = false;
      }, 1000);
    }
  }

  function handleKeyDown(event: KeyboardEvent) {
    if (event.key === 'Escape' && props.isOpen) {
      emit('close');
    }
  }

  onMounted(() => {
    if (typeof window !== 'undefined') {
      window.addEventListener('keydown', handleKeyDown);
    }
  });

  onBeforeUnmount(() => {
    if (typeof window !== 'undefined') {
      window.removeEventListener('keydown', handleKeyDown);
    }
  });
</script>

<template>
  <div v-if="isOpen" class="rg-modal-backdrop" @click.self="emit('close')">
    <div
      class="rg-modal mcp-token-modal"
      role="dialog"
      aria-modal="true"
      aria-labelledby="mcp-modal-title"
    >
      <header class="modal-header">
        <div>
          <h2 id="mcp-modal-title" class="modal-title">
            <span class="mcp-icon">🤖</span> {{ t('users_mgmt.mcp_modal.title') }}
          </h2>
          <p class="modal-subtitle">
            {{ t('users_mgmt.mcp_modal.subtitle') }}
          </p>
        </div>
        <button
          type="button"
          class="btn-close"
          :aria-label="t('users_mgmt.mcp_modal.close_aria')"
          @click="emit('close')"
        >
          ✕
        </button>
      </header>

      <div class="modal-body">
        <!-- Banner del Operador Objetivo -->
        <div v-if="user" class="target-account-card">
          <div class="target-field">
            <span class="field-label">{{ t('users_mgmt.mcp_modal.field_service_account') }}</span>
            <span class="field-value"
              >@{{ user.username }} ({{
                user.full_name || t('users_mgmt.mcp_modal.no_name')
              }})</span
            >
          </div>
          <div class="target-field">
            <span class="field-label">{{ t('users_mgmt.mcp_modal.field_assigned_role') }}</span>
            <span class="role-badge">{{ user.role }}</span>
          </div>
          <div class="target-field">
            <span class="field-label">{{ t('users_mgmt.mcp_modal.field_cidr_whitelist') }}</span>
            <span class="cidr-badge">
              {{
                user.allowed_cidr_list && user.allowed_cidr_list.length > 0
                  ? user.allowed_cidr_list.join(', ')
                  : t('users_mgmt.mcp_modal.cidr_any')
              }}
            </span>
          </div>
        </div>

        <!-- Alerta de Error -->
        <div v-if="errorMessage" class="error-banner" role="alert">⚠ {{ errorMessage }}</div>

        <!-- Estado 1: Formulario de Emisión -->
        <form
          v-if="!generatedTokenData"
          class="generate-form"
          @submit.prevent="handleGenerateToken"
        >
          <div class="form-group">
            <label for="expiry-selector" class="form-label">{{
              t('users_mgmt.mcp_modal.lbl_validity')
            }}</label>
            <select id="expiry-selector" v-model="expiryDays" class="form-select">
              <option :value="30">{{ t('users_mgmt.mcp_modal.opt_30d') }}</option>
              <option :value="90">{{ t('users_mgmt.mcp_modal.opt_90d') }}</option>
              <option :value="180">{{ t('users_mgmt.mcp_modal.opt_180d') }}</option>
              <option :value="365">{{ t('users_mgmt.mcp_modal.opt_365d') }}</option>
              <option :value="730">{{ t('users_mgmt.mcp_modal.opt_730d') }}</option>
            </select>
          </div>

          <div class="form-group">
            <label for="mcp-totp-code" class="form-label">
              {{ t('users_mgmt.mcp_modal.lbl_totp') }}
            </label>
            <input
              id="mcp-totp-code"
              v-model="totpCode"
              type="text"
              inputmode="numeric"
              pattern="[0-9]{6}"
              maxlength="6"
              autocomplete="one-time-code"
              placeholder="123456"
              class="form-select form-input--totp"
              required
            />
          </div>

          <div class="security-info-box">
            <div class="info-title">{{ t('users_mgmt.mcp_modal.sec_info_title') }}</div>
            <ul class="info-list">
              <li>
                {{ t('users_mgmt.mcp_modal.sec_info_li1_pre') }}
                <strong>{{ t('users_mgmt.mcp_modal.sec_info_li1_bold') }}</strong
                >.
              </li>
              <li>
                {{ t('users_mgmt.mcp_modal.sec_info_li2') }}
              </li>
              <li>{{ t('users_mgmt.mcp_modal.sec_info_li3') }}</li>
            </ul>
          </div>

          <!-- Acceso a la Skill Oficial desde el Formulario -->
          <div class="skill-info-banner">
            <div class="skill-info-text">
              <span class="skill-mini-badge">{{ t('users_mgmt.mcp_modal.skill_badge') }}</span>
              <span
                ><strong>rosgrid-noc-operator:</strong>
                {{ t('users_mgmt.mcp_modal.skill_mini_desc') }}</span
              >
            </div>
            <div class="skill-mini-actions">
              <button
                type="button"
                class="btn-skill-mini"
                :class="{ 'btn-skill-mini--copied': isSkillCopied }"
                @click="handleCopySkill"
              >
                {{
                  isSkillCopied
                    ? t('users_mgmt.mcp_modal.btn_copied_f')
                    : t('users_mgmt.mcp_modal.btn_copy')
                }}
              </button>
              <button
                type="button"
                class="btn-skill-mini"
                :disabled="isDownloadingSkill"
                @click="handleDownloadSkill"
              >
                {{ t('users_mgmt.mcp_modal.btn_download') }}
              </button>
              <button
                id="btn-copy-llms-context"
                type="button"
                class="btn-skill-mini"
                :class="{ 'btn-skill-mini--copied': isLlmsContextCopied }"
                @click="handleCopyLlmsContext"
              >
                {{
                  isLlmsContextCopied
                    ? t('users_mgmt.mcp_modal.btn_llms_copied')
                    : t('users_mgmt.mcp_modal.btn_llms_copy')
                }}
              </button>
            </div>
          </div>

          <footer class="modal-footer">
            <button type="button" class="btn-cancel" @click="emit('close')">
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-generate" :disabled="isGenerating">
              <span v-if="isGenerating">{{ t('users_mgmt.mcp_modal.btn_generating') }}</span>
              <span v-else>{{ t('users_mgmt.mcp_modal.btn_generate') }}</span>
            </button>
          </footer>
        </form>

        <!-- Estado 2: Token Generado Exitosamente -->
        <div v-else class="generated-token-container">
          <div class="success-banner" role="status">
            {{ t('users_mgmt.mcp_modal.success_banner') }}
          </div>

          <div class="warning-callout">
            <span class="warning-icon">⚠</span>
            <div>
              <strong>{{ t('users_mgmt.mcp_modal.warning_strong') }}</strong>
              {{ t('users_mgmt.mcp_modal.warning_pre') }}
              <strong>{{ t('users_mgmt.mcp_modal.warning_bold') }}</strong>
              {{ t('users_mgmt.mcp_modal.warning_post') }}
            </div>
          </div>

          <div class="token-box-wrapper">
            <label for="generated-token-input" class="token-label">{{
              t('users_mgmt.mcp_modal.lbl_jwt')
            }}</label>
            <div class="token-input-group">
              <input
                id="generated-token-input"
                type="text"
                readonly
                :value="generatedTokenData.token"
                class="token-input"
                @focus="($event.target as HTMLInputElement).select()"
              />
              <button
                type="button"
                class="btn-copy"
                :class="{ 'btn-copy--copied': isCopied }"
                :aria-label="t('users_mgmt.mcp_modal.aria_copy_token')"
                @click="handleCopyToken"
              >
                {{
                  isCopied
                    ? t('users_mgmt.mcp_modal.btn_copied_m')
                    : t('users_mgmt.mcp_modal.btn_copy')
                }}
              </button>
            </div>
          </div>

          <!-- Metadatos de la Sesión -->
          <div class="session-meta-grid">
            <div class="meta-item">
              <span class="meta-title">{{ t('users_mgmt.mcp_modal.meta_session_id') }}</span>
              <span class="meta-val mono">{{ generatedTokenData.session_id }}</span>
            </div>
            <div class="meta-item">
              <span class="meta-title">{{ t('users_mgmt.mcp_modal.meta_expires_at') }}</span>
              <span class="meta-val">{{
                new Date(generatedTokenData.expires_at).toLocaleDateString()
              }}</span>
            </div>
            <div class="meta-item">
              <span class="meta-title">{{ t('users_mgmt.mcp_modal.meta_issued_by') }}</span>
              <span class="meta-val">@{{ generatedTokenData.issued_by }}</span>
            </div>
            <div class="meta-item">
              <span class="meta-title">{{ t('users_mgmt.mcp_modal.meta_tenant') }}</span>
              <span class="meta-val">{{ generatedTokenData.tenant_slug }}</span>
            </div>
          </div>

          <!-- Snippet de Configuración para los 6 Clientes MCP -->
          <details class="snippet-accordion" open>
            <summary class="snippet-summary">
              {{ t('users_mgmt.mcp_modal.snippet_summary') }}
            </summary>
            <div class="snippet-content">
              <div
                class="mcp-clients-tabs"
                role="tablist"
                :aria-label="t('users_mgmt.mcp_modal.clients_tablist_aria')"
              >
                <button
                  v-for="client in mcpClientsList"
                  :key="client.id"
                  type="button"
                  role="tab"
                  class="mcp-client-tab"
                  :class="{ 'mcp-client-tab--active': selectedMcpClient === client.id }"
                  :aria-selected="selectedMcpClient === client.id"
                  :data-client-id="client.id"
                  @click="selectedMcpClient = client.id"
                >
                  {{ client.label }}
                </button>
              </div>
              <p class="snippet-instruction">
                {{ t('users_mgmt.mcp_modal.snippet_inst_pre') }}
                <code>{{
                  mcpClientsList.find((c) => c.id === selectedMcpClient)?.configFile ||
                  DEFAULT_CLAUDE_CONFIG_FILE
                }}</code>
                {{ t('users_mgmt.mcp_modal.snippet_inst_compat_pre') }}
                <code>claude_desktop_config.json</code>,
                {{ t('users_mgmt.mcp_modal.snippet_inst_compat_post') }}
              </p>
              <pre class="snippet-pre"><code>{{ activeClientSnippet }}</code></pre>
            </div>
          </details>

          <!-- Skill Oficial de Operaciones y Contexto llms.txt para Agentes IA -->
          <div class="skill-download-box">
            <div class="skill-header">
              <span class="skill-badge">{{ t('users_mgmt.mcp_modal.skill_badge') }}</span>
              <span class="skill-name">rosgrid-noc-operator</span>
            </div>
            <p class="skill-desc">
              {{ t('users_mgmt.mcp_modal.skill_desc') }}
            </p>
            <div class="skill-actions">
              <button
                type="button"
                class="btn-skill-action btn-skill-copy"
                :class="{ 'btn-skill-action--copied': isSkillCopied }"
                @click="handleCopySkill"
              >
                {{
                  isSkillCopied
                    ? t('users_mgmt.mcp_modal.btn_skill_copied')
                    : t('users_mgmt.mcp_modal.btn_skill_copy')
                }}
              </button>
              <button
                type="button"
                class="btn-skill-action btn-skill-download"
                :disabled="isDownloadingSkill"
                @click="handleDownloadSkill"
              >
                {{
                  isDownloadingSkill
                    ? t('users_mgmt.mcp_modal.btn_downloading')
                    : t('users_mgmt.mcp_modal.btn_download_skill')
                }}
              </button>
              <button
                id="btn-copy-llms-context"
                type="button"
                class="btn-skill-action btn-skill-copy"
                :class="{ 'btn-skill-action--copied': isLlmsContextCopied }"
                @click="handleCopyLlmsContext"
              >
                {{
                  isLlmsContextCopied
                    ? t('users_mgmt.mcp_modal.btn_llms_copied')
                    : t('users_mgmt.mcp_modal.btn_llms_copy')
                }}
              </button>
            </div>
          </div>

          <footer class="modal-footer">
            <button type="button" class="btn-primary" @click="emit('close')">
              {{ t('users_mgmt.mcp_modal.btn_done') }}
            </button>
          </footer>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
  .rg-modal-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.75);
    backdrop-filter: blur(4px);
    display: flex;
    align-items: center;
    justify-content: center;
    z-index: 1050;
    padding: 1rem;
  }

  .rg-modal {
    background: #0f172a;
    border: 1px solid #1e293b;
    border-radius: 8px;
    width: 100%;
    max-width: 680px;
    box-shadow:
      0 20px 25px -5px rgba(0, 0, 0, 0.5),
      0 8px 10px -6px rgba(0, 0, 0, 0.5);
    display: flex;
    flex-direction: column;
    color: var(--rg-text-primary, #f8fafc);
    overflow: hidden;
  }

  .modal-header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    padding: 1.25rem 1.5rem;
    background: var(--rg-bg-elevated, #1e293b);
    border-bottom: 1px solid var(--rg-border, #334155);
  }

  .modal-title {
    margin: 0;
    font-size: 1.15rem;
    font-weight: 700;
    color: #38bdf8;
    display: flex;
    align-items: center;
    gap: 0.5rem;
  }

  .modal-subtitle {
    margin: 0.25rem 0 0;
    font-size: 0.8rem;
    color: #94a3b8;
  }

  .btn-close {
    background: transparent;
    border: none;
    color: #94a3b8;
    font-size: 1.25rem;
    cursor: pointer;
    padding: 0.25rem;
    line-height: 1;
    border-radius: 4px;
  }

  .btn-close:hover {
    color: #f8fafc;
    background: rgba(255, 255, 255, 0.1);
  }

  .modal-body {
    padding: 1.5rem;
    display: flex;
    flex-direction: column;
    gap: 1.25rem;
    max-height: calc(85vh - 120px);
    overflow-y: auto;
  }

  .target-account-card {
    background: var(--rg-bg-input, #090d16);
    border: 1px solid var(--rg-border, #1e293b);
    border-radius: 6px;
    padding: 0.85rem 1rem;
    display: flex;
    flex-direction: column;
    gap: 0.5rem;
    font-size: 0.85rem;
  }

  .target-field {
    display: flex;
    align-items: center;
    gap: 0.5rem;
  }

  .field-label {
    color: #64748b;
    font-weight: 600;
    min-width: 140px;
  }

  .field-value {
    color: #e2e8f0;
    font-family: monospace;
    font-weight: 600;
  }

  .role-badge {
    background: #1e293b;
    color: #38bdf8;
    border: 1px solid #0284c7;
    padding: 0.15rem 0.5rem;
    border-radius: 4px;
    font-size: 0.75rem;
    font-weight: 700;
    font-family: monospace;
  }

  .cidr-badge {
    color: #10b981;
    font-family: monospace;
    font-size: 0.8rem;
  }

  .error-banner {
    background: rgba(239, 68, 68, 0.15);
    border: 1px solid #ef4444;
    color: #fca5a5;
    padding: 0.75rem 1rem;
    border-radius: 6px;
    font-size: 0.85rem;
  }

  .success-banner {
    background: rgba(16, 185, 129, 0.15);
    border: 1px solid #10b981;
    color: #6ee7b7;
    padding: 0.75rem 1rem;
    border-radius: 6px;
    font-size: 0.85rem;
    font-weight: 600;
  }

  .warning-callout {
    background: rgba(245, 158, 11, 0.12);
    border: 1px solid #f59e0b;
    color: #fde68a;
    padding: 0.75rem 1rem;
    border-radius: 6px;
    font-size: 0.82rem;
    display: flex;
    align-items: flex-start;
    gap: 0.75rem;
    line-height: 1.4;
  }

  .warning-icon {
    font-size: 1.25rem;
  }

  .form-group {
    display: flex;
    flex-direction: column;
    gap: 0.4rem;
  }

  .form-label {
    font-size: 0.85rem;
    color: #94a3b8;
    font-weight: 600;
  }

  .form-select {
    background: #090d16;
    border: 1px solid #334155;
    color: #f8fafc;
    padding: 0.6rem 0.85rem;
    border-radius: 6px;
    font-size: 0.9rem;
  }

  .form-select:focus {
    outline: none;
    border-color: #38bdf8;
    box-shadow: 0 0 0 2px rgba(56, 189, 248, 0.2);
  }

  .security-info-box {
    background: #090d16;
    border: 1px solid #1e293b;
    border-radius: 6px;
    padding: 0.85rem 1rem;
    font-size: 0.8rem;
    color: #94a3b8;
  }

  .info-title {
    color: #cbd5e1;
    font-weight: 600;
    margin-bottom: 0.4rem;
  }

  .info-list {
    margin: 0;
    padding-left: 1.25rem;
    display: flex;
    flex-direction: column;
    gap: 0.3rem;
  }

  .token-box-wrapper {
    display: flex;
    flex-direction: column;
    gap: 0.4rem;
  }

  .token-label {
    font-size: 0.85rem;
    color: #94a3b8;
    font-weight: 600;
  }

  .token-input-group {
    display: flex;
    gap: 0.5rem;
  }

  .token-input {
    flex: 1;
    background: #090d16;
    border: 1px solid #0284c7;
    color: #38bdf8;
    padding: 0.6rem 0.85rem;
    border-radius: 6px;
    font-family: monospace;
    font-size: 0.85rem;
    overflow-x: auto;
  }

  .btn-copy {
    background: #0284c7;
    color: #ffffff;
    border: none;
    padding: 0 1.25rem;
    border-radius: 6px;
    font-size: 0.85rem;
    font-weight: 600;
    cursor: pointer;
    transition: background 0.15s;
    white-space: nowrap;
  }

  .btn-copy:hover {
    background: #0369a1;
  }

  .btn-copy--copied {
    background: #10b981;
  }

  .session-meta-grid {
    display: grid;
    grid-template-columns: repeat(2, 1fr);
    gap: 0.75rem;
    background: #090d16;
    border: 1px solid #1e293b;
    border-radius: 6px;
    padding: 0.85rem 1rem;
    font-size: 0.8rem;
  }

  .meta-item {
    display: flex;
    flex-direction: column;
    gap: 0.2rem;
  }

  .meta-title {
    color: #64748b;
    font-size: 0.75rem;
    font-weight: 600;
  }

  .meta-val {
    color: #f1f5f9;
  }

  .meta-val.mono {
    font-family: monospace;
    font-size: 0.75rem;
    word-break: break-all;
  }

  .snippet-accordion {
    background: #090d16;
    border: 1px solid #1e293b;
    border-radius: 6px;
    overflow: hidden;
    font-size: 0.82rem;
  }

  .snippet-summary {
    padding: 0.65rem 1rem;
    color: #38bdf8;
    cursor: pointer;
    font-weight: 600;
    user-select: none;
  }

  .snippet-content {
    padding: 0.75rem 1rem;
    border-top: 1px solid #1e293b;
  }

  .mcp-clients-tabs {
    display: flex;
    flex-wrap: wrap;
    gap: 0.35rem;
    margin-bottom: 0.65rem;
  }

  .mcp-client-tab {
    background: #1e293b;
    border: 1px solid #334155;
    color: #cbd5e1;
    border-radius: 4px;
    padding: 0.25rem 0.55rem;
    font-size: 0.72rem;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.15s ease;
  }

  .mcp-client-tab--active,
  .mcp-client-tab:hover {
    background: rgba(56, 189, 248, 0.16);
    border-color: #38bdf8;
    color: #38bdf8;
  }

  .snippet-instruction {
    margin: 0 0 0.5rem;
    color: #94a3b8;
  }

  .snippet-pre {
    margin: 0;
    background: #020617;
    border: 1px solid #1e293b;
    border-radius: 4px;
    padding: 0.75rem;
    overflow-x: auto;
    color: #a5f3fc;
    font-size: 0.78rem;
    font-family: monospace;
  }

  .modal-footer {
    display: flex;
    justify-content: flex-end;
    gap: 0.75rem;
    margin-top: 0.5rem;
  }

  .btn-cancel {
    background: #1e293b;
    color: #94a3b8;
    border: 1px solid #334155;
    padding: 0.6rem 1.25rem;
    border-radius: 6px;
    font-size: 0.85rem;
    font-weight: 600;
    cursor: pointer;
  }

  .btn-cancel:hover {
    color: #f8fafc;
    background: #334155;
  }

  .btn-generate,
  .btn-primary {
    background: #0284c7;
    color: #ffffff;
    border: none;
    padding: 0.6rem 1.25rem;
    border-radius: 6px;
    font-size: 0.85rem;
    font-weight: 600;
    cursor: pointer;
    display: flex;
    align-items: center;
    gap: 0.4rem;
  }

  .btn-generate:hover,
  .btn-primary:hover {
    background: #0369a1;
  }

  .btn-generate:disabled {
    opacity: 0.6;
    cursor: not-allowed;
  }

  .skill-info-banner {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.75rem;
    padding: 0.65rem 0.85rem;
    background: #090d16;
    border: 1px solid #1e293b;
    border-radius: 6px;
    font-size: 0.8rem;
    color: #cbd5e1;
    margin-top: 0.75rem;
  }

  .skill-info-text {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    flex-wrap: wrap;
  }

  .skill-mini-badge {
    background: rgba(56, 189, 248, 0.15);
    color: #38bdf8;
    border: 1px solid rgba(56, 189, 248, 0.3);
    border-radius: 4px;
    padding: 0.15rem 0.4rem;
    font-size: 0.72rem;
    font-weight: 700;
  }

  .skill-mini-actions {
    display: flex;
    align-items: center;
    gap: 0.4rem;
    flex-shrink: 0;
  }

  .btn-skill-mini {
    background: #1e293b;
    border: 1px solid #334155;
    color: #e2e8f0;
    padding: 0.3rem 0.6rem;
    border-radius: 4px;
    font-size: 0.75rem;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.2s ease;
  }

  .btn-skill-mini:hover:not(:disabled) {
    background: #334155;
    color: #38bdf8;
    border-color: #38bdf8;
  }

  .btn-skill-mini--copied {
    background: rgba(16, 185, 129, 0.2);
    border-color: #10b981;
    color: #34d399;
  }

  .skill-download-box {
    margin-top: 1rem;
    padding: 0.85rem 1rem;
    background: #090d16;
    border: 1px solid rgba(56, 189, 248, 0.25);
    border-radius: 6px;
    display: flex;
    flex-direction: column;
    gap: 0.5rem;
  }

  .skill-header {
    display: flex;
    align-items: center;
    gap: 0.5rem;
  }

  .skill-badge {
    background: rgba(56, 189, 248, 0.15);
    color: #38bdf8;
    border: 1px solid rgba(56, 189, 248, 0.3);
    border-radius: 4px;
    padding: 0.15rem 0.5rem;
    font-size: 0.75rem;
    font-weight: 700;
  }

  .skill-name {
    color: #f1f5f9;
    font-family: monospace;
    font-weight: 600;
    font-size: 0.85rem;
  }

  .skill-desc {
    margin: 0;
    font-size: 0.78rem;
    color: #94a3b8;
    line-height: 1.4;
  }

  .skill-actions {
    display: flex;
    gap: 0.5rem;
    margin-top: 0.25rem;
    flex-wrap: wrap;
  }

  .btn-skill-action {
    display: flex;
    align-items: center;
    gap: 0.35rem;
    padding: 0.45rem 0.85rem;
    border-radius: 4px;
    font-size: 0.78rem;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.2s ease;
  }

  .btn-skill-copy {
    background: #1e293b;
    border: 1px solid #334155;
    color: #f8fafc;
  }

  .btn-skill-copy:hover {
    background: #334155;
    border-color: #38bdf8;
    color: #38bdf8;
  }

  .btn-skill-action--copied {
    background: rgba(16, 185, 129, 0.2);
    border-color: #10b981;
    color: #34d399;
  }

  .btn-skill-download {
    background: rgba(56, 189, 248, 0.1);
    border: 1px solid rgba(56, 189, 248, 0.3);
    color: #38bdf8;
  }

  .btn-skill-download:hover:not(:disabled) {
    background: rgba(56, 189, 248, 0.2);
    border-color: #38bdf8;
  }

  @media (max-width: 640px) {
    .modal-body {
      padding: 1rem;
    }

    .target-field {
      flex-direction: column;
      align-items: flex-start;
      gap: 0.2rem;
    }

    .field-label {
      min-width: 0;
    }

    .session-meta-grid {
      grid-template-columns: 1fr;
    }

    .token-input-group,
    .skill-info-banner,
    .modal-footer {
      flex-wrap: wrap;
    }
  }
</style>
