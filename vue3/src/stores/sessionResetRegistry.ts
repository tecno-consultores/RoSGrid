// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

const tenantResetHandlers = new Set<() => void>();

/**
 * Registra un manejador de reinicio de estado por tenant sin acoplar stores entre sí.
 */
export function registerTenantResetHandler(handler: () => void): () => void {
  tenantResetHandlers.add(handler);
  return () => {
    tenantResetHandlers.delete(handler);
  };
}

/**
 * Ejecuta todos los manejadores de limpieza de stores de tenant registrados.
 */
export function runTenantResetHandlers(): void {
  for (const handler of Array.from(tenantResetHandlers)) {
    try {
      handler();
    } catch {
      // Aislar fallos individuales para asegurar limpieza completa de sesión
    }
  }
}
