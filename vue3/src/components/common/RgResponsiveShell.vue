<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

<script setup lang="ts">
  /* eslint-disable sonarjs/cognitive-complexity */
  import { ref, computed, onMounted, onBeforeUnmount, watch } from 'vue';
  import { useRoute, useRouter } from 'vue-router';
  import { useAuthStore } from '@/stores/useAuthStore';
  import { useNocEventsStore } from '@/stores/useNocEventsStore';
  import { useThemeAndLayoutStore } from '@/stores/useThemeAndLayoutStore';
  import { useApiHeartbeatStore } from '@/stores/useApiHeartbeatStore';
  import { useVersionCheckStore } from '@/stores/useVersionCheckStore';
  import { useI18n } from '@/composables/useI18n';
  import { useContextualHelp } from '@/composables/useContextualHelp';
  import { useDiagnosticsCollector } from '@/composables/useDiagnosticsCollector';
  import { useIdleSessionGuard } from '@/composables/useIdleSessionGuard';
  import { http } from '@/api/httpClient';
  import RgCommandPalette from './RgCommandPalette.vue';
  import RgSafeModeBanner from './RgSafeModeBanner.vue';
  import RgApiHealthBadge from './RgApiHealthBadge.vue';
  import RgBrandLogo from './RgBrandLogo.vue';
  import RgContextualHelpDrawer from './RgContextualHelpDrawer.vue';
  import RgNotificationCenterBell from './RgNotificationCenterBell.vue';
  import RgIdleTimeoutModal from './RgIdleTimeoutModal.vue';
  import ChangePasswordModal from '@/components/common/ChangePasswordModal.vue';
  import RgStepUp2FAModal from '@/components/common/RgStepUp2FAModal.vue';
  import RgTenantSwitcher from '@/components/admin/RgTenantSwitcher.vue';

  const route = useRoute();
  const router = useRouter();
  const authStore = useAuthStore();
  const themeStore = useThemeAndLayoutStore();
  const nocStore = useNocEventsStore();
  const heartbeatStore = useApiHeartbeatStore();
  const versionStore = useVersionCheckStore();
  const { t, locale, toggleLocale } = useI18n();
  const { isHelpOpen, toggleHelp } = useContextualHelp();
  useDiagnosticsCollector();
  const idleGuard = useIdleSessionGuard({
    currentPath: () => route.path,
    navigateToLogin: (targetUrl) => router.push(targetUrl),
  });

  const isRouterContext = computed(() => route.path.includes('/routers/'));
  const currentRouterId = computed(() => String(route.params.routerId || ''));

  // Estado del Menú Desplegable de Usuario
  const isUserMenuOpen = ref(false);
  const userMenuRef = ref<HTMLElement | null>(null);

  // Reloj Global del Sistema en Barra Superior (HH:MM sin segundos, reactivo a 24h/12h)
  const currentHeaderTime = ref('');
  let headerClockTimer: ReturnType<typeof setInterval> | null = null;

  function updateHeaderClock(): void {
    const now = new Date();
    currentHeaderTime.value = now.toLocaleTimeString(locale.value === 'en' ? 'en-US' : 'es-ES', {
      hour: '2-digit',
      minute: '2-digit',
      hour12: themeStore.timeFormat === '12h',
    });
  }

  updateHeaderClock();

  watch(
    () => [themeStore.timeFormat, locale.value],
    () => {
      updateHeaderClock();
    },
  );

  // Modales de Gestión de Cuenta y Seguridad
  const isChangePasswordModalOpen = ref(false);
  const isReset2FAModalOpen = ref(false);
  const reset2faError = ref('');

  // Estado para Ocultar / Mostrar la Barra Lateral Izquierda (Desktop/Tablet)
  const isSidebarHidden = ref<boolean>(
    typeof localStorage !== 'undefined'
      ? localStorage.getItem('rosgrid_sidebar_hidden') === 'true'
      : false,
  );

  function toggleSidebar(): void {
    isSidebarHidden.value = !isSidebarHidden.value;
    if (typeof localStorage !== 'undefined') {
      try {
        localStorage.setItem('rosgrid_sidebar_hidden', String(isSidebarHidden.value));
      } catch {
        // Ignora excepciones de storage
      }
    }
  }

  function toggleUserMenu(): void {
    isUserMenuOpen.value = !isUserMenuOpen.value;
  }

  function closeUserMenu(): void {
    isUserMenuOpen.value = false;
  }

  function openChangePasswordModal(): void {
    closeUserMenu();
    isChangePasswordModalOpen.value = true;
  }

  function openReset2FAModal(): void {
    closeUserMenu();
    reset2faError.value = '';
    isReset2FAModalOpen.value = true;
  }

  async function handleStepUpReset2FA(totpCode: string): Promise<void> {
    if (!authStore.user?.id) return;
    reset2faError.value = '';
    try {
      await http.post(
        `/api/v1/users/${authStore.user.id}/reset-2fa`,
        { totp_code: totpCode },
        { skipAuthRefresh: true },
      );
      isReset2FAModalOpen.value = false;
      handleLogout();
    } catch (err: unknown) {
      const detail = (err as { data?: { detail?: unknown } })?.data?.detail;
      reset2faError.value =
        typeof detail === 'string' && detail.trim()
          ? detail
          : err instanceof Error && err.message
            ? err.message
            : t('shell.reset_2fa_err');
    }
  }

  function onDocumentClick(e: MouseEvent): void {
    if (userMenuRef.value && !userMenuRef.value.contains(e.target as Node)) {
      isUserMenuOpen.value = false;
    }
  }

  function onKeydown(e: KeyboardEvent): void {
    if (e.key === 'Escape' && isUserMenuOpen.value) {
      isUserMenuOpen.value = false;
    }
  }

  async function handleManualVersionCheck(): Promise<void> {
    await versionStore.refreshVersionCheck();
  }

  onMounted(() => {
    void authStore.fetchTenantFeatures();
    if (authStore.user) {
      void versionStore.fetchVersionStatus();
    }
    heartbeatStore.startMonitoring();
    nocStore.connectEventsWebSocket();
    headerClockTimer = setInterval(updateHeaderClock, 1000);
    if (typeof document !== 'undefined') {
      document.addEventListener('click', onDocumentClick);
      document.addEventListener('keydown', onKeydown);
    }
  });

  onBeforeUnmount(() => {
    heartbeatStore.stopMonitoring();
    if (headerClockTimer) {
      clearInterval(headerClockTimer);
    }
    if (typeof document !== 'undefined') {
      document.removeEventListener('click', onDocumentClick);
      document.removeEventListener('keydown', onKeydown);
    }
  });

  interface NavItem {
    name: string;
    path: string;
    label: string;
    icon: string;
    badge?: number;
  }

  const globalNavItems = computed<NavItem[]>(() => {
    if (authStore.currentRole === 'SERVICE_ACCOUNT') {
      return [];
    }
    const items: NavItem[] = [
      {
        name: 'DashboardRoot',
        path: '/',
        label: t('nav.dashboard', 'Centro de Mando'),
        icon: '🎛️',
      },
      {
        name: 'RouterInventory',
        path: '/inventory',
        label: t('nav.inventory', 'Inventario'),
        icon: '🖥️',
      },
      {
        name: 'NocWallboard',
        path: '/noc-wallboard',
        label: t('nav.noc_wallboard', 'Wallboard NOC'),
        icon: '📊',
        badge: nocStore.activeAlertsCount,
      },
    ];

    if (
      authStore.isFeatureEnabled('enforce_maker_checker') &&
      (!authStore.user ||
        authStore.currentRole === 'AUDITOR' ||
        authStore.canUseUserFeature('APPROVE_MAKER_CHECKER', false) ||
        authStore.canUseUserFeature('CONFIG_STANDARD_L1', true) ||
        authStore.canUseUserFeature('REBOOT_SHUTDOWN', true))
    ) {
      items.push({
        name: 'ApprovalsInbox',
        path: '/approvals',
        label: t('nav.maker_checker', 'Maker-Checker'),
        icon: '🛡️',
        badge: nocStore.pendingApprovalsCount,
      });
    }

    if (!authStore.user || authStore.canUseUserFeature('IPAM_VRFS_PREFIXES_MGMT', false)) {
      items.push({
        name: 'IpamManagement',
        path: '/ipam',
        label: t('nav.ipam', 'IPAM'),
        icon: '🌐',
      });
    }

    if (
      authStore.isFeatureEnabled('isp_module_enabled') &&
      (!authStore.user || authStore.canUseUserFeature('SUBSCRIBERS_QOS_PROVISIONING', false))
    ) {
      items.push({
        name: 'SubscribersMap',
        path: '/subscribers/map',
        label: t('nav.subscribers_map', 'Mapa de Clientes'),
        icon: '📍',
      });
    }

    if (
      authStore.isFeatureEnabled('isp_module_enabled') &&
      (!authStore.user || authStore.canUseUserFeature('FIELD_OPS_OPTICAL_NAP_MGMT', false))
    ) {
      items.push({
        name: 'FieldTechOperations',
        path: '/field-ops',
        label: t('nav.field_ops', 'Técnico de Campo'),
        icon: '🛠️',
      });
    }

    if (
      authStore.isFeatureEnabled('l2_topology_enabled') &&
      (!authStore.user || authStore.canUseUserFeature('TOPOLOGY_L2_CVE_SYSLOG_MCP', false))
    ) {
      items.push({
        name: 'L2Topology',
        path: '/topology/l2',
        label: t('nav.l2_topology', 'Topología L2'),
        icon: '🕸️',
      });
    }

    if (
      authStore.isFeatureEnabled('nightly_backups_enabled') &&
      (!authStore.user || authStore.canUseUserFeature('MANUAL_BACKUP_DIFF_GIT', false))
    ) {
      items.push({
        name: 'RscGitDiff',
        path: '/backups',
        label: t('nav.backups_diff', 'Respaldos Diff'),
        icon: '📦',
      });
    }

    if (!authStore.user || authStore.canUseUserFeature('BULK_ACTIONS_UPGRADE_ROS', false)) {
      items.push({
        name: 'BulkOperations',
        path: '/bulk-ops',
        label: t('nav.bulk_ops', 'Acciones Masivas'),
        icon: '⚡',
      });
    }

    if (
      !authStore.user ||
      authStore.canUseUserFeature('USER_MANAGEMENT', false) ||
      authStore.canUseUserFeature('VIEW_ACTIVE_SESSIONS_KILLSWITCH', false)
    ) {
      items.push({
        name: 'UsersAndPermissions',
        path: '/users',
        label: t('nav.users_rbac', 'Usuarios & RBAC'),
        icon: '👥',
      });
    }

    if (authStore.currentRole === 'SUPERADMIN_GLOBAL' || authStore.currentRole === 'TENANT_ADMIN') {
      items.push({
        name: 'TenantsManagement',
        path: '/admin/tenants',
        label: t('nav.tenants', 'Empresas (Tenants)'),
        icon: '🏢',
      });
    }

    if (
      !authStore.user ||
      authStore.canUseUserFeature('ENTERPRISE_CIS_DRIFT_COMPLIANCE', false) ||
      authStore.canUseUserFeature('ENTERPRISE_SDWAN_SLA_ROGUEDHCP', false) ||
      authStore.canUseUserFeature('TOPOLOGY_L2_CVE_SYSLOG_MCP', false) ||
      authStore.canUseUserFeature('AUDIT_LOGS_QUERY', false) ||
      authStore.canUseUserFeature('WIFI_CAPSMAN_PROVISIONING', false)
    ) {
      items.push({
        name: 'EnterpriseCompliance',
        path: '/enterprise/compliance',
        label: t('nav.compliance', 'Flota & Seguridad'),
        icon: '🛡️',
      });
    }

    return items;
  });

  async function handleLogout(): Promise<void> {
    isUserMenuOpen.value = false;
    isChangePasswordModalOpen.value = false;
    isReset2FAModalOpen.value = false;
    try {
      await http.post('/api/v1/auth/logout', {});
    } catch {
      // Ignorar fallos de red en logout para garantizar limpieza de sesión local
    } finally {
      authStore.clearAuth();
      await router.push('/login');
    }
  }
