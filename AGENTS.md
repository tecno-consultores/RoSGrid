# SPDX-License-Identifier: GPL-3.0-only

# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)


# 🤖 AI Agent Directives & Technical Governance — RoSGrid

Welcome to the **RoSGrid** repository. All AI coding assistants (Google Antigravity, Claude, Hermes Agent, Cursor, etc.) and human developers must strictly adhere to the Level-11X corporate quality and security directives defined here and in `.agents/rules/`.

## 1. Language & Token Efficiency Governance

> **OUTPUT LANGUAGE CONSTRAINT:**
> Always interact with the user, provide status updates, explain reasoning, and write commit messages / user-facing documentation in Spanish.
>
> **TOKEN EFFICIENCY & LANGUAGE DESIGN:**
> All directives in `.agents/rules/` and skills in `.agents/skills/` are maintained in concise, high-density technical English to optimize token utilization (~35% reduction in context window) and ensure maximum logical adherence across LLMs. All human-facing documentation (`docs/specs/`, `docs/`, `CHANGELOG.md`, `ROADMAP.md`, `TESTING.md`) remains strictly in Spanish. See [.agents/README.md](.agents/README.md) for full architectural rationale.

---


## 2. Rule Zero: Ephemeral Docker Execution

**NEVER** execute tests, migrations, linters, or operational scripts directly on the host machine (`Ubuntu`). All executions must occur inside ephemeral Docker containers as defined in [`Makefile`](Makefile) (`sinfallas/rosgrid-backend:local-test`, `sinfallas/base-node-ionic:26`, and `docker-compose.prod.local.yml`).

---


## 3. Skills Catalog


### Project Domain Skills (`.agents/skills/`):
1. [`rosgrid-noc-operator`](.agents/skills/rosgrid-noc-operator/SKILL.md): NOC Operator & Autonomous Diagnostics for MikroTik RouterOS v7.13+ via MCP (`/api/v1/mcp`) with 8 SOP Playbooks, 23 tools, and Maker-Checker governance across all 6 mutation tools.
2. [`mikrotik-webfig-safemode`](.agents/skills/mikrotik-webfig-safemode/SKILL.md): RouterOS v7.13+ REST API domain rules (`policy=api,rest-api,read,write,ftp,test,reboot,policy,sensitive`), native flags, `<KeepAlive :max="5">`, 60s Safe Mode, and 30s Step-Up Auth Vault.
3. [`vue3-wcag-tactical-ui`](.agents/skills/vue3-wcag-tactical-ui/SKILL.md): WinBox-style high-density Vue 3 + TypeScript architecture (Tactical NOC Cyan), `shallowRef`, virtual scrolling, and WCAG 2.1 AA compliance.
4. [`graphify-docs-api-writer`](.agents/skills/graphify-docs-api-writer/SKILL.md): Technical authoring and maintenance for operations manuals, Mermaid architecture, REST/WebSockets API specs, and AI MCP integration guides grounded in `GRAPH_REPORT.md`.


### Global QA 11X & Infrastructure Skills (`~/.gemini/config/skills/`):
- `qa-11x-architect` & `qa-11x-docker-certifier`: Master QA 11X & DevSecOps architecture, ephemeral Docker execution, coverage `>= 95%`, Karate Labs BDD, and STIG/OWASP compliance.
- `refactoring-ui`: Visual hierarchy, spacing, typography, color tokens, and WCAG 2.1 AA polish.
- `docker-trivy-keydb-hardening`: Container hardening (Trivy HIGH/CRITICAL = 0) and Multi-Threaded KeyDB performance.
- `graphify-ast-navigator`: AST Knowledge Graph navigation, blast-radius pre-audit, and layer boundary compliance.

---


## 4. Automation Scripts in `.agents/scripts/` (19 Active Scripts)

