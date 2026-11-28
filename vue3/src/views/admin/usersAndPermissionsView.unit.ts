/* eslint-disable sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { setActivePinia, createPinia } from 'pinia';
import UsersAndPermissionsView from '../UsersAndPermissionsView.vue';
import { useAuthStore } from '@/stores/useAuthStore';
import { http } from '@/api/httpClient';

describe('UsersAndPermissionsView.vue — Gestión de 11 Roles y Matriz RBAC', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    vi.useFakeTimers();
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'admin-1',
      username: 'root_admin',
      email: 'root@rosgrid.local',
      tenant_id: 't-corp',
      tenant_slug: 'corp',
      role: 'SUPERADMIN_GLOBAL',
      totp_enabled: true,
    });
    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: [
        {
          id: 'u-01',
          username: 'admin.norte',
          email: 'admin@isp-norte.net',
          full_name: 'Carlos Mendoza',
          role: 'TENANT_ADMIN',
          totp_enabled: true,
          is_active: true,
          has_all_routers_access: true,
          created_at: new Date().toISOString(),
        },
        {
          id: 'u-02',
          username: 'tech.valencia',
          email: 'valencia@isp-norte.net',
          full_name: 'Soporte Nivel 2 Valencia',
          role: 'SUPPORT_L2',
          totp_enabled: true,
          is_active: true,
          has_all_routers_access: false,
          assigned_router_ids: ['r-01', 'r-02'],
          created_at: new Date().toISOString(),
        },
      ],
      headers: new Headers(),
    });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('monta la vista, carga usuarios desde API y filtra por búsqueda, rol y estado', async () => {
    vi.spyOn(http, 'get').mockResolvedValueOnce({
      status: 200,
      data: {
        items: [
          {
            id: 'u-10',
            username: 'carlos.m',
            email: 'carlos@isp.net',
            full_name: 'Carlos Mendoza',
            role: 'TENANT_ADMIN',
            totp_enabled: true,
            is_active: true,
            has_all_routers_access: true,
          },
          {
            id: 'u-11',
            username: 'inactivo.user',
            email: 'inactivo@isp.net',
            role: 'SUPPORT_L1',
            totp_enabled: false,
            is_active: false,
            has_all_routers_access: false,
          },
        ],
      },
      headers: new Headers(),
    });

    const wrapper = mount(UsersAndPermissionsView, {
      global: {
        stubs: {
          RgStepUp2FAModal: true,
          UserRouterMatrixModal: true,
          RbacRoleMatrixPanel: true,
          RgUserProfileFlagsModal: true,
        },
      },
    });

    await flushPromises();

    expect(wrapper.find('h1').text()).toContain('Gestión de Usuarios y Roles RBAC');
    expect(wrapper.find('.rg-table').exists()).toBe(true);

    // Filtrar por rol
    const roleSelect = wrapper.find('#filter-role');
    await roleSelect.setValue('TENANT_ADMIN');
    expect(wrapper.findAll('tbody tr').length).toBeGreaterThan(0);

    // Filtrar por estado
    const statusSelect = wrapper.find('#filter-status');
    await statusSelect.setValue('ACTIVE');
    await statusSelect.setValue('INACTIVE');
    await statusSelect.setValue('ALL');

    // Filtrar por texto (full_name, username, email)
    const searchInput = wrapper.find('#filter-search');
    await searchInput.setValue('Carlos');
    expect(wrapper.findAll('tbody tr').length).toBeGreaterThan(0);

    await searchInput.setValue('carlos.m');
    expect(wrapper.findAll('tbody tr').length).toBeGreaterThan(0);

    await searchInput.setValue('carlos@isp.net');
    expect(wrapper.findAll('tbody tr').length).toBeGreaterThan(0);

    // Búsqueda sin coincidencia
    await searchInput.setValue('no_coincide_xyz_999');
    expect(wrapper.find('.cell-empty').exists()).toBe(true);

    await searchInput.setValue('');
  });

  it('permite abrir modal de creación de operador, manejar error y crearlo exitosamente', async () => {
    const wrapper = mount(UsersAndPermissionsView, {
      global: {
        stubs: {
          RgStepUp2FAModal: true,
          UserRouterMatrixModal: true,
          RbacRoleMatrixPanel: true,
          RgUserProfileFlagsModal: true,
        },
      },
    });

    await flushPromises();

    // Abrir y cerrar modal con botón X
    await wrapper.find('.btn-create').trigger('click');
    expect(wrapper.find('.rg-modal').exists()).toBe(true);

    await wrapper.find('.btn-close').trigger('click');
    expect(wrapper.find('.rg-modal').exists()).toBe(false);

    // Reabrir y cerrar vía backdrop
    await wrapper.find('.btn-create').trigger('click');
    expect(wrapper.find('.rg-modal-backdrop').exists()).toBe(true);
    await wrapper.find('.rg-modal-backdrop').trigger('click');
    expect(wrapper.find('.rg-modal-backdrop').exists()).toBe(false);

    // Reabrir y simular error con detail
    await wrapper.find('.btn-create').trigger('click');
    vi.spyOn(http, 'post').mockRejectedValueOnce({
      detail: 'Nombre de usuario ya existe',
    });

    await wrapper.find('#u-username').setValue('tech_dup');
    await wrapper.find('#u-email').setValue('dup@isp.net');
    await wrapper.find('#u-fullname').setValue('Tech Duplicado');
    await wrapper.find('#u-password').setValue('SecretPass2026!@#');
    await wrapper.find('#u-role').setValue('FIELD_TECH');
    await wrapper.find('.modal-form').trigger('submit');
    await flushPromises();

    expect(wrapper.find('.banner--error').text()).toContain('Nombre de usuario ya existe');

    // Simular error genérico sin detail ni message
    vi.spyOn(http, 'post').mockRejectedValueOnce({});
    await wrapper.find('.modal-form').trigger('submit');
    await flushPromises();
    expect(wrapper.find('.banner--error').text()).toContain('Error al crear el operador.');

    // Ahora crear con éxito usando fallback
    vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 201,
      data: {},
      headers: new Headers(),
    });

    await wrapper.find('#u-username').setValue('tech_nuevo');
    await wrapper.find('#u-email').setValue('nuevo@isp.net');
    await wrapper.find('#u-cidr').setValue('10.10.50.0/24, 192.168.1.0/24');
    const allRoutersChk = wrapper.find('.checkbox-label input[type="checkbox"]');
    if (allRoutersChk.exists()) {
      await allRoutersChk.setValue(true);
    }
    await wrapper.find('.modal-form').trigger('submit');
    await flushPromises();

    expect(wrapper.find('.banner--success').text()).toContain('creado exitosamente');
  });

  it('valida minlength=15 y complejidad STIG antes de enviar POST en creación de operador (M1-E5)', async () => {
    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: [],
      headers: new Headers(),
    });
    const postSpy = vi.spyOn(http, 'post');
    const wrapper = mount(UsersAndPermissionsView, {
      global: {
        stubs: {
          RbacRoleMatrixPanel: true,
          UserRouterMatrixModal: true,
          ActiveSessionsKillSwitchView: true,
        },
      },
    });
    await flushPromises();

    await wrapper.find('.btn-create').trigger('click');
    expect(wrapper.find('#u-password').attributes('minlength')).toBe('15');

    await wrapper.find('#u-username').setValue('op_weak');
    await wrapper.find('#u-email').setValue('op@isp.net');
    await wrapper.find('#u-fullname').setValue('Operador Debil');
    await wrapper.find('#u-password').setValue('WeakPass123!');
    await wrapper.find('.modal-form').trigger('submit');
    await flushPromises();

    expect(postSpy).not.toHaveBeenCalled();
    expect(wrapper.find('.banner--error').text()).toContain('15 caracteres');
  });

  it('abre modales auxiliares y procesa reset 2FA con Step-Up', async () => {
    const wrapper = mount(UsersAndPermissionsView, {
      global: {
        stubs: {
          RgStepUp2FAModal: false,
          UserRouterMatrixModal: true,
          RbacRoleMatrixPanel: true,
        },
      },
    });

    await flushPromises();

    // Abrir modal de matriz y cerrarlo
    const matrixBtn = wrapper.find('.btn-matrix');
    if (matrixBtn.exists()) {
      await matrixBtn.trigger('click');
      const matrixModal = wrapper.findComponent({ name: 'UserRouterMatrixModal' });
      if (matrixModal.exists()) {
        matrixModal.vm.$emit('close');
      }
    }

    // Reset 2FA
    const resetBtn = wrapper.find('.btn-reset-2fa');
    if (resetBtn.exists()) {
      await resetBtn.trigger('click');

      // Error en reset-2fa
      vi.spyOn(http, 'post').mockRejectedValueOnce({
        message: 'Código TOTP incorrecto',
      });

      const modal = wrapper.findComponent({ name: 'RgStepUp2FAModal' });
      if (modal.exists()) {
        modal.vm.$emit('submit-totp', '000000');
        await flushPromises();
        expect(wrapper.find('.banner--error').text()).toContain('Código TOTP incorrecto');

        // Error genérico sin message ni detail
        vi.spyOn(http, 'post').mockRejectedValueOnce({});
        modal.vm.$emit('submit-totp', '000000');
        await flushPromises();
        expect(wrapper.find('.banner--error').text()).toContain(
          'Error al reiniciar 2FA con Step-Up.',
        );

        // Éxito en reset-2fa hacia otro operador (envía admin_totp_code + skipAuthRefresh)
        const resetPostSpy = vi.spyOn(http, 'post').mockResolvedValueOnce({
          status: 200,
          data: { success: true },
          headers: new Headers(),
        });

        modal.vm.$emit('submit-totp', '123456');
        await flushPromises();
        expect(resetPostSpy).toHaveBeenCalledWith(
          '/api/v1/users/u-01/reset-2fa',
          { admin_totp_code: '123456' },
          { skipAuthRefresh: true },
        );
        expect(wrapper.find('.banner--success').text()).toContain('2FA reiniciado con éxito');

        // Auto-reset 2FA cuando el objetivo coincide con authStore.user.id (envía totp_code)
        const authStore = useAuthStore();
        authStore.user = {
          id: 'u-01',
          username: 'admin1',
          email: 'admin1@rosgrid.local',
          role: 'TENANT_ADMIN',
          tenant_id: 't-1',
          tenant_slug: 'corp',
          totp_enabled: true,
        };
        const selfResetSpy = vi.spyOn(http, 'post').mockResolvedValueOnce({
          status: 200,
          data: { success: true },
          headers: new Headers(),
        });
        modal.vm.$emit('submit-totp', '654321');
        await flushPromises();
        expect(selfResetSpy).toHaveBeenCalledWith(
          '/api/v1/users/u-01/reset-2fa',
          { totp_code: '654321' },
          { skipAuthRefresh: true },
        );

        // Avanzar timers para limpiar mensaje de éxito
        vi.advanceTimersByTime(5000);
        await flushPromises();
        expect(wrapper.find('.banner--success').exists()).toBe(false);

        modal.vm.$emit('close');
      }
    }
  });

  it('conmuta entre pestañas de usuarios y roles RBAC, y muestra descripciones de roles en modal', async () => {
    const wrapper = mount(UsersAndPermissionsView, {
      global: {
        stubs: {
          RgStepUp2FAModal: true,
          UserRouterMatrixModal: true,
          RbacRoleMatrixPanel: true,
          RgUserProfileFlagsModal: true,
        },
      },
    });

    await flushPromises();

    // Comprobar existencia de pestañas
    const tabUsers = wrapper.find('#tab-users');
    const tabRoles = wrapper.find('#tab-roles');
    expect(tabUsers.exists()).toBe(true);
    expect(tabRoles.exists()).toBe(true);

    // Cambiar a pestaña de roles
    await tabRoles.trigger('click');
    expect(wrapper.find('#tabpanel-roles').isVisible()).toBe(true);
    expect(wrapper.findComponent({ name: 'RbacRoleMatrixPanel' }).exists()).toBe(true);

    // Regresar a pestaña de usuarios
    await tabUsers.trigger('click');
    expect(wrapper.find('#tabpanel-users').isVisible()).toBe(true);

    // Abrir modal de creación y verificar cuadro de descripción de rol
    await wrapper.find('.btn-create').trigger('click');
    expect(wrapper.find('.role-desc-preview').exists()).toBe(true);
    expect(wrapper.find('.role-desc-preview').text()).toContain('Soporte Técnico Nivel 2');

    // Cambiar a rol SUPERADMIN_GLOBAL
    await wrapper.find('#u-role').setValue('SUPERADMIN_GLOBAL');
    expect(wrapper.find('.role-desc-preview').text()).toContain('Superadministrador Global');

    // Cambiar a rol FIELD_TECH
    await wrapper.find('#u-role').setValue('FIELD_TECH');
    expect(wrapper.find('.role-desc-preview').text()).toContain('Técnico de Campo');

    // Cambiar a rol AUDITOR
    await wrapper.find('#u-role').setValue('AUDITOR');
    expect(wrapper.find('.role-desc-preview').text()).toContain('Auditor de Seguridad');
  });

  it('permite abrir y cerrar el modal de flags de perfil de usuario', async () => {
    const wrapper = mount(UsersAndPermissionsView, {
      global: {
        stubs: {
          RgStepUp2FAModal: true,
          UserRouterMatrixModal: true,
          RbacRoleMatrixPanel: true,
          RgUserProfileFlagsModal: true,
        },
      },
    });

    await flushPromises();

    const flagsBtn = wrapper.find('.btn-flags');
    expect(flagsBtn.exists()).toBe(true);
    await flagsBtn.trigger('click');

    const flagsModal = wrapper.findComponent({ name: 'RgUserProfileFlagsModal' });
    expect(flagsModal.exists()).toBe(true);
    expect(flagsModal.props('isOpen')).toBe(true);

    flagsModal.vm.$emit('close');
    await flushPromises();
    expect(flagsModal.props('isOpen')).toBe(false);
  });

  it('permite a SUPERADMIN_GLOBAL elegir empresa al crear usuario y reasignar empresa desde la tabla', async () => {
    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/api/v1/tenants')) {
        return {
          status: 200,
          data: [
            { id: 't-corp', name: 'Corporación Central', slug: 'corp' },
            { id: 't-caja', name: 'Caja Telecom', slug: 'caja' },
          ],
          headers: new Headers(),
        };
      }
      return {
        status: 200,
        data: [
          {
            id: 'u-01',
            tenant_id: 't-corp',
            tenant_slug: 'corp',
            username: 'admin.norte',
            email: 'admin@isp-norte.net',
            full_name: 'Carlos Mendoza',
            role: 'TENANT_ADMIN',
            totp_enabled: true,
            is_active: true,
            has_all_routers_access: true,
          },
        ],
        headers: new Headers(),
      };
    });

    const wrapper = mount(UsersAndPermissionsView, {
      global: {
        stubs: {
          RgStepUp2FAModal: true,
          UserRouterMatrixModal: true,
          RbacRoleMatrixPanel: true,
          RgUserProfileFlagsModal: true,
        },
      },
    });
    await flushPromises();

    // 1. Verificar selector #u-tenant-id en el modal de creación
    await wrapper.find('.btn-create').trigger('click');
    const tenantSelect = wrapper.find('#u-tenant-id');
    expect(tenantSelect.exists()).toBe(true);
    await tenantSelect.setValue('t-caja');
    await wrapper.find('.btn-close').trigger('click');

    // 2. Abrir modal de reasignación de empresa desde la fila del usuario
    const assignBtn = wrapper.find('#btn-assign-tenant-admin\\.norte');
    expect(assignBtn.exists()).toBe(true);
    await assignBtn.trigger('click');

    const patchSpy = vi.spyOn(http, 'patch').mockResolvedValueOnce({
      status: 200,
      data: {
        id: 'u-01',
        tenant_id: 't-caja',
        tenant_slug: 'caja',
        tenant_name: 'Caja Telecom',
        username: 'admin.norte',
        email: 'admin@isp-norte.net',
        role: 'TENANT_ADMIN',
        totp_enabled: true,
        is_active: true,
        has_all_routers_access: true,
      },
      headers: new Headers(),
    });

    await wrapper.find('#assign-user-tenant-select').setValue('t-caja');
    await wrapper.find('#btn-confirm-assign-tenant').trigger('submit');
    await flushPromises();

    expect(patchSpy).toHaveBeenCalledWith('/api/v1/users/u-01/tenant', {
      tenant_id: 't-caja',
      role: 'TENANT_ADMIN',
    });
    expect(wrapper.find('.banner--success').text()).toContain('Empresa actualizada exitosamente');
  });

  it('muestra .btn-mcp exclusivamente en filas SERVICE_ACCOUNT y nunca en roles humanos (TENANT_ADMIN, SUPERADMIN_GLOBAL, SUPPORT_L2)', async () => {
    vi.spyOn(http, 'get').mockResolvedValueOnce({
      status: 200,
      data: [
        {
          id: 'u-super',
          username: 'root.super',
          email: 'root@isp.net',
          full_name: 'Root Admin',
          role: 'SUPERADMIN_GLOBAL',
          totp_enabled: true,
          is_active: true,
          has_all_routers_access: true,
        },
        {
          id: 'u-tadmin',
          username: 'tenant.adm',
          email: 'tadmin@isp.net',
          full_name: 'Tenant Admin',
          role: 'TENANT_ADMIN',
          totp_enabled: true,
          is_active: true,
          has_all_routers_access: true,
        },
        {
          id: 'u-l2',
          username: 'soporte.l2',
          email: 'l2@isp.net',
          full_name: 'Soporte L2',
          role: 'SUPPORT_L2',
          totp_enabled: false,
          is_active: true,
          has_all_routers_access: false,
        },
        {
          id: 'u-mcp',
          username: 'hermes.mcp',
          email: 'hermes@isp.net',
          full_name: 'Hermes MCP Agent',
          role: 'SERVICE_ACCOUNT',
          totp_enabled: false,
          is_active: true,
          has_all_routers_access: false,
        },
      ],
      headers: new Headers(),
    });

    const wrapper = mount(UsersAndPermissionsView, {
      global: {
        stubs: {
          RgStepUp2FAModal: true,
          UserRouterMatrixModal: true,
          RbacRoleMatrixPanel: true,
          RgUserProfileFlagsModal: true,
          RgMcpTokenModal: true,
        },
      },
    });
    await flushPromises();

    const rows = wrapper.findAll('tbody tr');
    expect(rows).toHaveLength(4);
    expect(rows[0].find('.btn-mcp').exists()).toBe(false);
    expect(rows[1].find('.btn-mcp').exists()).toBe(false);
    expect(rows[2].find('.btn-mcp').exists()).toBe(false);
    expect(rows[3].find('.btn-mcp').exists()).toBe(true);
  });
});
