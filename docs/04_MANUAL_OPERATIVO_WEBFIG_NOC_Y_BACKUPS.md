# 04 — Manual Operativo: Consola WebFig, NOC y Gestión de Respaldos

Este manual describe la operación diaria de la interfaz de usuario de **RoSGrid**: la Consola WebFig de Doble Capa, el sistema de pestañas en memoria con `<KeepAlive :max="5">`, la densidad visual adaptativa, el motor de telemetría gráfica en tiempo real con `<canvas>` 2D, el flujo de autorizaciones Maker-Checker, el comparador Diff estilo Git de respaldos `.rsc` y el Wallboard para centros de control NOC.

---

## 1. Arquitectura de la Consola WebFig de Doble Capa

RoSGrid replica y supera la experiencia nativa de WinBox y WebFig dentro de un entorno web seguro, dividiendo la gestión del router en dos niveles arquitectónicos:

```mermaid
flowchart TD
    User[Operador / Ingeniero de Red] --> RouterLayout[Consola WebFig / RouterWebFigLayout.vue]
    RouterLayout --> TabsBar[Barra de Pestañas en Memoria KeepAlive max:5]
    
    subgraph "Capa 1: Vistas Especializadas de Alto Rendimiento"
        TabsBar --> L1_Dash[Dashboard Telemetría / Canvas 2D]
        TabsBar --> L1_Ifaces[Interfaces y Óptica SFP DDM]
        TabsBar --> L1_FW[Firewall Drag & Drop + Safe Mode]
        TabsBar --> L1_Route[Enrutamiento BGP y OSPF]
        TabsBar --> L1_PPP[PPPoE y Colas de Ancho de Banda]
        TabsBar --> L1_Diag[Diagnóstico en Vivo: Ping / Traceroute]
    end
    
    subgraph "Capa 2: Renderizador Universal Dinámico"
        TabsBar --> L2_Dynamic[DynamicLayer2ResourceView: Bridges, VLANs, Switch, WireGuard, Capsman, IoT, LTE]
    end
```

### 1.1 Vistas Especializadas de Capa 1

1. **`RouterLiveDashboardView.vue`:** Tablero de control con métricas en tiempo real de CPU, RAM, Uptime, almacenamiento y gráficas de tráfico aceleradas por hardware.
2. **`InterfacesAndSfpView.vue`:** Listado integral de interfaces físicas y lógicas con telemetría óptica DDM (`sfp-rx-power`, `sfp-tx-power`, temperatura láser) y clasificación de salud (`OPTIMAL`, `WARNING`, `CRITICAL_LOW_LIGHT`).
3. **`FirewallRulesView.vue`:** Tabla interactiva de reglas Filter, NAT y Mangle con reordenamiento por arrastrar y soltar (*Drag & Drop*) que calcula automáticamente la posición en RouterOS (`/ip/firewall/filter/move`) ejecutada bajo **Safe Mode (60s)**.
4. **`RoutingBgpOspfView.vue`:** Resumen de sesiones BGP v7 (estado `established`, prefijos anunciados/recibidos, uptime) y adyacencias OSPF activas.
5. **`PppAndQueuesView.vue`:** Monitor de sesiones PPPoE activas con opción de reinicio controlado para soporte N1 y gestión de colas simples (*Simple Queues*).
6. **`LiveToolsDiagnosticsView.vue`:** Consola de ejecución de utilidades de red (`/tool/ping`, `/tool/traceroute`) acotadas para prevenir saturación de CPU.
7. **`RouterSyslogTerminalView.vue`:** Consola de eventos Syslog en vivo en tiempo real que consume el RingBuffer efímero en KeyDB (UDP 5514, 500 eventos sin almacenamiento en disco), con badges de severidad (`CRIT 🚨`, `WARN ⚠️`), auto-scroll inteligente y modal con script de enrolamiento CLI.
8. **`BridgeView.vue`:** Gestor táctico de conmutación de Capa 2 con 4 sub-pestañas operativas (`Bridges`, `Puertos Miembro`, `Tabla VLANs` y `Hosts / FDB MAC`). Incorpora creación, edición y eliminación de bridges con selección de protocolo Spanning Tree (`RSTP`, `STP`, `MSTP`, `none`), activación de `VLAN Filtering` (Hardware Offload v7), edición de puertos miembro (`PVID`, `frame-types`, `ingress-filtering`, `hw`) y botón **`[ ⏏ Sacar del Bridge ]`** (`DELETE .../bridge/ports/{id}`) para liberar un puerto miembro de un bridge, además de edición y borrado de entradas de la tabla de VLANs, todo protegido automáticamente con **Safe Mode (60s)**.
9. **`WireGuardVpnView.vue`, `IpAddressesAndDhcpView.vue` e `Ipv6DualStackView.vue`:** Paridad CRUD completa en todas las vistas especializadas WebFig v7: edición y eliminación de interfaces de túnel WireGuard y sus Peers; edición completa de Direcciones IP/IPv6, Servidores DHCP, Redes y Opciones DHCP (`address`, `gateway`, `dns_server`, `domain`, `ntp_server`, `comment`), Clientes DHCP/DHCPv6 WAN, edición y eliminación de Pools de conexiones IP/IPv6, edición de parámetros del resolver DNS (`PATCH .../ip/dns` sobre `/ip/dns/set`) y registros DNS estáticos, y edición/eliminación de Secretos, Perfiles y Servidores Concentradores PPPoE.

