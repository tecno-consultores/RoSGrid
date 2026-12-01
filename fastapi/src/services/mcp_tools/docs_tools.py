# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Herramientas documentales MCP (índice oficial MikroTik v7, caché KeyDB, Anti-SSRF y carga de SKILL.md)."""

import hashlib
import json
import logging
import re
import urllib.parse
from pathlib import Path
from typing import Any

import httpx
from fastapi import HTTPException, status

from src.core.ssrf import is_safe_outbound_url_async
from src.redis_layer.client import get_redis_client
from src.services.mcp_tools.helpers import parse_int_arg

logger = logging.getLogger(__name__)

_MIKROTIK_DOCS_BASE = "https://manual.mikrotik.com"
_MIKROTIK_LLMS_INDEX_URL = f"{_MIKROTIK_DOCS_BASE}/llms.txt"
_INDEX_CACHE_KEY = "mcp:docs:mikrotik:index"
_INDEX_CACHE_TTL_SECONDS = 86400
_PAGE_CACHE_TTL_SECONDS = 604800
_MAX_INDEX_BYTES = 2 * 1024 * 1024
_MAX_PAGE_BYTES = 1024 * 1024
_DOCS_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
_LLMS_LINK_RE = re.compile(
    r"\[([^\]]+)\]\((https://manual\.mikrotik\.com/docs/[^\s)]+|/docs/[^\s)]+)\)(?:\s*[:\-–]\s*(.*))?"
)

