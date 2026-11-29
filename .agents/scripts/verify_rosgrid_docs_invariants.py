#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""verify_rosgrid_docs_invariants.py — Validador de Invariantes Documentales de RoSGrid.

Comprueba de forma determinista y sin dependencias externas:
1. Integridad de enlaces internos en `docs/*.md` (fuera de bloques de código).
2. Existencia física de todas las rutas declaradas en `.qa-11x.json` (`governanceDocs`).
3. Coherencia de conteos vivos derivados del código fuente:
   - Directivas CIS (`fastapi/src/services/compliance/cis_catalog.py`)
   - Migraciones Alembic (`fastapi/migrations/versions/*.py`)
   - Herramientas MCP (`fastapi/src/services/mcp_tools/catalog.py`)
   - Feature flags / parámetros tenant (`fastapi/src/schemas/tenants.py`)
   - Métricas `/metrics/fleet` (`fastapi/src/api/v1/fleet_metrics.py`)
   - Plantillas Golden Config (`fastapi/src/api/v1/bulk_and_updates.py`)
4. Validez de rutas Vue Router citadas en manuales (`MANUAL_*.md`, `docs/09_*.md`)
   frente a `vue3/src/router/index.ts`.
5. Sincronía de `docs/examples/**` (`stryker.conf.json.example`, `pyproject.toml.example`,
   `rosgrid-alerts.rules.yml`, `rosgrid_mikrotik_fleet_dashboard.json`, `Makefile.example`).
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

_MD_LINK_RE = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\)")
_EXTERNAL_PREFIXES = ("http://", "https://", "mailto:", "tel:", "data:", "#")

_UI_HEADING_ROUTE_RE = re.compile(r"^#{1,6}\s+.*?\(`(/[a-zA-Z0-9_/:{}-]+)`\)", re.MULTILINE)
_UI_URL_ROUTE_RE = re.compile(
    r"https?://(?:localhost|127\.0\.0\.1|rosgrid\.[^/\s)\]\(<>\"']+)(?::\d+)?(/(?!/)[a-zA-Z0-9_/:.-]+)"
)
_KNOWN_UI_ROUTE_RE = re.compile(
    r"`(/(?:wallboard|field-tech|backups-diff|maintenance|enterprise|fleet-cves|"
    r"noc-wallboard|approvals|backups|bulk-ops|audit-logs|audit|dashboard|"
    r"inventory(?:/[a-zA-Z0-9_-]+)*|admin/[a-zA-Z0-9_/:.-]+|users|sessions|"
    r"ipam|field-ops|subscribers/map|compliance|fleet/[a-zA-Z0-9_-]+|"
    r"topology(?:/[a-zA-Z0-9_-]+)?|login))`"
)
_LEGACY_KNOWN_BAD_UI_ROUTES = frozenset(
    {
        "/wallboard",
        "/field-tech",
        "/backups-diff",
        "/maintenance",
        "/enterprise",
        "/fleet-cves",
    }
)
_IGNORED_CLI_PREFIXES = (
    "/ip/",
    "/ipv6/",
    "/interface/",
    "/system/",
    "/routing/",
    "/ppp/",
    "/tool/",
    "/queue/",
    "/console/",
    "/certificate",
    "/mpls/",
    "/snmp/",
    "/container",
    "/zerotier",
    "/caps-man/",
    "/rest/",
    "/api/",
    "/ws/",
    "/metrics",
    "/health",
    "/opt/",
    "/etc/",
    "/var/",
    "/app/",
    "/tmp/",
)


@dataclass(frozen=True)
class LiveCodeCounts:
    cis_directives: int | None
    alembic_migrations: int | None
    mcp_tools: int | None
    tenant_features: int | None
    fleet_metrics: int | None
    golden_templates: int | None


def _strip_fenced_code_blocks(text: str) -> str:
    lines: list[str] = []
    in_fence = False
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith(("```", "~~~")):
            in_fence = not in_fence
            lines.append("")
            continue
        lines.append("" if in_fence else line)
    return "\n".join(lines)


def check_docs_internal_links(root: Path) -> list[str]:
    """Valida que todos los enlaces relativos en docs/*.md apunten a archivos reales."""
    docs_dir = root / "docs"
    if not docs_dir.is_dir():
        return []
    errors: list[str] = []
    for md_file in sorted(docs_dir.glob("*.md")):
        cleaned = _strip_fenced_code_blocks(md_file.read_text(encoding="utf-8"))
        for match in _MD_LINK_RE.finditer(cleaned):
            raw_target = match.group(1).strip()
            if raw_target.startswith(_EXTERNAL_PREFIXES):
                continue
            path_part = raw_target.split("#", 1)[0].split("?", 1)[0].strip()
            if not path_part:
                continue
            candidate = (md_file.parent / path_part).resolve()
            if not candidate.exists():
                rel_doc = md_file.relative_to(root)
                errors.append(
                    f"[Docs Link] {rel_doc}: enlace roto '{raw_target}' -> '{path_part}' no existe."
                )
    return errors


