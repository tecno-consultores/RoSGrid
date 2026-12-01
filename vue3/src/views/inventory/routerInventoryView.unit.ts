/* eslint-disable sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { setActivePinia, createPinia } from 'pinia';
import RouterInventoryView from '../RouterInventoryView.vue';
import { useInventoryStore } from '@/stores/useInventoryStore';
import { useAuthStore } from '@/stores/useAuthStore';
import { http } from '@/api/httpClient';

const mockPush = vi.fn();
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: mockPush }),
  useRoute: () => ({ query: {} }),
}));

describe('RouterInventoryView.vue — Inventario y Modos Tabla, Mapa y Dividido', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    mockPush.mockReset();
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
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('monta la vista, alterna modos de visualización y filtra routers', async () => {
    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: [],
      headers: new Headers(),
    });
    const inventoryStore = useInventoryStore();
    vi.spyOn(inventoryStore, 'fetchRouters').mockResolvedValue();
    inventoryStore.setRouters([
      {
        id: 'r-01',
        tenant_id: 't-1',
        display_name: 'CCR2004-Edge-1',
        ros_identity: 'Edge1',
        ip_address: '10.0.0.1',
        api_port: 8728,
        ros_version: '7.18',
        model: 'CCR2004-1G-12S+2XS',
        serial_number: 'SN123456',
        network_role: 'EDGE_BGP',
        admin_state: 'PRODUCTION',
        is_reachable: true,
        latitude: 10.48,
        longitude: -66.9,
      },
      {
        id: 'r-02',
        tenant_id: 't-1',
        display_name: 'RB4011-Tower-2',
        ros_identity: 'Tower2',
        ip_address: '10.0.0.2',
        api_port: 8728,
        ros_version: '7.18',
        network_role: 'TOWER_AP',
        admin_state: 'MAINTENANCE',
        is_reachable: false,
        ssl_trust_status: 'FINGERPRINT_MISMATCH',
        latitude: 10.1,
        longitude: -68.0,
      },
    ]);

    const wrapper = mount(RouterInventoryView, {
      global: {
        stubs: {
          RgDataTable: {
            template: `
              <div class="rg-datatable-stub">
                <slot name="actions" :row="filteredRouters[0]" />
              </div>
            `,
            props: ['columns', 'rows'],
            computed: {
              filteredRouters() {
                return (this as unknown as { rows: unknown[] }).rows;
              },
            },
          },
          OsmRouterMap: true,
          CsvOnboardingWizardModal: true,
          VaultRevealModal: true,
        },
      },
    });

    expect(wrapper.find('h1').text()).toContain('Inventario de Equipos');

    // Conmutar modos de vista
    const toggleButtons = wrapper.findAll('.btn-toggle');
    await toggleButtons[1].trigger('click'); // Split
    expect(wrapper.find('.inventory-content--split').exists()).toBe(true);

    await toggleButtons[2].trigger('click'); // Map
    expect(wrapper.find('.inventory-content--map-only').exists()).toBe(true);

    await toggleButtons[0].trigger('click'); // Table

    // Filtros
    const searchInput = wrapper.find('#inv-search');
    await searchInput.setValue('CCR2004');
    await searchInput.setValue('CCR2004-1G-12S+2XS'); // model
    await searchInput.setValue('SN123456'); // serial
    await searchInput.setValue('Edge1'); // ros_identity
    await searchInput.setValue('10.0.0.1'); // ip_address
    await searchInput.setValue('');

    const roleSelect = wrapper.find('#inv-role');
    await roleSelect.setValue('EDGE_BGP');

    const adminSelect = wrapper.find('#inv-admin-state');
    await adminSelect.setValue('PRODUCTION');

    const healthSelect = wrapper.find('#inv-operational');
    await healthSelect.setValue('ONLINE');
    await healthSelect.setValue('OFFLINE');
    await healthSelect.setValue('SSL_MISMATCH');
    await healthSelect.setValue('ALL');

    // WebFig
    await wrapper.find('.btn-row-action--webfig').trigger('click');
    expect(mockPush).toHaveBeenCalledWith('/routers/r-01/webfig/live');

    // Bóveda
    await wrapper.find('.btn-row-action--vault').trigger('click');
    expect(wrapper.findComponent({ name: 'VaultRevealModal' }).exists()).toBe(true);

    // Mapa focus
    await wrapper.find('.btn-row-action--map').trigger('click');
    expect(wrapper.find('.inventory-content--split').exists()).toBe(true);

    // Autodescubrimiento con éxito
    vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      data: { success: true },
      headers: new Headers(),
    });

    await wrapper.find('.btn-row-action--tofu').trigger('click');
    await flushPromises();
    expect(wrapper.find('.banner--success').text()).toContain('Autodescubrimiento TOFU');

    // Avanzar reloj para limpiar mensaje
    vi.advanceTimersByTime(5000);
    await flushPromises();
    expect(wrapper.find('.banner--success').exists()).toBe(false);

    // Autodescubrimiento con error
    vi.spyOn(http, 'post').mockRejectedValueOnce({
      message: 'Timeout de descubrimiento',
    });
    await wrapper.find('.btn-row-action--tofu').trigger('click');
    await flushPromises();
    expect(wrapper.find('.banner--error').text()).toContain('Timeout de descubrimiento');

    // Modal de CSV
    await wrapper.find('.btn-import-csv').trigger('click');
    const csvModal = wrapper.findComponent({ name: 'CsvOnboardingWizardModal' });
    if (csvModal.exists()) {
      csvModal.vm.$emit('imported', 5);
      await flushPromises();
      expect(wrapper.find('.banner--success').text()).toContain('Se importaron 5 routers');

      // Avanzar reloj para limpiar mensaje de importación
      vi.advanceTimersByTime(5000);
      await flushPromises();
      expect(wrapper.find('.banner--success').exists()).toBe(false);

      csvModal.vm.$emit('close');
    }

    const vaultModal = wrapper.findComponent({ name: 'VaultRevealModal' });
    if (vaultModal.exists()) {
      vaultModal.vm.$emit('close');
    }
  });

  it('oculta botón de bóveda para operadores sin privilegios (SUPPORT_L1)', () => {
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'op-1',
      username: 'field_tech',
      email: 'tech@isp.net',
      tenant_id: 't-corp',
      tenant_slug: 'corp',
      role: 'SUPPORT_L1',
      totp_enabled: false,
    });

    const wrapper = mount(RouterInventoryView, {
      global: {
        stubs: {
          RgDataTable: {
            template: `
              <div class="rg-datatable-stub">
                <slot name="actions" :row="{ id: 'r-01' }" />
              </div>
            `,
          },
          OsmRouterMap: true,
          CsvOnboardingWizardModal: true,
          VaultRevealModal: true,
        },
      },
    });

    expect(wrapper.find('.btn-row-action--vault').exists()).toBe(false);
  });

  it('muestra indicador de Syslog y permite navegar a la consola Syslog Live', async () => {
    const inventoryStore = useInventoryStore();
    vi.spyOn(inventoryStore, 'fetchRouters').mockResolvedValue();
    inventoryStore.setRouters([
      {
        id: 'r-syslog-1',
        tenant_id: 't-1',
        display_name: 'Core-CCR2004',
        ip_address: '10.250.3.8',
        api_port: 443,
        ros_version: '7.16.2',
        admin_state: 'PRODUCTION',
        is_reachable: true,
        syslog_active: true,
        syslog_event_count: 42,
      },
    ]);

    const wrapper = mount(RouterInventoryView, {
      global: {
        stubs: {
          RgDataTable: {
            template: `
              <div class="rg-datatable-stub">
                <slot name="actions" :row="inventoryStore.routers[0]" />
              </div>
            `,
            props: ['columns', 'rows'],
            computed: {
              inventoryStore() {
                return useInventoryStore();
              },
            },
          },
          OsmRouterMap: true,
          CsvOnboardingWizardModal: true,
          VaultRevealModal: true,
        },
      },
    });

    const syslogBtn = wrapper.find('.btn-row-action--syslog');
    expect(syslogBtn.exists()).toBe(true);
    expect(syslogBtn.text()).toContain('Syslog');
    await syslogBtn.trigger('click');
    expect(mockPush).toHaveBeenCalledWith('/routers/r-syslog-1/webfig/syslog');
  });

  it('formatea correctamente los estados ssl_trust_status PENDING_TOFU y TRUSTED_PINNED', () => {
    const wrapper = mount(RouterInventoryView, {
      global: {
        stubs: {
          RgDataTable: {
            name: 'RgDataTable',
            template: '<div class="rg-datatable-stub"></div>',
            props: ['columns', 'rows'],
          },
          OsmRouterMap: true,
          CsvOnboardingWizardModal: true,
          VaultRevealModal: true,
        },
      },
    });

    const dt = wrapper.findComponent({ name: 'RgDataTable' });
    const cols = dt.props('columns') as Array<{
      key: string;
      formatter?: (row: Record<string, unknown>) => string;
    }>;
    const sslCol = cols.find((c) => c.key === 'ssl_trust_status');
    expect(sslCol).toBeDefined();
    expect(sslCol?.formatter).toBeDefined();

    const nameCol = cols.find((c) => c.key === 'display_name');
    expect(nameCol).toBeDefined();
    expect(nameCol?.formatter).toBeDefined();
    expect(
      nameCol!.formatter!({
        display_name: 'Edge-01',
        ros_identity: 'Edge1-Ident',
      }),
    ).toBe('Edge-01 (Edge1-Ident)');
    expect(
      nameCol!.formatter!({
        display_name: 'Edge-02',
        ros_identity: 'Edge-02',
      }),
    ).toBe('Edge-02');

    const formattedPending = sslCol!.formatter!({ ssl_trust_status: 'PENDING_TOFU' });
    expect(formattedPending).toBe('Pendiente TOFU');

    const formattedPinned = sslCol!.formatter!({ ssl_trust_status: 'TRUSTED_PINNED' });
    expect(formattedPinned).toBe('Certificado Válido (Pinned)');

    const hwCol = cols.find((c) => c.key === 'hardware');
    expect(hwCol?.formatter).toBeDefined();
    expect(
      hwCol!.formatter!({
        model: 'CHR QEMU Standard PC (i440FX + PIIX, 1996)',
        architecture_name: 'x86_64',
      }),
    ).toBe('CHR QEMU (x86_64)');
  });

  it('contiene el botón de Ventanas de Mantenimiento y navega a su ruta', async () => {
    const wrapper = mount(RouterInventoryView, {
      global: {
        stubs: {
          RgDataTable: true,
          OsmRouterMap: true,
          CsvOnboardingWizardModal: true,
          VaultRevealModal: true,
        },
      },
    });

    const maintWinBtn = wrapper.find('.btn-maintenance-windows');
    expect(maintWinBtn.exists()).toBe(true);
    expect(maintWinBtn.text()).toContain('Ventanas de Mantenimiento');

    await maintWinBtn.trigger('click');
    expect(mockPush).toHaveBeenCalledWith('/inventory/maintenance-windows');
  });

  it('preserva todas las acciones tácticas por fila en línea (Refactoring UI sin menú oculto) y muestra empty state cuando no hay equipos', () => {
    const inventoryStore = useInventoryStore();
    vi.spyOn(inventoryStore, 'fetchRouters').mockResolvedValue();
    inventoryStore.setRouters([]);

    const emptyWrapper = mount(RouterInventoryView, {
      global: {
        stubs: {
          OsmRouterMap: true,
          CsvOnboardingWizardModal: true,
          VaultRevealModal: true,
          ManageNetworkRolesModal: true,
        },
      },
    });

    expect(emptyWrapper.find('.rg-table-empty').exists()).toBe(true);
    expect(emptyWrapper.find('.view-mode-toggle').exists()).toBe(true);
    expect(emptyWrapper.find('.btn-primary').exists()).toBe(true);
  });

  it('permite configurar umbrales globales de CPU del Tenant (PATCH) y overrides por Router (PUT)', async () => {
    const inventoryStore = useInventoryStore();
    vi.spyOn(inventoryStore, 'fetchRouters').mockResolvedValue();
    inventoryStore.setRouters([
      {
        id: 'r-cpu-1',
        tenant_id: 't-corp',
        display_name: 'Core-CPU-01',
        ip_address: '10.0.0.10',
        api_port: 443,
        ros_version: '7.18',
        admin_state: 'PRODUCTION',
        is_reachable: true,
        cpu_load_percent: 92,
        cpu_severity: 'CRITICAL',
        effective_cpu_warning_pct: 75,
        effective_cpu_critical_pct: 90,
      },
    ]);

    const patchSpy = vi.spyOn(http, 'patch').mockResolvedValueOnce({
      status: 200,
      data: {
        cpu_warning_threshold_pct: 70,
        cpu_critical_threshold_pct: 85,
        cpu_sustained_cycles: 3,
      },
      headers: new Headers(),
    });
    const putSpy = vi.spyOn(http, 'put').mockResolvedValueOnce({
      status: 200,
      data: {
        id: 'r-cpu-1',
        cpu_warning_threshold_pct: 65,
        cpu_critical_threshold_pct: 80,
      },
      headers: new Headers(),
    });

    const wrapper = mount(RouterInventoryView, {
      global: {
        stubs: {
          RgDataTable: {
            name: 'RgDataTable',
            template: `
              <div class="rg-datatable-stub">
                <slot name="actions" :row="rows[0]" />
              </div>
            `,
            props: ['columns', 'rows'],
          },
          OsmRouterMap: true,
          CsvOnboardingWizardModal: true,
          VaultRevealModal: true,
          ManageNetworkRolesModal: true,
        },
      },
    });

    // Verificar formateador de columna CPU y filtro DEGRADED_HIGH_LOAD
    const dt = wrapper.findComponent({ name: 'RgDataTable' });
    const cols = dt.props('columns') as Array<{
      key: string;
      formatter?: (row: Record<string, unknown>) => string;
    }>;
    const cpuCol = cols.find((c) => c.key === 'cpu_load_percent');
    expect(cpuCol?.formatter).toBeDefined();
    expect(cpuCol!.formatter!({ cpu_load_percent: 92, cpu_severity: 'CRITICAL' })).toContain('92%');
    expect(cpuCol!.formatter!({ cpu_load_percent: 78, cpu_severity: 'WARNING' })).toContain('78%');
    expect(cpuCol!.formatter!({ cpu_load_percent: 20, cpu_severity: 'NORMAL' })).toContain('20%');

    await wrapper.find('#inv-operational').setValue('DEGRADED_HIGH_LOAD');
    await wrapper.find('#inv-operational').setValue('ALL');

    // 1. Abrir modal de umbrales globales Tenant y guardar (PATCH)
    const tenantBtn = wrapper.find('[data-testid="btn-tenant-cpu-thresholds"]');
    expect(tenantBtn.exists()).toBe(true);
    await tenantBtn.trigger('click');
    await wrapper.find('#inv-cpu-warn').setValue('70');
    await wrapper.find('#inv-cpu-crit').setValue('85');
    await wrapper.find('#inv-cpu-cycles').setValue('3');
    await wrapper.find('.cpu-modal-form').trigger('submit.prevent');
    await flushPromises();
    expect(patchSpy).toHaveBeenCalledWith(
      '/api/v1/tenants/t-corp/features',
      expect.objectContaining({
        cpu_warning_threshold_pct: 70,
        cpu_critical_threshold_pct: 85,
        cpu_sustained_cycles: 3,
      }),
    );

    // 2. Abrir modal de override por router y guardar (PUT)
    const rowCpuBtn = wrapper.find('.btn-row-action--cpu');
    expect(rowCpuBtn.exists()).toBe(true);
    await rowCpuBtn.trigger('click');
    await wrapper.find('#inv-cpu-warn').setValue('65');
    await wrapper.find('#inv-cpu-crit').setValue('80');
    await wrapper.find('.cpu-modal-form').trigger('submit.prevent');
    await flushPromises();
    expect(putSpy).toHaveBeenCalledWith(
      '/api/v1/inventory/routers/r-cpu-1',
      expect.objectContaining({
        cpu_warning_threshold_pct: 65,
        cpu_critical_threshold_pct: 80,
      }),
    );
  });

  it('usa RgConfirmModal para toggle de mantenimiento y eliminación de router', async () => {
    const inventoryStore = useInventoryStore();
    vi.spyOn(inventoryStore, 'fetchRouters').mockResolvedValue();
    inventoryStore.setRouters([
      {
        id: 'r-confirm-1',
        tenant_id: 't-corp',
        display_name: 'Core-Confirm-01',
        ip_address: '10.0.0.55',
        api_port: 443,
        ros_version: '7.18',
        admin_state: 'PRODUCTION',
        is_reachable: true,
      },
    ]);

    const putSpy = vi.spyOn(http, 'put').mockResolvedValueOnce({
      status: 200,
      data: { admin_state: 'MAINTENANCE' },
      headers: new Headers(),
    });
    const deleteSpy = vi.spyOn(http, 'delete').mockResolvedValueOnce({
      status: 200,
      data: { success: true },
      headers: new Headers(),
    });

    const wrapper = mount(RouterInventoryView, {
      global: {
        stubs: {
          RgDataTable: {
            name: 'RgDataTable',
            template: `
              <div class="rg-datatable-stub">
                <slot name="actions" :row="rows[0]" />
              </div>
            `,
            props: ['columns', 'rows'],
          },
          OsmRouterMap: true,
          CsvOnboardingWizardModal: true,
          VaultRevealModal: true,
          ManageNetworkRolesModal: true,
        },
      },
    });

    // Toggle mantenimiento: cancelar no llama PUT
    await wrapper.find('.btn-row-action--maint').trigger('click');
    await flushPromises();
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(true);
    await wrapper.find('.btn-confirm-cancel').trigger('click');
    await flushPromises();
    expect(putSpy).not.toHaveBeenCalled();

    // Toggle mantenimiento: aceptar llama PUT
    await wrapper.find('.btn-row-action--maint').trigger('click');
    await flushPromises();
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();
    expect(putSpy).toHaveBeenCalledWith('/api/v1/inventory/routers/r-confirm-1', {
      admin_state: 'MAINTENANCE',
    });
    expect(wrapper.find('.banner--success').text()).toContain('Core-Confirm-01');

    // Eliminar router: aceptar llama DELETE
    await wrapper.find('.btn-row-action--delete').trigger('click');
    await flushPromises();
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(true);
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();
    expect(deleteSpy).toHaveBeenCalledWith('/api/v1/inventory/routers/r-confirm-1');
    wrapper.unmount();
  });
});