CANONICAL_MIKROTIK_DOCS_INDEX: list[dict[str, str]] = [
    {
        "title": "REST API in RouterOS v7",
        "category": "CLI Reference & API",
        "path": "/docs/cli-reference/rest-api.md",
        "url": "https://manual.mikrotik.com/docs/cli-reference/rest-api.md",
        "summary": "Referencia oficial de endpoints HTTPS /rest/*, verbos GET/POST/PATCH/PUT/DELETE, menús singleton (/set) y .proplist/.query.",
        "content": (
            "# RouterOS v7 REST API Reference\n"
            "- Requiere RouterOS v7.13+ (política `rest-api` obligatoria).\n"
            "- Los menús singleton (ej. `/rest/ip/dns`, `/rest/system/identity`) se actualizan con `POST /rest/<menu>/set`.\n"
            "- Las colecciones admiten filtrado mediante `?.query` y proyección con `.proplist`.\n"
            "- Para exportar configuración `/rest/export` con `file=...`, el grupo de usuario requiere el permiso `ftp` además de `read,write,api,rest-api,test,reboot,policy,sensitive`."
        ),
    },
    {
        "title": "BGP in RouterOS v7 (Templates, Connections & Filters)",
        "category": "Routing and Networking Protocols",
        "path": "/docs/cli-reference/routing/bgp/connection.md",
        "url": "https://manual.mikrotik.com/docs/cli-reference/routing/bgp/connection.md",
        "summary": "Configuración de sesiones BGP v7 en /routing/bgp/connection, templates, filtros de ruta en /routing/filter/rule y TCP-MD5/AO.",
        "content": (
            "# RouterOS v7 BGP Connection & Templates\n"
            "- Ruta REST: `/rest/routing/bgp/connection` y `/rest/routing/bgp/template`.\n"
            "- Sesiones activas: `/rest/routing/bgp/session`.\n"
            "- Seguridad CIS: habilitar `tcp-md5-key` y definir `input.filter` / `output.filter`."
        ),
    },
    {
        "title": "OSPFv2 and OSPFv3 in RouterOS v7",
        "category": "Routing and Networking Protocols",
        "path": "/docs/user-guides/routing-and-networking-protocols/unicast/ospf.md",
        "url": "https://manual.mikrotik.com/docs/user-guides/routing-and-networking-protocols/unicast/ospf.md",
        "summary": "Instancias OSPF unificadas v2/v3, áreas y plantillas de interfaz (/routing/ospf/interface-template) con autenticación SHA-256.",
        "content": (
            "# RouterOS v7 OSPF Unicast Routing\n"
            "- Ruta REST: `/rest/routing/ospf/instance`, `/rest/routing/ospf/area` y `/rest/routing/ospf/interface-template`.\n"
            "- Vecinos activos: `/rest/routing/ospf/neighbor`.\n"
            "- Endurecimiento: configurar `auth=sha256` en `/routing/ospf/interface-template`."
        ),
    },
    {
        "title": "Firewall Filter, NAT, Mangle and RAW in RouterOS v7",
        "category": "Firewall and Quality of Service",
        "path": "/docs/firewall-and-quality-of-service/firewall/filter.md",
        "url": "https://manual.mikrotik.com/docs/firewall-and-quality-of-service/firewall/filter.md",
        "summary": "Cadenas input/forward/output, tabla RAW prerouting para mitigación DDoS/Bogons, listas de direcciones y FastTrack selectivo.",
        "content": (
            "# RouterOS v7 Firewall Filter & RAW\n"
            "- Rutas REST: `/rest/ip/firewall/filter`, `/rest/ip/firewall/nat`, `/rest/ip/firewall/raw`, `/rest/ip/firewall/address-list`.\n"
            "- Regla crítica: toda modificación desde agentes IA se enruta por `rosgrid_propose_network_change` con Maker-Checker y Safe Mode 60s."
        ),
    },
    {
        "title": "Securing Your Router (CIS & MikroTik Hardening)",
        "category": "Getting Started & Security",
        "path": "/docs/getting-started/securing-your-router.md",
        "url": "https://manual.mikrotik.com/docs/getting-started/securing-your-router.md",
        "summary": "Guía oficial de endurecimiento: deshabilitar telnet/ftp/www/api, restringir subredes WinBox/SSH, cerrar Open DNS y limitar MNDP.",
        "content": (
            "# Securing Your MikroTik RouterOS v7\n"
            "- Deshabilitar servicios en texto claro en `/ip/service` (`telnet`, `ftp`, `www`, `api`).\n"
            "- Restringir `address` en `winbox`, `ssh` y `www-ssl`.\n"
            "- Configurar `/ip/dns set allow-remote-requests=no` o filtrar UDP/TCP 53 en WAN."
        ),
    },
    {
        "title": "Simple Queues, PCQ and QoS Traffic Shaping",
        "category": "Firewall and Quality of Service",
        "path": "/docs/firewall-and-quality-of-service/queues/simple-queues.md",
        "url": "https://manual.mikrotik.com/docs/firewall-and-quality-of-service/queues/simple-queues.md",
        "summary": "Gestión de ancho de banda por abonado en /queue/simple, ráfagas (burst-limit/threshold/time) y prioridad 1-8.",
        "content": (
            "# Simple Queues & QoS in RouterOS v7\n"
            "- Ruta REST: `/rest/queue/simple`.\n"
            "- Formato `max-limit`: `<upload>/<download>` (ej. `50M/100M` o `64k/64k` en aislamiento técnico)."
        ),
    },
]


def _build_default_skill_candidate_paths() -> tuple[Path, ...]:
    resolved = Path(__file__).resolve()
    candidates: list[Path] = []
    for parent in resolved.parents:
        repo_skill = parent / ".agents" / "skills" / "rosgrid-noc-operator" / "SKILL.md"
        if repo_skill not in candidates:
            candidates.append(repo_skill)
        api_skill = parent / "api" / "v1" / "SKILL.md"
        if api_skill not in candidates:
            candidates.append(api_skill)
    candidates.append(Path("/opt/rosgrid/skills/rosgrid-noc-operator/SKILL.md"))
    return tuple(candidates)


DEFAULT_SKILL_CANDIDATE_PATHS: tuple[Path, ...] = _build_default_skill_candidate_paths()

EMBEDDED_SKILL_FALLBACK = """---
name: rosgrid-noc-operator
description: Operador NOC Autónomo para MikroTik RouterOS v7 con RoSGrid
---
# Operador NOC Autónomo para RoSGrid (MikroTik RouterOS v7)
Consulta https://github.com/tecno-consultores/RoSGrid para la documentación oficial.
"""


