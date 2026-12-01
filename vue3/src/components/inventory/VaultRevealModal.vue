<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue';
  import { http, extractApiErrorMessage } from '@/api/httpClient';
  import { useAuthStore } from '@/stores/useAuthStore';
  import { useI18n } from '@/composables/useI18n';
  import { useManagedTimers } from '@/composables/useManagedTimers';
  import RgStepUp2FAModal from '@/components/common/RgStepUp2FAModal.vue';
  import RgConfirmModal from '@/components/common/RgConfirmModal.vue';
  import type { RouterItem, VaultSecretData } from '@/types';

  const props = defineProps<{
    isOpen: boolean;
    router: RouterItem | null;
  }>();

  const emit = defineEmits<{
    (e: 'close'): void;
    (e: 'rotated', routerId: string): void;
    (e: 'repinned', routerId: string): void;
  }>();

  const authStore = useAuthStore();
  const { t } = useI18n();
  const { setManagedTimeout } = useManagedTimers();

  const isRoleAuthorized = computed(() => {
    const r = authStore.currentRole;
    return r === 'SUPERADMIN_GLOBAL' || r === 'TENANT_ADMIN';
  });

  const isUnlocked = ref(false);
  const isLoading = ref(false);
  const isOperating = ref(false);
  const errorMessage = ref('');
  const successMessage = ref('');

  // Formulario Step-Up
  const consultationReason = ref('');
  const totpCode = ref('');
  const isRotateStepUpOpen = ref(false);
  const rotateStepUpError = ref('');

  // Datos de la bóveda
  const vaultData = ref<VaultSecretData | null>(null);

  const remainingSeconds = ref(30);
  const isCopied = ref(false);
  let countdownTimer: ReturnType<typeof setInterval> | null = null;

  function purgeSecretMemory() {
    // Autodestrucción en memoria RAM
    if (vaultData.value) {
      vaultData.value.current_password = '';
      vaultData.value.previous_password = '';
      vaultData.value = null;
    }
    isUnlocked.value = false;
    totpCode.value = '';
    consultationReason.value = '';
    stopCountdown();
  }

  function startPurgeTimer(seconds = 30) {
    stopCountdown();
    remainingSeconds.value = seconds;
    countdownTimer = setInterval(() => {
      if (remainingSeconds.value > 1) {
        remainingSeconds.value--;
      } else {
        remainingSeconds.value = 0;
        purgeSecretMemory();
        successMessage.value = t(
          'vault_modal.msg_purged_30s',
          'El secreto fue purgado automáticamente de la memoria RAM (30s cumplidos).',
        );
      }
    }, 1000);
  }

  function stopCountdown() {
    if (countdownTimer) {
      clearInterval(countdownTimer);
      countdownTimer = null;
    }
  }

  async function handleRevealSubmit() {
    if (!props.router) return;
    if (!consultationReason.value.trim() || totpCode.value.length !== 6) {
      errorMessage.value = t(
        'vault_modal.err_missing_fields',
        'El motivo y el código TOTP de 6 dígitos son obligatorios.',
      );
      return;
    }

    isLoading.value = true;
    errorMessage.value = '';

    try {
      const res = await http.post<VaultSecretData>(
        `/api/v1/inventory/routers/${props.router.id}/vault/reveal`,
        {
          reason: consultationReason.value.trim(),
          totp_code: totpCode.value,
        },
        { skipAuthRefresh: true },
      );

      vaultData.value = res.data;
      isUnlocked.value = true;
      startPurgeTimer(vaultData.value?.display_ttl_seconds ?? 30);
    } catch (err: unknown) {
      const e = err as {
        detail?: string;
        response?: { data?: { detail?: string } };
        message?: string;
      };
      errorMessage.value =
        e.detail ||
        e.response?.data?.detail ||
        e.message ||
        t('vault_modal.err_reveal_failed', 'Código 2FA incorrecto o error al consultar la bóveda.');
      isUnlocked.value = false;
      vaultData.value = null;
    } finally {
      isLoading.value = false;
    }
  }

  async function copyToClipboard(text?: string) {
    if (!text || typeof navigator === 'undefined') return;
    try {
      await navigator.clipboard.writeText(text);
      isCopied.value = true;
      setManagedTimeout(() => {
        isCopied.value = false;
      }, 2500);
    } catch {
      // Fallback
    }
  }

  function closeRotateStepUpModal() {
    isRotateStepUpOpen.value = false;
    rotateStepUpError.value = '';
  }

  const pendingVaultAction = ref<'rotate' | 'repin' | null>(null);

  const confirmVaultMessage = computed(() => {
    if (pendingVaultAction.value === 'rotate') {
      return t(
        'vault_modal.confirm_rotate',
        '¿Deseas rotar inmediatamente la clave API de este router en MikroTik y actualizar la Bóveda?',
      );
    }
    if (pendingVaultAction.value === 'repin') {
      return t(
        'vault_modal.confirm_repin',
        '¿Confirmas el Re-Pinning del certificado SSL TOFU de este router?',
      );
    }
    return '';
  });

  function handleRotateApiKey() {
    if (!props.router) return;
    pendingVaultAction.value = 'rotate';
  }

  async function confirmPendingVaultAction() {
    const action = pendingVaultAction.value;
    pendingVaultAction.value = null;
    if (!props.router || !action) return;
    if (action === 'rotate') {
      errorMessage.value = '';
      rotateStepUpError.value = '';
      isRotateStepUpOpen.value = true;
      return;
    }
    await executeRepinSsl();
  }

  async function handleRotateStepUpSubmit(code: string) {
    if (!props.router) return;
    isOperating.value = true;
    errorMessage.value = '';
    rotateStepUpError.value = '';
    try {
      await http.post(
        `/api/v1/inventory/routers/${props.router.id}/vault/rotate-now`,
        {
          totp_code: code,
        },
        { skipAuthRefresh: true },
      );
      closeRotateStepUpModal();
      successMessage.value = t(
        'vault_modal.msg_rotate_success',
        'Rotación de clave API ejecutada exitosamente.',
      );
      emit('rotated', props.router.id);
      purgeSecretMemory();
    } catch (err: unknown) {
      const msg = extractApiErrorMessage(
        err,
        t('vault_modal.err_rotate_failed', 'Error al rotar la clave de la API.'),
      );
      rotateStepUpError.value = msg;
      errorMessage.value = msg;
    } finally {
      isOperating.value = false;
    }
  }

  function handleRepinSsl() {
    if (!props.router) return;
    pendingVaultAction.value = 'repin';
  }

  async function executeRepinSsl() {
    if (!props.router) return;
    isOperating.value = true;
    errorMessage.value = '';
    try {
      await http.post(`/api/v1/inventory/routers/${props.router.id}/repin-ssl`, undefined, {
        skipAuthRefresh: true,
      });
      successMessage.value = t(
        'vault_modal.msg_repin_success',
        'Certificado SSL re-anclado (Pinned) correctamente.',
      );
      emit('repinned', props.router.id);
    } catch (err: unknown) {
      const error = err as {
        message?: string;
        detail?: string;
        response?: { data?: { detail?: string } };
      };
      errorMessage.value =
        error.detail ||
        error.response?.data?.detail ||
        error.message ||
        t('vault_modal.err_repin_failed', 'Error al re-anclar certificado SSL.');
    } finally {
      isOperating.value = false;
    }
  }

  function handleCloseModal() {
    closeRotateStepUpModal();
    purgeSecretMemory();
    emit('close');
  }

  function handleEscapeKey(e: KeyboardEvent): void {
    if (e.key === 'Escape' && props.isOpen) {
      if (isRotateStepUpOpen.value) {
        closeRotateStepUpModal();
        return;
      }
      handleCloseModal();
    }
  }

  watch(
    () => props.isOpen,
    (open) => {
      if (!open) {
        closeRotateStepUpModal();
        purgeSecretMemory();
      } else {
        errorMessage.value = '';
        successMessage.value = '';
        closeRotateStepUpModal();
      }
    },
  );

  onMounted(() => {
    if (typeof window !== 'undefined') {
      window.addEventListener('keydown', handleEscapeKey);
    }
  });

  onBeforeUnmount(() => {
    if (typeof window !== 'undefined') {
      window.removeEventListener('keydown', handleEscapeKey);
    }
    purgeSecretMemory();
  });
