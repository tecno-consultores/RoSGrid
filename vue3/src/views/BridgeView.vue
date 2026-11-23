<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  /* eslint-disable sonarjs/cognitive-complexity, sonarjs/no-duplicate-string */
  import type { WebFigDynamic } from '@/types';
  import { ref, computed, onMounted, onBeforeUnmount, onActivated, onDeactivated } from 'vue';
  import { useRoute } from 'vue-router';
  import { http } from '@/api/httpClient';
  import { useWebFigStore } from '@/stores/useWebFigStore';
  import { useI18n } from '@/composables/useI18n';
  import type { TableColumn } from '@/types';
  import RgDataTable from '@/components/common/RgDataTable.vue';
  import RgConfirmModal from '@/components/common/RgConfirmModal.vue';

  interface BridgeRow extends Record<string, unknown> {
    id: string;
    name: string;
    mtu?: number;
    mac_address?: string;
    fast_forward?: boolean;
    vlan_filtering?: boolean;
    protocol_mode?: string;
    running?: boolean;
    disabled?: boolean;
    comment?: string;
  }

  interface BridgePortRow extends Record<string, unknown> {
    id: string;
    interface: string;
    bridge: string;
    priority?: number;
    path_cost?: number;
    pvid?: number;
    frame_types?: string;
    ingress_filtering?: boolean;
    disabled?: boolean;
  }

  interface BridgeVlanRow extends Record<string, unknown> {
    id: string;
    bridge: string;
    vlan_ids?: string;
    tagged?: string;
    untagged?: string;
    current_tagged?: string;
    current_untagged?: string;
    disabled?: boolean;
  }

  interface BridgeHostRow extends Record<string, unknown> {
    id: string;
    mac_address: string;
    vid?: number;
    interface?: string;
    bridge?: string;
    age?: string;
    dynamic?: boolean;
    local?: boolean;
  }

  const route = useRoute();
  const routerId = computed(() => String(route.params.routerId || ''));
  const webFigStore = useWebFigStore();
  const { t } = useI18n();

  const activeTab = ref<'bridges' | 'ports' | 'vlans' | 'hosts'>('bridges');
  const isLoading = ref(false);
  const statusMessage = ref('');
  const errorMessage = ref('');

  const bridgesList = ref<BridgeRow[]>([]);
  const portsList = ref<BridgePortRow[]>([]);
  const vlansList = ref<BridgeVlanRow[]>([]);
  const hostsList = ref<BridgeHostRow[]>([]);

  // Modals
  const isCreateBridgeModalOpen = ref(false);
  const isEditBridgeModalOpen = ref(false);
  const editingBridgeId = ref('');
  const editBridgeForm = ref({
    name: '',
    vlan_filtering: false,
    protocol_mode: 'rstp',
    mtu: 1500,
    disabled: false,
    comment: '',
  });

  const isCreatePortModalOpen = ref(false);
  const isEditPortModalOpen = ref(false);
  const editingPortId = ref('');
  const editPortForm = ref({
    interface: '',
    bridge: '',
    pvid: 1,
    frame_types: 'admit-all',
    hw: true,
    trusted: false,
    disabled: false,
    comment: '',
  });

  const newBridge = ref({
    name: 'bridge1',
    vlan_filtering: false,
    protocol_mode: 'rstp',
    comment: '',
  });
  const newPort = ref({
    interface: '',
    bridge: '',
    pvid: 1,
    frame_types: 'admit-all',
    ingress_filtering: false,
  });

  const isCreateVlanModalOpen = ref(false);
  const isEditVlanModalOpen = ref(false);
  const editingVlanId = ref('');
  const editVlanForm = ref({
    bridge: '',
    vlan_ids: '',
    tagged: '',
    untagged: '',
    comment: '',
    disabled: false,
  });
  const newVlan = ref({
    bridge: '',
    vlan_ids: '10',
    tagged: '',
    untagged: '',
    comment: '',
    disabled: false,
  });

  const isCreateInterfaceVlanModalOpen = ref(false);
  const newInterfaceVlan = ref({
    name: 'vlan10',
    vlan_id: 10,
    interface: '',
    mtu: 1500,
    comment: '',
  });

  const bridgeColumns = computed<TableColumn<BridgeRow>[]>(() => [
    { key: 'name', label: t('webfig.bridge.col_bridge_name'), sortable: true },
    { key: 'mac_address', label: t('webfig.bridge.col_mac') },
    { key: 'protocol_mode', label: t('webfig.bridge.col_stp_mode'), align: 'center' },
    {
      key: 'vlan_filtering',
      label: t('webfig.bridge.col_vlan_filtering'),
      align: 'center',
      formatter: (row) =>
        row.vlan_filtering ? t('webfig.bridge.val_active') : t('webfig.bridge.val_inactive'),
    },
    { key: 'mtu', label: 'MTU', align: 'right' },
    { key: 'comment', label: t('webfig.bridge.col_comment') },
    { key: 'actions', label: t('common.actions'), align: 'center' },
  ]);

  const portColumns = computed<TableColumn<BridgePortRow>[]>(() => [
    { key: 'interface', label: t('webfig.bridge.col_port_iface'), sortable: true },
    { key: 'bridge', label: t('webfig.bridge.col_dest_bridge'), sortable: true },
    { key: 'pvid', label: 'PVID', align: 'center' },
    { key: 'frame_types', label: t('webfig.bridge.col_frame_types'), align: 'center' },
    {
      key: 'ingress_filtering',
      label: t('webfig.bridge.col_ingress_filtering'),
      align: 'center',
      formatter: (row) => (row.ingress_filtering ? t('webfig.bridge.val_yes') : t('common.no')),
    },
    { key: 'priority', label: t('webfig.bridge.col_priority'), align: 'right' },
    { key: 'actions', label: t('common.actions'), align: 'center' },
  ]);

  const vlanColumns = computed<TableColumn<BridgeVlanRow>[]>(() => [
    { key: 'bridge', label: 'Bridge', sortable: true },
    { key: 'vlan_ids', label: 'VLAN IDs', sortable: true },
    { key: 'tagged', label: 'Tagged' },
    { key: 'untagged', label: 'Untagged' },
    { key: 'current_tagged', label: 'Current Tagged' },
    { key: 'current_untagged', label: 'Current Untagged' },
    { key: 'actions', label: t('common.actions'), align: 'center' },
  ]);

  const hostColumns = computed<TableColumn<BridgeHostRow>[]>(() => [
    { key: 'mac_address', label: t('webfig.bridge.col_mac'), sortable: true },
    { key: 'vid', label: 'VID', align: 'center' },
    { key: 'interface', label: t('webfig.bridge.col_interface'), sortable: true },
    { key: 'bridge', label: 'Bridge', sortable: true },
    { key: 'age', label: t('webfig.bridge.col_age'), align: 'right' },
  ]);

  async function loadData(forceRefresh = false) {
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const query = forceRefresh ? '?refresh=true' : '';
      if (activeTab.value === 'bridges') {
        const res = await http.get<WebFigDynamic[] | { items?: WebFigDynamic[] }>(
          `/api/v1/routers/${routerId.value}/webfig/interfaces/bridge${query}`,
        );
        const items = Array.isArray(res.data) ? res.data : res.data?.items || [];
        bridgesList.value = items.map((b: WebFigDynamic) => ({
          ...b,
          id: String(b.id || b['.id'] || b.name || ''),
          name: String(b.name || ''),
          mac_address: String(b.mac_address || b['mac-address'] || ''),
          vlan_filtering: Boolean(b.vlan_filtering ?? b['vlan-filtering'] === 'true'),
          protocol_mode: String(b.protocol_mode || b['protocol-mode'] || 'none'),
          running: b.running !== 'false' && b.running !== false,
          disabled: b.disabled === 'true' || b.disabled === true,
        }));
      } else if (activeTab.value === 'ports') {
        const res = await http.get<WebFigDynamic[] | { items?: WebFigDynamic[] }>(
          `/api/v1/routers/${routerId.value}/webfig/interfaces/bridge/ports${query}`,
        );
        const items = Array.isArray(res.data) ? res.data : res.data?.items || [];
        portsList.value = items.map((p: WebFigDynamic) => ({
          ...p,
          id: String(p.id || p['.id'] || `${String(p.bridge || '')}-${String(p.interface || '')}`),
          interface: String(p.interface || ''),
          bridge: String(p.bridge || ''),
          pvid: p.pvid ? Number(p.pvid) : 1,
          frame_types: String(p.frame_types || p['frame-types'] || 'admit-all'),
          ingress_filtering: Boolean(p.ingress_filtering ?? p['ingress-filtering'] === 'true'),
          disabled: p.disabled === 'true' || p.disabled === true,
        }));
      } else if (activeTab.value === 'vlans') {
        const res = await http.get<WebFigDynamic[] | { items?: WebFigDynamic[] }>(
          `/api/v1/routers/${routerId.value}/webfig/interfaces/bridge/vlans${query}`,
        );
        const items = Array.isArray(res.data) ? res.data : res.data?.items || [];
        vlansList.value = items.map((v: WebFigDynamic) => ({
          ...v,
          id: String(
            v.id ||
              v['.id'] ||
              `${String(v.bridge || '')}-${String(v.vlan_ids || v['vlan-ids'] || '')}`,
          ),
          bridge: String(v.bridge || ''),
          vlan_ids: String(v.vlan_ids || v['vlan-ids'] || ''),
          current_tagged: String(v.current_tagged || v['current-tagged'] || ''),
          current_untagged: String(v.current_untagged || v['current-untagged'] || ''),
        }));
      } else if (activeTab.value === 'hosts') {
        const res = await http.get<WebFigDynamic[] | { items?: WebFigDynamic[] }>(
          `/api/v1/routers/${routerId.value}/webfig/interfaces/bridge/hosts${query}`,
        );
        const items = Array.isArray(res.data) ? res.data : res.data?.items || [];
        hostsList.value = items.map((h: WebFigDynamic) => ({
          ...h,
          id: String(
            h.id ||
              h['.id'] ||
              `${String(h.bridge || '')}-${String(h.mac_address || h['mac-address'] || '')}`,
          ),
          mac_address: String(h.mac_address || h['mac-address'] || ''),
          vid: h.vid ? Number(h.vid) : undefined,
          dynamic: h.dynamic === 'true' || h.dynamic === true,
          local: h.local === 'true' || h.local === true,
        }));
      }
    } catch (err: unknown) {
      const error = err as { message?: string; detail?: string };
      errorMessage.value = error.detail || error.message || t('webfig.bridge.err_load');
    } finally {
      isLoading.value = false;
    }
  }

  async function handleCreateBridge() {
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/interfaces/bridge`,
        newBridge.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      statusMessage.value = intercepted
        ? (res.data as { detail?: string })?.detail || t('webfig.bridge.mc_bridge')
        : t('webfig.bridge.msg_bridge_created', { name: newBridge.value.name });
      isCreateBridgeModalOpen.value = false;
      newBridge.value = {
        name: `bridge${bridgesList.value.length + 1}`,
        vlan_filtering: false,
        protocol_mode: 'rstp',
        comment: '',
      };
      loadData(true);
    } catch (err: unknown) {
      webFigStore.stopSafeMode?.();
      const error = err as { message?: string; detail?: string };
      errorMessage.value = error.detail || error.message || t('webfig.bridge.err_create_bridge');
    } finally {
      isLoading.value = false;
    }
  }

  async function handleCreatePort() {
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/interfaces/bridge/ports`,
        newPort.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      statusMessage.value = intercepted
        ? (res.data as { detail?: string })?.detail || t('webfig.bridge.mc_port')
        : t('webfig.bridge.msg_port_added', { bridge: newPort.value.bridge });
      isCreatePortModalOpen.value = false;
      loadData(true);
    } catch (err: unknown) {
      webFigStore.stopSafeMode?.();
      const error = err as { message?: string; detail?: string };
      errorMessage.value = error.detail || error.message || t('webfig.bridge.err_add_port');
    } finally {
      isLoading.value = false;
    }
  }

  function openEditBridgeModal(bridge: BridgeRow) {
    editingBridgeId.value = bridge.id;
    editBridgeForm.value = {
      name: bridge.name,
      vlan_filtering: Boolean(bridge.vlan_filtering),
      protocol_mode: bridge.protocol_mode || 'rstp',
      mtu: Number(bridge.mtu || 1500),
      disabled: Boolean(bridge.disabled),
      comment: String(bridge.comment || ''),
    };
    isEditBridgeModalOpen.value = true;
  }

  async function handleUpdateBridge() {
    if (!editingBridgeId.value) return;
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/interfaces/bridge/${encodeURIComponent(editingBridgeId.value)}`,
        editBridgeForm.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      statusMessage.value = intercepted
        ? (res.data as { detail?: string })?.detail || t('webfig.bridge.mc_bridge_edit')
        : t('webfig.bridge.msg_bridge_updated', { name: editBridgeForm.value.name });
      isEditBridgeModalOpen.value = false;
      loadData(true);
    } catch (err: unknown) {
      webFigStore.stopSafeMode?.();
      const error = err as { message?: string; detail?: string };
      errorMessage.value = error.detail || error.message || t('webfig.bridge.err_update_bridge');
    } finally {
      isLoading.value = false;
    }
  }

  type BridgePendingConfirm =
    | { kind: 'delete-bridge'; bridge: BridgeRow }
    | { kind: 'delete-port'; port: BridgePortRow }
    | { kind: 'delete-vlan'; vlan: BridgeVlanRow };

  const pendingConfirm = ref<BridgePendingConfirm | null>(null);
  const isConfirmBusy = ref(false);

  const confirmModalTitle = computed(() => {
    const kind = pendingConfirm.value?.kind;
    if (kind === 'delete-bridge') return t('webfig.bridge.confirm_delete_bridge_title');
    if (kind === 'delete-port') return t('webfig.bridge.confirm_delete_port_title');
    if (kind === 'delete-vlan') return t('webfig.bridge.confirm_delete_vlan_title');
    return '';
  });

  const confirmModalMessage = computed(() => {
    const item = pendingConfirm.value;
    if (!item) return '';
    if (item.kind === 'delete-bridge') {
      return t('webfig.bridge.confirm_delete_bridge_msg', { name: item.bridge.name });
    }
    if (item.kind === 'delete-port') {
      return t('webfig.bridge.confirm_delete_port_msg', {
        iface: item.port.interface,
        bridge: item.port.bridge,
      });
    }
    return t('webfig.bridge.confirm_delete_vlan_msg', {
      vlanIds: item.vlan.vlan_ids || '',
      bridge: item.vlan.bridge,
    });
  });

  function handleDeleteBridge(bridge: BridgeRow) {
    pendingConfirm.value = { kind: 'delete-bridge', bridge };
  }

  async function executeDeleteBridge(bridge: BridgeRow) {
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const res = await http.delete(
        `/api/v1/routers/${routerId.value}/webfig/interfaces/bridge/${encodeURIComponent(bridge.id)}`,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      statusMessage.value = intercepted
        ? (res.data as { detail?: string })?.detail || t('webfig.bridge.mc_bridge_delete')
        : t('webfig.bridge.msg_bridge_deleted', { name: bridge.name });
      loadData(true);
    } catch (err: unknown) {
      webFigStore.stopSafeMode?.();
      const error = err as { message?: string; detail?: string };
      errorMessage.value = error.detail || error.message || t('webfig.bridge.err_delete_bridge');
    } finally {
      isLoading.value = false;
    }
  }

  function openEditPortModal(port: BridgePortRow) {
    editingPortId.value = port.id;
    editPortForm.value = {
      interface: port.interface,
      bridge: port.bridge,
      pvid: Number(port.pvid || 1),
      frame_types: port.frame_types || 'admit-all',
      hw: port.hw !== false && port.hw !== 'false',
      trusted: port.trusted === true || port.trusted === 'true',
      disabled: Boolean(port.disabled),
      comment: String(port.comment || ''),
    };
    isEditPortModalOpen.value = true;
  }

  async function handleUpdatePort() {
    if (!editingPortId.value) return;
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/interfaces/bridge/ports/${encodeURIComponent(editingPortId.value)}`,
        editPortForm.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      statusMessage.value = intercepted
        ? (res.data as { detail?: string })?.detail || t('webfig.bridge.mc_port_edit')
        : t('webfig.bridge.msg_port_updated', {
            iface: editPortForm.value.interface,
            bridge: editPortForm.value.bridge,
          });
      isEditPortModalOpen.value = false;
      loadData(true);
    } catch (err: unknown) {
      webFigStore.stopSafeMode?.();
      const error = err as { message?: string; detail?: string };
      errorMessage.value = error.detail || error.message || t('webfig.bridge.err_update_port');
    } finally {
      isLoading.value = false;
    }
  }

  function handleDeletePort(port: BridgePortRow) {
    pendingConfirm.value = { kind: 'delete-port', port };
  }

  async function executeDeletePort(port: BridgePortRow) {
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const res = await http.delete(
        `/api/v1/routers/${routerId.value}/webfig/interfaces/bridge/ports/${encodeURIComponent(port.id)}`,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      statusMessage.value = intercepted
        ? (res.data as { detail?: string })?.detail || t('webfig.bridge.mc_port_delete')
        : t('webfig.bridge.msg_port_deleted', {
            iface: port.interface,
            bridge: port.bridge,
          });
      loadData(true);
    } catch (err: unknown) {
      webFigStore.stopSafeMode?.();
      const error = err as { message?: string; detail?: string };
      errorMessage.value = error.detail || error.message || t('webfig.bridge.err_delete_port');
    } finally {
      isLoading.value = false;
    }
  }

  function openEditVlanModal(vlan: BridgeVlanRow) {
    editingVlanId.value = vlan.id;
    editVlanForm.value = {
      bridge: vlan.bridge,
      vlan_ids: String(vlan.vlan_ids || ''),
      tagged: String(vlan.tagged || ''),
      untagged: String(vlan.untagged || ''),
      comment: String(vlan.comment || ''),
      disabled: Boolean(vlan.disabled),
    };
    isEditVlanModalOpen.value = true;
  }

  async function handleUpdateVlan() {
    if (!editingVlanId.value) return;
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/interfaces/bridge/vlans/${encodeURIComponent(editingVlanId.value)}`,
        editVlanForm.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      statusMessage.value = intercepted
        ? (res.data as { detail?: string })?.detail || t('webfig.bridge.mc_vlan_edit')
        : t('webfig.bridge.msg_vlan_updated', { vlanIds: editVlanForm.value.vlan_ids });
      isEditVlanModalOpen.value = false;
      loadData(true);
    } catch (err: unknown) {
      webFigStore.stopSafeMode?.();
      const error = err as { message?: string; detail?: string };
      errorMessage.value = error.detail || error.message || t('webfig.bridge.err_update_vlan');
    } finally {
      isLoading.value = false;
    }
  }

  function openCreateVlanModal() {
    if (bridgesList.value.length > 0 && !newVlan.value.bridge) {
      newVlan.value.bridge = bridgesList.value[0].name;
    }
    isCreateVlanModalOpen.value = true;
  }

  function openCreateInterfaceVlanModal() {
    if (bridgesList.value.length > 0 && !newInterfaceVlan.value.interface) {
      newInterfaceVlan.value.interface = bridgesList.value[0].name;
    }
    isCreateInterfaceVlanModalOpen.value = true;
  }

  async function handleCreateVlan() {
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/interfaces/bridge/vlans`,
        newVlan.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      statusMessage.value = intercepted
        ? (res.data as { detail?: string })?.detail || t('webfig.bridge.mc_vlan_create')
        : t('webfig.bridge.msg_vlan_created', {
            vlanIds: newVlan.value.vlan_ids,
            bridge: newVlan.value.bridge,
          });
      isCreateVlanModalOpen.value = false;
      newVlan.value = {
        bridge: bridgesList.value[0]?.name || 'bridge',
        vlan_ids: '',
        tagged: '',
        untagged: '',
        comment: '',
        disabled: false,
      };
      loadData(true);
    } catch (err: unknown) {
      webFigStore.stopSafeMode?.();
      const error = err as {
        message?: string;
        detail?: string;
        response?: { data?: { detail?: string } };
      };
      errorMessage.value =
        error.response?.data?.detail ||
        error.detail ||
        error.message ||
        t('webfig.bridge.err_create_vlan');
    } finally {
      isLoading.value = false;
    }
  }

  function handleDeleteVlan(vlan: BridgeVlanRow) {
    pendingConfirm.value = { kind: 'delete-vlan', vlan };
  }

  async function executeDeleteVlan(vlan: BridgeVlanRow) {
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const res = await http.delete(
        `/api/v1/routers/${routerId.value}/webfig/interfaces/bridge/vlans/${vlan.id}`,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      statusMessage.value = intercepted
        ? (res.data as { detail?: string })?.detail || t('webfig.bridge.mc_vlan_delete')
        : t('webfig.bridge.msg_vlan_deleted', { vlanIds: vlan.vlan_ids || '' });
      loadData(true);
    } catch (err: unknown) {
      webFigStore.stopSafeMode?.();
      const error = err as {
        message?: string;
        detail?: string;
        response?: { data?: { detail?: string } };
      };
      errorMessage.value =
        error.response?.data?.detail ||
        error.detail ||
        error.message ||
        t('webfig.bridge.err_delete_vlan');
    } finally {
      isLoading.value = false;
    }
  }

  async function confirmPendingAction() {
    const item = pendingConfirm.value;
    if (!item) return;
    isConfirmBusy.value = true;
    try {
      if (item.kind === 'delete-bridge') {
        await executeDeleteBridge(item.bridge);
      } else if (item.kind === 'delete-port') {
        await executeDeletePort(item.port);
      } else {
        await executeDeleteVlan(item.vlan);
      }
    } finally {
      isConfirmBusy.value = false;
      pendingConfirm.value = null;
    }
  }

  async function handleCreateInterfaceVlan() {
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/interfaces/vlan`,
        newInterfaceVlan.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      statusMessage.value = intercepted
        ? (res.data as { detail?: string })?.detail || t('webfig.bridge.mc_iface_vlan_create')
        : t('webfig.bridge.msg_iface_vlan_created', {
            name: newInterfaceVlan.value.name,
            vlanId: newInterfaceVlan.value.vlan_id,
          });
      isCreateInterfaceVlanModalOpen.value = false;
      newInterfaceVlan.value = {
        name: `vlan${Number(newInterfaceVlan.value.vlan_id) + 10}`,
        vlan_id: Number(newInterfaceVlan.value.vlan_id) + 10,
        interface: bridgesList.value[0]?.name || 'bridge',
        mtu: 1500,
        comment: '',
      };
      loadData(true);
    } catch (err: unknown) {
      webFigStore.stopSafeMode?.();
      const error = err as {
        message?: string;
        detail?: string;
        response?: { data?: { detail?: string } };
      };
      errorMessage.value =
        error.response?.data?.detail ||
        error.detail ||
        error.message ||
        t('webfig.bridge.err_create_iface_vlan');
    } finally {
      isLoading.value = false;
    }
  }

  function setTab(tab: 'bridges' | 'ports' | 'vlans' | 'hosts') {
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
  <div class="bridge-view">
    <header class="view-header">
      <div>
        <h2 class="view-title">{{ t('webfig.bridge.title') }}</h2>
        <p class="view-subtitle">
          {{ t('webfig.bridge.subtitle') }}
        </p>
      </div>

      <div class="header-actions">
        <button
          v-if="activeTab === 'bridges'"
          type="button"
          class="btn-primary"
          @click="isCreateBridgeModalOpen = true"
        >
          {{ t('webfig.bridge.btn_create_bridge') }}
        </button>
        <button
          v-if="activeTab === 'ports'"
          type="button"
          class="btn-primary"
          @click="isCreatePortModalOpen = true"
        >
          {{ t('webfig.bridge.btn_add_port') }}
        </button>
        <button
          v-if="activeTab === 'vlans'"
          type="button"
          class="btn-primary"
          @click="openCreateVlanModal"
        >
          {{ t('webfig.bridge.btn_define_vlan') }}
        </button>
        <button
          v-if="activeTab === 'vlans'"
          type="button"
          class="btn-secondary"
          @click="openCreateInterfaceVlanModal"
        >
          {{ t('webfig.bridge.btn_subiface_8021q') }}
        </button>
        <button
          id="btn-webfig-refresh"
          type="button"
          class="btn-refresh font-tabular"
          :disabled="isLoading"
          :aria-label="t('webfig.bridge.aria_refresh')"
          @click="loadData(true)"
        >
          {{ isLoading ? `🔄 ${t('webfig.bridge.refreshing')}` : `🔄 ${t('common.refresh')}` }}
        </button>
      </div>
    </header>

    <div v-if="statusMessage" class="banner banner--success" role="status">
      {{ statusMessage }}
    </div>
    <div v-if="errorMessage" class="banner banner--error" role="alert">
      {{ errorMessage }}
    </div>

    <!-- Navegación por pestañas -->
    <nav class="tabs-nav" :aria-label="t('webfig.bridge.tabs_aria')">
      <button
        type="button"
        class="tab-btn"
        :class="{ 'tab-btn--active': activeTab === 'bridges' }"
        @click="setTab('bridges')"
      >
        🌉 {{ t('webfig.bridge.tab_bridges') }}
      </button>
      <button
        type="button"
        class="tab-btn"
        :class="{ 'tab-btn--active': activeTab === 'ports' }"
        @click="setTab('ports')"
      >
        🔌 {{ t('webfig.bridge.tab_ports') }}
      </button>
      <button
        type="button"
        class="tab-btn"
        :class="{ 'tab-btn--active': activeTab === 'vlans' }"
        @click="setTab('vlans')"
      >
        🏷️ {{ t('webfig.bridge.tab_vlans') }}
      </button>
      <button
        type="button"
        class="tab-btn"
        :class="{ 'tab-btn--active': activeTab === 'hosts' }"
        @click="setTab('hosts')"
      >
        💻 {{ t('webfig.bridge.tab_hosts') }}
      </button>
    </nav>

    <!-- Contenido según pestaña activa -->
    <div class="tab-content">
      <div v-if="activeTab === 'bridges'">
        <RgDataTable
          :columns="bridgeColumns"
          :rows="bridgesList"
          :caption="t('webfig.bridge.cap_bridges')"
          row-key="id"
        >
          <template #actions="{ row }">
            <div class="row-actions">
              <button
                type="button"
                class="btn-table-action"
                :title="t('webfig.bridge.act_edit_bridge')"
                :aria-label="t('webfig.bridge.act_edit_bridge')"
                @click="openEditBridgeModal(row as BridgeRow)"
              >
                ✏️ {{ t('common.edit') }}
              </button>
              <button
                type="button"
                class="btn-table-action btn-table-action--delete"
                :title="t('webfig.bridge.act_delete_bridge')"
                :aria-label="t('webfig.bridge.act_delete_bridge')"
                @click="handleDeleteBridge(row as BridgeRow)"
              >
                🗑️
              </button>
            </div>
          </template>
        </RgDataTable>
      </div>

      <div v-else-if="activeTab === 'ports'">
        <RgDataTable
          :columns="portColumns"
          :rows="portsList"
          :caption="t('webfig.bridge.cap_ports')"
          row-key="id"
        >
          <template #actions="{ row }">
            <div class="row-actions">
              <button
                type="button"
                class="btn-table-action"
                :title="t('webfig.bridge.act_edit_port_title')"
                :aria-label="t('webfig.bridge.act_edit_port_aria')"
                @click="openEditPortModal(row as BridgePortRow)"
              >
                ✏️ {{ t('common.edit') }}
              </button>
              <button
                type="button"
                class="btn-table-action btn-table-action--delete"
                :title="t('webfig.bridge.act_remove_port_title')"
                :aria-label="t('webfig.bridge.act_remove_port_aria')"
                @click="handleDeletePort(row as BridgePortRow)"
              >
                ⏏ {{ t('webfig.bridge.act_remove_port') }}
              </button>
            </div>
          </template>
        </RgDataTable>
      </div>

      <div v-else-if="activeTab === 'vlans'">
        <RgDataTable
          :columns="vlanColumns"
          :rows="vlansList"
          :caption="t('webfig.bridge.cap_vlans')"
          row-key="id"
        >
          <template #actions="{ row }">
            <div class="row-actions">
              <button
                type="button"
                class="btn-table-action"
                :title="t('webfig.bridge.act_edit_vlan')"
                :aria-label="t('webfig.bridge.act_edit_vlan')"
                @click="openEditVlanModal(row as BridgeVlanRow)"
              >
                ✏️ {{ t('common.edit') }}
              </button>
              <button
                type="button"
                class="btn-table-action btn-table-action--delete"
                :title="t('webfig.bridge.act_delete_vlan')"
                :aria-label="t('webfig.bridge.act_delete_vlan')"
                @click="handleDeleteVlan(row as BridgeVlanRow)"
              >
                🗑️
              </button>
            </div>
          </template>
        </RgDataTable>
      </div>

      <div v-else-if="activeTab === 'hosts'">
        <RgDataTable
          :columns="hostColumns"
          :rows="hostsList"
          :caption="t('webfig.bridge.cap_hosts')"
          row-key="id"
        />
      </div>
    </div>

    <!-- Modal Crear Bridge -->
    <div
      v-if="isCreateBridgeModalOpen"
      class="modal-backdrop"
      @click.self="isCreateBridgeModalOpen = false"
    >
      <div class="modal-card" role="dialog" aria-labelledby="modal-bridge-title" aria-modal="true">
        <header class="modal-header">
          <h2 id="modal-bridge-title">{{ t('webfig.bridge.modal_create_bridge_title') }}</h2>
          <button
            type="button"
            class="btn-close"
            :aria-label="t('common.close')"
            @click="isCreateBridgeModalOpen = false"
          >
            ✕
          </button>
        </header>
        <form class="modal-form" @submit.prevent="handleCreateBridge">
          <div class="form-group">
            <label for="bridge-name">{{ t('webfig.bridge.lbl_bridge_name') }}</label>
            <input
              id="bridge-name"
              v-model="newBridge.name"
              required
              :placeholder="t('webfig.bridge.ph_bridge_name')"
            />
          </div>
          <div class="form-group">
            <label for="bridge-protocol">{{ t('webfig.bridge.lbl_stp_proto') }}</label>
            <select id="bridge-protocol" v-model="newBridge.protocol_mode">
              <option value="rstp">{{ t('webfig.bridge.opt_rstp_default') }}</option>
              <option value="stp">{{ t('webfig.bridge.opt_stp') }}</option>
              <option value="mstp">{{ t('webfig.bridge.opt_mstp') }}</option>
              <option value="none">{{ t('webfig.bridge.opt_none_stp') }}</option>
            </select>
          </div>
          <div class="form-group form-group--checkbox">
            <label>
              <input v-model="newBridge.vlan_filtering" type="checkbox" />
              {{ t('webfig.bridge.lbl_vlan_filtering') }}
            </label>
          </div>
          <div class="form-group">
            <label for="bridge-comment">{{ t('common.comment') }}</label>
            <input
              id="bridge-comment"
              v-model="newBridge.comment"
              :placeholder="t('webfig.bridge.ph_bridge_comment')"
            />
          </div>
          <footer class="modal-footer">
            <button type="button" class="btn-secondary" @click="isCreateBridgeModalOpen = false">
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-primary" :disabled="isLoading">
              {{ t('webfig.bridge.btn_create_safemode') }}
            </button>
          </footer>
        </form>
      </div>
    </div>

    <!-- Modal Agregar Puerto -->
    <div
      v-if="isCreatePortModalOpen"
      class="modal-backdrop"
      @click.self="isCreatePortModalOpen = false"
    >
      <div class="modal-card" role="dialog" aria-labelledby="modal-port-title" aria-modal="true">
        <header class="modal-header">
          <h2 id="modal-port-title">{{ t('webfig.bridge.modal_add_port_title') }}</h2>
          <button
            type="button"
            class="btn-close"
            :aria-label="t('common.close')"
            @click="isCreatePortModalOpen = false"
          >
            ✕
          </button>
        </header>
        <form class="modal-form" @submit.prevent="handleCreatePort">
          <div class="form-group">
            <label for="port-iface">{{ t('webfig.bridge.lbl_phys_iface') }}</label>
            <input
              id="port-iface"
              v-model="newPort.interface"
              required
              :placeholder="t('webfig.bridge.ph_phys_iface')"
            />
          </div>
          <div class="form-group">
            <label for="port-bridge">{{ t('webfig.bridge.lbl_dest_bridge') }}</label>
            <input
              id="port-bridge"
              v-model="newPort.bridge"
              required
              :placeholder="t('webfig.bridge.ph_bridge_name')"
            />
          </div>
          <div class="form-group">
            <label for="port-pvid">{{ t('webfig.bridge.lbl_pvid') }}</label>
            <input
              id="port-pvid"
              v-model.number="newPort.pvid"
              type="number"
              min="1"
              max="4094"
              required
            />
          </div>
          <div class="form-group">
            <label for="port-frame-types">{{ t('webfig.bridge.lbl_frame_types') }}</label>
            <select id="port-frame-types" v-model="newPort.frame_types">
              <option value="admit-all">{{ t('webfig.bridge.opt_admit_all') }}</option>
              <option value="admit-only-untagged-and-priority-tagged">
                {{ t('webfig.bridge.opt_untagged_only') }}
              </option>
              <option value="admit-only-vlan-tagged">
                {{ t('webfig.bridge.opt_tagged_only') }}
              </option>
            </select>
          </div>
          <div class="form-group form-group--checkbox">
            <label>
              <input v-model="newPort.ingress_filtering" type="checkbox" />
              {{ t('webfig.bridge.lbl_ingress_filtering') }}
            </label>
          </div>
          <footer class="modal-footer">
            <button type="button" class="btn-secondary" @click="isCreatePortModalOpen = false">
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-primary" :disabled="isLoading">
              {{ t('webfig.bridge.btn_assign_safemode') }}
            </button>
          </footer>
        </form>
      </div>
    </div>

    <!-- Modal Definir VLAN en Bridge (/interface/bridge/vlan) -->
    <div
      v-if="isCreateVlanModalOpen"
      class="modal-backdrop"
      @click.self="isCreateVlanModalOpen = false"
    >
      <div class="modal-card" role="dialog" aria-labelledby="modal-vlan-title" aria-modal="true">
        <header class="modal-header">
          <h2 id="modal-vlan-title">{{ t('webfig.bridge.modal_define_vlan_title') }}</h2>
          <button
            type="button"
            class="btn-close"
            :aria-label="t('common.close')"
            @click="isCreateVlanModalOpen = false"
          >
            ✕
          </button>
        </header>
        <form class="modal-form" @submit.prevent="handleCreateVlan">
          <div class="form-group">
            <label for="vlan-bridge">{{ t('webfig.bridge.lbl_dest_bridge') }}</label>
            <select id="vlan-bridge" v-model="newVlan.bridge" required>
              <option v-for="b in bridgesList" :key="b.name" :value="b.name">
                {{ b.name }}
              </option>
              <option v-if="bridgesList.length === 0" value="bridge">bridge</option>
            </select>
          </div>
          <div class="form-group">
            <label for="vlan-ids">{{ t('webfig.bridge.lbl_vlan_ids_range') }}</label>
            <input
              id="vlan-ids"
              v-model="newVlan.vlan_ids"
              required
              :placeholder="t('webfig.bridge.ph_vlan_ids')"
            />
            <small class="form-help">{{ t('webfig.bridge.help_vlan_ids') }}</small>
          </div>
          <div class="form-group">
            <label for="vlan-tagged">{{ t('webfig.bridge.lbl_tagged_ports_trunk') }}</label>
            <input
              id="vlan-tagged"
              v-model="newVlan.tagged"
              :placeholder="t('webfig.bridge.ph_tagged_ports')"
            />
            <small class="form-help">{{ t('webfig.bridge.help_tagged_ports') }}</small>
          </div>
          <div class="form-group">
            <label for="vlan-untagged">{{ t('webfig.bridge.lbl_untagged_ports_access') }}</label>
            <input
              id="vlan-untagged"
              v-model="newVlan.untagged"
              :placeholder="t('webfig.bridge.ph_untagged_ports')"
            />
            <small class="form-help">{{ t('webfig.bridge.help_untagged_ports') }}</small>
          </div>
          <div class="form-group">
            <label for="vlan-comment">{{ t('common.comment') }}</label>
            <input
              id="vlan-comment"
              v-model="newVlan.comment"
              :placeholder="t('webfig.bridge.ph_vlan_comment')"
            />
          </div>
          <footer class="modal-footer">
            <button type="button" class="btn-secondary" @click="isCreateVlanModalOpen = false">
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-primary" :disabled="isLoading">
              {{ t('webfig.bridge.btn_define_safemode') }}
            </button>
          </footer>
        </form>
      </div>
    </div>

    <!-- Modal Crear Subinterfaz VLAN 802.1Q (/interface/vlan) -->
    <div
      v-if="isCreateInterfaceVlanModalOpen"
      class="modal-backdrop"
      @click.self="isCreateInterfaceVlanModalOpen = false"
    >
      <div
        class="modal-card"
        role="dialog"
        aria-labelledby="modal-iface-vlan-title"
        aria-modal="true"
      >
        <header class="modal-header">
          <h2 id="modal-iface-vlan-title">
            {{ t('webfig.bridge.modal_create_iface_vlan_title') }}
          </h2>
          <button
            type="button"
            class="btn-close"
            :aria-label="t('common.close')"
            @click="isCreateInterfaceVlanModalOpen = false"
          >
            ✕
          </button>
        </header>
        <form class="modal-form" @submit.prevent="handleCreateInterfaceVlan">
          <div class="form-group">
            <label for="iface-vlan-name">{{ t('webfig.bridge.lbl_subiface_name') }}</label>
            <input
              id="iface-vlan-name"
              v-model="newInterfaceVlan.name"
              required
              :placeholder="t('webfig.bridge.ph_subiface_name')"
            />
          </div>
          <div class="form-group">
            <label for="iface-vlan-id">{{ t('webfig.bridge.lbl_vlan_id_tag') }}</label>
            <input
              id="iface-vlan-id"
              v-model.number="newInterfaceVlan.vlan_id"
              type="number"
              min="1"
              max="4094"
              required
            />
          </div>
          <div class="form-group">
            <label for="iface-vlan-parent">{{ t('webfig.bridge.lbl_parent_iface') }}</label>
            <input
              id="iface-vlan-parent"
              v-model="newInterfaceVlan.interface"
              required
              :placeholder="t('webfig.bridge.ph_parent_iface')"
            />
          </div>
          <div class="form-group">
            <label for="iface-vlan-mtu">MTU:</label>
            <input
              id="iface-vlan-mtu"
              v-model.number="newInterfaceVlan.mtu"
              type="number"
              min="68"
              max="65535"
              placeholder="1500"
            />
          </div>
          <div class="form-group">
            <label for="iface-vlan-comment">{{ t('common.comment') }}</label>
            <input
              id="iface-vlan-comment"
              v-model="newInterfaceVlan.comment"
              :placeholder="t('webfig.bridge.ph_subiface_comment')"
            />
          </div>
          <footer class="modal-footer">
            <button
              type="button"
              class="btn-secondary"
              @click="isCreateInterfaceVlanModalOpen = false"
            >
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-primary" :disabled="isLoading">
              {{ t('webfig.bridge.btn_create_safemode') }}
            </button>
          </footer>
        </form>
      </div>
    </div>

    <!-- Modal Editar Bridge -->
    <div
      v-if="isEditBridgeModalOpen"
      class="modal-backdrop"
      @click.self="isEditBridgeModalOpen = false"
    >
      <div
        class="modal-card"
        role="dialog"
        aria-labelledby="modal-edit-bridge-title"
        aria-modal="true"
      >
        <header class="modal-header">
          <h2 id="modal-edit-bridge-title">
            {{ t('webfig.bridge.modal_edit_bridge_title', { name: editBridgeForm.name }) }}
          </h2>
          <button
            type="button"
            class="btn-close"
            :aria-label="t('common.close')"
            @click="isEditBridgeModalOpen = false"
          >
            ✕
          </button>
        </header>
        <form class="modal-form" @submit.prevent="handleUpdateBridge">
          <div class="form-group">
            <label for="edit-bridge-name">{{ t('webfig.bridge.lbl_bridge_name') }}</label>
            <input id="edit-bridge-name" v-model="editBridgeForm.name" required />
          </div>
          <div class="form-group">
            <label for="edit-bridge-protocol">{{ t('webfig.bridge.lbl_stp_proto') }}</label>
            <select id="edit-bridge-protocol" v-model="editBridgeForm.protocol_mode">
              <option value="rstp">{{ t('webfig.bridge.opt_rstp') }}</option>
              <option value="stp">{{ t('webfig.bridge.opt_stp') }}</option>
              <option value="mstp">MSTP</option>
              <option value="none">{{ t('webfig.bridge.opt_none_stp') }}</option>
            </select>
          </div>
          <div class="form-group">
            <label for="edit-bridge-mtu">MTU:</label>
            <input
              id="edit-bridge-mtu"
              v-model.number="editBridgeForm.mtu"
              type="number"
              min="68"
              max="65535"
            />
          </div>
          <div class="form-group form-group--checkbox">
            <label>
              <input v-model="editBridgeForm.vlan_filtering" type="checkbox" />
              {{ t('webfig.bridge.lbl_vlan_filtering') }}
            </label>
          </div>
          <div class="form-group form-group--checkbox">
            <label>
              <input v-model="editBridgeForm.disabled" type="checkbox" />
              {{ t('webfig.bridge.lbl_disabled_checkbox') }}
            </label>
          </div>
          <div class="form-group">
            <label for="edit-bridge-comment">{{ t('common.comment') }}</label>
            <input id="edit-bridge-comment" v-model="editBridgeForm.comment" />
          </div>
          <footer class="modal-footer">
            <button type="button" class="btn-secondary" @click="isEditBridgeModalOpen = false">
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-primary" :disabled="isLoading">
              {{ t('common.save_changes') }}
            </button>
          </footer>
        </form>
      </div>
    </div>

    <!-- Modal Editar Puerto de Bridge -->
    <div
      v-if="isEditPortModalOpen"
      class="modal-backdrop"
      @click.self="isEditPortModalOpen = false"
    >
      <div
        class="modal-card"
        role="dialog"
        aria-labelledby="modal-edit-port-title"
        aria-modal="true"
      >
        <header class="modal-header">
          <h2 id="modal-edit-port-title">
            {{ t('webfig.bridge.modal_edit_port_title', { iface: editPortForm.interface }) }}
          </h2>
          <button
            type="button"
            class="btn-close"
            :aria-label="t('common.close')"
            @click="isEditPortModalOpen = false"
          >
            ✕
          </button>
        </header>
        <form class="modal-form" @submit.prevent="handleUpdatePort">
          <div class="form-group">
            <label for="edit-port-iface">{{ t('webfig.bridge.lbl_phys_iface') }}</label>
            <input id="edit-port-iface" v-model="editPortForm.interface" required />
          </div>
          <div class="form-group">
            <label for="edit-port-bridge">{{ t('webfig.bridge.lbl_dest_bridge') }}</label>
            <input id="edit-port-bridge" v-model="editPortForm.bridge" required />
          </div>
          <div class="form-group">
            <label for="edit-port-pvid">{{ t('webfig.bridge.lbl_pvid') }}</label>
            <input
              id="edit-port-pvid"
              v-model.number="editPortForm.pvid"
              type="number"
              min="1"
              max="4094"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-port-frame-types">{{ t('webfig.bridge.lbl_frame_types') }}</label>
            <select id="edit-port-frame-types" v-model="editPortForm.frame_types">
              <option value="admit-all">{{ t('webfig.bridge.opt_admit_all') }}</option>
              <option value="admit-only-untagged-and-priority-tagged">
                {{ t('webfig.bridge.opt_untagged_only') }}
              </option>
              <option value="admit-only-vlan-tagged">
                {{ t('webfig.bridge.opt_tagged_only') }}
              </option>
            </select>
          </div>
          <div class="form-group form-group--checkbox">
            <label>
              <input v-model="editPortForm.hw" type="checkbox" />
              {{ t('webfig.bridge.lbl_hw_offload') }}
            </label>
          </div>
          <div class="form-group">
            <label for="edit-port-comment">{{ t('common.comment') }}</label>
            <input id="edit-port-comment" v-model="editPortForm.comment" />
          </div>
          <footer class="modal-footer">
            <button type="button" class="btn-secondary" @click="isEditPortModalOpen = false">
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-primary" :disabled="isLoading">
              {{ t('common.save_changes') }}
            </button>
          </footer>
        </form>
      </div>
    </div>

    <!-- Modal Editar VLAN de Bridge -->
    <div
      v-if="isEditVlanModalOpen"
      class="modal-backdrop"
      @click.self="isEditVlanModalOpen = false"
    >
      <div
        class="modal-card"
        role="dialog"
        aria-labelledby="modal-edit-vlan-title"
        aria-modal="true"
      >
        <header class="modal-header">
          <h2 id="modal-edit-vlan-title">{{ t('webfig.bridge.modal_edit_vlan_title') }}</h2>
          <button
            type="button"
            class="btn-close"
            :aria-label="t('common.close')"
            @click="isEditVlanModalOpen = false"
          >
            ✕
          </button>
        </header>
        <form class="modal-form" @submit.prevent="handleUpdateVlan">
          <div class="form-group">
            <label for="edit-vlan-ids">VLAN IDs:</label>
            <input id="edit-vlan-ids" v-model="editVlanForm.vlan_ids" required />
          </div>
          <div class="form-group">
            <label for="edit-vlan-tagged">{{ t('webfig.bridge.lbl_tagged_ports') }}</label>
            <input id="edit-vlan-tagged" v-model="editVlanForm.tagged" />
          </div>
          <div class="form-group">
            <label for="edit-vlan-untagged">{{ t('webfig.bridge.lbl_untagged_ports') }}</label>
            <input id="edit-vlan-untagged" v-model="editVlanForm.untagged" />
          </div>
          <div class="form-group">
            <label for="edit-vlan-comment">{{ t('common.comment') }}</label>
            <input id="edit-vlan-comment" v-model="editVlanForm.comment" />
          </div>
          <footer class="modal-footer">
            <button type="button" class="btn-secondary" @click="isEditVlanModalOpen = false">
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
      :is-open="Boolean(pendingConfirm)"
      :title="confirmModalTitle"
      :message="confirmModalMessage"
      variant="danger"
      :is-busy="isConfirmBusy"
      @confirm="confirmPendingAction"
      @cancel="pendingConfirm = null"
    />
  </div>
</template>

<style scoped>
  .bridge-view {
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
  .form-group input,
  .form-group select {
    background: var(--rg-bg-input, #0f172a);
    color: var(--rg-text-primary, #f8fafc);
    border: 1px solid var(--rg-border-grid, #334155);
    border-radius: 6px;
    padding: 8px 12px;
  }
  .form-group--checkbox label {
    display: flex;
    align-items: center;
    gap: 8px;
    cursor: pointer;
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
