# 07 — Guía de Integración IA: Model Context Protocol (MCP) para Hermes Agent y Claude

Este manual técnico detalla la arquitectura, configuración y catálogo del **Servidor Model Context Protocol (MCP) Integrado** de **RoSGrid** (`POST /api/v1/mcp`). Permite que agentes inteligentes como **Hermes Agent** (agente de operaciones autónomas), **Claude Desktop / Claude Code** y orquestadores DevSecOps inspeccionen, diagnostiquen y propongan cambios en flotas MikroTik RouterOS v7+ con seguridad Multi-Tenant, control CIDR, bitácora WORM y freno obligatorio **Maker-Checker con Safe Mode (60s)**.

---

## 1. Arquitectura de Seguridad y Gobernanza MCP

```mermaid
flowchart TB
    subgraph "Agentes IA Externos"
        Hermes[Hermes Agent / Docker Autónomo]
        Claude[Claude Desktop / Claude Code]
    end

    subgraph "Barrera de Seguridad Perimetral"
        CIDR{Validación de Origen CIDR}
        RoleAuth{Rol SERVICE_ACCOUNT?}
        RateLimit{KeyDB Rate Limit 60 read / 15 mut req/min}
    end

    Hermes -->|JSON-RPC 2.0 Streamable HTTP| CIDR
    Claude -->|POST /api/v1/mcp| CIDR
    CIDR --> RoleAuth
    RoleAuth --> RateLimit

    subgraph "Servidor MCP v2 RoSGrid (FastAPI)"
        RateLimit --> Dispatcher[Dispatcher JSON-RPC 2.0 v2]
        Dispatcher --> ToolsList["tools/list (36 Tools Semánticas)"]
        Dispatcher --> PromptsList["prompts/list & prompts/get (12 SOPs)"]
        Dispatcher --> ResourcesList["resources/list & resources/read (4 URIs RLS)"]
        Dispatcher --> ToolExec["tools/call (Ejecutor Aislado)"]
        ToolExec --> AuditWORM[(Bitácora WORM: MCP_AI_TOOL_CALL)]
    end

    subgraph "Freno de Seguridad y Enlace a MikroTik"
        ToolExec --> ReadTools["30 Tools Solo-Lectura: Descubrimiento, Read-Only Universal, L1/L2, Tier-3 ISP, Snapshots e Histórico"]
        ToolExec --> MutationTools["6 Mutaciones Nivel 3 (Maker-Checker AWAITING_APPROVAL y Safe Mode 60s)"]
        
        ReadTools -->|Pool TLS Keep-Alive| MikroTik[MikroTik RouterOS v7]
        MutationTools -->|ApprovalRequest PENDING| MakerChecker[Bandeja approval_requests: AWAITING_APPROVAL]
        MakerChecker -.->|Supervisión Humana Requerida| Supervisor[Supervisor Humano en WebFig]
        Supervisor -->|Aprobación Explícita| SafeMode[Ejecución con Safe Mode 60s]
        SafeMode --> MikroTik
    end
```

### 1.1 Principios de Seguridad Innegociables