def check_qa_11x_config_paths(root: Path) -> list[str]:
    """Verifica existencia de todas las rutas declaradas en .qa-11x.json."""
    cfg_path = root / ".qa-11x.json"
    if not cfg_path.is_file():
        return []
    errors: list[str] = []
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        return [f"[.qa-11x.json] JSON inválido: {exc}"]
    for section in ("governanceDocs", "architecture"):
        mapping = data.get(section)
        if not isinstance(mapping, dict):
            continue
        for rel_path, status in mapping.items():
            if status in ("disabled", False):
                continue
            target = root / str(rel_path)
            if not target.exists():
                errors.append(
                    f"[.qa-11x.json] Ruta declarada en {section} no existe: '{rel_path}'"
                )
    return errors


def _count_cis_directives(root: Path) -> int | None:
    cis_path = root / "fastapi" / "src" / "services" / "compliance" / "cis_catalog.py"
    if not cis_path.is_file():
        return None
    txt = cis_path.read_text(encoding="utf-8")
    codes = set(re.findall(r'"code"\s*:\s*"(CIS-[A-Z0-9.-]+)"', txt))
    if codes:
        return len(codes)
    # Fallback si usa dataclass/keyword code="CIS-..."
    codes_kw = set(re.findall(r'code\s*=\s*"(CIS-[A-Z0-9.-]+)"', txt))
    return len(codes_kw) if codes_kw else None


def _count_alembic_migrations(root: Path) -> int | None:
    ver_dir = root / "fastapi" / "migrations" / "versions"
    if not ver_dir.is_dir():
        return None
    return len([p for p in ver_dir.glob("*.py") if p.name != "__init__.py"])


