// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import RouterSyslogTerminalView from './RouterSyslogTerminalView.vue';
import { http, type ApiResponse } from '@/api/httpClient';
import { useI18n } from '@/composables/useI18n';
import type { RouterSyslogResponse, SyslogTemplateResponse } from '@/types';

const ROUTER_ID = '00000000-0000-0000-0000-000000000001';

vi.mock('vue-router', () => ({
  useRoute: () => ({
    params: { routerId: ROUTER_ID },
  }),
}));

const MSG_LINK_DOWN = 'ether1 link down';
const MSG_LOGIN = 'User admin logged in';

const sampleSyslogData: RouterSyslogResponse = {
  router_id: ROUTER_ID,
  total_events: 2,
  critical_count: 1,
  events: [
    {
      timestamp: '2026-10-20 21:00:00',
      facility: 'daemon',
      severity: 'warning',
      topics: 'interface,warning',
      message: MSG_LINK_DOWN,
      is_critical: true,
      raw: '<12>Oct 20 21:00:00 MikroTik ether1 link down',
    },
    {
      timestamp: '2026-10-20 21:01:00',
      facility: 'system',
      severity: 'info',
      topics: 'system,info',
      message: 'User admin logged in from 10.0.0.50 via api',
      is_critical: false,
      raw: '<14>Oct 20 21:01:00 MikroTik User admin logged in',
    },
  ],
};

const sampleTemplate: SyslogTemplateResponse = {
  template_content:
    '/system logging action add name=rosgrid target=remote remote=192.168.1.10:5514',
  default_port: 5514,
  protocol: 'UDP',
  instructions: 'Ejecutar en la terminal CLI de MikroTik',
};