### 1.2 Capa 2: Renderizador Universal Dinámico (`DynamicLayer2ResourceView.vue`)

Para dar cobertura al 100% del catálogo de RouterOS v7 sin escribir cientos de pantallas estáticas, RoSGrid incluye un motor dinámico que introspecciona el endpoint REST solicitado (ej. `/interface/bridge`, `/interface/wireguard`, `/ip/pool`) y genera automáticamente la tabla con sus banderas nativas (`[D]` Dinámico, `[X]` Deshabilitado, `[I]` Inválido, `[R]` Corriendo).

---

## 2. Pestañas en Memoria con `<KeepAlive :max="5">`

El componente `RouterWebFigLayout.vue` (integrado en `RgResponsiveShell.vue`) permite mantener abiertas hasta 5 herramientas operativas por router de forma simultánea:

- **Cero Pérdida de Estado:** Si un técnico está editando una regla de firewall y cambia a la pestaña de Ping para comprobar conectividad, la edición del firewall no se reinicia ni pierde los campos rellenados.
- **Gestión de Memoria:** Al abrir una sexta pestaña, la menos utilizada en el historial se destruye limpiamente para conservar la memoria RAM del navegador.

---

## 3. Densidad Dual Adaptativa y *Virtual Scrolling*

Para optimizar el trabajo tanto en salas de control de escritorio como en campo con tablets:

- **Modo WinBox PC (`32px` por fila):** Filas compactas de 32 píxeles de alto, fuentes monoespaciadas y controles de alta densidad que permiten visualizar más de 30 reglas o interfaces en pantalla simultáneamente.
- **Modo Táctil / Campo (`44px` por fila):** Al detectar pantalla táctil o resolución móvil, los controles se expanden automáticamente a 44 píxeles para cumplir el estándar de accesibilidad **WCAG 2.1 AA** (objetivos de toque para dedos sin clics accidentales).
- **Navegación Responsive Multi-Viewport (`375px` Móvil / `768px` Tablet / `1440px` Escritorio):** En resoluciones `<= 1024px`, la barra de navegación viva (`RgResponsiveShell.vue`) expone el botón integrado `☰ Módulos` (`.btn-webfig-menu-inline`) para desplegar el catálogo completo de módulos RouterOS v7 (Capa 1 y Capa 2) como cajón lateral táctil con bloqueo de scroll (`overscroll-behavior: contain`), mientras que todas las tablas técnicas se encapsulan en regiones desplazables (`.table-wrapper`) con cero desbordamiento horizontal del viewport.
- **Virtual Scrolling Nativo:** Los componentes de tabla (`RgDataTable.vue`) renderizan únicamente los elementos visibles en el viewport más un buffer de seguridad, permitiendo desplazarse fluidamente sobre tablas con más de 5,000 clientes PPPoE o rutas BGP sin degradar el navegador.

---

## 4. Telemetría Gráfica en Vivo con `<canvas>` 2D y `TelemetryRingBuffer`

El monitoreo de tráfico de alta frecuencia genera miles de eventos por minuto que suelen saturar el DOM en bibliotecas gráficas pesadas como Chart.js.

