<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  /* eslint-disable sonarjs/no-duplicate-string */
  import type { WebFigDynamic } from '@/types';
  import { ref, computed, onMounted, onBeforeUnmount, onActivated, onDeactivated } from 'vue';
  import { useRoute } from 'vue-router';
  import { http } from '@/api/httpClient';
  import { useAuthStore } from '@/stores/useAuthStore';
  import { useI18n } from '@/composables/useI18n';
  import { useMutationGovernance } from '@/composables/useMutationGovernance';
  import { canWriteWebFig } from '@/router/rbacPolicy';
  import type { TableColumn } from '@/types';
  import RgDataTable from '@/components/common/RgDataTable.vue';
  import RgConfirmModal from '@/components/common/RgConfirmModal.vue';

  interface WireGuardIfaceRow extends Record<string, unknown> {
    id: string;
    name: string;
    listen_port: number;
    mtu?: number;
    public_key?: string;
    running?: boolean;
    disabled?: boolean;
    comment?: string;
  }

  interface WireGuardPeerRow extends Record<string, unknown> {
    id: string;
    interface: string;
    public_key: string;
    endpoint_address?: string;
    endpoint_port?: number;
    allowed_address?: string;
    current_endpoint_address?: string;
    last_handshake?: string;
    rx?: number;
    tx?: number;
    disabled?: boolean;
    comment?: string;
  }

  const route = useRoute();
  const routerId = computed(() => String(route.params.routerId || ''));
  const authStore = useAuthStore();
  const { t } = useI18n();
  const { runGovernedMutation, extractGovernanceError } = useMutationGovernance();
  const canWrite = computed(() => canWriteWebFig('CONFIG_STANDARD_L1', authStore, true));

  const activeTab = ref<'interfaces' | 'peers'>('interfaces');
  const isLoading = ref(false);
  const statusMessage = ref('');
  const errorMessage = ref('');

  const ifacesList = ref<WireGuardIfaceRow[]>([]);
  const peersList = ref<WireGuardPeerRow[]>([]);

  // Modals
  const isCreateIfaceModalOpen = ref(false);
  const isEditIfaceModalOpen = ref(false);
  const editingIfaceId = ref('');
  const editIfaceForm = ref({
    name: '',
    listen_port: 13231,
    mtu: 1420,
    disabled: false,
    comment: '',
  });

  const isCreatePeerModalOpen = ref(false);
  const isEditPeerModalOpen = ref(false);
  const editingPeerId = ref('');
  const editPeerForm = ref({
    interface: '',
    public_key: '',
    endpoint_address: '',
    endpoint_port: 13231,
    allowed_address: '',
    persistent_keepalive: 25,
    disabled: false,
    comment: '',
  });

  const newIface = ref({
    name: 'wg0',
    listen_port: 13231,
    mtu: 1420,
    comment: '',
  });

  const newPeer = ref({
    interface: 'wg0',
    public_key: '',
    endpoint_address: '',
    endpoint_port: 13231,
    allowed_address: '10.250.0.2/32',
    persistent_keepalive: 25,
    comment: '',
  });

  const ifaceColumns = computed<TableColumn<WireGuardIfaceRow>[]>(() => [
    { key: 'name', label: t('webfig.wireguard.col_tunnel_iface'), sortable: true },
    { key: 'listen_port', label: t('webfig.wireguard.col_listen_port'), align: 'center' },
    { key: 'mtu', label: 'MTU', align: 'center' },
    { key: 'public_key', label: t('webfig.wireguard.col_pubkey') },
    {
      key: 'running',
      label: t('common.status'),
      align: 'center',
      formatter: (row) =>
        row.running ? t('webfig.wireguard.val_running') : t('webfig.wireguard.val_stopped'),
    },
    { key: 'comment', label: t('webfig.wireguard.col_comment') },
    { key: 'actions', label: t('common.actions'), align: 'center' },
  ]);

  const peerColumns = computed<TableColumn<WireGuardPeerRow>[]>(() => [
    { key: 'interface', label: t('webfig.wireguard.col_iface'), sortable: true },
    { key: 'public_key', label: t('webfig.wireguard.col_peer_pubkey') },
    { key: 'allowed_address', label: t('webfig.wireguard.col_allowed_ips'), sortable: true },
    { key: 'endpoint_address', label: t('webfig.wireguard.col_endpoint') },
    { key: 'endpoint_port', label: t('webfig.wireguard.col_port'), align: 'center' },
    { key: 'last_handshake', label: t('webfig.wireguard.col_last_handshake'), align: 'right' },
    { key: 'comment', label: t('webfig.wireguard.col_comment') },
    { key: 'actions', label: t('common.actions'), align: 'center' },
  ]);

  async function loadData(forceRefresh = false) {
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const query = forceRefresh ? '?refresh=true' : '';
      if (activeTab.value === 'interfaces') {
        const res = await http.get<WebFigDynamic[] | { items?: WebFigDynamic[] }>(
          `/api/v1/routers/${routerId.value}/webfig/interfaces/wireguard${query}`,
        );
        const items = Array.isArray(res.data) ? res.data : res.data?.items || [];
        ifacesList.value = items.map((i: WebFigDynamic) => ({
          ...i,
          id: String(i.id || i['.id'] || i.name || ''),
          name: String(i.name || ''),
          listen_port: i.listen_port ? Number(i.listen_port) : Number(i['listen-port'] || 13231),
          public_key: String(i.public_key || i['public-key'] || ''),
          running: i.running !== 'false' && i.running !== false,
          disabled: i.disabled === 'true' || i.disabled === true,
        }));
      } else {
        const res = await http.get<WebFigDynamic[] | { items?: WebFigDynamic[] }>(
          `/api/v1/routers/${routerId.value}/webfig/interfaces/wireguard/peers${query}`,
        );
        const items = Array.isArray(res.data) ? res.data : res.data?.items || [];
        peersList.value = items.map((p: WebFigDynamic) => ({
          ...p,
          id: String(
            p.id ||
              p['.id'] ||
              `${String(p.interface || '')}-${String(p.public_key || p['public-key'] || '')}`,
          ),
          interface: String(p.interface || ''),
          public_key: String(p.public_key || p['public-key'] || ''),
          allowed_address: String(p.allowed_address || p['allowed-address'] || ''),
          endpoint_address: String(p.endpoint_address || p['endpoint-address'] || ''),
          endpoint_port: p.endpoint_port
            ? Number(p.endpoint_port)
            : Number(p['endpoint-port'] || 0),
          last_handshake: String(
            p.last_handshake || p['last-handshake'] || t('webfig.wireguard.never'),
          ),
          disabled: p.disabled === 'true' || p.disabled === true,
        }));
      }
    } catch (err: unknown) {
      const error = err as { message?: string; detail?: string };
      errorMessage.value = error.detail || error.message || t('webfig.wireguard.err_load');
    } finally {
      isLoading.value = false;
    }
  }

  async function handleCreateIface() {
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const outcome = await runGovernedMutation({
        makerCheckerFallbackMessage: t('webfig.wireguard.mc_create_iface'),
        execute: () =>
          http.post(
            `/api/v1/routers/${routerId.value}/webfig/interfaces/wireguard`,
            newIface.value,
          ),
      });
      statusMessage.value = outcome.intercepted
        ? outcome.message
        : t('webfig.wireguard.msg_iface_created', { name: newIface.value.name });
      isCreateIfaceModalOpen.value = false;
      newIface.value = {
        name: `wg${ifacesList.value.length + 1}`,
        listen_port: 13231 + ifacesList.value.length,
        mtu: 1420,
        comment: '',
      };
      loadData(true);
    } catch (err: unknown) {
      errorMessage.value = extractGovernanceError(err, t('webfig.wireguard.err_create_iface'));
    } finally {
      isLoading.value = false;
    }
  }

  async function handleCreatePeer() {
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const outcome = await runGovernedMutation({
        makerCheckerFallbackMessage: t('webfig.wireguard.mc_create_peer'),
        execute: () =>
          http.post(
            `/api/v1/routers/${routerId.value}/webfig/interfaces/wireguard/peers`,
            newPeer.value,
          ),
      });
      statusMessage.value = outcome.intercepted
        ? outcome.message
        : t('webfig.wireguard.msg_peer_created');
      isCreatePeerModalOpen.value = false;
      newPeer.value = {
        interface: ifacesList.value[0]?.name || 'wg0',
        public_key: '',
        endpoint_address: '',
        endpoint_port: 13231,
        allowed_address: '10.250.0.3/32',
        persistent_keepalive: 25,
        comment: '',
      };
      loadData(true);
    } catch (err: unknown) {
      errorMessage.value = extractGovernanceError(err, t('webfig.wireguard.err_create_peer'));
    } finally {
      isLoading.value = false;
    }
  }

  function openEditIfaceModal(iface: WireGuardIfaceRow) {
    editingIfaceId.value = iface.id;
    editIfaceForm.value = {
      name: iface.name,
      listen_port: Number(iface.listen_port || 13231),
      mtu: Number(iface.mtu || 1420),
      disabled: Boolean(iface.disabled),
      comment: String(iface.comment || ''),
    };
    isEditIfaceModalOpen.value = true;
  }

  async function handleUpdateIface() {
    if (!editingIfaceId.value) return;
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const outcome = await runGovernedMutation({
        makerCheckerFallbackMessage: t('webfig.wireguard.mc_update_iface'),
        execute: () =>
          http.patch(
            `/api/v1/routers/${routerId.value}/webfig/interfaces/wireguard/${encodeURIComponent(editingIfaceId.value)}`,
            editIfaceForm.value,
          ),
      });
      statusMessage.value = outcome.intercepted
        ? outcome.message
        : t('webfig.wireguard.msg_iface_updated', { name: editIfaceForm.value.name });
      isEditIfaceModalOpen.value = false;
      loadData(true);
    } catch (err: unknown) {
      errorMessage.value = extractGovernanceError(err, t('webfig.wireguard.err_update_iface'));
    } finally {
      isLoading.value = false;
    }
  }

  type PendingWgDelete =
    { kind: 'iface'; item: WireGuardIfaceRow } | { kind: 'peer'; item: WireGuardPeerRow };

  const pendingWgDelete = ref<PendingWgDelete | null>(null);

  const pendingWgDeleteMessage = computed(() => {
    const p = pendingWgDelete.value;
    if (!p) return '';
    if (p.kind === 'iface') {
      return t('webfig.wireguard.confirm_delete_iface', { name: p.item.name });
    }
    return t('webfig.wireguard.confirm_delete_peer', { iface: p.item.interface });
  });

  function handleDeleteIface(iface: WireGuardIfaceRow) {
    pendingWgDelete.value = { kind: 'iface', item: iface };
  }

  function handleDeletePeer(peer: WireGuardPeerRow) {
    pendingWgDelete.value = { kind: 'peer', item: peer };
  }

  async function confirmWgDelete() {
    const p = pendingWgDelete.value;
    if (!p) return;
    isLoading.value = true;
    errorMessage.value = '';
    try {
      if (p.kind === 'iface') {
        const endpoint = `/api/v1/routers/${routerId.value}/webfig/interfaces/wireguard/${encodeURIComponent(p.item.id)}`;
        const outcome = await runGovernedMutation({
          makerCheckerFallbackMessage: t('webfig.wireguard.mc_delete_iface'),
          execute: () => http.delete(endpoint),
        });
        statusMessage.value = outcome.intercepted
          ? outcome.message
          : t('webfig.wireguard.msg_iface_deleted', { name: p.item.name });
      } else {
        const endpoint = `/api/v1/routers/${routerId.value}/webfig/interfaces/wireguard/peers/${encodeURIComponent(p.item.id)}`;
        const outcome = await runGovernedMutation({
          makerCheckerFallbackMessage: t('webfig.wireguard.mc_delete_peer'),
          execute: () => http.delete(endpoint),
        });
        statusMessage.value = outcome.intercepted
          ? outcome.message
          : t('webfig.wireguard.msg_peer_deleted');
      }
      pendingWgDelete.value = null;
      loadData(true);
    } catch (err: unknown) {
      const fallbackError =
        p.kind === 'iface'
          ? t('webfig.wireguard.err_delete_iface')
          : t('webfig.wireguard.err_delete_peer');
      errorMessage.value = extractGovernanceError(err, fallbackError);
      pendingWgDelete.value = null;
    } finally {
      isLoading.value = false;
    }
  }

  function openEditPeerModal(peer: WireGuardPeerRow) {
    editingPeerId.value = peer.id;
    editPeerForm.value = {
      interface: peer.interface,
      public_key: peer.public_key,
      endpoint_address: String(peer.endpoint_address || ''),
      endpoint_port: Number(peer.endpoint_port || 13231),
      allowed_address: String(peer.allowed_address || ''),
      persistent_keepalive: Number((peer as WebFigDynamic).persistent_keepalive || 25),
      disabled: Boolean(peer.disabled),
      comment: String(peer.comment || ''),
    };
    isEditPeerModalOpen.value = true;
  }

  async function handleUpdatePeer() {
    if (!editingPeerId.value) return;
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const outcome = await runGovernedMutation({
        makerCheckerFallbackMessage: t('webfig.wireguard.mc_update_peer'),
        execute: () =>
          http.patch(
            `/api/v1/routers/${routerId.value}/webfig/interfaces/wireguard/peers/${encodeURIComponent(editingPeerId.value)}`,
            editPeerForm.value,
          ),
      });
      statusMessage.value = outcome.intercepted
        ? outcome.message
        : t('webfig.wireguard.msg_peer_updated');
      isEditPeerModalOpen.value = false;
      loadData(true);
    } catch (err: unknown) {
      errorMessage.value = extractGovernanceError(err, t('webfig.wireguard.err_update_peer'));
    } finally {
      isLoading.value = false;
    }
  }

  function setTab(tab: 'interfaces' | 'peers') {
    activeTab.value = tab;
    loadData();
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
  <div class="wireguard-view">
    <header class="view-header">
      <div>
        <h2 class="view-title">{{ t('webfig.wireguard.title') }}</h2>
        <p class="view-subtitle">
          {{ t('webfig.wireguard.subtitle') }}
        </p>
      </div>

      <div class="header-actions">
        <button
          v-if="canWrite && activeTab === 'interfaces'"
          type="button"
          class="btn-primary"
          @click="isCreateIfaceModalOpen = true"
        >
          {{ t('webfig.wireguard.btn_create_iface') }}
        </button>
        <button
          v-if="canWrite && activeTab === 'peers'"
          type="button"
          class="btn-primary"
          @click="isCreatePeerModalOpen = true"
        >
          {{ t('webfig.wireguard.btn_add_peer') }}
        </button>
        <button
          id="btn-webfig-refresh"
          type="button"
          class="btn-refresh font-tabular"
          :disabled="isLoading"
          :aria-label="t('webfig.wireguard.aria_refresh')"
          @click="loadData(true)"
        >
          {{ isLoading ? `🔄 ${t('webfig.wireguard.refreshing')}` : `🔄 ${t('common.refresh')}` }}
        </button>
      </div>
    </header>

    <div v-if="statusMessage" class="banner banner--success" role="status">
      {{ statusMessage }}
    </div>
    <div v-if="errorMessage" class="banner banner--error" role="alert">
      {{ errorMessage }}
    </div>

    <!-- Pestañas -->
    <nav class="tabs-nav" :aria-label="t('webfig.wireguard.tabs_aria')">
      <button
        type="button"
        class="tab-btn"
        :class="{ 'tab-btn--active': activeTab === 'interfaces' }"
        @click="setTab('interfaces')"
      >
        🛡️ {{ t('webfig.wireguard.tab_interfaces') }}
      </button>
      <button
        type="button"
        class="tab-btn"
        :class="{ 'tab-btn--active': activeTab === 'peers' }"
        @click="setTab('peers')"
      >
        👥 {{ t('webfig.wireguard.tab_peers') }}
      </button>
    </nav>

    <!-- Contenido -->
    <div class="tab-content">
      <div v-if="activeTab === 'interfaces'">
        <RgDataTable
          :columns="ifaceColumns"
          :rows="ifacesList"
          :caption="t('webfig.wireguard.cap_ifaces')"
          row-key="id"
        >
          <template #actions="{ row }">
            <div v-if="canWrite" class="row-actions">
              <button
                type="button"
                class="btn-table-action"
                :title="t('webfig.wireguard.act_edit_iface_title')"
                :aria-label="t('webfig.wireguard.act_edit_iface_aria')"
                @click="openEditIfaceModal(row as WireGuardIfaceRow)"
              >
                ✏️ {{ t('common.edit') }}
              </button>
              <button
                type="button"
                class="btn-table-action btn-table-action--delete"
                :title="t('webfig.wireguard.act_delete_iface_title')"
                :aria-label="t('webfig.wireguard.act_delete_iface_aria')"
                @click="handleDeleteIface(row as WireGuardIfaceRow)"
              >
                🗑️ {{ t('common.delete') }}
              </button>
            </div>
          </template>
        </RgDataTable>
      </div>

      <div v-else-if="activeTab === 'peers'">
        <RgDataTable
          :columns="peerColumns"
          :rows="peersList"
          :caption="t('webfig.wireguard.cap_peers')"
          row-key="id"
        >
          <template #actions="{ row }">
            <div v-if="canWrite" class="row-actions">
              <button
                type="button"
                class="btn-table-action"
                :title="t('webfig.wireguard.act_edit_peer')"
                :aria-label="t('webfig.wireguard.act_edit_peer')"
                @click="openEditPeerModal(row as WireGuardPeerRow)"
              >
                ✏️ {{ t('common.edit') }}
              </button>
              <button
                type="button"
                class="btn-table-action btn-table-action--delete"
                :title="t('webfig.wireguard.act_delete_peer')"
                :aria-label="t('webfig.wireguard.act_delete_peer')"
                @click="handleDeletePeer(row as WireGuardPeerRow)"
              >
                🗑️ {{ t('common.delete') }}
              </button>
            </div>
          </template>
        </RgDataTable>
      </div>
    </div>

    <!-- Modal Crear Interfaz WireGuard -->
    <div
      v-if="canWrite && isCreateIfaceModalOpen"
      class="modal-backdrop"
      @click.self="isCreateIfaceModalOpen = false"
    >
      <div class="modal-card" role="dialog" aria-labelledby="modal-wg-title" aria-modal="true">
        <header class="modal-header">
          <h2 id="modal-wg-title">{{ t('webfig.wireguard.modal_create_iface_title') }}</h2>
          <button
            type="button"
            class="btn-close"
            :aria-label="t('common.close')"
            @click="isCreateIfaceModalOpen = false"
          >
            ✕
          </button>
        </header>
        <form class="modal-form" @submit.prevent="handleCreateIface">
          <div class="form-group">
            <label for="wg-name">{{ t('webfig.wireguard.lbl_iface_name') }}</label>
            <input
              id="wg-name"
              v-model="newIface.name"
              required
              :placeholder="t('webfig.wireguard.ph_iface_name')"
            />
          </div>
          <div class="form-group">
            <label for="wg-port">{{ t('webfig.wireguard.lbl_listen_port_full') }}</label>
            <input
              id="wg-port"
              v-model.number="newIface.listen_port"
              type="number"
              min="1024"
              max="65535"
              required
            />
          </div>
          <div class="form-group">
            <label for="wg-mtu">MTU:</label>
            <input
              id="wg-mtu"
              v-model.number="newIface.mtu"
              type="number"
              min="1280"
              max="1500"
              required
            />
          </div>
          <div class="form-group">
            <label for="wg-comment">{{ t('common.comment') }}</label>
            <input
              id="wg-comment"
              v-model="newIface.comment"
              :placeholder="t('webfig.wireguard.ph_iface_comment')"
            />
          </div>
          <footer class="modal-footer">
            <button type="button" class="btn-secondary" @click="isCreateIfaceModalOpen = false">
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-primary" :disabled="isLoading">
              {{ t('webfig.wireguard.btn_create_safemode') }}
            </button>
          </footer>
        </form>
      </div>
    </div>

    <!-- Modal Agregar Peer WireGuard -->
    <div
      v-if="canWrite && isCreatePeerModalOpen"
      class="modal-backdrop"
      @click.self="isCreatePeerModalOpen = false"
    >
      <div class="modal-card" role="dialog" aria-labelledby="modal-peer-title" aria-modal="true">
        <header class="modal-header">
          <h2 id="modal-peer-title">{{ t('webfig.wireguard.modal_add_peer_title') }}</h2>
          <button
            type="button"
            class="btn-close"
            :aria-label="t('common.close')"
            @click="isCreatePeerModalOpen = false"
          >
            ✕
          </button>
        </header>
        <form class="modal-form" @submit.prevent="handleCreatePeer">
          <div class="form-group">
            <label for="peer-iface">{{ t('webfig.wireguard.lbl_local_iface') }}</label>
            <input
              id="peer-iface"
              v-model="newPeer.interface"
              required
              :placeholder="t('webfig.wireguard.ph_local_iface')"
            />
          </div>
          <div class="form-group">
            <label for="peer-pubkey">{{ t('webfig.wireguard.lbl_pubkey_base64') }}</label>
            <input
              id="peer-pubkey"
              v-model="newPeer.public_key"
              required
              :placeholder="t('webfig.wireguard.ph_pubkey_base64')"
            />
          </div>
          <div class="form-group">
            <label for="peer-allowed">{{ t('webfig.wireguard.lbl_allowed_ips') }}</label>
            <input
              id="peer-allowed"
              v-model="newPeer.allowed_address"
              required
              :placeholder="t('webfig.wireguard.ph_allowed_ips')"
            />
          </div>
          <div class="form-group">
            <label for="peer-endpoint">{{ t('webfig.wireguard.lbl_remote_endpoint') }}</label>
            <input
              id="peer-endpoint"
              v-model="newPeer.endpoint_address"
              :placeholder="t('webfig.wireguard.ph_remote_endpoint')"
            />
          </div>
          <div class="form-group">
            <label for="peer-eport">{{ t('webfig.wireguard.lbl_endpoint_port') }}</label>
            <input
              id="peer-eport"
              v-model.number="newPeer.endpoint_port"
              type="number"
              min="1"
              max="65535"
            />
          </div>
          <footer class="modal-footer">
            <button type="button" class="btn-secondary" @click="isCreatePeerModalOpen = false">
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-primary" :disabled="isLoading">
              {{ t('webfig.wireguard.btn_register_peer_safemode') }}
            </button>
          </footer>
        </form>
      </div>
    </div>

    <!-- Modal Editar Interfaz WireGuard -->
    <div
      v-if="canWrite && isEditIfaceModalOpen"
      class="modal-backdrop"
      @click.self="isEditIfaceModalOpen = false"
    >
      <div class="modal-card" role="dialog" aria-labelledby="modal-edit-wg-title" aria-modal="true">
        <header class="modal-header">
          <h2 id="modal-edit-wg-title">
            {{ t('webfig.wireguard.modal_edit_iface_title', { name: editIfaceForm.name }) }}
          </h2>
          <button
            type="button"
            class="btn-close"
            :aria-label="t('common.close')"
            @click="isEditIfaceModalOpen = false"
          >
            ✕
          </button>
        </header>
        <form class="modal-form" @submit.prevent="handleUpdateIface">
          <div class="form-group">
            <label for="edit-wg-name">{{ t('webfig.wireguard.lbl_iface_name') }}</label>
            <input id="edit-wg-name" v-model="editIfaceForm.name" required />
          </div>
          <div class="form-group">
            <label for="edit-wg-port">{{ t('webfig.wireguard.lbl_listen_port_short') }}</label>
            <input
              id="edit-wg-port"
              v-model.number="editIfaceForm.listen_port"
              type="number"
              min="1024"
              max="65535"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-wg-mtu">MTU:</label>
            <input
              id="edit-wg-mtu"
              v-model.number="editIfaceForm.mtu"
              type="number"
              min="1280"
              max="65535"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-wg-comment">{{ t('common.comment') }}</label>
            <input id="edit-wg-comment" v-model="editIfaceForm.comment" />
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

    <!-- Modal Editar Peer WireGuard -->
    <div
      v-if="canWrite && isEditPeerModalOpen"
      class="modal-backdrop"
      @click.self="isEditPeerModalOpen = false"
    >
      <div
        class="modal-card"
        role="dialog"
        aria-labelledby="modal-edit-peer-title"
        aria-modal="true"
      >
        <header class="modal-header">
          <h2 id="modal-edit-peer-title">{{ t('webfig.wireguard.modal_edit_peer_title') }}</h2>
          <button
            type="button"
            class="btn-close"
            :aria-label="t('common.close')"
            @click="isEditPeerModalOpen = false"
          >
            ✕
          </button>
        </header>
        <form class="modal-form" @submit.prevent="handleUpdatePeer">
          <div class="form-group">
            <label for="edit-peer-iface">{{ t('webfig.wireguard.lbl_local_iface') }}</label>
            <input id="edit-peer-iface" v-model="editPeerForm.interface" required />
          </div>
          <div class="form-group">
            <label for="edit-peer-pubkey">{{ t('webfig.wireguard.lbl_pubkey_base64') }}</label>
            <input id="edit-peer-pubkey" v-model="editPeerForm.public_key" required />
          </div>
          <div class="form-group">
            <label for="edit-peer-allowed">{{ t('webfig.wireguard.lbl_allowed_ips') }}</label>
            <input id="edit-peer-allowed" v-model="editPeerForm.allowed_address" required />
          </div>
          <div class="form-group">
            <label for="edit-peer-endpoint">{{
              t('webfig.wireguard.lbl_remote_endpoint_short')
            }}</label>
            <input id="edit-peer-endpoint" v-model="editPeerForm.endpoint_address" />
          </div>
          <div class="form-group">
            <label for="edit-peer-eport">{{ t('webfig.wireguard.lbl_endpoint_port') }}</label>
            <input
              id="edit-peer-eport"
              v-model.number="editPeerForm.endpoint_port"
              type="number"
              min="1"
              max="65535"
            />
          </div>
          <div class="form-group">
            <label for="edit-peer-comment">{{ t('common.comment') }}</label>
            <input id="edit-peer-comment" v-model="editPeerForm.comment" />
          </div>
          <footer class="modal-footer">
            <button type="button" class="btn-secondary" @click="isEditPeerModalOpen = false">
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-primary" :disabled="isLoading">
              {{ t('common.save_changes') }}
            </button>
          </footer>
        </form>
      </div>
    </div>

    <RgConfirmModal
      :is-open="Boolean(pendingWgDelete)"
      :title="t('common.confirm', 'Confirmar')"
      :message="pendingWgDeleteMessage"
      variant="danger"
      :is-busy="isLoading"
      @confirm="confirmWgDelete"
      @cancel="pendingWgDelete = null"
    />
  </div>
</template>

<style scoped>
  .wireguard-view {
    display: flex;
    flex-direction: column;
    gap: 16px;
  }
  .view-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 12px;
  }
  .view-title {
    font-size: 1.5rem;
    font-weight: 700;
    color: var(--rg-text-primary);
    margin: 0;
  }
  .view-subtitle {
    font-size: 0.875rem;
    color: var(--rg-text-secondary);
    margin: 4px 0 0 0;
  }
  .header-actions {
    display: flex;
    gap: 8px;
  }
  .btn-primary {
    background: var(--rg-accent-cyan, #06b6d4);
    color: #0f172a;
    font-weight: 600;
    padding: 8px 16px;
    border-radius: 6px;
    border: none;
    cursor: pointer;
  }
  .btn-primary:hover {
    background: #0891b2;
  }
  .btn-refresh {
    background: var(--rg-bg-surface);
    color: var(--rg-text-primary);
    border: 1px solid var(--rg-border-grid);
    padding: 8px 14px;
    border-radius: 6px;
    cursor: pointer;
  }
  .tabs-nav {
    display: flex;
    gap: 8px;
    border-bottom: 1px solid var(--rg-border-grid);
    padding-bottom: 8px;
  }
  .tab-btn {
    background: transparent;
    color: var(--rg-text-secondary);
    border: 1px solid transparent;
    padding: 8px 16px;
    border-radius: 6px;
    font-size: 0.875rem;
    cursor: pointer;
  }
  .tab-btn--active {
    background: var(--rg-bg-surface);
    color: var(--rg-accent-cyan, #06b6d4);
    border-color: var(--rg-border-grid);
    font-weight: 600;
  }
  .banner {
    padding: 10px 14px;
    border-radius: 6px;
    font-size: 0.875rem;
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
  .modal-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.7);
    display: flex;
    align-items: center;
    justify-content: center;
    z-index: 1000;
  }
  .modal-card {
    background: var(--rg-bg-surface, #1e293b);
    border: 1px solid var(--rg-border-grid, #334155);
    border-radius: 8px;
    width: 100%;
    max-width: 520px;
    padding: 20px;
    box-shadow: 0 10px 25px rgba(0, 0, 0, 0.5);
  }
  .modal-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 16px;
  }
  .btn-close {
    background: transparent;
    border: none;
    color: var(--rg-text-secondary);
    font-size: 1.2rem;
    cursor: pointer;
  }
  .form-group {
    display: flex;
    flex-direction: column;
    gap: 6px;
    margin-bottom: 14px;
  }
  .form-group label {
    font-size: 0.875rem;
    color: var(--rg-text-secondary);
  }
  .form-group input {
    background: var(--rg-bg-input, #0f172a);
    color: var(--rg-text-primary, #f8fafc);
    border: 1px solid var(--rg-border-grid, #334155);
    border-radius: 6px;
    padding: 8px 12px;
  }
  .modal-footer {
    display: flex;
    justify-content: flex-end;
    gap: 10px;
    margin-top: 20px;
  }
  .btn-secondary {
    background: rgba(15, 23, 42, 0.75);
    color: var(--rg-text-secondary, #cbd5e1);
    border: 1px solid var(--rg-border-panel, #334155);
    padding: 8px 14px;
    border-radius: 6px;
    font-weight: 500;
    cursor: pointer;
    transition: all 0.15s ease;
  }
  .btn-secondary:hover {
    border-color: var(--rg-accent-cyan, #22d3ee);
    color: var(--rg-accent-cyan, #22d3ee);
    background: rgba(34, 211, 238, 0.12);
  }
  .btn-refresh:hover {
    border-color: var(--rg-accent-cyan, #22d3ee);
    color: var(--rg-accent-cyan, #22d3ee);
  }
  .row-actions {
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
</style>
