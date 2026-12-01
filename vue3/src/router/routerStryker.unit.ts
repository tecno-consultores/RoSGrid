// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach } from 'vitest';
import { setActivePinia, createPinia } from 'pinia';
import { router } from './index';
import { useAuthStore } from '@/stores/useAuthStore';
import { useWebFigStore } from '@/stores/useWebFigStore';
import { useInventoryStore } from '@/stores/useInventoryStore';
import { useI18n } from '@/composables/useI18n';
import type { RouterItem, SystemRole, UserInfo } from '@/types';

const PATH_LOGIN = '/login';
const PATH_INVENTORY = '/inventory';
const PATH_WALLBOARD = '/noc-wallboard';
const PATH_TOPOLOGY = '/topology/l2';
const ROUTE_META_ROLES = 'StrykerMetaRoles';
const ROUTE_META_FEATURE = 'StrykerMetaFeature';
const ROUTE_META_ACTION = 'StrykerMetaAction';
const ROUTE_NO_TITLE = 'StrykerNoTitle';
const ROUTE_TITLE_ONLY = 'StrykerTitleOnly';
const ROUTE_WEBFIG_FALLBACK = 'StrykerWebFigFallback';
const ROUTE_WEBFIG_ANON_PATH = '/webfig/anon-no-name';
const TAB_DASHBOARD = 'RouterLiveDashboard';
const TAB_TOOLS = 'LiveToolsDiagnostics';
const PATH_DYN_ROLES = '/dynamic-meta-roles';
const PATH_DYN_FEAT = '/dynamic-meta-feature';
const PATH_DYN_ACTION = '/dynamic-meta-action';
const PATH_FALLBACK_META = '/webfig/fallback-meta';
const PATH_TITLE_ONLY = '/custom-title-only';
const PATH_NO_TITLE = '/custom-no-title';
const PATH_TOOLS_MISSING = '/routers/r-missing/webfig/tools';
const PATH_BACKUPS = '/backups';
const TITLE_ONLY_ES = 'Solo Título Español';
const TITLE_PRESERVED = 'Titulo Previo Conservado';
const ROLE_SUPERVISOR = 'SUPERVISOR';
const REASON_UNAUTH = 'unauthorized';
const EMPTY_COMPONENT = { template: '<div />' };

const adminUser: UserInfo = {
  id: 'usr-adm',
  username: 'admin_stryker',
  email: 'admin@rosgrid.local',
  role: 'TENANT_ADMIN',
  tenant_id: 't-1',
  tenant_slug: 'demo',
  totp_enabled: true,
  tenant_feature_flags: {
    l2_topology_enabled: true,
    sdwan_orchestrator_enabled: false,
  },
};

function createMemoryStorage(): Storage {
  const store = new Map<string, string>();
  return {
    get length() {
      return store.size;
    },
    clear: () => store.clear(),
    getItem: (key: string) => store.get(key) ?? null,
    key: (idx: number) => Array.from(store.keys()).at(idx) ?? null,
    removeItem: (key: string) => {
      store.delete(key);
    },
    setItem: (key: string, value: string) => {
      store.set(key, String(value));
    },
  };
}

Object.defineProperty(window, 'localStorage', {
  value: createMemoryStorage(),
  writable: true,
  configurable: true,
});

function buildRouterFixture(overrides: Partial<RouterItem> = {}): RouterItem {
  return {
    id: 'r-ctx-1',
    tenant_id: 't-1',
    display_name: 'CCR-Context',
    ip_address: '10.50.0.1',
    api_port: 443,
    ros_version: '7.18',
    admin_state: 'PRODUCTION',
    is_reachable: true,
    ...overrides,
  };
}

