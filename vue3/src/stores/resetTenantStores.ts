// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { runTenantResetHandlers } from './sessionResetRegistry';
import { clearDiagnosticsBuffer } from '@/composables/useDiagnosticsCollector';

/**
 * Limpia el estado de todos los stores multi-tenant registrados y purga el buffer de diagnóstico UI.
 */
export function resetTenantStores(): void {
  runTenantResetHandlers();
  clearDiagnosticsBuffer();
}
