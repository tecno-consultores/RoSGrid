# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Pruebas unitarias de gobernanza para los validadores en ``.agents/scripts/``."""

from __future__ import annotations

import gc
import importlib.util
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest


def _resolve_repo_root() -> Path:
    candidates = [
        Path(__file__).resolve().parents[3],
        Path("/workspace"),
    ]
    for candidate in candidates:
        if (candidate / ".agents" / "scripts").is_dir():
            return candidate
    raise RuntimeError("No se pudo localizar .agents/scripts/ para las pruebas de gobernanza.")


REPO_ROOT: Path = _resolve_repo_root()
SCRIPTS_DIR: Path = REPO_ROOT / ".agents" / "scripts"
_MODULE_CACHE: dict[str, ModuleType] = {}


def _load_script_module(module_name: str) -> ModuleType:
    if module_name in _MODULE_CACHE:
        return _MODULE_CACHE[module_name]
    scripts_str = str(SCRIPTS_DIR)
    if scripts_str not in sys.path:
        sys.path.insert(0, scripts_str)
    file_path = SCRIPTS_DIR / f"{module_name}.py"
    spec = importlib.util.spec_from_file_location(module_name, file_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"No se pudo cargar el módulo {file_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    _MODULE_CACHE[module_name] = module
    return module


@pytest.fixture(scope="module", autouse=True)
def _release_governance_module_cache() -> Iterator[None]:
    yield
    for mod_name in list(_MODULE_CACHE):
        sys.modules.pop(mod_name, None)
    _MODULE_CACHE.clear()
    gc.collect()


def _write_text(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _build_minimal_alembic_workspace(
    root: Path,
    *,
    model_code: str,
    migration_files: dict[str, str],
) -> None:
    _write_text(root / "fastapi" / "src" / "models" / "__init__.py", "")
    _write_text(root / "fastapi" / "src" / "models" / "core.py", model_code)
    versions_dir = root / "fastapi" / "migrations" / "versions"
    versions_dir.mkdir(parents=True, exist_ok=True)
    for filename, code in migration_files.items():
        _write_text(versions_dir / filename, code)


def test_alembic_parity_detects_dropped_column_still_in_orm_spec94(tmp_path: Path) -> None:
    mod = _load_script_module("verify_alembic_orm_parity")
    model_code = (
        "from sqlalchemy.orm import Mapped, mapped_column\n"
        "class Device:\n"
        "    __tablename__ = 'devices'\n"
        "    id: Mapped[int] = mapped_column(primary_key=True)\n"
        "    legacy_pin: Mapped[str | None] = mapped_column()\n"
    )
    mig_0001 = (
        "from alembic import op\n"
        "import sqlalchemy as sa\n"
        "revision = '0001_init'\n"
        "down_revision = None\n"
        "def upgrade():\n"
        "    op.create_table('devices', sa.Column('id', sa.Integer()), sa.Column('legacy_pin', sa.String()))\n"
    )
    mig_0002 = (
        "from alembic import op\n"
        "revision = '0002_drop_pin'\n"
        "down_revision = '0001_init'\n"
        "def upgrade():\n"
        "    op.drop_column('devices', 'legacy_pin')\n"
    )
    _build_minimal_alembic_workspace(
        tmp_path,
        model_code=model_code,
        migration_files={"0001_init.py": mig_0001, "0002_drop_pin.py": mig_0002},
    )

    dropped = mod.verify_dropped_columns_not_in_orm(tmp_path)
    assert dropped == [("devices", "legacy_pin")]
    assert mod.main(tmp_path, exit_skipped_code=1) == 1


def test_alembic_parity_detects_unmigrated_column_and_sql_alter_table(tmp_path: Path) -> None:
    mod = _load_script_module("verify_alembic_orm_parity")
    model_code = (
        "from sqlalchemy.orm import Mapped, mapped_column\n"
        "class Device:\n"
        "    __tablename__ = 'devices'\n"
        "    id: Mapped[int] = mapped_column(primary_key=True)\n"
        "    phantom_col: Mapped[str] = mapped_column()\n"
    )
    mig_0001 = (
        "from alembic import op\n"
        "import sqlalchemy as sa\n"
        "revision = '0001_init'\n"
        "down_revision = None\n"
        "def upgrade():\n"
        "    op.create_table('devices', sa.Column('id', sa.Integer()), sa.Column('old_col', sa.String()))\n"
        "    op.execute('ALTER TABLE devices ADD COLUMN added_via_sql VARCHAR(32)')\n"
        "    op.execute('ALTER TABLE devices DROP COLUMN old_col')\n"
    )
    _build_minimal_alembic_workspace(
        tmp_path,
        model_code=model_code,
        migration_files={"0001_init.py": mig_0001},
    )

    assert mod.main(tmp_path, exit_skipped_code=1) == 1

    # Ahora agregamos phantom_col vía SQL y verificamos que pasa limpio.
    _write_text(
        tmp_path / "fastapi" / "migrations" / "versions" / "0002_add_phantom.py",
        (
            "from alembic import op\n"
            "revision = '0002_add_phantom'\n"
            "down_revision = '0001_init'\n"
            "def upgrade():\n"
            "    op.execute('ALTER TABLE devices ADD COLUMN phantom_col TEXT')\n"
        ),
    )
    assert mod.main(tmp_path, exit_skipped_code=1) == 0


def test_alembic_parity_fails_on_syntax_error_and_handles_exit_skipped(tmp_path: Path) -> None:
    mod = _load_script_module("verify_alembic_orm_parity")
    assert mod.cli_main(["--workspace", str(tmp_path), "--exit-skipped-code", "1"]) == 1

    _build_minimal_alembic_workspace(
        tmp_path,
        model_code="class Item:\n    __tablename__ = 'items'\n    id: int = 1\n",
        migration_files={"0001_broken.py": "def upgrade(:\n    pass\n"},
    )
    with pytest.raises(ValueError, match="Error de sintaxis"):
        mod.get_migrated_tables(tmp_path / "fastapi" / "migrations" / "versions")
    assert mod.main(tmp_path, exit_skipped_code=1) == 1


def test_alembic_parity_passes_on_real_repository() -> None:
    mod = _load_script_module("verify_alembic_orm_parity")
    assert mod.verify_dropped_columns_not_in_orm(REPO_ROOT) == []
    assert mod.main(REPO_ROOT, exit_skipped_code=1) == 0


def test_orphan_endpoints_ignores_unit_tests_and_detects_fetch_beacon_ws(tmp_path: Path) -> None:
    mod = _load_script_module("verify_no_orphan_api_endpoints")
    _write_text(
        tmp_path / "fastapi" / "src" / "main.py",
        "from fastapi import FastAPI\napp = FastAPI()\n# Instrumentator\n",
    )
    _write_text(
        tmp_path / "fastapi" / "src" / "api" / "v1" / "routers.py",
        (
            "from fastapi import APIRouter\n"
            "router = APIRouter(prefix='/routers')\n"
            "@router.get('')\n"
            "async def list_routers(): return []\n"
            "@router.get('/template-csv')\n"
            "async def download_template(): return ''\n"
            "@router.post('/beacon')\n"
            "async def send_beacon(): return {}\n"
            "@router.websocket('/stream')\n"
            "async def ws_stream(): pass\n"
        ),
    )
    _write_text(
        tmp_path / "vue3" / "src" / "views" / "RoutersView.vue",
        (
            "<script setup lang='ts'>\n"
            "await fetch('/api/v1/routers')\n"
            "const tpl = resolveUrl('/api/v1/routers/template-csv')\n"
            "navigator.sendBeacon('/api/v1/routers/beacon', '{}')\n"
            "const ws = new WebSocket('ws://localhost/api/v1/routers/stream')\n"
            "</script>\n"
        ),
    )
    # Un *.unit.ts con llamada inventada NO debe contar ni producir 404 falso.
    _write_text(
        tmp_path / "vue3" / "src" / "views" / "RoutersView.unit.ts",
        "http.get('/api/v1/nonexistent-only-in-unit-test')\n",
    )

    assert mod.main(tmp_path, exit_skipped_code=1) == 0


def test_orphan_endpoints_detects_orphan_backend_404_and_syntax_error(tmp_path: Path) -> None:
    mod = _load_script_module("verify_no_orphan_api_endpoints")
    assert mod.cli_main(["--workspace", str(tmp_path), "--exit-skipped-code", "1"]) == 1

    _write_text(
        tmp_path / "fastapi" / "src" / "api" / "v1" / "items.py",
        (
            "from fastapi import APIRouter\n"
            "router = APIRouter(prefix='/items')\n"
            "@router.get('/live')\n"
            "async def live(): return []\n"
            "@router.get('/orphan-endpoint')\n"
            "async def orphan(): return []\n"
        ),
    )
    _write_text(
        tmp_path / "vue3" / "src" / "services" / "items.ts",
        "http.get('/api/v1/items/live')\nfetch('/api/v1/does-not-exist')\n",
    )
    assert mod.main(tmp_path, exit_skipped_code=1) == 1

    _write_text(
        tmp_path / "fastapi" / "src" / "api" / "v1" / "broken.py",
        "def broken(:\n    pass\n",
    )
    with pytest.raises(ValueError, match="Error de sintaxis AST"):
        mod.extract_backend_routes(str(tmp_path))
    assert mod.main(tmp_path, exit_skipped_code=1) == 1


def test_orphan_endpoints_passes_on_real_repository_without_global_bypass() -> None:
    mod = _load_script_module("verify_no_orphan_api_endpoints")
    script_text = (SCRIPTS_DIR / "verify_no_orphan_api_endpoints.py").read_text(encoding="utf-8")
    assert '"webfig_layer2"' not in script_text
    assert mod.main(REPO_ROOT, exit_skipped_code=1) == 0


def test_anti_silo_ast_catches_multiline_patch_and_discarded_target(tmp_path: Path) -> None:
    mod = _load_script_module("verify_anti_silo_test_quality")
    _write_text(
        tmp_path / "fastapi" / "tests" / "test_blind_multiline.unit.py",
        (
            "from unittest.mock import patch\n\n"
            "def test_blind():\n"
            "    with (\n"
            "        patch(\n"
            "            'src.core.audit.write_audit_log',\n"
            "        ) as _,\n"
            "    ):\n"
            "        assert True\n"
        ),
    )
    violations = mod.check_no_blind_audit_mocks(tmp_path)
    assert len(violations) == 1
    assert "test_blind_multiline.unit.py" in violations[0]


def test_anti_silo_ast_distinguishes_unasserted_var_vs_real_assertions(tmp_path: Path) -> None:
    mod = _load_script_module("verify_anti_silo_test_quality")
    _write_text(
        tmp_path / "fastapi" / "tests" / "test_unasserted.unit.py",
        (
            "from unittest.mock import patch\n\n"
            "def test_no_assert():\n"
            "    with patch('src.core.audit.write_audit_log') as mock_audit:\n"
            "        _ = mock_audit\n"
            "        assert 1 == 1\n"
        ),
    )
    assert len(mod.check_no_blind_audit_mocks(tmp_path)) == 1

    _write_text(
        tmp_path / "fastapi" / "tests" / "test_unasserted.unit.py",
        (
            "from unittest.mock import patch\n\n"
            "def test_with_assert():\n"
            "    with patch('src.core.audit.write_audit_log') as mock_audit:\n"
            "        mock_audit.assert_called_once()\n"
        ),
    )
    assert mod.check_no_blind_audit_mocks(tmp_path) == []


def test_anti_silo_checks_safemode_vault_markers_and_passes_real_repo(tmp_path: Path) -> None:
    mod = _load_script_module("verify_anti_silo_test_quality")
    missing_errs = mod.check_mandatory_3phase_and_cross_module_suites(tmp_path)
    joined_missing = "\n".join(missing_errs)
    assert "RgSafeModeBanner.unit.ts" in joined_missing
    assert "vaultRevealModal.unit.ts" in joined_missing
    assert mod.main(REPO_ROOT, exit_skipped_code=1) == 0


def _build_valid_rosgrid_docs_fixture(root: Path) -> None:
    calm_path = _write_text(root / "architecture" / "rosgrid.calm.json", "{}\n")
    assert calm_path.exists()
    qa_cfg = {
        "architecture": {"architecture/rosgrid.calm.json": "enabled"},
        "governanceDocs": {"docs/MANUAL_USUARIO_Y_OPERADOR_NOC.md": "enabled"},
    }
    _write_text(root / ".qa-11x.json", json.dumps(qa_cfg))
    _write_text(root / "docs" / "OTHER.md", "# Other\n")
    _write_text(
        root / "docs" / "MANUAL_USUARIO_Y_OPERADOR_NOC.md",
        (
            "# Manual\n\n"
            "Sitio: [https://rosgrid.net](https://rosgrid.net).\n"
            "Ver [otra guía](./OTHER.md).\n"
            "Ruta UI `/inventario` y `/routers/1/webfig`.\n"
            "36 directivas CIS, 22 migraciones Alembic, 23 herramientas MCP, "
            "27 feature flags, 9 métricas Prometheus de flota y 17 plantillas Golden Config.\n"
        ),
    )
    _write_text(
        root / "vue3" / "src" / "router" / "index.ts",
        (
            "const routes = [\n"
            "  { path: '/inventario', name: 'inv' },\n"
            "  { path: '/routers/:id/webfig', name: 'webfig' },\n"
            "]\n"
            "export const router = {}\n"
        ),
    )
    _write_text(
        root / "fastapi" / "src" / "services" / "compliance" / "cis_catalog.py",
        "\n".join(f'CISDirective(code="CIS-{i}")' for i in range(36)),
    )
    for idx in range(22):
        _write_text(root / "fastapi" / "migrations" / "versions" / f"{idx:04d}_m.py", "pass\n")
    _write_text(
        root / "fastapi" / "src" / "services" / "mcp_tools" / "catalog.py",
        "MCP_TOOLS_CATALOG = [" + ", ".join(f'{{"name": "t{i}"}}' for i in range(23)) + "]\n",
    )
    _write_text(
        root / "fastapi" / "src" / "schemas" / "tenants.py",
        (
            'TENANT_FEATURE_DEFAULTS = {\n    "cpu_warning_threshold_pct": 85,\n'
            + "".join(f'    "f{i}": True,\n' for i in range(26))
            + "}\n"
        ),
    )
    _write_text(
        root / "fastapi" / "src" / "api" / "v1" / "fleet_metrics.py",
        "METRIC_HEADERS = {\n" + "".join(f'    "m{i}": "# TYPE rosgrid_m{i} gauge",\n' for i in range(9)) + "}\n",
    )
    _write_text(
        root / "fastapi" / "src" / "api" / "v1" / "bulk_and_updates.py",
        "_DEFAULT_STARTER_TEMPLATES = [\n" + "".join(f'    {{"slug": "s{i}"}},\n' for i in range(17)) + "]\n",
    )
    _write_text(root / "vue3" / "stryker.conf.json", '{"thresholds": {"break": 80}}\n')
    deps = '["sqlalchemy", "asyncpg", "alembic", "redis", "cryptography", "argon2-cffi", "pyotp", "pyjwt"]'
    pyp_sample = f"[project]\ndependencies = {deps}\n"
    _write_text(root / "fastapi" / "pyproject.toml", pyp_sample)
    grafana_payload = json.dumps({"metrics": [f"rosgrid_m{i}" for i in range(9)]})
    for rel, content in (
        ("docs/examples/vue3/stryker.conf.json.example", '{"thresholds": {"break": 80}}\n'),
        ("docs/examples/vue3/Makefile.example", "qa-unit:\n\techo ok\n"),
        ("docs/examples/vue3/docker-compose.qa.yml", "services: {}\n"),
        ("docs/examples/fastapi/pyproject.toml.example", pyp_sample),
        ("docs/examples/fastapi/Makefile.example", "qa-unit:\n\techo ok\n"),
        ("docs/examples/fastapi/docker-compose.qa.yml", "services: {}\n"),
        (
            "docs/examples/prometheus/rosgrid-alerts.rules.yml",
            "alert: MikrotikHighCpuLoad\nexpr: rosgrid_router_cpu_percent >= 85\n",
        ),
        ("docs/examples/grafana/rosgrid_mikrotik_fleet_dashboard.json", grafana_payload),
    ):
        _write_text(root / rel, content)


def test_rosgrid_docs_invariants_validates_all_five_axes(tmp_path: Path) -> None:
    mod = _load_script_module("verify_rosgrid_docs_invariants")
    _build_valid_rosgrid_docs_fixture(tmp_path)
    assert mod.validate_rosgrid_docs(tmp_path) == []

    # 1. Enlace interno roto
    _write_text(tmp_path / "docs" / "MANUAL_USUARIO_Y_OPERADOR_NOC.md", "Ver [rota](./NO_EXISTE.md).\n")
    assert any("enlace roto" in err for err in mod.check_docs_internal_links(tmp_path))

    # 2. Ruta inexistente en .qa-11x.json
    _write_text(
        tmp_path / ".qa-11x.json",
        json.dumps({"architecture": {"architecture/missing.calm.json": "enabled"}}),
    )
    assert any("architecture/missing.calm.json" in err for err in mod.check_qa_11x_config_paths(tmp_path))

    # 3. Conteo obsoleto
    _write_text(tmp_path / "docs" / "MANUAL_USUARIO_Y_OPERADOR_NOC.md", "Contiene 28 directivas CIS.\n")
    assert any("cita 28 directivas CIS" in err for err in mod.check_live_counts_in_docs(tmp_path))

    # 4. Ruta Vue Router inválida en manual
    _write_text(tmp_path / "docs" / "MANUAL_USUARIO_Y_OPERADOR_NOC.md", "Ir a `/wallboard`.\n")
    assert any("/wallboard" in err for err in mod.check_manual_vue_routes(tmp_path))

    # 5. Desincronía en docs/examples/
    _write_text(
        tmp_path / "docs" / "examples" / "vue3" / "stryker.conf.json.example",
        '{"thresholds": {"break": 50}}\n',
    )
    assert any("[Examples Sync]" in err and "break=50" in err for err in mod.check_docs_examples_sync(tmp_path))


def test_rosgrid_docs_invariants_live_counts_and_qa11x_on_real_repo() -> None:
    mod = _load_script_module("verify_rosgrid_docs_invariants")
    counts = mod.derive_live_code_counts(REPO_ROOT)
    assert counts.cis_directives == 36
    assert counts.alembic_migrations == 22
    assert counts.mcp_tools == 36
    assert counts.tenant_features == 27
    assert counts.fleet_metrics == 9
    assert counts.golden_templates == 17
    assert mod.check_qa_11x_config_paths(REPO_ROOT) == []


def test_roadmap_consistency_fails_on_missing_active_task_and_empty_table(tmp_path: Path) -> None:
    mod = _load_script_module("verify_roadmap_consistency")
    roadmap = _write_text(tmp_path / "ROADMAP.md", "# Roadmap sin tabla de hitos\n")
    assert mod.validate_roadmap_consistency(roadmap) != []

    active_missing = tmp_path / ".agents" / "ACTIVE_TASK.md"
    assert mod.validate_active_task(active_missing) != []

    roadmap_ok = _write_text(
        tmp_path / "ROADMAP.md",
        (
            "| Hito | Nombre | Spec | Estado | Progreso |\n"
            "| --- | --- | --- | --- | --- |\n"
            "| **Hito 1** | Base | Spec 01 | ✅ Completado | 100% |\n\n"
            "## ✅ Hito 1: Base\n"
            "- [x] Tarea completada\n"
        ),
    )
    active_ok = _write_text(
        tmp_path / ".agents" / "ACTIVE_TASK.md",
        "**Fecha:** 2026-11-28 | **Tarea:** `T-01` | **Estado:** CERTIFIED_CLEAN\n- [x] T-01: Completada\n",
    )
    assert mod.validate_roadmap_consistency(roadmap_ok) == []
    assert mod.validate_active_task(active_ok) == []


def test_roadmap_consistency_clean_ci_checkout_with_gitignored_active_task(tmp_path: Path) -> None:
    mod = _load_script_module("verify_roadmap_consistency")
    _write_text(
        tmp_path / "ROADMAP.md",
        (
            "| Hito | Nombre | Spec | Estado | Progreso |\n"
            "| --- | --- | --- | --- | --- |\n"
            "| **Hito 1** | Base | Spec 01 | ✅ Completado | 100% |\n\n"
            "## ✅ Hito 1: Base\n"
            "- [x] Tarea completada\n"
        ),
    )

    # 1. Sin .gitignore y sin .agents/ACTIVE_TASK.md sigue siendo error obligatorio.
    assert mod.is_active_task_gitignored(tmp_path) is False
    assert mod.main(["--workspace", str(tmp_path)]) == 1

    # 2. En checkout limpio con .gitignore excluyendo .agents/ACTIVE_TASK.md, audita la plantilla .example.
    _write_text(tmp_path / ".gitignore", "# Ephemeral\n.agents/ACTIVE_TASK.md\n")
    example_path = _write_text(
        tmp_path / ".agents" / "ACTIVE_TASK.md.example",
        "**Fecha:** 2026-12-03 | **Tarea:** `TASK-11X` | **Estado:** IN_PROGRESS\n- [x] F0\n",
    )
    assert mod.is_active_task_gitignored(tmp_path) is True
    assert mod.main(["--workspace", str(tmp_path)]) == 0

    # 3. Si la plantilla .example está corrupta (sin **Estado:**), falla.
    _write_text(example_path, "# Plantilla sin estado\n- [x] F0\n")
    assert mod.main(["--workspace", str(tmp_path)]) == 1

    # 4. Restaurando .example válido, si .agents/ACTIVE_TASK.md existe localmente e incoherente, falla.
    _write_text(
        example_path,
        "**Fecha:** 2026-12-03 | **Tarea:** `TASK-11X` | **Estado:** IN_PROGRESS\n- [x] F0\n",
    )
    local_active = _write_text(
        tmp_path / ".agents" / "ACTIVE_TASK.md",
        "**Fecha:** 2026-12-03 | **Tarea:** `T-01` | **Estado:** CERTIFIED_CLEAN\n- [ ] Pendiente\n",
    )
    assert mod.main(["--workspace", str(tmp_path)]) == 1

    # 5. Si .gitignore revierte la exclusión con !.agents/ACTIVE_TASK.md y el archivo falta, falla.
    local_active.unlink()
    _write_text(
        tmp_path / ".gitignore",
        ".agents/ACTIVE_TASK.md\n!.agents/ACTIVE_TASK.md\n",
    )
    assert mod.is_active_task_gitignored(tmp_path) is False
    assert mod.main(["--workspace", str(tmp_path)]) == 1

    # 6. Repositorio real (tanto local con ACTIVE_TASK.md como checkout limpio CI).
    assert mod.main(["--workspace", str(REPO_ROOT)]) == 0


def test_zero_orphan_vue_requires_mount_and_real_assertion(tmp_path: Path) -> None:
    mod = _load_script_module("verify_zero_orphan_vue_components")
    comp = _write_text(tmp_path / "vue3" / "src" / "components" / "Widget.vue", "<template><div/></template>\n")
    assert comp.exists()

    # Solo expect(), sin mount/shallowMount
    unit = _write_text(
        tmp_path / "vue3" / "src" / "components" / "Widget.unit.ts",
        "expect(true).toBe(true)\n",
    )
    assert mod.main(tmp_path, exit_skipped_code=1) == 1

    # Solo mount(), sin aserción real
    _write_text(unit, "import { mount } from '@vue/test-utils'\nmount(Widget)\n")
    assert mod.main(tmp_path, exit_skipped_code=1) == 1

    # Ambos presentes
    _write_text(
        unit,
        "import { mount } from '@vue/test-utils'\nconst w = mount(Widget)\nexpect(w.exists()).toBe(true)\n",
    )
    assert mod.main(tmp_path, exit_skipped_code=1) == 0

    script_src = (SCRIPTS_DIR / "verify_zero_orphan_vue_components.py").read_text(encoding="utf-8")
    assert "domain_rosgrid_rules.md:250" not in script_src
    assert mod.main(REPO_ROOT, exit_skipped_code=1) == 0


def test_lint_workflows_catches_secret_example_unpinned_docker_and_makefile_pwd(tmp_path: Path) -> None:
    pytest.importorskip("yaml")
    mod = _load_script_module("lint_workflows")

    wf_dir = tmp_path / ".github" / "workflows"
    _write_text(
        wf_dir / "ci.yml",
        (
            "name: CI\n"
            "on: [push]\n"
            "permissions:\n"
            "  contents: read\n"
            "jobs:\n"
            "  build:\n"
            "    runs-on: ubuntu-latest\n"
            "    timeout-minutes: 10\n"
            "    steps:\n"
            "      - uses: docker://alpine:3.21\n"
            "      - env:\n"
            "          API_SECRET: test_example_secret_123\n"
            "        run: echo ok\n"
        ),
    )
    _write_text(tmp_path / "Makefile", "test:\n\tdocker run -v $(PWD):/app alpine echo ok\n")

    rc, errs, _, _ = mod.lint_workflows_workspace(tmp_path)
    assert rc == 1
    joined = "\n".join(errs)
    assert "digest @sha256" in joined
    assert "posible secreto en texto plano" in joined
    assert "$(PWD)" in joined
    assert "--rm" in joined

    # Caso válido: placeholder exacto permitido, digest sha256 en docker://, Makefile con --rm y $(CURDIR).
    digest = "a" * 64
    _write_text(
        wf_dir / "ci.yml",
        (
            "name: CI\n"
            "on: [push]\n"
            "permissions:\n"
            "  contents: read\n"
            "jobs:\n"
            "  build:\n"
            "    runs-on: ubuntu-latest\n"
            "    timeout-minutes: 10\n"
            "    steps:\n"
            f"      - uses: docker://alpine@sha256:{digest}\n"
            "      - env:\n"
            "          API_SECRET: placeholder_value\n"
            "        run: echo ok\n"
        ),
    )
    _write_text(tmp_path / "Makefile", "test:\n\tdocker run --rm -v $(CURDIR):/app alpine echo ok\n")
    rc_ok, errs_ok, _, _ = mod.lint_workflows_workspace(tmp_path)
    assert rc_ok == 0
    assert errs_ok == []
    assert mod.main(["--workspace", str(REPO_ROOT), "--exit-skipped-code", "1"]) == 0


def test_lint_docs_gate_and_certify_script_strict_contracts() -> None:
    gate_mod = _load_script_module("lint_docs_gate")
    assert ".agents/scripts/verify_rosgrid_docs_invariants.py" in gate_mod._GOVERNANCE_SCRIPTS

    certify_text = (SCRIPTS_DIR / "certify_task_completion.sh").read_text(encoding="utf-8")
    assert "SKIP_ARGS=(--exit-skipped-code 1)" in certify_text
    assert 'if [ "${STRICT_MODE}" = true ]; then' in certify_text
    assert "el paso [8/10] no puede omitirse en modo estricto" in certify_text
    assert "run_py_in_docker .agents/scripts/verify_roadmap_consistency.py" not in certify_text
    assert "fastapi/migrations/|docker-compose.*\\.yml$|scripts/" in certify_text
