<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  /* eslint-disable sonarjs/cognitive-complexity */
  import type { WebFigDynamic } from '@/types';
  import { ref, computed, onMounted, onBeforeUnmount, onActivated, onDeactivated } from 'vue';
  import { useRoute, useRouter } from 'vue-router';
  import { http } from '@/api/httpClient';
  import { useWebFigStore } from '@/stores/useWebFigStore';
  import { useI18n } from '@/composables/useI18n';
  import RgConfirmModal from '@/components/common/RgConfirmModal.vue';

  const { t } = useI18n();
  const MC_APPROVAL_KEY = 'webfig.ipv6.mc_approval';

  interface PendingIpv6Confirm {
    message: string;
    execute: () => Promise<void>;
  }

  const pendingConfirm = ref<PendingIpv6Confirm | null>(null);
  const isConfirmBusy = ref(false);

  async function runConfirmedAction() {
    const current = pendingConfirm.value;
    if (!current) return;
    isConfirmBusy.value = true;
    try {
      await current.execute();
    } finally {
      isConfirmBusy.value = false;
      pendingConfirm.value = null;
    }
  }

  const route = useRoute();
  const router = useRouter();
  const webFigStore = useWebFigStore();

  const routerId = computed(() => String(route.params.routerId || ''));

  type Ipv6Tab = 'addresses' | 'dhcp-client' | 'dhcp-server' | 'pools' | 'ndp';
  const activeTab = ref<Ipv6Tab>('addresses');

  const isLoading = ref(false);
  const errorMessage = ref('');
  const actionMessage = ref('');

  // Colecciones de datos
  const ipv6Addresses = ref<WebFigDynamic[]>([]);
  const dhcpv6Clients = ref<WebFigDynamic[]>([]);
  const dhcpv6Servers = ref<WebFigDynamic[]>([]);
  const ipv6Pools = ref<WebFigDynamic[]>([]);
  const ipv6Neighbors = ref<WebFigDynamic[]>([]);
  const ndSettings = ref<WebFigDynamic[]>([]);

  // Modales
  const isAddressModalOpen = ref(false);
  const newAddress = ref({
    address: '',
    interface: 'ether2',
    advertise: true,
    eui_64: false,
    comment: '',
    disabled: false,
  });
  const isEditAddressModalOpen = ref(false);
  const editingAddressId = ref('');
  const editAddressForm = ref({
    address: '',
    interface: 'ether2',
    advertise: true,
    eui_64: false,
    comment: '',
    disabled: false,
  });

  const isClientModalOpen = ref(false);
  const newClient = ref({
    interface: 'ether1',
    request: 'prefix',
    pool_name: 'pool-v6-delegated',
    pool_prefix_length: 64,
    add_default_route: true,
    comment: '',
  });
  const isEditClientModalOpen = ref(false);
  const editingClientId = ref('');
  const editClientForm = ref({
    interface: 'ether1',
    request: 'prefix',
    pool_name: '',
    pool_prefix_length: 64,
    add_default_route: true,
    disabled: false,
    comment: '',
  });

  const isServerModalOpen = ref(false);
  const newServer = ref({
    name: 'dhcp6-lan',
    interface: 'bridge1',
    address_pool: 'pool-v6-delegated',
    lease_time: '24h',
    disabled: false,
  });
  const isEditServerModalOpen = ref(false);
  const editingServerId = ref('');
  const editServerForm = ref({
    name: '',
    interface: '',
    address_pool: '',
    lease_time: '24h',
    disabled: false,
  });

  const isPoolModalOpen = ref(false);
  const newPool = ref({ name: 'pool-v6-static', prefix: '2001:db8:cafe::/48', prefix_length: 64 });
  const isEditPoolModalOpen = ref(false);
  const editingPoolId = ref('');
  const editPoolForm = ref({ name: '', prefix: '', prefix_length: 64 });

  type WebFigListResponse = WebFigDynamic[] | { items?: WebFigDynamic[] };
  function extractListItems(data: WebFigListResponse | undefined): WebFigDynamic[] {
    if (Array.isArray(data)) return data;
    return data?.items || [];
  }

  async function loadData(forceRefresh = false) {
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const query = forceRefresh ? '?refresh=true' : '';
      if (activeTab.value === 'addresses') {
        const res = await http.get<WebFigListResponse>(
          `/api/v1/routers/${routerId.value}/webfig/ipv6/addresses${query}`,
        );
        ipv6Addresses.value = extractListItems(res.data);
      } else if (activeTab.value === 'dhcp-client') {
        const res = await http.get<WebFigListResponse>(
          `/api/v1/routers/${routerId.value}/webfig/ipv6/dhcp-clients${query}`,
        );
        dhcpv6Clients.value = extractListItems(res.data);
      } else if (activeTab.value === 'dhcp-server') {
        const res = await http.get<WebFigListResponse>(
          `/api/v1/routers/${routerId.value}/webfig/ipv6/dhcp-servers${query}`,
        );
        dhcpv6Servers.value = extractListItems(res.data);
      } else if (activeTab.value === 'pools') {
        const res = await http.get<WebFigListResponse>(
          `/api/v1/routers/${routerId.value}/webfig/ipv6/pools${query}`,
        );
        ipv6Pools.value = extractListItems(res.data);
      } else if (activeTab.value === 'ndp') {
        const resNeigh = await http.get<WebFigListResponse>(
          `/api/v1/routers/${routerId.value}/webfig/ipv6/neighbors${query}`,
        );
        ipv6Neighbors.value = extractListItems(resNeigh.data);
        const resNd = await http.get<WebFigListResponse>(
          `/api/v1/routers/${routerId.value}/webfig/ipv6/nd${query}`,
        );
        ndSettings.value = extractListItems(resNd.data);
      }
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ipv6.err_load');
    } finally {
      isLoading.value = false;
    }
  }

  function setTab(tab: Ipv6Tab) {
    activeTab.value = tab;
    loadData();
  }

  function goToFirewall() {
    router.push(`/routers/${routerId.value}/webfig/firewall?proto=ipv6`);
  }

  // --- Operaciones Direcciones IPv6 ---
  async function handleCreateAddress() {
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/ipv6/addresses`,
        newAddress.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res?.data as { detail?: string } | undefined)?.detail || t(MC_APPROVAL_KEY)
        : t('webfig.ipv6.msg_addr_created', {
            addr: newAddress.value.address,
            iface: newAddress.value.interface,
          });
      isAddressModalOpen.value = false;
      newAddress.value = {
        address: '',
        interface: 'ether2',
        advertise: true,
        eui_64: false,
        comment: '',
        disabled: false,
      };
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ipv6.err_create_addr');
    }
  }

  function handleDeleteAddress(item: WebFigDynamic) {
    pendingConfirm.value = {
      message: t('webfig.ipv6.confirm_delete_addr', { addr: String(item.address || '') }),
      execute: async () => {
        try {
          const res = await http.delete(
            `/api/v1/routers/${routerId.value}/webfig/ipv6/addresses/${encodeURIComponent(String(item.id || item['.id'] || ''))}`,
          );
          const intercepted = webFigStore.handleMutationResponse(res, 60);
          actionMessage.value = intercepted
            ? (res?.data as { detail?: string } | undefined)?.detail || t(MC_APPROVAL_KEY)
            : t('webfig.ipv6.msg_addr_deleted', { addr: String(item.address || '') });
          loadData();
        } catch (rawErr: unknown) {
          const err = rawErr as {
            detail?: string;
            message?: string;
            status?: number;
            response?: { status?: number; data?: { detail?: string; message?: string } };
          };
          errorMessage.value = err?.detail || err?.message || t('webfig.ipv6.err_delete_addr');
        }
      },
    };
  }

  // --- Operaciones DHCPv6 Client & PD ---
  async function handleCreateDhcpClient() {
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/ipv6/dhcp-clients`,
        newClient.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res?.data as { detail?: string } | undefined)?.detail || t(MC_APPROVAL_KEY)
        : t('webfig.ipv6.msg_client_created', { iface: newClient.value.interface });
      isClientModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ipv6.err_create_client');
    }
  }

  function handleDeleteDhcpClient(item: WebFigDynamic) {
    pendingConfirm.value = {
      message: t('webfig.ipv6.confirm_delete_client', { iface: String(item.interface || '') }),
      execute: async () => {
        try {
          const res = await http.delete(
            `/api/v1/routers/${routerId.value}/webfig/ipv6/dhcp-clients/${encodeURIComponent(String(item.id || item['.id'] || ''))}`,
          );
          const intercepted = webFigStore.handleMutationResponse(res, 60);
          actionMessage.value = intercepted
            ? (res?.data as { detail?: string } | undefined)?.detail || t(MC_APPROVAL_KEY)
            : t('webfig.ipv6.msg_client_deleted');
          loadData();
        } catch (rawErr: unknown) {
          const err = rawErr as {
            detail?: string;
            message?: string;
            status?: number;
            response?: { status?: number; data?: { detail?: string; message?: string } };
          };
          errorMessage.value = err?.detail || err?.message || t('webfig.ipv6.err_delete_client');
        }
      },
    };
  }

  // --- Operaciones DHCPv6 Server ---
  async function handleCreateDhcpServer() {
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/ipv6/dhcp-servers`,
        newServer.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res?.data as { detail?: string } | undefined)?.detail || t(MC_APPROVAL_KEY)
        : t('webfig.ipv6.msg_server_created', {
            name: newServer.value.name,
            iface: newServer.value.interface,
          });
      isServerModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ipv6.err_create_server');
    }
  }

  function handleDeleteDhcpServer(item: WebFigDynamic) {
    pendingConfirm.value = {
      message: t('webfig.ipv6.confirm_delete_server', { name: String(item.name || '') }),
      execute: async () => {
        try {
          const res = await http.delete(
            `/api/v1/routers/${routerId.value}/webfig/ipv6/dhcp-servers/${encodeURIComponent(String(item.id || item['.id'] || ''))}`,
          );
          const intercepted = webFigStore.handleMutationResponse(res, 60);
          actionMessage.value = intercepted
            ? (res?.data as { detail?: string } | undefined)?.detail || t(MC_APPROVAL_KEY)
            : t('webfig.ipv6.msg_server_deleted');
          loadData();
        } catch (rawErr: unknown) {
          const err = rawErr as {
            detail?: string;
            message?: string;
            status?: number;
            response?: { status?: number; data?: { detail?: string; message?: string } };
          };
          errorMessage.value = err?.detail || err?.message || t('webfig.ipv6.err_delete_server');
        }
      },
    };
  }

  // --- Operaciones Pools IPv6 ---
  async function handleCreatePool() {
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/ipv6/pools`,
        newPool.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res?.data as { detail?: string } | undefined)?.detail || t(MC_APPROVAL_KEY)
        : t('webfig.ipv6.msg_pool_created', { name: newPool.value.name });
      isPoolModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ipv6.err_create_pool');
    }
  }

  function handleDeletePool(item: WebFigDynamic) {
    pendingConfirm.value = {
      message: t('webfig.ipv6.confirm_delete_pool', { name: String(item.name || '') }),
      execute: async () => {
        try {
          const res = await http.delete(
            `/api/v1/routers/${routerId.value}/webfig/ipv6/pools/${encodeURIComponent(String(item.id || item['.id'] || ''))}`,
          );
          const intercepted = webFigStore.handleMutationResponse(res, 60);
          actionMessage.value = intercepted
            ? (res?.data as { detail?: string } | undefined)?.detail || t(MC_APPROVAL_KEY)
            : t('webfig.ipv6.msg_pool_deleted');
          loadData();
        } catch (rawErr: unknown) {
          const err = rawErr as {
            detail?: string;
            message?: string;
            status?: number;
            response?: { status?: number; data?: { detail?: string; message?: string } };
          };
          errorMessage.value = err?.detail || err?.message || t('webfig.ipv6.err_delete_pool');
        }
      },
    };
  }

  function openEditAddressModal(addr: WebFigDynamic) {
    editingAddressId.value = String(addr.id || addr['.id'] || '');
    editAddressForm.value = {
      address: String(addr.address || ''),
      interface: String(addr.interface || 'ether2'),
      advertise: addr.advertise === 'true' || addr.advertise === true || addr.advertise === 'yes',
      eui_64: addr['eui-64'] === 'true' || addr['eui-64'] === true || addr.eui_64 === true,
      comment: String(addr.comment || ''),
      disabled: addr.disabled === 'true' || addr.disabled === true,
    };
    isEditAddressModalOpen.value = true;
  }

  async function handleUpdateAddress() {
    if (!editingAddressId.value) return;
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/ipv6/addresses/${encodeURIComponent(editingAddressId.value)}`,
        editAddressForm.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res?.data as { detail?: string } | undefined)?.detail || t(MC_APPROVAL_KEY)
        : t('webfig.ipv6.msg_addr_updated', { addr: editAddressForm.value.address });
      isEditAddressModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ipv6.err_update_addr');
    }
  }

  function openEditDhcpClientModal(cli: WebFigDynamic) {
    editingClientId.value = String(cli.id || cli['.id'] || '');
    const addDef = cli['add-default-route'] ?? cli.add_default_route;
    editClientForm.value = {
      interface: String(cli.interface || ''),
      request: String(cli.request || 'prefix'),
      pool_name: String(cli['pool-name'] || cli.pool_name || ''),
      pool_prefix_length: Number(cli['pool-prefix-length'] || cli.pool_prefix_length || 64),
      add_default_route: addDef !== 'no' && addDef !== false,
      disabled: cli.disabled === 'true' || cli.disabled === true,
      comment: String(cli.comment || ''),
    };
    isEditClientModalOpen.value = true;
  }

  async function handleUpdateDhcpClient() {
    if (!editingClientId.value) return;
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/ipv6/dhcp-clients/${encodeURIComponent(editingClientId.value)}`,
        editClientForm.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res?.data as { detail?: string } | undefined)?.detail || t(MC_APPROVAL_KEY)
        : t('webfig.ipv6.msg_client_updated', { iface: editClientForm.value.interface });
      isEditClientModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ipv6.err_update_client');
    }
  }

  function openEditDhcpServerModal(srv: WebFigDynamic) {
    editingServerId.value = String(srv.id || srv['.id'] || '');
    editServerForm.value = {
      name: String(srv.name || ''),
      interface: String(srv.interface || ''),
      address_pool: String(srv['address-pool'] || srv.address_pool || ''),
      lease_time: String(srv['lease-time'] || srv.lease_time || '24h'),
      disabled: srv.disabled === 'true' || srv.disabled === true,
    };
    isEditServerModalOpen.value = true;
  }

  async function handleUpdateDhcpServer() {
    if (!editingServerId.value) return;
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/ipv6/dhcp-servers/${encodeURIComponent(editingServerId.value)}`,
        editServerForm.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res?.data as { detail?: string } | undefined)?.detail || t(MC_APPROVAL_KEY)
        : t('webfig.ipv6.msg_server_updated', { name: editServerForm.value.name });
      isEditServerModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ipv6.err_update_server');
    }
  }

  function openEditPoolModal(pool: WebFigDynamic) {
    editingPoolId.value = String(pool.id || pool['.id'] || '');
    editPoolForm.value = {
      name: String(pool.name || ''),
      prefix: String(pool.prefix || ''),
      prefix_length: Number(pool['prefix-length'] || pool.prefix_length || 64),
    };
    isEditPoolModalOpen.value = true;
  }

  async function handleUpdatePool() {
    if (!editingPoolId.value) return;
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/ipv6/pools/${encodeURIComponent(editingPoolId.value)}`,
        editPoolForm.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res?.data as { detail?: string } | undefined)?.detail || t(MC_APPROVAL_KEY)
        : t('webfig.ipv6.msg_pool_updated', { name: editPoolForm.value.name });
      isEditPoolModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ipv6.err_update_pool');
    }
  }

  let isRefreshBound = false;

  const handleWebFigRefresh = (ev: Event) => {
    const detail = (ev as CustomEvent)?.detail;
    loadData(Boolean(detail?.forceRefresh ?? true));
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
    loadData();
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
  <div class="webfig-ipv6-view">
    <header class="view-header">
      <div class="header-titles">
        <h2 class="view-title">🌐 {{ t('webfig.ipv6.title') }}</h2>
        <p class="view-subtitle">
          {{ t('webfig.ipv6.subtitle') }}
        </p>
      </div>

      <div class="header-actions">
        <button
          v-if="activeTab === 'addresses'"
          type="button"
          class="btn-tactical btn-cyan"
          @click="isAddressModalOpen = true"
        >
          {{ t('webfig.ipv6.btn_assign_addr') }}
        </button>

        <button
          v-else-if="activeTab === 'dhcp-client'"
          type="button"
          class="btn-tactical btn-cyan"
          @click="isClientModalOpen = true"
        >
          {{ t('webfig.ipv6.btn_request_pd') }}
        </button>

        <button
          v-else-if="activeTab === 'dhcp-server'"
          type="button"
          class="btn-tactical btn-cyan"
          @click="isServerModalOpen = true"
        >
          {{ t('webfig.ipv6.btn_create_server') }}
        </button>

        <button
          v-else-if="activeTab === 'pools'"
          type="button"
          class="btn-tactical btn-cyan"
          @click="isPoolModalOpen = true"
        >
          {{ t('webfig.ipv6.btn_create_pool') }}
        </button>

        <button type="button" class="btn-tactical btn-outline" @click="goToFirewall">
          🛡️ {{ t('webfig.ipv6.btn_fw_v6') }}
        </button>

        <button
          id="btn-webfig-refresh"
          type="button"
          class="btn-tactical btn-outline font-tabular"
          :disabled="isLoading"
          :aria-label="t('webfig.ipv6.aria_refresh')"
          @click="loadData(true)"
        >
          {{ isLoading ? `🔄 ${t('webfig.ipv6.refreshing')}` : `🔄 ${t('common.refresh')}` }}
        </button>
      </div>
    </header>

    <!-- Alertas -->
    <div v-if="actionMessage" class="alert-box alert-success" role="status">
      <span>✔ {{ actionMessage }}</span>
    </div>
    <div v-if="errorMessage" class="alert-box alert-danger" role="alert">
      <span>⚠ {{ errorMessage }}</span>
    </div>

    <!-- Navegación de Pestañas Principales -->
    <nav class="nav-tabs" :aria-label="t('webfig.ipv6.tabs_aria')">
      <button
        type="button"
        class="tab-btn"
        :class="{ 'tab-btn--active': activeTab === 'addresses' }"
        @click="setTab('addresses')"
      >
        {{ t('webfig.ipv6.tab_addresses') }}
      </button>
      <button
        type="button"
        class="tab-btn"
        :class="{ 'tab-btn--active': activeTab === 'dhcp-client' }"
        @click="setTab('dhcp-client')"
      >
        {{ t('webfig.ipv6.tab_dhcp_client') }}
      </button>
      <button
        type="button"
        class="tab-btn"
        :class="{ 'tab-btn--active': activeTab === 'dhcp-server' }"
        @click="setTab('dhcp-server')"
      >
        {{ t('webfig.ipv6.tab_dhcp_server') }}
      </button>
      <button
        type="button"
        class="tab-btn"
        :class="{ 'tab-btn--active': activeTab === 'pools' }"
        @click="setTab('pools')"
      >
        {{ t('webfig.ipv6.tab_pools') }}
      </button>
      <button
        type="button"
        class="tab-btn"
        :class="{ 'tab-btn--active': activeTab === 'ndp' }"
        @click="setTab('ndp')"
      >
        {{ t('webfig.ipv6.tab_ndp') }}
      </button>
    </nav>

    <!-- TAB 1: DIRECCIONES IPv6 -->
    <section v-if="activeTab === 'addresses'" class="tab-panel">
      <div class="table-container">
        <table class="tactical-table">
          <thead>
            <tr>
              <th scope="col">{{ t('webfig.ipv6.th_addr_prefix') }}</th>
              <th scope="col">{{ t('webfig.ipv6.th_iface') }}</th>
              <th scope="col">{{ t('webfig.ipv6.th_advertise') }}</th>
              <th scope="col">EUI-64</th>
              <th scope="col">{{ t('webfig.ipv6.th_comment') }}</th>
              <th scope="col">{{ t('common.status') }}</th>
              <th class="actions-col" scope="col">{{ t('common.actions') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="ipv6Addresses.length === 0">
              <td colspan="7" class="empty-cell">{{ t('webfig.ipv6.empty_addresses') }}</td>
            </tr>
            <tr v-for="addr in ipv6Addresses" :key="String(addr.id || addr['.id'] || '')">
              <td class="font-mono font-bold text-cyan">{{ addr.address }}</td>
              <td>
                <span class="badge-interface">{{ addr.interface }}</span>
              </td>
              <td>
                <span
                  class="badge-status"
                  :class="
                    addr.advertise === 'true' || addr.advertise === true
                      ? 'badge-static'
                      : 'badge-dynamic'
                  "
                >
                  {{
                    addr.advertise === 'true' || addr.advertise === true
                      ? t('webfig.ipv6.val_yes')
                      : t('common.no')
                  }}
                </span>
              </td>
              <td>
                {{
                  addr['eui-64'] === 'true' || addr['eui-64'] === true
                    ? t('webfig.ipv6.val_yes')
                    : t('common.no')
                }}
              </td>
              <td class="text-muted">{{ addr.comment || '—' }}</td>
              <td>
                <span
                  :class="
                    addr.disabled === 'true' || addr.disabled === true ? 'status-down' : 'status-up'
                  "
                >
                  {{
                    addr.disabled === 'true' || addr.disabled === true
                      ? t('webfig.ipv6.status_disabled_f')
                      : t('webfig.ipv6.status_active_f')
                  }}
                </span>
              </td>
              <td class="actions-col">
                <button
                  type="button"
                  class="btn-icon btn-cyan"
                  :title="t('webfig.ipv6.act_edit_addr')"
                  @click="openEditAddressModal(addr)"
                >
                  ✏️
                </button>
                <button
                  type="button"
                  class="btn-icon btn-danger"
                  :title="t('webfig.ipv6.act_delete_addr')"
                  @click="handleDeleteAddress(addr)"
                >
                  🗑
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- TAB 2: DHCPv6 CLIENT & PREFIX DELEGATION -->
    <section v-else-if="activeTab === 'dhcp-client'" class="tab-panel">
      <div class="table-container">
        <table class="tactical-table">
          <thead>
            <tr>
              <th scope="col">{{ t('webfig.ipv6.th_wan_iface') }}</th>
              <th scope="col">{{ t('webfig.ipv6.th_request') }}</th>
              <th scope="col">{{ t('webfig.ipv6.th_target_pool') }}</th>
              <th scope="col">{{ t('webfig.ipv6.th_delegated_len') }}</th>
              <th scope="col">{{ t('webfig.ipv6.th_received_prefix') }}</th>
              <th scope="col">{{ t('common.status') }}</th>
              <th class="actions-col" scope="col">{{ t('common.actions') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="dhcpv6Clients.length === 0">
              <td colspan="7" class="empty-cell">{{ t('webfig.ipv6.empty_clients') }}</td>
            </tr>
            <tr v-for="cli in dhcpv6Clients" :key="String(cli.id || cli['.id'] || '')">
              <td class="font-bold">
                <span class="badge-interface">{{ cli.interface }}</span>
              </td>
              <td>{{ cli.request || 'prefix' }}</td>
              <td class="font-mono text-cyan">{{ cli['pool-name'] || cli.pool_name || '—' }}</td>
              <td class="font-mono">
                /{{ cli['pool-prefix-length'] || cli.pool_prefix_length || 64 }}
              </td>
              <td class="font-mono font-bold text-cyan">
                {{ cli.prefix || t('webfig.ipv6.searching') }}
              </td>
              <td>
                <span
                  class="badge-status"
                  :class="cli.status === 'bound' ? 'badge-static' : 'badge-dynamic'"
                >
                  {{ cli.status || 'searching' }}
                </span>
              </td>
              <td class="actions-col">
                <button
                  type="button"
                  class="btn-icon btn-cyan"
                  :title="t('webfig.ipv6.act_edit_client')"
                  @click="openEditDhcpClientModal(cli)"
                >
                  ✏️
                </button>
                <button
                  type="button"
                  class="btn-icon btn-danger"
                  :title="t('webfig.ipv6.act_delete_client')"
                  @click="handleDeleteDhcpClient(cli)"
                >
                  🗑
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- TAB 3: DHCPv6 SERVER -->
    <section v-else-if="activeTab === 'dhcp-server'" class="tab-panel">
      <div class="table-container">
        <table class="tactical-table">
          <thead>
            <tr>
              <th scope="col">{{ t('webfig.ipv6.th_server_name') }}</th>
              <th scope="col">{{ t('webfig.ipv6.th_iface') }}</th>
              <th scope="col">{{ t('webfig.ipv6.th_delegable_pool') }}</th>
              <th scope="col">{{ t('webfig.ipv6.th_lease_time') }}</th>
              <th scope="col">{{ t('common.status') }}</th>
              <th class="actions-col" scope="col">{{ t('common.actions') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="dhcpv6Servers.length === 0">
              <td colspan="6" class="empty-cell">{{ t('webfig.ipv6.empty_servers') }}</td>
            </tr>
            <tr v-for="srv in dhcpv6Servers" :key="String(srv.id || srv['.id'] || '')">
              <td class="font-bold text-cyan">{{ srv.name }}</td>
              <td>
                <span class="badge-interface">{{ srv.interface }}</span>
              </td>
              <td class="font-mono">{{ srv['address-pool'] || srv.address_pool }}</td>
              <td class="font-mono">{{ srv['lease-time'] || srv.lease_time }}</td>
              <td>
                <span
                  :class="
                    srv.disabled === 'true' || srv.disabled === true ? 'status-down' : 'status-up'
                  "
                >
                  {{
                    srv.disabled === 'true' || srv.disabled === true
                      ? t('common.disabled')
                      : t('webfig.ipv6.status_active_m')
                  }}
                </span>
              </td>
              <td class="actions-col">
                <button
                  type="button"
                  class="btn-icon btn-cyan"
                  :title="t('webfig.ipv6.act_edit_server')"
                  @click="openEditDhcpServerModal(srv)"
                >
                  ✏️
                </button>
                <button
                  type="button"
                  class="btn-icon btn-danger"
                  :title="t('webfig.ipv6.act_delete_server')"
                  @click="handleDeleteDhcpServer(srv)"
                >
                  🗑
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- TAB 4: POOLS IPv6 -->
    <section v-else-if="activeTab === 'pools'" class="tab-panel">
      <div class="table-container">
        <table class="tactical-table">
          <thead>
            <tr>
              <th scope="col">{{ t('webfig.ipv6.th_pool_name') }}</th>
              <th scope="col">{{ t('webfig.ipv6.th_base_prefix') }}</th>
              <th scope="col">{{ t('webfig.ipv6.th_client_prefix_len') }}</th>
              <th class="actions-col" scope="col">{{ t('common.actions') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="ipv6Pools.length === 0">
              <td colspan="4" class="empty-cell">{{ t('webfig.ipv6.empty_pools') }}</td>
            </tr>
            <tr v-for="pool in ipv6Pools" :key="String(pool.id || pool['.id'] || '')">
              <td class="font-bold text-cyan">{{ pool.name }}</td>
              <td class="font-mono">{{ pool.prefix }}</td>
              <td class="font-mono">/{{ pool['prefix-length'] || pool.prefix_length || 64 }}</td>
              <td class="actions-col">
                <button
                  type="button"
                  class="btn-icon btn-cyan"
                  :title="t('webfig.ipv6.act_edit_pool')"
                  @click="openEditPoolModal(pool)"
                >
                  ✏️
                </button>
                <button
                  type="button"
                  class="btn-icon btn-danger"
                  :title="t('webfig.ipv6.act_delete_pool')"
                  @click="handleDeletePool(pool)"
                >
                  🗑
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- TAB 5: VECINOS NDP -->
    <section v-else-if="activeTab === 'ndp'" class="tab-panel">
      <div class="table-container">
        <h2 class="section-title">{{ t('webfig.ipv6.ndp_title') }}</h2>
        <table class="tactical-table">
          <thead>
            <tr>
              <th scope="col">{{ t('webfig.ipv6.th_ipv6_addr') }}</th>
              <th scope="col">{{ t('webfig.ipv6.th_phys_mac') }}</th>
              <th scope="col">{{ t('webfig.ipv6.th_iface') }}</th>
              <th scope="col">{{ t('webfig.ipv6.th_state_type') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="ipv6Neighbors.length === 0">
              <td colspan="4" class="empty-cell">{{ t('webfig.ipv6.empty_ndp') }}</td>
            </tr>
            <tr v-for="neigh in ipv6Neighbors" :key="String(neigh.id || neigh['.id'] || '')">
              <td class="font-mono font-bold text-cyan">{{ neigh.address }}</td>
              <td class="font-mono">{{ neigh['mac-address'] || neigh.mac_address || '—' }}</td>
              <td>
                <span class="badge-interface">{{ neigh.interface }}</span>
              </td>
              <td>
                <span class="badge-status badge-static">{{ neigh.status || 'reachable' }}</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- MODAL: ASIGNAR DIRECCIÓN IPv6 -->
    <div v-if="isAddressModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.ipv6.modal_assign_addr_title') }}</h2>
        <form @submit.prevent="handleCreateAddress">
          <div class="form-group">
            <label for="v6-addr">{{ t('webfig.ipv6.lbl_v6_addr_prefix') }}</label>
            <input
              id="v6-addr"
              v-model="newAddress.address"
              type="text"
              class="form-input font-mono"
              placeholder="2001:db8:acad::1/64"
              required
            />
          </div>
          <div class="form-group">
            <label for="v6-iface">{{ t('webfig.ipv6.th_iface') }}</label>
            <input
              id="v6-iface"
              v-model="newAddress.interface"
              type="text"
              class="form-input"
              required
            />
          </div>
          <div class="form-group">
            <label class="checkbox-label">
              <input v-model="newAddress.advertise" type="checkbox" />
              {{ t('webfig.ipv6.lbl_advertise_slaac') }}
            </label>
          </div>
          <div class="form-group">
            <label class="checkbox-label">
              <input v-model="newAddress.eui_64" type="checkbox" />
              {{ t('webfig.ipv6.lbl_eui64') }}
            </label>
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-tactical btn-outline"
              @click="isAddressModalOpen = false"
            >
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-tactical btn-cyan">
              {{ t('webfig.ipv6.btn_save_safemode') }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: CLIENTE DHCPv6 (PD) -->
    <div v-if="isClientModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.ipv6.modal_new_client_title') }}</h2>
        <form @submit.prevent="handleCreateDhcpClient">
          <div class="form-group">
            <label for="v6-cli-iface">{{ t('webfig.ipv6.lbl_cli_wan_iface') }}</label>
            <input
              id="v6-cli-iface"
              v-model="newClient.interface"
              type="text"
              class="form-input"
              placeholder="ether1"
              required
            />
          </div>
          <div class="form-group">
            <label for="v6-cli-pool">{{ t('webfig.ipv6.lbl_cli_pool') }}</label>
            <input
              id="v6-cli-pool"
              v-model="newClient.pool_name"
              type="text"
              class="form-input"
              placeholder="pool-v6-delegated"
              required
            />
          </div>
          <div class="form-group">
            <label for="v6-cli-len">{{ t('webfig.ipv6.lbl_cli_len') }}</label>
            <input
              id="v6-cli-len"
              v-model="newClient.pool_prefix_length"
              type="number"
              class="form-input"
              min="48"
              max="64"
              required
            />
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-tactical btn-outline"
              @click="isClientModalOpen = false"
            >
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-tactical btn-cyan">
              {{ t('webfig.ipv6.btn_request_prefix') }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: SERVIDOR DHCPv6 -->
    <div v-if="isServerModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.ipv6.modal_new_server_title') }}</h2>
        <form @submit.prevent="handleCreateDhcpServer">
          <div class="form-group">
            <label for="v6-srv-name">{{ t('webfig.ipv6.th_server_name') }}</label>
            <input
              id="v6-srv-name"
              v-model="newServer.name"
              type="text"
              class="form-input"
              required
            />
          </div>
          <div class="form-group">
            <label for="v6-srv-iface">{{ t('webfig.ipv6.lbl_srv_lan_iface') }}</label>
            <input
              id="v6-srv-iface"
              v-model="newServer.interface"
              type="text"
              class="form-input"
              placeholder="bridge1"
              required
            />
          </div>
          <div class="form-group">
            <label for="v6-srv-pool">{{ t('webfig.ipv6.lbl_srv_pool') }}</label>
            <input
              id="v6-srv-pool"
              v-model="newServer.address_pool"
              type="text"
              class="form-input"
              placeholder="pool-v6-delegated"
              required
            />
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-tactical btn-outline"
              @click="isServerModalOpen = false"
            >
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-tactical btn-cyan">
              {{ t('webfig.ipv6.btn_create_srv') }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: POOL IPv6 -->
    <div v-if="isPoolModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.ipv6.modal_new_pool_title') }}</h2>
        <form @submit.prevent="handleCreatePool">
          <div class="form-group">
            <label for="v6-p-name">{{ t('webfig.ipv6.th_pool_name') }}</label>
            <input id="v6-p-name" v-model="newPool.name" type="text" class="form-input" required />
          </div>
          <div class="form-group">
            <label for="v6-p-prefix">{{ t('webfig.ipv6.th_base_prefix') }}</label>
            <input
              id="v6-p-prefix"
              v-model="newPool.prefix"
              type="text"
              class="form-input font-mono"
              placeholder="2001:db8:cafe::/48"
              required
            />
          </div>
          <div class="form-group">
            <label for="v6-p-len">{{ t('webfig.ipv6.lbl_pool_delegation_len') }}</label>
            <input
              id="v6-p-len"
              v-model="newPool.prefix_length"
              type="number"
              class="form-input"
              min="48"
              max="64"
              required
            />
          </div>
          <div class="modal-actions">
            <button type="button" class="btn-tactical btn-outline" @click="isPoolModalOpen = false">
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-tactical btn-cyan">
              {{ t('webfig.ipv6.btn_create_pool_submit') }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: EDITAR DIRECCIÓN IPv6 -->
    <div v-if="isEditAddressModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.ipv6.modal_edit_addr_title') }}</h2>
        <form @submit.prevent="handleUpdateAddress">
          <div class="form-group">
            <label for="edit-v6-addr">{{ t('webfig.ipv6.lbl_v6_addr_prefix') }}</label>
            <input
              id="edit-v6-addr"
              v-model="editAddressForm.address"
              type="text"
              class="form-input font-mono"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-v6-iface">{{ t('webfig.ipv6.th_iface') }}</label>
            <input
              id="edit-v6-iface"
              v-model="editAddressForm.interface"
              type="text"
              class="form-input"
              required
            />
          </div>
          <div class="form-group">
            <label class="checkbox-label">
              <input v-model="editAddressForm.advertise" type="checkbox" />
              {{ t('webfig.ipv6.lbl_edit_slaac') }}
            </label>
          </div>
          <div class="form-group">
            <label for="edit-v6-comment">{{ t('webfig.ipv6.th_comment') }}</label>
            <input
              id="edit-v6-comment"
              v-model="editAddressForm.comment"
              type="text"
              class="form-input"
            />
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-tactical btn-outline"
              @click="isEditAddressModalOpen = false"
            >
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-tactical btn-cyan">
              {{ t('common.save_changes') }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: EDITAR CLIENTE DHCPv6 -->
    <div v-if="isEditClientModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.ipv6.modal_edit_client_title') }}</h2>
        <form @submit.prevent="handleUpdateDhcpClient">
          <div class="form-group">
            <label for="edit-v6-cli-iface">{{ t('webfig.ipv6.th_wan_iface') }}</label>
            <input
              id="edit-v6-cli-iface"
              v-model="editClientForm.interface"
              type="text"
              class="form-input"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-v6-cli-pool">{{ t('webfig.ipv6.lbl_edit_cli_pool') }}</label>
            <input
              id="edit-v6-cli-pool"
              v-model="editClientForm.pool_name"
              type="text"
              class="form-input"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-v6-cli-len">{{ t('webfig.ipv6.lbl_edit_cli_len') }}</label>
            <input
              id="edit-v6-cli-len"
              v-model.number="editClientForm.pool_prefix_length"
              type="number"
              class="form-input"
              min="48"
              max="64"
              required
            />
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-tactical btn-outline"
              @click="isEditClientModalOpen = false"
            >
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-tactical btn-cyan">
              {{ t('common.save_changes') }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: EDITAR SERVIDOR DHCPv6 -->
    <div v-if="isEditServerModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.ipv6.modal_edit_server_title') }}</h2>
        <form @submit.prevent="handleUpdateDhcpServer">
          <div class="form-group">
            <label for="edit-v6-srv-name">{{ t('webfig.ipv6.th_server_name') }}</label>
            <input
              id="edit-v6-srv-name"
              v-model="editServerForm.name"
              type="text"
              class="form-input"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-v6-srv-iface">{{ t('webfig.ipv6.th_iface') }}</label>
            <input
              id="edit-v6-srv-iface"
              v-model="editServerForm.interface"
              type="text"
              class="form-input"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-v6-srv-pool">{{ t('webfig.ipv6.lbl_srv_pool') }}</label>
            <input
              id="edit-v6-srv-pool"
              v-model="editServerForm.address_pool"
              type="text"
              class="form-input"
              required
            />
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-tactical btn-outline"
              @click="isEditServerModalOpen = false"
            >
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-tactical btn-cyan">
              {{ t('common.save_changes') }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: EDITAR POOL IPv6 -->
    <div v-if="isEditPoolModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.ipv6.modal_edit_pool_title') }}</h2>
        <form @submit.prevent="handleUpdatePool">
          <div class="form-group">
            <label for="edit-v6-p-name">{{ t('webfig.ipv6.th_pool_name') }}</label>
            <input
              id="edit-v6-p-name"
              v-model="editPoolForm.name"
              type="text"
              class="form-input"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-v6-p-prefix">{{ t('webfig.ipv6.th_base_prefix') }}</label>
            <input
              id="edit-v6-p-prefix"
              v-model="editPoolForm.prefix"
              type="text"
              class="form-input font-mono"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-v6-p-len">{{ t('webfig.ipv6.lbl_edit_pool_len') }}</label>
            <input
              id="edit-v6-p-len"
              v-model.number="editPoolForm.prefix_length"
              type="number"
              class="form-input"
              min="48"
              max="64"
              required
            />
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-tactical btn-outline"
              @click="isEditPoolModalOpen = false"
            >
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-tactical btn-cyan">
              {{ t('common.save_changes') }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <RgConfirmModal
      :is-open="Boolean(pendingConfirm)"
      :title="t('common.confirm', 'Confirmar')"
      :message="pendingConfirm?.message || ''"
      variant="danger"
      :is-busy="isConfirmBusy"
      @confirm="runConfirmedAction"
      @cancel="pendingConfirm = null"
    />
  </div>
</template>

<style scoped>
  .webfig-ipv6-view {
    display: flex;
    flex-direction: column;
    gap: 1.25rem;
    padding: 1.5rem;
    background-color: var(--color-bg-primary, #0f172a);
    color: var(--color-text-primary, #f8fafc);
    min-height: calc(100vh - 4rem);
  }

  .view-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 1rem;
  }

  .view-title {
    font-size: 1.4rem;
    font-weight: 700;
    color: var(--color-cyan-400, #38bdf8);
    margin: 0;
  }

  .view-subtitle {
    font-size: 0.85rem;
    color: var(--color-text-secondary, #94a3b8);
    margin-top: 0.25rem;
  }

  .header-actions {
    display: flex;
    gap: 0.5rem;
  }

  .nav-tabs {
    display: flex;
    gap: 0.5rem;
    border-bottom: 1px solid var(--color-border, #334155);
    padding-bottom: 0.25rem;
    overflow-x: auto;
  }

  .tab-btn {
    background: none;
    border: none;
    color: var(--color-text-secondary, #94a3b8);
    font-weight: 600;
    padding: 0.6rem 1rem;
    cursor: pointer;
    border-radius: 6px 6px 0 0;
    transition: all 0.2s ease;
  }

  .tab-btn:hover {
    color: var(--color-text-primary, #f8fafc);
    background-color: rgba(255, 255, 255, 0.05);
  }

  .tab-btn--active {
    color: var(--color-cyan-400, #38bdf8);
    border-bottom: 2px solid var(--color-cyan-400, #38bdf8);
    background-color: rgba(56, 189, 248, 0.1);
  }

  .table-container {
    background: var(--color-bg-secondary, #1e293b);
    border: 1px solid var(--color-border, #334155);
    border-radius: 8px;
    overflow-x: auto;
    padding: 1rem;
  }

  .section-title {
    font-size: 1rem;
    color: #38bdf8;
    margin-top: 0;
    margin-bottom: 1rem;
  }

  .tactical-table {
    width: 100%;
    border-collapse: collapse;
    font-size: 0.85rem;
    text-align: left;
  }

  .tactical-table th {
    background-color: rgba(15, 23, 42, 0.8);
    color: #94a3b8;
    padding: 0.75rem 1rem;
    font-weight: 600;
    border-bottom: 1px solid #334155;
  }

  .tactical-table td {
    padding: 0.65rem 1rem;
    border-bottom: 1px solid #1e293b;
  }

  .tactical-table tr:hover {
    background-color: rgba(255, 255, 255, 0.02);
  }

  .empty-cell {
    text-align: center;
    padding: 2rem;
    color: #64748b;
  }

  .actions-col {
    text-align: right;
    white-space: nowrap;
  }

  .btn-tactical {
    font-size: 0.85rem;
    font-weight: 600;
    padding: 0.5rem 1rem;
    border-radius: 6px;
    cursor: pointer;
    border: none;
    transition: opacity 0.2s;
  }

  .btn-cyan {
    background-color: #0284c7;
    color: #ffffff;
  }

  .btn-outline {
    background: rgba(15, 23, 42, 0.75);
    border: 1px solid #475569;
    color: #f8fafc;
    transition: all 0.15s ease;
  }

  .btn-outline:hover {
    border-color: #22d3ee;
    color: #22d3ee;
    background: rgba(34, 211, 238, 0.12);
  }

  .btn-icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 4px;
    background: rgba(15, 23, 42, 0.75);
    border: 1px solid #334155;
    cursor: pointer;
    padding: 3px 8px;
    font-size: 0.78rem;
    font-weight: 500;
    border-radius: 4px;
    color: #cbd5e1;
    margin-left: 4px;
    transition: all 0.15s ease;
  }

  .btn-icon:hover,
  .btn-icon.btn-cyan:hover {
    border-color: #22d3ee;
    color: #22d3ee;
    background: rgba(34, 211, 238, 0.12);
    box-shadow: 0 0 8px rgba(34, 211, 238, 0.15);
  }

  .btn-icon.btn-cyan {
    background: rgba(15, 23, 42, 0.75);
    border: 1px solid #334155;
    color: #cbd5e1;
  }

  .btn-icon.btn-danger {
    background: rgba(15, 23, 42, 0.75);
    border: 1px solid rgba(239, 68, 68, 0.35);
    color: #fca5a5;
  }

  .btn-icon.btn-danger:hover {
    border-color: #ef4444;
    color: #ef4444;
    background: rgba(239, 68, 68, 0.15);
    box-shadow: 0 0 8px rgba(239, 68, 68, 0.2);
  }

  .badge-interface {
    background: #334155;
    padding: 0.2rem 0.5rem;
    border-radius: 4px;
    font-family: monospace;
    font-size: 0.8rem;
  }

  .badge-status {
    padding: 0.2rem 0.5rem;
    border-radius: 4px;
    font-size: 0.75rem;
    font-weight: 600;
  }

  .badge-static {
    background: rgba(16, 185, 129, 0.2);
    color: #34d399;
  }

  .badge-dynamic {
    background: rgba(56, 189, 248, 0.2);
    color: #38bdf8;
  }

  .status-up {
    color: #34d399;
  }

  .status-down {
    color: #f87171;
  }

  .alert-box {
    padding: 0.75rem 1rem;
    border-radius: 6px;
    font-size: 0.85rem;
  }

  .alert-success {
    background: rgba(16, 185, 129, 0.15);
    border: 1px solid #059669;
    color: #6ee7b7;
  }

  .alert-danger {
    background: rgba(239, 68, 68, 0.15);
    border: 1px solid #dc2626;
    color: #fca5a5;
  }

  /* Modales */
  .modal-backdrop {
    position: fixed;
    top: 0;
    left: 0;
    width: 100%;
    height: 100%;
    background: rgba(0, 0, 0, 0.7);
    display: flex;
    align-items: center;
    justify-content: center;
    z-index: 1000;
  }

  .modal-window {
    background: #1e293b;
    border: 1px solid #38bdf8;
    border-radius: 8px;
    padding: 1.5rem;
    width: 90%;
    max-width: 520px;
    box-shadow: 0 10px 25px rgba(0, 0, 0, 0.5);
  }

  .modal-title {
    margin-top: 0;
    font-size: 1.2rem;
    color: #38bdf8;
  }

  .form-group {
    display: flex;
    flex-direction: column;
    gap: 0.35rem;
    margin-bottom: 1rem;
  }

  .form-group label {
    font-size: 0.8rem;
    color: #94a3b8;
  }

  .form-input {
    background: #0f172a;
    border: 1px solid #334155;
    color: #f8fafc;
    padding: 0.5rem;
    border-radius: 4px;
    font-size: 0.85rem;
  }

  .form-input:focus {
    border-color: #38bdf8;
    outline: none;
  }

  .modal-actions {
    display: flex;
    justify-content: flex-end;
    gap: 0.5rem;
    margin-top: 1.5rem;
  }

  .font-mono {
    font-family: monospace;
  }

  .font-bold {
    font-weight: 700;
  }

  .text-cyan {
    color: #38bdf8;
  }

  .text-muted {
    color: #94a3b8;
  }
</style>
