<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  /* eslint-disable sonarjs/no-duplicate-string */
  import { ref, computed, watch, onMounted } from 'vue';
  import { useRoute, useRouter } from 'vue-router';
  import { http } from '@/api/httpClient';
  import { useAuthStore } from '@/stores/useAuthStore';
  import { useI18n } from '@/composables/useI18n';
  import { canAccessRouteName } from '@/router/rbacPolicy';
  import type { Layer2CatalogItem } from '@/types';

  const props = defineProps<{
    routerId: string;
    isOpenMobile: boolean;
  }>();

  const emit = defineEmits<{
    (e: 'close-mobile'): void;
  }>();

  const route = useRoute();
  const router = useRouter();
  const authStore = useAuthStore();
  const { t } = useI18n();

  const canUseLive = computed(() => canAccessRouteName('RouterLiveDashboard', authStore, true));
  const canUseInterfaces = computed(() => canAccessRouteName('InterfacesAndSfp', authStore, true));
  const canUseBridge = computed(() => canAccessRouteName('BridgeSwitching', authStore, true));
  const canUseWireGuard = computed(() => canAccessRouteName('WireGuardVpn', authStore, true));
  const canUseIp = computed(() => canAccessRouteName('IpAddressesAndDhcp', authStore, true));
  const canUseIpv6 = computed(() => canAccessRouteName('Ipv6DualStack', authStore, true));
  const canUseFirewall = computed(() => canAccessRouteName('FirewallRules', authStore, true));
  const canUseRouting = computed(() => canAccessRouteName('RoutingBgpOspf', authStore, true));
  const canUsePpp = computed(() => canAccessRouteName('PppAndQueues', authStore, true));
  const canUseTools = computed(() => canAccessRouteName('LiveToolsDiagnostics', authStore, true));
  const canUseSyslog = computed(() => canAccessRouteName('RouterSyslogLive', authStore, true));
  const canUseBackups = computed(() => canAccessRouteName('RouterBackupsGitDiff', authStore, true));
  const canUseLayer2 = computed(() => canAccessRouteName('DynamicLayer2Resource', authStore, true));

  const layer2Catalog = ref<Layer2CatalogItem[]>([
    {
      ros_path: 'mpls/interface',
      title: 'MPLS Interfaces',
      category: 'MPLS & VPLS',
      is_singleton: false,
    },
    { ros_path: 'mpls/ldp', title: 'LDP Instance', category: 'MPLS & VPLS', is_singleton: false },
    {
      ros_path: 'interface/vpls',
      title: 'VPLS Tunnels',
      category: 'MPLS & VPLS',
      is_singleton: false,
    },
    {
      ros_path: 'certificate',
      title: 'Certificates',
      category: 'Certificates & Security',
      is_singleton: false,
    },
    { ros_path: 'snmp', title: 'SNMP Settings', category: 'SNMP & Management', is_singleton: true },
    {
      ros_path: 'snmp/community',
      title: 'SNMP Communities',
      category: 'SNMP & Management',
      is_singleton: false,
    },
  ]);

  async function loadLayer2Catalog() {
    try {
      const res = await http.get<{
        items?: Layer2CatalogItem[];
        menu_tree?: Array<{ group: string; items: Array<{ label: string; ros_path: string }> }>;
      }>(`/api/v1/routers/${props.routerId}/webfig/layer2/catalog`);

      if (res.data?.menu_tree && res.data.menu_tree.length > 0) {
        const flattened: Layer2CatalogItem[] = [];
        for (const grp of res.data.menu_tree) {
          for (const it of grp.items) {
            flattened.push({
              ros_path: it.ros_path,
              title: it.label,
              category: grp.group,
              is_singleton: it.ros_path === 'snmp' || it.ros_path === 'system/ntp/client',
            });
          }
        }
        if (flattened.length > 0) {
          layer2Catalog.value = flattened;
          return;
        }
      }
      if (res.data?.items && res.data.items.length > 0) {
        layer2Catalog.value = res.data.items;
      }
    } catch {
      // Usa el catálogo estático predeterminado
    }
  }

  function navigateTo(path: string) {
    router.push(`/routers/${props.routerId}/webfig/${path}`);
    emit('close-mobile');
  }

  function navigateToLayer2(rosPath: string) {
    router.push(`/routers/${props.routerId}/webfig/layer2/${rosPath}`);
    emit('close-mobile');
  }

  onMounted(() => {
    if (canUseLayer2.value) {
      loadLayer2Catalog();
    }
  });

  watch(
    () => props.routerId,
    (nextId, prevId) => {
      if (nextId && nextId !== prevId && canUseLayer2.value) {
        loadLayer2Catalog();
      }
    },
  );