describe('router/index.ts — Cobertura Quirúrgica Stryker (Track B)', () => {
  const addedRouteNames: string[] = [];

  beforeEach(async () => {
    globalThis.localStorage?.clear?.();
    setActivePinia(createPinia());
    useI18n().setLocale('es');
    document.title = 'RoSGrid';
    await router.push(PATH_LOGIN);
  });

  afterEach(async () => {
    for (const name of addedRouteNames) {
      if (router.hasRoute(name)) {
        router.removeRoute(name);
      }
    }
    addedRouteNames.length = 0;
    useI18n().setLocale('es');
    await router.push(PATH_LOGIN);
  });

  it('redirige /webfig y sincroniza campos exactos de openRouterTabs', async () => {
    const auth = useAuthStore();
    auth.setAuth(adminUser);
    const webFigStore = useWebFigStore();
    webFigStore.resetState();

    // Redirección padre /webfig -> /webfig/live
    await router.push('/routers/r-77/webfig');
    expect(router.currentRoute.value.path).toBe('/routers/r-77/webfig/live');
    expect(router.currentRoute.value.name).toBe(TAB_DASHBOARD);

    // Dashboard tab conserva DEFAULT_DASHBOARD_TAB existente con closable: false
    const dashTab = webFigStore.openRouterTabs.find((tab) => tab.tabId === TAB_DASHBOARD);
    expect(dashTab).toEqual({
      tabId: TAB_DASHBOARD,
      routeName: TAB_DASHBOARD,
      label: 'Dashboard en Vivo',
      icon: '📊',
      closable: false,
    });
    expect(webFigStore.activeTabId).toBe(TAB_DASHBOARD);

    // Pestaña Tools en español
    await router.push('/routers/r-77/webfig/tools');
    const toolsEs = webFigStore.openRouterTabs.find((tab) => tab.tabId === TAB_TOOLS);
    expect(toolsEs).toEqual({
      tabId: TAB_TOOLS,
      routeName: TAB_TOOLS,
      label: 'Herramientas',
      icon: '🛠️',
      params: { routerId: 'r-77' },
      closable: true,
    });

    // Cerrar y reabrir Tools en inglés verifica tabLabelEn
    webFigStore.closeTab(TAB_TOOLS);
    useI18n().setLocale('en');
    await router.push('/routers/r-88/webfig/tools');
    const toolsEn = webFigStore.openRouterTabs.find((tab) => tab.tabId === TAB_TOOLS);
    expect(toolsEn).toEqual({
      tabId: TAB_TOOLS,
      routeName: TAB_TOOLS,
      label: 'Tools',
      icon: '🛠️',
      params: { routerId: 'r-88' },
      closable: true,
    });

    // Ruta /webfig/ sin tabLabel ni tabIcon ni routerId usa fallbacks exactos
    addedRouteNames.push(ROUTE_WEBFIG_FALLBACK);
    router.addRoute({
      path: PATH_FALLBACK_META,
      name: ROUTE_WEBFIG_FALLBACK,
      component: EMPTY_COMPONENT,
      meta: { requiresAuth: true },
    });
    await router.push(PATH_FALLBACK_META);
    const fbTab = webFigStore.openRouterTabs.find((tab) => tab.tabId === ROUTE_WEBFIG_FALLBACK);
    expect(fbTab).toEqual({
      tabId: ROUTE_WEBFIG_FALLBACK,
      routeName: ROUTE_WEBFIG_FALLBACK,
      label: ROUTE_WEBFIG_FALLBACK,
      icon: '📄',
      params: { routerId: '' },
      closable: true,
    });

    // Ruta /webfig/ sin name no agrega pestaña
    const tabsBeforeAnon = webFigStore.openRouterTabs.length;
    router.addRoute({
      path: ROUTE_WEBFIG_ANON_PATH,
      component: EMPTY_COMPONENT,
      meta: { requiresAuth: true },
    });
    await router.push(ROUTE_WEBFIG_ANON_PATH);
    expect(webFigStore.openRouterTabs).toHaveLength(tabsBeforeAnon);

    // Ruta fuera de /webfig/ no altera pestañas
    await router.push(PATH_INVENTORY);
    expect(webFigStore.openRouterTabs).toHaveLength(tabsBeforeAnon);
  });

  it('resuelve document.title para meta.title, titleEn y currentRouter sin IP', async () => {
    const auth = useAuthStore();
    auth.setAuth(adminUser);
    const inventoryStore = useInventoryStore();
    const webFigStore = useWebFigStore();

    // Ruta con meta.title sin titleEn ni titleKey funciona en ES y EN
    addedRouteNames.push(ROUTE_TITLE_ONLY, ROUTE_NO_TITLE);
    router.addRoute({
      path: PATH_TITLE_ONLY,
      name: ROUTE_TITLE_ONLY,
      component: EMPTY_COMPONENT,
      meta: { requiresAuth: true, title: TITLE_ONLY_ES },
    });
    router.addRoute({
      path: PATH_NO_TITLE,
      name: ROUTE_NO_TITLE,
      component: EMPTY_COMPONENT,
      meta: { requiresAuth: true },
    });

    useI18n().setLocale('en');
    await router.push(PATH_TITLE_ONLY);
    expect(document.title).toBe(TITLE_ONLY_ES);

    // Ruta sin title/titleEn/titleKey conserva document.title previo
    document.title = TITLE_PRESERVED;
    await router.push(PATH_NO_TITLE);
    expect(document.title).toBe(TITLE_PRESERVED);

    // Ruta /webfig/tools con title y titleEn (sin titleKey)
    useI18n().setLocale('es');
    await router.push(PATH_TOOLS_MISSING);
    expect(document.title).toBe('Herramientas y Diagnóstico — RoSGrid');

    useI18n().setLocale('en');
    await router.push(PATH_TOOLS_MISSING);
    expect(document.title).toBe('Live Tools & Diagnostics — RoSGrid');

    // Router encontrado en webFigStore.currentRouter sin ip_address ni display_name usa [routerId]
    inventoryStore.setRouters([]);
    webFigStore.setCurrentRouter(
      buildRouterFixture({ id: 'r-no-ip', display_name: '', ip_address: '' }),
    );
    await router.push('/routers/r-no-ip/webfig/tools');
    expect(document.title).toBe('[r-no-ip] Live Tools & Diagnostics — RoSGrid');

    // Router en inventoryStore con display_name e ip_address antepone [nombre · ip]
    inventoryStore.setRouters([
      buildRouterFixture({ id: 'r-with-ip', display_name: 'Edge-CCS', ip_address: '10.8.8.1' }),
    ]);
    await router.push('/routers/r-with-ip/webfig/tools');
    expect(document.title).toBe('[Edge-CCS · 10.8.8.1] Live Tools & Diagnostics — RoSGrid');
  });

  it('evalúa resolveMetaRedirect en rutas dinámicas fuera de POLICY_MATRIX', async () => {
    const auth = useAuthStore();
    addedRouteNames.push(ROUTE_META_ROLES, ROUTE_META_FEATURE, ROUTE_META_ACTION);

    router.addRoute({
      path: PATH_DYN_ROLES,
      name: ROUTE_META_ROLES,
      component: EMPTY_COMPONENT,
      meta: { requiresAuth: true, allowedRoles: [ROLE_SUPERVISOR] },
    });
    router.addRoute({
      path: PATH_DYN_FEAT,
      name: ROUTE_META_FEATURE,
      component: EMPTY_COMPONENT,
      meta: { requiresAuth: true, requiredFeature: 'sdwan_orchestrator_enabled' },
    });
    router.addRoute({
      path: PATH_DYN_ACTION,
      name: ROUTE_META_ACTION,
      component: EMPTY_COMPONENT,
      meta: { requiresAuth: true, requiredAction: 'AUDIT_LOGS_QUERY' },
    });

    // 1. allowedRoles rechaza TENANT_ADMIN y permite SUPERVISOR
    auth.setAuth(adminUser);
    await router.push(PATH_DYN_ROLES);
    expect(router.currentRoute.value.path).toBe(PATH_INVENTORY);

    auth.setAuth({ ...adminUser, role: ROLE_SUPERVISOR });
    await router.push(PATH_DYN_ROLES);
    expect(router.currentRoute.value.path).toBe(PATH_DYN_ROLES);

    // 2. requiredFeature rechaza cuando flag es false y permite cuando es true
    await router.push(PATH_DYN_FEAT);
    expect(router.currentRoute.value.path).toBe(PATH_INVENTORY);

    auth.setAuth({
      ...adminUser,
      tenant_feature_flags: { sdwan_orchestrator_enabled: true },
    });
    await router.push(PATH_DYN_FEAT);
    expect(router.currentRoute.value.path).toBe(PATH_DYN_FEAT);

    // 3. requiredAction rechaza SUPPORT_L1 y permite AUDITOR
    auth.setAuth({ ...adminUser, role: 'SUPPORT_L1' });
    await router.push(PATH_DYN_ACTION);
    expect(router.currentRoute.value.path).toBe(PATH_INVENTORY);

    auth.setAuth({ ...adminUser, role: 'AUDITOR' });
    await router.push(PATH_DYN_ACTION);
    expect(router.currentRoute.value.path).toBe(PATH_DYN_ACTION);
  });

  it('cubre NOC_MONITOR, SERVICE_ACCOUNT, reasons de logout y query.redirect', async () => {
    const auth = useAuthStore();

    // Usuario sin autenticar hacia /backups redirige a /login?redirect=/backups
    await router.push(PATH_BACKUPS);
    expect(router.currentRoute.value.path).toBe(PATH_LOGIN);
    expect(router.currentRoute.value.query.redirect).toBe(PATH_BACKUPS);

    // Todos los reasons de cierre forzado limpian sesión
    for (const reason of ['session_revoked', 'killed_by_admin', 'SESSION_KILLED', REASON_UNAUTH]) {
      auth.setAuth(adminUser);
      await router.push({ path: PATH_LOGIN, query: { reason } });
      expect(router.currentRoute.value.path).toBe(PATH_LOGIN);
      expect(auth.isAuthenticated).toBe(false);
    }

    // Reason no forzado con sesión activa redirige al landing correspondiente
    auth.setAuth(adminUser);
    await router.push({ path: PATH_LOGIN, query: { reason: 'normal_nav' } });
    expect(router.currentRoute.value.path).toBe(PATH_INVENTORY);

    // Fallback a authStore.user.role (TENANT_ADMIN) cuando currentRole es null
    auth.currentRole = null as unknown as SystemRole;
    await router.push(PATH_WALLBOARD);
    expect(router.currentRoute.value.path).toBe(PATH_INVENTORY);

    // Fallback a null cuando tampoco hay user.role redirige a /noc-wallboard
    auth.user = { ...adminUser, role: undefined as unknown as SystemRole };
    await router.push(PATH_BACKUPS);
    expect(router.currentRoute.value.path).toBe(PATH_WALLBOARD);

    // NOC_MONITOR permitido en L2Topology con flag activo, bloqueado en /inventory
    auth.setAuth({
      ...adminUser,
      role: 'NOC_MONITOR',
      tenant_feature_flags: { l2_topology_enabled: true },
    });
    await router.push(PATH_TOPOLOGY);
    expect(router.currentRoute.value.path).toBe(PATH_TOPOLOGY);

    await router.push(PATH_INVENTORY);
    expect(router.currentRoute.value.path).toBe(PATH_WALLBOARD);

    // SERVICE_ACCOUNT limpia sesión y redirige a /login?reason=unauthorized
    auth.setAuth({ ...adminUser, role: 'SERVICE_ACCOUNT' });
    await router.push(PATH_INVENTORY);
    expect(router.currentRoute.value.path).toBe(PATH_LOGIN);
    expect(router.currentRoute.value.query.reason).toBe(REASON_UNAUTH);
    expect(auth.isAuthenticated).toBe(false);
  });
});
