/* eslint-disable sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import FleetCveMatrix from './FleetCveMatrix.vue';
import { http, type ApiResponse } from '@/api/httpClient';
import type { FleetCveSummary, CveSyncResponse } from '@/types';

const mockPush = vi.fn();
vi.mock('vue-router', () => ({
  useRouter: () => ({
    push: mockPush,
  }),
}));

const CVE_2023 = 'CVE-2023-32154';
const CVE_2024 = 'CVE-2024-38355';

const sampleCveSummary: FleetCveSummary = {
  total_evaluated_routers: 5,
  vulnerable_routers_count: 2,
  critical_routers_count: 1,
  high_routers_count: 1,
  total_unique_cves: 2,
  summary_by_severity: { CRITICAL: 1, HIGH: 1 },
  vulnerable_routers: [
    {
      router_id: 'r-001',
      display_name: 'Edge-CCR2004',
      ros_version: '7.12.0',
      total_vulnerabilities: 2,
      critical_count: 1,
      high_count: 1,
      medium_count: 0,
      max_cvss_score: 9.8,
      recommended_target_version: '7.16.2',
      vulnerabilities: [
        {
          cve_id: CVE_2023,
          title: 'Desbordamiento en IPv6 ND',
          cvss_score: 9.8,
          severity: 'CRITICAL',
          affected_versions_expr: '>=7.0.0,<7.9.2',
          fixed_in_version: '7.9.2',
          description_es: 'Desbordamiento de búfer crítico en IPv6 Router Advertisement.',
          remediation: 'Actualizar a v7.9.2 o deshabilitar IPv6.',
          published_date: '2023-05-22',
          source: 'NIST_NVD',
        },
        {
          cve_id: CVE_2024,
          title: 'Vulnerabilidad REST API',
          cvss_score: 7.5,
          severity: 'HIGH',
          affected_versions_expr: '>=7.0.0,<7.16.0',
          fixed_in_version: '7.16.0',
          description_es: 'Desbordamiento en parsing JSON de la API REST.',
          remediation: 'Actualizar a v7.16.0 o desactivar REST.',
          published_date: '2024-06-18',
          source: 'MIKROTIK',
        },
      ],
    },
  ],
  timestamp: '2026-10-20T21:00:00Z',
  last_synced_at: '2026-10-24T10:00:00Z',
  cache_expires_at: '2026-10-25T10:00:00Z',
  cache_ttl_seconds: 73800,
  is_cache_fresh: true,
  auto_synced: false,
};

describe('FleetCveMatrix.vue — Hito 23.5 Matriz de Vulnerabilidades CVE', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    mockPush.mockReset();

    vi.spyOn(http, 'get').mockImplementation((url: string) => {
      if (url.includes('/api/v1/inventory/cves')) {
        return Promise.resolve({
          data: sampleCveSummary,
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

    vi.spyOn(http, 'post').mockImplementation((url: string) => {
      if (url.includes('/api/v1/inventory/cves/sync')) {
        const syncRes: CveSyncResponse = {
          success: true,
          source_url: 'https://mikrotik.com/supportsec',
          total_cves: 23,
          updated_at: '2026-10-20T21:00:00Z',
          message:
            'Catálogo de CVEs actualizado exitosamente desde MikroTik Security (https://mikrotik.com/supportsec y https://nvd.nist.gov/vuln/search?keyword=mikrotik&resultType=records) con 23 boletines oficiales.',
        };
        return Promise.resolve({
          data: syncRes,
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

  it('monta correctamente y muestra el título semántico h1', async () => {
    const wrapper = mount(FleetCveMatrix);
    await wrapper.vm.$nextTick();

    const h1 = wrapper.find('h1');
    expect(h1.exists()).toBe(true);
    expect(h1.text()).toContain('Matriz de Vulnerabilidades CVE');
  });

  it('renderiza tarjetas KPI con los valores evaluados de la flota', async () => {
    const wrapper = mount(FleetCveMatrix);
    // Esperar resolución de promesas
    await flushPromises();
    await wrapper.vm.$nextTick();

    const kpiCards = wrapper.findAll('.kpi-card');
    expect(kpiCards.length).toBe(4);

    const evaluatedVal = wrapper.find('.kpi-val');
    expect(evaluatedVal.text()).toBe('5');

    const recommendedVer = wrapper.find('.kpi-val--cyan');
    expect(recommendedVer.text()).toBe('7.16.2');
  });

  it('lista las vulnerabilidades únicas en la tabla táctica', async () => {
    const wrapper = mount(FleetCveMatrix);
    await flushPromises();
    await wrapper.vm.$nextTick();

    const rows = wrapper.findAll('.cve-row');
    expect(rows.length).toBe(2);
    expect(wrapper.text()).toContain(CVE_2023);
    expect(wrapper.text()).toContain(CVE_2024);
  });

  it('permite filtrar por severidad de vulnerabilidad', async () => {
    const wrapper = mount(FleetCveMatrix);
    await flushPromises();
    await wrapper.vm.$nextTick();

    const select = wrapper.find('#cve-severity-filter');
    await select.setValue('CRITICAL');
    await wrapper.vm.$nextTick();

    const rows = wrapper.findAll('.cve-row');
    expect(rows.length).toBe(1);
    expect(wrapper.text()).toContain(CVE_2023);
    expect(wrapper.text()).not.toContain(CVE_2024);
  });

  it('permite filtrar por fuente oficial de vulnerabilidad (MikroTik vs NIST NVD)', async () => {
    const wrapper = mount(FleetCveMatrix);
    await flushPromises();
    await wrapper.vm.$nextTick();

    const sourceSelect = wrapper.find('#cve-source-filter');
    expect(sourceSelect.exists()).toBe(true);

    // Filtrar solo MIKROTIK
    await sourceSelect.setValue('MIKROTIK');
    await wrapper.vm.$nextTick();
    let rows = wrapper.findAll('.cve-row');
    expect(rows.length).toBe(1);
    expect(wrapper.text()).toContain(CVE_2024);
    expect(wrapper.text()).not.toContain(CVE_2023);

    // Filtrar solo NIST_NVD
    await sourceSelect.setValue('NIST_NVD');
    await wrapper.vm.$nextTick();
    rows = wrapper.findAll('.cve-row');
    expect(rows.length).toBe(1);
    expect(wrapper.text()).toContain(CVE_2023);
    expect(wrapper.text()).not.toContain(CVE_2024);

    // Restablecer a ALL
    await sourceSelect.setValue('ALL');
    await wrapper.vm.$nextTick();
    rows = wrapper.findAll('.cve-row');
    expect(rows.length).toBe(2);
  });

  it('muestra las insignias de fuente y el enlace oficial a NIST NVD en el detalle desplegado', async () => {
    const wrapper = mount(FleetCveMatrix);
    await flushPromises();
    await wrapper.vm.$nextTick();

    // Insignias en tabla
    const badgeNvd = wrapper.find('.badge-source--nist_nvd');
    expect(badgeNvd.exists()).toBe(true);
    expect(badgeNvd.text()).toBe('NIST NVD');

    const badgeMk = wrapper.find('.badge-source--mikrotik');
    expect(badgeMk.exists()).toBe(true);
    expect(badgeMk.text()).toBe('MikroTik');

    // Desplegar detalle y verificar enlace oficial a NIST NVD
    const toggleBtn = wrapper.find('.btn-toggle-details');
    await toggleBtn.trigger('click');
    await wrapper.vm.$nextTick();

    const nvdLink = wrapper.find('a.cve-nvd-link');
    expect(nvdLink.exists()).toBe(true);
    expect(nvdLink.attributes('href')).toBe(`https://nvd.nist.gov/vuln/detail/${CVE_2023}`);
    expect(nvdLink.text()).toContain('Ver Ficha Oficial en NIST NVD');
  });

  it('expande detalles al hacer clic en botón de detalle', async () => {
    const wrapper = mount(FleetCveMatrix);
    await flushPromises();
    await wrapper.vm.$nextTick();

    const toggleBtn = wrapper.find('.btn-toggle-details');
    await toggleBtn.trigger('click');
    await wrapper.vm.$nextTick();

    expect(wrapper.find('.cve-details-row').exists()).toBe(true);
    expect(wrapper.text()).toContain('Mitigación y Remediación Sugerida:');
    expect(wrapper.text()).toContain('Edge-CCR2004');
  });

  it('ejecuta sincronización remota al pulsar botón de sincronizar', async () => {
    const wrapper = mount(FleetCveMatrix);
    await flushPromises();
    await wrapper.vm.$nextTick();

    const syncBtn = wrapper.find('.btn-sync-cve');
    await syncBtn.trigger('click');
    await flushPromises();
    await wrapper.vm.$nextTick();

    expect(http.post).toHaveBeenCalledWith('/api/v1/inventory/cves/sync');
    expect(wrapper.find('.banner-success').exists()).toBe(true);
    expect(wrapper.find('.banner-success').text()).toContain('actualizado exitosamente');
    expect(wrapper.find('.banner-success').text()).toContain('mikrotik.com/supportsec');
  });

  it('navega hacia operaciones masivas al pulsar botón de actualizar flota', async () => {
    const wrapper = mount(FleetCveMatrix);
    await flushPromises();
    await wrapper.vm.$nextTick();

    const remediateBtn = wrapper.find('.btn-remediate-fleet');
    await remediateBtn.trigger('click');

    expect(mockPush).toHaveBeenCalledWith({
      path: '/bulk-ops',
      query: {
        template: 'ACTUALIZACION_ROUTEROS_Y_FIRMWARE',
        channel: 'stable',
        from: 'cve',
        recommended: '7.16.2',
      },
    });
  });

  it('despliega el badge de estado de caché de 24 horas vigente con tiempo restante', async () => {
    const wrapper = mount(FleetCveMatrix);
    await flushPromises();
    await wrapper.vm.$nextTick();

    const badge = wrapper.find('[data-testid="cve-cache-badge"]');
    expect(badge.exists()).toBe(true);
    expect(badge.classes()).toContain('cve-cache-badge--fresh');
    expect(badge.text()).toContain('Caché oficial vigente (expira en 20h 30m)');
    expect(badge.text()).toContain('Última descarga:');
  });

  it('muestra mensaje informativo de bienvenida cuando auto_synced es true', async () => {
    vi.spyOn(http, 'get').mockImplementationOnce(() => {
      const autoSyncSummary: FleetCveSummary = {
        ...sampleCveSummary,
        auto_synced: true,
      };
      return Promise.resolve({
        data: autoSyncSummary,
        status: 200,
        headers: new Headers(),
      } as unknown as ApiResponse);
    });

    const wrapper = mount(FleetCveMatrix);
    await flushPromises();
    await wrapper.vm.$nextTick();

    const banner = wrapper.find('.banner-success');
    expect(banner.exists()).toBe(true);
    expect(banner.text()).toContain(
      'sincronizados automáticamente al ingresar por primera vez en el día',
    );
  });

  it('muestra insignias CVSS v4.0 + attack_vector y despliega panel colapsable de CVEs sin CPE en revisión', async () => {
    const summaryWithV4: FleetCveSummary = {
      ...sampleCveSummary,
      vulnerable_routers: [
        {
          ...sampleCveSummary.vulnerable_routers[0],
          vulnerabilities: [
            {
              ...sampleCveSummary.vulnerable_routers[0].vulnerabilities[0],
              cvss_version: '4.0',
              attack_vector: 'NETWORK',
            },
          ],
        },
      ],
      unanalyzed_cves: [
        {
          cve_id: 'CVE-2026-44100',
          vuln_status: 'Awaiting Analysis',
          description_es: 'Vulnerabilidad recién publicada pendiente de CPE en NVD.',
          published_date: '2026-05-01',
          nvd_url: 'https://nvd.nist.gov/vuln/detail/CVE-2026-44100',
        },
      ],
    };
    vi.spyOn(http, 'get').mockResolvedValueOnce({
      data: summaryWithV4,
      status: 200,
      headers: new Headers(),
    } as unknown as ApiResponse);

    const wrapper = mount(FleetCveMatrix);
    await flushPromises();
    await wrapper.vm.$nextTick();

    expect(wrapper.text()).toContain('v4.0');
    expect(wrapper.text()).toContain('NETWORK');

    const unanalyzedPanel = wrapper.find('[data-testid="unanalyzed-cve-panel"]');
    expect(unanalyzedPanel.exists()).toBe(true);
    const toggleBtn = unanalyzedPanel.find('button');
    await toggleBtn.trigger('click');
    await wrapper.vm.$nextTick();
    expect(unanalyzedPanel.text()).toContain('CVE-2026-44100');
  });
});