```mermaid
flowchart LR
    subgraph "Router MikroTik v7"
        ROS["REST API /interface/monitor-traffic"]
    end

    subgraph "FastAPI Backend"
        Collector["telemetry_streamer (Pool Keep-Alive)"]
        WS_Server["FastAPI /ws/v1/routers/:id/live-telemetry"]
        Collector -->|1 tick cada 2s| WS_Server
    end

    subgraph "SPA Vue 3 Frontend"
        WS_Client["useWebSocketClient"]
        RingBuf["TelemetryRingBuffer (RAM)<br>shallowRef - Max 5,400 puntos"]
        RAF["requestAnimationFrame Engine"]
        Canvas["HTML5 Canvas 2D (GPU Render)<br>Cero saturación del DOM"]
        
        WS_Client --> RingBuf
        RingBuf --> RAF
        RAF --> Canvas
    end

    ROS --> Collector
    WS_Server -.->|Frames orjson| WS_Client
```

RoSGrid implementa una arquitectura de cero costo de renderizado:

1. **Buffer Circular en RAM (`TelemetryRingBuffer<T>`):**
   - Tamaño máximo: 5,400 puntos por métrica (3 horas continuas a 1 tick cada 2 segundos).
   - Estructura indexada en memoria con `shallowRef` para evitar sobrecarga del sistema de reactividad de Vue 3.
2. **Dibujado con `<canvas>` 2D y `requestAnimationFrame`:**
   - La gráfica se redibuja directamente sobre un elemento HTML5 Canvas mediante la GPU.
   - Si la pestaña pasa a segundo plano o se minimiza el navegador, `requestAnimationFrame` pausa el renderizado automáticamente, ahorrando CPU y batería.
3. **Limpieza en Desmontaje:** Al cerrar la pestaña del router, el evento de ciclo de vida `onBeforeUnmount` vacía el buffer y desconecta el WebSocket, previniendo fugas de memoria.

---

## 5. Bandeja de Aprobaciones *Maker-Checker* (`ApprovalsInboxView.vue`)

Las mutaciones críticas de red (modificaciones en BGP, interfaces WAN o reglas de firewall estructurales) quedan retenidas con código HTTP `202 Accepted`:

```mermaid
sequenceDiagram
    autonumber
    participant Maker as Técnico (Soporte L2 / IA)
    participant API as RoSGrid Backend
    participant Inbox as Bandeja Maker-Checker
    participant Checker as Supervisor (Soporte L3 / Admin)
    participant MT as MikroTik RouterOS v7

    Maker->>API: Solicita cambio crítico (ej. nueva regla WAN)
    API->>Inbox: Inserta ApprovalRequest (status: PENDING)
    API-->>Maker: HTTP 202 Accepted (Retenido para Aprobación)
    Checker->>Inbox: Abre ApprovalsInboxView.vue
    Checker->>Inbox: Inspecciona Diff JSON y justificación técnica
    alt Rechazo
        Checker->>Inbox: Rechazar solicitud con comentario explicativo
        Inbox->>API: Actualiza status a REJECTED
    else Aprobación
        Checker->>Inbox: Aprobar y Ejecutar
        Inbox->>API: Dispara ejecución diferida
        API->>MT: Aplica mutación protegida con Safe Mode (60s)
        API->>Inbox: Actualiza status a APPROVED_AND_EXECUTED
    end
```

---

## 6. Comparador Visual de Respaldos Diff estilo Git (`RscGitDiffViewer.vue`)

Ante incidentes o comportamientos anómalos de red, el comparador de configuraciones `.rsc` permite identificar con precisión forense qué línea cambió:

```mermaid
sequenceDiagram
    autonumber
    participant Op as Operador / Auditor
    participant UI as RscGitDiffViewer.vue
    participant API as RoSGrid Backend
    participant Storage as Backups Storage (AES-256-GCM)
    participant Diff as Motor Myers Diff

    Op->>UI: Selecciona Respaldo [BASE] y [OBJETIVO] (o LIVE)
    UI->>API: GET /api/v1/routers/{id}/backups/{base_id}/diff?target_id={target_id}
    API->>Storage: Lee y desencripta ambos archivos .rsc
    API->>API: Sanitiza marcas de tiempo volátiles (# jan/01/1970)
    API->>Diff: Computa adiciones (+), eliminaciones (-) y sin cambios
    Diff-->>API: Diff estructurado por bloques de comando
    API-->>UI: 200 OK con payload JSON de Diff
    UI->>UI: Renderiza vista lado a lado / unificada con resaltado sintáctico
    Op->>UI: Opcional: Clic en Descargar binario nativo .backup (blob)
    UI->>API: GET /api/v1/routers/{id}/backups/{id}/download?format=binary
    API-->>UI: application/octet-stream (integridad bit a bit)
```

