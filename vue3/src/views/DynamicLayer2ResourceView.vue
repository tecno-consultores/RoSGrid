<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  import type { WebFigDynamic } from '@/types';
  import {
    ref,
    computed,
    watch,
    onMounted,
    onBeforeUnmount,
    onActivated,
    onDeactivated,
  } from 'vue';
  import { useRoute } from 'vue-router';
  import { http, extractApiErrorMessage } from '@/api/httpClient';
  import { useI18n } from '@/composables/useI18n';
  import { useManagedTimers } from '@/composables/useManagedTimers';
  import { useAuthStore } from '@/stores/useAuthStore';
  import { useWebFigStore } from '@/stores/useWebFigStore';
  import { useInventoryStore } from '@/stores/useInventoryStore';
  import { useLayer2ColumnProfiles } from '@/composables/useLayer2ColumnProfiles';
  import { canWriteWebFig } from '@/router/rbacPolicy';
  import { getPresetsForRosPath, type Layer2TemplatePreset } from '@/data/layer2PresetsCatalog';
  import type {
    TableColumn,
    Layer2ResourceResponse,
    Layer2RpcActionDescriptor,
    Layer2QueryFilterItem,
    Layer2BulkResponse,
    Layer2ExportResponse,
  } from '@/types';
  import RgDataTable from '@/components/common/RgDataTable.vue';
  import RgLayer2RpcActionModal from '@/components/webfig/RgLayer2RpcActionModal.vue';
  import RgLayer2QueryBuilder from '@/components/webfig/RgLayer2QueryBuilder.vue';
  import RgLayer2RscExportDiffModal from '@/components/webfig/RgLayer2RscExportDiffModal.vue';
  import RgConfirmModal from '@/components/common/RgConfirmModal.vue';

  type Layer2ColumnSchema = Layer2ResourceResponse['columns_schema'][number];

  const MAX_COMPACT_COLUMNS = 8;
  const MAX_CELL_CHARS = 42;

  const PRIORITY_COLUMN_KEYS = [
    '.id',
    'id',
    'name',
    'common-name',
    'subject-alt-name',
    'issuer',
    'comment',
    'type',
    'interface',
    'address',
    'network',
    'gateway',
    'remote-peer',
    'vpls-id',
    'key-type',
    'key-size',
    'days-valid',
    'expires-after',
    'trusted',
    'ca',
    'expired',
    'revoked',
    'enabled',
    'disabled',
    'running',
    'mtu',
    'status',
  ];

  const route = useRoute();
  const { t } = useI18n();
  const { setManagedTimeout } = useManagedTimers();
  const routerId = computed(() => String(route.params.routerId || ''));
  const rosPath = computed(() => String(route.params.rosPath || 'mpls'));
  const authStore = useAuthStore();
  const webFigStore = useWebFigStore();
  const inventoryStore = useInventoryStore();
  const columnProfiles = useLayer2ColumnProfiles();
  const tenantSlugKey = computed(() => authStore.tenantSlug || 'default');
  const canWrite = computed(() => canWriteWebFig('WEBFIG_L2_UNIVERSAL', authStore, true));

  const isLoading = ref(false);
  const resourceData = ref<Layer2ResourceResponse>({
    ros_path: rosPath.value,
    title: t('webfig.layer2.default_title'),
    is_singleton: false,
    columns_schema: [
      { key: 'name', label: t('webfig.layer2.col_name'), type: 'string' },
      { key: 'enabled', label: t('webfig.layer2.col_enabled'), type: 'boolean_ros' },
      { key: 'mtu', label: 'MTU', type: 'integer' },
    ],
    rpc_actions: [],
    schema_source: 'inferred',
    items: [],
    form_data: {},
  });

  const searchQuery = ref('');
  const compactColumnsMode = ref(true);
  const isColumnPickerOpen = ref(false);
  const customSelectedKeys = ref<string[]>([]);

  // Spec 54 — 27.16.2: RPC Action Modal State
  const isRpcModalOpen = ref(false);
  const activeRpcDescriptor = ref<Layer2RpcActionDescriptor | null>(null);
  const activeRpcTargetRow = ref<Record<string, unknown> | null>(null);
  const isRpcSubmitting = ref(false);

  // Spec 54 — 27.16.4: Query Builder (.query & .proplist) State
  const isQueryBuilderOpen = ref(false);
  const queryFilters = ref<Layer2QueryFilterItem[]>([]);
  const proplistActive = ref(false);

  // Spec 54 — 27.16.5: Multi-Row Selection & Bulk Operations State
  const selectedRowIds = ref<string[]>([]);
  const bulkCommentDraft = ref('');

  // Spec 54 — 27.16.6: Contextual .rsc Export & Diff State
  const isExportModalOpen = ref(false);
  const exportResult = ref<Layer2ExportResponse | null>(null);
  const isExportLoading = ref(false);

  const isModalOpen = ref(false);
  const activeRecord = ref<Record<string, unknown>>({});
  const successMessage = ref('');
  const errorMessage = ref('');

  const isPackageNotInstalled = computed(
    () => resourceData.value.schema_source === 'package_not_installed',
  );

  const availablePresets = computed<Layer2TemplatePreset[]>(() =>
    getPresetsForRosPath(rosPath.value),
  );

  const menuRpcActions = computed<Layer2RpcActionDescriptor[]>(() =>
    (resourceData.value.rpc_actions || []).filter((a) => a.scope === 'menu'),
  );

  const rowRpcActions = computed<Layer2RpcActionDescriptor[]>(() =>
    (resourceData.value.rpc_actions || []).filter((a) => a.scope === 'row'),
  );

  const hasWideSchema = computed(
    () => resourceData.value.columns_schema.length > MAX_COMPACT_COLUMNS,
  );

  function prioritizeCompactColumns(allCols: Layer2ColumnSchema[]): Layer2ColumnSchema[] {
    const byPriority = PRIORITY_COLUMN_KEYS.map((pKey) =>
      allCols.find((c) => c.key === pKey),
    ).filter((col): col is Layer2ColumnSchema => Boolean(col));
    const seen = new Set(byPriority.map((c) => c.key));
    const remaining = allCols.filter((c) => !seen.has(c.key));
    return [...byPriority, ...remaining].slice(0, MAX_COMPACT_COLUMNS);
  }

  const visibleSchemaColumns = computed<Layer2ColumnSchema[]>(() => {
    const allCols = resourceData.value.columns_schema;
    if (customSelectedKeys.value.length > 0) {
      const filtered = allCols.filter((c) => customSelectedKeys.value.includes(c.key));
      if (filtered.length > 0) return filtered;
    }
    if (!compactColumnsMode.value || allCols.length <= MAX_COMPACT_COLUMNS) {
      return allCols;
    }
    return prioritizeCompactColumns(allCols);
  });

  function extractErrorDetail(err: unknown, fallback: string): string {
    return extractApiErrorMessage(err, fallback);
  }

  const tableColumns = computed<TableColumn[]>(() => {
    return visibleSchemaColumns.value.map((col) => ({
      key: col.key,
      label: col.label,
      sortable: true,
      formatter: (row: Record<string, unknown>) => {
        const val = Object.entries(row).find(([k]) => k === col.key)?.[1];
        if (typeof val === 'boolean') return val ? 'true' : 'false';
        const rawStr = String(val ?? '');
        if (rawStr.length > MAX_CELL_CHARS) {
          return `${rawStr.slice(0, MAX_CELL_CHARS - 3)}...`;
        }
        return rawStr;
      },
    }));
  });

  const filteredItems = computed<Record<string, unknown>[]>(() => {
    const q = searchQuery.value.trim().toLowerCase();
    if (!q) return resourceData.value.items;
    return resourceData.value.items.filter((row) =>
      Object.values(row).some((val) =>
        String(val ?? '')
          .toLowerCase()
          .includes(q),
      ),
    );
  });

  function showSuccessBanner(msg: string) {
    successMessage.value = msg;
    setManagedTimeout(() => {
      successMessage.value = '';
    }, 4000);
  }

  function toggleCompactColumnsMode() {
    customSelectedKeys.value = [];
    compactColumnsMode.value = !compactColumnsMode.value;
  }

  function isColumnChecked(key: string): boolean {
    return visibleSchemaColumns.value.some((c) => c.key === key);
  }

  function toggleSingleColumn(key: string) {
    const currentKeys = visibleSchemaColumns.value.map((c) => c.key);
    if (currentKeys.includes(key)) {
      if (currentKeys.length <= 1) return;
      customSelectedKeys.value = currentKeys.filter((k) => k !== key);
    } else {
      customSelectedKeys.value = [...currentKeys, key];
    }
  }

  function handleSaveColumnProfile() {
    const activeKeys = visibleSchemaColumns.value.map((c) => c.key);
    columnProfiles.saveColumnProfile(rosPath.value, activeKeys, tenantSlugKey.value);
    customSelectedKeys.value = [...activeKeys];
    showSuccessBanner(
      t('webfig.layer2.msg_profile_saved', { count: activeKeys.length, path: rosPath.value }),
    );
  }

  function handleResetColumnProfile() {
    columnProfiles.clearColumnProfile(rosPath.value, tenantSlugKey.value);
    customSelectedKeys.value = [];
    compactColumnsMode.value = true;
    showSuccessBanner(t('webfig.layer2.msg_profile_reset', { path: rosPath.value }));
  }

  function getRecordId(row: Record<string, unknown>): string {
    return String(row.id ?? row['.id'] ?? '');
  }

  async function loadResource(forceRefresh = false) {
    isLoading.value = true;
    errorMessage.value = '';
    selectedRowIds.value = [];
    compactColumnsMode.value = true;
    customSelectedKeys.value = columnProfiles.loadSavedColumns(rosPath.value, tenantSlugKey.value);
    try {
      const query = forceRefresh ? '?refresh=true' : '';
      const [res, rpcRes] = await Promise.all([
        http.get<Layer2ResourceResponse>(
          `/api/v1/routers/${routerId.value}/webfig/layer2/resource/${rosPath.value}${query}`,
        ),
        http
          .get<Layer2RpcActionDescriptor[]>(
            `/api/v1/routers/${routerId.value}/webfig/layer2/rpc-catalog/${rosPath.value}`,
          )
          .catch(() => ({ data: [] as Layer2RpcActionDescriptor[] })),
      ]);
      const rawTitle =
        res.data.title ||
        rosPath.value
          .split('/')
          .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
          .join(' / ');
      const mergedRpc = (rpcRes.data?.length ? rpcRes.data : res.data?.rpc_actions) || [];
      const isArrayData = Array.isArray(res.data);
      const baseData = (isArrayData ? {} : res.data || {}) as Partial<Layer2ResourceResponse>;
      resourceData.value = {
        ...baseData,
        ros_path: rosPath.value,
        title: rawTitle,
        is_singleton: Boolean(baseData.is_singleton),
        columns_schema: Array.isArray(baseData.columns_schema) ? baseData.columns_schema : [],
        items: isArrayData
          ? (res.data as unknown as WebFigDynamic[])
          : Array.isArray(baseData.items)
            ? baseData.items
            : [],
        rpc_actions: mergedRpc,
        form_data:
          baseData.form_data ||
          (baseData.is_singleton && baseData.items?.[0] ? { ...baseData.items[0] } : {}),
      };
    } catch (err: unknown) {
      resourceData.value = {
        ros_path: rosPath.value,
        title: t('webfig.layer2.module_title', { path: rosPath.value }),
        is_singleton: false,
        columns_schema: [],
        rpc_actions: [],
        items: [],
      };
      errorMessage.value = extractErrorDetail(err, t('webfig.layer2.err_query_router'));
    } finally {
      isLoading.value = false;
    }
  }

  const isInspectingSchema = ref(false);
  async function handleInspectSchema() {
    isInspectingSchema.value = true;
    try {
      const res = await http.get<{
        columns_schema?: Array<{
          key: string;
          label: string;
          type: string;
          read_only?: boolean;
          required?: boolean;
          enum_options?: string[];
          description?: string;
        }>;
        source?: 'inspect' | 'inferred' | 'catalog_fallback' | 'package_not_installed';
      }>(`/api/v1/routers/${routerId.value}/webfig/layer2/inspect/${rosPath.value}`);
      if (res.data?.columns_schema?.length) {
        resourceData.value.columns_schema = res.data.columns_schema;
        resourceData.value.schema_source = res.data.source || 'inferred';
        showSuccessBanner(
          t('webfig.layer2.msg_schema_inspected', { count: res.data.columns_schema.length }),
        );
      } else {
        showSuccessBanner(t('webfig.layer2.msg_schema_done'));
      }
    } catch (err: unknown) {
      errorMessage.value = extractErrorDetail(err, t('webfig.layer2.err_inspect_schema'));
    } finally {
      isInspectingSchema.value = false;
    }
  }

  function openCreateModal() {
    activeRecord.value = {};
    isModalOpen.value = true;
  }

  function openEditModal(row: Record<string, unknown>) {
    activeRecord.value = { ...row };
    isModalOpen.value = true;
  }

  function applyPresetTemplate(preset: Layer2TemplatePreset) {
    activeRecord.value = {
      ...activeRecord.value,
      ...preset.values,
    };
  }

  // Spec 54 — 27.16.2: Abrir y Ejecutar Acción RPC
  function openRpcActionModal(
    descriptor: Layer2RpcActionDescriptor,
    row: Record<string, unknown> | null = null,
  ) {
    activeRpcDescriptor.value = descriptor;
    activeRpcTargetRow.value = row;
    isRpcModalOpen.value = true;
  }

  async function handleExecuteRpcAction(payload: {
    action: string;
    params: Record<string, unknown>;
    target_id?: string | null;
    requires_safe_mode: boolean;
  }) {
    isRpcSubmitting.value = true;
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/layer2/command/${rosPath.value}`,
        payload,
      );
      if (
        payload.requires_safe_mode ||
        res?.status === 202 ||
        (res?.data as { status?: string } | undefined)?.status === 'INTERCEPTED_FOR_APPROVAL'
      ) {
        const intercepted = webFigStore.handleMutationResponse(res, 60);
        if (intercepted) {
          isRpcModalOpen.value = false;
          showSuccessBanner(
            (res?.data as { detail?: string } | undefined)?.detail ||
              t('webfig.layer2.msg_maker_checker_cmd'),
          );
          await loadResource(true);
          return;
        }
      }
      isRpcModalOpen.value = false;
      showSuccessBanner(t('webfig.layer2.msg_rpc_success', { action: payload.action }));
      await loadResource(true);
    } catch (err: unknown) {
      errorMessage.value = extractErrorDetail(
        err,
        t('webfig.layer2.err_rpc_action', { action: payload.action }),
      );
    } finally {
      isRpcSubmitting.value = false;
    }
  }

  // Spec 54 — 27.16.4: Ejecutar Consulta Server-Side (.query & .proplist)
  async function handleExecuteServerQuery() {
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const proplistPayload = proplistActive.value
        ? Array.from(new Set(['.id', ...visibleSchemaColumns.value.map((c) => c.key)]))
        : null;
      const res = await http.post<Layer2ResourceResponse>(
        `/api/v1/routers/${routerId.value}/webfig/layer2/query/${rosPath.value}`,
        {
          proplist: proplistPayload,
          filters: queryFilters.value,
        },
      );
      resourceData.value = {
        ...resourceData.value,
        items: res.data.items,
        active_proplist: res.data.active_proplist,
        active_query: res.data.active_query,
      };
      showSuccessBanner(t('webfig.layer2.msg_query_applied', { count: res.data.items.length }));
    } catch (err: unknown) {
      errorMessage.value = extractErrorDetail(err, t('webfig.layer2.err_query_exec'));
    } finally {
      isLoading.value = false;
    }
  }

  // Spec 54 — 27.16.5: Ejecutar Operación por Lote bajo Ventana Única Safe Mode 60s
  async function handleBulkAction(action: 'enable' | 'disable' | 'comment' | 'remove') {
    if (selectedRowIds.value.length === 0) return;
    try {
      const res = await http.post<Layer2BulkResponse>(
        `/api/v1/routers/${routerId.value}/webfig/layer2/bulk/${rosPath.value}`,
        {
          action,
          ids: selectedRowIds.value,
          comment: action === 'comment' ? bulkCommentDraft.value.trim() : undefined,
        },
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      selectedRowIds.value = [];
      bulkCommentDraft.value = '';
      if (intercepted) {
        showSuccessBanner(
          (res?.data as { detail?: string } | undefined)?.detail ||
            t('webfig.layer2.msg_maker_checker_bulk'),
        );
      } else {
        showSuccessBanner(
          t('webfig.layer2.msg_bulk_applied', {
            action,
            ok: res.data.succeeded_ids.length,
            total: res.data.total_requested,
          }),
        );
      }
      await loadResource(true);
    } catch (err: unknown) {
      errorMessage.value = extractErrorDetail(err, t('webfig.layer2.err_bulk_exec', { action }));
    }
  }

  // Spec 54 — 27.16.6: Exportación Contextual .rsc y Diff contra Respaldo Git
  async function handleOpenExportModal(
    opts: { compact: boolean; hide_sensitive: boolean } = { compact: true, hide_sensitive: true },
  ) {
    isExportModalOpen.value = true;
    isExportLoading.value = true;
    try {
      const res = await http.post<Layer2ExportResponse>(
        `/api/v1/routers/${routerId.value}/webfig/layer2/export/${rosPath.value}`,
        opts,
      );
      exportResult.value = res.data;
    } catch (err: unknown) {
      errorMessage.value = extractErrorDetail(err, t('webfig.layer2.err_export_rsc'));
    } finally {
      isExportLoading.value = false;
    }
  }

  function syncIdentityMetadataIfApplicable() {
    if (
      rosPath.value !== 'system/identity' ||
      !resourceData.value.form_data ||
      typeof resourceData.value.form_data.name !== 'string'
    ) {
      return;
    }
    const newIdent = resourceData.value.form_data.name.trim();
    if (!newIdent) return;
    const cur =
      webFigStore.currentRouter ||
      inventoryStore.routers.find((r) => r.id === routerId.value) ||
      null;
    if (cur) {
      const updatedRouter = {
        ...cur,
        ros_identity: newIdent,
        display_name: newIdent,
      };
      webFigStore.setCurrentRouter(updatedRouter);
      inventoryStore.updateRouter(updatedRouter);
    }
  }

  async function handleSaveRecord() {
    try {
      if (resourceData.value.is_singleton) {
        const res = await http.patch(
          `/api/v1/routers/${routerId.value}/webfig/layer2/resource/${rosPath.value}`,
          { attributes: resourceData.value.form_data, enable_safemode: true },
        );
        const intercepted = webFigStore.handleMutationResponse(res, 60);
        if (!intercepted) {
          syncIdentityMetadataIfApplicable();
        }
        showSuccessBanner(
          intercepted
            ? (res?.data as { detail?: string } | undefined)?.detail ||
                t('webfig.layer2.msg_maker_checker_change')
            : t('webfig.layer2.msg_singleton_saved'),
        );
      } else {
        const recId = getRecordId(activeRecord.value);
        const res = recId
          ? await http.patch(
              `/api/v1/routers/${routerId.value}/webfig/layer2/resource/${rosPath.value}/${encodeURIComponent(recId)}`,
              activeRecord.value,
            )
          : await http.post(
              `/api/v1/routers/${routerId.value}/webfig/layer2/resource/${rosPath.value}`,
              activeRecord.value,
            );
        const intercepted = webFigStore.handleMutationResponse(res, 60);
        showSuccessBanner(
          intercepted
            ? (res?.data as { detail?: string } | undefined)?.detail ||
                t('webfig.layer2.msg_maker_checker_op')
            : t('webfig.layer2.msg_record_saved'),
        );
        isModalOpen.value = false;
      }
      loadResource(true);
    } catch (err: unknown) {
      errorMessage.value = extractErrorDetail(err, t('webfig.layer2.err_save_config'));
    }
  }

  const pendingDeleteRow = ref<Record<string, unknown> | null>(null);
  const isDeletingRecord = ref(false);

  function handleDeleteRecord(row: Record<string, unknown>) {
    const recId = getRecordId(row);
    if (!recId) return;
    pendingDeleteRow.value = row;
  }

  async function confirmDeleteRecord() {
    const row = pendingDeleteRow.value;
    if (!row) return;
    const recId = getRecordId(row);
    if (!recId) {
      pendingDeleteRow.value = null;
      return;
    }
    isDeletingRecord.value = true;
    try {
      const res = await http.delete(
        `/api/v1/routers/${routerId.value}/webfig/layer2/resource/${rosPath.value}/${encodeURIComponent(recId)}`,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      showSuccessBanner(
        intercepted
          ? (res?.data as { detail?: string } | undefined)?.detail ||
              t('webfig.layer2.msg_maker_checker_del')
          : t('webfig.layer2.msg_record_deleted'),
      );
      loadResource(true);
    } catch (err: unknown) {
      errorMessage.value = extractApiErrorMessage(err, t('webfig.layer2.err_delete_record'));
    } finally {
      isDeletingRecord.value = false;
      pendingDeleteRow.value = null;
    }
  }

  let isViewActive = true;
  let isRefreshBound = false;

  const handleWebFigRefresh = (ev: Event) => {
    if (!isViewActive) return;
    const detail = (ev as CustomEvent)?.detail;
    loadResource(Boolean(detail?.forceRefresh ?? true));
  };

  function bindWebFigRefresh() {
    if (isRefreshBound || typeof window === 'undefined') return;
    window.addEventListener('rosgrid:webfig-refresh', handleWebFigRefresh);
    isRefreshBound = true;
  }

  function unbindWebFigRefresh() {
    if (!isRefreshBound || typeof window === 'undefined') return;
    window.removeEventListener('rosgrid:webfig-refresh', handleWebFigRefresh);
    isRefreshBound = false;
  }

  onMounted(() => {
    isViewActive = true;
    bindWebFigRefresh();
  });

  onActivated(() => {
    isViewActive = true;
    bindWebFigRefresh();
  });

  onDeactivated(() => {
    isViewActive = false;
    unbindWebFigRefresh();
  });

  onBeforeUnmount(() => {
    isViewActive = false;
    unbindWebFigRefresh();
  });

  watch(
    [routerId, rosPath],
    () => {
      if (!isViewActive) return;
      if (routerId.value && route.params.rosPath) {
        loadResource();
      }
    },
    { immediate: true },
  );
</script>

<template>
  <div class="layer2-view">
    <header class="view-header">
      <div class="view-header__info">
        <h2 class="view-title">{{ t('webfig.layer2.title_prefix') }} — {{ resourceData.title }}</h2>
        <p class="view-subtitle">
          {{ t('webfig.layer2.routeros_path') }} <code>/{{ rosPath }}</code>
          <span v-if="(resourceData.columns_schema?.length ?? 0) > 0" class="schema-badge">
            {{
              t('webfig.layer2.visible_columns_badge', {
                visible: visibleSchemaColumns.length,
                total: resourceData.columns_schema?.length || 0,
              })
            }}
          </span>
          <span
            v-if="resourceData.schema_source"
            class="schema-source-badge"
            :title="t('webfig.layer2.schema_source_title', { source: resourceData.schema_source })"
          >
            {{
              resourceData.schema_source === 'inspect'
                ? t('webfig.layer2.source_inspect')
                : resourceData.schema_source === 'catalog_fallback'
                  ? t('webfig.layer2.source_catalog')
                  : resourceData.schema_source === 'package_not_installed'
                    ? t('webfig.layer2.source_pkg_missing')
                    : t('webfig.layer2.source_inferred')
            }}
          </span>
        </p>
      </div>

      <div class="view-header__actions">
        <!-- Botón de Refrescar Datos en Vivo con Bypass de Caché -->
        <button
          id="btn-webfig-refresh"
          type="button"
          class="btn-toolbar font-tabular"
          :disabled="isLoading"
          :aria-label="t('webfig.layer2.refresh_aria')"
          @click="loadResource(true)"
        >
          {{ isLoading ? t('webfig.layer2.refreshing') : t('webfig.layer2.refresh') }}
        </button>

        <!-- Botón de Introspección de Esquema en Vivo -->
        <button
          id="btn-inspect-schema"
          type="button"
          class="btn-toolbar"
          :disabled="isInspectingSchema"
          @click="handleInspectSchema"
        >
          🔍
          {{
            isInspectingSchema ? t('webfig.layer2.inspecting') : t('webfig.layer2.inspect_schema')
          }}
        </button>

        <!-- Spec 54 — 27.16.2: Acciones RPC a Nivel de Menú -->
        <template v-if="canWrite">
          <button
            v-for="rpc in menuRpcActions"
            :id="`btn-rpc-menu-${rpc.action}`"
            :key="rpc.action"
            type="button"
            class="btn-rpc-menu"
            @click="openRpcActionModal(rpc, null)"
          >
            {{ rpc.icon }} {{ rpc.label }}
          </button>
        </template>

        <!-- Spec 54 — 27.16.6: Exportación Contextual .rsc y Diff -->
        <button
          id="btn-layer2-rsc-export"
          type="button"
          class="btn-toolbar"
          @click="handleOpenExportModal()"
        >
          {{ t('webfig.layer2.export_rsc') }}
        </button>

        <button
          v-if="canWrite && !resourceData.is_singleton"
          type="button"
          class="btn-primary"
          :disabled="isPackageNotInstalled"
          @click="openCreateModal"
        >
          {{ t('webfig.layer2.new_record') }}
        </button>
      </div>
    </header>

    <!-- Barra de herramientas responsiva para tablas de Capa 2 -->
    <div v-if="!resourceData.is_singleton" class="layer2-toolbar">
      <div class="toolbar-search-wrap">
        <input
          id="layer2-search-input"
          v-model="searchQuery"
          type="search"
          class="toolbar-search-input"
          :placeholder="t('webfig.layer2.search_placeholder')"
          :aria-label="t('webfig.layer2.search_aria')"
        />
      </div>

      <div class="toolbar-controls">
        <!-- Spec 54 — 27.16.4: Botón para abrir/cerrar Query Builder Server-Side -->
        <button
          id="btn-toggle-query-builder"
          type="button"
          class="btn-toolbar"
          :class="{ 'btn-toolbar--active': isQueryBuilderOpen || queryFilters.length > 0 }"
          @click="isQueryBuilderOpen = !isQueryBuilderOpen"
        >
          {{ t('webfig.layer2.query_builder_btn') }}
          <span v-if="queryFilters.length > 0">({{ queryFilters.length }})</span>
        </button>

        <button
          v-if="hasWideSchema"
          id="btn-toggle-columns-mode"
          type="button"
          class="btn-toolbar"
          :class="{ 'btn-toolbar--active': compactColumnsMode && customSelectedKeys.length === 0 }"
          @click="toggleCompactColumnsMode"
        >
          {{
            compactColumnsMode && customSelectedKeys.length === 0
              ? t('webfig.layer2.compact_view_active', {
                  visible: visibleSchemaColumns.length,
                  total: resourceData.columns_schema.length,
                })
              : t('webfig.layer2.compact_view_show', { total: resourceData.columns_schema.length })
          }}
        </button>

        <div v-if="resourceData.columns_schema.length > 0" class="column-picker-container">
          <button
            id="btn-column-selector"
            type="button"
            class="btn-toolbar"
            :aria-expanded="isColumnPickerOpen"
            @click="isColumnPickerOpen = !isColumnPickerOpen"
          >
            {{ t('webfig.layer2.columns_btn', { count: visibleSchemaColumns.length }) }}
          </button>

          <div
            v-if="isColumnPickerOpen"
            class="column-picker-popover"
            role="dialog"
            aria-modal="true"
            :aria-label="t('webfig.layer2.columns_dialog_aria')"
          >
            <div class="column-picker-header">
              <span>{{
                t('webfig.layer2.available_attrs', { count: resourceData.columns_schema.length })
              }}</span>
              <div class="column-picker-profile-btns">
                <button
                  id="btn-save-column-profile"
                  type="button"
                  class="btn-profile-mini"
                  :title="t('webfig.layer2.save_profile_title')"
                  @click="handleSaveColumnProfile"
                >
                  {{ t('webfig.layer2.save_profile_btn') }}
                </button>
                <button
                  id="btn-reset-column-profile"
                  type="button"
                  class="btn-profile-mini"
                  :title="t('webfig.layer2.reset_profile_title')"
                  @click="handleResetColumnProfile"
                >
                  {{ t('webfig.layer2.reset_profile_btn') }}
                </button>
                <button
                  type="button"
                  class="btn-picker-close"
                  :aria-label="t('webfig.layer2.close_picker_aria')"
                  @click="isColumnPickerOpen = false"
                >
                  ✕
                </button>
              </div>
            </div>
            <div class="column-picker-grid">
              <label
                v-for="col in resourceData.columns_schema"
                :key="col.key"
                class="column-picker-item"
              >
                <input
                  type="checkbox"
                  :checked="isColumnChecked(col.key)"
                  @change="toggleSingleColumn(col.key)"
                />
                <span class="column-picker-label" :title="col.description || col.key">
                  {{ col.label }}
                </span>
              </label>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Spec 54 — 27.16.4: Panel Constructor de Consultas Server-Side (.query / .proplist) -->
    <RgLayer2QueryBuilder
      v-if="!resourceData.is_singleton && isQueryBuilderOpen"
      v-model:filters="queryFilters"
      v-model:proplist-active="proplistActive"
      :columns-schema="resourceData.columns_schema"
      :is-loading="isLoading"
      @apply="handleExecuteServerQuery"
      @clear="loadResource"
    />

    <!-- Spec 54 — 27.16.5: Barra Flotante de Operaciones por Lote bajo Ventana Única Safe Mode 60s -->
    <div
      v-if="canWrite && !resourceData.is_singleton && selectedRowIds.length > 0"
      id="layer2-bulk-bar"
      class="layer2-bulk-bar font-tabular"
      role="region"
      :aria-label="t('webfig.layer2.bulk_bar_aria')"
    >
      <span class="bulk-counter">
        ☑️ <strong>{{ selectedRowIds.length }}</strong>
        {{ t('webfig.layer2.bulk_selected_suffix') }}
      </span>
      <div class="bulk-actions-group">
        <button
          id="btn-bulk-enable"
          type="button"
          class="btn-bulk"
          @click="handleBulkAction('enable')"
        >
          {{ t('webfig.layer2.bulk_enable') }}
        </button>
        <button
          id="btn-bulk-disable"
          type="button"
          class="btn-bulk"
          @click="handleBulkAction('disable')"
        >
          {{ t('webfig.layer2.bulk_disable') }}
        </button>
        <div class="bulk-comment-box">
          <input
            id="input-bulk-comment"
            v-model="bulkCommentDraft"
            type="text"
            class="bulk-comment-input"
            :placeholder="t('webfig.layer2.bulk_comment_placeholder')"
            :aria-label="t('webfig.layer2.bulk_comment_aria')"
          />
          <button
            id="btn-bulk-comment"
            type="button"
            class="btn-bulk"
            @click="handleBulkAction('comment')"
          >
            {{ t('webfig.layer2.bulk_comment_btn') }}
          </button>
        </div>
        <button
          id="btn-bulk-remove"
          type="button"
          class="btn-bulk btn-bulk--danger"
          @click="handleBulkAction('remove')"
        >
          {{ t('webfig.layer2.bulk_remove') }}
        </button>
      </div>
    </div>

    <div v-if="successMessage" class="banner banner--success font-tabular" role="status">
      {{ successMessage }}
    </div>

    <div v-if="errorMessage" class="banner banner--error font-tabular" role="alert">
      {{ errorMessage }}
    </div>

    <div
      v-if="isPackageNotInstalled"
      id="layer2-package-not-installed-banner"
      class="banner banner--warning alert-warning font-tabular"
      role="status"
    >
      📦 {{ t('webfig.layer2.pkg_not_installed_1') }} <code>/{{ rosPath }}</code>
      {{ t('webfig.layer2.pkg_not_installed_2') }} <code>/system/package</code
      >{{ t('webfig.layer2.pkg_not_installed_3') }}
    </div>

    <!-- Caso 1: Colección Tabular (is_singleton === false) -->
    <div v-if="!resourceData.is_singleton" class="table-card font-tabular">
      <RgDataTable
        v-model:selected-keys="selectedRowIds"
        :columns="tableColumns"
        :rows="filteredItems"
        :caption="t('webfig.layer2.table_caption', { title: resourceData.title })"
        row-key="id"
        selectable
        @select-row="openEditModal"
      >
        <template #actions="{ row }">
          <div v-if="canWrite" class="row-actions">
            <!-- Spec 54 — 27.16.2: Acciones RPC Contextuales por Fila -->
            <button
              v-for="rpc in rowRpcActions"
              :key="rpc.action"
              type="button"
              class="btn-table-action btn-rpc-row"
              :title="rpc.label"
              :aria-label="`${rpc.label}`"
              @click="openRpcActionModal(rpc, row)"
            >
              {{ rpc.icon }} {{ rpc.action }}
            </button>

            <button
              type="button"
              class="btn-table-action"
              :title="t('webfig.layer2.edit_title')"
              :aria-label="t('webfig.layer2.edit_aria')"
              @click="openEditModal(row)"
            >
              {{ t('webfig.layer2.edit_btn') }}
            </button>
            <button
              v-if="getRecordId(row)"
              type="button"
              class="btn-table-action btn-table-action--delete"
              :title="t('webfig.layer2.delete_aria')"
              :aria-label="t('webfig.layer2.delete_aria')"
              @click="handleDeleteRecord(row)"
            >
              🗑️
            </button>
          </div>
        </template>
      </RgDataTable>
    </div>

    <!-- Caso 2: Formulario Directo (is_singleton === true) -->
    <div v-else-if="resourceData.form_data" class="form-card font-tabular">
      <form class="singleton-form" @submit.prevent="handleSaveRecord">
        <div class="singleton-fields-grid">
          <div v-for="(val, key) in resourceData.form_data" :key="key" class="form-field">
            <label :for="`field-${key}`" class="field-label">{{ key }}:</label>
            <input
              v-if="typeof val === 'boolean' || val === 'true' || val === 'false'"
              :id="`field-${key}`"
              :checked="val === true || val === 'true'"
              type="checkbox"
              class="field-checkbox"
              @change="
                resourceData.form_data[key] = ($event.target as HTMLInputElement).checked
                  ? 'true'
                  : 'false'
              "
            />
            <input
              v-else
              :id="`field-${key}`"
              v-model="resourceData.form_data[key]"
              type="text"
              class="field-input"
            />
          </div>
        </div>

        <button v-if="canWrite" type="submit" class="btn-primary">
          {{ t('webfig.layer2.save_safemode_btn') }}
        </button>
      </form>
    </div>

    <!-- Modal CRUD para Colección (Enriquecido con Presets y Esquema /console/inspect) -->
    <div v-if="isModalOpen" class="rg-modal-backdrop" @click.self="isModalOpen = false">
      <div
        class="rg-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="layer2-crud-modal-title"
      >
        <header class="modal-header">
          <h3 id="layer2-crud-modal-title" class="modal-title">
            {{
              getRecordId(activeRecord)
                ? t('webfig.layer2.modal_edit')
                : t('webfig.layer2.modal_create')
            }}
            {{ resourceData.title }}
          </h3>
          <button
            type="button"
            class="btn-close"
            :aria-label="t('common.close')"
            @click="isModalOpen = false"
          >
            ✕
          </button>
        </header>

        <form class="modal-body" @submit.prevent="handleSaveRecord">
          <!-- Spec 54 — 27.16.7: Barra de Plantillas Rápidas en 1 Clic -->
          <div
            v-if="!getRecordId(activeRecord) && availablePresets.length > 0"
            id="layer2-presets-bar"
            class="presets-bar"
          >
            <span class="presets-bar__label">{{ t('webfig.layer2.quick_presets') }}</span>
            <button
              v-for="preset in availablePresets"
              :id="`btn-preset-${preset.id}`"
              :key="preset.id"
              type="button"
              class="btn-preset-chip"
              :title="preset.description"
              @click="applyPresetTemplate(preset)"
            >
              {{ preset.label }}
            </button>
          </div>

          <div class="modal-fields-grid">
            <div v-for="col in resourceData.columns_schema" :key="col.key" class="form-field">
              <label :for="`modal-field-${col.key}`" class="field-label" :title="col.description">
                {{ col.label }}:
              </label>

              <!-- Spec 54 — 27.16.3: Selector de enumeraciones descubiertas por /console/inspect -->
              <select
                v-if="col.enum_options && col.enum_options.length > 0"
                :id="`modal-field-${col.key}`"
                v-model="activeRecord[col.key]"
                class="field-input"
              >
                <option value="">{{ t('webfig.layer2.select_placeholder') }}</option>
                <option v-for="opt in col.enum_options" :key="opt" :value="opt">
                  {{ opt }}
                </option>
              </select>

              <input
                v-else-if="col.type !== 'boolean_ros'"
                :id="`modal-field-${col.key}`"
                v-model="activeRecord[col.key]"
                :type="col.type === 'integer' ? 'number' : 'text'"
                :readonly="col.key === '.id' || col.read_only"
                class="field-input"
              />
              <input
                v-else
                :id="`modal-field-${col.key}`"
                v-model="activeRecord[col.key]"
                type="checkbox"
                class="field-checkbox"
              />

              <small v-if="col.description" class="field-hint">{{ col.description }}</small>
            </div>
          </div>

          <footer class="modal-footer">
            <button type="button" class="btn-secondary" @click="isModalOpen = false">
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-primary">{{ t('common.save') }}</button>
          </footer>
        </form>
      </div>
    </div>

    <!-- Spec 54 — 27.16.2: Modal Dinámico de Acción RPC -->
    <RgLayer2RpcActionModal
      :is-open="isRpcModalOpen"
      :descriptor="activeRpcDescriptor"
      :target-row="activeRpcTargetRow"
      :is-submitting="isRpcSubmitting"
      @close="isRpcModalOpen = false"
      @submit="handleExecuteRpcAction"
    />

    <!-- Spec 54 — 27.16.6: Modal de Exportación Contextual .rsc y Diff -->
    <RgLayer2RscExportDiffModal
      :is-open="isExportModalOpen"
      :export-data="exportResult"
      :is-loading="isExportLoading"
      @close="isExportModalOpen = false"
      @refresh="handleOpenExportModal"
    />

    <RgConfirmModal
      :is-open="pendingDeleteRow !== null"
      :title="t('webfig.layer2.delete_aria')"
      :message="
        t('webfig.layer2.confirm_delete_msg', {
          id: pendingDeleteRow ? getRecordId(pendingDeleteRow) : '',
          path: rosPath,
        })
      "
      variant="danger"
      :is-loading="isDeletingRecord"
      @confirm="confirmDeleteRecord"
      @cancel="pendingDeleteRow = null"
    />
  </div>
</template>

<style scoped>
  .layer2-view {
    display: flex;
    flex-direction: column;
    gap: 14px;
    min-width: 0;
    width: 100%;
    max-width: 100%;
  }

  .view-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 12px;
  }

  .view-header__info {
    min-width: 0;
  }

  .view-header__actions {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
  }

  .view-title {
    margin: 0;
    font-size: 1.1rem;
    color: var(--rg-text-primary);
  }

  .view-subtitle {
    margin: 4px 0 0 0;
    font-size: 0.8rem;
    color: var(--rg-text-muted);
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
  }

  .schema-badge,
  .schema-source-badge {
    display: inline-flex;
    align-items: center;
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 0.72rem;
    background: rgba(34, 211, 238, 0.12);
    border: 1px solid rgba(34, 211, 238, 0.35);
    color: var(--rg-accent-cyan, #22d3ee);
  }

  .btn-rpc-menu {
    padding: 6px 12px;
    background: rgba(16, 185, 129, 0.14);
    border: 1px solid rgba(16, 185, 129, 0.45);
    border-radius: 6px;
    color: #34d399;
    font-size: 0.78rem;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.15s ease;
  }

  .btn-rpc-menu:hover {
    background: rgba(16, 185, 129, 0.24);
    border-color: #10b981;
  }

  .layer2-toolbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 10px;
    padding: 10px 12px;
    background: var(--rg-bg-canvas);
    border: 1px solid var(--rg-border-grid);
    border-radius: 8px;
  }

  .toolbar-search-wrap {
    flex: 1 1 240px;
    min-width: 0;
  }

  .toolbar-search-input {
    width: 100%;
    padding: 6px 12px;
    background: var(--rg-bg-elevated);
    border: 1px solid var(--rg-border-grid);
    border-radius: 6px;
    color: var(--rg-text-primary);
    font-size: 0.82rem;
  }

  .toolbar-controls {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
  }

  .btn-toolbar {
    padding: 6px 12px;
    background: var(--rg-bg-elevated);
    border: 1px solid var(--rg-border-grid);
    border-radius: 6px;
    color: var(--rg-text-secondary);
    font-size: 0.78rem;
    cursor: pointer;
    transition: all 0.15s ease;
  }

  .btn-toolbar:hover,
  .btn-toolbar--active {
    border-color: var(--rg-accent-cyan, #22d3ee);
    color: var(--rg-accent-cyan, #22d3ee);
    background: rgba(34, 211, 238, 0.1);
  }

  .column-picker-container {
    position: relative;
  }

  .column-picker-popover {
    position: absolute;
    right: 0;
    top: calc(100% + 6px);
    width: min(480px, 90vw);
    max-height: 320px;
    overflow-y: auto;
    background: var(--rg-bg-surface);
    border: 1px solid var(--rg-border-panel, #334155);
    border-radius: 8px;
    padding: 12px;
    box-shadow: 0 12px 28px rgba(0, 0, 0, 0.65);
    z-index: 40;
  }

  .column-picker-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
    margin-bottom: 10px;
    padding-bottom: 6px;
    border-bottom: 1px solid var(--rg-border-grid);
    font-size: 0.78rem;
    font-weight: 600;
    color: var(--rg-text-primary);
  }

  .column-picker-profile-btns {
    display: flex;
    align-items: center;
    gap: 6px;
  }

  .btn-profile-mini {
    padding: 2px 8px;
    background: var(--rg-bg-elevated);
    border: 1px solid var(--rg-border-grid);
    border-radius: 4px;
    color: var(--rg-accent-cyan, #22d3ee);
    font-size: 0.7rem;
    cursor: pointer;
  }

  .btn-picker-close {
    background: transparent;
    border: none;
    color: var(--rg-text-muted);
    cursor: pointer;
  }

  .column-picker-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(135px, 1fr));
    gap: 6px;
  }

  .column-picker-item {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 0.75rem;
    color: var(--rg-text-secondary);
    cursor: pointer;
    overflow: hidden;
  }

  .column-picker-label {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .layer2-bulk-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 10px;
    padding: 8px 12px;
    background: rgba(34, 211, 238, 0.1);
    border: 1px solid var(--rg-accent-cyan, #22d3ee);
    border-radius: 8px;
  }

  .bulk-counter {
    font-size: 0.8rem;
    color: var(--rg-text-primary);
  }

  .bulk-actions-group {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
  }

  .bulk-comment-box {
    display: inline-flex;
    align-items: center;
    gap: 4px;
  }

  .bulk-comment-input {
    padding: 4px 8px;
    background: var(--rg-bg-elevated);
    border: 1px solid var(--rg-border-grid);
    border-radius: 5px;
    color: var(--rg-text-primary);
    font-size: 0.76rem;
  }

  .btn-bulk {
    padding: 5px 10px;
    background: var(--rg-bg-elevated);
    border: 1px solid var(--rg-border-grid);
    border-radius: 5px;
    color: var(--rg-text-primary);
    font-size: 0.76rem;
    cursor: pointer;
  }

  .btn-bulk--danger {
    border-color: rgba(239, 68, 68, 0.5);
    color: #fca5a5;
  }

  .table-card {
    min-width: 0;
    width: 100%;
    max-width: 100%;
    overflow: hidden;
  }

  .btn-primary {
    padding: 7px 16px;
    background: var(--rg-accent-cyan);
    border: none;
    border-radius: 6px;
    color: #0b0f19;
    font-weight: 700;
    cursor: pointer;
    font-size: 0.82rem;
  }

  .banner--success {
    padding: 10px 14px;
    background: rgba(16, 185, 129, 0.15);
    border: 1px solid #10b981;
    border-radius: 6px;
    color: #10b981;
    font-size: 0.85rem;
  }

  .banner--error {
    padding: 10px 14px;
    background: rgba(239, 68, 68, 0.15);
    border: 1px solid #ef4444;
    border-radius: 6px;
    color: #fca5a5;
    font-size: 0.85rem;
  }

  .banner--warning,
  .alert-warning {
    padding: 10px 14px;
    background: rgba(245, 158, 11, 0.15);
    border: 1px solid #f59e0b;
    border-radius: 6px;
    color: #fbbf24;
    font-size: 0.85rem;
  }

  .form-card {
    background: var(--rg-bg-canvas);
    border: 1px solid var(--rg-border-grid);
    border-radius: 8px;
    padding: 16px;
    width: 100%;
    max-width: 780px;
  }

  .singleton-form {
    display: flex;
    flex-direction: column;
    gap: 14px;
  }

  .singleton-fields-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
    gap: 12px;
  }

  .form-field {
    display: flex;
    flex-direction: column;
    gap: 4px;
    min-width: 0;
  }

  .field-label {
    font-size: 0.78rem;
    color: var(--rg-text-muted);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .field-input {
    padding: 6px 10px;
    background: var(--rg-bg-elevated);
    border: 1px solid var(--rg-border-grid);
    border-radius: 6px;
    color: var(--rg-text-primary);
    font-size: 0.85rem;
    width: 100%;
  }

  .field-hint {
    font-size: 0.7rem;
    color: var(--rg-text-muted);
  }

  .presets-bar {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 6px;
    padding: 8px 10px;
    background: var(--rg-bg-elevated);
    border: 1px solid var(--rg-border-grid);
    border-radius: 6px;
  }

  .presets-bar__label {
    font-size: 0.74rem;
    font-weight: 600;
    color: var(--rg-accent-cyan, #22d3ee);
  }

  .btn-preset-chip {
    padding: 4px 10px;
    background: var(--rg-bg-surface);
    border: 1px solid rgba(34, 211, 238, 0.35);
    border-radius: 999px;
    color: var(--rg-text-primary);
    font-size: 0.73rem;
    cursor: pointer;
  }

  .rg-modal-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.75);
    backdrop-filter: blur(2px);
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 16px;
    z-index: 1000;
  }

  .rg-modal {
    background: var(--rg-bg-surface);
    border: 1px solid var(--rg-border-grid);
    border-radius: 8px;
    width: 100%;
    max-width: 680px;
    max-height: 88vh;
    display: flex;
    flex-direction: column;
    box-shadow: 0 10px 25px rgba(0, 0, 0, 0.5);
  }

  .modal-header {
    display: flex;
    justify-content: space-between;
    padding: 12px 16px;
    border-bottom: 1px solid var(--rg-border-grid);
  }

  .modal-title {
    margin: 0;
    font-size: 0.95rem;
    color: var(--rg-text-primary);
  }

  .btn-close {
    background: transparent;
    border: none;
    color: var(--rg-text-muted);
    font-size: 1rem;
    cursor: pointer;
  }

  .modal-body {
    padding: 16px;
    display: flex;
    flex-direction: column;
    gap: 12px;
    overflow: hidden;
  }

  .modal-fields-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
    gap: 12px;
    max-height: 60vh;
    overflow-y: auto;
    padding-right: 4px;
  }

  .modal-footer {
    display: flex;
    justify-content: flex-end;
    gap: 8px;
    margin-top: 8px;
    padding-top: 10px;
    border-top: 1px solid var(--rg-border-grid);
  }

  .btn-secondary {
    padding: 6px 14px;
    background: var(--rg-bg-elevated);
    border: 1px solid var(--rg-border-grid);
    border-radius: 6px;
    color: var(--rg-text-primary);
    cursor: pointer;
  }

  .font-tabular {
    font-family: 'JetBrains Mono', 'Ubuntu Mono', ui-monospace, monospace;
    font-variant-numeric: tabular-nums;
  }
</style>
