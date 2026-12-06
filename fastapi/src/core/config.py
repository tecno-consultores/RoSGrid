# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Configuración global con validación estricta y normalización canónica Unicode NFKC.

import base64
import binascii
import tomllib
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEFAULT_QA_VAULT_KEY = "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY="
_DEFAULT_QA_JWT_SECRET = "qa_jwt_secret_key_for_ephemeral_testing_only"
_DEFAULT_QA_CSRF_SECRET = "qa_csrf_hmac_secret_for_ephemeral_testing_only"


def _read_canonical_version() -> str:
    pyproject_path = Path(__file__).resolve().parents[2] / "pyproject.toml"
    try:
        with pyproject_path.open("rb") as f:
            return str(tomllib.load(f).get("project", {}).get("version") or "1.4.1")
    except OSError:
        return "1.4.1"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    ROSGRID_ENV: str = "development"
    PROJECT_NAME: str = "RoSGrid"
    VERSION: str = Field(default_factory=_read_canonical_version)
    ROSGRID_HTTP_PORT: int = 8080

    # PostgreSQL
    POSTGRES_DB: str = "rosgrid"
    POSTGRES_USER: str = "rosgrid_user"
    POSTGRES_PASSWORD: str = Field(default_factory=str)
    ROSGRID_DATABASE_URL: str = Field(default_factory=str)
    ROSGRID_SYNC_DATABASE_URL: str = Field(default_factory=str)

    # Redis
    REDIS_PASSWORD: str = Field(default_factory=str)
    ROSGRID_REDIS_URL: str = Field(default_factory=str)

    @model_validator(mode="after")
    def _compute_default_urls(self) -> "Settings":
        self.ROSGRID_ENV = self.ROSGRID_ENV.strip().lower()
        self._ensure_database_urls()
        self._ensure_redis_url()
        self._validate_production_secrets()
        return self

    @property
    def is_production(self) -> bool:
        return self.ROSGRID_ENV.strip().lower() == "production"

    @property
    def ENVIRONMENT(self) -> str:
        return self.ROSGRID_ENV

    def _validate_master_vault_key(self) -> None:
        raw_key = (self.ROSGRID_MASTER_VAULT_KEY or "").strip()
        if not raw_key or self.ROSGRID_MASTER_VAULT_KEY == _DEFAULT_QA_VAULT_KEY or len(raw_key) < 32:
            raise ValueError(
                "Seguridad Crítica: ROSGRID_MASTER_VAULT_KEY no puede usar el valor QA por defecto ni medir <32 caracteres en ROSGRID_ENV=production."
            )
        try:
            decoded = base64.b64decode(raw_key, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError(
                "Seguridad Crítica: ROSGRID_MASTER_VAULT_KEY debe ser Base64 válido de exactamente 32 bytes."
            ) from exc
        if len(decoded) != 32:
            raise ValueError(
                "Seguridad Crítica: ROSGRID_MASTER_VAULT_KEY debe decodificar exactamente 32 bytes (256 bits)."
            )

    def _validate_production_secrets(self) -> None:
        env = self.ROSGRID_ENV.strip().lower()
        if env in {"development", "local", "test", "qa"} or env.startswith(("test_", "qa_")):
            return
        self._validate_master_vault_key()
        if (
            not self.ROSGRID_JWT_SECRET_KEY
            or self.ROSGRID_JWT_SECRET_KEY == _DEFAULT_QA_JWT_SECRET
            or len(self.ROSGRID_JWT_SECRET_KEY.strip()) < 32
        ):
            raise ValueError(
                "Seguridad Crítica: ROSGRID_JWT_SECRET_KEY no puede usar el valor QA por defecto ni medir <32 caracteres en ROSGRID_ENV=production."
            )
        if (
            not self.ROSGRID_CSRF_HMAC_SECRET
            or self.ROSGRID_CSRF_HMAC_SECRET == _DEFAULT_QA_CSRF_SECRET
            or len(self.ROSGRID_CSRF_HMAC_SECRET.strip()) < 32
        ):
            raise ValueError(
                "Seguridad Crítica: ROSGRID_CSRF_HMAC_SECRET no puede usar el valor QA por defecto ni medir <32 caracteres en ROSGRID_ENV=production."
            )

    def _ensure_database_urls(self) -> None:
        if not self.ROSGRID_DATABASE_URL:
            auth = (
                f"{self.POSTGRES_USER}:{self.POSTGRES_PASSWORD}@"
                if self.POSTGRES_PASSWORD
                else f"{self.POSTGRES_USER}@"
            )
            self.ROSGRID_DATABASE_URL = f"postgresql+asyncpg://{auth}rosgrid_db:5432/{self.POSTGRES_DB}"
        if not self.ROSGRID_SYNC_DATABASE_URL:
            auth = (
                f"{self.POSTGRES_USER}:{self.POSTGRES_PASSWORD}@"
                if self.POSTGRES_PASSWORD
                else f"{self.POSTGRES_USER}@"
            )
            self.ROSGRID_SYNC_DATABASE_URL = f"postgresql://{auth}rosgrid_db:5432/{self.POSTGRES_DB}"

    def _ensure_redis_url(self) -> None:
        if not self.ROSGRID_REDIS_URL:
            auth = f":{self.REDIS_PASSWORD}@" if self.REDIS_PASSWORD else ""
            self.ROSGRID_REDIS_URL = f"redis://{auth}rosgrid_redis:6379/0"

    # Criptografía y Políticas DISA ASD STIG V6R5 / OWASP DevGuide (Spec 68)
    ROSGRID_MASTER_VAULT_KEY: str = _DEFAULT_QA_VAULT_KEY
    ROSGRID_JWT_SECRET_KEY: str = _DEFAULT_QA_JWT_SECRET
    ROSGRID_CSRF_HMAC_SECRET: str = _DEFAULT_QA_CSRF_SECRET
    ROSGRID_REFRESH_TOKEN_GRACE_PERIOD_SECONDS: int = 5
    ROSGRID_MAX_LOGIN_ATTEMPTS: int = 3
    ROSGRID_LOGIN_LOCKOUT_SECONDS: int = 900
    ROSGRID_LOGIN_IP_RATE_LIMIT: int = 15
    ROSGRID_LOGIN_IP_RATE_WINDOW_SECONDS: int = 60
    ROSGRID_ADMIN_IDLE_TIMEOUT_SECONDS: int = 600
    ROSGRID_USER_IDLE_TIMEOUT_SECONDS: int = 900
    ROSGRID_PASSWORD_HISTORY_GENERATIONS: int = 5
    ROSGRID_FORWARDED_ALLOW_IPS: str = "127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"

    # MikroTik & Operaciones
    ROSGRID_MIKROTIK_TIMEOUT_SECONDS: int = 10
    ROSGRID_SAFEMODE_ROLLBACK_SECONDS: int = 60
    ROSGRID_BACKUP_RETENTION_DAYS: int = 30
    ROSGRID_BACKGROUND_POLL_INTERVAL_SECONDS: int = 180
    ROSGRID_SUBSCRIBER_ICMP_PROBE_ENABLED: bool = True
    ROSGRID_MIKROTIK_FETCH_VERIFY_TLS: bool = True

    # Model Context Protocol (MCP)
    ROSGRID_MCP_ENABLED: bool = False
    ROSGRID_MCP_RATE_LIMIT_PER_MIN: int = 30
    ROSGRID_MCP_READ_RATE_LIMIT_PER_MIN: int = 60
    ROSGRID_MCP_MUTATION_RATE_LIMIT_PER_MIN: int = 15

    # Syslog & Telemetría Prometheus (Spec 35 / Spec 119)
    ROSGRID_SYSLOG_PORT: int = 5514
    ROSGRID_PROMETHEUS_SCRAPE_TOKEN: str = ""
    ROSGRID_PROMETHEUS_QUERY_URL: str = ""
    ROSGRID_PROMETHEUS_QUERY_TOKEN: str = ""

    # Fuentes Oficiales de Boletines y Vulnerabilidades CVE
    ROSGRID_CVE_PRIMARY_SOURCE: str = "https://mikrotik.com/supportsec"
    ROSGRID_CVE_RSS_SOURCE: str = "https://cdn.mikrotik.com/web-assets/supportsec/rss.xml"
    ROSGRID_CVE_NVD_SEARCH_SOURCE: str = "https://nvd.nist.gov/vuln/search?keyword=mikrotik&resultType=records"
    ROSGRID_CVE_NVD_API_URL: str = "https://services.nvd.nist.gov/rest/json/cves/2.0"
    ROSGRID_CVE_NVD_API_KEY: str | None = None
    ROSGRID_CVE_NVD_SYNC_ENABLED: bool = True
    ROSGRID_CVE_NVD_RESULTS_PER_PAGE: int = 200

    # Telemetría Anónima de Instancias Activas (Spec 55 / Hito 27.18 — Opt-In por defecto en Spec 113)
    ROSGRID_TELEMETRY_BEACON_ENABLED: bool = False
    ROSGRID_TELEMETRY_BEACON_URL: str = "https://rosgrid.net/api/telemetry/heartbeat"
    ROSGRID_TELEMETRY_BEACON_INTERVAL_SECONDS: int = 21600

    # Comprobación Pasiva de Nuevas Versiones en GitHub Releases (Solo Notificación — Cero Auto-Update)
    ROSGRID_VERSION_CHECK_ENABLED: bool = True
    ROSGRID_GITHUB_RELEASES_API_URL: str = "https://api.github.com/repos/tecno-consultores/RoSGrid/releases/latest"
    ROSGRID_VERSION_CHECK_INTERVAL_SECONDS: int = 21600

    # Diagnóstico Unificado y Conector SIEM Multi-Protocolo del ISP (Spec 72 / Hito 29)
    ROSGRID_DIAGNOSTIC_LOG_RING_SIZE: int = 1000
    ROSGRID_SIEM_FORWARDER_TIMEOUT_SECONDS: int = 5

    # Configuración de Orígenes Cruzados (CORS) y Despliegue Separado
    ROSGRID_CORS_ORIGINS: str = "*"
    ROSGRID_CROSS_ORIGIN_COOKIES: bool = False
    ROSGRID_OUTBOUND_ALLOWED_CIDRS: str = ""
    ROSGRID_TRUSTED_PROXIES: list[str] = [
        "127.0.0.0/8",
        "::1/128",
        "172.16.0.0/12",
    ]

    @property
    def outbound_allowed_cidrs_list(self) -> list[str]:
        if not self.ROSGRID_OUTBOUND_ALLOWED_CIDRS:
            return []
        return [c.strip() for c in self.ROSGRID_OUTBOUND_ALLOWED_CIDRS.split(",") if c.strip()]

    @property
    def cors_origins_list(self) -> list[str]:
        if not self.ROSGRID_CORS_ORIGINS or self.ROSGRID_CORS_ORIGINS.strip() == "*":
            return ["*"]
        return [o.strip() for o in self.ROSGRID_CORS_ORIGINS.split(",") if o.strip()]


settings = Settings()


def is_dev_environment(env_name: str | None = None) -> bool:
    """Determina si el entorno activo corresponde a desarrollo, local, test o QA (staging/production -> False)."""
    clean = (env_name if env_name is not None else settings.ROSGRID_ENV).strip().lower()
    return clean in {"development", "local", "test", "qa"} or clean.startswith(("qa", "test"))