def _score_doc_item(item: dict[str, str], tokens: list[str], category_filter: str) -> int | None:
    if category_filter and category_filter not in item["category"].lower():
        return None
    title_lower = item["title"].lower()
    title_words = set(re.findall(r"[a-z0-9]+", title_lower))
    haystack = f"{title_lower} {item['category']} {item['summary']} {item['path']}".lower()
    score = sum(3 if tok in title_words else (2 if tok in title_lower else 1) for tok in tokens if tok in haystack)
    return score if (score > 0 or not tokens) else None


def handle_search_mikrotik_docs(args: dict[str, Any]) -> dict[str, Any]:
    """Busca en el índice canónico oficial de RouterOS v7."""
    query = str(args.get("query") or "").strip()
    if not query:
        raise HTTPException(status_code=400, detail="El parámetro query es requerido")
    category_filter = str(args.get("category") or "").strip().lower()
    max_results = min(max(parse_int_arg(args.get("max_results"), "max_results", 5), 1), 10)
    tokens = [t.lower() for t in query.split() if t.strip()]

    scored: list[tuple[int, dict[str, str]]] = [
        (score, item)
        for item in CANONICAL_MIKROTIK_DOCS_INDEX
        if (score := _score_doc_item(item, tokens, category_filter)) is not None
    ]
    if not scored:
        scored = [(1, item) for item in CANONICAL_MIKROTIK_DOCS_INDEX]
    scored.sort(key=lambda pair: pair[0], reverse=True)
    results = [{k: doc[k] for k in ("title", "category", "path", "url", "summary")} for _, doc in scored[:max_results]]
    return {
        "query": query,
        "total_matches": len(results),
        "source": "https://manual.mikrotik.com/llms.txt",
        "results": results,
    }


def normalize_mikrotik_doc_path(raw_target: str) -> str:
    """Normaliza rutas documentales aplicando política estricta anti-SSRF y anti-traversal."""
    target = raw_target.strip()
    if not target or ".." in target:
        raise HTTPException(status_code=400, detail="Ruta o URL documental inválida por política anti-SSRF")
    if target.startswith(("http://", "https://")):
        if not target.startswith("https://manual.mikrotik.com/docs/"):
            raise HTTPException(
                status_code=400,
                detail="Política anti-SSRF: solo se permite consultar https://manual.mikrotik.com/docs/",
            )
        target = target.replace("https://manual.mikrotik.com", "", 1)
    if not target.startswith("/docs/"):
        target = f"/docs/{target.lstrip('/')}"
    return target


def handle_get_mikrotik_doc_topic(args: dict[str, Any]) -> dict[str, Any]:
    """Devuelve el Markdown oficial de un tópico documental MikroTik."""
    norm_path = normalize_mikrotik_doc_path(str(args.get("doc_path_or_url") or ""))
    max_chars = min(max(parse_int_arg(args.get("max_characters"), "max_characters", 8000), 256), 32000)

    matched = next((d for d in CANONICAL_MIKROTIK_DOCS_INDEX if d["path"] == norm_path), None)
    if not matched:
        matched = next(
            (d for d in CANONICAL_MIKROTIK_DOCS_INDEX if norm_path.rstrip(".md") in d["path"]),
            None,
        )
    if not matched:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Tópico de documentación MikroTik no encontrado en el índice: {norm_path}",
        )
    return {
        "path": norm_path,
        "url": f"https://manual.mikrotik.com{norm_path}",
        "title": matched["title"],
        "category": matched["category"],
        "content_markdown": matched["content"][:max_chars],
        "truncated": len(matched["content"]) > max_chars,
    }


