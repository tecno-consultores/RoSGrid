// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import RgNotificationCenterBell from './RgNotificationCenterBell.vue';
import RgApiHealthBadge from './RgApiHealthBadge.vue';
import TenantModulesAuditTab from '@/components/admin/TenantModulesAuditTab.vue';
import { useAuthStore } from '@/stores/useAuthStore';
import { useInventoryStore } from '@/stores/useInventoryStore';
import { useNocEventsStore } from '@/stores/useNocEventsStore';
import { useVersionCheckStore } from '@/stores/useVersionCheckStore';
import { useApiHeartbeatStore } from '@/stores/useApiHeartbeatStore';
import { useI18n } from '@/composables/useI18n';
import { http } from '@/api/httpClient';

const mockPush = vi.fn();
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: mockPush }),
}));

const EV_CLICK = 'click';
const SEL_BELL_BTN = '#btn-notification-bell';
const SEL_POPOVER = '#rg-notification-popover';
const URL_APPROVALS = '/api/v1/operations/approvals';
const GITHUB_REL_URL = 'https://github.com/tecno-consultores/RoSGrid/releases/tag/v1.4.0';
const TENANT_UUID = '11111111-2222-3333-4444-555555555555';
const ROLE_TA = 'TENANT_ADMIN';
const IP_TENANT = '10.0.0.2';
const CAT_GOV = 'GOVERNANCE';
const ACT_AUD = 'AUDIT';

