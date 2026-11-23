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
  import type { TableColumn, BgpSessionItem } from '@/types';
  import RgDataTable from '@/components/common/RgDataTable.vue';
  import RgConfirmModal from '@/components/common/RgConfirmModal.vue';

  const { t } = useI18n();

  interface OspfNeighborItem extends Record<string, unknown> {
    id: string;
    instance: string;
    router_id: string;
    address: string;
    interface: string;
    state: string;
    priority: number;
  }

  interface StaticRouteItem extends Record<string, unknown> {
    id: string;
    dst_address: string;
    gateway: string;
    distance: number;
    routing_table: string;
    check_gateway?: string;
    comment?: string;
    disabled?: boolean;
    active?: boolean;
    dynamic?: boolean;
  }

  const route = useRoute();
  const webFigStore = useWebFigStore();
  const routerId = computed(() => String(route.params.routerId || ''));

  type RoutingTab = 'bgp' | 'ospf' | 'routes' | 'policy-routing' | 'filters' | 'bfd';
  const activeTab = ref<RoutingTab>('bgp');
  const isLoading = ref(false);
  const actionMessage = ref('');
  const errorMessage = ref('');

  // Colecciones
  const bgpSessions = ref<BgpSessionItem[]>([]);
  const bgpTemplates = ref<WebFigDynamic[]>([]);
  const bgpAdvertisements = ref<WebFigDynamic[]>([]);
  const ospfNeighbors = ref<OspfNeighborItem[]>([]);
  const ospfInstances = ref<WebFigDynamic[]>([]);
  const ospfAreas = ref<WebFigDynamic[]>([]);
  const ospfInterfaceTemplates = ref<WebFigDynamic[]>([]);
  const staticRoutes = ref<StaticRouteItem[]>([]);
  const routingTables = ref<WebFigDynamic[]>([]);
  const routingRules = ref<WebFigDynamic[]>([]);
  const routingFilters = ref<WebFigDynamic[]>([]);
  const bfdSessions = ref<WebFigDynamic[]>([]);

  // BGP Looking Glass State
  const lgMode = ref<'route' | 'advertised'>('route');
  const lgDstPrefix = ref('1.1.1.0/24');
  const lgPeerName = ref('');
  const lgRouteResult = ref<WebFigDynamic | null>(null);
  const lgAdvResult = ref<WebFigDynamic | null>(null);
  const isLgLoading = ref(false);

  // Modales
  const isFilterModalOpen = ref(false);
  const newFilter = ref({
    chain: 'bgp-in',
    rule: 'if (dst == 10.0.0.0/8) { accept; }',
    disabled: false,
  });

  // Modales
  const isRouteModalOpen = ref(false);
  const newRoute = ref({
    dst_address: '0.0.0.0/0',
    gateway: '',
    distance: 1,
    routing_table: 'main',
    check_gateway: 'none',
    comment: '',
    disabled: false,
  });
  const isEditRouteModalOpen = ref(false);
  const editingRouteId = ref('');
  const editRouteForm = ref({
    dst_address: '',
    gateway: '',
    distance: 1,
    routing_table: 'main',
    check_gateway: 'none',
    comment: '',
    disabled: false,
  });

  const isBgpModalOpen = ref(false);
  const newBgp = ref({
    name: 'peer-isp',
    remote_address: '',
    remote_as: 65001,
    local_as: 65000,
    templates: 'default',
    connect: true,
    listen: true,
  });
  const isEditBgpModalOpen = ref(false);
  const editingBgpId = ref('');
  const editBgpForm = ref({
    name: '',
    remote_address: '',
    remote_as: 65001,
    disabled: false,
  });

  const isTableModalOpen = ref(false);
  const newTable = ref({ name: 'to_wan2', fib: true });
  const isEditTableModalOpen = ref(false);
  const editingTableId = ref('');
  const editTableForm = ref({ name: '', fib: true, comment: '' });

  const isRuleModalOpen = ref(false);
  const newRule = ref({
    src_address: '192.168.88.100/32',
    action: 'lookup-only-in-table',
    table: 'to_wan2',
  });
  const isEditRuleModalOpen = ref(false);
  const editingRuleId = ref('');
  const editRuleForm = ref({
    src_address: '',
    dst_address: '',
    action: 'lookup-only-in-table',
    table: 'to_wan2',
    comment: '',
  });

  const bgpColumns = computed<TableColumn<BgpSessionItem>[]>(() => [
    { key: 'name', label: t('webfig.routing.col_bgp_session'), sortable: true },
    { key: 'remote_address', label: 'Remote IP' },
    { key: 'remote_as', label: 'Remote AS', align: 'center' },
    {
      key: 'state',
      label: t('common.status'),
      formatter: (row) => (row.state ? row.state.toUpperCase() : 'UNKNOWN'),
    },
    { key: 'prefixes_received', label: t('webfig.routing.col_prefixes_rx'), align: 'right' },
    { key: 'uptime', label: 'Uptime', align: 'right' },
    { key: 'actions', label: t('common.actions'), align: 'center' },
  ]);

  const ospfColumns = computed<TableColumn<OspfNeighborItem>[]>(() => [
    { key: 'instance', label: t('webfig.routing.col_instance') },
    { key: 'router_id', label: 'Router ID' },
    { key: 'address', label: t('webfig.routing.col_ip_addr') },
    { key: 'interface', label: t('webfig.routing.col_interface') },
    { key: 'state', label: t('common.status'), align: 'center' },
    { key: 'priority', label: t('webfig.routing.col_priority'), align: 'center' },
  ]);

  async function loadRoutingData(forceRefresh = false) {
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const query = forceRefresh ? '?refresh=true' : '';
      if (activeTab.value === 'bgp') {
        const [res, tplRes, advRes] = await Promise.all([
          http.get<
            | BgpSessionItem[]
            | { sessions?: BgpSessionItem[]; peers?: BgpSessionItem[]; items?: BgpSessionItem[] }
          >(`/api/v1/routers/${routerId.value}/webfig/routing/bgp/sessions${query}`),
          http
            .get<WebFigDynamic[]>(
              `/api/v1/routers/${routerId.value}/webfig/routing/bgp/templates${query}`,
            )
            .catch(() => ({ data: [] as WebFigDynamic[] })),
          http
            .get<WebFigDynamic[]>(
              `/api/v1/routers/${routerId.value}/webfig/routing/bgp/advertisements${query}`,
            )
            .catch(() => ({ data: [] as WebFigDynamic[] })),
        ]);
        const data = res.data;
        bgpSessions.value = Array.isArray(data)
          ? data
          : data?.sessions || data?.peers || data?.items || [];
        bgpTemplates.value = Array.isArray(tplRes.data) ? tplRes.data : [];
        bgpAdvertisements.value = Array.isArray(advRes.data) ? advRes.data : [];
      } else if (activeTab.value === 'ospf') {
        const [res, instRes, areasRes, ifTplRes] = await Promise.all([
          http.get<OspfNeighborItem[] | { items?: OspfNeighborItem[] }>(
            `/api/v1/routers/${routerId.value}/webfig/routing/ospf/neighbors${query}`,
          ),
          http
            .get<WebFigDynamic[]>(
              `/api/v1/routers/${routerId.value}/webfig/routing/ospf/instances${query}`,
            )
            .catch(() => ({ data: [] as WebFigDynamic[] })),
          http
            .get<WebFigDynamic[]>(
              `/api/v1/routers/${routerId.value}/webfig/routing/ospf/areas${query}`,
            )
            .catch(() => ({ data: [] as WebFigDynamic[] })),
          http
            .get<WebFigDynamic[]>(
              `/api/v1/routers/${routerId.value}/webfig/routing/ospf/interface-templates${query}`,
            )
            .catch(() => ({ data: [] as WebFigDynamic[] })),
        ]);
        ospfNeighbors.value = Array.isArray(res.data) ? res.data : res.data?.items || [];
        ospfInstances.value = Array.isArray(instRes.data) ? instRes.data : [];
        ospfAreas.value = Array.isArray(areasRes.data) ? areasRes.data : [];
        ospfInterfaceTemplates.value = Array.isArray(ifTplRes.data) ? ifTplRes.data : [];
      } else if (activeTab.value === 'routes') {
        const res = await http.get<WebFigDynamic[] | { items?: WebFigDynamic[] }>(
          `/api/v1/routers/${routerId.value}/webfig/ip/routes${query}`,
        );
        const items = Array.isArray(res.data) ? res.data : res.data?.items || [];
        staticRoutes.value = items.map((r: WebFigDynamic) => ({
          ...r,
          id: String(r.id || r['.id'] || ''),
          dst_address: String(r.dst_address || r['dst-address'] || '0.0.0.0/0'),
          gateway: String(r.gateway || ''),
          distance: Number(r.distance || 1),
          routing_table: String(r.routing_table || r['routing-table'] || 'main'),
          check_gateway: String(r.check_gateway || r['check-gateway'] || 'none'),
          disabled: r.disabled === 'true' || r.disabled === true,
          active: r.active === 'true' || r.active === true,
          dynamic: r.dynamic === 'true' || r.dynamic === true,
        }));
      } else if (activeTab.value === 'policy-routing') {
        const resT = await http.get<WebFigDynamic[] | { items?: WebFigDynamic[] }>(
          `/api/v1/routers/${routerId.value}/webfig/routing/tables${query}`,
        );
        routingTables.value = Array.isArray(resT.data) ? resT.data : resT.data?.items || [];
        const resR = await http.get<WebFigDynamic[] | { items?: WebFigDynamic[] }>(
          `/api/v1/routers/${routerId.value}/webfig/routing/rules${query}`,
        );
        routingRules.value = Array.isArray(resR.data) ? resR.data : resR.data?.items || [];
      } else if (activeTab.value === 'filters') {
        const resF = await http.get<WebFigDynamic[]>(
          `/api/v1/routers/${routerId.value}/webfig/routing/filters/rules${query}`,
        );
        routingFilters.value = Array.isArray(resF.data) ? resF.data : [];
      } else if (activeTab.value === 'bfd') {
        const resBfd = await http.get<WebFigDynamic[]>(
          `/api/v1/routers/${routerId.value}/webfig/routing/bfd/sessions${query}`,
        );
        bfdSessions.value = Array.isArray(resBfd.data) ? resBfd.data : [];
      }
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.routing.err_load');
    } finally {
      isLoading.value = false;
    }
  }

  // --- BGP Looking Glass Queries ---
  async function handleQueryLookingGlassRoute() {
    if (!lgDstPrefix.value) return;
    isLgLoading.value = true;
    lgRouteResult.value = null;
    try {
      const res = await http.get<WebFigDynamic>(
        `/api/v1/bgp/looking-glass/route?router_id=${routerId.value}&dst_prefix=${encodeURIComponent(lgDstPrefix.value)}`,
      );
      lgRouteResult.value = res.data;
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || t('webfig.routing.err_lg_route');
    } finally {
      isLgLoading.value = false;
    }
  }

  async function handleQueryLookingGlassAdvertised() {
    if (!lgPeerName.value) return;
    isLgLoading.value = true;
    lgAdvResult.value = null;
    try {
      const res = await http.get<WebFigDynamic>(
        `/api/v1/bgp/looking-glass/advertised?router_id=${routerId.value}&peer_name=${encodeURIComponent(lgPeerName.value)}`,
      );
      lgAdvResult.value = res.data;
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || t('webfig.routing.err_lg_adv');
    } finally {
      isLgLoading.value = false;
    }
  }

  type RoutingPendingConfirm =
    | { kind: 'delete-filter'; ruleId: string }
    | { kind: 'delete-route'; route: StaticRouteItem }
    | { kind: 'delete-bgp'; peer: WebFigDynamic }
    | { kind: 'delete-table'; tbl: WebFigDynamic }
    | { kind: 'delete-rule'; rule: WebFigDynamic };

  const pendingConfirm = ref<RoutingPendingConfirm | null>(null);
  const isConfirmBusy = ref(false);

  const confirmModalTitle = computed(() => {
    const kind = pendingConfirm.value?.kind;
    if (kind === 'delete-filter') return t('webfig.routing.confirm_delete_filter_title');
    if (kind === 'delete-route') return t('webfig.routing.confirm_delete_route_title');
    if (kind === 'delete-bgp') return t('webfig.routing.confirm_delete_bgp_title');
    if (kind === 'delete-table') return t('webfig.routing.confirm_delete_table_title');
    if (kind === 'delete-rule') return t('webfig.routing.confirm_delete_pbr_title');
    return '';
  });

  const confirmModalMessage = computed(() => {
    const item = pendingConfirm.value;
    if (!item) return '';
    if (item.kind === 'delete-filter') return t('webfig.routing.confirm_delete_filter_msg');
    if (item.kind === 'delete-route') {
      return t('webfig.routing.confirm_delete_route_msg', { dst: item.route.dst_address });
    }
    if (item.kind === 'delete-bgp') {
      return t('webfig.routing.confirm_delete_bgp_msg', { name: String(item.peer.name || '') });
    }
    if (item.kind === 'delete-table') {
      return t('webfig.routing.confirm_delete_table_msg', { name: String(item.tbl.name || '') });
    }
    return t('webfig.routing.confirm_delete_pbr_msg', { table: String(item.rule.table || '') });
  });

  async function handleCreateFilterRule() {
    try {
      await http.post(
        `/api/v1/routers/${routerId.value}/webfig/routing/filters/rules`,
        newFilter.value,
      );
      isFilterModalOpen.value = false;
      await loadRoutingData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || t('webfig.routing.err_create_filter');
    }
  }

  function handleDeleteFilterRule(ruleId: string) {
    pendingConfirm.value = { kind: 'delete-filter', ruleId };
  }

  async function executeDeleteFilterRule(ruleId: string) {
    try {
      await http.delete(`/api/v1/routers/${routerId.value}/webfig/routing/filters/rules/${ruleId}`);
      await loadRoutingData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || t('webfig.routing.err_delete_filter');
    }
  }

  // --- Operaciones de Rutas Estáticas ---
  async function handleCreateRoute() {
    try {
      const res = await http.post(`/api/v1/routers/${routerId.value}/webfig/ip/routes`, {
        dst_address: newRoute.value.dst_address,
        gateway: newRoute.value.gateway,
        distance: Number(newRoute.value.distance),
        routing_table: newRoute.value.routing_table,
        check_gateway:
          newRoute.value.check_gateway !== 'none' ? newRoute.value.check_gateway : undefined,
        comment: newRoute.value.comment || undefined,
        disabled: newRoute.value.disabled,
      });
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res.data as { detail?: string })?.detail || t('webfig.routing.mc_generic')
        : t('webfig.routing.msg_route_created', { dst: newRoute.value.dst_address });
      isRouteModalOpen.value = false;
      loadRoutingData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      webFigStore.stopSafeMode?.();
      errorMessage.value = err?.detail || err?.message || t('webfig.routing.err_create_route');
    }
  }

  async function handleToggleRoute(r: StaticRouteItem) {
    try {
      const res = await http.patch(`/api/v1/routers/${routerId.value}/webfig/ip/routes/${r.id}`, {
        disabled: !r.disabled,
      });
      webFigStore.handleMutationResponse(res, 60);
      loadRoutingData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      webFigStore.stopSafeMode?.();
      errorMessage.value = err?.detail || t('webfig.routing.err_toggle_route');
    }
  }

  function handleDeleteRoute(r: StaticRouteItem) {
    pendingConfirm.value = { kind: 'delete-route', route: r };
  }

  async function executeDeleteRoute(r: StaticRouteItem) {
    try {
      const res = await http.delete(`/api/v1/routers/${routerId.value}/webfig/ip/routes/${r.id}`);
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res.data as { detail?: string })?.detail || t('webfig.routing.mc_generic')
        : t('webfig.routing.msg_route_deleted', { dst: r.dst_address });
      loadRoutingData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      webFigStore.stopSafeMode?.();
      errorMessage.value = err?.detail || t('webfig.routing.err_delete_route');
    }
  }

  function openEditRouteModal(r: StaticRouteItem) {
    editingRouteId.value = r.id;
    editRouteForm.value = {
      dst_address: r.dst_address,
      gateway: r.gateway,
      distance: Number(r.distance || 1),
      routing_table: r.routing_table || 'main',
      check_gateway: r.check_gateway || 'none',
      comment: String(r.comment || ''),
      disabled: Boolean(r.disabled),
    };
    isEditRouteModalOpen.value = true;
  }

  async function handleUpdateRoute() {
    if (!editingRouteId.value) return;
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/ip/routes/${encodeURIComponent(editingRouteId.value)}`,
        {
          gateway: editRouteForm.value.gateway,
          distance: Number(editRouteForm.value.distance),
          routing_table: editRouteForm.value.routing_table,
          check_gateway:
            editRouteForm.value.check_gateway !== 'none'
              ? editRouteForm.value.check_gateway
              : undefined,
          comment: editRouteForm.value.comment,
          disabled: editRouteForm.value.disabled,
        },
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res.data as { detail?: string })?.detail || t('webfig.routing.mc_generic')
        : t('webfig.routing.msg_route_updated', { dst: editRouteForm.value.dst_address });
      isEditRouteModalOpen.value = false;
      loadRoutingData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      webFigStore.stopSafeMode?.();
      errorMessage.value = err?.detail || t('webfig.routing.err_update_route');
    }
  }

  function openEditBgpModal(peer: WebFigDynamic) {
    editingBgpId.value = String(peer.id || peer['.id'] || '');
    editBgpForm.value = {
      name: String(peer.name || ''),
      remote_address: String(peer.remote_address || peer['remote.address'] || ''),
      remote_as: Number(peer.remote_as || peer['remote.as'] || 65001),
      disabled: Boolean(peer.disabled),
    };
    isEditBgpModalOpen.value = true;
  }

  async function handleUpdateBgpConnection() {
    if (!editingBgpId.value) return;
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/routing/bgp/connections/${encodeURIComponent(editingBgpId.value)}`,
        {
          remote_address: editBgpForm.value.remote_address,
          remote_as: Number(editBgpForm.value.remote_as),
          disabled: editBgpForm.value.disabled,
        },
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res.data as { detail?: string })?.detail || t('webfig.routing.mc_bgp')
        : t('webfig.routing.msg_bgp_updated', { name: editBgpForm.value.name });
      isEditBgpModalOpen.value = false;
      loadRoutingData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      webFigStore.stopSafeMode?.();
      errorMessage.value = err?.detail || t('webfig.routing.err_update_bgp');
    }
  }

  function handleDeleteBgpConnection(peer: WebFigDynamic) {
    pendingConfirm.value = { kind: 'delete-bgp', peer };
  }

  async function executeDeleteBgpConnection(peer: WebFigDynamic) {
    try {
      const res = await http.delete(
        `/api/v1/routers/${routerId.value}/webfig/routing/bgp/connections/${encodeURIComponent(String(peer.id || peer['.id'] || ''))}`,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res.data as { detail?: string })?.detail || t('webfig.routing.mc_bgp')
        : t('webfig.routing.msg_bgp_deleted', { name: String(peer.name || '') });
      loadRoutingData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      webFigStore.stopSafeMode?.();
      errorMessage.value = err?.detail || t('webfig.routing.err_delete_bgp');
    }
  }

  function openEditTableModal(tbl: WebFigDynamic) {
    editingTableId.value = String(tbl.id || tbl['.id'] || '');
    editTableForm.value = {
      name: String(tbl.name || ''),
      fib: tbl.fib === 'true' || tbl.fib === true,
      comment: String(tbl.comment || ''),
    };
    isEditTableModalOpen.value = true;
  }

  async function handleUpdateTable() {
    if (!editingTableId.value) return;
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/routing/tables/${encodeURIComponent(editingTableId.value)}`,
        editTableForm.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res.data as { detail?: string })?.detail || t('webfig.routing.mc_fib')
        : t('webfig.routing.msg_table_updated', { name: editTableForm.value.name });
      isEditTableModalOpen.value = false;
      loadRoutingData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      webFigStore.stopSafeMode?.();
      errorMessage.value = err?.detail || t('webfig.routing.err_update_table');
    }
  }

  function handleDeleteTable(tbl: WebFigDynamic) {
    pendingConfirm.value = { kind: 'delete-table', tbl };
  }

  async function executeDeleteTable(tbl: WebFigDynamic) {
    try {
      const res = await http.delete(
        `/api/v1/routers/${routerId.value}/webfig/routing/tables/${encodeURIComponent(String(tbl.id || tbl['.id'] || ''))}`,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res.data as { detail?: string })?.detail || t('webfig.routing.mc_fib')
        : t('webfig.routing.msg_table_deleted', { name: String(tbl.name || '') });
      loadRoutingData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      webFigStore.stopSafeMode?.();
      errorMessage.value = err?.detail || t('webfig.routing.err_delete_table');
    }
  }

  function openEditRuleModal(rule: WebFigDynamic) {
    editingRuleId.value = String(rule.id || rule['.id'] || '');
    editRuleForm.value = {
      src_address: String(rule['src-address'] || rule.src_address || ''),
      dst_address: String(rule['dst-address'] || rule.dst_address || ''),
      action: String(rule.action || 'lookup-only-in-table'),
      table: String(rule.table || 'main'),
      comment: String(rule.comment || ''),
    };
    isEditRuleModalOpen.value = true;
  }

  async function handleUpdateRule() {
    if (!editingRuleId.value) return;
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/routing/rules/${encodeURIComponent(editingRuleId.value)}`,
        editRuleForm.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res.data as { detail?: string })?.detail || t('webfig.routing.mc_pbr')
        : t('webfig.routing.msg_pbr_updated');
      isEditRuleModalOpen.value = false;
      loadRoutingData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      webFigStore.stopSafeMode?.();
      errorMessage.value = err?.detail || t('webfig.routing.err_update_pbr');
    }
  }

  function handleDeleteRule(rule: WebFigDynamic) {
    pendingConfirm.value = { kind: 'delete-rule', rule };
  }

  async function executeDeleteRule(rule: WebFigDynamic) {
    try {
      const res = await http.delete(
        `/api/v1/routers/${routerId.value}/webfig/routing/rules/${encodeURIComponent(String(rule.id || rule['.id'] || ''))}`,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res.data as { detail?: string })?.detail || t('webfig.routing.mc_pbr')
        : t('webfig.routing.msg_pbr_deleted');
      loadRoutingData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      webFigStore.stopSafeMode?.();
      errorMessage.value = err?.detail || t('webfig.routing.err_delete_pbr');
    }
  }

  async function confirmPendingAction() {
    const item = pendingConfirm.value;
    if (!item) return;
    isConfirmBusy.value = true;
    try {
      if (item.kind === 'delete-filter') await executeDeleteFilterRule(item.ruleId);
      else if (item.kind === 'delete-route') await executeDeleteRoute(item.route);
      else if (item.kind === 'delete-bgp') await executeDeleteBgpConnection(item.peer);
      else if (item.kind === 'delete-table') await executeDeleteTable(item.tbl);
      else await executeDeleteRule(item.rule);
    } finally {
      isConfirmBusy.value = false;
      pendingConfirm.value = null;
    }
  }

  // --- Operaciones BGP Connections ---
  async function handleCreateBgpConnection() {
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/routing/bgp/connections`,
        {
          name: newBgp.value.name,
          remote_address: newBgp.value.remote_address,
          remote_as: Number(newBgp.value.remote_as),
          local_as: Number(newBgp.value.local_as),
          templates: newBgp.value.templates,
          connect: newBgp.value.connect,
          listen: newBgp.value.listen,
        },
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res.data as { detail?: string })?.detail || t('webfig.routing.mc_bgp_create')
        : t('webfig.routing.msg_bgp_created', { name: newBgp.value.name });
      isBgpModalOpen.value = false;
      loadRoutingData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      webFigStore.stopSafeMode?.();
      errorMessage.value = err?.detail || t('webfig.routing.err_create_bgp');
    }
  }

  // --- Operaciones Policy Routing ---
  async function handleCreateTable() {
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/routing/tables`,
        newTable.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res.data as { detail?: string })?.detail || t('webfig.routing.mc_fib_create')
        : t('webfig.routing.msg_table_created', { name: newTable.value.name });
      isTableModalOpen.value = false;
      loadRoutingData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      webFigStore.stopSafeMode?.();
      errorMessage.value = err?.detail || t('webfig.routing.err_create_table');
    }
  }

  async function handleCreateRule() {
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/routing/rules`,
        newRule.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res.data as { detail?: string })?.detail || t('webfig.routing.mc_pbr_create')
        : t('webfig.routing.msg_pbr_created');
      isRuleModalOpen.value = false;
      loadRoutingData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      webFigStore.stopSafeMode?.();
      errorMessage.value = err?.detail || t('webfig.routing.err_create_pbr');
    }
  }

  let isRefreshBound = false;

  const handleWebFigRefresh = (ev: Event) => {
    const detail = (ev as CustomEvent)?.detail;
    loadRoutingData(Boolean(detail?.forceRefresh ?? true));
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
    loadRoutingData();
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
  <div class="routing-view">
    <header class="view-header">
      <div>
        <h2 class="view-title">🌐 {{ t('webfig.routing.title') }}</h2>
        <p class="view-subtitle">
          {{ t('webfig.routing.subtitle') }}
        </p>
      </div>

      <div class="header-actions">
        <button
          v-if="activeTab === 'routes'"
          type="button"
          class="btn-tactical btn-cyan"
          @click="isRouteModalOpen = true"
        >
          {{ t('webfig.routing.btn_new_route') }}
        </button>

        <button
          v-else-if="activeTab === 'bgp'"
          type="button"
          class="btn-tactical btn-cyan"
          @click="isBgpModalOpen = true"
        >
          {{ t('webfig.routing.btn_new_bgp') }}
        </button>

        <button
          v-else-if="activeTab === 'policy-routing'"
          type="button"
          class="btn-tactical btn-cyan"
          @click="isTableModalOpen = true"
        >
          {{ t('webfig.routing.btn_new_table') }}
        </button>

        <button
          v-if="activeTab === 'policy-routing'"
          type="button"
          class="btn-tactical btn-outline"
          @click="isRuleModalOpen = true"
        >
          {{ t('webfig.routing.btn_new_pbr') }}
        </button>

        <button
          v-if="activeTab === 'filters'"
          type="button"
          class="btn-tactical btn-cyan"
          @click="isFilterModalOpen = true"
        >
          {{ t('webfig.routing.btn_new_filter') }}
        </button>

        <button
          id="btn-webfig-refresh"
          type="button"
          class="btn-tactical btn-outline font-tabular"
          :disabled="isLoading"
          :aria-label="t('webfig.routing.aria_refresh')"
          @click="loadRoutingData(true)"
        >
          {{ isLoading ? `🔄 ${t('webfig.routing.refreshing')}` : `🔄 ${t('common.refresh')}` }}
        </button>
      </div>

      <!-- Pestañas de Routing -->
      <nav class="subtabs-bar" role="tablist" :aria-label="t('webfig.routing.tabs_aria')">
        <button
          v-for="tab in [
            { id: 'bgp', label: t('webfig.routing.tab_bgp') },
            { id: 'ospf', label: t('webfig.routing.tab_ospf') },
            { id: 'routes', label: t('webfig.routing.tab_routes') },
            { id: 'policy-routing', label: t('webfig.routing.tab_pbr') },
            { id: 'filters', label: `🛡️ ${t('webfig.routing.tab_filters')}` },
            { id: 'bfd', label: `⚡ ${t('webfig.routing.tab_bfd')}` },
          ]"
          :key="tab.id"
          type="button"
          class="btn-subtab"
          :class="{ 'btn-subtab--active': activeTab === tab.id }"
          role="tab"
          :aria-selected="activeTab === tab.id"
          @click="
            activeTab = tab.id as typeof activeTab;
            loadRoutingData();
          "
        >
          {{ tab.label }}
        </button>
      </nav>
    </header>

    <!-- Alertas -->
    <div v-if="actionMessage" class="alert-box alert-success" role="status">
      <span>✔ {{ actionMessage }}</span>
    </div>
    <div v-if="errorMessage" class="alert-box alert-danger" role="alert">
      <span>⚠ {{ errorMessage }}</span>
    </div>

    <!-- VISTA 1: SESIONES BGP -->
    <div v-if="activeTab === 'bgp'" class="table-card font-tabular">
      <RgDataTable
        :columns="bgpColumns"
        :rows="bgpSessions"
        :caption="t('webfig.routing.cap_bgp')"
        row-key="id"
      >
        <template #actions="{ row }">
          <div class="row-actions-group">
            <button
              type="button"
              class="btn-icon"
              :title="t('webfig.routing.act_edit_bgp')"
              @click="openEditBgpModal(row)"
            >
              ✏️
            </button>
            <button
              type="button"
              class="btn-icon btn-danger"
              :title="t('webfig.routing.act_delete_bgp')"
              @click="handleDeleteBgpConnection(row)"
            >
              🗑
            </button>
          </div>
        </template>
      </RgDataTable>

      <!-- Panel Interactivo Looking Glass BGP -->
      <div
        class="looking-glass-panel"
        style="
          margin-top: 1.5rem;
          background: rgba(14, 23, 42, 0.6);
          border: 1px solid rgba(0, 229, 255, 0.2);
          border-radius: 8px;
          padding: 1.25rem;
        "
      >
        <div
          style="
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 0.75rem;
            flex-wrap: wrap;
            gap: 8px;
          "
        >
          <div>
            <h3
              style="
                margin: 0;
                color: #00e5ff;
                font-size: 1.1rem;
                display: flex;
                align-items: center;
                gap: 8px;
              "
            >
              🔍 {{ t('webfig.routing.lg_title') }}
            </h3>
            <p style="margin: 4px 0 0 0; font-size: 0.85rem; color: #94a3b8">
              {{ t('webfig.routing.lg_subtitle') }}
            </p>
          </div>
          <div style="display: flex; gap: 6px">
            <button
              type="button"
              class="btn-tactical"
              :class="lgMode === 'route' ? 'btn-cyan' : 'btn-outline'"
              @click="lgMode = 'route'"
            >
              {{ t('webfig.routing.lg_mode_route') }}
            </button>
            <button
              type="button"
              class="btn-tactical"
              :class="lgMode === 'advertised' ? 'btn-cyan' : 'btn-outline'"
              @click="lgMode = 'advertised'"
            >
              {{ t('webfig.routing.lg_mode_adv') }}
            </button>
          </div>
        </div>

        <div
          v-if="lgMode === 'route'"
          style="display: flex; gap: 8px; align-items: flex-end; flex-wrap: wrap"
        >
          <label style="flex: 1; min-width: 200px">
            <span style="font-size: 0.85rem; color: #cbd5e1">{{
              t('webfig.routing.lg_lbl_prefix')
            }}</span>
            <input
              v-model="lgDstPrefix"
              type="text"
              class="tactical-input"
              :placeholder="t('webfig.routing.lg_ph_prefix')"
              style="width: 100%; margin-top: 4px"
            />
          </label>
          <button
            type="button"
            class="btn-tactical btn-cyan"
            :disabled="isLgLoading || !lgDstPrefix"
            @click="handleQueryLookingGlassRoute"
          >
            {{
              isLgLoading ? t('webfig.routing.querying') : `🔍 ${t('webfig.routing.lg_btn_route')}`
            }}
          </button>
        </div>

        <div v-else style="display: flex; gap: 8px; align-items: flex-end; flex-wrap: wrap">
          <label style="flex: 1; min-width: 200px">
            <span style="font-size: 0.85rem; color: #cbd5e1">{{
              t('webfig.routing.lg_lbl_peer')
            }}</span>
            <input
              v-model="lgPeerName"
              type="text"
              class="tactical-input"
              :placeholder="t('webfig.routing.lg_ph_peer')"
              style="width: 100%; margin-top: 4px"
            />
          </label>
          <button
            type="button"
            class="btn-tactical btn-cyan"
            :disabled="isLgLoading || !lgPeerName"
            @click="handleQueryLookingGlassAdvertised"
          >
            {{
              isLgLoading ? t('webfig.routing.querying') : `📡 ${t('webfig.routing.lg_btn_adv')}`
            }}
          </button>
        </div>

        <!-- Resultado de Looking Glass -->
        <div
          v-if="lgRouteResult || lgAdvResult"
          style="
            margin-top: 1rem;
            background: #030712;
            border: 1px solid rgba(0, 229, 255, 0.15);
            border-radius: 6px;
            padding: 12px;
          "
        >
          <div style="font-weight: 600; color: #38bdf8; margin-bottom: 6px; font-size: 0.9rem">
            {{ t('webfig.routing.lg_result_title') }}
          </div>
          <pre
            class="font-mono"
            style="
              margin: 0;
              color: #a5f3fc;
              font-size: 0.82rem;
              overflow-x: auto;
              white-space: pre-wrap;
            "
            >{{ JSON.stringify(lgRouteResult || lgAdvResult, null, 2) }}</pre>
        </div>
      </div>

      <!-- Tablas Secundarias: Templates & Advertisements -->
      <div
        style="
          display: grid;
          grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
          gap: 1rem;
          margin-top: 1.5rem;
        "
      >
        <div
          style="
            background: rgba(15, 23, 42, 0.5);
            border: 1px solid rgba(255, 255, 255, 0.08);
            border-radius: 6px;
            padding: 1rem;
          "
        >
          <h4 style="margin: 0 0 8px 0; color: #cbd5e1">
            📑 {{ t('webfig.routing.bgp_templates_title', { count: bgpTemplates.length }) }}
          </h4>
          <div v-if="bgpTemplates.length === 0" style="color: #94a3b8; font-size: 0.85rem">
            {{ t('webfig.routing.bgp_templates_empty') }}
          </div>
          <ul v-else style="margin: 0; padding-left: 1.25rem; font-size: 0.85rem; color: #94a3b8">
            <li
              v-for="tpl in bgpTemplates"
              :key="String(tpl.name || tpl['.id'] || '')"
              class="font-mono"
            >
              <strong>{{ tpl.name }}</strong> (AS: {{ tpl['as'] || tpl.as || 'default' }})
            </li>
          </ul>
        </div>
        <div
          style="
            background: rgba(15, 23, 42, 0.5);
            border: 1px solid rgba(255, 255, 255, 0.08);
            border-radius: 6px;
            padding: 1rem;
          "
        >
          <h4 style="margin: 0 0 8px 0; color: #cbd5e1">
            📡 {{ t('webfig.routing.bgp_adv_title', { count: bgpAdvertisements.length }) }}
          </h4>
          <div v-if="bgpAdvertisements.length === 0" style="color: #94a3b8; font-size: 0.85rem">
            {{ t('webfig.routing.bgp_adv_empty') }}
          </div>
          <ul v-else style="margin: 0; padding-left: 1.25rem; font-size: 0.85rem; color: #94a3b8">
            <li
              v-for="adv in bgpAdvertisements"
              :key="String(adv.prefix || adv['.id'] || '')"
              class="font-mono"
            >
              <strong>{{ adv.dst || adv.prefix }}</strong> &rarr; Peer: {{ adv.peer || 'all' }}
            </li>
          </ul>
        </div>
      </div>
    </div>

    <!-- VISTA 2: OSPF (VECINOS, INSTANCIAS, ÁREAS, INTERFACE TEMPLATES) -->
    <div v-else-if="activeTab === 'ospf'" class="table-card font-tabular">
      <RgDataTable
        :columns="ospfColumns"
        :rows="ospfNeighbors"
        :caption="t('webfig.routing.cap_ospf')"
        row-key="id"
      />

      <div
        style="
          display: grid;
          grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
          gap: 1rem;
          margin-top: 1.5rem;
        "
      >
        <div
          style="
            background: rgba(15, 23, 42, 0.5);
            border: 1px solid rgba(255, 255, 255, 0.08);
            border-radius: 6px;
            padding: 1rem;
          "
        >
          <h4 style="margin: 0 0 8px 0; color: #cbd5e1">
            ⚙️ {{ t('webfig.routing.ospf_instances_title', { count: ospfInstances.length }) }}
          </h4>
          <div v-if="ospfInstances.length === 0" style="color: #94a3b8; font-size: 0.85rem">
            {{ t('webfig.routing.ospf_instances_empty') }}
          </div>
          <ul v-else style="margin: 0; padding-left: 1.25rem; font-size: 0.85rem; color: #94a3b8">
            <li
              v-for="inst in ospfInstances"
              :key="String(inst.name || inst['.id'] || '')"
              class="font-mono"
            >
              <strong>{{ inst.name }}</strong> (Router-ID:
              {{ inst['router-id'] || inst.router_id || 'auto' }})
            </li>
          </ul>
        </div>

        <div
          style="
            background: rgba(15, 23, 42, 0.5);
            border: 1px solid rgba(255, 255, 255, 0.08);
            border-radius: 6px;
            padding: 1rem;
          "
        >
          <h4 style="margin: 0 0 8px 0; color: #cbd5e1">
            🗺️ {{ t('webfig.routing.ospf_areas_title', { count: ospfAreas.length }) }}
          </h4>
          <div v-if="ospfAreas.length === 0" style="color: #94a3b8; font-size: 0.85rem">
            {{ t('webfig.routing.ospf_areas_empty') }}
          </div>
          <ul v-else style="margin: 0; padding-left: 1.25rem; font-size: 0.85rem; color: #94a3b8">
            <li
              v-for="area in ospfAreas"
              :key="String(area.name || area['.id'] || '')"
              class="font-mono"
            >
              <strong>{{ area.name }}</strong> (ID:
              {{ area['area-id'] || area.area_id || '0.0.0.0' }})
            </li>
          </ul>
        </div>

        <div
          style="
            background: rgba(15, 23, 42, 0.5);
            border: 1px solid rgba(255, 255, 255, 0.08);
            border-radius: 6px;
            padding: 1rem;
          "
        >
          <h4 style="margin: 0 0 8px 0; color: #cbd5e1">
            🔌 {{ t('webfig.routing.ospf_tpl_title', { count: ospfInterfaceTemplates.length }) }}
          </h4>
          <div
            v-if="ospfInterfaceTemplates.length === 0"
            style="color: #94a3b8; font-size: 0.85rem"
          >
            {{ t('webfig.routing.ospf_tpl_empty') }}
          </div>
          <ul v-else style="margin: 0; padding-left: 1.25rem; font-size: 0.85rem; color: #94a3b8">
            <li
              v-for="it in ospfInterfaceTemplates"
              :key="String(it.interfaces || it['.id'] || '')"
              class="font-mono"
            >
              <strong>{{ it.interfaces || 'all' }}</strong> ({{
                t('webfig.routing.ospf_area_label')
              }}: {{ it.area || 'backbone' }})
            </li>
          </ul>
        </div>
      </div>
    </div>

    <!-- VISTA 3: FILTROS DE RUTEO -->
    <div v-else-if="activeTab === 'filters'" class="table-card font-tabular">
      <header
        style="
          display: flex;
          justify-content: space-between;
          align-items: center;
          margin-bottom: 1rem;
        "
      >
        <div>
          <h3 style="margin: 0; color: #00e5ff">🛡️ {{ t('webfig.routing.filters_title') }}</h3>
          <p style="margin: 4px 0 0 0; font-size: 0.85rem; color: #94a3b8">
            {{ t('webfig.routing.filters_subtitle') }}
          </p>
        </div>
        <button type="button" class="btn-tactical btn-cyan" @click="isFilterModalOpen = true">
          {{ t('webfig.routing.btn_new_filter') }}
        </button>
      </header>

      <table class="tactical-table">
        <thead>
          <tr>
            <th scope="col">{{ t('webfig.routing.th_chain') }}</th>
            <th scope="col">{{ t('webfig.routing.th_filter_rule') }}</th>
            <th scope="col">{{ t('common.status') }}</th>
            <th class="actions-col" scope="col">{{ t('common.actions') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-if="routingFilters.length === 0">
            <td colspan="4" class="text-center text-subtle">
              {{ t('webfig.routing.filters_empty') }}
            </td>
          </tr>
          <tr v-for="f in routingFilters" :key="String(f.id || f['.id'] || '')">
            <td class="font-mono font-bold text-cyan">{{ f.chain || 'main' }}</td>
            <td class="font-mono">{{ f.rule }}</td>
            <td>
              <span
                class="badge"
                :class="
                  f.disabled === 'true' || f.disabled === true ? 'badge-danger' : 'badge-success'
                "
              >
                {{
                  f.disabled === 'true' || f.disabled === true
                    ? t('webfig.routing.badge_disabled')
                    : t('webfig.routing.badge_active')
                }}
              </span>
            </td>
            <td class="actions-col">
              <button
                type="button"
                class="btn-icon btn-danger"
                :title="t('webfig.routing.act_delete_filter')"
                @click="handleDeleteFilterRule(String(f.id || f['.id'] || ''))"
              >
                🗑
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- VISTA 4: SESIONES BFD -->
    <div v-else-if="activeTab === 'bfd'" class="table-card font-tabular">
      <header style="margin-bottom: 1rem">
        <h3 style="margin: 0; color: #00e5ff">⚡ {{ t('webfig.routing.bfd_title') }}</h3>
        <p style="margin: 4px 0 0 0; font-size: 0.85rem; color: #94a3b8">
          {{ t('webfig.routing.bfd_subtitle') }}
        </p>
      </header>

      <table class="tactical-table">
        <thead>
          <tr>
            <th scope="col">{{ t('webfig.routing.th_dst_addr') }}</th>
            <th scope="col">{{ t('webfig.routing.col_interface') }}</th>
            <th scope="col">{{ t('common.status') }}</th>
            <th scope="col">{{ t('webfig.routing.th_tx_rx') }}</th>
            <th scope="col">{{ t('webfig.routing.th_multiplier') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-if="bfdSessions.length === 0">
            <td colspan="5" class="text-center text-subtle">{{ t('webfig.routing.bfd_empty') }}</td>
          </tr>
          <tr v-for="b in bfdSessions" :key="String(b.id || b['.id'] || '')">
            <td class="font-mono font-bold text-cyan">
              {{ b.address || b['dest-address'] || '—' }}
            </td>
            <td class="font-mono">{{ b.interface || '—' }}</td>
            <td>
              <span class="badge" :class="b.state === 'up' ? 'badge-success' : 'badge-danger'">
                {{ String(b.state || 'UNKNOWN').toUpperCase() }}
              </span>
            </td>
            <td class="font-mono text-muted">
              {{ b['tx-interval'] || b.tx_interval || '—' }} /
              {{ b['rx-interval'] || b.rx_interval || '—' }}
            </td>
            <td>{{ b.multiplier || 3 }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- VISTA 3: TABLA DE RUTAS ESTÁTICAS -->
    <div v-else-if="activeTab === 'routes'" class="table-container font-tabular">
      <table class="tactical-table">
        <thead>
          <tr>
            <th scope="col">{{ t('webfig.routing.th_route_dst') }}</th>
            <th scope="col">Gateway</th>
            <th scope="col">{{ t('webfig.routing.th_distance') }}</th>
            <th scope="col">Check Gateway</th>
            <th scope="col">{{ t('webfig.routing.th_table') }}</th>
            <th scope="col">{{ t('common.status') }}</th>
            <th class="actions-col" scope="col">{{ t('common.actions') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-if="staticRoutes.length === 0">
            <td colspan="7" class="empty-cell">{{ t('webfig.routing.routes_empty') }}</td>
          </tr>
          <tr v-for="r in staticRoutes" :key="r.id">
            <td class="font-mono font-bold text-cyan">{{ r.dst_address }}</td>
            <td class="font-mono">{{ r.gateway || t('webfig.routing.directly_connected') }}</td>
            <td class="font-mono">{{ r.distance }}</td>
            <td>
              <span class="badge-tag">{{ r.check_gateway || 'none' }}</span>
            </td>
            <td>
              <span class="badge-tag">{{ r.routing_table }}</span>
            </td>
            <td>
              <span :class="r.disabled ? 'status-down' : 'status-up'">
                {{
                  r.disabled
                    ? t('common.disabled')
                    : r.active
                      ? t('webfig.routing.status_active_f')
                      : t('webfig.routing.status_inactive_f')
                }}
              </span>
            </td>
            <td class="actions-col">
              <button
                type="button"
                class="btn-icon"
                :title="t('webfig.routing.act_edit_route')"
                @click="openEditRouteModal(r)"
              >
                ✏️
              </button>
              <button
                type="button"
                class="btn-icon"
                :title="
                  r.disabled
                    ? t('webfig.routing.act_enable_route')
                    : t('webfig.routing.act_disable_route')
                "
                @click="handleToggleRoute(r)"
              >
                {{ r.disabled ? '▶' : '⏸' }}
              </button>
              <button
                type="button"
                class="btn-icon btn-danger"
                :title="t('webfig.routing.act_delete_route')"
                @click="handleDeleteRoute(r)"
              >
                🗑
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- VISTA 4: POLICY-BASED ROUTING (PBR) -->
    <div v-else-if="activeTab === 'policy-routing'" class="pbr-dashboard">
      <div class="table-container font-tabular">
        <h3 class="section-title">{{ t('webfig.routing.fib_title') }}</h3>
        <table class="tactical-table">
          <thead>
            <tr>
              <th scope="col">{{ t('webfig.routing.th_table_name') }}</th>
              <th scope="col">FIB</th>
              <th scope="col">{{ t('webfig.routing.th_disabled') }}</th>
              <th class="actions-col" scope="col">{{ t('common.actions') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="routingTables.length === 0">
              <td colspan="4" class="empty-cell">{{ t('webfig.routing.fib_empty') }}</td>
            </tr>
            <tr v-for="tbl in routingTables" :key="String(tbl.id || tbl['.id'] || '')">
              <td class="font-bold text-cyan">{{ tbl.name }}</td>
              <td>
                {{
                  tbl.fib === 'true' || tbl.fib === true
                    ? t('webfig.routing.val_yes')
                    : t('common.no')
                }}
              </td>
              <td>
                {{
                  tbl.disabled === 'true' || tbl.disabled === true
                    ? t('webfig.routing.val_yes')
                    : t('common.no')
                }}
              </td>
              <td class="actions-col">
                <button
                  type="button"
                  class="btn-icon"
                  :title="t('webfig.routing.act_edit_table')"
                  @click="openEditTableModal(tbl)"
                >
                  ✏️
                </button>
                <button
                  type="button"
                  class="btn-icon btn-danger"
                  :title="t('webfig.routing.act_delete_table')"
                  @click="handleDeleteTable(tbl)"
                >
                  🗑
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="table-container font-tabular">
        <h3 class="section-title">{{ t('webfig.routing.pbr_title') }}</h3>
        <table class="tactical-table">
          <thead>
            <tr>
              <th scope="col">{{ t('webfig.routing.th_src_ip') }}</th>
              <th scope="col">{{ t('webfig.routing.th_action') }}</th>
              <th scope="col">{{ t('webfig.routing.th_lookup_table') }}</th>
              <th class="actions-col" scope="col">{{ t('common.actions') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="routingRules.length === 0">
              <td colspan="4" class="empty-cell">{{ t('webfig.routing.pbr_empty') }}</td>
            </tr>
            <tr v-for="rule in routingRules" :key="String(rule.id || rule['.id'] || '')">
              <td class="font-mono text-cyan">
                {{ rule['src-address'] || rule.src_address || 'any' }}
              </td>
              <td>{{ rule.action }}</td>
              <td class="font-bold">{{ rule.table }}</td>
              <td class="actions-col">
                <button
                  type="button"
                  class="btn-icon"
                  :title="t('webfig.routing.act_edit_pbr')"
                  @click="openEditRuleModal(rule)"
                >
                  ✏️
                </button>
                <button
                  type="button"
                  class="btn-icon btn-danger"
                  :title="t('webfig.routing.act_delete_pbr')"
                  @click="handleDeleteRule(rule)"
                >
                  🗑
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- MODAL: CREAR RUTA ESTÁTICA -->
    <div v-if="isRouteModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.routing.modal_new_route_title') }}</h2>
        <form @submit.prevent="handleCreateRoute">
          <div class="form-group">
            <label for="route-dst">{{ t('webfig.routing.lbl_route_dst') }}</label>
            <input
              id="route-dst"
              v-model="newRoute.dst_address"
              type="text"
              class="form-input font-mono"
              placeholder="0.0.0.0/0"
              required
            />
          </div>
          <div class="form-group">
            <label for="route-gw">{{ t('webfig.routing.lbl_route_gw') }}</label>
            <input
              id="route-gw"
              v-model="newRoute.gateway"
              type="text"
              class="form-input font-mono"
              placeholder="192.168.1.1 o ether1"
              required
            />
          </div>
          <div class="form-group">
            <label for="route-dist">{{ t('webfig.routing.lbl_route_dist') }}</label>
            <input
              id="route-dist"
              v-model="newRoute.distance"
              type="number"
              class="form-input font-mono"
              min="1"
              max="255"
              required
            />
          </div>
          <div class="form-group">
            <label for="route-check">{{ t('webfig.routing.lbl_route_check') }}</label>
            <select id="route-check" v-model="newRoute.check_gateway" class="form-input">
              <option value="none">{{ t('webfig.routing.opt_check_none') }}</option>
              <option value="ping">Ping ICMP</option>
              <option value="arp">ARP Probe</option>
            </select>
          </div>
          <div class="form-group">
            <label for="route-table">{{ t('webfig.routing.lbl_route_table') }}</label>
            <input
              id="route-table"
              v-model="newRoute.routing_table"
              type="text"
              class="form-input"
              placeholder="main"
              required
            />
          </div>
          <div class="form-group">
            <label for="route-comm">{{ t('webfig.routing.lbl_comment') }}</label>
            <input
              id="route-comm"
              v-model="newRoute.comment"
              type="text"
              class="form-input"
              :placeholder="t('webfig.routing.ph_route_comment')"
            />
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-tactical btn-outline"
              @click="isRouteModalOpen = false"
            >
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-tactical btn-cyan">
              {{ t('webfig.routing.btn_create_route') }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: CREAR CONEXIÓN BGP -->
    <div v-if="isBgpModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.routing.modal_new_bgp_title') }}</h2>
        <form @submit.prevent="handleCreateBgpConnection">
          <div class="form-group">
            <label for="bgp-name">{{ t('webfig.routing.lbl_bgp_name') }}</label>
            <input id="bgp-name" v-model="newBgp.name" type="text" class="form-input" required />
          </div>
          <div class="form-group">
            <label for="bgp-rem-ip">{{ t('webfig.routing.lbl_bgp_rem_ip') }}</label>
            <input
              id="bgp-rem-ip"
              v-model="newBgp.remote_address"
              type="text"
              class="form-input font-mono"
              placeholder="203.0.113.1"
              required
            />
          </div>
          <div class="form-group">
            <label for="bgp-rem-as">{{ t('webfig.routing.lbl_bgp_rem_as') }}</label>
            <input
              id="bgp-rem-as"
              v-model="newBgp.remote_as"
              type="number"
              class="form-input font-mono"
              required
            />
          </div>
          <div class="form-group">
            <label for="bgp-loc-as">{{ t('webfig.routing.lbl_bgp_loc_as') }}</label>
            <input
              id="bgp-loc-as"
              v-model="newBgp.local_as"
              type="number"
              class="form-input font-mono"
              required
            />
          </div>
          <div class="modal-actions">
            <button type="button" class="btn-tactical btn-outline" @click="isBgpModalOpen = false">
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-tactical btn-cyan">
              {{ t('webfig.routing.btn_save_bgp') }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: CREAR TABLA FIB -->
    <div v-if="isTableModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.routing.modal_new_table_title') }}</h2>
        <form @submit.prevent="handleCreateTable">
          <div class="form-group">
            <label for="tbl-name">{{ t('webfig.routing.th_table_name') }}</label>
            <input
              id="tbl-name"
              v-model="newTable.name"
              type="text"
              class="form-input"
              placeholder="to_wan2"
              required
            />
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-tactical btn-outline"
              @click="isTableModalOpen = false"
            >
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-tactical btn-cyan">
              {{ t('webfig.routing.btn_create_table') }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: CREAR REGLA PBR -->
    <div v-if="isRuleModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.routing.modal_new_pbr_title') }}</h2>
        <form @submit.prevent="handleCreateRule">
          <div class="form-group">
            <label for="rul-src">{{ t('webfig.routing.th_src_ip') }}</label>
            <input
              id="rul-src"
              v-model="newRule.src_address"
              type="text"
              class="form-input font-mono"
              placeholder="192.168.88.100/32"
              required
            />
          </div>
          <div class="form-group">
            <label for="rul-tbl">{{ t('webfig.routing.lbl_target_table') }}</label>
            <input
              id="rul-tbl"
              v-model="newRule.table"
              type="text"
              class="form-input"
              placeholder="to_wan2"
              required
            />
          </div>
          <div class="modal-actions">
            <button type="button" class="btn-tactical btn-outline" @click="isRuleModalOpen = false">
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-tactical btn-cyan">
              {{ t('webfig.routing.btn_create_rule') }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: EDITAR RUTA ESTÁTICA -->
    <div v-if="isEditRouteModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">
          {{ t('webfig.routing.modal_edit_route_title', { dst: editRouteForm.dst_address }) }}
        </h2>
        <form @submit.prevent="handleUpdateRoute">
          <div class="form-group">
            <label for="edit-route-gw">{{ t('webfig.routing.lbl_route_gw') }}</label>
            <input
              id="edit-route-gw"
              v-model="editRouteForm.gateway"
              type="text"
              class="form-input font-mono"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-route-dist">{{ t('webfig.routing.lbl_route_dist') }}</label>
            <input
              id="edit-route-dist"
              v-model.number="editRouteForm.distance"
              type="number"
              class="form-input font-mono"
              min="1"
              max="255"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-route-check">Check Gateway</label>
            <select id="edit-route-check" v-model="editRouteForm.check_gateway" class="form-input">
              <option value="none">{{ t('webfig.routing.opt_check_none') }}</option>
              <option value="ping">Ping ICMP</option>
              <option value="arp">ARP Probe</option>
            </select>
          </div>
          <div class="form-group">
            <label for="edit-route-table">{{ t('webfig.routing.lbl_route_table') }}</label>
            <input
              id="edit-route-table"
              v-model="editRouteForm.routing_table"
              type="text"
              class="form-input"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-route-comm">{{ t('webfig.routing.lbl_comment') }}</label>
            <input
              id="edit-route-comm"
              v-model="editRouteForm.comment"
              type="text"
              class="form-input"
            />
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-tactical btn-outline"
              @click="isEditRouteModalOpen = false"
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

    <!-- MODAL: EDITAR CONEXIÓN BGP -->
    <div v-if="isEditBgpModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">
          {{ t('webfig.routing.modal_edit_bgp_title', { name: editBgpForm.name }) }}
        </h2>
        <form @submit.prevent="handleUpdateBgpConnection">
          <div class="form-group">
            <label for="edit-bgp-rem-ip">{{ t('webfig.routing.lbl_bgp_rem_ip') }}</label>
            <input
              id="edit-bgp-rem-ip"
              v-model="editBgpForm.remote_address"
              type="text"
              class="form-input font-mono"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-bgp-rem-as">{{ t('webfig.routing.lbl_bgp_rem_as') }}</label>
            <input
              id="edit-bgp-rem-as"
              v-model.number="editBgpForm.remote_as"
              type="number"
              class="form-input font-mono"
              required
            />
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-tactical btn-outline"
              @click="isEditBgpModalOpen = false"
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

    <!-- MODAL: EDITAR TABLA FIB -->
    <div v-if="isEditTableModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.routing.modal_edit_table_title') }}</h2>
        <form @submit.prevent="handleUpdateTable">
          <div class="form-group">
            <label for="edit-tbl-name">{{ t('webfig.routing.th_table_name') }}</label>
            <input
              id="edit-tbl-name"
              v-model="editTableForm.name"
              type="text"
              class="form-input"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-tbl-comm">{{ t('webfig.routing.lbl_comment') }}</label>
            <input
              id="edit-tbl-comm"
              v-model="editTableForm.comment"
              type="text"
              class="form-input"
            />
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-tactical btn-outline"
              @click="isEditTableModalOpen = false"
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

    <!-- MODAL: EDITAR REGLA PBR -->
    <div v-if="isEditRuleModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.routing.modal_edit_pbr_title') }}</h2>
        <form @submit.prevent="handleUpdateRule">
          <div class="form-group">
            <label for="edit-rul-src">{{ t('webfig.routing.th_src_ip') }}</label>
            <input
              id="edit-rul-src"
              v-model="editRuleForm.src_address"
              type="text"
              class="form-input font-mono"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-rul-tbl">{{ t('webfig.routing.lbl_target_table') }}</label>
            <input
              id="edit-rul-tbl"
              v-model="editRuleForm.table"
              type="text"
              class="form-input"
              required
            />
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-tactical btn-outline"
              @click="isEditRuleModalOpen = false"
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

    <!-- Modal: Nueva Regla de Filtro de Ruteo -->
    <div
      v-if="isFilterModalOpen"
      class="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="modal-routing-filter-title"
    >
      <div class="modal-box">
        <div class="modal-header">
          <h3 id="modal-routing-filter-title">
            🛡️ {{ t('webfig.routing.modal_new_filter_title') }}
          </h3>
          <button
            type="button"
            class="btn-close"
            :aria-label="t('common.close')"
            @click="isFilterModalOpen = false"
          >
            ✕
          </button>
        </div>
        <form class="modal-body" @submit.prevent="handleCreateFilterRule">
          <div class="form-group">
            <label for="filter-chain">{{ t('webfig.routing.lbl_filter_chain') }}</label>
            <input
              id="filter-chain"
              v-model="newFilter.chain"
              type="text"
              class="form-input"
              placeholder="bgp-in / ospf-out"
              required
            />
          </div>
          <div class="form-group">
            <label for="filter-rule">{{ t('webfig.routing.lbl_filter_rule') }}</label>
            <textarea
              id="filter-rule"
              v-model="newFilter.rule"
              class="form-input font-mono"
              rows="3"
              placeholder="if (dst == 10.0.0.0/8) { accept; }"
              required
            ></textarea>
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-tactical btn-outline"
              @click="isFilterModalOpen = false"
            >
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-tactical btn-cyan">
              {{ t('webfig.routing.btn_create_rule') }}
            </button>
          </div>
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
  .routing-view {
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
    font-size: 1.2rem;
    font-weight: 700;
    color: #38bdf8;
  }

  .view-subtitle {
    margin: 2px 0 0 0;
    font-size: 0.8rem;
    color: #94a3b8;
  }

  .header-actions {
    display: flex;
    gap: 8px;
    align-items: center;
  }

  .subtabs-bar {
    display: flex;
    gap: 4px;
    background: #0f172a;
    padding: 3px;
    border: 1px solid #334155;
    border-radius: 6px;
    width: 100%;
  }

  .btn-subtab {
    background: transparent;
    border: none;
    color: #94a3b8;
    padding: 6px 14px;
    font-size: 0.8rem;
    border-radius: 4px;
    cursor: pointer;
    font-weight: 500;
    transition: all 0.2s;
  }

  .btn-subtab:hover {
    color: #f8fafc;
  }

  .btn-subtab--active {
    background: #0369a1;
    color: #ffffff;
    font-weight: 600;
  }

  .table-card {
    background: #1e293b;
    border: 1px solid #334155;
    border-radius: 8px;
    padding: 1rem;
  }

  .table-container {
    background: #1e293b;
    border: 1px solid #334155;
    border-radius: 8px;
    overflow-x: auto;
    padding: 1rem;
  }

  .section-title {
    font-size: 0.95rem;
    color: #38bdf8;
    margin-top: 0;
    margin-bottom: 0.75rem;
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
    padding: 0.65rem 1rem;
    font-weight: 600;
    border-bottom: 1px solid #334155;
  }

  .tactical-table td {
    padding: 0.6rem 1rem;
    border-bottom: 1px solid #1e293b;
  }

  .tactical-table tr:hover {
    background-color: rgba(255, 255, 255, 0.02);
  }

  .empty-cell {
    text-align: center;
    padding: 2rem;
    color: #94a3b8;
  }

  .actions-col {
    text-align: right;
    white-space: nowrap;
  }

  .row-actions-group {
    display: inline-flex;
    align-items: center;
    justify-content: flex-end;
    gap: 6px;
  }

  .btn-tactical {
    font-size: 0.82rem;
    font-weight: 600;
    padding: 0.45rem 0.9rem;
    border-radius: 6px;
    cursor: pointer;
    border: none;
    transition: all 0.15s ease;
  }

  .btn-cyan {
    background-color: #0369a1;
    color: #ffffff;
  }

  .btn-outline {
    background: rgba(15, 23, 42, 0.75);
    border: 1px solid #475569;
    color: #f8fafc;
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

  .btn-icon.btn-danger {
    border-color: rgba(239, 68, 68, 0.35);
    color: #fca5a5;
  }

  .btn-icon.btn-danger:hover {
    border-color: #ef4444;
    color: #ef4444;
    background: rgba(239, 68, 68, 0.15);
    box-shadow: 0 0 8px rgba(239, 68, 68, 0.2);
  }

  .badge-tag {
    background: #334155;
    padding: 0.2rem 0.5rem;
    border-radius: 4px;
    font-family: monospace;
    font-size: 0.75rem;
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

  .pbr-dashboard {
    display: flex;
    flex-direction: column;
    gap: 1.5rem;
  }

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
    max-width: 500px;
    box-shadow: 0 10px 25px rgba(0, 0, 0, 0.5);
  }

  .modal-title {
    margin-top: 0;
    font-size: 1.15rem;
    color: #38bdf8;
  }

  .form-group {
    display: flex;
    flex-direction: column;
    gap: 0.35rem;
    margin-bottom: 0.9rem;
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

  .modal-actions {
    display: flex;
    justify-content: flex-end;
    gap: 0.5rem;
    margin-top: 1.25rem;
  }

  .font-tabular {
    font-family: 'JetBrains Mono', 'Ubuntu Mono', ui-monospace, monospace;
    font-variant-numeric: tabular-nums;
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
</style>