</script>

<template>
  <div class="rg-shell">
    <!-- Enlace de Accesibilidad WCAG 2.1 AA -->
    <a href="#main-content" class="skip-link">{{
      t('common.skip_link', 'Saltar al contenido principal')
    }}</a>

    <!-- Banner Superior de Safe Mode -->
    <RgSafeModeBanner />

    <!-- Barra Superior Global -->
    <header class="rg-header" role="banner">
      <div class="header-left">
        <button
          v-if="!themeStore.isDesktopView"
          type="button"
          class="btn-hamburger"
          :aria-label="t('nav.open_nav', 'Abrir menú de navegación')"
          @click="themeStore.toggleMobileDrawer()"
        >
          ☰
        </button>
        <router-link to="/" class="brand" :aria-label="t('nav.dashboard', 'Ir al Centro de Mando')">
          <RgBrandLogo :size="28" img-class="brand-logo" />
          <span class="brand-name">RoSGrid</span>
          <span class="brand-version">v{{ versionStore.currentVersion }}</span>
        </router-link>

        <a
          v-if="versionStore.canSeeUpdateNotice && versionStore.latestVersion"
          :href="versionStore.releaseUrl"
          target="_blank"
          rel="noopener noreferrer"
          class="rg-version-update-pill font-mono"
          :title="
            t(
              'version_check.new_release_tooltip',
              'Nueva versión disponible en GitHub Releases (solo notificación)',
            )
          "
          :aria-label="`${t('version_check.new_release_aria', 'Nueva versión disponible')}: v${versionStore.latestVersion}`"
        >
          <span aria-hidden="true">⬆</span>
          <span>v{{ versionStore.latestVersion }}</span>
        </a>

        <!-- Botón para Ocultar / Mostrar la Barra Lateral Izquierda -->
        <button
          id="btn-toggle-sidebar"
          type="button"
          class="btn-sidebar-toggle"
          :title="
            isSidebarHidden
              ? t('shell.show_sidebar', 'Mostrar barra lateral')
              : t('shell.hide_sidebar', 'Ocultar barra lateral')
          "
          :aria-label="
            isSidebarHidden
              ? t('shell.show_sidebar', 'Mostrar barra lateral')
              : t('shell.hide_sidebar', 'Ocultar barra lateral')
          "
          :aria-expanded="!isSidebarHidden"
          @click="toggleSidebar"
        >
          <span class="toggle-icon" aria-hidden="true">{{ isSidebarHidden ? '☰' : '◀' }}</span>
        </button>

        <!-- Conmutador Táctico de Tenant / Badge Informativo (Hito 25) -->
        <RgTenantSwitcher />
      </div>

      <div class="header-right">
        <!-- Indicador Táctico de Salud del API (Heartbeat/Ping) -->
        <RgApiHealthBadge />

        <!-- Reloj Global del Sistema (HH:MM según 24h / 12h) -->
        <div
          class="header-clock font-mono"
          :aria-label="t('shell.clock_aria', 'Hora actual del sistema')"
        >
          <span class="clock-icon" aria-hidden="true">🕒</span>
          <span class="clock-time">{{ currentHeaderTime }}</span>
        </div>

        <!-- Botón Buscador Global Ctrl+K -->
        <button
          type="button"
          class="btn-search-trigger"
          :aria-label="t('shell.search_aria', 'Buscar recursos y comandos (Ctrl+K)')"
          @click="themeStore.openCommandPalette()"
        >
          <span aria-hidden="true">🔍</span>
          <span class="search-label">{{ t('shell.search_label', 'Buscar...') }}</span>
          <kbd class="search-kbd" aria-hidden="true">Ctrl K</kbd>
        </button>

        <!-- Botón de Ayuda Contextual In-App (Hito 27.14) -->
        <button
          id="btn-contextual-help"
          type="button"
          class="btn-contextual-help"
          :aria-expanded="isHelpOpen"
          aria-controls="rg-contextual-help-drawer"
          :title="t('shell.help_title', 'Ayuda de esta pantalla (F1 / Alt+H)')"
          :aria-label="t('shell.help_aria', 'Abrir ayuda contextual de esta pantalla')"
          @click="toggleHelp()"
        >
          <span aria-hidden="true">❓</span>
          <span class="help-btn-label">{{ t('shell.help_label', 'Ayuda') }}</span>
        </button>

        <!-- Centro Táctico de Notificaciones In-App (Hito 30.4) -->
        <RgNotificationCenterBell v-if="authStore.user" />

        <!-- Menú Desplegable Táctico de Usuario -->
        <div v-if="authStore.user" ref="userMenuRef" class="user-menu-container">
          <button
            id="user-profile-trigger"
            type="button"
            class="user-profile-btn"
            :aria-expanded="isUserMenuOpen"
            aria-haspopup="true"
            :aria-label="t('user_menu.aria_label')"
            @click="toggleUserMenu"
          >
            <span class="user-avatar-badge" aria-hidden="true">👤</span>
            <span class="user-username">{{ authStore.user.username }}</span>
            <span
              class="dropdown-chevron"
              :class="{ 'dropdown-chevron--open': isUserMenuOpen }"
              aria-hidden="true"
              >▾</span
            >
          </button>

          <div
            v-if="isUserMenuOpen"
            class="user-dropdown-menu"
            role="region"
            aria-labelledby="user-profile-trigger"
          >
            <!-- Encabezado de Usuario -->
            <div class="dropdown-user-header">
              <div class="dropdown-user-name">
                {{ authStore.user.username }}
              </div>
              <div class="dropdown-user-role-tag">{{ authStore.user.role }}</div>
            </div>

            <div class="dropdown-divider"></div>

            <!-- Preferencia 1: Formato de Hora (24h vs 12h AM/PM) -->
            <div class="dropdown-section dropdown-section--time">
              <span class="dropdown-section-title">{{ t('user_menu.time_format') }}</span>
              <div
                class="dropdown-toggle-group"
                role="radiogroup"
                :aria-label="t('shell.clock_format_aria')"
              >
                <button
                  type="button"
                  class="toggle-btn"
                  role="radio"
                  :aria-checked="themeStore.timeFormat === '24h'"
                  :class="{ 'toggle-btn--active': themeStore.timeFormat === '24h' }"
                  @click="themeStore.setTimeFormat('24h')"
                >
                  {{ t('user_menu.time_24h') }}
                </button>
                <button
                  type="button"
                  class="toggle-btn"
                  role="radio"
                  :aria-checked="themeStore.timeFormat === '12h'"
                  :class="{ 'toggle-btn--active': themeStore.timeFormat === '12h' }"
                  @click="themeStore.setTimeFormat('12h')"
                >
                  {{ t('user_menu.time_12h') }}
                </button>
              </div>
            </div>

            <!-- Preferencia 2: Tema Gráfico -->
            <div class="dropdown-section dropdown-section--theme">
              <span class="dropdown-section-title">{{ t('user_menu.visual_theme') }}</span>
              <div
                class="dropdown-toggle-group"
                role="radiogroup"
                :aria-label="t('shell.theme_aria')"
              >
                <button
                  type="button"
                  class="toggle-btn"
                  role="radio"
                  :aria-checked="themeStore.theme === 'dark'"
                  :class="{ 'toggle-btn--active': themeStore.theme === 'dark' }"
                  :title="t('user_menu.theme_dark_title')"
                  @click="themeStore.setTheme('dark')"
                >
                  {{ t('user_menu.theme_dark') }}
                </button>
                <button
                  type="button"
                  class="toggle-btn"
                  role="radio"
                  :aria-checked="themeStore.theme === 'light'"
                  :class="{ 'toggle-btn--active': themeStore.theme === 'light' }"
                  :title="t('user_menu.theme_light_title')"
                  @click="themeStore.setTheme('light')"
                >
                  {{ t('user_menu.theme_light') }}
                </button>
                <button
                  type="button"
                  class="toggle-btn"
                  role="radio"
                  :aria-checked="themeStore.theme === 'noc-high-contrast'"
                  :class="{ 'toggle-btn--active': themeStore.theme === 'noc-high-contrast' }"
                  :title="t('user_menu.theme_noc_title')"
                  @click="themeStore.setTheme('noc-high-contrast')"
                >
                  {{ t('user_menu.theme_noc') }}
                </button>
              </div>
            </div>

            <!-- Preferencia 3: Idioma -->
            <div class="dropdown-section dropdown-section--lang">
              <span class="dropdown-section-title">{{ t('user_menu.language') }}</span>
              <div
                class="dropdown-toggle-group"
                role="radiogroup"
                :aria-label="t('shell.language_aria')"
              >
                <button
                  type="button"
                  class="toggle-btn"
                  role="radio"
                  :aria-checked="locale === 'es'"
                  :class="{ 'toggle-btn--active': locale === 'es' }"
                  @click="locale !== 'es' && toggleLocale()"
                >
                  {{ t('user_menu.lang_es') }}
                </button>
                <button
                  type="button"
                  class="toggle-btn"
                  role="radio"
                  :aria-checked="locale === 'en'"
                  :class="{ 'toggle-btn--active': locale === 'en' }"
                  @click="locale !== 'en' && toggleLocale()"
                >
                  {{ t('user_menu.lang_en') }}
                </button>
              </div>
            </div>

            <div class="dropdown-divider"></div>

            <!-- Acciones de Cuenta y Seguridad -->
            <button
              type="button"
              class="dropdown-item btn-change-password-menu"
              @click="openChangePasswordModal"
            >
              <span class="dropdown-item-icon" aria-hidden="true">🔑</span>
              <span>{{ t('user_menu.change_password') }}</span>
            </button>

            <button
              type="button"
              class="dropdown-item btn-reset-2fa-menu"
              @click="openReset2FAModal"
            >
              <span class="dropdown-item-icon" aria-hidden="true">↺</span>
              <span>{{ t('user_menu.reset_2fa') }}</span>
            </button>

            <button
              v-if="versionStore.canTriggerManualCheck"
              type="button"
              class="dropdown-item btn-check-updates-menu"
              :disabled="versionStore.isRefreshing"
              @click="handleManualVersionCheck"
            >
              <span class="dropdown-item-icon" aria-hidden="true">🔄</span>
              <span>{{ t('user_menu.check_updates', 'Comprobar nueva versión') }}</span>
            </button>

            <div class="dropdown-divider"></div>

            <!-- Salir / Cerrar Sesión al fondo -->
            <button
              type="button"
              class="dropdown-item dropdown-item--logout btn-logout"
              @click="handleLogout"
            >
              <span class="dropdown-item-icon" aria-hidden="true">🚪</span>
              <span>{{ t('user_menu.logout') }}</span>
            </button>
          </div>
        </div>
      </div>
    </header>

    <!-- Cuerpo Principal con Riel de Navegación -->
    <div class="rg-shell-body">
      <!-- Riel Izquierdo Global (Desktop y Tablet) -->
      <nav
        class="rg-rail"
        :class="{
          'rg-rail--open': themeStore.isMobileDrawerOpen,
          'rg-rail--collapsed': isSidebarHidden,
        }"
        :aria-label="t('shell.nav_main_aria')"
      >
        <ul class="rail-list">
          <li v-for="item in globalNavItems" :key="item.path">
            <router-link
              :to="item.path"
              class="rail-link"
              :class="{
                'rail-link--active':
                  route.path === item.path || (item.path === '/' && route.path === '/dashboard'),
              }"
              @click="themeStore.closeMobileDrawer()"
            >
              <span class="rail-icon" aria-hidden="true">{{ item.icon }}</span>
              <span class="rail-label">{{ item.label }}</span>
              <span v-if="item.badge && item.badge > 0" class="rail-badge">
                {{ item.badge }}
              </span>
            </router-link>
          </li>
        </ul>
      </nav>

      <!-- Área de Contenido Principal -->
      <main id="main-content" class="rg-main" tabindex="-1">
        <div class="rg-main-content">
          <slot></slot>
        </div>
      </main>
    </div>

    <!-- Pie de Página Global Autenticado como Landmark de Primer Nivel -->
    <footer class="rg-global-footer" role="contentinfo">
      <div class="footer-content">
        <span class="footer-text">
          {{ t('login.developed_by') }}
          <a
            href="https://www.tecnoconsultores.net/"
            target="_blank"
            rel="noopener noreferrer"
            class="footer-link"
          >
            Tecno Consultores 2023 C.A.
          </a>
          • {{ t('login.license_badge') }}
        </span>
        <a
          href="https://github.com/tecno-consultores/RoSGrid/"
          target="_blank"
          rel="noopener noreferrer"
          class="footer-github-link"
          :aria-label="t('login.github_aria')"
        >
          <svg
            class="github-icon"
            viewBox="0 0 24 24"
            width="14"
            height="14"
            fill="currentColor"
            aria-hidden="true"
          >
            <path
              d="M12 0C5.37 0 0 5.37 0 12c0 5.31 3.435 9.795 8.205 11.385.6.105.825-.255.825-.57 0-.285-.015-1.23-.015-2.235-3.015.555-3.795-.735-4.035-1.41-.135-.345-.72-1.41-1.23-1.695-.42-.225-1.02-.78-.015-.795.945-.015 1.62.87 1.845 1.23 1.08 1.815 2.805 1.305 3.495.99.105-.78.42-1.305.765-1.605-2.67-.3-5.46-1.335-5.46-5.925 0-1.305.465-2.385 1.23-3.225-.12-.3-.54-1.53.12-3.18 0 0 1.005-.315 3.3 1.23.96-.27 1.98-.405 3-.405s2.04.135 3 .405c2.295-1.56 3.3-1.23 3.3-1.23.66 1.65.24 2.88.12 3.18.765.84 1.23 1.905 1.23 3.225 0 4.605-2.805 5.625-5.475 5.925.435.375.81 1.095.81 2.22 0 1.605-.015 2.895-.015 3.3 0 .315.225.69.825.57A12.02 12.02 0 0024 12c0-6.63-5.37-12-12-12z"
            />
          </svg>
        </a>
      </div>
    </footer>

    <!-- Barra Inferior Fija para Móvil (< 768px) -->
    <nav
      v-if="themeStore.isMobileView"
      class="rg-mobile-bottom-bar"
      :aria-label="t('shell.mobile_nav_aria')"
    >
      <router-link
        :to="isRouterContext ? `/routers/${currentRouterId}/webfig/live` : '/noc-wallboard'"
        class="mobile-touch-item"
        :aria-label="t('shell.mobile_live_aria')"
      >
        <span class="touch-icon" aria-hidden="true">📊</span>
        <span class="touch-label">{{ t('webfig.tab_live_short') }}</span>
      </router-link>

      <router-link
        :to="isRouterContext ? `/routers/${currentRouterId}/webfig/interfaces` : '/inventory'"
        class="mobile-touch-item"
        :aria-label="t('shell.mobile_sfp_aria')"
      >
        <span class="touch-icon" aria-hidden="true">🔌</span>
        <span class="touch-label">{{ t('webfig.tab_sfp_short') }}</span>
      </router-link>

      <router-link
        :to="isRouterContext ? `/routers/${currentRouterId}/webfig/ppp` : '/approvals'"
        class="mobile-touch-item"
        :aria-label="t('shell.mobile_ppp_aria')"
      >
        <span class="touch-icon" aria-hidden="true">⚡</span>
        <span class="touch-label">{{ t('shell.mobile_ppp_short') }}</span>
      </router-link>

      <router-link
        :to="isRouterContext ? `/routers/${currentRouterId}/webfig/tools` : '/backups'"
        class="mobile-touch-item"
        :aria-label="t('shell.mobile_tools_aria')"
      >
        <span class="touch-icon" aria-hidden="true">🛠️</span>
        <span class="touch-label">{{ t('webfig.tab_tools_short') }}</span>
      </router-link>

      <button
        type="button"
        class="mobile-touch-item btn-mobile-menu"
        :aria-label="t('shell.mobile_menu_aria')"
        @click="themeStore.toggleMobileDrawer()"
      >
        <span class="touch-icon" aria-hidden="true">☰</span>
        <span class="touch-label">{{ t('webfig.tab_menu_short') }}</span>
      </button>
    </nav>

    <!-- Modal Command Palette Global (Ctrl+K) -->
    <RgCommandPalette />

    <!-- Modales de Cuenta Invocados desde el Menú de Usuario -->
    <ChangePasswordModal
      :is-open="isChangePasswordModalOpen"
      :target-user="{ id: authStore.user?.id || '', username: authStore.user?.username || '' }"
      @close="isChangePasswordModalOpen = false"
    />

    <RgStepUp2FAModal
      :is-open="isReset2FAModalOpen"
      :title="t('shell.reset_2fa_title')"
      :error-message="reset2faError"
      @close="
        isReset2FAModalOpen = false;
        reset2faError = '';
      "
      @submit-totp="handleStepUpReset2FA"
    />

    <!-- Cajón de Ayuda Contextual In-App (Hito 27.14) -->
    <RgContextualHelpDrawer />

    <!-- Modal de Pre-Aviso de Inactividad STIG (Idle Timeout) -->
    <RgIdleTimeoutModal
      :is-open="idleGuard.isWarningVisible.value"
      :remaining-seconds="idleGuard.remainingSeconds.value"
      :is-extending="idleGuard.isExtending.value"
      @continue="idleGuard.continueSession"
      @logout="idleGuard.logoutNow"
    />
  </div>
