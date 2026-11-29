<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  /* eslint-disable security/detect-object-injection, sonarjs/cognitive-complexity */
  import type { WebFigDynamic } from '@/types';
  import { ref, watch, computed, onMounted, onBeforeUnmount } from 'vue';
  import { useAuthStore, ROLE_POLICY_MATRIX } from '@/stores/useAuthStore';
  import { useI18n } from '@/composables/useI18n';
  import { evaluatePolicyAccess, type RbacAuthEvaluator } from '@/router/rbacPolicy';
  import type { FirewallRuleItem } from '@/types';

  const { t } = useI18n();

  const props = defineProps<{
    isOpen: boolean;
    isEditing: boolean;
    tableType: 'filter' | 'nat' | 'mangle' | 'raw';
    proto?: 'ip' | 'ipv6';
    initialRule?: FirewallRuleItem | null;
    existingRules: FirewallRuleItem[];
  }>();

  const emit = defineEmits<{
    (e: 'close'): void;
    (e: 'save', payload: WebFigDynamic): void;
  }>();

  const isMakerCheckerRole = computed(() => {
    try {
      const authStore = useAuthStore();
      if (!authStore.currentRole && !authStore.user) return false;
      const evaluator: RbacAuthEvaluator = authStore.user
        ? authStore
        : {
            user: null,
            currentRole: authStore.currentRole,
            isFeatureEnabled: authStore.isFeatureEnabled,
            canUseUserFeature: (actionKey: string, requireWrite = false): boolean => {
              const role = authStore.currentRole;
              if (!role || role === 'SERVICE_ACCOUNT') return false;
              if (role === 'SUPERADMIN_GLOBAL') return true;
              const rolePolicies = ROLE_POLICY_MATRIX[role] as Record<string, string> | undefined;
              const level = rolePolicies?.[actionKey] ?? 'DENY';
              if (level === 'DENY') return false;
              if (level === 'READ_ONLY') return !requireWrite;
              return true;
            },
          };
      const canApproveMakerChecker = evaluatePolicyAccess(
        { requiredAction: 'APPROVE_MAKER_CHECKER', requiredWrite: false },
        evaluator,
        false,
      );
      const canWriteFirewall = evaluatePolicyAccess(
        { requiredAction: 'CRITICAL_NETWORK_ACTIONS', requiredWrite: true },
        evaluator,
        false,
      );
      return canWriteFirewall && !canApproveMakerChecker;
    } catch {
      return false;
    }
  });

  const chain = ref('forward');
  const action = ref('accept');
  const protocol = ref('any');
  const srcAddress = ref('');
  const dstAddress = ref('');
  const srcPort = ref('');
  const dstPort = ref('');
  const inInterface = ref('');
  const outInterface = ref('');
  const toAddresses = ref('');
  const toPorts = ref('');
  const placeBefore = ref('');
  const comment = ref('');
  const disabled = ref(false);

  // Opciones de cadena según el tipo de tabla
  const chainOptions = computed(() => {
    switch (props.tableType) {
      case 'nat':
        return [
          { value: 'srcnat', label: t('webfig.modals.firewall_rule.chain_srcnat') },
          { value: 'dstnat', label: t('webfig.modals.firewall_rule.chain_dstnat') },
        ];
      case 'mangle':
        return [
          { value: 'prerouting', label: 'prerouting' },
          { value: 'input', label: 'input' },
          { value: 'forward', label: 'forward' },
          { value: 'output', label: 'output' },
          { value: 'postrouting', label: 'postrouting' },
        ];
      case 'raw':
        return [
          { value: 'prerouting', label: 'prerouting' },
          { value: 'output', label: 'output' },
        ];
      case 'filter':
      default:
        return [
          { value: 'input', label: t('webfig.modals.firewall_rule.chain_input') },
          { value: 'forward', label: t('webfig.modals.firewall_rule.chain_forward') },
          { value: 'output', label: t('webfig.modals.firewall_rule.chain_output') },
        ];
    }
  });

  // Opciones de acción según el tipo de tabla
  const actionOptions = computed(() => {
    switch (props.tableType) {
      case 'nat':
        return [
          { value: 'masquerade', label: t('webfig.modals.firewall_rule.act_masquerade') },
          { value: 'dst-nat', label: t('webfig.modals.firewall_rule.act_dst_nat') },
          { value: 'src-nat', label: t('webfig.modals.firewall_rule.act_src_nat') },
          { value: 'redirect', label: t('webfig.modals.firewall_rule.act_redirect') },
        ];
      case 'mangle':
        return [
          { value: 'mark-packet', label: t('webfig.modals.firewall_rule.act_mark_packet') },
          {
            value: 'mark-connection',
            label: t('webfig.modals.firewall_rule.act_mark_connection'),
          },
          { value: 'mark-routing', label: t('webfig.modals.firewall_rule.act_mark_routing') },
          { value: 'change-mss', label: t('webfig.modals.firewall_rule.act_change_mss') },
          { value: 'accept', label: 'accept' },
        ];
      case 'raw':
        return [
          { value: 'drop', label: t('webfig.modals.firewall_rule.act_drop_raw') },
          { value: 'accept', label: 'accept' },
          { value: 'jump', label: t('webfig.modals.firewall_rule.act_jump') },
        ];
      case 'filter':
      default:
        return [
          { value: 'accept', label: t('webfig.modals.firewall_rule.act_accept') },
          { value: 'drop', label: t('webfig.modals.firewall_rule.act_drop') },
          { value: 'reject', label: t('webfig.modals.firewall_rule.act_reject') },
          {
            value: 'fasttrack-connection',
            label: t('webfig.modals.firewall_rule.act_fasttrack'),
          },
          { value: 'jump', label: t('webfig.modals.firewall_rule.act_jump') },
          { value: 'return', label: t('webfig.modals.firewall_rule.act_return') },
          { value: 'log', label: t('webfig.modals.firewall_rule.act_log') },
        ];
    }
  });

  const isInputDropCritical = computed(() => {
    return chain.value === 'input' && (action.value === 'drop' || action.value === 'reject');
  });

  function strField(r: WebFigDynamic | undefined, key: string, fallback = ''): string {
    const val = r?.[key];
    return typeof val === 'string' && val.length > 0
      ? val
      : val != null && typeof val !== 'object'
        ? String(val)
        : fallback;
  }

  function applyRuleDefaults(r?: WebFigDynamic) {
    chain.value = strField(r, 'chain', chainOptions.value[0]?.value || 'forward');
    action.value = strField(r, 'action', actionOptions.value[0]?.value || 'accept');
    protocol.value = strField(r, 'protocol', 'any');
    srcAddress.value = strField(r, 'src_address');
    dstAddress.value = strField(r, 'dst_address');
    srcPort.value = strField(r, 'src_port');
    dstPort.value = strField(r, 'dst_port');
    inInterface.value = strField(r, 'in_interface');
    outInterface.value = strField(r, 'out_interface');
    toAddresses.value = strField(r, 'to_addresses');
    toPorts.value = strField(r, 'to_ports');
    comment.value = strField(r, 'comment');
    disabled.value = Boolean(r?.disabled);
    placeBefore.value = '';
  }

  watch(
    () => props.isOpen,
    (open) => {
      if (open) {
        applyRuleDefaults(
          props.isEditing && props.initialRule
            ? (props.initialRule as unknown as WebFigDynamic)
            : undefined,
        );
      }
    },
    { immediate: true },
  );

  function handleKeydown(e: KeyboardEvent) {
    if (e.key === 'Escape' && props.isOpen) {
      emit('close');
    }
  }

  onMounted(() => {
    if (typeof window !== 'undefined') {
      window.addEventListener('keydown', handleKeydown);
    }
  });

  onBeforeUnmount(() => {
    if (typeof window !== 'undefined') {
      window.removeEventListener('keydown', handleKeydown);
    }
  });

  function handleSubmit() {
    const payload: WebFigDynamic = {
      chain: chain.value,
      action: action.value,
      disabled: disabled.value,
    };

    if (protocol.value && protocol.value !== 'any') payload.protocol = protocol.value;
    const textFields: Array<[string, string]> = [
      ['src_address', srcAddress.value],
      ['dst_address', dstAddress.value],
      ['src_port', srcPort.value],
      ['dst_port', dstPort.value],
      ['in_interface', inInterface.value],
      ['out_interface', outInterface.value],
      ['comment', comment.value],
    ];
    for (const [key, val] of textFields) {
      if (val.trim()) payload[key] = val.trim();
    }

    // Parámetros NAT / Redirect
    if ((action.value === 'dst-nat' || action.value === 'src-nat') && toAddresses.value.trim()) {
      payload.to_addresses = toAddresses.value.trim();
    }
    if (
      (action.value === 'dst-nat' || action.value === 'src-nat' || action.value === 'redirect') &&
      toPorts.value.trim()
    ) {
      payload.to_ports = toPorts.value.trim();
    }

    // Posicionamiento antes de otra regla
    if (!props.isEditing && placeBefore.value) {
      payload.place_before = placeBefore.value;
    }

    emit('save', payload);
  }
