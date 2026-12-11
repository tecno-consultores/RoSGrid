# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Cliente HTTP asíncrono para la REST API de RouterOS v7+ con pool compartido y soporte TOFU."""

import asyncio
import logging
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote

import httpx

from src.core.config import settings
from src.core.ssrf import verify_router_host_ssrf_async
from src.mikrotik.ssl_tofu import MikrotikClientError as MikrotikClientError
from src.mikrotik.ssl_tofu import (
    MikrotikSSLError,
    SSLTrustStatus,
    compute_der_sha256_fingerprint,
    create_tofu_ssl_context,
    evaluate_ssl_fingerprint,
    extract_peer_ssl_fingerprint,
)

logger = logging.getLogger(__name__)


class MikrotikConnectionError(MikrotikClientError):
    """Error de conectividad de red con el router MikroTik."""


class MikrotikTimeoutError(MikrotikClientError):
    """Tiempo de espera agotado al comunicarse con el router MikroTik."""


class MikrotikAuthFailedError(MikrotikClientError):
    """Error de autenticación HTTP Basic (401 Unauthorized) con el router MikroTik."""


class MikrotikApiError(MikrotikClientError):
    """Error devuelto por la REST API de RouterOS (códigos 4xx/5xx)."""

    def __init__(self, status_code: int, message: str, detail: Any = None) -> None:
        self.status_code = status_code
        self.message = message
        self.detail = detail
        super().__init__(f"RouterOS REST API Error [{status_code}]: {message}")


class _TOFUStreamWrapper:
    """Envoltorio de stream TCP/TLS que verifica la huella DER antes de transmitir HTTP."""

    def __init__(self, inner: Any, verify_der_cb: Callable[[bytes], None]) -> None:
        self._inner = inner
        self._verify_der_cb = verify_der_cb

    async def start_tls(self, *args: Any, **kwargs: Any) -> Any:
        tls_stream = await self._inner.start_tls(*args, **kwargs)
        ssl_obj = tls_stream.get_extra_info("ssl_object")
        der_cert = ssl_obj.getpeercert(binary_form=True) if ssl_obj is not None else None
        if not isinstance(der_cert, bytes) or not der_cert:
            await tls_stream.aclose()
            raise MikrotikSSLError("El handshake TLS no expuso certificado DER verificable (fail-closed)")
        try:
            self._verify_der_cb(der_cert)
        except Exception:
            await tls_stream.aclose()
            raise
        return tls_stream

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class _TOFUNetworkBackend:
    """Backend de red para httpx/httpcore que aplica verificación TOFU pre-transmisión."""

    def __init__(self, inner: Any, verify_der_cb: Callable[[bytes], None]) -> None:
        self._inner = inner
        self._verify_der_cb = verify_der_cb

    async def connect_tcp(self, *args: Any, **kwargs: Any) -> Any:
        stream = await self._inner.connect_tcp(*args, **kwargs)
        return _TOFUStreamWrapper(stream, self._verify_der_cb)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


@dataclass
class _PooledTargetClient:
    """Entrada del pool compartido por destino (event loop, base_url, verify_key)."""

    loop: asyncio.AbstractEventLoop
    client: httpx.AsyncClient
    semaphore: asyncio.Semaphore
    expected_fp: str | None = None
    created_at: float = field(default_factory=time.monotonic)
    last_used_at: float = field(default_factory=time.monotonic)
    in_flight: int = 0
    draining: bool = False


_SHARED_CLIENT_POOL: OrderedDict[tuple[int, str, str], _PooledTargetClient] = OrderedDict()
_PER_TARGET_CONCURRENCY = 4
_CLIENT_POOL_MAX_SIZE = 256
_CLIENT_POOL_TTL_SECONDS = 300.0


def _verify_der_against_fingerprint(der_cert: bytes, expected_fp: str | None) -> None:
    if not expected_fp:
        return
    evaluate_ssl_fingerprint(
        observed_fp=compute_der_sha256_fingerprint(der_cert),
        pinned_fp=expected_fp,
        trust_status=SSLTrustStatus.TRUSTED_PINNED.value,
    )


def _is_entry_expired(entry: _PooledTargetClient, now: float) -> bool:
    return (now - entry.last_used_at) > _CLIENT_POOL_TTL_SECONDS


