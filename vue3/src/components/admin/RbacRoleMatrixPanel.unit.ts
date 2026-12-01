/* eslint-disable sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { setActivePinia, createPinia } from 'pinia';
import RbacRoleMatrixPanel from './RbacRoleMatrixPanel.vue';
import { useAuthStore } from '@/stores/useAuthStore';
import { useI18n } from '@/composables/useI18n';
import { http } from '@/api/httpClient';

const mockRoles = [
  {
    role: 'SUPERADMIN_GLOBAL',
    title: 'Superadministrador Global',
    description: 'Control absoluto del sistema.',
    level: 0,
    badge_color: 'purple',
    is_system_reserved: true,
    has_custom_overrides: false,
    permissions: {
      ROUTER_CONFIG_WRITE: 'ALLOW',
      SECURITY_FIREWALL: 'ALLOW',
      TENANT_MANAGEMENT: 'ALLOW',
    },
  },
  {
    role: 'SUPPORT_L2',
    title: 'Soporte Técnico Nivel 2',
    description: 'Operador de segundo nivel NOC.',
    level: 4,
    badge_color: 'amber',
    is_system_reserved: false,
    has_custom_overrides: false,
    permissions: {
      ROUTER_CONFIG_WRITE: 'MAKER_CHECKER',
      SECURITY_FIREWALL: 'READ_ONLY',
      TENANT_MANAGEMENT: 'DENY',
    },
  },
  {
    role: 'AUDITOR',
    title: 'Auditor de Seguridad',
    description: 'Auditoría forense de solo lectura.',
    level: 8,
    badge_color: 'indigo',
    is_system_reserved: false,
    has_custom_overrides: true,
    permissions: {
      ROUTER_CONFIG_WRITE: 'DENY',
      SECURITY_FIREWALL: 'READ_ONLY',
      TENANT_MANAGEMENT: 'DENY',
    },
  },
];

const mockActions = [
  {
    key: 'ROUTER_CONFIG_WRITE',
    label: 'Configuración General de Routers',
    category: 'Infraestructura de Red',
    description: 'Modificación de parámetros en RouterOS.',
  },
  {
    key: 'SECURITY_FIREWALL',
    label: 'Reglas de Firewall y Filtros',
    category: 'Seguridad Perimetral',
    description: 'Gestión de filtros y chains.',
  },
  {
    key: 'TENANT_MANAGEMENT',
    label: 'Administración de Empresas',
    category: 'Administración',
    description: 'Creación de tenants.',
  },
];

describe('RbacRoleMatrixPanel.vue — Matriz de Roles y Políticas RBAC', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    useI18n().setLocale('es');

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

    vi.spyOn(http, 'get').mockImplementation((url: string) => {
      if (url.includes('/api/v1/rbac/roles')) {
        return Promise.resolve({
          status: 200,
          data: structuredClone(mockRoles),
          headers: new Headers(),
        });
      }
      if (url.includes('/api/v1/rbac/actions')) {
        return Promise.resolve({
          status: 200,
          data: structuredClone(mockActions),
          headers: new Headers(),
        });
      }
      return Promise.reject(new Error(`Not mocked: ${url}`));
    });
  });

  it('monta el componente, carga roles y acciones y permite seleccionar un rol', async () => {
    const wrapper = mount(RbacRoleMatrixPanel);
    await flushPromises();

    expect(wrapper.find('.selector-title').text()).toContain('Seleccionar Perfil o Rol');

    // Comprobar chips de roles cargados
    const roleChips = wrapper.findAll('.role-chip');
    expect(roleChips.length).toBe(mockRoles.length);

    // Seleccionar rol SUPPORT_L2
    const l2Chip = roleChips.find((c) => c.text().includes('Soporte Técnico Nivel 2'));
    expect(l2Chip).toBeDefined();
    await l2Chip?.trigger('click');

    expect(wrapper.find('.role-heading-title').text()).toContain('Soporte Técnico Nivel 2');
    expect(wrapper.find('.role-description-text').text()).toContain(
      'Operador de segundo nivel NOC.',
    );
  });

  it('permite cambiar permisos de una acción mediante los botones segmentados', async () => {
    const wrapper = mount(RbacRoleMatrixPanel);
    await flushPromises();

    // Seleccionar SUPPORT_L2
    const roleChips = wrapper.findAll('.role-chip');
    const l2Chip = roleChips.find((c) => c.text().includes('Soporte Técnico Nivel 2'));
    await l2Chip?.trigger('click');

    // Cambiar primer permiso a ALLOW
    const allowBtn = wrapper.find('.btn-perm--allow');
    expect(allowBtn.exists()).toBe(true);
    await allowBtn.trigger('click');

    // Simular guardado
    const putSpy = vi.spyOn(http, 'put').mockResolvedValueOnce({
      status: 200,
      data: { message: 'Permisos actualizados' },
      headers: new Headers(),
    });

    const saveBtn = wrapper.find('.btn-save');
    await saveBtn.trigger('click');
    await flushPromises();

    expect(putSpy).toHaveBeenCalledWith(
      expect.stringContaining('/api/v1/rbac/roles/SUPPORT_L2/permissions'),
      expect.objectContaining({
        permissions: expect.any(Object),
      }),
    );
    expect(wrapper.find('.banner--success').text()).toContain('Permisos actualizados');
  });

  it('permite aplicar asignación masiva de permisos (Bulk Tools) y restaurar a fábrica', async () => {
    const wrapper = mount(RbacRoleMatrixPanel);
    await flushPromises();

    // Seleccionar SUPPORT_L2
    const roleChips = wrapper.findAll('.role-chip');
    const l2Chip = roleChips.find((c) => c.text().includes('Soporte Técnico Nivel 2'));
    await l2Chip?.trigger('click');

    // Clic en "Maker-Checker" masivo
    const bulkBtns = wrapper.findAll('.btn-bulk');
    const mcBulkBtn = bulkBtns.find((b) => b.text().includes('Maker-Checker'));
    expect(mcBulkBtn).toBeDefined();
    await mcBulkBtn?.trigger('click');

    // Ahora seleccionar AUDITOR (que tiene has_custom_overrides: true)
    const auditorChip = roleChips.find((c) => c.text().includes('Auditor de Seguridad'));
    await auditorChip?.trigger('click');

    // Clic en "Restablecer Valores de Fábrica" -> abre RgConfirmModal sin llamar POST todavía
    const resetSpy = vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      data: { permissions: {}, message: 'Permisos restablecidos' },
      headers: new Headers(),
    });

    const resetBtn = wrapper.find('.btn-reset');
    expect(resetBtn.exists()).toBe(true);
    await resetBtn.trigger('click');
    await flushPromises();

    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(true);
    expect(resetSpy).not.toHaveBeenCalled();

    // Cancelar en el modal cierra el diálogo sin ejecutar POST .../reset
    await wrapper.find('.btn-confirm-cancel').trigger('click');
    await flushPromises();
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(false);
    expect(resetSpy).not.toHaveBeenCalled();

    // Reabrir modal y confirmar restauración
    await resetBtn.trigger('click');
    await flushPromises();
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(true);

    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();

    expect(resetSpy).toHaveBeenCalledWith(
      expect.stringContaining('/api/v1/rbac/roles/AUDITOR/reset'),
    );
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(false);
    expect(wrapper.find('.banner--success[role="status"]').text()).toContain(
      'Permisos restablecidos',
    );
  });

  it('traduce la interfaz RBAC Matrix y el modal de confirmación al inglés con setLocale("en")', async () => {
    const { setLocale } = useI18n();
    setLocale('en');

    const wrapper = mount(RbacRoleMatrixPanel);
    await flushPromises();

    expect(wrapper.find('.selector-title').text()).toContain(
      'Select Profile or Role to Configure:',
    );
    expect(wrapper.text()).toContain('Allowed');
    expect(wrapper.text()).toContain('Maker-Checker');
    expect(wrapper.text()).toContain('Read Only');
    expect(wrapper.text()).toContain('Denied');
    expect(wrapper.find('.btn-save').text()).toContain('Save Role Permissions');
    expect(wrapper.text()).not.toContain('Seleccionar Perfil o Rol');

    const auditorChip = wrapper
      .findAll('.role-chip')
      .find((c) => c.text().includes('Auditor de Seguridad'));
    await auditorChip?.trigger('click');
    await wrapper.find('.btn-reset').trigger('click');
    await flushPromises();

    expect(wrapper.find('[role="alertdialog"]').text()).toContain('Restore factory permissions');
  });

  it('cubre errores en carga, guardado y reset, herramientas masivas ALLOW/READ_ONLY/DENY con bloqueo TENANT_MANAGEMENT y timer de limpieza', async () => {
    vi.useFakeTimers();

    // 1. Error al cargar catálogo RBAC
    vi.spyOn(http, 'get').mockRejectedValueOnce({ detail: 'Error cargando matriz RBAC' });
    const errWrapper = mount(RbacRoleMatrixPanel);
    await flushPromises();
    expect(errWrapper.find('.banner--error[role="alert"]').text()).toContain(
      'Error cargando matriz RBAC',
    );
    errWrapper.unmount();

    // Restaurar GET exitoso para flujo de escritura
    const wrapper = mount(RbacRoleMatrixPanel);
    await flushPromises();

    // Seleccionar SUPPORT_L2 (no reservado) y probar botones masivos ALLOW, READ_ONLY, DENY
    const l2Chip = wrapper
      .findAll('.role-chip')
      .find((c) => c.text().includes('Soporte Técnico Nivel 2'));
    await l2Chip?.trigger('click');

    const bulkBtns = wrapper.findAll('.btn-bulk');
    const allowAllBtn = bulkBtns.find((b) => b.text().includes('Todo Permitido'));
    const readOnlyAllBtn = bulkBtns.find((b) => b.text().includes('Todo Lectura'));
    const denyAllBtn = bulkBtns.find((b) => b.text().includes('Todo Denegado'));

    await allowAllBtn?.trigger('click');
    // TENANT_MANAGEMENT permanece en DENY para SUPPORT_L2 incluso con ALLOW masivo
    const putSpy = vi
      .spyOn(http, 'put')
      .mockRejectedValueOnce({ message: 'Fallo guardando permisos' })
      .mockResolvedValueOnce({
        status: 200,
        data: { message: 'Guardado OK' },
        headers: new Headers(),
      });

    await readOnlyAllBtn?.trigger('click');
    await denyAllBtn?.trigger('click');
    await wrapper.find('.btn-save').trigger('click');
    await flushPromises();
    expect(wrapper.find('.banner--error[role="alert"]').text()).toContain(
      'Fallo guardando permisos',
    );

    // Guardado exitoso programa setManagedTimeout 4000ms para limpiar successMessage
    await wrapper.find('.btn-save').trigger('click');
    await flushPromises();
    expect(putSpy).toHaveBeenCalledTimes(2);
    expect(wrapper.find('.banner--success[role="status"]').text()).toContain('Guardado OK');
    await vi.advanceTimersByTimeAsync(4100);
    await flushPromises();
    expect(wrapper.find('.banner--success').exists()).toBe(false);

    // Error al restablecer a valores de fábrica
    const auditorChip = wrapper
      .findAll('.role-chip')
      .find((c) => c.text().includes('Auditor de Seguridad'));
    await auditorChip?.trigger('click');
    vi.spyOn(http, 'post').mockRejectedValueOnce({ detail: 'Error al restablecer rol' });
    await wrapper.find('.btn-reset').trigger('click');
    await flushPromises();
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();
    expect(wrapper.find('.banner--error[role="alert"]').text()).toContain(
      'Error al restablecer rol',
    );

    wrapper.unmount();
    vi.useRealTimers();
  });

  afterEach(() => {
    useI18n().setLocale('es');
  });
});