def _parse_llms_txt_index(raw_text: str) -> list[dict[str, str]]:
    """Extrae entradas estructuradas desde https://manual.mikrotik.com/llms.txt."""
    entries: list[dict[str, str]] = []
    current_category = "RouterOS v7 Official Docs"
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if line.startswith("#"):
            heading = line.lstrip("#").strip()
            if heading:
                current_category = heading
            continue
        match = _LLMS_LINK_RE.search(line)
        if not match:
            continue
        title, raw_link, desc = match.groups()
        path = raw_link.replace(_MIKROTIK_DOCS_BASE, "", 1) if raw_link.startswith(_MIKROTIK_DOCS_BASE) else raw_link
        if not path.startswith("/docs/"):
            continue
        entries.append(
            {
                "title": title.strip(),
                "category": current_category,
                "path": path,
                "url": f"{_MIKROTIK_DOCS_BASE}{path}",
                "summary": (desc or title).strip(),
            }
        )
    return entries


async def _validate_mikrotik_docs_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or (parsed.hostname or "").lower() != "manual.mikrotik.com":
        raise HTTPException(
            status_code=400,
            detail="Política anti-SSRF: solo se permite consultar https://manual.mikrotik.com",
        )
    if not await is_safe_outbound_url_async(url, allow_private_cidrs=[]):
        raise HTTPException(
            status_code=400,
            detail="URL documental bloqueada por política anti-SSRF",
        )


async def _fetch_live_docs_index() -> list[dict[str, str]] | None:
    redis = get_redis_client()
    try:
        cached = await redis.get(_INDEX_CACHE_KEY)
        if cached:
            raw_str = cached.decode("utf-8") if isinstance(cached, bytes) else str(cached)
            parsed_cached = json.loads(raw_str)
            if isinstance(parsed_cached, list) and parsed_cached:
                return [item for item in parsed_cached if isinstance(item, dict)]
    except Exception as exc:
        logger.debug("Cache miss/error en KeyDB para índice MikroTik docs: %s", exc)

    try:
        await _validate_mikrotik_docs_url(_MIKROTIK_LLMS_INDEX_URL)
        async with httpx.AsyncClient(timeout=_DOCS_TIMEOUT, follow_redirects=False) as client:
            resp = await client.get(_MIKROTIK_LLMS_INDEX_URL)
        if resp.status_code != 200 or len(resp.content) > _MAX_INDEX_BYTES:
            return None
        parsed_entries = _parse_llms_txt_index(resp.text)
        if parsed_entries:
            try:
                await redis.set(_INDEX_CACHE_KEY, json.dumps(parsed_entries), ex=_INDEX_CACHE_TTL_SECONDS)
            except Exception as cache_exc:
                logger.debug("No se pudo cachear índice MikroTik docs en KeyDB: %s", cache_exc)
            return parsed_entries
    except HTTPException:
        raise
    except Exception as exc:
        logger.debug("Fallback a índice offline MikroTik docs (llms.txt no alcanzable): %s", exc)
    return None


async def handle_search_mikrotik_docs_async(args: dict[str, Any]) -> dict[str, Any]:
    """Busca en el índice oficial MikroTik v7 (llms.txt + KeyDB TTL 24h) con fallback offline."""
    query = str(args.get("query") or "").strip()
    if not query:
        raise HTTPException(status_code=400, detail="El parámetro query es requerido")
    category_filter = str(args.get("category") or "").strip().lower()
    max_results = min(max(parse_int_arg(args.get("max_results"), "max_results", 5), 1), 10)
    tokens = [t.lower() for t in query.split() if t.strip()]

    live_entries = await _fetch_live_docs_index()
    source_entries = live_entries if live_entries else CANONICAL_MIKROTIK_DOCS_INDEX

    scored: list[tuple[int, dict[str, str]]] = [
        (score, item)
        for item in source_entries
        if (score := _score_doc_item(item, tokens, category_filter)) is not None
    ]
    if not scored and not live_entries:
        scored = [(1, item) for item in source_entries]
    scored.sort(key=lambda pair: pair[0], reverse=True)
    results = [
        {k: str(doc.get(k, "")) for k in ("title", "category", "path", "url", "summary")}
        for _, doc in scored[:max_results]
    ]
    return {
        "query": query,
        "total_matches": len(results),
        "source": _MIKROTIK_LLMS_INDEX_URL,
        "results": results,
    }