</template>

<style scoped>
  .rg-shell {
    height: 100vh;
    height: 100dvh;
    max-height: 100vh;
    max-height: 100dvh;
    display: flex;
    flex-direction: column;
    background: var(--rg-bg-canvas);
    overflow: hidden;
  }

  .rg-header {
    position: relative;
    height: 52px;
    flex-shrink: 0;
    background: var(--rg-bg-surface);
    border-bottom: 1px solid var(--rg-border-panel);
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 0 16px;
    z-index: 3000;
  }

  .header-left,
  .header-right {
    display: flex;
    align-items: center;
    gap: 12px;
  }

  .header-clock {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background: var(--rg-bg-canvas, rgba(15, 23, 42, 0.6));
    border: 1px solid var(--rg-border-panel, rgba(56, 189, 248, 0.25));
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 0.85rem;
    color: var(--rg-accent-cyan, #22d3ee);
    font-weight: 700;
    letter-spacing: 0.05em;
  }

  .header-clock .clock-icon {
    font-size: 0.85rem;
  }

  .header-clock .clock-time {
    line-height: 1;
  }

  .btn-hamburger {
    background: transparent;
    border: none;
    color: var(--rg-text-primary);
    font-size: 20px;
    cursor: pointer;
    padding: 4px 8px;
  }

  .brand {
    display: flex;
    align-items: center;
    gap: 6px;
    text-decoration: none;
    cursor: pointer;
    transition: opacity 0.15s ease;
  }

  .brand:hover {
    opacity: 0.85;
  }

  .brand-icon {
    width: 22px;
    height: 22px;
    object-fit: contain;
    flex-shrink: 0;
    display: inline-block;
    filter: drop-shadow(0 0 6px rgba(0, 240, 255, 0.4));
  }

  .brand-name {
    font-weight: 700;
    font-size: 16px;
    color: var(--rg-text-primary);
    letter-spacing: -0.5px;
  }

  .brand-version {
    font-size: 10px;
    color: var(--rg-accent-cyan);
    font-family: var(--rg-font-mono);
    background: var(--rg-status-info-bg);
    padding: 1px 4px;
    border-radius: 2px;
  }

  .rg-version-update-pill {
    display: inline-flex;
    align-items: center;
    gap: var(--rg-space-1);
    background: var(--rg-status-info-bg);
    color: var(--rg-status-info-text);
    border: 1px solid var(--rg-status-info);
    border-radius: 999px;
    padding: 2px var(--rg-space-2);
    font-size: 0.72rem;
    font-variant-numeric: tabular-nums;
    text-decoration: none;
    transition:
      opacity 0.2s ease,
      transform 0.2s ease;
  }

  .rg-version-update-pill:hover,
  .rg-version-update-pill:focus-visible {
    opacity: 0.85;
    outline: 2px solid var(--rg-status-info);
    outline-offset: 1px;
  }

  .btn-sidebar-toggle {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 28px;
    height: 28px;
    background: rgba(15, 23, 42, 0.6);
    border: 1px solid var(--rg-border-panel, rgba(56, 189, 248, 0.25));
    border-radius: 6px;
    color: var(--rg-accent-cyan, #00f0ff);
    cursor: pointer;
    font-size: 0.8125rem;
    transition: all 0.15s ease;
    margin: 0 4px;
  }

  .btn-sidebar-toggle:hover {
    background: rgba(0, 240, 255, 0.15);
    border-color: var(--rg-accent-cyan, #00f0ff);
    transform: scale(1.05);
  }

  .btn-sidebar-toggle:focus-visible {
    outline: 2px solid var(--rg-accent-cyan, #00f0ff);
    outline-offset: 2px;
  }

  .toggle-icon {
    line-height: 1;
  }

  .tenant-badge {
    font-size: 12px;
    color: var(--rg-text-secondary);
    background: var(--rg-bg-elevated);
    padding: 4px 8px;
    border-radius: 4px;
    border: 1px solid var(--rg-border-grid);
  }

  .btn-search-trigger {
    display: flex;
    align-items: center;
    gap: 8px;
    background: var(--rg-bg-canvas);
    border: 1px solid var(--rg-border-panel);
    color: var(--rg-text-muted);
    padding: 6px 12px;
    border-radius: 6px;
    cursor: pointer;
  }

  .btn-search-trigger:hover {
    border-color: var(--rg-accent-cyan);
    color: var(--rg-accent-cyan);
  }

  .btn-contextual-help {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background: var(--rg-bg-canvas);
    border: 1px solid var(--rg-border-panel);
    color: var(--rg-accent-cyan);
    padding: 6px 10px;
    border-radius: 6px;
    font-size: 0.8125rem;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.15s ease;
  }

  .btn-contextual-help:hover,
  .btn-contextual-help[aria-expanded='true'] {
    border-color: var(--rg-accent-cyan);
    background: var(--rg-bg-elevated);
  }

  .search-kbd {
    font-family: var(--rg-font-mono);
    font-size: 10px;
    background: var(--rg-bg-elevated);
    padding: 1px 4px;
    border-radius: 3px;
    border: 1px solid var(--rg-border-panel);
  }

  /* Menú Desplegable de Usuario Táctico */
  .user-menu-container {
    position: relative;
    display: inline-block;
  }

  .user-profile-btn {
    display: flex;
    align-items: center;
    gap: 8px;
    background: var(--rg-bg-canvas, #0b0f19);
    border: 1px solid var(--rg-border-panel, #1f293d);
    color: var(--rg-text-primary, #f9fafb);
    padding: 6px 12px;
    border-radius: 6px;
    cursor: pointer;
    font-size: 0.9rem;
    font-weight: 600;
    transition: all 0.2s ease;
  }

  .user-profile-btn:hover,
  .user-profile-btn[aria-expanded='true'] {
    border-color: var(--rg-accent-cyan, #00f3ff);
    box-shadow: 0 0 10px rgba(0, 243, 255, 0.15);
  }

  .user-avatar-badge {
    font-size: 1rem;
  }

  .user-username {
    font-family: var(--rg-font-mono, monospace);
    color: var(--rg-accent-cyan, #00f3ff);
  }

  .dropdown-chevron {
    font-size: 0.75rem;
    color: var(--rg-text-muted, #9ca3af);
    transition: transform 0.2s ease;
  }

  .dropdown-chevron--open {
    transform: rotate(180deg);
  }

  .user-dropdown-menu {
    position: absolute;
    top: calc(100% + 8px);
    right: 0;
    background-color: var(--rg-bg-surface, #111827);
    border: 1px solid var(--rg-border-panel, #334155);
    border-radius: var(--rg-radius-xl, 12px);
    width: 280px;
    box-shadow: var(--rg-inset-highlight), var(--rg-shadow-lg, 0 16px 36px rgba(0, 0, 0, 0.65));
    z-index: 2000;
    padding: var(--rg-space-3, 12px);
    display: flex;
    flex-direction: column;
    gap: var(--rg-space-2, 8px);
    animation: fadeInMenu 0.15s ease-out;
  }

  @keyframes fadeInMenu {
    from {
      opacity: 0;
      transform: translateY(-6px);
    }
    to {
      opacity: 1;
      transform: translateY(0);
    }
  }

  .dropdown-user-header {
    padding: 4px 6px;
  }

  .dropdown-user-name {
    font-size: 0.95rem;
    font-weight: 700;
    color: var(--rg-text-primary, #fff);
  }

  .dropdown-user-role-tag {
    font-size: 0.75rem;
    font-family: var(--rg-font-mono, monospace);
    color: var(--rg-accent-cyan, #00f3ff);
    margin-top: 2px;
  }

  .dropdown-divider {
    height: 1px;
    background-color: var(--rg-border-grid, #1f293d);
    margin: 4px 0;
  }

  .dropdown-section {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 2px 4px;
  }

  .dropdown-section-title {
    font-size: 0.75rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.5px;
    color: var(--rg-text-muted, #94a3b8);
  }

  /* Refactoring UI: Radios concéntricos (8px ext - 3px pad = 5px int) */
  .dropdown-toggle-group {
    display: flex;
    gap: 4px;
    background: var(--rg-bg-canvas, rgba(0, 0, 0, 0.4));
    padding: 3px;
    border-radius: var(--rg-radius-lg, 8px);
    border: 1px solid var(--rg-border-panel, #334155);
    box-shadow: var(--rg-inset-well);
  }

  .toggle-btn {
    flex: 1;
    background: transparent;
    border: none;
    color: var(--rg-text-secondary, #cbd5e1);
    font-size: var(--rg-text-xs, 0.75rem);
    font-weight: 600;
    padding: 5px 8px;
    border-radius: var(--rg-radius-concentric, 5px);
    cursor: pointer;
    transition: all 0.15s ease;
    text-align: center;
  }

  .toggle-btn:hover {
    color: var(--rg-text-primary);
    background: var(--rg-surface-hover);
  }

  .toggle-btn--active {
    background: var(--rg-accent-cyan, #00f3ff) !important;
    color: #000 !important;
    font-weight: 700;
  }

  .dropdown-item {
    display: flex;
    align-items: center;
    gap: 10px;
    width: 100%;
    padding: 8px 10px;
    border-radius: 6px;
    border: none;
    background: transparent;
    color: var(--rg-text-primary, #f3f4f6);
    font-size: 0.88rem;
    font-weight: 500;
    cursor: pointer;
    transition:
      background-color 0.15s ease,
      color 0.15s ease;
    text-align: left;
  }

  .dropdown-item:hover {
    background: rgba(0, 243, 255, 0.08);
    color: var(--rg-accent-cyan, #00f3ff);
  }

  .dropdown-item-icon {
    font-size: 1rem;
    width: 20px;
    text-align: center;
  }

  .dropdown-item--logout {
    color: #f87171;
    border: 1px solid rgba(239, 68, 68, 0.3);
    background: rgba(239, 68, 68, 0.06);
    margin-top: 2px;
  }

  .dropdown-item--logout:hover {
    background: rgba(239, 68, 68, 0.18);
    color: #fff;
  }

  .rg-shell-body {
    flex: 1;
    display: flex;
    position: relative;
    min-height: 0;
    overflow: hidden;
  }

  .rg-rail {
    width: 220px;
    flex-shrink: 0;
    height: 100%;
    background: var(--rg-bg-surface);
    border-right: 1px solid var(--rg-border-panel);
    padding: 12px 8px;
    overflow-y: auto;
    overflow-x: hidden;
    overscroll-behavior: contain;
    scrollbar-width: thin;
    scrollbar-color: rgba(148, 163, 184, 0.2) transparent;
    transition:
      width 0.2s ease,
      opacity 0.15s ease,
      padding 0.2s ease;
  }

  .rg-rail--collapsed {
    width: 0 !important;
    min-width: 0 !important;
    padding: 0 !important;
    border-right: none !important;
    overflow: hidden !important;
    opacity: 0;
    pointer-events: none;
  }

  .rg-rail::-webkit-scrollbar {
    width: 4px;
  }

  .rg-rail::-webkit-scrollbar-track {
    background: transparent;
  }

  .rg-rail::-webkit-scrollbar-thumb {
    background: rgba(148, 163, 184, 0.25);
    border-radius: 4px;
  }

  .rail-list {
    list-style: none;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }

  .rail-link {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 8px 12px;
    color: var(--rg-text-secondary);
    text-decoration: none;
    border-radius: 6px;
    font-size: 13px;
    transition: all 0.15s ease;
  }

  .rail-link:hover {
    background: var(--rg-bg-elevated);
    color: var(--rg-text-primary);
  }

  .rail-link--active {
    background: var(--rg-bg-elevated);
    color: var(--rg-accent-cyan);
    font-weight: 600;
    border-left: 3px solid var(--rg-accent-cyan);
  }

  .rail-badge {
    margin-left: auto;
    font-size: 10px;
    font-family: var(--rg-font-mono);
    background: var(--rg-status-warning);
    color: #000000;
    padding: 1px 6px;
    border-radius: 10px;
    font-weight: 700;
  }

  .rg-main {
    position: relative;
    z-index: 1;
    isolation: isolate;
    flex: 1;
    height: 100%;
    min-height: 0;
    min-width: 0;
    padding: 16px 16px 0 16px;
    display: flex;
    flex-direction: column;
    overflow-y: auto;
    overflow-x: hidden;
    overscroll-behavior: contain;
    outline: none;
    scroll-behavior: smooth;
    scrollbar-width: thin;
    scrollbar-color: rgba(0, 240, 255, 0.3) rgba(11, 15, 25, 0.5);
  }

  .rg-main-content {
    flex: 1 0 auto;
  }

  .rg-main::-webkit-scrollbar {
    width: 8px;
    height: 8px;
  }

  .rg-main::-webkit-scrollbar-track {
    background: rgba(11, 15, 25, 0.5);
  }

  .rg-main::-webkit-scrollbar-thumb {
    background: rgba(0, 240, 255, 0.25);
    border-radius: 4px;
  }

  .rg-main::-webkit-scrollbar-thumb:hover {
    background: rgba(0, 240, 255, 0.5);
  }

  /* Barra Móvil Inferior Fija */
  .rg-mobile-bottom-bar {
    position: fixed;
    bottom: 0;
    left: 0;
    right: 0;
    height: 56px;
    background: var(--rg-bg-surface);
    border-top: 1px solid var(--rg-border-panel);
    display: flex;
    justify-content: space-around;
    align-items: center;
    z-index: 900;
  }

  .mobile-touch-item {
    flex: 1;
    height: 44px;
    min-width: 44px;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    color: var(--rg-text-muted);
    text-decoration: none;
    font-size: 10px;
    background: transparent;
    border: none;
    cursor: pointer;
  }

  .mobile-touch-item.router-link-active,
  .mobile-touch-item:hover {
    color: var(--rg-accent-cyan);
  }

  .touch-icon {
    font-size: 18px;
  }

  /* Drawer móvil y tablet */
  @media (max-width: 1023px) {
    .btn-sidebar-toggle {
      display: none;
    }

    .rg-rail {
      position: fixed;
      top: 52px;
      bottom: 0;
      height: auto;
      left: -260px;
      width: 240px;
      z-index: 850;
      transition: left 0.25s ease;
      box-shadow: 4px 0 16px rgba(0, 0, 0, 0.5);
    }

    .rg-rail--open,
    .rg-rail.rg-rail--collapsed.rg-rail--open {
      left: 0;
      width: 240px !important;
      padding: 12px 8px !important;
      border-right: 1px solid var(--rg-border-panel) !important;
      overflow-y: auto !important;
      opacity: 1 !important;
      pointer-events: auto !important;
    }
  }

  @media (max-width: 767px) {
    .rg-header {
      padding: 0 8px;
    }

    .header-left,
    .header-right {
      gap: 6px;
    }

    .rg-rail {
      bottom: 56px;
    }

    .rg-main {
      padding: 12px 10px 72px 10px; /* Espacio para barra inferior */
    }

    .brand-version,
    .header-clock,
    .search-label,
    .search-kbd {
      display: none;
    }

    .btn-search-trigger {
      padding: 6px 8px;
    }

    .user-dropdown-menu {
      width: min(280px, calc(100dvw - 16px));
      right: 0;
    }

    .rg-global-footer {
      margin-bottom: 56px; /* Para no solaparse con mobile bottom bar */
    }
  }

  @media (max-width: 480px) {
    .user-username {
      display: none;
    }

    .user-profile-btn {
      padding: 6px 8px;
      gap: 4px;
    }

    .footer-content {
      flex-wrap: wrap;
      justify-content: center;
      text-align: center;
      padding: 0 8px;
    }
  }

  /* Pie de Página Global Autenticado (Hito 25) */
  .rg-global-footer {
    padding: 8px 16px;
    flex-shrink: 0;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 11px;
    color: var(--rg-text-muted);
    background: var(--rg-bg-surface);
    border-top: 1px solid var(--rg-border-grid);
  }

  .footer-content {
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .footer-link,
  .footer-github-link {
    color: var(--rg-accent-cyan);
    transition: color 0.15s ease;
  }

  .footer-link {
    text-decoration: underline;
    text-underline-offset: 2px;
  }

  .footer-github-link {
    text-decoration: none;
  }

  .footer-link:hover,
  .footer-github-link:hover {
    text-decoration: underline;
  }

  .github-icon {
    display: inline-block;
    vertical-align: middle;
  }
</style>
