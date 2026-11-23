# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Motor determinista de parseo CLI RouterOS v7 y auto-reversión de Config Drift."""

import shlex
import unicodedata
from typing import Any

from src.core.dispatch_security import validate_ros_item_id_value
from src.mikrotik.client import MikrotikApiError

_RSC_VERBS = frozenset({"set", "add", "enable", "disable", "remove"})

_SINGLETON_SET_MENUS = frozenset(
    {
        "/ip/dns",
        "/tool/mac-server",
        "/tool/mac-server/mac-winbox",
        "/ip/neighbor/discovery-settings",
        "/system/ntp/client",
        "/snmp",
        "/ip/ssh",
        "/ip/settings",
        "/ip/proxy",
        "/ip/socks",
        "/tool/bandwidth-server",
        "/tool/romon",
    }
)

_COLLECTION_ADD_MENUS = frozenset(
    {
        "/ip/firewall/filter",
        "/ip/firewall/raw",
        "/routing/bfd/configuration",
        "/interface/bridge",
        "/interface/vlan",
        "/ip/address",
        "/system/logging",
        "/system/logging/action",
    }
)

_UNIQUE_NAME_ADD_MENUS = frozenset(
    {
        "/routing/bfd/configuration",
        "/interface/bridge",
        "/interface/vlan",
        "/system/logging/action",
    }
)


def join_rsc_continuations(content: str) -> list[str]:
    """Une líneas continuadas con backslash en scripts .rsc descartando comentarios."""
    joined: list[str] = []
    buf = ""
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.endswith("\\"):
            buf = f"{buf} {line[:-1].rstrip()}".strip()
            continue
        joined.append(f"{buf} {line}".strip() if buf else line)
        buf = ""
    if buf:
        joined.append(buf)
    return joined


def parse_baseline_commands(content: str) -> list[str]:
    """Convierte un script .rsc en comandos absolutos con su ruta de menú."""
    commands: list[str] = []
    current_menu = ""
    for line in join_rsc_continuations(content):
        tokens = line.split()
        if not tokens:
            continue
        if line.startswith("/"):
            if any(tok in _RSC_VERBS for tok in tokens[1:]):
                commands.append(line)
            else:
                current_menu = line.rstrip()
        elif current_menu and tokens[0] in _RSC_VERBS:
            commands.append(f"{current_menu} {line}")
    return commands


def _update_quote_state(ch: str, in_quote: str | None, escaped: bool) -> tuple[str | None, bool, bool]:
    if escaped:
        return in_quote, False, True
    if ch == "\\" and in_quote != "'":
        return in_quote, True, True
    if ch in ('"', "'"):
        if in_quote is None:
            return ch, False, True
        if in_quote == ch:
            return None, False, True
    return in_quote, False, False


def _is_selector_open(cmd: str, idx: int, ch: str, depth: int) -> bool:
    return ch == "[" and (depth > 0 or idx == 0 or cmd[idx - 1].isspace())


def _advance_bracket_depth(cmd: str, idx: int, ch: str, depth: int) -> tuple[int, bool, bool]:
    if _is_selector_open(cmd, idx, ch, depth):
        return depth + 1, False, True
    if ch == "]" and depth > 0:
        new_depth = depth - 1
        return new_depth, new_depth == 0, True
    return depth, False, False


def strip_cli_selectors_raw(cmd: str) -> str:
    """Elimina selectores [ find ... ] respetando comillas y escapes antes de shlex.split."""
    out: list[str] = []
    in_quote: str | None = None
    escaped = False
    depth = 0
    for idx, ch in enumerate(cmd):
        in_quote, escaped, handled = _update_quote_state(ch, in_quote, escaped)
        if not handled and in_quote is None:
            depth, add_space, consumed = _advance_bracket_depth(cmd, idx, ch, depth)
            if add_space:
                out.append(" ")
            if consumed:
                continue
        if depth == 0:
            out.append(ch)
    return "".join(out)


def _count_unquoted_brackets(tok: str, in_quote: str | None) -> tuple[int, int, str | None]:
    opens = 0
    closes = 0
    escaped = False
    for ch in tok:
        in_quote, escaped, handled = _update_quote_state(ch, in_quote, escaped)
        if not handled and in_quote is None:
            if ch == "[":
                opens += 1
            elif ch == "]":
                closes += 1
    return opens, closes, in_quote


