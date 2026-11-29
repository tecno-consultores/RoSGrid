// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { useWebFigStore } from '@/stores/useWebFigStore';
import {
  useMutationGovernance,
  isMakerCheckerResponse,
  extractMakerCheckerDetail,
  extractGovernanceError,
} from './useMutationGovernance';

describe('useMutationGovernance — Maker-Checker HTTP 202 y Safe Mode 60s', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('detecta respuestas HTTP 202, INTERCEPTED_FOR_APPROVAL y AWAITING_APPROVAL', () => {
    expect(isMakerCheckerResponse(null)).toBe(false);
    expect(isMakerCheckerResponse({ status: 200, data: {} })).toBe(false);
    expect(isMakerCheckerResponse({ status: 202, data: {} })).toBe(true);
    expect(isMakerCheckerResponse({ isMakerCheckerIntercepted: true })).toBe(true);
    expect(
      isMakerCheckerResponse({ status: 200, data: { status: 'INTERCEPTED_FOR_APPROVAL' } }),
    ).toBe(true);
    expect(isMakerCheckerResponse({ status: 200, data: { status: 'AWAITING_APPROVAL' } })).toBe(
      true,
    );
  });

  it('intercepta mutación HTTP 202 sin activar Safe Mode y notifica al store', async () => {
    const PENDING_MSG = 'Pendiente de firma L3';
    const store = useWebFigStore();
    const { runGovernedMutation } = useMutationGovernance();
    const onApplied = vi.fn();
    const onIntercepted = vi.fn();

    const result = await runGovernedMutation({
      execute: async () => ({
        status: 202,
        isMakerCheckerIntercepted: true,
        data: {
          status: 'AWAITING_APPROVAL',
          detail: PENDING_MSG,
          approval_request_id: 'apr-202',
        },
      }),
      onApplied,
      onIntercepted,
    });

    expect(result.intercepted).toBe(true);
    expect(result.approvalId).toBe('apr-202');
    expect(result.message).toBe(PENDING_MSG);
    expect(onApplied).not.toHaveBeenCalled();
    expect(onIntercepted).toHaveBeenCalledWith(expect.anything(), PENDING_MSG, 'apr-202');
    expect(store.makerCheckerMessage).toBe(PENDING_MSG);
    expect(store.makerCheckerApprovalId).toBe('apr-202');
    expect(store.isSafeModeActive).toBe(false);
  });

  it('activa Safe Mode 60s tras mutación aplicada cuando enableSafeMode !== false', async () => {
    const store = useWebFigStore();
    const handleSpy = vi.spyOn(store, 'handleMutationResponse');
    const { runGovernedMutation } = useMutationGovernance();
    const onApplied = vi.fn();

    const result = await runGovernedMutation({
      safeModeSeconds: 60,
      execute: async () => ({
        status: 200,
        data: { id: '*1', _safemode: { job_name: 'rg_sm', expires_in: 60 } },
      }),
      onApplied,
    });

    expect(result.intercepted).toBe(false);
    expect(onApplied).toHaveBeenCalledTimes(1);
    expect(handleSpy).toHaveBeenCalledTimes(1);
    expect(store.isSafeModeActive).toBe(true);
  });

  it('descarta notificación Maker-Checker cuando enableSafeMode es false', async () => {
    const store = useWebFigStore();
    store.notifyMakerCheckerPending('Anterior', 'apr-1');
    const dismissSpy = vi.spyOn(store, 'dismissMakerCheckerPending');
    const { runGovernedMutation } = useMutationGovernance();

    await runGovernedMutation({
      enableSafeMode: false,
      execute: async () => ({ status: 200, data: { ok: true } }),
    });

    expect(dismissSpy).toHaveBeenCalledTimes(1);
    expect(store.isMakerCheckerPending).toBe(false);
    expect(store.makerCheckerMessage).toBe('');
  });

  it('NUNCA detiene Safe Mode activo si la mutación falla con error 403/422', async () => {
    const store = useWebFigStore();
    store.startSafeModeCountdown(45);
    const stopSpy = vi.spyOn(store, 'stopSafeMode');
    const { runGovernedMutation } = useMutationGovernance();

    await expect(
      runGovernedMutation({
        execute: async () => {
          throw { status: 422, detail: 'Validación fallida en RouterOS' };
        },
      }),
    ).rejects.toEqual({ status: 422, detail: 'Validación fallida en RouterOS' });

    expect(stopSpy).not.toHaveBeenCalled();
    expect(store.isSafeModeActive).toBe(true);
    expect(extractGovernanceError({ detail: 'Validación fallida' }, 'Fallback')).toBe(
      'Validación fallida',
    );
    expect(extractMakerCheckerDetail(null, 'Custom fallback')).toEqual({
      message: 'Custom fallback',
      approvalId: null,
    });
  });
});