</script>

<template>
  <div v-if="isOpen" class="rg-modal-backdrop" @click.self="handleCloseModal">
    <div class="rg-vault-modal" role="dialog" aria-modal="true" aria-labelledby="vault-modal-title">
      <header class="modal-header">
        <div>
          <h2 id="vault-modal-title" class="modal-title">
            {{ t('vault_modal.title', '🔐 Bóveda Criptográfica MikroTik (Step-Up 2FA)') }}
          </h2>
          <p v-if="router" class="modal-subtitle">
            {{ t('vault_modal.router_prefix', 'Router:') }}
            <strong>{{ router.display_name }}</strong> ({{ router.ip_address }})
          </p>
        </div>
        <button
          type="button"
          class="btn-close"
          :aria-label="t('vault_modal.close_aria', 'Cerrar modal de bóveda')"
          @click="handleCloseModal"
        >
          ✕
        </button>
      </header>

      <div class="modal-body">
        <!-- Control de rol RBAC estricto -->
        <div v-if="!isRoleAuthorized" class="banner banner--error" role="alert">
          {{ t('vault_modal.rbac_denied_prefix', '⛔ Acceso denegado: Solo los roles') }}
          <strong>SUPERADMIN_GLOBAL</strong> {{ t('common.and', 'y') }}
          <strong>TENANT_ADMIN</strong>
          {{
            t(
              'vault_modal.rbac_denied_suffix',
              'tienen autorización para consultar la Bóveda de credenciales.',
            )
          }}
        </div>

        <div v-else>
          <div v-if="errorMessage" class="banner banner--error" role="alert">
            {{ errorMessage }}
          </div>
          <div v-if="successMessage" class="banner banner--success" role="status">
            {{ successMessage }}
          </div>

          <!-- Información estática de rotación -->
          <div class="vault-meta-grid">
            <div class="meta-item">
              <span class="meta-label">{{
                t('vault_modal.api_username_label', 'Usuario API MikroTik:')
              }}</span>
              <strong class="meta-value">{{ vaultData?.api_username || 'rosgrid_svc' }}</strong>
            </div>
            <div class="meta-item">
              <span class="meta-label">{{
                t('vault_modal.password_state_label', 'Estado de Contraseña:')
              }}</span>
              <span class="meta-value">••••••••••••••••••••••••</span>
            </div>
          </div>

          <!-- ESTADO 1: Formulario Step-Up 2FA (Bloqueado) -->
          <div v-if="!isUnlocked" class="stepup-box">
            <h3 class="stepup-title">
              {{ t('vault_modal.stepup_title', 'Desafío Step-Up Requerido') }}
            </h3>
            <p class="stepup-desc">
              {{
                t(
                  'vault_modal.stepup_desc',
                  'Para revelar las claves de acceso de este equipo debes justificar la acción e introducir tu código 2FA TOTP actual.',
                )
              }}
            </p>

            <form class="stepup-form" @submit.prevent="handleRevealSubmit">
              <div class="form-group">
                <label for="consult-reason" class="form-label">
                  {{
                    t('vault_modal.reason_label', 'Motivo de Consulta (Auditoría Forense WORM) *')
                  }}
                </label>
                <input
                  id="consult-reason"
                  v-model="consultationReason"
                  type="text"
                  required
                  :placeholder="
                    t(
                      'vault_modal.reason_placeholder',
                      'ej. Mantenimiento urgente o cambio de infraestructura',
                    )
                  "
                  class="form-input"
                />
              </div>

              <div class="form-group">
                <label for="vault-totp" class="form-label">
                  {{ t('vault_modal.totp_label', 'Código 2FA TOTP (6 dígitos) *') }}
                </label>
                <input
                  id="vault-totp"
                  v-model="totpCode"
                  type="text"
                  inputmode="numeric"
                  pattern="[0-9]{6}"
                  maxlength="6"
                  required
                  placeholder="000000"
                  class="form-input form-input--totp"
                />
              </div>

              <div class="form-actions">
                <button
                  type="submit"
                  class="btn-reveal"
                  :disabled="isLoading || totpCode.length !== 6 || !consultationReason.trim()"
                >
                  {{
                    isLoading
                      ? t('vault_modal.verifying_btn', 'Verificando...')
                      : t('vault_modal.reveal_btn', '🔓 Revelar Credenciales (30s)')
                  }}
                </button>
              </div>
            </form>
          </div>

          <!-- ESTADO 2: Revelación Temporal con Autodestrucción en 30s -->
          <div v-else class="revealed-box">
            <div class="purge-timer-banner">
              <span>{{
                t('vault_modal.purge_banner', '⚠️ Autodestrucción de memoria RAM en:')
              }}</span>
              <strong class="timer-seconds">{{ remainingSeconds }}s</strong>
            </div>

            <div class="secret-field">
              <label class="form-label">{{
                t('vault_modal.current_password_label', 'Contraseña API Actual:')
              }}</label>
              <div class="secret-input-row">
                <code class="secret-text">{{ vaultData?.current_password }}</code>
                <button
                  type="button"
                  class="btn-copy"
                  :aria-label="t('vault_modal.copy_aria', 'Copiar contraseña al portapapeles')"
                  @click="copyToClipboard(vaultData?.current_password)"
                >
                  {{
                    isCopied
                      ? t('vault_modal.copied_btn', '✓ Copiado')
                      : t('vault_modal.copy_btn', 'Copiar')
                  }}
                </button>
              </div>
            </div>

            <div v-if="vaultData?.previous_password" class="secret-field">
              <label class="form-label">{{
                t('vault_modal.prev_password_label', 'Contraseña API Anterior (Histórica):')
              }}</label>
              <div class="secret-input-row">
                <code class="secret-text secret-text--prev">{{
                  vaultData?.previous_password
                }}</code>
              </div>
            </div>
          </div>

          <!-- Acciones Operativas de Bóveda -->
          <div class="vault-operations">
            <h4 class="ops-title">
              {{ t('vault_modal.ops_title', 'Operaciones Criptográficas en Caliente') }}
            </h4>
            <div class="ops-buttons">
              <button
                type="button"
                class="btn-op btn-op--rotate"
                :disabled="isOperating"
                @click="handleRotateApiKey"
              >
                {{ t('vault_modal.rotate_btn', '🔄 Rotar Clave API Ahora') }}
              </button>
              <button
                type="button"
                class="btn-op btn-op--repin"
                :disabled="isOperating"
                @click="handleRepinSsl"
              >
                {{ t('vault_modal.repin_btn', '📌 Re-Pin SSL TOFU') }}
              </button>
            </div>
          </div>
        </div>
      </div>

      <footer class="modal-footer">
        <button type="button" class="btn-close-modal" @click="handleCloseModal">
          {{ t('vault_modal.close_btn', 'Cerrar Bóveda') }}
        </button>
      </footer>
    </div>

    <RgStepUp2FAModal
      :is-open="isRotateStepUpOpen"
      :title="t('vault_modal.stepup_rotate_title', 'Autorización 2FA — Rotar Clave API')"
      :description="
        t(
          'vault_modal.stepup_rotate_desc',
          'Ingresa un código TOTP vigente de 6 dígitos para rotar inmediatamente la clave API en MikroTik y la Bóveda.',
        )
      "
      :error-message="rotateStepUpError"
      @submit-totp="handleRotateStepUpSubmit"
      @close="closeRotateStepUpModal"
    />

    <RgConfirmModal
      :is-open="Boolean(pendingVaultAction)"
      :title="t('common.confirm', 'Confirmar')"
      :message="confirmVaultMessage"
      variant="warning"
      :is-busy="isOperating"
      @confirm="confirmPendingVaultAction"
      @cancel="pendingVaultAction = null"
    />
  </div>
