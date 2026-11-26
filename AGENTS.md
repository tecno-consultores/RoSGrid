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


## 4. Automation Scripts in `.agents/scripts/` (29 Active Scripts)

- `_budgets.py`: Token and quality budget constants for QA 11X scripts.
- `_common.py`: Shared path/ignored-dir helpers for QA 11X verification scripts.
- `_docs_invariants_bilingual.py`, `_docs_invariants_catalogs.py`, `_docs_invariants_config.py`, `_docs_invariants_counts.py`: Modular helpers for `verify_docs_invariants.py`.
- `audit_pagespeed_insights.py`: PageSpeed Insights / Core Web Vitals automated audit script.
- `certify_task_completion.sh`: End-to-end 10-step certification gate (`--strict` supported).
- `checkpoint_ctl.py`: Session checkpoint and progress state controller.
- `compact_context_11x.py`: Context window compaction helper for QA 11X artifacts.
- `generate_pr_verdict.py`: Automated PR readiness verdict generator.
- `inspect_blast_radius.py`: Calculates incoming dependency edges across the codebase prior to refactoring.
- `lint_docs_gate.py`: Static documentation gate linter for QA 11X invariants.
- `lint_test_antipatterns.py`: Static linter detecting test anti-patterns across Python and TypeScript suites.
- `lint_workflows.py`: Static linter for GitHub Actions workflow hardening rules.
- `normalize_kcov_cobertura.py`: Rootless Bash `kcov` Cobertura XML normalizer.
- `release_readiness_gate.py`: Release readiness evaluator for 11X quality gates.
- `select_tests_by_blast_radius.py`: Selects affected test suites based on AST blast radius.
- `track_findings_state.py`: Tracks audit remediation findings across waves.
- `validate_calm_architecture.sh`: FINOS CALM architecture-as-code validator wrapper.
- `verify_alembic_orm_parity.py`: Validates parity between SQLAlchemy ORM models and Alembic migrations.
- `verify_anti_silo_test_quality.py`: Prohibits blind `write_audit_log` mocks and enforces anti-UUID semantic audit verification.
- `verify_diff_coverage.py`: Verifies unit test coverage over modified diffs.
- `verify_docs_invariants.py`: Bilingual documentation, catalog, and count invariants checker.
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
## 🤖 QA 11X Thin-Repo Connector (`@sinfallas/mcp-qa-11x`)

Project `RoSGrid` enforces **Standard QA-11X** (stacks: `fastapi, vue3, bash-scripts`). Do NOT duplicate global skills/rules into local `.agents/skills/` or `.agents/rules/`.

- **Language Policy:** Interact in user's prompt language; commits & human docs match README.md/CHANGELOG.md (keep AGENTS.md & .agents/** concise English).
- **Routing (`qa-11x-architect` + MCP `qa-11x`):** Classify every task as `DOCS_ONLY` (`0` Docker QA / `0` AST rebuild), `MICRO_CHANGE` (`<=3` files, `<5` callers: 3-line plan + stack Docker QA), or `FULL_11X` (`/plan` + `session_flight_recorder` + full 11-step workflow from `qa-11x-architect`).
- **Hard Gates:** (1) **Rule Zero** — run all tests/linters/migrations in non-root ephemeral Docker (`run_ephemeral_qa` / `make`, serialized 1 container at a time; zero parallel subagent `docker run`; `--rm --restart=no --network none` offline); (2) **AST-First & Objective Critique** — query `inspect_ast_blast_radius` (`graphify-out/graph.json`) before `grep`/edits, skip praise openers, and verify non-trivial premises/simpler options before coding (without debating routine commands); (3) **`QA-TEST-SYNC-01`** — update & re-run all affected unit (`>=95%`), integration, BATS, and Karate `.feature` suites; (4) **`QA-GIT-GATE-01`** — run `certify_11x_gate` and stop at local `git commit` (NEVER auto-`git push`).
<!-- QA_11X_MCP_CONNECTOR_END -->
