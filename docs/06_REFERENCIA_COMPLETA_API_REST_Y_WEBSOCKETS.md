# 06 — Referencia Completa de la API REST y WebSockets

> **Nota de Seguridad de Producción y Certificación QA:**  
> En cumplimiento del estándar de endurecimiento de RoSGrid, la documentación interactiva Swagger UI (`/docs`), ReDoc (`/redoc`) y la especificación abierta OpenAPI (`/openapi.json`) están **deshabilitadas de forma estricta e inmutable en entornos productivos** (`ROSGRID_ENV=production`). Este documento constituye la especificación formal de las interfaces REST y WebSockets del sistema (**403 rutas registradas en FastAPI**, verificadas mediante `.agents/scripts/verify_no_orphan_api_endpoints.py`).  
> Los contratos operativos están certificados con la suite de pruebas BDD de caja negra de **Karate Labs** (`fastapi/test/api_test.feature`, **195 escenarios BDD activos** más 1 escenario `@ignore` de subflujo multi-tenant).

---

## 1. Convenciones de Comunicación, Seguridad y Cabeceras

```mermaid
flowchart TD
    Client["Cliente HTTP (Navegador / Agente IA / M2M)"] --> Nginx["Nginx Reverse Proxy (:8085 -> :8080)"]
    Nginx --> RateLimit{"KeyDB Rate Limiter<br>(60 read / 15 mut req/min MCP)"}
    RateLimit -->|Excedido| HTTP429["HTTP 429 Too Many Requests"]
    RateLimit -->|Aprobado| AuthCheck{"Middleware de Autenticación"}
    
    AuthCheck -->|Cookie __Host-rg_at| ValidateJWT["Validar JWT + Anti-CSRF Token"]
    AuthCheck -->|Bearer Token| ValidateM2M["Validar Bearer + CIDR Whitelist"]
    
    ValidateJWT --> CheckKill{"¿Sesión en Kill-Switch?"}
    ValidateM2M --> CheckKill
    
    CheckKill -->|Revocada| HTTP401["HTTP 401 Unauthorized"]
    CheckKill -->|Activa| InjectRLS["Inyectar RLS Context:<br>SET LOCAL app.current_tenant_id = :id"]
    
    InjectRLS --> PydanticVal{"Validación Pydantic v2<br>(extra='forbid')"}
    PydanticVal -->|Inválido| HTTP422["HTTP 422 Sanitizado en Producción"]
    PydanticVal -->|Válido| RBAC{"Matriz RBAC (11 Roles)"}
    
    RBAC -->|No Autorizado| HTTP403["HTTP 403 Forbidden"]
    RBAC -->|Autorizado| MakerChecker{"¿Mutación Crítica?"}
    
    MakerChecker -->|Sí + Rol Intermedio| HTTP202["HTTP 202 Accepted (Encolado PENDING)"]
    MakerChecker -->|No / Aprobado| Execution["Ejecución en MikroTik v7 + Safe Mode (60s)"]
    Execution --> AuditLog["Firma en Bitácora WORM (SHA-256 + BRIN)"]
    AuditLog --> HTTP200["HTTP 200 / 201 OK"]
```

### 1.1 Esquemas de Autenticación

1. **Acceso de Usuarios y Operadores Web (Navegador):**
   - **Cookie Segura:** `__Host-rg_at` (o `rg_at` en testing): `HttpOnly; Secure; SameSite=Strict; Path=/`.
   - **Cabecera Anti-CSRF:** En peticiones mutantes (`POST`, `PUT`, `PATCH`, `DELETE`) es obligatoria la cabecera `X-CSRF-Token`.
2. **Acceso Máquina a Máquina (M2M) y Agentes IA (`SERVICE_ACCOUNT`):**
   - **Cabecera Authorization:** `Authorization: Bearer <TOKEN_JWT_VALIDO>`
   - **Validación de IP de Origen:** La dirección IP del cliente se verifica forzosamente contra la lista blanca CIDR asociada a la cuenta de servicio (`allowed_cidr_list`).

### 1.2 Idempotencia en Mutaciones Sensibles

Para prevenir la duplicación accidental de reglas o peticiones por cortes transitorios de red, los endpoints de mutación aceptan la cabecera opcional:

```http
Idempotency-Key: 018f23a4-8b1c-7e3f-912a-456789abcdef (UUIDv7)
```

RoSGrid almacena la respuesta en KeyDB durante 120 segundos. Las peticiones idénticas subsiguientes devuelven inmediatamente la respuesta cacheada sin re-ejecutar el comando en el MikroTik.

### 1.3 Códigos de Estado HTTP Estándar

| Código HTTP | Significado en RoSGrid |
| :--- | :--- |
| `200 OK` | Operación de lectura o mutación directa completada exitosamente. |
| `201 Created` | Recurso creado exitosamente (ej. nuevo usuario, router o respaldo generado). |
| `202 Accepted` | **Freno Maker-Checker Activo:** La mutación crítica ha sido interceptada y encolada en `approval_requests` (`status: PENDING`) en espera de autorización humana. |
| `401 Unauthorized` | Sesión no provista, token expirado, cookie inválida o sesión revocada por Kill-Switch. |
| `403 Forbidden` | Rol RBAC insuficiente, router no autorizado en la matriz de permisos o IP no autorizada en CIDR whitelist. |
| `404 Not Found` | Router, usuario, respaldo o recurso REST no encontrado en el Tenant actual. |
| `409 Conflict` | Conflicto de unicidad (ej. nombre de usuario, IP de router o nombre de regla duplicado). |
| `413 Payload Too Large` | Carga de archivo excede el límite máximo permitido (ej. CSV de inventario > 2 MB). |
| `422 Unprocessable` | Validación fallida de esquema Pydantic v2 (en producción `ROSGRID_ENV=production` se sanitiza a un mensaje genérico para evitar fuga de estructura interna). |
| `429 Too Many Requests` | Límite de tasa excedido en KeyDB (ej. más de 60 req/min en lecturas o 15 req/min en mutaciones del endpoint MCP). |

---

## 2. Catálogo de Endpoints REST (`/api/v1/*`)

### 2.1 Autenticación y Sesiones (`/api/v1/auth`, `/api/v1/sessions`)

#### `GET /api/v1/auth/bootstrap-status`

- **Roles:** Público.
- **Propósito:** Determinar si el sistema requiere inicialización del primer usuario (`COUNT(users) == 0`) y si el auto-registro público está habilitado en KeyDB.
- **Salida (200):**

```json
{
  "is_bootstrapped": true,
  "tenants_count": 1,
  "users_count": 1,
  "registration_enabled": true,
  "message": "Sistema ya inicializado"
}
```

#### `POST /api/v1/auth/bootstrap`

- **Roles:** Público (restringido exclusivamente a cuando `COUNT(users) == 0`; si ya existen usuarios responde `403 Forbidden`).
- **Propósito:** Crear atómicamente la Organización Principal y el usuario `SUPERADMIN_GLOBAL` inicial.
- **Entrada:**

```json
{
  "tenant_name": "Empresa Principal",
  "tenant_slug": "master",
  "admin_username": "superadmin",
  "admin_email": "admin@empresa.com",
  "admin_password": "ClaveSegura2026!#1",
  "admin_full_name": "Super Administrador"
}
```

- **Salida (201 Created):**

```json
{
  "status": "success",
  "tenant_id": "uuid",
  "tenant_slug": "master",
  "admin_id": "uuid",
  "admin_username": "superadmin",
  "totp_secret": "JBSWY3DPEHPK3PXP",
  "totp_provisioning_uri": "otpauth://totp/RoSGrid:admin@empresa.com?secret=...",
  "backup_codes": ["A1B2C3D4", "E5F6G7H8", "..."],
  "message": "Super Administrador y Tenant Principal creados exitosamente."
}
```

#### `POST /api/v1/auth/register`

- **Roles:** Público (sujeto al flag en KeyDB `rg:config:public_registration_enabled`).
- **Propósito:** Solicitar registro como nuevo operador. Crea la cuenta en estado `is_active = false` (`PENDING_APPROVAL`). Cualquier intento de login previo a aprobación responderá `403 Forbidden`.
- **Entrada:**

```json
{
  "tenant_slug": "isp-local",
  "username": "tecnico_redes",
  "email": "tecnico@isp.net",
  "full_name": "Carlos Rodríguez",
  "password": "ClaveTecnico2026!#1"
}
```

- **Salida (201 Created):**

```json
{
  "status": "PENDING_APPROVAL",
  "message": "Tu cuenta fue creada exitosamente y se encuentra pendiente de aprobación por el Administrador.",
  "user_id": "uuid",
  "username": "tecnico_redes",
  "is_active": false
}
```

#### `POST /api/v1/auth/login`

- **Roles:** Público.
- **Entrada:** `{"tenant_slug": "isp-local", "username_or_email": "tecnico_redes", "password": "secure_password"}`
- **Salida (200 con Desafío 2FA):** `{"next_step": "VERIFY_2FA_TOTP", "challenge_id": "uuid", "expires_in_seconds": 180}`.
- **Salida (403 Forbidden para Cuenta Pendiente):** `{"detail": "Tu cuenta está pendiente de aprobación por el Administrador. No puedes ingresar hasta que sea autorizada y se te asigne un rol."}`.

#### `POST /api/v1/auth/2fa/verify`

- **Roles:** Público (con `challenge_id` válido emitido tras `/login` o `/bootstrap`).
- **Entrada:** `{"challenge_id": "uuid", "totp_code": "123456"}`
- **Salida (200):** Establece cookies de sesión (`__Host-rg_at`, `__Secure-rg_rt` o `rg_at` en desarrollo) y devuelve `AuthSessionResponse` (`{"access_token": "...", "user": UserProfileResponse, "features": {...27 claves TENANT_FEATURE_DEFAULTS...}}`).

#### `GET /api/v1/auth/me`

- **Roles:** Cualquier usuario interactivo autenticado (`typ == "access"`). Si la petición incluye la cabecera `X-RoSGrid-Passive-Poll: 1`, valida el idle timeout STIG sin renovar `last_activity_at`.
- **Salida (200 — `UserProfileResponse`):** Retorna `id`, `username`, `email`, `full_name`, `role`, `tenant_id`, `tenant_slug`, `tenant_name`, `has_all_routers_access`, `totp_enabled`, `feature_flags_override`, `assigned_router_ids`, `features` (las **27 claves exactas de `TENANT_FEATURE_DEFAULTS`**, incluyendo `cpu_warning_threshold_pct`, `cpu_critical_threshold_pct` y `cpu_sustained_cycles`), `last_login_at` y `last_login_ip`.

#### `POST /api/v1/auth/2fa/confirm-enrollment`

- **Roles:** Público (con `challenge_id` válido en estado `ENROLL_2FA_REQUIRED`).
- **Propósito:** Confirma el enrolamiento inicial del segundo factor TOTP (tras escanear el código QR en `/bootstrap` o en el primer acceso del operador), activa `totp_enabled = true` en PostgreSQL y emite la sesión autenticada completa.
- **Exclusiones de Middleware:** Exento de `Idempotency-Key` y `X-CSRF-Token` al operar sobre un desafío pre-autenticado.
- **Entrada (`Verify2FARequest`):** `{"challenge_id": "uuid", "totp_code": "123456"}`
- **Salida (200 OK — `AuthSessionResponse`):** Emite las cookies seguras de sesión y retorna el perfil del usuario autenticado junto con los Feature Flags del tenant.

#### `POST /api/v1/auth/logout`

- **Roles:** Todos los usuarios interactivos autenticados (excluye `SERVICE_ACCOUNT`).
- **Salida (200):** Invalida la sesión en KeyDB y elimina la cookie.

#### `POST /api/v1/auth/session-closing` *(Cierre Efímero de Pestaña/Navegador con Período de Gracia)*

- **Propósito:** Notificación asíncrona disparada por el cliente vía `navigator.sendBeacon` o `fetch` con `keepalive: true` ante el evento WHATWG `pagehide` al cerrarse la última pestaña activa del operador.
- **Roles:** Usuarios autenticados (sesión activa vía cookie `__Host-rg_at` o token Bearer).
- **Entrada (JSON / Blob Beacon):**
  ```json
  {
    "session_id": "current",
    "client_timestamp": 1729814400000
  }
  ```
- **Salida (202 Accepted):**
  ```json
  {
    "status": "grace_period_initiated",
    "session_id": "d043f112-28e4-...",
    "grace_period_seconds": 35
  }
  ```
- **Mecánica de Seguridad y Resiliencia:**
  - Clave efímera en KeyDB `rg:{tenant}:sess_closing:{session_id}` con TTL de 35 segundos e inserción en el sorted set `closing_sessions_queue`.
  - Si el cliente envía `"session_id": "current"`, el backend resuelve automáticamente el identificador real de sesión (`sid`) a partir de los claims de la cookie `__Host-rg_at` / `rg_at`.
  - Excluido de validaciones CSRF e Idempotency-Key para permitir el envío nativo por el motor Beacon del navegador.
  - Cancelación reactiva incondicional si el usuario realiza cualquier petición autenticada o abre un canal WebSocket dentro de los 35s (frecuente en recargas F5 y reconexiones de red).
  - Recolección desatendida por el worker `session_lifecycle_worker` que tras 35s revoca la sesión y genera el registro de auditoría WORM `SESSION_CLOSED_ON_DISCONNECT`.
  - Si el usuario reabre el navegador después de haber expirado la sesión, `httpClient.ts` (`clearPersistedSessionStorage`), `useAuthStore.ts` (evento `rosgrid:session-expired`) y el guard `router.beforeEach` purgan atómicamente `rosgrid_user`, `rosgrid_csrf` y `rosgrid_session_id` de `localStorage`, evitando bucles de redirección entre `/login?reason=session_expired` e `/inventory`.

#### `POST /api/v1/auth/switch-tenant` *(Conmutador Rápido de Contexto de Tenant para SuperAdmin)*

- **Propósito:** Permite a un operador con rol `SUPERADMIN_GLOBAL` conmutar atómicamente de empresa sin cerrar sesión ni perder el estado de autenticación.
- **Roles:** Estrictamente reservado a `SUPERADMIN_GLOBAL`. Cualquier otro rol es denegado con HTTP `403 Forbidden`.
- **Entrada (JSON):**
  ```json
  {
    "target_tenant_id": "c1234567-89ab-cdef-0123-456789abcdef",
    "target_tenant_slug": "empresa-norte"
  }
  ```
  *(Debe especificarse al menos `target_tenant_id` o `target_tenant_slug`)*
- **Salida (200 OK):**
  ```json
  {
    "access_token": "eyJhbGciOi...",
    "token_type": "bearer",
    "tenant_id": "c1234567-89ab-cdef-0123-456789abcdef",
    "tenant_slug": "empresa-norte",
    "tenant_name": "Telecomunicaciones del Norte C.A.",
    "role": "SUPERADMIN_GLOBAL",
    "switched": true
  }
  ```
- **Mecánica de Seguridad y Auditoría:**
  - Actualiza de forma atómica en KeyDB la sesión activa (`session_id`), re-asociándola al nuevo `tenant_id` y renovando el TTL.
  - Emite un nuevo JWT firmado con los nuevos claims de tenant y actualiza las cookies seguras `__Host-rg_at`.
  - Registra inmediatamente una entrada inmutable WORM en `audit_logs` con acción `SUPERADMIN_TENANT_SWITCHED`, capturando `from_tenant_id`, `to_tenant_id`, IP de origen y agente de usuario.

#### `GET /api/v1/sessions/active`

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `AUDITOR` (solo lectura).
- **Salida (200):** Lista de sesiones activas en KeyDB con IP, navegador, último acceso y `session_id`.

