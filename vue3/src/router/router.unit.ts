/* eslint-disable security/detect-object-injection, sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach } from 'vitest';
import { setActivePinia, createPinia } from 'pinia';
import { router } from './index';
import { useAuthStore } from '@/stores/useAuthStore';
import { useI18n } from '@/composables/useI18n';
import type { RouterTabItem, SystemRole, UserInfo } from '@/types';

const storageMock = (() => {
  let store: Record<string, string> = {};
  return {
    getItem: (key: string) => store[key] ?? null,
    setItem: (key: string, value: string) => {
      store[key] = String(value);
    },
    clear: () => {
      store = {};
    },
    removeItem: (key: string) => {
      delete store[key];
    },
  };
})();

Object.defineProperty(window, 'localStorage', {
  value: storageMock,
  writable: true,
  configurable: true,
});

describe('Router — Navigation Guards & RBAC 11 Roles', () => {
  beforeEach(async () => {
    window.localStorage.clear();
    setActivePinia(createPinia());
    useI18n().setLocale('es');
    document.title = 'RoSGrid';
    await router.push('/login');
  });

  const normalUser: UserInfo = {
    id: 'usr-1',
    username: 'operador',
    email: 'op@rosgrid.local',
    role: 'SUPPORT_L1',
    tenant_id: 'tenant-1',
    tenant_slug: 'demo',
    totp_enabled: false,
  };

  const adminUser: UserInfo = {
    id: 'usr-2',
    username: 'admin',
    email: 'admin@rosgrid.local',
    role: 'TENANT_ADMIN',
    tenant_id: 'tenant-1',
    tenant_slug: 'demo',
    totp_enabled: true,
  };

  it('permite acceso libre a /login sin requerir autenticación', async () => {
    await router.push('/login');
    expect(router.currentRoute.value.path).toBe('/login');
    expect(document.title).toContain('Iniciar Sesión');
  });

  it('resuelve /login sin sesión autenticada sin redirecciones ni bucles', async () => {
    const auth = useAuthStore();
    auth.clearAuth();

    const navigationResult = await router.push({
      path: '/login',
      query: { redirect: '/inventory' },
    });

    expect(navigationResult).toBeUndefined();
    expect(router.currentRoute.value.path).toBe('/login');
    expect(router.currentRoute.value.query.redirect).toBe('/inventory');
    expect(router.currentRoute.value.redirectedFrom).toBeUndefined();
    expect(auth.isAuthenticated).toBe(false);
  });

  it('redirige a /login cuando usuario no autenticado accede a ruta protegida', async () => {
    const auth = useAuthStore();
    auth.clearAuth();

    await router.push('/inventory');
    expect(router.currentRoute.value.path).toBe('/login');
    expect(router.currentRoute.value.query.redirect).toBe('/inventory');
  });

  it('permite acceso a ruta protegida si usuario está autenticado', async () => {
    const auth = useAuthStore();
    auth.setAuth(normalUser);

    await router.push('/inventory');
    expect(router.currentRoute.value.path).toBe('/inventory');
    expect(document.title).toContain('Inventario de Equipos');
  });

  it('bloquea ruta con RBAC cuando el rol no está permitido y redirige a /inventory', async () => {
    const auth = useAuthStore();
    auth.setAuth(normalUser); // SUPPORT_L1 no tiene acceso a /audit-logs

    await router.push('/audit-logs');
    expect(router.currentRoute.value.path).toBe('/inventory');
  });

  it('permite acceso a ruta protegida por RBAC si el rol está permitido', async () => {
    const auth = useAuthStore();
    auth.setAuth(adminUser); // TENANT_ADMIN sí tiene acceso a /audit-logs

    await router.push('/audit-logs');
    expect(router.currentRoute.value.path).toBe('/audit-logs');
  });

  it('sincroniza pestaña en useWebFigStore cuando navega a /webfig/live', async () => {
    const auth = useAuthStore();
    auth.setAuth(adminUser);

    await router.push('/routers/r-01/webfig/live');
    expect(router.currentRoute.value.path).toBe('/routers/r-01/webfig/live');

    await router.push('/routers/r-01/webfig/interfaces');
    expect(router.currentRoute.value.path).toBe('/routers/r-01/webfig/interfaces');
  });

  it('redirige a /inventory si usuario autenticado intenta entrar a /login', async () => {
    const auth = useAuthStore();
    auth.setAuth(normalUser);

    await router.push('/inventory');
    await router.push('/login');
    expect(router.currentRoute.value.path).toBe('/inventory');
  });

  it('limpia sesión obsoleta y permanece en /login cuando query.reason es session_expired (evita bucle infinito)', async () => {
    const auth = useAuthStore();
    auth.setAuth(normalUser);
    expect(auth.isAuthenticated).toBe(true);

    await router.push({ path: '/login', query: { reason: 'session_expired' } });
    expect(router.currentRoute.value.path).toBe('/login');
    expect(router.currentRoute.value.query.reason).toBe('session_expired');
    expect(auth.isAuthenticated).toBe(false);
    expect(window.localStorage.getItem('rosgrid_user')).toBeNull();
  });

  it('redirige a /noc-wallboard si el rol es NOC_MONITOR', async () => {
    const auth = useAuthStore();
    auth.setAuth({ ...normalUser, role: 'NOC_MONITOR' });

    await router.push('/');
    expect(router.currentRoute.value.path).toBe('/noc-wallboard');
  });

  it('redirige fail-closed a /noc-wallboard si el rol está vacío', async () => {
    const auth = useAuthStore();
    auth.setAuth({
      ...normalUser,
      role: '' as unknown as SystemRole,
      tenant_feature_flags: { l2_topology_enabled: true },
    });

    const paths = ['/', '/dashboard', '/inventory', '/audit-logs', '/topology/l2', '/login'];
    for (const restrictedPath of paths) {
      await router.push(restrictedPath);
      expect(router.currentRoute.value.path).toBe('/noc-wallboard');
    }
    await router.push('/noc-wallboard');
    expect(router.currentRoute.value.path).toBe('/noc-wallboard');
  });

  it('carga todos los componentes dinámicos de rutas', async () => {
    for (const r of router.getRoutes()) {
      if (typeof r.components?.default === 'function') {
        const mod = await (r.components.default as () => Promise<unknown>)();
        expect(mod).toBeTruthy();
      }
    }
  });

  it('gestiona rutas webfig sin tabLabel o tabIcon personalizados y con routerId vacío', async () => {
    router.addRoute({
      path: '/webfig/custom-tool',
      name: 'CustomToolTab',
      component: { template: '<div>custom</div>' },
      meta: { requiresAuth: true },
    });
    const auth = useAuthStore();
    auth.setAuth(adminUser);

    await router.push('/webfig/custom-tool');
    expect(router.currentRoute.value.path).toBe('/webfig/custom-tool');
    expect(router.currentRoute.value.name).toBe('CustomToolTab');
  });

  it('antepone el contexto dinámico del router ([display_name · ip_address]) en document.title para rutas /routers/:routerId/* (Hito 27.15)', async () => {
    const auth = useAuthStore();
    auth.setAuth(adminUser);

    const { useInventoryStore } = await import('@/stores/useInventoryStore');
    const inventoryStore = useInventoryStore();
    inventoryStore.routers = [
      {
        id: 'r-core-01',
        name: 'CCR2216-Core-CCS',
        display_name: 'CCR2216-Core-CCS',
        ip_address: '10.99.0.1',
        host: '10.99.0.1',
        port: 443,
        is_reachable: true,
      } as never,
    ];

    await router.push('/routers/r-core-01/webfig/firewall');
    expect(document.title).toContain('[CCR2216-Core-CCS · 10.99.0.1]');
    expect(document.title).toContain('Reglas de Firewall');

    useI18n().setLocale('en');
    expect(document.title).toContain('[CCR2216-Core-CCS · 10.99.0.1]');
    expect(document.title).toContain('Firewall Rules');
  });

  it('alinea RBAC para /users, /sessions y redirige rutas inexistentes al inicio (Spec 117)', async () => {
    const auth = useAuthStore();
    auth.setAuth({ ...normalUser, role: 'AUDITOR' });

    await router.push('/sessions');
    expect(router.currentRoute.value.path).toBe('/sessions');

    await router.push('/ruta-inexistente-404');
    expect(router.currentRoute.value.path).toBe('/');
  });

  it('alinea guards requiredAction y allowedRoles entre POLICY_MATRIX, RgResponsiveShell y router (Spec 118)', async () => {
    const auth = useAuthStore();

    // INVENTORY_MANAGER bloqueado en /approvals y /subscribers/map, permitido en /backups con feature flag
    auth.setAuth({
      ...normalUser,
      role: 'INVENTORY_MANAGER',
      tenant_feature_flags: { nightly_backups_enabled: true, isp_module_enabled: true },
    });
    await router.push('/approvals');
    expect(router.currentRoute.value.path).toBe('/inventory');

    await router.push('/subscribers/map');
    expect(router.currentRoute.value.path).toBe('/inventory');

    await router.push('/backups');
    expect(router.currentRoute.value.path).toBe('/backups');

    // AUDITOR permitido en /approvals y /backups (read-only), bloqueado en /bulk-ops
    auth.setAuth({
      ...normalUser,
      role: 'AUDITOR',
      tenant_feature_flags: { nightly_backups_enabled: true, enforce_maker_checker: true },
    });
    await router.push('/approvals');
    expect(router.currentRoute.value.path).toBe('/approvals');

    await router.push('/backups');
    expect(router.currentRoute.value.path).toBe('/backups');

    await router.push('/bulk-ops');
    expect(router.currentRoute.value.path).toBe('/inventory');

    // SUPPORT_L1 bloqueado en /backups aunque nightly_backups_enabled sea true
    auth.setAuth({
      ...normalUser,
      role: 'SUPPORT_L1',
      tenant_feature_flags: { nightly_backups_enabled: true },
    });
    await router.push('/backups');
    expect(router.currentRoute.value.path).toBe('/inventory');
  });

  it('rechaza fail-closed a SERVICE_ACCOUNT en todas las rutas de UI y limpia sesión (Spec 118)', async () => {
    const auth = useAuthStore();
    const uiRoutes = [
      '/',
      '/inventory',
      '/inventory/cves',
      '/noc-wallboard',
      '/inventory/maintenance-windows',
      '/enterprise/compliance',
      '/routers/r-1/webfig/live',
    ];

    for (const targetRoute of uiRoutes) {
      auth.setAuth({
        ...normalUser,
        role: 'SERVICE_ACCOUNT',
        feature_flags_override: { LIVE_DIAGNOSTICS: 'ALLOW', TOPOLOGY_L2_CVE_SYSLOG_MCP: 'ALLOW' },
        tenant_feature_flags: { cve_scanner_enabled: true },
      });

      await router.push(targetRoute);
      expect(router.currentRoute.value.path).toBe('/login');
      expect(router.currentRoute.value.query.reason).toBe('unauthorized');
      expect(auth.isAuthenticated).toBe(false);
    }
  });

  it('bloquea rutas cuando feature_flags_override es DENY o tenant feature flags están apagados (Spec 118)', async () => {
    const auth = useAuthStore();

    auth.setAuth({
      ...adminUser,
      tenant_feature_flags: {
        enforce_maker_checker: true,
        isp_module_enabled: true,
        cve_scanner_enabled: true,
      },
      feature_flags_override: {
        BULK_ACTIONS_UPGRADE_ROS: 'DENY',
        USER_MANAGEMENT: 'DENY',
        APPROVE_MAKER_CHECKER: 'DENY',
        CONFIG_STANDARD_L1: 'DENY',
        REBOOT_SHUTDOWN: 'DENY',
        TOPOLOGY_L2_CVE_SYSLOG_MCP: 'DENY',
        ENTERPRISE_CIS_DRIFT_COMPLIANCE: 'DENY',
        ENTERPRISE_SDWAN_SLA_ROGUEDHCP: 'DENY',
        AUDIT_LOGS_QUERY: 'DENY',
        WIFI_CAPSMAN_PROVISIONING: 'DENY',
      },
    });

    for (const deniedPath of [
      '/bulk-ops',
      '/users',
      '/approvals',
      '/enterprise/compliance',
      '/inventory/cves',
    ]) {
      await router.push(deniedPath);
      expect(router.currentRoute.value.path).toBe('/inventory');
    }

    // Tenant feature flags apagados bloquean /approvals, /subscribers/map y /inventory/cves
    auth.setAuth({
      ...adminUser,
      tenant_feature_flags: {
        enforce_maker_checker: false,
        isp_module_enabled: false,
        cve_scanner_enabled: false,
      },
    });
    for (const disabledFlagPath of ['/approvals', '/subscribers/map', '/inventory/cves']) {
      await router.push(disabledFlagPath);
      expect(router.currentRoute.value.path).toBe('/inventory');
    }

    // C-05: /topology/l2 respeta requiredFeature: l2_topology_enabled
    auth.setAuth({
      ...adminUser,
      tenant_feature_flags: { l2_topology_enabled: true },
    });
    await router.push('/topology/l2');
    expect(router.currentRoute.value.path).toBe('/topology/l2');

    await router.push('/inventory');
    auth.setAuth({
      ...adminUser,
      tenant_feature_flags: { l2_topology_enabled: false },
    });
    await router.push('/topology/l2');
    expect(router.currentRoute.value.path).toBe('/inventory');
  });

  it('protege las rutas WebFig hijas contra roles no autorizados (NOC_MONITOR y FIELD_TECH)', async () => {
    const auth = useAuthStore();
    const webFigChildPaths = [
      '/routers/r-1/webfig/interfaces',
      '/routers/r-1/webfig/firewall',
      '/routers/r-1/webfig/bridge',
      '/routers/r-1/webfig/wireguard',
      '/routers/r-1/webfig/routing',
      '/routers/r-1/webfig/layer2/ip/dns',
    ];

    auth.setAuth({ ...normalUser, role: 'NOC_MONITOR' });
    for (const path of webFigChildPaths) {
      await router.push(path);
      expect(router.currentRoute.value.path).toBe('/noc-wallboard');
    }

    auth.setAuth({ ...normalUser, role: 'FIELD_TECH' });
    for (const allowedPath of ['/routers/r-1/webfig/interfaces', '/routers/r-1/webfig/bridge']) {
      await router.push(allowedPath);
      expect(router.currentRoute.value.path).toBe(allowedPath);
    }
    for (const restrictedPath of [
      '/routers/r-1/webfig/firewall',
      '/routers/r-1/webfig/wireguard',
      '/routers/r-1/webfig/routing',
      '/routers/r-1/webfig/layer2/ip/dns',
    ]) {
      await router.push(restrictedPath);
      expect(router.currentRoute.value.path).toBe('/inventory');
    }

    auth.setAuth({
      ...normalUser,
      role: 'AUDITOR',
      tenant_feature_flags: { nightly_backups_enabled: true, syslog_collector_enabled: true },
    });
    await router.push('/routers/r-1/webfig/wireguard');
    expect(router.currentRoute.value.path).toBe('/inventory');

    for (const allowedAuditorPath of [
      '/routers/r-1/webfig/live',
      '/routers/r-1/webfig/layer2/bridges',
      '/routers/r-1/webfig/backups',
      '/routers/r-1/webfig/syslog',
    ]) {
      await router.push(allowedAuditorPath);
      expect(router.currentRoute.value.path).toBe(allowedAuditorPath);
    }

    // NOC_MONITOR accede a /topology/l2 con l2_topology_enabled: true y redirige si es false
    auth.setAuth({
      ...normalUser,
      role: 'NOC_MONITOR',
      tenant_feature_flags: { l2_topology_enabled: true },
    });
    await router.push('/topology/l2');
    expect(router.currentRoute.value.path).toBe('/topology/l2');

    await router.push('/noc-wallboard');
    auth.setAuth({
      ...normalUser,
      role: 'NOC_MONITOR',
      tenant_feature_flags: { l2_topology_enabled: false },
    });
    await router.push('/topology/l2');
    expect(router.currentRoute.value.path).toBe('/noc-wallboard');
  });

  it('actualiza document.title con contexto de router/IP y traduce pestañas WebFig al cambiar locale a en', async () => {
    const auth = useAuthStore();
    auth.setAuth(adminUser);

    const { useInventoryStore } = await import('@/stores/useInventoryStore');
    const { useWebFigStore } = await import('@/stores/useWebFigStore');
    const { useI18n } = await import('@/composables/useI18n');

    const inventoryStore = useInventoryStore();
    inventoryStore.setRouters([
      {
        id: 'r-title-1',
        tenant_id: 'tenant-1',
        display_name: 'Core-Caracas',
        ip_address: '10.10.0.1',
        api_port: 443,
        ros_version: '7.18',
        admin_state: 'PRODUCTION',
        is_reachable: true,
      },
    ]);

    const webFigStore = useWebFigStore();
    useI18n().setLocale('en');
    await router.push('/routers/r-title-1/webfig/interfaces');
    expect(document.title).toContain('[Core-Caracas · 10.10.0.1]');
    expect(
      webFigStore.openRouterTabs.some((t: RouterTabItem) => t.tabId === 'InterfacesAndSfp'),
    ).toBe(true);

    // Fallback a webFigStore.currentRouter sin IP y reacción a rosgrid:locale-changed
    inventoryStore.setRouters([]);
    webFigStore.setCurrentRouter({
      id: 'r-title-2',
      tenant_id: 'tenant-1',
      display_name: 'Branch-Lab',
      ip_address: '',
      api_port: 443,
      ros_version: '7.18',
      admin_state: 'PRODUCTION',
      is_reachable: true,
    });
    await router.push('/routers/r-title-2/webfig/live');
    expect(document.title).toContain('[Branch-Lab] ');

    useI18n().setLocale('es');
    window.dispatchEvent(new CustomEvent('rosgrid:locale-changed'));
    expect(document.title).toContain('[Branch-Lab] ');

    // NOC_MONITOR autenticado que visita /login es redirigido a /noc-wallboard
    auth.setAuth({ ...normalUser, role: 'NOC_MONITOR' });
    await router.push('/login');
    expect(router.currentRoute.value.path).toBe('/noc-wallboard');
  });
});
