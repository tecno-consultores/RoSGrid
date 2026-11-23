<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  import { ref, onMounted, onBeforeUnmount } from 'vue';
  import { http, resolveUrl, ApiError, extractApiErrorMessage } from '@/api/httpClient';
  import { useInventoryStore } from '@/stores/useInventoryStore';
  import { useI18n } from '@/composables/useI18n';
  import type { CsvDryRunResponse } from '@/types';

  const { t } = useI18n();

  const props = defineProps<{
    isOpen: boolean;
  }>();

  const emit = defineEmits<{
    (e: 'close'): void;
    (e: 'imported', count: number): void;
  }>();

  const templateDownloadUrl = resolveUrl('/api/v1/inventory/template-csv');

  function refreshNetworkRoles() {
    try {
      const inventoryStore = useInventoryStore();
      void inventoryStore.fetchNetworkRoles();
    } catch {
      // Ignorar si Pinia no está inicializado en tests unitarios aislados
    }
  }

  const MAX_CSV_BYTES = 2 * 1024 * 1024;
  const MAX_CSV_ROWS = 500;

  function getCsvTooLargeError(): string {
    return t(
      'inventory.csv_wizard.err_file_too_large',
      'El archivo CSV excede el límite máximo permitido de 2 MB (HTTP 413).',
    );
  }

  const step = ref<1 | 2>(1);
  const isProcessing = ref(false);
  const errorMessage = ref('');
  const selectedFile = ref<File | null>(null);
  const dryRunResult = ref<CsvDryRunResponse | null>(null);

  function resetState() {
    step.value = 1;
    selectedFile.value = null;
    dryRunResult.value = null;
    errorMessage.value = '';
    isProcessing.value = false;
  }

  function handleFileChange(event: Event) {
    const target = event.target as HTMLInputElement;
    if (target.files && target.files.length > 0) {
      const file = target.files[0];
      selectedFile.value = file;
      if (file.size > MAX_CSV_BYTES) {
        errorMessage.value = getCsvTooLargeError();
      } else {
        errorMessage.value = '';
      }
    }
  }

  async function handleDryRunSubmit() {
    if (!selectedFile.value) {
      errorMessage.value = t('inventory.csv_wizard.err_no_file');
      return;
    }
    if (selectedFile.value.size > MAX_CSV_BYTES) {
      errorMessage.value = getCsvTooLargeError();
      return;
    }

    isProcessing.value = true;
    errorMessage.value = '';

    const formData = new FormData();
    formData.append('file', selectedFile.value);

    try {
      const res = await http.post<CsvDryRunResponse>(
        '/api/v1/inventory/import-csv/dry-run',
        formData,
      );
      dryRunResult.value = res.data;
      if (res.data && res.data.total_rows > MAX_CSV_ROWS) {
        errorMessage.value = t(
          'inventory.csv_wizard.err_max_rows',
          `El archivo CSV supera el límite máximo de ${MAX_CSV_ROWS} filas por importación.`,
        );
      }
      step.value = 2;
      refreshNetworkRoles();
    } catch (rawErr: unknown) {
      if (rawErr instanceof ApiError && rawErr.status === 413) {
        errorMessage.value = extractApiErrorMessage(rawErr, getCsvTooLargeError());
      } else {
        errorMessage.value = extractApiErrorMessage(rawErr, t('inventory.csv_wizard.err_dry_run'));
      }
    } finally {
      isProcessing.value = false;
    }
  }

  async function handleCommitImport() {
    if (!selectedFile.value) return;
    if (selectedFile.value.size > MAX_CSV_BYTES) {
      errorMessage.value = getCsvTooLargeError();
      return;
    }
    isProcessing.value = true;
    errorMessage.value = '';

    const formData = new FormData();
    formData.append('file', selectedFile.value);

    try {
      const res = await http.post<{ imported_count: number }>(
        '/api/v1/inventory/import-csv/commit',
        formData,
      );
      const count = res.data?.imported_count ?? dryRunResult.value?.valid_rows_count ?? 0;
      refreshNetworkRoles();
      emit('imported', count);
      resetState();
      emit('close');
    } catch (rawErr: unknown) {
      if (rawErr instanceof ApiError && rawErr.status === 413) {
        errorMessage.value = extractApiErrorMessage(rawErr, getCsvTooLargeError());
      } else {
        errorMessage.value = extractApiErrorMessage(rawErr, t('inventory.csv_wizard.err_commit'));
      }
    } finally {
      isProcessing.value = false;
    }
  }

  function handleEscapeKey(e: KeyboardEvent): void {
    if (e.key === 'Escape' && props.isOpen) {
      emit('close');
    }
  }

  onMounted(() => {
    if (typeof window !== 'undefined') {
      window.addEventListener('keydown', handleEscapeKey);
    }
  });

  onBeforeUnmount(() => {
    if (typeof window !== 'undefined') {
      window.removeEventListener('keydown', handleEscapeKey);
    }
  });