1. **Superficie de Ataque Cero por Defecto:** En `fastapi/src/core/config.py` y `.env`, `ROSGRID_MCP_ENABLED` está en `false`. Si no se activa explícitamente, cualquier petición al endpoint devuelve inmediatamente HTTP `404 Not Found`.
2. **Rol Exclusivo `SERVICE_ACCOUNT` y Lista Blanca CIDR Obligatoria:** Solo tokens Bearer pertenecientes exclusivamente al rol `SERVICE_ACCOUNT` pueden interactuar con el endpoint. Cada cuenta debe tener configurada una lista no vacía `allowed_cidr_list` (ej. `["10.0.10.0/24", "192.168.1.50/32"]`); una lista vacía `[]` o una IP fuera de rango es rechazada inmediatamente con HTTP `403 Forbidden`.
3. **Protección contra Ruido Vecino (*Rate-Limiting* Diferenciado en KeyDB):** Contadores atómicos separados de 60 segundos para lecturas (`mcp:ratelimit:read:{tenant_id}:{user_id}`, `ROSGRID_MCP_READ_RATE_LIMIT_PER_MIN=60`) y mutaciones Maker-Checker (`mcp:ratelimit:mut:{tenant_id}:{user_id}`, `ROSGRID_MCP_MUTATION_RATE_LIMIT_PER_MIN=15`), preservando retrocompatibilidad con `ROSGRID_MCP_RATE_LIMIT_PER_MIN`. Al superarse, responde HTTP `429 Too Many Requests`.
4. **Aislamiento *Split-Credential* (Cero Acceso a la Bóveda):** Ninguna herramienta MCP permite a la IA leer contraseñas de routers. La IA opera invocando las herramientas mediante el `router_id`; el backend resuelve internamente las credenciales y maneja la sesión HTTPS.
5. **Freno Obligatorio *Maker-Checker* en las 6 Herramientas de Mutación Nivel 3:** Los agentes IA **jamás pueden modificar directamente** el router MikroTik. Las 6 herramientas de mutación (`rosgrid_reconnect_pppoe_client`, `rosgrid_propose_network_change`, `rosgrid_isolate_subscriber`, `rosgrid_restore_subscriber`, `rosgrid_change_rate_limit` y `rosgrid_execute_poe_aware_upgrade`) insertan la propuesta forzosamente en `approval_requests` con estado `PENDING` (`status: "AWAITING_APPROVAL"`) para que un operador humano (`Checker`) la apruebe y ejecute:
   - `rosgrid_propose_network_change` ejecuta bajo **Safe Mode (*Dead Man's Switch* 60s)**.
   - `rosgrid_reconnect_pppoe_client` resuelve dinámicamente el `.id` activo de `pppoe_username` en `/ppp/active` al instante de aprobar.
   - `rosgrid_isolate_subscriber`, `rosgrid_restore_subscriber` y `rosgrid_change_rate_limit` ejecutan aprovisionamiento técnico idempotente (`Idempotency-Key`) sobre `AISLADOS_TECNICO` y `Simple Queues`.
   - `rosgrid_execute_poe_aware_upgrade` ejecuta por etapas DAG PoE-aware con *Safety Stop* automático.
6. **Trazabilidad Forense WORM:** Toda invocación a `tools/call` queda sellada criptográficamente en `audit_logs` con `event_category = "MCP_AI_TOOL_CALL"` (y `event_action` con el nombre de la herramienta).

### 1.2 ¿De Dónde Sale el Token Bearer y Cómo se Genera?

Para que un agente de IA pueda interactuar de manera desatendida y continua con `POST /api/v1/mcp` sin requerir interacción con navegador web ni desafíos 2FA manuales, RoSGrid implementa dos vías de emisión de **Tokens de Servicio de Larga Duración**, ambas con registro de sesión y supervisión activa en KeyDB:

#### Método A — Interfaz Gráfica Web (Recomendado)

1. Ingrese a la plataforma RoSGrid con un rol administrativo (`SUPERADMIN_GLOBAL` o `TENANT_ADMIN`).
2. Diríjase al menú **Usuarios y Permisos** (`/users`).
3. Localice la fila de la cuenta de servicio (`SERVICE_ACCOUNT`) y presione el botón **⚡ Token MCP**.
4. En el modal interactivo:
   - Seleccione el período de vigencia deseado: **30 días**, **90 días**, **180 días**, **365 días (1 año)** o **730 días (2 años)**.
   - Revise la lista blanca CIDR asociada al agente para garantizar que su IP de origen esté autorizada.
   - Haga clic en **⚡ Generar Token de Acceso MCP**.
5. Copie el token JWT generado o expanda el acordeón de configuración para obtener los bloques JSON listos para **Claude Desktop** (`claude_desktop_config.json`) o variables de entorno para **Hermes Agent**.

> [!TIP]
> **Supervisión y Kill-Switch en Tiempo Real:** Todos los tokens generados se registran de inmediato en la pantalla de **Sesiones Activas & Kill-Switch** (`/sessions`). En la pestaña **Agentes IA MCP** podrá visualizar la vigencia restante, la autoría de emisión (`Por: @usuario`), los CIDR autorizados y revocar el acceso en 1 clic en caso de comportamiento anómalo.

#### Método B — Terminal CLI (Dentro del Contenedor)

En el servidor donde corre RoSGrid, puede ejecutar el script de mantenimiento dentro del contenedor de la API:

```bash
docker exec -it rosgrid_api python3 /app/scripts/generar_token_mcp.py --username <NOMBRE_SERVICE_ACCOUNT> --expiry-days 365
```

- **¿Qué hace internamente?**
  - Valida la cuenta y su rol `SERVICE_ACCOUNT`.
  - Genera un `session_id` UUIDv4 y registra la sesión activa en KeyDB (`rg:{tenant_id}:sess:{session_id}`) con TTL y metadatos de autoría (`issued_by_username: "CLI (Terminal)"`).
  - Emite el JWT `HS256` con los claims requeridos (`sub`, `tid`, `tslug`, `sid`, `rol`).
  - La sesión también se refleja en la vista de **Sesiones Activas** del frontend para su revocación centralizada.

---

## 2. Protocolo de Transporte: JSON-RPC 2.0 sobre `POST /api/v1/mcp`

El endpoint implementa el estándar **MCP Streamable HTTP** sobre JSON-RPC 2.0.

### 2.1 Método `initialize`

Negociación inicial de versión y capacidades:

```json
// Petición
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "initialize",
  "params": {}
}

// Respuesta
{
  "jsonrpc": "2.0",
  "id": 1,
  "result": {
    "protocolVersion": "2025-03-26",
    "capabilities": {
      "tools": {
        "listChanged": false
      },
      "prompts": {
        "listChanged": false
      },
      "resources": {
        "subscribe": false,
        "listChanged": false
      }
    },
    "serverInfo": {
      "name": "rosgrid-mcp-server",
      "version": "1.3.0"
    }
  }
}
```

### 2.2 Métodos `ping` y `notifications/initialized`

Verificación de latencia y confirmación de sesión:

```json
// Petición
{
  "jsonrpc": "2.0",
  "id": 2,
  "method": "ping"
}

// Respuesta
{
  "jsonrpc": "2.0",
  "id": 2,
  "result": {}
}
```

### 2.3 Métodos `tools/list`, `prompts/list`, `prompts/get`, `resources/list` y `resources/read`

- `tools/list`: devuelve el catálogo de las **36 herramientas semánticas MCP** con sus esquemas JSON de entrada (`inputSchema`).
- `prompts/list` y `prompts/get`: exponen los **12 SOP Playbooks** (`SOP-1` a `SOP-12`) con sustitución segura de parámetros y auditoría WORM.
- `resources/list` y `resources/read`: exponen los **4 Recursos MCP** con RLS multi-tenant y `UserRouterPermission` (`rosgrid://skill/noc-operator`, `rosgrid://tenant/inventory/summary`, `rosgrid://tenant/topology/l2`, `rosgrid://tenant/maintenance/active`).

---

## 3. Catálogo Detallado de las 36 Herramientas Semánticas MCP (30 Solo-Lectura + 6 Maker-Checker)

### Herramienta 1: `rosgrid_list_inventory`

- **Nivel de Riesgo:** Solo Lectura.
- **Descripción:** Lista los routers MikroTik autorizados para la cuenta con su ID, nombre, identidad RouterOS, modelo, versión v7, estado de conexión y TOFU SSL.
- **Argumentos:**
  - `status_filter` (opcional): `"ONLINE"` o `"OFFLINE"`.
  - `role_filter` (opcional): rol de red o etiqueta (ej. `"CORE_BGP"`, `"BRAS_PPPOE"`).
- **Ejemplo de Invocación:**

```json
{
  "jsonrpc": "2.0",
  "id": 10,
  "method": "tools/call",
  "params": {
    "name": "rosgrid_list_inventory",
    "arguments": { "status_filter": "ONLINE" }
  }
}
```

---

### Herramienta 2: `rosgrid_get_router_health`

- **Nivel de Riesgo:** Solo Lectura.
- **Descripción:** Consulta el estado físico del equipo (CPU%, RAM libre/total, Uptime, Temperatura en °C y Voltaje en V).
- **Argumentos:**
  - `router_id` (UUID requerido).
- **Respuesta:**

```json
{
  "status": "OK",
  "data": {
    "router_id": "c7a8b9c0-1234-4567-89ab-cdef01234567",
    "cpu_load": 12,
    "free_memory_mb": 850.2,
    "total_memory_mb": 1024.0,
    "uptime": "42d 15h 22m",
    "temperature_c": 39.5,
    "voltage_v": 24.1
  }
}
```

---

### Herramienta 3: `rosgrid_check_sfp_optical_ddm`

- **Nivel de Riesgo:** Solo Lectura.
- **Descripción:** Consulta el diagnóstico óptico DDM de módulos de fibra SFP/SFP+/QSFP (`sfp_rx_power_dbm`, `sfp_tx_power_dbm`, `sfp_temperature_c`, `sfp_voltage_v`, `sfp_tx_bias_ma`, `sfp_wavelength_nm`, `link_status`, `rate`, `sfp_module_present`, `sfp_rx_loss`, `sfp_tx_fault`) y clasifica la señal en `OPTIMAL`, `WARNING_LOW_LIGHT` (`< -22.0 dBm`), `CRITICAL_LOW_LIGHT` (`< -27.0 dBm`), `WARNING_HIGH_POWER` (`> -3.0 dBm`) o `NO_SIGNAL_OR_UNSUPPORTED` (cuando el valor es nulo o no finito).
- **Argumentos:**
  - `router_id` (UUID requerido).
  - `interface_name` (opcional, ej. `"sfp-sfpplus1"`). Si se omite, autodescubre hasta 16 puertos SFP/SFP+/QSFP/combo en `/interface/ethernet` y devuelve `auto_discovered`, `total_sfp_interfaces`, `alerts_count` e `interfaces[]` (o `status: "NO_SFP_INTERFACES_FOUND"`).
- **Respuesta:**

```json
{
  "status": "OK",
  "data": {
    "router_id": "c7a8b9c0-1234-4567-89ab-cdef01234567",
    "interface": "sfp-sfpplus1",
    "sfp_rx_power_dbm": -22.4,
    "sfp_tx_power_dbm": -3.2,
    "sfp_temperature_c": 41.0,
    "sfp_voltage_v": 3.3,
    "sfp_tx_bias_ma": 15.2,
    "sfp_wavelength_nm": 1310.0,
    "sfp_rx_loss": false,
    "sfp_tx_fault": false,
    "optical_status": "WARNING_LOW_LIGHT"
  }
}
```

---

### Herramienta 4: `rosgrid_inspect_routing_bgp_ospf`

- **Nivel de Riesgo:** Solo Lectura.
- **Descripción:** Devuelve el estado de sesiones BGP v7 (estado `established`, prefijos recibidos, uptime) y adyacencias OSPF activas.
- **Argumentos:**
  - `router_id` (UUID requerido).
  - `protocol` (opcional: `"bgp"`, `"ospf"`, `"all"`, default `"all"`).

---

### Herramienta 5: `rosgrid_run_live_diagnostic`

- **Nivel de Riesgo:** Diagnóstico Activo Acotado.
- **Descripción:** Ejecuta una prueba de ping o traceroute acotada (máximo 5 paquetes) desde el MikroTik hacia un destino con soporte de VRF, IP origen, interfaz, tamaño MTU, bandera DF y resumen estructurado (`summary`: RTT mín/prom/máx, jitter, `%` de pérdida o saltos con timeout).
- **Argumentos:**
  - `router_id` (UUID requerido).
  - `tool` (`"ping"` o `"traceroute"`).
  - `target` (IP o FQDN).
  - `count` (entero de `1` a `5`, default `4`).
  - `vrf` (cadena opcional): nombre de tabla VRF en RouterOS v7 (`vrf`).
  - `src_address` (cadena opcional): dirección IPv4/IPv6 de origen (`src-address`).
  - `interface` (cadena opcional): interfaz saliente para la sonda.
  - `size` (entero opcional, `28` a `1500`): tamaño de paquete en bytes.
  - `do_not_fragment` (booleano opcional): fija `do-not-fragment=yes|no` para diagnóstico de MTU.
  - `max_hops` (entero opcional, `1` a `30`): máximo de saltos en `traceroute`.
  - `ip_version` (cadena opcional: `"ipv4"` o `"ipv6"`): valida consistencia de familia IP en `target` y `src_address`.

---

### Herramienta 6: `rosgrid_compare_config_diff`

- **Nivel de Riesgo:** Solo Lectura Forense.
- **Descripción:** Ejecuta el comparador Diff estilo Git (`unified_diff`) sobre los respaldos `.rsc` para determinar exactamente qué línea cambió antes de una caída.
- **Argumentos:**
  - `router_id` (UUID requerido).
  - `base_backup_id` (UUID requerido).
  - `target_backup_id` (UUID opcional o `"LIVE"`).

---

### Herramienta 7: `rosgrid_reconnect_pppoe_client`

- **Nivel de Riesgo:** **Gobernada por Freno Maker-Checker (`AWAITING_APPROVAL` / Safe Mode 60s).**
- **Descripción:** Registra una solicitud de aprobación (`ApprovalRequest`) para reiniciar limpiamente la sesión activa de un abonado PPPoE tras validación de un operador humano (`Checker`).
- **Argumentos:**
  - `router_id` (UUID requerido).
  - `pppoe_username` (string requerido).
  - `reason` (string requerido con la justificación del reinicio).

---

### Herramienta 8: `rosgrid_propose_network_change`

- **Nivel de Riesgo:** **Gobernada por Freno Maker-Checker (HTTP 202).**
- **Descripción:** Ningún agente IA aplica cambios directamente en el MikroTik. Esta herramienta inserta la propuesta en la bandeja de aprobación humana `approval_requests`.
- **Argumentos:**
  - `router_id` (UUID requerido).
  - `category` (ej. `"FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE"`, `"ROUTING_BGP_OSPF_DEFAULT_CHANGE"`, `"WAN_TRUNK_INTERFACE_OR_IP_CHANGE"`).
  - `ros_path` (ej. `"/ip/firewall/filter"`).
  - `http_method` (`"POST"`, `"PATCH"`, `"DELETE"`, `"PUT"`).
  - `payload` (objeto con la configuración RouterOS v7).
  - `justification` (texto obligatorio explicando el motivo del cambio).
- **Respuesta (202 Accepted):**

```json
{
  "status": "OK",
  "data": {
    "status": "AWAITING_APPROVAL",
    "approval_request_id": "9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d",
    "message": "Propuesta enviada exitosamente a la bandeja de aprobación Maker-Checker (Safe Mode 60s)"
  }
}
```

---

### Herramienta 9: `rosgrid_run_360_diagnostics`

- **Nivel de Riesgo:** Diagnóstico Técnico Avanzado.
- **Descripción:** Ejecuta una batería completa de pruebas: ping multi-MTU (64B, 512B, 1472B DF-bit), análisis del historial de logs en RouterOS para determinar la causa de desconexión (`link down`, `peer not responding`, `user request`) y muestreo Torch de flujos activos con resolución dinámica de interfaz (`torch_interface_resolved`).
- **Argumentos:**
  - `router_id` (UUID requerido).
  - `target_ip` (string requerido).
  - `device_serial` (string opcional).
  - `interface` (string opcional): interfaz para Torch; si se omite, se resuelve automáticamente vía `/ppp/active`, `/ip/route/check` o primera interfaz `running=true`.

---

### Herramienta 10: `rosgrid_isolate_subscriber`

- **Nivel de Riesgo:** **Gobernada por Freno Maker-Checker (`AWAITING_APPROVAL` / Safe Mode 60s).**
- **Descripción:** Registra una propuesta de aislamiento técnico de un suscriptor en MikroTik (bloqueo por lista de firewall `AISLADOS_TECNICO` o degradación a 64k) sujeta a aprobación humana (`Checker`).
- **Argumentos:**
  - `subscriber_device_id` (UUID requerido).
  - `reason` (string justificando el aislamiento).
  - `idempotency_key` (UUIDv7 opcional).

---

### Herramienta 11: `rosgrid_restore_subscriber`

- **Nivel de Riesgo:** **Gobernada por Freno Maker-Checker (`AWAITING_APPROVAL` / Safe Mode 60s).**
- **Descripción:** Registra una propuesta para restaurar el servicio normal de un equipo previamente aislado, sujeta a aprobación humana (`Checker`).
- **Argumentos:**
  - `subscriber_device_id` (UUID requerido).
  - `idempotency_key` (UUIDv7 opcional).

---

### Herramienta 12: `rosgrid_change_rate_limit` (Alias: `rosgrid_change_subscriber_rate_limit`)

- **Nivel de Riesgo:** **Gobernada por Freno Maker-Checker (`AWAITING_APPROVAL` / Safe Mode 60s).**
- **Descripción:** Registra una propuesta para aplicar un nuevo perfil de velocidad (Queue Simple / PCQ con parámetros de Burst) al equipo tras aprobación humana (`Checker`).
- **Argumentos:**
  - `subscriber_device_id` (UUID requerido).
  - `bandwidth_profile_id` (UUID requerido).
  - `idempotency_key` (UUID opcional).

---

### Herramienta 13: `rosgrid_query_bgp_looking_glass`

- **Nivel de Riesgo:** Solo Lectura de Enrutamiento BGP.
- **Descripción:** Realiza consultas directas a la tabla BGP de RouterOS v7 para verificar el camino óptimo (AS-Path), comunidades y prefijos anunciados o recibidos hacia proveedores de tránsito.
- **Argumentos:**
  - `router_id` (UUID requerido).
  - `query_type` (`"route"` o `"advertised"`).
  - `prefix` (string CIDR, ej. `"1.1.1.0/24"`).
  - `peer_session` (string opcional para consultar un peer específico).
  - `refresh` (booleano opcional, por defecto `false`): omite caché KeyDB y consulta directamente el router.

---

### Herramienta 14: `rosgrid_check_config_drift`

- **Nivel de Riesgo:** Auditoría de Cumplimiento Corporativo.
- **Descripción:** Compara la configuración en ejecución del router contra la Plantilla Maestra (*Golden Baseline Template*) de la empresa y devuelve el diff semántico de líneas no autorizadas.
- **Argumentos:**
  - `router_id` (UUID requerido).

---

### Herramienta 15: `rosgrid_run_cis_audit`

- **Nivel de Riesgo:** Auditoría de Ciberseguridad.
- **Descripción:** Evalúa en vivo las 36 directivas críticas de endurecimiento CIS Benchmark (`16 Base + 10 ISP + 10 CORP`) en RouterOS v7 y retorna el Security Score (0 a 100) junto con la lista detallada de vulnerabilidades y evidencias granulares (`evidence[]`) detectadas.
- **Argumentos:**
  - `router_id` (UUID requerido).

---

### Herramienta 16: `rosgrid_detect_mass_outage`

- **Nivel de Riesgo:** Monitoreo y Respuesta a Incidentes.
- **Descripción:** Analiza en memoria efímera el estado de los equipos de última milla y determina si hay una caída masiva activa en un sector, rama PON o switch, evaluando si supera el umbral configurado (`mass_outage_threshold`).
- **Argumentos:**
  - `threshold_onus` (entero opcional `>= 1`, por defecto `3`): mínimo de ONUs offline en el mismo puerto PON / caja NAP para declarar incidente.
  - `tenant_id` (UUID opcional; solo `SUPERADMIN_GLOBAL` puede consultar otro tenant).

---

### Herramienta 17: `rosgrid_get_l2_topology`

- **Nivel de Riesgo:** Solo Lectura / Topología.
- **Descripción:** Obtiene el grafo de topología física Layer 2 generado mediante el cruce de adyacencias MNDP/LLDP y telemetría PoE (PSE vs PD) de la flota. Permite filtrar los enlaces adyacentes a un router específico.
- **Argumentos:**
  - `router_id` (UUID opcional): Filtra nodos y aristas adyacentes a este equipo.
  - `refresh` (booleano opcional, por defecto `false`): Si es `true`, fuerza la recolección en vivo invalidando la caché efímera de 60s en KeyDB.

---

### Herramienta 18: `rosgrid_check_fleet_cves`

- **Nivel de Riesgo:** Auditoría de Seguridad.
- **Descripción:** Evalúa la flota o un router específico contra la base de datos de firmas CVE conocidas de MikroTik RouterOS v7 (con soporte **CVSS v4.0 / v3.1 / v3.0 / v2.0**, `cvss_version`, `attack_vector` y `unanalyzed_cves`). Retorna vulnerabilidades activas, puntuación CVSS máxima y versión target recomendada.
- **Argumentos:**
  - `router_id` (UUID opcional): Si se omite, evalúa el inventario completo del tenant.

---

### Herramienta 19: `rosgrid_get_recent_syslog`

- **Nivel de Riesgo:** Diagnóstico / Telemetría Efímera.
- **Descripción:** Consulta el RingBuffer circular en memoria KeyDB (últimos 500 eventos) para un router MikroTik receptor de Syslog BSD con filtros por severidad, tópico, texto y ventana temporal, más lectura opcional directa de `/rest/log` en el equipo (con degradación controlada si el router está inaccesible).
- **Argumentos:**
  - `router_id` (UUID requerido).
  - `limit` (entero opcional, entre `1` y `500`, por defecto `50`).
  - `severity_min` (cadena opcional: `"debug"`, `"info"`, `"notice"`, `"warning"`, `"error"`, `"critical"`).
  - `topic_contains` (cadena opcional): filtro por subcadena en tópicos (ej. `"bgp"`, `"ppp"`, `"interface"`).
  - `search_text` (cadena opcional): búsqueda insensible a mayúsculas sobre tópicos y mensaje.
  - `since_minutes` (entero opcional, entre `1` y `10080`): acota eventos de KeyDB a los últimos N minutos.
  - `include_router_local_log` (booleano opcional, por defecto `false`): incluye eventos normalizados desde `/rest/log` del router.

---

### Herramienta 20: `rosgrid_execute_poe_aware_upgrade`

- **Nivel de Riesgo:** Acción Crítica / Maker-Checker (HTTP 202).
- **Descripción:** Orquesta la actualización masiva de RouterOS respetando la jerarquía de alimentación eléctrica PoE (hojas PD primero, switches PSE intermedios después, core final) con Safety Stop automático del 1%.
- **Argumentos:**
  - `router_ids` (lista de UUIDs requerida).
  - `channel` (cadena opcional: `"stable"`, `"long-term"`, `"testing"` o `"development"`, por defecto `"stable"`).
  - `target_version` (cadena opcional, ej. `"7.19"`).
  - `auto_upgrade_firmware` (booleano opcional, por defecto `true`).
  - `poe_aware` (booleano opcional, por defecto `true`).
  - `safety_stop_threshold_percent` (flotante opcional entre 0.1 y 100.0, por defecto `1.0`, con alias aceptado `safety_stop_threshold_pct`).
  - `justification` (cadena opcional para justificación técnica de la propuesta).

---

### Herramienta 21: `rosgrid_search_mikrotik_docs`

- **Nivel de Riesgo:** Solo Lectura / Grounding Oficial de Conocimiento.
- **Descripción:** Busca en el índice oficial de documentación de MikroTik RouterOS v7 (`https://manual.mikrotik.com/llms.txt`). Devuelve títulos, categorías, fragmentos de descripción y enlaces a la documentación Markdown oficial. Diseñada para que el agente valide sintaxis de comandos, routing filters, firewall y parámetros de RouterOS v7 sin alucinaciones.
- **Argumentos:**
  - `query` (cadena requerida, ej. `"routing bgp template"`, `"interface wireguard"`, `"firewall raw"`).
  - `category` (cadena opcional, ej. `"Routing and Networking Protocols"`, `"CLI Reference"`).
  - `max_results` (entero opcional, entre 1 y 10, por defecto 5).
- **Caché y Seguridad:** Almacenado en KeyDB (`TTL 24h`) con validación estricta anti-SSRF exclusivamente hacia `manual.mikrotik.com`.

---

### Herramienta 22: `rosgrid_get_mikrotik_doc_topic`

- **Nivel de Riesgo:** Solo Lectura / Grounding Oficial de Conocimiento.
- **Descripción:** Recupera el contenido Markdown oficial de una página específica de la documentación de MikroTik RouterOS v7 (`https://manual.mikrotik.com/docs/*.md`). Permite al agente inspeccionar la sintaxis exacta, ejemplos de configuración, parámetros CLI y restricciones técnicas del fabricante.
- **Argumentos:**
  - `doc_path_or_url` (cadena requerida: URL completa o ruta relativa de la página `.md`, ej. `"/docs/cli-reference/routing/bgp/template.md"`).
  - `max_characters` (entero opcional, entre `256` y `32000`, por defecto `8000` caracteres para preservar la ventana de contexto).
- **Caché y Seguridad:** Almacenado en KeyDB (`TTL 7d`) con límite de tamaño estricto de 1 MB y validación anti-SSRF.

---

### Herramienta 23: `rosgrid_get_platform_diagnostics`

- **Nivel de Riesgo:** Solo Lectura / Diagnóstico de Plataforma (Read-Only).
- **Descripción:** Obtiene un resumen estructurado, acotado estrictamente al tenant de la cuenta de servicio y sanitizado (`[REDACTED]`) sobre la salud interna de la propia plataforma RoSGrid. Permite al agente IA detectar de forma temprana fallos en KeyDB, degradación de workers, errores HTTP/JS reportados por el frontend del tenant, estado del conector SIEM y alertas críticas del backend sin capacidad alguna de modificar configuraciones ni routers.
- **Argumentos:**
  - `max_events` (entero opcional entre 1 y 50, por defecto 25): cantidad máxima de eventos recientes de error o alerta.
  - `min_level` (cadena opcional: `"WARNING"`, `"ERROR"` o `"CRITICAL"`, por defecto `"WARNING"`).
- **Aislamiento Multi-Tenant y Seguridad:** El buffer circular global de logs se filtra estrictamente reteniendo únicamente las líneas que contengan el `tenant_id` autenticado. Todo texto pasa por `redact_sensitive_diagnostic_text()` expurgando claves, tokens Bearer y contraseñas.

---

### Herramienta 24: `rosgrid_search_subscribers`

- **Nivel de Riesgo:** Solo Lectura / Descubrimiento ISP (`isp_module_enabled`).
- **Descripción:** Resuelve `subscriber_device_id`, `router_id` del BRAS, IPv4 asignada, caja NAP (`OpticalBox.box_code`) y perfil QoS de abonados del tenant sin adivinar UUIDs, aplicando aislamiento RLS y `UserRouterPermission`.
- **Argumentos:**
  - `query` (cadena opcional): búsqueda ILIKE segura sobre usuario PPPoE, serial ONU, MAC ONU/CPE, puerto PON, caja NAP o IPv4.
  - `router_id` (UUID opcional): verifica pertenencia del router al tenant (`404`) y permiso granular (`403`).
  - `status` (cadena opcional): `"ACTIVE"`, `"PENDING_INSTALL"`, `"SUSPENDED"` o `"TERMINATED"`.
  - `reachability_status` (cadena opcional): `"ONLINE"`, `"OFFLINE"` o `"UNKNOWN"`.
  - `optical_box` (cadena opcional): filtra por código/nombre de caja óptica NAP.
  - `limit` (entero opcional, `1` a `50`, por defecto `20`).

---

### Herramienta 25: `rosgrid_list_bandwidth_profiles`

- **Nivel de Riesgo:** Solo Lectura / Descubrimiento ISP (`isp_module_enabled`).
- **Descripción:** Lista los perfiles de ancho de banda (`BandwidthProfile`) del tenant ordenados por `rate_down_kbps` para resolver `bandwidth_profile_id` antes de proponer cambios de plan.
- **Argumentos:**
  - `query` (cadena opcional): filtro por nombre del perfil.
  - `limit` (entero opcional, `1` a `100`, por defecto `50`).

---

### Herramienta 26: `rosgrid_list_router_backups`

- **Nivel de Riesgo:** Solo Lectura / Descubrimiento Forense.
- **Descripción:** Lista respaldos `.rsc` válidos (no vacíos, con SHA-256, fecha y tamaño) de un router para alimentar `rosgrid_compare_config_diff` sin exponer credenciales cifradas.
- **Argumentos:**
  - `router_id` (UUID requerido).
  - `limit` (entero opcional, `1` a `50`, por defecto `20`).

---

### Herramienta 27: `rosgrid_get_operational_context`

- **Nivel de Riesgo:** Solo Lectura / Contexto Operativo.
- **Descripción:** Consolida en una sola llamada las aprobaciones Maker-Checker (payload sanitizado `[REDACTED]`), ventanas de mantenimiento activas/próximas 24h y eventos recientes de `AuditLog` WORM sanitizados, respetando RLS y `UserRouterPermission`.
- **Argumentos:**
  - `router_id` (UUID opcional).
  - `approval_request_id` (UUID opcional).
  - `status` (cadena opcional): estado de `ApprovalRequest` (ej. `"PENDING"`, `"APPROVED"`, `"EXECUTED"`).
  - `since_hours` (entero opcional, `1` a `168`, por defecto `24`).
  - `limit` (entero opcional, `1` a `30`, por defecto `15`).

---

### Herramienta 28: `rosgrid_query_routeros_readonly`

- **Nivel de Riesgo:** Solo Lectura Universal Zero-Trust.
- **Descripción:** Motor universal de consulta solo-lectura RouterOS v7 sobre `POST /rest/<path>/print` con `.query` (RPN sin prefijo `?`) y `.proplist`. Protegido por normalización `NFKC` + unquote iterativo, denylist estricta (`MCP_FORBIDDEN_ROS_PATHS` y verbos mutantes -> HTTP `403`), guardia anti-OOM en tablas de alta cardinalidad (`HIGH_CARDINALITY_ROS_PATHS`) y sanitizador recursivo `[REDACTED]` para claves con guion o guion bajo (`password`, `passphrase`, `secret`, `private-key`, `preshared-key`, `tcp-md5-key`, `community`, `psk`, `token`, etc.).
- **Argumentos:**
  - `router_id` (UUID requerido).
  - `ros_path` (cadena requerida, ej. `"ip/firewall/nat"`, `"ip/route"`).
  - `filters` (objeto opcional `{campo: valor}`, máx. 12 condiciones).
  - `proplist` (lista opcional de hasta 30 atributos).
  - `limit` (entero opcional, `1` a `100`, por defecto `50`).

---

### Herramienta 29: `rosgrid_inspect_interfaces_and_l1`

- **Nivel de Riesgo:** Solo Lectura / Diagnóstico Físico L1/L2.
- **Descripción:** Inspecciona `/interface`, `/interface/ethernet` (errores `rx-fcs-error`, `rx-align-error`, `rx-code-error`, `rx-drop`, `tx-drop`, `mtu`, `l2mtu`, velocidad negociada, `link-downs`) y muestreo `interface/monitor-traffic` (`once=true`, máx. 8 interfaces), generando banderas automáticas (`LINK_DOWN`, `CRC_ERRORS`, `PACKET_DROPS`, `SPEED_DEGRADED_100M`, `FLAPPING_HIGH_LINK_DOWNS`).
- **Argumentos:**
  - `router_id` (UUID requerido).
  - `interface_names` (lista opcional de nombres de interfaz).
  - `include_traffic_sample` (booleano opcional, por defecto `true`).
  - `only_anomalies` (booleano opcional, por defecto `false`).

---

### Herramienta 30: `rosgrid_detect_traffic_anomalies`

- **Nivel de Riesgo:** Solo Lectura / Seguridad y CGNAT (`ipfix_analytics_enabled`).
- **Descripción:** Analiza conexiones activas en `/ip/firewall/connection` para detectar picos DDoS/abuso (por PPS y concurrencia) y evalúa `/ip/firewall/connection/tracking` con semáforo de saturación Conntrack (`OPTIMAL`, `WARNING >= 75%`, `CRITICAL >= 90%`).
- **Argumentos:**
  - `router_id` (UUID requerido).
  - `threshold_pps` (entero opcional, `100` a `1000000`, por defecto `1000`).
  - `threshold_conns` (entero opcional, `50` a `100000`, por defecto `500`).

---

### Herramienta 31: `rosgrid_inspect_isp_services`

- **Nivel de Riesgo:** Solo Lectura / Subsistemas ISP con Feature-Flag Dinámico.
- **Descripción:** Inspección unificada por `scope` con validación dinámica de feature flags del tenant, propiedad de router (`404`) + `UserRouterPermission` (`403`) y respeto a invariantes negativos (0 alertas Rogue DHCP si `dhcp-snooping=no`; estado `NO_WIRELESS_INTERFACES` en CHR).
- **Argumentos:**
  - `scope` (cadena requerida): `"ppp_bras"`, `"ipam_pools"`, `"qos_queues"`, `"sla_history"`, `"switching_rogue_dhcp"`, `"sdwan_tunnels"`, `"wifi_rf"` o `"optical_boxes"`.
  - `router_id` (UUID requerido en `ppp_bras`, `qos_queues`, `switching_rogue_dhcp` y `wifi_rf`; opcional en `ipam_pools`, `sla_history`, `sdwan_tunnels` y `optical_boxes`).
  - `limit` (entero opcional, `1` a `100`, por defecto `50`).

---

### Herramienta 32: `rosgrid_profile_router_performance`

- **Nivel de Riesgo:** Solo Lectura / Perfilado Tier-3 con Guarda Anti-Saturación.
- **Descripción:** Inspecciona `/system/resource`, `/system/resource/cpu` (detecta saturación single-core `>= 90%`), `/ip/settings` (FastPath/FastTrack), `/interface/ethernet/switch` (L3HW Offloading, tolerante en CHR) y `/tool/profile` acotado (`1..3s`) con guarda automática si `cpu_load >= 95%` (`CPU_SATURATION_GUARD_ACTIVE`) salvo que se indique `force_on_high_cpu=true`.
- **Argumentos:**
  - `router_id` (UUID requerido).
  - `include_profile` (booleano opcional, por defecto `true`).
  - `duration_seconds` (entero opcional, `1` a `3`, por defecto `2`).
  - `force_on_high_cpu` (booleano opcional, por defecto `false`).

---

### Herramienta 33: `rosgrid_inspect_routing_deep`

- **Nivel de Riesgo:** Solo Lectura / Enrutamiento Profundo Tier-3 (`bgp_looking_glass_enabled`).
- **Descripción:** Inspecciona sesiones BFD (`/routing/bfd/session`), conexiones BGP sanitizadas (`tcp-md5-key` redactado), reglas de filtro (`/routing/filter/rule`), rutas inactivas IPv4/IPv6 vía `.query`, transporte MPLS/LDP/VPLS (degradación limpia `mpls_package_installed: false` si el paquete no está instalado), salud RADIUS sanitizada (`/radius` + `/radius/monitor`) y prueba DNS opcional con validación RFC 1123 (`/tool/dns-lookup` con fallback limpio a `POST ip/dns/cache/print` vía `.query`).
- **Argumentos:**
  - `router_id` (UUID requerido).
  - `dns_test_domain` (cadena opcional, hostname RFC 1123).
  - `limit` (entero opcional, `1` a `100`, por defecto `50`).

---

### Herramienta 34: `rosgrid_router_triage_snapshot`

- **Nivel de Riesgo:** Solo Lectura / Snapshot Compuesto 1-Llamada.
- **Descripción:** Consolida en una sola invocación MCP el estado NOC completo de un router: hardware y saturación CPU por núcleo, anomalías L1/L2, sesiones BGP/OSPF/BFD degradadas, Conntrack, top 5 colas QoS con descartes, últimos 15 eventos críticos de Syslog y contexto operativo (mantenimiento, aprobaciones pendientes y auditoría 24h), reduciendo round-trips y consumo de cuota.
- **Argumentos:**
  - `router_id` (UUID requerido).

---

### Herramienta 35: `rosgrid_trace_subscriber_path`

- **Nivel de Riesgo:** Solo Lectura / Trazabilidad Compuesta de Abonado (`isp_module_enabled`).
- **Descripción:** Correlaciona extremo a extremo un abonado: IPAM $\rightarrow$ caja NAP/puerto PON y vecinos (`ISOLATED_SUBSCRIBER` vs `POSSIBLE_NAP_OR_PON_OUTAGE`) $\rightarrow$ lecturas filtradas server-side vía `POST .../print` (`.query`, con fallback seguro a `GET`) en el BRAS (`ppp/active`, `ip/dhcp-server/lease`, `ip/arp`, `ip/firewall/address-list` `AISLADOS_TECNICO` y `queue/simple`) $\rightarrow$ salud del BRAS $\rightarrow$ Syslog coincidente.
- **Argumentos:** *(al menos uno requerido)*
  - `subscriber_device_id` (UUID opcional).
  - `pppoe_username` (cadena opcional).
  - `target_ip` (cadena IPv4/IPv6 opcional).

---

### Herramienta 36: `rosgrid_query_historical_metrics`

- **Nivel de Riesgo:** Solo Lectura / Histórico Híbrido Anti-SSRF.
- **Descripción:** Combina histórico nativo de sondas `SlaProbeMetric` en PostgreSQL (Capa 1), estado actual en KeyDB y consultas opcionales `query_range` contra Prometheus/VictoriaMetrics (`ROSGRID_PROMETHEUS_QUERY_URL`, Capa 2) validadas con `is_safe_outbound_url_async` y plantillas PromQL cerradas `rosgrid_*` acotadas obligatoriamente por `tenant_id` y `router_id` (o `UserRouterPermission`).
- **Argumentos:**
  - `router_id` (UUID opcional).
  - `window` (cadena opcional: `"15m"`, `"1h"`, `"6h"`, `"24h"`, `"7d"`, por defecto `"1h"`).
  - `metric` (cadena opcional: `"all"`, `"sla"`, `"cpu"`, `"memory"`, `"temperature"`, `"voltage"`, `"uptime"`, `"status"`, `"syslog_critical"`, por defecto `"all"`).

---

## 4. Configuración en Clientes IA

### 4.1 Configuración para Hermes Agent

En el archivo de manifiesto oficial del agente Hermes (`.agents/skills/rosgrid-noc-operator/configs/hermes_agent.yaml`):

```yaml
version: "1.0"
agent:
  name: "rosgrid-noc-operator"
  description: "Operador NOC Autónomo para MikroTik RouterOS v7 con RoSGrid"
  system_prompt_ref: "../SKILL.md"

mcp_servers:
  rosgrid:
    transport: "streamable_http"
    url: "https://rosgrid.tu-empresa.com/api/v1/mcp"
    headers:
      Authorization: "Bearer <TU_TOKEN_MCP_AQUI>"
      Content-Type: "application/json"
    timeout_seconds: 30
    rate_limit:
      # Límite MCP v2 KeyDB: 60 req/min lecturas (ROSGRID_MCP_READ_RATE_LIMIT_PER_MIN) y 15 req/min mutaciones (ROSGRID_MCP_MUTATION_RATE_LIMIT_PER_MIN)
      requests_per_minute: 60
```

### 4.2 Configuración para Claude Desktop / Claude Code (`claude_desktop_config.json`)

Agrega el servidor en el bloque de MCP de Claude:

```json
{
  "mcpServers": {
    "rosgrid-network": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote",
        "https://rosgrid.mi-empresa.com/api/v1/mcp",
        "--header",
        "Authorization: Bearer eyJhbGciOiJIUzI1NiIsIn..."
      ]
    }
  }
}
```

---

## 5. Flujo Operativo: NOC Autónomo 24/7 con Webhooks + Maker-Checker

```mermaid
sequenceDiagram
    autonumber
    participant MT as MikroTik Edge
    participant RoSGrid as RoSGrid Backend & Webhook Dispatcher
    participant Hermes as Hermes Agent (IA Autónomo)
    participant Supervisor as Ingeniero de Guardia (Humano)

    MT-->>RoSGrid: Pérdida de paquetes / Caída BGP detectada
    RoSGrid->>Hermes: Envía Webhook HMAC-SHA256 (Alerta: BGP_PEER_DOWN)
    Note over Hermes: Hermes despierta y analiza el evento
    Hermes->>RoSGrid: POST /api/v1/mcp (rosgrid_check_sfp_optical_ddm)
    RoSGrid-->>Hermes: Óptica en estado OPTIMAL (-14 dBm)
    Hermes->>RoSGrid: POST /api/v1/mcp (rosgrid_compare_config_diff vs LIVE)
    RoSGrid-->>Hermes: Diff revela cambio no autorizado en prefijos BGP
    Hermes->>RoSGrid: POST /api/v1/mcp (rosgrid_propose_network_change)
    Note over RoSGrid: Freno Maker-Checker intercepta cambio
    RoSGrid-->>Hermes: 202 Accepted (approval_request_id: 9b1deb4d)
    RoSGrid->>Supervisor: Notificación Telegram / Email (Propuesta IA Pendiente)
    Supervisor->>RoSGrid: Revisa Diff en ApprovalsInboxView.vue y aprueba
    RoSGrid->>MT: Aplica corrección BGP con Safe Mode (60s)
    RoSGrid-->>Supervisor: Sesión BGP reestablecida con éxito
    Note over RoSGrid: Evento firmado en WORM (MCP_AI_TOOL_CALL)
```

---

## 6. Skill Oficial de Operaciones: `rosgrid-noc-operator`

Para que los agentes de IA no solo conozcan los esquemas sintácticos de las herramientas MCP sino que también dominen las mejores prácticas de ingeniería de redes MikroTik, RoSGrid provee la Skill oficial **`rosgrid-noc-operator`** ubicada en `.agents/skills/rosgrid-noc-operator/SKILL.md`.

### 6.1 Contenido y Playbooks Incluidos

La skill capacita al agente como un **Ingeniero NOC Tier-2/Tier-3 certificado** e incluye:

1. **SOP-1 (Degradación de Abonado):** Diagnóstico 360°, detección de fallas de MTU con ping multi-MTU (64B vs 1472B DF-bit), potencia óptica SFP DDM y reconexión limpia de PPPoE.
2. **SOP-2 (Cortes Masivos de Fibra):** Correlación de caídas masivas agrupando ONUs por puerto PON o caja NAP para despacho eficiente de cuadrillas.
3. **SOP-3 (Inestabilidad BGP/OSPF):** Inspección de adyacencias, Looking Glass FIB y comparación Git-style contra la configuración previa.
4. **SOP-4 (Auditoría CIS y Drift):** Evaluación de seguridad (Score 0-100), detección de desvíos contra la Golden Baseline y propuestas de hardening.
5. **SOP-5 (Remediación Gobernada Maker-Checker — `sop_governed_remediation_maker_checker`):** Validación sintáctica v7 (`rosgrid_search_mikrotik_docs` y `rosgrid_get_mikrotik_doc_topic`), inspección del estado actual vía `rosgrid_query_routeros_readonly` y registro de propuestas mediante `rosgrid_propose_network_change` (o aislamiento de abonados comprometidos en `AISLADOS_TECNICO` vía `rosgrid_isolate_subscriber`) bajo `AWAITING_APPROVAL` y Safe Mode 60s.
6. **SOP-6 (Topología L2 y Actualizaciones PoE-Aware — `sop_topology_l2_and_poe_upgrade`):** Inspección de adyacencias físicas MNDP/LLDP/PoE con `rosgrid_get_l2_topology` y contadores L1/L2 con `rosgrid_inspect_interfaces_and_l1`, verificación previa de CVEs y respaldos (`rosgrid_check_fleet_cves`, `rosgrid_list_router_backups`) y orquestación con `rosgrid_execute_poe_aware_upgrade` (ordenamiento DAG inverso PD-antes-que-PSE + *Safety Stop* 1%).
7. **SOP-7 (Respuesta a Incidentes CVE y Syslog/AuditLog — `sop_cve_and_syslog_incident_response`):** Evaluación de vulnerabilidades de flota con `rosgrid_check_fleet_cves`, análisis forense en tiempo real con `rosgrid_get_recent_syslog(include_router_local_log=true)`, correlación de contexto operativo (`rosgrid_get_operational_context`) y salud interna de plataforma (`rosgrid_get_platform_diagnostics`).
8. **SOP-8 (Grounding y Validación Sintáctica con Documentación Oficial de MikroTik):** Búsqueda en el índice oficial de RouterOS v7 (`https://manual.mikrotik.com/llms.txt`) mediante `rosgrid_search_mikrotik_docs` y consulta de fragmentos Markdown (`rosgrid_get_mikrotik_doc_topic`) para contrastar parámetros CLI, routing filters o estructuras de firewall antes de formular propuestas en `rosgrid_propose_network_change`, erradicando alucinaciones v6 vs v7.
9. **SOP-9 (Saturación de CPU y Single-Core):** Perfilado de núcleos, FastTrack/L3HW y `/tool/profile` con guarda automática `CPU >= 95%` mediante `rosgrid_profile_router_performance` y tendencias en `rosgrid_query_historical_metrics`.
10. **SOP-10 (Agotamiento CGNAT y Conntrack):** Evaluación de `conntrack.utilization_pct` y abuso DDoS con `rosgrid_detect_traffic_anomalies`, pools IPAM (`rosgrid_inspect_isp_services(scope="ipam_pools")`) y reglas NAT vía `rosgrid_query_routeros_readonly`.
11. **SOP-11 (Tormenta PPPoE y Salud RADIUS):** Inspección de BRAS (`scope="ppp_bras"`, `scope="qos_queues"`), timeouts/bad-replies en `rosgrid_inspect_routing_deep` (con secretos `[REDACTED]`) y filtrado de `/rest/log` local.
12. **SOP-12 (Transporte MPLS/LDP/VPLS):** Verificación de LDP, VPLS, BFD y rutas inactivas mediante `rosgrid_inspect_routing_deep`, contadores L1/L2MTU (`rosgrid_inspect_interfaces_and_l1`) y prueba MTU DF-bit (`rosgrid_run_live_diagnostic`).

> **Herramientas `#24`–`#36` (Spec 119 — Solo Lectura):** `rosgrid_search_subscribers`, `rosgrid_list_bandwidth_profiles`, `rosgrid_list_router_backups`, `rosgrid_get_operational_context`, `rosgrid_query_routeros_readonly` (denylist Zero-Trust + guardia anti-OOM + redacción `[REDACTED]`), `rosgrid_inspect_interfaces_and_l1`, `rosgrid_detect_traffic_anomalies`, `rosgrid_inspect_isp_services`, `rosgrid_profile_router_performance`, `rosgrid_inspect_routing_deep`, `rosgrid_router_triage_snapshot`, `rosgrid_trace_subscriber_path` y `rosgrid_query_historical_metrics` (PG `SlaProbeMetric` + KeyDB + Prometheus opcional anti-SSRF con allowlist `rosgrid_*`).

### 6.2 Integración Rápida por Plataforma

- **Antigravity / Gemini CLI:** Se detecta de forma nativa en `.agents/skills/rosgrid-noc-operator/` o a nivel global en `~/.gemini/config/skills/rosgrid-noc-operator/`.
- **Claude Desktop / Claude Code:** Copia las directrices de `SKILL.md` en el campo *System Prompt* de tu proyecto o asistente.
- **Hermes Agent:** Enlaza el manifiesto preconfigurado en `.agents/skills/rosgrid-noc-operator/configs/hermes_agent.yaml`.

### 6.3 Canales de Acceso y Distribución en Instalaciones Remotas

Para usuarios que despliegan RoSGrid mediante el instalador desatendido (`curl -fsSL .../scripts/instalar-rosgrid.sh | bash`) sin clonar el repositorio, la Skill está accesible de 3 maneras:

1. **Desde la Interfaz Gráfica (1 Clic):** En el modal de emisión de tokens MCP (`RgMcpTokenModal.vue`), mediante los botones *📋 Copiar System Prompt / Skill* y *⬇️ Descargar SKILL.md*.
2. **Vía Endpoint REST Público:** Consulta directa sin desafíos de autenticación mediante `GET /api/v1/mcp/skill` (Markdown nativo) o `GET /api/v1/mcp/skill?format=json`.
3. **En el Servidor Local:** El instalador `scripts/instalar-rosgrid.sh` descarga automáticamente la suite completa en `/opt/rosgrid/skills/rosgrid-noc-operator/`.
