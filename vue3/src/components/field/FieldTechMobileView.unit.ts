/* eslint-disable sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import FieldTechMobileView from './FieldTechMobileView.vue';
import { useFieldOpsStore } from '@/stores/useFieldOpsStore';
import { useInventoryStore } from '@/stores/useInventoryStore';
import { useAuthStore } from '@/stores/useAuthStore';
import { useI18n } from '@/composables/useI18n';

vi.mock('vue-router', () => ({
  useRouter: () => ({
    push: vi.fn(),
  }),
}));

describe('FieldTechMobileView.vue — Panel Responsive del Técnico de Campo FTTH', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();

    // Mock Canvas getContext
    HTMLCanvasElement.prototype.getContext = vi.fn().mockReturnValue({
      beginPath: vi.fn(),
      moveTo: vi.fn(),
      lineTo: vi.fn(),
      stroke: vi.fn(),
      clearRect: vi.fn(),
    });
    HTMLCanvasElement.prototype.toDataURL = vi.fn().mockReturnValue('data:image/png;base64,mock');
  });

  it('bloquea el panel con aviso táctico si la organización tiene isp_module_enabled desactivado', async () => {
    const authStore = useAuthStore();
    authStore.updateTenantFeatures({ isp_module_enabled: false });

    const wrapper = mount(FieldTechMobileView);
    expect(wrapper.find('.non-isp-blocker').exists()).toBe(true);
    expect(wrapper.text()).toContain('Módulo FTTH/ISP Desactivado');
  });

  it('renderiza encabezado táctico y las 3 pestañas operativas en Modo ISP', async () => {
    const authStore = useAuthStore();
    authStore.updateTenantFeatures({ isp_module_enabled: true });

    const wrapper = mount(FieldTechMobileView);
    expect(wrapper.find('.field-header').exists()).toBe(true);
    expect(wrapper.find('#tab-btn-nap').exists()).toBe(true);
    expect(wrapper.find('#tab-btn-nap .tab-badge').exists()).toBe(false);
    expect(wrapper.find('#tab-btn-customer').exists()).toBe(true);
    expect(wrapper.find('#tab-btn-diagnostics').exists()).toBe(true);
  });

  it('permite registrar una nueva Caja NAP', async () => {
    const authStore = useAuthStore();
    authStore.updateTenantFeatures({ isp_module_enabled: true });

    const invStore = useInventoryStore();
    invStore.routers = [
      {
        id: 'r-01',
        display_name: 'CCR2004-Core',
        ip_address: '10.0.0.1',
        admin_state: 'PRODUCTION',
        network_role: 'CORE_ROUTER',
      } as never,
    ];

    const fieldStore = useFieldOpsStore();
    const createBoxSpy = vi.spyOn(fieldStore, 'createOpticalBox').mockResolvedValue({
      id: 'box-100',
      tenant_id: 't-1',
      router_id: 'r-01',
      box_code: 'NAP-AV01-P12',
      capacity_ports: 16,
      splitter_ratio: '1:16',
      installation_type: 'POSTE',
      latitude: 10.4806,
      longitude: -66.9036,
      status: 'ACTIVE',
      occupied_ports_count: 0,
      available_ports_count: 16,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    });

    const wrapper = mount(FieldTechMobileView);
    await wrapper.find('#nap-router-select').setValue('r-01');
    await wrapper.find('#nap-code-input').setValue('NAP-AV01-P12');
    await wrapper.find('form').trigger('submit');

    expect(createBoxSpy).toHaveBeenCalled();
  });

  it('normaliza seriales GPON en el formulario de alta de cliente', async () => {
    const authStore = useAuthStore();
    authStore.updateTenantFeatures({ isp_module_enabled: true });

    const wrapper = mount(FieldTechMobileView);
    await wrapper.find('#tab-btn-customer').trigger('click');

    const serialInput = wrapper.find('#cust-onu-serial');
    await serialInput.setValue('4857544312345678'); // 'HWTC' en ASCII HEX
    const btnNormalize = wrapper.find('#btn-normalize-serial');
    await btnNormalize.trigger('click');

    expect((serialInput.element as HTMLInputElement).value).toBe('HWTC12345678');
  });

  it('normaliza direcciones MAC WAN en el formulario de alta de cliente', async () => {
    const authStore = useAuthStore();
    authStore.updateTenantFeatures({ isp_module_enabled: true });

    const wrapper = mount(FieldTechMobileView);
    await wrapper.find('#tab-btn-customer').trigger('click');

    const macInput = wrapper.find('#cust-onu-mac');
    await macInput.setValue('aabb.ccdd.eeff');
    const btnNormalize = wrapper.find('#btn-normalize-mac');
    await btnNormalize.trigger('click');

    expect((macInput.element as HTMLInputElement).value).toBe('AA:BB:CC:DD:EE:FF');
  });

  it('ejecuta captura de coordenadas GPS con feedback reactivo', async () => {
    const authStore = useAuthStore();
    authStore.updateTenantFeatures({ isp_module_enabled: true });

    const mockGeolocation = {
      getCurrentPosition: vi.fn((success) => {
        success({
          coords: {
            latitude: 10.4806,
            longitude: -66.9036,
          },
        });
      }),
    };
    Object.defineProperty(navigator, 'geolocation', {
      value: mockGeolocation,
      configurable: true,
    });

    const wrapper = mount(FieldTechMobileView);
    const btnGps = wrapper.find('#btn-global-gps');
    await btnGps.trigger('click');

    expect(mockGeolocation.getCurrentPosition).toHaveBeenCalled();
    expect(wrapper.text()).toContain('10.4806');
    expect(wrapper.text()).toContain('-66.9036');
  });

  it('ejecuta test ping 1-click desde MikroTik en la pestaña de diagnósticos', async () => {
    const authStore = useAuthStore();
    authStore.updateTenantFeatures({ isp_module_enabled: true });

    const fieldStore = useFieldOpsStore();
    fieldStore.recentInstallations = [
      {
        id: 'dev-1',
        router_id: 'r-1',
        endpoint_identifier: 'CLI-001',
        customer_code: 'CLI-001',
        device_serial: 'HWTC11223344',
        last_reachability_status: 'UNKNOWN',
      } as never,
    ];

    const pingSpy = vi.spyOn(fieldStore, 'pingSubscriberLive').mockResolvedValue({
      device_id: 'dev-1',
      last_reachability_status: 'ONLINE',
      ping_latency_ms: 18,
      packet_loss_pct: 0,
      message: 'Ping MikroTik completado: 18ms',
    });

    const wrapper = mount(FieldTechMobileView);
    await wrapper.find('#tab-btn-diagnostics').trigger('click');

    await wrapper.find('#diag-target-select').setValue('dev-1');
    const btnPing = wrapper.find('.diag-action-bar button');
    await btnPing.trigger('click');

    expect(pingSpy).toHaveBeenCalledWith('dev-1', false, false);
  });

  it('permite dibujar y limpiar la firma en el canvas táctil', async () => {
    const authStore = useAuthStore();
    authStore.updateTenantFeatures({ isp_module_enabled: true });

    const wrapper = mount(FieldTechMobileView);
    await wrapper.find('#tab-btn-diagnostics').trigger('click');

    const canvas = wrapper.find('.signature-pad');
    expect(wrapper.find('.signature-watermark').exists()).toBe(true);

    await canvas.trigger('mousedown', { clientX: 20, clientY: 20 });
    await canvas.trigger('mousemove', { clientX: 60, clientY: 60 });
    await canvas.trigger('mouseup');
    expect(wrapper.find('.signature-watermark').exists()).toBe(false);

    const btnClear = wrapper.find('.sig-header button');
    await btnClear.trigger('click');
    expect(wrapper.find('.signature-watermark').exists()).toBe(true);
  });

  it('permite alternar a la pestaña de mapa de zona y renderiza la sección cartográfica', async () => {
    const authStore = useAuthStore();
    authStore.updateTenantFeatures({ isp_module_enabled: true });

    const wrapper = mount(FieldTechMobileView, {
      global: {
        stubs: {
          UnifiedNetworkMap: true,
        },
      },
    });

    const tabMap = wrapper.find('#tab-btn-map');
    expect(tabMap.exists()).toBe(true);
    await tabMap.trigger('click');

    expect(wrapper.find('.tab-pane-map').exists()).toBe(true);
    expect(wrapper.text()).toContain('Mapa de Zona & Topología FTTH');
  });

  it('muestra banner de advertencia cuando otro técnico atendió el servicio y permite forzar prueba', async () => {
    const authStore = useAuthStore();
    authStore.updateTenantFeatures({ isp_module_enabled: true });

    const fieldStore = useFieldOpsStore();
    fieldStore.recentInstallations = [
      {
        id: 'dev-1',
        tenant_id: 't-1',
        router_id: 'r-1',
        service_type: 'FTTH_PPPOE',
        auth_backend: 'ROUTEROS_LOCAL',
        endpoint_identifier: 'CLI-001',
        onu_mode: 'BRIDGE',
        status: 'ACTIVE',
        created_at: '2026-01-01',
        updated_at: '2026-01-01',
      },
    ];
    const pingSpy = vi
      .spyOn(fieldStore, 'pingSubscriberLive')
      .mockResolvedValueOnce({
        device_id: 'dev-1',
        assigned_ipv4: '100.64.0.15',
        last_reachability_status: 'ONLINE',
        ping_latency_ms: 15,
        packet_loss_pct: 0,
        message: 'Ping previo en caché',
        is_cached: true,
        cache_ttl_remaining: 10,
        operational_lock: {
          technician_id: 'tech-99',
          technician_name: 'Carlos Mendoza',
          action: 'DIAGNOSTICO_ACTIVO',
          locked_at: '2026-10-24T16:00:00Z',
          minutes_ago: 3,
          is_locked_by_other: true,
        },
      })
      .mockResolvedValueOnce({
        device_id: 'dev-1',
        assigned_ipv4: '100.64.0.15',
        last_reachability_status: 'ONLINE',
        ping_latency_ms: 12,
        packet_loss_pct: 0,
        message: 'Diagnóstico 360 forzado',
        is_cached: false,
        cache_ttl_remaining: 15,
        gateway_ping: { status: 'PASS', latency_ms: 0.8, target: '10.0.0.1' },
        internet_ping: { status: 'PASS', latency_ms: 14.5, target: '1.1.1.1' },
        dns_check: { status: 'PASS', domain: 'google.com', resolved_ip: '142.250.190.46' },
        mtu_test: { status: 'PASS', size_bytes: 1500 },
      });

    const wrapper = mount(FieldTechMobileView);
    await wrapper.find('#tab-btn-diagnostics').trigger('click');
    await wrapper.find('#diag-target-select').setValue('dev-1');

    const btnPing = wrapper.find('.diag-btns-group button');
    await btnPing.trigger('click');
    await flushPromises();

    expect(wrapper.find('.lock-override-banner').exists()).toBe(true);
    expect(wrapper.text()).toContain('Carlos Mendoza');

    const btnForce = wrapper.find('.lock-override-banner button');
    expect(btnForce.exists()).toBe(true);
    await btnForce.trigger('click');
    await flushPromises();

    expect(pingSpy).toHaveBeenLastCalledWith('dev-1', true, true);
  });

  it('registra un nuevo cliente FTTH con caja NAP, puerto y modo ONU navegando a diagnósticos', async () => {
    const authStore = useAuthStore();
    authStore.updateTenantFeatures({ isp_module_enabled: true });

    const fieldStore = useFieldOpsStore();
    fieldStore.opticalBoxes = [
      {
        id: 'box-1',
        tenant_id: 't-1',
        router_id: 'r-01',
        box_code: 'NAP-NORTE-01',
        capacity_ports: 16,
        splitter_ratio: '1:16',
        installation_type: 'POSTE',
        latitude: 10.4806,
        longitude: -66.9036,
        status: 'ACTIVE',
        occupied_ports_count: 1,
        available_ports_count: 15,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      },
    ];

    vi.spyOn(fieldStore, 'fetchOpticalBoxDetail').mockResolvedValue({
      id: 'box-1',
      tenant_id: 't-1',
      router_id: 'r-01',
      box_code: 'NAP-NORTE-01',
      capacity_ports: 16,
      splitter_ratio: '1:16',
      installation_type: 'POSTE',
      latitude: 10.4806,
      longitude: -66.9036,
      status: 'ACTIVE',
      occupied_ports_count: 1,
      available_ports_count: 15,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
      ports: [
        {
          port_number: 1,
          is_occupied: true,
          subscriber_identifier: 'CLI-001',
          reachability_status: 'ONLINE',
        },
        { port_number: 2, is_occupied: false, reachability_status: 'FREE' },
      ],
      subscribers: [],
    });

    const registerSpy = vi.spyOn(fieldStore, 'registerSubscriberDevice').mockResolvedValue({
      id: 'sub-new-1',
      router_id: 'r-01',
      endpoint_identifier: 'CLI-FTTH-099',
      service_type: 'PPPOE',
      device_serial: 'HWTC99887766',
      optical_box_id: 'box-1',
      optical_box_port: 2,
      rx_optical_power_dbm: -19.2,
      last_reachability_status: 'ONLINE',
    } as never);

    const wrapper = mount(FieldTechMobileView);
    await wrapper.find('#tab-btn-customer').trigger('click');

    await wrapper.find('#cust-service-id').setValue('CLI-FTTH-099');
    await wrapper.find('#cust-nap-select').setValue('box-1');
    await flushPromises();

    await wrapper.find('#cust-port-select').setValue(2);
    await wrapper.find('#cust-onu-mac').setValue('AA:BB:CC:11:22:33');
    await wrapper.find('#cust-rx-power').setValue(-19.2);

    await wrapper.find('form').trigger('submit');
    await flushPromises();

    expect(registerSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        optical_box_id: 'box-1',
        optical_box_port: 2,
        service_type: 'DHCP',
        onu_mac_address: 'AA:BB:CC:11:22:33',
        rx_optical_power_dbm: -19.2,
      }),
    );
    expect(wrapper.find('#tab-btn-diagnostics').classes()).toContain('active');
  });

  it('certifica la instalación con firma táctil invocando certifyInstallation en fieldStore (Spec 90 / Hito 30.13)', async () => {
    const authStore = useAuthStore();
    authStore.updateTenantFeatures({ isp_module_enabled: true });

    const fieldStore = useFieldOpsStore();
    fieldStore.recentInstallations = [
      {
        id: 'sub-dev-999',
        tenant_id: 't-1',
        router_id: 'r-1',
        service_type: 'PPPOE',
        auth_backend: 'ROUTEROS_LOCAL',
        endpoint_identifier: 'CLI-FTTH-099',
        onu_mode: 'BRIDGE',
        status: 'PENDING_INSTALL',
        onu_serial_number: 'HWTC-9999-CERT',
        created_at: '2026-01-01',
        updated_at: '2026-01-01',
      } as never,
    ];

    const certifySpy = vi.spyOn(fieldStore, 'certifyInstallation').mockResolvedValueOnce({
      id: 'ord-123',
      tenant_id: 't-1',
      customer_service_id: 'sub-dev-999',
      assigned_tech_id: 'tech-1',
      status: 'CERTIFIED',
      onu_scanned_serial: 'HWTC-9999-CERT',
      customer_signature_svg: 'data:image/png;base64,mock',
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    } as never);

    const wrapper = mount(FieldTechMobileView);
    await wrapper.find('#tab-btn-diagnostics').trigger('click');
    await wrapper.find('#diag-target-select').setValue('sub-dev-999');

    // Simular firma táctil en el canvas
    const canvas = wrapper.find('.signature-pad');
    await canvas.trigger('mousedown', { clientX: 20, clientY: 20 });
    await canvas.trigger('mousemove', { clientX: 60, clientY: 60 });
    await canvas.trigger('mouseup');

    const btnCertify = wrapper.find('#btn-certify-order');
    expect(btnCertify.exists()).toBe(true);
    await btnCertify.trigger('click');
    await flushPromises();

    expect(certifySpy).toHaveBeenCalledWith(
      expect.objectContaining({
        customer_service_id: 'sub-dev-999',
        onu_scanned_serial: 'HWTC-9999-CERT',
        customer_signature_svg: 'data:image/png;base64,mock',
      }),
    );
    expect(wrapper.text()).toContain('Instalación certificada con éxito');
  });

  it('renderiza todos los textos de Diagnósticos, Firma Táctil y Mapa de Zona en inglés cuando el locale es en (Spec 94 / Hito 30.17)', async () => {
    const { setLocale } = useI18n();
    setLocale('en');

    try {
      const authStore = useAuthStore();
      authStore.updateTenantFeatures({ isp_module_enabled: true });

      const fieldStore = useFieldOpsStore();
      fieldStore.recentInstallations = [
        {
          id: 'sub-en-1',
          tenant_id: 't-1',
          router_id: 'r-1',
          endpoint_identifier: '151515',
          device_serial: 'MAC-55447788',
          optical_box_port: 1,
          rx_optical_power_dbm: -19.2,
          last_reachability_status: 'ONLINE',
        } as never,
      ];

      const wrapper = mount(FieldTechMobileView);
      expect(wrapper.find('#tab-btn-map').text()).toContain('Zone Map');

      await wrapper.find('#tab-btn-diagnostics').trigger('click');
      expect(wrapper.text()).toContain('Real-Time Diagnostics & 1-Click Certification');
      expect(wrapper.text()).toContain('1-Click Ping');
      expect(wrapper.text()).toContain('Quick Diagnostics');
      expect(wrapper.text()).toContain('Full 360° Diagnostics (MTU+Logs+Torch)');
      expect(wrapper.text()).toContain('Port 1');
    } finally {
      setLocale('es');
    }
  });

  it('sincroniza coordenadas de sede central (tenantHqCoordinates) al montar y las pasa a UnifiedNetworkMap (Spec 113)', async () => {
    const authStore = useAuthStore();
    authStore.updateTenantFeatures({
      isp_module_enabled: true,
      hq_latitude: 10.232345,
      hq_longitude: -67.879812,
    });
    const fetchFeaturesSpy = vi.spyOn(authStore, 'fetchTenantFeatures').mockResolvedValue();

    const wrapper = mount(FieldTechMobileView);
    await flushPromises();

    expect(fetchFeaturesSpy).toHaveBeenCalled();
    await wrapper.find('#tab-btn-map').trigger('click');
    const mapComp = wrapper.findComponent({ name: 'UnifiedNetworkMap' });
    expect(mapComp.exists()).toBe(true);
    expect(mapComp.props('centerCoordinates')).toEqual([10.232345, -67.879812]);
  });

  it('bloquea recertificación de orden CERTIFIED (WORM), maneja 409/422, evita falso positivo y cumple A11y (F-M1-10)', async () => {
    const authStore = useAuthStore();
    authStore.updateTenantFeatures({ isp_module_enabled: true });

    const fieldStore = useFieldOpsStore();
    const fetchOrdersSpy = vi.spyOn(fieldStore, 'fetchOrders').mockResolvedValue();
    fieldStore.recentInstallations = [
      {
        id: 'sub-cert-1',
        tenant_id: 't-1',
        router_id: 'r-1',
        endpoint_identifier: 'CLI-CERT-1',
        onu_serial_number: 'HWTC-CERT-1',
        created_at: '2026-01-01',
        updated_at: '2026-01-01',
      } as never,
    ];
    fieldStore.orders = [
      {
        id: 'ord-cert-1',
        tenant_id: 't-1',
        customer_service_id: 'sub-cert-1',
        status: 'CERTIFIED',
        customer_signature_svg: '<svg></svg>',
        created_at: '2026-01-01',
        updated_at: '2026-01-01',
      } as never,
    ];

    const wrapper = mount(FieldTechMobileView);
    await flushPromises();
    expect(fetchOrdersSpy).toHaveBeenCalled();

    await wrapper.find('#tab-btn-diagnostics').trigger('click');
    await wrapper.find('#diag-target-select').setValue('sub-cert-1');

    // A11y canvas y tarjeta reciente
    const canvas = wrapper.find('#signature-canvas');
    expect(canvas.attributes('role')).toBe('img');
    expect(canvas.attributes('aria-label')).toBeTruthy();
    const recentCard = wrapper.find('.box-mini-card');
    expect(recentCard.attributes('role')).toBe('button');
    expect(recentCard.attributes('tabindex')).toBe('0');

    // Botón bloqueado por WORM
    const btnCertify = wrapper.find('#btn-certify-order');
    expect((btnCertify.element as HTMLButtonElement).disabled).toBe(true);
    expect(wrapper.text()).toContain('sellada en auditoría WORM');

    // Sin destino ni orden válida: NO muestra éxito falso positivo
    fieldStore.orders = [];
    fieldStore.recentInstallations = [];
    await wrapper.find('#diag-target-select').setValue('');
    await canvas.trigger('mousedown', { clientX: 10, clientY: 10 });
    await canvas.trigger('mousemove', { clientX: 40, clientY: 40 });
    await canvas.trigger('mouseup');
    await btnCertify.trigger('click');
    await flushPromises();
    expect(wrapper.text()).toContain('Seleccione un abonado u orden de campo válida');
    expect(wrapper.text()).not.toContain('Instalación certificada con éxito');

    // Error 409 Conflict muestra error inline y refresca órdenes
    fieldStore.recentInstallations = [
      {
        id: 'sub-open-1',
        tenant_id: 't-1',
        router_id: 'r-1',
        endpoint_identifier: 'CLI-OPEN-1',
        onu_serial_number: 'HWTC-OPEN-1',
        created_at: '2026-01-01',
        updated_at: '2026-01-01',
      } as never,
    ];
    await wrapper.vm.$nextTick();
    await wrapper.find('#diag-target-select').setValue('sub-open-1');
    vi.spyOn(fieldStore, 'certifyInstallation').mockRejectedValueOnce({
      status: 409,
      detail: 'Orden ya certificada en WORM',
    });
    await btnCertify.trigger('click');
    await flushPromises();
    expect(wrapper.text()).toContain('Orden ya certificada en WORM');
    expect(fetchOrdersSpy).toHaveBeenCalledTimes(2);
  });

  it('ejecuta endpoint-360 con router_id y target_ip reales (sin duration_seconds ni fallbacks sintéticos) y exige IP/router', async () => {
    const { http } = await import('@/api/httpClient');
    const authStore = useAuthStore();
    authStore.updateTenantFeatures({ isp_module_enabled: true });

    const fieldStore = useFieldOpsStore();
    vi.spyOn(fieldStore, 'fetchOrders').mockResolvedValue();
    fieldStore.recentInstallations = [
      {
        id: 'sub-no-ip',
        tenant_id: 't-1',
        router_id: 'r-real-1',
        endpoint_identifier: 'CLI-NO-IP',
        onu_serial_number: 'HWTC-NO-IP',
        assigned_ipv4: '',
        created_at: '2026-01-01',
        updated_at: '2026-01-01',
      } as never,
      {
        id: 'sub-real-1',
        tenant_id: 't-1',
        router_id: 'r-real-1',
        endpoint_identifier: 'CLI-REAL-1',
        onu_serial_number: 'HWTC-REAL-1',
        assigned_ipv4: '10.90.10.22',
        created_at: '2026-01-01',
        updated_at: '2026-01-01',
      } as never,
    ];

    const postSpy = vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      headers: new Headers(),
      data: {
        overall_status: 'OPTIMAL',
        multi_mtu: {
          ping_64: { avg_rtt_ms: 4.5, packet_loss_pct: 0 },
          ping_1472: { avg_rtt_ms: 6.1, packet_loss_pct: 0 },
        },
        disconnect_analysis: {
          matched_logs: [{ time: '12:00:00', message: 'pppoe ok' }],
        },
      },
    });

    const wrapper = mount(FieldTechMobileView);
    await flushPromises();

    await wrapper.find('#tab-btn-diagnostics').trigger('click');

    // Sin target_ip real bloquea la petición sin enviar 100.64.0.2
    await wrapper.find('#diag-target-select').setValue('sub-no-ip');
    await wrapper.find('#btn-run-diagnostics-360').trigger('click');
    await flushPromises();
    expect(postSpy).not.toHaveBeenCalled();
    expect(wrapper.text()).toContain('requiere router e IP asignada');

    // Con target_ip y router_id reales envía payload exacto y mapea respuesta real
    await wrapper.find('#diag-target-select').setValue('sub-real-1');
    await wrapper.find('#btn-run-diagnostics-360').trigger('click');
    await flushPromises();

    expect(postSpy).toHaveBeenCalledWith('/api/v1/diagnostics/endpoint-360', {
      router_id: 'r-real-1',
      target_ip: '10.90.10.22',
      device_serial: 'HWTC-REAL-1',
    });
    expect(wrapper.text()).toContain('4.5 ms');
    expect(wrapper.text()).toContain('PASS');
    expect(wrapper.text()).toContain('Desconexiones detectadas: 1');
  });

  it('deriva onu_mode desde el modelo ONU y escala coordenadas táctiles del canvas', async () => {
    const authStore = useAuthStore();
    authStore.updateTenantFeatures({ isp_module_enabled: true });

    const fieldStore = useFieldOpsStore();
    fieldStore.opticalBoxes = [
      {
        id: 'box-2',
        router_id: 'r-01',
        box_code: 'NAP-02',
        capacity_ports: 8,
        occupied_ports_count: 0,
        available_ports_count: 8,
      } as never,
    ];
    vi.spyOn(fieldStore, 'fetchOpticalBoxDetail').mockResolvedValue({
      id: 'box-2',
      ports: [{ port_number: 1, status: 'FREE' }],
    } as never);
    const registerSpy = vi.spyOn(fieldStore, 'registerSubscriberDevice').mockResolvedValue({
      id: 'sub-wifi-1',
      router_id: 'r-01',
      endpoint_identifier: 'CLI-WIFI-1',
    } as never);

    const wrapper = mount(FieldTechMobileView);
    await wrapper.find('#tab-btn-customer').trigger('click');
    await wrapper.find('#cust-service-id').setValue('CLI-WIFI-1');
    await wrapper.find('#cust-nap-select').setValue('box-2');
    await wrapper.find('#cust-onu-mac').setValue('AA:BB:CC:DD:EE:01');
    await wrapper.find('#cust-onu-model').setValue('F670L WiFi-6');
    await wrapper.find('form').trigger('submit');
    await flushPromises();

    expect(registerSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        onu_mode: 'ROUTER',
      }),
    );

    const moveToSpy = vi.fn();
    const lineToSpy = vi.fn();
    HTMLCanvasElement.prototype.getContext = vi.fn().mockReturnValue({
      beginPath: vi.fn(),
      moveTo: moveToSpy,
      lineTo: lineToSpy,
      stroke: vi.fn(),
      clearRect: vi.fn(),
    });

    await wrapper.find('#tab-btn-diagnostics').trigger('click');
    const canvas = wrapper.find('#signature-canvas');
    const el = canvas.element as HTMLCanvasElement;
    vi.spyOn(el, 'getBoundingClientRect').mockReturnValue({
      left: 0,
      top: 0,
      width: 240,
      height: 80,
      right: 240,
      bottom: 80,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    });

    await canvas.trigger('mousedown', { clientX: 60, clientY: 20 });
    await canvas.trigger('mousemove', { clientX: 120, clientY: 40 });
    await canvas.trigger('mouseleave');

    expect(moveToSpy).toHaveBeenCalledWith(120, 40);
    expect(lineToSpy).toHaveBeenCalledWith(240, 80);
    wrapper.unmount();
  });

  it('cubre validaciones NAP/Cliente, GPS ausente/error y normalizadores', async () => {
    const authStore = useAuthStore();
    authStore.updateTenantFeatures({ isp_module_enabled: false });

    const blockerWrapper = mount(FieldTechMobileView);
    await blockerWrapper.find('.non-isp-blocker button').trigger('click');
    expect(blockerWrapper.find('.non-isp-blocker').exists()).toBe(true);
    blockerWrapper.unmount();

    authStore.updateTenantFeatures({ isp_module_enabled: true });
    const invStore = useInventoryStore();
    invStore.routers = [
      {
        id: 'r-01',
        display_name: 'CCR-Core',
        ip_address: '10.0.0.1',
        latitude: 10.5,
        longitude: -66.8,
      } as never,
    ];
    const fieldStore = useFieldOpsStore();
    fieldStore.opticalBoxes = [
      {
        id: 'box-1',
        router_id: 'r-01',
        box_code: 'NAP-01',
        capacity_ports: 8,
        splitter_ratio: '1:8',
        latitude: 10.51,
        longitude: -66.81,
      } as never,
    ];
    vi.spyOn(fieldStore, 'fetchOpticalBoxDetail').mockRejectedValue(new Error('offline'));

    const origGeo = navigator.geolocation;
    Object.defineProperty(navigator, 'geolocation', { value: undefined, configurable: true });

    const wrapper = mount(FieldTechMobileView);
    await flushPromises();

    // GPS no soportado + cerrar banner
    await wrapper.find('#btn-global-gps').trigger('click');
    expect(wrapper.text()).toContain('Geolocalización no soportada');
    await wrapper.find('.btn-close-msg').trigger('click');
    expect(wrapper.find('.feedback-banner').exists()).toBe(false);

    // GPS error callback
    Object.defineProperty(navigator, 'geolocation', {
      value: {
        getCurrentPosition: vi.fn((_ok, errCb) => {
          errCb({ message: 'Permiso denegado' });
        }),
      },
      configurable: true,
    });
    await wrapper.find('#btn-global-gps').trigger('click');
    expect(wrapper.text()).toContain('Error GPS: Permiso denegado');

    // Validaciones NAP + botones capacidad + v-model + error API
    await wrapper.find('.capacity-buttons button').trigger('click');
    await wrapper.find('#nap-splitter-ratio').setValue('1:2 + 1:8');
    await wrapper.find('#nap-type-select').setValue('FACHADA');
    await wrapper.find('#nap-pin-input').setValue(-16.2);
    await wrapper.find('#nap-location-input').setValue('Poste 14');
    await wrapper.find('#nap-lat-input').setValue(10.52);
    await wrapper.find('#nap-lng-input').setValue(-66.82);

    await wrapper.find('form').trigger('submit');
    expect(wrapper.text()).toContain('Ingrese un código para la Caja NAP');

    await wrapper.find('#nap-code-input').setValue('NAP-ERR');
    await wrapper.find('#nap-router-select').setValue('');
    await wrapper.find('form').trigger('submit');
    expect(wrapper.text()).toContain('Seleccione un Router MikroTik asignador');

    await wrapper.find('#nap-router-select').setValue('r-01');
    vi.spyOn(fieldStore, 'createOpticalBox').mockRejectedValueOnce(new Error('Error API NAP'));
    await wrapper.find('form').trigger('submit');
    await flushPromises();
    expect(wrapper.text()).toContain('Error API NAP');

    // Click en tarjeta NAP -> cambia a pestaña cliente
    await wrapper.find('.box-mini-card').trigger('click');
    expect(wrapper.find('#tab-btn-customer').classes()).toContain('active');

    // Normalizadores vacíos y no-hex + copiar coords sin NAP
    await wrapper.find('#btn-normalize-serial').trigger('click');
    await wrapper.find('#btn-normalize-mac').trigger('click');
    await wrapper.find('#cust-onu-serial').setValue('hwtc 1122 3344');
    await wrapper.find('#btn-normalize-serial').trigger('click');
    expect((wrapper.find('#cust-onu-serial').element as HTMLInputElement).value).toBe(
      'HWTC11223344',
    );
    await wrapper.find('#cust-onu-mac').setValue('invalid-mac');
    await wrapper.find('#btn-normalize-mac').trigger('click');
    expect((wrapper.find('#cust-onu-mac').element as HTMLInputElement).value).toBe('INVALID-MAC');

    // Validaciones registro cliente + semáforo warning/critical + copiar coords con NAP
    await wrapper.find('#cust-nap-select').setValue('');
    await wrapper.find('.coords-header button').trigger('click');
    expect(wrapper.text()).toContain('Seleccione primero una Caja NAP');

    await wrapper.find('form').trigger('submit');
    expect(wrapper.text()).toContain('Ingrese el identificador de servicio');

    await wrapper.find('#cust-service-id').setValue('CLI-VAL');
    await wrapper.find('#cust-onu-mac').setValue('');
    await wrapper.find('#cust-onu-serial').setValue('');
    await wrapper.find('form').trigger('submit');
    expect(wrapper.text()).toContain('Ingrese la dirección MAC WAN');

    await wrapper.find('#cust-onu-mac').setValue('AA:BB:CC:11:22:33');
    await wrapper.find('form').trigger('submit');
    expect(wrapper.text()).toContain('Seleccione una Caja NAP de conexión');

    await wrapper.find('#cust-nap-select').setValue('box-1');
    await flushPromises();
    await wrapper.find('.coords-header button').trigger('click');
    expect(wrapper.text()).toContain('Coordenadas copiadas de NAP-01');

    await wrapper.find('#cust-drop-meters').setValue(120);
    await wrapper.find('#cust-lat-input').setValue(10.51);
    await wrapper.find('#cust-lng-input').setValue(-66.81);
    await wrapper.find('#cust-rx-power').setValue(-25.5);
    expect(wrapper.find('.meter--warning').exists()).toBe(true);
    await wrapper.find('#cust-rx-power').setValue(-29.0);
    expect(wrapper.find('.meter--critical').exists()).toBe(true);
    await wrapper.find('.port-btn').trigger('click');

    vi.spyOn(fieldStore, 'registerSubscriberDevice').mockRejectedValueOnce(new Error('Err reg'));
    await wrapper.find('form').trigger('submit');
    await flushPromises();
    expect(wrapper.text()).toContain('Err reg');

    Object.defineProperty(navigator, 'geolocation', { value: origGeo, configurable: true });
    wrapper.unmount();
  });

  it('cubre errores Ping/360, selección desde mapa y firma táctil touch', async () => {
    const { http } = await import('@/api/httpClient');
    const authStore = useAuthStore();
    authStore.updateTenantFeatures({ isp_module_enabled: true });

    const fieldStore = useFieldOpsStore();
    fieldStore.recentInstallations = [
      {
        id: 'sub-diag-1',
        tenant_id: 't-1',
        router_id: 'r-01',
        endpoint_identifier: 'CLI-DIAG-1',
        assigned_ipv4: '10.10.10.5',
        device_serial: 'HWTC11112222',
        created_at: '2026-01-01',
        updated_at: '2026-01-01',
      } as never,
    ];

    const wrapper = mount(FieldTechMobileView, {
      global: {
        stubs: {
          UnifiedNetworkMap: {
            name: 'UnifiedNetworkMap',
            template: '<div class="map-stub" />',
          },
        },
      },
    });
    await flushPromises();

    // Seleccionar abonado desde mapa
    await wrapper.find('#tab-btn-map').trigger('click');
    const mapStub = wrapper.findComponent({ name: 'UnifiedNetworkMap' });
    mapStub.vm.$emit('select-subscriber', 'sub-diag-1');
    await flushPromises();
    expect(wrapper.find('#tab-btn-diagnostics').classes()).toContain('active');
    expect(wrapper.text()).toContain('Abonado seleccionado desde mapa');

    // Error Ping 1-Click + Error Endpoint 360 + Respuesta DOWN
    vi.spyOn(fieldStore, 'pingSubscriberLive').mockRejectedValueOnce(new Error('ICMP timeout'));
    await wrapper.find('.diag-btns-group button').trigger('click');
    await flushPromises();
    expect(wrapper.text()).toContain('ICMP timeout');

    vi.spyOn(http, 'post')
      .mockRejectedValueOnce(new Error('360 API Down'))
      .mockResolvedValueOnce({
        status: 200,
        headers: new Headers(),
        data: {
          overall_status: 'DOWN',
          multi_mtu: {
            ping_64: { avg_rtt_ms: 0, packet_loss_pct: 100 },
            ping_1472: { avg_rtt_ms: 0, packet_loss_pct: 100 },
          },
          disconnect_analysis: { matched_logs: [] },
        },
      } as never);

    await wrapper.find('#btn-run-diagnostics-360').trigger('click');
    await flushPromises();
    expect(wrapper.text()).toContain('360 API Down');

    await wrapper.find('#btn-run-diagnostics-360').trigger('click');
    await flushPromises();
    expect(wrapper.text()).toContain('FAIL');

    // Certificación sin firma -> error validación
    const btnCertify = wrapper.find('#btn-certify-order');
    await btnCertify.trigger('click');
    expect(wrapper.text()).toContain('Se requiere la firma táctil');

    // Eventos touchstart/touchmove/touchend/touchcancel en canvas
    const canvas = wrapper.find('#signature-canvas');
    await canvas.trigger('touchstart', { touches: [{ clientX: 10, clientY: 10 }] });
    await canvas.trigger('touchmove', { touches: [{ clientX: 30, clientY: 30 }] });
    await canvas.trigger('touchend');
    await canvas.trigger('touchcancel');

    // Certificación error 422 y error genérico
    vi.spyOn(fieldStore, 'certifyInstallation')
      .mockRejectedValueOnce({ status: 422, detail: 'Firma inválida 422' })
      .mockRejectedValueOnce(new Error('Fallo WORM genérico'));

    await btnCertify.trigger('click');
    await flushPromises();
    expect(wrapper.text()).toContain('Firma inválida 422');

    await btnCertify.trigger('click');
    await flushPromises();
    expect(wrapper.text()).toContain('Fallo WORM genérico');

    // Selección desde historial reciente por teclado
    const recentCard = wrapper.find('.box-mini-card');
    await recentCard.trigger('keydown.enter');
    await recentCard.trigger('keydown.space');
    expect(wrapper.find('#tab-btn-diagnostics').classes()).toContain('active');

    wrapper.unmount();
  });
});