def strip_cli_selectors(args: list[str]) -> list[str]:
    """Elimina selectores [ find ... ] de una lista de argumentos respetando comillas."""
    cleaned: list[str] = []
    depth = 0
    in_quote: str | None = None
    for tok in args:
        if depth > 0 or (in_quote is None and tok.startswith("[")):
            opens, closes, in_quote = _count_unquoted_brackets(tok, in_quote)
            depth = max(0, depth + opens - closes)
            if depth == 0:
                in_quote = None
            continue
        cleaned.append(tok)
    return cleaned


def split_cli_args(args: list[str]) -> tuple[list[str], dict[str, str]]:
    """Separa argumentos posicionales y pares clave=valor tras depurar selectores."""
    targets: list[str] = []
    kv_params: dict[str, str] = {}
    for tok in strip_cli_selectors(args):
        if "=" in tok and not tok.startswith("="):
            key, val = tok.split("=", 1)
            kv_params[key] = val
        else:
            targets.append(tok)
    return targets, kv_params


def parse_cli_directive(cmd: str) -> tuple[str, str, list[str], dict[str, str]]:
    """Parsea una directiva CLI RouterOS en (menu_path, verb, targets, kv_params)."""
    sanitized_cmd = strip_cli_selectors_raw(cmd)
    try:
        tokens = shlex.split(sanitized_cmd)
    except ValueError:
        tokens = sanitized_cmd.split()
    verb_idx = next((idx for idx, tok in enumerate(tokens) if tok in _RSC_VERBS), -1)
    if verb_idx <= 0:
        return "", "", [], {}
    menu_path = "/" + "/".join(t.lstrip("/") for t in tokens[:verb_idx])
    targets, kv_params = split_cli_args(tokens[verb_idx + 1 :])
    return menu_path, tokens[verb_idx], targets, kv_params


def _normalize_service_patch_body(kv_params: dict[str, str]) -> dict[str, str]:
    patch_body = dict(kv_params)
    disabled_val = patch_body.get("disabled")
    if disabled_val == "yes":
        patch_body["disabled"] = "true"
    elif disabled_val == "no":
        patch_body["disabled"] = "false"
    return patch_body


def _build_service_id_map(srv_list: Any) -> dict[str, str]:
    if not isinstance(srv_list, list):
        return {}
    return {str(s["name"]): str(s.get(".id", s["name"])) for s in srv_list if isinstance(s, dict) and s.get("name")}


async def apply_ip_service_set(client: Any, targets: list[str], kv_params: dict[str, str]) -> str:
    """Aplica /ip/service set preservando la disponibilidad de www-ssl."""
    expanded = [item.strip() for t in targets for item in t.split(",") if item.strip()]
    if not expanded or not kv_params:
        return "skipped"
    patch_body = _normalize_service_patch_body(kv_params)
    id_map = _build_service_id_map(await client.get("/ip/service"))
    is_disabling = patch_body.get("disabled") in ("true", "yes")
    patched = 0
    for svc_name in expanded:
        clean_svc = validate_ros_item_id_value(svc_name, field_name="ip_service")
        if unicodedata.normalize("NFKC", clean_svc).strip().lower() == "www-ssl" and is_disabling:
            continue
        target_id = validate_ros_item_id_value(id_map.get(clean_svc, clean_svc), field_name="ip_service")
        await client.patch(f"/ip/service/{target_id}", json_data=patch_body)
        patched += 1
    return "applied" if patched > 0 else "skipped"


async def _patch_discovered_bridges(client: Any, kv_params: dict[str, str]) -> str:
    bridges = await client.get("/interface/bridge")
    if not isinstance(bridges, list) or not bridges:
        return "skipped"
    for bridge in bridges:
        b_id = str(bridge.get(".id") or bridge.get("name") or "") if isinstance(bridge, dict) else ""
        if b_id:
            clean_bid = validate_ros_item_id_value(b_id, field_name="bridge")
            await client.patch(f"/interface/bridge/{clean_bid}", json_data=kv_params)
    return "applied"


async def apply_bridge_set(client: Any, targets: list[str], kv_params: dict[str, str]) -> str:
    """Aplica /interface/bridge set sobre bridges explícitos o descubiertos."""
    if not kv_params:
        return "skipped"
    if not targets:
        return await _patch_discovered_bridges(client, kv_params)
    for target in targets:
        clean_target = validate_ros_item_id_value(target, field_name="bridge")
        await client.patch(f"/interface/bridge/{clean_target}", json_data=kv_params)
    return "applied"


