<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  import type { WebFigDynamic } from '@/types';
  import { ref, computed, onMounted } from 'vue';
  import { useRouter } from 'vue-router';
  import { useInventoryStore } from '@/stores/useInventoryStore';
  import { useAuthStore } from '@/stores/useAuthStore';
  import { useI18n } from '@/composables/useI18n';
  import { useManagedTimers } from '@/composables/useManagedTimers';
  import { canAccessRouteName } from '@/router/rbacPolicy';
  import { http } from '@/api/httpClient';
  import type { RouterItem, TableColumn, TenantFeatureFlags } from '@/types';
  import RgDataTable from '@/components/common/RgDataTable.vue';
  import OsmRouterMap from '@/components/inventory/OsmRouterMap.vue';
  import CsvOnboardingWizardModal from '@/components/inventory/CsvOnboardingWizardModal.vue';
  import VaultRevealModal from '@/components/inventory/VaultRevealModal.vue';
  import ManageNetworkRolesModal from '@/components/inventory/ManageNetworkRolesModal.vue';
  import RgConfirmModal from '@/components/common/RgConfirmModal.vue';

  const router = useRouter();
  const inventoryStore = useInventoryStore();
  const authStore = useAuthStore();
  const { t } = useI18n();
  const { setManagedTimeout } = useManagedTimers();

  const canViewCveMatrix = computed(() => canAccessRouteName('FleetCveMatrix', authStore, true));

  const isVaultAuthorized = computed(() => {
    const r = authStore.currentRole;
    return r === 'SUPERADMIN_GLOBAL' || r === 'TENANT_ADMIN';
  });

  const canImportCsv = computed(
    () => Boolean(authStore.user) && authStore.canUseUserFeature('ROUTER_INVENTORY_CSV', true),
  );

  const canScheduleMaintenance = computed(
    () => Boolean(authStore.user) && authStore.canUseUserFeature('SCHEDULE_MAINTENANCE', true),
  );

  // Modos de visualización
  type ViewMode = 'table' | 'map' | 'split';
  const currentViewMode = ref<ViewMode>('table');

  // Filtros
  const searchFilter = ref('');
  const networkRoleFilter = ref('ALL');
  const adminStateFilter = ref('ALL');
  const operationalFilter = ref('ALL');

  // Router seleccionado para enfocar en mapa
  const selectedRouterId = ref<string | null>(null);

  // Modales
  const isCsvModalOpen = ref(false);
  const isVaultModalOpen = ref(false);
  const isRolesModalOpen = ref(false);
  const targetRouterForVault = ref<RouterItem | null>(null);

  // Modal de Umbrales CPU (Tenant y Override por Router)
  const isCpuModalOpen = ref(false);
  const cpuModalRouter = ref<RouterItem | null>(null);
  const cpuWarnInput = ref<string>('75');
  const cpuCritInput = ref<string>('90');
  const cpuCyclesInput = ref<string>('4');
  const isSavingCpuThresholds = ref(false);
  const cpuModalError = ref('');

  // Feedback de operaciones
  const actionMessage = ref('');
  const actionError = ref('');

  const networkRoles = computed(() => {
    const rolesSet = new Set<string>(inventoryStore.networkRoles);
    for (const r of inventoryStore.routers) {
      if (r.network_role) {
        rolesSet.add(r.network_role);
      }
    }
    return Array.from(rolesSet);
  });

  function matchesOperationalFilter(r: RouterItem, filterValue: string): boolean {
    if (filterValue === 'ONLINE') {
      return r.is_reachable && r.ssl_trust_status !== 'FINGERPRINT_MISMATCH';
    }
    if (filterValue === 'OFFLINE') {
      return !r.is_reachable;
    }
    if (filterValue === 'DEGRADED_HIGH_LOAD') {
      return r.operational_status === 'DEGRADED_HIGH_LOAD' || r.cpu_severity === 'CRITICAL';
    }
    if (filterValue === 'SSL_MISMATCH') {
      return r.ssl_trust_status === 'FINGERPRINT_MISMATCH';
    }
    return true;
  }

  const filteredRouters = computed<RouterItem[]>(() => {
    const q = searchFilter.value.trim().toLowerCase();
    return inventoryStore.routers.filter((r) => {
      const matchesSearch =
        !q ||
        r.display_name.toLowerCase().includes(q) ||
        (r.ros_identity && r.ros_identity.toLowerCase().includes(q)) ||
        (r.serial_number && r.serial_number.toLowerCase().includes(q)) ||
        (r.model && r.model.toLowerCase().includes(q)) ||
        r.ip_address.includes(q);

      const matchesRole =
        networkRoleFilter.value === 'ALL' || r.network_role === networkRoleFilter.value;
      const matchesAdmin =
        adminStateFilter.value === 'ALL' || r.admin_state === adminStateFilter.value;

      return (
        matchesSearch &&
        matchesRole &&
        matchesAdmin &&
        matchesOperationalFilter(r, operationalFilter.value)
      );
    });
  });

  // Columnas reactivas para RgDataTable
  const tableColumns = computed<TableColumn<Record<string, unknown>>[]>(() => [
    {
      key: 'display_name',
      label: t('inventory.col_name'),
      sortable: true,
      formatter: (row: Record<string, unknown>) => {
        const r = row as unknown as RouterItem;
        if (r.ros_identity && r.ros_identity !== r.display_name) {
          return `${r.display_name} (${r.ros_identity})`;
        }
        return r.display_name;
      },
    },
    {
      key: 'network_role',
      label: t('inventory.col_role'),
      formatter: (row: Record<string, unknown>) => {
        const r = row as unknown as RouterItem;
        if (!r.network_role) return '—';
        return t(`enums.network_role.${r.network_role}`, r.network_role);
      },
    },
    { key: 'ip_address', label: t('inventory.col_ip') },
    {
      key: 'hardware',
      label: t('inventory.col_hardware'),
      formatter: (row: Record<string, unknown>) => {
        const r = row as unknown as RouterItem;
        const rawModel = String(
          r.model || (r as unknown as WebFigDynamic).model_name || r.board_name || 'CHR',
        ).trim();
        const compactModel = rawModel.replace(/QEMU Standard PC\s*\([^)]*\)/i, 'QEMU');
        const arch = r.architecture_name ? ` (${r.architecture_name})` : '';
        return `${compactModel}${arch}`;
      },
    },
    { key: 'serial_number', label: t('inventory.col_serial') },
    { key: 'ros_version', label: t('inventory.col_routeros') },
    {
      key: 'cpu_load_percent',
      label: t('inventory.col_cpu', 'CPU'),
      formatter: (row: Record<string, unknown>) => {
        const r = row as unknown as RouterItem;
        if (r.cpu_load_percent == null) return '—';
        const warn =
          r.effective_cpu_warning_pct ?? authStore.tenantFeatures.cpu_warning_threshold_pct ?? 75;
        const crit =
          r.effective_cpu_critical_pct ?? authStore.tenantFeatures.cpu_critical_threshold_pct ?? 90;
        const sev =
          r.cpu_severity ||
          (r.cpu_load_percent >= crit
            ? 'CRITICAL'
            : r.cpu_load_percent >= warn
              ? 'WARNING'
              : 'NORMAL');
        const symbol = sev === 'CRITICAL' ? '◆' : sev === 'WARNING' ? '▲' : '●';
        return `${symbol} ${r.cpu_load_percent}%`;
      },
    },
    {
      key: 'syslog_status',
      label: t('inventory.col_syslog'),
      formatter: (row: Record<string, unknown>) => {
        const r = row as unknown as RouterItem;
        if (r.syslog_active) {
          const count = r.syslog_event_count ? ` (${r.syslog_event_count})` : '';
          return `${t('inventory.syslog_active')}${count}`;
        }
        return t('inventory.syslog_inactive');
      },
    },
    {
      key: 'ssl_trust_status',
      label: t('inventory.col_ssl_tofu'),
      formatter: (row: Record<string, unknown>) => {
        const r = row as unknown as RouterItem;
        return t(`enums.ssl_trust_status.${r.ssl_trust_status}`, r.ssl_trust_status);
      },
    },
    {
      key: 'admin_state',
      label: t('inventory.col_state'),
      formatter: (row: Record<string, unknown>) => {
        const r = row as unknown as RouterItem;
        return t(`enums.admin_state.${r.admin_state}`, r.admin_state);
      },
    },
  ]);

  function openWebFig(routerId: string) {
    router.push(`/routers/${routerId}/webfig/live`);
  }

  function openVaultModal(targetRouter: RouterItem) {
    targetRouterForVault.value = targetRouter;
    isVaultModalOpen.value = true;
  }

  function openTenantCpuModal() {
    cpuModalRouter.value = null;
    cpuWarnInput.value = String(authStore.tenantFeatures.cpu_warning_threshold_pct ?? 75);
    cpuCritInput.value = String(authStore.tenantFeatures.cpu_critical_threshold_pct ?? 90);
    cpuCyclesInput.value = String(authStore.tenantFeatures.cpu_sustained_cycles ?? 4);
    cpuModalError.value = '';
    isCpuModalOpen.value = true;
  }

  function openRouterCpuModal(targetRouter: RouterItem) {
    cpuModalRouter.value = targetRouter;
    cpuWarnInput.value =
      targetRouter.cpu_warning_threshold_pct != null
        ? String(targetRouter.cpu_warning_threshold_pct)
        : '';
    cpuCritInput.value =
      targetRouter.cpu_critical_threshold_pct != null
        ? String(targetRouter.cpu_critical_threshold_pct)
        : '';
    cpuModalError.value = '';
    isCpuModalOpen.value = true;
  }

  function parseOptionalInt(raw: unknown): number | null {
    const clean = String(raw ?? '').trim();
    return clean ? Number.parseInt(clean, 10) : null;
  }

  async function saveRouterCpuOverride(target: RouterItem) {
    const res = await http.put<RouterItem>(`/api/v1/inventory/routers/${target.id}`, {
      cpu_warning_threshold_pct: parseOptionalInt(cpuWarnInput.value),
      cpu_critical_threshold_pct: parseOptionalInt(cpuCritInput.value),
    });
    if (res.data) {
      inventoryStore.updateRouter(res.data);
    }
    actionMessage.value = t(
      'inventory.cpu_saved_router',
      'Umbrales de CPU del equipo actualizados correctamente.',
    );
  }

  async function saveTenantCpuThresholds(tenantId: string) {
    const res = await http.patch<TenantFeatureFlags>(`/api/v1/tenants/${tenantId}/features`, {
      cpu_warning_threshold_pct: Number.parseInt(String(cpuWarnInput.value ?? ''), 10),
      cpu_critical_threshold_pct: Number.parseInt(String(cpuCritInput.value ?? ''), 10),
      cpu_sustained_cycles: Number.parseInt(String(cpuCyclesInput.value ?? ''), 10),
    });
    if (res.data) {
      authStore.updateTenantFeatures(res.data);
    }
    await inventoryStore.fetchRouters();
    actionMessage.value = t(
      'inventory.cpu_saved_tenant',
      'Umbrales globales de CPU del Tenant guardados correctamente.',
    );
  }

  async function handleSaveCpuThresholds() {
    cpuModalError.value = '';
    isSavingCpuThresholds.value = true;
    try {
      if (cpuModalRouter.value) {
        await saveRouterCpuOverride(cpuModalRouter.value);
      } else if (authStore.user?.tenant_id) {
        await saveTenantCpuThresholds(authStore.user.tenant_id);
      }
      isCpuModalOpen.value = false;
      setManagedTimeout(() => {
        actionMessage.value = '';
      }, 4000);
    } catch (err: unknown) {
      const e = err as { detail?: string; message?: string };
      cpuModalError.value =
        e.detail ||
        e.message ||
        t('inventory.cpu_save_error', 'Error al guardar los umbrales de CPU.');
    } finally {
      isSavingCpuThresholds.value = false;
    }
  }

  function focusOnMap(routerId: string) {
    selectedRouterId.value = routerId;
    if (currentViewMode.value === 'table') {
      currentViewMode.value = 'split';
    }
  }

  async function triggerDiscovery(targetRouter: RouterItem) {
    actionMessage.value = '';
    actionError.value = '';
    try {
      const res = await http.post<RouterItem>(
        `/api/v1/inventory/routers/${targetRouter.id}/discover`,
      );
      if (res.data) {
        inventoryStore.updateRouter(res.data);
      }
      actionMessage.value = t('inventory.discovery_ok', { name: targetRouter.display_name });
      setManagedTimeout(() => {
        actionMessage.value = '';
      }, 4000);
    } catch (err: unknown) {
      const error = err as { message?: string; detail?: string };
      actionError.value = error.detail || error.message || 'Error al ejecutar autodescubrimiento.';
    }
  }

  type PendingInventoryConfirm =
    | { kind: 'delete'; router: RouterItem }
    | { kind: 'maintenance'; router: RouterItem; nextState: string; actionDesc: string };

  const pendingInventoryConfirm = ref<PendingInventoryConfirm | null>(null);
  const isInventoryConfirmBusy = ref(false);

  const inventoryConfirmMessage = computed(() => {
    const p = pendingInventoryConfirm.value;
    if (!p) return '';
    if (p.kind === 'delete') {
      return t('inventory.confirm_delete', { name: p.router.display_name });
    }
    return t('inventory.confirm_toggle_maintenance', {
      action: p.actionDesc,
      name: p.router.display_name,
    });
  });

  function handleDeleteRouter(targetRouter: RouterItem) {
    pendingInventoryConfirm.value = { kind: 'delete', router: targetRouter };
  }

  function toggleRouterMaintenance(item: RouterItem) {
    const nextState = item.admin_state === 'MAINTENANCE' ? 'PRODUCTION' : 'MAINTENANCE';
    const actionDesc =
      nextState === 'MAINTENANCE'
        ? t('inventory.action_put_maintenance', 'poner en MANTENIMIENTO')
        : t('inventory.action_return_production', 'regresar a PRODUCCIÓN');
    pendingInventoryConfirm.value = { kind: 'maintenance', router: item, nextState, actionDesc };
  }

  async function confirmInventoryAction() {
    const p = pendingInventoryConfirm.value;
    if (!p) return;
    isInventoryConfirmBusy.value = true;
    actionMessage.value = '';
    actionError.value = '';
    try {
      if (p.kind === 'delete') {
        await http.delete(`/api/v1/inventory/routers/${p.router.id}`);
        actionMessage.value = t('inventory.deleted_ok', { name: p.router.display_name });
        await inventoryStore.fetchRouters();
        setManagedTimeout(() => {
          actionMessage.value = '';
        }, 4000);
      } else {
        await http.put(`/api/v1/inventory/routers/${p.router.id}`, { admin_state: p.nextState });
        p.router.admin_state = p.nextState as
          'PRODUCTION' | 'MAINTENANCE' | 'PROVISIONING' | 'DECOMMISSIONED';
        actionMessage.value = t('inventory.router_state_updated', {
          name: p.router.display_name,
          state: p.nextState,
        });
        await inventoryStore.fetchRouters();
        setManagedTimeout(() => {
          actionMessage.value = '';
        }, 4000);
      }
      pendingInventoryConfirm.value = null;
    } catch (err: unknown) {
      const e = err as { detail?: string; message?: string };
      const fallbackError =
        p.kind === 'delete'
          ? 'Error al eliminar el router.'
          : 'Error al actualizar el estado administrativo del router.';
      actionError.value = e.detail || e.message || fallbackError;
      pendingInventoryConfirm.value = null;
      if (p.kind !== 'delete') {
        setManagedTimeout(() => {
          actionError.value = '';
        }, 4000);
      }
    } finally {
      isInventoryConfirmBusy.value = false;
    }
  }

  function handleCsvImported(count: number) {
    actionMessage.value = t('inventory.msg_csv_imported', { count });
    inventoryStore.fetchRouters();
    inventoryStore.fetchNetworkRoles();
    setManagedTimeout(() => {
      actionMessage.value = '';
    }, 4000);
  }

  const isRefreshing = ref(false);
  const isFleetUpdated = ref(false);

  async function handleManualRefresh() {
    isRefreshing.value = true;
    try {
      await Promise.all([inventoryStore.fetchRouters(true), inventoryStore.fetchNetworkRoles()]);
      isFleetUpdated.value = true;
      setManagedTimeout(() => {
        isFleetUpdated.value = false;
      }, 3500);
    } finally {
      isRefreshing.value = false;
    }
  }

  onMounted(() => {
    inventoryStore.fetchRouters();
    inventoryStore.fetchNetworkRoles();
  });
