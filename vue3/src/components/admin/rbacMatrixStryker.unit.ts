// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { mount, flushPromises, type VueWrapper } from '@vue/test-utils';
import { setActivePinia, createPinia } from 'pinia';
import RbacRoleMatrixPanel from './RbacRoleMatrixPanel.vue';
import RgConfirmModal from '@/components/common/RgConfirmModal.vue';
import { useAuthStore } from '@/stores/useAuthStore';
import { useI18n } from '@/composables/useI18n';
import { http } from '@/api/httpClient';
import type { RbacActionItem, RbacRoleItem, SystemRole } from '@/types';

const URL_ROLES = '/api/v1/rbac/roles';
const URL_ACTIONS = '/api/v1/rbac/actions';
const ROLE_SUPERADMIN = 'SUPERADMIN_GLOBAL';
const ROLE_TENANT_ADMIN = 'TENANT_ADMIN';
const ROLE_SUPPORT_L2 = 'SUPPORT_L2';
const ROLE_AUDITOR = 'AUDITOR';
const ACT_ROUTER_WRITE = 'ROUTER_CONFIG_WRITE';
const ACT_FIREWALL = 'SECURITY_FIREWALL';
const ACT_TENANT_MGMT = 'TENANT_MANAGEMENT';
const LVL_ALLOW = 'ALLOW';
const LVL_MC = 'MAKER_CHECKER';
const LVL_RO = 'READ_ONLY';
const LVL_DENY = 'DENY';
const SEL_ROLE_CHIP = '.role-chip';
const SEL_BTN_SAVE = '.btn-save';
const SEL_BTN_RESET = '.btn-reset';
const SEL_BTN_BULK = '.btn-bulk';
const SEL_BANNER_ERR = '.banner--error';
const SEL_BANNER_OK = '.banner--success';
const SEL_PERM_ALLOW = '.btn-perm--allow';
const SEL_PERM_MC = '.btn-perm--mc';
const SEL_PERM_RO = '.btn-perm--ro';
const SEL_PERM_DENY = '.btn-perm--deny';
const SEL_STAT_ALLOW = '.stat-badge--allow .stat-num';
const SEL_STAT_MC = '.stat-badge--mc .stat-num';
const SEL_STAT_RO = '.stat-badge--ro .stat-num';
const SEL_STAT_DENY = '.stat-badge--deny .stat-num';
const SEL_CONFIRM_ACCEPT = '.btn-confirm-accept';
const SEL_ALERT_DIALOG = '[role="alertdialog"]';
const EVT_CLICK = 'click';
const EVT_CONFIRM = 'confirm';
const CAT_INFRA = 'Infraestructura';

function buildRolesFixture(): RbacRoleItem[] {
  return [
    {
      role: ROLE_SUPERADMIN,
      title: 'Superadministrador Global',
      description: 'Control absoluto del sistema.',
      level: 0,
      badge_color: 'purple',
      is_system_reserved: true,
      has_custom_overrides: false,
      permissions: {
        [ACT_ROUTER_WRITE]: LVL_ALLOW,
        [ACT_FIREWALL]: LVL_ALLOW,
        [ACT_TENANT_MGMT]: LVL_ALLOW,
      },
    },
    {
      role: ROLE_SUPPORT_L2,
      title: 'Soporte Técnico Nivel 2',
      description: 'Operador de segundo nivel NOC.',
      level: 4,
      badge_color: 'amber',
      is_system_reserved: false,
      has_custom_overrides: false,
      permissions: {
        [ACT_ROUTER_WRITE]: LVL_MC,
        [ACT_FIREWALL]: LVL_RO,
        [ACT_TENANT_MGMT]: LVL_DENY,
      },
    },
    {
      role: ROLE_AUDITOR,
      title: 'Auditor de Seguridad',
      description: 'Auditoría forense de solo lectura.',
      level: 8,
      badge_color: 'indigo',
      is_system_reserved: false,
      has_custom_overrides: true,
      permissions: {
        [ACT_ROUTER_WRITE]: LVL_DENY,
        [ACT_FIREWALL]: LVL_RO,
        [ACT_TENANT_MGMT]: LVL_ALLOW,
      },
    },
  ];
}

function buildActionsFixture(): RbacActionItem[] {
  return [
    {
      key: ACT_ROUTER_WRITE,
      label: 'Configuración de Routers',
      category: CAT_INFRA,
      description: 'Cambios RouterOS.',
    },
    {
      key: ACT_FIREWALL,
      label: 'Reglas Firewall',
      category: CAT_INFRA,
      description: 'Filtros L3.',
    },
    {
      key: ACT_TENANT_MGMT,
      label: 'Gestión Tenants',
      category: 'Plataforma',
      description: 'Empresas.',
    },
  ];
}