</script>

<template>
  <div
    v-if="isOpen"
    class="modal-backdrop"
    role="dialog"
    aria-modal="true"
    aria-labelledby="rule-modal-title"
    @click.self="emit('close')"
  >
    <div class="modal-card" @click.stop>
      <header class="modal-header">
        <div>
          <h3 id="rule-modal-title" class="modal-title">
            {{
              isEditing
                ? t('webfig.modals.firewall_rule.title_edit')
                : t('webfig.modals.firewall_rule.title_new')
            }}
            <span class="table-badge"
              >[{{ proto === 'ipv6' ? 'IPv6' : 'IPv4' }} / {{ tableType.toUpperCase() }}]</span
            >
          </h3>
          <p class="modal-subtitle">
            {{
              isMakerCheckerRole
                ? t('webfig.modals.firewall_rule.subtitle_mc')
                : t('webfig.modals.firewall_rule.subtitle_safemode')
            }}
          </p>
        </div>
        <button
          type="button"
          class="btn-close"
          :aria-label="t('webfig.modals.firewall_rule.close_aria')"
          @click="emit('close')"
        >
          ✕
        </button>
      </header>

      <!-- Alerta crítica ante regla drop en input -->
      <div v-if="isInputDropCritical" class="critical-warning" role="alert">
        <span class="warning-icon">⚠️</span>
        <div class="warning-text">
          <strong>{{ t('webfig.modals.firewall_rule.critical_strong') }}</strong>
          {{ t('webfig.modals.firewall_rule.critical_body') }}
        </div>
      </div>

      <form class="modal-form" @submit.prevent="handleSubmit">
        <div class="form-grid">
          <!-- Cadena (Chain) -->
          <div class="form-group">
            <label for="rule-chain" class="form-label">{{
              t('webfig.modals.firewall_rule.lbl_chain')
            }}</label>
            <select id="rule-chain" v-model="chain" class="form-select font-tabular" required>
              <option v-for="opt in chainOptions" :key="opt.value" :value="opt.value">
                {{ opt.label }}
              </option>
            </select>
          </div>

          <!-- Acción (Action) -->
          <div class="form-group">
            <label for="rule-action" class="form-label">{{
              t('webfig.modals.firewall_rule.lbl_action')
            }}</label>
            <select id="rule-action" v-model="action" class="form-select font-tabular" required>
              <option v-for="opt in actionOptions" :key="opt.value" :value="opt.value">
                {{ opt.label }}
              </option>
            </select>
          </div>

          <!-- Protocolo -->
          <div class="form-group">
            <label for="rule-protocol" class="form-label">{{
              t('webfig.modals.firewall_rule.lbl_protocol')
            }}</label>
            <select id="rule-protocol" v-model="protocol" class="form-select font-tabular">
              <option value="any">{{ t('webfig.modals.firewall_rule.opt_proto_any') }}</option>
              <option value="tcp">tcp (6)</option>
              <option value="udp">udp (17)</option>
              <option value="icmp">icmp (1)</option>
              <option value="icmpv6">icmpv6 (58)</option>
              <option value="gre">gre (47)</option>
              <option value="esp">esp (50)</option>
            </select>
          </div>

          <!-- Src Address -->
          <div class="form-group">
            <label for="rule-src-addr" class="form-label">{{
              t('webfig.modals.firewall_rule.lbl_src_addr')
            }}</label>
            <input
              id="rule-src-addr"
              v-model="srcAddress"
              type="text"
              class="form-input font-tabular"
              :placeholder="
                proto === 'ipv6'
                  ? t('webfig.modals.firewall_rule.ph_src_addr_v6')
                  : t('webfig.modals.firewall_rule.ph_src_addr_v4')
              "
            />
          </div>

          <!-- Dst Address -->
          <div class="form-group">
            <label for="rule-dst-addr" class="form-label">{{
              t('webfig.modals.firewall_rule.lbl_dst_addr')
            }}</label>
            <input
              id="rule-dst-addr"
              v-model="dstAddress"
              type="text"
              class="form-input font-tabular"
              :placeholder="
                proto === 'ipv6'
                  ? t('webfig.modals.firewall_rule.ph_dst_addr_v6')
                  : t('webfig.modals.firewall_rule.ph_dst_addr_v4')
              "
            />
          </div>

          <!-- Dst Port (solo si proto es tcp o udp) -->
          <div class="form-group">
            <label for="rule-dst-port" class="form-label">{{
              t('webfig.modals.firewall_rule.lbl_dst_port')
            }}</label>
            <input
              id="rule-dst-port"
              v-model="dstPort"
              type="text"
              class="form-input font-tabular"
              :placeholder="t('webfig.modals.firewall_rule.ph_dst_port')"
            />
          </div>

          <!-- In-Interface -->
          <div class="form-group">
            <label for="rule-in-iface" class="form-label">{{
              t('webfig.modals.firewall_rule.lbl_in_iface')
            }}</label>
            <input
              id="rule-in-iface"
              v-model="inInterface"
              type="text"
              class="form-input font-tabular"
              :placeholder="t('webfig.modals.firewall_rule.ph_in_iface')"
            />
          </div>

          <!-- Out-Interface -->
          <div class="form-group">
            <label for="rule-out-iface" class="form-label">{{
              t('webfig.modals.firewall_rule.lbl_out_iface')
            }}</label>
            <input
              id="rule-out-iface"
              v-model="outInterface"
              type="text"
              class="form-input font-tabular"
              :placeholder="t('webfig.modals.firewall_rule.ph_out_iface')"
            />
          </div>

          <!-- Campos condicionales para Src-NAT / Dst-NAT / Redirect -->
          <template v-if="action === 'src-nat' || action === 'dst-nat' || action === 'redirect'">
            <div v-if="action === 'src-nat' || action === 'dst-nat'" class="form-group">
              <label for="rule-to-addr" class="form-label">
                {{
                  action === 'src-nat'
                    ? t('webfig.modals.firewall_rule.lbl_to_addr_src')
                    : t('webfig.modals.firewall_rule.lbl_to_addr_dst')
                }}
              </label>
              <input
                id="rule-to-addr"
                v-model="toAddresses"
                type="text"
                class="form-input font-tabular"
                :placeholder="t('webfig.modals.firewall_rule.ph_to_addr')"
                required
              />
            </div>
            <div class="form-group">
              <label for="rule-to-ports" class="form-label">
                {{
                  action === 'src-nat'
                    ? t('webfig.modals.firewall_rule.lbl_to_ports_src')
                    : t('webfig.modals.firewall_rule.lbl_to_ports_dst')
                }}
              </label>
              <input
                id="rule-to-ports"
                v-model="toPorts"
                type="text"
                class="form-input font-tabular"
                :placeholder="t('webfig.modals.firewall_rule.ph_to_ports')"
              />
            </div>
          </template>

          <!-- Posicionamiento place-before (solo al crear) -->
          <div v-if="!isEditing && existingRules.length > 0" class="form-group form-group--full">
            <label for="rule-place-before" class="form-label">{{
              t('webfig.modals.firewall_rule.lbl_place_before')
            }}</label>
            <select id="rule-place-before" v-model="placeBefore" class="form-select font-tabular">
              <option value="">{{ t('webfig.modals.firewall_rule.opt_place_end') }}</option>
              <option v-for="r in existingRules" :key="r.id" :value="r.id">
                {{ t('webfig.modals.firewall_rule.rule_prefix') }} {{ r.id }} — [{{ r.chain }}]
                {{ r.action }} ({{ r.comment || t('webfig.modals.firewall_rule.no_comment') }})
              </option>
            </select>
          </div>

          <!-- Comentario Obligatorio -->
          <div class="form-group form-group--full">
            <label for="rule-comment" class="form-label">{{
              t('webfig.modals.firewall_rule.lbl_comment')
            }}</label>
            <input
              id="rule-comment"
              v-model="comment"
              type="text"
              class="form-input"
              :placeholder="t('webfig.modals.firewall_rule.ph_comment')"
              required
            />
          </div>

          <!-- Switch Deshabilitada -->
          <div class="form-group form-group--full">
            <label class="checkbox-label">
              <input v-model="disabled" type="checkbox" class="form-checkbox" />
              <span>{{ t('webfig.modals.firewall_rule.lbl_disabled') }}</span>
            </label>
          </div>
        </div>

        <footer class="modal-footer">
          <button type="button" class="btn-cancel" @click="emit('close')">
            {{ t('common.cancel') }}
          </button>
          <button type="submit" class="btn-submit">
            {{
              isMakerCheckerRole
                ? t('webfig.modals.firewall_rule.btn_submit_mc')
                : isEditing
                  ? t('common.save_changes')
                  : t('webfig.modals.firewall_rule.btn_submit_apply')
            }}
          </button>
        </footer>
      </form>
    </div>
  </div>
