/* eslint-disable security/detect-object-injection */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { defineStore } from 'pinia';
import { computed, ref, shallowRef, triggerRef } from 'vue';
import type { ApiResponse } from '@/api/httpClient';
import type { MaintenanceWindowItem, RouterItem } from '@/types';
import { registerTenantResetHandler } from './sessionResetRegistry';

interface RawRouterPayload extends Omit<Partial<RouterItem>, 'latitude' | 'longitude'> {
  model_name?: string;
  latitude?: number | string | null;
  longitude?: number | string | null;
}

export const useInventoryStore = defineStore('inventory', () => {
  // shallowRef obligatorio para colecciones masivas de hardware
  const routers = shallowRef<RouterItem[]>([]);
  const maintenanceWindows = shallowRef<MaintenanceWindowItem[]>([]);

  const selectedRouterId = ref<string | null>(null);
  const filterRole = ref<string | null>(null);
  const filterStatus = ref<string | null>(null);
  const searchQuery = ref<string>('');

  const defaultRoles = [
    'CORE',
    'EDGE_BGP',
    'WAN_BALANCER',
    'BRAS_PPPOE',
    'DISTRIBUTION_SWITCH',
    'TOWER_AP',
    'CORPORATE_CPE',
  ];
  const networkRoles = ref<string[]>([...defaultRoles]);
  const customRoles = ref<Array<{ id: string; role_name: string; description?: string }>>([]);

  const selectedRouter = computed<RouterItem | null>(() => {
    if (!selectedRouterId.value) return null;
    return routers.value.find((r) => r.id === selectedRouterId.value) || null;
  });

  const filteredRouters = computed<RouterItem[]>(() => {
    const q = searchQuery.value.trim().toLowerCase();
    const role = filterRole.value;
    const status = filterStatus.value;

    return routers.value.filter((r) => {
      if (role && r.network_role !== role) return false;
      if (status && r.admin_state !== status) return false;
      if (!q) return true;
      return (
        r.display_name.toLowerCase().includes(q) ||
        r.ip_address.toLowerCase().includes(q) ||
        (r.serial_number && r.serial_number.toLowerCase().includes(q)) ||
        (r.ros_identity && r.ros_identity.toLowerCase().includes(q))
      );
    });
  });

  function setRouters(items: RouterItem[]): void {
    routers.value = items;
    triggerRef(routers);
  }

  function updateRouter(updated: RouterItem): void {
    const idx = routers.value.findIndex((r) => r.id === updated.id);
    if (idx !== -1) {
      routers.value[idx] = updated;
      triggerRef(routers);
    }
  }

  function setMaintenanceWindows(items: MaintenanceWindowItem[]): void {
    maintenanceWindows.value = items;
    triggerRef(maintenanceWindows);
  }

  function selectRouter(id: string | null): void {
    selectedRouterId.value = id;
  }

  function clearInventory(): void {
    routers.value = [];
    maintenanceWindows.value = [];
    selectedRouterId.value = null;
    triggerRef(routers);
    triggerRef(maintenanceWindows);
  }

  function resetState(): void {
    clearInventory();
    filterRole.value = null;
    filterStatus.value = null;
    searchQuery.value = '';
    networkRoles.value = [...defaultRoles];
    customRoles.value = [];
  }

  registerTenantResetHandler(resetState);

  async function fetchRouters(refresh: boolean = false): Promise<void> {
    try {
      const { http } = await import('@/api/httpClient');
      const url = refresh ? '/api/v1/inventory/routers?refresh=true' : '/api/v1/inventory/routers';
      const res = await http.get<RawRouterPayload[] | { items: RawRouterPayload[] }>(url);
      const raw = Array.isArray(res.data) ? res.data : res.data?.items || [];
      const items: RouterItem[] = raw.map((item) => {
        const base = item as unknown as RouterItem;
        const rawLat = item.latitude;
        const rawLng = item.longitude;
        return {
          ...base,
          latitude:
            rawLat !== null && rawLat !== undefined && rawLat !== ''
              ? Number(rawLat)
              : undefined,
          longitude:
            rawLng !== null && rawLng !== undefined && rawLng !== ''
              ? Number(rawLng)
              : undefined,
          model: item.model || item.model_name || item.board_name,
          ip_address:
            item.ip_address ||
            (item.api_base_url
              ? item.api_base_url
                  .replace(/^https?:\/\//, '')
                  .split('/')[0]
                  .split(':')[0]
              : ''),
          ros_version: item.ros_version || 'v7',
          is_reachable: Boolean(
            item.is_reachable || item.syslog_active || item.operational_status === 'ONLINE',
          ),
          operational_status:
            item.operational_status ||
            (item.is_reachable || item.syslog_active ? 'ONLINE' : 'OFFLINE'),
          syslog_active: Boolean(item.syslog_active),
          syslog_event_count: Number(item.syslog_event_count || 0),
        };
      });
      setRouters(items);
    } catch (err: unknown) {
      const status = (err as { status?: number } | null)?.status;
      if (status === 401 || status === 403) {
        setRouters([]);
        return;
      }
      // Directiva Anti-Degradación: Preservar estado previo si ya existían routers en memoria
      if (routers.value.length === 0) {
        setRouters([]);
      }
      console.warn('Fallo transitorio al consultar inventario de routers:', err);
    }
  }

  async function syncRouterSyslog(routerId: string): Promise<boolean> {
    try {
      const { http } = await import('@/api/httpClient');
      const res = await http.post<RouterItem>(`/api/v1/inventory/routers/${routerId}/sync-syslog`);
      if (res.data) {
        updateRouter({
          ...res.data,
          syslog_active: true,
        });
      }
      return true;
    } catch {
      return false;
    }
  }

  async function deleteRouter(routerId: string): Promise<ApiResponse<unknown>> {
    const { http } = await import('@/api/httpClient');
    const res = await http.delete(`/api/v1/inventory/routers/${routerId}`);
    if (res.isMakerCheckerIntercepted) return res;
    routers.value = routers.value.filter((r) => r.id !== routerId);
    triggerRef(routers);
    return res;
  }

  async function fetchNetworkRoles(): Promise<void> {
    try {
      const { http } = await import('@/api/httpClient');
      const res = await http.get<{
        roles: string[];
        custom_roles: Array<{ id: string; role_name: string; description?: string }>;
      }>('/api/v1/inventory/network-roles');
      if (res.data?.roles && res.data.roles.length > 0) {
        networkRoles.value = res.data.roles;
        customRoles.value = res.data.custom_roles || [];
      }
    } catch {
      // Si la API falla temporalmente, se mantienen los roles existentes
    }
  }

  async function createCustomRole(roleName: string, description?: string): Promise<void> {
    const { http } = await import('@/api/httpClient');
    await http.post('/api/v1/inventory/network-roles', {
      role_name: roleName,
      description: description || null,
    });
    await fetchNetworkRoles();
  }

  async function deleteCustomRole(roleName: string): Promise<void> {
    const { http } = await import('@/api/httpClient');
    await http.delete(`/api/v1/inventory/network-roles/${encodeURIComponent(roleName)}`);
    await fetchNetworkRoles();
  }

  return {
    routers,
    maintenanceWindows,
    selectedRouterId,
    selectedRouter,
    filterRole,
    filterStatus,
    searchQuery,
    filteredRouters,
    networkRoles,
    customRoles,
    setRouters,
    updateRouter,
    setMaintenanceWindows,
    selectRouter,
    clearInventory,
    resetState,
    fetchRouters,
    syncRouterSyslog,
    deleteRouter,
    fetchNetworkRoles,
    createCustomRole,
    deleteCustomRole,
  };
});
