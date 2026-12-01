# ⚙️ Backend FastAPI — RoSGrid (`rosgrid-backend`)

Backend asíncrono multi-tenant de **RoSGrid** para la administración centralizada, observabilidad en tiempo real y endurecimiento de flotas **MikroTik RouterOS v7.13+** bajo el estándar corporativo **QA 11X DevSecOps** (licencia `GPL-3.0-only`).

---

## 1. Arquitectura Interna (`fastapi/src/`)

| Paquete | Responsabilidad Principal |
| :--- | :--- |
| `src/main.py` | Arranque de FastAPI (`ORJSONResponse`), middlewares de seguridad (`SecurityHeadersMiddleware`, `CSRFProtectionMiddleware`, `IdempotencyMiddleware`), ocultamiento estricto de Swagger/OpenAPI en `ROSGRID_ENV=production` y endpoint `/health` + `/metrics`. |
| `src/core/` | Configuración Pydantic (`config.py`), cifrado `AES-256-GCM` con AAD por tenant y Argon2id (`crypto.py`), protección anti-SSRF (`ssrf.py`), auditoría forense WORM encadenada con `SHA-256` (`audit.py`) y autenticación/RBAC. |
| `src/db/` | Motor SQLAlchemy 2.0 asíncrono (`asyncpg`), sesiones aisladas por tenant mediante `SET LOCAL app.current_tenant_id` (`get_tenant_db_session`) y validación de **Row Level Security (RLS)**. |
| `src/models/` | 26 tablas ORM totales (`tenants` + 25 tablas multi-tenant con `tenant_id` y políticas `ENABLE`/`FORCE ROW LEVEL SECURITY` en PostgreSQL 17). |
| `src/schemas/` | Esquemas estrictos Pydantic v2 (`ConfigDict(extra="forbid")`) para validación de contratos REST y JSON-RPC 2.0. |
| `src/mikrotik/` | Conector HTTP/REST v7 (`/rest/*`) con pooling TLS, pinning de huellas SSL **TOFU**, motor de **Safe Mode (60s Dead Man's Switch)** y resolución de clientes desde la bóveda. |
| `src/services/` | Lógica de dominio desacoplada: multiplexor WebSocket bajo demanda (`telemetry_multiplexer.py`), motor CVE NIST NVD (`cve_matcher.py`), topología L2 MNDP/LLDP (`topology_l2.py`), diagnóstico y reenvío SIEM (`diagnostics_and_siem.py`) y actualizaciones PoE-aware (`poe_aware_upgrade.py`). |
| `src/workers/` | Runner asíncrono (`src/workers/runner.py`): monitor de salud de routers, colector Syslog UDP (`5514`), rotación programada de bóveda, polling escalonado de abonados, respaldos nocturnos `.rsc`, verificación pasiva de versiones y despacho de alertas. |
| `src/api/v1/` | Endpoints REST (`/api/v1/*`), WebSockets (`/ws/v1/*`), flujo **Maker-Checker** (`HTTP 202` / `approvals.py`) y servidor **MCP v2 JSON-RPC 2.0** (`POST /api/v1/mcp` con 36 herramientas, 12 Prompts y 4 Resources para `SERVICE_ACCOUNT` + CIDR). |

---

## 2. Migraciones de Base de Datos (Alembic)

Las migraciones residen en `fastapi/migrations/versions/` (configuradas en `fastapi/alembic.ini`). En contenedores de despliegue, `fastapi/scripts/entrypoint.sh` adquiere un bloqueo distribuido `pg_advisory_lock(948271605)` antes de ejecutar `alembic upgrade head`, evitando carreras entre réplicas.

- **Invariante de paridad ORM:** Toda modificación en `src/models/` debe ir acompañada de su migración con `revision <= 32` caracteres y validarse mediante:

```bash
docker run --rm --network none -u "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "$(pwd):/workspace:ro" -w /workspace sinfallas/base-python-uv:3.15 \
  python3 .agents/scripts/verify_alembic_orm_parity.py
```

---

## 3. Variables de Entorno Críticas

Todas las variables se documentan en [`.env.example`](../.env.example). En `ROSGRID_ENV=production`, el arranque aborta (*Fail-Closed*) si las llaves criptográficas usan valores de ejemplo o miden menos de 32 caracteres:

- **Puertos y Red:** `ROSGRID_WEB_PORT` (`8085`, alias legado `ROSGRID_HTTP_PORT`), `ROSGRID_CORS_ORIGINS` (`http://localhost:8085`), `ROSGRID_SYSLOG_PORT` (`5514`), `ROSGRID_OUTBOUND_ALLOWED_CIDRS`.
- **Base de Datos y KeyDB:** `ROSGRID_DATABASE_URL`, `ROSGRID_SYNC_DATABASE_URL`, `ROSGRID_REDIS_URL` (o `POSTGRES_*` / `REDIS_*`).
- **Criptografía y Sesión:** `ROSGRID_MASTER_VAULT_KEY`, `ROSGRID_JWT_SECRET_KEY`, `ROSGRID_CSRF_HMAC_SECRET`, `ROSGRID_MAX_LOGIN_ATTEMPTS` (`3`), `ROSGRID_LOGIN_LOCKOUT_SECONDS` (`900`).
- **MCP, CVE, SIEM y Diagnóstico:** `ROSGRID_MCP_ENABLED`, `ROSGRID_MCP_RATE_LIMIT_PER_MIN` (`30`), `ROSGRID_CVE_NVD_SYNC_ENABLED`, `ROSGRID_CVE_NVD_API_URL`, `ROSGRID_CVE_NVD_API_KEY`, `ROSGRID_CVE_NVD_RESULTS_PER_PAGE`, `ROSGRID_VERSION_CHECK_ENABLED`, `ROSGRID_GITHUB_RELEASES_API_URL`, `ROSGRID_VERSION_CHECK_INTERVAL_SECONDS`, `ROSGRID_DIAGNOSTIC_LOG_RING_SIZE` (`1000`), `ROSGRID_SIEM_FORWARDER_TIMEOUT_SECONDS` (`5`).

---

## 4. Ejecución de Pruebas y Calidad en Docker (`Regla Cero`)

**Nunca** instales dependencias ni ejecutes `pytest`, `ruff`, `mypy` o `uv` directamente en el host. Usa exclusivamente los objetivos en Docker desde la raíz o desde `fastapi/`:

```bash
# Desde la raíz del repositorio
make build-local       # Construye sinfallas/rosgrid-backend:local-test
make test-backend      # Pytest unitario con cobertura >= 95% (sin integración)
make qa-integration    # Pruebas de integración reales contra PostgreSQL 17 RLS
make lint              # Ruff (check + format) + Mypy --strict

# Desde fastapi/ usando docker-compose.qa.yml
make qa-lint           # Ruff + Mypy --strict + Radon (promedio Grado A) + Bandit + pip-audit
make qa-unit           # Pruebas unitarias >= 95%
make qa-integration    # PostgreSQL 17 + Alembic + pruebas de integración RLS
make qa-bdd            # Contratos Karate Labs API (fastapi/test/api_test.feature)
```