- **Selección Interactiva en Tarjetas:** Los respaldos de los últimos 30 días se organizan en tarjetas visuales interactivas (`.backup-card`). El operador puede hacer clic directamente en cualquier tarjeta para designarla como configuración **[🔵 BASE]** o usar el botón para asignarla como **[🟢 OBJETIVO]**, permitiendo comparaciones entre cualquier par de fechas sin restricciones.
- **Comparación Bidireccional:** Compara dos respaldos históricos cifrados entre sí o compara cualquier respaldo histórico contra la configuración en vivo (`LIVE`).
- **Limpieza de Ruido Volátil:** Filtra automáticamente marcas de tiempo volátiles de RouterOS (`# jan/01/1970 00:00:00 by RouterOS`).
- **Vista Lado a Lado / Unificada:** Resalta en rojo las líneas eliminadas (`-`) y en verde las adiciones (`+`) agrupadas por secciones de menú (ej. `/ip firewall nat`, `/routing bgp`).
- **Descargas Seguras de Respaldos (`.rsc` vs `.backup`):**
  - **Script `.rsc` (Texto Plano Cifrado):** Exportación completa en comandos RouterOS legible y auditable. Descargable en cualquier momento para inspección en editores de texto.
  - **Binario Nativo `.backup`:** Archivo binario de restauración total generado por MikroTik (`/system backup save`). El botón de descarga binaria (`💾`) valida la existencia del binario nativo en el almacenamiento persistente y lo transmite con encoding `application/octet-stream` (`responseType: 'blob'`), garantizando integridad bit a bit y previniendo archivos corruptos.

---

## 7. Importación Masiva CSV, Roles Dinámicos y Ventanas de Mantenimiento

- **Asistente CSV en 2 Pasos (`CsvOnboardingWizardModal.vue`):** Permite subir archivos CSV con cientos de routers (IP, puerto, credenciales iniciales, rol y coordenadas GPS), validando la sintaxis antes de insertar masivamente en la base de datos.
- **Roles de Red Personalizados y Auto-Registro Dinámico:**
  - Los administradores pueden definir roles personalizados adaptados a su topología (`POST /api/v1/inventory/roles`).
  - **Manejo de Roles No Predefinidos en CSV:** Si se importa un CSV con roles de red nuevos que no existían en el desplegable, RoSGrid los detecta automáticamente, los registra de forma segura en la tabla `tenant_custom_roles` de PostgreSQL y los habilita de inmediato en los desplegables de filtrado y edición sin interrumpir el proceso de importación.
- **Ventanas de Mantenimiento (`MaintenanceWindowsView.vue`):** Programa periodos de gracia operativa en los que se silencian automáticamente las alertas hacia los canales de notificación (Telegram, Email, Webhooks), evitando falsas alarmas durante trabajos programados de madrugada.

---

## 8. Pantalla Gigante Wallboard NOC y Hub "Mission Control" (`NocWallboardView.vue`)

Diseñada para salas de control y pantallas de monitoreo 24/7 en centros de operaciones (NOC):

```mermaid
flowchart TD
    subgraph "Ingesta de Eventos de Red"
        SFP["Degradación Óptica SFP DDM"]
        LinkDown["Corte de Enlace / Ping Sonda Fallido"]
        MassOutage["Caída Masiva > 10 ONUs"]
    end

    subgraph "Backend Pub/Sub (KeyDB)"
        AlertQueue["Worker de Alertas"]
        KeyDBPubSub["Canal rg:pubsub:events:{tenant_id}"]
    end

    subgraph "NOC Wallboard (Pantalla Gigante)"
        WSNoc["WebSocket /ws/v1/tenant/events"]
        KPIs["Franja KPI: Tx/Rx Agregado & Salud Global"]
        LeafletMap["Mapa Leaflet: Marcadores Rojo/Naranja/Verde"]
        AudioTone["Motor Web Audio API: Tonos de Alerta"]
    end

    SFP --> AlertQueue
    LinkDown --> AlertQueue
    MassOutage --> AlertQueue
    AlertQueue --> KeyDBPubSub
    KeyDBPubSub --> WSNoc
    WSNoc --> KPIs
    WSNoc --> LeafletMap
    WSNoc --> AudioTone
```