def _entry_matches_params(entry: dict[str, Any], menu_path: str, kv_params: dict[str, str]) -> bool:
    if menu_path in _UNIQUE_NAME_ADD_MENUS and "name" in kv_params:
        return str(entry.get("name", "")) == str(kv_params["name"])
    return all(str(entry.get(k, "")) == str(v) for k, v in kv_params.items())


def _has_matching_existing(existing: Any, menu_path: str, kv_params: dict[str, str]) -> bool:
    if not isinstance(existing, list):
        return False
    return any(isinstance(entry, dict) and _entry_matches_params(entry, menu_path, kv_params) for entry in existing)


async def apply_collection_add(client: Any, menu_path: str, kv_params: dict[str, str]) -> str:
    """Aplica comandos 'add' idempotentes sobre colecciones RouterOS REST."""
    if not kv_params:
        return "skipped"
    if _has_matching_existing(await client.get(menu_path), menu_path, kv_params):
        return "skipped"
    try:
        await client.put(menu_path, json_data=kv_params)
        return "applied"
    except MikrotikApiError as api_exc:
        msg = str(api_exc).lower()
        if "already" in msg or "exists" in msg:
            return "skipped"
        raise


async def _execute_set_directive(client: Any, menu_path: str, targets: list[str], kv_params: dict[str, str]) -> str:
    if menu_path in _SINGLETON_SET_MENUS:
        if not kv_params:
            return "skipped"
        await client.post(f"{menu_path}/set", json_data=kv_params)
        return "applied"
    if menu_path == "/ip/service":
        return await apply_ip_service_set(client, targets, kv_params)
    if menu_path == "/interface/bridge":
        return await apply_bridge_set(client, targets, kv_params)
    return "unsupported"


async def execute_baseline_directive(client: Any, cmd: str) -> str:
    """Ejecuta una directiva individual de baseline devolviendo applied/skipped/unsupported."""
    menu_path, verb, targets, kv_params = parse_cli_directive(cmd)
    if verb == "set":
        return await _execute_set_directive(client, menu_path, targets, kv_params)
    if verb == "add" and menu_path in _COLLECTION_ADD_MENUS:
        return await apply_collection_add(client, menu_path, kv_params)
    return "unsupported"


def compute_revert_status(applied: int, skipped: int, unsupported: list[str]) -> str:
    """Determina el estado final del auto-revert según los conteos ejecutados."""
    if unsupported and applied == 0:
        return "UNSUPPORTED_BASELINE"
    if unsupported or skipped > 0:
        return "PARTIALLY_REVERTED" if applied > 0 else "NO_CHANGES_APPLIED"
    return "REVERTED_SUCCESSFULLY"


def resolve_revert_telemetry(safe_res: Any) -> tuple[int, int, list[str], str]:
    """Extrae contadores de telemetría desde el resultado de execute_safe_mutation."""
    if not isinstance(safe_res, dict):
        return 0, 0, [], "REVERTED_SUCCESSFULLY"
    if "applied_commands" in safe_res:
        applied = int(safe_res["applied_commands"])
        skipped = int(safe_res.get("skipped_commands", 0))
        unsupported = [str(c) for c in (safe_res.get("unsupported_commands") or [])]
    else:
        applied = int(safe_res.get("applied", 0))
        skipped = 0
        unsupported = []
    return applied, skipped, unsupported, compute_revert_status(applied, skipped, unsupported)


async def apply_revert_baseline(client: Any, baseline_content: str) -> dict[str, Any]:
    """Ejecuta todas las directivas de una plantilla baseline y reporta contadores reales."""
    commands = parse_baseline_commands(baseline_content)
    applied_count = 0
    skipped_count = 0
    unsupported: list[str] = []
    for cmd in commands:
        outcome = await execute_baseline_directive(client, cmd)
        if outcome == "applied":
            applied_count += 1
        elif outcome == "skipped":
            skipped_count += 1
        else:
            unsupported.append(cmd)
    return {
        "applied_commands": applied_count,
        "skipped_commands": skipped_count,
        "unsupported_commands": unsupported,
    }
