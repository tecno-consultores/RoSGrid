/* eslint-disable sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import EnterpriseComplianceView from './EnterpriseComplianceView.vue';
import { http } from '@/api/httpClient';
import { useInventoryStore } from '@/stores/useInventoryStore';
import { useAuthStore } from '@/stores/useAuthStore';
import type { CisDirectiveResult } from '@/types';

const T_CORP = 'tenant-test-11x';
const ROUTER_NAME = 'Core-Border-CCR2116';

function buildBaseDirectives(): CisDirectiveResult[] {
  const directives: CisDirectiveResult[] = [];
  for (let i = 1; i <= 14; i++) {
    const passed = i <= 6;
    directives.push({
      code: `CIS-1.${i}`,
      title: `Directiva Base CIS 1.${i}`,
      category: 'CONTROL_PLANE',
      weight: 10,
      severity: 'HIGH',
      enabled: true,
      passed,
      finding: passed ? 'Configuración óptima' : 'Vulnerabilidad detectada',
      evidence: passed ? [] : [`evidencia:item-${i}`],
      remediation_cmd: `/ip service set test${i} disabled=yes`,
      profile_target: 'ALL',
      standard_ref: `CIS Benchmark 1.${i}`,
      standard_url: `https://www.cisecurity.org/benchmark/mikrotik#1.${i}`,
      reference_url: `https://manual.mikrotik.com/docs/service-${i}`,
      rationale: `Protección base de plano de control 1.${i}`,
    });
  }
  directives.push(
    {
      code: 'CIS-2.1',
      title: 'NTP Seguro',
      category: 'INTEGRITY',
      weight: 10,
      severity: 'MEDIUM',
      enabled: true,
      passed: true,
      finding: 'NTP sincronizado',
      evidence: [],
      remediation_cmd: '/system ntp client set enabled=yes',
      profile_target: 'ALL',
      standard_ref: 'RFC 5905',
      standard_url: 'https://datatracker.ietf.org/doc/html/rfc5905',
      reference_url: 'https://manual.mikrotik.com/docs/ntp',
      rationale: 'Sincronización horaria criptográfica',
    },
    {
      code: 'CIS-2.2',
      title: 'Syslog Centralizado Cifrado',
      category: 'INTEGRITY',
      weight: 10,
      severity: 'MEDIUM',
      enabled: true,
      passed: false,
      finding: 'Syslog remoto no configurado',
      evidence: ['syslog:sin-destino-remoto'],
      remediation_cmd: '/system logging action add name=rosgridsyslog target=remote',
      profile_target: 'ALL',
      standard_ref: 'CIS 2.2 / RFC 5424',
      standard_url: 'https://datatracker.ietf.org/doc/html/rfc5424',
      reference_url: 'https://manual.mikrotik.com/docs/log',
      rationale: 'Trazabilidad de auditoría WORM',
    },
  );
  return directives;
}

function buildProfileDirectiveItem(
  prefix: 'ISP' | 'CORP',
  profile: 'ISP' | 'CORPORATE',
  index: number,
): CisDirectiveResult {
  const isIsp = prefix === 'ISP';
  const passed = isIsp ? index <= 2 : index <= 3;
  const isWifi = !isIsp && index === 9;
  return {
    code: `CIS-${prefix}-${index}`,
    title: `Directiva ${isIsp ? 'ISP' : 'Empresa'} ${index}`,
    category: isIsp ? 'ISP_HARDENING' : isWifi ? 'WIFI_SECURITY' : 'DATA_PLANE',
    weight: 10,
    severity: isIsp ? 'CRITICAL' : 'HIGH',
    enabled: !isIsp || index <= 6,
    passed,
    finding: passed ? 'Configuración conforme' : 'Hallazgo detectado',
    evidence: passed ? [] : [`${prefix.toLowerCase()}:hallazgo-${index}`],
    remediation_cmd: `/ip firewall filter add comment="CIS-${prefix}-${index}" action=drop`,
    profile_target: profile,
    standard_ref: `Ref CIS-${prefix}-${index}`,
    standard_url: 'https://datatracker.ietf.org/doc/html/bcp38',
    reference_url: `https://manual.mikrotik.com/docs/${prefix.toLowerCase()}-${index}`,
    rationale: `Justificación CIS-${prefix}-${index}`,
  };
}

function buildProfileDirectives(
  prefix: 'ISP' | 'CORP',
  profile: 'ISP' | 'CORPORATE',
): CisDirectiveResult[] {
  return Array.from({ length: 10 }, (_, idx) =>
    buildProfileDirectiveItem(prefix, profile, idx + 1),
  );
}

function generate36Directives(): CisDirectiveResult[] {
  return [
    ...buildBaseDirectives(),
    ...buildProfileDirectives('ISP', 'ISP'),
    ...buildProfileDirectives('CORP', 'CORPORATE'),
  ];
}

describe('EnterpriseComplianceView.vue — CIS Benchmark 36 Directivas y Evidencia Granular', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();

    const authStore = useAuthStore();
    authStore.user = {
      id: 'u-11x',
      email: 'security-noc@rosgrid.io',
      username: 'sec_admin',
      tenant_id: T_CORP,
      tenant_slug: 'isp-telecom',
      role: 'SUPERADMIN_GLOBAL',
      totp_enabled: true,
      features: {
        cis_audit_enabled: true,
        config_drift_monitoring_enabled: true,
        sdwan_orchestrator_enabled: true,
        sla_tracker_enabled: true,
        capsman_wifi_enabled: true,
        outbound_webhooks_enabled: true,
      },
    };
    authStore.tenantFeatures = {
      cis_audit_enabled: true,
      config_drift_monitoring_enabled: true,
      sdwan_orchestrator_enabled: true,
      sla_tracker_enabled: true,
      capsman_wifi_enabled: true,
      outbound_webhooks_enabled: true,
    };

    const inventoryStore = useInventoryStore();
    inventoryStore.routers = [
      {
        id: 'r-border-1',
        tenant_id: T_CORP,
        display_name: ROUTER_NAME,
        ip_address: '10.250.3.1',
        api_port: 443,
        network_role: 'EDGE',
        admin_state: 'PRODUCTION',
        ros_version: '7.16',
        is_reachable: true,
      },
    ];

    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      let data: unknown = [];
      if (url.includes('/compliance/cis-audit/')) {
        data = {
          router_id: 'r-border-1',
          router_name: ROUTER_NAME,
          security_score: 75,
          compliance_grade: 'B',
          total_directives: 36,
          passed_directives: 12,
          failed_directives: 24,
          directives: generate36Directives(),
          audited_at: new Date().toISOString(),
        };
      } else if (url.includes('/compliance/cis-policies')) {
        data = {
          tenant_id: T_CORP,
          profile: 'CORPORATE',
          updated_at: new Date().toISOString(),
          rules: [],
        };
      }
      return {
        data,
        status: 200,
        headers: new Headers(),
      } as never;
    });

    vi.spyOn(http, 'post').mockResolvedValue({
      data: {
        router_id: 'r-border-1',
        applied_directives_count: 1,
        new_security_score: 80,
        executed_under_safemode: true,
        safemode_timeout_seconds: 60,
      },
      status: 200,
      headers: new Headers(),
    } as never);

    vi.spyOn(http, 'put').mockResolvedValue({
      data: {
        tenant_id: T_CORP,
        profile: 'CORPORATE',
        updated_at: new Date().toISOString(),
        rules: [],
      },
      status: 200,
      headers: new Headers(),
    } as never);
  });

  it('renderiza las 36 directivas CIS, evidencias granulares y enlaces oficiales', async () => {
    const wrapper = mount(EnterpriseComplianceView);
    const cisTabBtn = wrapper.find('#tab-btn-cis');
    await cisTabBtn.trigger('click');

    await vi.waitFor(() => {
      const rows = wrapper.findAll('.cis-table tbody tr');
      expect(rows.length).toBe(36);
    });

    // Validar renderizado de chips de evidencia granular en directivas fallidas
    const evidenceChips = wrapper.findAll('.cis-evidence-chip');
    expect(evidenceChips.length).toBeGreaterThan(0);
    expect(wrapper.text()).toContain('evidencia:item-7');

    // Validar enlaces externos al estándar y manual MikroTik oficial
    const standardLinks = wrapper.findAll('a.cis-standard-link');
    expect(standardLinks.length).toBeGreaterThan(0);
    const firstStandardLink = standardLinks[0];
    expect(firstStandardLink.attributes('target')).toBe('_blank');
    expect(firstStandardLink.attributes('rel')).toContain('noopener');

    const mikrotikLinks = wrapper.findAll('a.cis-reference-link');
    expect(mikrotikLinks.length).toBeGreaterThan(0);
    expect(mikrotikLinks[0].attributes('href')).toContain('manual.mikrotik.com');
  });

  it('permite filtrar directivas por perfil (Todos, ISP, Empresa, Activas, Inactivas)', async () => {
    const wrapper = mount(EnterpriseComplianceView);
    const cisTabBtn = wrapper.find('#tab-btn-cis');
    await cisTabBtn.trigger('click');

    await vi.waitFor(() => {
      expect(wrapper.findAll('.cis-table tbody tr').length).toBe(36);
    });

    // Filtro ISP (ALL + ISP) = 16 + 10 = 26
    const filterIspBtn = wrapper.find('#filter-cis-isp');
    expect(filterIspBtn.exists()).toBe(true);
    await filterIspBtn.trigger('click');
    const ispRows = wrapper.findAll('.cis-table tbody tr');
    expect(ispRows.length).toBe(26);

    // Filtro Empresa (ALL + CORPORATE) = 16 + 10 = 26
    const filterCorpBtn = wrapper.find('#filter-cis-corporate');
    expect(filterCorpBtn.exists()).toBe(true);
    await filterCorpBtn.trigger('click');
    const corpRows = wrapper.findAll('.cis-table tbody tr');
    expect(corpRows.length).toBe(26);

    // Filtro Inactivas (4 directivas ISP deshabilitadas en mock)
    const filterDisabledBtn = wrapper.find('#filter-cis-disabled');
    expect(filterDisabledBtn.exists()).toBe(true);
    await filterDisabledBtn.trigger('click');
    const disabledRows = wrapper.findAll('.cis-table tbody tr');
    expect(disabledRows.length).toBe(4);

    // Volver a Todos (36)
    const filterAllBtn = wrapper.find('#filter-cis-all');
    await filterAllBtn.trigger('click');
    expect(wrapper.findAll('.cis-table tbody tr').length).toBe(36);
  });

  it('permite alternar el switch de activación individual y recalcula el puntaje reactivo', async () => {
    const wrapper = mount(EnterpriseComplianceView);
    const cisTabBtn = wrapper.find('#tab-btn-cis');
    await cisTabBtn.trigger('click');

    await vi.waitFor(() => {
      expect(wrapper.findAll('.cis-directive-toggle').length).toBe(36);
    });

    const initialScoreText = wrapper.find('.score-number').text();
    expect(initialScoreText).toContain('/100');

    // Desactivar un switch de directiva y confirmar recálculo reactivo en DOM
    const firstToggle = wrapper.findAll('.cis-directive-toggle')[0];
    await firstToggle.setValue(false);
    await flushPromises();

    expect((firstToggle.element as HTMLInputElement).checked).toBe(false);
    const updatedScoreText = wrapper.find('.score-number').text();
    expect(updatedScoreText).toContain('/100');
    expect(updatedScoreText).not.toBe(initialScoreText);
  });

  it('abre el modal asistido de Safe Mode (60s) con previsualización de comandos y ejecuta remediación', async () => {
    const wrapper = mount(EnterpriseComplianceView);
    const cisTabBtn = wrapper.find('#tab-btn-cis');
    await cisTabBtn.trigger('click');

    await vi.waitFor(() => {
      expect(wrapper.find('.btn-apply-remediation').exists()).toBe(true);
    });

    const applyBtn = wrapper.find('.btn-apply-remediation');
    await applyBtn.trigger('click');

    // Modal debe aparecer con alerta de Safe Mode y previsualización de sintaxis
    const modal = wrapper.find('#modal-remediate-directive');
    expect(modal.exists()).toBe(true);
    expect(modal.text()).toContain('Safe Mode (60 segundos)');
    expect(modal.find('.command-code').exists()).toBe(true);

    // Confirmar remediación
    const confirmBtn = wrapper.find('#btn-confirm-safe-remediate');
    expect(confirmBtn.exists()).toBe(true);
    await confirmBtn.trigger('click');

    expect(http.post).toHaveBeenCalledWith(
      expect.stringContaining('/auto-harden'),
      expect.objectContaining({
        directive_codes_to_apply: expect.any(Array),
      }),
    );
  });
});
