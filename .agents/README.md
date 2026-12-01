# 🤖 Carpeta `.agents/` — Gobernanza de Inteligencia Artificial y Reglas de Dominio (RoSGrid)

Bienvenido a la carpeta de configuración y gobernanza para **Agentes de Inteligencia Artificial** y **Desarrolladores Humanos** de RoSGrid.

Este directorio implementa el estándar abierto de gobernanza para agentes autónomos (Google Antigravity, Claude Code / Claude Desktop, Hermes Agent, Cursor, Windsurf), consumiendo las 12 skills y compuertas globales de `@sinfallas/mcp-qa-11x` (`v3.11.0`, tier `enterprise` declarado en `.qa-11x.json`) y aislando exclusivamente las reglas de dominio de RoSGrid en `.agents/rules/domain_rosgrid_rules.md`.

---

## 📂 Estructura Real del Directorio

```text
.agents/
├── README.md                                         # Este documento explicativo
├── ACTIVE_TASK.md                                    # Diario de resiliencia y progreso en tiempo real (<= 40 líneas)
├── ACTIVE_TASK.md.example                            # Plantilla canónica QA 11X de diario de sesión
├── boundaries.json                                   # Fronteras arquitectónicas declarativas (FastAPI / Vue 3 AST)
├── configs/                                          # Plantillas MCP stdio para Graphify AST (sin demonio :8080)
│   ├── claude_desktop_graphify.json                  # Conector stdio Docker efímero para Claude Desktop
│   └── hermes_agent_graphify.yaml                    # Conector stdio Docker efímero para Hermes Agent
├── proposals/                                        # Propuestas de evolución hacia qa-testing-blueprints
├── rules/                                            # Directivas de dominio exclusivas de RoSGrid (1 archivo)
│   └── domain_rosgrid_rules.md                       # Paridad Terminal-UI, fixtures trimodales, pirámide QA 11X y seguridad Zero-Trust
├── schemas/                                          # Esquemas JSON de gobernanza QA 11X
│   └── session_checkpoint.schema.json                # Esquema de checkpoint de sesión (session_flight_recorder)
├── skills/                                           # Habilidades y Playbooks de dominio de RoSGrid (4 skills locales)
│   ├── rosgrid-noc-operator/                         # Operador NOC vía MCP v2 (RouterOS v7.13+, 36 tools: 30 Read-Only + 6 Maker-Checker, 12 Prompts, 4 Resources)
│   ├── mikrotik-webfig-safemode/                     # Reglas de dominio MikroTik v7.13+, Safe Mode 60s y RingBuffer
│   ├── vue3-wcag-tactical-ui/                        # Arquitectura Vue 3 WinBox, WCAG 2.1 AA y Refactoring UI
│   └── graphify-docs-api-writer/                     # Redacción y mantenimiento de manuales y API specs con Graphify AST
└── scripts/                                          # 29 scripts vigentes de automatización y compuertas de calidad
    ├── _budgets.py                                   # Presupuestos de contexto y métricas QA 11X
    ├── _common.py                                    # Utilidades comunes de rutas y directorios ignorados QA 11X
    ├── _docs_invariants_{bilingual,catalogs,config,counts}.py # Módulos auxiliares de verify_docs_invariants.py
    ├── audit_pagespeed_insights.py                   # Auditoría de métricas Web Vitals y PageSpeed
    ├── certify_task_completion.sh                    # Compuerta de certificación pre-commit automatizada (10 etapas)
    ├── checkpoint_ctl.py                             # Gestión de checkpoints y trazabilidad de sesiones
    ├── compact_context_11x.py                        # Compactación inteligente de contexto QA 11X
    ├── generate_pr_verdict.py                        # Generador de veredicto automatizado para PRs
    ├── inspect_blast_radius.py                       # Análisis de radio de impacto pre-refactorización (aristas entrantes)
    ├── lint_docs_gate.py                             # Linter estático de compuerta documental QA 11X
    ├── lint_test_antipatterns.py                     # Detector estático de antipatrones en pruebas
    ├── lint_workflows.py                             # Linter estático de endurecimiento de workflows CI
    ├── normalize_kcov_cobertura.py                   # Normalizador de Cobertura XML para kcov rootless en Bash
    ├── release_readiness_gate.py                     # Compuerta de preparación de release QA 11X
    ├── select_tests_by_blast_radius.py               # Selección inteligente de suites según radio de impacto AST
    ├── track_findings_state.py                       # Seguimiento persistente de hallazgos de auditoría
    ├── validate_calm_architecture.sh                 # Validador de arquitectura como código FINOS CALM
    ├── verify_alembic_orm_parity.py                  # Auditoría estricta: modelos ORM vs migraciones Alembic
    ├── verify_anti_silo_test_quality.py              # Auditoría estática anti-mocks ciegos de write_audit_log (Spec 83)
    ├── verify_diff_coverage.py                       # Verificador de cobertura diferencial en cambios
    ├── verify_docs_invariants.py                     # Verificador de invariantes documentales bilingües y catálogos
    ├── verify_json_no_duplicate_keys.py              # Auditoría estricta anti-colisión de claves duplicadas en JSON i18n
    ├── verify_no_orphan_api_endpoints.py             # Auditoría bidireccional de paridad FastAPI <-> Vue 3 (0 rutas huérfanas)
    ├── verify_roadmap_consistency.py                 # Verificador de consistencia entre ROADMAP.md y ACTIVE_TASK.md
    ├── verify_topological_health.py                  # Auditoría estricta de salud topológica, capas AST (incl. src/services/) y ciclos DFS
    └── verify_zero_orphan_vue_components.py          # Auditoría estricta: 100% de componentes Vue 3 con pruebas unitarias
```

