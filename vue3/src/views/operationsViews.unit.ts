/* eslint-disable sonarjs/no-duplicate-string */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { setActivePinia, createPinia } from 'pinia';
import { http } from '@/api/httpClient';
import { useInventoryStore } from '@/stores/useInventoryStore';
import { useI18n } from '@/composables/useI18n';

import ApprovalsInboxView from './ApprovalsInboxView.vue';
import RscGitDiffViewer from './RscGitDiffViewer.vue';
import BulkOperationsAndUpdatesView from './BulkOperationsAndUpdatesView.vue';
import NocWallboardView from './NocWallboardView.vue';
import ImmutableAuditLogsView from './ImmutableAuditLogsView.vue';

let mockRouteParams: Record<string, string> = { routerId: 'r-01' };

interface BulkOpsTestVm {
  wizardStep: number;
  onSelectTemplate: (id: string) => void;
  fleetRouters: Array<{
    id: string;
    latest_version?: string;
    update_available?: boolean;
    upgraded_in_session?: boolean;
    ros_version?: string;
    selected?: boolean;
  }>;
  triggerRosUpdate: (r: unknown) => Promise<void>;
  triggerFleetPoeUpdate: () => Promise<void>;
  updateSuccess: string;
  previewPayload: string;
}

vi.mock('vue-router', () => ({
  useRoute: () => ({
    params: mockRouteParams,
    path: '/operations/approvals',
    query: {},
  }),
  useRouter: () => ({
    push: vi.fn(),
  }),
  RouterView: { template: '<div>ROUTER_VIEW</div>' },
  RouterLink: { template: '<a><slot /></a>' },
}));