describe('RouterSyslogTerminalView.vue — Hito 23.5 Consola Syslog en Vivo', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    useI18n().setLocale('es');

    vi.spyOn(http, 'get').mockImplementation((url: string) => {
      if (url.includes('/syslog/template')) {
        return Promise.resolve({
          data: sampleTemplate,
          status: 200,
          headers: new Headers(),
        } as unknown as ApiResponse);
      }
      if (url.includes('/syslog')) {
        return Promise.resolve({
          data: sampleSyslogData,
          status: 200,
          headers: new Headers(),
        } as unknown as ApiResponse);
      }
      return Promise.resolve({
        data: {},
        status: 200,
        headers: new Headers(),
      } as unknown as ApiResponse);
    });
  });

  it('monta correctamente y renderiza el encabezado de consola', async () => {
    const wrapper = mount(RouterSyslogTerminalView);
    await wrapper.vm.$nextTick();

    const h2 = wrapper.find('h2');
    expect(h2.exists()).toBe(true);
    expect(h2.text()).toContain('Consola Syslog en Vivo');
  });

  it('renderiza la lista de eventos en el terminal con badges de severidad', async () => {
    const wrapper = mount(RouterSyslogTerminalView);
    await flushPromises();
    await wrapper.vm.$nextTick();

    const lines = wrapper.findAll('.log-line');
    expect(lines.length).toBe(2);

    expect(wrapper.text()).toContain(MSG_LINK_DOWN);
    expect(wrapper.text()).toContain('CRIT 🚨');
    expect(wrapper.text()).toContain(MSG_LOGIN);
  });

  it('filtra eventos por severidad en la consola', async () => {
    const wrapper = mount(RouterSyslogTerminalView);
    await flushPromises();
    await wrapper.vm.$nextTick();

    const select = wrapper.find('#syslog-severity-filter');
    await select.setValue('WARNING');
    await wrapper.vm.$nextTick();

    const lines = wrapper.findAll('.log-line');
    expect(lines.length).toBe(1);
    expect(wrapper.text()).toContain(MSG_LINK_DOWN);
    expect(wrapper.text()).not.toContain(MSG_LOGIN);
  });

  it('abre el modal con la plantilla CLI de aprovisionamiento RouterOS', async () => {
    const wrapper = mount(RouterSyslogTerminalView);
    await flushPromises();
    await wrapper.vm.$nextTick();

    const tplBtn = wrapper.find('.btn-template');
    await tplBtn.trigger('click');
    await flushPromises();
    await wrapper.vm.$nextTick();

    expect(wrapper.find('.modal-dialog').exists()).toBe(true);
    expect(wrapper.text()).toContain('/system logging action add name=rosgrid');
  });

  it('limpia el buffer visual al pulsar el botón de limpiar', async () => {
    const wrapper = mount(RouterSyslogTerminalView);
    await flushPromises();
    await wrapper.vm.$nextTick();

    const clearBtn = wrapper.find('.btn-clear');
    await clearBtn.trigger('click');
    await wrapper.vm.$nextTick();

    expect(wrapper.findAll('.log-line').length).toBe(0);
    expect(wrapper.text()).toContain('No hay eventos registrados en el RingBuffer');
  });

  afterEach(() => {
    useI18n().setLocale('es');
  });

  it('traduce los encabezados y botones de la consola Syslog al inglés con setLocale("en")', async () => {
    useI18n().setLocale('en');
    const wrapper = mount(RouterSyslogTerminalView);
    await flushPromises();

    expect(wrapper.find('h2').text()).toContain('Live Syslog Console');
    expect(wrapper.find('.btn-template').text()).toContain('RouterOS Script');
    expect(wrapper.find('.btn-clear').text()).toContain('Clear');
  });

  it('consulta ?limit=500, incluye CRITICAL al filtrar ERROR y renderiza errorMessage en role="alert" (M2-05)', async () => {
    const getSpy = vi.spyOn(http, 'get').mockResolvedValueOnce({
      status: 200,
      headers: new Headers(),
      data: {
        router_id: ROUTER_ID,
        total_events: 2,
        critical_count: 1,
        events: [
          {
            timestamp: '2026-10-20 21:05:00',
            facility: 'system',
            severity: 'critical',
            topics: 'system,critical',
            message: 'Kernel panic reboot detected',
            is_critical: true,
            raw: 'raw-crit',
          },
          {
            timestamp: '2026-10-20 21:06:00',
            facility: 'system',
            severity: 'error',
            topics: 'system,error',
            message: 'Auth error on ssh',
            is_critical: false,
            raw: 'raw-err',
          },
        ],
      },
    } as unknown as ApiResponse);

    const wrapper = mount(RouterSyslogTerminalView);
    await flushPromises();

    expect(getSpy).toHaveBeenCalledWith(expect.stringContaining('?limit=500'));
    await wrapper.find('#syslog-severity-filter').setValue('ERROR');
    expect(wrapper.findAll('.log-line').length).toBe(2);
    expect(wrapper.text()).toContain('Kernel panic reboot detected');
    expect(wrapper.text()).toContain('Auth error on ssh');

    getSpy.mockRejectedValueOnce({ detail: 'KeyDB unreachable' });
    await wrapper.find('.btn-refresh').trigger('click');
    await flushPromises();
    expect(wrapper.find('.syslog-error-banner[role="alert"]').text()).toContain(
      'KeyDB unreachable',
    );
  });

  it('envía { passivePoll: true } en ticks automáticos y pausa polling cuando isUserIdle es true', async () => {
    vi.useFakeTimers();
    const { isUserIdle, resetIdleGuardState } = await import('@/composables/useIdleSessionGuard');
    resetIdleGuardState();

    const getSpy = vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      headers: new Headers(),
      data: { router_id: ROUTER_ID, total_events: 0, critical_count: 0, events: [] },
    } as unknown as ApiResponse);

    const wrapper = mount(RouterSyslogTerminalView);
    await flushPromises();
    expect(getSpy).toHaveBeenCalledWith(`/api/v1/routers/${ROUTER_ID}/syslog?limit=500`);

    await vi.advanceTimersByTimeAsync(3_000);
    await flushPromises();
    expect(getSpy).toHaveBeenCalledWith(`/api/v1/routers/${ROUTER_ID}/syslog?limit=500`, {
      passivePoll: true,
    });

    const callsBeforeIdle = getSpy.mock.calls.length;
    isUserIdle.value = true;
    await vi.advanceTimersByTimeAsync(6_000);
    await flushPromises();
    expect(getSpy.mock.calls.length).toBe(callsBeforeIdle);

    resetIdleGuardState();
    wrapper.unmount();
    vi.useRealTimers();
  });
});