def _collect_evictable_client(
    entry: _PooledTargetClient,
    current_loop: asyncio.AbstractEventLoop,
    evicted: list[httpx.AsyncClient],
) -> None:
    """Marca la entrada como draining y solo la cierra inmediatamente si in_flight == 0 (REQ-004)."""
    entry.draining = True
    if entry.in_flight > 0:
        return
    if entry.loop is current_loop and not entry.loop.is_closed() and not entry.client.is_closed:
        evicted.append(entry.client)


def _prune_stale_pool_entries(current_loop: asyncio.AbstractEventLoop) -> list[httpx.AsyncClient]:
    now = time.monotonic()
    evicted: list[httpx.AsyncClient] = []
    stale_keys = [
        key
        for key, entry in list(_SHARED_CLIENT_POOL.items())
        if entry.loop.is_closed() or entry.client.is_closed or (_is_entry_expired(entry, now) and entry.in_flight == 0)
    ]
    for key in stale_keys:
        entry = _SHARED_CLIENT_POOL.pop(key, None)
        if entry is not None:
            _collect_evictable_client(entry, current_loop, evicted)
    return evicted


def _evict_lru_if_full(current_loop: asyncio.AbstractEventLoop, evicted: list[httpx.AsyncClient]) -> None:
    while len(_SHARED_CLIENT_POOL) >= _CLIENT_POOL_MAX_SIZE:
        lru_key = next(iter(_SHARED_CLIENT_POOL))
        entry = _SHARED_CLIENT_POOL.pop(lru_key, None)
        if entry is not None:
            _collect_evictable_client(entry, current_loop, evicted)


async def _close_evicted_clients(clients: list[httpx.AsyncClient]) -> None:
    for client in clients:
        try:
            await client.aclose()
        except Exception as exc:
            logger.debug("Error cerrando cliente HTTP expulsado del pool: %s", exc)


