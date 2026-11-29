<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  import type { WebFigDynamic } from '@/types';
  import { ref, computed, onMounted } from 'vue';
  import { http } from '@/api/httpClient';
  import { useI18n } from '@/composables/useI18n';
  import { useManagedTimers } from '@/composables/useManagedTimers';
  import type { AuditLogItem } from '@/types';

  const { t } = useI18n();
  const { setManagedTimeout } = useManagedTimers();

  const loading = ref(false);
  const verifying = ref(false);
  const error = ref<string | null>(null);
  const integrityVerified = ref<boolean | null>(null);
  const integrityReport = ref<{
    integrity_status: 'VERIFIED_INTACT' | 'COMPROMISED' | 'EMPTY';
    verified_records_count: number;
    corrupted_record_id?: string | null;
    message: string;
    root_hash: string;
  } | null>(null);

  // Filtros forenses
  const filterActor = ref('');
  const filterCategory = ref('ALL');
  const filterRouter = ref('');

  const auditLogs = ref<AuditLogItem[]>([]);
  const selectedLog = ref<AuditLogItem | null>(null);

  function pickStringField(item: WebFigDynamic, keys: string[], fallback: string): string {
    for (const k of keys) {
      // eslint-disable-next-line security/detect-object-injection
      const v = item[k];
      if (v !== undefined && v !== null && v !== '') {
        return String(v);
      }
    }
    return fallback;
  }

  function mapRawAuditLog(item: WebFigDynamic): AuditLogItem {
    const routerName = pickStringField(item, ['router_display_name', 'router_name'], '');
    return {
      id: pickStringField(item, ['id'], ''),
      actor_id: pickStringField(item, ['actor_user_id', 'actor_id'], ''),
      actor_username: pickStringField(item, ['actor_username'], 'sistema'),
      actor_role: pickStringField(item, ['actor_role'], 'UNKNOWN') as AuditLogItem['actor_role'],
      action_category: pickStringField(item, ['event_category', 'action_category'], 'GENERAL'),
      action_name: pickStringField(item, ['event_action', 'action_name'], 'OPERACION'),
      router_id: item.router_id ? String(item.router_id) : undefined,
      router_name: routerName || undefined,
      source_ip: pickStringField(item, ['actor_ip', 'source_ip'], 'N/A'),
      http_status: Number(item.status_code ?? item.http_status ?? 200),
      id_key: pickStringField(item, ['idempotency_key', 'id_key'], ''),
      before_state: item.before_state as Record<string, unknown> | undefined,
      after_state: item.after_state as Record<string, unknown> | undefined,
      prev_record_hash: pickStringField(item, ['prev_record_hash'], ''),
      record_sha256_hash: pickStringField(item, ['record_sha256_hash'], ''),
      created_at: pickStringField(item, ['created_at'], new Date().toISOString()),
    };
  }

  async function loadAuditLogs() {
    loading.value = true;
    error.value = null;
    try {
      const res = await http.get<{ items?: WebFigDynamic[] } | WebFigDynamic[]>(
        '/api/v1/audit/logs',
      );
      const raw = Array.isArray(res.data) ? res.data : res.data?.items || [];
      auditLogs.value = raw.map(mapRawAuditLog);
    } catch {
      if (auditLogs.value.length === 0) {
        auditLogs.value = [];
      }
      error.value = 'Error al consultar la bitácora de auditoría.';
    } finally {
      loading.value = false;
    }
  }

  async function verifyWormIntegrity() {
    verifying.value = true;
    error.value = null;
    try {
      const res = await http.post<{
        integrity_status: 'VERIFIED_INTACT' | 'COMPROMISED' | 'EMPTY';
        verified_records_count: number;
        corrupted_record_id?: string | null;
        message: string;
      }>('/api/v1/audit/logs/verify-integrity');
      const payload = res.data;
      const isIntact = payload.integrity_status === 'VERIFIED_INTACT';
      integrityVerified.value = isIntact;
      integrityReport.value = {
        integrity_status: payload.integrity_status,
        verified_records_count: payload.verified_records_count ?? 0,
        corrupted_record_id: payload.corrupted_record_id ?? null,
        message: payload.message || '',
        root_hash: auditLogs.value[0]?.record_sha256_hash || 'GENESIS',
      };
      if (payload.integrity_status === 'COMPROMISED') {
        error.value = payload.message || 'Se detectó alteración en la cadena forense WORM.';
      } else if (payload.integrity_status === 'EMPTY') {
        error.value = payload.message || 'No existen registros en la bitácora WORM para verificar.';
      }
    } catch {
      integrityVerified.value = false;
      integrityReport.value = null;
      error.value = 'No se pudo certificar criptográficamente la cadena de auditoría WORM.';
    } finally {
      verifying.value = false;
    }
  }

  const filteredLogs = computed(() => {
    return auditLogs.value.filter((log) => {
      const matchActor =
        !filterActor.value ||
        log.actor_username.toLowerCase().includes(filterActor.value.toLowerCase());
      const matchCat =
        filterCategory.value === 'ALL' || log.action_category === filterCategory.value;
      const matchRouter =
        !filterRouter.value ||
        (log.router_name &&
          log.router_name.toLowerCase().includes(filterRouter.value.toLowerCase()));
      return matchActor && matchCat && matchRouter;
    });
  });

  function selectLogForInspection(log: AuditLogItem) {
    selectedLog.value = log;
  }

  function downloadBlob(blob: Blob, filename: string) {
    const url =
      typeof URL.createObjectURL === 'function' ? URL.createObjectURL(blob) : 'blob:audit';
    const a = document.createElement('a');
    a.style.display = 'none';
    a.href = url;
    a.download = filename;
    a.setAttribute('download', filename);
    if (typeof document !== 'undefined' && document.body) {
      document.body.appendChild(a);
    }
    a.click();
    setManagedTimeout(() => {
      if (a.parentNode) {
        a.parentNode.removeChild(a);
      }
      if (typeof URL.revokeObjectURL === 'function') {
        URL.revokeObjectURL(url);
      }
    }, 1000);
  }

  async function exportReport(format: 'json' | 'csv') {
    error.value = null;
    const dateStr = new Date().toISOString().slice(0, 10);
    const params = new URLSearchParams({ format });
    if (filterCategory.value && filterCategory.value !== 'ALL') {
      params.set('category', filterCategory.value);
    }
    try {
      const res = await http.get<unknown>(`/api/v1/audit/logs/export?${params.toString()}`);
      if (format === 'json') {
        const content = typeof res.data === 'string' ? res.data : JSON.stringify(res.data, null, 2);
        const blob = new Blob([content], { type: 'application/json;charset=utf-8;' });
        downloadBlob(blob, `rosgrid-audit-report-${dateStr}.json`);
      } else {
        const csvText = typeof res.data === 'string' ? res.data : String(res.data ?? '');
        const blob = new Blob([csvText], { type: 'text/csv;charset=utf-8;' });
        downloadBlob(blob, `rosgrid-audit-report-${dateStr}.csv`);
      }
    } catch {
      error.value = 'Error al exportar el reporte forense firmado desde el servidor.';
    }
  }

  onMounted(() => {
    loadAuditLogs();
  });