</script>

<template>
  <div v-if="isOpen" class="rg-modal-backdrop" @click.self="emit('close')">
    <div class="rg-modal" role="dialog" aria-modal="true" aria-labelledby="csv-wizard-title">
      <header class="modal-header">
        <h2 id="csv-wizard-title" class="modal-title">
          {{ t('inventory.csv_wizard.title', { step }) }}
        </h2>
        <button
          type="button"
          class="btn-close"
          :aria-label="t('inventory.csv_wizard.close_aria')"
          @click="emit('close')"
        >
          ✕
        </button>
      </header>

      <div class="modal-body">
        <div v-if="errorMessage" class="banner banner--error" role="alert">
          {{ errorMessage }}
        </div>

        <!-- PASO 1: Selección de Archivo y Dry-Run -->
        <div v-if="step === 1" class="step-content">
          <p class="step-help">
            {{ t('inventory.csv_wizard.step1_help') }}
          </p>

          <div class="template-box">
            <span>{{ t('inventory.csv_wizard.no_template') }}</span>
            <a
              :href="templateDownloadUrl"
              download="rosgrid-inventario-plantilla.csv"
              class="btn-download-template"
            >
              {{ t('inventory.csv_wizard.download_template') }}
            </a>
          </div>

          <div class="file-drop-area">
            <label for="csv-file-input" class="file-label">
              <span class="file-icon" aria-hidden="true">📂</span>
              <span class="file-instruction">
                {{ selectedFile ? selectedFile.name : t('inventory.csv_wizard.drop_instruction') }}
              </span>
              <input
                id="csv-file-input"
                type="file"
                accept=".csv"
                class="file-input-hidden"
                @change="handleFileChange"
              />
            </label>
          </div>
        </div>

        <!-- PASO 2: Resultados del Dry-Run y Confirmación -->
        <div v-else class="step-content">
          <div v-if="dryRunResult" class="dryrun-summary">
            <span class="badge-valid">
              {{ t('inventory.csv_wizard.valid_rows', { count: dryRunResult.valid_rows_count }) }}
            </span>
            <span v-if="dryRunResult.invalid_rows_count > 0" class="badge-invalid">
              {{
                t('inventory.csv_wizard.invalid_rows', { count: dryRunResult.invalid_rows_count })
              }}
            </span>
          </div>

          <p class="step-help">
            {{ t('inventory.csv_wizard.step2_help') }}
          </p>

          <div class="table-scroll">
            <table
              class="rg-preview-table"
              :aria-label="t('inventory.csv_wizard.preview_table_aria')"
            >
              <thead>
                <tr>
                  <th scope="col">{{ t('inventory.csv_wizard.th_line') }}</th>
                  <th scope="col">{{ t('inventory.csv_wizard.th_status') }}</th>
                  <th scope="col">{{ t('inventory.csv_wizard.th_name') }}</th>
                  <th scope="col">{{ t('inventory.csv_wizard.th_ip') }}</th>
                  <th scope="col">{{ t('inventory.csv_wizard.th_serial') }}</th>
                  <th scope="col">{{ t('inventory.csv_wizard.th_notes') }}</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="row in dryRunResult?.rows"
                  :key="row.line"
                  :class="{ 'row--invalid': !row.is_valid }"
                >
                  <td>{{ row.line }}</td>
                  <td>
                    <span :class="row.is_valid ? 'text-ok' : 'text-err'">
                      {{
                        row.is_valid
                          ? t('inventory.csv_wizard.status_valid')
                          : t('inventory.csv_wizard.status_invalid')
                      }}
                    </span>
                  </td>
                  <td>
                    <strong>{{ row.display_name }}</strong>
                  </td>
                  <td>
                    <code>{{ row.ip_address }}</code>
                  </td>
                  <td>
                    <code>{{ row.serial_number }}</code>
                  </td>
                  <td>{{ row.error || t('inventory.csv_wizard.ready_to_import') }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <footer class="modal-footer">
        <button
          v-if="step === 2"
          type="button"
          class="btn-secondary"
          :disabled="isProcessing"
          @click="step = 1"
        >
          {{ t('inventory.csv_wizard.btn_back') }}
        </button>

        <button type="button" class="btn-secondary" :disabled="isProcessing" @click="emit('close')">
          {{ t('common.cancel') }}
        </button>

        <button
          v-if="step === 1"
          type="button"
          class="btn-primary"
          :disabled="isProcessing"
          @click="handleDryRunSubmit"
        >
          {{
            isProcessing
              ? t('inventory.csv_wizard.btn_validating')
              : t('inventory.csv_wizard.btn_validate')
          }}
        </button>

        <button
          v-else
          type="button"
          class="btn-primary"
          :disabled="isProcessing || !dryRunResult || dryRunResult.valid_rows_count === 0"
          @click="handleCommitImport"
        >
          {{
            isProcessing
              ? t('inventory.csv_wizard.btn_importing')
              : t('inventory.csv_wizard.btn_confirm_import', {
                  count: dryRunResult?.valid_rows_count ?? 0,
                })
          }}
        </button>
      </footer>
    </div>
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

  .rg-modal {
    width: 100%;
    max-width: 720px;
    max-height: 90vh;
    display: flex;
    flex-direction: column;
    background-color: var(--rg-bg-surface, #111827);
    border: 1px solid var(--rg-border-grid, #1e293b);
    border-radius: 8px;
    box-shadow: 0 20px 25px -5px rgba(0, 0, 0, 0.6);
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
    font-weight: 700;
    color: var(--rg-accent-cyan, #22d3ee);
    margin: 0;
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
    overflow-y: auto;
    flex: 1;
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

  .step-help {
    font-size: 0.85rem;
    color: var(--rg-text-secondary, #cbd5e1);
    margin: 0;
  }

  .template-box {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 10px 14px;
    background: var(--rg-bg-canvas, #0b0f19);
    border: 1px solid var(--rg-border-grid, #1e293b);
    border-radius: 6px;
    font-size: 0.85rem;
  }

  .btn-download-template {
    background: transparent;
    border: 1px solid var(--rg-accent-cyan, #22d3ee);
    color: var(--rg-accent-cyan, #22d3ee);
    padding: 6px 12px;
    border-radius: 4px;
    cursor: pointer;
    font-size: 0.8rem;
    text-decoration: none;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    transition:
      background 0.15s ease,
      color 0.15s ease;
  }

  .btn-download-template:hover {
    background: rgba(34, 211, 238, 0.1);
  }

  .file-drop-area {
    border: 2px dashed var(--rg-border-grid, #1e293b);
    border-radius: 8px;
    padding: 36px 20px;
    text-align: center;
    background: var(--rg-bg-canvas, #0b0f19);
    cursor: pointer;
  }

  .file-drop-area:hover {
    border-color: var(--rg-accent-cyan, #22d3ee);
  }

  .file-label {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 10px;
    cursor: pointer;
  }

  .file-icon {
    font-size: 2.2rem;
  }

  .file-instruction {
    font-size: 0.9rem;
    color: var(--rg-text-primary, #f8fafc);
  }

  .file-input-hidden {
    position: absolute;
    width: 1px;
    height: 1px;
    padding: 0;
    margin: -1px;
    overflow: hidden;
    clip: rect(0, 0, 0, 0);
    border: 0;
  }

  .dryrun-summary {
    display: flex;
    gap: 12px;
  }

  .badge-valid {
    background: rgba(16, 185, 129, 0.15);
    color: #34d399;
    border: 1px solid #10b981;
    padding: 4px 10px;
    border-radius: 4px;
    font-size: 0.8rem;
    font-weight: 600;
  }

  .badge-invalid {
    background: rgba(239, 68, 68, 0.15);
    color: #f87171;
    border: 1px solid #ef4444;
    padding: 4px 10px;
    border-radius: 4px;
    font-size: 0.8rem;
    font-weight: 600;
  }

  .table-scroll {
    overflow-x: auto;
    border: 1px solid var(--rg-border-grid, #1e293b);
    border-radius: 6px;
  }

  .rg-preview-table {
    width: 100%;
    border-collapse: collapse;
    font-size: 0.8rem;
    text-align: left;
  }

  .rg-preview-table th {
    background: var(--rg-bg-elevated, #1e293b);
    color: var(--rg-text-secondary, #cbd5e1);
    padding: 8px 12px;
    border-bottom: 1px solid var(--rg-border-grid, #334155);
  }

  .rg-preview-table td {
    padding: 8px 12px;
    border-bottom: 1px solid var(--rg-border-grid, #1e293b);
    color: var(--rg-text-primary, #f8fafc);
  }

  .row--invalid {
    background: rgba(239, 68, 68, 0.08);
  }

  .text-ok {
    color: #34d399;
  }

  .text-err {
    color: #f87171;
  }

  .modal-footer {
    display: flex;
    justify-content: flex-end;
    gap: 12px;
    padding: 16px 20px;
    border-top: 1px solid var(--rg-border-grid, #1e293b);
  }

  .btn-primary {
    background: var(--rg-accent-cyan, #22d3ee);
    color: #0b0f19;
    border: none;
    border-radius: 6px;
    padding: 8px 18px;
    font-weight: 700;
    cursor: pointer;
  }

  .btn-primary:disabled {
    opacity: 0.6;
    cursor: not-allowed;
  }

  .btn-secondary {
    background: transparent;
    border: 1px solid var(--rg-border-grid, #1e293b);
    color: var(--rg-text-secondary, #cbd5e1);
    padding: 8px 18px;
    border-radius: 6px;
    cursor: pointer;
  }
</style>
