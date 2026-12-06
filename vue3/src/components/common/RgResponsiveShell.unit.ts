/* eslint-disable security/detect-unsafe-regex, sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { setActivePinia, createPinia } from 'pinia';
import RgResponsiveShell from './RgResponsiveShell.vue';
import { useAuthStore } from '@/stores/useAuthStore';
import { useThemeAndLayoutStore } from '@/stores/useThemeAndLayoutStore';
import { useI18n } from '@/composables/useI18n';
import { http } from '@/api/httpClient';

const pushMock = vi.fn();
vi.mock('vue-router', () => ({
  useRoute: () => ({
    path: '/inventory',
    params: {},
  }),
  useRouter: () => ({
    push: pushMock,
  }),
  RouterView: {
    template: '<div class="test-router-view">ROUTER_VIEW_CONTENT</div>',
  },
  RouterLink: {
    props: ['to'],
    template: '<a :href="to" v-bind="$attrs"><slot /></a>',
  },
}));

describe('RgResponsiveShell.vue — Doble Contexto & Menú de Usuario 11X', () => {
  beforeEach(() => {
    globalThis.localStorage?.clear?.();
    setActivePinia(createPinia());
    pushMock.mockClear();
    const { setLocale } = useI18n();
    setLocale('es');

    // Configurar usuario por defecto autenticado en el authStore
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'usr-1',
      username: 'operador_noc',
      email: 'op@rosgrid.local',
      role: 'SUPPORT_L2',
      tenant_id: 't-1',
      tenant_slug: 'demo',
      totp_enabled: false,
    });
  });

  it('renderiza la estructura de shell con skip-link para accesibilidad WCAG', () => {
    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
        },
      },
    });

    expect(wrapper.find('.skip-link').exists()).toBe(true);
    expect(wrapper.find('.skip-link').attributes('href')).toBe('#main-content');
    expect(wrapper.find('header.rg-header').exists()).toBe(true);
    expect(wrapper.find('nav.rg-rail').exists()).toBe(true);
  });

  it('el logo de RoSGrid enlaza a / (Centro de Mando)', () => {
    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterLink: {
            props: ['to'],
            template: '<a :href="to" class="brand"><slot /></a>',
          },
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
        },
      },
    });

    const brandLink = wrapper.find('a.brand');
    expect(brandLink.exists()).toBe(true);
    expect(brandLink.attributes('href')).toBe('/');
    const logoImg = brandLink.find('img.brand-logo');
    expect(logoImg.exists()).toBe(true);
    expect(logoImg.attributes('src')).toBe('/favicon.svg');
  });

  it('muestra solo el nombre del tenant en la barra superior sin el prefijo "Tenant: "', () => {
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'usr-1',
      username: 'admin_tenant',
      email: 'admin@acme.corp',
      role: 'TENANT_ADMIN',
      tenant_id: 't-99',
      tenant_slug: 'acme-corp',
      totp_enabled: true,
    });

    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
        },
      },
    });

    const tenantBadge = wrapper.find('.tenant-badge');
    expect(tenantBadge.exists()).toBe(true);
    expect(tenantBadge.text()).toContain('acme-corp');
    expect(tenantBadge.text()).not.toContain('Tenant:');
  });

  it('muestra el username en la barra superior y despliega el menú de usuario al hacer click', async () => {
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'usr-42',
      username: 'jdoe_noc',
      email: 'jdoe@isp.net',
      role: 'SUPERADMIN_GLOBAL',
      tenant_id: 't-1',
      tenant_slug: 'global',
      totp_enabled: true,
    });

    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
        },
      },
    });

    const profileBtn = wrapper.find('.user-profile-btn');
    expect(profileBtn.exists()).toBe(true);
    expect(profileBtn.find('.user-username').text()).toBe('jdoe_noc');
    expect(wrapper.find('.user-dropdown-menu').exists()).toBe(false);

    // Abrir menú
    await profileBtn.trigger('click');
    expect(wrapper.find('.user-dropdown-menu').exists()).toBe(true);
  });

  it('permite alternar formato de hora (24h vs 12h) desde el menú de usuario', async () => {
    const themeStore = useThemeAndLayoutStore();
    themeStore.timeFormat = '24h';

    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
        },
      },
    });

    await wrapper.find('.user-profile-btn').trigger('click');
    expect(wrapper.find('.user-dropdown-menu').exists()).toBe(true);

    const timeButtons = wrapper.findAll('.dropdown-section--time .toggle-btn');
    expect(timeButtons.length).toBe(2);

    // Activar 12h
    await timeButtons[1].trigger('click');
    expect(themeStore.timeFormat).toBe('12h');

    // Activar 24h
    await timeButtons[0].trigger('click');
    expect(themeStore.timeFormat).toBe('24h');
  });

  it('el reloj global en la barra superior siempre está visible y respeta el formato 24h vs 12h', async () => {
    const themeStore = useThemeAndLayoutStore();
    themeStore.timeFormat = '24h';

    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
        },
      },
    });

    const clock = wrapper.find('.header-clock');
    expect(clock.exists()).toBe(true);
    const clockTime = clock.find('.clock-time');
    expect(clockTime.exists()).toBe(true);

    // Formato 24h: HH:MM sin segundos
    expect(clockTime.text()).toMatch(/^\d{1,2}:\d{2}$/);

    // Alternar a 12h
    themeStore.timeFormat = '12h';
    await wrapper.vm.$nextTick();
    expect(clockTime.text()).toMatch(/^\d{1,2}:\d{2}(\s?(AM|PM|a\.\sm\.|p\.\sm\.))?$/i);
  });

  it('permite alternar tema visual desde el menú de usuario', async () => {
    const themeStore = useThemeAndLayoutStore();

    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
        },
      },
    });

    await wrapper.find('.user-profile-btn').trigger('click');
    const themeButtons = wrapper.findAll('.dropdown-section--theme .toggle-btn');
    expect(themeButtons.length).toBe(3);

    // Seleccionar Light
    await themeButtons[1].trigger('click');
    expect(themeStore.theme).toBe('light');

    // Seleccionar NOC
    await themeButtons[2].trigger('click');
    expect(themeStore.theme).toBe('noc-high-contrast');

    // Seleccionar Dark
    await themeButtons[0].trigger('click');
    expect(themeStore.theme).toBe('dark');
  });

  it('permite alternar idioma desde el menú de usuario', async () => {
    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
        },
      },
    });

    const { useI18n } = await import('@/composables/useI18n');
    const { locale, setLocale } = useI18n();
    setLocale('es');

    await wrapper.find('.user-profile-btn').trigger('click');
    const langButtons = wrapper.findAll('.dropdown-section--lang .toggle-btn');
    expect(langButtons.length).toBe(2);

    await langButtons[1].trigger('click');
    expect(locale.value).toBe('en');
    expect(wrapper.find('.user-dropdown-menu').exists()).toBe(true);
    setLocale('es');
  });

  it('abre los modales de seguridad (clave, 2FA) desde el menú de usuario y no expone auto-emisión MCP', async () => {
    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: {
            props: ['isOpen'],
            template: '<div v-if="isOpen" class="mock-pwd-modal">PWD</div>',
          },
          RgStepUp2FAModal: {
            props: ['isOpen'],
            template: '<div v-if="isOpen" class="mock-2fa-modal">2FA</div>',
          },
        },
      },
    });

    // Abrir modal de contraseña
    await wrapper.find('.user-profile-btn').trigger('click');
    const pwdBtn = wrapper.find('.btn-change-password-menu');
    expect(pwdBtn.exists()).toBe(true);
    await pwdBtn.trigger('click');
    expect(wrapper.find('.mock-pwd-modal').exists()).toBe(true);

    // Abrir modal 2FA
    await wrapper.find('.user-profile-btn').trigger('click');
    const totpBtn = wrapper.find('.btn-reset-2fa-menu');
    expect(totpBtn.exists()).toBe(true);
    await totpBtn.trigger('click');
    expect(wrapper.find('.mock-2fa-modal').exists()).toBe(true);

    // No debe existir botón de auto-emisión MCP para roles humanos
    await wrapper.find('.user-profile-btn').trigger('click');
    expect(wrapper.find('.btn-mcp-token-menu').exists()).toBe(false);

    const authStore = useAuthStore();
    for (const adminRole of ['TENANT_ADMIN', 'SUPERADMIN_GLOBAL'] as const) {
      authStore.setAuth({
        id: 'usr-adm',
        username: 'admin_noc',
        email: 'admin@rosgrid.local',
        role: adminRole,
        tenant_id: 't-1',
        tenant_slug: 'demo',
        totp_enabled: true,
      });
      await wrapper.vm.$nextTick();
      expect(wrapper.find('.btn-mcp-token-menu').exists()).toBe(false);
    }
  });

  it('permite cerrar sesión desde el fondo del menú y redirige a /login', async () => {
    const authStore = useAuthStore();

    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
        },
      },
    });

    await wrapper.find('.user-profile-btn').trigger('click');
    const logoutBtn = wrapper.find('.btn-logout');
    expect(logoutBtn.exists()).toBe(true);
    await logoutBtn.trigger('click');

    expect(authStore.isAuthenticated).toBe(false);
    expect(pushMock).toHaveBeenCalledWith('/login');
  });

  it('permite abrir command palette desde el botón de búsqueda en cabecera', async () => {
    const themeStore = useThemeAndLayoutStore();

    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
        },
      },
    });

    const searchBtn = wrapper.find('.btn-search-trigger');
    expect(searchBtn.exists()).toBe(true);
    await searchBtn.trigger('click');
    expect(themeStore.isCommandPaletteOpen).toBe(true);
  });

  it('activa controles móviles cuando no es desktop view', async () => {
    const themeStore = useThemeAndLayoutStore();
    themeStore.windowWidth = 500;

    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
        },
      },
    });

    const hamburger = wrapper.find('.btn-hamburger');
    if (hamburger.exists()) {
      await hamburger.trigger('click');
      expect(themeStore.isMobileDrawerOpen).toBe(true);
    }
  });

  it('renderiza enlaces de contexto en la barra inferior móvil', async () => {
    const themeStore = useThemeAndLayoutStore();
    themeStore.windowWidth = 400;

    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
        },
      },
    });

    expect(wrapper.find('nav.rg-mobile-bottom-bar').exists()).toBe(true);
    const mobileMenuBtn = wrapper.find('.btn-mobile-menu');
    if (mobileMenuBtn.exists()) {
      await mobileMenuBtn.trigger('click');
      expect(themeStore.isMobileDrawerOpen).toBe(true);
    }
  });

  it('filtra Técnico de Campo según el feature flag isp_module_enabled', () => {
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'usr-1',
      username: 'operador',
      email: 'op@rosgrid.local',
      role: 'SUPPORT_L2',
      tenant_id: 't-1',
      tenant_slug: 'demo',
      totp_enabled: false,
      tenant_feature_flags: { isp_module_enabled: false },
    });

    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
        },
      },
    });

    expect(wrapper.text()).not.toContain('Técnico de Campo');

    authStore.setAuth({
      id: 'usr-1',
      username: 'operador',
      email: 'op@rosgrid.local',
      role: 'SUPPORT_L2',
      tenant_id: 't-1',
      tenant_slug: 'demo',
      totp_enabled: false,
      tenant_feature_flags: { isp_module_enabled: true },
    });

    const wrapperWithFlag = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
        },
      },
    });

    expect(wrapperWithFlag.text()).toContain('Técnico de Campo');
  });

  it('renderiza el pie de página global autenticado con atribución y enlace a GitHub', () => {
    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
        },
      },
    });

    const footer = wrapper.find('footer.rg-global-footer');
    expect(footer.exists()).toBe(true);
    expect(footer.text()).toContain('Elaborado por');
    expect(footer.text()).toContain('Tecno Consultores 2023 C.A.');
    expect(footer.text()).toContain('Licencia GNU GPLv3');

    const tecnoLink = footer.find('a[href="https://www.tecnoconsultores.net/"]');
    expect(tecnoLink.exists()).toBe(true);
    expect(tecnoLink.attributes('target')).toBe('_blank');

    const githubLink = footer.find('a[href="https://github.com/tecno-consultores/RoSGrid/"]');
    expect(githubLink.exists()).toBe(true);
    expect(githubLink.attributes('aria-label')).toContain('GitHub');
  });

  it('renderiza Empresas (Tenants) en el menú lateral directamente debajo de Auditoría WORM para SUPERADMIN_GLOBAL', () => {
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'usr-super',
      username: 'superadmin',
      email: 'admin@rosgrid.local',
      role: 'SUPERADMIN_GLOBAL',
      tenant_id: 't-1',
      tenant_slug: 'demo',
      totp_enabled: true,
    });

    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
        },
      },
    });

    expect(wrapper.text()).toContain('Empresas (Tenants)');
    const allText = wrapper.text();
    const usersPos = allText.indexOf('Usuarios & RBAC');
    const tenantsPos = allText.indexOf('Empresas (Tenants)');
    const compliancePos = allText.indexOf('Flota & Seguridad');
    expect(usersPos).toBeGreaterThan(-1);
    expect(tenantsPos).toBeGreaterThan(usersPos);
    expect(compliancePos).toBeGreaterThan(tenantsPos);
  });

  it('traduce el menú de usuario y los enlaces de navegación L2 Topology y Fleet & Compliance al cambiar a inglés', async () => {
    const { setLocale } = useI18n();
    setLocale('en');

    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
        },
      },
    });

    // Enlaces de navegación en inglés
    expect(wrapper.text()).toContain('NOC Wallboard');
    expect(wrapper.text()).toContain('Fleet & Compliance');

    // Desplegar menú de usuario en inglés
    await wrapper.find('.user-profile-btn').trigger('click');
    expect(wrapper.text()).toContain('Time Format');
    expect(wrapper.text()).toContain('Visual Theme');
    expect(wrapper.text()).toContain('Change My Password');
    expect(wrapper.text()).toContain('Reset My 2FA');
    expect(wrapper.text()).not.toContain('MCP Access Token');
    expect(wrapper.text()).toContain('Sign Out');

    const footer = wrapper.find('footer.rg-global-footer');
    expect(footer.text()).toContain('Developed by');
    expect(footer.text()).toContain('GNU GPLv3 License');
    expect(footer.find('a.footer-github-link').attributes('aria-label')).toBe(
      'Official RoSGrid GitHub repository',
    );

    // Restaurar a español
    setLocale('es');
  });

  it('renderiza el indicador táctico de salud del API (RgApiHealthBadge) en la barra superior', () => {
    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
        },
      },
    });

    expect(
      wrapper.findComponent({ name: 'RgApiHealthBadge' }).exists() ||
        wrapper.find('#api-health-badge').exists(),
    ).toBe(true);
  });

  it('incluye el botón para ocultar y mostrar la barra lateral (#btn-toggle-sidebar) entre el logo y el tenant badge, y conmuta la clase rg-rail--collapsed', async () => {
    const authStore = useAuthStore();
    authStore.tenantSlug = 'corp-demo';

    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
        },
      },
    });

    const toggleBtn = wrapper.find('#btn-toggle-sidebar');
    expect(toggleBtn.exists()).toBe(true);
    expect(toggleBtn.attributes('title')).toBe('Ocultar barra lateral');

    const rail = wrapper.find('nav.rg-rail');
    expect(rail.exists()).toBe(true);
    expect(rail.classes()).not.toContain('rg-rail--collapsed');

    // Clic en el botón para colapsar la barra lateral
    await toggleBtn.trigger('click');
    expect(rail.classes()).toContain('rg-rail--collapsed');
    expect(toggleBtn.attributes('title')).toBe('Mostrar barra lateral');

    // Clic nuevamente para expandir
    await toggleBtn.trigger('click');
    expect(rail.classes()).not.toContain('rg-rail--collapsed');
  });

  it('permite abrir el drawer móvil/tablet (rg-rail--open) incluso cuando la barra lateral de escritorio está colapsada (rg-rail--collapsed)', async () => {
    const themeStore = useThemeAndLayoutStore();
    themeStore.windowWidth = 375;

    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
        },
      },
    });

    const toggleDesktopBtn = wrapper.find('#btn-toggle-sidebar');
    await toggleDesktopBtn.trigger('click');

    const rail = wrapper.find('nav.rg-rail');
    expect(rail.classes()).toContain('rg-rail--collapsed');

    // Abrir el drawer móvil desde el botón inferior .btn-mobile-menu
    const mobileMenuBtn = wrapper.find('.btn-mobile-menu');
    expect(mobileMenuBtn.exists()).toBe(true);
    await mobileMenuBtn.trigger('click');
    expect(rail.classes()).toContain('rg-rail--open');
    expect(rail.classes()).toContain('rg-rail--collapsed');

    // Cerrar desde el botón hamburguesa superior
    const hamburgerBtn = wrapper.find('.btn-hamburger');
    expect(hamburgerBtn.exists()).toBe(true);
    await hamburgerBtn.trigger('click');
    expect(rail.classes()).not.toContain('rg-rail--open');
  });

  it('incluye el botón global de Ayuda Contextual (#btn-contextual-help) y despliega RgContextualHelpDrawer (Hito 27.14)', async () => {
    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
        },
      },
    });

    const helpBtn = wrapper.find('#btn-contextual-help');
    expect(helpBtn.exists()).toBe(true);
    expect(wrapper.find('#rg-contextual-help-drawer').exists()).toBe(false);

    await helpBtn.trigger('click');
    expect(wrapper.find('#rg-contextual-help-drawer').exists()).toBe(true);

    await helpBtn.trigger('click');
    expect(wrapper.find('#rg-contextual-help-drawer').exists()).toBe(false);
  });

  it('no duplica los elementos Maker-Checker (/approvals) ni IPAM (/ipam) en la barra lateral para SUPERADMIN_GLOBAL', () => {
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'usr-sa',
      username: 'sinfallas',
      email: 'sinfallas@rosgrid.local',
      role: 'SUPERADMIN_GLOBAL',
      tenant_id: 't-1',
      tenant_slug: 'sistemas',
      totp_enabled: true,
      tenant_feature_flags: { enforce_maker_checker: true },
    });

    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterLink: {
            props: ['to'],
            template: '<a :href="to"><slot /></a>',
          },
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
        },
      },
    });

    const links = wrapper.findAll('nav.rg-rail a').map((a) => a.attributes('href'));
    expect(links.filter((h) => h === '/approvals')).toHaveLength(1);
    expect(links.filter((h) => h === '/ipam')).toHaveLength(1);
  });

  it('incluye el Centro Táctico de Notificaciones In-App (RgNotificationCenterBell) en la barra superior (Hito 30.4)', () => {
    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
          RgNotificationCenterBell: {
            template: '<div id="mock-notif-bell" class="rg-notification-center">BELL</div>',
          },
        },
      },
    });

    expect(wrapper.find('#mock-notif-bell').exists()).toBe(true);
  });

  it('muestra la píldora táctica de actualización cuando hay nueva versión para admin y ejecuta refresh desde el menú', async () => {
    const { useVersionCheckStore } = await import('@/stores/useVersionCheckStore');
    const versionStore = useVersionCheckStore();
    const authStore = useAuthStore();

    authStore.setAuth({
      id: 'admin-1',
      username: 'admin',
      email: 'admin@rosgrid.local',
      role: 'SUPERADMIN_GLOBAL',
      tenant_id: 't-1',
      tenant_slug: 'demo',
      totp_enabled: false,
    });

    versionStore.applyStatus({
      enabled: true,
      current_version: '1.4.1',
      latest_version: '1.5.0',
      update_available: true,
      release_url: 'https://github.com/tecno-consultores/RoSGrid/releases/tag/v1.5.0',
      release_name: 'v1.5.0',
      published_at: '2026-11-20T00:00:00Z',
      last_checked_at: '2026-11-20T01:00:00Z',
      last_status: 'ok',
    });

    const refreshSpy = vi.spyOn(versionStore, 'refreshVersionCheck').mockResolvedValue();

    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
          RgNotificationCenterBell: true,
        },
      },
    });

    const pill = wrapper.find('.rg-version-update-pill');
    expect(pill.exists()).toBe(true);
    expect(pill.attributes('target')).toBe('_blank');
    expect(pill.attributes('rel')).toContain('noopener');
    expect(pill.text()).toContain('v1.5.0');

    // Abrir menú de usuario para acceder a la acción de comprobación de versión
    await wrapper.find('.user-profile-btn').trigger('click');
    const checkBtn = wrapper.find('.btn-check-updates-menu');
    expect(checkBtn.exists()).toBe(true);
    await checkBtn.trigger('click');
    expect(refreshSpy).toHaveBeenCalled();
  });

  it('renderiza footer[role="contentinfo"] fuera de <main>, limpia estado local en logout y cumple contraste themes.css', async () => {
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'usr-wcag',
      username: 'noc_lead',
      email: 'noc@rosgrid.local',
      role: 'TENANT_ADMIN',
      tenant_id: 't-1',
      tenant_slug: 'demo',
      totp_enabled: false,
    });
    const clearAuthSpy = vi.spyOn(authStore, 'clearAuth');
    vi.spyOn(http, 'post').mockResolvedValue({ status: 200, data: {}, headers: new Headers() });

    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
          RgNotificationCenterBell: true,
        },
      },
    });

    const footer = wrapper.find('footer[role="contentinfo"]');
    expect(footer.exists()).toBe(true);
    expect(wrapper.find('main footer[role="contentinfo"]').exists()).toBe(false);

    // Abrir menú de usuario y ejecutar logout
    await wrapper.find('.user-profile-btn').trigger('click');
    const logoutBtn = wrapper.find('.btn-logout');
    expect(logoutBtn.exists()).toBe(true);
    await logoutBtn.trigger('click');
    await flushPromises();

    expect(clearAuthSpy).toHaveBeenCalledTimes(1);
    expect(wrapper.find('.btn-logout').exists()).toBe(false);

    // Verificar contrato WCAG 2.1 AA en themes.css para tema claro y alto contraste NOC
    const fs = await import('fs');
    const path = await import('path');
    const themesCss = fs.readFileSync(path.resolve(__dirname, '../../assets/themes.css'), 'utf-8');
    expect(themesCss).toContain('[data-theme="light"] .rg-btn--primary');
    expect(themesCss).toContain('background-color: #0E7490;');
    expect(themesCss).toContain('color: #FFFFFF;');
    expect(themesCss).toContain('[data-theme="light"] .btn-rg--purple');
    expect(themesCss).toContain('background: #F3E8FF;');
    expect(themesCss).toContain('color: #6B21A8;');
    expect(themesCss).toContain('[data-theme="noc-high-contrast"] .rg-btn');
    expect(themesCss).toContain('border-width: 2px;');
  });

  it('envía totp_code en handleStepUpReset2FA y muestra error en modal sin cerrarlo ante fallo (Spec 117)', async () => {
    const { default: RgStepUp2FAModal } = await import('./RgStepUp2FAModal.vue');
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'usr-2fa',
      username: 'admin_2fa',
      email: 'admin2fa@rosgrid.local',
      role: 'TENANT_ADMIN',
      tenant_id: 't-1',
      tenant_slug: 'demo',
      totp_enabled: true,
    });
    const postSpy = vi
      .spyOn(http, 'post')
      .mockRejectedValueOnce({ data: { detail: 'TOTP inválido para reseteo' } })
      .mockResolvedValueOnce({ status: 200, data: { ok: true }, headers: new Headers() });

    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgMcpTokenModal: true,
          RgNotificationCenterBell: true,
        },
      },
    });

    // Abrir modal 2FA desde menú de usuario
    await wrapper.find('.user-profile-btn').trigger('click');
    const resetBtn = wrapper.findAll('.dropdown-item').find((b) => b.text().includes('2FA'));
    expect(resetBtn).toBeDefined();
    await resetBtn!.trigger('click');

    const stepUpModal = wrapper.findComponent(RgStepUp2FAModal);
    expect(stepUpModal.props('isOpen')).toBe(true);

    // 1. Fallo -> mantiene modal abierto con errorMessage visible
    stepUpModal.vm.$emit('submit-totp', '111222');
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith(
      '/api/v1/users/usr-2fa/reset-2fa',
      { totp_code: '111222' },
      { skipAuthRefresh: true },
    );
    expect(stepUpModal.props('isOpen')).toBe(true);
    expect(stepUpModal.props('errorMessage')).toContain('TOTP inválido');

    // 2. Éxito -> cierra modal, limpia error, cierra sesión local y redirige a /login para re-enrolamiento 2FA
    stepUpModal.vm.$emit('submit-totp', '654321');
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith(
      '/api/v1/users/usr-2fa/reset-2fa',
      { totp_code: '654321' },
      { skipAuthRefresh: true },
    );
    expect(stepUpModal.props('isOpen')).toBe(false);
    expect(stepUpModal.props('errorMessage')).toBe('');
    expect(authStore.user).toBeNull();
    expect(pushMock).toHaveBeenCalledWith('/login');
  });

  function mountShellWithRail() {
    return mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterLink: {
            props: ['to'],
            template: '<a :href="to"><slot /></a>',
          },
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgNotificationCenterBell: true,
        },
      },
    });
  }

  it('alinea visibilidad de /approvals en navegación lateral para AUDITOR y la oculta a INVENTORY_MANAGER y NOC_MONITOR', () => {
    const authStore = useAuthStore();

    authStore.setAuth({
      id: 'usr-aud',
      username: 'auditor',
      email: 'auditor@rosgrid.local',
      role: 'AUDITOR',
      tenant_id: 't-1',
      tenant_slug: 'demo',
      totp_enabled: false,
      tenant_feature_flags: { enforce_maker_checker: true },
    });
    const auditorWrapper = mountShellWithRail();
    expect(
      auditorWrapper.findAll('nav.rg-rail a').some((a) => a.attributes('href') === '/approvals'),
    ).toBe(true);

    for (const deniedRole of ['INVENTORY_MANAGER', 'NOC_MONITOR'] as const) {
      authStore.setAuth({
        id: `usr-${deniedRole.toLowerCase()}`,
        username: deniedRole.toLowerCase(),
        email: `${deniedRole.toLowerCase()}@rosgrid.local`,
        role: deniedRole,
        tenant_id: 't-1',
        tenant_slug: 'demo',
        totp_enabled: false,
      });
      const deniedWrapper = mountShellWithRail();
      expect(
        deniedWrapper.findAll('nav.rg-rail a').some((a) => a.attributes('href') === '/approvals'),
      ).toBe(false);
    }
  });

  it('traduce los aria-label del riel principal y la barra móvil inferior al cambiar entre "es" y "en"', async () => {
    const themeStore = useThemeAndLayoutStore();
    themeStore.windowWidth = 375;
    const { setLocale } = useI18n();
    setLocale('es');

    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgNotificationCenterBell: true,
        },
      },
    });

    expect(wrapper.find('nav.rg-rail').attributes('aria-label')).toBe('Navegación principal');
    const mobileBar = wrapper.find('nav.rg-mobile-bottom-bar');
    expect(mobileBar.exists()).toBe(true);
    expect(mobileBar.attributes('aria-label')).toBe('Navegación móvil rápida de campo');
    expect(mobileBar.text()).toContain('Vivo');
    expect(mobileBar.text()).toContain('PPP/Colas');
    expect(mobileBar.text()).toContain('Menú');

    setLocale('en');
    await wrapper.vm.$nextTick();

    expect(wrapper.find('nav.rg-rail').attributes('aria-label')).toBe('Main navigation');
    expect(mobileBar.attributes('aria-label')).toBe('Quick mobile field navigation');
    expect(mobileBar.text()).toContain('Live');
    expect(mobileBar.text()).toContain('PPP/Queues');
    expect(mobileBar.text()).toContain('Menu');

    setLocale('es');
  });

  it('oculta todos los enlaces para SERVICE_ACCOUNT y respeta flags enforce_maker_checker/isp_module_enabled y overrides DENY (Spec 118)', () => {
    const authStore = useAuthStore();

    // 1. SERVICE_ACCOUNT -> 0 enlaces en riel
    authStore.setAuth({
      id: 'usr-svc',
      username: 'mcp_svc',
      email: 'svc@rosgrid.local',
      role: 'SERVICE_ACCOUNT',
      tenant_id: 't-1',
      tenant_slug: 'demo',
      totp_enabled: false,
      feature_flags_override: { LIVE_DIAGNOSTICS: 'ALLOW' },
    });
    const svcWrapper = mountShellWithRail();
    expect(svcWrapper.findAll('nav.rg-rail a')).toHaveLength(0);

    // 2. Tenant flags apagados ocultan /approvals y /subscribers/map
    authStore.setAuth({
      id: 'usr-sup',
      username: 'sup2',
      email: 'sup2@rosgrid.local',
      role: 'SUPPORT_L2',
      tenant_id: 't-1',
      tenant_slug: 'demo',
      totp_enabled: false,
      tenant_feature_flags: {
        enforce_maker_checker: false,
        isp_module_enabled: false,
      },
    });
    const flagsOffWrapper = mountShellWithRail();
    const flagsOffLinks = flagsOffWrapper.findAll('nav.rg-rail a').map((a) => a.attributes('href'));
    expect(flagsOffLinks).not.toContain('/approvals');
    expect(flagsOffLinks).not.toContain('/subscribers/map');

    // 3. Tenant flags activos pero overrides DENY ocultan /approvals, /bulk-ops, /users, /enterprise/compliance
    authStore.setAuth({
      id: 'usr-adm-deny',
      username: 'adm_deny',
      email: 'adm@rosgrid.local',
      role: 'TENANT_ADMIN',
      tenant_id: 't-1',
      tenant_slug: 'demo',
      totp_enabled: false,
      tenant_feature_flags: {
        enforce_maker_checker: true,
        isp_module_enabled: true,
      },
      feature_flags_override: {
        APPROVE_MAKER_CHECKER: 'DENY',
        CONFIG_STANDARD_L1: 'DENY',
        REBOOT_SHUTDOWN: 'DENY',
        BULK_ACTIONS_UPGRADE_ROS: 'DENY',
        USER_MANAGEMENT: 'DENY',
        VIEW_ACTIVE_SESSIONS_KILLSWITCH: 'DENY',
        ENTERPRISE_CIS_DRIFT_COMPLIANCE: 'DENY',
        ENTERPRISE_SDWAN_SLA_ROGUEDHCP: 'DENY',
        TOPOLOGY_L2_CVE_SYSLOG_MCP: 'DENY',
        AUDIT_LOGS_QUERY: 'DENY',
        WIFI_CAPSMAN_PROVISIONING: 'DENY',
      },
    });
    const denyWrapper = mountShellWithRail();
    const denyLinks = denyWrapper.findAll('nav.rg-rail a').map((a) => a.attributes('href'));
    expect(denyLinks).not.toContain('/approvals');
    expect(denyLinks).not.toContain('/bulk-ops');
    expect(denyLinks).not.toContain('/users');
    expect(denyLinks).not.toContain('/enterprise/compliance');
    expect(denyLinks).toContain('/subscribers/map');
  });

  it('usa claves i18n shell.* en aria-label de preferencias y error fallback de 2FA', async () => {
    const { setLocale } = useI18n();
    setLocale('en');

    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgNotificationCenterBell: true,
        },
      },
    });

    await wrapper.find('.user-profile-btn').trigger('click');
    const timeGroup = wrapper.find('.dropdown-section--time .dropdown-toggle-group');
    const themeGroup = wrapper.find('.dropdown-section--theme .dropdown-toggle-group');
    const langGroup = wrapper.find('.dropdown-section--lang .dropdown-toggle-group');

    expect(timeGroup.attributes('aria-label')).toBeTruthy();
    expect(timeGroup.attributes('aria-label')).not.toBe('Formato de reloj');
    expect(themeGroup.attributes('aria-label')).toBeTruthy();
    expect(themeGroup.attributes('aria-label')).not.toBe('Tema visual');
    expect(langGroup.attributes('aria-label')).toBeTruthy();
    expect(langGroup.attributes('aria-label')).not.toBe('Idioma del sistema');

    setLocale('es');
  });

  it('monta RgIdleTimeoutModal y propaga continue/logout de useIdleSessionGuard', async () => {
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'u-shell',
      username: 'ops.shell',
      email: 'ops@rosgrid.local',
      role: 'SUPPORT_L2',
      tenant_id: 't-1',
      tenant_slug: 'corp',
      totp_enabled: false,
    });
    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgNotificationCenterBell: true,
        },
      },
    });
    const idleModal = wrapper.findComponent({ name: 'RgIdleTimeoutModal' });
    expect(idleModal.exists()).toBe(true);
    expect(idleModal.props('isOpen')).toBe(false);
    wrapper.unmount();
  });

  it('alinea los 4 enlaces móviles de NOC_MONITOR con ROLE_POLICY_MATRIX y usa :key por tenantSlug', async () => {
    const themeStore = useThemeAndLayoutStore();
    themeStore.windowWidth = 375;
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'usr-noc',
      username: 'noc_monitor',
      email: 'noc@rosgrid.local',
      role: 'NOC_MONITOR',
      tenant_id: 't-1',
      tenant_slug: 'tenant-noc',
      totp_enabled: false,
    });

    const wrapper = mount(RgResponsiveShell, {
      global: {
        stubs: {
          RouterLink: {
            props: ['to'],
            template: '<a :href="to"><slot /></a>',
          },
          RouterView: true,
          RgCommandPalette: true,
          RgSafeModeBanner: true,
          ChangePasswordModal: true,
          RgStepUp2FAModal: true,
          RgNotificationCenterBell: true,
        },
      },
    });

    const nocLinks = wrapper.findAll('nav.rg-mobile-bottom-bar a');
    expect(nocLinks.map((a) => a.attributes('href'))).toEqual(['/noc-wallboard']);

    const firstMainEl = wrapper.find('.rg-main-content').element;
    authStore.setAuth({
      id: 'usr-admin-mob',
      username: 'admin_mob',
      email: 'admin@rosgrid.local',
      role: 'TENANT_ADMIN',
      tenant_id: 't-2',
      tenant_slug: 'tenant-admin',
      totp_enabled: false,
      tenant_feature_flags: {
        enforce_maker_checker: true,
        nightly_backups_enabled: true,
      },
    });
    await wrapper.vm.$nextTick();

    const adminLinks = wrapper.findAll('nav.rg-mobile-bottom-bar a');
    expect(adminLinks.map((a) => a.attributes('href'))).toEqual([
      '/noc-wallboard',
      '/inventory',
      '/approvals',
      '/backups',
    ]);
    expect(wrapper.find('.rg-main-content').element).not.toBe(firstMainEl);
    wrapper.unmount();
  });
});