function setAuthRole(role: SystemRole): void {
  useAuthStore().setAuth({
    id: `usr-${role}`,
    username: `user_${role}`,
    email: `${role}@rosgrid.local`,
    tenant_id: 't-corp',
    tenant_slug: 'corp',
    role,
    totp_enabled: true,
  });
}

function mockGetRbac(rolesPayload: unknown, actionsPayload: unknown) {
  return vi.spyOn(http, 'get').mockImplementation((url: string) => {
    if (url.includes(URL_ROLES)) {
      return Promise.resolve({ status: 200, data: rolesPayload, headers: new Headers() });
    }
    if (url.includes(URL_ACTIONS)) {
      return Promise.resolve({ status: 200, data: actionsPayload, headers: new Headers() });
    }
    return Promise.reject(new Error(`Unexpected GET ${url}`));
  });
}

async function forceClickDisabledButton(wrapper: VueWrapper, selector: string): Promise<void> {
  const btn = wrapper.find(selector);
  (btn.element as HTMLButtonElement).disabled = false;
  await btn.trigger(EVT_CLICK);
}

describe('RbacRoleMatrixPanel.vue — Cobertura Quirúrgica Stryker (Track B)', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    useI18n().setLocale('es');
  });

  afterEach(() => {
    useI18n().setLocale('es');
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('autoriza TENANT_ADMIN, soporta { items }, reasigna rol y verifica estadísticas', async () => {
    setAuthRole(ROLE_TENANT_ADMIN);
    const rolesOnlyAuditor = [
      {
        ...buildRolesFixture()[2],
        permissions: {
          [ACT_ROUTER_WRITE]: LVL_ALLOW,
          [ACT_FIREWALL]: LVL_MC,
          [ACT_TENANT_MGMT]: LVL_RO,
          EXTRA_DENY: LVL_DENY,
          EXTRA_ALLOW: LVL_ALLOW,
        },
      },
    ];
    mockGetRbac({ items: rolesOnlyAuditor }, { items: buildActionsFixture() });

    const wrapper = mount(RbacRoleMatrixPanel);
    await flushPromises();

    // Reasignación automática al primer rol disponible cuando falta SUPPORT_L2
    const chips = wrapper.findAll(SEL_ROLE_CHIP);
    expect(chips).toHaveLength(1);
    expect(chips.at(0)?.attributes('aria-selected')).toBe('true');
    expect(wrapper.find('.role-code-badge').text()).toBe(ROLE_AUDITOR);

    // Estadísticas exactas en .stat-badge .stat-num
    expect(wrapper.find(SEL_STAT_ALLOW).text()).toBe('2');
    expect(wrapper.find(SEL_STAT_MC).text()).toBe('1');
    expect(wrapper.find(SEL_STAT_RO).text()).toBe('1');
    expect(wrapper.find(SEL_STAT_DENY).text()).toBe('1');

    // TENANT_ADMIN puede editar y guardar sin estar deshabilitado
    expect((wrapper.find(SEL_BTN_SAVE).element as HTMLButtonElement).disabled).toBe(false);
    const putSpy = vi.spyOn(http, 'put').mockResolvedValueOnce({
      status: 200,
      data: {},
      headers: new Headers(),
    });
    await wrapper.find(SEL_PERM_RO).trigger(EVT_CLICK);
    expect(wrapper.find(SEL_STAT_ALLOW).text()).toBe('1');
    expect(wrapper.find(SEL_STAT_RO).text()).toBe('2');

    await wrapper.find(SEL_BTN_SAVE).trigger(EVT_CLICK);
    await flushPromises();
    expect(putSpy).toHaveBeenCalledWith(`/api/v1/rbac/roles/${ROLE_AUDITOR}/permissions`, {
      permissions: {
        [ACT_ROUTER_WRITE]: LVL_RO,
        [ACT_FIREWALL]: LVL_MC,
        [ACT_TENANT_MGMT]: LVL_RO,
        EXTRA_DENY: LVL_DENY,
        EXTRA_ALLOW: LVL_ALLOW,
      },
    });
    expect(wrapper.find(SEL_BANNER_OK).text()).toBe(
      'Permisos del rol "Auditor de Seguridad" guardados exitosamente.',
    );
    wrapper.unmount();
  });

  it('maneja roles vacíos, respuesta {}, rol sin permissions y fallback err_load', async () => {
    setAuthRole(ROLE_SUPERADMIN);
    mockGetRbac({}, {});
    const emptyWrapper = mount(RbacRoleMatrixPanel);
    await flushPromises();
    expect(emptyWrapper.findAll(SEL_ROLE_CHIP)).toHaveLength(0);
    expect(emptyWrapper.find('.role-details-card').exists()).toBe(false);
    expect(emptyWrapper.findAll('.category-block')).toHaveLength(0);
    emptyWrapper.unmount();

    // Rol seleccionado con permissions undefined -> stats en 0
    const roleNoPerms = {
      ...buildRolesFixture()[1],
      permissions: undefined as unknown as Record<string, string>,
    };
    mockGetRbac([roleNoPerms], []);
    const noPermsWrapper = mount(RbacRoleMatrixPanel);
    await flushPromises();
    expect(noPermsWrapper.find(SEL_STAT_ALLOW).text()).toBe('0');
    expect(noPermsWrapper.find(SEL_STAT_MC).text()).toBe('0');
    expect(noPermsWrapper.find(SEL_STAT_RO).text()).toBe('0');
    expect(noPermsWrapper.find(SEL_STAT_DENY).text()).toBe('0');
    noPermsWrapper.unmount();

    // Error vacío en loadRbacData usa fallback i18n err_load
    vi.spyOn(http, 'get').mockRejectedValueOnce({});
    const errWrapper = mount(RbacRoleMatrixPanel);
    await flushPromises();
    expect(errWrapper.find(SEL_BANNER_ERR).text()).toBe(
      'Error al cargar la matriz de roles y permisos.',
    );
    errWrapper.unmount();
  });

  it('bloquea edición/save/reset para SUPPORT_L2, AUDITOR y rol reservado', async () => {
    for (const unauthRole of [ROLE_SUPPORT_L2, ROLE_AUDITOR] as const) {
      setAuthRole(unauthRole);
      mockGetRbac(buildRolesFixture(), buildActionsFixture());
      const putSpy = vi.spyOn(http, 'put');
      const postSpy = vi.spyOn(http, 'post');

      const wrapper = mount(RbacRoleMatrixPanel);
      await flushPromises();

      // Seleccionar AUDITOR (editable si estuviera autorizado, con has_custom_overrides: true)
      const auditorChip = wrapper.findAll(SEL_ROLE_CHIP).at(2);
      await auditorChip?.trigger(EVT_CLICK);

      expect((wrapper.find(SEL_BTN_SAVE).element as HTMLButtonElement).disabled).toBe(true);
      expect((wrapper.find(SEL_BTN_RESET).element as HTMLButtonElement).disabled).toBe(true);
      expect((wrapper.find(SEL_PERM_ALLOW).element as HTMLButtonElement).disabled).toBe(true);

      await forceClickDisabledButton(wrapper, SEL_PERM_ALLOW);
      await forceClickDisabledButton(wrapper, SEL_BTN_BULK);
      await forceClickDisabledButton(wrapper, SEL_BTN_SAVE);
      await forceClickDisabledButton(wrapper, SEL_BTN_RESET);
      wrapper.findComponent(RgConfirmModal).vm.$emit(EVT_CONFIRM);
      await flushPromises();

      expect(wrapper.find(SEL_STAT_ALLOW).text()).toBe('1');
      expect(wrapper.find(SEL_STAT_DENY).text()).toBe('1');
      expect(wrapper.find(SEL_ALERT_DIALOG).exists()).toBe(false);
      expect(putSpy).not.toHaveBeenCalled();
      expect(postSpy).not.toHaveBeenCalled();
      wrapper.unmount();
    }

    // Rol con is_system_reserved: true bloquea mutaciones incluso para SUPERADMIN_GLOBAL
    setAuthRole(ROLE_SUPERADMIN);
    mockGetRbac(buildRolesFixture(), buildActionsFixture());
    const putSpy = vi.spyOn(http, 'put');
    const postSpy = vi.spyOn(http, 'post');
    const sysWrapper = mount(RbacRoleMatrixPanel);
    await flushPromises();
    await sysWrapper.findAll(SEL_ROLE_CHIP).at(0)?.trigger(EVT_CLICK);

    await forceClickDisabledButton(sysWrapper, SEL_PERM_DENY);
    await forceClickDisabledButton(sysWrapper, SEL_BTN_BULK);
    await forceClickDisabledButton(sysWrapper, SEL_BTN_SAVE);
    sysWrapper.findComponent(RgConfirmModal).vm.$emit(EVT_CONFIRM);
    await flushPromises();

    expect(sysWrapper.find(SEL_STAT_ALLOW).text()).toBe('3');
    expect(putSpy).not.toHaveBeenCalled();
    expect(postSpy).not.toHaveBeenCalled();
    sysWrapper.unmount();
  });

  it('permite TENANT_MANAGEMENT en bulk para SUPERADMIN_GLOBAL y verifica PUT', async () => {
    setAuthRole(ROLE_SUPERADMIN);
    const editableSuper: RbacRoleItem = {
      ...buildRolesFixture()[0],
      is_system_reserved: false,
      permissions: {
        [ACT_ROUTER_WRITE]: LVL_DENY,
        [ACT_FIREWALL]: LVL_DENY,
        [ACT_TENANT_MGMT]: LVL_DENY,
      },
    };
    mockGetRbac([editableSuper, buildRolesFixture()[1]], buildActionsFixture());
    const putSpy = vi.spyOn(http, 'put').mockResolvedValue({
      status: 200,
      data: {},
      headers: new Headers(),
    });

    const wrapper = mount(RbacRoleMatrixPanel);
    await flushPromises();

    // Selecciona SUPPORT_L2 por defecto: bulk ALLOW deja TENANT_MANAGEMENT en DENY
    await wrapper.find(SEL_BTN_BULK).trigger(EVT_CLICK);
    expect(wrapper.find(SEL_STAT_ALLOW).text()).toBe('2');
    expect(wrapper.find(SEL_STAT_DENY).text()).toBe('1');

    // Selecciona SUPERADMIN_GLOBAL editable: bulk ALLOW cambia las 3 incluyendo TENANT_MANAGEMENT
    await wrapper.findAll(SEL_ROLE_CHIP).at(0)?.trigger(EVT_CLICK);
    await wrapper.find(SEL_BTN_BULK).trigger(EVT_CLICK);
    expect(wrapper.find(SEL_STAT_ALLOW).text()).toBe('3');
    expect(wrapper.find(SEL_STAT_DENY).text()).toBe('0');

    // Cambia una acción individual con MC/RO/DENY y guarda
    await wrapper.findAll(SEL_PERM_MC).at(0)?.trigger(EVT_CLICK);
    await wrapper.find(SEL_BTN_SAVE).trigger(EVT_CLICK);
    await flushPromises();

    expect(putSpy).toHaveBeenCalledWith(`/api/v1/rbac/roles/${ROLE_SUPERADMIN}/permissions`, {
      permissions: {
        [ACT_ROUTER_WRITE]: LVL_MC,
        [ACT_FIREWALL]: LVL_ALLOW,
        [ACT_TENANT_MGMT]: LVL_ALLOW,
      },
    });
    expect(wrapper.find(SEL_BTN_RESET).exists()).toBe(true);
    expect(wrapper.find('.badge-pill--info').exists()).toBe(true);
    wrapper.unmount();
  });

  it('cubre fallbacks err_save, err_reset, msg_reset y timer de 4000ms', async () => {
    vi.useFakeTimers();
    setAuthRole(ROLE_SUPERADMIN);
    mockGetRbac(buildRolesFixture(), buildActionsFixture());
    const wrapper = mount(RbacRoleMatrixPanel);
    await flushPromises();

    // Error sin message/detail en save -> i18n err_save y isSaving vuelve a false
    vi.spyOn(http, 'put').mockRejectedValueOnce({});
    await wrapper.find(SEL_BTN_SAVE).trigger(EVT_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_ERR).text()).toBe('Error al guardar los permisos del rol.');
    expect((wrapper.find(SEL_BTN_SAVE).element as HTMLButtonElement).disabled).toBe(false);

    // Seleccionar AUDITOR (has_custom_overrides: true) y fallar reset sin detail/message
    await wrapper.findAll(SEL_ROLE_CHIP).at(2)?.trigger(EVT_CLICK);
    const postSpy = vi.spyOn(http, 'post').mockRejectedValueOnce({});
    await wrapper.find(SEL_BTN_RESET).trigger(EVT_CLICK);
    await flushPromises();
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EVT_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_BANNER_ERR).text()).toBe('Error al restaurar los permisos.');
    expect(wrapper.find(SEL_ALERT_DIALOG).exists()).toBe(false);

    // Reset exitoso sin message ni permissions -> stats 0, badge custom desaparece, timer 4000ms
    postSpy.mockResolvedValueOnce({ status: 200, data: {}, headers: new Headers() });
    await wrapper.find(SEL_BTN_RESET).trigger(EVT_CLICK);
    await flushPromises();
    await wrapper.find(SEL_CONFIRM_ACCEPT).trigger(EVT_CLICK);
    await flushPromises();

    expect(wrapper.find(SEL_STAT_ALLOW).text()).toBe('0');
    expect(wrapper.find(SEL_STAT_RO).text()).toBe('0');
    expect(wrapper.find(SEL_BTN_RESET).exists()).toBe(false);
    expect(wrapper.find(SEL_BANNER_OK).text()).toBe(
      'Permisos del rol "Auditor de Seguridad" restaurados a fábrica.',
    );

    await vi.advanceTimersByTimeAsync(3999);
    expect(wrapper.find(SEL_BANNER_OK).exists()).toBe(true);
    await vi.advanceTimersByTimeAsync(1);
    expect(wrapper.find(SEL_BANNER_OK).exists()).toBe(false);
    wrapper.unmount();
  });
});