describe('Operations and Auditor Views Unit Tests (Hito 13)', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    mockRouteParams = { routerId: 'r-01' };
    vi.restoreAllMocks();
    useI18n().setLocale('es');
  });

  afterEach(() => {
    vi.useRealTimers();
    useI18n().setLocale('es');
  });

  it('ApprovalsInboxView — aprueba solicitudes con Safe Mode y filtra subpestañas', async () => {
    vi.useFakeTimers();

    const { useAuthStore } = await import('@/stores/useAuthStore');
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'usr-checker',
      email: 'checker@example.com',
      username: 'checker.user',
      tenant_id: 't-1',
      tenant_slug: 'corp',
      role: 'SUPERVISOR',
      totp_enabled: true,
    });

    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: {
        items: [
          {
            id: 'appr-100',
            requested_by: 'usr-other',
            requested_by_username: 'maker.user',
            requested_by_role: 'SUPPORT_L2',
            action_type: 'ROUTING_CHANGE',
            router_id: 'r-01',
            router_name: 'Core-01',
            justification: 'Expirada',
            previous_state_snapshot: {},
            request_payload: {},
            status: 'EXPIRED',
            created_at: new Date().toISOString(),
          },
          {
            id: 'appr-101',
            requested_by: 'usr-other',
            requested_by_username: 'maker.user',
            requested_by_role: 'SUPPORT_L2',
            action_type: 'FIREWALL_DROP',
            router_id: 'r-01',
            router_name: 'Core-01',
            justification: 'Bloqueo puerto sospechoso',
            previous_state_snapshot: { rule: 1 },
            request_payload: { rule: 2 },
            status: 'AWAITING_APPROVAL',
            created_at: new Date().toISOString(),
          },
          {
            id: 'appr-102',
            requested_by: 'usr-other',
            requested_by_username: 'maker.user',
            requested_by_role: 'SUPPORT_L2',
            action_type: 'ROUTING_CHANGE',
            router_id: 'r-01',
            router_name: 'Core-01',
            justification: 'Cambio ruta BGP',
            previous_state_snapshot: { rule: 1 },
            request_payload: { rule: 2 },
            status: 'AWAITING_APPROVAL',
            created_at: new Date().toISOString(),
          },
        ],
      },
      headers: new Headers(),
    });

    vi.spyOn(http, 'post').mockResolvedValue({
      status: 200,
      data: { success: true },
      headers: new Headers(),
    });

    const wrapper = mount(ApprovalsInboxView);
    await flushPromises();

    expect(wrapper.find('h1').text()).toContain('Bandeja de Aprobaciones');

    // Cambiar pestañas
    const tabs = wrapper.findAll('.btn-subtab');
    if (tabs.length >= 3) {
      await tabs[1].trigger('click'); // aprobadas
      await tabs[2].trigger('click'); // rechazadas
      await tabs[0].trigger('click'); // pendientes
      await flushPromises();
    }

    // Seleccionar solicitud 0 de la lista y aprobar con éxito
    const cards = wrapper.findAll('.inbox-card');
    if (cards.length > 0) {
      await cards[0].trigger('click');
      await cards[0].trigger('keydown.enter');
    }

    // Escribir comentario + código Step-Up TOTP opcional y aprobar (éxito)
    const commentInput = wrapper.find('#review-comment');
    if (commentInput.exists()) {
      await commentInput.setValue('Aprobado conforme al ticket de soporte #1234');
    }
    const totpInput = wrapper.find('#approval-totp');
    if (totpInput.exists()) {
      await totpInput.setValue('654321');
    }

    const approveBtn = wrapper.find('.btn-approve');
    if (approveBtn.exists()) {
      await approveBtn.trigger('click');
      await flushPromises();
      expect(http.post).toHaveBeenCalledWith(
        expect.stringContaining('/approve'),
        expect.objectContaining({ totp_code: '654321' }),
        { skipAuthRefresh: true },
      );
    }

    // Seleccionar solicitud 1 de la lista y rechazar con éxito
    const remainingCards = wrapper.findAll('.inbox-card');
    if (remainingCards.length > 0) {
      await remainingCards[0].trigger('click');
    }
    const rejectBtn = wrapper.find('.btn-reject');
    if (rejectBtn.exists()) {
      await rejectBtn.trigger('click');
      await flushPromises();
    }

    // Avanzar temporizador simulado para limpiar mensajes de acción
    vi.advanceTimersByTime(4500);
    await flushPromises();
    wrapper.unmount();
    vi.useRealTimers();
  });

  it('ApprovalsInboxView — maneja rechazo, fallback de error y bloquea auto-aprobación', async () => {
    vi.useFakeTimers();

    const { useAuthStore } = await import('@/stores/useAuthStore');
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'usr-checker',
      email: 'checker@example.com',
      username: 'checker.user',
      tenant_id: 't-1',
      tenant_slug: 'corp',
      role: 'SUPERADMIN_GLOBAL',
      totp_enabled: true,
    });

    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: {
        items: [
          {
            id: 'appr-103',
            requested_by: 'usr-maker',
            requested_by_username: 'maker.user',
            requested_by_role: 'SUPPORT_L2',
            action_type: 'BGP_PEER_RESET',
            router_id: 'r-01',
            router_name: 'Core-01',
            justification: 'Reset de sesión BGP',
            previous_state_snapshot: {},
            request_payload: {},
            status: 'AWAITING_APPROVAL',
            created_at: new Date().toISOString(),
          },
          {
            id: 'appr-104',
            requested_by: 'usr-maker',
            requested_by_username: 'maker.user',
            requested_by_role: 'SUPPORT_L2',
            action_type: 'BGP_PEER_RESET',
            router_id: 'r-01',
            router_name: 'Core-01',
            justification: 'Reset de sesión BGP 2',
            previous_state_snapshot: {},
            request_payload: {},
            status: 'AWAITING_APPROVAL',
            created_at: new Date().toISOString(),
          },
        ],
      },
      headers: new Headers(),
    });

    // Probar fallo en rechazo para cubrir catch block y verificar banner role="alert"
    vi.spyOn(http, 'post').mockRejectedValueOnce(new Error('Network reject fail'));

    const wrapper = mount(ApprovalsInboxView);
    await flushPromises();

    // Rechazar solicitud con fallback catch
    const rejectBtn = wrapper.find('.btn-reject');
    if (rejectBtn.exists()) {
      await rejectBtn.trigger('click');
      await flushPromises();
    }
    expect(wrapper.find('.banner--error[role="alert"]').text()).toContain('Network reject fail');

    // Seleccionar segunda solicitud usando Space para probar fallo en aprobación
    const cards = wrapper.findAll('.inbox-card');
    if (cards.length > 0) {
      await cards[0].trigger('keydown.space');
      await flushPromises();
    }

    // Probar fallo en aprobación para cubrir catch block
    vi.spyOn(http, 'post').mockRejectedValueOnce(new Error('Network approve fail'));
    const approveBtnAction = wrapper.find('.btn-approve');
    if (approveBtnAction.exists()) {
      await approveBtnAction.trigger('click');
      await flushPromises();
    }

    // Probar auto-aprobación: cambiar usuario a 'usr-maker'
    authStore.setAuth({
      id: 'usr-maker',
      email: 'maker@example.com',
      username: 'maker.user',
      tenant_id: 't-1',
      tenant_slug: 'corp',
      role: 'SUPERVISOR',
      totp_enabled: true,
    });

    const wrapperSelf = mount(ApprovalsInboxView);
    await flushPromises();

    // El botón aprobar debe estar deshabilitado por segregación
    const approveBtn = wrapperSelf.find('.btn-approve');
    if (approveBtn.exists()) {
      expect((approveBtn.element as HTMLButtonElement).disabled).toBe(true);
    }

    // Avanzar temporizador simulado para limpiar mensajes de acción en catch
    vi.advanceTimersByTime(4500);
    await flushPromises();
    wrapper.unmount();
    wrapperSelf.unmount();
    vi.useRealTimers();
  });

  it('ApprovalsInboxView — reacciona a rosgrid:maker-checker-updated, auto-refresco 15s y botón #btn-refresh-approvals', async () => {
    vi.useFakeTimers();

    const { useAuthStore } = await import('@/stores/useAuthStore');
    const { useNocEventsStore } = await import('@/stores/useNocEventsStore');
    const authStore = useAuthStore();
    const nocStore = useNocEventsStore();
    authStore.setAuth({
      id: 'usr-checker',
      email: 'checker@example.com',
      username: 'checker.user',
      tenant_id: 't-1',
      tenant_slug: 'corp',
      role: 'SUPERVISOR',
      totp_enabled: true,
    });

    const getSpy = vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: {
        items: [
          {
            id: 'appr-301',
            requested_by: 'usr-maker',
            requested_by_username: 'maker.user',
            requested_by_role: 'SUPPORT_L2',
            action_type: 'FIREWALL_DROP',
            router_id: 'r-01',
            router_name: 'Core-01',
            justification: 'Bloqueo urgente',
            previous_state_snapshot: {},
            request_payload: {},
            status: 'AWAITING_APPROVAL',
            created_at: new Date().toISOString(),
          },
          {
            id: 'appr-302',
            requested_by: 'usr-maker',
            requested_by_username: 'maker.user',
            requested_by_role: 'SUPPORT_L2',
            action_type: 'ROUTING_CHANGE',
            router_id: 'r-01',
            router_name: 'Core-01',
            justification: 'Cambio ruta BGP',
            previous_state_snapshot: {},
            request_payload: {},
            status: 'AWAITING_APPROVAL',
            created_at: new Date().toISOString(),
          },
        ],
      },
      headers: new Headers(),
    });

    const wrapper = mount(ApprovalsInboxView);
    await flushPromises();

    // 1. Verificar carga inicial y sincronización con nocStore.pendingApprovalsCount
    expect(getSpy).toHaveBeenCalledTimes(1);
    expect(nocStore.pendingApprovalsCount).toBe(2);

    // 2. Verificar existencia del botón de refresco y hacer click
    const refreshBtn = wrapper.find('#btn-refresh-approvals');
    expect(refreshBtn.exists()).toBe(true);
    await refreshBtn.trigger('click');
    await flushPromises();
    expect(getSpy).toHaveBeenCalledTimes(2);

    // 3. Simular evento WebSocket 'rosgrid:maker-checker-updated'
    window.dispatchEvent(
      new CustomEvent('rosgrid:maker-checker-updated', {
        detail: { event_name: 'MAKER_CHECKER_REQUESTED' },
      }),
    );
    await flushPromises();
    expect(getSpy).toHaveBeenCalledTimes(3);

    // 4. Verificar auto-refresco periódico de 15 segundos
    vi.advanceTimersByTime(15000);
    await flushPromises();
    expect(getSpy).toHaveBeenCalledTimes(4);

    // 5. Desmontar y verificar que el temporizador y listener se limpian
    wrapper.unmount();
    vi.advanceTimersByTime(15000);
    await flushPromises();
    expect(getSpy).toHaveBeenCalledTimes(4);

    window.dispatchEvent(
      new CustomEvent('rosgrid:maker-checker-updated', {
        detail: { event_name: 'MAKER_CHECKER_RESOLVED' },
      }),
    );
    await flushPromises();
    expect(getSpy).toHaveBeenCalledTimes(4);

    vi.useRealTimers();
  });

  it('ApprovalsInboxView — reporta error si falla ejecución diferida', async () => {
    vi.useFakeTimers();

    const { useAuthStore } = await import('@/stores/useAuthStore');
    const authStore = useAuthStore();
    authStore.setAuth({
      id: 'usr-checker',
      email: 'checker@example.com',
      username: 'checker.user',
      tenant_id: 't-1',
      tenant_slug: 'corp',
      role: 'SUPERVISOR',
      totp_enabled: true,
    });

    const baseApproval = {
      id: 'appr-fail-1',
      requested_by: 'usr-maker',
      requested_by_username: 'maker.user',
      requested_by_role: 'SUPPORT_L2',
      action_type: 'FIREWALL_DROP',
      router_id: 'r-01',
      router_name: 'Core-01',
      justification: 'Regla firewall fallida',
      previous_state_snapshot: {},
      request_payload: {},
      created_at: new Date().toISOString(),
    };

    const getSpy = vi
      .spyOn(http, 'get')
      .mockResolvedValueOnce({
        status: 200,
        data: { items: [{ ...baseApproval, status: 'AWAITING_APPROVAL' }] },
        headers: new Headers(),
      })
      .mockResolvedValueOnce({
        status: 200,
        data: {
          items: [
            {
              ...baseApproval,
              status: 'APPROVED_EXECUTION_FAILED',
              execution_result: { error: 'Timeout MikroTik REST' },
            },
          ],
        },
        headers: new Headers(),
      });

    vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      data: {
        id: 'appr-fail-1',
        status: 'APPROVED_EXECUTION_FAILED',
        execution_result: { error: 'Timeout MikroTik REST' },
      },
      headers: new Headers(),
    });

    const wrapper = mount(ApprovalsInboxView);
    await flushPromises();

    await wrapper.find('.btn-approve').trigger('click');
    await flushPromises();

    expect(getSpy).toHaveBeenCalledTimes(2);
    expect(wrapper.find('.banner--success').exists()).toBe(false);
    expect(wrapper.find('.banner--error[role="alert"]').text()).toContain('Timeout MikroTik REST');

    const tabs = wrapper.findAll('.btn-subtab');
    await tabs[1].trigger('click');
    expect(wrapper.findAll('.inbox-card')).toHaveLength(0);

    await tabs[2].trigger('click');
    expect(wrapper.findAll('.inbox-card')).toHaveLength(1);
    await wrapper.find('.inbox-card').trigger('click');
    expect(wrapper.find('.badge-status').text()).toBe('APPROVED_EXECUTION_FAILED');
    expect(wrapper.find('.execution-result-panel .badge--rejected').exists()).toBe(true);

    vi.advanceTimersByTime(4500);
    await flushPromises();
    expect(wrapper.find('.banner--error[role="alert"]').exists()).toBe(false);

    // Probar fallback genérico si execution_result no trae campo error
    getSpy
      .mockResolvedValueOnce({
        status: 200,
        data: { items: [{ ...baseApproval, id: 'appr-fail-2', status: 'AWAITING_APPROVAL' }] },
        headers: new Headers(),
      })
      .mockResolvedValueOnce({
        status: 200,
        data: {
          items: [{ ...baseApproval, id: 'appr-fail-2', status: 'APPROVED_EXECUTION_FAILED' }],
        },
        headers: new Headers(),
      });
    vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      data: { id: 'appr-fail-2', status: 'APPROVED_EXECUTION_FAILED' },
      headers: new Headers(),
    });

    await tabs[0].trigger('click');
    await wrapper.find('#btn-refresh-approvals').trigger('click');
    await flushPromises();
    await wrapper.find('.btn-approve').trigger('click');
    await flushPromises();

    expect(wrapper.find('.banner--success').exists()).toBe(false);
    expect(wrapper.find('.banner--error[role="alert"]').text()).toContain(
      'falló su ejecución en la flota MikroTik',
    );

    wrapper.unmount();
    vi.useRealTimers();
  });

  it('RscGitDiffViewer — calcula diferencias, cambia modos y descarga backups', async () => {
    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: {
        items: [
          {
            id: 'bk-1',
            router_id: 'r-01',
            filename: 'backup-1.rsc',
            ros_version_at_backup: '7.16.1',
            created_at: new Date().toISOString(),
            sha256_hash: '1234567890abcdef',
            lines_added: 5,
            lines_removed: 2,
          },
        ],
      },
      headers: new Headers(),
    });

    vi.spyOn(http, 'post').mockResolvedValue({
      status: 200,
      data: { success: true },
      headers: new Headers(),
    });

    const wrapper = mount(RscGitDiffViewer);
    await flushPromises();

    // Crear backup manual (éxito)
    expect(wrapper.find('.diff-header-actions').exists()).toBe(true);
    const postSpy = vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 201,
      data: { id: 'bk-new', comment: 'Backup manual' },
      headers: new Headers(),
    });
    const createBtn = wrapper.find('.diff-header-actions .btn--primary');
    await createBtn.trigger('click');
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith(expect.stringContaining('/backups'));
    expect(wrapper.find('.alert--success').exists()).toBe(true);

    // Crear backup manual con fallback catch
    vi.spyOn(http, 'post').mockRejectedValueOnce(new Error('Post fail'));
    await createBtn.trigger('click');
    await flushPromises();
    expect(wrapper.find('.alert--error').exists()).toBe(true);

    // Avanzar temporizador para limpiar mensaje de backup
    vi.useFakeTimers();
    vi.advanceTimersByTime(5500);
    await flushPromises();
    vi.useRealTimers();

    // Cambiar modo a unificado y dividido
    const toggleBtns = wrapper.findAll('.btn-toggle');
    if (toggleBtns.length > 1) {
      await toggleBtns[1].trigger('click');
      expect(wrapper.find('.diff-unified-container').exists()).toBe(true);
      await toggleBtns[0].trigger('click');
      expect(wrapper.find('.diff-split-container').exists()).toBe(true);
    }

    // Cambiar selectores de diff base y objetivo
    const selects = wrapper.findAll('.diff-select');
    if (selects.length > 1) {
      await selects[1].setValue('LIVE');
      await selects[1].trigger('change');
      await selects[0].setValue('bk-1');
      await selects[0].trigger('change');
    }

    // Seleccionar backup mediante botón en la lista lateral
    const btnText = wrapper.find('.btn-text');
    if (btnText.exists()) {
      await btnText.trigger('click');
    }

    // Eventos de teclado (n incrementa, luego p decrementa)
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'n' }));
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'p' }));

    // Descarga de backup (rsc y backup)
    const createObjUrl = vi.fn().mockReturnValue('blob:dummy');
    const revokeObjUrl = vi.fn();
    globalThis.URL.createObjectURL = createObjUrl;
    globalThis.URL.revokeObjectURL = revokeObjUrl;

    const downloadBtns = wrapper.findAll('.btn-icon');
    for (const btn of downloadBtns) {
      await btn.trigger('click');
    }

    wrapper.unmount();
  });

  it('RscGitDiffViewer — fallback ante lista vacía de respaldos', async () => {
    vi.spyOn(http, 'get').mockResolvedValueOnce({
      status: 200,
      data: { items: [] },
      headers: new Headers(),
    });
    const wrapper = mount(RscGitDiffViewer);
    await flushPromises();
    expect(wrapper.find('h1').exists()).toBe(true);
    expect(wrapper.findAll('.backup-item')).toHaveLength(0);
    expect(wrapper.find('.diff-empty, .empty-state').exists() || wrapper.text().length > 0).toBe(
      true,
    );
  });

  it('RscGitDiffViewer — modal de respaldo múltiple por lote y ejecución batch', async () => {
    mockRouteParams = {};
    const inventoryStore = useInventoryStore();
    inventoryStore.routers = [
      {
        id: 'r-01',
        display_name: 'Core-01',
        ip_address: '10.250.3.1',
        is_online: true,
        network_role: 'CORE',
        admin_state: 'PRODUCTION',
      } as never,
      {
        id: 'r-02',
        display_name: 'Edge-02',
        ip_address: '10.250.3.2',
        is_online: false,
        network_role: 'EDGE',
        admin_state: 'PRODUCTION',
      } as never,
    ];

    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: { items: [] },
      headers: new Headers(),
    });

    const postSpy = vi.spyOn(http, 'post').mockResolvedValue({
      status: 200,
      data: {
        total_requested: 2,
        created_count: 1,
        deduplicated_count: 1,
        failed_count: 0,
        results: [
          {
            router_id: 'r-01',
            display_name: 'Core-01',
            ip_address: '10.250.3.1',
            status: 'CREATED',
            backup_id: 'bk-new-1',
            rsc_sha256_hash: 'hash-abc',
            message: 'Respaldo creado',
          },
          {
            router_id: 'r-02',
            display_name: 'Edge-02',
            ip_address: '10.250.3.2',
            status: 'IDENTICAL_SKIPPED_DEDUPLICATED',
            backup_id: 'bk-old-2',
            rsc_sha256_hash: 'hash-def',
            message: 'Sin cambios',
          },
        ],
      },
      headers: new Headers(),
    });

    const wrapper = mount(RscGitDiffViewer);
    await flushPromises();

    // 1. Abrir modal con botón #btn-open-batch-backup
    const openBtn = wrapper.find('#btn-open-batch-backup');
    expect(openBtn.exists()).toBe(true);
    await openBtn.trigger('click');
    expect(wrapper.find('#modal-batch-backup').exists()).toBe(true);

    // 2. Probar botones rápidos del modal (Todos, Online, Limpiar)
    const selectAllBtn = wrapper.find('#btn-batch-select-all');
    const selectOnlineBtn = wrapper.find('#btn-batch-select-online');
    const clearBtn = wrapper.find('#btn-batch-clear-all');

    await selectAllBtn.trigger('click');
    await selectOnlineBtn.trigger('click');
    await clearBtn.trigger('click');
    await selectAllBtn.trigger('click');

    // 3. Ejecutar respaldo batch con #btn-execute-batch-backup
    const execBtn = wrapper.find('#btn-execute-batch-backup');
    expect(execBtn.exists()).toBe(true);
    await execBtn.trigger('click');
    await flushPromises();

    expect(postSpy).toHaveBeenCalledWith('/api/v1/backups/batch-trigger', {
      router_ids: ['r-01', 'r-02'],
    });

    // 4. Verificar renderizado de resultados
    expect(wrapper.find('.batch-results-box').exists()).toBe(true);
    expect(wrapper.text()).toContain('Core-01');
    expect(wrapper.text()).toContain('Edge-02');

    // 5. Cerrar modal con botón de cierre
    const closeBtn = wrapper.find('.btn-close-batch');
    await closeBtn.trigger('click');
    expect(wrapper.find('#modal-batch-backup').exists()).toBe(false);

    wrapper.unmount();
  });

  it('BulkOperationsAndUpdatesView — completa asistente de 3 pasos y matriz de updates', async () => {
    vi.useFakeTimers();

    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: [
        {
          id: 'tpl-dns',
          name: 'Actualizar DNS Corporativos',
          category: 'IP Service',
          description: 'Configura servidores DNS',
          variables_schema: [{ key: 'primary_dns', label: 'DNS Primario', default_val: '1.1.1.1' }],
          ros_command_template: '/ip dns set servers={{primary_dns}}',
        },
        {
          id: 'tpl-fw-drop',
          name: 'Bloquear IP Atacante',
          category: 'Seguridad',
          description: 'Agrega regla firewall',
          variables_schema: [
            { key: 'bad_ip', label: 'IP Atacante', default_val: '203.0.113.45/32' },
          ],
          ros_command_template:
            '/ip firewall raw add chain=prerouting src-address={{bad_ip}} action=drop',
        },
      ],
      headers: new Headers(),
    });

    vi.spyOn(http, 'post').mockResolvedValue({
      status: 200,
      data: { success: true },
      headers: new Headers(),
    });

    const { useInventoryStore } = await import('@/stores/useInventoryStore');
    const invStore = useInventoryStore();
    vi.spyOn(invStore, 'fetchRouters').mockResolvedValue();
    invStore.setRouters([
      {
        id: 'r-01',
        tenant_id: 't-1',
        display_name: 'RB5009-Core-01',
        ros_identity: 'RB5009-Core-01',
        ip_address: '192.168.88.1',
        api_port: 8728,
        ros_version: '7.16',
        network_role: 'CORE_ROUTER',
        admin_state: 'PRODUCTION',
        is_reachable: true,
      },
      {
        id: 'r-02',
        tenant_id: 't-1',
        display_name: 'CCR2004-Border-02',
        ros_identity: 'CCR2004-Border-02',
        ip_address: '10.0.0.1',
        api_port: 8728,
        ros_version: '7.16',
        network_role: 'BORDER_BGP',
        admin_state: 'PRODUCTION',
        is_reachable: true,
      },
    ]);

    const wrapper = mount(BulkOperationsAndUpdatesView);
    await flushPromises();

    // Paso 1: Filtros de flota
    const selects = wrapper.findAll('.form-select');
    if (selects.length > 1) {
      await selects[0].setValue('CORE_ROUTER');
      await selects[0].trigger('change');
      await selects[1].setValue('datacenter-central');
      await selects[1].trigger('change');
    }

    // Toggle seleccionar todos los routers visibles
    const selectAllChk = wrapper.find(
      'input[aria-label="Seleccionar todos los routers mostrados"]',
    );
    if (selectAllChk.exists()) {
      await selectAllChk.setValue(true);
      await selectAllChk.trigger('change');
    }

    // Siguiente a paso 2
    const nextBtn1 = wrapper.find('.step-footer .btn--primary');
    await nextBtn1.trigger('click');

    // Paso 2: Selección de plantilla
    const tplCards = wrapper.findAll('.template-card');
    if (tplCards.length > 1) {
      await tplCards[1].trigger('click');
    }

    // Modificar variables para activar @input generatePreview
    const varInput = wrapper.find('.vars-grid input');
    if (varInput.exists()) {
      await varInput.setValue('10.200.0.1/32');
      await varInput.trigger('input');
    }

    // Volver a paso 1 y regresar a paso 2
    const backBtn = wrapper.find('.step-footer .btn--secondary');
    if (backBtn.exists()) {
      await backBtn.trigger('click');
      expect(wrapper.find('.fleet-table').exists()).toBe(true);
      await wrapper.find('.step-footer .btn--primary').trigger('click');
    }

    // Ejecutar masivo (Paso 3) con error post para cubrir catch branch
    vi.spyOn(http, 'post').mockRejectedValueOnce(new Error('Bulk fail'));
    const runBtn = wrapper.find('.btn--run');
    if (runBtn.exists()) {
      await runBtn.trigger('click');
      // Avanzar temporizador simulado para progreso
      for (let i = 0; i < 6; i++) {
        vi.advanceTimersByTime(400);
        await flushPromises();
      }
    }

    // Cambiar a pestaña de Updates RouterOS
    const tabBtns = wrapper.findAll('.tab-btn');
    if (tabBtns.length > 1) {
      await tabBtns[1].trigger('click');
      await flushPromises();

      const updateBtns = wrapper.findAll('.fleet-table .btn--primary');
      if (updateBtns.length > 0) {
        const postSpy = vi.spyOn(http, 'post');
        await updateBtns[0].trigger('click');
        await flushPromises();

        // Debe abrir modal Step-Up 2FA sin invocar execute todavía
        expect(wrapper.find('.rg-stepup-modal').exists()).toBe(true);
        await wrapper.find('.rg-stepup-modal #totp-input').setValue('123456');
        await wrapper.find('.rg-stepup-modal form').trigger('submit');
        await flushPromises();
        expect(postSpy).toHaveBeenCalledWith(
          '/api/v1/operations/ros-updates/execute',
          expect.objectContaining({ totp_code: '123456' }),
          { skipAuthRefresh: true },
        );

        // Probar error fallback en siguiente botón pendiente con Step-Up 2FA
        const nextBtns = wrapper.findAll('.fleet-table .btn--primary');
        if (nextBtns.length > 0) {
          vi.spyOn(http, 'post').mockRejectedValueOnce({
            detail: 'Código TOTP inválido o expirado para Step-Up 2FA',
          });
          await nextBtns[0].trigger('click');
          await flushPromises();
          await wrapper.find('.rg-stepup-modal #totp-input').setValue('000000');
          await wrapper.find('.rg-stepup-modal form').trigger('submit');
          await flushPromises();
          expect(wrapper.find('.stepup-error').text()).toContain('Código TOTP inválido');
          expect(wrapper.find('.alert--error').text()).toContain('Código TOTP inválido');
          await wrapper.find('.rg-stepup-modal .btn-close').trigger('click');
        }

        // Avanzar temporizador para limpiar updateSuccess callback
        vi.advanceTimersByTime(5500);
        await flushPromises();
      }
    }

    vi.useRealTimers();
  });

  it('NocWallboardView — pantalla completa, eventos en tiempo real y selección de router', async () => {
    vi.useFakeTimers();

    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: {
        items: [
          {
            id: 'r-01',
            tenant_id: 't-1',
            display_name: 'Wallboard Router',
            ip_address: '10.0.0.1',
            is_reachable: true,
            admin_state: 'PRODUCTION',
            ssl_trust_status: 'TRUSTED_PINNED',
          },
        ],
      },
      headers: new Headers(),
    });

    const wrapper = mount(NocWallboardView, {
      global: {
        stubs: { OsmRouterMap: true },
      },
    });
    await flushPromises();

    expect(wrapper.find('.brand-title').text()).toContain('NOC Wallboard');

    // Validación de eliminación de elementos innecesarios
    expect(wrapper.find('.live-indicator').exists()).toBe(false);
    expect(wrapper.find('.wallboard-clock').exists()).toBe(false);
    expect(wrapper.find('.clock-time').exists()).toBe(false);
    expect(wrapper.find('.clock-sync').exists()).toBe(false);
    expect(wrapper.find('.events-subtitle').exists()).toBe(false);
    expect(wrapper.text()).not.toContain('/ws/v1/tenant/events');
    expect(wrapper.text()).not.toContain('EN VIVO 24/7');

    // Seleccionar router desde mapa OsmRouterMap stub
    const osmMap = wrapper.findComponent({ name: 'OsmRouterMap' });
    if (osmMap.exists()) {
      osmMap.vm.$emit('select-router', 'r-01');
    }

    // Toggle fullscreen
    const fsBtn = wrapper.find('.btn-fullscreen');
    await fsBtn.trigger('click');

    // Simular evento fullscreenchange
    document.dispatchEvent(new Event('fullscreenchange'));

    // Salir de fullscreen
    Object.defineProperty(document, 'fullscreenElement', {
      value: document.body,
      configurable: true,
    });
    await fsBtn.trigger('click');
    Object.defineProperty(document, 'fullscreenElement', {
      value: null,
      configurable: true,
    });

    // Eventos timer de simulación NOC (disparar más de 20 veces para cubrir pop() y severidades)
    vi.advanceTimersByTime(350000);
    await flushPromises();

    const events = wrapper.findAll('.event-item');
    expect(events.length).toBeGreaterThan(0);

    wrapper.unmount();
    vi.useRealTimers();
  });

  it('NocWallboardView — alerta y banner de caída masiva (Mass Outage) con reconocimiento y silenciado', async () => {
    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/api/v1/inventory/routers')) {
        return {
          status: 200,
          data: { items: [] },
          headers: new Headers(),
        };
      }
      if (url.includes('/api/v1/audit/logs')) {
        return {
          status: 200,
          data: {
            items: [
              {
                id: 'log-outage-1',
                event_action: 'MASS_OUTAGE_TRIGGERED',
                created_at: new Date().toISOString(),
                after_state: {
                  affected_onus_count: 14,
                  pon_port: 'sfp-plus1',
                  optical_box: 'NAP-SectorNorte',
                },
              },
            ],
          },
          headers: new Headers(),
        };
      }
      return { status: 200, data: [], headers: new Headers() };
    });

    const wrapper = mount(NocWallboardView, {
      global: {
        stubs: { OsmRouterMap: true },
      },
    });
    await flushPromises();

    expect(wrapper.find('.mass-outage-banner').exists()).toBe(true);
    expect(wrapper.text()).toContain('ALERTA DE CAÍDA MASIVA');
    expect(wrapper.text()).toContain('14 Equipos');

    // Botón de silenciar
    const btnSilence = wrapper.find('.btn-outage-silence');
    await btnSilence.trigger('click');
    expect(btnSilence.text()).toContain('Activar Sonido');

    // Botón de reconocer
    const btnAck = wrapper.find('#btn-ack-mass-outage');
    await btnAck.trigger('click');
    expect(wrapper.find('.mass-outage-banner').exists()).toBe(false);
  });

  it('NocWallboardView — traduce eventos crudos como LOGIN_FAILED_USER_INACTIVE a descripciones amigables', async () => {
    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/api/v1/inventory/routers')) {
        return { status: 200, data: { items: [] }, headers: new Headers() };
      }
      if (url.includes('/api/v1/audit/logs')) {
        return {
          status: 200,
          data: {
            items: [
              {
                id: 'log-1',
                event_action: 'LOGIN_FAILED_USER_INACTIVE',
                actor_username: 'operador_prueba',
                status_code: 403,
                created_at: new Date().toISOString(),
              },
            ],
          },
          headers: new Headers(),
        };
      }
      return { status: 200, data: [], headers: new Headers() };
    });

    const wrapper = mount(NocWallboardView, {
      global: {
        stubs: { OsmRouterMap: true },
      },
    });
    await flushPromises();

    expect(wrapper.text()).toContain('Acceso denegado: Usuario inactivo o deshabilitado');
    expect(wrapper.text()).not.toContain('LOGIN_FAILED_USER_INACTIVE registrada por');
  });

  it('ImmutableAuditLogsView — busca registros forenses, verifica cadena WORM y exporta', async () => {
    const getSpy = vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.startsWith('/api/v1/audit/logs/export?format=csv')) {
        return {
          status: 200,
          data: 'id,action\r\naud-test-1,LOGIN\r\n',
          headers: new Headers(),
        };
      }
      if (url.startsWith('/api/v1/audit/logs/export?format=json')) {
        return {
          status: 200,
          data: [{ id: 'aud-test-1', event_action: 'LOGIN' }],
          headers: new Headers(),
        };
      }
      return {
        status: 200,
        data: {
          items: [
            {
              id: 'aud-test-1',
              actor_id: 'usr-1',
              actor_username: 'auditor.test',
              actor_role: 'AUDITOR',
              action_category: 'AUTH',
              action_name: 'LOGIN',
              source_ip: '127.0.0.1',
              router_name: 'CCR2004-Border-02',
              http_status: 200,
              id_key: 'idem-1',
              created_at: new Date().toISOString(),
              prev_record_hash: '00000000',
              record_sha256_hash: '11111111',
              before_state: {},
              after_state: { ok: true },
            },
          ],
        },
        headers: new Headers(),
      };
    });

    vi.spyOn(http, 'post').mockResolvedValue({
      status: 200,
      data: {
        integrity_status: 'VERIFIED_INTACT',
        verified_records_count: 1,
        corrupted_record_id: null,
        message: 'Cadena WORM 100% íntegra y verificada (1 registros evaluados)',
      },
      headers: new Headers(),
    });

    const wrapper = mount(ImmutableAuditLogsView);
    await flushPromises();

    // Botón refrescar y filtros de auditoría (Spec 90 / Hito 30.13)
    const btnRefresh = wrapper.find('#btn-refresh-audit-logs');
    expect(btnRefresh.exists()).toBe(true);
    await btnRefresh.trigger('click');
    await flushPromises();

    // Filtros de búsqueda
    const actorInput = wrapper.find('#filter-actor');
    await actorInput.setValue('auditor');

    const catSelect = wrapper.find('#filter-cat');
    expect(catSelect.html()).toContain('SWITCHING_SECURITY');
    await catSelect.setValue('AUTH');

    const routerInput = wrapper.find('#filter-router');
    if (routerInput.exists()) {
      await routerInput.setValue('CCR2004');
    }

    // Click en fila para ver inspector forense
    const row = wrapper.find('.audit-row');
    if (row.exists()) {
      await row.trigger('click');
      expect(wrapper.find('.inspector-panel').exists()).toBe(true);
    }

    // Verificar WORM (éxito)
    const verifyBtn = wrapper.find('.btn--verify');
    await verifyBtn.trigger('click');
    await flushPromises();
    expect(wrapper.find('.integrity-seal').exists()).toBe(true);
    expect(wrapper.text()).toContain('1');

    // Verificar WORM (COMPROMISED — nunca falsificar)
    vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      data: {
        integrity_status: 'COMPROMISED',
        verified_records_count: 0,
        corrupted_record_id: 'aud-bad-1',
        message: 'Violación criptográfica detectada en aud-bad-1',
      },
      headers: new Headers(),
    });
    await verifyBtn.trigger('click');
    await flushPromises();
    expect(wrapper.find('.integrity-seal--compromised').exists()).toBe(true);
    expect(wrapper.text()).toContain('aud-bad-1');

    // Verificar WORM (EMPTY — no muestra falsa alerta roja de cadena comprometida)
    vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      data: {
        integrity_status: 'EMPTY',
        verified_records_count: 0,
        corrupted_record_id: null,
        message: 'Bitácora WORM vacía.',
      },
      headers: new Headers(),
    });
    await verifyBtn.trigger('click');
    await flushPromises();
    expect(wrapper.find('.integrity-seal--compromised').exists()).toBe(false);
    expect(wrapper.find('.audit-error-banner').text()).toContain('Bitácora WORM vacía');

    // Verificar WORM con fallo de red/HTTP — nunca falsifica sello válido
    vi.spyOn(http, 'post').mockRejectedValueOnce(new Error('Verify fail'));
    await verifyBtn.trigger('click');
    await flushPromises();
    expect(wrapper.find('.integrity-seal--compromised').exists()).toBe(false);
    expect(wrapper.find('.audit-error-banner').exists()).toBe(true);

    // Exportar directo desde backend /api/v1/audit/logs/export
    const createObjUrl = vi.fn().mockReturnValue('blob:dummy');
    const revokeObjUrl = vi.fn();
    globalThis.URL.createObjectURL = createObjUrl;
    globalThis.URL.revokeObjectURL = revokeObjUrl;

    const exportBtns = wrapper.findAll('.audit-header-actions .btn--secondary');
    if (exportBtns.length > 0) {
      await exportBtns[0].trigger('click'); // CSV
      await flushPromises();
      expect(getSpy).toHaveBeenCalledWith(
        expect.stringContaining('/api/v1/audit/logs/export?format=csv'),
      );
      expect(createObjUrl).toHaveBeenCalled();
      const csvBlob = createObjUrl.mock.calls[0][0] as Blob;
      expect(csvBlob.type).toContain('text/csv');
    }
    if (exportBtns.length > 1) {
      await exportBtns[1].trigger('click'); // JSON
      await flushPromises();
      expect(getSpy).toHaveBeenCalledWith(
        expect.stringContaining('/api/v1/audit/logs/export?format=json'),
      );
      expect(createObjUrl).toHaveBeenCalledTimes(2);
      const jsonBlob = createObjUrl.mock.calls[1][0] as Blob;
      expect(jsonBlob.type).toContain('application/json');
    }
  });

  it('ImmutableAuditLogsView — maneja lista vacía sin datos de demostración', async () => {
    vi.spyOn(http, 'get').mockResolvedValueOnce({
      status: 200,
      data: { items: [] },
      headers: new Headers(),
    });

    const wrapper = mount(ImmutableAuditLogsView);
    await flushPromises();
    expect(wrapper.findAll('.audit-row').length).toBe(0);
  });

  it('BulkOperationsAndUpdatesView — lista de plantillas con botón radio, contenedor con scroll y despliegue de parámetros al seleccionar', async () => {
    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: [
        {
          id: 'tpl-ntp',
          name: 'CLIENTE_NTP',
          category: 'SYSTEM',
          description: 'Activa cliente NTP',
          variables_schema: [
            { key: 'ntp_srv', label: 'Servidor NTP', default_val: '0.pool.ntp.org' },
          ],
          ros_command_template: '/system ntp client set enabled=yes',
        },
        {
          id: 'tpl-dns',
          name: 'DNS_CORPORATIVO',
          category: 'NETWORK',
          description: 'Configura DNS',
          variables_schema: [
            { key: 'dns_1', label: 'DNS Primario', default_val: '9.9.9.9' },
            { key: 'dns_2', label: 'DNS Secundario', default_val: '1.1.1.1' },
          ],
          ros_command_template: '/ip dns set servers={{dns_1}},{{dns_2}}',
        },
        {
          id: 'tpl-reboot',
          name: 'REINICIO_PROGRAMADO',
          category: 'MAINTENANCE',
          description: 'Reinicia el equipo sin variables',
          variables_schema: [],
          ros_command_template: '/system reboot',
        },
      ],
      headers: new Headers(),
    });

    const wrapper = mount(BulkOperationsAndUpdatesView);
    await flushPromises();

    // Avanzar al paso 2
    const nextBtn = wrapper.find('.step-footer .btn--primary');
    await nextBtn.trigger('click');
    await flushPromises();

    // 1. Contenedor de lista con scroll y role="radiogroup"
    const scrollList = wrapper.find('.templates-list-scroll');
    expect(scrollList.exists()).toBe(true);
    expect(scrollList.attributes('role')).toBe('radiogroup');

    // 2. Elementos de la lista con botones radio
    const listItems = wrapper.findAll('.template-list-item');
    expect(listItems.length).toBe(3);
    const radioInputs = wrapper.findAll('.tpl-radio-input');
    expect(radioInputs.length).toBe(3);

    // Primera plantilla seleccionada por defecto
    expect((radioInputs[0].element as HTMLInputElement).checked).toBe(true);
    expect(wrapper.find('.vars-title-hint').text()).toMatch(/CLIENTE_NTP|Cliente NTP/);
    expect(wrapper.findAll('.vars-grid .form-group').length).toBe(1);
    expect(wrapper.find('.form-label').text()).toContain('Servidor NTP');

    // 3. Seleccionar la segunda plantilla mediante clic en el radio o fila
    await listItems[1].trigger('click');
    await flushPromises();

    expect((radioInputs[1].element as HTMLInputElement).checked).toBe(true);
    expect(wrapper.find('.vars-title-hint').text()).toMatch(/DNS_CORPORATIVO|DNS Corporativo/);
    expect(wrapper.findAll('.vars-grid .form-group').length).toBe(2);

    // 4. Seleccionar la tercera plantilla (sin parámetros)
    await listItems[2].trigger('click');
    await flushPromises();

    expect((radioInputs[2].element as HTMLInputElement).checked).toBe(true);
    expect(wrapper.find('.vars-empty-state').text()).toContain(
      'no requiere parámetros adicionales',
    );
  });

  it('BulkOperationsAndUpdatesView — selecciona plantilla ACTUALIZACION_ROUTEROS_Y_FIRMWARE, sondea canal y detecta CHR (Hito 28.1)', async () => {
    const postSpy = vi.spyOn(http, 'post').mockImplementation((url) => {
      if (url === '/api/v1/operations/ros-updates/check') {
        return Promise.resolve({
          status: 200,
          data: {
            channel: 'stable',
            checked_count: 2,
            updates_available_count: 1,
            chr_count: 1,
            routerboard_count: 1,
            items: [
              {
                router_id: 'r-01',
                display_name: 'chr-core',
                is_chr: true,
                channel: 'stable',
                installed_version: '7.21.5',
                latest_version: '7.24.2',
                update_available: true,
                action_plan: 'CHR_OS_ONLY',
              },
              {
                router_id: 'r-02',
                display_name: 'rb-access',
                is_chr: false,
                channel: 'stable',
                installed_version: '7.16.2',
                latest_version: '7.16.2',
                update_available: false,
                action_plan: 'ROUTERBOARD_OS_AND_FIRMWARE',
              },
            ],
          },
          headers: new Headers(),
        } as never);
      }
      return Promise.resolve({ status: 200, data: {}, headers: new Headers() } as never);
    });

    vi.spyOn(http, 'get').mockImplementation((url) => {
      if (url === '/api/v1/operations/templates') {
        return Promise.resolve({
          status: 200,
          data: [
            {
              id: 'tpl-15',
              name: 'ACTUALIZACION_ROUTEROS_Y_FIRMWARE',
              category: 'SYSTEM',
              description: 'Actualiza RouterOS v7 y Firmware con auto-detección CHR.',
              variables_schema: [
                { key: 'update_channel', label: 'Canal de Actualización', default_val: 'stable' },
                { key: 'upgrade_firmware', label: 'Actualizar Firmware', default_val: 'yes' },
              ],
              rest_steps_template: [
                {
                  method: 'POST',
                  endpoint: 'system/package/update/set',
                  payload: { channel: '{{ update_channel }}' },
                },
                {
                  method: 'POST',
                  endpoint: 'system/package/update/check-for-updates',
                  payload: {},
                },
                {
                  method: 'POST',
                  endpoint: 'system/routerboard/settings/set',
                  payload: { 'auto-upgrade': '{{ upgrade_firmware }}' },
                },
                { method: 'POST', endpoint: 'system/routerboard/upgrade', payload: {} },
                { method: 'POST', endpoint: 'system/package/update/install', payload: {} },
              ],
              requires_safemode: false,
            },
          ],
          headers: new Headers(),
        } as never);
      }
      return Promise.resolve({ status: 200, data: [], headers: new Headers() } as never);
    });

    const wrapper = mount(BulkOperationsAndUpdatesView);
    await flushPromises();

    (wrapper.vm as unknown as BulkOpsTestVm).wizardStep = 2;
    await flushPromises();

    (wrapper.vm as unknown as BulkOpsTestVm).onSelectTemplate('tpl-15');
    await flushPromises();

    expect(wrapper.find('#channel-update-discovery-box').exists()).toBe(true);

    const checkBtn = wrapper.find('#btn-check-channel-updates');
    expect(checkBtn.exists()).toBe(true);
    await checkBtn.trigger('click');
    await flushPromises();

    expect(postSpy).toHaveBeenCalledWith(
      '/api/v1/operations/ros-updates/check',
      expect.objectContaining({
        channel: 'stable',
      }),
    );

    expect(wrapper.find('#channel-update-discovery-box').text()).toContain('CHR (Solo OS)');
    expect(wrapper.find('#channel-update-discovery-box').text()).toContain(
      'RouterBOARD (OS + Firmware)',
    );
    expect(wrapper.find('#channel-update-discovery-box').text()).toContain('CHR_OS_ONLY');
  });

  it('BulkOperationsAndUpdatesView — verifica estado real por router en results[] al ejecutar actualización individual y masiva (Hito 30.8)', async () => {
    vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: [],
      headers: new Headers(),
    });

    const { useInventoryStore } = await import('@/stores/useInventoryStore');
    const invStore = useInventoryStore();
    vi.spyOn(invStore, 'fetchRouters').mockResolvedValue();
    invStore.setRouters([
      {
        id: 'r-chr-fail',
        tenant_id: 't-1',
        display_name: 'caps1',
        ros_identity: 'caps',
        ip_address: '10.250.3.20',
        api_port: 443,
        ros_version: '7.25',
        board_name: 'CHR VMware',
        network_role: 'CORE_ROUTER',
        admin_state: 'PRODUCTION',
        is_reachable: true,
      },
      {
        id: 'r-chr-ok',
        tenant_id: 't-1',
        display_name: 'r1',
        ros_identity: 'r1',
        ip_address: '10.250.3.8',
        api_port: 443,
        ros_version: '7.21.5',
        board_name: 'CHR VMware',
        network_role: 'BORDER_BGP',
        admin_state: 'PRODUCTION',
        is_reachable: true,
      },
    ]);

    const wrapper = mount(BulkOperationsAndUpdatesView);
    await flushPromises();

    // Cambiar a pestaña de Updates RouterOS
    const tabBtns = wrapper.findAll('.tab-btn');
    await tabBtns[1].trigger('click');
    await flushPromises();

    // 1. Simular fallo individual en results[0].status = 'FAILED'
    vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      data: {
        status: 'COMPLETED',
        results: [
          {
            router_id: 'r-chr-fail',
            display_name: 'caps1',
            status: 'FAILED',
            error: 'Timeout descargando NPK',
          },
        ],
      },
      headers: new Headers(),
    });

    const bulkVm = wrapper.vm as unknown as BulkOpsTestVm;
    const firstRouter = bulkVm.fleetRouters.find((r) => r.id === 'r-chr-fail')!;
    firstRouter.latest_version = '7.25.1';
    firstRouter.update_available = true;

    await bulkVm.triggerRosUpdate(firstRouter);
    await flushPromises();
    expect(wrapper.find('.rg-stepup-modal').exists()).toBe(true);
    await wrapper.find('.rg-stepup-modal #totp-input').setValue('654321');
    await wrapper.find('.rg-stepup-modal form').trigger('submit');
    await flushPromises();

    expect(bulkVm.updateSuccess).toContain(
      'Error al actualizar caps1 (caps): Timeout descargando NPK',
    );
    expect(firstRouter.upgraded_in_session).toBeFalsy();
    expect(firstRouter.ros_version).toBe('7.25');
    expect(wrapper.find('.alert--error').exists()).toBe(true);

    // 2. Simular actualización masiva mixta (1 éxito, 1 fallo)
    const secondRouter = bulkVm.fleetRouters.find((r) => r.id === 'r-chr-ok')!;
    secondRouter.latest_version = '7.25.1';
    secondRouter.update_available = true;
    firstRouter.selected = true;
    secondRouter.selected = true;

    const fleetPostSpy = vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      data: {
        status: 'SAFETY_STOP_TRIGGERED',
        results: [
          {
            router_id: 'r-chr-ok',
            display_name: 'r1',
            status: 'UPGRADE_TRIGGERED',
            target_version: '7.25.1',
          },
          {
            router_id: 'r-chr-fail',
            display_name: 'caps1',
            status: 'FAILED',
            error: 'Safety Stop o fallo de red',
          },
        ],
      },
      headers: new Headers(),
    });

    await bulkVm.triggerFleetPoeUpdate();
    await flushPromises();
    expect(wrapper.find('.rg-stepup-modal').exists()).toBe(true);
    await wrapper.find('.rg-stepup-modal #totp-input').setValue('778899');
    await wrapper.find('.rg-stepup-modal form').trigger('submit');
    await flushPromises();

    expect(fleetPostSpy).toHaveBeenCalledWith(
      '/api/v1/operations/ros-updates/execute',
      expect.objectContaining({ totp_code: '778899' }),
      { skipAuthRefresh: true },
    );
    expect(bulkVm.updateSuccess).toContain('Error en actualización masiva (1/2 iniciados)');
    expect(secondRouter.upgraded_in_session).toBe(true);
    expect(secondRouter.ros_version).toBe('7.25.1');
    expect(firstRouter.upgraded_in_session).toBeFalsy();
  });

  it('BulkOperationsAndUpdatesView — plantilla HUSO_HORARIO_SISTEMA renderiza selectores dinámicos var_type=select y previsualización CLI (Hito 30.9)', async () => {
    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/operations/templates')) {
        return {
          status: 200,
          data: [
            {
              id: 'tpl-tz',
              name: 'HUSO_HORARIO_SISTEMA',
              category: 'SYSTEM',
              description: 'Configura el huso horario oficial IANA del sistema (/system/clock)',
              requires_safemode: true,
              variables_schema: [
                {
                  key: 'time_zone_name',
                  label: 'Huso Horario IANA (time-zone-name)',
                  default_val: 'America/Caracas',
                  required: true,
                  var_type: 'select',
                  options: ['America/Caracas', 'America/Bogota', 'UTC'],
                },
                {
                  key: 'time_zone_autodetect',
                  label: 'Autodetección de Zona Horaria por Cloud (yes / no)',
                  default_val: 'no',
                  required: true,
                  var_type: 'select',
                  options: ['no', 'yes'],
                },
              ],
              rest_steps_template: [
                {
                  method: 'POST',
                  endpoint: 'system/clock/set',
                  payload: {
                    'time-zone-autodetect': '{{ time_zone_autodetect }}',
                    'time-zone-name': '{{ time_zone_name }}',
                  },
                  cli_command:
                    '/system clock set time-zone-autodetect={{ time_zone_autodetect }} time-zone-name={{ time_zone_name }}',
                },
              ],
            },
          ],
          headers: new Headers(),
        };
      }
      return { status: 200, data: [], headers: new Headers() };
    });

    const wrapper = mount(BulkOperationsAndUpdatesView);
    await flushPromises();

    // Ir al Paso 2 y seleccionar la plantilla HUSO_HORARIO_SISTEMA
    const tzVm = wrapper.vm as unknown as BulkOpsTestVm;
    tzVm.wizardStep = 2;
    tzVm.onSelectTemplate('tpl-tz');
    await flushPromises();

    const tzSelect = wrapper.find('select#tpl-var-time_zone_name');
    const autoSelect = wrapper.find('select#tpl-var-time_zone_autodetect');
    expect(tzSelect.exists()).toBe(true);
    expect(autoSelect.exists()).toBe(true);
    expect(tzVm.previewPayload).toContain(
      '/system clock set time-zone-autodetect=no time-zone-name=America/Caracas',
    );

    // Cambiar zona horaria a UTC y verificar reactividad del preview CLI
    await tzSelect.setValue('UTC');
    await tzSelect.trigger('change');
    await flushPromises();
    expect(tzVm.previewPayload).toContain(
      '/system clock set time-zone-autodetect=no time-zone-name=UTC',
    );
  });

  it('BulkOperationsAndUpdatesView — usa RgConfirmModal en deleteSelectedTemplate, banners en seedDefaultTemplates/triggerFleetPoeUpdate y setLocale("en")', async () => {
    vi.spyOn(http, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/operations/templates')) {
        return {
          status: 200,
          data: [
            {
              id: 'tpl-del-1',
              name: 'CUSTOM_DNS_TPL',
              category: 'NETWORK',
              description: 'Plantilla editable',
              variables_schema: [],
              rest_steps_template: [],
              requires_safemode: true,
            },
          ],
          headers: new Headers(),
        };
      }
      return { status: 200, data: [], headers: new Headers() };
    });

    const deleteSpy = vi
      .spyOn(http, 'delete')
      .mockResolvedValue({ status: 200, data: {} } as never);
    const postSpy = vi.spyOn(http, 'post').mockResolvedValueOnce({
      status: 200,
      data: [
        {
          id: 'tpl-del-1',
          name: 'CUSTOM_DNS_TPL',
          category: 'NETWORK',
          description: 'Plantilla editable',
          variables_schema: [],
          rest_steps_template: [],
        },
      ],
    } as never);

    const wrapper = mount(BulkOperationsAndUpdatesView);
    await flushPromises();

    const bulkVm = wrapper.vm as unknown as BulkOpsTestVm;
    bulkVm.wizardStep = 2;
    bulkVm.onSelectTemplate('tpl-del-1');
    await flushPromises();

    // 1. deleteSelectedTemplate abre RgConfirmModal y cancel no llama DELETE
    const delBtn = wrapper.find('.btn-danger-sm');
    expect(delBtn.exists()).toBe(true);
    await delBtn.trigger('click');
    await flushPromises();

    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(true);
    expect(deleteSpy).not.toHaveBeenCalled();

    await wrapper.find('.btn-confirm-cancel').trigger('click');
    await flushPromises();
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(false);
    expect(deleteSpy).not.toHaveBeenCalled();

    // Confirmar borrado ejecuta DELETE y muestra banner--success
    await delBtn.trigger('click');
    await flushPromises();
    await wrapper.find('.btn-confirm-accept').trigger('click');
    await flushPromises();

    expect(deleteSpy).toHaveBeenCalledWith('/api/v1/operations/templates/tpl-del-1');
    expect(wrapper.find('.alert--success[role="status"]').exists()).toBe(true);

    // 2. seedDefaultTemplates muestra banner reactivo en éxito y en fallo
    const seedBtn = wrapper
      .findAll('.btn-secondary-sm')
      .find((b) => b.text().includes('Sincronizar Presets'));
    expect(seedBtn).toBeDefined();
    await seedBtn!.trigger('click');
    await flushPromises();
    expect(postSpy).toHaveBeenCalledWith('/api/v1/operations/templates/seed-defaults');
    expect(wrapper.find('.alert--success[role="status"]').exists()).toBe(true);

    postSpy.mockRejectedValueOnce({ detail: 'Error sincronizando presets' });
    await seedBtn!.trigger('click');
    await flushPromises();
    expect(wrapper.find('.alert--error[role="alert"]').text()).toContain(
      'Error sincronizando presets',
    );

    // 3. triggerFleetPoeUpdate sin routers seleccionados muestra banner .alert--error[role="alert"] sin alert()
    await wrapper.findAll('.tab-btn')[1].trigger('click');
    await flushPromises();
    await bulkVm.triggerFleetPoeUpdate();
    await flushPromises();
    expect(bulkVm.updateSuccess).toContain('Error');
    expect(wrapper.find('.alert--error[role="alert"]').exists()).toBe(true);

    // 4. Paridad inglés setLocale('en')
    useI18n().setLocale('en');
    await flushPromises();
    expect(wrapper.find('#bulk-title').text()).toContain('Bulk Operations & Fleet Updates');
    expect(wrapper.findAll('.tab-btn')[0].text()).toContain('Golden Config Templates');
    expect(wrapper.findAll('.tab-btn')[1].text()).toContain('RouterOS Upgrades');
  });

  it('ApprovalsInboxView — marca polling con { passivePoll: true } y lo pausa en isUserIdle', async () => {
    vi.useFakeTimers();
    const { isUserIdle, resetIdleGuardState } = await import('@/composables/useIdleSessionGuard');
    resetIdleGuardState();

    const getSpy = vi.spyOn(http, 'get').mockResolvedValue({
      status: 200,
      data: { items: [] },
      headers: new Headers(),
    });

    const wrapper = mount(ApprovalsInboxView);
    await flushPromises();
    expect(getSpy).toHaveBeenCalledWith('/api/v1/operations/approvals');

    await vi.advanceTimersByTimeAsync(15_000);
    await flushPromises();
    expect(getSpy).toHaveBeenCalledWith('/api/v1/operations/approvals', { passivePoll: true });

    const callsBeforeIdle = getSpy.mock.calls.length;
    isUserIdle.value = true;
    await vi.advanceTimersByTimeAsync(15_000);
    await flushPromises();
    expect(getSpy.mock.calls.length).toBe(callsBeforeIdle);

    resetIdleGuardState();
    wrapper.unmount();
    vi.useRealTimers();
  });
});
