<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  import { computed, onBeforeUnmount, onMounted } from 'vue';
  import { useI18n } from '@/composables/useI18n';

  const props = withDefaults(
    defineProps<{
      isOpen: boolean;
      title?: string;
      message: string;
      confirmLabel?: string;
      cancelLabel?: string;
      variant?: 'danger' | 'warning' | 'info';
      isBusy?: boolean;
    }>(),
    {
      title: '',
      confirmLabel: '',
      cancelLabel: '',
      variant: 'warning',
      isBusy: false,
    },
  );

  const emit = defineEmits<{
    (e: 'confirm'): void;
    (e: 'cancel'): void;
  }>();

  const { t } = useI18n();

  const resolvedTitle = computed(
    () => props.title || t('confirm_modal.default_title', 'Confirmar acción operativa'),
  );
  const resolvedConfirm = computed(
    () => props.confirmLabel || t('common.confirm', 'Confirmar'),
  );
  const resolvedCancel = computed(
    () => props.cancelLabel || t('common.cancel', 'Cancelar'),
  );

  function handleEscape(e: KeyboardEvent): void {
    if (e.key === 'Escape' && props.isOpen && !props.isBusy) {
      emit('cancel');
    }
  }

  onMounted(() => {
    if (typeof window !== 'undefined') {
      window.addEventListener('keydown', handleEscape);
    }
  });

  onBeforeUnmount(() => {
    if (typeof window !== 'undefined') {
      window.removeEventListener('keydown', handleEscape);
    }
  });
</script>

<template>
  <div v-if="isOpen" class="rg-modal-backdrop" @click.self="!isBusy && emit('cancel')">
    <div
      class="rg-confirm-modal"
      :class="`rg-confirm-modal--${variant}`"
      role="alertdialog"
      aria-modal="true"
      aria-labelledby="rg-confirm-title"
      aria-describedby="rg-confirm-message"
    >
      <header class="modal-header">
        <h2 id="rg-confirm-title" class="modal-title">{{ resolvedTitle }}</h2>
        <button
          type="button"
          class="btn-close"
          :aria-label="resolvedCancel"
          :disabled="isBusy"
          @click="emit('cancel')"
        >
          ✕
        </button>
      </header>
      <div class="modal-body">
        <p id="rg-confirm-message" class="confirm-message">{{ message }}</p>
      </div>
      <footer class="modal-footer">
        <button
          type="button"
          class="btn-confirm-cancel"
          :disabled="isBusy"
          @click="emit('cancel')"
        >
          {{ resolvedCancel }}
        </button>
        <button
          type="button"
          class="btn-confirm-accept"
          :class="`btn-confirm-accept--${variant}`"
          :disabled="isBusy"
          @click="emit('confirm')"
        >
          {{ resolvedConfirm }}
        </button>
      </footer>
    </div>
  </div>
</template>

<style scoped>
  .rg-modal-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(11, 15, 25, 0.78);
    backdrop-filter: blur(4px);
    z-index: 11500;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 16px;
  }

  .rg-confirm-modal {
    width: 100%;
    max-width: 440px;
    background: var(--rg-bg-surface, #111827);
    border: 1px solid var(--rg-border-panel, #334155);
    border-radius: 8px;
    overflow: hidden;
    box-shadow: 0 20px 36px rgba(0, 0, 0, 0.55);
  }

  .rg-confirm-modal--danger {
    border-color: var(--rg-status-offline, #ef4444);
  }

  .modal-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 14px 16px;
    background: var(--rg-bg-elevated, #1e293b);
    border-bottom: 1px solid var(--rg-border-grid, #334155);
  }

  .modal-title {
    margin: 0;
    font-size: 0.95rem;
    font-weight: 700;
    color: var(--rg-text-primary, #f8fafc);
  }

  .btn-close {
    background: transparent;
    border: none;
    color: var(--rg-text-muted, #94a3b8);
    cursor: pointer;
    font-size: 1rem;
  }

  .modal-body {
    padding: 18px 16px;
  }

  .confirm-message {
    margin: 0;
    font-size: 0.9rem;
    line-height: 1.5;
    color: var(--rg-text-secondary, #cbd5e1);
  }

  .modal-footer {
    display: flex;
    justify-content: flex-end;
    gap: 10px;
    padding: 12px 16px;
    background: var(--rg-bg-elevated, #1e293b);
    border-top: 1px solid var(--rg-border-grid, #334155);
  }

  .btn-confirm-cancel,
  .btn-confirm-accept {
    padding: 8px 14px;
    border-radius: 6px;
    font-size: 0.85rem;
    font-weight: 600;
    cursor: pointer;
  }

  .btn-confirm-cancel {
    background: transparent;
    border: 1px solid var(--rg-border-panel, #475569);
    color: var(--rg-text-secondary, #cbd5e1);
  }

  .btn-confirm-accept {
    border: 1px solid transparent;
    background: var(--rg-accent-cyan, #0e7490);
    color: #ffffff;
  }

  .btn-confirm-accept--danger {
    background: #b91c1c;
    color: #ffffff;
  }
</style>
