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
  import RgConfirmModal from '@/components/common/RgConfirmModal.vue';

  const route = useRoute();
  const webFigStore = useWebFigStore();
  const { t } = useI18n();

  interface PendingConfirmAction {
    message: string;
    execute: () => Promise<void>;
  }

  const pendingConfirm = ref<PendingConfirmAction | null>(null);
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

  const routerId = computed(() => String(route.params.routerId || ''));

  // Pestaña activa principal
  type MainTab = 'addresses' | 'dhcp-server' | 'dhcp-client' | 'pools' | 'dns' | 'arp';
  const activeTab = ref<MainTab>('addresses');

  // Subpestaña de DHCP Server (Orden canónico WinBox: Servidores -> Redes -> Concesiones)
  type DhcpServerSubtab = 'servers' | 'networks' | 'leases';
  const activeDhcpSubtab = ref<DhcpServerSubtab>('servers');

  // Estados de datos
  const isLoading = ref(false);
  const errorMessage = ref('');
  const actionMessage = ref('');

  // Colecciones
  const ipAddresses = ref<WebFigDynamic[]>([]);
  const dhcpLeases = ref<WebFigDynamic[]>([]);
  const dhcpServers = ref<WebFigDynamic[]>([]);
  const dhcpNetworks = ref<WebFigDynamic[]>([]);
  const dhcpClients = ref<WebFigDynamic[]>([]);
  const ipPools = ref<WebFigDynamic[]>([]);
  const arpEntries = ref<WebFigDynamic[]>([]);
  const dnsConfig = ref<WebFigDynamic>({ servers: '', allow_remote_requests: false });
  const dnsStatics = ref<WebFigDynamic[]>([]);

  // Modales
  const isAddressModalOpen = ref(false);
  const newAddress = ref({ address: '', interface: 'ether1', comment: '', disabled: false });
  const isEditAddressModalOpen = ref(false);
  const editingAddressId = ref('');
  const editAddressForm = ref({ address: '', interface: 'ether1', comment: '', disabled: false });

  const isCreateLeaseModalOpen = ref(false);
  const newLease = ref({
    address: '',
    mac_address: '',
    server: 'all',
    rate_limit: '',
    comment: '',
    disabled: false,
  });
  const isEditLeaseModalOpen = ref(false);
  const editingLeaseId = ref('');
  const editLeaseForm = ref({
    address: '',
    mac_address: '',
    server: 'all',
    rate_limit: '',
    comment: '',
  });

  const isServerModalOpen = ref(false);
  const newServer = ref({
    name: 'dhcp-lan',
    interface: 'ether1',
    address_pool: 'pool-ether1',
    lease_time: '12h',
    comment: '',
    disabled: false,
  });
  const isEditServerModalOpen = ref(false);
  const editingServerId = ref('');
  const editServerForm = ref({
    name: '',
    interface: '',
    address_pool: '',
    lease_time: '12h',
    comment: '',
    disabled: false,
  });

  const isNetworkModalOpen = ref(false);
  const newNetwork = ref({
    address: '192.168.88.0/24',
    gateway: '192.168.88.1',
    dns_server: '8.8.8.8,1.1.1.1',
    ntp_server: '',
    domain: '',
    comment: '',
  });
  const isEditNetworkModalOpen = ref(false);
  const editingNetworkId = ref('');
  const editNetworkForm = ref({
    address: '',
    gateway: '',
    dns_server: '',
    domain: '',
    ntp_server: '',
    comment: '',
  });

  const isClientModalOpen = ref(false);
  const newClient = ref({
    interface: 'ether1',
    add_default_route: true,
    use_peer_dns: true,
    use_peer_ntp: true,
    comment: '',
  });
  const isEditClientModalOpen = ref(false);
  const editingClientId = ref('');
  const editClientForm = ref({
    interface: '',
    add_default_route: true,
    use_peer_dns: true,
    use_peer_ntp: true,
    default_route_distance: 1,
    disabled: false,
    comment: '',
  });

  const isPoolModalOpen = ref(false);
  const newPool = ref({ name: 'pool-lan', ranges: '192.168.88.10-192.168.88.254', next_pool: '' });
  const isEditPoolModalOpen = ref(false);
  const editingPoolId = ref('');
  const editPoolForm = ref({ name: '', ranges: '', next_pool: '', comment: '' });

  const isEditDnsModalOpen = ref(false);
  const editDnsForm = ref({
    servers: '',
    allow_remote_requests: false,
    cache_size: '2048KiB',
    max_udp_packet_size: 4096,
    use_doh_server: '',
    verify_doh_cert: false,
  });

  const isCreateDnsStaticModalOpen = ref(false);
  const newDnsStatic = ref({
    name: '',
    address: '',
    type: 'A',
    ttl: '1d',
    comment: '',
    disabled: false,
  });
  const isEditDnsStaticModalOpen = ref(false);
  const editingDnsStaticId = ref('');
  const editDnsStaticForm = ref({
    name: '',
    address: '',
    type: 'A',
    ttl: '1d',
    comment: '',
    disabled: false,
  });

  const isCreateArpModalOpen = ref(false);
  const newArp = ref({ address: '', mac_address: '', interface: 'ether1', comment: '' });
  const isEditArpModalOpen = ref(false);
  const editingArpId = ref('');
  const editArpForm = ref({
    address: '',
    mac_address: '',
    interface: '',
    comment: '',
    disabled: false,
  });

  // Wizard DHCP Setup en 3 pasos
  const isDhcpWizardOpen = ref(false);
  const dhcpWizard = ref({
    interface: 'ether1',
    address: '192.168.88.1/24',
    network: '192.168.88.0/24',
    gateway: '192.168.88.1',
    poolRanges: '192.168.88.10-192.168.88.254',
    dnsServers: '8.8.8.8,1.1.1.1',
    leaseTime: '12h',
  });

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
          `/api/v1/routers/${routerId.value}/webfig/ip/addresses${query}`,
        );
        ipAddresses.value = extractListItems(res.data);
      } else if (activeTab.value === 'dhcp-server') {
        const [srvRes, netRes, leaseRes] = await Promise.all([
          http.get<WebFigListResponse>(
            `/api/v1/routers/${routerId.value}/webfig/ip/dhcp-servers${query}`,
          ),
          http.get<WebFigListResponse>(
            `/api/v1/routers/${routerId.value}/webfig/ip/dhcp-server/networks${query}`,
          ),
          http.get<WebFigListResponse>(
            `/api/v1/routers/${routerId.value}/webfig/ip/dhcp-server/leases${query}`,
          ),
        ]);
        dhcpServers.value = extractListItems(srvRes.data);
        dhcpNetworks.value = extractListItems(netRes.data);
        dhcpLeases.value = extractListItems(leaseRes.data);
      } else if (activeTab.value === 'dhcp-client') {
        const res = await http.get<WebFigListResponse>(
          `/api/v1/routers/${routerId.value}/webfig/ip/dhcp-clients${query}`,
        );
        dhcpClients.value = extractListItems(res.data);
      } else if (activeTab.value === 'pools') {
        const res = await http.get<WebFigListResponse>(
          `/api/v1/routers/${routerId.value}/webfig/ip/pools${query}`,
        );
        ipPools.value = extractListItems(res.data);
      } else if (activeTab.value === 'dns') {
        const res = await http.get<{ config?: WebFigDynamic; static_records?: WebFigDynamic[] }>(
          `/api/v1/routers/${routerId.value}/webfig/ip/dns${query}`,
        );
        dnsConfig.value = res.data?.config || {};
        dnsStatics.value = res.data?.static_records || [];
      } else if (activeTab.value === 'arp') {
        const res = await http.get<WebFigListResponse>(
          `/api/v1/routers/${routerId.value}/webfig/ip/arp${query}`,
        );
        arpEntries.value = extractListItems(res.data);
      }
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_load');
    } finally {
      isLoading.value = false;
    }
  }

  function setTab(tab: MainTab) {
    activeTab.value = tab;
    loadData();
  }

  function setDhcpSubtab(sub: DhcpServerSubtab) {
    activeDhcpSubtab.value = sub;
    loadData();
  }

  function _mcNotice(res: unknown, fallback = t('webfig.ip_dhcp.mc_notice')): string {
    return (res as { data?: { detail?: string } } | undefined)?.data?.detail || fallback;
  }

  // --- Acciones de Direcciones IP ---
  async function handleCreateAddress() {
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/ip/addresses`,
        newAddress.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? _mcNotice(res)
        : t('webfig.ip_dhcp.msg_addr_created', {
            address: newAddress.value.address,
            iface: newAddress.value.interface,
          });
      isAddressModalOpen.value = false;
      newAddress.value = { address: '', interface: 'ether1', comment: '', disabled: false };
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_addr_create');
    }
  }

  function handleDeleteAddress(item: WebFigDynamic) {
    pendingConfirm.value = {
      message: t('webfig.ip_dhcp.confirm_delete_addr', { address: String(item.address || '') }),
      execute: async () => {
        try {
          const res = await http.delete(
            `/api/v1/routers/${routerId.value}/webfig/ip/addresses/${encodeURIComponent(String(item.id || item['.id'] || ''))}`,
          );
          const intercepted = webFigStore.handleMutationResponse(res, 60);
          actionMessage.value = intercepted
            ? _mcNotice(res)
            : t('webfig.ip_dhcp.msg_addr_deleted', { address: String(item.address || '') });
          loadData();
        } catch (rawErr: unknown) {
          const err = rawErr as {
            detail?: string;
            message?: string;
            status?: number;
            response?: { status?: number; data?: { detail?: string; message?: string } };
          };
          errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_addr_delete');
        }
      },
    };
  }

  function openEditAddressModal(item: WebFigDynamic) {
    editingAddressId.value = String(item.id || item['.id'] || '');
    editAddressForm.value = {
      address: String(item.address || ''),
      interface: String(item.interface || 'ether1'),
      comment: String(item.comment || ''),
      disabled: item.disabled === 'true' || item.disabled === true,
    };
    isEditAddressModalOpen.value = true;
  }

  async function handleUpdateAddress() {
    if (!editingAddressId.value) return;
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/ip/addresses/${encodeURIComponent(editingAddressId.value)}`,
        editAddressForm.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? _mcNotice(res)
        : t('webfig.ip_dhcp.msg_addr_updated', { address: editAddressForm.value.address });
      isEditAddressModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_addr_update');
    }
  }

  // --- Acciones DHCP Leases ---
  function openEditLeaseModal(lease: WebFigDynamic) {
    editingLeaseId.value = String(lease.id || lease['.id'] || '');
    editLeaseForm.value = {
      address: String(lease.address || ''),
      mac_address: String(lease['mac-address'] || lease.mac_address || ''),
      server: String(lease.server || 'all'),
      rate_limit: String(lease['rate-limit'] || lease.rate_limit || ''),
      comment: String(lease.comment || ''),
    };
    isEditLeaseModalOpen.value = true;
  }

  async function handleCreateLease() {
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/ip/dhcp-server/leases`,
        newLease.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? _mcNotice(res)
        : t('webfig.ip_dhcp.msg_lease_created', {
            address: newLease.value.address,
            mac: newLease.value.mac_address,
          });
      isCreateLeaseModalOpen.value = false;
      newLease.value = {
        address: '',
        mac_address: '',
        server: 'all',
        rate_limit: '',
        comment: '',
        disabled: false,
      };
      loadData(true);
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_lease_create');
    }
  }

  async function handleUpdateLease() {
    if (!editingLeaseId.value) return;
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/ip/dhcp-server/leases/${encodeURIComponent(editingLeaseId.value)}`,
        editLeaseForm.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? _mcNotice(res)
        : t('webfig.ip_dhcp.msg_lease_updated', { address: editLeaseForm.value.address });
      isEditLeaseModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_lease_update');
    }
  }
  async function handleMakeLeaseStatic(lease: WebFigDynamic) {
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/ip/dhcp-server/leases/${encodeURIComponent(String(lease.id || lease['.id'] || ''))}/make-static`,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? _mcNotice(res)
        : t('webfig.ip_dhcp.msg_lease_static', {
            address: String(lease.address || ''),
            mac: String(lease['mac-address'] || lease.mac_address || ''),
          });
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_lease_static');
    }
  }

  function handleDeleteLease(lease: WebFigDynamic) {
    pendingConfirm.value = {
      message: t('webfig.ip_dhcp.confirm_delete_lease', { address: String(lease.address || '') }),
      execute: async () => {
        try {
          const res = await http.delete(
            `/api/v1/routers/${routerId.value}/webfig/ip/dhcp-server/leases/${encodeURIComponent(String(lease.id || lease['.id'] || ''))}`,
          );
          const intercepted = webFigStore.handleMutationResponse(res, 60);
          actionMessage.value = intercepted
            ? _mcNotice(res)
            : t('webfig.ip_dhcp.msg_lease_deleted', { address: String(lease.address || '') });
          loadData();
        } catch (rawErr: unknown) {
          const err = rawErr as {
            detail?: string;
            message?: string;
            status?: number;
            response?: { status?: number; data?: { detail?: string; message?: string } };
          };
          errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_lease_delete');
        }
      },
    };
  }

  // --- Acciones DHCP Servers & Networks ---
  async function handleCreateServer() {
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/ip/dhcp-servers`,
        newServer.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? _mcNotice(res)
        : t('webfig.ip_dhcp.msg_srv_created', { name: newServer.value.name });
      isServerModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_srv_create');
    }
  }

  function handleDeleteServer(item: WebFigDynamic) {
    pendingConfirm.value = {
      message: t('webfig.ip_dhcp.confirm_delete_srv', { name: String(item.name || '') }),
      execute: async () => {
        try {
          const res = await http.delete(
            `/api/v1/routers/${routerId.value}/webfig/ip/dhcp-servers/${encodeURIComponent(String(item.id || item['.id'] || ''))}`,
          );
          const intercepted = webFigStore.handleMutationResponse(res, 60);
          actionMessage.value = intercepted ? _mcNotice(res) : t('webfig.ip_dhcp.msg_srv_deleted');
          loadData();
        } catch (rawErr: unknown) {
          const err = rawErr as {
            detail?: string;
            message?: string;
            status?: number;
            response?: { status?: number; data?: { detail?: string; message?: string } };
          };
          errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_srv_delete');
        }
      },
    };
  }

  async function handleCreateNetwork() {
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/ip/dhcp-server/networks`,
        newNetwork.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? _mcNotice(res)
        : t('webfig.ip_dhcp.msg_net_created', { address: newNetwork.value.address });
      isNetworkModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_net_create');
    }
  }

  function handleDeleteNetwork(item: WebFigDynamic) {
    pendingConfirm.value = {
      message: t('webfig.ip_dhcp.confirm_delete_net', { address: String(item.address || '') }),
      execute: async () => {
        try {
          const res = await http.delete(
            `/api/v1/routers/${routerId.value}/webfig/ip/dhcp-server/networks/${encodeURIComponent(String(item.id || item['.id'] || ''))}`,
          );
          const intercepted = webFigStore.handleMutationResponse(res, 60);
          actionMessage.value = intercepted ? _mcNotice(res) : t('webfig.ip_dhcp.msg_net_deleted');
          loadData();
        } catch (rawErr: unknown) {
          const err = rawErr as {
            detail?: string;
            message?: string;
            status?: number;
            response?: { status?: number; data?: { detail?: string; message?: string } };
          };
          errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_net_delete');
        }
      },
    };
  }

  function openEditServerModal(srv: WebFigDynamic) {
    editingServerId.value = String(srv.id || srv['.id'] || '');
    editServerForm.value = {
      name: String(srv.name || ''),
      interface: String(srv.interface || ''),
      address_pool: String(srv['address-pool'] || srv.address_pool || ''),
      lease_time: String(srv['lease-time'] || srv.lease_time || '12h'),
      comment: String(srv.comment || ''),
      disabled: srv.disabled === 'true' || srv.disabled === true,
    };
    isEditServerModalOpen.value = true;
  }

  async function handleUpdateServer() {
    if (!editingServerId.value) return;
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/ip/dhcp-servers/${encodeURIComponent(editingServerId.value)}`,
        editServerForm.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? _mcNotice(res)
        : t('webfig.ip_dhcp.msg_srv_updated', { name: editServerForm.value.name });
      isEditServerModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_srv_update');
    }
  }

  function openEditNetworkModal(net: WebFigDynamic) {
    editingNetworkId.value = String(net.id || net['.id'] || '');
    editNetworkForm.value = {
      address: String(net.address || ''),
      gateway: String(net.gateway || ''),
      dns_server: String(net['dns-server'] || net.dns_server || ''),
      domain: String(net.domain || ''),
      ntp_server: String(net['ntp-server'] || net.ntp_server || ''),
      comment: String(net.comment || ''),
    };
    isEditNetworkModalOpen.value = true;
  }

  async function handleUpdateNetwork() {
    if (!editingNetworkId.value) return;
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/ip/dhcp-server/networks/${encodeURIComponent(editingNetworkId.value)}`,
        editNetworkForm.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? _mcNotice(res)
        : t('webfig.ip_dhcp.msg_net_updated', { address: editNetworkForm.value.address });
      isEditNetworkModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_net_update');
    }
  }

  // --- Asistente DHCP Setup Completo ---
  async function handleExecuteDhcpWizard() {
    try {
      // 1. Crear IP Pool
      const resPool = await http.post(`/api/v1/routers/${routerId.value}/webfig/ip/pools`, {
        name: `pool-${dhcpWizard.value.interface}`,
        ranges: dhcpWizard.value.poolRanges,
      });
      if (webFigStore.handleMutationResponse(resPool, 60)) {
        actionMessage.value = _mcNotice(resPool);
        isDhcpWizardOpen.value = false;
        return;
      }
      // 2. Crear Network
      const resNet = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/ip/dhcp-server/networks`,
        {
          address: dhcpWizard.value.network,
          gateway: dhcpWizard.value.gateway,
          dns_server: dhcpWizard.value.dnsServers,
        },
      );
      if (webFigStore.handleMutationResponse(resNet, 60)) {
        actionMessage.value = _mcNotice(resNet);
        isDhcpWizardOpen.value = false;
        return;
      }
      // 3. Crear Server
      const resSrv = await http.post(`/api/v1/routers/${routerId.value}/webfig/ip/dhcp-servers`, {
        name: `dhcp-${dhcpWizard.value.interface}`,
        interface: dhcpWizard.value.interface,
        address_pool: `pool-${dhcpWizard.value.interface}`,
        lease_time: dhcpWizard.value.leaseTime,
        disabled: false,
      });
      const intercepted = webFigStore.handleMutationResponse(resSrv, 60);
      actionMessage.value = intercepted
        ? _mcNotice(resSrv)
        : t('webfig.ip_dhcp.msg_wizard_done', { iface: dhcpWizard.value.interface });
      isDhcpWizardOpen.value = false;
      setDhcpSubtab('servers');
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_wizard');
    }
  }

  // --- Acciones Clientes DHCP WAN ---
  async function handleCreateClient() {
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/ip/dhcp-clients`,
        newClient.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? _mcNotice(res)
        : t('webfig.ip_dhcp.msg_cli_created', { iface: newClient.value.interface });
      isClientModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_cli_create');
    }
  }

  async function handleRenewClient(item: WebFigDynamic) {
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/ip/dhcp-clients/${encodeURIComponent(String(item.id || item['.id'] || ''))}/renew`,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? _mcNotice(res)
        : t('webfig.ip_dhcp.msg_cli_renewed', { iface: String(item.interface || '') });
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_cli_renew');
    }
  }

  async function handleReleaseClient(item: WebFigDynamic) {
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/ip/dhcp-clients/${encodeURIComponent(String(item.id || item['.id'] || ''))}/release`,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? _mcNotice(res)
        : t('webfig.ip_dhcp.msg_cli_released', { iface: String(item.interface || '') });
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_cli_release');
    }
  }

  function handleDeleteClient(item: WebFigDynamic) {
    pendingConfirm.value = {
      message: t('webfig.ip_dhcp.confirm_delete_cli', { iface: String(item.interface || '') }),
      execute: async () => {
        try {
          const res = await http.delete(
            `/api/v1/routers/${routerId.value}/webfig/ip/dhcp-clients/${encodeURIComponent(String(item.id || item['.id'] || ''))}`,
          );
          const intercepted = webFigStore.handleMutationResponse(res, 60);
          actionMessage.value = intercepted ? _mcNotice(res) : t('webfig.ip_dhcp.msg_cli_deleted');
          loadData();
        } catch (rawErr: unknown) {
          const err = rawErr as {
            detail?: string;
            message?: string;
            status?: number;
            response?: { status?: number; data?: { detail?: string; message?: string } };
          };
          errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_cli_delete');
        }
      },
    };
  }

  function openEditClientModal(cli: WebFigDynamic) {
    editingClientId.value = String(cli.id || cli['.id'] || '');
    const addDefRoute = cli['add-default-route'] ?? cli.add_default_route;
    const usePeerDns = cli['use-peer-dns'] ?? cli.use_peer_dns;
    const usePeerNtp = cli['use-peer-ntp'] ?? cli.use_peer_ntp;
    editClientForm.value = {
      interface: String(cli.interface || ''),
      add_default_route: addDefRoute !== 'no' && addDefRoute !== false,
      use_peer_dns: usePeerDns !== 'no' && usePeerDns !== false,
      use_peer_ntp: usePeerNtp !== 'no' && usePeerNtp !== false,
      default_route_distance: Number(
        cli['default-route-distance'] || cli.default_route_distance || 1,
      ),
      disabled: cli.disabled === 'true' || cli.disabled === true,
      comment: String(cli.comment || ''),
    };
    isEditClientModalOpen.value = true;
  }

  async function handleUpdateClient() {
    if (!editingClientId.value) return;
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/ip/dhcp-clients/${encodeURIComponent(editingClientId.value)}`,
        editClientForm.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? _mcNotice(res)
        : t('webfig.ip_dhcp.msg_cli_updated', { iface: editClientForm.value.interface });
      isEditClientModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_cli_update');
    }
  }

  // --- Acciones Pools & DNS ---
  async function handleCreatePool() {
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/ip/pools`,
        newPool.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? _mcNotice(res)
        : t('webfig.ip_dhcp.msg_pool_created', { name: newPool.value.name });
      isPoolModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_pool_create');
    }
  }

  function openEditPoolModal(pool: WebFigDynamic) {
    editingPoolId.value = String(pool.id || pool['.id'] || '');
    editPoolForm.value = {
      name: String(pool.name || ''),
      ranges: String(pool.ranges || ''),
      next_pool: String(pool['next-pool'] || pool.next_pool || ''),
      comment: String(pool.comment || ''),
    };
    isEditPoolModalOpen.value = true;
  }

  async function handleUpdatePool() {
    if (!editingPoolId.value) return;
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/ip/pools/${encodeURIComponent(editingPoolId.value)}`,
        editPoolForm.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? _mcNotice(res)
        : t('webfig.ip_dhcp.msg_pool_updated', { name: editPoolForm.value.name });
      isEditPoolModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_pool_update');
    }
  }

  function handleDeletePool(pool: WebFigDynamic) {
    pendingConfirm.value = {
      message: t('webfig.ip_dhcp.confirm_delete_pool', { name: String(pool.name || '') }),
      execute: async () => {
        try {
          const res = await http.delete(
            `/api/v1/routers/${routerId.value}/webfig/ip/pools/${encodeURIComponent(String(pool.id || pool['.id'] || ''))}`,
          );
          const intercepted = webFigStore.handleMutationResponse(res, 60);
          actionMessage.value = intercepted
            ? _mcNotice(res)
            : t('webfig.ip_dhcp.msg_pool_deleted', { name: String(pool.name || '') });
          loadData();
        } catch (rawErr: unknown) {
          const err = rawErr as {
            detail?: string;
            message?: string;
            status?: number;
            response?: { status?: number; data?: { detail?: string; message?: string } };
          };
          errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_pool_delete');
        }
      },
    };
  }

  function openEditDnsModal() {
    const allowRemote =
      dnsConfig.value['allow-remote-requests'] ?? dnsConfig.value.allow_remote_requests;
    const verifyDoh = dnsConfig.value['verify-doh-cert'] ?? dnsConfig.value.verify_doh_cert;
    editDnsForm.value = {
      servers: String(dnsConfig.value.servers || ''),
      allow_remote_requests:
        allowRemote === 'yes' || allowRemote === 'true' || allowRemote === true,
      cache_size: String(dnsConfig.value['cache-size'] || dnsConfig.value.cache_size || '2048KiB'),
      max_udp_packet_size: Number(
        dnsConfig.value['max-udp-packet-size'] || dnsConfig.value.max_udp_packet_size || 4096,
      ),
      use_doh_server: String(
        dnsConfig.value['use-doh-server'] || dnsConfig.value.use_doh_server || '',
      ),
      verify_doh_cert: verifyDoh === 'yes' || verifyDoh === 'true' || verifyDoh === true,
    };
    isEditDnsModalOpen.value = true;
  }

  async function handleUpdateDnsSettings() {
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/ip/dns`,
        editDnsForm.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted ? _mcNotice(res) : t('webfig.ip_dhcp.msg_dns_updated');
      isEditDnsModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_dns_update');
    }
  }

  async function handleCreateDnsStatic() {
    try {
      const res = await http.post(
        `/api/v1/routers/${routerId.value}/webfig/ip/dns/static`,
        newDnsStatic.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? _mcNotice(res)
        : t('webfig.ip_dhcp.msg_dns_static_created', { name: newDnsStatic.value.name });
      isCreateDnsStaticModalOpen.value = false;
      newDnsStatic.value = {
        name: '',
        address: '',
        type: 'A',
        ttl: '1d',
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
      errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_dns_static_create');
    }
  }

  function openEditDnsStaticModal(rec: WebFigDynamic) {
    editingDnsStaticId.value = String(rec.id || rec['.id'] || '');
    editDnsStaticForm.value = {
      name: String(rec.name || ''),
      address: String(rec.address || ''),
      type: String(rec.type || 'A'),
      ttl: String(rec.ttl || '1d'),
      comment: String(rec.comment || ''),
      disabled: rec.disabled === 'true' || rec.disabled === true,
    };
    isEditDnsStaticModalOpen.value = true;
  }

  async function handleUpdateDnsStatic() {
    if (!editingDnsStaticId.value) return;
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/ip/dns/static/${encodeURIComponent(editingDnsStaticId.value)}`,
        editDnsStaticForm.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? _mcNotice(res)
        : t('webfig.ip_dhcp.msg_dns_static_updated', { name: editDnsStaticForm.value.name });
      isEditDnsStaticModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_dns_static_update');
    }
  }

  function handleDeleteDnsStatic(rec: WebFigDynamic) {
    pendingConfirm.value = {
      message: t('webfig.ip_dhcp.confirm_delete_dns_static', { name: String(rec.name || '') }),
      execute: async () => {
        try {
          const res = await http.delete(
            `/api/v1/routers/${routerId.value}/webfig/ip/dns/static/${encodeURIComponent(String(rec.id || rec['.id'] || ''))}`,
          );
          const intercepted = webFigStore.handleMutationResponse(res, 60);
          actionMessage.value = intercepted
            ? _mcNotice(res)
            : t('webfig.ip_dhcp.msg_dns_static_deleted', { name: String(rec.name || '') });
          loadData();
        } catch (rawErr: unknown) {
          const err = rawErr as {
            detail?: string;
            message?: string;
            status?: number;
            response?: { status?: number; data?: { detail?: string; message?: string } };
          };
          errorMessage.value =
            err?.detail || err?.message || t('webfig.ip_dhcp.err_dns_static_delete');
        }
      },
    };
  }

  async function handleFlushDnsCache() {
    try {
      const res = await http.post(`/api/v1/routers/${routerId.value}/webfig/ip/dns/flush-cache`);
      const hasSafemodeOrMc =
        res?.status === 202 ||
        Boolean((res?.data as { status?: string; _safemode?: unknown } | undefined)?._safemode) ||
        (res?.data as { status?: string } | undefined)?.status === 'INTERCEPTED_FOR_APPROVAL';
      const intercepted = hasSafemodeOrMc ? webFigStore.handleMutationResponse(res, 60) : false;
      actionMessage.value = intercepted ? _mcNotice(res) : t('webfig.ip_dhcp.msg_dns_flushed');
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_dns_flush');
    }
  }

  // --- Acciones ARP ---
  async function handleCreateArp() {
    try {
      const res = await http.post(`/api/v1/routers/${routerId.value}/webfig/ip/arp`, newArp.value);
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? _mcNotice(res)
        : t('webfig.ip_dhcp.msg_arp_created', { address: newArp.value.address });
      isCreateArpModalOpen.value = false;
      newArp.value = { address: '', mac_address: '', interface: 'ether1', comment: '' };
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_arp_create');
    }
  }

  function openEditArpModal(arp: WebFigDynamic) {
    editingArpId.value = String(arp.id || arp['.id'] || '');
    editArpForm.value = {
      address: String(arp.address || ''),
      mac_address: String(arp['mac-address'] || arp.mac_address || ''),
      interface: String(arp.interface || 'ether1'),
      comment: String(arp.comment || ''),
      disabled: arp.disabled === 'true' || arp.disabled === true,
    };
    isEditArpModalOpen.value = true;
  }

  async function handleUpdateArp() {
    if (!editingArpId.value) return;
    try {
      const res = await http.patch(
        `/api/v1/routers/${routerId.value}/webfig/ip/arp/${encodeURIComponent(editingArpId.value)}`,
        editArpForm.value,
      );
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? _mcNotice(res)
        : t('webfig.ip_dhcp.msg_arp_updated', { address: editArpForm.value.address });
      isEditArpModalOpen.value = false;
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_arp_update');
    }
  }

  function handleDeleteArp(arp: WebFigDynamic) {
    pendingConfirm.value = {
      message: t('webfig.ip_dhcp.confirm_delete_arp', { address: String(arp.address || '') }),
      execute: async () => {
        try {
          const res = await http.delete(
            `/api/v1/routers/${routerId.value}/webfig/ip/arp/${encodeURIComponent(String(arp.id || arp['.id'] || ''))}`,
          );
          const intercepted = webFigStore.handleMutationResponse(res, 60);
          actionMessage.value = intercepted
            ? _mcNotice(res)
            : t('webfig.ip_dhcp.msg_arp_deleted', { address: String(arp.address || '') });
          loadData();
        } catch (rawErr: unknown) {
          const err = rawErr as {
            detail?: string;
            message?: string;
            status?: number;
            response?: { status?: number; data?: { detail?: string; message?: string } };
          };
          errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_arp_delete');
        }
      },
    };
  }

  async function handleMakeArpStatic(arp: WebFigDynamic) {
    try {
      const res = await http.post(`/api/v1/routers/${routerId.value}/webfig/ip/arp`, {
        address: arp.address,
        mac_address: arp['mac-address'] || arp.mac_address,
        interface: arp.interface,
        comment: t('webfig.ip_dhcp.arp_pinned_comment'),
      });
      const intercepted = webFigStore.handleMutationResponse(res, 60);
      actionMessage.value = intercepted
        ? _mcNotice(res)
        : t('webfig.ip_dhcp.msg_arp_static', { address: String(arp.address || '') });
      loadData();
    } catch (rawErr: unknown) {
      const err = rawErr as {
        detail?: string;
        message?: string;
        status?: number;
        response?: { status?: number; data?: { detail?: string; message?: string } };
      };
      errorMessage.value = err?.detail || err?.message || t('webfig.ip_dhcp.err_arp_static');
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
  <div class="webfig-ip-view">
    <header class="view-header">
      <div class="header-titles">
        <h2 class="view-title">{{ t('webfig.ip_dhcp.title') }}</h2>
        <p class="view-subtitle">
          {{ t('webfig.ip_dhcp.subtitle') }}
        </p>
      </div>

      <div class="header-actions">
        <button
          v-if="activeTab === 'addresses'"
          type="button"
          class="btn-tactical btn-cyan"
          @click="isAddressModalOpen = true"
        >
          {{ t('webfig.ip_dhcp.btn_assign_ip') }}
        </button>

        <template v-else-if="activeTab === 'dhcp-server'">
          <button
            v-if="activeDhcpSubtab === 'servers'"
            id="btn-create-dhcp-server"
            type="button"
            class="btn-tactical btn-outline"
            @click="isServerModalOpen = true"
          >
            {{ t('webfig.ip_dhcp.btn_create_dhcp_server') }}
          </button>
          <button
            v-if="activeDhcpSubtab === 'networks'"
            id="btn-create-dhcp-network"
            type="button"
            class="btn-tactical btn-cyan"
            @click="isNetworkModalOpen = true"
          >
            {{ t('webfig.ip_dhcp.btn_create_dhcp_network') }}
          </button>
          <button
            v-if="activeDhcpSubtab === 'leases'"
            id="btn-create-dhcp-lease"
            type="button"
            class="btn-tactical btn-cyan"
            @click="isCreateLeaseModalOpen = true"
          >
            {{ t('webfig.ip_dhcp.btn_add_static_lease') }}
          </button>
          <button
            id="btn-dhcp-wizard"
            type="button"
            class="btn-tactical btn-cyan"
            @click="isDhcpWizardOpen = true"
          >
            {{ t('webfig.ip_dhcp.btn_dhcp_wizard') }}
          </button>
        </template>

        <button
          v-else-if="activeTab === 'dhcp-client'"
          type="button"
          class="btn-tactical btn-cyan"
          @click="isClientModalOpen = true"
        >
          {{ t('webfig.ip_dhcp.btn_add_dhcp_client') }}
        </button>

        <button
          v-else-if="activeTab === 'pools'"
          type="button"
          class="btn-tactical btn-cyan"
          @click="isPoolModalOpen = true"
        >
          {{ t('webfig.ip_dhcp.btn_create_pool') }}
        </button>

        <template v-else-if="activeTab === 'dns'">
          <button type="button" class="btn-tactical btn-cyan" @click="openEditDnsModal">
            {{ t('webfig.ip_dhcp.btn_edit_dns_params') }}
          </button>
          <button
            type="button"
            class="btn-tactical btn-outline"
            @click="isCreateDnsStaticModalOpen = true"
          >
            {{ t('webfig.ip_dhcp.btn_add_dns_record') }}
          </button>
          <button type="button" class="btn-tactical btn-warning" @click="handleFlushDnsCache">
            {{ t('webfig.ip_dhcp.btn_flush_dns') }}
          </button>
        </template>

        <button
          v-else-if="activeTab === 'arp'"
          type="button"
          class="btn-tactical btn-cyan"
          @click="isCreateArpModalOpen = true"
        >
          {{ t('webfig.ip_dhcp.btn_add_static_arp') }}
        </button>

        <button
          id="btn-webfig-refresh"
          type="button"
          class="btn-tactical btn-outline font-tabular"
          :disabled="isLoading"
          :aria-label="t('webfig.ip_dhcp.aria_refresh')"
          @click="loadData(true)"
        >
          {{ isLoading ? t('webfig.ip_dhcp.refreshing') : t('webfig.ip_dhcp.refresh') }}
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
    <nav class="nav-tabs" :aria-label="t('webfig.ip_dhcp.tabs_aria')">
      <button
        type="button"
        class="tab-btn"
        :class="{ 'tab-btn--active': activeTab === 'addresses' }"
        @click="setTab('addresses')"
      >
        {{ t('webfig.ip_dhcp.tab_addresses') }}
      </button>
      <button
        type="button"
        class="tab-btn"
        :class="{ 'tab-btn--active': activeTab === 'dhcp-server' }"
        @click="setTab('dhcp-server')"
      >
        {{ t('webfig.ip_dhcp.tab_dhcp_server') }}
      </button>
      <button
        type="button"
        class="tab-btn"
        :class="{ 'tab-btn--active': activeTab === 'dhcp-client' }"
        @click="setTab('dhcp-client')"
      >
        {{ t('webfig.ip_dhcp.tab_dhcp_client') }}
      </button>
      <button
        type="button"
        class="tab-btn"
        :class="{ 'tab-btn--active': activeTab === 'pools' }"
        @click="setTab('pools')"
      >
        {{ t('webfig.ip_dhcp.tab_pools') }}
      </button>
      <button
        type="button"
        class="tab-btn"
        :class="{ 'tab-btn--active': activeTab === 'dns' }"
        @click="setTab('dns')"
      >
        {{ t('webfig.ip_dhcp.tab_dns') }}
      </button>
      <button
        type="button"
        class="tab-btn"
        :class="{ 'tab-btn--active': activeTab === 'arp' }"
        @click="setTab('arp')"
      >
        {{ t('webfig.ip_dhcp.tab_arp') }}
      </button>
    </nav>

    <!-- Subpestañas para DHCP Server (Orden WinBox: Servidores -> Redes -> Concesiones) -->
    <div v-if="activeTab === 'dhcp-server'" class="subtabs-bar">
      <button
        id="subtab-dhcp-servers"
        type="button"
        class="subtab-btn"
        :class="{ 'subtab-btn--active': activeDhcpSubtab === 'servers' }"
        @click="setDhcpSubtab('servers')"
      >
        {{ t('webfig.ip_dhcp.subtab_servers', { count: dhcpServers.length }) }}
      </button>
      <button
        id="subtab-dhcp-networks"
        type="button"
        class="subtab-btn"
        :class="{ 'subtab-btn--active': activeDhcpSubtab === 'networks' }"
        @click="setDhcpSubtab('networks')"
      >
        {{ t('webfig.ip_dhcp.subtab_networks', { count: dhcpNetworks.length }) }}
      </button>
      <button
        id="subtab-dhcp-leases"
        type="button"
        class="subtab-btn"
        :class="{ 'subtab-btn--active': activeDhcpSubtab === 'leases' }"
        @click="setDhcpSubtab('leases')"
      >
        {{ t('webfig.ip_dhcp.subtab_leases', { count: dhcpLeases.length }) }}
      </button>
    </div>

    <!-- TAB 1: DIRECCIONES IP -->
    <section v-if="activeTab === 'addresses'" class="tab-panel">
      <div class="table-container">
        <table class="tactical-table">
          <thead>
            <tr>
              <th scope="col">{{ t('webfig.ip_dhcp.th_cidr') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_network') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_iface') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_comment') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_status') }}</th>
              <th class="actions-col" scope="col">{{ t('webfig.ip_dhcp.th_actions') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="ipAddresses.length === 0">
              <td colspan="6" class="empty-cell">{{ t('webfig.ip_dhcp.empty_addresses') }}</td>
            </tr>
            <tr v-for="addr in ipAddresses" :key="String(addr.id || addr['.id'] || '')">
              <td class="font-mono font-bold text-cyan">{{ addr.address }}</td>
              <td class="font-mono text-muted">{{ addr.network || '—' }}</td>
              <td>
                <span class="badge-interface">{{ addr.interface }}</span>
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
                      ? t('webfig.ip_dhcp.status_disabled_f')
                      : t('webfig.ip_dhcp.status_active_f')
                  }}
                </span>
              </td>
              <td class="actions-col">
                <button
                  type="button"
                  class="btn-icon btn-cyan"
                  :title="t('webfig.ip_dhcp.act_edit_addr')"
                  @click="openEditAddressModal(addr)"
                >
                  ✏️
                </button>
                <button
                  type="button"
                  class="btn-icon btn-danger"
                  :title="t('webfig.ip_dhcp.act_delete_addr')"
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

    <!-- TAB 2: SERVIDOR DHCP (LEASES, SERVERS, NETWORKS) -->
    <section v-else-if="activeTab === 'dhcp-server'" class="tab-panel">
      <!-- LEASES -->
      <div v-if="activeDhcpSubtab === 'leases'" class="table-container">
        <table class="tactical-table">
          <thead>
            <tr>
              <th scope="col">{{ t('webfig.ip_dhcp.th_ip') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_mac') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_client_hostname') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_server') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_status') }}</th>
              <th class="actions-col" scope="col">{{ t('webfig.ip_dhcp.th_actions') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="dhcpLeases.length === 0">
              <td colspan="6" class="empty-cell">{{ t('webfig.ip_dhcp.empty_leases') }}</td>
            </tr>
            <tr v-for="lease in dhcpLeases" :key="String(lease.id || lease['.id'] || '')">
              <td class="font-mono font-bold text-cyan">{{ lease.address }}</td>
              <td class="font-mono">{{ lease['mac-address'] || lease.mac_address || '—' }}</td>
              <td>
                {{ lease['host-name'] || lease.host_name || t('webfig.ip_dhcp.unknown_host') }}
              </td>
              <td>
                <span class="badge-server">{{ lease.server || 'default' }}</span>
              </td>
              <td>
                <span
                  class="badge-status"
                  :class="
                    lease.dynamic === 'false' || lease.dynamic === false
                      ? 'badge-static'
                      : 'badge-dynamic'
                  "
                >
                  {{
                    lease.dynamic === 'false' || lease.dynamic === false
                      ? t('webfig.ip_dhcp.type_static_f')
                      : t('webfig.ip_dhcp.type_dynamic_f')
                  }}
                </span>
              </td>
              <td class="actions-col">
                <button
                  type="button"
                  class="btn-icon btn-cyan"
                  :title="t('webfig.ip_dhcp.act_edit_lease')"
                  @click="openEditLeaseModal(lease)"
                >
                  ✏️
                </button>
                <button
                  v-if="lease.dynamic !== 'false' && lease.dynamic !== false"
                  type="button"
                  class="btn-icon btn-cyan"
                  :title="t('webfig.ip_dhcp.act_make_static_lease')"
                  @click="handleMakeLeaseStatic(lease)"
                >
                  📌
                </button>
                <button
                  type="button"
                  class="btn-icon btn-danger"
                  :title="t('webfig.ip_dhcp.act_delete_lease')"
                  @click="handleDeleteLease(lease)"
                >
                  🗑
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- SERVERS -->
      <div v-else-if="activeDhcpSubtab === 'servers'" class="table-container">
        <table class="tactical-table">
          <thead>
            <tr>
              <th scope="col">{{ t('webfig.ip_dhcp.th_name') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_iface') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_pool') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_lease_time') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_comment') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_status') }}</th>
              <th class="actions-col" scope="col">{{ t('webfig.ip_dhcp.th_actions') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="dhcpServers.length === 0">
              <td colspan="7" class="empty-cell">{{ t('webfig.ip_dhcp.empty_servers') }}</td>
            </tr>
            <tr v-for="srv in dhcpServers" :key="String(srv.id || srv['.id'] || '')">
              <td class="font-bold text-cyan">{{ srv.name }}</td>
              <td>
                <span class="badge-interface">{{ srv.interface }}</span>
              </td>
              <td class="font-mono">{{ srv['address-pool'] || srv.address_pool }}</td>
              <td class="font-mono">{{ srv['lease-time'] || srv.lease_time }}</td>
              <td class="text-muted">{{ srv.comment || '—' }}</td>
              <td>
                <span
                  :class="
                    srv.disabled === 'true' || srv.disabled === true ? 'status-down' : 'status-up'
                  "
                >
                  {{
                    srv.disabled === 'true' || srv.disabled === true
                      ? t('webfig.ip_dhcp.status_disabled_m')
                      : t('webfig.ip_dhcp.status_active_m')
                  }}
                </span>
              </td>
              <td class="actions-col">
                <button
                  type="button"
                  class="btn-icon btn-cyan"
                  :title="t('webfig.ip_dhcp.act_edit_server')"
                  @click="openEditServerModal(srv)"
                >
                  ✏️
                </button>
                <button
                  type="button"
                  class="btn-icon btn-danger"
                  :title="t('webfig.ip_dhcp.act_delete_server')"
                  @click="handleDeleteServer(srv)"
                >
                  🗑
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- NETWORKS -->
      <div v-else class="table-container">
        <table class="tactical-table">
          <thead>
            <tr>
              <th scope="col">{{ t('webfig.ip_dhcp.th_subnet_cidr') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_gateway_full') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_dns_servers') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_ntp_server') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_domain') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_comment') }}</th>
              <th class="actions-col" scope="col">{{ t('webfig.ip_dhcp.th_actions') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="dhcpNetworks.length === 0">
              <td colspan="7" class="empty-cell">{{ t('webfig.ip_dhcp.empty_networks') }}</td>
            </tr>
            <tr v-for="net in dhcpNetworks" :key="String(net.id || net['.id'] || '')">
              <td class="font-mono font-bold text-cyan">{{ net.address }}</td>
              <td class="font-mono">{{ net.gateway || '—' }}</td>
              <td class="font-mono text-muted">{{ net['dns-server'] || net.dns_server || '—' }}</td>
              <td class="font-mono text-muted">{{ net['ntp-server'] || net.ntp_server || '—' }}</td>
              <td>{{ net.domain || '—' }}</td>
              <td class="text-muted">{{ net.comment || '—' }}</td>
              <td class="actions-col">
                <button
                  type="button"
                  class="btn-icon btn-cyan"
                  :title="t('webfig.ip_dhcp.act_edit_network')"
                  @click="openEditNetworkModal(net)"
                >
                  ✏️
                </button>
                <button
                  type="button"
                  class="btn-icon btn-danger"
                  :title="t('webfig.ip_dhcp.act_delete_network')"
                  @click="handleDeleteNetwork(net)"
                >
                  🗑
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- TAB 3: CLIENTES DHCP (WAN) -->
    <section v-else-if="activeTab === 'dhcp-client'" class="tab-panel">
      <div class="table-container">
        <table class="tactical-table">
          <thead>
            <tr>
              <th scope="col">{{ t('webfig.ip_dhcp.th_iface') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_wan_ip') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_gateway') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_default_route') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_peer_dns') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_status') }}</th>
              <th class="actions-col" scope="col">{{ t('webfig.ip_dhcp.th_actions') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="dhcpClients.length === 0">
              <td colspan="7" class="empty-cell">{{ t('webfig.ip_dhcp.empty_clients') }}</td>
            </tr>
            <tr v-for="cli in dhcpClients" :key="String(cli.id || cli['.id'] || '')">
              <td class="font-bold">
                <span class="badge-interface">{{ cli.interface }}</span>
              </td>
              <td class="font-mono text-cyan">
                {{ cli.address || t('webfig.ip_dhcp.searching') }}
              </td>
              <td class="font-mono">{{ cli.gateway || '—' }}</td>
              <td>{{ cli['add-default-route'] || 'yes' }}</td>
              <td>{{ cli['use-peer-dns'] || 'yes' }}</td>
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
                  :title="t('webfig.ip_dhcp.act_edit_client')"
                  @click="openEditClientModal(cli)"
                >
                  ✏️
                </button>
                <button
                  type="button"
                  class="btn-icon btn-cyan"
                  :title="t('webfig.ip_dhcp.act_renew_client')"
                  @click="handleRenewClient(cli)"
                >
                  🔄
                </button>
                <button
                  type="button"
                  class="btn-icon btn-warning"
                  :title="t('webfig.ip_dhcp.act_release_client')"
                  @click="handleReleaseClient(cli)"
                >
                  ❌
                </button>
                <button
                  type="button"
                  class="btn-icon btn-danger"
                  :title="t('webfig.ip_dhcp.act_delete_client')"
                  @click="handleDeleteClient(cli)"
                >
                  🗑
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- TAB 4: POOLS DE DIRECCIONES -->
    <section v-else-if="activeTab === 'pools'" class="tab-panel">
      <div class="table-container">
        <table class="tactical-table">
          <thead>
            <tr>
              <th scope="col">{{ t('webfig.ip_dhcp.th_pool_name') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_ranges') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_next_pool') }}</th>
              <th class="actions-col" scope="col">{{ t('webfig.ip_dhcp.th_actions') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="ipPools.length === 0">
              <td colspan="4" class="empty-cell">{{ t('webfig.ip_dhcp.empty_pools') }}</td>
            </tr>
            <tr v-for="pool in ipPools" :key="String(pool.id || pool['.id'] || '')">
              <td class="font-bold text-cyan">{{ pool.name }}</td>
              <td class="font-mono">{{ pool.ranges }}</td>
              <td class="text-muted">{{ pool['next-pool'] || pool.next_pool || '—' }}</td>
              <td class="actions-col">
                <button
                  type="button"
                  class="btn-icon btn-cyan"
                  :title="t('webfig.ip_dhcp.act_edit_pool')"
                  @click="openEditPoolModal(pool)"
                >
                  ✏️
                </button>
                <button
                  type="button"
                  class="btn-icon btn-danger"
                  :title="t('webfig.ip_dhcp.act_delete_pool')"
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

    <!-- TAB 5: DNS -->
    <section v-else-if="activeTab === 'dns'" class="tab-panel">
      <div class="dns-dashboard">
        <div class="dns-card">
          <div class="dns-card-header">
            <h2 class="card-title">{{ t('webfig.ip_dhcp.dns_card_title') }}</h2>
            <button type="button" class="btn-tactical btn-cyan" @click="openEditDnsModal">
              {{ t('webfig.ip_dhcp.btn_edit_params') }}
            </button>
          </div>
          <div class="dns-row">
            <span class="dns-label">{{ t('webfig.ip_dhcp.dns_lbl_upstream') }}</span>
            <span class="font-mono text-cyan">{{
              dnsConfig.servers || t('webfig.ip_dhcp.unconfigured')
            }}</span>
          </div>
          <div class="dns-row">
            <span class="dns-label">{{ t('webfig.ip_dhcp.dns_lbl_remote') }}</span>
            <span>{{
              dnsConfig['allow-remote-requests'] === 'yes' ||
              dnsConfig['allow-remote-requests'] === true ||
              dnsConfig.allow_remote_requests === true
                ? t('webfig.ip_dhcp.val_yes')
                : t('common.no')
            }}</span>
          </div>
          <div class="dns-row">
            <span class="dns-label">{{ t('webfig.ip_dhcp.dns_lbl_cache') }}</span>
            <span class="font-mono">{{
              dnsConfig['cache-size'] || dnsConfig.cache_size || '2048KiB'
            }}</span>
          </div>
          <div class="dns-row">
            <span class="dns-label">{{ t('webfig.ip_dhcp.dns_lbl_doh') }}</span>
            <span class="font-mono text-muted">{{
              dnsConfig['use-doh-server'] || dnsConfig.use_doh_server || t('webfig.ip_dhcp.val_off')
            }}</span>
          </div>
        </div>

        <div class="table-container">
          <div class="dns-card-header">
            <h2 class="card-title">{{ t('webfig.ip_dhcp.dns_static_title') }}</h2>
            <button
              id="btn-add-dns-static-inline"
              type="button"
              class="btn-tactical btn-cyan"
              @click="isCreateDnsStaticModalOpen = true"
            >
              {{ t('webfig.ip_dhcp.btn_add_dns_record') }}
            </button>
          </div>
          <table class="tactical-table">
            <thead>
              <tr>
                <th scope="col">{{ t('webfig.ip_dhcp.th_domain_name') }}</th>
                <th scope="col">{{ t('webfig.ip_dhcp.th_ip') }}</th>
                <th scope="col">TTL</th>
                <th class="actions-col" scope="col">{{ t('webfig.ip_dhcp.th_actions') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="dnsStatics.length === 0">
                <td colspan="4" class="empty-cell">{{ t('webfig.ip_dhcp.empty_dns_static') }}</td>
              </tr>
              <tr v-for="rec in dnsStatics" :key="String(rec.id || rec['.id'] || '')">
                <td class="font-bold text-cyan">{{ rec.name }}</td>
                <td class="font-mono">{{ rec.address }}</td>
                <td class="font-mono text-muted">{{ rec.ttl || '1d' }}</td>
                <td class="actions-col">
                  <button
                    type="button"
                    class="btn-icon btn-cyan"
                    :title="t('webfig.ip_dhcp.act_edit_dns_static')"
                    @click="openEditDnsStaticModal(rec)"
                  >
                    ✏️
                  </button>
                  <button
                    type="button"
                    class="btn-icon btn-danger"
                    :title="t('webfig.ip_dhcp.act_delete_dns_static')"
                    @click="handleDeleteDnsStatic(rec)"
                  >
                    🗑
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </section>

    <!-- TAB 6: TABLA ARP -->
    <section v-else-if="activeTab === 'arp'" class="tab-panel">
      <div class="table-container">
        <table class="tactical-table">
          <thead>
            <tr>
              <th scope="col">{{ t('webfig.ip_dhcp.th_ip') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_mac') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_iface') }}</th>
              <th scope="col">{{ t('webfig.ip_dhcp.th_type') }}</th>
              <th class="actions-col" scope="col">{{ t('webfig.ip_dhcp.th_actions') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="arpEntries.length === 0">
              <td colspan="5" class="empty-cell">{{ t('webfig.ip_dhcp.empty_arp') }}</td>
            </tr>
            <tr v-for="arp in arpEntries" :key="String(arp.id || arp['.id'] || '')">
              <td class="font-mono font-bold text-cyan">{{ arp.address }}</td>
              <td class="font-mono">{{ arp['mac-address'] || arp.mac_address || '—' }}</td>
              <td>
                <span class="badge-interface">{{ arp.interface }}</span>
              </td>
              <td>
                <span
                  class="badge-status"
                  :class="
                    arp.dynamic === 'false' || arp.dynamic === false
                      ? 'badge-static'
                      : 'badge-dynamic'
                  "
                >
                  {{
                    arp.dynamic === 'false' || arp.dynamic === false
                      ? t('webfig.ip_dhcp.type_static_f')
                      : t('webfig.ip_dhcp.type_dynamic_f')
                  }}
                </span>
              </td>
              <td class="actions-col">
                <button
                  v-if="arp.dynamic !== 'false' && arp.dynamic !== false"
                  type="button"
                  class="btn-icon btn-cyan"
                  :title="t('webfig.ip_dhcp.act_make_arp_static')"
                  @click="handleMakeArpStatic(arp)"
                >
                  📌
                </button>
                <button
                  type="button"
                  class="btn-icon btn-cyan"
                  :title="t('webfig.ip_dhcp.act_edit_arp')"
                  @click="openEditArpModal(arp)"
                >
                  ✏️
                </button>
                <button
                  type="button"
                  class="btn-icon btn-danger"
                  :title="t('webfig.ip_dhcp.act_delete_arp')"
                  @click="handleDeleteArp(arp)"
                >
                  🗑
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- MODAL: ASIGNAR DIRECCIÓN IP -->
    <div v-if="isAddressModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.ip_dhcp.modal_assign_addr_title') }}</h2>
        <form @submit.prevent="handleCreateAddress">
          <div class="form-group">
            <label for="addr-val">{{ t('webfig.ip_dhcp.lbl_ip_cidr') }}</label>
            <input
              id="addr-val"
              v-model="newAddress.address"
              type="text"
              class="form-input font-mono"
              placeholder="192.168.88.1/24"
              required
            />
          </div>
          <div class="form-group">
            <label for="addr-iface">{{ t('webfig.ip_dhcp.lbl_iface') }}</label>
            <input
              id="addr-iface"
              v-model="newAddress.interface"
              type="text"
              class="form-input"
              :placeholder="t('webfig.ip_dhcp.ph_iface_ether_bridge')"
              required
            />
          </div>
          <div class="form-group">
            <label for="addr-comment">{{ t('webfig.ip_dhcp.lbl_comment') }}</label>
            <input
              id="addr-comment"
              v-model="newAddress.comment"
              type="text"
              class="form-input"
              :placeholder="t('webfig.ip_dhcp.ph_main_lan')"
            />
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
              {{ t('webfig.ip_dhcp.btn_save_safemode') }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: ASISTENTE DHCP SETUP -->
    <div v-if="isDhcpWizardOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.ip_dhcp.modal_wizard_title') }}</h2>
        <p class="modal-desc text-muted">
          {{ t('webfig.ip_dhcp.modal_wizard_desc') }}
        </p>
        <form @submit.prevent="handleExecuteDhcpWizard">
          <div class="form-group">
            <label for="wiz-iface">{{ t('webfig.ip_dhcp.lbl_wiz_iface') }}</label>
            <input
              id="wiz-iface"
              v-model="dhcpWizard.interface"
              type="text"
              class="form-input"
              required
            />
          </div>
          <div class="form-group">
            <label for="wiz-net">{{ t('webfig.ip_dhcp.lbl_wiz_net') }}</label>
            <input
              id="wiz-net"
              v-model="dhcpWizard.network"
              type="text"
              class="form-input font-mono"
              required
            />
          </div>
          <div class="form-group">
            <label for="wiz-gw">{{ t('webfig.ip_dhcp.th_gateway_full') }}</label>
            <input
              id="wiz-gw"
              v-model="dhcpWizard.gateway"
              type="text"
              class="form-input font-mono"
              required
            />
          </div>
          <div class="form-group">
            <label for="wiz-pool">{{ t('webfig.ip_dhcp.lbl_wiz_pool') }}</label>
            <input
              id="wiz-pool"
              v-model="dhcpWizard.poolRanges"
              type="text"
              class="form-input font-mono"
              required
            />
          </div>
          <div class="form-group">
            <label for="wiz-dns">{{ t('webfig.ip_dhcp.th_dns_servers') }}</label>
            <input
              id="wiz-dns"
              v-model="dhcpWizard.dnsServers"
              type="text"
              class="form-input font-mono"
              required
            />
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-tactical btn-outline"
              @click="isDhcpWizardOpen = false"
            >
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-tactical btn-cyan">
              {{ t('webfig.ip_dhcp.btn_run_wizard') }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: CREAR SERVIDOR DHCP INDIVIDUAL -->
    <div v-if="isServerModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.ip_dhcp.modal_create_server_title') }}</h2>
        <form @submit.prevent="handleCreateServer">
          <div class="form-group">
            <label for="srv-name">{{ t('webfig.ip_dhcp.lbl_server_name') }}</label>
            <input id="srv-name" v-model="newServer.name" type="text" class="form-input" required />
          </div>
          <div class="form-group">
            <label for="srv-iface">{{ t('webfig.ip_dhcp.lbl_iface') }}</label>
            <input
              id="srv-iface"
              v-model="newServer.interface"
              type="text"
              class="form-input"
              placeholder="bridge1"
              required
            />
          </div>
          <div class="form-group">
            <label for="srv-pool">{{ t('webfig.ip_dhcp.th_pool') }}</label>
            <input
              id="srv-pool"
              v-model="newServer.address_pool"
              type="text"
              class="form-input"
              placeholder="pool-lan"
              required
            />
          </div>
          <div class="form-group">
            <label for="srv-lease">{{ t('webfig.ip_dhcp.th_lease_time') }}</label>
            <input
              id="srv-lease"
              v-model="newServer.lease_time"
              type="text"
              class="form-input font-mono"
              placeholder="12h"
              required
            />
          </div>
          <div class="form-group">
            <label for="srv-comment">{{ t('webfig.ip_dhcp.lbl_comment') }}</label>
            <input
              id="srv-comment"
              v-model="newServer.comment"
              type="text"
              class="form-input"
              placeholder="cctv"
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
              {{ t('webfig.ip_dhcp.btn_create_server_submit') }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: CREAR POOL -->
    <div v-if="isPoolModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.ip_dhcp.modal_create_pool_title') }}</h2>
        <form @submit.prevent="handleCreatePool">
          <div class="form-group">
            <label for="pool-name">{{ t('webfig.ip_dhcp.th_pool_name') }}</label>
            <input id="pool-name" v-model="newPool.name" type="text" class="form-input" required />
          </div>
          <div class="form-group">
            <label for="pool-ranges">{{ t('webfig.ip_dhcp.lbl_ranges_ip') }}</label>
            <input
              id="pool-ranges"
              v-model="newPool.ranges"
              type="text"
              class="form-input font-mono"
              placeholder="192.168.88.10-192.168.88.254"
              required
            />
          </div>
          <div class="modal-actions">
            <button type="button" class="btn-tactical btn-outline" @click="isPoolModalOpen = false">
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-tactical btn-cyan">
              {{ t('webfig.ip_dhcp.btn_create_pool_submit') }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: CREAR RED DHCP -->
    <div v-if="isNetworkModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.ip_dhcp.modal_create_network_title') }}</h2>
        <form @submit.prevent="handleCreateNetwork">
          <div class="form-group">
            <label for="net-addr">{{ t('webfig.ip_dhcp.th_subnet_cidr') }}</label>
            <input
              id="net-addr"
              v-model="newNetwork.address"
              type="text"
              class="form-input font-mono"
              placeholder="192.168.88.0/24"
              required
            />
          </div>
          <div class="form-group">
            <label for="net-gw">{{ t('webfig.ip_dhcp.lbl_gateway') }}</label>
            <input
              id="net-gw"
              v-model="newNetwork.gateway"
              type="text"
              class="form-input font-mono"
              placeholder="192.168.88.1"
            />
          </div>
          <div class="form-group">
            <label for="net-dns">{{ t('webfig.ip_dhcp.th_dns_servers') }}</label>
            <input
              id="net-dns"
              v-model="newNetwork.dns_server"
              type="text"
              class="form-input font-mono"
              placeholder="8.8.8.8,1.1.1.1"
            />
          </div>
          <div class="form-group">
            <label for="net-ntp">{{ t('webfig.ip_dhcp.th_ntp_server') }}</label>
            <input
              id="net-ntp"
              v-model="newNetwork.ntp_server"
              type="text"
              class="form-input font-mono"
              placeholder="192.168.10.254"
            />
          </div>
          <div class="form-group">
            <label for="net-comment">{{ t('webfig.ip_dhcp.lbl_comment') }}</label>
            <input
              id="net-comment"
              v-model="newNetwork.comment"
              type="text"
              class="form-input"
              :placeholder="t('webfig.ip_dhcp.ph_lan_clients')"
            />
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-tactical btn-outline"
              @click="isNetworkModalOpen = false"
            >
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-tactical btn-cyan">
              {{ t('webfig.ip_dhcp.btn_create_network_submit') }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: CREAR CLIENTE DHCP WAN -->
    <div v-if="isClientModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.ip_dhcp.modal_create_client_title') }}</h2>
        <form @submit.prevent="handleCreateClient">
          <div class="form-group">
            <label for="cli-iface">{{ t('webfig.ip_dhcp.lbl_wan_iface') }}</label>
            <input
              id="cli-iface"
              v-model="newClient.interface"
              type="text"
              class="form-input"
              placeholder="ether1"
              required
            />
          </div>
          <div class="form-group">
            <label class="checkbox-label">
              <input v-model="newClient.add_default_route" type="checkbox" />
              {{ t('webfig.ip_dhcp.chk_add_default_route') }}
            </label>
          </div>
          <div class="form-group">
            <label class="checkbox-label">
              <input v-model="newClient.use_peer_dns" type="checkbox" />
              {{ t('webfig.ip_dhcp.chk_use_peer_dns') }}
            </label>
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
              {{ t('webfig.ip_dhcp.btn_save_client') }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: EDITAR DIRECCIÓN IP -->
    <div v-if="isEditAddressModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.ip_dhcp.modal_edit_addr_title') }}</h2>
        <form @submit.prevent="handleUpdateAddress">
          <div class="form-group">
            <label for="edit-addr-val">{{ t('webfig.ip_dhcp.lbl_ip_cidr') }}</label>
            <input
              id="edit-addr-val"
              v-model="editAddressForm.address"
              type="text"
              class="form-input font-mono"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-addr-iface">{{ t('webfig.ip_dhcp.lbl_iface') }}</label>
            <input
              id="edit-addr-iface"
              v-model="editAddressForm.interface"
              type="text"
              class="form-input"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-addr-comment">{{ t('webfig.ip_dhcp.lbl_comment') }}</label>
            <input
              id="edit-addr-comment"
              v-model="editAddressForm.comment"
              type="text"
              class="form-input"
            />
          </div>
          <div class="form-group">
            <label class="checkbox-label">
              <input v-model="editAddressForm.disabled" type="checkbox" />
              {{ t('webfig.ip_dhcp.status_disabled_f') }}
            </label>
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

    <!-- MODAL: CREAR CONCESIÓN ESTÁTICA DHCP -->
    <div
      v-if="isCreateLeaseModalOpen"
      class="modal-backdrop"
      @click.self="isCreateLeaseModalOpen = false"
    >
      <div
        class="modal-window modal-card"
        role="dialog"
        aria-modal="true"
        aria-labelledby="modal-create-lease-title"
      >
        <h2 id="modal-create-lease-title" class="modal-title">
          {{ t('webfig.ip_dhcp.modal_create_lease_title') }}
        </h2>
        <form @submit.prevent="handleCreateLease">
          <div class="form-group">
            <label for="new-lease-ip">{{ t('webfig.ip_dhcp.lbl_lease_ip') }}</label>
            <input
              id="new-lease-ip"
              v-model="newLease.address"
              type="text"
              class="form-input font-mono"
              placeholder="192.168.10.50"
              required
            />
          </div>
          <div class="form-group">
            <label for="new-lease-mac">{{ t('webfig.ip_dhcp.lbl_lease_mac') }}</label>
            <input
              id="new-lease-mac"
              v-model="newLease.mac_address"
              type="text"
              class="form-input font-mono"
              placeholder="AA:BB:CC:DD:EE:FF"
              required
            />
          </div>
          <div class="form-group">
            <label for="new-lease-server">{{ t('webfig.ip_dhcp.lbl_dhcp_server') }}</label>
            <input
              id="new-lease-server"
              v-model="newLease.server"
              type="text"
              class="form-input font-mono"
              :placeholder="t('webfig.ip_dhcp.ph_lease_server')"
            />
          </div>
          <div class="form-group">
            <label for="new-lease-rate">{{ t('webfig.ip_dhcp.lbl_lease_rate') }}</label>
            <input
              id="new-lease-rate"
              v-model="newLease.rate_limit"
              type="text"
              class="form-input font-mono"
              :placeholder="t('webfig.ip_dhcp.ph_lease_rate')"
            />
          </div>
          <div class="form-group">
            <label for="new-lease-comment">{{ t('webfig.ip_dhcp.lbl_lease_comment') }}</label>
            <input
              id="new-lease-comment"
              v-model="newLease.comment"
              type="text"
              class="form-input"
              :placeholder="t('webfig.ip_dhcp.ph_lease_comment')"
            />
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-tactical btn-outline"
              @click="isCreateLeaseModalOpen = false"
            >
              {{ t('common.cancel') }}
            </button>
            <button id="btn-submit-create-lease" type="submit" class="btn-tactical btn-cyan">
              {{ t('webfig.ip_dhcp.btn_create_lease_submit') }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: EDITAR LEASE DHCP -->
    <div v-if="isEditLeaseModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.ip_dhcp.modal_edit_lease_title') }}</h2>
        <form @submit.prevent="handleUpdateLease">
          <div class="form-group">
            <label for="edit-lease-addr">{{ t('webfig.ip_dhcp.th_ip') }}</label>
            <input
              id="edit-lease-addr"
              v-model="editLeaseForm.address"
              type="text"
              class="form-input font-mono"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-lease-mac">{{ t('webfig.ip_dhcp.th_mac') }}</label>
            <input
              id="edit-lease-mac"
              v-model="editLeaseForm.mac_address"
              type="text"
              class="form-input font-mono"
            />
          </div>
          <div class="form-group">
            <label for="edit-lease-server">{{ t('webfig.ip_dhcp.lbl_dhcp_server') }}</label>
            <input
              id="edit-lease-server"
              v-model="editLeaseForm.server"
              type="text"
              class="form-input font-mono"
            />
          </div>
          <div class="form-group">
            <label for="edit-lease-rate">{{ t('webfig.ip_dhcp.lbl_rate_limit_opt') }}</label>
            <input
              id="edit-lease-rate"
              v-model="editLeaseForm.rate_limit"
              type="text"
              class="form-input font-mono"
              :placeholder="t('webfig.ip_dhcp.ph_rate_limit_opt')"
            />
          </div>
          <div class="form-group">
            <label for="edit-lease-comment">{{ t('webfig.ip_dhcp.lbl_comment') }}</label>
            <input
              id="edit-lease-comment"
              v-model="editLeaseForm.comment"
              type="text"
              class="form-input"
            />
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-tactical btn-outline"
              @click="isEditLeaseModalOpen = false"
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

    <!-- MODAL: EDITAR SERVIDOR DHCP -->
    <div v-if="isEditServerModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.ip_dhcp.modal_edit_server_title') }}</h2>
        <form @submit.prevent="handleUpdateServer">
          <div class="form-group">
            <label for="edit-srv-name">{{ t('webfig.ip_dhcp.lbl_server_name') }}</label>
            <input
              id="edit-srv-name"
              v-model="editServerForm.name"
              type="text"
              class="form-input"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-srv-iface">{{ t('webfig.ip_dhcp.lbl_iface') }}</label>
            <input
              id="edit-srv-iface"
              v-model="editServerForm.interface"
              type="text"
              class="form-input"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-srv-pool">{{ t('webfig.ip_dhcp.th_pool') }}</label>
            <input
              id="edit-srv-pool"
              v-model="editServerForm.address_pool"
              type="text"
              class="form-input"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-srv-lease">{{ t('webfig.ip_dhcp.th_lease_time') }}</label>
            <input
              id="edit-srv-lease"
              v-model="editServerForm.lease_time"
              type="text"
              class="form-input font-mono"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-srv-comment">{{ t('webfig.ip_dhcp.lbl_comment') }}</label>
            <input
              id="edit-srv-comment"
              v-model="editServerForm.comment"
              type="text"
              class="form-input"
            />
          </div>
          <div class="form-group">
            <label class="checkbox-label">
              <input v-model="editServerForm.disabled" type="checkbox" />
              {{ t('webfig.ip_dhcp.status_disabled_m') }}
            </label>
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

    <!-- MODAL: EDITAR RED DHCP -->
    <div v-if="isEditNetworkModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.ip_dhcp.modal_edit_network_title') }}</h2>
        <form @submit.prevent="handleUpdateNetwork">
          <div class="form-group">
            <label for="edit-net-addr">{{ t('webfig.ip_dhcp.th_subnet_cidr') }}</label>
            <input
              id="edit-net-addr"
              v-model="editNetworkForm.address"
              type="text"
              class="form-input font-mono"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-net-gw">{{ t('webfig.ip_dhcp.th_gateway_full') }}</label>
            <input
              id="edit-net-gw"
              v-model="editNetworkForm.gateway"
              type="text"
              class="form-input font-mono"
            />
          </div>
          <div class="form-group">
            <label for="edit-net-dns">{{ t('webfig.ip_dhcp.th_dns_servers') }}</label>
            <input
              id="edit-net-dns"
              v-model="editNetworkForm.dns_server"
              type="text"
              class="form-input font-mono"
              placeholder="8.8.8.8,1.1.1.1"
            />
          </div>
          <div class="form-group">
            <label for="edit-net-domain">{{ t('webfig.ip_dhcp.th_domain') }}</label>
            <input
              id="edit-net-domain"
              v-model="editNetworkForm.domain"
              type="text"
              class="form-input"
              placeholder="lan.local"
            />
          </div>
          <div class="form-group">
            <label for="edit-net-ntp">{{ t('webfig.ip_dhcp.th_ntp_server') }}</label>
            <input
              id="edit-net-ntp"
              v-model="editNetworkForm.ntp_server"
              type="text"
              class="form-input font-mono"
            />
          </div>
          <div class="form-group">
            <label for="edit-net-comment">{{ t('webfig.ip_dhcp.lbl_comment') }}</label>
            <input
              id="edit-net-comment"
              v-model="editNetworkForm.comment"
              type="text"
              class="form-input"
            />
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-tactical btn-outline"
              @click="isEditNetworkModalOpen = false"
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

    <!-- MODAL: EDITAR CLIENTE DHCP WAN -->
    <div v-if="isEditClientModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.ip_dhcp.modal_edit_client_title') }}</h2>
        <form @submit.prevent="handleUpdateClient">
          <div class="form-group">
            <label for="edit-cli-iface">{{ t('webfig.ip_dhcp.lbl_wan_iface') }}</label>
            <input
              id="edit-cli-iface"
              v-model="editClientForm.interface"
              type="text"
              class="form-input"
              required
            />
          </div>
          <div class="form-group">
            <label class="checkbox-label">
              <input v-model="editClientForm.add_default_route" type="checkbox" />
              {{ t('webfig.ip_dhcp.chk_add_default_route') }}
            </label>
          </div>
          <div class="form-group">
            <label class="checkbox-label">
              <input v-model="editClientForm.use_peer_dns" type="checkbox" />
              {{ t('webfig.ip_dhcp.chk_use_peer_dns') }}
            </label>
          </div>
          <div class="form-group">
            <label class="checkbox-label">
              <input v-model="editClientForm.use_peer_ntp" type="checkbox" />
              {{ t('webfig.ip_dhcp.chk_use_peer_ntp') }}
            </label>
          </div>
          <div class="form-group">
            <label for="edit-cli-dist">{{ t('webfig.ip_dhcp.lbl_default_route_dist') }}</label>
            <input
              id="edit-cli-dist"
              v-model.number="editClientForm.default_route_distance"
              type="number"
              min="1"
              max="255"
              class="form-input"
            />
          </div>
          <div class="form-group">
            <label for="edit-cli-comment">{{ t('webfig.ip_dhcp.lbl_comment') }}</label>
            <input
              id="edit-cli-comment"
              v-model="editClientForm.comment"
              type="text"
              class="form-input"
            />
          </div>
          <div class="form-group">
            <label class="checkbox-label">
              <input v-model="editClientForm.disabled" type="checkbox" />
              {{ t('webfig.ip_dhcp.status_disabled_m') }}
            </label>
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

    <!-- MODAL: EDITAR POOL DE DIRECCIONES -->
    <div v-if="isEditPoolModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.ip_dhcp.modal_edit_pool_title') }}</h2>
        <form @submit.prevent="handleUpdatePool">
          <div class="form-group">
            <label for="edit-pool-name">{{ t('webfig.ip_dhcp.th_pool_name') }}</label>
            <input
              id="edit-pool-name"
              v-model="editPoolForm.name"
              type="text"
              class="form-input"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-pool-ranges">{{ t('webfig.ip_dhcp.lbl_ranges_ip') }}</label>
            <input
              id="edit-pool-ranges"
              v-model="editPoolForm.ranges"
              type="text"
              class="form-input font-mono"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-pool-next">{{ t('webfig.ip_dhcp.th_next_pool') }}</label>
            <input
              id="edit-pool-next"
              v-model="editPoolForm.next_pool"
              type="text"
              class="form-input"
              placeholder="none"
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

    <!-- MODAL: EDITAR PARÁMETROS GLOBALES DNS -->
    <div v-if="isEditDnsModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.ip_dhcp.modal_edit_dns_title') }}</h2>
        <form @submit.prevent="handleUpdateDnsSettings">
          <div class="form-group">
            <label for="edit-dns-servers">{{ t('webfig.ip_dhcp.lbl_dns_upstream') }}</label>
            <input
              id="edit-dns-servers"
              v-model="editDnsForm.servers"
              type="text"
              class="form-input font-mono"
              placeholder="8.8.8.8,1.1.1.1"
            />
          </div>
          <div class="form-group">
            <label class="checkbox-label">
              <input v-model="editDnsForm.allow_remote_requests" type="checkbox" />
              {{ t('webfig.ip_dhcp.chk_allow_remote_dns') }}
            </label>
          </div>
          <div class="form-group">
            <label for="edit-dns-cache">{{ t('webfig.ip_dhcp.lbl_dns_cache_size') }}</label>
            <input
              id="edit-dns-cache"
              v-model="editDnsForm.cache_size"
              type="text"
              class="form-input font-mono"
              placeholder="2048KiB"
            />
          </div>
          <div class="form-group">
            <label for="edit-dns-udp">{{ t('webfig.ip_dhcp.lbl_dns_udp_size') }}</label>
            <input
              id="edit-dns-udp"
              v-model.number="editDnsForm.max_udp_packet_size"
              type="number"
              min="512"
              max="65507"
              class="form-input font-mono"
            />
          </div>
          <div class="form-group">
            <label for="edit-dns-doh">{{ t('webfig.ip_dhcp.lbl_dns_doh_url') }}</label>
            <input
              id="edit-dns-doh"
              v-model="editDnsForm.use_doh_server"
              type="text"
              class="form-input font-mono"
              placeholder="https://cloudflare-dns.com/dns-query"
            />
          </div>
          <div class="form-group">
            <label class="checkbox-label">
              <input v-model="editDnsForm.verify_doh_cert" type="checkbox" />
              {{ t('webfig.ip_dhcp.chk_verify_doh') }}
            </label>
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-tactical btn-outline"
              @click="isEditDnsModalOpen = false"
            >
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-tactical btn-cyan">
              {{ t('webfig.ip_dhcp.btn_save_dns') }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: CREAR REGISTRO DNS ESTÁTICO -->
    <div v-if="isCreateDnsStaticModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.ip_dhcp.modal_create_dns_static_title') }}</h2>
        <form @submit.prevent="handleCreateDnsStatic">
          <div class="form-group">
            <label for="dns-static-name">{{ t('webfig.ip_dhcp.lbl_fqdn') }}</label>
            <input
              id="dns-static-name"
              v-model="newDnsStatic.name"
              type="text"
              class="form-input"
              placeholder="router.lan"
              required
            />
          </div>
          <div class="form-group">
            <label for="dns-static-addr">{{ t('webfig.ip_dhcp.th_ip') }}</label>
            <input
              id="dns-static-addr"
              v-model="newDnsStatic.address"
              type="text"
              class="form-input font-mono"
              placeholder="192.168.88.1"
              required
            />
          </div>
          <div class="form-group">
            <label for="dns-static-ttl">TTL</label>
            <input
              id="dns-static-ttl"
              v-model="newDnsStatic.ttl"
              type="text"
              class="form-input font-mono"
              placeholder="1d"
            />
          </div>
          <div class="form-group">
            <label for="dns-static-comment">{{ t('webfig.ip_dhcp.lbl_comment') }}</label>
            <input
              id="dns-static-comment"
              v-model="newDnsStatic.comment"
              type="text"
              class="form-input"
            />
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-tactical btn-outline"
              @click="isCreateDnsStaticModalOpen = false"
            >
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-tactical btn-cyan">
              {{ t('webfig.ip_dhcp.btn_create_record') }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: EDITAR REGISTRO DNS ESTÁTICO -->
    <div v-if="isEditDnsStaticModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.ip_dhcp.modal_edit_dns_static_title') }}</h2>
        <form @submit.prevent="handleUpdateDnsStatic">
          <div class="form-group">
            <label for="edit-dns-static-name">{{ t('webfig.ip_dhcp.lbl_fqdn') }}</label>
            <input
              id="edit-dns-static-name"
              v-model="editDnsStaticForm.name"
              type="text"
              class="form-input"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-dns-static-addr">{{ t('webfig.ip_dhcp.th_ip') }}</label>
            <input
              id="edit-dns-static-addr"
              v-model="editDnsStaticForm.address"
              type="text"
              class="form-input font-mono"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-dns-static-ttl">TTL</label>
            <input
              id="edit-dns-static-ttl"
              v-model="editDnsStaticForm.ttl"
              type="text"
              class="form-input font-mono"
            />
          </div>
          <div class="form-group">
            <label for="edit-dns-static-comment">{{ t('webfig.ip_dhcp.lbl_comment') }}</label>
            <input
              id="edit-dns-static-comment"
              v-model="editDnsStaticForm.comment"
              type="text"
              class="form-input"
            />
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-tactical btn-outline"
              @click="isEditDnsStaticModalOpen = false"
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

    <!-- MODAL: CREAR ARP ESTÁTICO -->
    <div v-if="isCreateArpModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.ip_dhcp.modal_create_arp_title') }}</h2>
        <form @submit.prevent="handleCreateArp">
          <div class="form-group">
            <label for="arp-addr">{{ t('webfig.ip_dhcp.th_ip') }}</label>
            <input
              id="arp-addr"
              v-model="newArp.address"
              type="text"
              class="form-input font-mono"
              placeholder="192.168.88.50"
              required
            />
          </div>
          <div class="form-group">
            <label for="arp-mac">{{ t('webfig.ip_dhcp.th_mac') }}</label>
            <input
              id="arp-mac"
              v-model="newArp.mac_address"
              type="text"
              class="form-input font-mono"
              placeholder="AA:BB:CC:DD:EE:FF"
              required
            />
          </div>
          <div class="form-group">
            <label for="arp-iface">{{ t('webfig.ip_dhcp.lbl_iface') }}</label>
            <input
              id="arp-iface"
              v-model="newArp.interface"
              type="text"
              class="form-input"
              placeholder="bridge1"
              required
            />
          </div>
          <div class="form-group">
            <label for="arp-comment">{{ t('webfig.ip_dhcp.lbl_comment') }}</label>
            <input id="arp-comment" v-model="newArp.comment" type="text" class="form-input" />
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-tactical btn-outline"
              @click="isCreateArpModalOpen = false"
            >
              {{ t('common.cancel') }}
            </button>
            <button type="submit" class="btn-tactical btn-cyan">
              {{ t('webfig.ip_dhcp.btn_create_arp') }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- MODAL: EDITAR ARP -->
    <div v-if="isEditArpModalOpen" class="modal-backdrop">
      <div class="modal-window">
        <h2 class="modal-title">{{ t('webfig.ip_dhcp.modal_edit_arp_title') }}</h2>
        <form @submit.prevent="handleUpdateArp">
          <div class="form-group">
            <label for="edit-arp-addr">{{ t('webfig.ip_dhcp.th_ip') }}</label>
            <input
              id="edit-arp-addr"
              v-model="editArpForm.address"
              type="text"
              class="form-input font-mono"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-arp-mac">{{ t('webfig.ip_dhcp.th_mac') }}</label>
            <input
              id="edit-arp-mac"
              v-model="editArpForm.mac_address"
              type="text"
              class="form-input font-mono"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-arp-iface">{{ t('webfig.ip_dhcp.lbl_iface') }}</label>
            <input
              id="edit-arp-iface"
              v-model="editArpForm.interface"
              type="text"
              class="form-input"
              required
            />
          </div>
          <div class="form-group">
            <label for="edit-arp-comment">{{ t('webfig.ip_dhcp.lbl_comment') }}</label>
            <input
              id="edit-arp-comment"
              v-model="editArpForm.comment"
              type="text"
              class="form-input"
            />
          </div>
          <div class="modal-actions">
            <button
              type="button"
              class="btn-tactical btn-outline"
              @click="isEditArpModalOpen = false"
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
  .webfig-ip-view {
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

  .subtabs-bar {
    display: flex;
    gap: 0.5rem;
    margin-top: -0.5rem;
  }

  .subtab-btn {
    background: #1e293b;
    border: 1px solid #334155;
    color: #94a3b8;
    padding: 0.4rem 0.8rem;
    border-radius: 4px;
    font-size: 0.8rem;
    cursor: pointer;
  }

  .subtab-btn--active {
    background: #0284c7;
    color: #ffffff;
    border-color: #38bdf8;
  }

  .table-container {
    background: var(--color-bg-secondary, #1e293b);
    border: 1px solid var(--color-border, #334155);
    border-radius: 8px;
    overflow-x: auto;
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

  .btn-tactical:hover {
    opacity: 0.9;
  }

  .btn-cyan {
    background-color: #0284c7;
    color: #ffffff;
  }

  .btn-warning {
    background-color: #d97706;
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

  .btn-icon.btn-warning {
    background: rgba(15, 23, 42, 0.75);
    border: 1px solid rgba(245, 158, 11, 0.4);
    color: #fcd34d;
  }

  .btn-icon.btn-warning:hover {
    border-color: #f59e0b;
    color: #f59e0b;
    background: rgba(245, 158, 11, 0.15);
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

  .dns-card-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 0.75rem;
    margin-bottom: 1rem;
  }

  .dns-card-header .card-title {
    margin-bottom: 0;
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

  .dns-dashboard {
    display: flex;
    flex-direction: column;
    gap: 1.5rem;
  }

  .dns-card {
    background: #1e293b;
    border: 1px solid #334155;
    border-radius: 8px;
    padding: 1.25rem;
  }

  .card-title {
    font-size: 1rem;
    font-weight: 600;
    color: #38bdf8;
    margin-bottom: 0.75rem;
  }

  .dns-row {
    display: flex;
    gap: 1rem;
    margin-bottom: 0.5rem;
    font-size: 0.9rem;
  }

  .dns-label {
    color: #94a3b8;
    width: 220px;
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

  .modal-desc {
    font-size: 0.8rem;
    margin-bottom: 1rem;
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
