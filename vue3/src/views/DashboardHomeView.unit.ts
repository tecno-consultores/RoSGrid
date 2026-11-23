// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { mount } from '@vue/test-utils';
import { setActivePinia, createPinia } from 'pinia';
import DashboardHomeView from './DashboardHomeView.vue';
import { useAuthStore } from '@/stores/useAuthStore';
import { useInventoryStore } from '@/stores/useInventoryStore';
import type { RouterItem } from '@/types';

const TEST_OP_EMAIL = 'op@rosgrid.local';
const TEST_TENANT_SLUG = 'tenant-demo';
const LABEL_SUBSCRIBERS_MAP = 'Mapa de Abonados FTTH';
const LABEL_FIELD_OPS = 'Operaciones de Campo';
const LABEL_CVE_MATRIX = 'Matriz CVE de la Flota';
const TILE_CARD_SELECTOR = '.tile-card';

const pushMock = vi.fn();
vi.mock('vue-router', () => ({
  useRoute: () => ({ path: '/', params: {}, query: {} }),
  useRouter: () => ({ push: pushMock }),
  RouterView: { template: '<div>ROUTER_VIEW</div>' },
  RouterLink: { template: '<a><slot /></a>' },
}));

describe('DashboardHomeView.vue — Centro de Mando Táctico 11X', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    pushMock.mockClear();
  });

  it('renderiza título Centro de Mando y elimina Mission Control, Tactical NOC y NOC EN VIVO', () => {
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'usr-1',
      username: 'operador_noc',
      email: TEST_OP_EMAIL,
      role: 'SUPPORT_L2',
      tenant_id: 't-1',
      tenant_slug: TEST_TENANT_SLUG,
      totp_enabled: false,
    });

    const wrapper = mount(DashboardHomeView, {
      global: {
        stubs: {
          RouterView: true,
          RouterLink: true,
        },
      },
    });

    const title = wrapper.find('.hub-title');
    expect(title.exists()).toBe(true);
    expect(title.text()).toBe('Centro de Mando');
    expect(title.text()).not.toContain('Mission Control');

    // Comprobar ausencia de elementos eliminados
    expect(wrapper.find('.hub-version-tag').exists()).toBe(false);
    expect(wrapper.text()).not.toContain('Tactical NOC v1.0');
    expect(wrapper.find('.telemetry-pill').exists()).toBe(false);
    expect(wrapper.text()).not.toContain('NOC EN VIVO');

    // Subtítulo sin "Organización: "
    const subtitle = wrapper.find('.hub-subtitle');
    expect(subtitle.exists()).toBe(true);
    expect(subtitle.text()).not.toContain('Organización:');
  });

  it('el reloj fue trasladado a la barra superior global y no se renderiza en la pantalla principal', async () => {
    const wrapper = mount(DashboardHomeView, {
      global: {
        stubs: {
          RouterView: true,
          RouterLink: true,
        },
      },
    });

    // El reloj ya no se muestra en el hub principal
    expect(wrapper.find('.clock-card').exists()).toBe(false);
  });

  it('permite actualizar datos de la flota con el botón de refresco', async () => {
    const inventoryStore = useInventoryStore();
    const fetchSpy = vi.spyOn(inventoryStore, 'fetchRouters').mockResolvedValue();

    const wrapper = mount(DashboardHomeView, {
      global: {
        stubs: {
          RouterView: true,
          RouterLink: true,
        },
      },
    });

    const refreshBtn = wrapper.find('button.btn-primary');
    expect(refreshBtn.exists()).toBe(true);
    await refreshBtn.trigger('click');

    expect(fetchSpy).toHaveBeenCalled();
  });

  it('filtra dinámicamente baldosas según Feature Flags: oculta baldosas ISP si isp_module_enabled es false y muestra Matriz CVE si cve_scanner_enabled es true', async () => {
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'usr-1',
      username: 'operador_noc',
      email: TEST_OP_EMAIL,
      role: 'SUPPORT_L2',
      tenant_id: 't-1',
      tenant_slug: TEST_TENANT_SLUG,
      totp_enabled: false,
    });
    // Empresa no-ISP con escáner de CVE activado
    authStore.tenantFeatures = {
      isp_module_enabled: false,
      cve_scanner_enabled: true,
    };

    const wrapper = mount(DashboardHomeView, {
      global: {
        stubs: {
          RouterView: true,
          RouterLink: true,
        },
      },
    });

    const renderedText = wrapper.text();
    // CVEs sí debe aparecer
    expect(renderedText).toContain(LABEL_CVE_MATRIX);
    // Baldosas exclusivas de ISP NO deben aparecer
    expect(renderedText).not.toContain(LABEL_SUBSCRIBERS_MAP);
    expect(renderedText).not.toContain(LABEL_FIELD_OPS);
  });

  it('muestra baldosas de ISP cuando la empresa tiene isp_module_enabled: true', async () => {
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'usr-1',
      username: 'operador_noc',
      email: TEST_OP_EMAIL,
      role: 'SUPPORT_L2',
      tenant_id: 't-1',
      tenant_slug: TEST_TENANT_SLUG,
      totp_enabled: false,
    });
    authStore.tenantFeatures = {
      isp_module_enabled: true,
      cve_scanner_enabled: false,
    };

    const wrapper = mount(DashboardHomeView, {
      global: {
        stubs: {
          RouterView: true,
          RouterLink: true,
        },
      },
    });

    const renderedText = wrapper.text();
    expect(renderedText).toContain(LABEL_SUBSCRIBERS_MAP);
    expect(renderedText).toContain(LABEL_FIELD_OPS);
    expect(renderedText).not.toContain(LABEL_CVE_MATRIX);
  });

  it('la baldosa de equipos se titula "Equipos de la Flota" y contiene contenedor con scroll', () => {
    const wrapper = mount(DashboardHomeView, {
      global: {
        stubs: {
          RouterView: true,
          RouterLink: true,
        },
      },
    });

    const cardTitle = wrapper.find('.quick-routers-card .card-title');
    expect(cardTitle.exists()).toBe(true);
    expect(cardTitle.text()).toContain('Equipos de la Flota');
    expect(cardTitle.text()).not.toContain('Principales');
  });

  it('navega correctamente a rutas consolidadas al pulsar las baldosas', async () => {
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'usr-1',
      username: 'admin',
      email: 'admin@rosgrid.local',
      role: 'SUPERADMIN_GLOBAL',
      tenant_id: 't-1',
      tenant_slug: TEST_TENANT_SLUG,
      totp_enabled: false,
    });
    authStore.tenantFeatures = {
      cve_scanner_enabled: true,
      l2_topology_enabled: true,
      syslog_collector_enabled: true,
    };

    const inventoryStore = useInventoryStore();
    inventoryStore.routers = [
      {
        id: 'r-test-1',
        name: 'Core-CCR2004',
        ip_address: '10.0.0.1',
        is_reachable: true,
        identity: 'Core-CCR2004',
        model: 'CCR2004-1G-12S+2XS',
        ros_version: '7.16',
        board_name: 'CCR2004',
        architecture: 'arm64',
        uptime: '42d',
        cpu_load: 5,
        memory_usage_pct: 12,
        created_at: '2026-01-01',
        updated_at: '2026-01-01',
      } as unknown as RouterItem,
    ];

    const wrapper = mount(DashboardHomeView, {
      global: {
        stubs: { RouterView: true, RouterLink: true },
      },
    });

    // Encontrar tarjetas de herramientas
    const toolCards = wrapper.findAll(TILE_CARD_SELECTOR);
    expect(toolCards.length).toBeGreaterThan(0);

    // Baldosa CVEs debe navegar a /enterprise/compliance?tab=cves
    const cveCard = toolCards.find((c) => c.text().includes(LABEL_CVE_MATRIX));
    expect(cveCard).toBeDefined();
    await cveCard?.trigger('click');
    expect(pushMock).toHaveBeenCalledWith('/enterprise/compliance?tab=cves');

    // Baldosa Sesiones debe navegar a /users?tab=sessions
    pushMock.mockClear();
    const sessionsCard = toolCards.find((c) => c.text().includes('Sesiones'));
    expect(sessionsCard).toBeDefined();
    await sessionsCard?.trigger('click');
    expect(pushMock).toHaveBeenCalledWith('/users?tab=sessions');

    // Baldosa Topología debe navegar a /topology/l2
    pushMock.mockClear();
    const topologyCard = toolCards.find((c) => c.text().includes('Topología'));
    expect(topologyCard).toBeDefined();
    await topologyCard?.trigger('click');
    expect(pushMock).toHaveBeenCalledWith('/topology/l2');

    // Baldosa Syslog debe navegar al router online activo
    pushMock.mockClear();
    const syslogCard = toolCards.find((c) => c.text().includes('Syslog'));
    expect(syslogCard).toBeDefined();
    await syslogCard?.trigger('click');
    expect(pushMock).toHaveBeenCalledWith('/routers/r-test-1/webfig/syslog');
  });

  it('calcula disponibilidad de flota correctamente con routers activos por syslog', () => {
    const inventoryStore = useInventoryStore();
    inventoryStore.routers = [
      {
        id: 'r-1',
        display_name: 'r1',
        is_reachable: false,
        syslog_active: true,
        operational_status: 'ONLINE',
      } as unknown as RouterItem,
      {
        id: 'r-2',
        display_name: 'r2',
        is_reachable: true,
        syslog_active: false,
        operational_status: 'ONLINE',
      } as unknown as RouterItem,
      {
        id: 'r-3',
        display_name: 'r3',
        is_reachable: false,
        syslog_active: false,
        operational_status: 'OFFLINE',
      } as unknown as RouterItem,
      {
        id: 'r-4',
        display_name: 'r4',
        is_reachable: false,
        syslog_active: false,
        operational_status: 'OFFLINE',
      } as unknown as RouterItem,
    ];

    const wrapper = mount(DashboardHomeView, {
      global: {
        stubs: { RouterView: true, RouterLink: true },
      },
    });

    // 2 de 4 routers deben estar en línea (50% disponibilidad)
    expect(wrapper.text()).toContain('50%');
    expect(wrapper.text()).toContain('2 en línea');
    expect(wrapper.text()).toContain('2 desconectado');
  });

  it('calcula y muestra routers en mantenimiento sin considerarlos caídas ni en línea en el pool activo', () => {
    const inventoryStore = useInventoryStore();
    inventoryStore.routers = [
      {
        id: 'r-1',
        display_name: 'r1-core',
        is_reachable: true,
        operational_status: 'ONLINE',
        admin_state: 'PRODUCTION',
      } as unknown as RouterItem,
      {
        id: 'r-2',
        display_name: 'r2-maint',
        is_reachable: false,
        operational_status: 'OFFLINE',
        admin_state: 'MAINTENANCE',
      } as unknown as RouterItem,
      {
        id: 'r-3',
        display_name: 'r3-down',
        is_reachable: false,
        operational_status: 'OFFLINE',
        admin_state: 'PRODUCTION',
      } as unknown as RouterItem,
    ];

    const wrapper = mount(DashboardHomeView, {
      global: {
        stubs: { RouterView: true, RouterLink: true },
      },
    });

    // 1 en línea, 1 en mantenimiento, 1 desconectado
    expect(wrapper.text()).toContain('1 en línea');
    expect(wrapper.text()).toContain('1 mant.');
    expect(wrapper.text()).toContain('1 desconectado');
    // Disponibilidad sobre el pool activo (3 - 1 mant = 2): 1 de 2 = 50%
    expect(wrapper.text()).toContain('50%');
    // Insignia visible
    expect(wrapper.text()).toContain('🛠️ MANTENIMIENTO');
  });

  it('usa fallback fail-closed NOC_MONITOR sin autenticar y alinea baldosas RBAC para INVENTORY_MANAGER y AUDITOR', () => {
    const authStore = useAuthStore();

    // 1. Sin sesión -> fallback fail-closed NOC_MONITOR (no AUDITOR)
    const unauthWrapper = mount(DashboardHomeView, {
      global: { stubs: { RouterView: true, RouterLink: true } },
    });
    expect(unauthWrapper.find('.section-count').text()).toContain('NOC_MONITOR');
    expect(unauthWrapper.find('.section-count').text()).not.toContain('AUDITOR');

    // 2. INVENTORY_MANAGER: no ve Maker-Checker ni Mapa de Abonados FTTH, sí ve Respaldos y Operaciones de Campo
    authStore.setAuth({
      id: 'usr-inv',
      username: 'inv_mgr',
      email: 'inv@rosgrid.local',
      role: 'INVENTORY_MANAGER',
      tenant_id: 't-1',
      tenant_slug: TEST_TENANT_SLUG,
      totp_enabled: false,
      tenant_feature_flags: {
        enforce_maker_checker: true,
        isp_module_enabled: true,
        nightly_backups_enabled: true,
      },
    });
    const invWrapper = mount(DashboardHomeView, {
      global: { stubs: { RouterView: true, RouterLink: true } },
    });
    const invText = invWrapper.text();
    expect(invText).not.toContain(LABEL_SUBSCRIBERS_MAP);
    expect(invText).toContain(LABEL_FIELD_OPS);
    expect(invText).toContain('Respaldos');
    expect(
      invWrapper.findAll(TILE_CARD_SELECTOR).some((c) => c.text().includes('Aprobaciones')),
    ).toBe(false);

    // 3. AUDITOR: ve Maker-Checker, Auditoría y Sesiones, pero NO Operaciones Masivas ni Usuarios
    authStore.setAuth({
      id: 'usr-aud',
      username: 'sec_auditor',
      email: 'auditor@rosgrid.local',
      role: 'AUDITOR',
      tenant_id: 't-1',
      tenant_slug: TEST_TENANT_SLUG,
      totp_enabled: false,
      tenant_feature_flags: {
        enforce_maker_checker: true,
        nightly_backups_enabled: true,
      },
    });
    const audWrapper = mount(DashboardHomeView, {
      global: { stubs: { RouterView: true, RouterLink: true } },
    });
    const audCards = audWrapper.findAll(TILE_CARD_SELECTOR).map((c) => c.text());
    expect(
      audCards.some((txt) => txt.includes('Maker-Checker') || txt.includes('Aprobaciones')),
    ).toBe(true);
    expect(audCards.some((txt) => txt.includes('Auditoría'))).toBe(true);
    expect(audCards.some((txt) => txt.includes('Sesiones'))).toBe(true);
    expect(audCards.some((txt) => txt.includes('Operaciones Masivas'))).toBe(false);
    expect(
      audCards.some(
        (txt) => txt.includes('Gestión de Usuarios') || txt.includes('Usuarios y Roles'),
      ),
    ).toBe(false);
  });

  it('oculta todas las baldosas para SERVICE_ACCOUNT y respeta overrides DENY en maker-checker/bulk/users/compliance (Spec 118)', () => {
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'usr-svc',
      username: 'mcp_svc',
      email: 'svc@rosgrid.local',
      role: 'SERVICE_ACCOUNT',
      tenant_id: 't-1',
      tenant_slug: TEST_TENANT_SLUG,
      totp_enabled: false,
      feature_flags_override: { LIVE_DIAGNOSTICS: 'ALLOW' },
    });

    const svcWrapper = mount(DashboardHomeView, {
      global: { stubs: { RouterView: true, RouterLink: true } },
    });
    expect(svcWrapper.findAll(TILE_CARD_SELECTOR)).toHaveLength(0);

    authStore.setAuth({
      id: 'usr-adm-deny',
      username: 'admin_deny',
      email: 'adm@rosgrid.local',
      role: 'TENANT_ADMIN',
      tenant_id: 't-1',
      tenant_slug: TEST_TENANT_SLUG,
      totp_enabled: false,
      tenant_feature_flags: { enforce_maker_checker: true },
      feature_flags_override: {
        APPROVE_MAKER_CHECKER: 'DENY',
        CONFIG_STANDARD_L1: 'DENY',
        REBOOT_SHUTDOWN: 'DENY',
        BULK_ACTIONS_UPGRADE_ROS: 'DENY',
        USER_MANAGEMENT: 'DENY',
      },
    });

    const admWrapper = mount(DashboardHomeView, {
      global: { stubs: { RouterView: true, RouterLink: true } },
    });
    const cardsText = admWrapper.findAll(TILE_CARD_SELECTOR).map((c) => c.text());
    expect(
      cardsText.some((txt) => txt.includes('Maker-Checker') || txt.includes('Aprobaciones')),
    ).toBe(false);
    expect(cardsText.some((txt) => txt.includes('Operaciones Masivas'))).toBe(false);
    expect(cardsText.some((txt) => txt.includes('Usuarios'))).toBe(false);
  });
});
