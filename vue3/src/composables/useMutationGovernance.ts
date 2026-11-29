// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { extractApiErrorMessage } from '@/api/httpClient';
import { useWebFigStore } from '@/stores/useWebFigStore';

export interface MutationEnvelopeData {
  status?: string;
  detail?: string;
  message?: string;
  approval_request_id?: string;
  id?: string;
  _safemode?: {
    job_name?: string;
    expires_in?: number;
    summary?: string;
    rollback_cli?: string;
  };
}

export interface GovernedResponseShape {
  status?: number;
  isMakerCheckerIntercepted?: boolean;
  data?: MutationEnvelopeData | null;
}

export interface GovernedMutationOptions<TRes> {
  execute: () => Promise<TRes>;
  makerCheckerFallbackMessage?: string;
  safeModeSeconds?: number;
  enableSafeMode?: boolean;
  onApplied?: (response: TRes) => void | Promise<void>;
  onIntercepted?: (
    response: TRes,
    message: string,
    approvalId: string | null,
  ) => void | Promise<void>;
}

export interface GovernedMutationResult<TRes> {
  intercepted: boolean;
  message: string;
  approvalId: string | null;
  response: TRes;
}

const DEFAULT_MAKER_CHECKER_NOTICE =
  'Operación enviada a Maker-Checker. En espera de aprobación humana antes de aplicarse.';

export function isMakerCheckerResponse(res: unknown): boolean {
  if (!res || typeof res !== 'object') return false;
  const envelope = res as GovernedResponseShape;
  const statusStr = envelope.data?.status;
  return (
    envelope.status === 202 ||
    envelope.isMakerCheckerIntercepted === true ||
    statusStr === 'INTERCEPTED_FOR_APPROVAL' ||
    statusStr === 'AWAITING_APPROVAL'
  );
}

export function extractMakerCheckerDetail(
  res: unknown,
  fallback = DEFAULT_MAKER_CHECKER_NOTICE,
): { message: string; approvalId: string | null } {
  const envelope = (res && typeof res === 'object' ? res : null) as GovernedResponseShape | null;
  const message = envelope?.data?.detail || envelope?.data?.message || fallback;
  const approvalId = envelope?.data?.approval_request_id || null;
  return { message, approvalId };
}

export function extractGovernanceError(err: unknown, fallback: string): string {
  return extractApiErrorMessage(err, fallback);
}

/**
 * Wrapper central de gobernanza para todas las mutaciones WebFig, CAPsMAN y Bulk Ops.
 * Gestiona de forma unificada HTTP 202 (Maker-Checker) y Safe Mode 60s.
 * NUNCA detiene un Safe Mode activo ante errores de validacion (403/422/etc.).
 */
export function useMutationGovernance() {
  const webFigStore = useWebFigStore();

  async function runGovernedMutation<TRes>(
    options: GovernedMutationOptions<TRes>,
  ): Promise<GovernedMutationResult<TRes>> {
    const response = await options.execute();

    if (isMakerCheckerResponse(response)) {
      const { message, approvalId } = extractMakerCheckerDetail(
        response,
        options.makerCheckerFallbackMessage,
      );
      webFigStore.notifyMakerCheckerPending(message, approvalId);
      if (options.onIntercepted) {
        await options.onIntercepted(response, message, approvalId);
      }
      return {
        intercepted: true,
        message,
        approvalId,
        response,
      };
    }

    const envelope = (
      response && typeof response === 'object' ? response : null
    ) as GovernedResponseShape | null;
    const shouldActivateSafeMode =
      options.enableSafeMode !== false || Boolean(envelope?.data?._safemode);

    if (shouldActivateSafeMode) {
      webFigStore.handleMutationResponse(response, options.safeModeSeconds ?? 60);
    } else {
      webFigStore.dismissMakerCheckerPending();
    }

    if (options.onApplied) {
      await options.onApplied(response);
    }

    return {
      intercepted: false,
      message: '',
      approvalId: null,
      response,
    };
  }

  return {
    runGovernedMutation,
    isMakerCheckerResponse,
    extractMakerCheckerDetail,
    extractGovernanceError,
  };
}