- `_budgets.py`: Token and quality budget constants for QA 11X scripts.
- `audit_pagespeed_insights.py`: PageSpeed Insights / Core Web Vitals automated audit script.
- `certify_task_completion.sh`: End-to-end 10-step certification gate (`--strict` supported).
- `checkpoint_ctl.py`: Session checkpoint and progress state controller.
- `compact_context_11x.py`: Context window compaction helper for QA 11X artifacts.
- `generate_pr_verdict.py`: Automated PR readiness verdict generator.
- `inspect_blast_radius.py`: Calculates incoming dependency edges across the codebase prior to refactoring.
- `lint_test_antipatterns.py`: Static linter detecting test anti-patterns across Python and TypeScript suites.
- `release_readiness_gate.py`: Release readiness evaluator for 11X quality gates.
- `select_tests_by_blast_radius.py`: Selects affected test suites based on AST blast radius.
- `track_findings_state.py`: Tracks audit remediation findings across waves.
- `verify_alembic_orm_parity.py`: Validates parity between SQLAlchemy ORM models and Alembic migrations.
- `verify_anti_silo_test_quality.py`: Prohibits blind `write_audit_log` mocks and enforces anti-UUID semantic audit verification.
- `verify_diff_coverage.py`: Verifies unit test coverage over modified diffs.
- `verify_json_no_duplicate_keys.py`: Detects duplicate keys in i18n JSON locale files.
- `verify_no_orphan_api_endpoints.py`: Certifies 100% bidirectional parity between FastAPI endpoints and Vue 3 HTTP calls.
- `verify_roadmap_consistency.py`: Validates consistency between `ROADMAP.md` and `.agents/ACTIVE_TASK.md`.
- `verify_topological_health.py`: Detects forbidden cross-layer coupling and AST layer boundary violations.
- `verify_zero_orphan_vue_components.py`: Certifies 100% of Vue components and views have unit test suites.

---


## 5. Official MikroTik RouterOS v7.13+ Grounding & Technical References

