/* eslint-disable security/detect-object-injection, sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { setActivePinia, createPinia } from 'pinia';
import { useAuthStore } from './useAuthStore';
import { useInventoryStore } from './useInventoryStore';
import { resetTenantStores } from './resetTenantStores';
import { useDiagnosticsCollector } from '@/composables/useDiagnosticsCollector';
import { http, type ApiResponse } from '@/api/httpClient';
import type { UserInfo } from '@/types';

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

const GLOBAL_TENANT_ID = 'tenant-global';
const USER_STORAGE_KEY = 'rosgrid_user';

describe('useAuthStore — Autenticación Zero-Trust & RBAC', () => {
  beforeEach(() => {
    window.localStorage.clear();
    setActivePinia(createPinia());
  });

  const sampleUser: UserInfo = {
    id: 'usr-001',
    username: 'admin',
    email: 'admin@rosgrid.local',
    tenant_id: GLOBAL_TENANT_ID,
    tenant_slug: 'corp',
    role: 'SUPERADMIN_GLOBAL',
    totp_enabled: true,
  };

  it('inicia en estado no autenticado por defecto', () => {
    const auth = useAuthStore();
    expect(auth.isAuthenticated).toBe(false);
    expect(auth.user).toBeNull();
    expect(auth.currentRole).toBeNull();
    expect(auth.tenantSlug).toBeNull();
  });

  it('asigna sesión con setAuth y calcula permisos correctamente', () => {
    const auth = useAuthStore();
    auth.setAuth(sampleUser, 'sample-csrf-token');

    expect(auth.isAuthenticated).toBe(true);
    expect(auth.user).toEqual(sampleUser);
    expect(auth.currentRole).toBe('SUPERADMIN_GLOBAL');
    expect(auth.tenantSlug).toBe('corp');
    expect(auth.csrfToken).toBe('sample-csrf-token');
    expect(auth.hasCapability('ANY_ACTION')).toBe(true);
  });

  it('evalúa capacidades para roles con privilegios restringidos', () => {
    const auth = useAuthStore();
    auth.setAuth({ ...sampleUser, role: 'AUDITOR' });
    expect(auth.hasCapability('READ_LOGS')).toBe(true);
    expect(auth.hasCapability('EXPORT_REPORTS')).toBe(true);
    expect(auth.hasCapability('WRITE_CONFIG')).toBe(false);

    auth.setAuth({ ...sampleUser, role: 'NOC_MONITOR' });
    expect(auth.hasCapability('READ_DASHBOARD')).toBe(true);
    expect(auth.hasCapability('WRITE_CONFIG')).toBe(false);

    auth.setAuth({ ...sampleUser, role: 'FIELD_TECH' });
    expect(auth.hasCapability('APPLY_CONFIG')).toBe(true);
    expect(auth.hasCapability('ADMIN_DELETE')).toBe(false);

    auth.setAuth({ ...sampleUser, role: 'SERVICE_ACCOUNT' });
    expect(auth.hasCapability('READ_LOGS')).toBe(false);
    expect(auth.hasCapability('APPLY_CONFIG')).toBe(false);
    expect(auth.canUseUserFeature('LIVE_DIAGNOSTICS', false)).toBe(false);

    auth.setAuth({ ...sampleUser, role: 'INVENTORY_MANAGER' });
    expect(auth.hasCapability('INVENTORY_EDIT')).toBe(true);
    expect(auth.hasCapability('ADMIN_DELETE')).toBe(false);

    auth.setAuth({ ...sampleUser, role: 'SUPPORT_L3' });
    expect(auth.hasCapability('APPLY_CONFIG')).toBe(true);
    expect(auth.hasCapability('ADMIN_DELETE')).toBe(false);
  });

  it('limpia estado al invocar clearAuth', () => {
    const auth = useAuthStore();
    auth.setAuth(sampleUser);
    expect(auth.isAuthenticated).toBe(true);

    auth.clearAuth();
    expect(auth.isAuthenticated).toBe(false);
    expect(auth.user).toBeNull();
    expect(auth.currentRole).toBeNull();
    expect(auth.csrfToken).toBeNull();
  });

  it('permite actualizar el CSRF token', () => {
    const auth = useAuthStore();
    auth.setCsrfToken('new-csrf-token');
    expect(auth.csrfToken).toBe('new-csrf-token');
  });

  it('ejecuta forceKillSwitchLogout limpiando la sesión y disparando evento', () => {
    const auth = useAuthStore();
    auth.setAuth(sampleUser);

    const eventSpy = vi.fn();
    window.addEventListener('rosgrid:kill-switch', eventSpy);

    auth.forceKillSwitchLogout('Test Kill');

    expect(auth.isAuthenticated).toBe(false);
    expect(eventSpy).toHaveBeenCalledOnce();

    window.removeEventListener('rosgrid:kill-switch', eventSpy);
  });

  it('evalúa correctamente los feature flags del tenant con isFeatureEnabled', () => {
    const auth = useAuthStore();
    expect(auth.isFeatureEnabled('isp_module_enabled')).toBe(false);

    auth.setAuth({
      ...sampleUser,
      tenant_feature_flags: {
        isp_module_enabled: true,
        nightly_backups_enabled: false,
      },
    });

    expect(auth.isFeatureEnabled('isp_module_enabled')).toBe(true);
    expect(auth.isFeatureEnabled('nightly_backups_enabled')).toBe(false);
    expect(auth.isFeatureEnabled('unknown_flag')).toBe(false);
  });

  it('purga la sesión reactivamente al recibir el evento rosgrid:session-expired', () => {
    const auth = useAuthStore();
    auth.setAuth(sampleUser, 'csrf-tok-123', 'sid-999');
    expect(auth.isAuthenticated).toBe(true);
    expect(auth.sessionId).toBe('sid-999');
    expect(window.localStorage.getItem('rosgrid_user')).toBeTruthy();

    window.dispatchEvent(new CustomEvent('rosgrid:session-expired'));

    expect(auth.isAuthenticated).toBe(false);
    expect(auth.user).toBeNull();
    expect(auth.csrfToken).toBeNull();
    expect(auth.sessionId).toBeNull();
    expect(window.localStorage.getItem('rosgrid_user')).toBeNull();
    expect(window.localStorage.getItem('rosgrid_csrf')).toBeNull();
    expect(window.localStorage.getItem('rosgrid_session_id')).toBeNull();
  });

  it('evalúa ROLE_POLICY_MATRIX en canUseUserFeature para SUPPORT_L1 y respeta feature_flags_override (Hito 28.9)', () => {
    const auth = useAuthStore();
    auth.setAuth({
      ...sampleUser,
      role: 'SUPPORT_L1',
    });

    expect(auth.canUseUserFeature('ENTERPRISE_CIS_DRIFT_COMPLIANCE', false)).toBe(false);
    expect(auth.canUseUserFeature('AUDIT_LOGS_QUERY', false)).toBe(false);
    expect(auth.canUseUserFeature('MANUAL_BACKUP_DIFF_GIT', false)).toBe(false);
    expect(auth.canUseUserFeature('BULK_ACTIONS_UPGRADE_ROS', false)).toBe(false);
    expect(auth.canUseUserFeature('USER_MANAGEMENT', false)).toBe(false);
    expect(auth.canUseUserFeature('WEBFIG_L2_UNIVERSAL', false)).toBe(false);
    expect(auth.canUseUserFeature('ENTERPRISE_SDWAN_SLA_ROGUEDHCP', false)).toBe(true);
    expect(auth.canUseUserFeature('ENTERPRISE_SDWAN_SLA_ROGUEDHCP', true)).toBe(false);
    expect(auth.canUseUserFeature('CONFIG_STANDARD_L1', true)).toBe(true);

    // Con override de usuario
    auth.setAuth({
      ...sampleUser,
      role: 'SUPPORT_L1',
      feature_flags_override: {
        ENTERPRISE_CIS_DRIFT_COMPLIANCE: 'READ_ONLY',
      },
    });
    expect(auth.canUseUserFeature('ENTERPRISE_CIS_DRIFT_COMPLIANCE', false)).toBe(true);
    expect(auth.canUseUserFeature('ENTERPRISE_CIS_DRIFT_COMPLIANCE', true)).toBe(false);
  });

  it('calcula tenantHqCoordinates con fallback a Caracas y soporte de coordenadas personalizadas (Spec 104)', () => {
    const auth = useAuthStore();
    // 1. Por defecto sin features configuradas
    expect(auth.tenantHqCoordinates).toEqual([10.4806, -66.9036]);

    // 2. Con coordenadas configuradas en tenantFeatures
    auth.updateTenantFeatures({
      hq_latitude: 10.2123,
      hq_longitude: -67.9876,
    });
    expect(auth.tenantHqCoordinates).toEqual([10.2123, -67.9876]);

    // 3. Con coordenadas inválidas o [0, 0]
    auth.updateTenantFeatures({
      hq_latitude: 0,
      hq_longitude: 0,
    });
    expect(auth.tenantHqCoordinates).toEqual([10.4806, -66.9036]);
  });

  it('sincroniza csrfToken con rosgrid:csrf-refreshed y resetea stores de tenant en clearAuth, switchTenant y resetTenantStores', async () => {
    const auth = useAuthStore();
    const inventory = useInventoryStore();
    const { uiDiagnosticBuffer, pushDiagnosticEvent } = useDiagnosticsCollector();

    auth.setAuth(sampleUser, 'csrf-1', 'sid-1');
    inventory.setRouters([
      {
        id: 'r-tenant-a',
        tenant_id: GLOBAL_TENANT_ID,
        display_name: 'Router Tenant A',
        ip_address: '10.0.0.1',
        api_port: 443,
        ros_version: '7.16',
        admin_state: 'PRODUCTION',
        is_reachable: true,
      },
    ]);
    pushDiagnosticEvent({ category: 'MANUAL_NOTE', message: 'Diagnostic note' });

    window.dispatchEvent(
      new CustomEvent('rosgrid:csrf-refreshed', { detail: { csrfToken: 'csrf-rotated' } }),
    );
    expect(auth.csrfToken).toBe('csrf-rotated');

    const postSpy = vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      headers: new Headers(),
      data: {
        session_id: 'sid-2',
        csrf_token: 'csrf-tenant-b',
        user: { ...sampleUser, tenant_id: 'tenant-b', tenant_slug: 'tenant-b' },
      },
    });
    const switched = await auth.switchTenant('tenant-b');
    expect(switched).toBe(true);
    expect(inventory.routers).toEqual([]);
    expect(auth.tenantSlug).toBe('tenant-b');
    postSpy.mockRestore();

    inventory.setRouters([
      {
        id: 'r-tenant-b',
        tenant_id: 'tenant-b',
        display_name: 'Router Tenant B',
        ip_address: '10.0.0.2',
        api_port: 443,
        ros_version: '7.16',
        admin_state: 'PRODUCTION',
        is_reachable: true,
      },
    ]);
    resetTenantStores();
    expect(inventory.routers).toEqual([]);
    expect(uiDiagnosticBuffer.value).toEqual([]);

    inventory.setRouters([
      {
        id: 'r-tenant-c',
        tenant_id: 'tenant-b',
        display_name: 'Router Tenant C',
        ip_address: '10.0.0.3',
        api_port: 443,
        ros_version: '7.16',
        admin_state: 'PRODUCTION',
        is_reachable: true,
      },
    ]);
    auth.clearAuth();
    expect(inventory.routers).toEqual([]);
  });

  it('sincroniza logout y cambio de tenant entre pestañas vía StorageEvent (Spec 117)', () => {
    const auth = useAuthStore();
    const inventory = useInventoryStore();

    auth.setAuth(sampleUser, 'csrf-a', 'sid-a');
    inventory.setRouters([
      {
        id: 'r-tab-1',
        tenant_id: GLOBAL_TENANT_ID,
        display_name: 'Router Tab 1',
        ip_address: '10.0.0.10',
        api_port: 443,
        ros_version: '7.16',
        admin_state: 'PRODUCTION',
        is_reachable: true,
      },
    ]);

    // Cambio de tenant en otra pestaña -> limpia stores dependientes del tenant
    const otherTenantId = 'tenant-other';
    const otherTenantUser = { ...sampleUser, tenant_id: otherTenantId, tenant_slug: 'other' };
    window.localStorage.setItem(USER_STORAGE_KEY, JSON.stringify(otherTenantUser));
    window.dispatchEvent(
      new StorageEvent('storage', {
        key: USER_STORAGE_KEY,
        newValue: JSON.stringify(otherTenantUser),
      }),
    );
    expect(auth.user?.tenant_id).toBe(otherTenantId);
    expect(inventory.routers).toEqual([]);

    // Logout en otra pestaña -> limpia usuario, tokens CSRF/sesión y stores
    inventory.setRouters([
      {
        id: 'r-tab-2',
        tenant_id: otherTenantId,
        display_name: 'Router Tab 2',
        ip_address: '10.0.0.11',
        api_port: 443,
        ros_version: '7.16',
        admin_state: 'PRODUCTION',
        is_reachable: true,
      },
    ]);
    window.localStorage.removeItem(USER_STORAGE_KEY);
    window.dispatchEvent(
      new StorageEvent('storage', {
        key: USER_STORAGE_KEY,
        newValue: null,
      }),
    );
    expect(auth.user).toBeNull();
    expect(auth.csrfToken).toBeNull();
    expect(auth.sessionId).toBeNull();
    expect(inventory.routers).toEqual([]);
  });

  it('deniega SERVICE_ACCOUNT en canUseUserFeature y hasCapability incluso con overrides ALLOW (Spec 118)', () => {
    const auth = useAuthStore();
    auth.setAuth({
      ...sampleUser,
      role: 'SERVICE_ACCOUNT',
      feature_flags_override: {
        LIVE_DIAGNOSTICS: 'ALLOW',
        VIEW_OSM_MAP_NOC_CHARTS: 'READ_ONLY',
        CONFIG_STANDARD_L1: 'MAKER_CHECKER',
        READ_DASHBOARD: 'ALLOW',
      },
    });

    expect(auth.canUseUserFeature('LIVE_DIAGNOSTICS', false)).toBe(false);
    expect(auth.canUseUserFeature('VIEW_OSM_MAP_NOC_CHARTS', false)).toBe(false);
    expect(auth.canUseUserFeature('CONFIG_STANDARD_L1', true)).toBe(false);
    expect(auth.hasCapability('READ_DASHBOARD')).toBe(false);
    expect(auth.hasCapability('LIVE_DIAGNOSTICS')).toBe(false);
  });

  it('respeta feature_flags_override en hasCapability para roles humanos no superadmin (Spec 118)', () => {
    const auth = useAuthStore();

    // TENANT_ADMIN con override DENY -> bloqueado; sin override -> permitido
    auth.setAuth({
      ...sampleUser,
      role: 'TENANT_ADMIN',
      feature_flags_override: {
        BULK_ACTIONS_UPGRADE_ROS: 'DENY',
      },
    });
    expect(auth.hasCapability('BULK_ACTIONS_UPGRADE_ROS')).toBe(false);
    expect(auth.hasCapability('USER_MANAGEMENT')).toBe(true);

    // NOC_MONITOR con override ALLOW -> permitido; con DENY -> bloqueado
    auth.setAuth({
      ...sampleUser,
      role: 'NOC_MONITOR',
      feature_flags_override: {
        READ_DASHBOARD: 'DENY',
        WRITE_TOPOLOGY: 'ALLOW',
      },
    });
    expect(auth.hasCapability('READ_DASHBOARD')).toBe(false);
    expect(auth.hasCapability('WRITE_TOPOLOGY')).toBe(true);

    // SUPERADMIN_GLOBAL conserva bypass consistente con canUseUserFeature / Backend
    auth.setAuth({
      ...sampleUser,
      role: 'SUPERADMIN_GLOBAL',
      feature_flags_override: {
        BULK_ACTIONS_UPGRADE_ROS: 'DENY',
      },
    });
    expect(auth.hasCapability('BULK_ACTIONS_UPGRADE_ROS')).toBe(true);
    expect(auth.canUseUserFeature('BULK_ACTIONS_UPGRADE_ROS', false)).toBe(true);
  });

  it('switchTenant cambia el tenant activo, notifica evento y retorna false ante respuesta vacía o error', async () => {
    const auth = useAuthStore();
    auth.setAuth(sampleUser, 'csrf-1', 'sid-1');
    const { http } = await import('@/api/httpClient');
    const switchEventSpy = vi.fn();
    window.addEventListener('rosgrid:tenant-switched', switchEventSpy);

    const switchedUser: UserInfo = {
      ...sampleUser,
      tenant_id: 'tenant-new',
      tenant_slug: 'fibra-sur',
    };

    const postSpy = vi
      .spyOn(http, 'post')
      .mockResolvedValueOnce({
        status: 200,
        headers: new Headers(),
        data: { session_id: 'sid-2', user: switchedUser, csrf_token: 'csrf-2' },
      })
      .mockResolvedValueOnce({
        status: 200,
        headers: new Headers(),
        data: {},
      })
      .mockRejectedValueOnce(new Error('Switch forbidden'));

    expect(await auth.switchTenant('tenant-new')).toBe(true);
    expect(auth.tenantSlug).toBe('fibra-sur');
    expect(switchEventSpy).toHaveBeenCalledOnce();

    expect(await auth.switchTenant('tenant-empty')).toBe(false);
    expect(await auth.switchTenant('tenant-err')).toBe(false);

    window.removeEventListener('rosgrid:tenant-switched', switchEventSpy);
    postSpy.mockRestore();
  });

  it('hidrata estado desde localStorage, tolera JSON corrupto y reacciona a StorageEvent de csrf/session/other', () => {
    window.localStorage.setItem(
      USER_STORAGE_KEY,
      JSON.stringify({
        ...sampleUser,
        features: { isp_module_enabled: false, hq_latitude: 11.1, hq_longitude: -65.2 },
      }),
    );
    window.localStorage.setItem('rosgrid_csrf', 'hydrated-csrf');
    window.localStorage.setItem('rosgrid_session_id', 'hydrated-sid');
    setActivePinia(createPinia());

    const auth = useAuthStore();
    expect(auth.isAuthenticated).toBe(true);
    expect(auth.csrfToken).toBe('hydrated-csrf');
    expect(auth.sessionId).toBe('hydrated-sid');
    expect(auth.isFeatureEnabled('isp_module_enabled')).toBe(false);
    expect(auth.tenantHqCoordinates).toEqual([11.1, -65.2]);

    // StorageEvent para rosgrid_csrf, rosgrid_session_id y clave ignorada
    window.dispatchEvent(new StorageEvent('storage', { key: 'rosgrid_csrf', newValue: 'ev-csrf' }));
    expect(auth.csrfToken).toBe('ev-csrf');

    window.dispatchEvent(
      new StorageEvent('storage', { key: 'rosgrid_session_id', newValue: 'ev-sid' }),
    );
    expect(auth.sessionId).toBe('ev-sid');

    window.dispatchEvent(new StorageEvent('storage', { key: 'unrelated_key', newValue: 'noop' }));
    expect(auth.csrfToken).toBe('ev-csrf');

    // StorageEvent de rosgrid_user en el mismo tenant actualiza role/slug/features sin borrar csrfToken
    const updatedSameTenant = {
      ...sampleUser,
      role: 'SUPERVISOR' as const,
      tenant_slug: 'corp-2',
      features: { isp_module_enabled: true },
    };
    window.localStorage.setItem(USER_STORAGE_KEY, JSON.stringify(updatedSameTenant));
    window.dispatchEvent(
      new StorageEvent('storage', {
        key: USER_STORAGE_KEY,
        newValue: JSON.stringify(updatedSameTenant),
      }),
    );
    expect(auth.currentRole).toBe('SUPERVISOR');
    expect(auth.tenantSlug).toBe('corp-2');
    expect(auth.csrfToken).toBe('ev-csrf');
    expect(auth.isFeatureEnabled('isp_module_enabled')).toBe(true);

    // JSON corrupto en localStorage devuelve user null sin arrojar error
    window.localStorage.setItem(USER_STORAGE_KEY, '{bad-json');
    setActivePinia(createPinia());
    const authCorrupt = useAuthStore();
    expect(authCorrupt.user).toBeNull();
    expect(authCorrupt.csrfToken).toBe('hydrated-csrf');
  });

  it('cubre tenantHqCoordinates bordes, fetchTenantFeatures singleton/error y isFeatureEnabled en 3 capas', async () => {
    const auth = useAuthStore();
    // [0, -66.9] es válido (solo [0, 0] cae en fallback)
    auth.updateTenantFeatures({ hq_latitude: 0, hq_longitude: -66.9 });
    expect(auth.tenantHqCoordinates).toEqual([0, -66.9]);

    auth.updateTenantFeatures({ hq_latitude: 10.5, hq_longitude: Number.NaN });
    expect(auth.tenantHqCoordinates).toEqual([10.4806, -66.9036]);

    // fetchTenantFeatures sin usuario autenticado no llama HTTP
    const getSpy = vi.spyOn(http, 'get');
    await auth.fetchTenantFeatures();
    expect(getSpy).not.toHaveBeenCalled();

    auth.setAuth(sampleUser, 'c1', 's1');
    expect(window.localStorage.getItem('rosgrid_csrf')).toBe('c1');
    expect(window.localStorage.getItem('rosgrid_session_id')).toBe('s1');

    // Dos llamadas concurrentes comparten promesa singleton
    let resolveFeat!: (v: ApiResponse<unknown>) => void;
    getSpy.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveFeat = resolve;
        }),
    );
    const p1 = auth.fetchTenantFeatures();
    const p2 = auth.fetchTenantFeatures();
    expect(getSpy).toHaveBeenCalledTimes(1);
    expect(getSpy).toHaveBeenCalledWith(`/api/v1/tenants/${GLOBAL_TENANT_ID}/features`);
    resolveFeat({
      status: 200,
      headers: new Headers(),
      data: { bgp_looking_glass_enabled: true },
    });
    await Promise.all([p1, p2]);
    expect(auth.isFeatureEnabled('bgp_looking_glass_enabled')).toBe(true);

    // Tras resolver, una nueva invocación vuelve a llamar http.get y tolera errores
    getSpy.mockRejectedValueOnce(new Error('offline'));
    await auth.fetchTenantFeatures();
    expect(getSpy).toHaveBeenCalledTimes(2);
    getSpy.mockRestore();

    // isFeatureEnabled lee user.tenant_feature_flags y user.features si tenantFeatures no tiene la clave
    auth.setAuth({
      ...sampleUser,
      tenant_feature_flags: { sdwan_orchestrator_enabled: true },
      features: { capsman_wifi_enabled: false },
    });
    auth.tenantFeatures = {};
    expect(auth.isFeatureEnabled('sdwan_orchestrator_enabled')).toBe(true);
    expect(auth.isFeatureEnabled('capsman_wifi_enabled')).toBe(false);

    // updateTenantFeatures con usuario autenticado persiste en localStorage
    auth.updateTenantFeatures({ sla_tracker_enabled: true });
    const persisted = JSON.parse(window.localStorage.getItem(USER_STORAGE_KEY) || '{}');
    expect(persisted.tenant_feature_flags?.sla_tracker_enabled).toBe(true);
    expect(persisted.features?.sla_tracker_enabled).toBe(true);
  });

  it('cubre todas las ramas de canUseUserFeature, hasCapability, forceKillSwitchLogout y switchTenant', async () => {
    const auth = useAuthStore();
    expect(auth.canUseUserFeature('LIVE_DIAGNOSTICS')).toBe(false);
    expect(auth.hasCapability('READ_LOGS')).toBe(false);

    // Rol desconocido -> fail-closed
    auth.setAuth({ ...sampleUser, role: 'UNKNOWN_ROLE' as never });
    expect(auth.canUseUserFeature('LIVE_DIAGNOSTICS')).toBe(false);

    // Acción desconocida en matriz -> DENY
    auth.setAuth({ ...sampleUser, role: 'SUPPORT_L2' });
    expect(auth.canUseUserFeature('NON_EXISTENT_ACTION')).toBe(false);

    // Overrides ALLOW, MAKER_CHECKER, DENY y READ_ONLY en ambas funciones
    auth.setAuth({
      ...sampleUser,
      role: 'SUPPORT_L2',
      feature_flags_override: {
        AUDIT_LOGS_QUERY: 'ALLOW',
        USER_MANAGEMENT: 'MAKER_CHECKER',
        LIVE_DIAGNOSTICS: 'DENY',
        TENANT_MANAGEMENT: 'READ_ONLY',
      },
    });
    expect(auth.canUseUserFeature('AUDIT_LOGS_QUERY')).toBe(true);
    expect(auth.canUseUserFeature('USER_MANAGEMENT', true)).toBe(true);
    expect(auth.canUseUserFeature('LIVE_DIAGNOSTICS')).toBe(false);
    expect(auth.canUseUserFeature('TENANT_MANAGEMENT')).toBe(true);
    expect(auth.canUseUserFeature('TENANT_MANAGEMENT', true)).toBe(false);
    expect(auth.hasCapability('USER_MANAGEMENT')).toBe(true);
    expect(auth.hasCapability('TENANT_MANAGEMENT')).toBe(true);

    // Roles específicos en hasCapability
    auth.setAuth({ ...sampleUser, role: 'TENANT_ADMIN' });
    expect(auth.hasCapability('ADMIN_USERS')).toBe(true);

    auth.setAuth({ ...sampleUser, role: 'NOC_MONITOR' });
    expect(auth.hasCapability('READ_ALERTS')).toBe(true);

    auth.setAuth({ ...sampleUser, role: 'INVENTORY_MANAGER' });
    expect(auth.hasCapability('READ_ROUTERS')).toBe(true);
    expect(auth.hasCapability('X_READ_ROUTERS')).toBe(false);

    // forceKillSwitchLogout con razón por defecto y razón personalizada
    const ksEvents: Array<CustomEvent> = [];
    const onKs = (ev: Event) => ksEvents.push(ev as CustomEvent);
    window.addEventListener('rosgrid:kill-switch', onKs);
    auth.forceKillSwitchLogout();
    auth.forceKillSwitchLogout('CUSTOM_KILL');
    expect(ksEvents[0].detail).toEqual({ reason: 'SESSION_KILLED' });
    expect(ksEvents[1].detail).toEqual({ reason: 'CUSTOM_KILL' });
    window.removeEventListener('rosgrid:kill-switch', onKs);

    // switchTenant verifica payload exacto y detail exacto del evento
    const swEvents: Array<CustomEvent> = [];
    const onSw = (ev: Event) => swEvents.push(ev as CustomEvent);
    window.addEventListener('rosgrid:tenant-switched', onSw);
    const postSpy = vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      headers: new Headers(),
      data: {
        session_id: 'sid-sw',
        csrf_token: 'csrf-sw',
        user: { ...sampleUser, tenant_id: 't-sw', tenant_slug: 'slug-sw' },
      },
    });
    expect(await auth.switchTenant('t-sw')).toBe(true);
    expect(postSpy).toHaveBeenCalledWith('/api/v1/auth/switch-tenant', {
      target_tenant_id: 't-sw',
    });
    expect(swEvents[0].detail).toEqual({ tenantId: 't-sw', tenantSlug: 'slug-sw' });
    window.removeEventListener('rosgrid:tenant-switched', onSw);
    postSpy.mockRestore();

    // Verifica 27 claves exactas de tenantFeatures por defecto (Contrato 1)
    expect(Object.keys(auth.tenantFeatures)).toHaveLength(27);
    expect(auth.tenantFeatures).toMatchObject({
      onboarding_completed: false,
      hq_latitude: 10.4806,
      hq_longitude: -66.9036,
    });

    // handleSessionRevoked delega en kill-switch y logout limpia sesión vía backend
    const revokedEvents: Array<CustomEvent> = [];
    const onRevoked = (ev: Event) => revokedEvents.push(ev as CustomEvent);
    window.addEventListener('rosgrid:kill-switch', onRevoked);
    auth.handleSessionRevoked('SESSION_KILLED');
    expect(revokedEvents[0]?.detail).toEqual({ reason: 'SESSION_KILLED' });
    window.removeEventListener('rosgrid:kill-switch', onRevoked);

    const logoutPostSpy = vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      headers: new Headers(),
      data: {},
    });
    await auth.logout();
    expect(logoutPostSpy).toHaveBeenCalledWith(
      '/api/v1/auth/logout',
      {},
      { skipAuthRefresh: true },
    );
    expect(auth.isAuthenticated).toBe(false);
    logoutPostSpy.mockRestore();
  });
});