describe('RgNotificationCenterBell, RgApiHealthBadge & TenantModulesAuditTab — Ramas', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    mockPush.mockReset();
    globalThis.localStorage?.clear?.();
    useI18n().setLocale('es');
  });

  afterEach(() => {
    useI18n().setLocale('es');
  });

  it('RgNotificationCenterBell — empty state, tabs, TOFU, AudioContext y Alt+N/Esc', async () => {
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'usr-l3',
      username: 'sup_l3',
      email: 'l3@rosgrid.local',
      role: 'SUPPORT_L3',
      tenant_id: 't-1',
      tenant_slug: 'corp',
      totp_enabled: false,
      tenant_feature_flags: { enforce_maker_checker: true },
    });

    const closeAudioSpy = vi.fn().mockResolvedValue(undefined);
    const resumeAudioSpy = vi.fn().mockResolvedValue(undefined);
    class MockAudioContext {
      state = 'suspended';
      currentTime = 0;
      destination = {};
      resume = resumeAudioSpy;
      close = closeAudioSpy;
      createOscillator() {
        return {
          type: 'sine',
          frequency: { setValueAtTime: vi.fn() },
          connect: vi.fn(),
          start: vi.fn(),
          stop: vi.fn(),
        };
      }
      createGain() {
        return {
          gain: { setValueAtTime: vi.fn(), exponentialRampToValueAtTime: vi.fn() },
          connect: vi.fn(),
        };
      }
    }
    vi.stubGlobal('AudioContext', MockAudioContext);

    const bcInstances: Array<{
      onmessage: (() => void) | null;
      postMessage: ReturnType<typeof vi.fn>;
      close: ReturnType<typeof vi.fn>;
    }> = [];
    const MockBroadcastChannel = vi.fn().mockImplementation(() => {
      const ch = {
        onmessage: null as (() => void) | null,
        postMessage: vi.fn(),
        close: vi.fn(),
      };
      bcInstances.push(ch);
      return ch;
    });
    vi.stubGlobal('BroadcastChannel', MockBroadcastChannel);

    const getSpy = vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      headers: new Headers(),
      data: [],
    } as never);

    const wrapperEmpty = mount(RgNotificationCenterBell);
    await flushPromises();

    // Alt+N abre popover y muestra estado vacío (L953-965)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'n', altKey: true }));
    await flushPromises();
    expect(wrapperEmpty.find('.notif-empty-state').exists()).toBe(true);

    // Cambiar pestañas: action, network, ops, all
    await wrapperEmpty.find('#notif-tab-action').trigger(EV_CLICK);
    await wrapperEmpty.find('#notif-tab-network').trigger(EV_CLICK);
    await wrapperEmpty.find('#notif-tab-ops').trigger(EV_CLICK);
    await wrapperEmpty.find('#notif-tab-all').trigger(EV_CLICK);

    // Toggle sonido ON, activar snooze y desactivar snooze
    await wrapperEmpty.find('#btn-notif-toggle-sound').trigger(EV_CLICK);
    await wrapperEmpty.find('#btn-notif-snooze-30m').trigger(EV_CLICK);
    expect(wrapperEmpty.find(SEL_BELL_BTN).text()).toContain('🔕');
    await wrapperEmpty.find('#btn-notif-snooze-30m').trigger(EV_CLICK);
    expect(wrapperEmpty.find(SEL_BELL_BTN).text()).toContain('🔔');

    // Escape cierra popover
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    await flushPromises();
    expect(wrapperEmpty.find(SEL_POPOVER).exists()).toBe(false);

    // Reabrir y cerrar haciendo clic fuera del contenedor
    await wrapperEmpty.find(SEL_BELL_BTN).trigger(EV_CLICK);
    expect(wrapperEmpty.find(SEL_POPOVER).exists()).toBe(true);
    document.dispatchEvent(new MouseEvent(EV_CLICK, { bubbles: true }));
    await flushPromises();
    expect(wrapperEmpty.find(SEL_POPOVER).exists()).toBe(false);

    // Eventos en vivo: maker-checker-updated, tenant-switched y BroadcastChannel.onmessage
    window.dispatchEvent(new Event('rosgrid:maker-checker-updated'));
    window.dispatchEvent(new Event('rosgrid:tenant-switched'));
    bcInstances.at(-1)?.onmessage?.();
    await flushPromises();
    expect(resumeAudioSpy).toHaveBeenCalled();

    wrapperEmpty.unmount();
    expect(closeAudioSpy).toHaveBeenCalled();
    expect(getSpy).toHaveBeenCalledWith(URL_APPROVALS);
  });

  it('RgNotificationCenterBell — TOFU, self-approval, error approve, GitHub y footer', async () => {
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'usr-l3-b',
      username: 'checker_l3',
      email: 'c@rosgrid.local',
      role: ROLE_TA,
      tenant_id: 't-2',
      tenant_slug: 'isp',
      totp_enabled: false,
      tenant_feature_flags: { enforce_maker_checker: true },
    });

    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      headers: new Headers(),
      data: [
        {
          id: 'app-self',
          status: 'AWAITING_APPROVAL',
          justification: 'Cambio propio',
          router_id: 'r-1',
          router_name: 'Core-1',
          requested_by: 'usr-l3-b',
          requested_by_username: 'checker_l3',
          created_at: new Date(Date.now() - 25 * 3600 * 1000).toISOString(),
        },
        {
          id: 'app-other',
          status: 'PENDING',
          justification: 'Cambio ajeno',
          router_id: 'r-2',
          router_name: 'Core-2',
          requested_by: 'usr-other',
          requested_by_username: 'op_l2',
          created_at: new Date(Date.now() - 2 * 3600 * 1000).toISOString(),
        },
      ],
    } as never);

    const invStore = useInventoryStore();
    invStore.routers = [
      {
        id: 'r-tofu',
        display_name: 'R-Tofu',
        ip_address: '10.0.0.9',
        admin_state: 'PRODUCTION',
        is_reachable: true,
        operational_status: 'ONLINE',
        ssl_trust_status: 'FINGERPRINT_MISMATCH',
        last_seen_at: new Date(Date.now() - 120 * 1000).toISOString(),
      } as never,
    ];

    const nocStore = useNocEventsStore();
    nocStore.recentEvents = [
      {
        id: 'ev-crit',
        eventName: 'LINK_DOWN',
        severity: 'CRITICAL',
        message: 'Evento de red: enlace caído',
        timestampIso: new Date(Date.now() - 10 * 1000).toISOString(),
      },
      {
        id: 'ev-maint',
        eventName: 'MAINTENANCE_START',
        type: 'MAINTENANCE',
        severity: 'INFO',
        message: 'Ventana activa',
        timestampIso: 'not-a-date',
      },
    ];

    const verStore = useVersionCheckStore();
    verStore.currentVersion = '1.3.0';
    verStore.latestVersion = '1.4.0';
    verStore.updateAvailable = true;
    verStore.releaseUrl = GITHUB_REL_URL;
    verStore.publishedAt = '';
    verStore.lastCheckedAt = new Date().toISOString();

    const openSpy = vi.spyOn(window, 'open').mockImplementation(() => null);
    vi.spyOn(http, 'post').mockRejectedValueOnce(new Error('Require 2FA'));

    const wrapper = mount(RgNotificationCenterBell);
    await flushPromises();
    await wrapper.find(SEL_BELL_BTN).trigger(EV_CLICK);
    await flushPromises();

    // Debe mostrar notificación TOFU, self-approval y other-approval (con approve)
    expect(wrapper.find(SEL_POPOVER).text()).toContain('Alerta TOFU SSL');
    expect(wrapper.find(SEL_POPOVER).text()).toContain('Nueva versión de RoSGrid');
    const approveBtns = wrapper.findAll('.btn-inline-action--approve');
    expect(approveBtns).toHaveLength(1);

    // Error al aprobar inline redirige a /approvals
    await approveBtns.at(0)?.trigger(EV_CLICK);
    await flushPromises();
    expect(mockPush).toHaveBeenCalledWith('/approvals');

    // Reabrir, hacer Ack en alerta de red y clic en notificación de release (window.open)
    await wrapper.find(SEL_BELL_BTN).trigger(EV_CLICK);
    const ackBtn = wrapper.find('.btn-inline-action--ack');
    expect(ackBtn.exists()).toBe(true);
    await ackBtn.trigger(EV_CLICK);

    const releaseRow = wrapper
      .findAll('.notif-row')
      .find((r) => r.text().includes('Nueva versión de RoSGrid'));
    await releaseRow?.trigger('keydown.enter');
    expect(openSpy).toHaveBeenCalledWith(GITHUB_REL_URL, '_blank', 'noopener,noreferrer');

    // Footer links
    await wrapper.find(SEL_BELL_BTN).trigger(EV_CLICK);
    const footerLinks = wrapper.findAll('.btn-notif-footer-link');
    await footerLinks.at(0)?.trigger(EV_CLICK);
    expect(mockPush).toHaveBeenCalledWith('/approvals');
    await wrapper.find(SEL_BELL_BTN).trigger(EV_CLICK);
    await wrapper.findAll('.btn-notif-footer-link').at(1)?.trigger(EV_CLICK);
    expect(mockPush).toHaveBeenCalledWith('/noc-wallboard');

    wrapper.unmount();
  });

  it('RgApiHealthBadge — degraded, checking, unknown, lastError y click fuera', async () => {
    const store = useApiHeartbeatStore();
    store.status = 'degraded';
    store.latencyMs = null;
    store.lastError = 'KeyDB desconectado';
    store.services = { database: 'connected', redis: 'disconnected' };

    const wrapper = mount(RgApiHealthBadge);
    expect(wrapper.text()).toContain('DEGRADADO');

    await wrapper.find('#api-health-badge').trigger(EV_CLICK);
    expect(wrapper.find('.metric-error').text()).toContain('KeyDB desconectado');
    expect(wrapper.text()).toContain('disconnected');

    // Click fuera cierra el popover (L74-76)
    document.dispatchEvent(new MouseEvent(EV_CLICK, { bubbles: true }));
    await flushPromises();
    expect(wrapper.find('.rg-health-popover').exists()).toBe(false);

    // Reabrir y cerrar con btn-popover-close
    await wrapper.find('#api-health-badge').trigger(EV_CLICK);
    await wrapper.find('.btn-popover-close').trigger(EV_CLICK);
    expect(wrapper.find('.rg-health-popover').exists()).toBe(false);

    store.status = 'checking';
    await flushPromises();
    expect(wrapper.text()).toContain('PING...');

    store.status = 'online';
    await flushPromises();
    expect(wrapper.text()).toContain('ONLINE');

    (store as unknown as { status: string }).status = 'idle';
    await flushPromises();
    expect(wrapper.text()).toContain('DESCONOCIDO');

    wrapper.unmount();
  });

  it('TenantModulesAuditTab — before/after vacíos, ON->OFF, sin before_state y retry', async () => {
    useI18n().setLocale('en');
    const getSpy = vi
      .spyOn(http, 'get')
      .mockRejectedValueOnce(new Error('Fail 1'))
      .mockResolvedValueOnce({
        status: 200,
        headers: new Headers(),
        data: [
          {
            id: 'r-no-states',
            created_at: '2026-10-25T14:30:00Z',
            actor_username: 'ops',
            actor_role: ROLE_TA,
            actor_ip: IP_TENANT,
            event_category: CAT_GOV,
            event_action: ACT_AUD,
            status_code: 200,
            record_sha256_hash: 'h1',
          },
          {
            id: 'r-unchanged',
            created_at: '2026-10-25T14:31:00Z',
            actor_username: 'ops',
            actor_role: ROLE_TA,
            actor_ip: IP_TENANT,
            event_category: CAT_GOV,
            event_action: ACT_AUD,
            status_code: 200,
            before_state: { onboarding_completed: false, isp_module_enabled: true },
            after_state: { onboarding_completed: true, isp_module_enabled: false },
            record_sha256_hash: 'h2',
          },
          {
            id: 'r-same-flags',
            created_at: '2026-10-25T14:32:00Z',
            actor_username: 'ops',
            actor_role: ROLE_TA,
            actor_ip: IP_TENANT,
            event_category: CAT_GOV,
            event_action: ACT_AUD,
            status_code: 200,
            before_state: { isp_module_enabled: true },
            after_state: { isp_module_enabled: true },
            record_sha256_hash: 'h3',
          },
        ],
      } as never)
      .mockResolvedValueOnce({ status: 200, headers: new Headers(), data: undefined } as never);

    const wrapper = mount(TenantModulesAuditTab, { props: { tenantId: TENANT_UUID } });
    await flushPromises();
    expect(wrapper.find('.btn-retry').exists()).toBe(true);

    await wrapper.find('.btn-retry').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.text()).toContain('Modificación general');
    expect(wrapper.text()).toContain('isp module: ON ➔ OFF');
    expect(wrapper.text()).toContain('Sin cambios de flags');
    expect(wrapper.find('.text-subtle').text()).toBe('-');

    await wrapper.find('.btn-refresh-audit').trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find('.empty-title').exists()).toBe(true);
    expect(getSpy).toHaveBeenCalledTimes(3);
    wrapper.unmount();
  });
});