def _match_canonical_doc(norm_path: str) -> dict[str, str] | None:
    matched = next((d for d in CANONICAL_MIKROTIK_DOCS_INDEX if d["path"] == norm_path), None)
    if not matched:
        matched = next(
            (d for d in CANONICAL_MIKROTIK_DOCS_INDEX if norm_path.rstrip(".md") in d["path"]),
            None,
        )
    return matched


async def handle_get_mikrotik_doc_topic_async(args: dict[str, Any]) -> dict[str, Any]:
    """Obtiene el Markdown oficial desde KeyDB/manual.mikrotik.com con fallback determinista."""
    norm_path = normalize_mikrotik_doc_path(str(args.get("doc_path_or_url") or ""))
    max_chars = min(max(parse_int_arg(args.get("max_characters"), "max_characters", 8000), 256), 32000)
    page_hash = hashlib.sha256(norm_path.encode("utf-8")).hexdigest()
    cache_key = f"mcp:docs:mikrotik:page:{page_hash}"
    redis = get_redis_client()

    try:
        cached = await redis.get(cache_key)
        if cached:
            raw_str = cached.decode("utf-8") if isinstance(cached, bytes) else str(cached)
            cached_obj = json.loads(raw_str)
            if isinstance(cached_obj, dict) and cached_obj.get("content_markdown"):
                md = str(cached_obj["content_markdown"])
                return {
                    "path": norm_path,
                    "url": f"{_MIKROTIK_DOCS_BASE}{norm_path}",
                    "title": str(cached_obj.get("title") or norm_path),
                    "category": str(cached_obj.get("category") or "RouterOS v7 Docs"),
                    "content_markdown": md[:max_chars],
                    "truncated": len(md) > max_chars,
                }
    except Exception as exc:
        logger.debug("Cache miss/error en KeyDB para página MikroTik %s: %s", norm_path, exc)

    remote_url = f"{_MIKROTIK_DOCS_BASE}{norm_path}"
    await _validate_mikrotik_docs_url(remote_url)
    try:
        async with httpx.AsyncClient(timeout=_DOCS_TIMEOUT, follow_redirects=False) as client:
            resp = await client.get(remote_url)
        if resp.status_code == 200 and len(resp.content) <= _MAX_PAGE_BYTES and resp.text.strip():
            md_text = resp.text
            first_heading = next(
                (ln.lstrip("#").strip() for ln in md_text.splitlines() if ln.strip().startswith("#")),
                norm_path.rsplit("/", 1)[-1],
            )
            cache_payload = {"title": first_heading, "category": "RouterOS v7 Docs", "content_markdown": md_text}
            try:
                await redis.set(cache_key, json.dumps(cache_payload), ex=_PAGE_CACHE_TTL_SECONDS)
            except Exception as cache_exc:
                logger.debug("No se pudo cachear página MikroTik docs '%s' en KeyDB: %s", norm_path, cache_exc)
            return {
                "path": norm_path,
                "url": remote_url,
                "title": first_heading,
                "category": "RouterOS v7 Docs",
                "content_markdown": md_text[:max_chars],
                "truncated": len(md_text) > max_chars,
            }
    except HTTPException:
        raise
    except Exception as exc:
        logger.debug("Fallback a tópico offline MikroTik %s: %s", norm_path, exc)

    return handle_get_mikrotik_doc_topic(args)


def load_skill_markdown(candidate_paths: tuple[Path, ...] | None = None) -> str:
    """Carga el contenido de SKILL.md desde las rutas candidatas o retorna el fallback embebido."""
    paths = DEFAULT_SKILL_CANDIDATE_PATHS if candidate_paths is None else candidate_paths
    for candidate in paths:
        if candidate.is_file():
            try:
                return candidate.read_text(encoding="utf-8")
            except OSError:
                continue
    return EMBEDDED_SKILL_FALLBACK