- **Hub Táctico "Mission Control":**
  - Muestra métricas agregadas en vivo: ancho de banda total transmitido y recibido (Tx/Rx), desglose de equipos por rol operativo, latencia de sondas activas y porcentaje de salud global del parque de routers.
  - Transiciones cinemáticas fluidas con aceleración por hardware (`will-change`, CSS cubic-bezier) para alternar entre el mapa geográfico y el panel de analítica.
- **Apertura Directa de WebFig:** Al seleccionar un router en el mapa interactivo (Leaflet / OpenStreetMap), el popup de inspección rápida incluye el botón **"Abrir WebFig"**, que redirige inmediatamente a la consola operativa en vivo (`/routers/:id/webfig/live`) del equipo seleccionado.
- **Diseño *Dark High-Contrast*:** Fondo oscuro profundo con acentos Cyan tácticos para visualización clara a distancia.
- **Alertas Sonoras y Visuales:** Emite tonos discretos y destellos perimetrales en tiempo real ante caídas de routers (`OFFLINE`), enlaces caídos o degradación óptica en módulos SFP.

---

## 9. Topología Física Layer 2, Matriz de Vulnerabilidades CVE y Operaciones Masivas (Hitos 22 y 23)

### 9.1 Visualizador Táctico de Topología Física Capa 2 (`L2TopologyView.vue` en `/topology/l2`)

- **Acceso Dual (Independiente y Embebido):** Disponible tanto en la ruta directa `/topology/l2` (desde el menú lateral `RgResponsiveShell.vue`, paleta `Ctrl+K` `RgCommandPalette.vue` y Centro de Mando `DashboardHomeView.vue` bajo el flag `l2_topology_enabled` y acción `TOPOLOGY_L2_CVE_SYSLOG_MCP`) como embebido dentro del Wallboard NOC (`NocWallboardView.vue` vía `#btn-wallboard-toggle-l2-view`).
- **Lienzo Gráfico Acelerado:** Canvas 2D interactivo a 60 FPS con Pan/Zoom y cuadrícula táctica, diseñado para inspeccionar adyacencias puerto a puerto (MNDP/LLDP) sin sobrecargar la CPU del cliente.
- **Distribución de Energía PoE:** Enlaces con entrega de energía activos renderizados en amarillo eléctrico con indicación de potencia en tiempo real (`⚡ W`). Nodos alimentadores PSE identificados con halo dorado y radio ampliado.
- **Drawer de Detalles y WebFig:** Al seleccionar un nodo o enlace en el lienzo, se despliega un panel lateral con información de interfaces interconectadas, velocidad de enlace y acceso directo a la consola WebFig del router.

### 9.2 Matriz de Vulnerabilidades CVE de Flota (`FleetCveMatrix.vue` en `/inventory/cves`)

- **Evaluación Local Zero-Leak + NIST NVD v2.0:** Cruce proactivo del catálogo dual (MikroTik Security + NIST NVD v2.0 con **CVSS v4.0 / v3.1 / v3.0 / v2.0**, `cvss_version`, `attack_vector` y sección separada de `unanalyzed_cves`) contra las versiones RouterOS instaladas en la flota.
- **Tarjetas KPI y Filtro de Severidad:** Muestra el recuento de routers evaluados, vulnerables y críticos, junto con la versión de firmware recomendada. Permite filtrar por severidad (`CRITICAL`, `HIGH`, `MEDIUM`, `LOW`) y origen (`all`, `mikrotik`, `nist_nvd`).
- **Remediación en 1 Clic:** Botón directo `[ 🚀 Actualizar Flota Afectada ]` que preconfigura el asistente de operaciones masivas.

### 9.3 Asistente de Actualización Masiva PoE-Aware (`BulkOperationsAndUpdatesView.vue` en `/bulk-ops`)

- **Conmutador PoE-Aware:** Reordena la cola de actualización invirtiendo el DAG de dependencias eléctricas para actualizar primero los dispositivos alimentados (PD) antes que los conmutadores alimentadores (PSE), previniendo apagones accidentales durante el flasheo de firmware.
- **Circuito Safety Stop:** Monitorea la tasa de fallos post-reinicio y congela automáticamente el lote si se supera el umbral configurado (1%, 2% o 5%), emitiendo alertas inmediatas al NOC.

