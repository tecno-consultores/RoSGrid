<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  import {
    ref,
    computed,
    onMounted,
    onBeforeUnmount,
    onActivated,
    onDeactivated,
    nextTick,
  } from 'vue';
  import { useRoute } from 'vue-router';
  import { http, extractApiErrorMessage } from '@/api/httpClient';
  import { useI18n } from '@/composables/useI18n';
  import { useManagedTimers } from '@/composables/useManagedTimers';
  import { isPassivePollingPaused } from '@/composables/useIdleSessionGuard';
  import type { RouterSyslogResponse, SyslogEvent, SyslogTemplateResponse } from '@/types';

  const { t } = useI18n();
  const { setManagedTimeout } = useManagedTimers();
  const route = useRoute();
  const routerId = computed(() => String(route.params.routerId || ''));

  const loading = ref(false);
  const autoRefresh = ref(true);
  const autoScroll = ref(true);
  const syslogData = ref<RouterSyslogResponse | null>(null);
  const errorMessage = ref<string | null>(null);

  const searchQuery = ref('');
  const selectedSeverity = ref('ALL');

  // Modal de plantilla de enrolamiento
  const isTemplateModalOpen = ref(false);
  const templateLoading = ref(false);
  const syslogTemplate = ref<SyslogTemplateResponse | null>(null);
  const copiedToClipboard = ref(false);

  const terminalContainerRef = ref<HTMLElement | null>(null);
  let refreshInterval: number | null = null;

  async function loadSyslogEvents(isPassive = false): Promise<void> {
    if (!routerId.value) return;
    loading.value = true;
    errorMessage.value = null;
    try {
      const url = `/api/v1/routers/${routerId.value}/syslog?limit=500`;
      const res =
        isPassive === true
          ? await http.get<RouterSyslogResponse>(url, { passivePoll: true })
          : await http.get<RouterSyslogResponse>(url);
      syslogData.value = res.data;
      if (autoScroll.value) {
        await nextTick();
        scrollToBottom();
      }
    } catch (err: unknown) {
      errorMessage.value = extractApiErrorMessage(err, t('webfig.syslog.err_load_events'));
    } finally {
      loading.value = false;
    }
  }

  async function openTemplateModal(): Promise<void> {
    isTemplateModalOpen.value = true;
    templateLoading.value = true;
    copiedToClipboard.value = false;
    errorMessage.value = null;
    try {
      const res = await http.get<SyslogTemplateResponse>('/api/v1/routers/syslog/template');
      syslogTemplate.value = res.data;
    } catch (err: unknown) {
      errorMessage.value = extractApiErrorMessage(err, t('webfig.syslog.err_load_template'));
      isTemplateModalOpen.value = false;
    } finally {
      templateLoading.value = false;
    }
  }

  function copyTemplateToClipboard(): void {
    if (!syslogTemplate.value) return;
    if (typeof navigator !== 'undefined' && navigator.clipboard) {
      navigator.clipboard.writeText(syslogTemplate.value.template_content).catch(() => {});
      copiedToClipboard.value = true;
      setManagedTimeout(() => {
        copiedToClipboard.value = false;
      }, 3000);
    }
  }

  const filteredEvents = computed<SyslogEvent[]>(() => {
    if (!syslogData.value || !syslogData.value.events) return [];
    let list = syslogData.value.events;

    if (selectedSeverity.value === 'ERROR') {
      list = list.filter((e) => {
        const sev = e.severity.toUpperCase();
        return sev === 'ERROR' || sev === 'CRITICAL';
      });
    } else if (selectedSeverity.value !== 'ALL') {
      list = list.filter((e) => e.severity.toUpperCase() === selectedSeverity.value);
    }

    const q = searchQuery.value.trim().toLowerCase();
    if (q) {
      list = list.filter(
        (e) =>
          e.message.toLowerCase().includes(q) ||
          e.topics.toLowerCase().includes(q) ||
          e.facility.toLowerCase().includes(q),
      );
    }
    return list;
  });

  function scrollToBottom(): void {
    const el = terminalContainerRef.value;
    if (el) {
      el.scrollTop = el.scrollHeight;
    }
  }

  function handleTerminalScroll(): void {
    const el = terminalContainerRef.value;
    if (!el) return;
    // Si el usuario subió, pausar autoscroll
    const isAtBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 30;
    autoScroll.value = isAtBottom;
  }

  function clearLocalBuffer(): void {
    if (syslogData.value) {
      syslogData.value.events = [];
      syslogData.value.total_events = 0;
      syslogData.value.critical_count = 0;
    }
  }

  function startPolling(): void {
    if (refreshInterval === null) {
      refreshInterval = window.setInterval(() => {
        if (autoRefresh.value && !isPassivePollingPaused.value) {
          void loadSyslogEvents(true);
        }
      }, 3000);
    }
  }

  function stopPolling(): void {
    if (refreshInterval !== null) {
      clearInterval(refreshInterval);
      refreshInterval = null;
    }
  }

  let skipNextActivatedLoad = true;

  onMounted(() => {
    loadSyslogEvents();
    startPolling();
  });

  onActivated(() => {
    startPolling();
    if (skipNextActivatedLoad) {
      skipNextActivatedLoad = false;
      return;
    }
    loadSyslogEvents();
  });

  onDeactivated(() => {
    stopPolling();
  });

  onBeforeUnmount(() => {
    stopPolling();
  });
