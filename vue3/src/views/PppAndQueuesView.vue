<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  /* eslint-disable sonarjs/cognitive-complexity, sonarjs/no-duplicate-string */
  import type { WebFigDynamic } from '@/types';
  import { ref, computed, onMounted, onBeforeUnmount, onActivated, onDeactivated } from 'vue';
  import { useRoute } from 'vue-router';
  import { http } from '@/api/httpClient';
  import { useI18n } from '@/composables/useI18n';
  import { useManagedTimers } from '@/composables/useManagedTimers';
  import { useWebFigStore } from '@/stores/useWebFigStore';
  import type { TableColumn, PppActiveSessionItem, SimpleQueueItem } from '@/types';
  import RgDataTable from '@/components/common/RgDataTable.vue';
  import RgSimpleQueueModal from '@/components/webfig/RgSimpleQueueModal.vue';
  import RgConfirmModal from '@/components/common/RgConfirmModal.vue';

  interface PendingPppConfirm {
    message: string;
    execute: () => Promise<void>;
  }

  const pendingConfirm = ref<PendingPppConfirm | null>(null);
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

  interface PppSecretItem extends Record<string, unknown> {
    id: string;
    name: string;
    service?: string;
    profile?: string;
    local_address?: string;
    remote_address?: string;
    caller_id?: string;
    disabled?: boolean;
    comment?: string;
  }

  interface PppProfileItem extends Record<string, unknown> {
    id: string;
    name: string;
    local_address?: string;
    remote_address?: string;
    rate_limit?: string;
    dns_server?: string;
    only_one?: string;
  }

  interface PppoeServerItem extends Record<string, unknown> {
    id: string;
    service_name: string;
    interface: string;
    default_profile?: string;
    max_mtu?: number;
    max_mru?: number;
    max_sessions?: number;
    one_session_per_host?: boolean;
    'one-session-per-host'?: string;
    keepalive_timeout?: number;
    disabled?: boolean;
  }

  const route = useRoute();
  const { t } = useI18n();
  const { setManagedTimeout } = useManagedTimers();
  const routerId = computed(() => String(route.params.routerId || ''));
  const webFigStore = useWebFigStore();

  const activeTab = ref<
    | 'pppoe-active'
    | 'ppp-secrets'
    | 'ppp-profiles'
    | 'pppoe-servers'
    | 'simple-queues'
    | 'queue-tree'
  >('pppoe-active');
  const isLoading = ref(false);
  const pppSearchQuery = ref('');
  const actionMessage = ref('');
  const errorMessage = ref('');

  const pppSessions = ref<PppActiveSessionItem[]>([]);
  const pppSecrets = ref<PppSecretItem[]>([]);
  const pppProfiles = ref<PppProfileItem[]>([]);
  const pppoeServers = ref<PppoeServerItem[]>([]);
  const simpleQueues = ref<SimpleQueueItem[]>([]);
  const queueTrees = ref<WebFigDynamic[]>([]);
  const queueTypes = ref<WebFigDynamic[]>([]);

  // Modals Queue Tree
  const isCreateTreeModalOpen = ref(false);
  const newTreeForm = ref({
    name: 'queue-htb-1',
    parent: 'global',
    packet_mark: 'no-mark',
    limit_at: '1M',
    max_limit: '10M',
    priority: 8,
  });

  // Modals
  const isCreateSecretModalOpen = ref(false);
  const isEditSecretModalOpen = ref(false);
  const editingSecretId = ref('');
  const editSecretForm = ref({
    name: '',
    password: '',
    service: 'any',
    profile: 'default',
    local_address: '',
    remote_address: '',
    caller_id: '',
    comment: '',
    disabled: false,
  });

  const isCreateProfileModalOpen = ref(false);
  const isEditProfileModalOpen = ref(false);
  const editingProfileId = ref('');
  const editProfileForm = ref({
    name: '',
    local_address: '',
    remote_address: '',
    rate_limit: '',
    dns_server: '',
    only_one: 'default',
  });

  const isCreateServerModalOpen = ref(false);
  const isEditServerModalOpen = ref(false);
  const editingServerId = ref('');
  const editServerForm = ref({
    service_name: '',
    interface: '',
    default_profile: 'default',
    max_mtu: 1492,
    max_mru: 1492,
    one_session_per_host: true,
    keepalive_timeout: 10,
    disabled: false,
  });

  const isCreateQueueModalOpen = ref(false);
  const isEditingQueue = ref(false);
  const selectedQueue = ref<SimpleQueueItem | null>(null);

  const newSecret = ref({
    name: '',
    password: '',
    service: 'any',
    profile: 'default',
    local_address: '',
    remote_address: '',
    caller_id: '',
    comment: '',
  });

  const newProfile = ref({
    name: '',
    local_address: '',
    remote_address: '',
    rate_limit: '10M/10M',
    dns_server: '8.8.8.8,1.1.1.1',
    only_one: 'yes',
  });

  const newServer = ref({
    service_name: 'pppoe-service',
    interface: 'bridge1',
    default_profile: 'default',
    max_mtu: 1492,
    max_mru: 1492,
    one_session_per_host: true,
    keepalive_timeout: 10,
  });

  const pppColumns = computed<TableColumn<PppActiveSessionItem>[]>(() => [
    { key: 'name', label: t('webfig.ppp_queues.col_ppp_user'), sortable: true },
    { key: 'address', label: t('webfig.ppp_queues.col_ip_addr') },
    { key: 'caller_id', label: t('webfig.ppp_queues.col_caller_id') },
    { key: 'uptime', label: t('webfig.ppp_queues.col_uptime'), align: 'right' },
    { key: 'service', label: t('webfig.ppp_queues.col_service'), align: 'center' },
    { key: 'actions', label: t('webfig.ppp_queues.col_actions'), align: 'center' },
  ]);

  const secretColumns = computed<TableColumn<PppSecretItem>[]>(() => [
    { key: 'name', label: t('webfig.ppp_queues.col_secret_name'), sortable: true },
    { key: 'service', label: t('webfig.ppp_queues.col_service'), align: 'center' },
    { key: 'profile', label: t('webfig.ppp_queues.col_assigned_profile'), sortable: true },
    { key: 'local_address', label: t('webfig.ppp_queues.col_local_ip') },
    { key: 'remote_address', label: t('webfig.ppp_queues.col_remote_ip') },
    { key: 'caller_id', label: t('webfig.ppp_queues.col_mac_lock'), align: 'center' },
    {
      key: 'disabled',
      label: t('webfig.ppp_queues.col_status'),
      align: 'center',
      formatter: (row) =>
        row.disabled ? t('webfig.ppp_queues.state_disabled') : t('webfig.ppp_queues.state_active'),
    },
    { key: 'comment', label: t('webfig.ppp_queues.col_comment') },
    { key: 'actions', label: t('webfig.ppp_queues.col_actions'), align: 'center' },
  ]);

  const profileColumns = computed<TableColumn<PppProfileItem>[]>(() => [
    { key: 'name', label: t('webfig.ppp_queues.col_profile_name'), sortable: true },
    { key: 'local_address', label: t('webfig.ppp_queues.col_local_pool') },
    { key: 'remote_address', label: t('webfig.ppp_queues.col_remote_pool') },
    { key: 'rate_limit', label: t('webfig.ppp_queues.col_rate_limit'), align: 'center' },
    { key: 'dns_server', label: t('webfig.ppp_queues.col_dns_servers') },
    { key: 'only_one', label: t('webfig.ppp_queues.col_only_one'), align: 'center' },
    { key: 'actions', label: t('webfig.ppp_queues.col_actions'), align: 'center' },
  ]);

  const serverColumns = computed<TableColumn<PppoeServerItem>[]>(() => [
    { key: 'service_name', label: t('webfig.ppp_queues.col_service_name'), sortable: true },
    { key: 'interface', label: t('webfig.ppp_queues.col_listen_iface'), sortable: true },
    { key: 'default_profile', label: t('webfig.ppp_queues.col_default_profile') },
    { key: 'max_mtu', label: t('webfig.ppp_queues.col_max_mtu'), align: 'center' },
    {
      key: 'one_session_per_host',
      label: t('webfig.ppp_queues.col_one_session_mac'),
      align: 'center',
      formatter: (row) =>
        row.one_session_per_host !== false
          ? t('webfig.ppp_queues.state_yes')
          : t('webfig.ppp_queues.state_no'),
    },
    {
      key: 'keepalive_timeout',
      label: t('webfig.ppp_queues.col_keepalive'),
      align: 'center',
      formatter: (row) =>
        row.keepalive_timeout && row.keepalive_timeout > 0
          ? `${row.keepalive_timeout}s`
          : t('webfig.ppp_queues.state_ka_disabled'),
    },
    {
      key: 'disabled',
      label: t('webfig.ppp_queues.col_status'),
      align: 'center',
      formatter: (row) =>
        row.disabled ? t('webfig.ppp_queues.state_inactive') : t('webfig.ppp_queues.state_active'),
    },
    { key: 'actions', label: t('webfig.ppp_queues.col_actions'), align: 'center' },
  ]);

  const queueColumns = computed<TableColumn<SimpleQueueItem>[]>(() => [
    { key: 'name', label: t('webfig.ppp_queues.col_queue_name'), sortable: true },
    { key: 'target', label: t('webfig.ppp_queues.col_target_ip') },
    { key: 'max_limit', label: t('webfig.ppp_queues.col_max_limit'), align: 'center' },
    {
      key: 'traffic',
      label: t('webfig.ppp_queues.col_traffic'),
      align: 'right',
      formatter: (row) => `${formatBytes(row.bytes_in)} / ${formatBytes(row.bytes_out)}`,
    },
    { key: 'actions', label: t('webfig.ppp_queues.col_actions'), align: 'center' },
  ]);

  function formatBytes(b: number): string {
    if (b >= 1000000000) return `${(b / 1000000000).toFixed(1)} GB`;
    if (b >= 1000000) return `${(b / 1000000).toFixed(1)} MB`;
    return `${(b / 1000).toFixed(0)} KB`;
  }

  const filteredPppSessions = computed(() => {
    const q = pppSearchQuery.value.trim().toLowerCase();
    if (!q) return pppSessions.value;
    return pppSessions.value.filter(
      (s) =>
        s.name.toLowerCase().includes(q) ||
        s.address.toLowerCase().includes(q) ||
        (s.caller_id && s.caller_id.toLowerCase().includes(q)),
    );
  });

  type WebFigListResponse = WebFigDynamic[] | { items?: WebFigDynamic[] };
  function extractListItems(data: WebFigListResponse | undefined): WebFigDynamic[] {
    if (Array.isArray(data)) return data;
    return data?.items || [];
  }

  async function loadPppData(forceRefresh = false) {
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const query = forceRefresh ? '?refresh=true' : '';
      if (activeTab.value === 'pppoe-active') {
        const res = await http.get<WebFigListResponse>(
          `/api/v1/routers/${routerId.value}/webfig/ppp/active${query}`,
        );
        const items = extractListItems(res.data);
        pppSessions.value = items.map((s: WebFigDynamic) => ({
          ...s,
          id: String(s.id || s['.id'] || s.name || ''),
          name: String(s.name || ''),
          service: String(s.service || 'pppoe'),
          address: String(s.address || ''),
          uptime: String(s.uptime || ''),
          caller_id: String(s.caller_id || s['caller-id'] || ''),
        }));
      } else if (activeTab.value === 'ppp-secrets') {
        const res = await http.get<WebFigListResponse>(
          `/api/v1/routers/${routerId.value}/webfig/ppp/secrets${query}`,
        );
        const items = extractListItems(res.data);
        pppSecrets.value = items.map((sec: WebFigDynamic) => ({
          ...sec,
          id: String(sec.id || sec['.id'] || sec.name || ''),
          name: String(sec.name || ''),
          local_address: String(sec.local_address || sec['local-address'] || ''),
          remote_address: String(sec.remote_address || sec['remote-address'] || ''),
          caller_id: String(sec.caller_id || sec['caller-id'] || ''),
          disabled: sec.disabled === 'true' || sec.disabled === true,
        }));
      } else if (activeTab.value === 'ppp-profiles') {
        const res = await http.get<WebFigListResponse>(
          `/api/v1/routers/${routerId.value}/webfig/ppp/profiles${query}`,
        );
        const items = extractListItems(res.data);
        pppProfiles.value = items.map((prof: WebFigDynamic) => ({
          ...prof,
          id: String(prof.id || prof['.id'] || prof.name || ''),
          name: String(prof.name || ''),
          local_address: String(prof.local_address || prof['local-address'] || ''),
          remote_address: String(prof.remote_address || prof['remote-address'] || ''),
          rate_limit: String(prof.rate_limit || prof['rate-limit'] || ''),
          dns_server: String(prof.dns_server || prof['dns-server'] || ''),
          only_one: String(prof.only_one || prof['only-one'] || ''),
        }));
      } else if (activeTab.value === 'pppoe-servers') {
        const res = await http.get<WebFigListResponse>(
          `/api/v1/routers/${routerId.value}/webfig/ppp/pppoe-servers${query}`,
        );
        const items = extractListItems(res.data);
        pppoeServers.value = items.map((srv: WebFigDynamic) => {
          const rawKa = srv.keepalive_timeout ?? srv['keepalive-timeout'];
          const parsedKa =
            rawKa === 'disabled' || rawKa === 0 || rawKa === '0'
              ? 0
              : rawKa !== undefined && rawKa !== null && rawKa !== ''
                ? Number(rawKa) || 10
                : 10;
          return {
            ...srv,
            id: String(
              srv.id ||
                srv['.id'] ||
                `${String(srv.interface || '')}-${String(srv.service_name || srv['service-name'] || '')}`,
            ),
            service_name: String(srv.service_name || srv['service-name'] || ''),
            interface: String(srv.interface || ''),
            default_profile: String(srv.default_profile || srv['default-profile'] || ''),
            max_mtu: srv.max_mtu ? Number(srv.max_mtu) : Number(srv['max-mtu'] || 1492),
            one_session_per_host:
              srv.one_session_per_host !== false &&
              srv['one-session-per-host'] !== 'no' &&
              srv['one-session-per-host'] !== 'false',
            keepalive_timeout: parsedKa,
            disabled: srv.disabled === 'true' || srv.disabled === true,
          };
        });
      } else if (activeTab.value === 'queue-tree') {
        const [treesRes, typesRes] = await Promise.all([
          http
            .get<WebFigListResponse>(`/api/v1/routers/${routerId.value}/webfig/queues/tree${query}`)
            .catch(() => ({ data: [] as WebFigDynamic[] })),
          http
            .get<WebFigListResponse>(
              `/api/v1/routers/${routerId.value}/webfig/queues/types${query}`,
            )
            .catch(() => ({ data: [] as WebFigDynamic[] })),
        ]);
        queueTrees.value = extractListItems(treesRes.data);
        queueTypes.value = extractListItems(typesRes.data);
      } else {
        const res = await http.get<WebFigListResponse>(
          `/api/v1/routers/${routerId.value}/webfig/queues/simple${query}`,
        );
        const items = extractListItems(res.data);
        simpleQueues.value = items.map((q: WebFigDynamic) => ({
          ...(q as unknown as SimpleQueueItem),
          id: String(q.id || q['.id'] || q.name || ''),
          name: String(q.name || ''),
          target: String(q.target || ''),
          max_limit: String(q.max_limit || ''),
          bytes_in: Number(q.bytes_in || 0),
          bytes_out: Number(q.bytes_out || 0),
        }));
      }
    } catch (err: unknown) {
      const error = err as { message?: string; detail?: string };
      errorMessage.value = error.detail || error.message || t('webfig.ppp_queues.err_load');
      if (activeTab.value === 'pppoe-active') pppSessions.value = [];
      else if (activeTab.value === 'ppp-secrets') pppSecrets.value = [];
      else if (activeTab.value === 'ppp-profiles') pppProfiles.value = [];
      else if (activeTab.value === 'pppoe-servers') pppoeServers.value = [];
      else if (activeTab.value === 'queue-tree') queueTrees.value = [];
      else simpleQueues.value = [];
    } finally {
      isLoading.value = false;
    }
  }

  async function handleMoveSimpleQueue(event: WebFigDynamic) {
    try {
      const body = {
        numbers: event.numbers || event.id || event.from,
        destination: event.destination || event.to || '0',
      };
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/queues/simple/move`,
        body,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res?.data as { detail?: string } | undefined)?.detail ||
          t('webfig.ppp_queues.msg_maker_checker')
        : t('webfig.ppp_queues.msg_queue_reordered');
      await loadPppData(true);
    } catch {
      errorMessage.value = t('webfig.ppp_queues.err_reorder_queue');
    }
  }

  async function handleCreateQueueTree() {
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/queues/tree`,
        newTreeForm.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      isCreateTreeModalOpen.value = false;
      actionMessage.value = intercepted
        ? (res?.data as { detail?: string } | undefined)?.detail ||
          t('webfig.ppp_queues.msg_maker_checker')
        : t('webfig.ppp_queues.msg_tree_created');
      await loadPppData(true);
    } catch (err: unknown) {
      errorMessage.value = t('webfig.ppp_queues.err_create_tree');
    }
  }

  function handleDeleteQueueTree(tree: WebFigDynamic) {
    pendingConfirm.value = {
      message: t('webfig.ppp_queues.confirm_delete_tree', { name: String(tree.name || tree.id) }),
      execute: async () => {
        try {
          const res = await http.delete(
            `/api/v1/routers/${routerId.value}/webfig/queues/tree/${encodeURIComponent(String(tree.id || tree['.id'] || tree.name))}`,
          );
          const intercepted = webFigStore.handleMutationResponse(res, 60);
          actionMessage.value = intercepted
            ? (res?.data as { detail?: string } | undefined)?.detail ||
              t('webfig.ppp_queues.msg_maker_checker')
            : t('webfig.ppp_queues.msg_tree_deleted');
          await loadPppData(true);
        } catch {
          errorMessage.value = t('webfig.ppp_queues.err_delete_tree');
        }
      },
    };
  }

  async function handleReconnectPpp(session: PppActiveSessionItem) {
    try {
      const res = await http.delete(
        `/api/v1/routers/${routerId.value}/webfig/ppp/active/${encodeURIComponent(session.id)}`,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res?.data as { detail?: string } | undefined)?.detail ||
          t('webfig.ppp_queues.msg_maker_checker')
        : t('webfig.ppp_queues.msg_session_reset', { name: session.name });
      setManagedTimeout(() => {
        actionMessage.value = '';
      }, 4000);
      loadPppData(true);
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ppp_queues.err_reset_session');
      setManagedTimeout(() => {
        errorMessage.value = '';
      }, 4000);
    }
  }

  async function handleCreateSecret() {
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/ppp/secrets`,
        newSecret.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res?.data as { detail?: string } | undefined)?.detail ||
          t('webfig.ppp_queues.msg_maker_checker')
        : t('webfig.ppp_queues.msg_secret_created', { name: newSecret.value.name });
      isCreateSecretModalOpen.value = false;
      newSecret.value = {
        name: '',
        password: '',
        service: 'any',
        profile: 'default',
        local_address: '',
        remote_address: '',
        caller_id: '',
        comment: '',
      };
      loadPppData(true);
    } catch (err: unknown) {
      const error = err as { message?: string; detail?: string };
      errorMessage.value =
        error.detail || error.message || t('webfig.ppp_queues.err_create_secret');
    } finally {
      isLoading.value = false;
    }
  }

  async function handleCreateProfile() {
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/ppp/profiles`,
        newProfile.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res?.data as { detail?: string } | undefined)?.detail ||
          t('webfig.ppp_queues.msg_maker_checker')
        : t('webfig.ppp_queues.msg_profile_created', { name: newProfile.value.name });
      isCreateProfileModalOpen.value = false;
      newProfile.value = {
        name: '',
        local_address: '',
        remote_address: '',
        rate_limit: '10M/10M',
        dns_server: '8.8.8.8,1.1.1.1',
        only_one: 'yes',
      };
      loadPppData(true);
    } catch (err: unknown) {
      const error = err as { message?: string; detail?: string };
      errorMessage.value =
        error.detail || error.message || t('webfig.ppp_queues.err_create_profile');
    } finally {
      isLoading.value = false;
    }
  }

  async function handleCreateServer() {
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/ppp/pppoe-servers`,
        newServer.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res?.data as { detail?: string } | undefined)?.detail ||
          t('webfig.ppp_queues.msg_maker_checker')
        : t('webfig.ppp_queues.msg_server_created', {
            name: newServer.value.service_name,
            iface: newServer.value.interface,
          });
      isCreateServerModalOpen.value = false;
      loadPppData(true);
    } catch (err: unknown) {
      const error = err as { message?: string; detail?: string };
      errorMessage.value =
        error.detail || error.message || t('webfig.ppp_queues.err_create_server');
    } finally {
      isLoading.value = false;
    }
  }

  function openCreateQueueModal() {
    isEditingQueue.value = false;
    selectedQueue.value = null;
    isCreateQueueModalOpen.value = true;
  }

  function openEditQueueModal(queue: SimpleQueueItem) {
    isEditingQueue.value = true;
    selectedQueue.value = queue;
    isCreateQueueModalOpen.value = true;
  }

  function extractErrorDetail(rawErr: unknown, fallback: string): string {
    if (rawErr && typeof rawErr === 'object') {
      const e = rawErr as {
        detail?: string;
        message?: string;
        response?: { data?: { detail?: string; message?: string } };
      };
      return (
        e.detail || e.response?.data?.detail || e.response?.data?.message || e.message || fallback
      );
    }
    return fallback;
  }

  async function handleSaveQueue(payload: WebFigDynamic) {
    errorMessage.value = '';
    try {
      if (isEditingQueue.value && selectedQueue.value?.id) {
        const res = await http.patch(
          `/api/v1/routers/${routerId.value}/webfig/queues/simple/${encodeURIComponent(selectedQueue.value.id)}`,
          payload,
        );
        const intercepted = webFigStore.handleMutationResponse(res, 60);
        actionMessage.value = intercepted
          ? (res?.data as { detail?: string } | undefined)?.detail ||
            t('webfig.ppp_queues.msg_maker_checker')
          : t('webfig.ppp_queues.msg_queue_updated');
      } else {
        const res = await http.post(
          `/api/v1/routers/${routerId.value}/webfig/queues/simple`,
          payload,
        );
        const intercepted = webFigStore.handleMutationResponse(res, 60);
        actionMessage.value = intercepted
          ? (res?.data as { detail?: string } | undefined)?.detail ||
            t('webfig.ppp_queues.msg_maker_checker')
          : t('webfig.ppp_queues.msg_queue_created');
      }
      isCreateQueueModalOpen.value = false;
      loadPppData(true);
    } catch (rawErr: unknown) {
      errorMessage.value = extractErrorDetail(rawErr, t('webfig.ppp_queues.err_save_queue'));
    }
  }

  async function handleToggleQueue(queue: SimpleQueueItem) {
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/queues/simple/${encodeURIComponent(queue.id)}`,
        { disabled: !queue.disabled },
      );
      if (webFigStore.handleMutationResponse(res, 60)) {
        actionMessage.value =
          (res?.data as { detail?: string } | undefined)?.detail ||
          t('webfig.ppp_queues.msg_maker_checker');
      }
      loadPppData(true);
    } catch (rawErr: unknown) {
      errorMessage.value = extractErrorDetail(rawErr, t('webfig.ppp_queues.err_toggle_queue'));
    }
  }

  function handleDeleteQueue(queue: SimpleQueueItem) {
    pendingConfirm.value = {
      message: t('webfig.ppp_queues.confirm_delete_queue', { name: queue.name }),
      execute: async () => {
        try {
          const res = await http.delete(
            `/api/v1/routers/${routerId.value}/webfig/queues/simple/${encodeURIComponent(queue.id)}`,
          );
          const intercepted = webFigStore.handleMutationResponse(res, 60);
          actionMessage.value = intercepted
            ? (res?.data as { detail?: string } | undefined)?.detail ||
              t('webfig.ppp_queues.msg_maker_checker')
            : t('webfig.ppp_queues.msg_queue_deleted', { name: queue.name });
          loadPppData(true);
        } catch (rawErr: unknown) {
          errorMessage.value = extractErrorDetail(rawErr, t('webfig.ppp_queues.err_delete_queue'));
        }
      },
    };
  }

  async function handleToggleSecret(secret: PppSecretItem) {
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/ppp/secrets/${encodeURIComponent(secret.id)}`,
        { disabled: !secret.disabled },
      );
      if (webFigStore.handleMutationResponse(res, 60)) {
        actionMessage.value =
          (res?.data as { detail?: string } | undefined)?.detail ||
          t('webfig.ppp_queues.msg_maker_checker');
      }
      loadPppData(true);
    } catch (rawErr: unknown) {
      errorMessage.value = extractErrorDetail(rawErr, t('webfig.ppp_queues.err_toggle_secret'));
    }
  }

  function handleDeleteSecret(secret: PppSecretItem) {
    pendingConfirm.value = {
      message: t('webfig.ppp_queues.confirm_delete_secret', { name: secret.name }),
      execute: async () => {
        try {
          const res = await http.delete(
            `/api/v1/routers/${routerId.value}/webfig/ppp/secrets/${encodeURIComponent(secret.id)}`,
          );
          const intercepted = webFigStore.handleMutationResponse(res, 60);
          actionMessage.value = intercepted
            ? (res?.data as { detail?: string } | undefined)?.detail ||
              t('webfig.ppp_queues.msg_maker_checker')
            : t('webfig.ppp_queues.msg_secret_deleted', { name: secret.name });
          loadPppData(true);
        } catch (rawErr: unknown) {
          errorMessage.value = extractErrorDetail(rawErr, t('webfig.ppp_queues.err_delete_secret'));
        }
      },
    };
  }

  function openEditSecretModal(secret: PppSecretItem) {
    editingSecretId.value = secret.id;
    editSecretForm.value = {
      name: secret.name,
      password: '',
      service: String(secret.service || 'any'),
      profile: String(secret.profile || 'default'),
      local_address: String(secret.local_address || ''),
      remote_address: String(secret.remote_address || ''),
      caller_id: String(secret.caller_id || ''),
      comment: String(secret.comment || ''),
      disabled: Boolean(secret.disabled),
    };
    isEditSecretModalOpen.value = true;
  }

  async function handleUpdateSecret() {
    if (!editingSecretId.value) return;
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const payload: WebFigDynamic = {
        name: editSecretForm.value.name,
        service: editSecretForm.value.service,
        profile: editSecretForm.value.profile,
        local_address: editSecretForm.value.local_address,
        remote_address: editSecretForm.value.remote_address,
        caller_id: editSecretForm.value.caller_id,
        comment: editSecretForm.value.comment,
        disabled: editSecretForm.value.disabled,
      };
      if (editSecretForm.value.password.trim()) {
        payload.password = editSecretForm.value.password;
      }
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/ppp/secrets/${encodeURIComponent(editingSecretId.value)}`,
        payload,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res?.data as { detail?: string } | undefined)?.detail ||
          t('webfig.ppp_queues.msg_maker_checker')
        : t('webfig.ppp_queues.msg_secret_updated', { name: editSecretForm.value.name });
      isEditSecretModalOpen.value = false;
      loadPppData(true);
    } catch (rawErr: unknown) {
      errorMessage.value = extractErrorDetail(rawErr, t('webfig.ppp_queues.err_update_secret'));
    } finally {
      isLoading.value = false;
    }
  }

  function openEditProfileModal(profile: PppProfileItem) {
    editingProfileId.value = profile.id;
    editProfileForm.value = {
      name: profile.name,
      local_address: String(profile.local_address || ''),
      remote_address: String(profile.remote_address || ''),
      rate_limit: String(profile.rate_limit || ''),
      dns_server: String(profile.dns_server || ''),
      only_one: String(profile.only_one || 'default'),
    };
    isEditProfileModalOpen.value = true;
  }

  async function handleUpdateProfile() {
    if (!editingProfileId.value) return;
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/ppp/profiles/${encodeURIComponent(editingProfileId.value)}`,
        editProfileForm.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res?.data as { detail?: string } | undefined)?.detail ||
          t('webfig.ppp_queues.msg_maker_checker')
        : t('webfig.ppp_queues.msg_profile_updated', { name: editProfileForm.value.name });
      isEditProfileModalOpen.value = false;
      loadPppData(true);
    } catch (rawErr: unknown) {
      errorMessage.value = extractErrorDetail(rawErr, t('webfig.ppp_queues.err_update_profile'));
    } finally {
      isLoading.value = false;
    }
  }

  function openEditServerModal(srv: PppoeServerItem) {
    editingServerId.value = srv.id;
    editServerForm.value = {
      service_name: srv.service_name,
      interface: srv.interface,
      default_profile: String(srv.default_profile || 'default'),
      max_mtu: Number(srv.max_mtu || 1492),
      max_mru: Number(srv.max_mru || srv.max_mtu || 1492),
      one_session_per_host:
        srv['one-session-per-host'] !== 'no' && srv.one_session_per_host !== false,
      keepalive_timeout:
        srv.keepalive_timeout !== undefined && srv.keepalive_timeout !== null
          ? Number(srv.keepalive_timeout)
          : 10,
      disabled: Boolean(srv.disabled),
    };
    isEditServerModalOpen.value = true;
  }

  async function handleUpdateServer() {
    if (!editingServerId.value) return;
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/ppp/pppoe-servers/${encodeURIComponent(editingServerId.value)}`,
        editServerForm.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? (res?.data as { detail?: string } | undefined)?.detail ||
          t('webfig.ppp_queues.msg_maker_checker')
        : t('webfig.ppp_queues.msg_server_updated', { name: editServerForm.value.service_name });
      isEditServerModalOpen.value = false;
      loadPppData(true);
    } catch (rawErr: unknown) {
      errorMessage.value = extractErrorDetail(rawErr, t('webfig.ppp_queues.err_update_server'));
    } finally {
      isLoading.value = false;
    }
  }

  async function handleToggleServer(srv: PppoeServerItem) {
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/ppp/pppoe-servers/${encodeURIComponent(srv.id)}`,
        { disabled: !srv.disabled },
      );
      if (webFigStore.handleMutationResponse(res, 60)) {
        actionMessage.value =
          (res?.data as { detail?: string } | undefined)?.detail ||
          t('webfig.ppp_queues.msg_maker_checker');
      }
      loadPppData(true);
    } catch (rawErr: unknown) {
      errorMessage.value = extractErrorDetail(rawErr, t('webfig.ppp_queues.err_toggle_server'));
    }
  }

  function handleDeleteServer(srv: PppoeServerItem) {
    pendingConfirm.value = {
      message: t('webfig.ppp_queues.confirm_delete_server', { name: srv.service_name }),
      execute: async () => {
        try {
          const res = await http.delete(
            `/api/v1/routers/${routerId.value}/webfig/ppp/pppoe-servers/${encodeURIComponent(srv.id)}`,
          );
          const intercepted = webFigStore.handleMutationResponse(res, 60);
          actionMessage.value = intercepted
            ? (res?.data as { detail?: string } | undefined)?.detail ||
              t('webfig.ppp_queues.msg_maker_checker')
            : t('webfig.ppp_queues.msg_server_deleted', { name: srv.service_name });
          loadPppData(true);
        } catch (rawErr: unknown) {
          errorMessage.value = extractErrorDetail(rawErr, t('webfig.ppp_queues.err_delete_server'));
        }
      },
    };
  }

  function handleDeleteProfile(profile: PppProfileItem) {
    pendingConfirm.value = {
      message: t('webfig.ppp_queues.confirm_delete_profile', { name: profile.name }),
      execute: async () => {
        try {
          const res = await http.delete(
            `/api/v1/routers/${routerId.value}/webfig/ppp/profiles/${encodeURIComponent(profile.id)}`,
          );
          const intercepted = webFigStore.handleMutationResponse(res, 60);
          actionMessage.value = intercepted
            ? (res?.data as { detail?: string } | undefined)?.detail ||
              t('webfig.ppp_queues.msg_maker_checker')
            : t('webfig.ppp_queues.msg_profile_deleted', { name: profile.name });
          loadPppData(true);
        } catch (rawErr: unknown) {
          errorMessage.value = extractErrorDetail(
            rawErr,
            t('webfig.ppp_queues.err_delete_profile'),
          );
        }
      },
    };
  }

  function setTab(tab: typeof activeTab.value) {
    activeTab.value = tab;
    loadPppData();
  }

  let isRefreshBound = false;

  function handleWebFigRefresh() {
    loadPppData(true);
  }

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
    loadPppData();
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
  <div class="ppp-queues-view">
    <header class="view-header">
      <div>
        <h2 class="view-title">{{ t('webfig.ppp_queues.title') }}</h2>
        <p class="view-subtitle">
          {{ t('webfig.ppp_queues.subtitle') }}
        </p>
      </div>

      <div class="header-actions">
        <button
          v-if="activeTab === 'ppp-secrets'"
          type="button"
          class="btn-primary"
          @click="isCreateSecretModalOpen = true"
        >
          {{ t('webfig.ppp_queues.btn_create_secret') }}
        </button>
        <button
          v-if="activeTab === 'ppp-profiles'"
          type="button"
          class="btn-primary"
          @click="isCreateProfileModalOpen = true"
        >
          {{ t('webfig.ppp_queues.btn_create_profile') }}
        </button>
        <button
          v-if="activeTab === 'pppoe-servers'"
          type="button"
          class="btn-primary"
          @click="isCreateServerModalOpen = true"
        >
          {{ t('webfig.ppp_queues.btn_create_server') }}
        </button>
        <button
          v-if="activeTab === 'simple-queues'"
          type="button"
          class="btn-primary"
          @click="openCreateQueueModal"
        >
          {{ t('webfig.ppp_queues.btn_create_queue') }}
        </button>
        <button
          v-if="activeTab === 'queue-tree'"
          type="button"
          class="btn-primary"
          @click="isCreateTreeModalOpen = true"
        >
          {{ t('webfig.ppp_queues.btn_create_tree') }}
        </button>
        <button
          id="btn-webfig-refresh"
          type="button"
          class="btn-refresh font-tabular"
          :disabled="isLoading"
          :aria-label="t('webfig.ppp_queues.refresh_aria')"
          @click="loadPppData(true)"
        >
          {{ t('webfig.ppp_queues.refresh_btn') }}
        </button>
      </div>
    </header>

    <div v-if="actionMessage" class="banner banner--success font-tabular" role="status">
      {{ actionMessage }}
    </div>
    <div v-if="errorMessage" class="banner banner--error" role="alert">
      {{ errorMessage }}
    </div>

    <!-- Navegación de Subpestañas -->
    <nav class="subtabs-bar" role="tablist" :aria-label="t('webfig.ppp_queues.subtabs_aria')">
      <button
        type="button"
        class="btn-subtab"
        :class="{ 'btn-subtab--active': activeTab === 'pppoe-active' }"
        role="tab"
        :aria-selected="activeTab === 'pppoe-active'"
        @click="setTab('pppoe-active')"
      >
        {{ t('webfig.ppp_queues.tab_active') }}
      </button>
      <button
        type="button"
        class="btn-subtab"
        :class="{ 'btn-subtab--active': activeTab === 'ppp-secrets' }"
        role="tab"
        :aria-selected="activeTab === 'ppp-secrets'"
        @click="setTab('ppp-secrets')"
      >
        {{ t('webfig.ppp_queues.tab_secrets') }}
      </button>
      <button
        type="button"
        class="btn-subtab"
        :class="{ 'btn-subtab--active': activeTab === 'ppp-profiles' }"
        role="tab"
        :aria-selected="activeTab === 'ppp-profiles'"
        @click="setTab('ppp-profiles')"
      >
        {{ t('webfig.ppp_queues.tab_profiles') }}
      </button>
      <button
        type="button"
        class="btn-subtab"
        :class="{ 'btn-subtab--active': activeTab === 'pppoe-servers' }"
        role="tab"
        :aria-selected="activeTab === 'pppoe-servers'"
        @click="setTab('pppoe-servers')"
      >
        {{ t('webfig.ppp_queues.tab_servers') }}
      </button>
      <button
        type="button"
        class="btn-subtab"
        :class="{ 'btn-subtab--active': activeTab === 'simple-queues' }"
        role="tab"
        :aria-selected="activeTab === 'simple-queues'"
        @click="setTab('simple-queues')"
      >
        {{ t('webfig.ppp_queues.tab_queues') }}
      </button>
      <button
        type="button"
        class="btn-subtab"
        :class="{ 'btn-subtab--active': activeTab === 'queue-tree' }"
        role="tab"
        :aria-selected="activeTab === 'queue-tree'"
        @click="setTab('queue-tree')"
      >
        {{ t('webfig.ppp_queues.tab_queue_tree') }}
      </button>
    </nav>

    <!-- Contenidos -->
    <div class="content-block">
      <!-- Pestaña 1: Sesiones Activas -->
      <div v-if="activeTab === 'pppoe-active'">
        <div class="ppp-search-bar">
          <input
            v-model="pppSearchQuery"
            type="search"
            class="search-input font-tabular"
            :placeholder="t('webfig.ppp_queues.search_placeholder')"
            :aria-label="t('webfig.ppp_queues.search_aria')"
          />
        </div>
        <RgDataTable
          :columns="pppColumns"
          :rows="filteredPppSessions"
          :caption="t('webfig.ppp_queues.cap_active')"
          row-key="id"
        >
          <template #actions="{ row }">
            <button
              type="button"
              class="btn-row-action btn-row-action--danger"
              :aria-label="t('webfig.ppp_queues.kick_aria', { name: row.name })"
              :title="t('webfig.ppp_queues.kick_title')"
              @click="handleReconnectPpp(row)"
            >
              {{ t('webfig.ppp_queues.kick_btn') }}
            </button>
          </template>
        </RgDataTable>
      </div>

      <!-- Pestaña 2: Secretos PPP -->
      <div v-else-if="activeTab === 'ppp-secrets'">
        <RgDataTable
          :columns="secretColumns"
          :rows="pppSecrets"
          :caption="t('webfig.ppp_queues.cap_secrets')"
          row-key="id"
        >
          <template #actions="{ row }">
            <div class="row-actions-group">
              <button
                type="button"
                class="btn-row-action"
                :title="t('webfig.ppp_queues.edit_secret_title')"
                :aria-label="t('webfig.ppp_queues.edit_secret_aria', { name: row.name })"
                @click="openEditSecretModal(row)"
              >
                ✏
              </button>
              <button
                type="button"
                class="btn-row-action"
                :title="
                  row.disabled
                    ? t('webfig.ppp_queues.enable_secret')
                    : t('webfig.ppp_queues.disable_secret')
                "
                :aria-label="
                  row.disabled
                    ? t('webfig.ppp_queues.enable_secret')
                    : t('webfig.ppp_queues.disable_secret')
                "
                @click="handleToggleSecret(row)"
              >
                {{ row.disabled ? '▶' : '⏸' }}
              </button>
              <button
                type="button"
                class="btn-row-action btn-row-action--danger"
                :title="t('webfig.ppp_queues.delete_secret_title')"
                :aria-label="t('webfig.ppp_queues.delete_secret_aria', { name: row.name })"
                @click="handleDeleteSecret(row)"
              >
                🗑
              </button>
            </div>
          </template>
        </RgDataTable>
      </div>

      <!-- Pestaña 3: Perfiles PPP -->
      <div v-else-if="activeTab === 'ppp-profiles'">
        <RgDataTable
          :columns="profileColumns"
          :rows="pppProfiles"
          :caption="t('webfig.ppp_queues.cap_profiles')"
          row-key="id"
        >
          <template #actions="{ row }">
            <div class="row-actions-group">
              <button
                type="button"
                class="btn-row-action"
                :title="t('webfig.ppp_queues.edit_profile_title')"
                :aria-label="t('webfig.ppp_queues.edit_profile_aria', { name: row.name })"
                @click="openEditProfileModal(row)"
              >
                ✏
              </button>
              <button
                type="button"
                class="btn-row-action btn-row-action--danger"
                :title="t('webfig.ppp_queues.delete_profile_title')"
                :aria-label="t('webfig.ppp_queues.delete_profile_aria', { name: row.name })"
                @click="handleDeleteProfile(row)"
              >
                🗑
              </button>
            </div>
          </template>
        </RgDataTable>
      </div>

      <!-- Pestaña 4: Servidores PPPoE -->
      <div v-else-if="activeTab === 'pppoe-servers'">
        <RgDataTable
          :columns="serverColumns"
          :rows="pppoeServers"
          :caption="t('webfig.ppp_queues.cap_servers')"
          row-key="id"
        >
          <template #actions="{ row }">
            <div class="row-actions-group">
              <button
                type="button"
                class="btn-row-action"
                :title="t('webfig.ppp_queues.edit_server_title')"
                :aria-label="t('webfig.ppp_queues.edit_server_aria', { name: row.service_name })"
                @click="openEditServerModal(row)"
              >
                ✏
              </button>
              <button
                type="button"
                class="btn-row-action"
                :title="
                  row.disabled
                    ? t('webfig.ppp_queues.enable_server')
                    : t('webfig.ppp_queues.disable_server')
                "
                :aria-label="
                  row.disabled
                    ? t('webfig.ppp_queues.enable_server')
                    : t('webfig.ppp_queues.disable_server')
                "
                @click="handleToggleServer(row)"
              >
                {{ row.disabled ? '▶' : '⏸' }}
              </button>
              <button
                type="button"
                class="btn-row-action btn-row-action--danger"
                :title="t('webfig.ppp_queues.delete_server_title')"
                :aria-label="t('webfig.ppp_queues.delete_server_aria', { name: row.service_name })"
                @click="handleDeleteServer(row)"
              >
                🗑
              </button>
            </div>
          </template>
        </RgDataTable>
      </div>

      <!-- Pestaña 5: Simple Queues -->
      <div v-else-if="activeTab === 'simple-queues'">
        <RgDataTable
          :columns="queueColumns"
          :rows="simpleQueues"
          :caption="t('webfig.ppp_queues.cap_queues')"
          row-key="id"
          :sortable-rows="true"
          @move-row="handleMoveSimpleQueue"
        >
          <template #actions="{ row }">
            <div class="row-actions-group">
              <button
                type="button"
                class="btn-row-action"
                :title="t('webfig.ppp_queues.edit_queue_title')"
                :aria-label="t('webfig.ppp_queues.edit_queue_aria', { name: row.name })"
                @click="openEditQueueModal(row)"
              >
                ✏
              </button>
              <button
                type="button"
                class="btn-row-action"
                :title="
                  row.disabled
                    ? t('webfig.ppp_queues.enable_queue')
                    : t('webfig.ppp_queues.disable_queue')
                "
                :aria-label="
                  row.disabled
                    ? t('webfig.ppp_queues.enable_queue')
                    : t('webfig.ppp_queues.disable_queue')
                "
                @click="handleToggleQueue(row)"
              >
                {{ row.disabled ? '▶' : '⏸' }}
              </button>
              <button
                type="button"
                class="btn-row-action btn-row-action--danger"
                :title="t('webfig.ppp_queues.delete_queue_title')"
                :aria-label="t('webfig.ppp_queues.delete_queue_aria', { name: row.name })"
                @click="handleDeleteQueue(row)"
              >
                🗑
              </button>
            </div>
          </template>
        </RgDataTable>
      </div>

      <!-- Pestaña 6: Queue Tree (HTB) & Tipos -->
      <div v-else-if="activeTab === 'queue-tree'" class="font-tabular">
        <div
          style="
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 1rem;
          "
        >
          <div>
            <h3 style="margin: 0; color: #00e5ff">{{ t('webfig.ppp_queues.tree_heading') }}</h3>
            <p style="margin: 4px 0 0 0; font-size: 0.85rem; color: #94a3b8">
              {{ t('webfig.ppp_queues.tree_subtitle') }}
            </p>
          </div>
          <button type="button" class="btn-primary" @click="isCreateTreeModalOpen = true">
            {{ t('webfig.ppp_queues.btn_new_tree') }}
          </button>
        </div>

        <table class="rg-table font-tabular" style="width: 100%">
          <thead>
            <tr>
              <th scope="col">{{ t('webfig.ppp_queues.th_name') }}</th>
              <th scope="col">{{ t('webfig.ppp_queues.th_parent') }}</th>
              <th scope="col">{{ t('webfig.ppp_queues.th_packet_mark') }}</th>
              <th scope="col">{{ t('webfig.ppp_queues.th_limit_at') }}</th>
              <th scope="col">{{ t('webfig.ppp_queues.th_max_limit') }}</th>
              <th scope="col">{{ t('webfig.ppp_queues.th_priority') }}</th>
              <th scope="col">{{ t('webfig.ppp_queues.col_actions') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="queueTrees.length === 0">
              <td colspan="7" class="text-center" style="padding: 1rem; color: #64748b">
                {{ t('webfig.ppp_queues.tree_empty') }}
              </td>
            </tr>
            <tr v-for="tree in queueTrees" :key="String(tree.name || tree['.id'] || '')">
              <td class="font-bold text-cyan font-mono">{{ tree.name }}</td>
              <td class="font-mono">{{ tree.parent }}</td>
              <td class="font-mono text-emerald">
                {{ tree['packet-mark'] || tree.packet_mark || 'no-mark' }}
              </td>
              <td class="font-mono">{{ tree['limit-at'] || tree.limit_at || '0' }}</td>
              <td class="font-mono font-bold">{{ tree['max-limit'] || tree.max_limit || '0' }}</td>
              <td>
                <span class="badge-type">P{{ tree.priority || 8 }}</span>
              </td>
              <td>
                <button
                  type="button"
                  class="btn-row-action btn-row-action--danger"
                  :title="t('webfig.ppp_queues.delete_tree_title')"
                  @click="handleDeleteQueueTree(tree)"
                >
                  🗑
                </button>
              </td>
            </tr>
          </tbody>
        </table>

        <!-- Visualizador de Queue Types -->
        <div
          style="
            margin-top: 1.5rem;
            background: rgba(15, 23, 42, 0.6);
            border: 1px solid rgba(255, 255, 255, 0.08);
            border-radius: 8px;
            padding: 1rem;
          "
        >
          <h4 style="margin: 0 0 8px 0; color: #cbd5e1">
            {{ t('webfig.ppp_queues.queue_types_heading', { count: queueTypes.length }) }}
          </h4>
          <div style="display: flex; gap: 8px; flex-wrap: wrap">
            <span
              v-for="qt in queueTypes"
              :key="String(qt.name || qt['.id'] || '')"
              class="badge-type font-mono"
              :title="
                t('webfig.ppp_queues.queue_type_title', { kind: String(qt.kind || 'default') })
              "
            >
              {{ qt.name }} ({{ qt.kind || 'pcq' }})
            </span>
          </div>
        </div>
      </div>
    </div>

    <!-- Modal Táctico de Creación/Edición de Cola Simple -->
    <RgSimpleQueueModal
      :is-open="isCreateQueueModalOpen"
      :is-editing="isEditingQueue"
      :initial-queue="selectedQueue"
      @close="isCreateQueueModalOpen = false"
      @save="handleSaveQueue"
    />

    <!-- Modal Crear Secreto PPP -->
    <div
      v-if="isCreateSecretModalOpen"
      class="modal-backdrop"
      @click.self="isCreateSecretModalOpen = false"
    >
      <div class="modal-card" role="dialog" aria-labelledby="modal-secret-title" aria-modal="true">
        <header class="modal-header">
          <h2 id="modal-secret-title">{{ t('webfig.ppp_queues.modal_create_secret_title') }}</h2>
          <button
            type="button"
            class="btn-close"
            :aria-label="t('common.close')"
            @click="isCreateSecretModalOpen = false"
          >
            ✕
          </button>
        </header>
        <form class="modal-form" @submit.prevent="handleCreateSecret">
          <div class="form-group">
            <label for="sec-name">{{ t('webfig.ppp_queues.lbl_username') }}</label>
            <input
              id="sec-name"
              v-model="newSecret.name"
              required
              :placeholder="t('webfig.ppp_queues.ph_username')"
            />
          </div>
          <div class="form-group">
            <label for="sec-pwd">{{ t('webfig.ppp_queues.lbl_password') }}</label>
            <input
              id="sec-pwd"
              v-model="newSecret.password"
              type="password"
              required
              :placeholder="t('webfig.ppp_queues.ph_password')"
            />
          </div>
          <div class="form-group">
            <label for="sec-svc">{{ t('webfig.ppp_queues.lbl_service') }}</label>
            <select id="sec-svc" v-model="newSecret.service">
              <option value="any">{{ t('webfig.ppp_queues.opt_any') }}</option>
              <option value="pppoe">PPPoE</option>
              <option value="pptp">PPTP</option>
              <option value="l2tp">L2TP</option>
              <option value="ovpn">OpenVPN</option>
            </select>
          </div>
          <div class="form-group">
            <label for="sec-prof">{{ t('webfig.ppp_queues.lbl_profile') }}</label>
            <input
              id="sec-prof"
              v-model="newSecret.profile"
              :placeholder="t('webfig.ppp_queues.ph_profile')"
            />
          </div>
          <div class="form-group">
            <label for="sec-local">{{ t('webfig.ppp_queues.lbl_local_ip_opt') }}</label>
            <input
              id="sec-local"
              v-model="newSecret.local_address"
              :placeholder="t('webfig.ppp_queues.ph_local_ip')"
            />
          </div>
          <div class="form-group">
            <label for="sec-remote">{{ t('webfig.ppp_queues.lbl_remote_ip_opt') }}</label>
            <input
              id="sec-remote"
              v-model="newSecret.remote_address"
              :placeholder="t('webfig.ppp_queues.ph_remote_ip')"
            />
          </div>
          <div class="form-group">
            <label for="sec-caller-id">{{ t('webfig.ppp_queues.lbl_caller_id_opt') }}</label>
            <input
              id="sec-caller-id"
              v-model="newSecret.caller_id"
              :placeholder="t('webfig.ppp_queues.ph_mac')"
            />
          </div>
          <footer class="modal-footer">
            <button type="button" class="btn-secondary" @click="isCreateSecretModalOpen = false">
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-primary" :disabled="isLoading">
              {{ t('webfig.ppp_queues.btn_create_safemode') }}
            </button>
          </footer>
        </form>
      </div>
    </div>

    <!-- Modal Crear Perfil PPP -->
    <div
      v-if="isCreateProfileModalOpen"
      class="modal-backdrop"
      @click.self="isCreateProfileModalOpen = false"
    >
      <div class="modal-card" role="dialog" aria-labelledby="modal-profile-title" aria-modal="true">
        <header class="modal-header">
          <h2 id="modal-profile-title">{{ t('webfig.ppp_queues.modal_create_profile_title') }}</h2>
          <button
            type="button"
            class="btn-close"
            :aria-label="t('common.close')"
            @click="isCreateProfileModalOpen = false"
          >
            ✕
          </button>
        </header>
        <form class="modal-form" @submit.prevent="handleCreateProfile">
          <div class="form-group">
            <label for="prof-name">{{ t('webfig.ppp_queues.lbl_profile_name') }}</label>
            <input
              id="prof-name"
              v-model="newProfile.name"
              required
              :placeholder="t('webfig.ppp_queues.ph_profile_name')"
            />
          </div>
          <div class="form-group">
            <label for="prof-rate">{{ t('webfig.ppp_queues.lbl_rate_limit') }}</label>
            <input
              id="prof-rate"
              v-model="newProfile.rate_limit"
              :placeholder="t('webfig.ppp_queues.ph_rate_limit')"
            />
          </div>
          <div class="form-group">
            <label for="prof-dns">{{ t('webfig.ppp_queues.lbl_dns_servers') }}</label>
            <input
              id="prof-dns"
              v-model="newProfile.dns_server"
              :placeholder="t('webfig.ppp_queues.ph_dns')"
            />
          </div>
          <div class="form-group">
            <label for="prof-only-one">{{ t('webfig.ppp_queues.lbl_only_one_isp') }}</label>
            <select id="prof-only-one" v-model="newProfile.only_one">
              <option value="yes">{{ t('webfig.ppp_queues.opt_yes_isp') }}</option>
              <option value="default">default</option>
              <option value="no">no</option>
            </select>
          </div>
          <footer class="modal-footer">
            <button type="button" class="btn-secondary" @click="isCreateProfileModalOpen = false">
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-primary" :disabled="isLoading">
              {{ t('webfig.ppp_queues.btn_create_profile_submit') }}
            </button>
          </footer>
        </form>
      </div>
    </div>

    <!-- Modal Crear Servidor PPPoE -->
    <div
      v-if="isCreateServerModalOpen"
      class="modal-backdrop"
      @click.self="isCreateServerModalOpen = false"
    >
      <div class="modal-card" role="dialog" aria-labelledby="modal-server-title" aria-modal="true">
        <header class="modal-header">
          <h2 id="modal-server-title">{{ t('webfig.ppp_queues.modal_create_server_title') }}</h2>
          <button
            type="button"
            class="btn-close"
            :aria-label="t('common.close')"
            @click="isCreateServerModalOpen = false"
          >
            ✕
          </button>
        </header>
        <form class="modal-form" @submit.prevent="handleCreateServer">
          <div class="form-group">
            <label for="srv-name">{{ t('webfig.ppp_queues.lbl_service_name') }}</label>
            <input
              id="srv-name"
              v-model="newServer.service_name"
              required
              :placeholder="t('webfig.ppp_queues.ph_service_name')"
            />
          </div>
          <div class="form-group">
            <label for="srv-iface">{{ t('webfig.ppp_queues.lbl_iface_bridge') }}</label>
            <input
              id="srv-iface"
              v-model="newServer.interface"
              required
              :placeholder="t('webfig.ppp_queues.ph_iface_bridge')"
            />
          </div>
          <div class="form-group">
            <label for="srv-prof">{{ t('webfig.ppp_queues.lbl_default_profile') }}</label>
            <input
              id="srv-prof"
              v-model="newServer.default_profile"
              :placeholder="t('webfig.ppp_queues.ph_profile')"
            />
          </div>
          <div class="form-group">
            <label for="srv-mtu">{{ t('webfig.ppp_queues.lbl_max_mtu') }}</label>
            <input
              id="srv-mtu"
              v-model.number="newServer.max_mtu"
              type="number"
              min="1280"
              max="1500"
            />
          </div>
          <div class="form-group">
            <label for="srv-keepalive">{{ t('webfig.ppp_queues.lbl_keepalive_anti') }}</label>
            <input
              id="srv-keepalive"
              v-model.number="newServer.keepalive_timeout"
              type="number"
              min="1"
              max="3600"
            />
          </div>
          <div class="form-group">
            <label
              for="srv-one-session"
              style="display: flex; align-items: center; gap: 8px; cursor: pointer"
            >
              <input
                id="srv-one-session"
                v-model="newServer.one_session_per_host"
                type="checkbox"
              />
              {{ t('webfig.ppp_queues.lbl_one_session_mac') }}
            </label>
          </div>
          <footer class="modal-footer">
            <button type="button" class="btn-secondary" @click="isCreateServerModalOpen = false">
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-primary" :disabled="isLoading">
              {{ t('webfig.ppp_queues.btn_activate_server') }}
            </button>
          </footer>
        </form>
      </div>
    </div>

    <!-- Modal Editar Secreto PPP -->
    <div
      v-if="isEditSecretModalOpen"
      class="modal-backdrop"
      @click.self="isEditSecretModalOpen = false"
    >
      <div
        class="modal-card"
        role="dialog"
        aria-labelledby="modal-edit-secret-title"
        aria-modal="true"
      >
        <header class="modal-header">
          <h2 id="modal-edit-secret-title">
            {{ t('webfig.ppp_queues.modal_edit_secret_title', { name: editSecretForm.name }) }}
          </h2>
          <button
            type="button"
            class="btn-close"
            :aria-label="t('common.close')"
            @click="isEditSecretModalOpen = false"
          >
            ✕
          </button>
        </header>
        <form class="modal-form" @submit.prevent="handleUpdateSecret">
          <div class="form-group">
            <label for="edit-sec-name">{{ t('webfig.ppp_queues.lbl_username') }}</label>
            <input id="edit-sec-name" v-model="editSecretForm.name" required />
          </div>
          <div class="form-group">
            <label for="edit-sec-pwd">{{ t('webfig.ppp_queues.lbl_new_password_opt') }}</label>
            <input
              id="edit-sec-pwd"
              v-model="editSecretForm.password"
              type="password"
              :placeholder="t('webfig.ppp_queues.ph_no_changes')"
            />
          </div>
          <div class="form-group">
            <label for="edit-sec-svc">{{ t('webfig.ppp_queues.lbl_service') }}</label>
            <select id="edit-sec-svc" v-model="editSecretForm.service">
              <option value="any">{{ t('webfig.ppp_queues.opt_any') }}</option>
              <option value="pppoe">PPPoE</option>
              <option value="pptp">PPTP</option>
              <option value="l2tp">L2TP</option>
              <option value="ovpn">OpenVPN</option>
            </select>
          </div>
          <div class="form-group">
            <label for="edit-sec-prof">{{ t('webfig.ppp_queues.lbl_profile') }}</label>
            <input id="edit-sec-prof" v-model="editSecretForm.profile" />
          </div>
          <div class="form-group">
            <label for="edit-sec-local">{{ t('webfig.ppp_queues.lbl_local_ip') }}</label>
            <input id="edit-sec-local" v-model="editSecretForm.local_address" />
          </div>
          <div class="form-group">
            <label for="edit-sec-remote">{{ t('webfig.ppp_queues.lbl_remote_ip') }}</label>
            <input id="edit-sec-remote" v-model="editSecretForm.remote_address" />
          </div>
          <div class="form-group">
            <label for="edit-sec-caller-id">{{ t('webfig.ppp_queues.lbl_caller_id_clear') }}</label>
            <input
              id="edit-sec-caller-id"
              v-model="editSecretForm.caller_id"
              :placeholder="t('webfig.ppp_queues.ph_mac')"
            />
          </div>
          <div class="form-group">
            <label for="edit-sec-comment">{{ t('webfig.ppp_queues.lbl_comment') }}</label>
            <input id="edit-sec-comment" v-model="editSecretForm.comment" />
          </div>
          <footer class="modal-footer">
            <button type="button" class="btn-secondary" @click="isEditSecretModalOpen = false">
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-primary" :disabled="isLoading">
              {{ t('webfig.ppp_queues.btn_save_changes') }}
            </button>
          </footer>
        </form>
      </div>
    </div>

    <!-- Modal Editar Perfil PPP -->
    <div
      v-if="isEditProfileModalOpen"
      class="modal-backdrop"
      @click.self="isEditProfileModalOpen = false"
    >
      <div
        class="modal-card"
        role="dialog"
        aria-labelledby="modal-edit-profile-title"
        aria-modal="true"
      >
        <header class="modal-header">
          <h2 id="modal-edit-profile-title">
            {{ t('webfig.ppp_queues.modal_edit_profile_title', { name: editProfileForm.name }) }}
          </h2>
          <button
            type="button"
            class="btn-close"
            :aria-label="t('common.close')"
            @click="isEditProfileModalOpen = false"
          >
            ✕
          </button>
        </header>
        <form class="modal-form" @submit.prevent="handleUpdateProfile">
          <div class="form-group">
            <label for="edit-prof-name">{{ t('webfig.ppp_queues.lbl_profile_name') }}</label>
            <input id="edit-prof-name" v-model="editProfileForm.name" required />
          </div>
          <div class="form-group">
            <label for="edit-prof-local">{{ t('webfig.ppp_queues.lbl_local_pool') }}</label>
            <input id="edit-prof-local" v-model="editProfileForm.local_address" />
          </div>
          <div class="form-group">
            <label for="edit-prof-remote">{{ t('webfig.ppp_queues.lbl_remote_pool') }}</label>
            <input id="edit-prof-remote" v-model="editProfileForm.remote_address" />
          </div>
          <div class="form-group">
            <label for="edit-prof-rate">{{ t('webfig.ppp_queues.lbl_rate_limit') }}</label>
            <input
              id="edit-prof-rate"
              v-model="editProfileForm.rate_limit"
              :placeholder="t('webfig.ppp_queues.ph_rate_limit')"
            />
          </div>
          <div class="form-group">
            <label for="edit-prof-dns">{{ t('webfig.ppp_queues.lbl_dns_servers') }}</label>
            <input id="edit-prof-dns" v-model="editProfileForm.dns_server" />
          </div>
          <div class="form-group">
            <label for="edit-prof-only-one">{{ t('webfig.ppp_queues.lbl_only_one') }}</label>
            <select id="edit-prof-only-one" v-model="editProfileForm.only_one">
              <option value="default">default</option>
              <option value="yes">yes</option>
              <option value="no">no</option>
            </select>
          </div>
          <footer class="modal-footer">
            <button type="button" class="btn-secondary" @click="isEditProfileModalOpen = false">
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-primary" :disabled="isLoading">
              {{ t('webfig.ppp_queues.btn_save_changes') }}
            </button>
          </footer>
        </form>
      </div>
    </div>

    <!-- Modal Editar Servidor PPPoE -->
    <div
      v-if="isEditServerModalOpen"
      class="modal-backdrop"
      @click.self="isEditServerModalOpen = false"
    >
      <div
        class="modal-card"
        role="dialog"
        aria-labelledby="modal-edit-server-title"
        aria-modal="true"
      >
        <header class="modal-header">
          <h2 id="modal-edit-server-title">
            {{
              t('webfig.ppp_queues.modal_edit_server_title', { name: editServerForm.service_name })
            }}
          </h2>
          <button
            type="button"
            class="btn-close"
            :aria-label="t('common.close')"
            @click="isEditServerModalOpen = false"
          >
            ✕
          </button>
        </header>
        <form class="modal-form" @submit.prevent="handleUpdateServer">
          <div class="form-group">
            <label for="edit-srv-name">{{ t('webfig.ppp_queues.lbl_service_name') }}</label>
            <input id="edit-srv-name" v-model="editServerForm.service_name" required />
          </div>
          <div class="form-group">
            <label for="edit-srv-iface">{{ t('webfig.ppp_queues.lbl_iface_bridge') }}</label>
            <input id="edit-srv-iface" v-model="editServerForm.interface" required />
          </div>
          <div class="form-group">
            <label for="edit-srv-prof">{{ t('webfig.ppp_queues.lbl_default_profile') }}</label>
            <input id="edit-srv-prof" v-model="editServerForm.default_profile" />
          </div>
          <div class="form-group">
            <label for="edit-srv-mtu">{{ t('webfig.ppp_queues.lbl_max_mtu') }}</label>
            <input
              id="edit-srv-mtu"
              v-model.number="editServerForm.max_mtu"
              type="number"
              min="1280"
              max="1500"
            />
          </div>
          <div class="form-group">
            <label for="edit-srv-keepalive">{{ t('webfig.ppp_queues.lbl_keepalive_anti') }}</label>
            <input
              id="edit-srv-keepalive"
              v-model.number="editServerForm.keepalive_timeout"
              type="number"
              min="1"
              max="3600"
            />
          </div>
          <div class="form-group">
            <label
              for="edit-srv-one-session"
              style="display: flex; align-items: center; gap: 8px; cursor: pointer"
            >
              <input
                id="edit-srv-one-session"
                v-model="editServerForm.one_session_per_host"
                type="checkbox"
              />
              {{ t('webfig.ppp_queues.lbl_one_session_mac') }}
            </label>
          </div>
          <footer class="modal-footer">
            <button type="button" class="btn-secondary" @click="isEditServerModalOpen = false">
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-primary" :disabled="isLoading">
              {{ t('webfig.ppp_queues.btn_save_changes') }}
            </button>
          </footer>
        </form>
      </div>
    </div>

    <!-- Modal Crear Queue Tree -->
    <div
      v-if="isCreateTreeModalOpen"
      class="modal-backdrop"
      @click.self="isCreateTreeModalOpen = false"
    >
      <div class="modal-card" role="dialog" aria-labelledby="modal-tree-title" aria-modal="true">
        <header class="modal-header">
          <h2 id="modal-tree-title">{{ t('webfig.ppp_queues.modal_create_tree_title') }}</h2>
          <button
            type="button"
            class="btn-close"
            :aria-label="t('common.close')"
            @click="isCreateTreeModalOpen = false"
          >
            ✕
          </button>
        </header>
        <form class="modal-form" @submit.prevent="handleCreateQueueTree">
          <div class="form-group">
            <label for="tree-name">{{ t('webfig.ppp_queues.lbl_tree_name') }}</label>
            <input
              id="tree-name"
              v-model="newTreeForm.name"
              required
              :placeholder="t('webfig.ppp_queues.ph_tree_name')"
            />
          </div>
          <div class="form-group">
            <label for="tree-parent">{{ t('webfig.ppp_queues.lbl_tree_parent') }}</label>
            <input
              id="tree-parent"
              v-model="newTreeForm.parent"
              required
              :placeholder="t('webfig.ppp_queues.ph_tree_parent')"
            />
          </div>
          <div class="form-group">
            <label for="tree-pmark">{{ t('webfig.ppp_queues.lbl_tree_pmark') }}</label>
            <input
              id="tree-pmark"
              v-model="newTreeForm.packet_mark"
              :placeholder="t('webfig.ppp_queues.ph_tree_pmark')"
            />
          </div>
          <div class="form-row" style="display: grid; grid-template-columns: 1fr 1fr; gap: 8px">
            <div class="form-group">
              <label for="tree-limit">{{ t('webfig.ppp_queues.lbl_tree_limit') }}</label>
              <input id="tree-limit" v-model="newTreeForm.limit_at" placeholder="1M" />
            </div>
            <div class="form-group">
              <label for="tree-max">{{ t('webfig.ppp_queues.lbl_tree_max') }}</label>
              <input id="tree-max" v-model="newTreeForm.max_limit" placeholder="10M" />
            </div>
          </div>
          <footer class="modal-footer">
            <button type="button" class="btn-secondary" @click="isCreateTreeModalOpen = false">
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-primary" :disabled="isLoading">
              {{ t('webfig.ppp_queues.btn_create_tree_submit') }}
            </button>
          </footer>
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
  .ppp-queues-view {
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
  .subtabs-bar {
    display: flex;
    gap: 8px;
    border-bottom: 1px solid var(--rg-border-grid);
    padding-bottom: 8px;
    overflow-x: auto;
  }
  .btn-subtab {
    background: transparent;
    color: var(--rg-text-secondary);
    border: 1px solid transparent;
    padding: 8px 14px;
    border-radius: 6px;
    font-size: 0.875rem;
    cursor: pointer;
    white-space: nowrap;
  }
  .btn-subtab--active {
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
  .row-actions-group {
    display: inline-flex;
    gap: 6px;
    align-items: center;
    justify-content: flex-end;
  }
  .btn-row-action {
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
  .btn-row-action:hover {
    border-color: var(--rg-accent-cyan, #22d3ee);
    color: var(--rg-accent-cyan, #22d3ee);
    background: rgba(34, 211, 238, 0.12);
    box-shadow: 0 0 8px rgba(34, 211, 238, 0.15);
  }
  .btn-row-action--danger {
    border-color: rgba(239, 68, 68, 0.35);
    color: #fca5a5;
  }
  .btn-row-action--danger:hover {
    border-color: #ef4444;
    color: #ef4444;
    background: rgba(239, 68, 68, 0.15);
    box-shadow: 0 0 8px rgba(239, 68, 68, 0.2);
  }
  .ppp-search-bar {
    display: flex;
    align-items: center;
    margin-bottom: 10px;
  }
  .search-input {
    background: var(--rg-bg-input, #0f172a);
    color: var(--rg-text-primary, #f8fafc);
    border: 1px solid var(--rg-border-grid, #334155);
    border-radius: 6px;
    padding: 6px 12px;
    width: 100%;
    max-width: 360px;
    font-size: 0.875rem;
  }
  .search-input::placeholder {
    color: var(--rg-text-secondary, #94a3b8);
  }
  .search-input:focus {
    outline: 2px solid var(--rg-accent-cyan, #22d3ee);
    outline-offset: 1px;
    border-color: var(--rg-accent-cyan, #22d3ee);
  }
</style>
