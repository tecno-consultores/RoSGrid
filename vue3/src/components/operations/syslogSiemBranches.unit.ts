// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import DiagnosticsAndSiemPanel from './DiagnosticsAndSiemPanel.vue';
import { http, type ApiResponse } from '@/api/httpClient';
import { clearDiagnosticsBuffer } from '@/composables/useDiagnosticsCollector';

const URL_SIEM_CFG = '/api/v1/system/siem-config';
const URL_SIEM_TEST = '/api/v1/system/siem-config/test';
const URL_BUNDLE = '/api/v1/system/diagnostics/bundle';
const URL_UI_ERR = '/api/v1/system/diagnostics/ui-error';
const SEL_ERR_ALERT = '.diag-alert-error';
const SEL_BTN_BUNDLE = '#btn-download-support-bundle';
const SEL_BTN_SAVE = '#btn-save-siem-config';
const SEL_BTN_TEST = '#btn-test-siem-config';
const EV_CLICK = 'click';
const PROTO_SYSLOG_TCP = 'SYSLOG_TCP';
const SIEM_HOST = 'siem.isp.net';
const SIEM_PATH = '/ingest';
const SEV_CRIT = 'CRITICAL';
const STREAM_NOC = 'noc-stream';
const FMT_TARGZ = 'tar.gz';
const NOTE_BGP = 'Falla enlace BGP';

function apiRes(data: unknown, status = 200): ApiResponse<never> {
  return { data: data as never, status, headers: new Headers() };
}

function makeSiemConfig(overrides: Record<string, unknown> = {}) {
  return {
    enabled: false,
    protocol: 'GELF_UDP',
    host: '10.20.30.40',
    port: 12201,
    endpoint_path: '/gelf',
    use_tls: false,
    min_level: 'WARNING',
    include_frontend_errors: true,
    include_audit_events: true,
    custom_stream_label: 'rosgrid-isp-noc',
    has_auth_token: false,
    updated_at: null,
    ...overrides,
  };
}