</script>

<template>
  <div>
    <!-- Backdrop en móvil -->
    <div
      v-if="isOpenMobile"
      class="sidebar-backdrop"
      aria-hidden="true"
      @click="emit('close-mobile')"
    ></div>

    <aside
      class="router-sidebar"
      :class="{ 'router-sidebar--open-mobile': isOpenMobile }"
      :aria-label="t('webfig.sidebar_aria')"
    >
      <div class="sidebar-header">
        <span class="sidebar-title">{{ t('webfig.sidebar_title') }}</span>
        <button
          type="button"
          class="btn-close-sidebar"
          :aria-label="t('webfig.close_sidebar')"
          @click="emit('close-mobile')"
        >
          ✕
        </button>
      </div>

      <nav class="sidebar-nav">
        <!-- Sección 1: Principal -->
        <div v-if="canUseLive" class="nav-group">
          <span class="group-label">{{ t('webfig.group_main') }}</span>
          <button
            type="button"
            class="nav-item"
            :class="{ 'nav-item--active': route.path.endsWith('/live') }"
            @click="navigateTo('live')"
          >
            <span class="item-icon">📊</span>
            <span class="item-text">{{ t('webfig.nav_live') }}</span>
          </button>
        </div>

        <!-- Sección 2: Capa 1 Nativos -->
        <div class="nav-group">
          <span class="group-label">{{ t('webfig.group_layer1') }}</span>
          <button
            v-if="canUseInterfaces"
            type="button"
            class="nav-item"
            :class="{ 'nav-item--active': route.path.includes('/interfaces') }"
            @click="navigateTo('interfaces')"
          >
            <span class="item-icon">🔌</span>
            <span class="item-text">{{ t('webfig.nav_interfaces') }}</span>
          </button>

          <button
            v-if="canUseBridge"
            type="button"
            class="nav-item"
            :class="{ 'nav-item--active': route.path.includes('/bridge') }"
            @click="navigateTo('bridge')"
          >
            <span class="item-icon">🌉</span>
            <span class="item-text">{{ t('webfig.nav_bridge') }}</span>
          </button>

          <button
            v-if="canUseWireGuard"
            type="button"
            class="nav-item"
            :class="{ 'nav-item--active': route.path.includes('/wireguard') }"
            @click="navigateTo('wireguard')"
          >
            <span class="item-icon">🛡️</span>
            <span class="item-text">{{ t('webfig.nav_wireguard') }}</span>
          </button>

          <button
            v-if="canUseIp"
            type="button"
            class="nav-item"
            :class="{
              'nav-item--active': route.path.includes('/ip') && !route.path.includes('/ipv6'),
            }"
            @click="navigateTo('ip')"
          >
            <span class="item-icon">🔢</span>
            <span class="item-text">{{ t('webfig.nav_ip') }}</span>
          </button>

          <button
            v-if="canUseIpv6"
            type="button"
            class="nav-item"
            :class="{ 'nav-item--active': route.path.includes('/ipv6') }"
            @click="navigateTo('ipv6')"
          >
            <span class="item-icon">🌐</span>
            <span class="item-text">{{ t('webfig.nav_ipv6') }}</span>
          </button>

          <button
            v-if="canUseFirewall"
            type="button"
            class="nav-item"
            :class="{ 'nav-item--active': route.path.includes('/firewall') }"
            @click="navigateTo('firewall')"
          >
            <span class="item-icon">🛡️</span>
            <span class="item-text">{{ t('webfig.nav_firewall') }}</span>
          </button>

          <button
            v-if="canUseRouting"
            type="button"
            class="nav-item"
            :class="{ 'nav-item--active': route.path.includes('/routing') }"
            @click="navigateTo('routing')"
          >
            <span class="item-icon">🌐</span>
            <span class="item-text">{{ t('webfig.nav_routing') }}</span>
          </button>

          <button
            v-if="canUsePpp"
            type="button"
            class="nav-item"
            :class="{ 'nav-item--active': route.path.includes('/ppp') }"
            @click="navigateTo('ppp')"
          >
            <span class="item-icon">⚡</span>
            <span class="item-text">{{ t('webfig.nav_ppp') }}</span>
          </button>

          <button
            v-if="canUseTools"
            type="button"
            class="nav-item"
            :class="{ 'nav-item--active': route.path.includes('/tools') }"
            @click="navigateTo('tools')"
          >
            <span class="item-icon">🛠️</span>
            <span class="item-text">{{ t('webfig.nav_tools') }}</span>
          </button>

          <button
            v-if="canUseSyslog"
            type="button"
            class="nav-item"
            :class="{ 'nav-item--active': route.path.includes('/syslog') }"
            @click="navigateTo('syslog')"
          >
            <span class="item-icon">📜</span>
            <span class="item-text">{{ t('webfig.nav_syslog') }}</span>
          </button>

          <button
            v-if="canUseBackups"
            type="button"
            class="nav-item"
            :class="{ 'nav-item--active': route.path.includes('/backups') }"
            @click="navigateTo('backups')"
          >
            <span class="item-icon">💾</span>
            <span class="item-text">{{ t('webfig.nav_backups') }}</span>
          </button>
        </div>

        <!-- Sección 3: Capa 2 Dinámica -->
        <div v-if="canUseLayer2" class="nav-group">
          <span class="group-label">{{ t('webfig.group_layer2') }}</span>
          <button
            v-for="item in layer2Catalog"
            :key="item.ros_path"
            type="button"
            class="nav-item"
            :class="{ 'nav-item--active': route.path.includes(`/layer2/${item.ros_path}`) }"
            @click="navigateToLayer2(item.ros_path)"
          >
            <span class="item-icon">⚙️</span>
            <span class="item-text">{{ item.title }}</span>
          </button>
        </div>
      </nav>
    </aside>
  </div>
