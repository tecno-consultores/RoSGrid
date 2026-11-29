/* eslint-disable sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import {
  createRouter,
  createWebHistory,
  type RouteRecordRaw,
  type RouteLocationNormalized,
  type RouteLocationRaw,
} from 'vue-router';
import type { SystemRole, TenantFeatureFlags } from '@/types';
import { useAuthStore } from '@/stores/useAuthStore';
import { useWebFigStore } from '@/stores/useWebFigStore';
import { useInventoryStore } from '@/stores/useInventoryStore';
import { useI18n } from '@/composables/useI18n';
import {
  evaluatePolicyAccess,
  getRoutePolicy,
  type RbacAccessPolicy,
  type RbacActionRule,
} from './rbacPolicy';

const routes: RouteRecordRaw[] = [
  {
    path: '/login',
    name: 'Login',
    component: () => import('@/views/LoginView.vue'),
    meta: {
      requiresAuth: false,
      title: 'Iniciar Sesión — RoSGrid',
      titleKey: 'routes.login',
    },
  },
  {
    path: '/',
    alias: ['/dashboard'],
    name: 'DashboardRoot',
    component: () => import('@/views/DashboardHomeView.vue'),
    meta: {
      requiresAuth: true,
      title: 'Centro de Mando — RoSGrid',
      titleKey: 'routes.dashboard',
    },
  },
  {
    path: '/inventory',
    alias: ['/inventory/routers'],
    name: 'RouterInventory',
    component: () => import('@/views/RouterInventoryView.vue'),
    meta: {
      requiresAuth: true,
      title: 'Inventario de Equipos — RoSGrid',
      titleKey: 'routes.inventory',
    },
  },
  {
    path: '/inventory/cves',
    alias: ['/fleet/cve-matrix'],
    name: 'FleetCveMatrix',
    component: () => import('@/views/FleetCveMatrix.vue'),
    meta: {
      requiresAuth: true,
      title: 'Matriz de Vulnerabilidades CVE — RoSGrid',
      titleKey: 'routes.cve_matrix',
      requiredFeature: 'cve_scanner_enabled',
      requiredAction: 'TOPOLOGY_L2_CVE_SYSLOG_MCP',
    },
  },
  {
    path: '/routers/:routerId/webfig',
    name: 'RouterWebFig',
    component: () => import('@/views/RouterWebFigLayout.vue'),
    meta: {
      requiresAuth: true,
      title: 'Consola WebFig — RoSGrid',
      titleKey: 'routes.webfig',
    },
    children: [
      {
        path: '',
        redirect: (to) => `/routers/${to.params.routerId}/webfig/live`,
      },
      {
        path: 'live',
        name: 'RouterLiveDashboard',
        component: () => import('@/views/RouterLiveDashboardView.vue'),
        meta: {
          requiresAuth: true,
          title: 'Dashboard en Vivo — RoSGrid',
          titleEn: 'Live Dashboard — RoSGrid',
          tabLabel: 'Dashboard en Vivo',
          tabLabelEn: 'Live Dashboard',
          tabIcon: '📊',
        },
      },
      {
        path: 'interfaces',
        name: 'InterfacesAndSfp',
        component: () => import('@/views/InterfacesAndSfpView.vue'),
        meta: {
          requiresAuth: true,
          title: 'Interfaces y SFP DDM — RoSGrid',
          titleEn: 'Interfaces & SFP DDM — RoSGrid',
          tabLabel: 'Interfaces & SFP',
          tabLabelEn: 'Interfaces & SFP',
          tabIcon: '🔌',
        },
      },
      {
        path: 'bridge',
        name: 'BridgeSwitching',
        component: () => import('@/views/BridgeView.vue'),
        meta: {
          requiresAuth: true,
          title: 'Bridge y Switching Capa 2 — RoSGrid',
          titleEn: 'Bridge & Layer 2 Switching — RoSGrid',
          tabLabel: 'Bridge',
          tabLabelEn: 'Bridge',
          tabIcon: '🌉',
        },
      },
      {
        path: 'wireguard',
        name: 'WireGuardVpn',
        component: () => import('@/views/WireGuardVpnView.vue'),
        meta: {
          requiresAuth: true,
          title: 'WireGuard VPN — RoSGrid',
          titleEn: 'WireGuard VPN — RoSGrid',
          tabLabel: 'WireGuard',
          tabLabelEn: 'WireGuard',
          tabIcon: '🛡️',
        },
      },
      {
        path: 'ip',
        name: 'IpAddressesAndDhcp',
        component: () => import('@/views/IpAddressesAndDhcpView.vue'),
        meta: {
          requiresAuth: true,
          title: 'Módulo IP & DHCP — RoSGrid',
          titleEn: 'IP & DHCP Module — RoSGrid',
          tabLabel: 'IP & DHCP',
          tabLabelEn: 'IP & DHCP',
          tabIcon: '🔢',
        },
      },
      {
        path: 'ipv6',
        name: 'Ipv6DualStack',
        component: () => import('@/views/Ipv6DualStackView.vue'),
        meta: {
          requiresAuth: true,
          title: 'Pila Dual IPv6 — RoSGrid',
          titleEn: 'IPv6 Dual-Stack — RoSGrid',
          tabLabel: 'IPv6',
          tabLabelEn: 'IPv6',
          tabIcon: '🌐',
        },
      },
      {
        path: 'firewall',
        name: 'FirewallRules',
        component: () => import('@/views/FirewallRulesView.vue'),
        meta: {
          requiresAuth: true,
          title: 'Reglas de Firewall — RoSGrid',
          titleEn: 'Firewall Rules — RoSGrid',
          tabLabel: 'Firewall',
          tabLabelEn: 'Firewall',
          tabIcon: '🛡️',
        },
      },
      {
        path: 'routing',
        name: 'RoutingBgpOspf',
        component: () => import('@/views/RoutingBgpOspfView.vue'),
        meta: {
          requiresAuth: true,
          title: 'Routing v7 BGP / OSPF — RoSGrid',
          titleEn: 'Routing v7 BGP / OSPF — RoSGrid',
          tabLabel: 'Routing',
          tabLabelEn: 'Routing',
          tabIcon: '🌐',
        },
      },
      {
        path: 'ppp',
        name: 'PppAndQueues',
        component: () => import('@/views/PppAndQueuesView.vue'),
        meta: {
          requiresAuth: true,
          title: 'PPPoE y Colas — RoSGrid',
          titleEn: 'PPPoE & Queues — RoSGrid',
          tabLabel: 'PPP & Colas',
          tabLabelEn: 'PPP & Queues',
          tabIcon: '⚡',
        },
      },
      {
        path: 'tools',
        name: 'LiveToolsDiagnostics',
        component: () => import('@/views/LiveToolsDiagnosticsView.vue'),
        meta: {
          requiresAuth: true,
          title: 'Herramientas y Diagnóstico — RoSGrid',
          titleEn: 'Live Tools & Diagnostics — RoSGrid',
          tabLabel: 'Herramientas',
          tabLabelEn: 'Tools',
          tabIcon: '🛠️',
        },
      },
      {
        path: 'layer2/:rosPath(.*)',
        name: 'DynamicLayer2Resource',
        component: () => import('@/views/DynamicLayer2ResourceView.vue'),
        meta: {
          requiresAuth: true,
          title: 'Recurso Capa 2 — RoSGrid',
          titleEn: 'Layer 2 Resource — RoSGrid',
          tabLabel: 'Capa 2',
          tabLabelEn: 'Layer 2',
          tabIcon: '⚙️',
        },
      },
      {
        path: 'backups',
        name: 'RouterBackupsGitDiff',
        component: () => import('@/views/RscGitDiffViewer.vue'),
        meta: {
          requiresAuth: true,
          title: 'Respaldos y Comparador Diff — RoSGrid',
          titleKey: 'routes.diff_backups',
          tabLabel: 'Respaldos',
          tabLabelEn: 'Backups',
          tabIcon: '💾',
          requiredFeature: 'nightly_backups_enabled',
        },
      },
      {
        path: 'syslog',
        name: 'RouterSyslogLive',
        component: () => import('@/views/RouterSyslogTerminalView.vue'),
        meta: {
          requiresAuth: true,
          title: 'Syslog Live — RoSGrid',
          titleEn: 'Live Syslog — RoSGrid',
          tabLabel: 'Syslog Live',
          tabLabelEn: 'Live Syslog',
          tabIcon: '📜',
        },
      },
    ],
  },
  {
    path: '/approvals',
    alias: ['/operations/approvals'],
    name: 'ApprovalsInbox',
    component: () => import('@/views/ApprovalsInboxView.vue'),
    meta: {
      requiresAuth: true,
      title: 'Bandeja Maker-Checker — RoSGrid',
      titleKey: 'routes.approvals',
      requiredFeature: 'enforce_maker_checker',
      requiredAnyActionRules: [
        { action: 'APPROVE_MAKER_CHECKER', requireWrite: false },
        { action: 'CONFIG_STANDARD_L1', requireWrite: true },
        { action: 'REBOOT_SHUTDOWN', requireWrite: true },
      ],
      actionBypassRoles: ['AUDITOR'],
      allowedRoles: [
        'SUPERADMIN_GLOBAL',
        'TENANT_ADMIN',
        'SUPERVISOR',
        'SUPPORT_L3',
        'SUPPORT_L2',
        'SUPPORT_L1',
        'FIELD_TECH',
        'AUDITOR',
      ],
    },
  },
  {
    path: '/backups',
    name: 'RscGitDiff',
    component: () => import('@/views/RscGitDiffViewer.vue'),
    meta: {
      requiresAuth: true,
      title: 'Respaldos y Comparador Diff — RoSGrid',
      titleKey: 'routes.diff_backups',
      requiredFeature: 'nightly_backups_enabled',
      requiredAction: 'MANUAL_BACKUP_DIFF_GIT',
      allowedRoles: [
        'SUPERADMIN_GLOBAL',
        'TENANT_ADMIN',
        'SUPERVISOR',
        'SUPPORT_L3',
        'SUPPORT_L2',
        'INVENTORY_MANAGER',
        'AUDITOR',
      ],
    },
  },
  {
    path: '/bulk-ops',
    name: 'BulkOperations',
    component: () => import('@/views/BulkOperationsAndUpdatesView.vue'),
    meta: {
      requiresAuth: true,
      title: 'Operaciones Masivas y Actualizaciones — RoSGrid',
      titleKey: 'routes.bulk_ops',
      requiredAction: 'BULK_ACTIONS_UPGRADE_ROS',
      allowedRoles: ['SUPERADMIN_GLOBAL', 'TENANT_ADMIN', 'SUPERVISOR', 'SUPPORT_L3', 'SUPPORT_L2'],
    },
  },
  {
    path: '/noc-wallboard',
    name: 'NocWallboard',
    component: () => import('@/views/NocWallboardView.vue'),
    meta: {
      requiresAuth: true,
      title: 'Wallboard NOC 24/7 — RoSGrid',
      titleKey: 'routes.noc_wallboard',
    },
  },
  {
    path: '/audit-logs',
    alias: ['/audit'],
    name: 'ImmutableAuditLogs',
    component: () => import('@/views/ImmutableAuditLogsView.vue'),
    meta: {
      requiresAuth: true,
      title: 'Consola Forense WORM — RoSGrid',
      titleKey: 'routes.audit_logs',
      allowedRoles: ['SUPERADMIN_GLOBAL', 'TENANT_ADMIN', 'SUPERVISOR', 'AUDITOR'],
      requiredAction: 'AUDIT_LOGS_QUERY',
    },
  },
  {
    path: '/inventory/maintenance-windows',
    name: 'MaintenanceWindows',
    component: () => import('@/views/MaintenanceWindowsView.vue'),
    meta: {
      requiresAuth: true,
      title: 'Ventanas de Mantenimiento — RoSGrid',
      titleKey: 'routes.maintenance_windows',
    },
  },
  {
    path: '/admin/tenants',
    name: 'TenantsManagement',
    component: () => import('@/views/admin/TenantsManagementView.vue'),
    meta: {
      requiresAuth: true,
      title: 'Administración de Empresas — RoSGrid',
      titleKey: 'routes.tenants',
      allowedRoles: ['SUPERADMIN_GLOBAL', 'TENANT_ADMIN'],
    },
  },
  {
    path: '/admin/tenants/:tenantId/modules',
    name: 'TenantModulesStudio',
    component: () => import('@/views/admin/TenantModulesStudioView.vue'),
    meta: {
      requiresAuth: true,
      title: 'Módulos y Capacidades de Red — RoSGrid',
      titleKey: 'routes.tenant_modules',
      allowedRoles: ['SUPERADMIN_GLOBAL', 'TENANT_ADMIN'],
    },
  },
  {
    path: '/users',
    alias: '/admin/users',
    name: 'UsersAndPermissions',
    component: () => import('@/views/UsersAndPermissionsView.vue'),
    meta: {
      requiresAuth: true,
      title: 'Usuarios y Matriz RBAC — RoSGrid',
      titleKey: 'routes.users_rbac',
      requiredAction: 'USER_MANAGEMENT',
      allowedRoles: ['SUPERADMIN_GLOBAL', 'TENANT_ADMIN', 'SUPERVISOR', 'AUDITOR'],
    },
  },
  {
    path: '/sessions',
    alias: ['/admin/active-sessions', '/admin/sessions'],
    name: 'ActiveSessionsKillSwitch',
    component: () => import('@/views/ActiveSessionsKillSwitchView.vue'),
    meta: {
      requiresAuth: true,
      title: 'Sesiones Activas y Kill-Switch — RoSGrid',
      titleKey: 'routes.active_sessions',
      allowedRoles: ['SUPERADMIN_GLOBAL', 'TENANT_ADMIN', 'SUPERVISOR', 'AUDITOR'],
      requiredAction: 'VIEW_ACTIVE_SESSIONS_KILLSWITCH',
    },
  },
  {
    path: '/ipam',
    name: 'IpamManagement',
    component: () => import('@/views/IpamManagementView.vue'),
    meta: {
      requiresAuth: true,
      title: 'IPAM Dual-Stack Universal & Clientes — RoSGrid',
      titleKey: 'routes.ipam',
      requiredAction: 'IPAM_VRFS_PREFIXES_MGMT',
      allowedRoles: [
        'SUPERADMIN_GLOBAL',
        'TENANT_ADMIN',
        'SUPERVISOR',
        'SUPPORT_L3',
        'SUPPORT_L2',
        'SUPPORT_L1',
        'FIELD_TECH',
        'INVENTORY_MANAGER',
        'AUDITOR',
      ],
    },
  },
  {
    path: '/field-ops',
    name: 'FieldTechOperations',
    component: () => import('@/views/FieldTechOperationsView.vue'),
    meta: {
      requiresAuth: true,
      requiredFeature: 'isp_module_enabled',
      title: 'Operaciones de Campo & Toolkit — RoSGrid',
      titleKey: 'routes.field_ops',
      requiredAction: 'FIELD_OPS_OPTICAL_NAP_MGMT',
      allowedRoles: [
        'SUPERADMIN_GLOBAL',
        'TENANT_ADMIN',
        'SUPERVISOR',
        'SUPPORT_L3',
        'SUPPORT_L2',
        'SUPPORT_L1',
        'FIELD_TECH',
        'INVENTORY_MANAGER',
        'AUDITOR',
      ],
    },
  },
  {
    path: '/subscribers/map',
    name: 'SubscribersMap',
    component: () => import('@/views/SubscribersMapView.vue'),
    meta: {
      requiresAuth: true,
      title: 'Mapa de Red & Clientes — RoSGrid',
      titleKey: 'routes.subscribers_map',
      requiredFeature: 'isp_module_enabled',
      requiredAction: 'SUBSCRIBERS_QOS_PROVISIONING',
      allowedRoles: [
        'SUPERADMIN_GLOBAL',
        'TENANT_ADMIN',
        'SUPERVISOR',
        'SUPPORT_L3',
        'SUPPORT_L2',
        'SUPPORT_L1',
        'FIELD_TECH',
        'AUDITOR',
      ],
    },
  },
  {
    path: '/enterprise/compliance',
    alias: ['/compliance', '/fleet/compliance'],
    name: 'EnterpriseCompliance',
    component: () => import('@/views/EnterpriseComplianceView.vue'),
    meta: {
      requiresAuth: true,
      title: 'Gestión de Flota & Cumplimiento Normativo — RoSGrid',
      titleKey: 'routes.enterprise_compliance',
      requiredAnyActions: [
        'ENTERPRISE_CIS_DRIFT_COMPLIANCE',
        'ENTERPRISE_SDWAN_SLA_ROGUEDHCP',
        'TOPOLOGY_L2_CVE_SYSLOG_MCP',
        'AUDIT_LOGS_QUERY',
        'WIFI_CAPSMAN_PROVISIONING',
      ],
    },
  },
  {
    path: '/topology/l2',
    alias: ['/topology', '/network/topology-l2'],
    name: 'L2Topology',
    component: () => import('@/views/L2TopologyView.vue'),
    meta: {
      requiresAuth: true,
      title: 'Topología Física Layer 2 — RoSGrid',
      titleKey: 'routes.l2_topology',
      requiredFeature: 'l2_topology_enabled',
      requiredAction: 'TOPOLOGY_L2_CVE_SYSLOG_MCP',
      allowedRoles: [
        'SUPERADMIN_GLOBAL',
        'TENANT_ADMIN',
        'SUPERVISOR',
        'SUPPORT_L3',
        'SUPPORT_L2',
        'SUPPORT_L1',
        'FIELD_TECH',
        'INVENTORY_MANAGER',
        'AUDITOR',
        'NOC_MONITOR',
      ],
    },
  },
  {
    path: '/:pathMatch(.*)*',
    name: 'NotFoundRedirect',
    redirect: '/',
  },
];

export const router = createRouter({
  history: createWebHistory(),
  routes,
});

function syncWebFigTab(to: RouteLocationNormalized): void {
  if (!to.path.includes('/webfig/') || !to.name) {
    return;
  }
  const webFigStore = useWebFigStore();
  const { currentLocale } = useI18n();
  const routerId = String(to.params.routerId || '');
  const tabId = String(to.name);
  const label =
    currentLocale.value === 'en' && to.meta.tabLabelEn
      ? String(to.meta.tabLabelEn)
      : String(to.meta.tabLabel || to.name);
  const icon = String(to.meta.tabIcon || '📄');
  const isDashboard = tabId === 'RouterLiveDashboard';

  webFigStore.openOrFocusTab({
    tabId,
    routeName: String(to.name),
    label,
    icon,
    params: { routerId },
    closable: !isDashboard,
  });
}

function resolveBaseRouteTitle(to: RouteLocationNormalized): string {
  const { currentLocale, t } = useI18n();
  const leafMeta = to.matched[to.matched.length - 1]?.meta ?? to.meta;
  const hasLeafTitle = Boolean(leafMeta.titleKey || leafMeta.title || leafMeta.titleEn);
  const meta = hasLeafTitle ? leafMeta : to.meta;

  if (meta.titleKey) {
    return `${t(String(meta.titleKey))} — RoSGrid`;
  }
  if (currentLocale.value === 'en' && meta.titleEn) {
    return String(meta.titleEn);
  }
  if (meta.title) {
    return String(meta.title);
  }
  return typeof document !== 'undefined' ? document.title : 'RoSGrid';
}

function updateDocumentTitleWithRouterContext(to: RouteLocationNormalized): void {
  if (typeof document === 'undefined') return;
  const baseTitle = resolveBaseRouteTitle(to);
  const routerIdParam = to.params.routerId ? String(to.params.routerId) : '';
  if (!routerIdParam) {
    document.title = baseTitle;
    return;
  }

  const inventoryStore = useInventoryStore();
  const webFigStore = useWebFigStore();
  const matchedRouter =
    inventoryStore.routers.find((r) => r.id === routerIdParam) ||
    (webFigStore.currentRouter?.id === routerIdParam ? webFigStore.currentRouter : null);

  if (!matchedRouter) {
    document.title = baseTitle;
    return;
  }

  const routerName = matchedRouter.display_name || routerIdParam;
  const routerIp = matchedRouter.ip_address || '';
  const prefix = routerIp ? `[${routerName} · ${routerIp}] ` : `[${routerName}] `;
  document.title = `${prefix}${baseTitle}`;
}

if (typeof window !== 'undefined') {
  window.addEventListener('rosgrid:locale-changed', () => {
    updateDocumentTitleWithRouterContext(router.currentRoute.value);
  });
}

const FORCED_LOGOUT_REASONS = new Set([
  'session_expired',
  'session_revoked',
  'killed_by_admin',
  'SESSION_KILLED',
  'unauthorized',
]);

function shouldClearSessionOnLogin(to: RouteLocationNormalized, isAuthenticated: boolean): boolean {
  return (
    to.path === '/login' &&
    typeof to.query.reason === 'string' &&
    FORCED_LOGOUT_REASONS.has(to.query.reason) &&
    isAuthenticated
  );
}

function resolveMetaRedirect(
  to: RouteLocationNormalized,
  role: SystemRole | null,
  authStore: ReturnType<typeof useAuthStore>,
  fallbackPath: string,
): RouteLocationRaw | null {
  const allowed = to.meta.allowedRoles as SystemRole[] | undefined;
  if (allowed && (!role || !allowed.includes(role))) {
    return { path: fallbackPath };
  }

  const requiredFeature = to.meta.requiredFeature as keyof TenantFeatureFlags | undefined;
  if (requiredFeature && !authStore.isFeatureEnabled(requiredFeature)) {
    return { path: fallbackPath };
  }

  const metaPolicy: RbacAccessPolicy = {
    requiredAction: to.meta.requiredAction as string | undefined,
    requiredAnyActions: to.meta.requiredAnyActions as string[] | undefined,
    requiredAnyActionRules: to.meta.requiredAnyActionRules as RbacActionRule[] | undefined,
    actionBypassRoles: to.meta.actionBypassRoles as SystemRole[] | undefined,
  };
  return evaluatePolicyAccess(metaPolicy, authStore, false) ? null : { path: fallbackPath };
}

function getDefaultLandingPath(role: SystemRole | null): string {
  const isNocOrMissing = !role || role === 'NOC_MONITOR';
  return isNocOrMissing ? '/noc-wallboard' : '/inventory';
}

function resolveRbacRedirect(
  to: RouteLocationNormalized,
  role: SystemRole | null,
  authStore: ReturnType<typeof useAuthStore>,
): RouteLocationRaw | null {
  if (to.meta.requiresAuth === false || !authStore.isAuthenticated) {
    return null;
  }

  const isNocOrMissing = !role || role === 'NOC_MONITOR';
  const isNocL2Topology = role === 'NOC_MONITOR' && to.name === 'L2Topology';
  if (isNocOrMissing && to.path !== '/noc-wallboard' && !isNocL2Topology) {
    return { path: '/noc-wallboard' };
  }

  const fallbackPath = getDefaultLandingPath(role);
  if (to.path === fallbackPath) {
    return null;
  }

  const centralPolicy = to.name ? getRoutePolicy(String(to.name)) : undefined;
  if (centralPolicy) {
    return evaluatePolicyAccess(centralPolicy, authStore, false) ? null : { path: fallbackPath };
  }

  return resolveMetaRedirect(to, role, authStore, fallbackPath);
}

router.beforeEach((to, _from, next) => {
  // 1. Actualización de título para WCAG 2.1 AA, SEO y Contexto de Router Multi-Pestaña (Hito 27.15)
  updateDocumentTitleWithRouterContext(to);

  const authStore = useAuthStore();
  const requiresAuth = to.meta.requiresAuth !== false;

  // 2. Control de autenticación y prevención de bucle infinito en expiración de sesión
  if (shouldClearSessionOnLogin(to, authStore.isAuthenticated)) {
    authStore.clearAuth();
  }

  if (requiresAuth && !authStore.isAuthenticated) {
    return next({ path: '/login', query: { redirect: to.fullPath } });
  }

  const role = authStore.currentRole || authStore.user?.role || null;

  // 2b. Fail-closed para cuentas de servicio MCP-only (nunca operan la UI)
  if (authStore.isAuthenticated && role === 'SERVICE_ACCOUNT') {
    authStore.clearAuth();
    return next({ path: '/login', query: { reason: 'unauthorized' } });
  }

  if (to.path === '/login' && authStore.isAuthenticated) {
    return next({ path: getDefaultLandingPath(role) });
  }

  if (!requiresAuth || !authStore.isAuthenticated) {
    return next();
  }

  // 3–6. Reglas RBAC por rol, allowedRoles, feature flags y POLICY_MATRIX
  const rbacRedirect = resolveRbacRedirect(to, role, authStore);
  if (rbacRedirect) {
    return next(rbacRedirect);
  }

  // 7. Sincronización automática de pestañas de WebFig
  syncWebFigTab(to);

  next();
});
