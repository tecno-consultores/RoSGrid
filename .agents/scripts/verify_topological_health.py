#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
"""
Script de Auditoría de Salud Topológica y Límites de Capas (Graphify AST).
Verifica que las relaciones entre componentes y módulos respeten las reglas
arquitectónicas de RoSGrid y no existan acoplamientos inversos ni dependencias cíclicas.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
FASTAPI_GRAPH_PATH = REPO_ROOT / "fastapi" / "graphify-out" / "graph.json"
VUE3_GRAPH_PATH = REPO_ROOT / "vue3" / "graphify-out" / "graph.json"

_STRUCTURAL_RELATIONS = frozenset(
    {"contains", "rationale_for", "documented_in", "defines", "declares", "method"}
)


def load_graph(path: Path) -> dict[str, Any]:
    if not path.is_file():
        print(f"⚠️ Archivo de grafo no encontrado: {path}", file=sys.stderr)
        print("  Ejecute primero './scripts/actualizar-grafos-graphify.sh'", file=sys.stderr)
        sys.exit(1)
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise TypeError(f"El grafo AST debe contener un objeto JSON en la raíz: {path}")
    return data


def _resolve_link_files(link: dict[str, Any], nodes: dict[str, dict[str, Any]]) -> tuple[str, str] | None:
    if not isinstance(link, dict):
        return None
    src_node = nodes.get(str(link.get("source", "")))
    src_file = str(link.get("source_file") or (src_node.get("source_file", "") if src_node else ""))
    tgt_node = nodes.get(str(link.get("target", "")))
    if not src_file or not tgt_node:
        return None
    tgt_file = str(tgt_node.get("source_file", ""))
    if not tgt_file:
        return None
    return src_file.replace("\\", "/"), tgt_file.replace("\\", "/")


@dataclass
class _DfsState:
    adj: dict[str, list[str]]
    color: dict[str, int]
    path: list[str]
    found: set[tuple[str, ...]]


def _is_dependency_edge(link: dict[str, Any], nodes: dict[str, dict[str, Any]]) -> tuple[str, str] | None:
    if not isinstance(link, dict):
        return None
    src = str(link.get("source") or "")
    tgt = str(link.get("target") or "")
    rel = str(link.get("relation") or "")
    if not src or not tgt or src == tgt or rel in _STRUCTURAL_RELATIONS:
        return None
    if rel == "calls":
        files = _resolve_link_files(link, nodes)
        if files is not None and files[0] == files[1]:
            return None
    return src, tgt


def _build_dependency_graph(links: list[dict[str, Any]], nodes: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
    raw_adj: dict[str, set[str]] = {}
    for link in links:
        edge = _is_dependency_edge(link, nodes)
        if edge is not None:
            raw_adj.setdefault(edge[0], set()).add(edge[1])
    return {key: sorted(vals) for key, vals in raw_adj.items()}


def _canonical_cycle(cycle: list[str]) -> tuple[str, ...]:
    core = cycle[:-1]
    min_idx = min(range(len(core)), key=lambda idx: core[idx])
    rotated = core[min_idx:] + core[:min_idx]
    return (*rotated, rotated[0])


def _handle_dfs_neighbor(nxt: str, stack: list[tuple[str, int]], state: _DfsState) -> None:
    nxt_color = state.color.get(nxt, 0)
    if nxt_color == 1:
        pos = state.path.index(nxt)
        state.found.add(_canonical_cycle([*state.path[pos:], nxt]))
    elif nxt_color == 0:
        state.color[nxt] = 1
        state.path.append(nxt)
        stack.append((nxt, 0))


def _dfs_from_start(start: str, state: _DfsState) -> None:
    state.color[start] = 1
    state.path.append(start)
    stack: list[tuple[str, int]] = [(start, 0)]
    while stack:
        node, idx = stack[-1]
        neighbors = state.adj.get(node, ())
        if idx >= len(neighbors):
            stack.pop()
            state.path.pop()
            state.color[node] = 2
            continue
        stack[-1] = (node, idx + 1)
        _handle_dfs_neighbor(neighbors[idx], stack, state)


def _detect_directed_cycles(
    links: list[dict[str, Any]], nodes: dict[str, dict[str, Any]], graph_label: str
) -> list[str]:
    state = _DfsState(
        adj=_build_dependency_graph(links, nodes),
        color={},
        path=[],
        found=set(),
    )
    for start in sorted(state.adj):
        if state.color.get(start, 0) == 0:
            _dfs_from_start(start, state)
    return [
        f"[{graph_label}] Dependencia cíclica detectada: {' -> '.join(cycle)}"
        for cycle in sorted(state.found)
    ]


def audit_backend_layers(graph: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
    nodes = {str(n["id"]): n for n in graph.get("nodes", [])}
    links = graph.get("links", [])
    violations: list[str] = []

    # Reglas de límite de capas en Backend:
    # 1. src/mikrotik/, src/models/, src/core/, src/schemas/, src/services/ NUNCA deben llamar o importar de src/api/
    # 2. src/mikrotik/ NUNCA debe depender de src/workers/
    forbidden_prefixes = ["src/mikrotik/", "src/models/", "src/core/", "src/schemas/", "src/services/"]

    for link in links:
        pair = _resolve_link_files(link, nodes)
        if pair is None:
            continue
        src_file, tgt_file = pair

        for prefix in forbidden_prefixes:
            if src_file.startswith(prefix) and tgt_file.startswith("src/api/"):
                violations.append(
                    f"Acoplamiento inverso: '{src_file}' ({link.get('context', 'call')}) -> '{tgt_file}'"
                )

        if src_file.startswith("src/mikrotik/") and tgt_file.startswith("src/workers/"):
            violations.append(
                f"Acoplamiento indebido: '{src_file}' -> '{tgt_file}' (Mikrotik Client no debe depender de Workers)"
            )

    violations.extend(_detect_directed_cycles(links, nodes, "fastapi"))

    stats = {
        "nodes": len(nodes),
        "links": len(links),
        "communities": len({n.get("community", 0) for n in nodes.values()}),
    }
    return violations, stats


def audit_frontend_layers(graph: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
    nodes = {str(n["id"]): n for n in graph.get("nodes", [])}
    links = graph.get("links", [])
    violations: list[str] = []

    # Reglas de límite de capas en Frontend:
    # 1. Componentes comunes (src/components/common/) nunca deben depender de vistas completas (src/views/)
    for link in links:
        pair = _resolve_link_files(link, nodes)
        if pair is None:
            continue
        src_file, tgt_file = pair

        if src_file.startswith("src/components/common/") and tgt_file.startswith("src/views/"):
            violations.append(
                f"Acoplamiento invertido UI: Componente común '{src_file}' depende de vista '{tgt_file}'"
            )

    violations.extend(_detect_directed_cycles(links, nodes, "vue3"))

    stats = {
        "nodes": len(nodes),
        "links": len(links),
        "communities": len({n.get("community", 0) for n in nodes.values()}),
    }
    return violations, stats


def main() -> None:
    print("🔍 [Graphify AST] Auditando salud topológica y límites de capas arquitectónicas...")

    fastapi_graph = load_graph(FASTAPI_GRAPH_PATH)
    vue3_graph = load_graph(VUE3_GRAPH_PATH)

    be_violations, be_stats = audit_backend_layers(fastapi_graph)
    fe_violations, fe_stats = audit_frontend_layers(vue3_graph)

    print(
        f"  📊 Backend:  {be_stats['nodes']} nodos, {be_stats['links']} aristas, {be_stats['communities']} comunidades"
    )
    print(
        f"  📊 Frontend: {fe_stats['nodes']} nodos, {fe_stats['links']} aristas, {fe_stats['communities']} comunidades"
    )

    total_violations = len(be_violations) + len(fe_violations)

    if total_violations > 0:
        print(f"\n🚨 Se detectaron {total_violations} violaciones de límites de capas:", file=sys.stderr)
        for v in be_violations:
            print(f"  ❌ [Backend] {v}", file=sys.stderr)
        for v in fe_violations:
            print(f"  ❌ [Frontend] {v}", file=sys.stderr)
        sys.exit(1)

    print("✔ Cero violaciones de acoplamiento de capas ni ciclos DFS detectados (Topología limpia).")
    sys.exit(0)


if __name__ == "__main__":
    main()