### 9.4 Catálogo de Plantillas Golden Configs (17 Plantillas) y Enrolamiento Syslog Masivo

El asistente de operaciones masivas (`/bulk-ops`) incorpora un catálogo de **17 plantillas predefinidas estandarizadas (*Golden Configs*)** gobernadas por el motor de **Safe Mode (60s)**:

- **Presets Nativos Destacados (17 en total):**
  1. `CLIENTE_NTP`: Sincronización horaria contra servidores NTP primarios y de respaldo.
  2. `DNS_CORPORATIVO_RESILIENTE`: Servidores DNS locales y de contingencia con caché dimensionada.
  3. `SNMP_V2C_MONITOREO_NOC`: Comunidad SNMP v2c protegida por lista blanca de direcciones IP.
  4. `SYSLOG_CENTRALIZADO_ROSGRID`: Enrolamiento de telemetría Syslog hacia el receptor centralizado de RoSGrid en UDP 5514.
  *(Además de `ISP_BGP_RPKI_STRICT_VALIDATION`, `ISP_CGNAT_DETERMINISTIC_OVERLOAD`, `ISP_IPV6_DUAL_STACK_PD`, `COPP_CONTROL_PLANE_PROTECTION`, `BCP38_ANTI_SPOOFING_FILTER`, `TCP_MSS_CLAMPING_OPTIMIZER`, `ENTERPRISE_BRIDGE_VLAN_TRUNK_ACCESS`, `QOS_CAKE_SMART_QUEUE`, `SDWAN_WIREGUARD_SITE_TO_SITE`, `NIGHTLY_ENCRYPTED_BACKUP_SFTP`, `ACTUALIZACION_ROUTEROS_Y_FIRMWARE`, `SEGURIDAD_L2_DHCP_SNOOPING_Y_OPTION82` y `HUSO_HORARIO_SISTEMA`).*
- **Parametrización Dinámica de Syslog:**
  - `rosgrid_server_ip`: Dirección IP alcanzable del servidor RoSGrid (ingresada dinámicamente por el operador).
  - `rosgrid_syslog_port`: Puerto del receptor en KeyDB (por defecto `5514`).
  - La sustitución de variables es insensible a mayúsculas/minúsculas (`{{ rosgrid_server_ip }}` o `{{ ROSGRID_SERVER_IP }}`).
- **Previsualización de Comandos Dual REST y CLI:**
  - El operador puede alternar entre la vista de llamadas estructuradas REST (`PUT /rest/system/logging/*`) y el script CLI nativo equivalente antes de la ejecución.
- **Ejecución Protegida por Safe Mode:**
  - Cada router aplica los 11 pasos de configuración bajo un temporizador transaccional de reversión automática a 60 segundos (`rosgrid_safemode_*`), impidiendo que un error de sintaxis o bloqueo de firewall interrumpa la conectividad administrativa de la flota.

---

## 10. Indicador Táctico de Disponibilidad del API (Heartbeat/Ping) en la Barra Superior

Para solventar la "ceguera de estado" en aplicaciones SPA donde el frontend sigue en memoria aunque el backend se apague, RoSGrid implementa un **indicador táctico de salud en tiempo real** (`RgApiHealthBadge.vue`) permanentemente visible en la barra superior (junto al reloj del sistema) y en la pantalla de inicio de sesión:

- **Estados Semánticos Visibles:**
  - 🟢 **ONLINE (`XXms`):** Backend operativo y respondiendo dentro de los parámetros de latencia normales.
  - 🔴 **OFFLINE (`API OFFLINE`):** Servidor API inalcanzable, apagado o con fallo de red. El indicador emite una micro-animación de alerta intermitente.
  - 🟡 **DEGRADADO (`API DEGRADADO`):** La API responde pero reporta que PostgreSQL o KeyDB están caídos (`503 Service Unavailable`).
  - 🔵 **COMPROBANDO (`PING...`):** Transición breve durante la ejecución activa de una sonda.
- **Interacción y Diagnóstico en Vivo:**
  - Al hacer clic sobre el botón se despliega una **tarjeta emergente de telemetría** con el estado de FastAPI Core, conectividad con PostgreSQL y KeyDB, latencia exacta en milisegundos y un botón de acción rápida *"Reintentar Ping Ahora"*.
