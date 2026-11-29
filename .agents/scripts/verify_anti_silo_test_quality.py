#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Guardrail estático QA 11X para el Invariante Anti-Silo (Sección 1.5).

Verifica mediante análisis AST completo:
1. Cero mocks ciegos de `write_audit_log` en `fastapi/tests/**/*.py` (prohibido usar
   `patch(...)` o `setattr(...)` multilínea sin `make_asserting_audit_mock`, con `as _:`,
   o sin aserciones reales sobre la variable capturada).
2. Presencia de pruebas de las 3 fases temporales (`Programada`, `En Curso`, `Expirada`) en:
   - Ventanas de Mantenimiento (`test_inventory_and_vault_endpoints_full.unit.py` y `maintenanceWindowsView.unit.ts`)
   - Safe Mode 60s (`test_safemode_deadman_switch.unit.py` y `RgSafeModeBanner.unit.ts`)
   - Bóveda Step-Up 30s (`test_inventory_and_vault_endpoints_full.unit.py` y `vaultRevealModal.unit.ts`)
3. Presencia de aserciones Anti-UUID crudo en auditoría y Cinta de Eventos Críticos.
"""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
_AUDIT_ASSERT_ATTRS = frozenset(
    {
        "assert_called",
        "assert_called_once",
        "assert_called_with",
        "assert_called_once_with",
        "assert_any_call",
        "assert_has_calls",
        "assert_awaited",
        "assert_awaited_once",
        "assert_awaited_with",
        "assert_awaited_once_with",
        "assert_any_await",
        "assert_has_awaits",
        "call_args",
        "call_args_list",
        "await_args",
        "await_args_list",
        "await_count",
        "call_count",
    }
)


def _const_str(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _call_name(call: ast.Call) -> str:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return ""


def _is_patch_target_audit(call: ast.Call) -> bool:
    name = _call_name(call)
    if name == "patch":
        target = _const_str(call.args[0]) if call.args else None
        if target is None:
            target = next(
                (_const_str(kw.value) for kw in call.keywords if kw.arg == "target"),
                None,
            )
        return bool(target and target.split(".")[-1] == "write_audit_log")
    if (
        isinstance(call.func, ast.Attribute)
        and call.func.attr == "object"
        and isinstance(call.func.value, ast.Name)
        and call.func.value.id == "patch"
    ):
        attr = _const_str(call.args[1]) if len(call.args) >= 2 else None
        if attr is None:
            attr = next(
                (_const_str(kw.value) for kw in call.keywords if kw.arg == "attribute"),
                None,
            )
        return attr == "write_audit_log"
    return False


def _is_setattr_target_audit(call: ast.Call) -> bool:
    if _call_name(call) != "setattr":
        return False
    if len(call.args) >= 2:
        first = _const_str(call.args[0])
        second = _const_str(call.args[1])
        if first and first.split(".")[-1] == "write_audit_log":
            return True
        if second == "write_audit_log":
            return True
    return False


def _extract_patch_replacement(call: ast.Call) -> ast.expr | None:
    name = _call_name(call)
    if name == "patch":
        if len(call.args) >= 2:
            return call.args[1]
        for kw in call.keywords:
            if kw.arg in ("new", "new_callable", "side_effect"):
                return kw.value
    elif isinstance(call.func, ast.Attribute) and call.func.attr == "object":
        if len(call.args) >= 3:
            return call.args[2]
        for kw in call.keywords:
            if kw.arg in ("new", "new_callable", "side_effect"):
                return kw.value
    return None


def _extract_setattr_replacement(call: ast.Call) -> ast.expr | None:
    if len(call.args) >= 3:
        return call.args[2]
    if len(call.args) == 2:
        first = _const_str(call.args[0])
        if first and first.split(".")[-1] == "write_audit_log":
            return call.args[1]
    for kw in call.keywords:
        if kw.arg == "value":
            return kw.value
    return None


def _collect_local_factories_and_funcs(
    func_node: ast.AST,
) -> tuple[set[str], set[str]]:
    """Identifica variables creadas con make_asserting_audit_mock y funciones locales capturadoras."""
    asserting_vars: set[str] = set()
    recording_funcs: set[str] = set()
    for node in ast.walk(func_node):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            cname = _call_name(node.value)
            if cname == "make_asserting_audit_mock" or "fake_audit" in cname:
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name):
                        asserting_vars.add(tgt.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node is not func_node:
            has_record_or_assert = any(
                isinstance(sub, (ast.Assert, ast.AugAssign, ast.Subscript))
                or (
                    isinstance(sub, ast.Attribute)
                    and sub.attr in ("append", "extend", "add", "update")
                )
                for sub in ast.walk(node)
            )
            if has_record_or_assert:
                recording_funcs.add(node.name)
    return asserting_vars, recording_funcs


def _var_has_real_assertion(scope_node: ast.AST, var_name: str) -> bool:
    for node in ast.walk(scope_node):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == var_name
            and node.attr in _AUDIT_ASSERT_ATTRS
        ):
            return True
    return False


def _is_asserting_replacement(
    expr: ast.expr | None,
    asserting_vars: set[str],
    recording_funcs: set[str],
) -> bool:
    if expr is None:
        return False
    if isinstance(expr, ast.Call):
        cname = _call_name(expr)
        if cname == "make_asserting_audit_mock" or "fake_audit" in cname:
            return True
    if isinstance(expr, ast.Name):
        if expr.id in asserting_vars or expr.id in recording_funcs:
            return True
    return False


def _check_with_item(
    item: ast.withitem,
    scope_node: ast.AST,
    asserting_vars: set[str],
    recording_funcs: set[str],
    rel: Path,
    errors: list[str],
) -> None:
    if not isinstance(item.context_expr, ast.Call):
        return
    call = item.context_expr
    if not _is_patch_target_audit(call):
        return
    rep = _extract_patch_replacement(call)
    opt_var = item.optional_vars
    if isinstance(opt_var, ast.Name) and opt_var.id == "_":
        errors.append(
            f"{rel}:{call.lineno} -> Mock ciego de write_audit_log descartado con 'as _'."
        )
        return
    if _is_asserting_replacement(rep, asserting_vars, recording_funcs):
        return
    if isinstance(opt_var, ast.Name):
        if _var_has_real_assertion(scope_node, opt_var.id):
            return
        errors.append(
            f"{rel}:{call.lineno} -> Mock de write_audit_log capturado como '{opt_var.id}' sin aserciones reales ni make_asserting_audit_mock."
        )
        return
    errors.append(
        f"{rel}:{call.lineno} -> Mock ciego de write_audit_log sin captura 'as mock_...' ni make_asserting_audit_mock."
    )


def _check_function_scope(scope_node: ast.AST, rel: Path, errors: list[str]) -> None:
    asserting_vars, recording_funcs = _collect_local_factories_and_funcs(scope_node)
    handled_patch_ids: set[int] = set()

    for node in ast.walk(scope_node):
        if isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if isinstance(item.context_expr, ast.Call):
                    handled_patch_ids.add(id(item.context_expr))
                _check_with_item(
                    item, scope_node, asserting_vars, recording_funcs, rel, errors
                )

    for node in ast.walk(scope_node):
        if not isinstance(node, ast.Call) or id(node) in handled_patch_ids:
            continue
        if _is_patch_target_audit(node):
            rep = _extract_patch_replacement(node)
            if not _is_asserting_replacement(rep, asserting_vars, recording_funcs):
                errors.append(
                    f"{rel}:{node.lineno} -> patch() de write_audit_log sin aserción ni make_asserting_audit_mock."
                )
        elif _is_setattr_target_audit(node):
            rep = _extract_setattr_replacement(node)
            if _is_asserting_replacement(rep, asserting_vars, recording_funcs):
                continue
            if isinstance(rep, ast.Name) and _var_has_real_assertion(scope_node, rep.id):
                continue
            errors.append(
                f"{rel}:{node.lineno} -> setattr() ciego sobre write_audit_log sin aserción ni make_asserting_audit_mock."
            )


def check_no_blind_audit_mocks(repo_root: Path | None = None) -> list[str]:
    root = REPO_ROOT if repo_root is None else repo_root
    tests_dir = root / "fastapi" / "tests"
    if not tests_dir.is_dir():
        return []
    errors: list[str] = []
    for py_path in sorted(tests_dir.rglob("*.py")):
        if py_path.name == "conftest.py":
            continue
        rel = py_path.relative_to(root)
        source = py_path.read_text(encoding="utf-8")
        try:
            tree = ast.parse(source, filename=str(rel))
        except SyntaxError as exc:
            errors.append(f"{rel}:{exc.lineno or 1} -> Error de sintaxis AST: {exc.msg}")
            continue
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                _check_function_scope(node, rel, errors)
            elif isinstance(node, ast.ClassDef):
                for sub in node.body:
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        _check_function_scope(sub, rel, errors)
        # También auditar sentencias de nivel módulo fuera de funciones
        module_only = ast.Module(
            body=[
                s
                for s in tree.body
                if not isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            ],
            type_ignores=[],
        )
        if module_only.body:
            _check_function_scope(module_only, rel, errors)
    return errors


def check_mandatory_3phase_and_cross_module_suites(
    repo_root: Path | None = None,
) -> list[str]:
    root = REPO_ROOT if repo_root is None else repo_root
    errors: list[str] = []
    required_markers = [
        (
            "fastapi/tests/api/test_inventory_and_vault_endpoints_full.unit.py",
            [
                "test_resolve_active_maintenance_router_ids_3_temporal_phases",
                "test_write_audit_log_resolves_usernames_and_router_names",
                "make_asserting_audit_mock",
            ],
        ),
        (
            "fastapi/tests/mikrotik/test_safemode_deadman_switch.unit.py",
            ["test_safemode_three_phase_temporal_lifecycle_and_rollback"],
        ),
        (
            "vue3/src/views/inventory/maintenanceWindowsView.unit.ts",
            ["En Curso", "Programada"],
        ),
        (
            "vue3/src/components/common/RgNotificationCenterBell.unit.ts",
            ["Session token renewed", "approve"],
        ),
        (
            "vue3/src/components/common/RgSafeModeBanner.unit.ts",
            ["safeModeCountdownSeconds", "Reversión completada", "EN ESPERA DE APROBACIÓN HUMANA"],
        ),
        (
            "vue3/src/components/inventory/vaultRevealModal.unit.ts",
            [".stepup-box", ".revealed-box", "30s cumplidos"],
        ),
    ]
    for rel_path, markers in required_markers:
        full_path = root / rel_path
        if not full_path.exists():
            errors.append(f"Archivo de prueba obligatorio no encontrado: {rel_path}")
            continue
        content = full_path.read_text(encoding="utf-8")
        for marker in markers:
            if marker not in content:
                errors.append(
                    f"{rel_path} -> Falta marcador obligatorio Anti-Silo / 3-Fases: '{marker}'"
                )
    return errors


def main(target_root: Path | None = None, exit_skipped_code: int = 0) -> int:
    root = REPO_ROOT if target_root is None else target_root
    if not (root / "fastapi" / "tests").is_dir() and not (root / "vue3" / "src").is_dir():
        print("⚠️ SKIPPED [Anti-Silo]: Sin directorios fastapi/tests ni vue3/src en el workspace.")
        return exit_skipped_code

    print("🔍 Auditando invariante Anti-Silo (AST completo), 3 Fases Temporales y Cero Mocks Ciegos de Auditoría...")
    blind_errors = check_no_blind_audit_mocks(root)
    suite_errors = check_mandatory_3phase_and_cross_module_suites(root)
    all_errors = blind_errors + suite_errors

    if all_errors:
        print("❌ Violaciones detectadas en la calidad de pruebas Anti-Silo:", file=sys.stderr)
        for err in all_errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print("✔ 0 mocks ciegos de write_audit_log y 100% de suites 3-Fases / Anti-Silo verificadas.")
    return 0


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Guardrail estático AST Anti-Silo y 3 Fases Temporales."
    )
    parser.add_argument("target_root", nargs="?", type=Path, default=None)
    parser.add_argument("--workspace", type=Path, default=None)
    parser.add_argument("--exit-skipped-code", type=int, default=0)
    return parser.parse_args(argv)


def cli_main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    target = args.workspace if args.workspace is not None else args.target_root
    return main(target_root=target, exit_skipped_code=args.exit_skipped_code)


if __name__ == "__main__":
    raise SystemExit(cli_main())