</template>

<style scoped>
  .router-sidebar {
    width: 260px;
    background: var(--rg-bg-surface);
    border: 1px solid var(--rg-border-grid);
    border-radius: 8px;
    padding: 12px;
    display: flex;
    flex-direction: column;
    gap: 12px;
    max-height: calc(100vh - 120px);
    max-height: calc(100dvh - 120px);
    overflow-y: auto;
    overscroll-behavior: contain;
  }

  .sidebar-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding-bottom: 8px;
    border-bottom: 1px solid var(--rg-border-grid);
  }

  .sidebar-title {
    font-size: 0.85rem;
    font-weight: 700;
    color: var(--rg-text-primary);
    text-transform: uppercase;
    letter-spacing: 0.05em;
  }

  .btn-close-sidebar {
    display: none;
    background: transparent;
    border: none;
    color: var(--rg-text-muted);
    font-size: 1rem;
    cursor: pointer;
  }

  .sidebar-nav {
    display: flex;
    flex-direction: column;
    gap: 14px;
  }

  .nav-group {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }

  /* Refactoring UI: Loosen all-caps text with tracking-wider (0.05em) */
  .group-label {
    font-size: var(--rg-text-2xs, 0.6875rem);
    font-weight: 700;
    color: var(--rg-text-muted);
    text-transform: uppercase;
    letter-spacing: 0.05em;
    margin-bottom: 2px;
    padding-left: 6px;
  }

  .nav-item {
    display: flex;
    align-items: center;
    gap: 10px;
    width: 100%;
    padding: 7px 10px;
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    color: var(--rg-text-secondary);
    font-size: 0.82rem;
    text-align: left;
    cursor: pointer;
    transition: all 0.15s ease;
  }

  .nav-item:hover {
    background: var(--rg-bg-elevated);
    color: var(--rg-text-primary);
  }

  .nav-item--active {
    background: rgba(6, 182, 212, 0.15);
    border-color: var(--rg-accent-cyan);
    color: var(--rg-accent-cyan);
    font-weight: 600;
  }

  .item-icon {
    font-size: 0.95rem;
  }

  .item-text {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  @media (max-width: 1024px) {
    .router-sidebar {
      position: fixed;
      top: 0;
      bottom: 0;
      left: -280px;
      width: 270px;
      max-width: calc(100dvw - 32px);
      height: 100vh;
      height: 100dvh;
      max-height: 100vh;
      max-height: 100dvh;
      border-radius: 0;
      z-index: 1000;
      transition: left 0.25s ease;
      box-shadow: 2px 0 16px rgba(0, 0, 0, 0.5);
    }

    .router-sidebar--open-mobile {
      left: 0;
    }

    .btn-close-sidebar {
      display: block;
    }

    .sidebar-backdrop {
      position: fixed;
      inset: 0;
      background: rgba(0, 0, 0, 0.6);
      backdrop-filter: blur(2px);
      z-index: 999;
    }
  }
</style>
