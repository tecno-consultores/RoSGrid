<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue';
  import { http } from '@/api/httpClient';
  import { useI18n } from '@/composables/useI18n';
  import { useManagedTimers } from '@/composables/useManagedTimers';
  import type { RouterPermissionItem, UserManagementItem } from '@/types';

  const { t } = useI18n();
  const { setManagedTimeout } = useManagedTimers();

  const props = defineProps<{
    isOpen: boolean;
    user: UserManagementItem | null;
  }>();

  const emit = defineEmits<{
    (e: 'close'): void;
    (e: 'saved', permissions: RouterPermissionItem[]): void;
  }>();

  const isLoading = ref(false);
  const isSaving = ref(false);
  const errorMessage = ref('');
  const successMessage = ref('');
  const searchQuery = ref('');
  const hasAllRoutersAccess = ref(false);

  // Lista de permisos por router
  const permissionsList = ref<RouterPermissionItem[]>([]);

  const availableTags = computed(() =>
    Array.from(
      new Set(
        permissionsList.value
          .map((p) => p.tag?.trim())
          .filter((tag): tag is string => Boolean(tag)),
      ),
    ),
  );

  const availableNetworkRoles = computed(() =>
    Array.from(
      new Set(
        permissionsList.value
          .map((p) => p.network_role?.trim())
          .filter((role): role is string => Boolean(role)),
      ),
    ),
  );

  // Filtro reactivo en la tabla de routers
  const filteredPermissions = computed(() => {
    const q = searchQuery.value.trim().toLowerCase();
    if (!q) return permissionsList.value;
    return permissionsList.value.filter(
      (p) =>
        p.router_name.toLowerCase().includes(q) ||
        (p.network_role && p.network_role.toLowerCase().includes(q)) ||
        (p.tag && p.tag.toLowerCase().includes(q)),
    );
  });

  async function loadUserPermissions() {
    if (!props.user) return;
    isLoading.value = true;
    errorMessage.value = '';
    hasAllRoutersAccess.value = props.user.has_all_routers_access;

    try {
      const res = await http.get<{
        has_all_routers_access: boolean;
        permissions: RouterPermissionItem[];
      }>(`/api/v1/users/${props.user.id}/router-permissions`);

      hasAllRoutersAccess.value =
        res.data.has_all_routers_access ?? props.user.has_all_routers_access;
      permissionsList.value = res.data.permissions || [];
    } catch (err: unknown) {
      const error = err as { message?: string; detail?: string };
      errorMessage.value =
        error.detail || error.message || t('users_mgmt.router_matrix_modal.err_load');
      permissionsList.value = [];
    } finally {
      isLoading.value = false;
    }
  }

  watch(
    [() => props.isOpen, () => props.user],
    ([open, usr]) => {
      if (open && usr) {
        errorMessage.value = '';
        successMessage.value = '';
        loadUserPermissions();
      }
    },
    { immediate: true },
  );

  // Asignación rápida por lote
  function assignByFilter(
    key: 'can_read' | 'can_write_layer1' | 'can_execute_diagnostics',
    value: boolean,
  ) {
    for (const item of filteredPermissions.value) {
      if (key === 'can_read') {
        item.can_read = value;
      } else if (key === 'can_write_layer1') {
        item.can_write_layer1 = value;
      } else if (key === 'can_execute_diagnostics') {
        item.can_execute_diagnostics = value;
      }
    }
  }

  function assignByRole(role: string) {
    for (const item of permissionsList.value) {
      if (item.network_role === role) {
        item.can_read = true;
        item.can_execute_diagnostics = true;
      }
    }
  }

  function assignByTag(tag: string) {
    for (const item of permissionsList.value) {
      if (item.tag === tag) {
        item.can_read = true;
        item.can_write_layer1 = true;
      }
    }
  }

  async function handleSave() {
    if (!props.user) return;
    isSaving.value = true;
    errorMessage.value = '';
    successMessage.value = '';

    try {
      await http.put(`/api/v1/users/${props.user.id}/router-permissions`, {
        has_all_routers_access: hasAllRoutersAccess.value,
        router_assignments: permissionsList.value,
        permissions: permissionsList.value,
      });

      successMessage.value = t('users_mgmt.router_matrix_modal.msg_saved');
      emit('saved', permissionsList.value);
      setManagedTimeout(() => {
        emit('close');
      }, 1000);
    } catch (err: unknown) {
      const error = err as { message?: string; detail?: string };
      errorMessage.value =
        error.detail || error.message || t('users_mgmt.router_matrix_modal.err_save');
    } finally {
      isSaving.value = false;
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
    <div
      class="rg-matrix-modal"
      role="dialog"
      aria-modal="true"
      aria-labelledby="matrix-modal-title"
    >
      <header class="modal-header">
        <div>
          <h2 id="matrix-modal-title" class="modal-title">
            {{ t('users_mgmt.router_matrix_modal.title') }}
          </h2>
          <p v-if="user" class="modal-subtitle">
            {{ t('users_mgmt.router_matrix_modal.operator_label') }}
            <strong>{{ user.full_name || user.username }}</strong> ({{ user.role }})
          </p>
        </div>
        <button
          type="button"
          class="btn-close"
          :aria-label="t('users_mgmt.router_matrix_modal.close_aria')"
          @click="emit('close')"
        >
          ✕
        </button>
      </header>

      <div class="modal-body">
        <div v-if="errorMessage" class="msg-banner msg-banner--error" role="alert">
          {{ errorMessage }}
        </div>
        <div v-if="successMessage" class="msg-banner msg-banner--success" role="status">
          {{ successMessage }}
        </div>

        <!-- Switch Maestro: Acceso a todos los routers -->
        <div class="master-switch-box">
          <label class="switch-label">
            <input
              id="master-all-access-switch"
              v-model="hasAllRoutersAccess"
              type="checkbox"
              class="switch-input"
            />
            <span class="switch-slider" aria-hidden="true"></span>
            <span class="switch-text">
              {{ t('users_mgmt.router_matrix_modal.master_switch_label') }}
            </span>
          </label>
          <span class="switch-help">
            {{ t('users_mgmt.router_matrix_modal.master_switch_help') }}
          </span>
        </div>

        <!-- Tabla detallada cuando hasAllRoutersAccess es falso -->
        <div v-if="!hasAllRoutersAccess" class="matrix-table-container">
          <!-- Barra de búsqueda y asignación por lote -->
          <div class="matrix-toolbar">
            <input
              id="matrix-search"
              v-model="searchQuery"
              type="search"
              :placeholder="t('users_mgmt.router_matrix_modal.search_placeholder')"
              class="search-input"
              :aria-label="t('users_mgmt.router_matrix_modal.search_aria')"
            />

            <div class="batch-buttons">
              <button type="button" class="btn-batch" @click="assignByFilter('can_read', true)">
                {{ t('users_mgmt.router_matrix_modal.batch_read_all') }}
              </button>
              <button
                type="button"
                class="btn-batch"
                @click="assignByFilter('can_write_layer1', true)"
              >
                {{ t('users_mgmt.router_matrix_modal.batch_l1_all') }}
              </button>
              <button
                type="button"
                class="btn-batch"
                @click="assignByFilter('can_execute_diagnostics', true)"
              >
                {{ t('users_mgmt.router_matrix_modal.batch_diag_all') }}
              </button>
              <button
                v-for="tag in availableTags"
                :key="`tag-${tag}`"
                type="button"
                class="btn-batch"
                @click="assignByTag(tag)"
              >
                + Tag: {{ tag }}
              </button>
              <button
                v-for="role in availableNetworkRoles"
                :key="`role-${role}`"
                type="button"
                class="btn-batch"
                @click="assignByRole(role)"
              >
                + {{ role }}
              </button>
            </div>
          </div>

          <div class="table-scroll">
            <table
              class="rg-matrix-table"
              :aria-label="t('users_mgmt.router_matrix_modal.table_aria')"
            >
              <thead>
                <tr>
                  <th scope="col">{{ t('users_mgmt.router_matrix_modal.th_router') }}</th>
                  <th scope="col">{{ t('users_mgmt.router_matrix_modal.th_role_tag') }}</th>
                  <th scope="col">{{ t('users_mgmt.router_matrix_modal.th_read') }}</th>
                  <th scope="col">{{ t('users_mgmt.router_matrix_modal.th_write_l1') }}</th>
                  <th scope="col">{{ t('users_mgmt.router_matrix_modal.th_write_l2') }}</th>
                  <th scope="col">{{ t('users_mgmt.router_matrix_modal.th_rpc_l2') }}</th>
                  <th scope="col">{{ t('users_mgmt.router_matrix_modal.th_bulk_l2') }}</th>
                  <th scope="col">{{ t('users_mgmt.router_matrix_modal.th_export_rsc') }}</th>
                  <th scope="col">{{ t('users_mgmt.router_matrix_modal.th_diag') }}</th>
                  <th scope="col">{{ t('users_mgmt.router_matrix_modal.th_backup') }}</th>
                  <th scope="col">{{ t('users_mgmt.router_matrix_modal.th_reboot') }}</th>
                  <th scope="col">{{ t('users_mgmt.router_matrix_modal.th_bypass_mc') }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="item in filteredPermissions" :key="item.router_id">
                  <td class="cell-name">
                    <strong>{{ item.router_name }}</strong>
                  </td>
                  <td class="cell-tags">
                    <span v-if="item.network_role" class="badge-role">{{ item.network_role }}</span>
                    <span v-if="item.tag" class="badge-tag">{{ item.tag }}</span>
                  </td>
                  <td class="cell-check">
                    <input
                      :id="`chk-read-${item.router_id}`"
                      v-model="item.can_read"
                      type="checkbox"
                      :aria-label="
                        t('users_mgmt.router_matrix_modal.aria_read', { name: item.router_name })
                      "
                    />
                  </td>
                  <td class="cell-check">
                    <input
                      :id="`chk-l1-${item.router_id}`"
                      v-model="item.can_write_layer1"
                      type="checkbox"
                      :aria-label="
                        t('users_mgmt.router_matrix_modal.aria_l1', { name: item.router_name })
                      "
                    />
                  </td>
                  <td class="cell-check">
                    <input
                      :id="`chk-l2-${item.router_id}`"
                      v-model="item.can_write_layer2"
                      type="checkbox"
                      :aria-label="
                        t('users_mgmt.router_matrix_modal.aria_l2', { name: item.router_name })
                      "
                    />
                  </td>
                  <td class="cell-check">
                    <input
                      :id="`chk-rpc-${item.router_id}`"
                      v-model="item.can_execute_l2_rpc"
                      type="checkbox"
                      :aria-label="
                        t('users_mgmt.router_matrix_modal.aria_rpc', { name: item.router_name })
                      "
                    />
                  </td>
                  <td class="cell-check">
                    <input
                      :id="`chk-bulk-${item.router_id}`"
                      v-model="item.can_bulk_edit_l2"
                      type="checkbox"
                      :aria-label="
                        t('users_mgmt.router_matrix_modal.aria_bulk', { name: item.router_name })
                      "
                    />
                  </td>
                  <td class="cell-check">
                    <input
                      :id="`chk-export-${item.router_id}`"
                      v-model="item.can_export_l2_rsc"
                      type="checkbox"
                      :aria-label="
                        t('users_mgmt.router_matrix_modal.aria_export', { name: item.router_name })
                      "
                    />
                  </td>
                  <td class="cell-check">
                    <input
                      :id="`chk-diag-${item.router_id}`"
                      v-model="item.can_execute_diagnostics"
                      type="checkbox"
                      :aria-label="
                        t('users_mgmt.router_matrix_modal.aria_diag', { name: item.router_name })
                      "
                    />
                  </td>
                  <td class="cell-check">
                    <input
                      :id="`chk-bku-${item.router_id}`"
                      v-model="item.can_trigger_backup"
                      type="checkbox"
                      :aria-label="
                        t('users_mgmt.router_matrix_modal.aria_backup', { name: item.router_name })
                      "
                    />
                  </td>
                  <td class="cell-check">
                    <input
                      :id="`chk-reb-${item.router_id}`"
                      v-model="item.can_reboot"
                      type="checkbox"
                      :aria-label="
                        t('users_mgmt.router_matrix_modal.aria_reboot', { name: item.router_name })
                      "
                    />
                  </td>
                  <td class="cell-check">
                    <input
                      :id="`chk-mc-${item.router_id}`"
                      v-model="item.bypass_maker_checker"
                      type="checkbox"
                      :aria-label="
                        t('users_mgmt.router_matrix_modal.aria_bypass_mc', {
                          name: item.router_name,
                        })
                      "
                    />
                  </td>
                </tr>
                <tr v-if="filteredPermissions.length === 0">
                  <td colspan="12" class="cell-empty">
                    {{ t('users_mgmt.router_matrix_modal.empty') }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <footer class="modal-footer">
        <button type="button" class="btn-secondary" :disabled="isSaving" @click="emit('close')">
          {{ t('common.cancel') }}
        </button>
        <button type="button" class="btn-primary" :disabled="isSaving" @click="handleSave">
          {{ isSaving ? t('common.saving') : t('users_mgmt.router_matrix_modal.btn_save') }}
        </button>
      </footer>
    </div>
  </div>
</template>

<style scoped>
  .rg-modal-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(11, 15, 25, 0.8);
    backdrop-filter: blur(4px);
    display: flex;
    align-items: center;
    justify-content: center;
    z-index: 1050;
    padding: 16px;
  }

  .rg-matrix-modal {
    width: 100%;
    max-width: 980px;
    max-height: 90vh;
    display: flex;
    flex-direction: column;
    background-color: var(--rg-bg-surface, #111827);
    border: 1px solid var(--rg-border-grid, #1e293b);
    border-radius: var(--rg-radius-lg, 8px);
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
    font-size: 1.2rem;
    font-weight: 700;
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

  .btn-close:hover {
    color: var(--rg-text-primary, #f8fafc);
  }

  .modal-body {
    padding: 20px;
    overflow-y: auto;
    flex: 1;
    display: flex;
    flex-direction: column;
    gap: 16px;
  }

  .msg-banner {
    padding: 10px 14px;
    border-radius: 6px;
    font-size: 0.85rem;
  }

  .msg-banner--error {
    background: rgba(239, 68, 68, 0.15);
    border: 1px solid #ef4444;
    color: #f87171;
  }

  .msg-banner--success {
    background: rgba(16, 185, 129, 0.15);
    border: 1px solid #10b981;
    color: #34d399;
  }

  .master-switch-box {
    background-color: var(--rg-bg-canvas, #0b0f19);
    border: 1px solid var(--rg-border-grid, #1e293b);
    border-radius: 6px;
    padding: 14px 16px;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  .switch-label {
    display: flex;
    align-items: center;
    gap: 10px;
    cursor: pointer;
    font-size: 0.95rem;
    font-weight: 600;
    color: var(--rg-text-primary, #f8fafc);
  }

  .switch-help {
    font-size: 0.8rem;
    color: var(--rg-text-muted, #94a3b8);
    margin-left: 30px;
  }

  .matrix-toolbar {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    margin-bottom: 12px;
    flex-wrap: wrap;
  }

  .search-input {
    flex: 1;
    min-width: 240px;
    padding: 8px 12px;
    background: var(--rg-bg-canvas, #0b0f19);
    border: 1px solid var(--rg-border-grid, #1e293b);
    border-radius: 6px;
    color: var(--rg-text-primary, #f8fafc);
    font-size: 0.85rem;
  }

  .batch-buttons {
    display: flex;
    gap: 8px;
  }

  .btn-batch {
    background: var(--rg-bg-canvas, #0b0f19);
    border: 1px solid var(--rg-border-grid, #1e293b);
    color: var(--rg-accent-cyan, #22d3ee);
    padding: 6px 10px;
    border-radius: 4px;
    font-size: 0.75rem;
    cursor: pointer;
  }

  .btn-batch:hover {
    border-color: var(--rg-accent-cyan, #22d3ee);
  }

  .table-scroll {
    overflow-x: auto;
    border: 1px solid var(--rg-border-grid, #1e293b);
    border-radius: 6px;
  }

  .rg-matrix-table {
    width: 100%;
    border-collapse: collapse;
    font-size: 0.85rem;
    text-align: left;
  }

  .rg-matrix-table th {
    background-color: var(--rg-bg-elevated, #1e293b);
    color: var(--rg-text-secondary, #cbd5e1);
    padding: 8px 12px;
    border-bottom: 1px solid var(--rg-border-grid, #334155);
    white-space: nowrap;
  }

  .rg-matrix-table td {
    padding: 8px 12px;
    border-bottom: 1px solid var(--rg-border-grid, #1e293b);
    color: var(--rg-text-primary, #f8fafc);
  }

  .cell-name strong {
    color: var(--rg-text-primary, #f8fafc);
    font-family: 'JetBrains Mono', monospace;
  }

  .cell-tags {
    display: flex;
    gap: 4px;
    flex-wrap: wrap;
  }

  .badge-role {
    font-size: 0.7rem;
    background: rgba(34, 211, 238, 0.15);
    color: #22d3ee;
    padding: 2px 6px;
    border-radius: 4px;
  }

  .badge-tag {
    font-size: 0.7rem;
    background: rgba(148, 163, 184, 0.2);
    color: #cbd5e1;
    padding: 2px 6px;
    border-radius: 4px;
  }

  .cell-check {
    text-align: center;
  }

  .cell-check input {
    cursor: pointer;
  }

  .cell-empty {
    text-align: center;
    color: var(--rg-text-muted, #94a3b8);
    padding: 24px;
  }

  .modal-footer {
    display: flex;
    justify-content: flex-end;
    gap: 12px;
    padding: 16px 20px;
    border-top: 1px solid var(--rg-border-grid, #1e293b);
  }

  .btn-primary {
    background-color: var(--rg-accent-cyan, #22d3ee);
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
    border-radius: 6px;
    padding: 8px 18px;
    cursor: pointer;
  }
</style>