</template>

<style scoped>
  .rg-modal-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(11, 15, 25, 0.85);
    backdrop-filter: blur(4px);
    display: flex;
    align-items: center;
    justify-content: center;
    z-index: 1050;
    padding: 16px;
  }

  .rg-vault-modal {
    width: 100%;
    max-width: 600px;
    background-color: var(--rg-bg-surface, #111827);
    border: 1px solid var(--rg-accent-cyan, #22d3ee);
    border-radius: 8px;
    box-shadow: 0 20px 25px -5px rgba(0, 0, 0, 0.7);
  }

  .modal-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 16px 20px;
    border-bottom: 1px solid var(--rg-border-grid, #1e293b);
  }

  .modal-title {
    font-size: 1.15rem;
    color: var(--rg-accent-cyan, #22d3ee);
    margin: 0;
  }

  .modal-subtitle {
    font-size: 0.85rem;
    color: var(--rg-text-muted, #94a3b8);
    margin: 4px 0 0 0;
  }

  .btn-close {
    background: transparent;
    border: none;
    color: var(--rg-text-muted, #94a3b8);
    font-size: 1.2rem;
    cursor: pointer;
  }

  .modal-body {
    padding: 20px;
    display: flex;
    flex-direction: column;
    gap: 16px;
  }

  .banner--error {
    background: rgba(239, 68, 68, 0.15);
    border: 1px solid #ef4444;
    color: #f87171;
    padding: 10px 14px;
    border-radius: 6px;
    font-size: 0.85rem;
  }

  .banner--success {
    background: rgba(16, 185, 129, 0.15);
    border: 1px solid #10b981;
    color: #34d399;
    padding: 10px 14px;
    border-radius: 6px;
    font-size: 0.85rem;
  }

  .vault-meta-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 12px;
    background: var(--rg-bg-canvas, #0b0f19);
    padding: 12px;
    border-radius: 6px;
    border: 1px solid var(--rg-border-grid, #1e293b);
  }

  .meta-item {
    display: flex;
    flex-direction: column;
    gap: 2px;
  }

  .meta-label {
    font-size: 0.75rem;
    color: var(--rg-text-muted, #94a3b8);
  }

  .meta-value {
    font-size: 0.85rem;
    color: var(--rg-text-primary, #f8fafc);
  }

  .stepup-box {
    background: rgba(30, 41, 59, 0.5);
    border: 1px dashed var(--rg-border-grid, #1e293b);
    border-radius: 6px;
    padding: 16px;
  }

  .stepup-title {
    font-size: 0.95rem;
    color: #fbbf24;
    margin: 0 0 6px 0;
  }

  .stepup-desc {
    font-size: 0.8rem;
    color: var(--rg-text-secondary, #cbd5e1);
    margin: 0 0 14px 0;
  }

  .stepup-form {
    display: flex;
    flex-direction: column;
    gap: 12px;
  }

  .form-group {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }

  .form-label {
    font-size: 0.8rem;
    color: var(--rg-text-secondary, #cbd5e1);
  }

  .form-input {
    padding: 8px 12px;
    background: var(--rg-bg-canvas, #0b0f19);
    border: 1px solid var(--rg-border-grid, #1e293b);
    border-radius: 6px;
    color: var(--rg-text-primary, #f8fafc);
    font-size: 0.85rem;
  }

  .form-input--totp {
    font-family: 'JetBrains Mono', monospace;
    font-variant-numeric: tabular-nums;
    font-size: 1.2rem;
    letter-spacing: 0.25em;
    text-align: center;
  }

  .btn-reveal {
    background: #fbbf24;
    color: #0b0f19;
    border: none;
    padding: 10px 18px;
    border-radius: 6px;
    font-weight: 700;
    cursor: pointer;
    font-size: 0.9rem;
    width: 100%;
  }

  .btn-reveal:disabled {
    opacity: 0.6;
    cursor: not-allowed;
  }

  .revealed-box {
    background: var(--rg-bg-canvas, #0b0f19);
    border: 1px solid #10b981;
    border-radius: 6px;
    padding: 16px;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }

  .purge-timer-banner {
    display: flex;
    justify-content: space-between;
    align-items: center;
    background: rgba(239, 68, 68, 0.2);
    border: 1px solid #ef4444;
    padding: 8px 12px;
    border-radius: 4px;
    font-size: 0.85rem;
    color: #fca5a5;
  }

  .timer-seconds {
    font-family: 'JetBrains Mono', monospace;
    font-variant-numeric: tabular-nums;
    font-size: 1.1rem;
    color: #ffffff;
  }

  .secret-field {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }

  .secret-input-row {
    display: flex;
    justify-content: space-between;
    align-items: center;
    background: #111827;
    border: 1px solid var(--rg-border-grid, #1e293b);
    border-radius: 6px;
    padding: 8px 12px;
  }

  .secret-text {
    font-family: 'JetBrains Mono', monospace;
    font-variant-numeric: tabular-nums;
    font-size: 0.95rem;
    color: var(--rg-accent-cyan, #22d3ee);
  }

  .secret-text--prev {
    color: var(--rg-text-muted, #94a3b8);
  }

  .btn-copy {
    background: var(--rg-accent-cyan, #22d3ee);
    color: #0b0f19;
    border: none;
    padding: 4px 10px;
    border-radius: 4px;
    font-size: 0.75rem;
    font-weight: 700;
    cursor: pointer;
  }

  .vault-operations {
    border-top: 1px solid var(--rg-border-grid, #1e293b);
    padding-top: 12px;
  }

  .ops-title {
    font-size: 0.8rem;
    color: var(--rg-text-muted, #94a3b8);
    margin: 0 0 8px 0;
  }

  .ops-buttons {
    display: flex;
    gap: 10px;
  }

  .btn-op {
    flex: 1;
    background: transparent;
    border: 1px solid var(--rg-border-grid, #1e293b);
    color: var(--rg-text-primary, #f8fafc);
    padding: 8px 12px;
    border-radius: 6px;
    font-size: 0.8rem;
    cursor: pointer;
  }

  .btn-op--rotate:hover {
    border-color: #fbbf24;
    color: #fbbf24;
  }

  .btn-op--repin:hover {
    border-color: var(--rg-accent-cyan, #22d3ee);
    color: var(--rg-accent-cyan, #22d3ee);
  }

  .modal-footer {
    display: flex;
    justify-content: flex-end;
    padding: 14px 20px;
    border-top: 1px solid var(--rg-border-grid, #1e293b);
  }

  .btn-close-modal {
    background: transparent;
    border: 1px solid var(--rg-border-grid, #1e293b);
    color: var(--rg-text-secondary, #cbd5e1);
    padding: 8px 18px;
    border-radius: 6px;
    cursor: pointer;
  }

  @media (max-width: 640px) {
    .vault-meta-grid {
      grid-template-columns: 1fr;
    }

    .ops-buttons {
      flex-direction: column;
    }
  }
</style>