class MikrotikRestClient:
    """Cliente HTTP asíncrono optimizado para RouterOS v7.13+ REST API (/rest/*)."""

    def __init__(
        self,
        host: str,
        port: int = 443,
        username: str = "",
        password: str = "",  # nosec B107
        previous_password: str | None = None,
        pending_password: str | None = None,
        ssl_pinned_fingerprint: str | None = None,
        timeout: float = 10.0,
        use_ssl: bool = True,
    ) -> None:
        if not use_ssl and str(getattr(settings, "ROSGRID_ENV", "")).strip().lower() == "production":
            raise ValueError("Conexiones HTTP en texto claro hacia RouterOS están prohibidas en producción (REQ-004).")
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.previous_password = previous_password
        self.pending_password = pending_password
        self.ssl_pinned_fingerprint = ssl_pinned_fingerprint
        self.timeout = timeout
        self.use_ssl = use_ssl
        self._ssl_verified = False
        self._observed_fingerprint: str | None = None
        self._client: httpx.AsyncClient | None = None
        self._pool_entry: _PooledTargetClient | None = None
        self._owns_client = True
        self.tenant_id: Any = None
        self.router_id: Any = None

    def _get_base_url(self) -> str:
        scheme = "https" if self.use_ssl else "http"
        host_fmt = f"[{self.host}]" if ":" in self.host and not self.host.startswith("[") else self.host
        return f"{scheme}://{host_fmt}:{self.port}/rest"

    def _build_url(self, endpoint: str) -> str:
        clean_endpoint = endpoint.strip("/")
        raw_path = unicodedata.normalize("NFKC", unquote(clean_endpoint.split("?", 1)[0].split("#", 1)[0]))
        if "\\" in raw_path or "//" in raw_path or any(seg in {".", ".."} for seg in raw_path.split("/") if seg):
            raise ValueError(f"Endpoint RouterOS REST inválido o sospechoso: '{endpoint}'")
        return f"{self._get_base_url()}/{clean_endpoint}"

    async def ensure_ssl_verified(self) -> str | None:
        """Verifica la huella SHA-256 del certificado TLS contra la huella pinned antes de enviar credenciales."""
        await verify_router_host_ssrf_async(self.host, resolve_dns=True)
        if not self.use_ssl or self._ssl_verified:
            return self._observed_fingerprint

        observed = await extract_peer_ssl_fingerprint(
            host=self.host,
            port=self.port,
            timeout=min(self.timeout, 4.0),
        )
        trust_status = (
            SSLTrustStatus.TRUSTED_PINNED.value if self.ssl_pinned_fingerprint else SSLTrustStatus.PENDING_TOFU.value
        )
        fp, _, _ = evaluate_ssl_fingerprint(
            observed_fp=observed,
            pinned_fp=self.ssl_pinned_fingerprint,
            trust_status=trust_status,
        )
        self._observed_fingerprint = fp
        self._ssl_verified = True
        return self._observed_fingerprint

    def _verify_der_bytes(self, der_cert: bytes) -> None:
        """Compara la huella DER recibida en el handshake contra la fijada antes de enviar Basic Auth."""
        expected_fp = self._observed_fingerprint or self.ssl_pinned_fingerprint
        if not expected_fp:
            return
        evaluate_ssl_fingerprint(
            observed_fp=compute_der_sha256_fingerprint(der_cert),
            pinned_fp=expected_fp,
            trust_status=SSLTrustStatus.TRUSTED_PINNED.value,
        )

    def _pool_verify_key(self) -> str:
        if not self.use_ssl:
            return "plain"
        return self._observed_fingerprint or self.ssl_pinned_fingerprint or "tofu"

    def _build_pooled_httpx_client(self, entry_holder: list[_PooledTargetClient]) -> httpx.AsyncClient:
        ssl_ctx = create_tofu_ssl_context() if self.use_ssl else None
        limits = httpx.Limits(
            max_keepalive_connections=_PER_TARGET_CONCURRENCY,
            max_connections=100,
            keepalive_expiry=60.0,
        )
        transport = httpx.AsyncHTTPTransport(verify=ssl_ctx if ssl_ctx else False, limits=limits)
        if self.use_ssl:
            pool = getattr(transport, "_pool", None)
            inner_backend = getattr(pool, "_network_backend", None)
            if pool is None or inner_backend is None:
                raise RuntimeError(
                    "Invariante TOFU fail-closed: httpx.AsyncHTTPTransport no expone _pool._network_backend "
                    "para validación de certificado pre-transmisión (REQ-004)."
                )

            def _verify_cb(der_cert: bytes) -> None:
                fp = entry_holder[0].expected_fp if entry_holder else None
                _verify_der_against_fingerprint(der_cert, fp)

            pool._network_backend = _TOFUNetworkBackend(inner_backend, _verify_cb)
        return httpx.AsyncClient(
            transport=transport,
            timeout=httpx.Timeout(self.timeout),
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        )

    def _reuse_existing_pool_entry(
        self,
        pool_key: tuple[int, str, str],
        loop: asyncio.AbstractEventLoop,
        expected_fp: str | None,
    ) -> _PooledTargetClient | None:
        existing = _SHARED_CLIENT_POOL.get(pool_key)
        if existing is None or existing.loop is not loop or existing.client.is_closed:
            return None
        if expected_fp and not existing.expected_fp:
            existing.expected_fp = expected_fp
        existing.last_used_at = time.monotonic()
        if isinstance(_SHARED_CLIENT_POOL, OrderedDict):
            _SHARED_CLIENT_POOL.move_to_end(pool_key)
        return existing

    def _acquire_pool_entry_with_evictions(self) -> tuple[_PooledTargetClient, list[httpx.AsyncClient]]:
        loop = asyncio.get_running_loop()
        evicted = _prune_stale_pool_entries(loop)
        verify_key = self._pool_verify_key()
        pool_key = (id(loop), self._get_base_url(), verify_key)
        expected_fp = self._observed_fingerprint or self.ssl_pinned_fingerprint
        existing = self._reuse_existing_pool_entry(pool_key, loop, expected_fp)
        if existing is not None:
            return existing, evicted
        _evict_lru_if_full(loop, evicted)
        entry_holder: list[_PooledTargetClient] = []
        http_client = self._build_pooled_httpx_client(entry_holder)
        entry = _PooledTargetClient(
            loop=loop,
            client=http_client,
            semaphore=asyncio.Semaphore(_PER_TARGET_CONCURRENCY),
            expected_fp=expected_fp,
        )
        entry_holder.append(entry)
        _SHARED_CLIENT_POOL[pool_key] = entry
        return entry, evicted

    def _get_or_create_pool_entry(self) -> _PooledTargetClient:
        entry, _ = self._acquire_pool_entry_with_evictions()
        return entry

    async def _get_client_and_semaphore(self) -> tuple[httpx.AsyncClient, asyncio.Semaphore | None]:
        if (
            self._client is not None
            and not self._client.is_closed
            and (self._pool_entry is None or not self._pool_entry.draining)
        ):
            if self._pool_entry is not None:
                self._pool_entry.last_used_at = time.monotonic()
            sem = self._pool_entry.semaphore if self._pool_entry is not None else None
            return self._client, sem
        entry, evicted = self._acquire_pool_entry_with_evictions()
        self._client = entry.client
        self._pool_entry = entry
        self._owns_client = False
        if evicted:
            await _close_evicted_clients(evicted)
        return entry.client, entry.semaphore

    async def _get_client(self) -> httpx.AsyncClient:
        client, _ = await self._get_client_and_semaphore()
        return client

    def _parse_response_body(self, response: httpx.Response) -> Any:
        if response.status_code == 204 or not response.content:
            return None
        try:
            return response.json()
        except (ValueError, TypeError) as exc:
            logger.debug("Respuesta REST no-JSON desde %s (status=%s): %s", self.host, response.status_code, exc)
            return response.text

    def _handle_error_status(self, response: httpx.Response) -> None:
        body = self._parse_response_body(response)
        error_msg = body.get("detail", body) if isinstance(body, dict) else str(body)
        if response.status_code == 401:
            raise MikrotikAuthFailedError(f"Autenticación fallida con {self.username}@{self.host}")
        raise MikrotikApiError(
            status_code=response.status_code,
            message=str(error_msg),
            detail=body,
        )

    def _verify_response_stream_der(self, resp: httpx.Response) -> None:
        """Verifica el certificado DER del stream de respuesta si el transporte lo expone."""
        expected_fp = self._observed_fingerprint or self.ssl_pinned_fingerprint
        if not (self.use_ssl and expected_fp and isinstance(getattr(resp, "extensions", None), dict)):
            return
        net_stream = resp.extensions.get("network_stream")
        if net_stream is None or not hasattr(net_stream, "get_extra_info"):
            return
        ssl_obj = net_stream.get_extra_info("ssl_object")
        if ssl_obj is None or not hasattr(ssl_obj, "getpeercert"):
            return
        der_cert = ssl_obj.getpeercert(binary_form=True)
        if isinstance(der_cert, bytes) and der_cert:
            self._verify_der_bytes(der_cert)

    async def _raw_send(
        self,
        method: str,
        url: str,
        password: str,
        params: dict[str, Any] | None = None,
        json_data: Any = None,
        timeout: float | None = None,
    ) -> httpx.Response:
        if self.use_ssl and not self._ssl_verified:
            await self.ensure_ssl_verified()
        client, sem = await self._get_client_and_semaphore()
        active_entry = self._pool_entry
        if active_entry is not None:
            active_entry.in_flight += 1
        auth = httpx.BasicAuth(username=self.username, password=password)
        effective_timeout = timeout if timeout is not None else self.timeout
        try:
            req_kwargs: dict[str, Any] = {
                "method": method,
                "url": url,
                "auth": auth,
                "params": params,
                "json": json_data,
            }
            if timeout is not None:
                req_kwargs["timeout"] = effective_timeout
            if sem is not None:
                async with sem:
                    resp = await client.request(**req_kwargs)
            else:
                resp = await client.request(**req_kwargs)
            self._verify_response_stream_der(resp)
            return resp
        except httpx.TimeoutException as exc:
            raise MikrotikTimeoutError(f"Timeout en {method} {url} tras {effective_timeout}s") from exc
        except (httpx.NetworkError, httpx.TransportError, httpx.HTTPError) as exc:
            raise MikrotikConnectionError(f"Error de red al conectar a {self.host}:{self.port}: {exc}") from exc
        finally:
            if active_entry is not None:
                active_entry.in_flight = max(0, active_entry.in_flight - 1)
                if active_entry.draining and active_entry.in_flight == 0 and not active_entry.client.is_closed:
                    await _close_evicted_clients([active_entry.client])

    async def _execute_with_auth_fallback(
        self,
        method: str,
        url: str,
        params: dict[str, Any] | None = None,
        json_data: Any = None,
        timeout: float | None = None,
    ) -> httpx.Response:
        raw_kwargs: dict[str, Any] = {
            "method": method,
            "url": url,
            "password": self.password,
            "params": params,
            "json_data": json_data,
        }
        if timeout is not None:
            raw_kwargs["timeout"] = timeout
        response = await self._raw_send(**raw_kwargs)
        if response.status_code != 401:
            return response

        for label, candidate in (
            ("previous_password", self.previous_password),
            ("pending_password", self.pending_password),
        ):
            if not candidate:
                continue
            logger.warning(
                "HTTP 401 recibido para %s@%s. Intentando fallback con %s",
                self.username,
                self.host,
                label,
            )
            raw_kwargs["password"] = candidate
            response = await self._raw_send(**raw_kwargs)
            if response.status_code != 401:
                return response
        return response

    async def request(
        self,
        method: str,
        endpoint: str,
        params: dict[str, Any] | None = None,
        json_data: Any = None,
        timeout: float | None = None,
    ) -> Any:
        """Ejecuta una petición HTTP a la REST API garantizando TOFU SSL y manejo de errores."""
        await self.ensure_ssl_verified()
        url = self._build_url(endpoint)
        fb_kwargs: dict[str, Any] = {
            "method": method,
            "url": url,
            "params": params,
            "json_data": json_data,
        }
        if timeout is not None:
            fb_kwargs["timeout"] = timeout
        response = await self._execute_with_auth_fallback(**fb_kwargs)
        if response.is_error:
            self._handle_error_status(response)
        return self._parse_response_body(response)

    async def get(
        self,
        endpoint: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> Any:
        """Obtiene un recurso o lista de recursos (GET)."""
        if timeout is not None:
            return await self.request("GET", endpoint, params=params, timeout=timeout)
        return await self.request("GET", endpoint, params=params)

    async def put(
        self,
        endpoint: str,
        json_data: Any = None,
        *,
        timeout: float | None = None,
    ) -> Any:
        """Crea un nuevo recurso en RouterOS v7 (PUT)."""
        if timeout is not None:
            return await self.request("PUT", endpoint, json_data=json_data, timeout=timeout)
        return await self.request("PUT", endpoint, json_data=json_data)

    async def patch(
        self,
        endpoint: str,
        json_data: Any = None,
        *,
        timeout: float | None = None,
    ) -> Any:
        """Modifica un recurso existente por su .id (PATCH)."""
        if timeout is not None:
            return await self.request("PATCH", endpoint, json_data=json_data, timeout=timeout)
        return await self.request("PATCH", endpoint, json_data=json_data)

    async def delete(
        self,
        endpoint: str,
        *,
        timeout: float | None = None,
    ) -> Any:
        """Elimina un recurso existente por su .id (DELETE)."""
        if timeout is not None:
            return await self.request("DELETE", endpoint, timeout=timeout)
        return await self.request("DELETE", endpoint)

    async def post(
        self,
        endpoint: str,
        json_data: Any = None,
        *,
        timeout: float | None = None,
    ) -> Any:
        """Ejecuta comandos o acciones CLI en RouterOS v7 (POST)."""
        if timeout is not None:
            return await self.request("POST", endpoint, json_data=json_data, timeout=timeout)
        return await self.request("POST", endpoint, json_data=json_data)

    async def close(self) -> None:
        """Libera la referencia al cliente HTTP (cierra el handle si no es compartido)."""
        if self._client is not None:
            if self._owns_client and not self._client.is_closed:
                await self._client.aclose()
            self._client = None
            self._pool_entry = None

    async def __aenter__(self) -> "MikrotikRestClient":
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        await self.close()


async def close_all_mikrotik_clients() -> None:
    """Cierra los clientes httpx compartidos del loop actual (y purga entradas ya cerradas)."""
    try:
        running_loop = asyncio.get_running_loop()
    except RuntimeError:
        running_loop = None

    keys_to_remove = [
        key
        for key, entry in list(_SHARED_CLIENT_POOL.items())
        if (running_loop is not None and entry.loop is running_loop) or entry.loop.is_closed() or entry.client.is_closed
    ]
    for key in keys_to_remove:
        entry = _SHARED_CLIENT_POOL.pop(key, None)
        if (
            entry is not None
            and running_loop is not None
            and entry.loop is running_loop
            and not entry.loop.is_closed()
            and not entry.client.is_closed
        ):
            try:
                await entry.client.aclose()
            except Exception as exc:
                logger.debug("Error cerrando cliente MikroTik del pool compartido: %s", exc)