#### `DELETE /api/v1/sessions/{session_id}` *(Kill-Switch)*

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`.
- **Query Param Opcional:** `?reason=<motivo>` (`max_length=255`, persistido en KeyDB y `audit_logs`).
- **Salida (200):** Revoca inmediatamente la sesión en KeyDB y emite `SESSION_KILLED` en `rg:pubsub:events:{tenant_id}` para expulsar al navegador cliente (`4401`).

#### `DELETE /api/v1/sessions/user/{user_id}/all` *(Kill-Switch Total)*

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR` (`TENANT_ADMIN` nunca puede revocar sesiones de `SUPERADMIN_GLOBAL`).
- **Query Param Opcional:** `?reason=<motivo>` (`max_length=255`).
- **Salida (200):** Revoca todas las sesiones activas del usuario objetivo.

#### `POST /api/v1/sessions/heartbeat` *(Keepalive Wallboard `NOC_MONITOR`)*

- **Roles:** Exclusivo `NOC_MONITOR` (cualquier otro rol recibe `403 Forbidden`).
- **Propósito:** Renueva `last_activity_at` para mantener activa 24/7 la sesión de pantallas en `/noc-wallboard`, eximiendo únicamente a `NOC_MONITOR` del idle timeout STIG (`600s`/`900s`).

---

### 2.2 Gestión de Usuarios, Roles RBAC y Aprobaciones (`/api/v1/users`)

#### `GET /api/v1/users`

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `AUDITOR`.
- **Parámetros Query:** `pending_only` (`true`/`false`), `role`, `search`.
- **Salida (200):** Lista de usuarios del tenant con indicación de `is_active`, `role`, `totp_enabled`, `has_all_routers_access`.

#### `POST /api/v1/users`

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`.
- **Propósito:** Creación directa de operador aprovisionado por el Administrador (con `is_active = true` inmediato).

#### `PUT /api/v1/users/{user_id}/approve`

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`.
- **Propósito:** Aprobar y activar una cuenta de auto-registro en estado PENDIENTE, asignándole su rol operativo y permisos iniciales de router.
- **Entrada:**

```json
{
  "role": "SUPPORT_L2",
  "has_all_routers_access": true,
  "allowed_cidr_list": ["10.250.0.0/16"]
}
```

- **Salida (200):** Objeto de usuario con `is_active: true` y rol asignado.

#### `DELETE /api/v1/users/{user_id}/reject`

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`.
- **Propósito:** Rechazar y eliminar una solicitud pendiente. Compatible con la inmutabilidad de RoSGrid WORM: si el usuario ya registró eventos en `audit_logs`, se revoca y bloquea irreversiblemente en lugar de violar la restricción del disparador WORM.
- **Salida (204 No Content).**

#### `POST /api/v1/users/registration-toggle`

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`.
- **Propósito:** Conmutador global en KeyDB (`rg:config:public_registration_enabled`) para permitir o suspender el auto-registro web.
- **Entrada:** `{"enabled": true}` o `{"enabled": false}`
- **Salida (200):** `{"registration_enabled": bool}`.

#### `PUT /api/v1/users/{user_id}/router-permissions`

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`.
- **Propósito:** Asignar granularmente la matriz de routers autorizados para un técnico con las 10 banderas: `can_read`, `can_write_layer1`, `can_write_layer2`, `can_execute_l2_rpc`, `can_bulk_edit_l2`, `can_export_l2_rsc`, `can_execute_diagnostics`, `can_trigger_backup`, `can_reboot`, `bypass_maker_checker`.
- **Auditoría WORM:** Registra evento `USER_ROUTER_PERMISSIONS_UPDATED` e invalida la caché en KeyDB.

#### `GET /api/v1/users/{user_id}/effective-permissions`

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `AUDITOR` (solo lectura).
- **Propósito:** Obtener la resolución consolidada de permisos en 4 niveles para un usuario específico, combinando la matriz base de su rol (`POLICY_MATRIX`), las anulaciones de rol por tenant en KeyDB (`_get_tenant_role_overrides`) y sus anulaciones individuales (`feature_flags_override`).
- **Salida (200):**
  ```json
  {
    "user_id": "UUID",
    "role": "SUPPORT_L2",
    "role_defaults": { "LIVE_DIAGNOSTICS": "ALLOW", ... },
    "overrides": { "WEBFIG_L2_RPC_COMMANDS": "ALLOW" },
    "effective_permissions": { "WEBFIG_L2_RPC_COMMANDS": "ALLOW", ... },
    "actions_catalog": [ ... 30 acciones RBAC ... ]
  }
  ```

#### `PATCH /api/v1/users/{user_id}/feature-flags`

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`.
- **Cabeceras Obligatorias:** `Authorization: Bearer <token>`, `Idempotency-Key: <UUIDv7>`.
- **Propósito:** Actualizar selectivamente o eliminar overrides individuales de las 30 funciones para un usuario. Enviar `null` como valor de un flag elimina el override y reanuda la herencia del rol.
- **Entrada (`UpdateUserFeatureFlagsRequest`):**
  ```json
  {
    "overrides": {
      "WEBFIG_L2_RPC_COMMANDS": "ALLOW",
      "LIVE_DIAGNOSTICS": null
    }
  }
  ```
- **Auditoría WORM:** Registra evento `USER_PROFILE_FLAGS_UPDATED` con valores anteriores y nuevos e invalida de inmediato la caché en KeyDB (`rg:{tenant_id}:user_perms:{user_id}`).
- **Salida (200):** Diccionario actualizado de overrides del usuario.

#### `POST /api/v1/users/{user_id}/reset-2fa`

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, o el **propio usuario autenticado** (`caller_id == user_id`).
- **Propósito:** Reiniciar el segundo factor de autenticación TOTP de un operador. Al completarse, invalida el secreto cifrado en base de datos y ejecuta el Kill-Switch de sesiones activas en KeyDB.

#### `POST /api/v1/users/change-password`

- **Roles:** Todos los roles interactivos autenticados (auto-cambio de contraseña personal; excluye `SERVICE_ACCOUNT`) o `SUPERADMIN_GLOBAL` / `TENANT_ADMIN` (reseteo administrativo a otros usuarios).
- **Cabeceras Obligatorias:** `Authorization: Bearer <token>`, `Idempotency-Key: <UUIDv7>`.
- **Body (`ChangePasswordRequest`):**
  ```json
  {
    "user_id": "opcional-uuid-para-admin",
    "current_password": "clave_actual_obligatoria_si_es_auto_cambio",
    "new_password": "nueva_clave_minimo_15_caracteres"
  }
  ```
- **Auditoría WORM:** Registra evento `USER_SECURITY` / `CHANGE_PASSWORD` en `audit_logs` con hash seguro Argon2id.

#### `POST /api/v1/users/{user_id}/mcp-token`

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`.
- **Propósito:** Emisión criptográfica de Bearer Tokens JWT (HS256) de larga duración para agentes de IA (Claude Desktop, Hermes Agent, scripts de automatización). Registra la sesión en KeyDB con TTL, control de lista blanca CIDR y auditoría WORM (`MCP_TOKEN_ISSUED`).
- **Body (`GenerateMcpTokenRequest`):** `{"expiry_days": 365}` (validado `1 <= expiry_days <= 3650`).
- **Respuesta 200 OK (`McpTokenResponse`):** Token JWT, Session ID, fecha de expiración, claims y autoría.

---

### 2.3 Gestión de Inventario y Bóveda (`/api/v1/inventory`)

#### `POST /api/v1/inventory/routers/{router_id}/discover`

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `SUPPORT_L3`, `INVENTORY_MANAGER`.
- **Propósito:** Ejecutar autodescubrimiento y captura criptográfica de huella SSL (TOFU) del router MikroTik. Consumido por el botón TOFU de la UI (alias equivalente: `POST /api/v1/inventory/routers/{router_id}/sync-discovery`).
- **Salida (200):** Objeto del router con `model_name`, `ros_version`, `cpu_count`, `total_memory`, `is_reachable: true`.

#### `GET /api/v1/inventory/routers`

- **Roles:** Todos los roles interactivos autenticados (filtrado automáticamente por RLS y matriz de permisos por router; excluye `SERVICE_ACCOUNT`).
- **Parámetros Query:** `status_filter` (`ONLINE`, `OFFLINE`), `role_filter`.
- **Salida (200):**

```json
[
  {
    "id": "c7a8b9c0-1234-4567-89ab-cdef01234567",
    "display_name": "Edge-Core-01",
    "api_base_url": "https://10.0.0.1:443",
    "model_name": "CCR2004-16G-2S+",
    "ros_version": "7.16",
    "is_reachable": true,
    "ssl_trust_status": "TRUSTED_PINNED",
    "network_role": "CORE"
  }
]
```

#### `POST /api/v1/inventory/routers`

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `SUPPORT_L3`, `INVENTORY_MANAGER`.
- **Entrada:**

```json
{
  "display_name": "Edge-Core-01",
  "api_base_url": "https://10.0.0.1:443",
  "api_port": 443,
  "network_role": "CORE",
  "physical_location": "Datacenter Principal Rack 2",
  "initial_api_username": "rosgrid_agent",
  "initial_api_password": "super_secret_password"
}
```

- **Salida (201):** Crea el router y almacena la contraseña cifrada con `AES-256-GCM` en la Bóveda.

#### `POST /api/v1/inventory/routers/{router_id}/vault/reveal` *(Step-Up Auth 2FA)*

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN` (exclusivo; `SUPERVISOR` no autorizado).
- **Entrada:** `{"totp_code": "654321"}` (si el código TOTP es inválido responde `401 Unauthorized` con cabecera `X-Auth-Error-Code: STEP_UP_2FA_INVALID`).
- **Salida (200 — `VaultRevealResponse`):**

```json
{
  "username": "rosgrid_agent",
  "password": "unencrypted_password_for_onsite_work",
  "display_ttl_seconds": 30
}
```

#### `POST /api/v1/inventory/import-csv/dry-run`

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `SUPPORT_L3`, `INVENTORY_MANAGER`.
- **Entrada:** `multipart/form-data` con archivo `.csv` (máximo 500 filas, 2 MB).
- **Salida (200):** Objeto `CsvDryRunResponse` con `total_rows`, `valid_rows_count`, `invalid_rows_count`, `can_proceed` y `rows_preview` con validación exhaustiva anti-SSRF, formato y duplicados.

#### `POST /api/v1/inventory/import-csv/commit`

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `SUPPORT_L3`, `INVENTORY_MANAGER`.
- **Cabeceras:** `X-CSRF-Token`, `Idempotency-Key`.
- **Entrada:** `multipart/form-data` con archivo `file` o JSON `{"rows": [CsvCommitRowItem, ...]}`.
- **Salida (200):** `{"imported_count": 3, "created_ids": ["uuid-1", "uuid-2", "uuid-3"]}`. Auto-registra roles dinámicos (ej. `L1`) en `tenant_custom_roles` y cifra credenciales en Bóveda AES-256-GCM.

#### `GET /api/v1/inventory/network-roles`

- **Roles:** Todos los usuarios interactivos autenticados (excluye `SERVICE_ACCOUNT`).
- **Salida (200):** Catálogo unificado que incluye los roles estándar del sistema (`CORE`, `EDGE_BGP`, `WAN_BALANCER`, `BRAS_PPPOE`, `DISTRIBUTION_SWITCH`, `TOWER_AP`, `CORPORATE_CPE`) y los roles personalizados registrados por el tenant (`custom_roles`).

---

### 2.4 Consola WebFig Capa 1 y Capa 2 (`/api/v1/routers/{router_id}/webfig/*`)

#### `GET /api/v1/routers/{router_id}/webfig/interfaces`

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `SUPPORT_L3`, `SUPPORT_L2`, `SUPPORT_L1`, `FIELD_TECH` (solo lectura vía `L1_OPERATIONS`; excluye `AUDITOR`, `INVENTORY_MANAGER`, `NOC_MONITOR`, `SERVICE_ACCOUNT`).
- **Salida (200):** Lista de interfaces físicas con estadísticas en vivo de bytes, paquetes y estado SFP DDM (`tx-power`, `rx-power`, temperatura láser).

#### `POST /api/v1/routers/{router_id}/webfig/firewall/{proto}/{table_type}` *(ej. `ipv4/filter`)*

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `SUPPORT_L3`, `SUPPORT_L2`, `SUPPORT_L1` (sujeto a Maker-Checker y permisos por router).
- **Entrada:**

```json
{
  "chain": "input",
  "action": "drop",
  "src_address": "198.51.100.0/24",
  "comment": "Bloqueo por tráfico anómalo detectado"
}
```

- **Comportamiento:**
  - Si la regla afecta la cadena `input` crítica: **HTTP 202 Accepted** (Derivada a Maker-Checker).
  - Si el usuario cuenta con `bypass_maker_checker`: **HTTP 200 OK** (Ejecutada con Safe Mode de 60s).

#### `POST /api/v1/routers/{id}/webfig/interfaces/bridge`

