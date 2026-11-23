/* eslint-disable security/detect-object-injection */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { setActivePinia, createPinia } from 'pinia';
import { useAuthStore } from './useAuthStore';
import { useInventoryStore } from './useInventoryStore';
import { resetTenantStores } from './resetTenantStores';
import { useDiagnosticsCollector } from '@/composables/useDiagnosticsCollector';
import { http } from '@/api/httpClient';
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
});