- **Official MikroTik v7 Documentation Hub:** [https://manual.mikrotik.com/docs/introduction/](https://manual.mikrotik.com/docs/introduction/)
- **Open LLM Index (Fast Semantic Retrieval):** [https://manual.mikrotik.com/llms.txt](https://manual.mikrotik.com/llms.txt)
- **Command Line & REST API Reference:** [https://manual.mikrotik.com/docs/cli-reference/](https://manual.mikrotik.com/docs/cli-reference/)

---

<!-- QA_11X_MCP_CONNECTOR_START -->
## 🤖 Central QA 11X Skill & MCP Server Connector (`@sinfallas/mcp-qa-11x`)

> **OUTPUT LANGUAGE & HIGH-IQ TOKEN ECONOMY:** Interact and explain reasoning in the **user's prompt language**; write commit messages and human-facing docs matching the **existing language of `README.md` and `CHANGELOG.md`** (explicitly ignoring `AGENTS.md` and `.agents/**`, which remain in concise English for token economy; default to prompt language on empty repos). Apply *3-Tier Progressive Disclosure* (load global skill `references/*.md` and local `.agents/rules/domain_*.md` on-demand only), *Graphify AST-First & Windowed-Read-Second* (for ANY code/architecture Q&A or pre-change, query `graphify-out/graph.json` & `GRAPH_REPORT.md` via `inspect_ast_blast_radius` / `inspect_blast_radius.py` BEFORE `grep` or `read_file` with `StartLine`/`EndLine` 40–80 lines; never read full files `>150` lines blindly), *Zero Redundant Re-Read*, *Parallel Tool Batching*, and *Subagent Context Isolation* (`<=20` line summary return).

This project (`RoSGrid`) enforces the **Level-11X Quality & DevSecOps Standard** (stacks: `fastapi, vue3, bash-scripts`).

1. **3-Path Proportional Execution (`DOCS_ONLY` vs. `MICRO_CHANGE` vs. `CODE_CHANGE` / `FULL_11X`):**
   - **`DOCS_ONLY` Fast-Path (ONLY `*.md` / `docs/` changed):** DO NOT run test suites (`run_ephemeral_qa`) and DO NOT rebuild AST graphs (`./scripts/actualizar-grafos-graphify.sh`). Only sync docs/`CHANGELOG.md`, run `certify_11x_gate`, and create a certified local `git commit` (NEVER run `git push` without explicit human authorization under `QA-GIT-GATE-01`).
   - **`MICRO_CHANGE` Surgical-Path (`<= 3` files, 0 new API/ORM changes, `LOW` AST Blast Radius `< 5` callers):** Use an inline 3-line plan, run `inspect_ast_blast_radius`, create/update affected existing unit, integration, and BDD tests (`QA-TEST-SYNC-01`), execute affected stack `run_ephemeral_qa` in Docker (**Rule Zero**), update stack AST graph, sync `CHANGELOG.md`, run `certify_11x_gate`, and create a certified local `git commit` (`QA-GIT-GATE-01`).
   - **`CODE_CHANGE` (`FULL_11X`) Architectural-Path (`> 3` files, new API/UI, ORM migrations, security, or `MED`/`HIGH` Blast Radius):** Execute all 11 steps below inside ephemeral Docker (**Rule Zero** — never run `pytest`, `vitest`, `npm`, `pnpm`, `uv`, or linters on host OS).
2. **Global Corporate Skills & MCP Tools (`@sinfallas/mcp-qa-11x`):** Consume the 10 modular global skills (`qa-11x-architect`, `qa-11x-devsecops-hardener`, `qa-11x-systematic-debugging`, `qa-11x-screenplay-builder`, `qa-11x-llm-evaluator`, `qa-11x-vibe-rescue`, `qa-11x-docker-certifier`, `docker-trivy-keydb-hardening`, `graphify-ast-navigator`, `refactoring-ui`) without duplicating them in local `.agents/skills/`. Use `inspect_project_config`, `audit_test_pyramid_gaps`, `inspect_ast_blast_radius`, `audit_security_stig_owasp`, `run_ephemeral_qa` (`skip_if_docs_only: true` supported), `certify_11x_gate`, `clean_workspace_11x`, `reconcile_agents_governance`, and `propose_skill_evolution_pr` (on QA-escape bug fixes, proactively include `💡 Oportunidad de Mejora Detectada para el Estándar QA 11X` and invoke `propose_skill_evolution_pr`).
3. **Mandatory 11-Step Execution & Closure Workflow (Non-Negotiable for Architectural Code Changes):**
   - **Step 1 (Plan):** Invoke `/plan` or plan artifact before modifying code.
   - **Step 2 (Active Task):** Track real-time progress (`- [ ]` -> `- [x]`) in `.agents/ACTIVE_TASK.md` (compact `<= 40 lines`).
   - **Step 3 (AST Graph Q&A & Pre-Change):** Query `inspect_ast_blast_radius` (`inspect_blast_radius.py`); if `graphify-out/graph.json` is missing, create it first via `./scripts/actualizar-grafos-graphify.sh`.
   - **Step 4 (Governance & Cleanup):** Sync `AGENTS.md`, `.agents/`, `scripts/limpieza.sh`, and `.gitignore`.
   - **Step 5 (11X Tests, Co-Evolution `QA-TEST-SYNC-01` + Karate Labs):** Create new tests AND audit/update all affected pre-existing unit (`>= 95%` coverage), integration, BATS, and **Karate Labs BDD (`.feature`)** tests/counts/contracts (`QA-TEST-SYNC-01`).
   - **Step 6 (Full Suite Execution):** Run all suites in ephemeral Docker (`Rule Zero` / `run_ephemeral_qa`, 0 warnings).
   - **Step 7–9 (Docs, Changelog & Roadmap):** Sync `docs/specs/`, `README.md`, `TESTING.md`, `CHANGELOG.md`, and `ROADMAP.md`.
   - **Step 10 (Post-Change AST Graph):** Run `./scripts/actualizar-grafos-graphify.sh` (incremental per modified stack).
   - **Step 11 (Certify & Local Commit — `QA-GIT-GATE-01`):** Run `certify_11x_gate` and `clean_workspace_11x`, mark `.agents/ACTIVE_TASK.md` `COMPLETED (100%)` (suggest `/compact`), and create a certified local `git commit` (NEVER `git push` automatically).
<!-- QA_11X_MCP_CONNECTOR_END -->
