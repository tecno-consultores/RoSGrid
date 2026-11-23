<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  import { computed } from 'vue';
  import { useWebFigStore } from '@/stores/useWebFigStore';
  import { useI18n } from '@/composables/useI18n';

  const webFigStore = useWebFigStore();
  const { t } = useI18n();

  const isLowTime = computed(() => webFigStore.safeModeCountdownSeconds <= 15);

  async function handleConfirmSafeMode(): Promise<void> {
    try {
      await webFigStore.confirmSafeModeChanges();
    } catch {
      // safeModeError ya fue capturado y expuesto por useWebFigStore
    }
  }

  async function handleVerifySafeMode(): Promise<void> {
    try {
      await webFigStore.verifySafeModeOnRouter();
    } catch {
      // safeModeError ya fue capturado y expuesto por useWebFigStore
    }
  }
</script>

<template>
  <!-- Banner En Espera de Aprobación Humana (Maker-Checker — Sin cuenta regresiva de 60s) -->
  <aside
    v-if="webFigStore.isMakerCheckerPending"
    class="rg-maker-checker-banner"
    role="status"
    aria-live="polite"
    :aria-label="
      t('safemode_banner.mc_aria', 'Estado de Solicitud en Espera de Aprobación Maker-Checker')
    "
  >
    <div class="banner-content">
      <span class="banner-icon" aria-hidden="true">⏳</span>
      <div class="banner-text">
        <strong class="banner-title">{{
          t('safemode_banner.mc_title', 'EN ESPERA DE APROBACIÓN HUMANA (Maker-Checker)')
        }}</strong>
        <span class="banner-desc">
          {{
            webFigStore.makerCheckerMessage ||
            t(
              'safemode_banner.mc_default_desc',
              'Esta operación requiere autorización de un Supervisor, Nivel 3 o Administrador antes de aplicarse en el router (sin límite de 60s).',
            )
          }}
        </span>
      </div>
      <div class="banner-badge-pending">
        <span class="badge-pending-val">{{
          t('safemode_banner.mc_pending_badge', 'PENDIENTE DE REVISIÓN')
        }}</span>
      </div>
      <button
        type="button"
        class="banner-btn banner-btn--mc"
        :aria-label="
          t('safemode_banner.mc_dismiss_aria', 'Cerrar notificación de espera Maker-Checker')
        "
        @click="webFigStore.dismissMakerCheckerPending()"
      >
        {{ t('safemode_banner.understood', 'Entendido') }}
      </button>
    </div>
  </aside>

  <!-- Banner Safe Mode Activo (60s Rollback con Verificación en Vivo y Confirmación Humana) -->
  <aside
    v-else-if="webFigStore.isSafeModeActive"
    class="rg-safemode-banner"
    :class="{ 'rg-safemode-banner--warning': isLowTime }"
    role="status"
    aria-live="polite"
    :aria-label="t('safemode_banner.sm_aria', 'Estado de Safe Mode y Dead Man\'s Switch')"
  >
    <div class="banner-content">
      <span class="banner-icon" aria-hidden="true">⚠️</span>
      <div class="banner-text">
        <div class="banner-title-row">
          <strong class="banner-title">{{
            t('safemode_banner.sm_title', "SAFE MODE ACTIVO (Dead Man's Switch)")
          }}</strong>
          <span v-if="webFigStore.safeModeJobName" class="badge-job-name font-mono">
            Job: {{ webFigStore.safeModeJobName }}
          </span>
          <span
            v-if="webFigStore.safeModeLiveVerified"
            id="badge-safemode-verified"
            class="badge-verified safemode-badge--live font-tabular"
          >
            {{ t('safemode_banner.verified_on_ros', '✔ Verificado en RouterOS') }}
            {{
              webFigStore.safeModeVerifyLatencyMs != null
                ? `(${webFigStore.safeModeVerifyLatencyMs} ms)`
                : ''
            }}
          </span>
        </div>
        <span class="banner-desc">
          {{
            webFigStore.safeModeSummary
              ? t('safemode_banner.evaluating_summary', { summary: webFigStore.safeModeSummary })
              : t(
                  'safemode_banner.verifying_connectivity',
                  'Verificando conectividad con el router. Los cambios se revertirán automáticamente en:',
                )
          }}
        </span>
      </div>

      <div class="banner-countdown" :class="{ 'pulse-anim': isLowTime }">
        <span class="countdown-val">{{ webFigStore.safeModeCountdownSeconds }}s</span>
      </div>

      <div class="banner-actions">
        <button
          id="btn-safemode-verify-live"
          type="button"
          class="banner-btn banner-btn--verify font-tabular"
          :disabled="webFigStore.isSafeModeBusy"
          :aria-label="
            t(
              'safemode_banner.verify_live_aria',
              'Verificar en vivo directamente en el router MikroTik sin usar WinBox',
            )
          "
          @click="handleVerifySafeMode"
        >
          {{
            webFigStore.isSafeModeBusy
              ? t('safemode_banner.verifying_btn', '🔍 Verificando...')
              : t('safemode_banner.verify_btn', '🔍 Verificar en Equipo')
          }}
        </button>
        <button
          id="btn-safemode-rollback"
          type="button"
          class="banner-btn banner-btn--rollback font-tabular"
          :disabled="webFigStore.isSafeModeBusy"
          :aria-label="
            t(
              'safemode_banner.rollback_aria',
              'Revertir el cambio inmediatamente en el router MikroTik',
            )
          "
          @click="webFigStore.rollbackSafeModeChanges(false)"
        >
          {{ t('safemode_banner.rollback_btn', '↩️ Revertir Ahora') }}
        </button>
        <button
          id="btn-safemode-confirm"
          type="button"
          class="banner-btn banner-btn--confirm font-tabular"
          :disabled="webFigStore.isSafeModeBusy"
          :aria-label="
            t(
              'safemode_banner.confirm_aria',
              'Confirmar cambios y desactivar Safe Mode en el router',
            )
          "
          @click="handleConfirmSafeMode"
        >
          {{ t('safemode_banner.confirm_btn', '✅ Confirmar Cambios') }}
        </button>
      </div>
    </div>
    <div v-if="webFigStore.safeModeError" class="banner-error-row" role="alert">
      <span>⚠️ {{ webFigStore.safeModeError }}</span>
    </div>
  </aside>

  <!-- Banner de error aislado si Safe Mode ya no está activo pero falló una operación -->
  <aside
    v-else-if="webFigStore.safeModeError"
    class="rg-safemode-banner rg-safemode-banner--warning"
    role="alert"
  >
    <div class="banner-content">
      <span class="banner-icon" aria-hidden="true">⚠️</span>
      <span class="banner-desc">{{ webFigStore.safeModeError }}</span>
    </div>
  </aside>

  <!-- Banner Informativo de Reversión Completada (Expiración o Rollback Manual) -->
  <aside
    v-else-if="webFigStore.safeModeRevertedNotice"
    class="rg-safemode-banner rg-safemode-banner--notice rg-safemode-reverted-notice"
    role="status"
    aria-live="polite"
    :aria-label="t('safemode_banner.reverted_aria', 'Aviso de Reversión Safe Mode')"
  >
    <div class="banner-content">
      <span class="banner-icon" aria-hidden="true">ℹ️</span>
      <div class="banner-text">
        <strong class="banner-title">{{
          t('safemode_banner.reverted_title', 'REVERSIÓN EJECUTADA EN ROUTEROS')
        }}</strong>
        <span class="banner-desc">{{ webFigStore.safeModeRevertedNotice }}</span>
      </div>
      <button
        id="btn-safemode-dismiss-notice"
        type="button"
        class="banner-btn"
        :aria-label="t('safemode_banner.reverted_dismiss_aria', 'Cerrar notificación de reversión')"
        @click="webFigStore.dismissSafeModeRevertedNotice()"
      >
        {{ t('safemode_banner.understood', 'Entendido') }}
      </button>
    </div>
  </aside>
