<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
  import { useI18n } from '@/composables/useI18n';

  const props = withDefaults(
    defineProps<{
      isOpen?: boolean;
      remainingSeconds?: number;
      isExtending?: boolean;
    }>(),
    {
      isOpen: false,
      remainingSeconds: 60,
      isExtending: false,
    },
  );

  const emit = defineEmits<{
    (e: 'continue'): void;
    (e: 'logout'): void;
  }>();

  const { t } = useI18n();

  const continueBtnRef = ref<HTMLButtonElement | null>(null);
  const logoutBtnRef = ref<HTMLButtonElement | null>(null);

  watch(
    () => props.isOpen,
    async (open) => {
      if (open) {
        await nextTick();
        continueBtnRef.value?.focus();
      }
    },
    { immediate: true },
  );

  function handleKeydown(event: KeyboardEvent): void {
    if (!props.isOpen) return;
    if (event.key === 'Escape') {
      event.preventDefault();
      if (!props.isExtending) {
        emit('continue');
      }
      return;
    }
    if (event.key === 'Tab') {
      const focusables = [logoutBtnRef.value, continueBtnRef.value].filter(
        (el): el is HTMLButtonElement => Boolean(el && !el.disabled),
      );
      if (focusables.length < 2) return;
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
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
  <div v-if="isOpen" class="rg-idle-backdrop">
    <div
      class="rg-idle-modal"
      role="dialog"
      aria-modal="true"
      aria-labelledby="idle-timeout-title"
      aria-describedby="idle-timeout-desc"
    >
      <header class="idle-header">
        <span class="idle-badge" aria-hidden="true">⏱</span>
        <h2 id="idle-timeout-title" class="idle-title">
          {{ t('idle_guard.title', 'Sesión próxima a expirar por inactividad') }}
        </h2>
      </header>

      <div class="idle-body">
        <p id="idle-timeout-desc" class="idle-desc">
          {{
            t(
              'idle_guard.description',
              'Por seguridad operativa (STIG), tu sesión se cerrará automáticamente si no confirmas actividad.',
            )
          }}
        </p>

        <div class="idle-countdown-box" role="timer" aria-live="polite">
          <span class="idle-countdown-label">{{
            t('idle_guard.remaining_label', 'Tiempo restante:')
          }}</span>
          <strong class="idle-countdown-value font-mono">{{ remainingSeconds }}s</strong>
        </div>
      </div>

      <footer class="idle-footer">
        <button
          id="btn-idle-logout"
          ref="logoutBtnRef"
          type="button"
          class="btn-idle btn-idle--logout"
          :disabled="isExtending"
          @click="emit('logout')"
        >
          {{ t('idle_guard.btn_logout', 'Cerrar sesión') }}
        </button>
        <button
          id="btn-idle-continue"
          ref="continueBtnRef"
          type="button"
          class="btn-idle btn-idle--continue"
          :disabled="isExtending"
          @click="emit('continue')"
        >
          {{
            isExtending
              ? t('idle_guard.btn_extending', 'Renovando...')
              : t('idle_guard.btn_continue', 'Continuar sesión')
          }}
        </button>
      </footer>
    </div>
  </div>
</template>

<style scoped>
  .rg-idle-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(11, 15, 25, 0.82);
    backdrop-filter: blur(4px);
    display: flex;
    align-items: center;
    justify-content: center;
    padding: var(--rg-space-4, 16px);
    z-index: 12000;
  }

  .rg-idle-modal {
    width: 100%;
    max-width: 440px;
    background: var(--rg-bg-surface);
    border: 1px solid var(--rg-status-warning, #f59e0b);
    border-radius: var(--rg-radius-lg, 8px);
    box-shadow: var(--rg-shadow-lg, 0 20px 32px rgba(0, 0, 0, 0.65));
    overflow: hidden;
  }

  .idle-header {
    display: flex;
    align-items: center;
    gap: var(--rg-space-2, 8px);
    padding: var(--rg-space-4, 16px);
    background: var(--rg-bg-elevated);
    border-bottom: 1px solid var(--rg-border-grid);
  }

  .idle-badge {
    font-size: 1.25rem;
  }

  .idle-title {
    margin: 0;
    font-size: 1rem;
    font-weight: 700;
    color: var(--rg-text-primary);
  }

  .idle-body {
    padding: var(--rg-space-4, 16px);
    display: flex;
    flex-direction: column;
    gap: var(--rg-space-3, 12px);
  }

  .idle-desc {
    margin: 0;
    font-size: 0.875rem;
    line-height: 1.45;
    color: var(--rg-text-secondary);
  }

  .idle-countdown-box {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: var(--rg-space-3, 12px);
    background: var(--rg-bg-canvas);
    border: 1px solid var(--rg-border-panel);
    border-radius: var(--rg-radius-md, 6px);
  }

  .idle-countdown-label {
    font-size: 0.85rem;
    color: var(--rg-text-secondary);
  }

  .idle-countdown-value {
    font-family: var(--rg-font-mono);
    font-variant-numeric: tabular-nums;
    font-size: 1.25rem;
    font-weight: 700;
    color: var(--rg-status-warning, #f59e0b);
  }

  .idle-footer {
    display: flex;
    justify-content: flex-end;
    gap: var(--rg-space-2, 8px);
    padding: var(--rg-space-3, 12px) var(--rg-space-4, 16px);
    border-top: 1px solid var(--rg-border-grid);
    background: var(--rg-bg-surface);
  }

  .btn-idle {
    min-height: 36px;
    padding: 8px 14px;
    border-radius: var(--rg-radius-md, 6px);
    font-size: 0.85rem;
    font-weight: 600;
    cursor: pointer;
    transition: opacity 0.15s ease;
  }

  .btn-idle:disabled {
    opacity: 0.6;
    cursor: not-allowed;
  }

  .btn-idle:focus-visible {
    outline: 2px solid var(--rg-accent-cyan);
    outline-offset: 2px;
  }

  .btn-idle--logout {
    background: transparent;
    border: 1px solid var(--rg-border-panel);
    color: var(--rg-text-secondary);
  }

  .btn-idle--logout:hover:not(:disabled) {
    border-color: var(--rg-status-critical, #ef4444);
    color: var(--rg-status-critical-text, #fca5a5);
  }

  .btn-idle--continue {
    background: #0e7490;
    border: 1px solid var(--rg-accent-cyan);
    color: #ffffff;
  }

  .btn-idle--continue:hover:not(:disabled) {
    opacity: 0.92;
  }
</style>
