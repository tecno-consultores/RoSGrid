<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  /* eslint-disable sonarjs/cognitive-complexity */
  import type { WebFigDynamic } from '@/types';
  import { ref, computed, onMounted, onBeforeUnmount, onActivated, onDeactivated } from 'vue';
  import { useRoute, useRouter } from 'vue-router';
  import { http } from '@/api/httpClient';
  import { useWebFigStore } from '@/stores/useWebFigStore';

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
  const newAddress = ref({ address: '', interface: 'ether2', advertise: true, eui_64: false, comment: '', disabled: false });
  const isEditAddressModalOpen = ref(false);
  const editingAddressId = ref('');
  const editAddressForm = ref({ address: '', interface: 'ether2', advertise: true, eui_64: false, comment: '', disabled: false });

  const isClientModalOpen = ref(false);
  const newClient = ref({ interface: 'ether1', request: 'prefix', pool_name: 'pool-v6-delegated', pool_prefix_length: 64, add_default_route: true, comment: '' });
  const isEditClientModalOpen = ref(false);
  const editingClientId = ref('');
  const editClientForm = ref({ interface: 'ether1', request: 'prefix', pool_name: '', pool_prefix_length: 64, add_default_route: true, disabled: false, comment: '' });

  const isServerModalOpen = ref(false);
  const newServer = ref({ name: 'dhcp6-lan', interface: 'bridge1', address_pool: 'pool-v6-delegated', lease_time: '24h', disabled: false });
  const isEditServerModalOpen = ref(false);
  const editingServerId = ref('');
  const editServerForm = ref({ name: '', interface: '', address_pool: '', lease_time: '24h', disabled: false });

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
        const res = await http.get<WebFigListResponse>(`/api/v1/routers/${routerId.value}/webfig/ipv6/addresses${query}`);
        ipv6Addresses.value = extractListItems(res.data);
      } else if (activeTab.value === 'dhcp-client') {
        const res = await http.get<WebFigListResponse>(`/api/v1/routers/${routerId.value}/webfig/ipv6/dhcp-clients${query}`);
        dhcpv6Clients.value = extractListItems(res.data);
      } else if (activeTab.value === 'dhcp-server') {
        const res = await http.get<WebFigListResponse>(`/api/v1/routers/${routerId.value}/webfig/ipv6/dhcp-servers${query}`);
        dhcpv6Servers.value = extractListItems(res.data);
      } else if (activeTab.value === 'pools') {
        const res = await http.get<WebFigListResponse>(`/api/v1/routers/${routerId.value}/webfig/ipv6/pools${query}`);
        ipv6Pools.value = extractListItems(res.data);
      } else if (activeTab.value === 'ndp') {
        const resNeigh = await http.get<WebFigListResponse>(`/api/v1/routers/${routerId.value}/webfig/ipv6/neighbors${query}`);
        ipv6Neighbors.value = extractListItems(resNeigh.data);
        const resNd = await http.get<WebFigListResponse>(`/api/v1/routers/${routerId.value}/webfig/ipv6/nd${query}`);
        ndSettings.value = extractListItems(resNd.data);
      }
    } catch (rawErr: unknown) {
      const err = rawErr as { detail?: string; message?: string; status?: number; response?: { status?: number; data?: { detail?: string; message?: string } } };
      errorMessage.value = err?.detail || err?.message || 'Error al cargar datos IPv6.';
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

  const MC_APPROVAL_MSG = 'Operación enviada a Maker-Checker para aprobación.';

  // --- Operaciones Direcciones IPv6 ---
  async function handleCreateAddress() {
    try {
      const res = await http.post(`/api/v1/routers/${routerId.value}/webfig/ipv6/addresses`, newAddress.value);
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res?.data as { detail?: string } | undefined)?.detail || MC_APPROVAL_MSG
        : `Dirección IPv6 ${newAddress.value.address} asignada a ${newAddress.value.interface}.`;
      isAddressModalOpen.value = false;
      newAddress.value = { address: '', interface: 'ether2', advertise: true, eui_64: false, comment: '', disabled: false };
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as { detail?: string; message?: string; status?: number; response?: { status?: number; data?: { detail?: string; message?: string } } };
      errorMessage.value = err?.detail || err?.message || 'Error al asignar IPv6.';
    }
  }

  async function handleDeleteAddress(item: WebFigDynamic) {
    if (!confirm(`¿Eliminar la dirección IPv6 ${item.address}?`)) return;
    try {
      const res = await http.delete(`/api/v1/routers/${routerId.value}/webfig/ipv6/addresses/${item.id || item['.id']}`);
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res?.data as { detail?: string } | undefined)?.detail || MC_APPROVAL_MSG
        : `Dirección IPv6 ${item.address} eliminada.`;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as { detail?: string; message?: string; status?: number; response?: { status?: number; data?: { detail?: string; message?: string } } };
      errorMessage.value = err?.detail || err?.message || 'Error al eliminar IPv6.';
    }
  }

  // --- Operaciones DHCPv6 Client & PD ---
  async function handleCreateDhcpClient() {
    try {
      const res = await http.post(`/api/v1/routers/${routerId.value}/webfig/ipv6/dhcp-clients`, newClient.value);
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res?.data as { detail?: string } | undefined)?.detail || MC_APPROVAL_MSG
        : `Cliente DHCPv6 solicitando prefijo en ${newClient.value.interface}.`;
      isClientModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as { detail?: string; message?: string; status?: number; response?: { status?: number; data?: { detail?: string; message?: string } } };
      errorMessage.value = err?.detail || err?.message || 'Error al crear cliente DHCPv6.';
    }
  }

  async function handleDeleteDhcpClient(item: WebFigDynamic) {
    if (!confirm(`¿Eliminar cliente DHCPv6 en ${item.interface}?`)) return;
    try {
      const res = await http.delete(`/api/v1/routers/${routerId.value}/webfig/ipv6/dhcp-clients/${item.id || item['.id']}`);
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res?.data as { detail?: string } | undefined)?.detail || MC_APPROVAL_MSG
        : `Cliente DHCPv6 eliminado.`;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as { detail?: string; message?: string; status?: number; response?: { status?: number; data?: { detail?: string; message?: string } } };
      errorMessage.value = err?.detail || err?.message || 'Error al eliminar cliente DHCPv6.';
    }
  }

  // --- Operaciones DHCPv6 Server ---
  async function handleCreateDhcpServer() {
    try {
      const res = await http.post(`/api/v1/routers/${routerId.value}/webfig/ipv6/dhcp-servers`, newServer.value);
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res?.data as { detail?: string } | undefined)?.detail || MC_APPROVAL_MSG
        : `Servidor DHCPv6 "${newServer.value.name}" activado en ${newServer.value.interface}.`;
      isServerModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as { detail?: string; message?: string; status?: number; response?: { status?: number; data?: { detail?: string; message?: string } } };
      errorMessage.value = err?.detail || err?.message || 'Error al crear servidor DHCPv6.';
    }
  }

  async function handleDeleteDhcpServer(item: WebFigDynamic) {
    if (!confirm(`¿Eliminar servidor DHCPv6 "${item.name}"?`)) return;
    try {
      const res = await http.delete(`/api/v1/routers/${routerId.value}/webfig/ipv6/dhcp-servers/${item.id || item['.id']}`);
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res?.data as { detail?: string } | undefined)?.detail || MC_APPROVAL_MSG
        : `Servidor DHCPv6 eliminado.`;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as { detail?: string; message?: string; status?: number; response?: { status?: number; data?: { detail?: string; message?: string } } };
      errorMessage.value = err?.detail || err?.message || 'Error al eliminar servidor DHCPv6.';
    }
  }

  // --- Operaciones Pools IPv6 ---
  async function handleCreatePool() {
    try {
      const res = await http.post(`/api/v1/routers/${routerId.value}/webfig/ipv6/pools`, newPool.value);
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res?.data as { detail?: string } | undefined)?.detail || MC_APPROVAL_MSG
        : `Pool IPv6 "${newPool.value.name}" creado.`;
      isPoolModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as { detail?: string; message?: string; status?: number; response?: { status?: number; data?: { detail?: string; message?: string } } };
      errorMessage.value = err?.detail || err?.message || 'Error al crear pool IPv6.';
    }
  }

  async function handleDeletePool(item: WebFigDynamic) {
    if (!confirm(`¿Eliminar pool IPv6 "${item.name}"?`)) return;
    try {
      const res = await http.delete(`/api/v1/routers/${routerId.value}/webfig/ipv6/pools/${item.id || item['.id']}`);
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res?.data as { detail?: string } | undefined)?.detail || MC_APPROVAL_MSG
        : `Pool IPv6 eliminado.`;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as { detail?: string; message?: string; status?: number; response?: { status?: number; data?: { detail?: string; message?: string } } };
      errorMessage.value = err?.detail || err?.message || 'Error al eliminar pool IPv6.';
    }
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
        ? (res?.data as { detail?: string } | undefined)?.detail || MC_APPROVAL_MSG
        : `Dirección IPv6 ${editAddressForm.value.address} actualizada.`;
      isEditAddressModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as { detail?: string; message?: string; status?: number; response?: { status?: number; data?: { detail?: string; message?: string } } };
      errorMessage.value = err?.detail || err?.message || 'Error al actualizar dirección IPv6.';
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
        ? (res?.data as { detail?: string } | undefined)?.detail || MC_APPROVAL_MSG
        : `Cliente DHCPv6 en ${editClientForm.value.interface} actualizado.`;
      isEditClientModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as { detail?: string; message?: string; status?: number; response?: { status?: number; data?: { detail?: string; message?: string } } };
      errorMessage.value = err?.detail || err?.message || 'Error al actualizar cliente DHCPv6.';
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
        ? (res?.data as { detail?: string } | undefined)?.detail || MC_APPROVAL_MSG
        : `Servidor DHCPv6 "${editServerForm.value.name}" actualizado.`;
      isEditServerModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as { detail?: string; message?: string; status?: number; response?: { status?: number; data?: { detail?: string; message?: string } } };
      errorMessage.value = err?.detail || err?.message || 'Error al actualizar servidor DHCPv6.';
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
        ? (res?.data as { detail?: string } | undefined)?.detail || MC_APPROVAL_MSG
        : `Pool IPv6 "${editPoolForm.value.name}" actualizado.`;
      isEditPoolModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as { detail?: string; message?: string; status?: number; response?: { status?: number; data?: { detail?: string; message?: string } } };
      errorMessage.value = err?.detail || err?.message || 'Error al actualizar pool IPv6.';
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
        <h1 class="view-title">🌐 Pila Dual IPv6 & Delegación de Prefijos (PD)</h1>
        <p class="view-subtitle">
          Direccionamiento nativo IPv6, cliente DHCPv6-PD, delegación LAN, pools y tabla de vecinos NDP en RouterOS v7.
        </p>
      </div>

      <div class="header-actions">
        <button
          v-if="activeTab === 'addresses'"
          type="button"
          class="btn-tactical btn-cyan"
          @click="isAddressModalOpen = true"
        >
          + Asignar Dirección IPv6
        </button>

        <button
          v-else-if="activeTab === 'dhcp-client'"
          type="button"
          class="btn-tactical btn-cyan"
          @click="isClientModalOpen = true"
        >
          + Solicitar Prefijo WAN (PD)
        </button>

        <button
          v-else-if="activeTab === 'dhcp-server'"
          type="button"
          class="btn-tactical btn-cyan"
          @click="isServerModalOpen = true"
        >
          + Crear Servidor DHCPv6
        </button>

        <button
          v-else-if="activeTab === 'pools'"
          type="button"
          class="btn-tactical btn-cyan"
          @click="isPoolModalOpen = true"
        >
          + Crear Pool IPv6
        </button>

        <button
          type="button"
          class="btn-tactical btn-outline"
          @click="goToFirewall"
        >
          🛡️ Firewall IPv6
        </button>

        <button
          id="btn-webfig-refresh"
          type="button"
          class="btn-tactical btn-outline font-tabular"
          :disabled="isLoading"
          aria-label="Refrescar datos directamente desde el router MikroTik"
          @click="loadData(true)"
        >
          {{ isLoading ? '🔄 Refrescando...' : '🔄 Refrescar' }}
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
    <nav class="nav-tabs" aria-label="Secciones de IPv6">
      <button
        type="button"
        class="tab-btn"
        :class="{ 'tab-btn--active': activeTab === 'addresses' }"
        @click="setTab('addresses')"
      >
        Direcciones IPv6
      </button>
      <button
        type="button"
        class="tab-btn"
        :class="{ 'tab-btn--active': activeTab === 'dhcp-client' }"
        @click="setTab('dhcp-client')"
      >
        DHCPv6 Client & PD (WAN)
      </button>
      <button
        type="button"
        class="tab-btn"
        :class="{ 'tab-btn--active': activeTab === 'dhcp-server' }"
        @click="setTab('dhcp-server')"
      >
        DHCPv6 Server (LAN)
      </button>
      <button
        type="button"
        class="tab-btn"
        :class="{ 'tab-btn--active': activeTab === 'pools' }"
        @click="setTab('pools')"
      >
        Pools de Prefijos IPv6
      </button>
      <button
        type="button"
        class="tab-btn"
        :class="{ 'tab-btn--active': activeTab === 'ndp' }"
        @click="setTab('ndp')"
      >
        Vecinos NDP & Anuncios RA
      </button>
    </nav>

    <!-- TAB 1: DIRECCIONES IPv6 -->
    <section v-if="activeTab === 'addresses'" class="tab-panel">
      <div class="table-container">
        <table class="tactical-table">
          <thead>
            <tr>
              <th scope="col">Prefijo / Dirección IPv6</th>
              <th scope="col">Interfaz</th>
              <th scope="col">Advertise (SLAAC)</th>
              <th scope="col">EUI-64</th>
              <th scope="col">Comentario</th>
              <th scope="col">Estado</th>
              <th class="actions-col" scope="col">Acciones</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="ipv6Addresses.length === 0">
              <td colspan="7" class="empty-cell">No hay direcciones IPv6 configuradas.</td>
            </tr>
            <tr v-for="addr in ipv6Addresses" :key="String(addr.id || addr['.id'] || '')">
              <td class="font-mono font-bold text-cyan">{{ addr.address }}</td>
              <td><span class="badge-interface">{{ addr.interface }}</span></td>
              <td>
                <span class="badge-status" :class="addr.advertise === 'true' || addr.advertise === true ? 'badge-static' : 'badge-dynamic'">
                  {{ addr.advertise === 'true' || addr.advertise === true ? 'Sí' : 'No' }}
                </span>
              </td>
              <td>{{ addr['eui-64'] === 'true' || addr['eui-64'] === true ? 'Sí' : 'No' }}</td>
              <td class="text-muted">{{ addr.comment || '—' }}</td>
              <td>
                <span :class="addr.disabled === 'true' || addr.disabled === true ? 'status-down' : 'status-up'">
                  {{ addr.disabled === 'true' || addr.disabled === true ? 'Deshabilitada' : 'Activa' }}
                </span>
              </td>
              <td class="actions-col">
                <button
                  type="button"
                  class="btn-icon btn-cyan"
                  title="Editar Dirección IPv6"
                  @click="openEditAddressModal(addr)"
                >
                  ✏️
                </button>
                <button
                  type="button"
                  class="btn-icon btn-danger"
                  title="Eliminar Dirección IPv6"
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
              <th scope="col">Interfaz WAN</th>
              <th scope="col">Solicitud</th>
              <th scope="col">Pool de Destino</th>
              <th scope="col">Longitud Delegada</th>
              <th scope="col">Prefijo Delegado Recibido</th>
              <th scope="col">Estado</th>
              <th class="actions-col" scope="col">Acciones</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="dhcpv6Clients.length === 0">
              <td colspan="7" class="empty-cell">No hay clientes DHCPv6 configurados.</td>
            </tr>
            <tr v-for="cli in dhcpv6Clients" :key="String(cli.id || cli['.id'] || '')">
              <td class="font-bold"><span class="badge-interface">{{ cli.interface }}</span></td>
              <td>{{ cli.request || 'prefix' }}</td>
              <td class="font-mono text-cyan">{{ cli['pool-name'] || cli.pool_name || '—' }}</td>
              <td class="font-mono">/{{ cli['pool-prefix-length'] || cli.pool_prefix_length || 64 }}</td>
              <td class="font-mono font-bold text-cyan">{{ cli.prefix || 'Buscando...' }}</td>
              <td>
                <span class="badge-status" :class="cli.status === 'bound' ? 'badge-static' : 'badge-dynamic'">
                  {{ cli.status || 'searching' }}
                </span>
              </td>
              <td class="actions-col">
                <button
                  type="button"
                  class="btn-icon btn-cyan"
                  title="Editar Cliente DHCPv6"
                  @click="openEditDhcpClientModal(cli)"
                >
                  ✏️
                </button>
                <button
                  type="button"
                  class="btn-icon btn-danger"
                  title="Eliminar Cliente DHCPv6"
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
              <th scope="col">Nombre del Servidor</th>
              <th scope="col">Interfaz</th>
              <th scope="col">Pool de Prefijos Delegable</th>
              <th scope="col">Tiempo de Concesión</th>
              <th scope="col">Estado</th>
              <th class="actions-col" scope="col">Acciones</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="dhcpv6Servers.length === 0">
              <td colspan="6" class="empty-cell">No hay servidores DHCPv6 activos.</td>
            </tr>
            <tr v-for="srv in dhcpv6Servers" :key="String(srv.id || srv['.id'] || '')">
              <td class="font-bold text-cyan">{{ srv.name }}</td>
              <td><span class="badge-interface">{{ srv.interface }}</span></td>
              <td class="font-mono">{{ srv['address-pool'] || srv.address_pool }}</td>
              <td class="font-mono">{{ srv['lease-time'] || srv.lease_time }}</td>
              <td>
                <span :class="srv.disabled === 'true' || srv.disabled === true ? 'status-down' : 'status-up'">
                  {{ srv.disabled === 'true' || srv.disabled === true ? 'Deshabilitado' : 'Activo' }}
                </span>
              </td>
              <td class="actions-col">
                <button
                  type="button"
                  class="btn-icon btn-cyan"
                  title="Editar Servidor DHCPv6"
                  @click="openEditDhcpServerModal(srv)"
                >
                  ✏️
                </button>
                <button
                  type="button"
                  class="btn-icon btn-danger"
                  title="Eliminar Servidor DHCPv6"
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
              <th scope="col">Nombre del Pool</th>
              <th scope="col">Prefijo Base IPv6</th>
              <th scope="col">Longitud de Prefijo de Clientes</th>
              <th class="actions-col" scope="col">Acciones</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="ipv6Pools.length === 0">
              <td colspan="4" class="empty-cell">No hay pools de prefijos IPv6 configurados.</td>
            </tr>
            <tr v-for="pool in ipv6Pools" :key="String(pool.id || pool['.id'] || '')">
              <td class="font-bold text-cyan">{{ pool.name }}</td>
              <td class="font-mono">{{ pool.prefix }}</td>
              <td class="font-mono">/{{ pool['prefix-length'] || pool.prefix_length || 64 }}</td>
              <td class="actions-col">
                <button
                  type="button"
                  class="btn-icon btn-cyan"
                  title="Editar Pool IPv6"
                  @click="openEditPoolModal(pool)"
                >
                  ✏️
                </button>
                <button
                  type="button"
                  class="btn-icon btn-danger"
                  title="Eliminar Pool IPv6"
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
        <h2 class="section-title">Tabla de Descubrimiento de Vecinos (NDP)</h2>
        <table class="tactical-table">
          <thead>
            <tr>
              <th scope="col">Dirección IPv6</th>
              <th scope="col">Dirección MAC Física</th>
              <th scope="col">Interfaz</th>
              <th scope="col">Estado / Tipo</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="ipv6Neighbors.length === 0">
              <td colspan="4" class="empty-cell">No hay vecinos IPv6 descubiertos en los enlaces.</td>
            </tr>
            <tr v-for="neigh in ipv6Neighbors" :key="String(neigh.id || neigh['.id'] || '')">
              <td class="font-mono font-bold text-cyan">{{ neigh.address }}</td>
              <td class="font-mono">{{ neigh['mac-address'] || neigh.mac_address || '—' }}</td>
              <td><span class="badge-interface">{{ neigh.interface }}</span></td>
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
        <h2 class="modal-title">Asignar Dirección IPv6 a Interfaz</h2>
        <form @submit.prevent="handleCreateAddress">
          <div class="form-group">
            <label for="v6-addr">Dirección IPv6 con Prefijo</label>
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
            <label for="v6-iface">Interfaz</label>
            <input id="v6-iface" v-model="newAddress.interface" type="text" class="form-input" required />
          </div>
          <div class="form-group">
            <label class="checkbox-label">
              <input v-model="newAddress.advertise" type="checkbox" />
              Publicar Prefijo a Clientes (SLAAC / Router Advertisement)
            </label>
          </div>
          <div class="form-group">
            <label class="checkbox-label">
              <input v-model="newAddress.eui_64" type="checkbox" />
              Autogenerar Identificador de Interfaz EUI-64
            </label>
          </div>
          <div class="modal-actions">
            <button type="button" class="btn-tactical btn-outline" @click="isAddressModalOpen = false">Cancelar</button>
            <button type="submit" class="btn-tactical btn-cyan">Guardar bajo Safe Mode</button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: CLIENTE DHCPv6 (PD) -->
    <div v-if="isClientModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">Configurar Cliente DHCPv6 WAN (Prefix Delegation)</h2>
        <form @submit.prevent="handleCreateDhcpClient">
          <div class="form-group">
            <label for="v6-cli-iface">Interfaz WAN Hacia el Proveedor</label>
            <input id="v6-cli-iface" v-model="newClient.interface" type="text" class="form-input" placeholder="ether1" required />
          </div>
          <div class="form-group">
            <label for="v6-cli-pool">Nombre del Pool de Inyección Local</label>
            <input id="v6-cli-pool" v-model="newClient.pool_name" type="text" class="form-input" placeholder="pool-v6-delegated" required />
          </div>
          <div class="form-group">
            <label for="v6-cli-len">Longitud del Sub-Prefijo Delegable</label>
            <input id="v6-cli-len" v-model="newClient.pool_prefix_length" type="number" class="form-input" min="48" max="64" required />
          </div>
          <div class="modal-actions">
            <button type="button" class="btn-tactical btn-outline" @click="isClientModalOpen = false">Cancelar</button>
            <button type="submit" class="btn-tactical btn-cyan">Solicitar Prefijo</button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: SERVIDOR DHCPv6 -->
    <div v-if="isServerModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">Crear Servidor DHCPv6</h2>
        <form @submit.prevent="handleCreateDhcpServer">
          <div class="form-group">
            <label for="v6-srv-name">Nombre del Servidor</label>
            <input id="v6-srv-name" v-model="newServer.name" type="text" class="form-input" required />
          </div>
          <div class="form-group">
            <label for="v6-srv-iface">Interfaz de Distribución (LAN)</label>
            <input id="v6-srv-iface" v-model="newServer.interface" type="text" class="form-input" placeholder="bridge1" required />
          </div>
          <div class="form-group">
            <label for="v6-srv-pool">Pool de Prefijos IPv6</label>
            <input id="v6-srv-pool" v-model="newServer.address_pool" type="text" class="form-input" placeholder="pool-v6-delegated" required />
          </div>
          <div class="modal-actions">
            <button type="button" class="btn-tactical btn-outline" @click="isServerModalOpen = false">Cancelar</button>
            <button type="submit" class="btn-tactical btn-cyan">Crear Servidor</button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: POOL IPv6 -->
    <div v-if="isPoolModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">Crear Pool de Prefijos IPv6</h2>
        <form @submit.prevent="handleCreatePool">
          <div class="form-group">
            <label for="v6-p-name">Nombre del Pool</label>
            <input id="v6-p-name" v-model="newPool.name" type="text" class="form-input" required />
          </div>
          <div class="form-group">
            <label for="v6-p-prefix">Prefijo Base IPv6</label>
            <input id="v6-p-prefix" v-model="newPool.prefix" type="text" class="form-input font-mono" placeholder="2001:db8:cafe::/48" required />
          </div>
          <div class="form-group">
            <label for="v6-p-len">Longitud de Delegación a Clientes</label>
            <input id="v6-p-len" v-model="newPool.prefix_length" type="number" class="form-input" min="48" max="64" required />
          </div>
          <div class="modal-actions">
            <button type="button" class="btn-tactical btn-outline" @click="isPoolModalOpen = false">Cancelar</button>
            <button type="submit" class="btn-tactical btn-cyan">Crear Pool</button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: EDITAR DIRECCIÓN IPv6 -->
    <div v-if="isEditAddressModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">Editar Dirección IPv6</h2>
        <form @submit.prevent="handleUpdateAddress">
          <div class="form-group">
            <label for="edit-v6-addr">Dirección IPv6 con Prefijo</label>
            <input id="edit-v6-addr" v-model="editAddressForm.address" type="text" class="form-input font-mono" required />
          </div>
          <div class="form-group">
            <label for="edit-v6-iface">Interfaz</label>
            <input id="edit-v6-iface" v-model="editAddressForm.interface" type="text" class="form-input" required />
          </div>
          <div class="form-group">
            <label class="checkbox-label">
              <input v-model="editAddressForm.advertise" type="checkbox" />
              Publicar Prefijo a Clientes (SLAAC)
            </label>
          </div>
          <div class="form-group">
            <label for="edit-v6-comment">Comentario</label>
            <input id="edit-v6-comment" v-model="editAddressForm.comment" type="text" class="form-input" />
          </div>
          <div class="modal-actions">
            <button type="button" class="btn-tactical btn-outline" @click="isEditAddressModalOpen = false">Cancelar</button>
            <button type="submit" class="btn-tactical btn-cyan">Guardar Cambios</button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: EDITAR CLIENTE DHCPv6 -->
    <div v-if="isEditClientModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">Editar Cliente DHCPv6 WAN</h2>
        <form @submit.prevent="handleUpdateDhcpClient">
          <div class="form-group">
            <label for="edit-v6-cli-iface">Interfaz WAN</label>
            <input id="edit-v6-cli-iface" v-model="editClientForm.interface" type="text" class="form-input" required />
          </div>
          <div class="form-group">
            <label for="edit-v6-cli-pool">Nombre del Pool Local</label>
            <input id="edit-v6-cli-pool" v-model="editClientForm.pool_name" type="text" class="form-input" required />
          </div>
          <div class="form-group">
            <label for="edit-v6-cli-len">Longitud del Sub-Prefijo</label>
            <input id="edit-v6-cli-len" v-model.number="editClientForm.pool_prefix_length" type="number" class="form-input" min="48" max="64" required />
          </div>
          <div class="modal-actions">
            <button type="button" class="btn-tactical btn-outline" @click="isEditClientModalOpen = false">Cancelar</button>
            <button type="submit" class="btn-tactical btn-cyan">Guardar Cambios</button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: EDITAR SERVIDOR DHCPv6 -->
    <div v-if="isEditServerModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">Editar Servidor DHCPv6</h2>
        <form @submit.prevent="handleUpdateDhcpServer">
          <div class="form-group">
            <label for="edit-v6-srv-name">Nombre del Servidor</label>
            <input id="edit-v6-srv-name" v-model="editServerForm.name" type="text" class="form-input" required />
          </div>
          <div class="form-group">
            <label for="edit-v6-srv-iface">Interfaz</label>
            <input id="edit-v6-srv-iface" v-model="editServerForm.interface" type="text" class="form-input" required />
          </div>
          <div class="form-group">
            <label for="edit-v6-srv-pool">Pool de Prefijos IPv6</label>
            <input id="edit-v6-srv-pool" v-model="editServerForm.address_pool" type="text" class="form-input" required />
          </div>
          <div class="modal-actions">
            <button type="button" class="btn-tactical btn-outline" @click="isEditServerModalOpen = false">Cancelar</button>
            <button type="submit" class="btn-tactical btn-cyan">Guardar Cambios</button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: EDITAR POOL IPv6 -->
    <div v-if="isEditPoolModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">Editar Pool de Prefijos IPv6</h2>
        <form @submit.prevent="handleUpdatePool">
          <div class="form-group">
            <label for="edit-v6-p-name">Nombre del Pool</label>
            <input id="edit-v6-p-name" v-model="editPoolForm.name" type="text" class="form-input" required />
          </div>
          <div class="form-group">
            <label for="edit-v6-p-prefix">Prefijo Base IPv6</label>
            <input id="edit-v6-p-prefix" v-model="editPoolForm.prefix" type="text" class="form-input font-mono" required />
          </div>
          <div class="form-group">
            <label for="edit-v6-p-len">Longitud de Delegación</label>
            <input id="edit-v6-p-len" v-model.number="editPoolForm.prefix_length" type="number" class="form-input" min="48" max="64" required />
          </div>
          <div class="modal-actions">
            <button type="button" class="btn-tactical btn-outline" @click="isEditPoolModalOpen = false">Cancelar</button>
            <button type="submit" class="btn-tactical btn-cyan">Guardar Cambios</button>
          </div>
        </form>
      </div>
    </div>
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
