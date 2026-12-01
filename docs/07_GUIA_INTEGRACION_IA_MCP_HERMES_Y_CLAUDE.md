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
  - `status_filter` (opcional): `"ONLINE"`, `"OFFLINE"`, `"DEGRADED_HIGH_LOAD"`.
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
- **Descripción:** Consulta el diagnóstico óptico DDM de módulos de fibra SFP/SFP+ (`tx-power`, `rx-power` en dBm, temperatura) y clasifica el estado del enlace.
- **Argumentos:**
  - `router_id` (UUID requerido).
  - `interface_name` (opcional, ej. `"sfp-sfpplus1"`).
- **Respuesta:**

```json
{
  "status": "OK",
  "data": {
    "router_id": "c7a8b9c0-1234-4567-89ab-cdef01234567",
    "interface": "sfp-sfpplus1",
    "sfp_rx_power_dbm": -22.4,
    "sfp_tx_power_dbm": -3.2,
    "optical_status": "WARNING"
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
- **Descripción:** Ejecuta una prueba de ping o traceroute acotada (máximo 5 paquetes) desde el MikroTik hacia un destino.
- **Argumentos:**
  - `router_id` (UUID requerido).
  - `tool` (`"ping"` o `"traceroute"`).
  - `target` (IP o FQDN).
  - `count` (entero de 1 a 5, default 4).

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
- **Descripción:** Ejecuta una batería completa de pruebas: ping multi-MTU (64B, 512B, 1472B), análisis del historial de logs en RouterOS para determinar la causa de desconexión (`link down`, `peer not responding`, `user request`) y muestreo Torch de flujos activos.
- **Argumentos:**
  - `router_id` (UUID requerido).
  - `target_ip` (string requerido).
  - `device_serial` (string opcional).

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
  - `tenant_id` (UUID opcional).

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
- **Descripción:** Consulta el RingBuffer circular en memoria KeyDB (últimos 500 eventos) para un router MikroTik receptor de Syslog BSD. Permite al agente identificar caídas de interfaces (`link down`), errores OSPF o inicios de sesión en tiempo real.
- **Argumentos:**
  - `router_id` (UUID requerido).
  - `limit` (entero opcional, entre `1` y `500`, por defecto `50`).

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
  - `max_characters` (entero opcional, por defecto 8000 caracteres para preservar la ventana de contexto).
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
      requests_per_minute: 25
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
5. **SOP-5 (Aislamiento Preventivo):** Contención inmediata e idempotente de clientes comprometidos con cola 64k/64k y lista de firewall `AISLADOS_TECNICO`.
6. **SOP-6 (Triaje de Caídas de Enlace vía Syslog):** Análisis en tiempo real de eventos `interface,warning` y `link down` mediante `rosgrid_get_recent_syslog` correlacionando fallas físicas y adyacencias L2.
7. **SOP-7 (Planificación de Actualizaciones PoE-Aware con Safety Stop):** Identificación de vulnerabilidades con `rosgrid_check_fleet_cves`, consulta de topología física con `rosgrid_get_l2_topology` y orquestación con ordenamiento DAG inverso y detención preventiva al superar el 1% de error.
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