</template>

<style scoped>
  .rg-maker-checker-banner {
    background: var(--rg-accent-subtle, rgba(6, 182, 212, 0.14));
    border-bottom: 2px solid var(--rg-accent-primary, #06b6d4);
    color: var(--rg-text-primary);
    padding: 8px 16px;
    position: sticky;
    top: 0;
    z-index: 900;
    box-shadow: 0 4px 12px rgba(6, 182, 212, 0.18);
  }

  .banner-badge-pending {
    background: rgba(6, 182, 212, 0.15);
    padding: 4px 10px;
    border-radius: 4px;
    border: 1px solid var(--rg-accent-primary, #06b6d4);
  }

  .badge-pending-val {
    font-family: var(--rg-font-mono);
    font-weight: 700;
    font-size: 11px;
    color: var(--rg-accent-primary, #06b6d4);
    letter-spacing: 0.4px;
  }

  .banner-btn--mc {
    border-color: var(--rg-accent-primary, #06b6d4);
    color: var(--rg-accent-primary, #06b6d4);
  }

  .rg-safemode-banner {
    background: var(--rg-status-warning-bg);
    border-bottom: 2px solid var(--rg-status-warning);
    color: var(--rg-status-warning-text);
    padding: 8px 16px;
    position: sticky;
    top: 0;
    z-index: 900;
    box-shadow: 0 4px 12px rgba(245, 158, 11, 0.2);
  }

  .rg-safemode-banner--warning {
    background: var(--rg-status-critical-bg);
    border-bottom-color: var(--rg-status-critical);
    color: var(--rg-status-critical-text);
  }

  .rg-safemode-banner--notice {
    background: var(--rg-accent-subtle, rgba(6, 182, 212, 0.14));
    border-bottom-color: var(--rg-accent-primary, #06b6d4);
    color: var(--rg-text-primary);
  }

  .banner-content {
    max-width: 1300px;
    margin: 0 auto;
    display: flex;
    align-items: center;
    gap: 12px;
    flex-wrap: wrap;
  }

  .banner-icon {
    font-size: 20px;
  }

  .banner-text {
    flex: 1;
    display: flex;
    flex-direction: column;
    min-width: 260px;
    gap: 2px;
  }

  .banner-title-row {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }

  .banner-title {
    font-size: 13px;
    letter-spacing: 0.5px;
  }

  .badge-job-name {
    font-size: 10px;
    background: rgba(0, 0, 0, 0.25);
    padding: 2px 6px;
    border-radius: 3px;
    border: 1px solid currentColor;
    opacity: 0.85;
  }

  .badge-verified {
    font-size: 11px;
    background: var(--rg-status-success-bg, rgba(16, 185, 129, 0.2));
    color: var(--rg-status-success, #10b981);
    border: 1px solid currentColor;
    padding: 2px 6px;
    border-radius: 3px;
    font-weight: 700;
  }

  .banner-desc {
    font-size: 12px;
    opacity: 0.92;
  }

  .banner-countdown {
    background: rgba(0, 0, 0, 0.3);
    padding: 4px 10px;
    border-radius: 4px;
    border: 1px solid currentColor;
  }

  .countdown-val {
    font-family: var(--rg-font-mono);
    font-weight: 700;
    font-size: 16px;
  }

  .banner-actions {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }

  .banner-btn {
    background: var(--rg-bg-surface);
    border: 1px solid currentColor;
    color: inherit;
    padding: 6px 12px;
    border-radius: 4px;
    font-weight: 600;
    font-size: 12px;
    cursor: pointer;
    transition:
      background 0.15s ease,
      opacity 0.15s ease;
  }

  .banner-btn:hover:not(:disabled) {
    background: var(--rg-bg-elevated);
  }

  .banner-btn:disabled {
    opacity: 0.6;
    cursor: not-allowed;
  }

  .banner-btn--verify {
    border-color: currentColor;
  }

  .banner-btn--rollback {
    border-color: var(--rg-status-critical, #ef4444);
    color: var(--rg-status-critical-text, #ef4444);
  }

  .banner-btn--confirm {
    border-color: var(--rg-status-success, #10b981);
    color: var(--rg-status-success, #10b981);
    font-weight: 700;
  }

  .banner-error-row {
    max-width: 1300px;
    margin: 6px auto 0;
    padding: 6px 10px;
    border-radius: 4px;
    background: var(--rg-status-critical-bg, rgba(239, 68, 68, 0.15));
    border: 1px solid var(--rg-status-critical, #ef4444);
    color: var(--rg-status-critical-text, #fca5a5);
    font-size: 12px;
    font-weight: 600;
  }

  @keyframes pulse {
    0% {
      transform: scale(1);
    }
    50% {
      transform: scale(1.08);
    }
    100% {
      transform: scale(1);
    }
  }

  .pulse-anim {
    animation: pulse 1s infinite ease-in-out;
  }
</style>