- **Roles:** `SUPPORT_L1`, `SUPPORT_L2`, `SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL` (sujeto a Maker-Checker y permisos por router).
- **Protección:** **Safe Mode obligatorio (60s Dead Man's Switch)**.
- **Entrada (`BridgeCreateRequest`, extra='forbid'):**

```json
{
  "name": "bridge1",
  "protocol_mode": "rstp",
  "vlan_filtering": true,
  "mtu": 1500,
  "comment": "Bridge LAN con filtrado VLAN y RSTP"
}
```

- **Comportamiento:**
  - Valida el modo Spanning Tree (`protocol_mode`: `rstp`, `stp`, `mstp`, `none`).
  - Convierte flags booleanos (`vlan_filtering`) al formato nativo `"yes"` / `"no"` de RouterOS v7.
  - Ejecuta la creación atómica bajo Safe Mode en `/rest/interface/bridge`.
- **Salida (200 / 201):** Objeto con `.id` retornado por RouterOS (ej. `{"ret": "*1"}`).

#### `PATCH /api/v1/routers/{id}/webfig/interfaces/bridge/{item_id}`

- **Roles:** `SUPPORT_L1`, `SUPPORT_L2`, `SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL` (o derivación Maker-Checker si es crítico).
- **Protección:** **Safe Mode obligatorio (60s)**.
- **Entrada (`BridgeUpdateRequest`, extra='forbid'):**

```json
{
  "protocol_mode": "rstp",
  "vlan_filtering": true,
  "disabled": false,
  "comment": "Actualización de protocolo STP"
}
```

#### `POST /api/v1/routers/{id}/webfig/interfaces/bridge/ports`

- **Roles:** `SUPPORT_L1`, `SUPPORT_L2`, `SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL` (sujeto a Maker-Checker y permisos por router).
- **Protección:** **Safe Mode obligatorio (60s)**.
- **Entrada (`BridgePortCreateRequest`, extra='forbid'):**

```json
{
  "bridge": "bridge1",
  "interface": "ether2",
  "pvid": 10,
  "hw": true,
  "frame_types": "admit-all",
  "ingress_filtering": true
}
```

- **Salida (200 / 201):** Identificador del puerto creado en RouterOS.

#### `GET/POST/PATCH /api/v1/routers/{id}/webfig/layer2/resource/{ros_path}` y `PATCH/DELETE /api/v1/routers/{id}/webfig/layer2/resource/{ros_path}/{item_id}`

- **Roles:** Lectura (`GET`): `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `SUPPORT_L3`, `SUPPORT_L2`, `AUDITOR` (excluye `SUPPORT_L1`, `FIELD_TECH`, `INVENTORY_MANAGER`, `NOC_MONITOR`, `SERVICE_ACCOUNT`). Mutaciones (`POST`, `PATCH`, `DELETE`): `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPPORT_L3` (con `can_write_layer2` o `all_r`).
- **Descripción:** Acceso universal a cualquier recurso o colección de Capa 2 (`/certificate`, `/mpls/interface`, `/snmp/community`, `/container`, `/zerotier`, etc.) con detección automática de menús *singleton*, soporte `?proplist=` para proyección de columnas y Safe Mode de 60s. Las operaciones sobre un ítem específico (`DELETE` y `PATCH` por registro) exigen el sufijo obligatorio `/{item_id}` (por ejemplo, `*1A`).

#### `GET /api/v1/routers/{id}/webfig/layer2/inspect/{ros_path}` y `GET .../rpc-catalog/{ros_path}` (Hito 27.16 — Spec 54)

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `SUPPORT_L3`, `SUPPORT_L2`, `AUDITOR` (solo lectura vía `WEBFIG_L2_UNIVERSAL`; excluye `SUPPORT_L1`, `FIELD_TECH`, `INVENTORY_MANAGER`, `NOC_MONITOR`, `SERVICE_ACCOUNT`).
- **Propósito:**
  - `/inspect/{ros_path}`: Invoca `POST /rest/console/inspect` (`syntax` y `completion`) con caché en KeyDB (TTL 24h) para obtener el 100% de las propiedades válidas, tipos, enumeraciones y descripciones incluso cuando el submenú tiene **0 registros**.
  - `/rpc-catalog/{ros_path}`: Devuelve el catálogo tipado de verbos RPC seguros soportados por ese submenú (`add-acme`, `sign`, `export-certificate`, `make-static`, `start`, `stop`, `run`).

#### `POST /api/v1/routers/{id}/webfig/layer2/query/{ros_path}` (Hito 27.16 — Spec 54)

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `SUPPORT_L3`, `SUPPORT_L2`, `AUDITOR` (solo lectura vía `WEBFIG_L2_UNIVERSAL`; excluye `SUPPORT_L1`, `FIELD_TECH`, `INVENTORY_MANAGER`, `NOC_MONITOR`, `SERVICE_ACCOUNT`).
- **Propósito:** Delega el filtrado (`.query`) y la selección de columnas (`.proplist`) al motor C++ de RouterOS v7 mediante `POST /rest/{ros_path}/print`, reduciendo hasta en un 85% el payload JSON en tablas masivas.

#### `POST /api/v1/routers/{id}/webfig/layer2/bulk/{ros_path}` (Hito 27.16 — Spec 54)

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPPORT_L3` (`can_bulk_edit_l2`).
- **Protección:** **Ventana única de Safe Mode (60s)** y bitácora WORM (`L2_BULK_MUTATION_EXECUTED`).
- **Propósito:** Ejecuta operaciones por lote (`enable`, `disable`, `comment`, `remove`) sobre una lista de `.id` seleccionados bajo un único punto de reversión atómico en `/system/scheduler`.

#### `POST /api/v1/routers/{id}/webfig/layer2/export/{ros_path}` (Hito 27.16 — Spec 54)

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `SUPPORT_L3`, `SUPPORT_L2`, `AUDITOR` (y `INVENTORY_MANAGER` en solo lectura).
- **Propósito:** Exporta únicamente la sección CLI `.rsc` del submenú inspeccionado (`POST /rest/{ros_path}/export` con `compact`/`terse`) y devuelve el `unified_diff` contra la sección correspondiente del último respaldo Git en `router_backups`.

#### `POST /api/v1/routers/{id}/webfig/ip/dhcp-servers`

- **Roles:** `SUPPORT_L2`, `SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL`.
- **Protección:** **Safe Mode obligatorio (60s)**.
- **Entrada (`DhcpServerCreateRequest`):** `{"name": "dhcp1", "interface": "bridge1", "address_pool": "pool-lan", "lease_time": "12h"}`
- **Salida (200 / 201):** Identificador del servidor DHCP creado en RouterOS.

#### `POST /api/v1/routers/{id}/webfig/ip/dhcp-server/networks`

- **Roles:** `SUPPORT_L2`, `SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL`.
- **Protección:** **Safe Mode obligatorio (60s)**.
- **Entrada (`DhcpNetworkCreateRequest`):** `{"address": "192.168.88.0/24", "gateway": "192.168.88.1", "dns_server": "1.1.1.1,8.8.8.8"}`
- **Salida (200 / 201):** Red DHCP provisionada con parámetros de puerta de enlace y DNS upstream.

#### `POST /api/v1/routers/{id}/webfig/ip/dhcp-clients/{item_id}/renew` y `/release`

- **Roles:** `SUPPORT_L2`, `SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL`.
- **Propósito:** Fuerza la renegociación inmediata o liberación de la concesión DHCP en la interfaz WAN seleccionada vía comando nativo RouterOS v7 (`/ip/dhcp-client/renew` o `/release`).

#### `GET /api/v1/routers/{id}/webfig/ipv6/addresses` y `POST`

- **Roles:** Lectura (`GET`): `SUPPORT_L1`, `SUPPORT_L2`, `SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL`. Mutaciones (`POST`): `SUPPORT_L2`, `SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL`.
- **Protección:** **Safe Mode obligatorio (60s)** en mutaciones.
- **Entrada (`Ipv6AddressCreateRequest`):** `{"address": "2001:db8::1/64", "interface": "ether1", "advertise": true, "eui_64": false}`
- **Salida (200 / 201):** Dirección IPv6 asignada a la interfaz con soporte SLAAC (Router Advertisements).

#### `GET /api/v1/routers/{id}/webfig/ipv6/dhcp-clients` y `POST`

- **Roles:** Lectura (`GET`): `SUPPORT_L1`, `SUPPORT_L2`, `SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL`. Mutaciones (`POST`): `SUPPORT_L2`, `SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL`.
- **Entrada (`Ipv6DhcpClientCreateRequest`):** `{"interface": "ether1", "request": "prefix", "pool_name": "ipv6-lan-pool", "pool_prefix_length": 64}`
- **Propósito:** Habilita la delegación de prefijos DHCPv6 (PD) desde el proveedor WAN hacia un pool local para subdelegación a la LAN.

#### `GET /api/v1/routers/{router_id}/webfig/ipv6/neighbors`

- **Roles:** `SUPPORT_L1`, `SUPPORT_L2`, `SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL` (vía `CONFIG_STANDARD_L1`; excluye `FIELD_TECH`, `INVENTORY_MANAGER`, `AUDITOR`, `NOC_MONITOR`, `SERVICE_ACCOUNT`).
- **Salida (200):** Lista de vecinos descubiertos mediante protocolo NDP (`/ipv6/neighbor`) con dirección IPv6, MAC, interfaz y estado de alcanzabilidad (`reachable`, `stale`).

#### Control Transaccional Safe Mode en 2 Fases (`/api/v1/routers/{router_id}/webfig/system/safemode/*`)

- **`GET /api/v1/routers/{router_id}/webfig/system/safemode/status`:**
  - **Roles:** Cualquier rol interactivo autenticado con acceso al router (`SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `SUPPORT_L3`, `SUPPORT_L2`, `SUPPORT_L1`, `FIELD_TECH`, `INVENTORY_MANAGER`, `AUDITOR`, `NOC_MONITOR`; excluye `SERVICE_ACCOUNT`).
  - **Propósito:** Consulta en KeyDB si existe una sesión Safe Mode activa para el router y devuelve sus metadatos (`active`, `job_name`, `menu`, `action`, `item_id`, `summary`, `rollback_cli`, `expires_at`). Si no hay ventana activa retorna `{"active": false, "job_name": null, "remaining_seconds": 0}`.
- **`POST /api/v1/routers/{router_id}/webfig/system/safemode/verify`:**
  - **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `SUPPORT_L3`, `SUPPORT_L2`, `SUPPORT_L1`, `FIELD_TECH` (acción `L1_OPERATIONS` con acceso al router; excluye `AUDITOR`, `INVENTORY_MANAGER`, `NOC_MONITOR`, `SERVICE_ACCOUNT`).
  - **Propósito:** Sondea en vivo el MikroTik (sin caché) verificando `/system/identity`, la latencia (`latency_ms`), si el scheduler/script de reversión está armado (`scheduler_armed`), invalida la caché WebFig del menú mutado y retorna el elemento real actual (`live_item`).
- **`POST /api/v1/routers/{router_id}/webfig/system/safemode/confirm`:**
  - **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `SUPPORT_L3`, `SUPPORT_L2`, `SUPPORT_L1` (acción `L1_OPERATIONS`; excluye `INVENTORY_MANAGER`, `FIELD_TECH`, `AUDITOR`, `NOC_MONITOR`, `SERVICE_ACCOUNT`).
  - **Propósito:** Confirma definitivamente los cambios en curso eliminando los schedulers y scripts temporales `rosgrid-safemode-*` del router, limpiando el estado en KeyDB e invalidando cachés asociadas. Retorna `{"status": "CONFIRMED", "job_name": "..."}`.
- **`POST /api/v1/routers/{router_id}/webfig/system/safemode/rollback`:**
  - **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `SUPPORT_L3`, `SUPPORT_L2`, `SUPPORT_L1` (acción `L1_OPERATIONS`; excluye `INVENTORY_MANAGER`, `FIELD_TECH`, `AUDITOR`, `NOC_MONITOR`, `SERVICE_ACCOUNT`).
  - **Propósito:** Ejecuta el rollback inmediato del cambio activo en el MikroTik (al expirar el temporizador de 60s o al pulsar *Revertir Ahora* en `RgSafeModeBanner.vue`), limpia el scheduler y la sesión en KeyDB e invalida la caché WebFig afectada.

---

### 2.5 Operaciones: Aprobaciones Maker-Checker y Respaldos (`/api/v1/operations/*`)

#### `GET /api/v1/operations/approvals`

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `SUPPORT_L3`, `AUDITOR` (vista global del tenant; los demás roles autenticados ven únicamente sus propias solicitudes).
- **Salida (200):** Lista de solicitudes pendientes (`status: PENDING`), expiradas o aprobadas con diff del cambio y justificación técnica.

#### `POST /api/v1/operations/approvals/{id}/approve`

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `SUPPORT_L3` (Segregación: el aprobador debe ser un usuario distinto al solicitante).
- **Salida (200):** Ejecuta la mutación almacenada utilizando Safe Mode (60s) y actualiza el estado a `APPROVED_AND_EXECUTED`.

#### `GET /api/v1/routers/{id}/backups/diff`

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `SUPPORT_L3`, `SUPPORT_L2`, `INVENTORY_MANAGER`, `AUDITOR` (solo lectura).
- **Parámetros Query:** `base_backup_id` (UUID), `target_backup_id` (UUID o `"LIVE"`).
- **Salida (200):**

```json
{
  "router_id": "uuid",
  "lines_added": 4,
  "lines_removed": 1,
  "unified_diff_text": "--- base.rsc\n+++ target.rsc\n@@ -10,3 +10,6 @@\n-/ip firewall filter add chain=input action=accept\n+/ip firewall filter add chain=input action=drop",
  "side_by_side_hunks": []
}
```

#### `GET /api/v1/operations/notification-channels`

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`.
- **Propósito:** Lista los canales de notificación configurados para el Tenant (Telegram, SMTP, Webhooks). Los secretos permanecen protegidos bajo cifrado AES-256-GCM.

#### `POST /api/v1/operations/notification-channels`

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`.
- **Propósito:** Crea un nuevo canal de alertas, cifrando sus credenciales (`bot_token`, contraseñas SMTP, tokens webhook) con AES-256-GCM y AAD de Tenant.

#### `PATCH /api/v1/operations/notification-channels/{channel_id}`

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`.
- **Propósito:** Actualiza nombre, estado (`is_enabled`), eventos suscritos o configuración cifrada.

#### `DELETE /api/v1/operations/notification-channels/{channel_id}`

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`.
- **Propósito:** Elimina de forma permanente un canal de notificación.

#### `POST /api/v1/operations/notification-channels/{channel_id}/test`

- **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`.
- **Propósito:** Despacha un mensaje interactivo de prueba al canal para validar credenciales y conectividad en tiempo real sin disparar una alarma real.

---

### 2.6 Endpoint MCP Protegido para Agentes IA (`POST /api/v1/mcp`)

- **Protocolo:** JSON-RPC 2.0 *Streamable HTTP*.
- **Roles Exclusivos:** Exclusivo para `SERVICE_ACCOUNT` (con `scope: "mcp_only"` y `allowed_cidr_list` no vacío). Cualquier otro rol recibe `HTTP 403 Forbidden`.
- **Seguridad:** Requiere `ROSGRID_MCP_ENABLED=true` y verificación de origen contra `allowed_cidr_list`.
- **Rate-Limiting Diferenciado:** Máximo `60 req/min` para lecturas (`ROSGRID_MCP_READ_RATE_LIMIT_PER_MIN`) y `15 req/min` para mutaciones Maker-Checker (`ROSGRID_MCP_MUTATION_RATE_LIMIT_PER_MIN`) en KeyDB (retrocompatible con `ROSGRID_MCP_RATE_LIMIT_PER_MIN`).
- **Métodos Soportados (MCP v2):** `initialize`, `ping`, `notifications/initialized`, `tools/list`, `tools/call`, `prompts/list`, `prompts/get` (12 Playbooks SOP), `resources/list`, `resources/read` (4 recursos con RLS y `UserRouterPermission`).

#### Catálogo de las 36 Herramientas Semánticas MCP

> **Gobernanza Maker-Checker en Nivel 3:** Las **6 herramientas de mutación** (#7, #8, #10, #11, #12 —incluyendo el alias de compatibilidad `rosgrid_change_subscriber_rate_limit`— y #20) **nunca modifican el router directamente**; crean una solicitud en la bandeja Maker-Checker con estado `AWAITING_APPROVAL` y `safe_mode_timeout_seconds: 60`. Las **30 herramientas restantes** son estrictamente Read-Only, auditoría, grounding o snapshots compuestos sanitizados.

| # | Nombre de la Tool | Categoría | Descripción Técnica |
| :--- | :--- | :--- | :--- |
| **1** | `rosgrid_list_inventory` | Inventario (L1) | Lista routers MikroTik autorizados con estado en KeyDB y TOFU SSL. |
| **2** | `rosgrid_get_router_health` | Telemetría (L1) | Consulta CPU%, RAM, Uptime, Temperatura láser y Voltaje. |
| **3** | `rosgrid_check_sfp_optical_ddm` | Diagnóstico Óptico (L1) | Diagnóstico DDM (`rx/tx power` en dBm, auto-descubrimiento SFP y clasificación óptica). |
| **4** | `rosgrid_inspect_routing_bgp_ospf` | Enrutamiento (L1) | Resumen de sesiones BGP v7 y adyacencias OSPF. |
| **5** | `rosgrid_run_live_diagnostic` | Diagnóstico Activo (L2) | Ejecuta ping/traceroute acotado (1–5 paquetes) con `vrf`, `src_address`, `size`, `do_not_fragment` y resumen RTT/pérdida. |
| **6** | `rosgrid_compare_config_diff` | Forense (L2) | Diff estilo Git (`unified_diff`) entre respaldos `.rsc` o contra `LIVE`. |
| **7** | `rosgrid_reconnect_pppoe_client` | **Maker-Checker (`AWAITING_APPROVAL`)** | Solicita reinicio de sesión PPPoE en `/ppp/active` bajo Safe Mode 60s y auditoría WORM. |
| **8** | `rosgrid_propose_network_change` | **Maker-Checker (`AWAITING_APPROVAL`)** | Encola propuesta de cambio (`POST`/`PATCH`/`PUT`/`DELETE`) para revisión humana (Safe Mode 60s). |
| **9** | `rosgrid_run_360_diagnostics` | Diagnóstico 360° (L2) | Ping Multi-MTU (64B/512B/1472B DF), logs de desconexión y Torch con interfaz resuelta dinámicamente. |
| **10** | `rosgrid_isolate_subscriber` | **Maker-Checker (`AWAITING_APPROVAL`)** | Solicita aislamiento idempotente en lista de firewall `AISLADOS_TECNICO` o cola 64k. |
| **11** | `rosgrid_restore_subscriber` | **Maker-Checker (`AWAITING_APPROVAL`)** | Solicita restauración idempotente y normalización de colas de abonado. |
| **12** | `rosgrid_change_rate_limit` | **Maker-Checker (`AWAITING_APPROVAL`)** | Solicita modificación de perfil Simple Queue / PCQ (alias soportado: `rosgrid_change_subscriber_rate_limit`). |
| **13** | `rosgrid_query_bgp_looking_glass` | Looking Glass BGP (L2) | Consulta de tabla de rutas y prefijos anunciados a peers BGP. |
| **14** | `rosgrid_check_config_drift` | Cumplimiento (L2) | Detección de desviación de configuración contra la Golden Template. |
| **15** | `rosgrid_run_cis_audit` | Ciberseguridad (L2) | Auditoría CIS Benchmark en vivo (**36 directivas**: 16 Base, 10 ISP, 10 Corporativas con `evidence[]` y Security Score 0-100). |
| **16** | `rosgrid_detect_mass_outage` | NOC / Incidentes (L2) | Correlación de cortes de fibra óptica y caídas masivas en ramas PON/cajas. |
| **17** | `rosgrid_get_l2_topology` | Topología L2 (L1) | Grafo de vecindad física MNDP/LLDP/CDP y telemetría PoE-Out por puerto. |
| **18** | `rosgrid_check_fleet_cves` | Seguridad / CVEs (L1) | Cruce de versiones RouterOS v7 de la flota contra el catálogo híbrido MikroTik + NIST NVD v2.0. |
| **19** | `rosgrid_get_recent_syslog` | Telemetría Syslog (L1) | Consulta eventos Syslog filtrables (`severity`, `topic`, `search`, `since_minutes`) + fallback `/rest/log`. |
| **20** | `rosgrid_execute_poe_aware_upgrade` | **Maker-Checker (`AWAITING_APPROVAL`)** | Solicita actualización de RouterOS en orden topológico inverso PoE-Aware con Safety Stop. |
| **21** | `rosgrid_search_mikrotik_docs` | Documentación Oficial (L1) | Búsqueda semántica en el índice oficial de MikroTik RouterOS v7 (`llms.txt`). |
| **22** | `rosgrid_get_mikrotik_doc_topic` | Documentación Oficial (L1) | Recupera el contenido técnico de un tópico oficial en `https://manual.mikrotik.com/docs/`. |
| **23** | `rosgrid_get_platform_diagnostics` | Diagnóstico de Plataforma (L1) | Resumen estructurado y sanitizado `[REDACTED]` de salud interna de RoSGrid aislado por tenant. |
| **24** | `rosgrid_search_subscribers` | Discovery ISP (L1) | Busca abonados/servicios/ONUs por PPPoE, IP, MAC, router o caja NAP con estado vivo. |
| **25** | `rosgrid_list_bandwidth_profiles` | Discovery ISP (L1) | Lista perfiles QoS/velocidad activos del tenant (`max_limit`, `burst`, `priority`). |
| **26** | `rosgrid_list_router_backups` | Discovery Forense (L1) | Lista historial de respaldos `.rsc` del router (SHA-256, fecha, tamaño) sin volcar contenido crudo. |
| **27** | `rosgrid_get_operational_context` | Contexto Operativo (L1) | Consulta ventanas de mantenimiento, aprobaciones Maker-Checker y auditoría WORM reciente. |
| **28** | `rosgrid_query_routeros_readonly` | Universal Read-Only (L2) | Consulta acotada (`POST /rest/<path>/print` + `.proplist`) con denylist criptográfica, anti-OOM y redacción `[REDACTED]`. |
| **29** | `rosgrid_inspect_interfaces_and_l1` | Diagnóstico L1/L2 (L2) | Contadores Ethernet L1/L2 (CRC/FCS, drops, MTU/L2MTU, velocidad, link-downs, banderas automáticas) y muestreo `monitor-traffic`. |
| **30** | `rosgrid_detect_traffic_anomalies` | Anomalías / Conntrack (L2) | Analiza anomalías de tráfico/DDoS + semáforo de saturación Conntrack (`conntrack.utilization_pct`). |
| **31** | `rosgrid_inspect_isp_services` | Servicios ISP/L2 (L2) | Inspecciona 8 ámbitos (`ppp_bras`, `ipam_pools`, `qos_queues`, `sla_history`, `switching_rogue_dhcp`, `sdwan_tunnels`, `wifi_rf`, `optical_boxes`) con feature flags dinámicos y degradación CHR. |
| **32** | `rosgrid_profile_router_performance` | Rendimiento Tier-3 (L2) | Perfila CPU por núcleo (`>= 90%`), FastPath/FastTrack, L3HW Offloading y `/tool/profile` con guardia anti-saturación `>= 95%`. |
| **33** | `rosgrid_inspect_routing_deep` | Enrutamiento Profundo (L2) | Inspecciona BFD, BGP sanitizado, filtros v7, rutas inactivas v4/v6, MPLS/LDP/VPLS, RADIUS sanitizado y prueba opcional `/tool/dns-lookup` (RFC 1123). |
| **34** | `rosgrid_router_triage_snapshot` | Snapshot Compuesto (L2) | Triaje integral 1-llamada (hardware/CPU por núcleo, anomalías L1, BGP/OSPF/BFD degradados, Conntrack, top 5 colas con drops, syslog crítico y contexto operativo). |
| **35** | `rosgrid_trace_subscriber_path` | Trazado Abonado (L2) | Traza abonado + estado `AISLADOS_TECNICO` + caja NAP + vecinos (`ISOLATED_SUBSCRIBER` vs `POSSIBLE_NAP_OR_PON_OUTAGE`). |
| **36** | `rosgrid_query_historical_metrics` | Histórico Híbrido (L2) | Combina `SlaProbeMetric` (PG), estado actual (KeyDB) y consultas opcionales anti-SSRF a Prometheus (`rosgrid_*`). |

*(La especificación detallada, esquemas JSON y ejemplos de integración se detallan en el manual `docs/07_GUIA_INTEGRACION_IA_MCP_HERMES_Y_CLAUDE.md`).*

---

## 3. Especificación de Canales WebSocket (`/ws/v1/*`)

Los canales WebSocket de RoSGrid requieren pasar la cookie `__Host-rg_at` durante el apretón de manos inicial (`Upgrade: websocket`) y operan frames codificados en JSON ultrarrápido con **`orjson`**.

### 3.0 Seguridad Pre-Handshake y Mitigación Anti-CSWSH

- **Validación de Origen (`Origin`):** Para neutralizar ataques de secuestro de WebSocket de sitio cruzado (*Cross-Site WebSocket Hijacking*), el servidor valida la cabecera `Origin` contra `settings.cors_origins_list` antes de aceptar la conexión. Si no coincide o está ausente en modo producción, se cierra de inmediato con código de aplicación **`4403 Forbidden Origin`**.
- **Cabeceras de Proxy Inverso Nginx:** El bloque `/ws/` propaga `X-Forwarded-For` y `X-Forwarded-Proto` hacia FastAPI para auditoría y trazabilidad IP.
- **Cierre por Kill-Switch:** Si la sesión es terminada por un administrador, el canal se cierra automáticamente con código **`4401 Session Revoked`**.
- **Keepalive y STIG:** `/ws/v1/tenant/events` emite tramas keepalive cada `30s` y valida periódicamente `typ == "access"` e idle timeout STIG.

```mermaid
flowchart TD
    subgraph "Navegadores & Paneles NOC"
        NOC["Wallboard NOC (/ws/v1/tenant/events)"]
        LiveTab["Consola WebFig (/ws/v1/routers/:id/live-telemetry)"]
    end

    subgraph "Nginx & Reverse Proxy"
        NginxWS["Nginx :8080 (Upgrade: websocket)<br>Propaga X-Forwarded-For & X-Forwarded-Proto"]
    end

    subgraph "FastAPI WebSocket Multiplexer"
        CSWSH{"_verify_ws_origin()<br>Check Origin vs settings.cors_origins_list"}
        AuthWS{"Cookie __Host-rg_at<br>Verificación JWT"}
        WSHub["WebSocket Endpoint Broadcaster"]
    end

    subgraph "KeyDB Multi-Hilo Pub/Sub"
        KeyDBEvents["Canal rg:pubsub:events:{tenant_id}"]
        KeyDBTelemetry["Canal rg:pubsub:telemetry:{tenant_id}:{router_id}"]
    end

    LiveTab --> NginxWS
    NOC --> NginxWS
    NginxWS --> CSWSH
    CSWSH -->|No Autorizado| Close4403["Cierre WS 4403 Forbidden Origin"]
    CSWSH -->|Válido| AuthWS
    AuthWS -->|Inválido| Close4401["Cierre WS 4401 Unauthorized"]
    AuthWS -->|Conectado| WSHub

    KeyDBEvents -.->|Mensajes PubSub| WSHub
    KeyDBTelemetry -.->|Ticks cada 2s| WSHub
    WSHub -.->|Frames JSON orjson| NOC
    WSHub -.->|Frames JSON orjson| LiveTab
```

### 3.1 Canal de Telemetría en Vivo de Router

```http
GET /ws/v1/routers/{router_id}/live-telemetry HTTP/1.1
Upgrade: websocket
Connection: Upgrade
```

- **Frecuencia de Emisión:** 1 tick cada 2 segundos.
- **Estructura de la Trama (`TELEMETRY_TICK`):**

```json
{
  "event": "TELEMETRY_TICK",
  "router_id": "c7a8b9c0-1234-4567-89ab-cdef01234567",
  "timestamp": "2026-10-16T00:30:00Z",
  "metrics": {
    "cpu_load_percent": 14,
    "free_memory_mb": 842.5,
    "total_memory_mb": 1024.0,
    "voltage_v": 24.2,
    "temperature_c": 38.5,
    "traffic_bps": {
      "ether1_rx": 45210800,
      "ether1_tx": 12890500,
      "sfp-sfpplus1_rx": 985400120,
      "sfp-sfpplus1_tx": 450120800
    }
  }
}
```

### 3.2 Canal Global de Eventos del Tenant

```http
GET /ws/v1/tenant/events HTTP/1.1
Upgrade: websocket
Connection: Upgrade
```

- **Canal Pub/Sub y Envelope Canónico (`rg:pubsub:events:{tenant_id}`):**
  ```json
  {
    "type": "<EVENT_TYPE>",
    "tenant_id": "uuid",
    "router_id": "uuid|null",
    "payload": {},
    "timestamp": "2026-11-29T12:00:00Z"
  }
  ```
- **Trama `MAKER_CHECKER_REQUESTED` / `MAKER_CHECKER_REQUEST_CREATED`:** Notifica a los supervisores cuando un cambio ha quedado encolado para su revisión.
- **Trama `ROUTER_STATE_CHANGED` / `NOC_ROUTER_STATE_CHANGED`:** Alerta instantánea cuando un equipo pasa a estado `OFFLINE`, `DEGRADED_HIGH_LOAD`, `CRITICAL_CPU` o `ONLINE`.
- **Trama `MASS_OUTAGE_DETECTED`:** Alerta prioritaria cuando caen simultáneamente más de `mass_outage_threshold` equipos de última milla.
- **Trama `SESSION_KILLED`:** Fuerza el cierre de sesión del usuario especificado (`4401`).

---

## 4. Endpoints de Gobernanza Modular, Feature Flags y Operaciones

### 4.1 Gestión Integral de Empresas Multi-Tenant (`/api/v1/tenants`)

Permite la administración global de organizaciones, control de cuotas de hardware MikroTik, suspensión/activación y gobernanza modular de capacidades por organización.

#### `GET /api/v1/tenants`

- **Roles:** `SUPERADMIN_GLOBAL` (todas las organizaciones) y `TENANT_ADMIN` (únicamente su propia organización).
- **Propósito:** Listar todas las organizaciones registradas con sus cuotas de routers, usuarios activos y estado operativo.
- **Salida (200 OK):**

  ```json
  [
    {
      "id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
      "slug": "isp-andino",
      "name": "ISP Andino C.A.",
      "tax_id": "J-12345678-9",
      "status": "ACTIVE",
      "max_routers_quota": 50,
      "max_users_quota": 20,
      "active_routers_count": 12,
      "active_users_count": 5,
      "default_safemode_seconds": 60,
      "created_at": "2026-10-19T20:00:00Z"
    }
  ]
  ```

#### `POST /api/v1/tenants`

- **Roles:** Exclusivo `SUPERADMIN_GLOBAL`.
- **Propósito:** Registrar una nueva empresa en el sistema, asignándole sus cuotas y aprovisionando automáticamente a su primer `TENANT_ADMIN`.
- **Payload de Entrada:**

  ```json
  {
    "slug": "isp-andino",
    "name": "ISP Andino C.A.",
    "tax_id": "J-12345678-9",
    "admin_username": "admin_andino",
    "admin_email": "admin@ispandino.net",
    "admin_full_name": "Administrador Andino",
    "admin_password": "ClaveTemporalSegura2026!",
    "max_routers_quota": 50,
    "max_users_quota": 20,
    "require_2fa_all_users": true,
    "default_safemode_seconds": 60
  }
  ```

- **Salida (201 Created):** Retorna el objeto `TenantResponse` creado.

#### `PATCH /api/v1/tenants/{tenant_id}`

- **Roles:** Exclusivo `SUPERADMIN_GLOBAL`.
- **Propósito:** Modificar nombre, RIF, cuotas o suspender/reactivar un Tenant (`status: "ACTIVE" | "SUSPENDED" | "MAINTENANCE"`).
- **Salida (200 OK):** Retorna el objeto `TenantResponse` actualizado.

#### `GET /api/v1/tenants/{id}/features`

- **Roles:** `SUPERADMIN_GLOBAL` o miembros del propio tenant (`TENANT_ADMIN`, etc.).
- **Salida (200 OK — `TenantFeaturesResponse`, 27 claves exactas de `TENANT_FEATURE_DEFAULTS`):**

  ```json
  {
    "isp_module_enabled": true,
    "bgp_looking_glass_enabled": false,
    "sfp_ddm_telemetry_enabled": true,
    "ipfix_analytics_enabled": false,
    "enforce_maker_checker": true,
    "auto_safemode_enforced": true,
    "ai_mcp_integration_enabled": true,
    "nightly_backups_enabled": true,
    "outbound_webhooks_enabled": true,
    "config_drift_monitoring_enabled": false,
    "cis_audit_enabled": true,
    "sdwan_orchestrator_enabled": false,
    "capsman_wifi_enabled": false,
    "sla_tracker_enabled": false,
    "mass_outage_threshold": 10,
    "default_locale": "es",
    "l2_topology_enabled": true,
    "syslog_collector_enabled": true,
    "cve_scanner_enabled": true,
    "prometheus_fleet_exporter_enabled": true,
    "rogue_dhcp_enabled": true,
    "onboarding_completed": false,
    "hq_latitude": 10.4806,
    "hq_longitude": -66.9036,
    "cpu_warning_threshold_pct": 75,
    "cpu_critical_threshold_pct": 90,
    "cpu_sustained_cycles": 4
  }
  ```

#### `PATCH /api/v1/tenants/{id}/features` *(y alias `PUT`)*

- **Roles:**
  - `SUPERADMIN_GLOBAL`: modificación completa de las **27 claves** de `TENANT_FEATURE_DEFAULTS` (incluyendo los 19 módulos licenciables booleanos y el DAG de dependencias).
  - `TENANT_ADMIN`: acceso *self-service* exclusivamente sobre los **3 umbrales de alertas de CPU** (`cpu_warning_threshold_pct`, `cpu_critical_threshold_pct`, `cpu_sustained_cycles`), coordenadas GPS de sede (`hq_latitude`, `hq_longitude`), `default_locale` y `onboarding_completed: true` durante el onboarding inicial (cualquier intento de alterar los 19 módulos licenciables responde `403 Forbidden`).
- **Cabecera Requerida:** `Idempotency-Key: {uuid}`.
- **Validación CPU:** `cpu_warning_threshold_pct` (`30..98`) debe ser estrictamente menor que `cpu_critical_threshold_pct` (`31..99`), validado contra los valores existentes del tenant (`HTTP 422` si `warning >= critical`).
- **Comportamiento:** Persiste en PostgreSQL, invalida la caché KeyDB (`rg:{tenant_id}:features`) y genera traza forense inmutable WORM en `audit_logs` con `event_category: "GOVERNANCE"` y `event_action: "TENANT_FEATURE_FLAGS_UPDATED"`.
- **Salida (200 OK):** Objeto con el estado consolidado de las 27 claves de configuración del tenant.

---

### 4.2 Dispositivos de Abonados & Perfiles de Calidad de Servicio (QoS Técnico)

> **Gobernanza de Datos (Purga de PII):** RoSGrid no almacena datos personales de clientes (nombres, cédulas, teléfonos o direcciones residenciales). La vinculación técnica se realiza de forma estrictamente seudónima mediante `endpoint_identifier` y el serial técnico del equipo `device_serial`.

#### A. Perfiles de Ancho de Banda (`/api/v1/bandwidth-profiles`)

- **`GET /api/v1/bandwidth-profiles`:** Lista perfiles QoS del tenant con conteo de dispositivos asignados (`subscribers_count`).
- **`POST /api/v1/bandwidth-profiles`:** Crea un nuevo perfil técnico.
  - **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`.
  - **Cabecera:** `Idempotency-Key: {uuid}`.
  - **Entrada:**

    ```json
    {
      "name": "Plan-Fibra-100M",
      "rate_down_kbps": 102400,
      "rate_up_kbps": 51200,
      "burst_down_kbps": 122880,
      "burst_up_kbps": 61440,
      "burst_threshold_down_kbps": 81920,
      "burst_threshold_up_kbps": 40960,
      "burst_time_seconds": 16,
      "priority": 4,
      "queue_type": "pcq-download-custom"
    }
    ```

- **`GET /api/v1/bandwidth-profiles/{id}`:** Consulta detalle de un perfil.
- **`PATCH /api/v1/bandwidth-profiles/{id}`:** Modifica parámetros de velocidad o ráfagas.
- **`DELETE /api/v1/bandwidth-profiles/{id}`:** Elimina el perfil (rechazado con HTTP 409 si tiene abonados asociados).
- **`GET /api/v1/bandwidth-profiles/{id}/mikrotik-script?target_ip=100.64.0.10`:** Genera scripts CLI RouterOS v7 listos para Simple Queues (`/queue/simple/add`) y Queue Tree (`/queue/tree/add`).

#### B. Dispositivos de Abonados (`/api/v1/subscriber-devices`)

- **`GET /api/v1/subscriber-devices`:** Lista abonados con filtros opcionales (`router_id`, `service_type`, `status`).
- **`POST /api/v1/subscriber-devices`:** Registra un nuevo dispositivo de acceso.
  - **Roles:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`.
  - **Cabecera:** `Idempotency-Key: {uuid}`.
  - **Entrada:**

    ```json
    {
      "router_id": "c7a8b9c0-1234-4567-89ab-cdef01234567",
      "endpoint_identifier": "CLI-CAR-0042",
      "service_type": "PPPOE",
      "auth_backend": "LOCAL_SECRET",
      "bandwidth_profile_id": "b1a2c3d4-0000-1111-2222-333344445555",
      "onu_mode": "ROUTER",
      "onu_mac_address": "AA:BB:CC:DD:EE:FF",
      "device_serial": "ALCLB1234567",
      "pon_port": "pon-1/1/2",
      "optical_box": "NAP-CENTRO-01",
      "latitude": 10.4806,
      "longitude": -66.9036
    }
    ```

- **`GET /api/v1/subscriber-devices/{id}`:** Detalle técnico del abonado.
- **`PATCH /api/v1/subscriber-devices/{id}`:** Actualización técnica de parámetros de red (MAC, serial, caja óptica, estado).
- **`DELETE /api/v1/subscriber-devices/{id}`:** Desincorporación del dispositivo.
- **`GET /api/v1/subscriber-devices/{id}/mikrotik-queue-script`:** Genera dinámicamente el comando de provisión de cola `/queue/simple/add` basado en el perfil asociado.

#### B. API de Aprovisionamiento Técnico Idempotente (`/api/v1/network-services`)

> **Idempotencia Obligatoria:** Todo endpoint mutante requiere la cabecera `Idempotency-Key` con un UUIDv7 válido. Si la operación ya fue procesada, responde con el estado actual sin mutaciones redundantes ni errores (HTTP 200).

- **`POST /api/v1/network-services/{id}/isolate`**
  - **Cabecera:** `Idempotency-Key: {uuid}`.
  - **Mecanismo en MikroTik:** Agrega la IP a la lista de firewall `AISLADOS_TECNICO` o conmuta la velocidad de su cola a `64k/64k` para mantener telemetría sin cortar la sesión física.
  - **Respuesta (200 OK):** `{ "status": "ISOLATED" | "ALREADY_ISOLATED", "service_id": "{id}", "endpoint_identifier": "{ep}", "message": "..." }`.
  - **Evento Emitido:** `DEVICE_ISOLATED`.

- **`POST /api/v1/network-services/{id}/restore`**
  - **Cabecera:** `Idempotency-Key: {uuid}`.
  - **Mecanismo en MikroTik:** Retira la IP de la lista `AISLADOS_TECNICO` y restaura los límites normales de su cola Simple Queue según su `bandwidth_profile_id`.
  - **Respuesta (200 OK):** `{ "status": "RESTORED" | "ALREADY_ACTIVE", "service_id": "{id}", "endpoint_identifier": "{ep}", "message": "..." }`.
  - **Evento Emitido:** `DEVICE_RESTORED`.

- **`POST /api/v1/network-services/{id}/change-rate-limit`**
  - **Cabecera:** `Idempotency-Key: {uuid}`.
  - **Entrada:** `{ "bandwidth_profile_id": "{uuid}" }`.
  - **Mecanismo en MikroTik:** Modifica en caliente los parámetros `max-limit`, `burst-limit`, `burst-threshold` y `burst-time` en `/queue/simple` sin desconectar al abonado.
  - **Respuesta (200 OK):** `{ "status": "RATE_LIMIT_UPDATED", "bandwidth_profile_name": "...", "rate_down_kbps": 100000, "rate_up_kbps": 50000 }`.

- **`GET /api/v1/network-services/{id}`**
  - **Respuesta (200 OK):** Retorna el detalle técnico consolidado del servicio de red, estado de aislamiento, IP asignada y perfil QoS.

### 4.3 Webhooks Salientes Técnicos

RoSGrid despacha peticiones `POST` firmadas criptográficamente con `X-RoSGrid-Signature: sha256={hmac}` y `X-RoSGrid-Signature-256: {hmac}` hacia las URLs registradas ante eventos de red:

- `DEVICE_ACTIVATED_GPS`: Activación de abonado con coordenadas GPS definitivas por el técnico de campo.
- `DEVICE_ISOLATED`: Suspensión o aislamiento preventivo del servicio en MikroTik.
- `DEVICE_RESTORED`: Restablecimiento del servicio y normalización de colas.
- `MASS_OUTAGE_TRIGGERED`: Detección de caída masiva (>= 10 ONUs caídas en el mismo puerto PON o caja óptica).

```json
{
  "event": "DEVICE_ACTIVATED_GPS",
  "timestamp": "2026-10-19T22:40:00Z",
  "payload": {
    "order_id": "c7a8b9c0-1234-4567-89ab-cdef01234567",
    "customer_service_id": "b1a2c3d4-0000-1111-2222-333344445555",
    "device_serial": "ZTEGC1234567",
    "latitude": 10.4806,
    "longitude": -66.9036,
    "activated_at": "2026-10-19T22:40:00Z"
  }
}
```

### 4.4 Diagnóstico 360°, BGP Looking Glass e IPFIX

#### 4.4.1 `POST /api/v1/diagnostics/endpoint-360`

- **Propósito:** Suite unificada de diagnóstico para abonado o enlace en MikroTik v7: ejecuta Ping Multi-MTU secuencial (64B, 512B, 1472B DF-bit), parsea causas forenses de desconexión en `/log` (`link down`, `peer is not responding`, `user request`, `authentication failed`) y ejecuta muestreo Torch instantáneo (Top 5 flujos activos).
- **Feature Flag:** `isp_module_enabled`.
- **Rol Mínimo:** `SUPPORT_L1` / `FIELD_TECH` (`SUPPORT_L1`, `SUPPORT_L2`, `SUPPORT_L3`, `FIELD_TECH`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL`; `NOC_MONITOR` excluido).
- **Payload Entrada:**

  ```json
  {
    "router_id": "7b8d4f10-1234-4567-89ab-cdef01234567",
    "target_ip": "100.64.10.50",
    "device_serial": "ZTEGC1234567",
    "interface": "ether2"
  }
  ```

- **Respuesta (200 OK):**

  ```json
  {
    "router_id": "7b8d4f10-1234-4567-89ab-cdef01234567",
    "target_ip": "100.64.10.50",
    "device_serial": "ZTEGC1234567",
    "interface": "ether2",
    "overall_status": "OPTIMAL",
    "multi_mtu": {
      "ping_64": { "size": 64, "sent": 3, "received": 3, "packet_loss_pct": 0.0, "min_rtt_ms": 12.0, "avg_rtt_ms": 13.5, "max_rtt_ms": 15.0, "jitter_ms": 1.5, "df_bit": false },
      "ping_512": { "size": 512, "sent": 3, "received": 3, "packet_loss_pct": 0.0, "min_rtt_ms": 13.0, "avg_rtt_ms": 14.2, "max_rtt_ms": 15.5, "jitter_ms": 1.2, "df_bit": false },
      "ping_1472": { "size": 1472, "sent": 3, "received": 3, "packet_loss_pct": 0.0, "min_rtt_ms": 14.5, "avg_rtt_ms": 15.8, "max_rtt_ms": 17.0, "jitter_ms": 1.3, "df_bit": true },
      "mtu_dispersion_detected": false,
      "mtu_pass_1500": true
    },
    "disconnect_analysis": {
      "detected_reason": "none_detected",
      "last_disconnect_time": null,
      "matched_logs": []
    },
    "torch_top_flows": [
      { "protocol": "tcp", "port": 443, "src_address": "100.64.10.50", "dst_address": "1.1.1.1", "tx_rate_kbps": 2500.0, "rx_rate_kbps": 45000.0 }
    ],
    "diagnostic_timestamp": "2026-10-19T22:50:00Z"
  }
  ```

#### 4.4.2 `GET /api/v1/bgp/looking-glass/route`

- **Propósito:** Consulta de rutas BGP en RouterOS v7 sin acceso shell/SSH. Filtra por prefijo o CIDR.
- **Feature Flag:** `bgp_looking_glass_enabled`.
- **Rol Mínimo:** `SUPPORT_L1`, `NOC_MONITOR`.
- **Query Params:** `router_id={uuid}&prefix={cidr}&refresh={bool}`.
- **Respuesta (200 OK):**

  ```json
  {
    "router_id": "7b8d4f10-1234-4567-89ab-cdef01234567",
    "prefix": "1.1.1.0/24",
    "total_routes": 1,
    "routes": [
      {
        "prefix": "1.1.1.0/24",
        "gateway": "186.10.20.1",
        "immediate_gw": "186.10.20.1%ether1",
        "as_path": "65001 13335",
        "communities": ["65001:100", "65001:500"],
        "scope": 30,
        "active": true,
        "protocol": "bgp",
        "uptime": "1w2d"
      }
    ]
  }
  ```

#### 4.4.3 `GET /api/v1/bgp/looking-glass/advertised`

- **Propósito:** Consulta prefijos anunciados en vivo hacia un peer o carrier BGP upstream.
- **Feature Flag:** `bgp_looking_glass_enabled`.
- **Rol Mínimo:** `SUPPORT_L1`, `NOC_MONITOR`.
- **Query Params:** `router_id={uuid}&peer={peer_name}&refresh={bool}`.
- **Respuesta (200 OK):**

  ```json
  {
    "router_id": "7b8d4f10-1234-4567-89ab-cdef01234567",
    "peer": "ISP-Uplink-1",
    "total_advertised": 1,
    "advertisements": [
      {
        "peer": "ISP-Uplink-1",
        "prefix": "190.200.0.0/22",
        "nexthop": "186.10.20.2",
        "as_path": "65000",
        "origin": "igp",
        "communities": ["65000:10"]
      }
    ]
  }
  ```

#### 4.4.4 `GET /api/v1/traffic-flow/anomalies`

- **Propósito:** Escaneo y análisis de la tabla de conexiones de RouterOS v7 para identificar hosts abusivos, flood de conexiones o saturación de PPS.
- **Feature Flag:** `ipfix_analytics_enabled`.
- **Rol Mínimo:** `SUPPORT_L1`, `NOC_MONITOR`.
- **Query Params:** `router_id={uuid}&threshold_pps=1000&threshold_conns=500`.
- **Respuesta (200 OK):**

  ```json
  {
    "router_id": "7b8d4f10-1234-4567-89ab-cdef01234567",
    "threshold_pps": 1000,
    "threshold_conns": 500,
    "anomalies_detected": 1,
    "items": [
      {
        "ip_address": "192.168.88.240",
        "connection_count": 850,
        "estimated_pps": 1200,
        "protocols": ["tcp"],
        "anomaly_type": "HIGH_CONNECTION_COUNT",
        "severity": "HIGH"
      }
    ]
  }
  ```

#### 4.4.5 `POST /api/v1/traffic-flow/mitigate`

- **Propósito:** Mitigación de emergencia FastDrop / Blackhole bajo Safe Mode (60s) con registro de auditoría WORM inmutable.
- **Feature Flag:** `ipfix_analytics_enabled`.
- **Rol Mínimo:** `SUPPORT_L2`.
- **Payload Entrada:**

  ```json
  {
    "router_id": "7b8d4f10-1234-4567-89ab-cdef01234567",
    "target_ip": "192.168.88.240",
    "action": "fast_drop",
    "comment": "Mitigación SYN Flood",
    "duration_seconds": 3600
  }
  ```

- **Respuesta (200 OK):**

  ```json
  {
    "status": "MITIGATED",
    "router_id": "7b8d4f10-1234-4567-89ab-cdef01234567",
    "target_ip": "192.168.88.240",
    "action_taken": "fast_drop",
    "rule_or_list_id": "mitig-a1b2c3d4",
    "safemode_applied": true,
    "audit_event": "TRAFFIC_ANOMALY_MITIGATED"
  }
  ```

### 4.5 Suite Corporativa & Cumplimiento Normativo (Hito 20)

#### 4.5.1 Config Drift & Golden Baselines (`/api/v1/compliance`)

##### `GET /api/v1/compliance/golden-templates`

- **Propósito:** Listar las plantillas maestras (*Golden Templates*) de configuración homologada del Tenant.
- **Rol Mínimo:** `SUPPORT_L2` (`SUPPORT_L2`, `SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL` y `AUDITOR` en solo lectura; `NOC_MONITOR` excluido).
- **Respuesta (200 OK):** Array de `GoldenConfigTemplate` (`id`, `name`, `network_role`, `baseline_rsc_content`, `enforce_strict_firewall`, `enforce_ntp_dns`, etc.).

##### `POST /api/v1/compliance/golden-templates`

- **Propósito:** Crear una nueva plantilla maestra de configuración para un rol de red.
- **Rol Mínimo:** `SUPPORT_L3` (`SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL`).
- **Payload Entrada:**

  ```json
  {
    "name": "Baseline-CORE-Strict",
    "network_role": "CORE",
    "baseline_rsc_content": "/ip service set telnet disabled=yes\n/ip service set ftp disabled=yes",
    "enforce_strict_firewall": true,
    "enforce_ntp_dns": true
  }
  ```

##### `GET /api/v1/compliance/config-drift/{router_id}`

- **Propósito:** Comparar la configuración exportada en vivo (`/export verbose`) del router contra su plantilla maestra homologada.
- **Rol Mínimo:** `SUPPORT_L2` (`SUPPORT_L2`, `SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL` y `AUDITOR` en solo lectura; `NOC_MONITOR` excluido).
- **Respuesta (200 OK):**

  ```json
  {
    "router_id": "7b8d4f10-1234-4567-89ab-cdef01234567",
    "router_name": "Core-CCR2004",
    "network_role": "CORE",
    "drift_detected": true,
    "baseline_template_name": "Baseline-CORE-Strict",
    "added_lines": ["/ip service set telnet disabled=no"],
    "removed_lines": [],
    "diff_unified": "--- golden\n+++ active\n@@ -1 +1 @@\n-/ip service set telnet disabled=yes\n+/ip service set telnet disabled=no",
    "total_drift_lines": 1,
    "checked_at": "2026-10-19T20:00:00Z"
  }
  ```

##### `POST /api/v1/compliance/config-drift/revert`

- **Propósito:** Revertir la configuración del router a la plantilla homologada en 1 clic (*Auto-Revert*).
- **Protección:** Safe Mode (60s) forzoso y registro forense inmutable WORM encadenado `SHA-256` (`audit_logs` con `hash_chain` / `previous_hash`).
- **Rol Mínimo:** `SUPPORT_L3` (`SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL`; sujeto a interceptor Maker-Checker en producción).
- **Payload Entrada:**

  ```json
  {
    "router_id": "7b8d4f10-1234-4567-89ab-cdef01234567",
    "template_id": "tpl-uuid-optional",
    "enforce_safemode": true
  }
  ```

#### 4.5.2 Auditoría & Auto-Hardening CIS Benchmark (`/api/v1/compliance`)

##### `GET /api/v1/compliance/cis-catalog`

- **Propósito:** Catálogo canónico indexado de las 36 directivas de endurecimiento CIS Benchmark (16 Base + 10 ISP + 10 Empresa) con trazabilidad normativa y enlaces oficiales.
- **Rol Mínimo:** `SUPPORT_L2` (`SUPPORT_L2`, `SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL` y `AUDITOR` en solo lectura; `NOC_MONITOR` excluido).
- **Respuesta (200 OK):** Lista de 36 directivas con `code`, `title`, `category`, `weight`, `severity`, `enabled`, `profile_target`, `standard_ref`, `standard_url`, `reference_url`, `rationale` y `remediation_cmd`.

##### `GET /api/v1/compliance/cis-audit/{router_id}`

- **Propósito:** Auditar las 36 directivas de seguridad para MikroTik RouterOS v7 (con `evidence[]` granular por directiva fallida) y recálculo dinámico ponderado únicamente sobre las directivas activas por el operador (soberanía total).
- **Rol Mínimo:** `SUPPORT_L2` (`SUPPORT_L2`, `SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL` y `AUDITOR` en solo lectura; `NOC_MONITOR` excluido).
- **Respuesta (200 OK):**

  ```json
  {
    "router_id": "7b8d4f10-1234-4567-89ab-cdef01234567",
    "router_name": "Core-CCR2004",
    "security_score": 85,
    "compliance_grade": "B",
    "total_directives": 36,
    "passed_directives": 28,
    "failed_directives": 8,
    "directives": [
      {
        "code": "CIS-1.1",
        "title": "Deshabilitar servicios obsoletos e inseguros",
        "category": "CONTROL_PLANE",
        "weight": 10,
        "severity": "HIGH",
        "enabled": true,
        "passed": false,
        "finding": "Servicio telnet activo en puerto 23",
        "remediation_cmd": "/ip service set telnet disabled=yes",
        "profile_target": "ALL",
        "standard_ref": "CIS Benchmark 1.1 / NIST SP 800-123",
        "standard_url": "https://www.cisecurity.org/benchmark/mikrotik",
        "reference_url": "https://manual.mikrotik.com/docs/getting-started/securing-your-router.md#unused-services",
        "rationale": "Los protocolos Telnet, FTP y HTTP transmiten credenciales y sesiones en texto plano."
      }
    ],
    "audited_at": "2026-10-26T20:00:00Z"
  }
  ```

##### `POST /api/v1/compliance/cis-audit/{router_id}/auto-harden`

- **Propósito:** Auto-remediación asistida individual o global aplicando directivas CIS seguras bajo Safe Mode transaccional de 60 segundos (excluye `CIS-1.12` y `CIS-ISP-10`, omite `CIS-2.1`/`CIS-ISP-3` salvo `bgp_md5_key` explícito, y valida precondiciones `REQUIERE_PRECONDICION` antes de aplicar `CIS-ISP-5`/`CIS-1.7`/`CIS-ISP-1`/`CIS-1.10`, re-ejecutando `run_cis_audit` real al finalizar).
- **Rol Mínimo:** `SUPPORT_L3` (`SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL`).
- **Payload Entrada:**

  ```json
  {
    "directive_codes_to_apply": ["CIS-1.1", "CIS-ISP-1"]
  }
  ```

- **Respuesta (200 OK):**

  ```json
  {
    "router_id": "7b8d4f10-1234-4567-89ab-cdef01234567",
    "applied_directives_count": 2,
    "remediation_script": "/ip service set telnet disabled=yes\n/ip firewall raw add chain=prerouting src-address-list=bogons in-interface-list=WAN action=drop",
    "new_security_score": 95,
    "executed_under_safemode": true,
    "safemode_timeout_seconds": 60
  }
  ```

#### 4.5.3 Orquestación SD-WAN WireGuard Hub & Spoke (`/api/v1/sdwan`)

##### `POST /api/v1/sdwan/spokes`

- **Propósito:** Aprovisionamiento dinámico de un nuevo spoke SD-WAN WireGuard con cálculo de subred `/31` o `/30`.
- **Rol Mínimo:** `SUPPORT_L3` (`SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL`).
- **Payload Entrada:**

  ```json
  {
    "hub_router_id": "hub-uuid",
    "spoke_router_id": "spoke-uuid",
    "spoke_name": "Maracaibo-Branch",
    "routing_protocol": "BGP",
    "multi_wan_failover_enabled": true
  }
  ```

##### `GET /api/v1/sdwan/topology/{tenant_id}`

- **Propósito:** Obtener el grafo de topología SD-WAN del tenant con estado operativo de túneles y spokes.
- **Rol Mínimo:** `SUPPORT_L1` (y `AUDITOR`, `NOC_MONITOR` en solo lectura).

##### `POST /api/v1/sdwan/multi-wan/failover`

- **Propósito:** Desplegar política de conmutación Multi-WAN recursiva mediante scripts `netwatch` en RouterOS v7.
- **Rol Mínimo:** `SUPPORT_L3` (`SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL`).

#### 4.5.4 Seguridad L2 & Detección de Rogue DHCP (`/api/v1/switching`)

##### `GET /api/v1/switching/dhcp-snooping/{router_id}`

- **Propósito:** Inspeccionar estado de DHCP Snooping en bridges y lista de puertos confiables/no-confiables.
- **Rol Mínimo:** `SUPPORT_L1` (y `AUDITOR`, `NOC_MONITOR` en solo lectura; `SUPPORT_L2`, `SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL`).

##### `GET /api/v1/switching/rogue-dhcp/alerts/{router_id}`

- **Propósito:** Listar alertas de servidores DHCP no autorizados detectados en bridges del router.
- **Rol Mínimo:** `SUPPORT_L1` (y `AUDITOR`, `NOC_MONITOR` en solo lectura; `SUPPORT_L2`, `SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL`).

##### `POST /api/v1/switching/rogue-dhcp/isolate-port`

- **Propósito:** Aislamiento inmediato en 1 clic del puerto del intruso bajo Safe Mode (60s).
- **Rol Mínimo:** `SUPPORT_L3`.
- **Payload Entrada:**

  ```json
  {
    "router_id": "7b8d4f10-1234-4567-89ab-cdef01234567",
    "interface_name": "ether4",
    "reason": "Servidor DHCP rogue no autorizado detectado en bridge1"
  }
  ```

#### 4.5.5 Monitor de Cumplimiento de SLA para Enlaces Dedicados (`/api/v1/sla`)

##### `POST /api/v1/sla/probes/run`

- **Propósito:** Ejecutar ciclo inmediato de sondeo de latencia mínima/promedio/máxima/p95/p99 y jitter hacia el carrier.
- **Rol Mínimo:** `SUPPORT_L3`.

##### `GET /api/v1/sla/metrics/{router_id}`

- **Propósito:** Listar mediciones históricas de SLA y estado de cumplimiento contractual (`COMPLIANT` / `BREACH`).
- **Rol Mínimo:** `SUPPORT_L1` (y `AUDITOR`, `NOC_MONITOR` en solo lectura).

##### `GET /api/v1/sla/reports/export`

- **Propósito:** Generar informe oficial de cumplimiento de SLA para auditoría y reclamo de penalizaciones por caída/degradación.
- **Rol Mínimo:** `SUPPORT_L1` (y `AUDITOR`, `NOC_MONITOR` en solo lectura).

#### 4.5.6 Wi-Fi Corporativo CAPsMAN / WiFiWave2 (`/api/v1/wifi`)

> **Especificación Detallada:** Véase [Spec 51: Consola Táctica Interactiva CAPsMAN v7](./specs/51_INTERACTIVE_CAPSMAN_WIFI_V7_CONFIGURATION_AND_FLEET_PROVISIONING.md) para la matriz completa de mapeo REST, compatibilidad bimodal RouterOS v7.13+ moderno (`/interface/wifi/`) vs legado (`/caps-man/`), y Safe Mode de 60 segundos.

##### `GET /api/v1/wifi/capsman/{router_id}/overview`

- **Propósito:** Consultar el estado operativo del controlador central CAPsMAN, estado de activación, radios y APs remotos activos.
- **Rol Mínimo:** `FIELD_TECH` / `SUPPORT_L1` (y `AUDITOR` en solo lectura).

##### `POST /api/v1/wifi/capsman/{router_id}/manager/toggle`

- **Propósito:** Conmutar el estado del servicio gestor CAPsMAN (`enabled=yes/no`) con certificados automáticos y Safe Mode.
- **Rol Mínimo:** `SUPPORT_L3` (`SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL`).
- **Cabecera Requerida:** `Idempotency-Key: {uuid}`.

##### `GET /api/v1/wifi/capsman/{router_id}/ssids`

- **Propósito:** Listar configuraciones de SSID aprovisionadas en el router en tiempo real.
- **Rol Mínimo:** `FIELD_TECH` / `SUPPORT_L1` (y `AUDITOR` en solo lectura).

##### `POST /api/v1/wifi/capsman/{router_id}/configurations`

- **Propósito:** Crear una nueva configuración inalámbrica / SSID con asignación opcional de VLAN Datapath y perfil de seguridad.
- **Rol Mínimo:** `SUPPORT_L3` (`SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL`).
- **Cabecera Requerida:** `Idempotency-Key: {uuid}`.

##### `PATCH /api/v1/wifi/capsman/{router_id}/configurations/{cfg_id}`

- **Propósito:** Modificar parámetros de un SSID existente (nombre, VLAN, perfil de seguridad, estado deshabilitado).
- **Rol Mínimo:** `SUPPORT_L3` (`SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL`).

##### `DELETE /api/v1/wifi/capsman/{router_id}/configurations/{cfg_id}`

- **Propósito:** Eliminar una configuración inalámbrica del router bajo Safe Mode (previa validación de dependencias).
- **Rol Mínimo:** `SUPPORT_L3` (`SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL`).

##### `POST /api/v1/wifi/capsman/{router_id}/security-profiles`

- **Propósito:** Crear perfiles criptográficos WPA2-PSK / WPA3-SAE con soporte de roaming 802.11r/k/v.
- **Rol Mínimo:** `SUPPORT_L3` (`SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL`).

##### `POST /api/v1/wifi/capsman/{router_id}/provisioning`

- **Propósito:** Crear reglas de aprovisionamiento dinámico automático basadas en bandas (2.4GHz, 5GHz, 6GHz) o nombres de APs.
- **Rol Mínimo:** `SUPPORT_L3` (`SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL`).

##### `POST /api/v1/wifi/capsman/{router_id}/reprovision`

- **Propósito:** Forzar reenvío en caliente de configuraciones inalámbricas a todos los puntos de acceso remotos conectados.
- **Rol Mínimo:** `SUPPORT_L2`.

##### `GET /api/v1/wifi/clients/{router_id}`

- **Propósito:** Telemetría en tiempo real de clientes Wi-Fi conectados con niveles de señal RSSI (dBm), SNR (dB) y estándar de conexión.
- **Rol Mínimo:** `FIELD_TECH` / `SUPPORT_L1` (y `AUDITOR` en solo lectura).

##### `DELETE /api/v1/wifi/clients/{router_id}/{client_id}`

- **Propósito:** Expulsión táctica forzosa (*Kick Client*) de un cliente conectado para mitigar ataques o forzar roaming.
- **Rol Mínimo:** `SUPPORT_L2`.

##### `POST /api/v1/wifi/capsman/{router_id}/quick-setup`

- **Propósito:** Asistente rápido de despliegue en 1 clic: activa el manager, crea perfiles de seguridad, genera SSIDs corporativo y de invitados (aislado en VLAN) y crea reglas de provisioning en una sola transacción protegida por Safe Mode de 60s.
- **Rol Mínimo:** `SUPPORT_L3` (`SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL`).
- **Cabecera Requerida:** `Idempotency-Key: {uuid}`.

---

### 4.6 Automatización Táctica de Flota, Topología L2, Syslog, CVEs y Prometheus (Hito 23.4)

#### 4.6.1 Matriz de Vulnerabilidades CVE (`/api/v1/inventory/cves`)

##### `GET /api/v1/inventory/cves`

- **Propósito:** Evalúa en tiempo real toda la flota adoptada del tenant contra el catálogo de firmas CVE de RouterOS v7.
- **Parámetros Query:**
  - `source` *(opcional, string)*: Filtro por origen del boletín (`all`, `mikrotik`, `nist_nvd`). Por defecto evalúa ambas fuentes consolidadas.
- **Auto-Sincronización Diaria y Caché de 24 Horas:** Al ingresar por primera vez en el día, si el catálogo no ha sido actualizado en las últimas 24 horas (`rg:cve:sync_meta` ausente o expirado en KeyDB), el endpoint ejecuta una sincronización automática y transparente contra los boletines remotos oficiales de MikroTik Security y NIST NVD v2.0 REST API, marcando `auto_synced: true` e inicializando el TTL de 24 horas (`86400s`). Peticiones subsiguientes en ese periodo retornan `is_cache_fresh: true` y `auto_synced: false` sin descargas redundantes.
- **Feature Flag:** `cve_scanner_enabled`.
- **Rol Mínimo:** `SUPPORT_L1` / `FIELD_TECH` / `INVENTORY_MANAGER` / `NOC_MONITOR` (solo lectura; `SUPPORT_L2`+, `AUDITOR`).
- **Respuesta (200 OK):**

  ```json
  {
    "total_evaluated_routers": 45,
    "vulnerable_routers_count": 8,
    "critical_routers_count": 2,
    "high_routers_count": 6,
    "total_unique_cves": 4,
    "summary_by_severity": { "CRITICAL": 2, "HIGH": 6 },
    "vulnerable_routers": [
      {
        "router_id": "7b8d4f10-1234-4567-89ab-cdef01234567",
        "display_name": "Edge-CCR2004",
        "ros_version": "7.15.3",
        "total_vulnerabilities": 2,
        "critical_count": 1,
        "high_count": 1,
        "medium_count": 0,
        "max_cvss_score": 9.8,
        "recommended_target_version": "7.16.2",
        "vulnerabilities": [
          {
            "cve_id": "CVE-2023-32154",
            "title": "Desbordamiento de búfer en IPv6 Router Advertisement",
            "cvss_score": 9.8,
            "cvss_version": "4.0",
            "attack_vector": "NETWORK",
            "severity": "CRITICAL",
            "affected_versions_expr": ">=7.0.0,<7.9.2",
            "fixed_in_version": "7.9.2",
            "source": "BOTH",
            "description_es": "Desbordamiento en el procesamiento de paquetes IPv6 Neighbor Discovery.",
            "remediation": "Actualizar a RouterOS 7.9.2 o superior, o deshabilitar IPv6 temporalmente.",
            "published_date": "2023-05-22"
          }
        ]
      }
    ],
    "unanalyzed_cves": [],
    "last_synced_at": "2026-10-24T12:00:00Z",
    "cache_expires_at": "2026-10-25T12:00:00Z",
    "cache_ttl_seconds": 86400,
    "is_cache_fresh": true,
    "auto_synced": false,
    "timestamp": "2026-10-24T12:00:00Z"
  }
  ```

##### `POST /api/v1/inventory/cves/sync`

- **Propósito:** Sincroniza y actualiza el catálogo local de firmas de vulnerabilidades desde los boletines oficiales de MikroTik Security (`https://mikrotik.com/supportsec`) y el conector oficial de NIST NVD REST API v2.0 (`https://services.nvd.nist.gov/rest/json/cves/2.0`).
- **Feature Flag:** `cve_scanner_enabled`.
- **Rol Mínimo:** `SUPPORT_L3` (`SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL`).
- **Respuesta (200 OK):**

  ```json
  {
    "success": true,
    "source_url": "https://mikrotik.com/supportsec y https://services.nvd.nist.gov/rest/json/cves/2.0",
    "total_cves": 25,
    "sources_breakdown": {
      "mikrotik_rss": 20,
      "nist_nvd": 15,
      "overlap_both": 10
    },
    "updated_at": "2026-10-22T22:00:00Z",
    "message": "Catálogo de CVEs actualizado exitosamente desde MikroTik Security y NIST NVD v2.0."
  }
  ```

##### `GET /api/v1/inventory/cves/routers/{router_id}`

- **Propósito:** Evaluación detallada individual de vulnerabilidades para un router específico.
- **Feature Flag:** `cve_scanner_enabled`.
- **Rol Mínimo:** `SUPPORT_L1` / `FIELD_TECH` / `INVENTORY_MANAGER` / `NOC_MONITOR` (solo lectura; `SUPPORT_L2`+, `AUDITOR`).

#### 4.6.2 Topología Física Layer 2 (`/api/v1/topology/l2`)

##### `GET /api/v1/topology/l2`

- **Propósito:** Descubrimiento y generación del grafo de interconexión física Layer 2 cruzando adyacencias MNDP/LLDP y telemetría PoE (PSE vs PD) de la flota.
- **Feature Flag:** `l2_topology_enabled`.
- **Rol Mínimo:** `SUPPORT_L1` / `FIELD_TECH` / `INVENTORY_MANAGER` / `NOC_MONITOR` (solo lectura; `SUPPORT_L2`+, `AUDITOR`).
- **Query Params:** `refresh={bool}` (por defecto `false`, caché de 60s en KeyDB).
- **Respuesta (200 OK):**

  ```json
  {
    "nodes": [
      {
        "id": "7b8d4f10-1234-4567-89ab-cdef01234567",
        "display_name": "SW-PoE-Core",
        "ros_identity": "SW-Core",
        "model_name": "CRS328-24P-4S+RM",
        "board_name": "CRS328",
        "ros_version": "7.16",
        "status": "ONLINE",
        "ip_address": "10.0.0.1",
        "is_pse": true
      }
    ],
    "edges": [
      {
        "id": "edge:7b8d...:ether1-8c9e...:ether1",
        "source_router_id": "7b8d4f10-1234-4567-89ab-cdef01234567",
        "source_interface": "ether1",
        "target_router_id": "8c9e1a2b-3456-789a-bcde-f0123456789a",
        "target_interface": "ether1",
        "link_speed": "1Gbps",
        "is_poe_delivering": true,
        "poe_power_watts": 14.5,
        "protocol": "MNDP"
      }
    ],
    "total_nodes": 12,
    "total_edges": 15,
    "timestamp": "2026-10-20T21:00:00Z"
  }
  ```

#### 4.6.3 Receptor Syslog Efímero BSD (`/api/v1/routers/syslog`)

##### `GET /api/v1/routers/syslog/template`

- **Propósito:** Genera la plantilla CLI de aprovisionamiento en RouterOS v7 para reenviar eventos syslog en formato BSD RFC 3164 hacia el puerto UDP 5514 de RoSGrid.
- **Feature Flag:** `syslog_collector_enabled`.
- **Rol Mínimo:** `SUPPORT_L1` / `FIELD_TECH` / `INVENTORY_MANAGER` / `NOC_MONITOR` (solo lectura; `SUPPORT_L2`, `SUPPORT_L3`, `SUPERVISOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL`, `AUDITOR`; excluye `SERVICE_ACCOUNT`).
- **Respuesta (200 OK):** Devuelve comandos `/system logging action add ...` listos para aplicar.

##### `GET /api/v1/routers/{router_id}/syslog`

- **Propósito:** Consulta los eventos recientes de syslog almacenados en el RingBuffer circular de KeyDB (máx 500 entradas, sin persistencia en Postgres).
- **Feature Flag:** `syslog_collector_enabled`.
- **Rol Mínimo:** `SUPPORT_L1` / `FIELD_TECH` / `INVENTORY_MANAGER` / `NOC_MONITOR` (solo lectura; `SUPPORT_L2`+, `AUDITOR`).
- **Query Params:** `limit={int}` (1 a 500, por defecto 50).

#### 4.6.4 Exportador Prometheus OpenMetrics (`/api/v1/metrics/fleet`)

##### `GET /api/v1/metrics/fleet`

- **Propósito:** Endpoint de scraping dinámico para Prometheus / Grafana que expone las **9 métricas** de la flota de routers `PRODUCTION` en tenants `ACTIVE` extrayéndolas de KeyDB en microsegundos, sin almacenamiento en PostgreSQL.
- **Headers:** `Authorization: Bearer <ROSGRID_PROMETHEUS_SCRAPE_TOKEN>` (obligatorio fuera de desarrollo/QA).
- **Respuesta (200 OK / text/plain):**
  - Métricas: `rosgrid_router_status`, `rosgrid_router_cpu_percent`, `rosgrid_router_cpu_threshold_percent` (`level="warning|critical"`), `rosgrid_router_memory_usage_ratio`, `rosgrid_router_uptime_seconds`, `rosgrid_router_temperature_celsius`, `rosgrid_router_voltage_volts`, `rosgrid_router_active_cves_count` y `rosgrid_router_syslog_critical_events_total`.

#### 4.6.5 Actualizaciones Masivas PoE-Aware con Safety Stop, Sondeo de Canal y Auto-Detección CHR (`/api/v1/operations/ros-updates/*`)

##### `POST /api/v1/operations/ros-updates/check`

- **Propósito:** Configura el canal de actualización (`stable`, `long-term`, `testing`, `development`) en los routers seleccionados (`POST /rest/system/package/update/set`), consulta en vivo a los servidores de MikroTik (`POST /rest/system/package/update/check-for-updates`), inspecciona `/rest/system/routerboard` para detectar si el equipo es **CHR** (`CHR_OS_ONLY`) o **RouterBOARD físico** (`ROUTERBOARD_OS_AND_FIRMWARE`), y devuelve la versión instalada y la versión disponible (`latest_version`).

##### `POST /api/v1/operations/ros-updates/execute`

- **Propósito:** Ejecuta actualizaciones masivas de RouterOS v7 ordenadas topológicamente mediante DAG inverso (dispositivos terminales alimentados por PoE primero, switches inyectores intermedios después, core al final). En equipos físicos actualiza tanto RouterOS como el Firmware RouterBOOT (`POST /rest/system/routerboard/settings/set` con `auto-upgrade=yes` y `POST /rest/system/routerboard/upgrade`); en equipos **CHR** omite automáticamente las llamadas a RouterBOOT y actualiza únicamente el Sistema Operativo.
- **Parámetros Clave:**
  - `channel: str` (`stable`, `long-term`, `testing`, `development`).
  - `poe_aware: bool` (por defecto `true`).
  - `safety_stop_threshold_percent: float` (por defecto `1.0%`).
- **Gobernanza:** Si supera el umbral de fallos, activa el *Safety Stop*, aborta las etapas posteriores y emite alertas de alta prioridad.

#### 4.6.6 Plantillas de Configuración y Trabajos Masivos (`/api/v1/operations/templates*` y `/api/v1/operations/bulk-jobs*`)

##### `GET /api/v1/operations/templates`
- **Propósito:** Lista todas las plantillas de configuración disponibles para el tenant actual (`config_templates`). Si la tabla está vacía, autosembra de forma determinista el catálogo inicial de plantillas del sistema.
- **Roles Autorizados:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `SUPPORT_L3`, `SUPPORT_L2`.
- **Respuesta (200 OK):** Array de objetos plantilla con `id`, `name`, `description`, `target_category`, `variables_schema` y `steps`.

##### `GET /api/v1/operations/templates/presets`
- **Propósito:** Devuelve el catálogo inmutable de las **17 plantillas predefinidas (*Golden Configs*)** provistas por el sistema (`CLIENTE_NTP`, `DNS_CORPORATIVO_RESILIENTE`, `SNMP_V2C_MONITOREO_NOC`, `SYSLOG_CENTRALIZADO_ROSGRID`, `ISP_BGP_RPKI_STRICT_VALIDATION`, `ISP_CGNAT_DETERMINISTIC_OVERLOAD`, `ISP_IPV6_DUAL_STACK_PD`, `COPP_CONTROL_PLANE_PROTECTION`, `BCP38_ANTI_SPOOFING_FILTER`, `TCP_MSS_CLAMPING_OPTIMIZER`, `ENTERPRISE_BRIDGE_VLAN_TRUNK_ACCESS`, `QOS_CAKE_SMART_QUEUE`, `SDWAN_WIREGUARD_SITE_TO_SITE`, `NIGHTLY_ENCRYPTED_BACKUP_SFTP`, `ACTUALIZACION_ROUTEROS_Y_FIRMWARE`, `SEGURIDAD_L2_DHCP_SNOOPING_Y_OPTION82`, `HUSO_HORARIO_SISTEMA`).
- **Roles Autorizados:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `SUPPORT_L3`, `SUPPORT_L2`.
- **Respuesta (200 OK):** Array de presets con variables tipadas, pasos REST y scripts CLI correspondientes.

##### `POST /api/v1/operations/templates`
- **Propósito:** Crea una nueva plantilla de configuración personalizada para el tenant.
- **Roles Autorizados:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `SUPPORT_L3`.
- **Payload:** `TemplateCreateRequest` (`name`, `description`, `target_category`, `variables_schema`, `steps`).
- **Respuesta (201 Created):** Objeto plantilla creado.

##### `POST /api/v1/operations/templates/seed-defaults`
- **Propósito:** Sembrado explícito e idempotente de las plantillas predefinidas del sistema en la base de datos del tenant sin sobrescribir plantillas existentes.
- **Roles Autorizados:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `SUPPORT_L3`.
- **Respuesta (200 OK):** `{"seeded": int, "templates": [...]}`.

##### `GET /api/v1/operations/templates/{template_id}`
- **Propósito:** Obtiene el detalle completo y pasos REST de una plantilla específica.
- **Respuesta (200 OK):** Objeto plantilla con esquema de variables y lista de pasos.

##### `PUT /api/v1/operations/templates/{template_id}`
- **Propósito:** Actualiza el nombre, descripción, esquema de variables o pasos de una plantilla existente.
- **Roles Autorizados:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `SUPPORT_L3`.

##### `DELETE /api/v1/operations/templates/{template_id}`
- **Propósito:** Elimina de forma segura una plantilla personalizada. Las plantillas del sistema protegen la integridad referencial de trabajos históricos.
- **Roles Autorizados:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `SUPPORT_L3`.

##### `POST /api/v1/operations/bulk-jobs`
- **Propósito:** Encola y ejecuta un trabajo de configuración masiva sobre una lista seleccionada de routers empleando una plantilla de configuración.
- **Roles Autorizados:** `SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `SUPERVISOR`, `SUPPORT_L3`, `SUPPORT_L2` (con interceptor Maker-Checker automático para `SUPPORT_L2`).
- **Payload:** `BulkJobCreateRequest` (`template_id: UUID`, `target_router_ids: list[UUID]`, `variable_values: dict`, `use_safe_mode: bool = true`, `timeout_seconds: int = 60`).
- **Comportamiento:**
  - Sustituye de forma insensible a mayúsculas/minúsculas las variables ingresadas en cada paso REST (`_render_template_steps`).
  - Aplica un *Dead Man's Switch* Safe Mode en cada router (`rosgrid_safemode_*`).
  - Registra el resultado por router (`SUCCESS`, `FAILED`, `ROLLED_BACK`) en la base de datos y la bitácora WORM.
- **Respuesta (201 Created):** Objeto `BulkJobSummary` con `job_id`, `status`, `total_routers`, `success_count`, `failure_count` y marcas temporales.

##### `GET /api/v1/operations/bulk-jobs/{job_id}`
- **Propósito:** Obtiene el reporte detallado router por router de la ejecución de un trabajo masivo.
- **Respuesta (200 OK):** Detalle del trabajo incluyendo trazas de error individuales en caso de fallo.
- **Nota de Contrato:** No existe endpoint de listado global `GET /api/v1/operations/bulk-jobs`; la consulta de estado se realiza exclusivamente por `{job_id}`.

---

## 5. Sondas de Salud, Diagnóstico y Observabilidad

### 5.1 Sonda de Salud y Disponibilidad del Backend (`GET /health` y `GET /api/v1/health`)

- **Propósito:** Endpoint de sonda de liveness y readiness para balanceadores de carga, Kubernetes/Docker, reverse proxies Nginx y el indicador táctico de presencia en el frontend (`RgApiHealthBadge.vue`). Disponible tanto en la raíz `/health` como bajo el prefijo canónico `/api/v1/health`.
- **Autenticación:** No requerida (público, exento de CSRF y de verificaciones de sesión).
- **Parámetros de Consulta:**
  - `force: bool = false` (opcional): Si se envía `?force=true`, omite la caché en memoria y ejecuta la comprobación directa de PostgreSQL y KeyDB.
- **Caché en Memoria de Alto Rendimiento:**
  - En entornos productivos (`ROSGRID_ENV=production`), el estado de salud se cachea en la memoria RAM del proceso durante **5.0 segundos** mediante un cerrojo asíncrono (`asyncio.Lock`), previniendo condiciones de *Thundering Herd* cuando cientos de interfaces o navegadores consultan la salud simultáneamente.
- **Respuesta (200 OK — Sistema Operativo):**
  ```json
  {
    "status": "healthy",
    "service": "rosgrid-api",
    "version": "1.3.0",
    "database": "connected",
    "redis": "connected"
  }
  ```
- **Respuesta (503 Service Unavailable — Sistema Degradado):**
  ```json
  {
    "status": "unhealthy",
    "service": "rosgrid-api",
    "version": "1.3.0",
    "database": "disconnected",
    "redis": "disconnected"
  }
  ```

### 5.2 Arquitectura Dual de Métricas Prometheus (`GET /metrics` Plataforma y `GET /api/v1/metrics/fleet` Flota MikroTik)

- **Endpoint 1 — Plataforma RoSGrid (`GET /metrics`):**
  - **Propósito:** Exportación de métricas internas del motor FastAPI/Python (`http_requests_total`, `http_request_duration_seconds`, `http_requests_inprogress`, `process_resident_memory_bytes`, `process_cpu_seconds_total`) vía `prometheus_fastapi_instrumentator`.
  - **Autenticación:** Cabecera `Authorization: Bearer <ROSGRID_PROMETHEUS_SCRAPE_TOKEN>` **obligatoria en producción y staging** (`ROSGRID_ENV` distinto de `development`, `local`, `test` o `qa`); si `ROSGRID_PROMETHEUS_SCRAPE_TOKEN` no está configurado en producción/staging responde `401 Unauthorized`. En entornos locales de desarrollo/QA sin token definido permite scraping interno directo.
- **Endpoint 2 — Flota de Routers MikroTik (`GET /api/v1/metrics/fleet` — 9 Métricas OpenMetrics):**
  - **Propósito:** Exportación en formato OpenMetrics (`text/plain; version=0.0.4; charset=utf-8`) del estado operativo y salud de hardware de todos los routers MikroTik en estado `PRODUCTION` (en tenants `ACTIVE`) desde la memoria RAM de KeyDB (Zero-Metrics Storage):
    - `rosgrid_router_status`: Estado de alcanzabilidad (`1` = ONLINE, `0` = OFFLINE).
    - `rosgrid_router_cpu_percent`: Porcentaje de CPU en vivo (`0` a `100`).
    - `rosgrid_router_cpu_threshold_percent`: Umbral configurado de alerta de CPU (`level="warning|critical"`).
    - `rosgrid_router_memory_usage_ratio`: Proporción de RAM utilizada (`0.0` a `1.0`).
    - `rosgrid_router_uptime_seconds`: Tiempo continuo de actividad en segundos.
    - `rosgrid_router_temperature_celsius`: Temperatura de CPU o placa en °C (`/rest/system/health`).
    - `rosgrid_router_voltage_volts`: Voltaje DC en voltios (`/rest/system/health`).
    - `rosgrid_router_active_cves_count`: Conteo de vulnerabilidades por criticidad (`critical` y `high`).
    - `rosgrid_router_syslog_critical_events_total`: Total acumulado de eventos críticos Syslog.
  - **Autenticación:** Cabecera `Authorization: Bearer <ROSGRID_PROMETHEUS_SCRAPE_TOKEN>` y Feature Flag de Tenant `prometheus_fleet_exporter_enabled`.
  - **Plantillas Oficiales de Observabilidad:**
    - Tablero Grafana JSON: [`docs/examples/grafana/rosgrid_mikrotik_fleet_dashboard.json`](./examples/grafana/rosgrid_mikrotik_fleet_dashboard.json)
    - Manifiesto `prometheus.yml`: [`docs/examples/prometheus/prometheus.yml`](./examples/prometheus/prometheus.yml)
    - Reglas Alertmanager: [`docs/examples/prometheus/rosgrid-alerts.rules.yml`](./examples/prometheus/rosgrid-alerts.rules.yml)
  - **Especificación Completa:** Consulta [`docs/specs/55_GRANULAR_USER_PROFILE_FLAGS_TELEMETRY_BEACON_AND_PROMETHEUS_GRAFANA_OBSERVABILITY.md`](./specs/55_GRANULAR_USER_PROFILE_FLAGS_TELEMETRY_BEACON_AND_PROMETHEUS_GRAFANA_OBSERVABILITY.md).

### 5.3 Diagnóstico de Telemetría Anónima de Instancias Activas (Privacy-Preserving Heartbeat Beacon)

- **`GET /api/v1/system/telemetry-beacon/status`:**
  - **Propósito:** Permite a los administradores (`SUPERADMIN_GLOBAL` y `TENANT_ADMIN`) auditar el estado del worker de telemetría anónima hacia `rosgrid-web` (`https://rosgrid.net/api/telemetry/heartbeat`), verificando si está habilitado (`ROSGRID_TELEMETRY_BEACON_ENABLED`), el identificador irreversible `instance_id` (`HMAC-SHA256`), el intervalo de despacho (6 horas) y la marca temporal del último envío.
  - **Autenticación:** Requiere sesión activa de `SUPERADMIN_GLOBAL` o `TENANT_ADMIN`.
  - **Respuesta (200 OK):**
    ```json
    {
      "enabled": true,
      "instance_id": "a8f5f167f44f4964e6c998dee827110c0e5b9a2f7d8c1e3b4a5f6d7e8f9a0b1c",
      "beacon_url": "https://rosgrid.net/api/telemetry/heartbeat",
      "interval_seconds": 21600,
      "last_sent_at": "2026-11-01T14:00:00Z",
      "last_status": "http_202"
    }
    ```

- **`POST /api/v1/system/telemetry-beacon/trigger`:**
  - **Propósito:** Fuerza un latido anónimo inmediato fail-silent hacia el portal oficial `rosgrid-web`.
  - **Autenticación:** Requiere sesión activa exclusiva de `SUPERADMIN_GLOBAL`, cabecera `Idempotency-Key` y `X-CSRF-Token`.
  - **Respuesta (200 OK):** Detalle del latido despachado con `fleet_bucket` y estado devuelto por el receptor en el borde.

### 5.4 Paquete de Soporte y Diagnóstico 1-Click y Conector SIEM Multi-Protocolo del ISP (`Spec 72`)

- **`POST /api/v1/system/diagnostics/ui-error`:**
  - **Propósito:** Registra un evento del Ring Buffer de diagnóstico del navegador (`HTTP_ERROR`, `VUE_EXCEPTION`, `UNHANDLED_REJECTION`, `API_LATENCY`, `MANUAL_NOTE`) en la cola compartida del tenant en KeyDB (`rg:diagnostics:ui_errors:{tenant_id}`) adjuntando `reported_by_username` y `reported_by_role`, y lo reenvía de forma fail-silent al SIEM del ISP si está habilitado.
  - **Autenticación:** Abierto a cualquier rol interactivo autenticado del tenant (`SUPPORT_L1`, `SUPPORT_L2`, `SUPPORT_L3`, `FIELD_TECH`, `INVENTORY_MANAGER`, `NOC_MONITOR`, `SUPERVISOR`, `AUDITOR`, `TENANT_ADMIN`, `SUPERADMIN_GLOBAL`; excluye `SERVICE_ACCOUNT`), permitiendo capturar fallas ocurridas en las pantallas de los técnicos cuando el Admin descarga el paquete 1-Click.
- **`POST /api/v1/system/diagnostics/bundle`:**
  - **Propósito:** Genera en memoria un paquete de soporte comprimido (`.zip` por defecto o `.tar.gz`) codificado en Base64 (`bundle_base64`) con sanitización automática de secretos (`redacted_secrets_count`), conteniendo `metadata.json`, `frontend/ui_errors.json`, `backend/application_logs.log` y `backend/siem_forwarder_status.json`.
  - **Autenticación:** Requiere sesión activa de `SUPERADMIN_GLOBAL` o `TENANT_ADMIN`.
- **`GET /api/v1/system/siem-config`:**
  - **Propósito:** Consulta la configuración actual del conector SIEM del ISP (`GELF_UDP`, `GELF_HTTP`, `LOKI_HTTP`, `SYSLOG_UDP`, `SYSLOG_TCP`) para el tenant activo sin exponer el token secreto en texto plano (`has_auth_token: bool`).
- **`PUT /api/v1/system/siem-config`:**
  - **Propósito:** Actualiza en KeyDB (`rg:siem:config:{tenant_id}`) el protocolo, host, puerto, ruta HTTP, nivel mínimo de severidad y etiqueta de stream del colector SIEM del ISP.
- **`POST /api/v1/system/siem-config/test`:**
  - **Propósito:** Dispara un evento de prueba hacia el colector Graylog, Grafana Loki o Syslog configurado por el ISP y retorna el estado de entrega y la latencia medida en milisegundos (`latency_ms`).

### 5.5 Comprobador Pasivo de Nuevas Versiones contra GitHub Releases (Zero Auto-Update)

- **`GET /api/v1/system/version-check`:**
  - **Propósito:** Retorna el estado en caché de la versión instalada frente a la última release de GitHub (`rg:system:version_check` en KeyDB).
  - **Autenticación:** Requiere sesión activa de cualquier rol interactivo autenticado del tenant (excluye `SERVICE_ACCOUNT`).
  - **Respuesta (200 OK):** Detalle de `current_version`, `latest_version`, `update_available`, `release_url`, `published_at` y `last_status`.
- **`POST /api/v1/system/version-check/refresh`:**
  - **Propósito:** Fuerza la comprobación inmediata en GitHub Releases respetando cooldown de 60s en KeyDB (exclusivo `SUPERADMIN_GLOBAL`).
  - **Autenticación:** Requiere sesión activa exclusiva de `SUPERADMIN_GLOBAL`.

---

## 6. Resumen de Módulos Especializados ISP, Cumplimiento Corporativo y MCP Zero-Trust

> **Alcance del resumen final:** La siguiente tabla sintetiza los prefijos y rutas representativas de los módulos especializados y transversales de `fastapi/src/api/v1/` (el total completo expuesto por FastAPI es de **403 rutas registradas**, cubiertas por `195` escenarios BDD activos en `fastapi/test/api_test.feature` y validadas bidireccionalmente mediante `.agents/scripts/verify_no_orphan_api_endpoints.py`).

| Prefijo / Router | Módulo (`fastapi/src/api/v1/`) | Endpoints Principales |
| :--- | :--- | :--- |
| `/api/v1/ipam` | `ipam.py` | `GET/POST /vrfs`, `GET/POST /prefixes`, `GET /prefixes/{prefix_id}/next-available` (solo lectura), `POST /prefixes/{prefix_id}/reserve-next` (reserva atómica `SOFT_LOCKED`), `GET/POST /addresses`, `GET/POST /customer-services`, `POST /sync`, `POST /sync-all`, `POST /sync-mikrotik/{router_id}` |
| `/api/v1/bandwidth-profiles` | `subscribers.py` | `GET/POST ""`, `GET/PATCH/DELETE /{profile_id}`, `GET /{profile_id}/mikrotik-script` |
| `/api/v1/subscriber-devices` | `subscribers.py` | `GET/POST ""`, `GET/PATCH/DELETE /{device_id}`, `POST /{device_id}/ping`, `GET /{device_id}/live-candidates`, `GET /{device_id}/operational-status`, `GET /{device_id}/mikrotik-queue-script`, `POST /sync-dhcp`, `POST /simulate-from-dhcp`, `GET /template-csv`, `POST /import-csv/dry-run`, `POST /import-csv/commit` |
| `/api/v1/optical-boxes` | `optical_boxes.py` | `GET/POST ""`, `GET/PATCH/DELETE /{box_id}`, `GET /template-csv`, `POST /import-csv/dry-run`, `POST /import-csv/commit` |
| `/api/v1/field-ops` | `field_ops.py` | `GET/POST /orders`, `POST /verify/{customer_service_id}`, `POST /certify`, `POST /detect-fiber-cuts` |
| `/api/v1/network-services` | `network_services.py` | `GET /{service_id}`, `POST /{service_id}/isolate`, `POST /{service_id}/restore`, `POST /{service_id}/change-rate-limit` |
| `/api/v1/diagnostics` | `diagnostics_360.py` | `POST /endpoint-360` |
| `/api/v1/bgp/looking-glass` | `bgp_looking_glass.py` | `GET /route`, `GET /advertised` |
| `/api/v1/traffic-flow` | `traffic_flow.py` | `GET /anomalies`, `POST /mitigate` |
| `/api/v1/topology/l2` | `topology_l2.py` | `GET ""` |
| `/api/v1/inventory/cves` | `cve.py` | `GET ""`, `POST /sync`, `GET /routers/{router_id}` |
| `/api/v1/routers` | `syslog.py` | `GET /syslog/template`, `GET /{router_id}/syslog` |
| `/api/v1/compliance` | `compliance.py` | `GET/POST /golden-templates`, `GET /config-drift/{router_id}`, `POST /config-drift/revert`, `GET /cis-catalog`, `GET/PUT /cis-policies`, `GET/POST /cis-audit/{router_id}`, `POST /cis-audit/{router_id}/auto-harden` |
| `/api/v1/sdwan` | `sdwan.py` | `POST /spokes` (alias `/provision-spoke`), `GET /topology/{tenant_id}`, `POST /multi-wan/failover` (alias `/multi-wan-failover`) |
| `/api/v1/switching` | `switching.py` | `GET /dhcp-snooping/{router_id}`, `POST /dhcp-snooping/enable`, `GET /rogue-dhcp/alerts/{router_id}`, `POST /rogue-dhcp/isolate-port` |
| `/api/v1/sla` | `sla.py` | `GET /targets/{router_id}`, `GET /metrics/{router_id}`, `POST /probes/run`, `GET /reports/export` |
| `/api/v1/wifi` | `wifi.py` | `GET /capsman/{router_id}/overview`, `POST /capsman/{router_id}/manager/toggle`, `GET/POST /capsman/{router_id}/ssids`, `POST/PATCH/DELETE /capsman/{router_id}/configurations/{cfg_id}`, `GET/POST/DELETE /capsman/{router_id}/security-profiles`, `GET/POST/DELETE /capsman/{router_id}/provisioning`, `POST /capsman/{router_id}/reprovision`, `GET/DELETE /clients/{router_id}`, `POST /capsman/{router_id}/quick-setup` |
| `/api/v1/operations/notification-channels` | `notification_channels.py` | `GET/POST ""`, `PATCH/DELETE /{channel_id}`, `POST /{channel_id}/test` |
| `/api/v1/routers/{router_id}/webfig/system` y `.../tools` | `webfig_system_tools.py` | `GET /live-status`, `PATCH /identity`, `GET/POST/PATCH /users`, `GET/POST /scripts`, `GET /scheduler`, `GET /packages`, `POST /reboot`, `GET /safemode/status`, `POST /safemode/{verify,confirm,rollback}`, `POST /tools/{ping,traceroute,torch}`, `GET /tools/logs` |
| `/api/v1/routers/{router_id}/webfig/ipv6` | `webfig_ipv6.py` | `GET/POST/PATCH/DELETE /addresses`, `/dhcp-clients`, `/dhcp-servers`, `/pools`, `GET /neighbors`, `GET /nd` |
| `/api/v1/maintenance` | `maintenance.py` | `GET/POST /windows` (canónico; alias raíz `GET/POST ""`), `DELETE /windows/{window_id}` (alias `DELETE /{window_id}`), `POST /windows/{window_id}/cancel` |
| `/api/v1/rbac` | `rbac.py` | `GET /roles`, `GET /actions`, `PUT /roles/{role_name}/permissions`, `POST /roles/{role_name}/reset` |
| `/api/v1/audit/logs` | `audit.py` | `GET ""` (filtros `category` → `event_category`, `action`, `limit` `1..200`, orden `seq_num DESC`), `GET /export` (máx `5000`), `POST /verify-integrity` (verificación cadena WORM `SHA-256` en `ORDER BY seq_num ASC, created_at ASC, id ASC`) |
| `/api/v1/sessions` | `sessions.py` | `GET /active`, `POST /heartbeat` (`NOC_MONITOR`), `DELETE /{session_id}?reason=...`, `DELETE /user/{user_id}/all?reason=...` |
| `/api/v1/operations/approvals` | `approvals.py` | `GET ""`, `POST /{approval_id}/approve`, `POST /{approval_id}/reject` |
| `/api/v1/tenants` | `tenants.py` | `GET/POST ""`, `GET/PATCH /{tenant_id}`, `GET/PATCH/PUT /{tenant_id}/features`, `GET /{tenant_id}/features/audit`, `POST /{tenant_id}/onboarding-complete` |
| `/api/v1/auth` | `auth.py` | `GET /bootstrap-status`, `POST /bootstrap`, `POST /register`, `POST /login`, `POST /2fa/verify`, `POST /2fa/confirm-enrollment`, `POST /refresh`, `POST /logout`, `POST /session-closing`, `POST /switch-tenant`, `GET /me` |
| `/api/v1/system` | `system.py` | `POST /diagnostics/ui-error`, `POST /diagnostics/bundle`, `GET/PUT /siem-config`, `POST /siem-config/test`, `GET /telemetry-beacon/status`, `POST /telemetry-beacon/trigger`, `GET /version-check`, `POST /version-check/refresh` |
| `/api/v1/mcp` | `mcp.py` | `POST /api/v1/mcp` (Exclusivo `SERVICE_ACCOUNT` con `scope: "mcp_only"` y `allowed_cidr_list` no vacío; MCP v2 con 36 tools semánticas —30 solo-lectura + 6 mutaciones Maker-Checker `AWAITING_APPROVAL`—, `prompts/list`, `prompts/get`, `resources/list`, `resources/read`, rate-limit diferenciado 60/15 req/min), `GET /api/v1/mcp/skill` (`SKILL.md` con 12 SOP Playbooks) |





