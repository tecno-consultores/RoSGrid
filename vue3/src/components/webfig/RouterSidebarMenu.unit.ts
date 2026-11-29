/* eslint-disable sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import RouterSidebarMenu from './RouterSidebarMenu.vue';
import { http } from '@/api/httpClient';
import { useAuthStore } from '@/stores/useAuthStore';
import { useI18n } from '@/composables/useI18n';

const mockPush = vi.fn();
let mockPath = '/routers/r-01/webfig/live';

vi.mock('vue-router', () => ({
  useRoute: () => ({
    path: mockPath,
    params: { routerId: 'r-01' },
  }),
  useRouter: () => ({
    push: mockPush,
  }),
}));

describe('RouterSidebarMenu.vue — Navegación WebFig Capa 1/2 y RBAC', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    mockPush.mockReset();
    mockPath = '/routers/r-01/webfig/live';
    const { setLocale } = useI18n();
    setLocale('es');
  });

  it('carga catálogo Capa 2 por menu_tree, navega a rutas WebFig y emite close-mobile', async () => {
    const getSpy = vi.spyOn(http, 'get').mockResolvedValueOnce({
      status: 200,
      data: {
        menu_tree: [
          {
            group: 'Certificates & Security',
            items: [{ label: 'Certificados SSL', ros_path: 'certificate' }],
          },
        ],
      },
      headers: new Headers(),
    });

    const wrapper = mount(RouterSidebarMenu, {
      props: {
        routerId: 'r-01',
        isOpenMobile: true,
      },
    });
    await flushPromises();

    expect(getSpy).toHaveBeenCalledWith('/api/v1/routers/r-01/webfig/layer2/catalog');
    expect(wrapper.find('.router-sidebar--open-mobile').exists()).toBe(true);
    expect(wrapper.text()).toContain('Certificados SSL');

    const navBtns = wrapper.findAll('.nav-item');
    const wgBtn = navBtns.find((b) => b.text().includes('WireGuard'));
    expect(wgBtn).toBeDefined();
    await wgBtn!.trigger('click');
    expect(mockPush).toHaveBeenCalledWith('/routers/r-01/webfig/wireguard');
    expect(wrapper.emitted('close-mobile')).toHaveLength(1);

    const certBtn = wrapper.findAll('.nav-item').find((b) => b.text().includes('Certificados SSL'));
    expect(certBtn).toBeDefined();
    await certBtn!.trigger('click');
    expect(mockPush).toHaveBeenCalledWith('/routers/r-01/webfig/layer2/certificate');

    await wrapper.find('.btn-close-sidebar').trigger('click');
    expect(wrapper.emitted('close-mobile')).toHaveLength(3);
  });

  it('usa catálogo estático de respaldo si falla la API y oculta Capa 2/Backups sin permisos RBAC', async () => {
    const authStore = useAuthStore();
    authStore.setAuth(
      {
        id: 'u-1',
        username: 'tech-ro',
        email: 'ro@example.com',
        role: 'AUDITOR',
        tenant_id: 't-1',
        tenant_slug: 'tenant-1',
        totp_enabled: false,
        feature_flags_override: {
          MANUAL_BACKUP_DIFF_GIT: 'DENY',
          WEBFIG_L2_UNIVERSAL: 'DENY',
        },
      },
      'csrf-1',
    );

    const getSpy = vi.spyOn(http, 'get').mockRejectedValueOnce(new Error('offline'));
    const wrapperDenied = mount(RouterSidebarMenu, {
      props: { routerId: 'r-01', isOpenMobile: false },
    });
    await flushPromises();
    expect(getSpy).not.toHaveBeenCalled();
    expect(wrapperDenied.text()).not.toContain('MPLS Interfaces');

    // Ahora permitir acceso y probar fallback tras fallo HTTP
    authStore.setAuth(
      {
        id: 'u-2',
        username: 'admin-1',
        email: 'admin@example.com',
        role: 'TENANT_ADMIN',
        tenant_id: 't-1',
        tenant_slug: 'tenant-1',
        totp_enabled: false,
        feature_flags_override: {
          MANUAL_BACKUP_DIFF_GIT: 'ALLOW',
          WEBFIG_L2_UNIVERSAL: 'ALLOW',
        },
      },
      'csrf-2',
    );
    vi.spyOn(http, 'get').mockRejectedValueOnce(new Error('timeout'));
    const wrapperFallback = mount(RouterSidebarMenu, {
      props: { routerId: 'r-02', isOpenMobile: false },
    });
    await flushPromises();
    expect(wrapperFallback.text()).toContain('MPLS Interfaces');
  });

  it('recarga el catálogo L2 al cambiar la prop routerId y oculta L1/L2 a NOC_MONITOR', async () => {
    const getSpy = vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: { menu_tree: [] },
      headers: new Headers(),
    });
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'u-admin',
      username: 'admin',
      email: 'admin@example.com',
      role: 'TENANT_ADMIN',
      tenant_id: 't-1',
      tenant_slug: 'tenant-1',
      totp_enabled: false,
    });

    const wrapper = mount(RouterSidebarMenu, {
      props: { routerId: 'r-10', isOpenMobile: false },
    });
    await flushPromises();
    expect(getSpy).toHaveBeenCalledWith('/api/v1/routers/r-10/webfig/layer2/catalog');

    await wrapper.setProps({ routerId: 'r-20' });
    await flushPromises();
    expect(getSpy).toHaveBeenCalledWith('/api/v1/routers/r-20/webfig/layer2/catalog');

    authStore.setAuth({
      id: 'u-noc',
      username: 'noc',
      email: 'noc@example.com',
      role: 'NOC_MONITOR',
      tenant_id: 't-1',
      tenant_slug: 'tenant-1',
      totp_enabled: false,
    });
    await flushPromises();
    expect(wrapper.findAll('.nav-item').some((b) => b.text().includes('WireGuard'))).toBe(false);
    wrapper.unmount();
  });
});
