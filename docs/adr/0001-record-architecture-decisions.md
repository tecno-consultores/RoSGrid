# 0001. Registrar Decisiones de Arquitectura y Gobernanza QA-11X Enterprise

- **Fecha:** 2026-11-27
- **Estado:** Aceptado

## Contexto
RoSGrid (`v1.3.0`, stacks: `fastapi`, `vue3`) opera como plataforma multi-tenant Zero-Trust para gestión centralizada de flotas MikroTik RouterOS v7.13+ (REST API `/rest/*`, PostgreSQL 17 RLS `NOBYPASSRLS`, KeyDB multi-hilo, auditoría WORM encadenada, bóveda AES-256-GCM, Safe Mode 60s, Maker-Checker y servidor MCP `/api/v1/mcp`).

Para consolidar la trazabilidad técnica, la ejecución aislada en contenedores efímeros (Regla Cero) y las compuertas de calidad de máximo rigor (mutación `MSI >= 80%`, arquitectura declarativa FINOS CALM, fronteras AST Graphify y auditoría STIG V6R5 / OWASP v4.2), se adopta formalmente `@sinfallas/mcp-qa-11x` `v3.11.0` en tier `enterprise`.

## Decisión
1. Declarar la configuración de gobernanza en `.qa-11x.json` (esquema v3, `tier: "enterprise"`, `tierConfirmedByUser: true`, `ruleZeroEphemeralDocker: true`).
2. Documentar decisiones arquitectónicas significativas mediante ADRs numerados en `docs/adr/`.
3. Mantener el modelo declarativo de arquitectura y controles de seguridad en `architecture/rosgrid.calm.json`, validado con `.agents/scripts/validate_calm_architecture.sh`.
4. Declarar fronteras arquitectónicas explícitas en `.agents/boundaries.json`, auditadas sobre los 3 grafos AST Graphify mediante `.agents/scripts/verify_topological_health.py`.
5. Mantener el bloque Thin-Repo en `AGENTS.md` sin duplicar skills ni reglas globales dentro de `.agents/`.

## Consecuencias
- **Positivas:** Verificación automatizada de topología AST, controles FINOS CALM y gobernanza `enterprise` antes de cada commit local (`QA-GIT-GATE-01`).
- **Compromisos:** Toda modificación en capas arquitectónicas, scripts operativos o configuración de mutación (`Stryker`/`Mutmut`) requiere actualización sincrónica de los contratos declarativos y revalidación en Docker efímero.