def _count_mcp_tools(root: Path) -> int | None:
    cat_path = root / "fastapi" / "src" / "services" / "mcp_tools" / "catalog.py"
    if not cat_path.is_file():
        return None
    tree = ast.parse(cat_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        target_name = None
        val_node = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            target_name = node.targets[0].id
            val_node = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target_name = node.target.id
            val_node = node.value
        if target_name == "MCP_TOOLS_CATALOG" and isinstance(val_node, ast.List):
            return len(val_node.elts)
    return None


def _count_tenant_features(root: Path) -> int | None:
    schema_path = root / "fastapi" / "src" / "schemas" / "tenants.py"
    if not schema_path.is_file():
        return None
    tree = ast.parse(schema_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        target_name = None
        val_node = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            target_name = node.targets[0].id
            val_node = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target_name = node.target.id
            val_node = node.value
        if target_name == "TENANT_FEATURE_DEFAULTS" and isinstance(val_node, ast.Dict):
            return len(val_node.keys)
    return None


def _count_fleet_metrics(root: Path) -> int | None:
    fm_path = root / "fastapi" / "src" / "api" / "v1" / "fleet_metrics.py"
    if not fm_path.is_file():
        return None
    txt = fm_path.read_text(encoding="utf-8")
    names = set(re.findall(r"#\s*TYPE\s+(rosgrid_[a-zA-Z0-9_]+)\s+", txt))
    return len(names) if names else None


def _count_golden_templates(root: Path) -> int | None:
    bulk_path = root / "fastapi" / "src" / "api" / "v1" / "bulk_and_updates.py"
    if not bulk_path.is_file():
        return None
    tree = ast.parse(bulk_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        target_name = None
        val_node = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            target_name = node.targets[0].id
            val_node = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target_name = node.target.id
            val_node = node.value
        if target_name == "_DEFAULT_STARTER_TEMPLATES" and isinstance(val_node, (ast.List, ast.Tuple)):
            return len(val_node.elts)
    return None


def derive_live_code_counts(root: Path) -> LiveCodeCounts:
    """Deriva los conteos vivos reales directamente desde el código fuente."""
    return LiveCodeCounts(
        cis_directives=_count_cis_directives(root),
        alembic_migrations=_count_alembic_migrations(root),
        mcp_tools=_count_mcp_tools(root),
        tenant_features=_count_tenant_features(root),
        fleet_metrics=_count_fleet_metrics(root),
        golden_templates=_count_golden_templates(root),
    )


def check_live_counts_in_docs(root: Path) -> list[str]:
    """Comprueba que las reglas, skills y manuales vigentes reflejen los conteos vivos del código."""
    counts = derive_live_code_counts(root)
    errors: list[str] = []
    target_docs = (
        ".agents/rules/domain_rosgrid_rules.md",
        ".agents/skills/rosgrid-noc-operator/SKILL.md",
        ".agents/skills/rosgrid-noc-operator/references/mcp_tools.md",
        ".agents/skills/graphify-docs-api-writer/SKILL.md",
        "fastapi/src/api/v1/SKILL.md",
        "docs/MANUAL_USUARIO_Y_OPERADOR_NOC.md",
        "docs/MANUAL_ADMINISTRADOR_E_INSTALADOR.md",
        "docs/07_GUIA_INTEGRACION_IA_MCP_HERMES_Y_CLAUDE.md",
        "docs/12_DISENO_TOPOLOGIA_L2_SYSLOG_Y_AUTOMATIZACION.md",
    )
    cis_re = re.compile(
        r"\b(\d+)\s+(?:\*{0,2}(?:live\s+)?CIS\s+Benchmark\s+directives|"
        r"directivas(?:\s+cr[ií]ticas)?\s+CIS|critical\s+security\s+directives)\b",
        re.IGNORECASE,
    )
    mcp_re = re.compile(
        r"\b(\d+)\s+(?:herramientas\s+sem[aá]nticas\s+MCP|Semantic\s+MCP\s+Tools|MCP\s+tools)\b",
        re.IGNORECASE,
    )
    fleet_re = re.compile(
        r"\b(\d+)\s+(?:MikroTik\s+fleet\s+OpenMetrics|m[eé]tricas\s+(?:Prometheus|OpenMetrics)\s+(?:de\s+)?flota)\b",
        re.IGNORECASE,
    )
    tpl_re = re.compile(
        r"\b(\d+)\s+plantillas\s+(?:iniciales|Golden\s+Config|predefinidas)\b",
        re.IGNORECASE,
    )

    for rel in target_docs:
        fpath = root / rel
        if not fpath.is_file():
            continue
        text = fpath.read_text(encoding="utf-8")
        if counts.cis_directives is not None:
            for m in cis_re.finditer(text):
                found = int(m.group(1))
                if found != counts.cis_directives:
                    errors.append(
                        f"[Live Counts] {rel}: cita {found} directivas CIS, pero el código tiene {counts.cis_directives}."
                    )
        if counts.mcp_tools is not None:
            for m in mcp_re.finditer(text):
                found = int(m.group(1))
                if found != counts.mcp_tools:
                    errors.append(
                        f"[Live Counts] {rel}: cita {found} herramientas MCP, pero el catálogo tiene {counts.mcp_tools}."
                    )
        if counts.fleet_metrics is not None:
            for m in fleet_re.finditer(text):
                found = int(m.group(1))
                if found != counts.fleet_metrics:
                    errors.append(
                        f"[Live Counts] {rel}: cita {found} métricas /metrics/fleet, pero fleet_metrics.py expone {counts.fleet_metrics}."
                    )
        if counts.golden_templates is not None:
            for m in tpl_re.finditer(text):
                found = int(m.group(1))
                if found != counts.golden_templates:
                    errors.append(
                        f"[Live Counts] {rel}: cita {found} plantillas Golden Config, pero el backend define {counts.golden_templates}."
                    )
    return errors


def extract_vue_router_paths(router_path: Path) -> set[str]:
    """Extrae todas las rutas y aliases válidos desde vue3/src/router/index.ts."""
    if not router_path.is_file():
        return set()
    content = router_path.read_text(encoding="utf-8")
    routes_block = content.split("export const router", 1)[0]
    paths: set[str] = set()

    # Extraer paths top-level y subrutas conocidas bajo /routers/:routerId/webfig
    top_level_paths = re.findall(r"path\s*:\s*['\"]([^'\"]+)['\"]", routes_block)
    for raw_p in top_level_paths:
        if raw_p.startswith("/"):
            paths.add(raw_p)
        elif raw_p and not raw_p.startswith(":"):
            paths.add(f"/routers/:routerId/webfig/{raw_p}")
        elif raw_p == "":
            paths.add("/routers/:routerId/webfig")

    # Extraer aliases (string único o arreglo)
    for m in re.finditer(r"alias\s*:\s*(\[[^\]]+\]|['\"][^'\"]+['\"])", routes_block):
        for lit in re.findall(r"['\"]([^'\"]+)['\"]", m.group(1)):
            if lit.startswith("/"):
                paths.add(lit)
    return paths


def _vue_route_matches(candidate: str, registered_paths: set[str]) -> bool:
    clean = candidate.split("?", 1)[0].split("#", 1)[0].rstrip("/") or "/"
    if clean in registered_paths:
        return True
    for rpath in registered_paths:
        if ":pathMatch" in rpath:
            continue
        norm = rpath.rstrip("/") or "/"
        pattern = re.sub(r":([A-Za-z0-9_]+)\(\.\*\)", r".+", norm)
        pattern = re.sub(r":([A-Za-z0-9_]+)", r"[^/]+", pattern)
        if re.fullmatch(pattern, clean):
            return True
    return False


def check_manual_vue_routes(root: Path) -> list[str]:
    """Verifica que las rutas Vue Router citadas en manuales existan en vue3/src/router/index.ts."""
    router_path = root / "vue3" / "src" / "router" / "index.ts"
    if not router_path.is_file():
        return []
    registered_paths = extract_vue_router_paths(router_path)
    if not registered_paths:
        return []

    manuals = (
        "docs/MANUAL_USUARIO_Y_OPERADOR_NOC.md",
        "docs/MANUAL_ADMINISTRADOR_E_INSTALADOR.md",
        "docs/09_PLAN_MAESTRO_PRUEBAS_MANUALES_UAT.md",
    )
    errors: list[str] = []
    for rel in manuals:
        fpath = root / rel
        if not fpath.is_file():
            continue
        cleaned = _strip_fenced_code_blocks(fpath.read_text(encoding="utf-8"))
        candidates: set[str] = set()
        for pat in (_UI_HEADING_ROUTE_RE, _UI_URL_ROUTE_RE, _KNOWN_UI_ROUTE_RE):
            for m in pat.finditer(cleaned):
                candidates.add(m.group(1))
        for cand in sorted(candidates):
            if cand.startswith(_IGNORED_CLI_PREFIXES):
                continue
            if cand in _LEGACY_KNOWN_BAD_UI_ROUTES or not _vue_route_matches(
                cand, registered_paths
            ):
                errors.append(
                    f"[Vue Router Parity] {rel}: ruta UI '{cand}' no existe en vue3/src/router/index.ts."
                )
    return errors


def _extract_toml_dep_names(path: Path) -> set[str]:
    txt = path.read_text(encoding="utf-8")
    m = re.search(r"dependencies\s*=\s*\[(.*?)\]", txt, re.DOTALL)
    if not m:
        return set()
    deps: set[str] = set()
    for item in re.findall(r'["\']([^"\']+)["\']', m.group(1)):
        pkg = re.split(r"[><=~\[\s;]", item.strip(), maxsplit=1)[0].lower()
        if pkg:
            deps.add(pkg)
    return deps


def check_docs_examples_sync(root: Path) -> list[str]:
    """Comprueba sincronía de docs/examples/** con sus fuentes reales de configuración."""
    examples_dir = root / "docs" / "examples"
    if not examples_dir.is_dir():
        return []
    errors: list[str] = []

    required_examples = (
        "docs/examples/fastapi/pyproject.toml.example",
        "docs/examples/fastapi/Makefile.example",
        "docs/examples/fastapi/docker-compose.qa.yml",
        "docs/examples/vue3/stryker.conf.json.example",
        "docs/examples/vue3/Makefile.example",
        "docs/examples/vue3/docker-compose.qa.yml",
        "docs/examples/prometheus/rosgrid-alerts.rules.yml",
        "docs/examples/grafana/rosgrid_mikrotik_fleet_dashboard.json",
    )
    for rel in required_examples:
        if not (root / rel).is_file():
            errors.append(f"[Examples Sync] Falta archivo espejo obligatorio: {rel}")

    # 1. Stryker break threshold parity
    real_stryker = root / "vue3" / "stryker.conf.json"
    ex_stryker = root / "docs" / "examples" / "vue3" / "stryker.conf.json.example"
    if real_stryker.is_file() and ex_stryker.is_file():
        try:
            r_data = json.loads(real_stryker.read_text(encoding="utf-8"))
            e_data = json.loads(ex_stryker.read_text(encoding="utf-8"))
            r_break = r_data.get("thresholds", {}).get("break")
            e_break = e_data.get("thresholds", {}).get("break")
            if r_break is not None and r_break != e_break:
                errors.append(
                    f"[Examples Sync] docs/examples/vue3/stryker.conf.json.example tiene break={e_break}, "
                    f"pero vue3/stryker.conf.json exige break={r_break}."
                )
        except (json.JSONDecodeError, OSError) as exc:
            errors.append(f"[Examples Sync] Error leyendo stryker.conf.json(.example): {exc}")

    # 2. FastAPI pyproject.toml.example core deps parity
    real_pyp = root / "fastapi" / "pyproject.toml"
    ex_pyp = root / "docs" / "examples" / "fastapi" / "pyproject.toml.example"
    if real_pyp.is_file() and ex_pyp.is_file():
        real_deps = _extract_toml_dep_names(real_pyp)
        ex_deps = _extract_toml_dep_names(ex_pyp)
        core_expected = {
            "sqlalchemy",
            "asyncpg",
            "alembic",
            "redis",
            "cryptography",
            "argon2-cffi",
            "pyotp",
            "pyjwt",
        }
        missing_core = sorted((core_expected & real_deps) - ex_deps)
        if missing_core:
            errors.append(
                "[Examples Sync] docs/examples/fastapi/pyproject.toml.example omite dependencias núcleo: "
                + ", ".join(missing_core)
            )

    # 3. Prometheus warning CPU fallback parity with TENANT_FEATURE_DEFAULTS
    alerts_yml = root / "docs" / "examples" / "prometheus" / "rosgrid-alerts.rules.yml"
    tenants_schema = root / "fastapi" / "src" / "schemas" / "tenants.py"
    if alerts_yml.is_file() and tenants_schema.is_file():
        stxt = tenants_schema.read_text(encoding="utf-8")
        m_def = re.search(r'"cpu_warning_threshold_pct"\s*:\s*(\d+)', stxt)
        if m_def:
            default_warn = m_def.group(1)
            atxt = alerts_yml.read_text(encoding="utf-8")
            m_rule = re.search(
                r"MikrotikHighCpuLoad.*?rosgrid_router_cpu_percent\s*>=\s*(\d+)",
                atxt,
                re.DOTALL,
            )
            if m_rule and m_rule.group(1) != default_warn:
                errors.append(
                    f"[Examples Sync] rosgrid-alerts.rules.yml usa fallback {m_rule.group(1)}%, "
                    f"pero cpu_warning_threshold_pct default es {default_warn}%."
                )

    # 4. Grafana dashboard includes all fleet_metrics.py metrics
    grafana_json = (
        root / "docs" / "examples" / "grafana" / "rosgrid_mikrotik_fleet_dashboard.json"
    )
    fm_path = root / "fastapi" / "src" / "api" / "v1" / "fleet_metrics.py"
    if grafana_json.is_file() and fm_path.is_file():
        gtxt = grafana_json.read_text(encoding="utf-8")
        metric_names = sorted(
            set(re.findall(r"#\s*TYPE\s+(rosgrid_[a-zA-Z0-9_]+)\s+", fm_path.read_text(encoding="utf-8")))
        )
        missing_metrics = [m for m in metric_names if m not in gtxt]
        if missing_metrics:
            errors.append(
                "[Examples Sync] rosgrid_mikrotik_fleet_dashboard.json omite métrica(s) de /metrics/fleet: "
                + ", ".join(missing_metrics)
            )

    return errors


def validate_rosgrid_docs(root: Path) -> list[str]:
    """Ejecuta todas las comprobaciones de invariantes documentales específicas de RoSGrid."""
    return [
        *check_docs_internal_links(root),
        *check_qa_11x_config_paths(root),
        *check_live_counts_in_docs(root),
        *check_manual_vue_routes(root),
        *check_docs_examples_sync(root),
    ]


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Validador de invariantes documentales específicas de RoSGrid."
    )
    parser.add_argument("path", nargs="?", type=Path, default=None)
    parser.add_argument("--workspace", type=Path, default=None)
    parser.add_argument("--exit-skipped-code", type=int, default=0)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    target = args.workspace if args.workspace is not None else args.path
    root = target.resolve() if target is not None else REPO_ROOT

    if not (root / "docs").is_dir() and not (root / ".qa-11x.json").is_file():
        print("⚠️ SKIPPED [RoSGrid Docs Invariants]: Sin docs/ ni .qa-11x.json en el workspace.")
        return int(args.exit_skipped_code)

    errors = validate_rosgrid_docs(root)
    if errors:
        print(
            "❌ [RoSGrid Docs Invariants] Se detectaron violaciones documentales:",
            file=sys.stderr,
        )
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    counts = derive_live_code_counts(root)
    print(
        "✔ [RoSGrid Docs Invariants] Enlaces docs/, .qa-11x.json, rutas Vue Router, "
        f"examples/ y conteos vivos verificados (CIS={counts.cis_directives}, "
        f"Alembic={counts.alembic_migrations}, MCP={counts.mcp_tools}, "
        f"Features={counts.tenant_features}, FleetMetrics={counts.fleet_metrics}, "
        f"Templates={counts.golden_templates})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
