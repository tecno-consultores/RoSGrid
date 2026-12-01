<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  import type { WebFigDynamic } from '@/types';
  import { ref, computed, onMounted, onBeforeUnmount, onActivated, onDeactivated } from 'vue';
  import { useRoute } from 'vue-router';
  import { http } from '@/api/httpClient';
  import { useAuthStore } from '@/stores/useAuthStore';
  import { useI18n } from '@/composables/useI18n';
  import { useMutationGovernance } from '@/composables/useMutationGovernance';
  import { canWriteWebFig } from '@/router/rbacPolicy';
  import type { TableColumn, SfpOpticalDdmInfo } from '@/types';
  import RgDataTable from '@/components/common/RgDataTable.vue';
  import RgConfirmModal from '@/components/common/RgConfirmModal.vue';

  const { t } = useI18n();
  const authStore = useAuthStore();
  const { runGovernedMutation, extractGovernanceError } = useMutationGovernance();
  const canWrite = computed(() => canWriteWebFig('L1_OPERATIONS', authStore, true));

  interface InterfaceRow extends Record<string, unknown> {
    id: string;
    name: string;
    type: string;
    mac_address?: string;
    mtu?: number;
    running: boolean;
    disabled: boolean;
    dynamic?: boolean;
    comment?: string;
    rx_bps?: number;
    tx_bps?: number;
    is_sfp?: boolean;
  }

  const route = useRoute();
  const routerId = computed(() => String(route.params.routerId || ''));

  const activeTab = ref<'all' | 'ethernet' | 'sfp' | 'vlan' | 'bridge' | 'wireguard' | 'wifi'>(
    'all',
  );
  const isLoading = ref(false);
  const interfacesList = ref<InterfaceRow[]>([]);
  const selectedSfpDdm = ref<SfpOpticalDdmInfo | null>(null);
  const isDdmModalOpen = ref(false);

  const columns = computed<TableColumn<InterfaceRow>[]>(() => [
    { key: 'name', label: t('webfig.interfaces.col_name'), sortable: true },
    { key: 'type', label: t('webfig.interfaces.col_type'), sortable: true },
    { key: 'mac_address', label: t('webfig.interfaces.col_mac') },
    { key: 'mtu', label: 'MTU', align: 'center' },
    {
      key: 'traffic',
      label: t('webfig.interfaces.col_traffic'),
      align: 'right',
      formatter: (row) => `${formatTraffic(row.rx_bps)} / ${formatTraffic(row.tx_bps)}`,
    },
    { key: 'comment', label: t('webfig.interfaces.col_comment') },
    { key: 'actions', label: t('common.actions'), align: 'center' },
  ]);

  function formatTraffic(bps?: number): string {
    if (!bps) return '0 bps';
    if (bps >= 1000000) return `${(bps / 1000000).toFixed(1)} Mbps`;
    if (bps >= 1000) return `${(bps / 1000).toFixed(0)} kbps`;
    return `${bps} bps`;
  }

  function isWireGuardType(type?: string): boolean {
    const normalized = String(type || '').toLowerCase();
    return normalized === 'wireguard' || normalized === 'wg';
  }

  const filteredInterfaces = computed(() => {
    return interfacesList.value.filter((iface) => {
      if (activeTab.value === 'all') return true;
      if (activeTab.value === 'ethernet') return iface.type === 'ether' && !iface.is_sfp;
      if (activeTab.value === 'sfp') return Boolean(iface.is_sfp);
      if (activeTab.value === 'vlan') return iface.type === 'vlan';
      if (activeTab.value === 'bridge') return iface.type === 'bridge';
      if (activeTab.value === 'wireguard') return isWireGuardType(iface.type);
      if (activeTab.value === 'wifi') {
        return iface.type === 'wifi' || iface.type === 'wlan' || iface.type === 'cap';
      }
      return true;
    });
  });

  async function loadInterfaces(forceRefresh = false) {
    isLoading.value = true;
    try {
      const query = forceRefresh ? '?refresh=true' : '';
      const res = await http.get<WebFigDynamic[] | { items: WebFigDynamic[] }>(
        `/api/v1/routers/${routerId.value}/webfig/interfaces${query}`,
      );
      const raw = Array.isArray(res.data) ? res.data : res.data?.items || [];
      interfacesList.value = raw.map((item: WebFigDynamic) => ({
        ...(item as unknown as InterfaceRow),
        id: String(item.id || item['.id'] || item.name || ''),
        name: String(item.name || ''),
        type: String(item.type || 'ether'),
        mac_address: String(item.mac_address || item['mac-address'] || ''),
        mtu: Number(item.mtu || item['actual-mtu'] || 1500),
        running: item.running === true || item.running === 'true',
        disabled: item.disabled === true || item.disabled === 'true',
        dynamic: item.dynamic === true || item.dynamic === 'true',
        is_sfp: Boolean(
          item.is_sfp ||
          String(item.name).toLowerCase().includes('sfp') ||
          String(item['default-name'] || '')
            .toLowerCase()
            .includes('sfp'),
        ),
      }));
    } catch {
      if (interfacesList.value.length === 0) {
        interfacesList.value = [];
      }
      errorMessage.value = t('webfig.interfaces.err_load');
    } finally {
      isLoading.value = false;
      if (activeTab.value === 'wifi') {
        loadWifiRegistrationTable();
      }
    }
  }

  const selectedCableTest = ref<WebFigDynamic | null>(null);
  const isCableTestModalOpen = ref(false);
  const isRunningCableTest = ref(false);

  async function openCableTest(interfaceName: string) {
    isRunningCableTest.value = true;
    selectedCableTest.value = null;
    try {
      const res = await http.post<WebFigDynamic>(
        `/api/v1/routers/${routerId.value}/webfig/interfaces/ethernet/${encodeURIComponent(interfaceName)}/cable-test`,
      );
      selectedCableTest.value = res.data;
      isCableTestModalOpen.value = true;
    } catch {
      errorMessage.value = t('webfig.interfaces.err_cable_test', { name: interfaceName });
    } finally {
      isRunningCableTest.value = false;
    }
  }

  const wifiRegistrationList = ref<WebFigDynamic[]>([]);

  async function loadWifiRegistrationTable() {
    try {
      const res = await http.get<WebFigDynamic[] | { items?: WebFigDynamic[] }>(
        `/api/v1/routers/${routerId.value}/webfig/interfaces/wifi/registration-table`,
      );
      wifiRegistrationList.value = Array.isArray(res.data) ? res.data : res.data?.items || [];
    } catch {
      wifiRegistrationList.value = [];
    }
  }

  async function openSfpDdm(interfaceName: string) {
    errorMessage.value = '';
    try {
      const res = await http.post<SfpOpticalDdmInfo>(
        `/api/v1/routers/${routerId.value}/webfig/interfaces/ethernet/${encodeURIComponent(interfaceName)}/sfp-monitor`,
      );
      selectedSfpDdm.value = res.data;
      isDdmModalOpen.value = true;
    } catch (err: unknown) {
      selectedSfpDdm.value = null;
      errorMessage.value = extractGovernanceError(
        err,
        t('webfig.interfaces.err_sfp_ddm', 'Error consultando telemetría SFP DDM.'),
      );
    }
  }

  function getHealthClass(health: string): string {
    if (health === 'CRITICAL_LOW_LIGHT') return 'health--critical';
    if (health === 'WARNING') return 'health--warning';
    return 'health--optimal';
  }

  const statusMessage = ref('');
  const errorMessage = ref('');
  const isCreateVlanModalOpen = ref(false);
  const isEditIfaceModalOpen = ref(false);
  const editingIface = ref<InterfaceRow | null>(null);
  const editIfaceForm = ref({
    name: '',
    mtu: 1500,
    vlan_id: 10,
    interface: '',
    comment: '',
    disabled: false,
  });

  function openEditIfaceModal(iface: InterfaceRow) {
    editingIface.value = iface;
    editIfaceForm.value = {
      name: iface.name,
      mtu: Number(iface.mtu || 1500),
      vlan_id: Number(
        (iface as WebFigDynamic).vlan_id || (iface as WebFigDynamic)['vlan-id'] || 10,
      ),
      interface: String((iface as WebFigDynamic).interface || ''),
      comment: String(iface.comment || ''),
      disabled: Boolean(iface.disabled),
    };
    isEditIfaceModalOpen.value = true;
  }

  async function handleUpdateIface() {
    if (!editingIface.value) return;
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const isVlan = editingIface.value.type === 'vlan';
      const isWg = isWireGuardType(editingIface.value.type);
      const endpoint = isVlan
        ? `/api/v1/routers/${routerId.value}/webfig/interfaces/vlan/${encodeURIComponent(editingIface.value.id)}`
        : isWg
          ? `/api/v1/routers/${routerId.value}/webfig/interfaces/wireguard/${encodeURIComponent(editingIface.value.id)}`
          : `/api/v1/routers/${routerId.value}/webfig/interfaces/${encodeURIComponent(editingIface.value.id)}`;
      const payload = isVlan
        ? {
            name: editIfaceForm.value.name,
            vlan_id: Number(editIfaceForm.value.vlan_id),
            interface: editIfaceForm.value.interface || undefined,
            mtu: Number(editIfaceForm.value.mtu),
            comment: editIfaceForm.value.comment,
            disabled: editIfaceForm.value.disabled,
          }
        : {
            name: editIfaceForm.value.name,
            mtu: Number(editIfaceForm.value.mtu),
            comment: editIfaceForm.value.comment,
            disabled: editIfaceForm.value.disabled,
          };
      const outcome = await runGovernedMutation({
        makerCheckerFallbackMessage: t('webfig.interfaces.mc_update'),
        execute: () => http.patch(endpoint, payload),
      });
      statusMessage.value = outcome.intercepted
        ? outcome.message
        : t('webfig.interfaces.msg_updated', { name: editIfaceForm.value.name });
      isEditIfaceModalOpen.value = false;
      loadInterfaces(true);
    } catch (err: unknown) {
      errorMessage.value = extractGovernanceError(err, t('webfig.interfaces.err_update'));
    } finally {
      isLoading.value = false;
    }
  }

  async function handleToggleIface(iface: InterfaceRow) {
    isLoading.value = true;
    errorMessage.value = '';
    try {
      await runGovernedMutation({
        execute: () =>
          http.patch(
            `/api/v1/routers/${routerId.value}/webfig/interfaces/${encodeURIComponent(iface.id)}`,
            { disabled: !iface.disabled },
          ),
      });
      loadInterfaces(true);
    } catch (err: unknown) {
      errorMessage.value = extractGovernanceError(err, t('webfig.interfaces.err_toggle'));
    } finally {
      isLoading.value = false;
    }
  }
  const newVlan = ref({
    name: 'vlan10',
    vlan_id: 10,
    interface: '',
    mtu: 1500,
    comment: '',
  });

  function openCreateVlanModal() {
    if (interfacesList.value.length > 0 && !newVlan.value.interface) {
      newVlan.value.interface = interfacesList.value[0].name;
    }
    isCreateVlanModalOpen.value = true;
  }

  async function handleCreateVlan() {
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const outcome = await runGovernedMutation({
        makerCheckerFallbackMessage: t('webfig.interfaces.mc_vlan_create'),
        execute: () =>
          http.post(`/api/v1/routers/${routerId.value}/webfig/interfaces/vlan`, newVlan.value),
      });
      statusMessage.value = outcome.intercepted
        ? outcome.message
        : t('webfig.interfaces.msg_vlan_created', {
            name: newVlan.value.name,
            vlanId: newVlan.value.vlan_id,
          });
      isCreateVlanModalOpen.value = false;
      newVlan.value = {
        name: `vlan${Number(newVlan.value.vlan_id) + 10}`,
        vlan_id: Number(newVlan.value.vlan_id) + 10,
        interface: interfacesList.value[0]?.name || 'ether1',
        mtu: 1500,
        comment: '',
      };
      loadInterfaces(true);
    } catch (err: unknown) {
      errorMessage.value = extractGovernanceError(err, t('webfig.interfaces.err_create_vlan'));
    } finally {
      isLoading.value = false;
    }
  }

  const pendingDeleteIface = ref<InterfaceRow | null>(null);

  const pendingDeleteIfaceMessage = computed(() => {
    if (!pendingDeleteIface.value) return '';
    const label = isWireGuardType(pendingDeleteIface.value.type) ? 'WireGuard' : 'VLAN';
    return t('webfig.interfaces.confirm_delete', {
      type: label,
      name: pendingDeleteIface.value.name,
    });
  });

  function handleDeleteVlan(iface: InterfaceRow) {
    pendingDeleteIface.value = iface;
  }

  async function confirmDeleteVlan() {
    const iface = pendingDeleteIface.value;
    if (!iface) return;
    const isWg = isWireGuardType(iface.type);
    const label = isWg ? 'WireGuard' : 'VLAN';
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const subPath = isWg ? 'wireguard' : 'vlan';
      const outcome = await runGovernedMutation({
        makerCheckerFallbackMessage: t('webfig.interfaces.mc_delete'),
        execute: () =>
          http.delete(
            `/api/v1/routers/${routerId.value}/webfig/interfaces/${subPath}/${encodeURIComponent(iface.id)}`,
          ),
      });
      statusMessage.value = outcome.intercepted
        ? outcome.message
        : t('webfig.interfaces.msg_deleted', { type: label, name: iface.name });
      pendingDeleteIface.value = null;
      loadInterfaces(true);
    } catch (err: unknown) {
      errorMessage.value = extractGovernanceError(
        err,
        t('webfig.interfaces.err_delete', { type: label }),
      );
      pendingDeleteIface.value = null;
    } finally {
      isLoading.value = false;
    }
  }

  let isRefreshBound = false;

  const handleWebFigRefresh = (ev: Event) => {
    const detail = (ev as CustomEvent)?.detail;
    loadInterfaces(Boolean(detail?.forceRefresh ?? true));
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
    loadInterfaces();
    bindWebFigRefresh();
  });

  onActivated(() => {
    bindWebFigRefresh();
  });

  onDeactivated(() => {
    unbindWebFigRefresh();
  });

  onBeforeUnmount(() => {
    unbindWebFigRefresh();
  });