- **Optimización de Cero Sobrecarga:**
  - **Monitoreo Pasivo:** Mientras el operador interactúa con la aplicación, las peticiones HTTP normales alimentan el estado sin disparar consultas adicionales.
  - **Sondeo en Reposo:** Si la app pasa 45 segundos sin tráfico, envía una sonda ultraligera con `AbortController` (timeout 4s).
  - **Pestañas Inactivas:** La `Page Visibility API` suspende el sondeo cuando la pestaña se minimiza.
  - **Sincronización Multitarea:** Mediante `BroadcastChannel`, si el operador tiene varias pestañas abiertas, una sola realiza el chequeo y sincroniza a las demás sin multiplicar el tráfico de red.

---

## 11. Ergonomía Visual Refactoring UI y Accesibilidad para Operadores NOC

La interfaz operativa aplica las reglas de jerarquía visual de **Refactoring UI** adaptadas a entornos NOC de alta densidad:

- **Jerarquía de Botones sin Saturación Cromática:** Cada vista destaca una única acción principal en cian táctico; los botones auxiliares de cabecera y las acciones secundarias/destructivas por fila (`Syslog`, `Bóveda`, `Mantenimiento`, `TOFU`, `Eliminar`) permanecen en reposo con borde neutro para no fatigar la vista y se iluminan en su color semántico al pasar el cursor o enfocar con teclado (`Tab`).
- **Indicadores Geométricos para Daltonismo:** Los indicadores de estado *Online* (círculo sólido verde) y *Offline* (anillo hueco de borde rojo) se distinguen por su forma geométrica además del color.
- **Estados Vacíos Tácticos:** Toda tabla `RgDataTable` sin registros muestra un panel informativo (`role="status"`) indicando la ausencia de datos en la vista o filtro actual.

---

## 12. Evolución Next-Gen del Motor Dinámico Universal WebFig Capa 2 (Hito 27.16 — Spec 54)

El Motor Dinámico Universal de Capa 2 (`DynamicLayer2ResourceView.vue` y `fastapi/src/api/v1/webfig_layer2.py`) incorpora 6 capacidades de ingeniería NOC sobre `/rest/*`:

1. **Acciones RPC Específicas por Menú (`POST /rest/<menu>/<acción>`):** Catálogo contextual de verbos RPC seguros para emitir certificados Let's Encrypt ACME (`add-acme`), firmar certificados con `rosgrid-ca` (`sign`), exportar `.pem`/`.p12` (`export-certificate`), convertir concesiones o ARP en estáticos (`make-static`), operar contenedores OCI (`start`/`stop`) o ejecutar scripts (`run`) en 1 clic.
2. **Introspección Automática de Esquema con `/rest/console/inspect`:** Consulta automática de `syntax` y `completion` con caché en KeyDB (TTL 24h) para descubrir el 100% de los atributos válidos, tipos, enumeraciones y descripciones incluso cuando la tabla en el router tiene **0 registros**.
3. **Filtrado Server-Side (`.query`) y Proyección de Columnas (`.proplist`):** Ejecución de `POST /rest/<menu>/print` con `.proplist` y `.query` directamente en el motor C++ de RouterOS v7, reduciendo hasta en un **85%** el payload JSON en tablas masivas (`/ip/firewall/address-list`, `/ip/arp`, `/routing/route`, `/certificate`).
4. **Operaciones por Lote (`Bulk Enable / Disable / Comment / Remove`):** Selección múltiple en `RgDataTable.vue` y barra flotante táctica que ejecuta mutaciones en bloque bajo un **único scheduler atómico de reversión Safe Mode de 60 segundos**.
5. **Exportación Contextual `.rsc` por Submenú y Diff Git:** Generación de `POST /rest/<menu>/export` (`compact`/`terse`) y previsualización `unified_diff` contra la sección homónima del último respaldo Git en PostgreSQL.
6. **Perfiles de Columnas Guardados y Presets de Plantillas Rápidas JSON:** Persistencia por operador y submenú en `localStorage` (`rg_l2_cols:<tenant>:<ros_path>`) de las columnas seleccionadas y barra de plantillas prellenadas al pulsar **`+ Nuevo Registro`**.



