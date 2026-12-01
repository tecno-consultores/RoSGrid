<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  import { ref, watch, computed, onMounted, onBeforeUnmount } from 'vue';
  import { http, extractApiErrorMessage } from '@/api/httpClient';
  import { useAuthStore } from '@/stores/useAuthStore';
  import { useI18n } from '@/composables/useI18n';
  import { useManagedTimers } from '@/composables/useManagedTimers';
  import { validateStigPassword } from '@/utils/passwordPolicy';

  const { t } = useI18n();
  const { setManagedTimeout } = useManagedTimers();

  const props = defineProps<{
    isOpen: boolean;
    targetUser?: { id: string; username: string } | null;
  }>();

  const emit = defineEmits<{
    (e: 'close'): void;
    (e: 'password-changed'): void;
  }>();

  const authStore = useAuthStore();

  const currentPassword = ref('');
  const newPassword = ref('');
  const confirmPassword = ref('');
  const showPasswords = ref(false);
  const isSubmitting = ref(false);
  const errorMessage = ref('');
  const successMessage = ref('');

  const isSelfChange = computed(() => {
    if (!props.targetUser) return true;
    return props.targetUser.id === authStore.user?.id;
  });

  const modalTitle = computed(() => {
    if (!isSelfChange.value && props.targetUser) {
      return t('users_mgmt.change_password_modal.title_user', {
        username: props.targetUser.username,
      });
    }
    return t('users_mgmt.change_password_modal.title_self');
  });

  function resetState() {
    currentPassword.value = '';
    newPassword.value = '';
    confirmPassword.value = '';
    showPasswords.value = false;
    isSubmitting.value = false;
    errorMessage.value = '';
    successMessage.value = '';
  }

  watch(
    () => props.isOpen,
    (val) => {
      if (val) {
        resetState();
      }
    },
  );

  async function handleSubmit() {
    errorMessage.value = '';
    successMessage.value = '';

    if (isSelfChange.value && !currentPassword.value) {
      errorMessage.value = t('users_mgmt.change_password_modal.err_current_required');
      return;
    }

    const pwCheck = validateStigPassword(newPassword.value);
    if (!pwCheck.valid) {
      errorMessage.value = t(pwCheck.reasonKey, pwCheck.fallbackMessage);
      return;
    }

    if (newPassword.value !== confirmPassword.value) {
      errorMessage.value = t('users_mgmt.change_password_modal.err_mismatch');
      return;
    }

    isSubmitting.value = true;
    try {
      const payload: {
        user_id?: string;
        current_password?: string;
        new_password: string;
      } = {
        new_password: newPassword.value,
      };

      if (props.targetUser && !isSelfChange.value) {
        payload.user_id = props.targetUser.id;
      }

      if (isSelfChange.value) {
        payload.current_password = currentPassword.value;
      }

      await http.post('/api/v1/users/change-password', payload);

      successMessage.value = t('users_mgmt.change_password_modal.msg_updated');
      setManagedTimeout(() => {
        emit('password-changed');
        emit('close');
      }, 1200);
    } catch (err: unknown) {
      errorMessage.value = extractApiErrorMessage(
        err,
        t('users_mgmt.change_password_modal.err_update'),
      );
    } finally {
      isSubmitting.value = false;
    }
  }

  function handleKeydown(event: KeyboardEvent) {
    if (event.key === 'Escape' && props.isOpen) {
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
</script>

<template>
  <div v-if="isOpen" class="rg-modal-backdrop" role="presentation" @click.self="emit('close')">
    <div class="rg-modal" role="dialog" aria-modal="true" aria-labelledby="change-pass-title">
      <header class="modal-header">
        <h2 id="change-pass-title" class="modal-title">
          <span class="modal-icon" aria-hidden="true">🔑</span>
          {{ modalTitle }}
        </h2>
        <button
          type="button"
          class="btn-close"
          :aria-label="t('common.close')"
          @click="emit('close')"
        >
          ✕
        </button>
      </header>

      <form class="modal-form" @submit.prevent="handleSubmit">
        <div v-if="errorMessage" class="alert-banner alert-banner--error" role="alert">
          <span>⚠️ {{ errorMessage }}</span>
        </div>
        <div v-if="successMessage" class="alert-banner alert-banner--success" role="status">
          <span>✓ {{ successMessage }}</span>
        </div>

        <!-- Campo Contraseña Actual (solo para auto-cambio) -->
        <div v-if="isSelfChange" class="form-group">
          <label for="cp-current" class="form-label">{{
            t('users_mgmt.change_password_modal.lbl_current')
          }}</label>
          <input
            id="cp-current"
            v-model="currentPassword"
            :type="showPasswords ? 'text' : 'password'"
            class="form-input"
            required
            autocomplete="current-password"
            :placeholder="t('users_mgmt.change_password_modal.ph_current')"
          />
        </div>

        <!-- Campo Nueva Contraseña -->
        <div class="form-group">
          <label for="cp-new" class="form-label">{{
            t('users_mgmt.change_password_modal.lbl_new')
          }}</label>
          <input
            id="cp-new"
            v-model="newPassword"
            :type="showPasswords ? 'text' : 'password'"
            class="form-input"
            required
            minlength="15"
            autocomplete="new-password"
            placeholder="••••••••••••"
          />
        </div>

        <!-- Confirmación de Nueva Contraseña -->
        <div class="form-group">
          <label for="cp-confirm" class="form-label">{{
            t('users_mgmt.change_password_modal.lbl_confirm')
          }}</label>
          <input
            id="cp-confirm"
            v-model="confirmPassword"
            :type="showPasswords ? 'text' : 'password'"
            class="form-input"
            required
            minlength="15"
            autocomplete="new-password"
            placeholder="••••••••••••"
          />
        </div>

        <!-- Toggle Mostrar Contraseñas -->
        <div class="form-check">
          <label class="check-label">
            <input v-model="showPasswords" type="checkbox" class="form-checkbox" />
            <span>{{ t('users_mgmt.change_password_modal.show_passwords') }}</span>
          </label>
        </div>

        <footer class="modal-footer">
          <button type="button" class="btn-cancel" :disabled="isSubmitting" @click="emit('close')">
            {{ t('common.cancel') }}
          </button>
          <button type="submit" class="btn-submit" :disabled="isSubmitting">
            {{
              isSubmitting
                ? t('users_mgmt.change_password_modal.btn_updating')
                : t('users_mgmt.change_password_modal.btn_submit')
            }}
          </button>
        </footer>
      </form>
    </div>
  </div>
</template>

<style scoped>
  .rg-modal-backdrop {
    position: fixed;
    inset: 0;
    background-color: rgba(5, 8, 16, 0.85);
    backdrop-filter: blur(6px);
    display: flex;
    align-items: center;
    justify-content: center;
    z-index: 9999;
    padding: 16px;
  }

  .rg-modal {
    background-color: var(--rg-bg-surface);
    border: 1px solid var(--rg-border-panel);
    border-radius: 12px;
    width: 100%;
    max-width: 480px;
    box-shadow: var(--rg-shadow-lg);
    overflow: hidden;
  }

  .modal-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 16px 20px;
    background: var(--rg-accent-subtle);
    border-bottom: 1px solid var(--rg-border-grid);
  }

  .modal-title {
    margin: 0;
    font-size: 1.1rem;
    font-weight: 700;
    color: var(--rg-text-primary, #f9fafb);
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .modal-icon {
    font-size: 1.2rem;
  }

  .btn-close {
    background: transparent;
    border: none;
    color: var(--rg-text-muted, #9ca3af);
    font-size: 1.2rem;
    cursor: pointer;
    padding: 4px 8px;
    border-radius: 6px;
    transition:
      color 0.15s,
      background-color 0.15s;
  }

  .btn-close:hover {
    color: var(--rg-text-primary);
    background-color: var(--rg-surface-hover);
  }

  .modal-form {
    padding: 20px;
    display: flex;
    flex-direction: column;
    gap: 16px;
  }

  .alert-banner {
    padding: 10px 14px;
    border-radius: 6px;
    font-size: 0.88rem;
    line-height: 1.4;
  }

  .alert-banner--error {
    background-color: var(--rg-status-critical-bg);
    border: 1px solid var(--rg-status-critical);
    color: var(--rg-status-critical-text);
  }

  .alert-banner--success {
    background-color: var(--rg-status-online-bg);
    border: 1px solid var(--rg-status-online);
    color: var(--rg-status-online-text);
  }

  .form-group {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  .form-label {
    font-size: 0.85rem;
    font-weight: 600;
    color: var(--rg-text-secondary);
  }

  .form-input {
    background-color: var(--rg-bg-input);
    border: 1px solid var(--rg-border-panel);
    border-radius: 6px;
    padding: 10px 12px;
    color: var(--rg-text-primary);
    font-size: 0.95rem;
    outline: none;
    transition:
      border-color 0.15s,
      box-shadow 0.15s;
  }

  .form-input:focus {
    border-color: var(--rg-accent-cyan);
    box-shadow: var(--rg-cyan-glow);
  }

  .form-check {
    display: flex;
    align-items: center;
  }

  .check-label {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    font-size: 0.84rem;
    color: var(--rg-text-muted, #9ca3af);
    cursor: pointer;
    user-select: none;
  }

  .form-checkbox {
    accent-color: var(--rg-primary, #00f3ff);
    cursor: pointer;
  }

  .modal-footer {
    display: flex;
    justify-content: flex-end;
    gap: 12px;
    margin-top: 8px;
    padding-top: 14px;
    border-top: 1px solid var(--rg-border, #1f293d);
  }

  .btn-cancel {
    background: transparent;
    border: 1px solid var(--rg-border, #1f293d);
    color: var(--rg-text-muted, #9ca3af);
    padding: 8px 16px;
    border-radius: 6px;
    font-size: 0.9rem;
    cursor: pointer;
    transition: all 0.15s;
  }

  .btn-cancel:hover:not(:disabled) {
    background: var(--rg-surface-hover);
    color: var(--rg-text-primary);
  }

  .btn-submit {
    background: var(--rg-accent-cyan);
    color: #0b0f19;
    border: 1px solid var(--rg-accent-cyan);
    font-weight: 700;
    padding: 8px 18px;
    border-radius: 6px;
    font-size: 0.9rem;
    cursor: pointer;
    transition:
      opacity 0.15s,
      transform 0.1s;
  }

  :global([data-theme='light']) .btn-submit {
    color: #ffffff;
  }

  .btn-submit:hover:not(:disabled) {
    opacity: 0.9;
    transform: translateY(-1px);
  }

  .btn-submit:disabled,
  .btn-cancel:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }
</style>