</script>

<template>
  <div class="inventory-view">
    <header class="inventory-header">
      <div>
        <h1 class="inventory-title">{{ t('inventory.title') }}</h1>
        <p class="inventory-subtitle">
          {{ t('inventory.subtitle') }}
        </p>
      </div>

      <div class="header-actions">
        <!-- Selector de Modos de Vista -->
        <div
          class="view-mode-toggle"
          role="group"
          :aria-label="t('inventory.view_mode_aria', 'Modo de visualización de inventario')"
        >
          <button
            type="button"
            class="btn-toggle"
            :class="{ 'btn-toggle--active': currentViewMode === 'table' }"
            :aria-label="t('inventory.aria_view_table', 'Ver solo tabla')"
            @click="currentViewMode = 'table'"
          >
            {{ t('inventory.view_table') }}
          </button>
          <button
            type="button"
            class="btn-toggle"
            :class="{ 'btn-toggle--active': currentViewMode === 'split' }"
            :aria-label="t('inventory.aria_view_split', 'Ver modo dividido (tabla y mapa)')"
            @click="currentViewMode = 'split'"
          >
            {{ t('inventory.view_split') }}
          </button>
          <button
            type="button"
            class="btn-toggle"
            :class="{ 'btn-toggle--active': currentViewMode === 'map' }"
            :aria-label="t('inventory.aria_view_map', 'Ver solo mapa geográfico')"
            @click="currentViewMode = 'map'"
          >
            {{ t('inventory.view_map') }}
          </button>
        </div>

        <button
          v-if="isVaultAuthorized"
          type="button"
          class="btn-manage-roles"
          :aria-label="t('inventory.aria_manage_roles', 'Personalizar roles de red de equipos')"
          @click="isRolesModalOpen = true"
        >
          {{ t('inventory.btn_roles') }}
        </button>

        <button
          v-if="isVaultAuthorized"
          type="button"
          class="btn-manage-roles"
          :aria-label="t('inventory.aria_cpu_thresholds', 'Configurar umbrales globales de CPU')"
          data-testid="btn-tenant-cpu-thresholds"
          @click="openTenantCpuModal"
        >
          {{ t('inventory.btn_cpu_thresholds', '⚙️ Umbrales CPU') }}
        </button>

        <button
          v-if="canImportCsv"
          type="button"
          class="btn-import-csv"
          :aria-label="t('inventory.aria_import_csv', 'Abrir asistente de importación CSV')"
          @click="isCsvModalOpen = true"
        >
          {{ t('inventory.btn_import_csv') }}
        </button>

        <button
          v-if="canViewCveMatrix"
          type="button"
          class="btn-cve-matrix"
          :aria-label="t('inventory.aria_cve_matrix', 'Ver matriz de vulnerabilidades CVE')"
          @click="router.push('/inventory/cves')"
        >
          {{ t('inventory.btn_cve_matrix') }}
        </button>

        <button
          v-if="canScheduleMaintenance"
          type="button"
          class="btn-maintenance-windows"
          :aria-label="
            t('inventory.aria_maintenance_windows', 'Abrir gestión de ventanas de mantenimiento')
          "
          @click="router.push('/inventory/maintenance-windows')"
        >
          <span class="btn-icon" aria-hidden="true">🛠️</span>
          <span>{{ t('inventory.btn_maintenance_windows', 'Ventanas de Mantenimiento') }}</span>
        </button>

        <button
          type="button"
          class="btn btn-primary"
          :class="{ 'btn-primary--loading': isRefreshing }"
          :disabled="isRefreshing"
          :aria-label="t('inventory.aria_refresh_fleet', 'Actualizar datos de la flota')"
          @click="handleManualRefresh"
        >
          <span v-if="isRefreshing" class="btn-spinner" aria-hidden="true">⏳</span>
          <span v-else class="btn-icon" aria-hidden="true">🔄</span>
          <span>{{
            isRefreshing ? t('inventory.btn_refreshing') : t('inventory.btn_refresh')
          }}</span>
        </button>

        <div
          v-if="isFleetUpdated"
          class="status-indicator success"
          role="status"
          aria-live="polite"
        >
          <span class="status-icon" aria-hidden="true">✓</span>
          <span class="status-text">{{ t('inventory.updated') }}</span>
        </div>
      </div>
    </header>

    <div v-if="actionMessage" class="banner banner--success" role="status">
      {{ actionMessage }}
    </div>
    <div v-if="actionError" class="banner banner--error" role="alert">
      {{ actionError }}
    </div>

    <!-- Barra de Filtros Accesibles -->
    <div class="filters-bar">
      <div class="filter-item">
        <label for="inv-search" class="filter-label">{{
          t('inventory.filter_search_label')
        }}</label>
        <input
          id="inv-search"
          v-model="searchFilter"
          type="search"
          :placeholder="t('inventory.filter_search_placeholder')"
          class="filter-input"
        />
      </div>

      <div class="filter-item">
        <div class="filter-label-wrap">
          <label for="inv-role" class="filter-label">{{ t('inventory.filter_role_label') }}</label>
          <button
            v-if="isVaultAuthorized"
            type="button"
            class="btn-text-action"
            title="Gestionar roles de red personalizados"
            @click="isRolesModalOpen = true"
          >
            {{ t('inventory.filter_customize') }}
          </button>
        </div>
        <select id="inv-role" v-model="networkRoleFilter" class="filter-select">
          <option value="ALL">{{ t('enums.network_role.ALL') }}</option>
          <option v-for="role in networkRoles" :key="role" :value="role">
            {{ t(`enums.network_role.${role}`, role) }}
          </option>
        </select>
      </div>

      <div class="filter-item">
        <label for="inv-admin-state" class="filter-label">{{
          t('inventory.filter_admin_label')
        }}</label>
        <select id="inv-admin-state" v-model="adminStateFilter" class="filter-select">
          <option value="ALL">{{ t('enums.admin_state.ALL') }}</option>
          <option value="PRODUCTION">{{ t('enums.admin_state.PRODUCTION') }}</option>
          <option value="MAINTENANCE">{{ t('enums.admin_state.MAINTENANCE') }}</option>
          <option value="STAGING_LAB">{{ t('enums.admin_state.STAGING_LAB') }}</option>
          <option value="PROVISIONING">{{ t('enums.admin_state.PROVISIONING') }}</option>
          <option value="DECOMMISSIONED">{{ t('enums.admin_state.DECOMMISSIONED') }}</option>
        </select>
      </div>

      <div class="filter-item">
        <label for="inv-operational" class="filter-label">{{
          t('inventory.filter_operational_label')
        }}</label>
        <select id="inv-operational" v-model="operationalFilter" class="filter-select">
          <option value="ALL">{{ t('enums.operational.ALL') }}</option>
          <option value="ONLINE">{{ t('enums.operational.ONLINE') }}</option>
          <option value="DEGRADED_HIGH_LOAD">
            {{ t('inventory.cpu_sev_critical', 'CPU Crítica / Degradado') }}
          </option>
          <option value="OFFLINE">{{ t('enums.operational.OFFLINE') }}</option>
          <option value="SSL_MISMATCH">{{ t('enums.operational.SSL_MISMATCH') }}</option>
        </select>
      </div>
    </div>

    <!-- Contenido Principal según modo de visualización -->
    <div
      class="inventory-content"
      :class="{
        'inventory-content--split': currentViewMode === 'split',
        'inventory-content--map-only': currentViewMode === 'map',
      }"
    >
      <!-- Panel de Tabla de Inventario -->
      <section
        v-if="currentViewMode !== 'map'"
        class="panel-table"
        :aria-label="t('inventory.table_aria', 'Tabla de inventario de routers')"
      >
        <div class="table-wrapper">
          <RgDataTable
            :columns="tableColumns"
            :rows="filteredRouters as unknown as Record<string, unknown>[]"
            :caption="t('inventory.table_caption')"
            :show-density-toggle="true"
          >
            <template #actions="{ row }">
              <div v-if="row" class="table-row-actions">
                <button
                  type="button"
                  class="btn-row-action btn-row-action--webfig"
                  :aria-label="t('inventory.action_webfig')"
                  @click="openWebFig(String(row.id))"
                >
                  {{ t('inventory.action_webfig') }}
                </button>

                <button
                  type="button"
                  class="btn-row-action btn-row-action--syslog"
                  :class="{
                    'btn-row-action--syslog-active': (row as unknown as RouterItem).syslog_active,
                  }"
                  :aria-label="`Abrir consola Syslog de ${(row as unknown as RouterItem).display_name}`"
                  @click="router.push(`/routers/${String(row.id)}/webfig/syslog`)"
                >
                  {{
                    (row as unknown as RouterItem).syslog_active
                      ? t('inventory.action_syslog_active')
                      : t('inventory.action_syslog')
                  }}
                </button>

                <button
                  v-if="(row as unknown as RouterItem).latitude !== undefined"
                  type="button"
                  class="btn-row-action btn-row-action--map"
                  :aria-label="t('inventory.action_map')"
                  @click="focusOnMap(String(row.id))"
                >
                  {{ t('inventory.action_map') }}
                </button>

                <button
                  v-if="isVaultAuthorized"
                  type="button"
                  class="btn-row-action btn-row-action--vault"
                  :aria-label="t('inventory.action_vault')"
                  @click="openVaultModal(row as unknown as RouterItem)"
                >
                  {{ t('inventory.action_vault') }}
                </button>

                <button
                  v-if="isVaultAuthorized"
                  type="button"
                  class="btn-row-action btn-row-action--cpu"
                  :aria-label="`Configurar umbrales CPU de ${(row as unknown as RouterItem).display_name}`"
                  @click="openRouterCpuModal(row as unknown as RouterItem)"
                >
                  {{ t('inventory.action_cpu_override', '⚙️ CPU') }}
                </button>

                <button
                  v-if="canScheduleMaintenance"
                  type="button"
                  class="btn-row-action"
                  :class="
                    (row as unknown as RouterItem).admin_state === 'MAINTENANCE'
                      ? 'btn-row-action--prod'
                      : 'btn-row-action--maint'
                  "
                  :aria-label="
                    ((row as unknown as RouterItem).admin_state === 'MAINTENANCE'
                      ? t('inventory.action_return_production')
                      : t('inventory.action_put_maintenance')) +
                    ` ${(row as unknown as RouterItem).display_name}`
                  "
                  @click="toggleRouterMaintenance(row as unknown as RouterItem)"
                >
                  {{
                    (row as unknown as RouterItem).admin_state === 'MAINTENANCE'
                      ? t('inventory.btn_in_service', '🟢 En Servicio')
                      : t('inventory.btn_maintenance', '🛠️ Mantenimiento')
                  }}
                </button>

                <button
                  type="button"
                  class="btn-row-action btn-row-action--tofu"
                  :aria-label="t('inventory.action_tofu')"
                  @click="triggerDiscovery(row as unknown as RouterItem)"
                >
                  {{ t('inventory.action_tofu') }}
                </button>

                <button
                  v-if="isVaultAuthorized"
                  type="button"
                  class="btn-row-action btn-row-action--delete"
                  :aria-label="t('inventory.action_delete')"
                  @click="handleDeleteRouter(row as unknown as RouterItem)"
                >
                  {{ t('inventory.action_delete') }}
                </button>
              </div>
            </template>
          </RgDataTable>
        </div>
      </section>

      <!-- Panel de Mapa OpenStreetMap -->
      <section
        v-if="currentViewMode !== 'table'"
        class="panel-map"
        :aria-label="t('inventory.map_aria', 'Mapa interactivo de nodos MikroTik')"
      >
        <OsmRouterMap
          :routers="filteredRouters"
          :selected-router-id="selectedRouterId"
          @select-router="(id) => (selectedRouterId = id)"
          @open-webfig="openWebFig"
        />
      </section>
    </div>

    <!-- Modales Auxiliares -->
    <CsvOnboardingWizardModal
      :is-open="isCsvModalOpen"
      @close="isCsvModalOpen = false"
      @imported="handleCsvImported"
    />

    <VaultRevealModal
      :is-open="isVaultModalOpen"
      :router="targetRouterForVault"
      @close="isVaultModalOpen = false"
    />

    <ManageNetworkRolesModal :is-open="isRolesModalOpen" @close="isRolesModalOpen = false" />

    <!-- Modal de Umbrales CPU (Tenant global o Override por Router) -->
    <div
      v-if="isCpuModalOpen"
      class="cpu-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="cpu-modal-title"
      @click.self="isCpuModalOpen = false"
    >
      <div class="cpu-modal-card">
        <h2 id="cpu-modal-title" class="cpu-modal-title">
          {{
            cpuModalRouter
              ? `${t('inventory.cpu_modal_router_title', 'Override de Umbrales CPU')} — ${cpuModalRouter.display_name}`
              : t('inventory.cpu_modal_tenant_title', 'Umbrales Globales de Alerta de CPU (Tenant)')
          }}
        </h2>
        <p v-if="cpuModalRouter" class="cpu-modal-hint">
          {{
            t(
              'inventory.cpu_inherit_hint',
              'Dejar vacío para heredar el umbral configurado a nivel del Tenant.',
            )
          }}
        </p>

        <div v-if="cpuModalError" class="banner banner--error" role="alert">
          {{ cpuModalError }}
        </div>

        <form class="cpu-modal-form" @submit.prevent="handleSaveCpuThresholds">
          <div class="cpu-modal-row">
            <label for="inv-cpu-warn" class="filter-label">{{
              t('inventory.cpu_warning_label', 'Umbral Warning (%)')
            }}</label>
            <input
              id="inv-cpu-warn"
              v-model="cpuWarnInput"
              type="number"
              min="30"
              max="98"
              :required="!cpuModalRouter"
              class="filter-input font-mono"
              :placeholder="String(authStore.tenantFeatures.cpu_warning_threshold_pct ?? 75)"
            />
          </div>

          <div class="cpu-modal-row">
            <label for="inv-cpu-crit" class="filter-label">{{
              t('inventory.cpu_critical_label', 'Umbral Crítico (%)')
            }}</label>
            <input
              id="inv-cpu-crit"
              v-model="cpuCritInput"
              type="number"
              min="31"
              max="99"
              :required="!cpuModalRouter"
              class="filter-input font-mono"
              :placeholder="String(authStore.tenantFeatures.cpu_critical_threshold_pct ?? 90)"
            />
          </div>

          <div v-if="!cpuModalRouter" class="cpu-modal-row">
            <label for="inv-cpu-cycles" class="filter-label">{{
              t('inventory.cpu_cycles_label', 'Ciclos sostenidos (x30s)')
            }}</label>
            <input
              id="inv-cpu-cycles"
              v-model="cpuCyclesInput"
              type="number"
              min="1"
              max="20"
              required
              class="filter-input font-mono"
            />
          </div>

          <div class="cpu-modal-actions">
            <button type="button" class="btn-manage-roles" @click="isCpuModalOpen = false">
              {{ t('common.cancel', 'Cancelar') }}
            </button>
            <button type="submit" class="btn btn-primary" :disabled="isSavingCpuThresholds">
              {{
                isSavingCpuThresholds
                  ? t('common.saving', 'Guardando...')
                  : t('common.save', 'Guardar')
              }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <RgConfirmModal
      :is-open="Boolean(pendingInventoryConfirm)"
      :title="t('common.confirm', 'Confirmar')"
      :message="inventoryConfirmMessage"
      :variant="pendingInventoryConfirm?.kind === 'delete' ? 'danger' : 'warning'"
      :is-busy="isInventoryConfirmBusy"
      @confirm="confirmInventoryAction"
      @cancel="pendingInventoryConfirm = null"
    />
  </div>
</template>

<style scoped>
  .inventory-view {
    padding: var(--rg-space-4, 16px) var(--rg-space-6, 24px) var(--rg-space-6, 24px);
    background-color: var(--rg-bg-canvas, #0b0f19);
    min-height: 100%;
    display: flex;
    flex-direction: column;
    gap: var(--rg-space-4, 16px);
  }

  .inventory-header {
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    flex-wrap: wrap;
    gap: var(--rg-space-4, 16px);
  }

  .inventory-title {
    font-size: var(--rg-text-xl, 1.5rem);
    font-weight: 700;
    color: var(--rg-text-primary, #f8fafc);
    letter-spacing: -0.025em;
    margin: 0;
  }

  .inventory-subtitle {
    font-size: var(--rg-text-sm, 0.8125rem);
    color: var(--rg-text-muted, #94a3b8);
    max-width: 65ch;
    margin: 4px 0 0 0;
  }

  .header-actions {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: var(--rg-space-2, 8px);
  }

  /* Refactoring UI: Segmented Control con Radios Concéntricos (8px ext - 3px pad = 5px int) */
  .view-mode-toggle {
    display: inline-flex;
    gap: 3px;
    padding: 3px;
    background: var(--rg-bg-canvas, #0b0f19);
    border: 1px solid var(--rg-border-panel, #334155);
    border-radius: var(--rg-radius-lg, 8px);
    box-shadow: var(--rg-inset-well);
  }

  .btn-toggle {
    background: transparent;
    border: none;
    color: var(--rg-text-secondary, #cbd5e1);
    padding: 5px 12px;
    font-size: var(--rg-text-xs, 0.75rem);
    font-weight: 600;
    border-radius: var(--rg-radius-concentric, 5px);
    cursor: pointer;
    transition: all 0.15s ease;
  }

  .btn-toggle:hover:not(.btn-toggle--active) {
    color: var(--rg-text-primary, #f8fafc);
    background: var(--rg-bg-surface, #111827);
  }

  .btn-toggle--active {
    background: var(--rg-accent-cyan, #22d3ee);
    color: var(--rg-btn-primary-fg, #0b0f19);
    font-weight: 700;
    box-shadow: var(--rg-shadow-sm);
  }

  /* Refactoring UI: De-emphasize secondary header actions so primary stands out */
  .btn-import-csv,
  .btn-cve-matrix,
  .btn-maintenance-windows,
  .btn-manage-roles {
    background: var(--rg-bg-surface, #111827);
    border: 1px solid var(--rg-border-panel, #334155);
    color: var(--rg-text-secondary, #cbd5e1);
    padding: 7px 12px;
    border-radius: var(--rg-radius-md, 6px);
    font-size: var(--rg-text-sm, 0.8125rem);
    font-weight: 600;
    cursor: pointer;
    box-shadow: var(--rg-inset-highlight);
    transition: all 0.15s ease;
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }

  .btn-import-csv:hover,
  .btn-import-csv:focus-visible {
    background: var(--rg-bg-elevated, #1e293b);
    border-color: var(--rg-accent-cyan, #22d3ee);
    color: var(--rg-accent-cyan, #22d3ee);
  }

  .btn-cve-matrix:hover,
  .btn-cve-matrix:focus-visible {
    background: rgba(245, 158, 11, 0.15);
    border-color: var(--rg-status-warning, #f59e0b);
    color: var(--rg-status-warning-text, #fde68a);
  }

  .btn-maintenance-windows:hover,
  .btn-maintenance-windows:focus-visible {
    background: rgba(147, 51, 234, 0.15);
    border-color: #a855f7;
    color: #c084fc;
  }

  .btn-manage-roles {
    font-family: var(--rg-font-mono, monospace);
  }

  .btn-manage-roles:hover,
  .btn-manage-roles:focus-visible {
    background: rgba(14, 165, 233, 0.15);
    border-color: var(--rg-status-info, #38bdf8);
    color: var(--rg-status-info-text, #bae6fd);
  }

  .filter-label-wrap {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }

  .btn-text-action {
    background: transparent;
    border: none;
    color: var(--rg-accent-cyan, #22d3ee);
    font-size: var(--rg-text-2xs, 0.6875rem);
    font-family: var(--rg-font-mono, monospace);
    cursor: pointer;
    padding: 0;
    text-decoration: underline;
    opacity: 1;
    transition: opacity 0.15s;
  }

  .btn-text-action:hover {
    opacity: 1;
    color: var(--rg-cyan-300, #67e8f9);
  }

  .banner {
    padding: 10px 14px;
    border-radius: var(--rg-radius-md, 6px);
    font-size: var(--rg-text-sm, 0.8125rem);
  }

  .banner--success {
    background: rgba(16, 185, 129, 0.15);
    border: 1px solid var(--rg-status-online, #10b981);
    color: var(--rg-status-online-text, #6ee7b7);
  }

  .banner--error {
    background: rgba(239, 68, 68, 0.15);
    border: 1px solid var(--rg-status-critical, #ef4444);
    color: var(--rg-status-critical-text, #fca5a5);
  }

  /* Refactoring UI: Give each filter the width it needs */
  .filters-bar {
    display: flex;
    gap: var(--rg-space-3, 12px);
    background: var(--rg-bg-surface, #111827);
    padding: var(--rg-space-3, 12px) var(--rg-space-4, 16px);
    border: 1px solid var(--rg-border-panel, #334155);
    border-radius: var(--rg-radius-lg, 8px);
    box-shadow: var(--rg-inset-highlight);
    flex-wrap: wrap;
    align-items: flex-end;
  }

  .filter-item {
    display: flex;
    flex-direction: column;
    gap: var(--rg-space-1, 4px);
    flex: 0 1 210px;
    min-width: 165px;
  }

  .filter-item:first-child {
    flex: 2 1 280px;
  }

  .filter-label {
    font-size: var(--rg-text-xs, 0.75rem);
    font-weight: 600;
    color: var(--rg-text-muted, #94a3b8);
  }

  .filter-input,
  .filter-select {
    padding: 7px 12px;
    background: var(--rg-bg-input, #0b0f19);
    border: 1px solid var(--rg-border-grid, #1e293b);
    border-radius: var(--rg-radius-md, 6px);
    color: var(--rg-text-primary, #f8fafc);
    font-size: var(--rg-text-sm, 0.8125rem);
    box-shadow: var(--rg-inset-well);
  }

  .inventory-content {
    display: flex;
    flex-direction: column;
    gap: var(--rg-space-4, 16px);
    flex: 1;
  }

  .inventory-content--split {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: var(--rg-space-4, 16px);
  }

  @media (max-width: 1024px) {
    .inventory-content--split {
      grid-template-columns: 1fr;
    }
  }

  /* Refactoring UI: Fewer borders (RgDataTable already renders its own panel border) */
  .panel-table {
    min-width: 0;
  }

  .panel-map {
    height: calc(100vh - 230px);
    min-height: 520px;
    max-height: calc(100vh - 180px);
    position: relative;
    overflow: hidden;
    border-radius: var(--rg-radius-lg, 8px);
    border: 1px solid var(--rg-border-panel, #334155);
  }

  /* Refactoring UI: Severity is not rank — Neutral secondary actions at rest, semantic on hover */
  .table-row-actions {
    display: inline-flex;
    align-items: center;
    gap: 3px;
    white-space: nowrap;
  }

  .btn-row-action {
    background: transparent;
    border: 1px solid var(--rg-border-grid, #1e293b);
    color: var(--rg-text-secondary, #cbd5e1);
    padding: 2px 6px;
    border-radius: var(--rg-radius-sm, 4px);
    font-size: var(--rg-text-2xs, 0.6875rem);
    white-space: nowrap;
    cursor: pointer;
    transition: all 0.15s ease;
  }

  .btn-row-action:hover,
  .btn-row-action:focus-visible {
    background: var(--rg-bg-elevated, #1e293b);
    border-color: var(--rg-border-panel, #334155);
    color: var(--rg-text-primary, #f8fafc);
  }

  /* Acción primaria de fila: WebFig conserva su rango cian */
  .btn-row-action--webfig {
    border-color: var(--rg-accent-cyan, #22d3ee);
    color: var(--rg-accent-cyan, #22d3ee);
    font-weight: 600;
  }

  .btn-row-action--webfig:hover,
  .btn-row-action--webfig:focus-visible {
    background: rgba(34, 211, 238, 0.15);
    border-color: var(--rg-accent-cyan, #22d3ee);
    color: var(--rg-text-primary, #f8fafc);
  }

  .btn-row-action--syslog:hover,
  .btn-row-action--syslog:focus-visible {
    border-color: var(--rg-status-info, #38bdf8);
    color: var(--rg-status-info, #38bdf8);
    background: rgba(56, 189, 248, 0.12);
  }

  .btn-row-action--syslog-active {
    background: rgba(16, 185, 129, 0.16);
    border-color: var(--rg-status-online, #10b981);
    color: var(--rg-status-online-text, #6ee7b7);
    font-weight: 600;
  }

  .btn-row-action--vault:hover,
  .btn-row-action--vault:focus-visible {
    border-color: var(--rg-status-warning, #fbbf24);
    color: var(--rg-status-warning-text, #fde68a);
    background: rgba(245, 158, 11, 0.14);
  }

  .btn-row-action--maint:hover,
  .btn-row-action--maint:focus-visible {
    border-color: #a855f7;
    color: #c084fc;
    background: rgba(168, 85, 247, 0.15);
  }

  .btn-row-action--prod {
    border-color: var(--rg-status-online, #10b981);
    color: var(--rg-status-online-text, #6ee7b7);
    background: rgba(16, 185, 129, 0.12);
  }

  .btn-row-action--prod:hover {
    background: rgba(16, 185, 129, 0.25);
  }

  .btn-row-action--delete:hover,
  .btn-row-action--delete:focus-visible {
    border-color: var(--rg-status-critical, #ef4444);
    color: var(--rg-status-critical-text, #fca5a5);
    background: rgba(239, 68, 68, 0.15);
  }

  .btn.btn-primary,
  .btn-primary {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background: var(--rg-status-info-bg, rgba(34, 211, 238, 0.12));
    border: 1px solid var(--rg-accent-cyan, #22d3ee);
    color: var(--rg-status-info-text, #22d3ee);
    padding: 8px 14px;
    border-radius: 6px;
    font-size: 0.85rem;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.2s ease;
  }

  .btn.btn-primary:hover:not(:disabled),
  .btn-primary:hover:not(:disabled) {
    background: rgba(34, 211, 238, 0.25);
    border-color: #38bdf8;
    color: #ffffff;
    box-shadow: 0 0 12px rgba(34, 211, 238, 0.35);
  }

  .btn.btn-primary:active,
  .btn-primary:active {
    transform: scale(0.98);
  }

  .btn.btn-primary:disabled,
  .btn-primary:disabled {
    opacity: 0.6;
    cursor: not-allowed;
  }

  .status-indicator.success {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 6px 4px;
    background: transparent;
    border: none;
    color: var(--rg-status-online-text, #34d399);
    font-size: 0.85rem;
    font-weight: 600;
    letter-spacing: 0.02em;
    animation: fadeInScale 0.25s ease-out;
  }

  .status-indicator.success .status-icon {
    font-size: 0.95rem;
    font-weight: 800;
    color: var(--rg-status-online-text, #10b981);
    display: inline-flex;
    align-items: center;
    justify-content: center;
    line-height: 1;
  }

  .status-indicator.success .status-text {
    line-height: 1;
  }

  @keyframes fadeInScale {
    from {
      opacity: 0;
      transform: translateY(-2px) scale(0.96);
    }
    to {
      opacity: 1;
      transform: translateY(0) scale(1);
    }
  }

  @keyframes pulseGlow {
    0%,
    100% {
      opacity: 1;
      transform: scale(1);
    }
    50% {
      opacity: 0.5;
      transform: scale(1.2);
    }
  }

  .cpu-modal-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(2, 6, 23, 0.72);
    display: flex;
    align-items: center;
    justify-content: center;
    z-index: 4000;
    padding: 16px;
  }

  .cpu-modal-card {
    width: min(100%, 460px);
    background: var(--rg-bg-surface, #111827);
    border: 1px solid var(--rg-border-grid, #334155);
    border-radius: 10px;
    padding: 20px;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }

  .cpu-modal-title {
    margin: 0;
    font-size: 1.05rem;
    color: var(--rg-text-primary, #f8fafc);
  }

  .cpu-modal-hint {
    margin: 0;
    font-size: 0.82rem;
    color: var(--rg-text-muted, #94a3b8);
  }

  .cpu-modal-form {
    display: flex;
    flex-direction: column;
    gap: 12px;
  }

  .cpu-modal-row {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }

  .cpu-modal-actions {
    display: flex;
    justify-content: flex-end;
    gap: 8px;
    margin-top: 6px;
  }
</style>
