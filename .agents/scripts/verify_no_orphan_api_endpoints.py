#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""
verify_no_orphan_api_endpoints.py — Invariante de Cero Endpoints de API Huérfanos.

Audita bidireccionalmente:
1. Que el 100% de las llamadas HTTP/WS en `vue3/src/` (excluyendo `*.unit.ts` / `*.spec.ts`)
   mediante `http.<verb>`, `fetch()`, `navigator.sendBeacon()` y `new WebSocket()`
   coincidan con rutas FastAPI registradas (0 llamadas 404/405).
2. Que el 100% de los endpoints operativos de FastAPI estén referenciados en `vue3/src/`
   o declarados en la lista blanca mínima de arquitectura (`ARCHITECTURAL_WHITELIST`).
"""

from __future__ import annotations

import argparse
import ast
import os
import re
import sys
from pathlib import Path

_TEST_FILE_SUFFIXES = (
    ".unit.ts",
    ".spec.ts",
    ".test.ts",
    ".unit.tsx",
    ".spec.tsx",
    ".test.tsx",
    ".unit.js",
    ".spec.js",
)

# Lista blanca mínima estrictamente justificada (endpoints externos, MCP, compatibilidad CLI/BDD)
ARCHITECTURAL_WHITELIST: set[tuple[str, str]] = {
    # Observabilidad Prometheus externa
    ("GET", "/metrics"),
    ("GET", "/api/v1/metrics/fleet"),
    # Protocolo Model Context Protocol (MCP) y descarga pública de Skill para Agentes IA
    ("POST", "/api/v1/mcp"),
    ("GET", "/api/v1/mcp/skill"),
    # Aliases de compatibilidad retroactiva y contratos BDD / CLI
    ("GET", "/users/me"),
    ("PUT", "/api/v1/tenants/{tenant_id}/features"),
    ("POST", "/api/v1/tenants/{tenant_id}/onboarding-complete"),
    ("POST", "/api/v1/sdwan/spokes"),
    ("POST", "/api/v1/sdwan/multi-wan/failover"),
    ("POST", "/api/v1/wifi/capsman/{router_id}/ssids"),
    ("GET", "/api/v1/routers/{router_id}/webfig/firewall/{proto}/connection"),
    ("GET", "/api/v1/routers/{router_id}/webfig/firewall/{proto}/address-list"),
    ("DELETE", "/api/v1/routers/{router_id}/webfig/firewall/{proto}/address-list/{item_id}"),
    ("POST", "/api/v1/vault/routers/{router_id}/rotate"),
    ("POST", "/api/v1/vault/routers/{router_id}/repin-ssl"),
    ("POST", "/api/v1/inventory/routers/{router_id}/vault/rotate"),
    ("POST", "/api/v1/inventory/routers"),
    ("GET", "/api/v1/tenants/{tenant_id}"),
    ("POST", "/api/v1/compliance/golden-templates"),
    ("POST", "/api/v1/compliance/cis-audit/{router_id}"),
    # Motor Layer 2 singleton y exports REST directos
    ("PATCH", "/api/v1/routers/{router_id}/webfig/layer2/singleton/{ros_path}"),
    ("GET", "/api/v1/routers/{router_id}/webfig/layer2/rsc-export/{ros_path}"),
    # Endpoints operativos CLI / Backend / BDD / MCP sin botón dedicado en UI
    ("PATCH", "/api/v1/routers/{router_id}/webfig/queues/tree/{item_id}"),
    ("GET", "/api/v1/routers/{router_id}/webfig/routing/bgp/connections"),
    ("PATCH", "/api/v1/routers/{router_id}/webfig/routing/filters/rules/{item_id}"),
    ("POST", "/api/v1/ipam/prefixes/{prefix_id}/reserve-next"),
    ("GET", "/api/v1/routers/{router_id}/webfig/system/live-status"),
    ("GET", "/api/v1/routers/{router_id}/webfig/system/packages"),
    ("GET", "/api/v1/routers/{router_id}/webfig/system/scheduler"),
    ("GET", "/api/v1/routers/{router_id}/webfig/system/scripts"),
    ("POST", "/api/v1/routers/{router_id}/webfig/system/scripts"),
    ("POST", "/api/v1/routers/{router_id}/webfig/system/scripts/{item_id}/run"),
    ("GET", "/api/v1/routers/{router_id}/webfig/system/users"),
    ("POST", "/api/v1/routers/{router_id}/webfig/system/users"),
    ("PATCH", "/api/v1/routers/{router_id}/webfig/system/users/{item_id}"),
    ("GET", "/api/v1/routers/{router_id}/webfig/system/safemode/status"),
    ("GET", "/api/v1/routers/{router_id}/webfig/interfaces/ethernet"),
    ("GET", "/api/v1/routers/{router_id}/webfig/interfaces/vlan"),
    ("GET", "/api/v1/routers/{router_id}/webfig/ip/neighbors"),
    ("GET", "/api/v1/routers/{router_id}/webfig/ip/services"),
    ("PATCH", "/api/v1/routers/{router_id}/webfig/ip/services/{item_id}"),
    ("POST", "/api/v1/routers/{router_id}/webfig/ip/dns/set"),
    ("GET", "/api/v1/routers/{router_id}/webfig/ppp/ipsec/active-peers"),
    ("POST", "/api/v1/ipam/sync"),
    ("GET", "/api/v1/operations/templates/presets"),
    ("GET", "/api/v1/operations/templates/{template_id}"),
    ("POST", "/api/v1/operations/templates/{template_id}/render-preview"),
    ("GET", "/api/v1/operations/bulk-jobs/{job_id}"),
    ("GET", "/api/v1/operations/ros-updates/status"),
    ("GET", "/api/v1/maintenance"),
    ("POST", "/api/v1/maintenance"),
    ("DELETE", "/api/v1/maintenance/windows/{window_id}"),
    ("DELETE", "/api/v1/maintenance/{window_id}"),
    ("GET", "/api/v1/network-services/{service_id}"),
    ("GET", "/api/v1/inventory/cves/routers/{router_id}"),
    ("GET", "/api/v1/bandwidth-profiles/{profile_id}"),
    ("PATCH", "/api/v1/optical-boxes/{box_id}"),
    ("DELETE", "/api/v1/optical-boxes/{box_id}"),
    ("GET", "/api/v1/subscriber-devices/{device_id}"),
    ("DELETE", "/api/v1/subscriber-devices/{device_id}"),
    ("POST", "/api/v1/ipam/addresses"),
    ("GET", "/api/v1/compliance/cis-catalog"),
    ("GET", "/api/v1/sla/targets/{router_id}"),
}

_HTTP_CALL_START_RE = re.compile(r"\bhttp\s*\.\s*(get|post|put|patch|delete)\b")
_FETCH_START_RE = re.compile(r"\bfetch\s*\(")
_BEACON_START_RE = re.compile(r"\bnavigator\s*\.\s*sendBeacon\s*\(")
_WS_START_RE = re.compile(r"\bnew\s+WebSocket\s*\(")
_RESOLVE_URL_START_RE = re.compile(r"\bresolveUrl\s*\(")
_ASSIGN_RE = re.compile(
    r"(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*(?::[^=;]+)?=\s*(.+?);",
    re.DOTALL,
)
_STRING_LIT_RE = re.compile(r"([`'\"])(.*?)\1", re.DOTALL)
_FETCH_METHOD_RE = re.compile(r"\bmethod\s*:\s*['\"]([A-Za-z]+)['\"]", re.IGNORECASE)


def normalize_route_pattern(path: str) -> str:
    """Normaliza parámetros de ruta a comodines regex para matching flexible."""
    path = path.rstrip("/") if len(path) > 1 else path
    path = re.sub(r"\{[a-zA-Z0-9_]+:path\}", r".+", path)
    path = re.sub(r"\{[a-zA-Z0-9_]+\}", r"[^/]+", path)
    return path


def _has_include_in_schema_false(keywords: list[ast.keyword]) -> bool:
    return any(
        kw.arg == "include_in_schema"
        and isinstance(kw.value, ast.Constant)
        and kw.value.value is False
        for kw in keywords
    )


def _extract_call_path(call: ast.Call) -> str | None:
    if call.args and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str):
        return call.args[0].value
    for kw in call.keywords:
        if kw.arg == "path" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
            return kw.value.value
    return None


def _extract_call_methods(call: ast.Call) -> list[str]:
    for kw in call.keywords:
        if kw.arg == "methods" and isinstance(kw.value, (ast.List, ast.Tuple, ast.Set)):
            methods = [
                elt.value.upper()
                for elt in kw.value.elts
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
            ]
            if methods:
                return methods
    return ["GET"]


def _extract_main_py_routes(main_tree: ast.AST, content: str) -> list[tuple[str, str, str, bool]]:
    routes: list[tuple[str, str, str, bool]] = []
    seen: set[tuple[str, str]] = set()

    def _add(verb: str, path: str, in_schema: bool) -> None:
        key = (verb, path)
        if key not in seen:
            seen.add(key)
            routes.append((verb, path, "main.py", in_schema))

    for node in ast.walk(main_tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "add_api_route":
                path = _extract_call_path(node)
                if path:
                    in_schema = not _has_include_in_schema_false(node.keywords)
                    for verb in _extract_call_methods(node):
                        _add(verb, path, in_schema)
            elif node.func.attr == "add_api_websocket_route":
                path = _extract_call_path(node)
                if path:
                    _add("WS", path, True)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for deco in node.decorator_list:
                if not (isinstance(deco, ast.Call) and isinstance(deco.func, ast.Attribute)):
                    continue
                raw_verb = deco.func.attr.upper()
                path = _extract_call_path(deco)
                if not path:
                    continue
                in_schema = not _has_include_in_schema_false(deco.keywords)
                if raw_verb in ("GET", "POST", "PUT", "PATCH", "DELETE", "WEBSOCKET"):
                    _add("WS" if raw_verb == "WEBSOCKET" else raw_verb, path, in_schema)
                elif raw_verb == "API_ROUTE":
                    for verb in _extract_call_methods(deco):
                        _add(verb, path, in_schema)

    if "Instrumentator" in content:
        _add("GET", "/metrics", True)
    return routes


def _extract_backend_routes_with_meta(
    repo_root: str,
) -> list[tuple[str, str, str, bool]]:
    """Extrae rutas FastAPI: (METHOD, full_path, file_origin, include_in_schema)."""
    api_dir = os.path.join(repo_root, "fastapi", "src", "api")
    v1_dir = os.path.join(api_dir, "v1")
    routes: list[tuple[str, str, str, bool]] = []

    main_py = os.path.join(repo_root, "fastapi", "src", "main.py")
    if os.path.exists(main_py):
        with open(main_py, encoding="utf-8") as f:
            content = f.read()
        try:
            main_tree = ast.parse(content, filename=main_py)
        except SyntaxError as exc:
            raise ValueError(f"Error de sintaxis en '{main_py}': {exc}") from exc
        routes.extend(_extract_main_py_routes(main_tree, content))

    if not os.path.isdir(v1_dir):
        return routes

    for root, _, files in sorted(os.walk(v1_dir)):
        for fname in sorted(files):
            if not fname.endswith(".py"):
                continue
            fpath = os.path.join(root, fname)
            rel_file = os.path.relpath(fpath, repo_root)
            with open(fpath, encoding="utf-8") as fp:
                code = fp.read()
            try:
                tree = ast.parse(code, filename=fpath)
            except SyntaxError as exc:
                raise ValueError(
                    f"Error de sintaxis AST en backend '{rel_file}': {exc}"
                ) from exc

            router_var_prefixes: dict[str, str] = {}
            router_var_schema: dict[str, bool] = {}
            for node in ast.walk(tree):
                if isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Name) and isinstance(node.value, ast.Call):
                            func = node.value.func
                            is_apirouter = (
                                isinstance(func, ast.Name) and func.id == "APIRouter"
                            ) or (
                                isinstance(func, ast.Attribute)
                                and func.attr == "APIRouter"
                            )
                            if is_apirouter:
                                prefix = ""
                                for kw in node.value.keywords:
                                    if kw.arg == "prefix" and isinstance(
                                        kw.value, ast.Constant
                                    ):
                                        prefix = str(kw.value.value)
                                router_var_prefixes[target.id] = prefix
                                router_var_schema[target.id] = not _has_include_in_schema_false(
                                    node.value.keywords
                                )

            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for deco in node.decorator_list:
                        if isinstance(deco, ast.Call) and isinstance(
                            deco.func, ast.Attribute
                        ):
                            raw_verb = deco.func.attr.upper()
                            if raw_verb not in (
                                "GET",
                                "POST",
                                "PUT",
                                "PATCH",
                                "DELETE",
                                "WEBSOCKET",
                            ):
                                continue
                            verb = "WS" if raw_verb == "WEBSOCKET" else raw_verb
                            r_var = ""
                            if isinstance(deco.func.value, ast.Name):
                                r_var = deco.func.value.id
                            elif isinstance(deco.func.value, ast.Attribute):
                                r_var = deco.func.value.attr

                            sub_path = ""
                            if deco.args and isinstance(deco.args[0], ast.Constant):
                                sub_path = str(deco.args[0].value)

                            r_prefix = router_var_prefixes.get(r_var, "")
                            # WebSockets router mounts directly at root (/ws/v1) in main.py
                            if r_prefix.startswith("/ws/"):
                                base_prefix = r_prefix
                            else:
                                base_prefix = "/api/v1" + (
                                    r_prefix
                                    if r_prefix.startswith("/")
                                    else ("/" + r_prefix if r_prefix else "")
                                )
                            full_path = base_prefix.rstrip("/") + (
                                sub_path
                                if sub_path.startswith("/")
                                else ("/" + sub_path if sub_path else "")
                            )
                            if not full_path:
                                full_path = "/"
                            in_schema = router_var_schema.get(r_var, True) and (
                                not _has_include_in_schema_false(deco.keywords)
                            )
                            routes.append((verb, full_path, rel_file, in_schema))

    return routes


def extract_backend_routes(repo_root: str) -> list[tuple[str, str, str]]:
    """Extrae las rutas y métodos registrados en FastAPI."""
    return [
        (verb, path, rel_file)
        for verb, path, rel_file, _ in _extract_backend_routes_with_meta(repo_root)
    ]


def _skip_ws(text: str, pos: int) -> int:
    while pos < len(text) and text[pos].isspace():
        pos += 1
    return pos


def _skip_balanced_generics(text: str, pos: int) -> int:
    """Salta parámetros genéricos TypeScript `<...>` con anidamiento arbitrario."""
    pos = _skip_ws(text, pos)
    if pos >= len(text) or text[pos] != "<":
        return pos
    depth = 0
    in_str: str | None = None
    i = pos
    while i < len(text):
        ch = text[i]
        if in_str:
            if ch == "\\" and i + 1 < len(text):
                i += 2
                continue
            if ch == in_str:
                in_str = None
        else:
            if ch in ("'", '"', "`"):
                in_str = ch
            elif ch == "<":
                depth += 1
            elif ch == ">":
                # Ignora '=>' arrow functions dentro de tipos
                if i > 0 and text[i - 1] == "=":
                    i += 1
                    continue
                depth -= 1
                if depth == 0:
                    return i + 1
        i += 1
    return pos


def _extract_paren_content(text: str, open_paren_pos: int) -> tuple[str, int] | None:
    if open_paren_pos >= len(text) or text[open_paren_pos] != "(":
        return None
    depth = 0
    in_str: str | None = None
    i = open_paren_pos
    while i < len(text):
        ch = text[i]
        if in_str:
            if ch == "\\" and i + 1 < len(text):
                i += 2
                continue
            if ch == in_str:
                in_str = None
        else:
            if ch in ("'", '"', "`"):
                in_str = ch
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return text[open_paren_pos + 1 : i], i + 1
        i += 1
    return None


def _split_top_level_args(args_str: str) -> list[str]:
    parts: list[str] = []
    cur: list[str] = []
    depth = 0
    in_str: str | None = None
    i = 0
    while i < len(args_str):
        ch = args_str[i]
        if in_str:
            cur.append(ch)
            if ch == "\\" and i + 1 < len(args_str):
                i += 1
                cur.append(args_str[i])
            elif ch == in_str:
                in_str = None
        else:
            if ch in ("'", '"', "`"):
                in_str = ch
                cur.append(ch)
            elif ch in ("(", "[", "{"):
                depth += 1
                cur.append(ch)
            elif ch in (")", "]", "}"):
                depth = max(0, depth - 1)
                cur.append(ch)
            elif ch == "," and depth == 0:
                parts.append("".join(cur).strip())
                cur = []
                i += 1
                continue
            else:
                cur.append(ch)
        i += 1
    tail = "".join(cur).strip()
    if tail:
        parts.append(tail)
    return parts


def _normalize_frontend_url(raw_url: str) -> str | None:
    cleaned = re.sub(r"\s+", "", raw_url.strip())
    cleaned = re.sub(r"^(?:https?|wss?)://[^/]+", "", cleaned, flags=re.IGNORECASE)
    if not (
        cleaned.startswith("/api/v1")
        or cleaned.startswith("api/v1")
        or cleaned.startswith("/health")
        or cleaned.startswith("/users/me")
        or cleaned.startswith("/ws/v1")
    ):
        return None
    if not cleaned.startswith("/"):
        cleaned = "/" + cleaned
    cleaned = re.sub(
        r"\$\{[^}]*(?:query|params|qs|search)[^}]*\}\s*$",
        "",
        cleaned,
    )
    return cleaned.split("?")[0]


def _extract_urls_from_expr(
    expr: str,
    var_map: dict[str, list[str]],
    depth: int = 0,
) -> list[str]:
    if depth > 4:
        return []
    expr_stripped = expr.strip()
    for wrapper in ("resolveUrl(", "resolveWsUrl("):
        if expr_stripped.startswith(wrapper) and expr_stripped.endswith(")"):
            expr_stripped = expr_stripped[len(wrapper) : -1].strip()

    urls: list[str] = []
    for m in _STRING_LIT_RE.finditer(expr_stripped):
        lit = m.group(2)
        if "${" in lit:
            # Expandir variables interpoladas al inicio (ej. `${baseEndpoint}${query}`)
            expanded_variants = [lit]
            for var_m in re.finditer(r"\$\{([A-Za-z_$][A-Za-z0-9_$]*)\}", lit):
                vname = var_m.group(1)
                if vname in var_map and var_map[vname]:
                    new_variants: list[str] = []
                    for variant in expanded_variants:
                        for repl in var_map[vname]:
                            new_variants.append(
                                variant.replace(f"${{{vname}}}", repl, 1)
                            )
                    expanded_variants = new_variants
            for candidate in expanded_variants:
                norm = _normalize_frontend_url(candidate)
                if norm:
                    urls.append(norm)
        else:
            norm = _normalize_frontend_url(lit)
            if norm:
                urls.append(norm)

    if not urls and re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", expr_stripped):
        for resolved in var_map.get(expr_stripped, []):
            norm = _normalize_frontend_url(resolved)
            if norm:
                urls.append(norm)
    return urls


def _collect_local_url_vars(full_text: str) -> dict[str, list[str]]:
    var_map: dict[str, list[str]] = {}
    for m in _ASSIGN_RE.finditer(full_text):
        vname = m.group(1)
        rhs = m.group(2)
        if not any(
            tok in rhs
            for tok in ("/api/v1", "api/v1", "/health", "/users/me", "/ws/v1", "${")
        ):
            continue
        urls = _extract_urls_from_expr(rhs, var_map)
        if urls:
            var_map.setdefault(vname, [])
            for u in urls:
                if u not in var_map[vname]:
                    var_map[vname].append(u)
    return var_map


def extract_frontend_calls(repo_root: str) -> list[tuple[str, str, str, int]]:
    """Extrae llamadas HTTP y WebSocket desde vue3/src/ excluyendo tests."""
    vue_src = os.path.join(repo_root, "vue3", "src")
    calls: list[tuple[str, str, str, int]] = []
    if not os.path.isdir(vue_src):
        return calls

    for root, _, files in sorted(os.walk(vue_src)):
        for fname in sorted(files):
            if not fname.endswith((".ts", ".vue")) or fname.endswith(_TEST_FILE_SUFFIXES):
                continue
            fpath = os.path.join(root, fname)
            rel_file = os.path.relpath(fpath, repo_root)
            with open(fpath, encoding="utf-8", errors="ignore") as fp:
                full_text = fp.read()

            var_map = _collect_local_url_vars(full_text)
            file_calls: list[tuple[str, str, str, int]] = []
            seen_urls_in_file: set[str] = set()

            # 1. http.<verb><Generic>(arg0, ...)
            for m in _HTTP_CALL_START_RE.finditer(full_text):
                verb = m.group(1).upper()
                after_verb = _skip_balanced_generics(full_text, m.end())
                after_verb = _skip_ws(full_text, after_verb)
                paren = _extract_paren_content(full_text, after_verb)
                if not paren:
                    continue
                args = _split_top_level_args(paren[0])
                if not args:
                    continue
                line_no = full_text[: m.start()].count("\n") + 1
                for url in _extract_urls_from_expr(args[0], var_map):
                    file_calls.append((verb, url, rel_file, line_no))
                    seen_urls_in_file.add(url)

            # 2. fetch(urlExpr, options)
            for m in _FETCH_START_RE.finditer(full_text):
                paren = _extract_paren_content(full_text, m.end() - 1)
                if not paren:
                    continue
                args = _split_top_level_args(paren[0])
                if not args:
                    continue
                verb = "GET"
                if len(args) >= 2:
                    mm = _FETCH_METHOD_RE.search(args[1])
                    if mm:
                        verb = mm.group(1).upper()
                line_no = full_text[: m.start()].count("\n") + 1
                for url in _extract_urls_from_expr(args[0], var_map):
                    file_calls.append((verb, url, rel_file, line_no))
                    seen_urls_in_file.add(url)

            # 3. navigator.sendBeacon(urlExpr, body)
            for m in _BEACON_START_RE.finditer(full_text):
                paren = _extract_paren_content(full_text, m.end() - 1)
                if not paren:
                    continue
                args = _split_top_level_args(paren[0])
                if not args:
                    continue
                line_no = full_text[: m.start()].count("\n") + 1
                for url in _extract_urls_from_expr(args[0], var_map):
                    file_calls.append(("POST", url, rel_file, line_no))
                    seen_urls_in_file.add(url)

            # 4. new WebSocket(urlExpr)
            for m in _WS_START_RE.finditer(full_text):
                paren = _extract_paren_content(full_text, m.end() - 1)
                if not paren:
                    continue
                args = _split_top_level_args(paren[0])
                if not args:
                    continue
                line_no = full_text[: m.start()].count("\n") + 1
                for url in _extract_urls_from_expr(args[0], var_map):
                    file_calls.append(("WS", url, rel_file, line_no))
                    seen_urls_in_file.add(url)

            # 5. resolveUrl('/api/v1/...') en enlaces <a :href> o descargas directas GET
            for m in _RESOLVE_URL_START_RE.finditer(full_text):
                paren = _extract_paren_content(full_text, m.end() - 1)
                if not paren:
                    continue
                args = _split_top_level_args(paren[0])
                if not args:
                    continue
                line_no = full_text[: m.start()].count("\n") + 1
                for url in _extract_urls_from_expr(args[0], var_map):
                    if url not in seen_urls_in_file:
                        file_calls.append(("GET", url, rel_file, line_no))
                        seen_urls_in_file.add(url)

            calls.extend(file_calls)

    return calls


def _match_route(
    verb: str,
    url: str,
    routes: list[tuple[str, str, str]],
) -> bool:
    test_url = re.sub(r"\$\{[^}]+\}", "test_param", url)
    for r_verb, r_path, _ in routes:
        if r_verb != verb:
            continue
        b_reg = "^" + normalize_route_pattern(r_path) + "$"
        if re.match(b_reg, test_url):
            return True
    f_reg_str = "^" + re.sub(r"\$\{[^}]+\}", r"[^/]+", url) + "$"
    for r_verb, r_path, _ in routes:
        if r_verb != verb:
            continue
        norm_b = re.sub(r"\{[a-zA-Z0-9_]+:path\}", "path_arg", r_path)
        norm_b = re.sub(r"\{[a-zA-Z0-9_]+\}", "id_arg", norm_b)
        if re.match(f_reg_str, norm_b):
            return True
    return False


def main(target_root: Path | None = None, exit_skipped_code: int = 0) -> int:
    repo_root = str(
        (target_root or Path(__file__).resolve().parents[2]).resolve()
    )
    api_dir = os.path.join(repo_root, "fastapi", "src", "api")
    vue_src = os.path.join(repo_root, "vue3", "src")
    if not os.path.isdir(api_dir) or not os.path.isdir(vue_src):
        print("⚠️ SKIPPED [API Parity]: Falta fastapi/src/api o vue3/src.")
        return exit_skipped_code

    print("══════════════════════════════════════════════════════════════════════")
    print("   🔍 Verificación de Paridad Front-Back e Invariante Cero Huérfanos ")
    print("══════════════════════════════════════════════════════════════════════")

    try:
        routes_meta = _extract_backend_routes_with_meta(repo_root)
    except ValueError as exc:
        print(f"❌ ERROR: {exc}", file=sys.stderr)
        return 1

    backend_routes = [(v, p, f) for v, p, f, _ in routes_meta]
    frontend_calls = extract_frontend_calls(repo_root)

    print(f"📊 Rutas de Backend (FastAPI) registradas: {len(backend_routes)}")
    print(f"📊 Llamadas HTTP/WS de Frontend (Vue 3) auditadas: {len(frontend_calls)}")

    unmatched_frontend: list[tuple[str, str, str, int]] = []
    for verb, url, rel_file, line_no in frontend_calls:
        if _match_route(verb, url, backend_routes):
            continue
        wl_matched = any(
            (w_verb == verb or w_verb == "*")
            and re.match(
                "^" + normalize_route_pattern(w_path) + "$",
                re.sub(r"\$\{[^}]+\}", "test_param", url),
            )
            for w_verb, w_path in ARCHITECTURAL_WHITELIST
        )
        if not wl_matched:
            unmatched_frontend.append((verb, url, rel_file, line_no))

    if unmatched_frontend:
        print(
            f"\n❌ Se detectaron {len(unmatched_frontend)} llamada(s) en frontend hacia endpoints inexistentes (404/405):"
        )
        for verb, url, rel_file, line_no in unmatched_frontend:
            print(f"   - [{verb}] {url} en {rel_file}:{line_no}")
        print(
            "\nDirectiva Incumplida: Terminal ↔ Frontend Parity (.agents/rules/domain_rosgrid_rules.md)"
        )
        return 1

    print("✔ [1/2] Paridad Frontend -> Backend: Cero llamadas 404/405 detectadas en Vue 3.")

    frontend_norm_set: set[tuple[str, str]] = set()
    frontend_patterns: list[tuple[str, re.Pattern[str]]] = []
    for verb, url, _, _ in frontend_calls:
        norm_f = re.sub(r"\$\{[^}]+\}", "_PARAM_", url)
        norm_f = re.sub(r"/+", "/", norm_f)
        frontend_norm_set.add((verb, norm_f))
        p = "^" + re.sub(r"\$\{[^}]+\}", r"[^/]+", url) + "$"
        frontend_patterns.append((verb, re.compile(p)))

    orphan_backend: list[tuple[str, str, str]] = []
    for r_verb, r_path, r_file, in_schema in routes_meta:
        if not in_schema:
            continue
        is_whitelisted = any(
            (w_verb == r_verb or w_verb == "*")
            and re.match("^" + normalize_route_pattern(w_path) + "$", r_path)
            for w_verb, w_path in ARCHITECTURAL_WHITELIST
        )
        if is_whitelisted:
            continue

        norm_b = re.sub(r"\{[a-zA-Z0-9_]+:path\}", "_PARAM_", r_path)
        norm_b = re.sub(r"\{[a-zA-Z0-9_]+\}", "_PARAM_", norm_b)
        norm_b = re.sub(r"/+", "/", norm_b)
        if (r_verb, norm_b) in frontend_norm_set:
            continue

        test_back_path = re.sub(r"\{[a-zA-Z0-9_]+:path\}", "test_path", r_path)
        test_back_path = re.sub(r"\{[a-zA-Z0-9_]+\}", "test_param", test_back_path)
        if any(
            f_verb == r_verb and f_reg.match(test_back_path)
            for f_verb, f_reg in frontend_patterns
        ):
            continue

        orphan_backend.append((r_verb, r_path, r_file))

    if orphan_backend:
        print(
            f"\n❌ Error: Se detectaron {len(orphan_backend)} endpoint(s) de backend huérfano(s) sin interfaz frontend directa ni whitelist:"
        )
        for r_verb, r_path, r_file in orphan_backend[:15]:
            print(f"   - [{r_verb}] {r_path} ({r_file})")
        if len(orphan_backend) > 15:
            print(f"   ... y {len(orphan_backend) - 15} más.")
        return 1

    print("✔ [2/2] Paridad Backend -> Frontend: Endpoints operativos verificados.")
    print("══════════════════════════════════════════════════════════════════════")
    print("   ✅ CERTIFICACIÓN EXITOSA: Invariante Cero Huérfanos Verificada   ")
    print("══════════════════════════════════════════════════════════════════════")
    return 0


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Audita paridad bidireccional de endpoints API/WS y llamadas Vue 3."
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
    sys.exit(cli_main())
