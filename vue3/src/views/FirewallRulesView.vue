<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  /* eslint-disable sonarjs/cognitive-complexity, sonarjs/no-duplicate-string */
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
  import { useRoute, useRouter } from 'vue-router';
  import { http } from '@/api/httpClient';
  import { useWebFigStore } from '@/stores/useWebFigStore';
  import { useI18n } from '@/composables/useI18n';
  import type { TableColumn, FirewallRuleItem } from '@/types';
  import RgDataTable from '@/components/common/RgDataTable.vue';
  import RgFirewallRuleModal from '@/components/webfig/RgFirewallRuleModal.vue';
  import RgConfirmModal from '@/components/common/RgConfirmModal.vue';

  const { t } = useI18n();

  const route = useRoute();
  const router = useRouter();
  const routerId = computed(() => String(route.params.routerId || ''));
  const webFigStore = useWebFigStore();

  const activeProto = ref<'ip' | 'ipv6'>(
    String((route as { query?: Record<string, string> })?.query?.proto || '').toLowerCase() ===
      'ipv6'
      ? 'ipv6'
      : 'ip',
  );
  const activeTab = ref<'filter' | 'nat' | 'mangle' | 'raw' | 'address-list' | 'connections'>(
    'filter',
  );

  function setProto(proto: 'ip' | 'ipv6') {
    if (activeProto.value === proto) return;
    activeProto.value = proto;
    try {
      const nextQuery = { ...((route as { query?: Record<string, string> })?.query || {}) };
      if (proto === 'ipv6') {
        nextQuery.proto = 'ipv6';
      } else {
        delete nextQuery.proto;
      }
      router?.replace?.({ query: nextQuery });
    } catch {
      // Ignorar en entornos de prueba sin router completo
    }
    loadFirewallRules();
  }

  watch(
    () => (route as { query?: Record<string, string> })?.query?.proto,
    (newProto) => {
      const normalized = String(newProto || '').toLowerCase() === 'ipv6' ? 'ipv6' : 'ip';
      if (activeProto.value !== normalized) {
        activeProto.value = normalized;
        loadFirewallRules();
      }
    },
  );
  const chainFilter = ref<string>('all');
  const isLoading = ref(false);
  const rulesList = ref<FirewallRuleItem[]>([]);
  const isMoving = ref(false);
  const isResetting = ref(false);
  const actionMessage = ref('');
  const errorMessage = ref('');

  // Modales
  const isRuleModalOpen = ref(false);
  const isEditingRule = ref(false);
  const selectedRule = ref<FirewallRuleItem | null>(null);

  const isAddressListModalOpen = ref(false);
  const isEditingAddressList = ref(false);
  const editingAddressListId = ref('');
  const addressListForm = ref({
    list: 'allowlist-noc',
    address: '',
    timeout: '',
    comment: '',
  });

  // Wizards NAT
  const isMasqueradeWizardOpen = ref(false);
  const masqueradeWan = ref('ether1');

  const isPortForwardWizardOpen = ref(false);
  const portForward = ref({
    in_interface: 'ether1',
    protocol: 'tcp',
    dst_port: 8080,
    to_addresses: '192.168.88.50',
    to_ports: 80,
    auto_filter: true,
  });

  const columns = computed<TableColumn<FirewallRuleItem>[]>(() => [
    { key: 'chain', label: t('webfig.firewall.col_chain'), sortable: true },
    { key: 'action', label: t('webfig.firewall.col_action'), sortable: true },
    { key: 'src_address', label: 'Src Address' },
    { key: 'dst_address', label: 'Dst Address' },
    { key: 'protocol', label: 'Proto' },
    { key: 'dst_port', label: 'Dst Port' },
    {
      key: 'traffic',
      label: t('webfig.firewall.col_traffic'),
      align: 'right',
      formatter: (row) => `${formatBytes(row.bytes)} (${row.packets} pkts)`,
    },
    { key: 'comment', label: t('webfig.firewall.col_comment') },
    { key: 'actions', label: t('common.actions'), align: 'center' },
  ]);

  function formatBytes(bytes: number): string {
    if (bytes >= 1000000000) return `${(bytes / 1000000000).toFixed(2)} GB`;
    if (bytes >= 1000000) return `${(bytes / 1000000).toFixed(1)} MB`;
    if (bytes >= 1000) return `${(bytes / 1000).toFixed(0)} KB`;
    return `${bytes} B`;
  }

  const computedColumns = computed<TableColumn<FirewallRuleItem>[]>(() => {
    if (activeTab.value === 'address-list') {
      return [
        { key: 'chain', label: t('webfig.firewall.col_list_name'), sortable: true },
        { key: 'action', label: t('webfig.firewall.col_ip_network'), sortable: true },
        { key: 'comment', label: t('webfig.firewall.col_comment_timeout') },
        { key: 'actions', label: t('common.actions'), align: 'center' },
      ];
    }
    if (activeTab.value === 'connections') {
      return [
        { key: 'protocol', label: t('webfig.firewall.col_protocol'), sortable: true },
        { key: 'src_address', label: t('webfig.firewall.col_src') },
        { key: 'dst_address', label: t('webfig.firewall.col_dst') },
        { key: 'chain', label: t('webfig.firewall.col_tcp_state') },
        { key: 'comment', label: 'Timeout' },
        { key: 'actions', label: t('common.actions'), align: 'center' },
      ];
    }
    return columns.value;
  });

  const filteredRules = computed(() => {
    if (activeTab.value === 'address-list' || activeTab.value === 'connections') {
      return rulesList.value;
    }
    return rulesList.value.filter((r) => {
      if (chainFilter.value === 'all') return true;
      return r.chain.toLowerCase() === chainFilter.value.toLowerCase();
    });
  });

  async function loadFirewallRules(forceRefresh = false) {
    isLoading.value = true;
    errorMessage.value = '';
    try {
      const baseEndpoint =
        activeTab.value === 'connections'
          ? activeProto.value === 'ipv6'
            ? `/api/v1/routers/${routerId.value}/webfig/firewall/ipv6/connections`
            : `/api/v1/routers/${routerId.value}/webfig/firewall/connections`
          : `/api/v1/routers/${routerId.value}/webfig/firewall/${activeProto.value}/${activeTab.value}`;
      const query = forceRefresh ? '?refresh=true' : '';
      const endpoint = `${baseEndpoint}${query}`;
      const res = await http.get<WebFigDynamic[] | { items: WebFigDynamic[] }>(endpoint);
      const raw = Array.isArray(res.data) ? res.data : res.data?.items || [];
      rulesList.value = raw.map((item: WebFigDynamic) => ({
        ...(item as unknown as FirewallRuleItem),
        id: String(item.id || item['.id'] || ''),
        chain: String(
          item.chain ||
            (activeTab.value === 'address-list'
              ? item.list || ''
              : activeTab.value === 'connections'
                ? item['tcp-state'] || 'active'
                : 'forward'),
        ),
        action: String(
          item.action ||
            (activeTab.value === 'address-list'
              ? item.address || ''
              : activeTab.value === 'connections'
                ? item.protocol || ''
                : 'accept'),
        ),
        src_address: String(item.src_address || item['src-address'] || ''),
        dst_address: String(item.dst_address || item['dst-address'] || ''),
        protocol: String(item.protocol || ''),
        dst_port: String(item.dst_port || item['dst-port'] || ''),
        bytes: Number(item.bytes || 0),
        packets: Number(item.packets || 0),
        comment: String(item.comment || item.timeout || ''),
        disabled: item.disabled === true || item.disabled === 'true',
        dynamic: item.dynamic === true || item.dynamic === 'true',
        invalid: item.invalid === true || item.invalid === 'true',
      }));
    } catch (rawE: unknown) {
      const e = rawE as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      if (rulesList.value.length === 0) {
        rulesList.value = [];
      }
      errorMessage.value =
        e?.detail || e?.response?.data?.detail || e?.message || t('webfig.firewall.err_load');
    } finally {
      isLoading.value = false;
    }
  }

  function isInterceptedResponse(res: unknown): boolean {
    const rec = (res && typeof res === 'object' ? res : null) as {
      status?: number;
      isMakerCheckerIntercepted?: boolean;
      data?: { status?: string };
    } | null;
    return (
      rec?.status === 202 ||
      Boolean(rec?.isMakerCheckerIntercepted) ||
      rec?.data?.status === 'INTERCEPTED_FOR_APPROVAL'
    );
  }

  function openCreateRuleModal() {
    if (activeTab.value === 'address-list') {
      isEditingAddressList.value = false;
      editingAddressListId.value = '';
      addressListForm.value = { list: 'allowlist-noc', address: '', timeout: '', comment: '' };
      isAddressListModalOpen.value = true;
      return;
    }
    isEditingRule.value = false;
    selectedRule.value = null;
    isRuleModalOpen.value = true;
  }

  function openEditRuleModal(rule: FirewallRuleItem) {
    if (activeTab.value === 'address-list') {
      isEditingAddressList.value = true;
      editingAddressListId.value = rule.id;
      addressListForm.value = {
        list: rule.chain,
        address: rule.action,
        timeout: String((rule as unknown as WebFigDynamic).timeout || ''),
        comment: String(rule.comment || ''),
      };
      isAddressListModalOpen.value = true;
      return;
    }
    isEditingRule.value = true;
    selectedRule.value = rule;
    isRuleModalOpen.value = true;
  }

  async function handleSaveAddressList() {
    errorMessage.value = '';
    actionMessage.value = '';
    try {
      let res;
      if (isEditingAddressList.value && editingAddressListId.value) {
        res = await http.patch(
          `/api/v1/routers/${routerId.value}/webfig/firewall/${activeProto.value}/address-lists/${encodeURIComponent(editingAddressListId.value)}`,
          {
            list: addressListForm.value.list,
            address: addressListForm.value.address,
            timeout: addressListForm.value.timeout || undefined,
            comment: addressListForm.value.comment,
          },
        );
        const intercepted = webFigStore.handleMutationResponse(res, 60);
        actionMessage.value = intercepted
          ? (res.data as { detail?: string })?.detail || t('webfig.firewall.mc_address_list')
          : t('webfig.firewall.msg_al_updated');
      } else {
        res = await http.post(
          `/api/v1/routers/${routerId.value}/webfig/firewall/${activeProto.value}/address-lists`,
          {
            list: addressListForm.value.list,
            address: addressListForm.value.address,
            timeout: addressListForm.value.timeout || undefined,
            comment: addressListForm.value.comment || undefined,
          },
        );
        const intercepted = webFigStore.handleMutationResponse(res, 60);
        actionMessage.value = intercepted
          ? (res.data as { detail?: string })?.detail || t('webfig.firewall.mc_address_list')
          : t('webfig.firewall.msg_al_added');
      }
      isAddressListModalOpen.value = false;
      await loadFirewallRules(true);
    } catch (rawE: unknown) {
      const e = rawE as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      webFigStore.stopSafeMode?.();
      errorMessage.value =
        e?.detail || e?.response?.data?.detail || e?.message || t('webfig.firewall.err_save_al');
    }
  }

  function handleDuplicateRule(rule: FirewallRuleItem) {
    isEditingRule.value = false;
    selectedRule.value = {
      ...rule,
      id: '',
      comment: `${rule.comment || ''} (${t('webfig.firewall.copy_suffix')})`,
    };
    isRuleModalOpen.value = true;
  }

  async function handleSaveRule(payload: WebFigDynamic) {
    errorMessage.value = '';
    actionMessage.value = '';

    try {
      let res;
      if (isEditingRule.value && selectedRule.value?.id) {
        res = await http.patch(
          `/api/v1/routers/${routerId.value}/webfig/firewall/${activeProto.value}/${activeTab.value}/${selectedRule.value.id}`,
          payload,
        );
        const intercepted = webFigStore.handleMutationResponse(res, 60);
        actionMessage.value = intercepted
          ? (res.data as { detail?: string })?.detail || t('webfig.firewall.mc_generic')
          : t('webfig.firewall.msg_rule_updated');
      } else {
        res = await http.post(
          `/api/v1/routers/${routerId.value}/webfig/firewall/${activeProto.value}/${activeTab.value}`,
          payload,
        );
        const intercepted = webFigStore.handleMutationResponse(res, 60);
        actionMessage.value = intercepted
          ? (res.data as { detail?: string })?.detail || t('webfig.firewall.mc_generic')
          : t('webfig.firewall.msg_rule_created');
      }
      isRuleModalOpen.value = false;
      await loadFirewallRules(true);
    } catch (rawE: unknown) {
      const e = rawE as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      webFigStore.stopSafeMode?.();
      errorMessage.value =
        e?.detail || e?.response?.data?.detail || e?.message || t('webfig.firewall.err_save_rule');
    }
  }

  async function handleToggleRule(rule: FirewallRuleItem) {
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/firewall/${activeProto.value}/${activeTab.value}/${rule.id}`,
        { disabled: !rule.disabled },
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      if (intercepted) {
        actionMessage.value =
          (res.data as { detail?: string })?.detail || t('webfig.firewall.mc_generic');
      }
      await loadFirewallRules(true);
    } catch (rawE: unknown) {
      const e = rawE as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      webFigStore.stopSafeMode?.();
      errorMessage.value =
        e?.detail ||
        e?.response?.data?.detail ||
        e?.message ||
        t('webfig.firewall.err_toggle_rule');
    }
  }

  type FirewallPendingConfirm =
    { kind: 'delete-rule'; rule: FirewallRuleItem } | { kind: 'reset-counters' };

  const pendingConfirm = ref<FirewallPendingConfirm | null>(null);
  const isConfirmBusy = ref(false);

  const confirmModalTitle = computed(() => {
    if (!pendingConfirm.value) return '';
    return pendingConfirm.value.kind === 'delete-rule'
      ? t('webfig.firewall.confirm_delete_rule_title')
      : t('webfig.firewall.confirm_reset_counters_title');
  });

  const confirmModalMessage = computed(() => {
    const item = pendingConfirm.value;
    if (!item) return '';
    if (item.kind === 'delete-rule') {
      return t('webfig.firewall.confirm_delete_rule_msg', {
        id: item.rule.id,
        chain: item.rule.chain,
        action: item.rule.action,
      });
    }
    return t('webfig.firewall.confirm_reset_counters_msg', {
      table: activeTab.value.toUpperCase(),
    });
  });

  function handleDeleteRule(rule: FirewallRuleItem) {
    pendingConfirm.value = { kind: 'delete-rule', rule };
  }

  async function executeDeleteRule(rule: FirewallRuleItem) {
    try {
      const deleteUrl =
        activeTab.value === 'connections'
          ? activeProto.value === 'ipv6'
            ? `/api/v1/routers/${routerId.value}/webfig/firewall/ipv6/connections/${encodeURIComponent(rule.id)}`
            : `/api/v1/routers/${routerId.value}/webfig/firewall/connections/${encodeURIComponent(rule.id)}`
          : `/api/v1/routers/${routerId.value}/webfig/firewall/${activeProto.value}/${activeTab.value}/${rule.id}`;
      const res = await http.delete(deleteUrl);
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      if (intercepted) {
        actionMessage.value =
          (res.data as { detail?: string })?.detail || t('webfig.firewall.mc_generic');
      } else {
        actionMessage.value = t('webfig.firewall.msg_rule_deleted');
      }
      await loadFirewallRules(true);
    } catch (rawE: unknown) {
      const e = rawE as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      webFigStore.stopSafeMode?.();
      errorMessage.value =
        e?.detail ||
        e?.response?.data?.detail ||
        e?.message ||
        t('webfig.firewall.err_delete_rule');
    }
  }

  function handleResetCounters() {
    pendingConfirm.value = { kind: 'reset-counters' };
  }

  async function executeResetCounters() {
    isResetting.value = true;
    try {
      await http.post(
        `/api/v1/routers/${routerId.value}/webfig/firewall/${activeProto.value}/${activeTab.value}/reset-counters`,
      );
      actionMessage.value = t('webfig.firewall.msg_counters_reset');
      await loadFirewallRules(true);
    } catch (rawE: unknown) {
      const e = rawE as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value =
        e?.detail ||
        e?.response?.data?.detail ||
        e?.message ||
        t('webfig.firewall.err_reset_counters');
    } finally {
      isResetting.value = false;
    }
  }

  async function confirmPendingAction() {
    const item = pendingConfirm.value;
    if (!item) return;
    isConfirmBusy.value = true;
    try {
      if (item.kind === 'delete-rule') {
        await executeDeleteRule(item.rule);
      } else {
        await executeResetCounters();
      }
    } finally {
      isConfirmBusy.value = false;
      pendingConfirm.value = null;
    }
  }

  async function handleReorder(event: {
    fromIndex: number;
    toIndex: number;
    row: FirewallRuleItem;
  }) {
    isMoving.value = true;
    errorMessage.value = '';
    const previousOrder = [...rulesList.value];

    const moved = rulesList.value.splice(event.fromIndex, 1)[0];
    rulesList.value.splice(event.toIndex, 0, moved);

    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/firewall/${activeProto.value}/${activeTab.value}/move`,
        {
          numbers: event.row.id,
          destination: String(event.toIndex),
        },
      );
      webFigStore.handleMutationResponse(res, 60);
    } catch (rawErr: unknown) {
      rulesList.value = previousOrder;
      const err = rawErr as {
        detail?: string;
        message?: string;
        response?: { data?: { detail?: string; message?: string } };
      };
      errorMessage.value =
        err?.detail ||
        err?.response?.data?.detail ||
        err?.message ||
        t('webfig.firewall.err_reorder');
    } finally {
      isMoving.value = false;
    }
  }

  async function handleExecuteMasquerade() {
    errorMessage.value = '';
    try {
      const res = await http.post(`/api/v1/routers/${routerId.value}/webfig/firewall/ip/nat`, {
        chain: 'srcnat',
        out_interface: masqueradeWan.value,
        action: 'masquerade',
        comment: 'NAT Masquerade RoSGrid Wizard',
      });
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      if (intercepted) {
        actionMessage.value =
          (res.data as { detail?: string })?.detail || t('webfig.firewall.mc_masquerade');
      } else {
        actionMessage.value = t('webfig.firewall.msg_masquerade_created', {
          iface: masqueradeWan.value,
        });
      }
      isMasqueradeWizardOpen.value = false;
      await loadFirewallRules(true);
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      webFigStore.stopSafeMode?.();
      errorMessage.value =
        err?.detail ||
        err?.response?.data?.detail ||
        err?.message ||
        t('webfig.firewall.err_masquerade');
    }
  }

  async function handleExecutePortForward() {
    errorMessage.value = '';
    try {
      // 1. Regla Dst-NAT
      const resNat = await http.post(`/api/v1/routers/${routerId.value}/webfig/firewall/ip/nat`, {
        chain: 'dstnat',
        in_interface: portForward.value.in_interface,
        protocol: portForward.value.protocol,
        dst_port: String(portForward.value.dst_port),
        action: 'dst-nat',
        to_addresses: portForward.value.to_addresses,
        to_ports: String(portForward.value.to_ports),
        comment: `Port Forward :${portForward.value.dst_port} -> ${portForward.value.to_addresses}:${portForward.value.to_ports}`,
      });

      // 2. Regla opcional en Filter forward
      let resFilter: { status: number; data: WebFigDynamic } | null = null;
      if (portForward.value.auto_filter) {
        resFilter = await http.post(`/api/v1/routers/${routerId.value}/webfig/firewall/ip/filter`, {
          chain: 'forward',
          dst_address: portForward.value.to_addresses,
          protocol: portForward.value.protocol,
          dst_port: String(portForward.value.to_ports),
          action: 'accept',
          comment: `Permitir Port Forward a ${portForward.value.to_addresses}:${portForward.value.to_ports}`,
        });
      }

      if (isInterceptedResponse(resNat) || isInterceptedResponse(resFilter)) {
        webFigStore.notifyMakerCheckerPending(
          (resNat.data as { detail?: string })?.detail || t('webfig.firewall.mc_port_forward'),
        );
        actionMessage.value =
          (resNat.data as { detail?: string })?.detail || t('webfig.firewall.mc_port_forward');
      } else {
        webFigStore.startSafeModeCountdown(60);
        actionMessage.value = t('webfig.firewall.msg_port_forward_created', {
          extPort: portForward.value.dst_port,
          ip: portForward.value.to_addresses,
          intPort: portForward.value.to_ports,
        });
      }
      isPortForwardWizardOpen.value = false;
      await loadFirewallRules(true);
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      webFigStore.stopSafeMode?.();
      errorMessage.value =
        err?.detail ||
        err?.response?.data?.detail ||
        err?.message ||
        t('webfig.firewall.err_port_forward');
    }
  }

  let isRefreshBound = false;

  const handleWebFigRefresh = (ev: Event) => {
    const detail = (ev as CustomEvent)?.detail;
    loadFirewallRules(Boolean(detail?.forceRefresh ?? true));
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
    loadFirewallRules();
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
  <div class="firewall-view">
    <!-- Alertas informativas / de error -->
    <div v-if="actionMessage" class="feedback-banner feedback-banner--success" role="status">
      <span>✅ {{ actionMessage }}</span>
      <button
        type="button"
        class="btn-dismiss"
        :aria-label="t('common.close')"
        @click="actionMessage = ''"
      >
        ✕
      </button>
    </div>
    <div v-if="errorMessage" class="feedback-banner feedback-banner--error" role="alert">
      <span>⚠️ {{ errorMessage }}</span>
      <button
        type="button"
        class="btn-dismiss"
        :aria-label="t('common.close')"
        @click="errorMessage = ''"
      >
        ✕
      </button>
    </div>

    <header class="view-header">
      <div class="header-top-row">
        <div>
          <h2 class="view-title">
            {{ t('webfig.firewall.title', { proto: activeProto === 'ipv6' ? 'IPv6' : 'IPv4' }) }}
          </h2>
          <p class="view-subtitle">
            {{ t('webfig.firewall.subtitle') }}
          </p>
        </div>

        <!-- Conmutador de Pila IPv4 / IPv6 -->
        <div class="proto-switcher" role="group" :aria-label="t('webfig.firewall.proto_aria')">
          <button
            id="btn-fw-proto-ip"
            type="button"
            class="btn-proto font-tabular"
            :class="{ 'btn-proto--active': activeProto === 'ip' }"
            :aria-pressed="activeProto === 'ip'"
            @click="setProto('ip')"
          >
            🌐 IPv4 (/ip/firewall)
          </button>
          <button
            id="btn-fw-proto-ipv6"
            type="button"
            class="btn-proto font-tabular"
            :class="{ 'btn-proto--active': activeProto === 'ipv6' }"
            :aria-pressed="activeProto === 'ipv6'"
            @click="setProto('ipv6')"
          >
            🌐 IPv6 (/ipv6/firewall)
          </button>
        </div>
      </div>

      <div class="header-controls-row">
        <!-- Pestañas de Tablas de Firewall (Fijas a la izquierda — Zero CLS) -->
        <nav class="subtabs-bar" role="tablist" :aria-label="t('webfig.firewall.tables_aria')">
          <button
            v-for="tab in [
              { id: 'filter', label: 'Filter Rules' },
              { id: 'nat', label: 'NAT' },
              { id: 'mangle', label: 'Mangle' },
              { id: 'raw', label: 'RAW' },
              { id: 'address-list', label: 'Address Lists' },
              { id: 'connections', label: 'Connections' },
            ]"
            :key="tab.id"
            type="button"
            class="btn-subtab"
            :class="{ 'btn-subtab--active': activeTab === tab.id }"
            role="tab"
            :aria-selected="activeTab === tab.id"
            @click="
              activeTab = tab.id as typeof activeTab;
              loadFirewallRules();
            "
          >
            {{ tab.label }}
          </button>
        </nav>

        <div class="header-actions">
          <button
            v-if="activeTab === 'nat' && activeProto === 'ip'"
            type="button"
            class="btn-wizard-action"
            @click="isMasqueradeWizardOpen = true"
          >
            🧙‍♂️ Masquerade
          </button>
          <button
            v-if="activeTab === 'nat' && activeProto === 'ip'"
            type="button"
            class="btn-wizard-action"
            @click="isPortForwardWizardOpen = true"
          >
            🧙‍♂️ Port Forwarding
          </button>
          <button
            id="btn-webfig-refresh"
            type="button"
            class="btn-secondary-action font-tabular"
            :disabled="isLoading"
            :aria-label="t('webfig.firewall.aria_refresh')"
            @click="loadFirewallRules(true)"
          >
            {{ isLoading ? `🔄 ${t('webfig.firewall.refreshing')}` : `🔄 ${t('common.refresh')}` }}
          </button>
          <button
            type="button"
            class="btn-secondary-action"
            :disabled="isResetting"
            @click="handleResetCounters"
          >
            🔄 {{ t('webfig.firewall.btn_reset_counters') }}
          </button>
          <button
            v-if="
              activeTab === 'filter' ||
              activeTab === 'nat' ||
              activeTab === 'mangle' ||
              activeTab === 'raw' ||
              activeTab === 'address-list'
            "
            type="button"
            class="btn-primary-action"
            @click="openCreateRuleModal"
          >
            {{
              activeTab === 'address-list'
                ? t('webfig.firewall.btn_add_al')
                : t('webfig.firewall.btn_new_rule')
            }}
          </button>
        </div>
      </div>
    </header>

    <!-- Filtro rápido por Cadena (Chain) -->
    <div v-if="activeTab !== 'address-list' && activeTab !== 'connections'" class="filter-toolbar">
      <div class="filter-item">
        <label for="filter-chain-select" class="filter-label">{{
          t('webfig.firewall.filter_chain_label')
        }}</label>
        <select id="filter-chain-select" v-model="chainFilter" class="filter-select font-tabular">
          <option value="all">{{ t('webfig.firewall.all_chains') }}</option>
          <option value="input">input</option>
          <option value="forward">forward</option>
          <option value="output">output</option>
          <option value="prerouting">prerouting</option>
          <option value="postrouting">postrouting</option>
          <option value="srcnat">srcnat</option>
          <option value="dstnat">dstnat</option>
        </select>
      </div>

      <div class="reorder-info">
        <span class="info-icon">💡</span>
        <span
          >{{ t('webfig.firewall.reorder_hint_prefix') }} <strong>Alt + ↑ / Alt + ↓</strong>
          {{ t('webfig.firewall.reorder_hint_suffix') }}</span
        >
      </div>
    </div>

    <!-- Tabla de Reglas con Barras de Tráfico Proporcionales -->
    <div class="table-card">
      <RgDataTable
        :columns="computedColumns"
        :rows="filteredRules"
        :sortable-rows="activeTab !== 'address-list' && activeTab !== 'connections'"
        :caption="t('webfig.firewall.table_caption')"
        row-key="id"
        @reorder="handleReorder"
      >
        <template #actions="{ row }">
          <div class="row-actions-group">
            <button
              type="button"
              class="btn-table-action"
              :title="t('webfig.firewall.act_edit_rule')"
              :aria-label="t('webfig.firewall.act_edit_rule')"
              @click="openEditRuleModal(row as FirewallRuleItem)"
            >
              ✏
            </button>
            <button
              type="button"
              class="btn-table-action"
              :title="
                (row as FirewallRuleItem).disabled
                  ? t('webfig.firewall.act_enable_rule')
                  : t('webfig.firewall.act_disable_rule')
              "
              :aria-label="
                (row as FirewallRuleItem).disabled
                  ? t('webfig.firewall.act_enable_rule')
                  : t('webfig.firewall.act_disable_rule')
              "
              @click="handleToggleRule(row as FirewallRuleItem)"
            >
              {{ (row as FirewallRuleItem).disabled ? '▶' : '⏸' }}
            </button>
            <button
              type="button"
              class="btn-table-action"
              :title="t('webfig.firewall.act_duplicate_rule')"
              :aria-label="t('webfig.firewall.act_duplicate_rule')"
              @click="handleDuplicateRule(row as FirewallRuleItem)"
            >
              📋
            </button>
            <button
              type="button"
              class="btn-table-action btn-table-action--danger"
              :title="t('webfig.firewall.act_delete_rule')"
              :aria-label="t('webfig.firewall.act_delete_rule')"
              @click="handleDeleteRule(row as FirewallRuleItem)"
            >
              🗑
            </button>
          </div>
        </template>
      </RgDataTable>
    </div>

    <!-- Modal Táctico de Creación/Edición -->
    <RgFirewallRuleModal
      v-if="
        activeTab === 'filter' ||
        activeTab === 'nat' ||
        activeTab === 'mangle' ||
        activeTab === 'raw'
      "
      :is-open="isRuleModalOpen"
      :is-editing="isEditingRule"
      :table-type="activeTab"
      :proto="activeProto"
      :initial-rule="selectedRule"
      :existing-rules="rulesList"
      @close="isRuleModalOpen = false"
      @save="handleSaveRule"
    />

    <!-- Modal Crear / Editar Entrada de Address-List -->
    <div v-if="isAddressListModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h3 class="modal-title">
          {{
            isEditingAddressList
              ? `✏️ ${t('webfig.firewall.modal_edit_al_title')}`
              : t('webfig.firewall.btn_add_al')
          }}
        </h3>
        <form @submit.prevent="handleSaveAddressList">
          <div class="form-group">
            <label for="al-list">{{ t('webfig.firewall.lbl_al_list') }}</label>
            <input
              id="al-list"
              v-model="addressListForm.list"
              type="text"
              class="form-input"
              required
            />
          </div>
          <div class="form-group">
            <label for="al-addr">{{ t('webfig.firewall.lbl_al_addr') }}</label>
            <input
              id="al-addr"
              v-model="addressListForm.address"
              type="text"
              class="form-input font-mono"
              placeholder="192.168.88.10 o 10.0.0.0/24"
              required
            />
          </div>
          <div class="form-group">
            <label for="al-timeout">{{ t('webfig.firewall.lbl_al_timeout') }}</label>
            <input
              id="al-timeout"
              v-model="addressListForm.timeout"
              type="text"
              class="form-input font-mono"
              :placeholder="t('webfig.firewall.ph_al_timeout')"
            />
          </div>
          <div class="form-group">
            <label for="al-comment">{{ t('webfig.firewall.col_comment') }}</label>
            <input
              id="al-comment"
              v-model="addressListForm.comment"
              type="text"
              class="form-input"
            />
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-secondary-action"
              @click="isAddressListModalOpen = false"
            >
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-primary-action">
              {{ t('webfig.firewall.btn_save_al') }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- Wizard Masquerade -->
    <div v-if="isMasqueradeWizardOpen" class="modal-backdrop">
      <div class="modal-window">
        <h3 class="modal-title">🧙‍♂️ {{ t('webfig.firewall.wizard_masq_title') }}</h3>
        <p class="modal-desc text-muted">
          {{ t('webfig.firewall.wizard_masq_desc') }}
        </p>
        <form @submit.prevent="handleExecuteMasquerade">
          <div class="form-group">
            <label for="masq-wan">{{ t('webfig.firewall.lbl_masq_wan') }}</label>
            <input
              id="masq-wan"
              v-model="masqueradeWan"
              type="text"
              class="form-input"
              placeholder="ether1"
              required
            />
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-secondary-action"
              @click="isMasqueradeWizardOpen = false"
            >
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-primary-action">
              {{ t('webfig.firewall.btn_create_masq') }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- Wizard Port Forwarding -->
    <div v-if="isPortForwardWizardOpen" class="modal-backdrop">
      <div class="modal-window">
        <h3 class="modal-title">🧙‍♂️ {{ t('webfig.firewall.wizard_pf_title') }}</h3>
        <p class="modal-desc text-muted">
          {{ t('webfig.firewall.wizard_pf_desc') }}
        </p>
        <form @submit.prevent="handleExecutePortForward">
          <div class="form-group">
            <label for="pf-wan">{{ t('webfig.firewall.lbl_pf_wan') }}</label>
            <input
              id="pf-wan"
              v-model="portForward.in_interface"
              type="text"
              class="form-input"
              placeholder="ether1"
              required
            />
          </div>
          <div class="form-row">
            <div class="form-group">
              <label for="pf-proto">{{ t('webfig.firewall.col_protocol') }}</label>
              <select id="pf-proto" v-model="portForward.protocol" class="form-input">
                <option value="tcp">TCP</option>
                <option value="udp">UDP</option>
              </select>
            </div>
            <div class="form-group">
              <label for="pf-ext-port">{{ t('webfig.firewall.lbl_pf_ext_port') }}</label>
              <input
                id="pf-ext-port"
                v-model="portForward.dst_port"
                type="number"
                class="form-input font-mono"
                min="1"
                max="65535"
                required
              />
            </div>
          </div>
          <div class="form-row">
            <div class="form-group">
              <label for="pf-int-ip">{{ t('webfig.firewall.lbl_pf_int_ip') }}</label>
              <input
                id="pf-int-ip"
                v-model="portForward.to_addresses"
                type="text"
                class="form-input font-mono"
                placeholder="192.168.88.50"
                required
              />
            </div>
            <div class="form-group">
              <label for="pf-int-port">{{ t('webfig.firewall.lbl_pf_int_port') }}</label>
              <input
                id="pf-int-port"
                v-model="portForward.to_ports"
                type="number"
                class="form-input font-mono"
                min="1"
                max="65535"
                required
              />
            </div>
          </div>
          <div class="form-group">
            <label class="checkbox-label">
              <input v-model="portForward.auto_filter" type="checkbox" />
              {{ t('webfig.firewall.lbl_pf_auto_filter') }}
            </label>
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-secondary-action"
              @click="isPortForwardWizardOpen = false"
            >
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-primary-action">
              {{ t('webfig.firewall.btn_create_pf') }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <RgConfirmModal
      :is-open="Boolean(pendingConfirm)"
      :title="confirmModalTitle"
      :message="confirmModalMessage"
      :variant="pendingConfirm?.kind === 'delete-rule' ? 'danger' : 'warning'"
      :is-busy="isConfirmBusy"
      @confirm="confirmPendingAction"
      @cancel="pendingConfirm = null"
    />
  </div>
</template>

<style scoped>
  .firewall-view {
    display: flex;
    flex-direction: column;
    gap: 16px;
  }

  .view-header {
    display: flex;
    flex-direction: column;
    gap: 12px;
  }

  .header-top-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 12px;
  }

  .header-controls-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 10px;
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

  .proto-switcher {
    display: inline-flex;
    gap: 4px;
    background: var(--rg-bg-canvas);
    padding: 3px;
    border: 1px solid var(--rg-border-grid);
    border-radius: 8px;
  }

  .btn-proto {
    background: transparent;
    border: none;
    color: var(--rg-text-secondary);
    padding: 5px 12px;
    font-size: 0.78rem;
    border-radius: 5px;
    cursor: pointer;
    transition: all 0.15s ease;
  }

  .btn-proto--active {
    background: rgba(6, 182, 212, 0.16);
    color: var(--rg-accent-cyan);
    font-weight: 700;
  }

  .header-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
    margin-left: auto;
  }

  .btn-primary-action {
    padding: 7px 14px;
    background: rgba(34, 211, 238, 0.14);
    border: 1px solid var(--rg-accent-cyan, #22d3ee);
    border-radius: var(--rg-radius-md, 6px);
    color: var(--rg-accent-cyan, #22d3ee);
    font-size: var(--rg-text-sm, 0.8125rem);
    font-weight: 600;
    cursor: pointer;
    box-shadow: var(--rg-inset-highlight);
    transition: all 0.15s ease;
  }

  .btn-primary-action:hover {
    background: rgba(34, 211, 238, 0.25);
    border-color: var(--rg-cyan-300, #38bdf8);
    color: #ffffff;
    box-shadow: var(--rg-cyan-glow);
  }

  .btn-secondary-action {
    padding: 7px 12px;
    background: var(--rg-bg-surface, #111827);
    border: 1px solid var(--rg-border-panel, #334155);
    border-radius: var(--rg-radius-md, 6px);
    color: var(--rg-text-secondary, #cbd5e1);
    font-size: var(--rg-text-sm, 0.8125rem);
    font-weight: 600;
    cursor: pointer;
    box-shadow: var(--rg-inset-highlight);
    transition: all 0.15s ease;
  }

  .btn-secondary-action:hover:not(:disabled) {
    background: var(--rg-bg-elevated, #1e293b);
    border-color: var(--rg-accent-cyan, #22d3ee);
    color: var(--rg-text-primary, #f8fafc);
  }

  /* Refactoring UI: Segmented Control con Radios Concéntricos (8px ext - 3px pad = 5px int) */
  .subtabs-bar {
    display: flex;
    gap: 4px;
    background: var(--rg-bg-canvas);
    padding: 3px;
    border: 1px solid var(--rg-border-grid);
    border-radius: var(--rg-radius-lg, 8px);
    box-shadow: var(--rg-inset-well);
    overflow-x: auto;
  }

  .btn-subtab {
    background: transparent;
    border: none;
    color: var(--rg-text-secondary);
    padding: 5px 12px;
    font-size: var(--rg-text-xs, 0.75rem);
    border-radius: var(--rg-radius-concentric, 5px);
    cursor: pointer;
    white-space: nowrap;
    transition: all 0.15s ease;
  }

  .btn-subtab--active {
    background: var(--rg-bg-elevated);
    color: var(--rg-accent-cyan);
    font-weight: 600;
    box-shadow: var(--rg-inset-highlight), var(--rg-shadow-sm);
  }

  .feedback-banner {
    padding: 10px 14px;
    border-radius: 6px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 0.85rem;
  }

  .feedback-banner--success {
    background-color: rgba(34, 197, 94, 0.15);
    border: 1px solid #22c55e;
    color: #86efac;
  }

  .feedback-banner--error {
    background-color: rgba(239, 68, 68, 0.15);
    border: 1px solid #ef4444;
    color: #fca5a5;
  }

  .btn-dismiss {
    background: transparent;
    border: none;
    color: inherit;
    font-size: 1rem;
    cursor: pointer;
    padding: 0 4px;
  }

  .filter-toolbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 12px;
    padding: 10px 14px;
    background: var(--rg-bg-canvas);
    border: 1px solid var(--rg-border-grid);
    border-radius: 6px;
  }

  .filter-item {
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .filter-label {
    font-size: 0.8rem;
    color: var(--rg-text-muted);
  }

  .filter-select {
    padding: 4px 8px;
    background: var(--rg-bg-elevated);
    border: 1px solid var(--rg-border-grid);
    border-radius: 4px;
    color: var(--rg-text-primary);
    font-size: 0.8rem;
  }

  .reorder-info {
    font-size: 0.78rem;
    color: var(--rg-text-muted);
    display: flex;
    align-items: center;
    gap: 6px;
  }

  .row-actions-group {
    display: inline-flex;
    gap: 6px;
    align-items: center;
    justify-content: flex-end;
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

  .btn-table-action--danger {
    border-color: rgba(239, 68, 68, 0.35);
    color: #fca5a5;
  }

  .btn-table-action--danger:hover {
    border-color: #ef4444;
    color: #ef4444;
    background: rgba(239, 68, 68, 0.15);
    box-shadow: 0 0 8px rgba(239, 68, 68, 0.2);
  }

  .font-tabular {
    font-family: 'JetBrains Mono', 'Ubuntu Mono', ui-monospace, monospace;
    font-variant-numeric: tabular-nums;
  }

  .btn-wizard-action {
    padding: 7px 12px;
    background: var(--rg-bg-surface, #111827);
    border: 1px solid var(--rg-border-panel, #334155);
    border-radius: var(--rg-radius-md, 6px);
    color: var(--rg-text-secondary, #cbd5e1);
    font-size: var(--rg-text-sm, 0.8125rem);
    font-weight: 600;
    cursor: pointer;
    box-shadow: var(--rg-inset-highlight);
    transition: all 0.15s ease;
  }

  .btn-wizard-action:hover,
  .btn-wizard-action:focus-visible {
    background: rgba(56, 189, 248, 0.15);
    border-color: var(--rg-status-info, #38bdf8);
    color: var(--rg-status-info-text, #bae6fd);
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
    max-width: 480px;
    box-shadow: 0 10px 25px rgba(0, 0, 0, 0.5);
  }

  .modal-title {
    margin-top: 0;
    font-size: 1.15rem;
    color: #38bdf8;
  }

  .modal-desc {
    font-size: 0.8rem;
    margin-bottom: 1rem;
    color: #94a3b8;
  }

  .form-group {
    display: flex;
    flex-direction: column;
    gap: 0.35rem;
    margin-bottom: 0.9rem;
  }

  .form-row {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 0.75rem;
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

  .checkbox-label {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    font-size: 0.82rem;
    color: #f8fafc;
    cursor: pointer;
  }

  .font-mono {
    font-family: monospace;
  }

  @media (max-width: 640px) {
    .form-row {
      grid-template-columns: 1fr;
    }

    .modal-actions {
      flex-wrap: wrap;
    }
  }
</style>
