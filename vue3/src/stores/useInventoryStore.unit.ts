// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { setActivePinia, createPinia } from 'pinia';
import { useInventoryStore } from './useInventoryStore';
import type { RouterItem, MaintenanceWindowItem } from '@/types';

describe('useInventoryStore — Inventario Flota MikroTik (shallowRef)', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  const sampleRouters: RouterItem[] = [
    {
      id: 'r-01',
      tenant_id: 'tenant-1',
      display_name: 'CCR2004-Edge-Core',
      ros_identity: 'Edge-Core-1',
      ip_address: '10.0.0.1',
      api_port: 8728,
      ros_version: '7.15.2',
      model: 'CCR2004-16G-2S+',
      serial_number: 'SN12345CCR',
      network_role: 'CORE',
      admin_state: 'PRODUCTION',
      is_reachable: true,
      last_seen_at: new Date().toISOString(),
    },
    {
      id: 'r-02',
      tenant_id: 'tenant-1',
      display_name: 'RB5009-Tower-North',
      ros_identity: 'Tower-North',
      ip_address: '10.0.1.1',
      api_port: 8728,
      ros_version: '7.14.3',
      model: 'RB5009UG+S+IN',
      network_role: 'TOWER',
      admin_state: 'MAINTENANCE',
      is_reachable: true,
      last_seen_at: new Date().toISOString(),
    },
    {
      id: 'r-03',
      tenant_id: 'tenant-1',
      display_name: 'hAP-ax3-Branch-West',
      ros_identity: 'Branch-West',
      ip_address: '192.168.10.1',
      api_port: 8728,
      ros_version: '7.12.1',
      model: 'hAP ax3',
      network_role: 'BRANCH',
      admin_state: 'DECOMMISSIONED',
      is_reachable: false,
      last_seen_at: new Date().toISOString(),
    },
  ];

  it('inicia con colección vacía y sin selección', () => {
    const store = useInventoryStore();
    expect(store.routers).toEqual([]);
    expect(store.selectedRouter).toBeNull();
  });

  it('asigna routers masivos usando shallowRef y filtra por búsqueda', () => {
    const store = useInventoryStore();
    store.setRouters(sampleRouters);

    expect(store.routers.length).toBe(3);
    expect(store.filteredRouters.length).toBe(3);

    store.searchQuery = 'RB5009';
    expect(store.filteredRouters.length).toBe(1);
    expect(store.filteredRouters[0].display_name).toBe('RB5009-Tower-North');

    // Búsqueda por serial_number y ros_identity
    store.searchQuery = 'SN12345CCR';
    expect(store.filteredRouters.length).toBe(1);
    store.searchQuery = 'Edge-Core-1';
    expect(store.filteredRouters.length).toBe(1);

    store.searchQuery = '';
    store.filterRole = 'CORE';
    expect(store.filteredRouters.length).toBe(1);

    store.filterRole = null;
    store.filterStatus = 'MAINTENANCE';
    expect(store.filteredRouters.length).toBe(1);
    expect(store.filteredRouters[0].id).toBe('r-02');
  });

  it('selecciona router y actualiza sus datos en la lista', () => {
    const store = useInventoryStore();
    store.setRouters(sampleRouters);

    store.selectRouter('r-01');
    expect(store.selectedRouter?.display_name).toBe('CCR2004-Edge-Core');

    const updated = { ...sampleRouters[0], display_name: 'CCR2004-Core-Renamed' };
    store.updateRouter(updated);

    expect(store.selectedRouter?.display_name).toBe('CCR2004-Core-Renamed');

    // Seleccionar ID inexistente para probar fallback a null
    store.selectRouter('r-inexistente');
    expect(store.selectedRouter).toBeNull();
  });

  it('administra ventanas de mantenimiento y carga routers vía fetchRouters', async () => {
    const store = useInventoryStore();
    const mw: MaintenanceWindowItem[] = [
      {
        id: 'mw-1',
        tenant_id: 'tenant-1',
        title: 'Upgrade RouterOS v7.16',
        reason: 'Security patch',
        starts_at: new Date().toISOString(),
        ends_at: new Date(Date.now() + 3600000).toISOString(),
        suppress_alerts: true,
        is_cancelled: false,
      },
    ];

    store.setMaintenanceWindows(mw);
    expect(store.maintenanceWindows.length).toBe(1);
    expect(store.maintenanceWindows[0].title).toBe('Upgrade RouterOS v7.16');

    // Probar fetchRouters exitoso
    const { http } = await import('@/api/httpClient');
    const getSpy = vi.spyOn(http, 'get').mockResolvedValueOnce({
      status: 200,
      data: { items: sampleRouters },
      headers: new Headers(),
    });

    await store.fetchRouters();
    expect(store.routers.length).toBe(3);
    getSpy.mockRestore();

    // Probar fetchRouters en fallo (sin mocks, inventario vacío)
    store.clearInventory();
    const failSpy = vi.spyOn(http, 'get').mockRejectedValueOnce(new Error('Network error'));
    await store.fetchRouters();
    expect(store.routers.length).toBe(0);
    failSpy.mockRestore();

    store.clearInventory();
    expect(store.routers).toEqual([]);
    expect(store.maintenanceWindows).toEqual([]);
    expect(store.selectedRouterId).toBeNull();
  });

  it('consolida is_reachable a true cuando syslog_active es true u operational_status es ONLINE', async () => {
    const store = useInventoryStore();
    const { http } = await import('@/api/httpClient');
    const mockData = [
      {
        id: 'r-syslog-only',
        tenant_id: 'tenant-1',
        display_name: 'CCR2004-Syslog-Only',
        is_reachable: false,
        syslog_active: true,
        operational_status: 'ONLINE',
      },
      {
        id: 'r-fully-offline',
        tenant_id: 'tenant-1',
        display_name: 'RB-Dead',
        is_reachable: false,
        syslog_active: false,
        operational_status: 'OFFLINE',
      },
    ];
    const getSpy = vi.spyOn(http, 'get').mockResolvedValueOnce({
      status: 200,
      data: mockData,
      headers: new Headers(),
    });

    await store.fetchRouters(true);
    expect(store.routers.length).toBe(2);
    expect(store.routers[0].is_reachable).toBe(true);
    expect(store.routers[0].operational_status).toBe('ONLINE');
    expect(store.routers[1].is_reachable).toBe(false);
    expect(store.routers[1].operational_status).toBe('OFFLINE');
    getSpy.mockRestore();
  });

  it('limpia routers ante 401/403 en fetchRouters, respeta Maker-Checker en deleteRouter y soporta resetState', async () => {
    const store = useInventoryStore();
    store.setRouters(sampleRouters);
    const { http, ApiError } = await import('@/api/httpClient');

    const getSpy = vi
      .spyOn(http, 'get')
      .mockRejectedValueOnce(new ApiError(403, 'Forbidden', { detail: 'No autorizado' }));
    await store.fetchRouters();
    expect(store.routers).toEqual([]);
    getSpy.mockRestore();

    store.setRouters(sampleRouters);
    const delSpy = vi
      .spyOn(http, 'delete')
      .mockResolvedValueOnce({
        status: 202,
        headers: new Headers(),
        data: { status: 'INTERCEPTED_FOR_APPROVAL' },
        isMakerCheckerIntercepted: true,
      })
      .mockResolvedValueOnce({
        status: 204,
        headers: new Headers(),
        data: undefined,
        isMakerCheckerIntercepted: false,
      });

    const intercepted = await store.deleteRouter('r-01');
    expect(intercepted.isMakerCheckerIntercepted).toBe(true);
    expect(store.routers.some((r) => r.id === 'r-01')).toBe(true);

    await store.deleteRouter('r-01');
    expect(store.routers.some((r) => r.id === 'r-01')).toBe(false);
    delSpy.mockRestore();

    store.searchQuery = 'RB5009';
    store.filterRole = 'CORE';
    store.resetState();
    expect(store.routers).toEqual([]);
    expect(store.searchQuery).toBe('');
    expect(store.filterRole).toBeNull();
  });

  it('consulta roles de red y crea/elimina roles personalizados sincronizando el catálogo', async () => {
    const store = useInventoryStore();
    const { http } = await import('@/api/httpClient');

    const getSpy = vi
      .spyOn(http, 'get')
      .mockResolvedValueOnce({
        status: 200,
        headers: new Headers(),
        data: {
          roles: ['CORE', 'BNG', 'OLT_MGMT'],
          custom_roles: [{ id: 'cr-1', role_name: 'OLT_MGMT', description: 'OLT GPON' }],
        },
      })
      .mockRejectedValueOnce(new Error('network error'))
      .mockResolvedValueOnce({
        status: 200,
        headers: new Headers(),
        data: {
          roles: ['CORE', 'EDGE'],
          custom_roles: [{ id: 'cr-2', role_name: 'EDGE', description: 'Borde BGP' }],
        },
      })
      .mockResolvedValueOnce({
        status: 200,
        headers: new Headers(),
        data: { roles: ['CORE'], custom_roles: [] },
      });

    const postSpy = vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 201,
      headers: new Headers(),
      data: { id: 'cr-2', role_name: 'EDGE' },
    });
    const delSpy = vi.spyOn(http, 'delete').mockResolvedValueOnce({
      status: 204,
      headers: new Headers(),
      data: undefined,
    });

    await store.fetchNetworkRoles();
    expect(store.networkRoles).toEqual(['CORE', 'BNG', 'OLT_MGMT']);
    expect(store.customRoles).toHaveLength(1);

    // Fallback mantiene roles actuales si la red falla
    await store.fetchNetworkRoles();
    expect(store.networkRoles).toEqual(['CORE', 'BNG', 'OLT_MGMT']);

    await store.createCustomRole('EDGE', 'Borde BGP');
    expect(postSpy).toHaveBeenCalledWith('/api/v1/inventory/network-roles', {
      role_name: 'EDGE',
      description: 'Borde BGP',
    });
    expect(store.networkRoles).toEqual(['CORE', 'EDGE']);

    await store.deleteCustomRole('EDGE');
    expect(delSpy).toHaveBeenCalledWith('/api/v1/inventory/network-roles/EDGE');
    expect(store.networkRoles).toEqual(['CORE']);

    getSpy.mockRestore();
    postSpy.mockRestore();
    delSpy.mockRestore();
  });
});