</script>

<template>
  <div class="syslog-view">
    <header class="syslog-header">
      <div>
        <h2 class="syslog-title">{{ t('webfig.syslog.title') }}</h2>
        <p class="syslog-subtitle">
          {{ t('webfig.syslog.subtitle') }}
        </p>
      </div>

      <div class="syslog-actions">
        <button
          type="button"
          class="btn-action btn-template"
          :aria-label="t('webfig.syslog.aria_template')"
          @click="openTemplateModal"
        >
          <span aria-hidden="true">📋</span>
          <span>{{ t('webfig.syslog.btn_template') }}</span>
        </button>

        <button
          type="button"
          class="btn-action btn-refresh"
          :disabled="loading"
          :aria-label="t('webfig.syslog.aria_refresh')"
          @click="() => loadSyslogEvents(false)"
        >
          <span aria-hidden="true">↻</span>
          <span>{{ t('common.refresh') }}</span>
        </button>

        <button
          type="button"
          class="btn-action btn-clear"
          :aria-label="t('webfig.syslog.aria_clear')"
          @click="clearLocalBuffer"
        >
          <span>{{ t('webfig.syslog.btn_clear') }}</span>
        </button>
      </div>
    </header>

    <div v-if="errorMessage" class="syslog-error-banner" role="alert">
      <span>⚠️ {{ errorMessage }}</span>
    </div>

    <!-- Barra de Controles y Filtros -->
    <section class="syslog-controls" :aria-label="t('webfig.syslog.controls_aria')">
      <div class="filter-item">
        <label for="syslog-search" class="visually-hidden">{{
          t('webfig.syslog.lbl_search')
        }}</label>
        <input
          id="syslog-search"
          v-model="searchQuery"
          type="text"
          class="input-search"
          :placeholder="t('webfig.syslog.ph_search')"
        />
      </div>

      <div class="filter-item">
        <label for="syslog-severity-filter" class="filter-label">{{
          t('webfig.syslog.lbl_severity')
        }}</label>
        <select id="syslog-severity-filter" v-model="selectedSeverity" class="select-filter">
          <option value="ALL">{{ t('webfig.syslog.opt_all_severities') }}</option>
          <option value="ERROR">ERROR / CRITICAL</option>
          <option value="WARNING">WARNING</option>
          <option value="INFO">INFO</option>
          <option value="DEBUG">DEBUG</option>
        </select>
      </div>

      <label class="toggle-label">
        <input v-model="autoRefresh" type="checkbox" />
        <span>{{ t('webfig.syslog.auto_refresh') }}</span>
      </label>

      <label class="toggle-label">
        <input v-model="autoScroll" type="checkbox" />
        <span>Auto-scroll</span>
      </label>

      <div class="kpi-tag-wrap">
        <span class="badge-kpi">{{
          t('webfig.syslog.events_count', { count: filteredEvents.length })
        }}</span>
        <span v-if="syslogData?.critical_count" class="badge-kpi badge-kpi--crit">
          🚨 {{ t('webfig.syslog.critical_count', { count: syslogData.critical_count }) }}
        </span>
      </div>
    </section>

    <!-- Terminal de Logs -->
    <div
      ref="terminalContainerRef"
      class="terminal-container"
      role="log"
      :aria-label="t('webfig.syslog.console_aria')"
      aria-live="polite"
      @scroll="handleTerminalScroll"
    >
      <div v-if="filteredEvents.length === 0" class="terminal-empty">
        <p>{{ t('webfig.syslog.empty_events') }}</p>
        <p class="empty-hint">
          {{ t('webfig.syslog.empty_hint_prefix') }}
          <button type="button" class="btn-link" @click="openTemplateModal">
            {{ t('webfig.syslog.btn_enrollment_script') }}</button
          >.
        </p>
      </div>

      <div v-else class="log-stream font-mono">
        <div
          v-for="(ev, idx) in filteredEvents"
          :key="`${ev.timestamp}-${idx}`"
          class="log-line"
          :class="[
            `log-line--${ev.severity.toLowerCase()}`,
            { 'log-line--critical': ev.is_critical },
          ]"
        >
          <span class="log-time tabular-nums">{{ ev.timestamp }}</span>
          <span class="log-badge-sev" :class="`sev--${ev.severity.toLowerCase()}`">
            {{ ev.severity.toUpperCase() }}
          </span>
          <span v-if="ev.is_critical" class="log-badge-crit">CRIT 🚨</span>
          <span class="log-topic">[{{ ev.topics }}]</span>
          <span class="log-msg">{{ ev.message }}</span>
        </div>
      </div>
    </div>

    <!-- Modal de Plantilla de Enrolamiento RouterOS -->
    <div
      v-if="isTemplateModalOpen"
      class="modal-backdrop"
      @click.self="isTemplateModalOpen = false"
    >
      <div class="modal-dialog" role="dialog" aria-labelledby="modal-tpl-title" aria-modal="true">
        <div class="modal-header">
          <h3 id="modal-tpl-title" class="modal-title">{{ t('webfig.syslog.modal_title') }}</h3>
          <button
            type="button"
            class="btn-close-modal"
            :aria-label="t('webfig.syslog.aria_close_modal')"
            @click="isTemplateModalOpen = false"
          >
            ✕
          </button>
        </div>

        <div class="modal-body">
          <p class="modal-desc">
            {{ t('webfig.syslog.modal_desc', { port: syslogTemplate?.default_port || 5514 }) }}
          </p>

          <pre
            class="cli-code-block font-mono"
          ><code>{{ syslogTemplate?.template_content }}</code></pre>

          <div class="modal-footer">
            <button
              type="button"
              class="btn-copy-code"
              :aria-label="t('webfig.syslog.aria_copy')"
              @click="copyTemplateToClipboard"
            >
              <span>{{
                copiedToClipboard
                  ? `✅ ${t('webfig.syslog.copied')}`
                  : `📋 ${t('webfig.syslog.copy_btn')}`
              }}</span>
            </button>
            <button type="button" class="btn-cancel" @click="isTemplateModalOpen = false">
              {{ t('common.close') }}
            </button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
  .syslog-view {
    display: flex;
    flex-direction: column;
    gap: 1rem;
    padding: 1.5rem;
    background-color: var(--rg-bg-canvas, #0b0f19);
    color: var(--rg-text-primary, #f8fafc);
    height: 100%;
    box-sizing: border-box;
  }

  .syslog-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 1rem;
  }

  .syslog-title {
    font-size: 1.25rem;
    font-weight: 700;
    margin: 0 0 0.25rem 0;
    color: var(--rg-text-primary, #f8fafc);
  }

  .syslog-subtitle {
    font-size: 0.85rem;
    color: var(--rg-text-secondary, #cbd5e1);
    margin: 0;
  }

  .syslog-error-banner {
    padding: 0.75rem 1rem;
    border-radius: 6px;
    background: var(--rg-status-critical-bg, rgba(239, 68, 68, 0.15));
    border: 1px solid var(--rg-status-critical, #ef4444);
    color: var(--rg-status-critical-text, #fca5a5);
    font-size: 0.85rem;
    font-weight: 600;
  }

  .syslog-actions {
    display: flex;
    gap: 0.5rem;
  }

  .btn-action {
    display: inline-flex;
    align-items: center;
    gap: 0.4rem;
    font-size: 0.85rem;
    font-weight: 600;
    padding: 0.45rem 0.85rem;
    border-radius: 6px;
    cursor: pointer;
    border: 1px solid var(--rg-border-grid, #334155);
    transition: all 0.15s ease;
  }

  .btn-template {
    background-color: var(--rg-bg-elevated, #1e293b);
    color: var(--rg-accent-cyan, #22d3ee);
    border-color: var(--rg-accent-cyan, #22d3ee);
  }

  .btn-template:hover {
    background-color: rgba(34, 211, 238, 0.15);
  }

  .btn-refresh,
  .btn-clear {
    background-color: var(--rg-bg-surface, #111827);
    color: var(--rg-text-secondary, #cbd5e1);
  }

  .btn-refresh:hover,
  .btn-clear:hover {
    color: var(--rg-text-primary, #f8fafc);
    border-color: var(--rg-accent-cyan, #22d3ee);
  }

  .syslog-controls {
    display: flex;
    gap: 1rem;
    align-items: center;
    flex-wrap: wrap;
    background-color: var(--rg-bg-surface, #111827);
    padding: 0.65rem 1rem;
    border-radius: 8px;
    border: 1px solid var(--rg-border-grid, #1e293b);
  }

  .filter-item {
    display: flex;
    align-items: center;
    gap: 0.5rem;
  }

  .filter-label {
    font-size: 0.8rem;
    color: var(--rg-text-secondary, #cbd5e1);
  }

  .input-search,
  .select-filter {
    background-color: var(--rg-bg-canvas, #0b0f19);
    border: 1px solid var(--rg-border-grid, #334155);
    border-radius: 6px;
    color: var(--rg-text-primary, #f8fafc);
    padding: 0.35rem 0.65rem;
    font-size: 0.825rem;
    outline: none;
  }

  .input-search {
    width: 280px;
  }

  .input-search:focus,
  .select-filter:focus {
    border-color: var(--rg-accent-cyan, #22d3ee);
  }

  .toggle-label {
    display: inline-flex;
    align-items: center;
    gap: 0.4rem;
    font-size: 0.8rem;
    color: var(--rg-text-secondary, #cbd5e1);
    cursor: pointer;
  }

  .kpi-tag-wrap {
    margin-left: auto;
    display: flex;
    gap: 0.5rem;
  }

  .badge-kpi {
    background-color: var(--rg-bg-canvas, #0b0f19);
    border: 1px solid var(--rg-border-grid, #1e293b);
    color: var(--rg-text-primary, #f8fafc);
    font-size: 0.75rem;
    padding: 0.2rem 0.5rem;
    border-radius: 4px;
  }

  .badge-kpi--crit {
    border-color: #ef4444;
    color: #f87171;
    background-color: rgba(239, 68, 68, 0.15);
    font-weight: 700;
  }

  .terminal-container {
    flex: 1;
    background-color: #070a12;
    border: 1px solid var(--rg-border-grid, #1e293b);
    border-radius: 8px;
    padding: 1rem;
    overflow-y: auto;
    box-shadow: inset 0 2px 10px rgba(0, 0, 0, 0.6);
    min-height: 350px;
  }

  .terminal-empty {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    height: 100%;
    color: var(--rg-text-muted, #94a3b8);
    font-size: 0.875rem;
    text-align: center;
  }

  .empty-hint {
    font-size: 0.8rem;
    margin-top: 0.25rem;
  }

  .btn-link {
    background: transparent;
    border: none;
    color: var(--rg-accent-cyan, #22d3ee);
    text-decoration: underline;
    cursor: pointer;
    padding: 0;
    font-size: 0.8rem;
  }

  .log-stream {
    display: flex;
    flex-direction: column;
    gap: 0.25rem;
    font-size: 0.8rem;
    line-height: 1.4;
  }

  .log-line {
    display: flex;
    gap: 0.5rem;
    align-items: baseline;
    word-break: break-all;
    padding: 0.15rem 0.35rem;
    border-radius: 3px;
  }

  .log-line:hover {
    background-color: rgba(255, 255, 255, 0.04);
  }

  .log-line--error {
    color: #f87171;
  }

  .log-line--warning {
    color: #fbbf24;
  }

  .log-line--info {
    color: #e2e8f0;
  }

  .log-line--debug {
    color: #94a3b8;
  }

  .log-line--critical {
    background-color: rgba(239, 68, 68, 0.12);
    border-left: 2px solid #ef4444;
  }

  .log-time {
    color: var(--rg-text-muted, #94a3b8);
    font-size: 0.75rem;
    white-space: nowrap;
  }

  .log-badge-sev {
    font-size: 0.65rem;
    font-weight: 700;
    padding: 0.1rem 0.3rem;
    border-radius: 3px;
  }

  .sev--error {
    background-color: #ef4444;
    color: #ffffff;
  }

  .sev--warning {
    background-color: #f59e0b;
    color: #000000;
  }

  .sev--info {
    background-color: var(--rg-bg-elevated, #1e293b);
    color: var(--rg-accent-cyan, #22d3ee);
  }

  .sev--debug {
    background-color: #334155;
    color: #cbd5e1;
  }

  .log-badge-crit {
    background-color: #dc2626;
    color: #ffffff;
    font-size: 0.65rem;
    font-weight: 700;
    padding: 0.1rem 0.35rem;
    border-radius: 3px;
    animation: pulse-crit 1.5s infinite;
  }

  @keyframes pulse-crit {
    0%,
    100% {
      opacity: 1;
    }
    50% {
      opacity: 0.6;
    }
  }

  .log-topic {
    color: var(--rg-accent-cyan, #22d3ee);
    font-size: 0.75rem;
  }

  .log-msg {
    flex: 1;
  }

  /* Modal */
  .modal-backdrop {
    position: fixed;
    inset: 0;
    background-color: rgba(0, 0, 0, 0.7);
    display: flex;
    align-items: center;
    justify-content: center;
    z-index: 50;
    padding: 1rem;
  }

  .modal-dialog {
    background-color: var(--rg-bg-surface, #111827);
    border: 1px solid var(--rg-border-grid, #334155);
    border-radius: 8px;
    width: 100%;
    max-width: 650px;
    overflow: hidden;
    box-shadow: 0 20px 25px -5px rgba(0, 0, 0, 0.5);
  }

  .modal-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 1rem 1.25rem;
    background-color: var(--rg-bg-elevated, #1e293b);
    border-bottom: 1px solid var(--rg-border-grid, #334155);
  }

  .modal-title {
    font-size: 1.1rem;
    font-weight: 700;
    margin: 0;
    color: var(--rg-text-primary, #f8fafc);
  }

  .btn-close-modal {
    background: transparent;
    border: none;
    color: var(--rg-text-muted, #94a3b8);
    font-size: 1.2rem;
    cursor: pointer;
  }

  .modal-body {
    padding: 1.25rem;
    display: flex;
    flex-direction: column;
    gap: 1rem;
  }

  .modal-desc {
    font-size: 0.85rem;
    color: var(--rg-text-secondary, #cbd5e1);
    margin: 0;
    line-height: 1.4;
  }

  .cli-code-block {
    background-color: #070a12;
    border: 1px solid var(--rg-border-grid, #1e293b);
    border-radius: 6px;
    padding: 1rem;
    color: #38bdf8;
    font-size: 0.825rem;
    overflow-x: auto;
    white-space: pre-wrap;
    margin: 0;
  }

  .modal-footer {
    display: flex;
    justify-content: flex-end;
    gap: 0.75rem;
    margin-top: 0.5rem;
  }

  .btn-copy-code {
    background-color: #0284c7;
    color: #ffffff;
    border: none;
    padding: 0.5rem 1rem;
    border-radius: 6px;
    font-weight: 600;
    font-size: 0.85rem;
    cursor: pointer;
  }

  .btn-copy-code:hover {
    background-color: #0369a1;
  }

  .btn-cancel {
    background-color: var(--rg-bg-elevated, #1e293b);
    color: var(--rg-text-secondary, #cbd5e1);
    border: 1px solid var(--rg-border-grid, #334155);
    padding: 0.5rem 1rem;
    border-radius: 6px;
    font-size: 0.85rem;
    cursor: pointer;
  }

  .font-mono {
    font-family: 'JetBrains Mono', 'Ubuntu Mono', monospace;
  }

  .tabular-nums {
    font-variant-numeric: tabular-nums;
  }

  .visually-hidden {
    position: absolute;
    width: 1px;
    height: 1px;
    padding: 0;
    margin: -1px;
    overflow: hidden;
    clip: rect(0, 0, 0, 0);
    white-space: nowrap;
    border: 0;
  }
</style>
