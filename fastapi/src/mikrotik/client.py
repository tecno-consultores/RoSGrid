# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Cliente HTTP asíncrono para la REST API de RouterOS v7+ con soporte TOFU y fallback de credenciales."""

import logging
from collections.abc import Callable
from typing import Any

import httpx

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

    def __init__(self, status_code: int, message: str, detail: Any = None):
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


class MikrotikRestClient:
    """Cliente HTTP asíncrono optimizado para RouterOS v7.13+ REST API (/rest/*)."""

    def __init__(
        self,
        host: str,
        port: int = 443,
        username: str = "",
        password: str = "",  # nosec B107
        previous_password: str | None = None,
        ssl_pinned_fingerprint: str | None = None,
        timeout: float = 10.0,
        use_ssl: bool = True,
    ):
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.previous_password = previous_password
        self.ssl_pinned_fingerprint = ssl_pinned_fingerprint
        self.timeout = timeout
        self.use_ssl = use_ssl
        self._ssl_verified = False
        self._observed_fingerprint: str | None = None
        self._client: httpx.AsyncClient | None = None
        self.tenant_id: Any = None
        self.router_id: Any = None

    def _get_base_url(self) -> str:
        scheme = "https" if self.use_ssl else "http"
        host_fmt = f"[{self.host}]" if ":" in self.host and not self.host.startswith("[") else self.host
        return f"{scheme}://{host_fmt}:{self.port}/rest"

    def _build_url(self, endpoint: str) -> str:
        clean_endpoint = endpoint.strip("/")
        return f"{self._get_base_url()}/{clean_endpoint}"

    async def ensure_ssl_verified(self) -> str | None:
        """Verifica la huella SHA-256 del certificado TLS contra la huella pinned antes de enviar credenciales."""
        await verify_router_host_ssrf_async(self.host, resolve_dns=True)
        if not self.use_ssl or self._ssl_verified:
            return self._observed_fingerprint

        observed = await extract_peer_ssl_fingerprint(
            host=self.host,
            port=self.port,
            timeout=self.timeout,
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

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            ssl_ctx = create_tofu_ssl_context() if self.use_ssl else None
            limits = httpx.Limits(max_keepalive_connections=20, max_connections=100, keepalive_expiry=60.0)
            transport = httpx.AsyncHTTPTransport(verify=ssl_ctx if ssl_ctx else False, limits=limits)
            pool = getattr(transport, "_pool", None)
            inner_backend = getattr(pool, "_network_backend", None)
            if self.use_ssl and pool is not None and inner_backend is not None:
                pool._network_backend = _TOFUNetworkBackend(inner_backend, self._verify_der_bytes)
            self._client = httpx.AsyncClient(
                transport=transport,
                timeout=httpx.Timeout(self.timeout),
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                },
            )
        return self._client

    def _parse_response_body(self, response: httpx.Response) -> Any:
        if response.status_code == 204 or not response.content:
            return None
        try:
            return response.json()
        except Exception:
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
        if self.use_ssl and (self._client is None or self._client.is_closed):
            self._ssl_verified = False
            await self.ensure_ssl_verified()
        client = await self._get_client()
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
            resp = await client.request(**req_kwargs)
            self._verify_response_stream_der(resp)
            return resp
        except httpx.TimeoutException as exc:
            raise MikrotikTimeoutError(f"Timeout en {method} {url} tras {effective_timeout}s") from exc
        except (httpx.NetworkError, httpx.TransportError, httpx.HTTPError) as exc:
            raise MikrotikConnectionError(f"Error de red al conectar a {self.host}:{self.port}: {exc}") from exc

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
        if response.status_code != 401 or not self.previous_password:
            return response

        logger.warning(
            "HTTP 401 recibido para %s@%s. Intentando fallback con previous_password",
            self.username,
            self.host,
        )
        raw_kwargs["password"] = self.previous_password
        fallback_res = await self._raw_send(**raw_kwargs)
        return fallback_res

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
        """Cierra el cliente HTTP subyacente y libera recursos."""
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    async def __aenter__(self) -> "MikrotikRestClient":
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        await self.close()


async def close_all_mikrotik_clients() -> None:
    """Cierra cualquier cliente o pool activo de RouterOS en el ciclo de vida del proceso."""
    pass