</script>

<template>
  <div class="interfaces-view">
    <header class="view-header">
      <div>
        <h2 class="view-title">{{ t('webfig.interfaces.title') }}</h2>
        <p class="view-subtitle">
          {{ t('webfig.interfaces.subtitle') }}
        </p>
      </div>

      <div class="view-header-actions">
        <button
          id="btn-webfig-refresh"
          type="button"
          class="btn-refresh font-tabular"
          :disabled="isLoading"
          :aria-label="t('webfig.interfaces.aria_refresh')"
          @click="loadInterfaces(true)"
        >
          {{ isLoading ? `🔄 ${t('webfig.interfaces.refreshing')}` : `🔄 ${t('common.refresh')}` }}
        </button>
      </div>

      <!-- Sub-pestañas de interfaces -->
      <nav class="subtabs-bar" role="tablist" :aria-label="t('webfig.interfaces.tabs_aria')">
        <button
          v-for="tab in [
            { id: 'all', label: t('webfig.interfaces.tab_all') },
            { id: 'ethernet', label: 'Ethernet' },
            { id: 'sfp', label: t('webfig.interfaces.tab_sfp') },
            { id: 'vlan', label: 'VLAN' },
            { id: 'bridge', label: 'Bridge' },
            { id: 'wireguard', label: 'WireGuard' },
            { id: 'wifi', label: 'WiFi' },
          ]"
          :key="tab.id"
          type="button"
          class="btn-subtab"
          :class="{ 'btn-subtab--active': activeTab === tab.id }"
          role="tab"
          :aria-selected="activeTab === tab.id"
          @click="activeTab = tab.id as typeof activeTab"
        >
          {{ tab.label }}
        </button>
      </nav>

      <button
        v-if="canWrite && (activeTab === 'vlan' || activeTab === 'all')"
        type="button"
        class="btn-primary font-tabular"
        @click="openCreateVlanModal"
      >
        {{ t('webfig.interfaces.btn_create_vlan') }}
      </button>
    </header>

    <div v-if="statusMessage" class="banner banner--success" role="status">
      {{ statusMessage }}
    </div>
    <div v-if="errorMessage" class="banner banner--error" role="alert">
      {{ errorMessage }}
    </div>

    <!-- Tabla Reactiva con Virtual Scrolling e Insignias -->
    <div class="table-card">
      <RgDataTable
        :columns="columns"
        :rows="filteredInterfaces"
        :caption="t('webfig.interfaces.table_caption')"
        row-key="id"
      >
        <template #actions="{ row }">
          <div class="row-actions-group">
            <button
              v-if="row.is_sfp"
              type="button"
              class="btn-ddm font-tabular"
              :aria-label="t('webfig.interfaces.aria_ddm')"
              @click="openSfpDdm(row.name)"
            >
              🔍 {{ t('webfig.interfaces.btn_ddm') }}
            </button>
            <button
              v-if="canWrite"
              type="button"
              class="btn-table-action"
              :title="t('webfig.interfaces.act_edit_title')"
              :aria-label="t('webfig.interfaces.act_edit_aria')"
              @click="openEditIfaceModal(row as InterfaceRow)"
            >
              ✏️
            </button>
            <button
              v-if="canWrite"
              type="button"
              class="btn-table-action"
              :title="
                row.disabled
                  ? t('webfig.interfaces.act_enable')
                  : t('webfig.interfaces.act_disable')
              "
              :aria-label="
                row.disabled
                  ? t('webfig.interfaces.act_enable')
                  : t('webfig.interfaces.act_disable')
              "
              @click="handleToggleIface(row as InterfaceRow)"
            >
              {{ row.disabled ? '▶' : '⏸' }}
            </button>
            <button
              v-if="row.type === 'ether' && !row.is_sfp"
              type="button"
              class="btn-table-action"
              :title="t('webfig.interfaces.act_cable_test_title')"
              :aria-label="t('webfig.interfaces.cable_test_tdr_aria')"
              @click="openCableTest(row.name)"
            >
              🔌 Cable Test
            </button>
            <button
              v-if="canWrite && (row.type === 'vlan' || isWireGuardType(row.type))"
              type="button"
              class="btn-table-action btn-table-action--delete"
              :title="
                isWireGuardType(row.type)
                  ? t('webfig.interfaces.act_delete_wg')
                  : t('webfig.interfaces.act_delete_vlan')
              "
              :aria-label="
                isWireGuardType(row.type)
                  ? t('webfig.interfaces.act_delete_wg')
                  : t('webfig.interfaces.act_delete_vlan')
              "
              @click="handleDeleteVlan(row as InterfaceRow)"
            >
              🗑️
            </button>
          </div>
        </template>
      </RgDataTable>

      <!-- Tabla de Clientes Wi-Fi Registrados cuando la pestaña Wi-Fi está activa -->
      <div
        v-if="activeTab === 'wifi'"
        style="
          margin-top: 1.5rem;
          background: rgba(14, 23, 42, 0.7);
          border: 1px solid rgba(0, 229, 255, 0.2);
          border-radius: 8px;
          padding: 1.25rem;
        "
      >
        <header style="margin-bottom: 0.75rem">
          <h3 style="margin: 0; color: #00e5ff">📶 {{ t('webfig.interfaces.wifi_title') }}</h3>
          <p style="margin: 4px 0 0 0; font-size: 0.85rem; color: #94a3b8">
            {{ t('webfig.interfaces.wifi_subtitle') }}
          </p>
        </header>

        <table class="rg-table font-tabular" style="width: 100%">
          <thead>
            <tr>
              <th scope="col">{{ t('webfig.interfaces.col_mac') }}</th>
              <th scope="col">{{ t('webfig.interfaces.col_wifi_radio') }}</th>
              <th scope="col">{{ t('webfig.interfaces.col_wifi_signal') }}</th>
              <th scope="col">{{ t('webfig.interfaces.col_wifi_rate') }}</th>
              <th scope="col">Uptime</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="wifiRegistrationList.length === 0">
              <td colspan="5" class="text-center" style="padding: 1rem; color: #94a3b8">
                {{ t('webfig.interfaces.wifi_empty') }}
              </td>
            </tr>
            <tr
              v-for="c in wifiRegistrationList"
              :key="String(c.mac_address || c['mac-address'] || c['.id'] || '')"
            >
              <td class="font-mono text-cyan font-bold">{{ c.mac_address || c['mac-address'] }}</td>
              <td class="font-mono">{{ c.interface || c.ssid || 'wifi1' }}</td>
              <td class="font-mono text-emerald">
                {{ c.signal || c['signal-strength'] || '-55 dBm' }}
              </td>
              <td class="font-mono">
                {{ c.tx_rate || c['tx-rate'] || '—' }} / {{ c.rx_rate || c['rx-rate'] || '—' }}
              </td>
              <td class="font-mono text-muted">{{ c.uptime || '—' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- Modal Diagnóstico Óptico SFP/SFP+ DDM -->
    <div
      v-if="isDdmModalOpen && selectedSfpDdm"
      class="rg-modal-backdrop"
      @click.self="isDdmModalOpen = false"
    >
      <div class="rg-modal" role="dialog" aria-modal="true" aria-labelledby="modal-ddm-title">
        <header class="modal-header">
          <h3 id="modal-ddm-title" class="modal-title">
            🔬 {{ t('webfig.interfaces.ddm_modal_title') }} — {{ selectedSfpDdm.interface_name }}
          </h3>
          <button
            type="button"
            class="btn-close"
            :aria-label="t('webfig.interfaces.aria_close_ddm')"
            @click="isDdmModalOpen = false"
          >
            ✕
          </button>
        </header>

        <div class="modal-body font-tabular">
          <div class="health-banner" :class="getHealthClass(selectedSfpDdm.optical_health)">
            {{ t('webfig.interfaces.ddm_health') }}
            <strong>{{ selectedSfpDdm.optical_health }}</strong>
          </div>

          <div class="ddm-grid">
            <div class="ddm-card">
              <span class="ddm-label">{{ t('webfig.interfaces.ddm_tx_power') }}</span>
              <strong class="ddm-val text-cyan">{{ selectedSfpDdm.tx_power_dbm }} dBm</strong>
            </div>

            <div class="ddm-card">
              <span class="ddm-label">{{ t('webfig.interfaces.ddm_rx_power') }}</span>
              <strong class="ddm-val text-emerald">{{ selectedSfpDdm.rx_power_dbm }} dBm</strong>
            </div>

            <div class="ddm-card">
              <span class="ddm-label">{{ t('webfig.interfaces.ddm_temp') }}</span>
              <strong class="ddm-val text-amber">{{ selectedSfpDdm.temperature_c }} °C</strong>
            </div>

            <div class="ddm-card">
              <span class="ddm-label">{{ t('webfig.interfaces.ddm_voltage') }}</span>
              <strong class="ddm-val">{{ selectedSfpDdm.voltage_v }} V</strong>
            </div>
          </div>
        </div>

        <footer class="modal-footer">
          <button type="button" class="btn-secondary" @click="isDdmModalOpen = false">
            {{ t('common.close') }}
          </button>
        </footer>
      </div>
    </div>

    <!-- Modal Crear Subinterfaz VLAN 802.1Q (/interface/vlan) -->
    <div
      v-if="isCreateVlanModalOpen"
      class="rg-modal-backdrop"
      @click.self="isCreateVlanModalOpen = false"
    >
      <div
        class="rg-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="modal-vlan-create-title"
      >
        <header class="modal-header">
          <h3 id="modal-vlan-create-title" class="modal-title">
            🏷️ {{ t('webfig.interfaces.modal_vlan_create_title') }}
          </h3>
          <button
            type="button"
            class="btn-close"
            :aria-label="t('webfig.interfaces.aria_close_modal')"
            @click="isCreateVlanModalOpen = false"
          >
            ✕
          </button>
        </header>

        <form class="modal-form" @submit.prevent="handleCreateVlan">
          <div class="form-group">
            <label for="vlan-create-name">{{ t('webfig.interfaces.lbl_iface_name') }}</label>
            <input
              id="vlan-create-name"
              v-model="newVlan.name"
              required
              :placeholder="t('webfig.interfaces.ph_vlan_name')"
            />
          </div>

          <div class="form-group">
            <label for="vlan-create-id">{{ t('webfig.interfaces.lbl_vlan_id') }}</label>
            <input
              id="vlan-create-id"
              v-model.number="newVlan.vlan_id"
              type="number"
              min="1"
              max="4094"
              required
            />
          </div>

          <div class="form-group">
            <label for="vlan-create-parent">{{ t('webfig.interfaces.lbl_parent_iface') }}</label>
            <input
              id="vlan-create-parent"
              v-model="newVlan.interface"
              required
              :placeholder="t('webfig.interfaces.ph_parent_iface')"
            />
          </div>

          <div class="form-group">
            <label for="vlan-create-mtu">MTU:</label>
            <input
              id="vlan-create-mtu"
              v-model.number="newVlan.mtu"
              type="number"
              min="68"
              max="65535"
              placeholder="1500"
            />
          </div>

          <div class="form-group">
            <label for="vlan-create-comment">{{ t('common.comment') }}</label>
            <input
              id="vlan-create-comment"
              v-model="newVlan.comment"
              :placeholder="t('webfig.interfaces.ph_vlan_comment')"
            />
          </div>

          <footer class="modal-footer">
            <button type="button" class="btn-secondary" @click="isCreateVlanModalOpen = false">
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-primary" :disabled="isLoading">
              {{ t('webfig.interfaces.btn_create_safemode') }}
            </button>
          </footer>
        </form>
      </div>
    </div>

    <!-- Modal Editar Interfaz -->
    <div
      v-if="isEditIfaceModalOpen && editingIface"
      class="rg-modal-backdrop"
      @click.self="isEditIfaceModalOpen = false"
    >
      <div
        class="rg-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="modal-iface-edit-title"
      >
        <header class="modal-header">
          <h3 id="modal-iface-edit-title" class="modal-title">
            ✏️ {{ t('webfig.interfaces.modal_edit_title') }} — {{ editingIface.name }}
          </h3>
          <button
            type="button"
            class="btn-close"
            :aria-label="t('webfig.interfaces.aria_close_modal')"
            @click="isEditIfaceModalOpen = false"
          >
            ✕
          </button>
        </header>

        <form class="modal-form" @submit.prevent="handleUpdateIface">
          <div class="form-group">
            <label for="iface-edit-name">{{ t('webfig.interfaces.lbl_iface_name') }}</label>
            <input id="iface-edit-name" v-model="editIfaceForm.name" required />
          </div>

          <div v-if="editingIface.type === 'vlan'" class="form-group">
            <label for="iface-edit-vlan-id">{{ t('webfig.interfaces.lbl_vlan_id') }}</label>
            <input
              id="iface-edit-vlan-id"
              v-model.number="editIfaceForm.vlan_id"
              type="number"
              min="1"
              max="4094"
              required
            />
          </div>

          <div class="form-group">
            <label for="iface-edit-mtu">MTU:</label>
            <input
              id="iface-edit-mtu"
              v-model.number="editIfaceForm.mtu"
              type="number"
              min="68"
              max="65535"
              required
            />
          </div>

          <div class="form-group">
            <label for="iface-edit-comment">{{ t('common.comment') }}</label>
            <input id="iface-edit-comment" v-model="editIfaceForm.comment" />
          </div>

          <footer class="modal-footer">
            <button type="button" class="btn-secondary" @click="isEditIfaceModalOpen = false">
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-primary" :disabled="isLoading">
              {{ t('common.save_changes') }}
            </button>
          </footer>
        </form>
      </div>
    </div>

    <!-- Modal Diagnóstico TDR Cable Test -->
    <div
      v-if="isCableTestModalOpen && selectedCableTest"
      class="rg-modal-backdrop"
      @click.self="isCableTestModalOpen = false"
    >
      <div class="rg-modal" role="dialog" aria-modal="true" aria-labelledby="modal-cabletest-title">
        <header class="modal-header">
          <h3 id="modal-cabletest-title" class="modal-title">
            🔌 {{ t('webfig.interfaces.cable_modal_title') }}
          </h3>
          <button
            type="button"
            class="btn-close"
            :aria-label="t('webfig.interfaces.aria_close_diag')"
            @click="isCableTestModalOpen = false"
          >
            ✕
          </button>
        </header>

        <div class="modal-body font-tabular">
          <div
            style="
              background: rgba(14, 23, 42, 0.6);
              border: 1px solid rgba(0, 229, 255, 0.2);
              border-radius: 6px;
              padding: 12px;
              margin-bottom: 12px;
            "
          >
            <div>
              {{ t('webfig.interfaces.cable_general_status') }}
              <strong
                :style="{
                  color:
                    selectedCableTest.status === 'ok' || selectedCableTest.status === 'connected'
                      ? '#10b981'
                      : '#f59e0b',
                }"
                >{{
                  String(
                    selectedCableTest.status || t('webfig.interfaces.cable_completed'),
                  ).toUpperCase()
                }}</strong
              >
            </div>
            <div
              v-if="selectedCableTest['cable-pairs'] || selectedCableTest.cable_pairs"
              style="margin-top: 6px; font-size: 0.85rem; color: #94a3b8"
            >
              {{ t('webfig.interfaces.cable_pairs') }}
              {{ selectedCableTest['cable-pairs'] || selectedCableTest.cable_pairs }}
            </div>
          </div>
          <pre
            class="font-mono"
            style="
              background: #030712;
              padding: 10px;
              border-radius: 6px;
              color: #a5f3fc;
              font-size: 0.8rem;
              overflow-x: auto;
              max-height: 200px;
            "
            >{{ JSON.stringify(selectedCableTest, null, 2) }}</pre>
        </div>

        <footer class="modal-footer">
          <button type="button" class="btn-secondary" @click="isCableTestModalOpen = false">
            {{ t('common.close') }}
          </button>
        </footer>
      </div>
    </div>

    <RgConfirmModal
      :is-open="Boolean(pendingDeleteIface)"
      :title="t('common.confirm', 'Confirmar')"
      :message="pendingDeleteIfaceMessage"
      variant="danger"
      :is-busy="isLoading"
      @confirm="confirmDeleteVlan"
      @cancel="pendingDeleteIface = null"
    />
  </div>
</template>

<style scoped>
  .interfaces-view {
    display: flex;
    flex-direction: column;
    gap: 16px;
  }

  .view-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 12px;
  }

  .view-title {
    margin: 0;
    font-size: 1.1rem;
    font-weight: 700;
    color: var(--rg-text-primary);
  }

  .view-subtitle {
    margin: 2px 0 0 0;
    font-size: 0.8rem;
    color: var(--rg-text-muted);
  }

  .subtabs-bar {
    display: flex;
    gap: 4px;
    background: var(--rg-bg-canvas);
    padding: 3px;
    border: 1px solid var(--rg-border-grid);
    border-radius: 6px;
    overflow-x: auto;
  }

  .btn-subtab {
    background: transparent;
    border: none;
    color: var(--rg-text-secondary);
    padding: 5px 12px;
    font-size: 0.78rem;
    border-radius: 4px;
    cursor: pointer;
    white-space: nowrap;
    transition: all 0.15s ease;
  }

  .btn-subtab--active {
    background: var(--rg-bg-elevated);
    color: var(--rg-accent-cyan);
    font-weight: 600;
  }

  .btn-ddm {
    padding: 3px 8px;
    background: rgba(6, 182, 212, 0.15);
    border: 1px solid var(--rg-accent-cyan);
    border-radius: 4px;
    color: var(--rg-accent-cyan);
    font-size: 0.75rem;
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
    z-index: 1000;
    padding: 16px;
  }

  .rg-modal {
    background: var(--rg-bg-surface);
    border: 1px solid var(--rg-border-grid);
    border-radius: 8px;
    width: 100%;
    max-width: 520px;
    box-shadow: 0 10px 25px rgba(0, 0, 0, 0.5);
  }

  .modal-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 12px 16px;
    border-bottom: 1px solid var(--rg-border-grid);
  }

  .modal-title {
    margin: 0;
    font-size: 0.95rem;
    font-weight: 600;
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
  }

  .health-banner {
    padding: 8px 12px;
    border-radius: 6px;
    font-size: 0.85rem;
    text-align: center;
  }

  .health--optimal {
    background: rgba(16, 185, 129, 0.15);
    border: 1px solid #10b981;
    color: #10b981;
  }

  .health--warning {
    background: rgba(245, 158, 11, 0.15);
    border: 1px solid #f59e0b;
    color: #f59e0b;
  }

  .health--critical {
    background: rgba(239, 68, 68, 0.15);
    border: 1px solid #ef4444;
    color: #ef4444;
  }

  .ddm-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 10px;
  }

  .ddm-card {
    background: var(--rg-bg-canvas);
    border: 1px solid var(--rg-border-grid);
    border-radius: 6px;
    padding: 10px;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }

  .ddm-label {
    font-size: 0.72rem;
    color: var(--rg-text-muted);
  }

  .ddm-val {
    font-size: 1.1rem;
  }

  .text-cyan {
    color: var(--rg-accent-cyan);
  }

  .text-emerald {
    color: #10b981;
  }

  .text-amber {
    color: #f59e0b;
  }

  .modal-footer {
    display: flex;
    justify-content: flex-end;
    gap: 10px;
    padding: 12px 16px;
    border-top: 1px solid var(--rg-border-grid);
  }

  .btn-primary {
    background: var(--rg-accent-cyan, #06b6d4);
    color: #0f172a;
    font-weight: 600;
    padding: 7px 14px;
    border-radius: 6px;
    border: none;
    font-size: 0.82rem;
    cursor: pointer;
    transition: all 0.15s ease;
  }

  .btn-primary:hover {
    background: #0891b2;
  }

  .btn-secondary {
    padding: 7px 14px;
    background: rgba(15, 23, 42, 0.75);
    border: 1px solid var(--rg-border-panel, #334155);
    border-radius: 6px;
    color: var(--rg-text-secondary, #cbd5e1);
    font-size: 0.82rem;
    cursor: pointer;
    transition: all 0.15s ease;
  }

  .btn-secondary:hover {
    border-color: var(--rg-accent-cyan, #22d3ee);
    color: var(--rg-accent-cyan, #22d3ee);
    background: rgba(34, 211, 238, 0.12);
  }

  .row-actions-group {
    display: inline-flex;
    align-items: center;
    justify-content: flex-end;
    gap: 6px;
  }

  .btn-table-action {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 4px;
    background: rgba(15, 23, 42, 0.75);
    border: 1px solid var(--rg-border-panel, #334155);
    border-radius: 4px;
    color: var(--rg-text-secondary, #cbd5e1);
    font-size: 0.75rem;
    font-weight: 500;
    padding: 3px 8px;
    cursor: pointer;
    transition: all 0.15s ease;
    line-height: 1.2;
  }

  .btn-table-action:hover {
    border-color: var(--rg-accent-cyan, #22d3ee);
    color: var(--rg-accent-cyan, #22d3ee);
    background: rgba(34, 211, 238, 0.12);
    box-shadow: 0 0 8px rgba(34, 211, 238, 0.15);
  }

  .btn-table-action--delete {
    border-color: rgba(239, 68, 68, 0.35);
    color: #fca5a5;
  }

  .btn-table-action--delete:hover {
    border-color: #ef4444;
    color: #ef4444;
    background: rgba(239, 68, 68, 0.15);
    box-shadow: 0 0 8px rgba(239, 68, 68, 0.2);
  }

  .banner {
    padding: 10px 14px;
    border-radius: 6px;
    font-size: 0.85rem;
  }

  .banner--success {
    background: rgba(16, 185, 129, 0.15);
    color: #10b981;
    border: 1px solid rgba(16, 185, 129, 0.3);
  }

  .banner--error {
    background: rgba(239, 68, 68, 0.15);
    color: #ef4444;
    border: 1px solid rgba(239, 68, 68, 0.3);
  }

  .modal-form {
    padding: 16px;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }

  .form-group {
    display: flex;
    flex-direction: column;
    gap: 5px;
  }

  .form-group label {
    font-size: 0.82rem;
    color: var(--rg-text-secondary, #cbd5e1);
  }

  .form-group input,
  .form-group select {
    background: var(--rg-bg-input, #0f172a);
    color: var(--rg-text-primary, #f8fafc);
    border: 1px solid var(--rg-border-grid, #334155);
    border-radius: 6px;
    padding: 8px 12px;
    font-size: 0.85rem;
  }

  .font-tabular {
    font-family: 'JetBrains Mono', 'Ubuntu Mono', ui-monospace, monospace;
    font-variant-numeric: tabular-nums;
  }

  .view-header-actions {
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .btn-refresh {
    background: var(--rg-bg-surface);
    color: var(--rg-text-primary);
    border: 1px solid var(--rg-border-grid);
    padding: 8px 14px;
    border-radius: 6px;
    cursor: pointer;
    font-size: 0.85rem;
    font-weight: 500;
    transition: all 0.2s ease;
  }

  .btn-refresh:hover:not(:disabled) {
    border-color: var(--rg-accent-cyan, #22d3ee);
    color: var(--rg-accent-cyan, #22d3ee);
  }

  .btn-refresh:disabled {
    opacity: 0.6;
    cursor: not-allowed;
  }

  @media (max-width: 640px) {
    .ddm-grid {
      grid-template-columns: 1fr;
    }
  }
</style>