</template>

<style scoped>
  .modal-backdrop {
    position: fixed;
    top: 0;
    left: 0;
    width: 100vw;
    height: 100vh;
    background-color: rgba(5, 10, 20, 0.85);
    backdrop-filter: blur(4px);
    display: flex;
    justify-content: center;
    align-items: center;
    z-index: 1000;
    padding: 16px;
    box-sizing: border-box;
  }

  .modal-card {
    background-color: var(--rg-bg-card, #0d1527);
    border: 1px solid var(--rg-border, #1e293b);
    border-radius: var(--rg-radius-lg, 12px);
    width: 100%;
    max-width: 680px;
    max-height: 90vh;
    overflow-y: auto;
    box-shadow: 0 16px 40px rgba(0, 0, 0, 0.6);
    display: flex;
    flex-direction: column;
  }

  .modal-header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    padding: 16px 20px;
    border-bottom: 1px solid var(--rg-border, #1e293b);
  }

  .modal-title {
    margin: 0;
    font-size: 1.15rem;
    font-weight: 700;
    color: var(--rg-text-primary, #f8fafc);
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .table-badge {
    background-color: rgba(0, 210, 255, 0.15);
    color: var(--rg-accent-cyan, #00d2ff);
    font-size: 0.8rem;
    padding: 2px 8px;
    border-radius: 4px;
    font-family: monospace;
  }

  .modal-subtitle {
    margin: 4px 0 0 0;
    font-size: 0.82rem;
    color: var(--rg-text-secondary, #94a3b8);
  }

  .btn-close {
    background: transparent;
    border: none;
    color: var(--rg-text-secondary, #94a3b8);
    font-size: 1.25rem;
    cursor: pointer;
    line-height: 1;
    padding: 4px;
  }

  .btn-close:hover {
    color: var(--rg-text-primary, #f8fafc);
  }

  .critical-warning {
    margin: 16px 20px 0 20px;
    background-color: rgba(239, 68, 68, 0.15);
    border: 1px solid #ef4444;
    border-radius: var(--rg-radius-md, 8px);
    padding: 12px;
    display: flex;
    gap: 10px;
    align-items: flex-start;
    color: #fca5a5;
    font-size: 0.85rem;
  }

  .modal-form {
    padding: 20px;
    display: flex;
    flex-direction: column;
    gap: 20px;
  }

  .form-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 16px;
  }

  .form-group--full {
    grid-column: 1 / -1;
  }

  .form-label {
    display: block;
    margin-bottom: 6px;
    font-size: 0.82rem;
    font-weight: 600;
    color: var(--rg-text-secondary, #94a3b8);
  }

  .form-input,
  .form-select {
    width: 100%;
    padding: 8px 12px;
    background-color: var(--rg-bg-input, #090e1a);
    border: 1px solid var(--rg-border, #1e293b);
    border-radius: var(--rg-radius-md, 8px);
    color: var(--rg-text-primary, #f8fafc);
    font-size: 0.9rem;
    box-sizing: border-box;
    transition: border-color 0.2s;
  }

  .form-input:focus,
  .form-select:focus {
    outline: none;
    border-color: var(--rg-accent-cyan, #00d2ff);
  }

  .font-tabular {
    font-family: monospace;
  }

  .checkbox-label {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 0.85rem;
    color: var(--rg-text-secondary, #94a3b8);
    cursor: pointer;
  }

  .form-checkbox {
    width: 16px;
    height: 16px;
    accent-color: var(--rg-accent-cyan, #00d2ff);
  }

  .modal-footer {
    display: flex;
    justify-content: flex-end;
    gap: 12px;
    padding-top: 12px;
    border-top: 1px solid var(--rg-border, #1e293b);
  }

  .btn-cancel {
    padding: 8px 16px;
    background-color: transparent;
    border: 1px solid var(--rg-border, #1e293b);
    border-radius: var(--rg-radius-md, 8px);
    color: var(--rg-text-secondary, #94a3b8);
    font-weight: 600;
    cursor: pointer;
  }

  .btn-cancel:hover {
    background-color: rgba(255, 255, 255, 0.05);
  }

  .btn-submit {
    padding: 8px 20px;
    background: linear-gradient(135deg, #00d2ff, #0077b6);
    border: none;
    border-radius: var(--rg-radius-md, 8px);
    color: #ffffff;
    font-weight: 600;
    cursor: pointer;
    box-shadow: 0 2px 8px rgba(0, 210, 255, 0.3);
  }

  .btn-submit:hover {
    filter: brightness(1.1);
  }

  @media (max-width: 600px) {
    .form-grid {
      grid-template-columns: 1fr;
    }
  }
</style>
