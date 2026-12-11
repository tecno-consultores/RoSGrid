#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
"""verify_spec_conformance.py — Validador determinista Spec <-> Código (QA-11X)."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from _common import build_git_command  # noqa: E402

DEFAULT_SPECS_DIR = "docs/specs/features"
CHECKPOINT_REL = Path(".agents") / ".cache" / "session_checkpoint.json"
QA_CONFIG_REL = Path(".qa-11x.json")

_REQ_DEF_RE = re.compile(r"^\s*[-*]\s+\*{0,2}(REQ-\d{3,})\*{0,2}\b(.*)$")
_MATRIX_ROW_RE = re.compile(
    r"^\|\s*`?(REQ-\d{3,})`?\s*\|([^|]+)\|([^|]+)\|([^|]+)\|([^|]+)\|([^|]*)\|"
)
_EARS_MODAL_RE = re.compile(
    r"\b(?:SHALL|DEBE|IF|THEN|SI|ENTONCES)\b", re.IGNORECASE
)
_UNWANTED_RE = re.compile(
    r"(?:\(`?Unwanted`?\)|\bIF\b.*\bTHEN\b|\bSI\b.*\bENTONCES\b)", re.IGNORECASE
)
_VAGUE_ADVERB_RE = re.compile(
    r"\b(?:fast|scalable|r[aá]pido|escalable|efficient|eficiente)\b"
    r"|\b(?:be|is|remain)\s+secure\b"
    r"|\b(?:ser|sea)\s+seguro\b",
    re.IGNORECASE,
)
_FILE_LINE_RE = re.compile(r"^([^:\s]+)(?::L?(\d+))?$")
_PROD_EXT_RE = re.compile(
    r"\.(?:py|ts|tsx|js|jsx|mjs|cjs|vue|svelte|php|go|rs|java|kt|cs|dart|sh)$",
    re.IGNORECASE,
)
_TEST_FILE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:^|/)(?:tests?|__tests__|e2e|fixtures)/", re.IGNORECASE),
    re.compile(r"\.(?:unit|spec|test|e2e)\.[a-z0-9]+$", re.IGNORECASE),
    re.compile(r"(?:^|/)test_[^/]+\.(?:py|php)$", re.IGNORECASE),
    re.compile(r"_test\.(?:py|go|dart|rs)$", re.IGNORECASE),
    re.compile(r"(?:Test|Tests)\.(?:php|cs|java|kt)$"),
    re.compile(r"\.(?:feature|bats)$", re.IGNORECASE),
)
_HIGH_RISK_PATH_RE = re.compile(
    r"(?:^|/)(?:routes?|routers?|controllers?|models?|migrations?|schemas?|api)/",
    re.IGNORECASE,
)

VALID_SPEC_STATUSES = frozenset({"DRAFT", "APPROVED", "SUPERSEDED"})
VALID_ORIGINS = frozenset({"FORWARD", "BACKFILL_AS_BUILT"})
VALID_ROW_STATUSES = frozenset(
    {"PENDING", "PASS", "PARTIAL", "MISSING", "DEVIATION", "RETIRED"}
)


@dataclass(frozen=True)
class SpecConfig:
    """Configuración relevante de .qa-11x.json para conformidad de specs."""

    specs_dir: str = DEFAULT_SPECS_DIR
    require_feature_specs: bool = False


@dataclass(frozen=True)
class MatrixRow:
    """Fila parseada de la Matriz de Conformidad REQ-NNN."""

    req_id: str
    priority: str
    status: str
    impl_ref: str
    test_ref: str
    notes: str


@dataclass(frozen=True)
class ConformanceReport:
    """Resultado estructurado de auditoría de conformidad de specs."""

    status: str  # PASSED | FAILED | SKIPPED
    specs_checked: tuple[str, ...]
    blockers: tuple[str, ...]
    warnings: tuple[str, ...]


def _is_safe_rel_segments(parts: list[str]) -> bool:
    return not any(p in ("", ".", "..") or ":" in p for p in parts)


def _normalize_safe_rel_dir(raw: Any) -> str:
    if not isinstance(raw, str):
        return DEFAULT_SPECS_DIR
    cleaned = raw.strip().replace("\\", "/")
    if cleaned.startswith("./"):
        cleaned = cleaned[2:]
    cleaned = cleaned.rstrip("/")
    invalid = (
        not cleaned
        or len(cleaned) > 180
        or cleaned.startswith("/")
        or "\x00" in cleaned
        or not _is_safe_rel_segments(cleaned.split("/"))
    )
    return DEFAULT_SPECS_DIR if invalid else cleaned


def load_spec_config(workspace: Path) -> SpecConfig:
    """Lee specsDir y requireFeatureSpecs desde .qa-11x.json con fallback seguro."""
    cfg_path = workspace / QA_CONFIG_REL
    if not cfg_path.is_file() or cfg_path.is_symlink():
        return SpecConfig()
    try:
        parsed = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return SpecConfig()
    if not isinstance(parsed, dict):
        return SpecConfig()
    return SpecConfig(
        specs_dir=_normalize_safe_rel_dir(parsed.get("specsDir")),
        require_feature_specs=parsed.get("requireFeatureSpecs") is True,
    )


def _walk_without_symlinks(workspace: Path, parts: list[str]) -> Path | None:
    cur = workspace
    for part in parts:
        cur = cur / part
        if cur.is_symlink():
            return None
    return cur


def _assert_safe_rel_file(
    workspace: Path, raw_rel: str
) -> tuple[Path | None, str | None]:
    clean = raw_rel.strip().strip("`").replace("\\", "/")
    if clean.startswith("./"):
        clean = clean[2:]
    parts = clean.split("/")
    if (
        not clean
        or clean.startswith("/")
        or "\x00" in clean
        or len(clean) > 256
        or not _is_safe_rel_segments(parts)
    ):
        return None, f"Ruta insegura o inválida (SEC-PATH-01): '{raw_rel}'."
    target = _walk_without_symlinks(workspace, parts)
    if target is None:
        return None, f"Symlink no permitido (SEC-PATH-01): '{clean}'."
    try:
        resolved = target.resolve()
        resolved.relative_to(workspace.resolve())
    except ValueError:
        return None, f"Ruta fuera del workspace (SEC-PATH-01): '{clean}'."
    return resolved, None


def _read_checkpoint_spec_path(workspace: Path) -> str | None:
    ckpt_path = workspace / CHECKPOINT_REL
    if not ckpt_path.is_file() or ckpt_path.is_symlink():
        return None
    try:
        data = json.loads(ckpt_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("status") != "IN_PROGRESS":
        return None
    raw_spec = data.get("spec_path")
    return raw_spec.strip() if isinstance(raw_spec, str) and raw_spec.strip() else None


def _extract_porcelain_entry(line: str) -> str:
    if len(line) < 4 or "D" in line[:2]:
        return ""
    raw = line[3:].strip()
    if " -> " in raw:
        raw = raw.split(" -> ", 1)[1].strip()
    return raw.strip('"').replace("\\", "/")


def _run_git_stdout(workspace: Path, *git_args: str) -> str | None:
    try:
        res = subprocess.run(
            build_git_command(workspace, *git_args),
            capture_output=True,
            text=True,
            shell=False,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return res.stdout if res.returncode == 0 else None


def _build_base_ref_candidates(base_ref: str | None) -> list[str]:
    candidates: list[str] = []
    if base_ref and base_ref.strip():
        candidates.append(base_ref.strip())
    gh_base = os.environ.get("GITHUB_BASE_REF", "").strip()
    if gh_base:
        candidates.append(f"origin/{gh_base}")
    candidates.append("HEAD~1")
    return candidates


def _collect_git_diff_files(workspace: Path, base_ref: str | None) -> list[str]:
    for ref in _build_base_ref_candidates(base_ref):
        if _run_git_stdout(workspace, "rev-parse", "--verify", ref) is None:
            continue
        diff_out = _run_git_stdout(
            workspace, "diff", "--name-only", "--diff-filter=ACMR", f"{ref}...HEAD"
        )
        if diff_out is None:
            continue
        items = (
            line.strip().strip('"').replace("\\", "/")
            for line in diff_out.splitlines()
        )
        return sorted({item for item in items if item})
    return []


def _collect_git_changed_files(
    workspace: Path, base_ref: str | None = None
) -> list[str]:
    status_out = _run_git_stdout(workspace, "status", "--porcelain=v1", "-uall")
    found: set[str] = set()
    if status_out is not None:
        found.update(
            item
            for line in status_out.splitlines()
            if (item := _extract_porcelain_entry(line))
        )
    if (base_ref and base_ref.strip()) or not found:
        found.update(_collect_git_diff_files(workspace, base_ref))
    return sorted(found)


def _is_prod_code_file(rel_path: str) -> bool:
    ignored = (".agents/", "docs/", "graphify-out/", "catalogs/", ".github/")
    if rel_path.startswith(ignored):
        return False
    return bool(_PROD_EXT_RE.search(rel_path)) and not any(
        pat.search(rel_path) for pat in _TEST_FILE_PATTERNS
    )


def _is_full_11x_prod_diff(prod_files: list[str]) -> bool:
    return len(prod_files) > 3 or any(_HIGH_RISK_PATH_RE.search(p) for p in prod_files)


def _strip_fenced_code(lines: list[str]) -> list[str]:
    visible: list[str] = []
    in_fence = False
    for line in lines:
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence:
            visible.append(line)
    return visible


def _extract_header_token(line: str, field_name: str) -> str | None:
    trimmed = line.strip()
    if trimmed.startswith(("- ", "* ")):
        trimmed = trimmed[2:].strip()
    normalized = trimmed.replace("*", "")
    colon_idx = normalized.find(":")
    if colon_idx <= 0 or normalized[:colon_idx].strip().lower() != field_name:
        return None
    raw_val = normalized[colon_idx + 1 :].strip().lstrip("`")
    match = re.match(r"[A-Za-z_]+", raw_val)
    return match.group(0).upper() if match else None


def _extract_metadata(lines: list[str]) -> tuple[str | None, str]:
    status: str | None = None
    origin = "FORWARD"
    for line in lines[:40]:
        if status is None:
            status = _extract_header_token(line, "status")
        found_origin = _extract_header_token(line, "origin")
        if found_origin is not None:
            origin = found_origin
    return status, origin


def _check_single_req_body(rel_spec: str, req_id: str, body: str) -> list[str]:
    errs: list[str] = []
    if not _EARS_MODAL_RE.search(body):
        errs.append(
            f"{rel_spec}: '{req_id}' carece de sintaxis EARS (SHALL/DEBE/IF...THEN)."
        )
    if _VAGUE_ADVERB_RE.search(body) and not re.search(r"\d", body):
        errs.append(
            f"{rel_spec}: '{req_id}' usa adverbio no medible sin umbral numérico."
        )
    return errs


def _validate_requirements_aggregate(
    reqs: dict[str, str], rel_spec: str
) -> list[str]:
    if not reqs:
        return [f"{rel_spec}: no define ningún requisito REQ-NNN."]
    if len(reqs) >= 2 and not any(_UNWANTED_RE.search(b) for b in reqs.values()):
        return [
            f"{rel_spec}: requiere al menos 1 cláusula Unwanted (IF...THEN) "
            "para fallos."
        ]
    return []


def _parse_requirements(
    lines: list[str], rel_spec: str
) -> tuple[dict[str, str], list[str]]:
    reqs: dict[str, str] = {}
    errors: list[str] = []
    for line in lines:
        match = _REQ_DEF_RE.match(line)
        if not match:
            continue
        req_id, body = match.group(1), match.group(2).strip()
        if req_id in reqs:
            errors.append(f"{rel_spec}: ID duplicado '{req_id}'.")
            continue
        reqs[req_id] = body
        errors.extend(_check_single_req_body(rel_spec, req_id, body))
    errors.extend(_validate_requirements_aggregate(reqs, rel_spec))
    return reqs, errors


def _parse_matrix(
    lines: list[str], rel_spec: str
) -> tuple[dict[str, MatrixRow], list[str]]:
    rows: dict[str, MatrixRow] = {}
    errors: list[str] = []
    for line in lines:
        match = _MATRIX_ROW_RE.match(line.strip())
        if not match:
            continue
        req_id = match.group(1).strip()
        if req_id in rows:
            errors.append(
                f"{rel_spec}: fila duplicada '{req_id}' en la Matriz de Conformidad."
            )
            continue
        rows[req_id] = MatrixRow(
            req_id=req_id,
            priority=match.group(2).strip().upper(),
            status=match.group(3).strip().upper(),
            impl_ref=match.group(4).strip(),
            test_ref=match.group(5).strip(),
            notes=match.group(6).strip(),
        )
    return rows, errors


def _check_line_and_token(
    text: str,
    rel_file: str,
    line_str: str | None,
    label: str,
    required_token: str | None,
) -> list[str]:
    errs: list[str] = []
    if line_str is not None:
        line_no = int(line_str)
        total_lines = len(text.splitlines())
        if line_no < 1 or line_no > total_lines:
            errs.append(
                f"{label}: línea L{line_no} fuera de rango en '{rel_file}' "
                f"({total_lines} líneas)."
            )
    if required_token and required_token not in text:
        errs.append(
            f"{label}: archivo de prueba '{rel_file}' no contiene token "
            f"literal '{required_token}'."
        )
    return errs


def _split_file_line_refs(raw_ref: str) -> list[str]:
    parts = [part.strip().strip("`") for part in raw_ref.split(",")]
    non_empty = [part for part in parts if part]
    return non_empty if non_empty else [""]


def _verify_single_file_line_ref(
    workspace: Path, cleaned: str, label: str, required_token: str | None = None
) -> list[str]:
    match = _FILE_LINE_RE.match(cleaned)
    if not match or cleaned.upper() == "TBD":
        return [f"{label}: referencia inválida '{cleaned}' (use archivo:Línea)."]
    rel_file, line_str = match.group(1), match.group(2)
    resolved, path_err = _assert_safe_rel_file(workspace, rel_file)
    if path_err or resolved is None:
        return [f"{label}: {path_err}"]
    if not resolved.is_file():
        return [f"{label}: archivo no encontrado en disco '{rel_file}'."]
    text = resolved.read_text(encoding="utf-8", errors="replace")
    return _check_line_and_token(text, rel_file, line_str, label, required_token)


def _verify_file_line_ref(
    workspace: Path, raw_ref: str, label: str, required_token: str | None = None
) -> list[str]:
    errors: list[str] = []
    for part in _split_file_line_refs(raw_ref):
        errors.extend(
            _verify_single_file_line_ref(workspace, part, label, required_token)
        )
    return errors


def _check_row_status_rule(
    rel_spec: str, row: MatrixRow, effective_priority: str
) -> str | None:
    if row.status not in VALID_ROW_STATUSES:
        return (
            f"{rel_spec}: estado inválido '{row.status}' en matriz para {row.req_id}."
        )
    if effective_priority == "MUST" and row.status in (
        "PENDING",
        "PARTIAL",
        "MISSING",
    ):
        return (
            f"{rel_spec}: requisito MUST '{row.req_id}' incompleto "
            f"(Status={row.status})."
        )
    if row.status == "DEVIATION" and "DELTA-APPROVED" not in row.notes.upper():
        return (
            f"{rel_spec}: deriva sin aprobar en '{row.req_id}' "
            "(marque DELTA-APPROVED o corrija código)."
        )
    return None


def _extract_ref_rel_paths(raw_ref: str) -> list[str]:
    paths: list[str] = []
    for part in _split_file_line_refs(raw_ref):
        cleaned = part.replace("\\", "/").removeprefix("./")
        match = _FILE_LINE_RE.match(cleaned)
        paths.append(match.group(1) if match else cleaned)
    return paths


def _validate_matrix_row(
    workspace: Path, rel_spec: str, row: MatrixRow, req_body: str
) -> list[str]:
    eff_prio = "MUST" if "[MUST]" in req_body.upper() else row.priority
    status_err = _check_row_status_rule(rel_spec, row, eff_prio)
    if status_err:
        return [status_err]
    if row.status != "PASS":
        return []
    impl_errs = _verify_file_line_ref(
        workspace, row.impl_ref, f"{rel_spec} [{row.req_id} impl]"
    )
    norm_spec = rel_spec.replace("\\", "/").removeprefix("./")
    if norm_spec in _extract_ref_rel_paths(row.test_ref):
        test_errs = [
            f"{rel_spec} [{row.req_id} test]: archivo de prueba no puede ser "
            "la propia especificación."
        ]
    else:
        test_errs = _verify_file_line_ref(
            workspace,
            row.test_ref,
            f"{rel_spec} [{row.req_id} test]",
            required_token=row.req_id,
        )
    return [*impl_errs, *test_errs]


def _validate_approved_matrix(
    workspace: Path,
    rel_spec: str,
    reqs: dict[str, str],
    matrix: dict[str, MatrixRow],
) -> list[str]:
    errors: list[str] = []
    for req_id, req_body in reqs.items():
        row = matrix.get(req_id)
        if row is None:
            errors.append(f"{rel_spec}: '{req_id}' falta en la Matriz de Conformidad.")
            continue
        if row.status == "RETIRED":
            errors.append(
                f"{rel_spec}: ID retirado '{req_id}' no puede reutilizarse en "
                "Requisitos."
            )
            continue
        errors.extend(_validate_matrix_row(workspace, rel_spec, row, req_body))
    return errors


def _validate_headers_and_deltas(
    lines: list[str], rel_spec: str
) -> tuple[str | None, str, list[str]]:
    status, origin = _extract_metadata(lines)
    errors: list[str] = []
    if status not in VALID_SPEC_STATUSES:
        errors.append(
            f"{rel_spec}: falta encabezado válido "
            "'Status: DRAFT | APPROVED | SUPERSEDED'."
        )
    if origin not in VALID_ORIGINS:
        errors.append(
            f"{rel_spec}: 'Origin' inválido '{origin}' "
            "(use FORWARD | BACKFILL_AS_BUILT)."
        )
    if any("DELTA_PENDING" in line for line in lines):
        errors.append(f"{rel_spec}: contiene marcadores sin resolver 'DELTA_PENDING'.")
    return status, origin, errors


def _evaluate_draft_status(
    rel_spec: str, origin: str, *, has_prod_changes: bool, from_checkpoint: bool
) -> tuple[list[str], list[str]]:
    if has_prod_changes or from_checkpoint:
        return [
            f"{rel_spec}: spec en estado DRAFT (Origin={origin}) no puede certificar "
            "código productivo; requiere revisión humana y cambio a Status: APPROVED."
        ], []
    return [], [
        f"[DRAFT_PENDING_HUMAN_REVIEW] {rel_spec} (Origin={origin}) guardada como "
        "borrador sin cambios de código; requiere aprobación humana antes de "
        "certificar código."
    ]


def _evaluate_spec_status_blockers(
    workspace: Path,
    rel_spec: str,
    status: str | None,
    context: tuple[str, list[str], dict[str, str], bool, bool],
) -> tuple[list[str], list[str]]:
    origin, lines, reqs, has_prod_changes, from_checkpoint = context
    if status == "DRAFT":
        return _evaluate_draft_status(
            rel_spec,
            origin,
            has_prod_changes=has_prod_changes,
            from_checkpoint=from_checkpoint,
        )
    if status == "SUPERSEDED" and from_checkpoint:
        return [
            f"{rel_spec}: spec en estado SUPERSEDED no puede mantenerse activa "
            "como spec_path en el checkpoint."
        ], []
    if status == "APPROVED":
        matrix_rows, dup_errors = _parse_matrix(lines, rel_spec)
        return [
            *dup_errors,
            *_validate_approved_matrix(workspace, rel_spec, reqs, matrix_rows),
        ], []
    return [], []


def validate_single_spec(
    workspace: Path,
    rel_spec: str,
    *,
    has_prod_changes: bool,
    from_checkpoint: bool,
) -> tuple[list[str], list[str]]:
    """Audita una spec de feature individual y devuelve (blockers, warnings)."""
    resolved, path_err = _assert_safe_rel_file(workspace, rel_spec)
    if path_err or resolved is None:
        return [path_err or f"Ruta inválida: {rel_spec}"], []
    if not resolved.is_file():
        return [f"Spec activa no encontrada en disco: '{rel_spec}'."], []

    lines = _strip_fenced_code(
        resolved.read_text(encoding="utf-8", errors="replace").splitlines()
    )
    status, origin, blockers = _validate_headers_and_deltas(lines, rel_spec)
    reqs, req_errors = _parse_requirements(lines, rel_spec)
    blockers.extend(req_errors)
    status_blockers, warnings = _evaluate_spec_status_blockers(
        workspace,
        rel_spec,
        status,
        (origin, lines, reqs, has_prod_changes, from_checkpoint),
    )
    return [*blockers, *status_blockers], warnings


def _discover_candidate_specs(
    workspace: Path,
    specs_dir: str,
    changed: list[str],
    explicit_spec: str | None,
) -> list[tuple[str, bool]]:
    if explicit_spec:
        return [(explicit_spec, False)]
    candidates: list[tuple[str, bool]] = []
    seen: set[str] = set()
    ckpt_spec = _read_checkpoint_spec_path(workspace)
    if ckpt_spec:
        candidates.append((ckpt_spec, True))
        seen.add(ckpt_spec)
    prefix = f"{specs_dir}/"
    for rel in changed:
        if rel.startswith(prefix) and rel.endswith(".spec.md") and rel not in seen:
            candidates.append((rel, False))
            seen.add(rel)
    return candidates


def _handle_missing_specs_report(
    cfg: SpecConfig, prod_changed: list[str]
) -> ConformanceReport:
    if prod_changed and _is_full_11x_prod_diff(prod_changed):
        msg = (
            f"[SPEC-MISSING-01] Cambio FULL_11X ({len(prod_changed)} archivo(s) "
            f"productivos) sin spec_path activa en {cfg.specs_dir}/ "
            "(use qa-11x-spec-driven)."
        )
        if cfg.require_feature_specs:
            return ConformanceReport("FAILED", (), (msg,), ())
        return ConformanceReport("SKIPPED", (), (), (msg,))
    return ConformanceReport("SKIPPED", (), (), ())


def audit_workspace_specs(
    workspace: Path,
    explicit_spec: str | None = None,
    base_ref: str | None = None,
) -> ConformanceReport:
    """Evalúa conformidad determinista de specs activas en el workspace."""
    cfg = load_spec_config(workspace)
    changed = _collect_git_changed_files(workspace, base_ref=base_ref)
    prod_changed = [f for f in changed if _is_prod_code_file(f)]
    specs = _discover_candidate_specs(workspace, cfg.specs_dir, changed, explicit_spec)
    if not specs:
        return _handle_missing_specs_report(cfg, prod_changed)

    all_blockers: list[str] = []
    all_warnings: list[str] = []
    for rel_spec, from_ckpt in specs:
        b, w = validate_single_spec(
            workspace,
            rel_spec,
            has_prod_changes=bool(prod_changed),
            from_checkpoint=from_ckpt,
        )
        all_blockers.extend(b)
        all_warnings.extend(w)

    return ConformanceReport(
        status="FAILED" if all_blockers else "PASSED",
        specs_checked=tuple(rel for rel, _ in specs),
        blockers=tuple(all_blockers),
        warnings=tuple(all_warnings),
    )


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Valida conformidad determinista Spec <-> Código/Tests (QA-11X)."
    )
    parser.add_argument("--workspace", type=Path, default=Path("."))
    parser.add_argument("--spec", default=None, help="Ruta relativa de spec puntual.")
    parser.add_argument(
        "--base-ref",
        default=None,
        help="Referencia Git base para auditar commits en árboles limpios de CI.",
    )
    parser.add_argument("--exit-skipped-code", type=int, default=20)
    parser.add_argument("--json", action="store_true", dest="as_json")
    return parser.parse_args(argv)


def _print_human_report(report: ConformanceReport) -> None:
    for warn in report.warnings:
        print(f"⚠️ {warn}")
    if report.status == "SKIPPED":
        print(
            "⚠️ SKIPPED [Spec Conformance]: Sin spec de feature activa que certificar."
        )
        return
    if report.status == "FAILED":
        print("❌ [Spec Conformance] Incumplimientos de conformidad detectados:")
        for item in report.blockers:
            print(f"   - {item}")
        return
    print(
        f"✔ [Spec Conformance] {len(report.specs_checked)} spec(s) verificadas "
        "con trazabilidad física REQ-NNN completa."
    )


def main(argv: list[str] | None = None) -> int:
    """Punto de entrada CLI."""
    args = _parse_args(argv)
    report = audit_workspace_specs(
        args.workspace.resolve(), explicit_spec=args.spec, base_ref=args.base_ref
    )
    if args.as_json:
        print(
            json.dumps(
                {
                    "status": report.status,
                    "specs_checked": list(report.specs_checked),
                    "blockers": list(report.blockers),
                    "warnings": list(report.warnings),
                },
                ensure_ascii=False,
            )
        )
    else:
        _print_human_report(report)
    if report.status == "SKIPPED":
        return int(args.exit_skipped_code)
    return 0 if report.status == "PASSED" else 1


if __name__ == "__main__":  # pragma: no cover  # QA11X-APPROVED-EXCLUSION(CLI)
    raise SystemExit(main())