---

## 🌐 Estrategia Lingüística y Optimización de Tokens (Inglés Técnico vs. Español Humano)

> **PREMISA DE DISEÑO:**
> Las instrucciones destinadas al consumo interno de los modelos de IA (`rules/` y `skills/`) están redactadas en **inglés técnico compacto de alta densidad** (~35% de ahorro en ventana de contexto), mientras que toda la interacción con desarrolladores humanos, respuestas en el chat, commits y documentación del negocio (`docs/specs/`, `docs/`, `CHANGELOG.md`, `ROADMAP.md`, `TESTING.md`) se mantiene estrictamente en **español**.

---

## 📚 Fuente Canónica Oficial MikroTik RouterOS v7.13+

- **Portal Oficial de Documentación RouterOS v7:** [https://manual.mikrotik.com/docs/introduction/](https://manual.mikrotik.com/docs/introduction/)
- **Índice Abierto para LLMs (Fast Semantic Retrieval):** [https://manual.mikrotik.com/llms.txt](https://manual.mikrotik.com/llms.txt)
- **Referencia Canónica de Comandos CLI y REST API:** [https://manual.mikrotik.com/docs/cli-reference/](https://manual.mikrotik.com/docs/cli-reference/)

---

## 🚀 Cómo Ejecutar las Compuertas de Calidad (Regla Cero en Docker)

Todas las validaciones se ejecutan estrictamente dentro de contenedores Docker efímeros (`sinfallas/base-python-uv:3.15` o `sinfallas/rosgrid-backend:local-test`):

```bash
# Ejecutar compuerta integral de certificación 11X (10 etapas en Docker)
./.agents/scripts/certify_task_completion.sh

# Auditar paridad 100% de componentes Vue sin huérfanos en Docker
docker run --rm --network none -u "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "$(pwd):/workspace:ro" -w /workspace sinfallas/base-python-uv:3.15 \
  python3 .agents/scripts/verify_zero_orphan_vue_components.py

# Auditar paridad bidireccional de endpoints FastAPI <-> Vue 3 en Docker
docker run --rm --network none -u "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "$(pwd):/workspace:ro" -w /workspace sinfallas/base-python-uv:3.15 \
  python3 .agents/scripts/verify_no_orphan_api_endpoints.py

# Auditar paridad ORM vs migraciones Alembic y consistencia ROADMAP/ACTIVE_TASK en Docker
docker run --rm --network none -u "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "$(pwd):/workspace:ro" -w /workspace sinfallas/base-python-uv:3.15 \
  sh -ec 'python3 .agents/scripts/verify_alembic_orm_parity.py && python3 .agents/scripts/verify_roadmap_consistency.py'
```

Para el flujo completo de ejecución y cierre de tareas (`DOCS_ONLY`, `MICRO_CHANGE` y `FULL_11X`), consulta [`AGENTS.md`](../AGENTS.md).