</script>

<template>
  <div class="audit-view" role="region" aria-labelledby="audit-title">
    <!-- Cabecera -->
    <header class="audit-header">
      <div>
        <h1 id="audit-title" class="audit-title">
          {{ t('audit_logs.title', 'Consola Forense de Auditoría Inmutable (WORM)') }}
        </h1>
        <p class="audit-subtitle">
          {{
            t(
              'audit_logs.subtitle',
              'Cadena criptográfica SHA-256 inalterable y certificación de cadena de custodia para roles autorizados',
            )
          }}
        </p>
      </div>

      <div class="audit-header-actions">
        <button
          id="btn-refresh-audit-logs"
          type="button"
          class="btn btn--refresh"
          :disabled="loading"
          @click="loadAuditLogs"
        >
          <span>🔄 {{ t('audit_logs.btn_refresh', 'Actualizar') }}</span>
        </button>
        <button
          type="button"
          class="btn btn--verify"
          :disabled="verifying"
          @click="verifyWormIntegrity"
        >
          <span v-if="verifying">⏳ {{ t('audit_logs.verifying', 'Verificando Cadena...') }}</span>
          <span v-else
            >🔒 {{ t('audit_logs.btn_verify_integrity', 'Certificar Cadena WORM') }}</span
          >
        </button>

        <button type="button" class="btn btn--secondary" @click="exportReport('csv')">
          {{ t('audit_logs.btn_export_csv', '📥 Exportar CSV') }}
        </button>
        <button type="button" class="btn btn--secondary" @click="exportReport('json')">
          {{ t('audit_logs.btn_export_json', '📥 Exportar JSON Firmado') }}
        </button>
      </div>
    </header>

    <!-- Alerta de Error Forense -->
    <div v-if="error" class="audit-error-banner" role="alert">
      {{ error }}
    </div>

    <!-- Certificación Criptográfica Sello WORM -->
    <section
      v-if="integrityVerified === true && integrityReport"
      class="integrity-seal"
      role="region"
      aria-labelledby="seal-heading"
    >
      <div class="seal-icon">🛡️</div>
      <div class="seal-content">
        <h2 id="seal-heading" class="seal-title">
          Cadena de Custodia Criptográfica Certificada (WORM 100% Íntegra)
        </h2>
        <p class="seal-desc">
          {{ integrityReport.message }} (<strong>{{
            integrityReport.verified_records_count
          }}</strong>
          registros verificados).
        </p>
        <div class="seal-hash font-mono">Root / Último Hash: {{ integrityReport.root_hash }}</div>
      </div>
    </section>

    <section
      v-else-if="integrityVerified === false && integrityReport?.integrity_status === 'COMPROMISED'"
      class="integrity-seal integrity-seal--compromised"
      role="alert"
      aria-labelledby="seal-compromised-heading"
    >
      <div class="seal-icon">🚨</div>
      <div class="seal-content">
        <h2 id="seal-compromised-heading" class="seal-title">
          Violación de Integridad Detectada en la Cadena WORM
        </h2>
        <p class="seal-desc">
          {{ integrityReport.message }} (Verificados antes de ruptura:
          <strong>{{ integrityReport.verified_records_count }}</strong>
          <span v-if="integrityReport.corrupted_record_id">
            · Registro afectado: <code>{{ integrityReport.corrupted_record_id }}</code></span
          >).
        </p>
      </div>
    </section>

    <!-- Filtros Forenses -->
    <section class="filters-card" aria-label="Filtros forenses de auditoría">
      <div class="filter-group">
        <label for="filter-actor" class="filter-label">{{
          t('audit_logs.th_actor', 'Usuario:')
        }}</label>
        <input
          id="filter-actor"
          v-model="filterActor"
          type="text"
          :placeholder="t('audit_logs.filter_actor', 'ej. carlos.admin')"
          class="form-input"
        />
      </div>

      <div class="filter-group">
        <label for="filter-cat" class="filter-label">{{
          t('audit_logs.filter_category', 'Categoría:')
        }}</label>
        <select id="filter-cat" v-model="filterCategory" class="form-select">
          <option value="ALL">{{ t('audit_logs.all_categories', 'Todas las Categorías') }}</option>
          <option value="AUTH">AUTH (Inicio / 2FA)</option>
          <option value="AUTHENTICATION">AUTHENTICATION</option>
          <option value="OPERATIONS">OPERATIONS</option>
          <option value="NETWORK">NETWORK</option>
          <option value="INVENTORY">INVENTORY</option>
          <option value="BACKUPS">BACKUPS</option>
          <option value="SWITCHING_SECURITY">SWITCHING_SECURITY</option>
          <option value="ROGUE_DHCP_MITIGATION">ROGUE_DHCP_MITIGATION</option>
          <option value="GOVERNANCE">GOVERNANCE</option>
          <option value="VAULT">VAULT (Bóveda Step-Up)</option>
          <option value="WEBFIG_L1">WEBFIG_L1 (Capa 1)</option>
          <option value="WEBFIG_L2">WEBFIG_L2 (Capa 2)</option>
          <option value="MAKER_CHECKER">MAKER_CHECKER</option>
          <option value="SAFEMODE">SAFEMODE</option>
          <option value="SESSION_KILL">SESSION_KILL</option>
        </select>
      </div>

      <div class="filter-group">
        <label for="filter-router" class="filter-label">{{
          t('audit_logs.th_target', 'Router Afectado:')
        }}</label>
        <input
          id="filter-router"
          v-model="filterRouter"
          type="text"
          :placeholder="t('audit_logs.filter_router', 'ej. RB5009')"
          class="form-input"
        />
      </div>
    </section>

    <!-- Contenedor Principal: Tabla + Inspector Lateral -->
    <div class="audit-layout">
      <!-- Tabla de Registros -->
      <section
        class="logs-table-container"
        tabindex="0"
        aria-label="Lista de registros de auditoría"
      >
        <div v-if="loading" class="text-muted p-4">Cargando bitácora de auditoría...</div>

        <table v-else class="audit-table">
          <thead>
            <tr>
              <th scope="col">{{ t('audit_logs.th_timestamp', 'Timestamp UTC') }}</th>
              <th scope="col">{{ t('audit_logs.th_actor', 'Actor & Rol') }}</th>
              <th scope="col">IP Origen</th>
              <th scope="col">{{ t('audit_logs.th_category', 'Categoría') }}</th>
              <th scope="col">{{ t('audit_logs.th_action', 'Acción') }}</th>
              <th scope="col">{{ t('audit_logs.th_target', 'Router') }}</th>
              <th scope="col">{{ t('audit_logs.th_status', 'HTTP') }}</th>
              <th scope="col">{{ t('audit_logs.th_hash', 'Hash SHA-256') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="log in filteredLogs"
              :key="log.id"
              class="audit-row"
              :class="{ 'audit-row--selected': selectedLog?.id === log.id }"
              tabindex="0"
              @click="selectLogForInspection(log)"
              @keydown.enter="selectLogForInspection(log)"
            >
              <td class="font-mono text-xs">
                {{ new Date(log.created_at).toLocaleString() }}
              </td>
              <td>
                <div class="font-bold">{{ log.actor_username }}</div>
                <div class="text-muted text-xs">{{ log.actor_role }}</div>
              </td>
              <td class="font-mono text-xs">{{ log.source_ip }}</td>
              <td>
                <span class="badge badge--cat">{{ log.action_category }}</span>
              </td>
              <td class="font-bold text-xs">{{ log.action_name }}</td>
              <td class="text-xs">{{ log.router_name || 'N/A' }}</td>
              <td>
                <span class="badge badge--http">{{ log.http_status }}</span>
              </td>
              <td class="font-mono text-xs" :title="log.record_sha256_hash">
                {{ log.record_sha256_hash.slice(0, 8) }}...
              </td>
            </tr>
          </tbody>
        </table>
      </section>

      <!-- Panel Inspector Forense Lateral -->
      <section v-if="selectedLog" class="inspector-panel" aria-labelledby="inspector-title">
        <div class="inspector-header">
          <h2 id="inspector-title" class="inspector-title">Inspección Forense de Registro</h2>
          <button
            type="button"
            class="btn-close"
            aria-label="Cerrar panel de inspección"
            @click="selectedLog = null"
          >
            ✕
          </button>
        </div>

        <div class="inspector-content">
          <div class="detail-group">
            <span class="detail-label">ID Registro:</span>
            <span class="font-mono">{{ selectedLog.id }}</span>
          </div>

          <div class="detail-group">
            <span class="detail-label">Idempotency-Key:</span>
            <span class="font-mono text-xs">{{ selectedLog.id_key }}</span>
          </div>

          <!-- Hash Chain -->
          <div class="hash-chain-box">
            <div class="chain-step">
              <span class="chain-label">Prev Record Hash:</span>
              <code class="chain-hash">{{ selectedLog.prev_record_hash }}</code>
            </div>
            <div class="chain-arrow">⬇️ Enlace Criptográfico SHA-256</div>
            <div class="chain-step">
              <span class="chain-label">This Record Hash:</span>
              <code class="chain-hash chain-hash--current">{{
                selectedLog.record_sha256_hash
              }}</code>
            </div>
          </div>

          <!-- Comparador de Estados (Before vs After) -->
          <div class="states-diff">
            <div class="state-col">
              <span class="state-heading">Estado Previo (Before)</span>
              <pre class="state-json">{{ JSON.stringify(selectedLog.before_state, null, 2) }}</pre>
            </div>
            <div class="state-col">
              <span class="state-heading">Estado Posterior (After)</span>
              <pre class="state-json">{{ JSON.stringify(selectedLog.after_state, null, 2) }}</pre>
            </div>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
  .audit-view {
    display: flex;
    flex-direction: column;
    gap: 1.25rem;
    padding: 1.25rem;
    color: #e2e8f0;
  }

  .audit-header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    flex-wrap: wrap;
    gap: 1rem;
    border-bottom: 1px solid #1e293b;
    padding-bottom: 1rem;
  }

  .audit-title {
    font-size: 1.35rem;
    font-weight: 700;
    color: #38bdf8;
    margin: 0;
  }

  .audit-subtitle {
    font-size: 0.85rem;
    color: #94a3b8;
    margin: 0.25rem 0 0;
  }

  .audit-header-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem;
  }

  .btn {
    display: inline-flex;
    align-items: center;
    gap: 0.5rem;
    padding: 0.5rem 0.85rem;
    font-size: 0.85rem;
    font-weight: 600;
    border-radius: 4px;
    cursor: pointer;
    border: 1px solid transparent;
  }

  .btn--verify {
    background: #0369a1;
    color: white;
    border-color: #38bdf8;
  }

  .btn--secondary,
  .btn--refresh {
    background: #1e293b;
    color: #cbd5e1;
    border-color: #475569;
  }

  /* Integrity Seal */
  .integrity-seal {
    background: rgba(34, 197, 94, 0.1);
    border: 2px solid #22c55e;
    border-radius: 6px;
    padding: 1rem 1.25rem;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 1rem;
  }

  .seal-icon {
    font-size: 2rem;
  }

  .seal-title {
    font-size: 1rem;
    font-weight: 700;
    color: #4ade80;
    margin: 0;
  }

  .seal-desc {
    font-size: 0.85rem;
    color: #cbd5e1;
    margin: 0.25rem 0;
  }

  .seal-hash {
    font-size: 0.75rem;
    color: #86efac;
  }

  /* Filters */
  .filters-card {
    background: #0f172a;
    border: 1px solid #1e293b;
    border-radius: 6px;
    padding: 0.75rem 1rem;
    display: flex;
    gap: 1.5rem;
    flex-wrap: wrap;
    align-items: center;
  }

  .filter-group {
    display: flex;
    align-items: center;
    gap: 0.5rem;
  }

  .filter-label {
    font-size: 0.8rem;
    color: #94a3b8;
  }

  .form-input,
  .form-select {
    background: #1e293b;
    border: 1px solid #475569;
    color: #f1f5f9;
    padding: 0.35rem 0.6rem;
    border-radius: 4px;
    font-size: 0.8rem;
  }

  /* Layout */
  .audit-layout {
    display: grid;
    grid-template-columns: 1fr;
    gap: 1.25rem;
  }

  @media (min-width: 1200px) {
    .audit-layout {
      grid-template-columns: 1fr 420px;
    }
  }

  .logs-table-container {
    background: #0f172a;
    border: 1px solid #1e293b;
    border-radius: 6px;
    overflow-x: auto;
  }

  .audit-table {
    width: 100%;
    border-collapse: collapse;
    font-size: 0.85rem;
  }

  .audit-table th {
    background: #182234;
    padding: 0.5rem 0.75rem;
    text-align: left;
    color: #94a3b8;
    border-bottom: 1px solid #334155;
    white-space: nowrap;
  }

  .audit-row {
    cursor: pointer;
    border-bottom: 1px solid #1e293b;
  }

  .audit-row:hover {
    background: #1e293b;
  }

  .audit-row--selected {
    background: rgba(2, 132, 199, 0.15);
  }

  .audit-table td {
    padding: 0.5rem 0.75rem;
  }

  .font-mono {
    font-family: monospace;
  }

  .font-bold {
    font-weight: 600;
  }

  .text-xs {
    font-size: 0.75rem;
  }

  .text-muted {
    color: #94a3b8;
  }

  .badge {
    font-size: 0.7rem;
    padding: 0.15rem 0.4rem;
    border-radius: 3px;
    font-weight: 600;
  }

  .badge--cat {
    background: #1e293b;
    color: #38bdf8;
    border: 1px solid #334155;
  }

  .badge--http {
    background: rgba(34, 197, 94, 0.2);
    color: #4ade80;
  }

  /* Inspector Lateral */
  .inspector-panel {
    background: #0f172a;
    border: 1px solid #38bdf8;
    border-radius: 6px;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }

  .inspector-header {
    background: #1e293b;
    padding: 0.75rem 1rem;
    display: flex;
    justify-content: space-between;
    align-items: center;
    border-bottom: 1px solid #334155;
  }

  .inspector-title {
    font-size: 0.95rem;
    font-weight: 600;
    color: #f1f5f9;
    margin: 0;
  }

  .btn-close {
    background: transparent;
    border: none;
    color: #94a3b8;
    font-size: 1rem;
    cursor: pointer;
  }

  .inspector-content {
    padding: 1rem;
    display: flex;
    flex-direction: column;
    gap: 1rem;
    overflow-y: auto;
    max-height: 80vh;
  }

  .detail-group {
    display: flex;
    flex-direction: column;
    gap: 0.2rem;
  }

  .detail-label {
    font-size: 0.75rem;
    color: #94a3b8;
  }

  /* Hash chain */
  .hash-chain-box {
    background: #111827;
    border: 1px solid #374151;
    border-radius: 4px;
    padding: 0.75rem;
    display: flex;
    flex-direction: column;
    gap: 0.5rem;
  }

  .chain-step {
    display: flex;
    flex-direction: column;
    gap: 0.2rem;
  }

  .chain-label {
    font-size: 0.7rem;
    color: #9ca3af;
  }

  .chain-hash {
    font-size: 0.7rem;
    word-break: break-all;
    color: #93c5fd;
  }

  .chain-hash--current {
    color: #4ade80;
  }

  .chain-arrow {
    font-size: 0.75rem;
    color: #fbbf24;
    text-align: center;
  }

  /* States diff */
  .states-diff {
    display: flex;
    flex-direction: column;
    gap: 0.75rem;
  }

  .state-col {
    display: flex;
    flex-direction: column;
    gap: 0.25rem;
  }

  .state-heading {
    font-size: 0.75rem;
    font-weight: 600;
    color: #cbd5e1;
  }

  .state-json {
    background: #090d16;
    border: 1px solid #1e293b;
    border-radius: 4px;
    padding: 0.5rem;
    font-family: monospace;
    font-size: 0.75rem;
    color: #e2e8f0;
    max-height: 160px;
    overflow-y: auto;
    margin: 0;
  }

  .audit-error-banner {
    background: rgba(239, 68, 68, 0.14);
    border: 1px solid rgba(239, 68, 68, 0.45);
    color: #fecaca;
    border-radius: 6px;
    padding: 0.75rem 1rem;
    font-size: 0.85rem;
  }

  .integrity-seal--compromised {
    background: rgba(239, 68, 68, 0.14);
    border-color: rgba(239, 68, 68, 0.6);
  }
</style>