describe('DiagnosticsAndSiemPanel.vue — Cobertura de Ramas y Formularios SIEM', () => {
  const origCreateObjectURL = globalThis.URL.createObjectURL;
  const origRevokeObjectURL = globalThis.URL.revokeObjectURL;

  beforeEach(() => {
    vi.restoreAllMocks();
    clearDiagnosticsBuffer();
    globalThis.URL.createObjectURL = vi.fn(() => 'blob:diag-bundle');
    globalThis.URL.revokeObjectURL = vi.fn();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    globalThis.URL.createObjectURL = origCreateObjectURL;
    globalThis.URL.revokeObjectURL = origRevokeObjectURL;
  });

  it('cubre errores de carga inicial SIEM con detail, message y fallback por defecto', async () => {
    vi.spyOn(http, 'get')
      .mockRejectedValueOnce({ detail: 'SIEM no disponible' })
      .mockRejectedValueOnce({ message: 'Timeout consulta SIEM' })
      .mockRejectedValueOnce({});

    const wDetail = mount(DiagnosticsAndSiemPanel);
    await flushPromises();
    expect(wDetail.find(SEL_ERR_ALERT).text()).toContain('SIEM no disponible');
    wDetail.unmount();

    const wMsg = mount(DiagnosticsAndSiemPanel);
    await flushPromises();
    expect(wMsg.find(SEL_ERR_ALERT).text()).toContain('Timeout consulta SIEM');
    wMsg.unmount();

    const wFallback = mount(DiagnosticsAndSiemPanel);
    await flushPromises();
    const fallbackErr = wFallback.find(SEL_ERR_ALERT).text();
    expect(fallbackErr).toContain('Error al consultar configuración SIEM.');
    wFallback.unmount();
  });

  it('cubre todos los campos del formulario SIEM, checkboxes, token y guardado', async () => {
    vi.spyOn(http, 'get').mockResolvedValueOnce(apiRes(makeSiemConfig({ has_auth_token: true })));
    const putSpy = vi
      .spyOn(http, 'put')
      .mockResolvedValueOnce(
        apiRes(
          makeSiemConfig({
            enabled: true,
            protocol: PROTO_SYSLOG_TCP,
            host: SIEM_HOST,
            port: 5514,
            endpoint_path: SIEM_PATH,
            use_tls: true,
            min_level: SEV_CRIT,
            include_frontend_errors: false,
            include_audit_events: false,
            custom_stream_label: STREAM_NOC,
            has_auth_token: true,
          }),
        ),
      )
      .mockResolvedValueOnce(apiRes(makeSiemConfig({ enabled: true })))
      .mockRejectedValueOnce({ detail: 'Puerto inválido' })
      .mockRejectedValueOnce({ message: 'Error de red PUT' })
      .mockRejectedValueOnce({});

    const wrapper = mount(DiagnosticsAndSiemPanel);
    await flushPromises();

    expect(wrapper.text()).toContain('(Token configurado)');

    await wrapper.find('#siem-enabled-checkbox').setValue(true);
    expect(wrapper.text()).toContain('Habilitado');
    await wrapper.find('#siem-protocol-select').setValue(PROTO_SYSLOG_TCP);
    await wrapper.find('#siem-min-level-select').setValue(SEV_CRIT);
    await wrapper.find('#siem-host-input').setValue(SIEM_HOST);
    await wrapper.find('#siem-port-input').setValue('5514');
    await wrapper.find('#siem-stream-input').setValue(STREAM_NOC);
    await wrapper.find('#siem-endpoint-input').setValue(SIEM_PATH);
    await wrapper.find('#siem-token-input').setValue('secret-bearer-token');

    const extraChecks = wrapper.findAll('.diag-checkbox-group input[type="checkbox"]');
    expect(extraChecks).toHaveLength(3);
    await extraChecks.at(0)?.setValue(false);
    await extraChecks.at(1)?.setValue(false);
    await extraChecks.at(2)?.setValue(true);

    await wrapper.find(SEL_BTN_SAVE).trigger(EV_CLICK);
    await flushPromises();

    expect(putSpy).toHaveBeenNthCalledWith(1, URL_SIEM_CFG, {
      enabled: true,
      protocol: PROTO_SYSLOG_TCP,
      host: SIEM_HOST,
      port: 5514,
      endpoint_path: SIEM_PATH,
      use_tls: true,
      min_level: SEV_CRIT,
      include_frontend_errors: false,
      include_audit_events: false,
      custom_stream_label: STREAM_NOC,
      auth_token: 'secret-bearer-token',
    });
    expect(wrapper.find('.diag-alert-success').exists()).toBe(true);

    // Segundo guardado sin token nuevo envía auth_token: null
    await wrapper.find(SEL_BTN_SAVE).trigger(EV_CLICK);
    await flushPromises();
    expect(putSpy).toHaveBeenNthCalledWith(
      2,
      URL_SIEM_CFG,
      expect.objectContaining({ auth_token: null }),
    );

    // Tres ramas catch al guardar
    await wrapper.find(SEL_BTN_SAVE).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR_ALERT).text()).toContain('Puerto inválido');

    await wrapper.find(SEL_BTN_SAVE).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR_ALERT).text()).toContain('Error de red PUT');

    await wrapper.find(SEL_BTN_SAVE).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR_ALERT).text()).toContain('Error al guardar la configuración SIEM.');

    wrapper.unmount();
  });

  it('cubre generación de bundle con notas, formato tar.gz y errores', async () => {
    vi.useFakeTimers();
    vi.spyOn(http, 'get').mockResolvedValueOnce(apiRes(makeSiemConfig()));
    const postSpy = vi
      .spyOn(http, 'post')
      .mockResolvedValueOnce(
        apiRes({ recorded: true, buffered_count: 1, forwarded_to_siem: false }),
      )
      .mockResolvedValueOnce(
        apiRes({
          filename: 'bundle.tar.gz',
          format: FMT_TARGZ,
          content_type: '',
          size_bytes: 512,
          redacted_secrets_count: 1,
          included_files: ['meta.json'],
          generated_at: '2026-11-29T12:00:00Z',
          bundle_base64: 'SGVsbG8=',
        }),
      )
      .mockRejectedValueOnce({ detail: 'Disco lleno' })
      .mockRejectedValueOnce({ message: 'Falla compresión' })
      .mockRejectedValueOnce({});

    const wrapper = mount(DiagnosticsAndSiemPanel);
    await flushPromises();

    await wrapper.find('#bundle-format-select').setValue(FMT_TARGZ);
    await wrapper.find('#bundle-lines-input').setValue('1000');
    await wrapper.find('#bundle-operator-notes').setValue(NOTE_BGP);
    await wrapper.find(SEL_BTN_BUNDLE).trigger(EV_CLICK);
    await flushPromises();

    expect(postSpy).toHaveBeenNthCalledWith(
      1,
      URL_UI_ERR,
      expect.objectContaining({ category: 'MANUAL_NOTE', message: NOTE_BGP }),
    );
    expect(postSpy).toHaveBeenNthCalledWith(
      2,
      URL_BUNDLE,
      expect.objectContaining({
        format: FMT_TARGZ,
        log_lines_limit: 1000,
        operator_notes: NOTE_BGP,
      }),
    );

    await vi.advanceTimersByTimeAsync(1000);
    expect(globalThis.URL.revokeObjectURL).toHaveBeenCalledWith('blob:diag-bundle');

    await wrapper.find('#bundle-operator-notes').setValue('');
    await wrapper.find(SEL_BTN_BUNDLE).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR_ALERT).text()).toContain('Disco lleno');

    await wrapper.find(SEL_BTN_BUNDLE).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR_ALERT).text()).toContain('Falla compresión');

    await wrapper.find(SEL_BTN_BUNDLE).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR_ALERT).text()).toContain(
      'No se pudo generar el paquete de soporte.',
    );

    wrapper.unmount();
  });

  it('cubre prueba de envío SIEM fallida (success: false) y errores catch', async () => {
    vi.spyOn(http, 'get').mockResolvedValueOnce(apiRes(makeSiemConfig()));
    const postSpy = vi
      .spyOn(http, 'post')
      .mockResolvedValueOnce(
        apiRes({
          success: false,
          protocol: 'GELF_UDP',
          target: '10.20.30.40:12201',
          latency_ms: 45,
          detail: 'Conexión rechazada por destino',
        }),
      )
      .mockRejectedValueOnce({ detail: 'Destino inalcanzable' })
      .mockRejectedValueOnce({ message: 'Socket timeout' })
      .mockRejectedValueOnce({});

    const wrapper = mount(DiagnosticsAndSiemPanel);
    await flushPromises();

    await wrapper.find(SEL_BTN_TEST).trigger(EV_CLICK);
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith(URL_SIEM_TEST, {});
    expect(wrapper.find(SEL_ERR_ALERT).text()).toContain('Conexión rechazada por destino');

    await wrapper.find(SEL_BTN_TEST).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR_ALERT).text()).toContain('Destino inalcanzable');

    await wrapper.find(SEL_BTN_TEST).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR_ALERT).text()).toContain('Socket timeout');

    await wrapper.find(SEL_BTN_TEST).trigger(EV_CLICK);
    await flushPromises();
    expect(wrapper.find(SEL_ERR_ALERT).text()).toContain(
      'Error al probar el envío al servidor SIEM.',
    );

    wrapper.unmount();
  });
});
