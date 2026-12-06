---
title: "RoSGrid — Manual de Administrador e Instalador"
subtitle: "Guía Oficial de Despliegue Inmutable, Preparación de MikroTik RouterOS v7, Seguridad Multi-Tenant y Operación de Plataforma"
version: "1.4.1"
date: "2026-12-06"
author: "Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)"
license: "GPL-3.0-only"
---

# 🛠️ Manual de Administrador e Instalador — RoSGrid

**Plataforma Centralizada Multi-Tenant y Servidor MCP para Flotas MikroTik RouterOS v7.13+**  
**Sitio Oficial:** [https://rosgrid.net](https://rosgrid.net) • **Licencia:** GNU GPLv3 (`GPL-3.0-only`)

---

## 📑 Índice de Contenidos

1. [Visión General de la Arquitectura de Plataforma](#1-visión-general-de-la-arquitectura-de-plataforma)
2. [Requisitos de Hardware, Red y Sistema Operativo](#2-requisitos-de-hardware-red-y-sistema-operativo)
3. [Instalación Paso a Paso (Turnkey en 1 Comando y Docker Compose)](#3-instalación-paso-a-paso-turnkey-en-1-comando-y-docker-compose)
4. [Asistente de Arranque Inicial (Bootstrap Wizard y 2FA TOTP)](#4-asistente-de-arranque-inicial-bootstrap-wizard-y-2fa-totp)
5. [Preparación y Endurecimiento de Routers MikroTik RouterOS v7](#5-preparación-y-endurecimiento-de-routers-mikrotik-routeros-v7)
6. [Gobierno Multi-Tenant, Feature Flags (19 Módulos) y Conmutación Rápida](#6-gobierno-multi-tenant-feature-flags-19-módulos-y-conmutación-rápida)
7. [Matriz de los 11 Roles RBAC, Bóveda AES-256-GCM y Kill-Switch](#7-matriz-de-los-11-roles-rbac-bóveda-aes-256-gcm-y-kill-switch)
8. [Servidor MCP Protegido para Agentes de Inteligencia Artificial](#8-servidor-mcp-protegido-para-agentes-de-inteligencia-artificial)
9. [Observabilidad Externa con Prometheus y Grafana (Plataforma + Flota de Routers MikroTik)](#9-observabilidad-externa-con-prometheus-y-grafana-plataforma--flota-de-routers-mikrotik)
10. [Mantenimiento de Plataforma, Respaldos, Escalamiento y Troubleshooting](#10-mantenimiento-de-plataforma-respaldos-escalamiento-y-troubleshooting)

---

## 1. Visión General de la Arquitectura de Plataforma

**RoSGrid** es una consola de gestión técnica, seguridad y automatización diseñada para administrar flotas de routers **MikroTik con RouterOS v7.13 o superior** exclusivamente a través de su **API REST nativa sobre HTTPS (`/rest/*`)**.

### 1.1 Diagrama de Componentes y Flujo de Seguridad

```mermaid
flowchart TB
    subgraph "1. Acceso y Perímetro"
        Admin["👨‍💼 Administrador / Operador NOC"]
        AgentIA["🤖 Agente IA (Hermes / Claude)"]
        Proxy["🛡️ Nginx Alpine (:8085 → :8080)<br>Cabeceras CSP + Anti-CSWSH"]
    end

    subgraph "2. Plano de Control RoSGrid"
        UI["🌐 Frontend Vue 3 + Pinia<br>Consola Táctica WebFig v7"]
        API["⚡ Backend FastAPI (Python 3.15)<br>RBAC 11 Roles + Maker-Checker"]
        Worker["🔄 Worker Asíncrono<br>Salud + Syslog UDP 5514 + Backups"]
    end

    subgraph "3. Persistencia y Estado Efímero"
        PG[("🐘 PostgreSQL 17 (:5432)<br>RLS Multi-Tenant + Vault AES-256<br>+ Bitácora Inmutable WORM")]
        KeyDB[("🚀 KeyDB Multi-Hilo (:6379)<br>Sesiones + Idempotencia + Pub/Sub")]
    end

    subgraph "4. Flota MikroTik RouterOS v7+"
        ROS1["📡 Router Core / Borde<br>HTTPS :443 (/rest/*) + Pinning TOFU"]
        ROS2["🏢 Router Distribución / BRAS<br>Safe Mode 60s + Syslog BSD"]
    end

    Admin --> Proxy
    AgentIA -->|"POST /api/v1/mcp"| Proxy
    Proxy --> UI
    Proxy --> API
    API --> PG
    API --> KeyDB
    Worker --> PG
    Worker --> KeyDB
    API -->|"TLS Keep-Alive :443"| ROS1
    API -->|"TLS Keep-Alive :443"| ROS2
    ROS1 -.->|"UDP 5514 Syslog"| Worker
    ROS2 -.->|"UDP 5514 Syslog"| Worker
```

### 1.2 Principios Arquitectónicos Clave para el Administrador

- **Cero Series Temporales en Base de Datos (*Zero-Metrics Storage*):** PostgreSQL almacena únicamente configuración, inventario, bóveda cifrada y auditoría WORM. Las gráficas en vivo se procesan en RAM del navegador (`TelemetryRingBuffer`) igual que en WinBox, garantizando que el disco de la base de datos no crezca descontroladamente.
- **Aislamiento Criptográfico (*Split-Credential*):** Los operadores humanos y los agentes IA jamás ven las contraseñas de los routers MikroTik; el backend firma cada petición internamente desencriptando la credencial en memoria desde la bóveda `AES-256-GCM`.
- **Cero Terminal SSH/CLI Libre:** Toda operación pasa por los endpoints estructurados de Capa 1 o el Motor Universal de Capa 2, preservando las políticas RBAC, el *Maker-Checker*, el *Safe Mode* de 60 segundos y la auditoría WORM.

<div style="page-break-after: always;"></div>

---

## 2. Requisitos de Hardware, Red y Sistema Operativo

### 2.1 Dimensionamiento del Servidor Anfitrión (Linux 64-bit)

| Escala de Flota | CPU Recomendada | Memoria RAM | Disco SSD / NVMe | Motor en Memoria |
| :--- | :--- | :--- | :--- | :--- |
| **Laboratorio / Flota Pequeña (1 a 100 Routers)** | 2 vCPU | 4 GB RAM | 30 GB SSD | **KeyDB Multi-Hilo** (`--maxmemory 384mb` / límite `512m`, `--server-threads 2`, Predeterminado) |
| **Operador ISP Mediano (101 a 300 Routers)** | 4 vCPU | 8 GB RAM | 60 GB NVMe | **KeyDB Multi-Hilo** (`384 MB`–`1 GB`, `--server-threads 2`, Predeterminado) |
| **Gran Flota ISP / Telco (> 300 a 2,000+ Routers)** | 8+ vCPU | 16 GB+ RAM | 120+ GB NVMe | **DragonflyDB** (`2 GB+`, `--proactor_threads=4`, Perfil Opcional) |

- **Sistema Operativo Soportado:** Ubuntu Server 24.04 LTS / 26.04 LTS o Debian 12+ (64 bits).
- **Motor de Contenedores:** Docker Engine `>= 24.0` y Docker Compose `>= v2.20`.

### 2.2 Matriz de Puertos de Red

| Puerto | Protocolo | Dirección | Propósito Técnico |
| :--- | :--- | :--- | :--- |
| **`8085` (`ROSGRID_WEB_PORT`, o `443` vía TLS)** | TCP (HTTP/HTTPS) | Entrante al Servidor | Acceso de navegadores web a la consola RoSGrid (mapeado al `:8080` interno de Nginx) y endpoint `/api/v1/mcp`. |
| **`5514`** (`ROSGRID_SYSLOG_PORT`) | UDP | Entrante al Servidor | Recepción de eventos Syslog en tiempo real desde los routers MikroTik (puerto único no privilegiado). |
| **`443`** | TCP (HTTPS) | Saliente hacia MikroTik | Conexión del backend FastAPI hacia la API REST (`/rest/*`) de cada router. |
| **`5432` y `6379`** | TCP | Interno Docker (Cerrado) | PostgreSQL 17 y KeyDB. **Nunca** se exponen al exterior del host. |

---

## 3. Instalación Paso a Paso (Turnkey en 1 Comando y Docker Compose)

### 3.1 Flujo de Instalación Automatizada

```mermaid
flowchart LR
    S1["1. Ejecutar Script<br>instalar-rosgrid.sh"] --> S2["2. Generación de .env<br>Llaves 256-bit (chmod 600)"]
    S2 --> S3["3. Descarga de Imágenes<br>sinfallas/rosgrid-*"]
    S3 --> S4["4. Auto-Migración DB<br>Alembic + RLS + WORM"]
    S4 --> S5["5. Consola Lista<br>http://IP:8085"]
```

### 3.2 Opción A (Recomendada): Instalación Turnkey en 1 Comando

En un servidor Linux limpio con Docker instalado, ejecute con su usuario administrativo:

```bash
curl -fsSL https://raw.githubusercontent.com/tecno-consultores/RoSGrid/main/scripts/instalar-rosgrid.sh | bash
```

El instalador realiza automáticamente las siguientes tareas:
1. Crea el directorio `/opt/rosgrid` asignado a su usuario sin privilegios (`non-root`).
2. Genera el archivo `/opt/rosgrid/.env` con llaves criptográficas aleatorias de 256 bits (`ROSGRID_MASTER_VAULT_KEY`, `ROSGRID_JWT_SECRET_KEY`, `ROSGRID_CSRF_HMAC_SECRET`, `POSTGRES_PASSWORD` y `REDIS_PASSWORD`) protegiéndolo con permisos `chmod 600`.
3. Descarga las imágenes firmadas de producción (`sinfallas/rosgrid-backend:latest` y `sinfallas/rosgrid-frontend:latest`) y levanta el stack completo.

### 3.3 Opción B: Instalación desde el Repositorio Clonado

```bash
git clone https://github.com/tecno-consultores/RoSGrid.git
cd RoSGrid
./scripts/instalar-rosgrid.sh
```

### 3.4 Variables Críticas del Archivo `.env`

| Variable | Descripción | Requisito / Valor Predeterminado |
| :--- | :--- | :--- |
| `ROSGRID_ENV` | Modo de ejecución (`production`) | Oculta Swagger/OpenAPI y aplica cookies seguras (`__Host-`). |
| `ROSGRID_IMAGE_TAG` | Etiqueta de imágenes oficiales Docker (`1.4.1`) | Fija la versión desplegada de backend y frontend. |
| `ROSGRID_WEB_PORT` | Puerto web expuesto en el host (`8085`) | Mapea `${ROSGRID_WEB_PORT:-8085}` hacia `:8080` interno de Nginx non-root (alias legado `ROSGRID_HTTP_PORT`). |
| `ROSGRID_SYSLOG_BIND_IP` | IP de enlace del receptor UDP Syslog (`0.0.0.0`) | Permite restringir la escucha a una interfaz LAN específica o `0.0.0.0`. |
| `ROSGRID_SYSLOG_PORT` | Puerto UDP del colector Syslog (`5514`) | Recibe syslog BSD RFC 3164 (`${ROSGRID_SYSLOG_BIND_IP:-0.0.0.0}:${ROSGRID_SYSLOG_PORT:-5514}:${ROSGRID_SYSLOG_PORT:-5514}/udp`). |
| `ROSGRID_FORWARDED_ALLOW_IPS` | CIDRs de proxies inversos confiables | Incluye IPv4/IPv6 (`127.0.0.1,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7`). |
| `ROSGRID_TRUSTED_PROXIES` | Lista JSON de CIDRs confiables (en comillas simples) | `'["127.0.0.1/32","::1/128","10.0.0.0/8","172.16.0.0/12","192.168.0.0/16","fc00::/7"]'`. |
| `ROSGRID_MASTER_VAULT_KEY` | Llave maestra AES-256-GCM (Base64 de 32 bytes) | **Crítica:** Respaldar fuera del servidor. Si se pierde, no podrá desencriptar claves guardadas. |
| `ROSGRID_JWT_SECRET_KEY` | Secreto de firma para tokens de sesión | Cadena de alta entropía para firma de tokens JWT HS256. |
| `ROSGRID_CSRF_HMAC_SECRET` | Secreto HMAC-SHA256 para tokens anti-CSRF | Cadena de alta entropía para validación de tokens anti-CSRF. |
| `POSTGRES_DB` / `POSTGRES_USER` | Base de datos y usuario PostgreSQL 17 | Por defecto `rosgrid` y `rosgrid_user` (host `rosgrid_db:5432`). |
| `POSTGRES_PASSWORD` | Contraseña del motor PostgreSQL 17 | Generada automáticamente por el instalador. |
| `REDIS_PASSWORD` | Contraseña del motor KeyDB / Redis | Generada automáticamente por el instalador (inyectada vía `/tmp/keydb.conf` `0400`). |
| `ROSGRID_MAX_LOGIN_ATTEMPTS` / `ROSGRID_LOGIN_LOCKOUT_SECONDS` | Bloqueo ante fuerza bruta STIG (`V-222432`) | Por defecto `3` intentos y `900` segundos (15 min). |
| `ROSGRID_ADMIN_IDLE_TIMEOUT_SECONDS` / `ROSGRID_USER_IDLE_TIMEOUT_SECONDS` | Timeout de inactividad STIG (`V-222390` / `V-222389`) | `600`s (10 min admins) y `900`s (15 min operadores; exento `NOC_MONITOR` vía `/sessions/heartbeat`). |
| `ROSGRID_PASSWORD_HISTORY_GENERATIONS` | Historial de contraseñas STIG (`V-222545`) | Impide reutilizar las últimas `5` contraseñas (mín. 15 caracteres). |
| `ROSGRID_SUBSCRIBER_ICMP_PROBE_ENABLED` | Sonda ICMP ligera en poller de abonados | `true` por defecto (`/rest/ping` `count=1` para detectar ONUs apagadas). |
| `ROSGRID_MIKROTIK_FETCH_VERIFY_TLS` | Verificación TLS en descargas `/tool/fetch` | `true` por defecto. |
| `ROSGRID_OUTBOUND_ALLOWED_CIDRS` | Lista blanca opcional de CIDRs para webhooks/SIEM | Permite salidas a LAN RFC1918 autorizadas (ej. `10.10.0.0/24`). |
| `ROSGRID_PROMETHEUS_SCRAPE_TOKEN` | Bearer token para `/metrics` y `/api/v1/metrics/fleet` | Obligatorio en `production`/staging (sin token responde `401`). |
| `ROSGRID_MCP_ENABLED` / `ROSGRID_MCP_READ_RATE_LIMIT_PER_MIN` / `ROSGRID_MCP_MUTATION_RATE_LIMIT_PER_MIN` | Servidor MCP v2 (`POST /api/v1/mcp`) | `false` por defecto; límites diferenciados `60` req/min lecturas y `15` req/min mutaciones en KeyDB (retrocompatible con `ROSGRID_MCP_RATE_LIMIT_PER_MIN`). |
| `ROSGRID_PROMETHEUS_QUERY_URL` / `ROSGRID_PROMETHEUS_QUERY_TOKEN` | Conector histórico opcional para MCP `#36` | Vacío por defecto; consulta segura anti-SSRF de métricas `rosgrid_*` en Prometheus. |
| `ROSGRID_CORS_ORIGINS` / `ROSGRID_CROSS_ORIGIN_COOKIES` | Orígenes CORS y cookies cross-origin | `http://localhost:8085` y `false` por defecto. |
| `VITE_API_BASE_URL` | URL base del Backend API para build/CSP de Vue 3 | `http://localhost:8085` (o dominio API en despliegue separado, D3). |
| `ROSGRID_CVE_PRIMARY_SOURCE` / `ROSGRID_CVE_RSS_SOURCE` | Fuentes oficiales de boletines MikroTik | `https://mikrotik.com/supportsec` y `https://cdn.mikrotik.com/web-assets/supportsec/rss.xml`. |
| `ROSGRID_CVE_NVD_SEARCH_SOURCE` / `ROSGRID_CVE_NVD_API_URL` | Fuentes NIST NVD v2.0 (CVSS v4.0/v3.1/v3.0/v2.0) | Búsqueda NVD (entre comillas simples en `.env`) y `https://services.nvd.nist.gov/rest/json/cves/2.0`. |
| `ROSGRID_CVE_NVD_API_KEY` | API Key opcional de NIST NVD v2.0 | Opcional: Eleva el límite de peticiones de 5 a 50 cada 30 segundos. |
| `ROSGRID_CVE_NVD_SYNC_ENABLED` / `ROSGRID_CVE_NVD_RESULTS_PER_PAGE` | Control de ingesta NIST NVD v2.0 | `true` y `200` resultados por página. |
| `ROSGRID_TELEMETRY_BEACON_ENABLED` / `ROSGRID_VERSION_CHECK_ENABLED` | Telemetría anónima opt-in y aviso de releases | `false` (opt-in) y `true` (pasivo sin auto-update). |
| `ROSGRID_DIAGNOSTIC_LOG_RING_SIZE` | Tamaño del búfer circular para paquete de diagnóstico | Opcional (predeterminado: `1000` entradas en memoria efímera). |
| `ROSGRID_SIEM_FORWARDER_TIMEOUT_SECONDS` | Timeout de envío hacia el SIEM del ISP | Límite de tiempo en segundos para validaciones y envío (default `5`s). |

<div style="page-break-after: always;"></div>

---

## 4. Asistente de Arranque Inicial (Bootstrap Wizard y 2FA TOTP)

Al abrir por primera vez `http://<IP_DEL_SERVIDOR>:8085` en el navegador, RoSGrid detecta que la base de datos no tiene organizaciones registradas y muestra automáticamente el **Asistente de Inicialización (Bootstrap Wizard)**:

```mermaid
sequenceDiagram
    actor Admin as Administrador Inicial
    participant UI as Navegador (Bootstrap Wizard)
    participant API as FastAPI Backend
    participant DB as PostgreSQL 17 (RLS)

    Admin->>UI: Abre http://servidor:8085
    UI->>API: GET /api/v1/auth/bootstrap-status
    API-->>UI: { is_bootstrapped: false }
    Admin->>UI: 1. Define Organización (Tenant) y Usuario SuperAdmin
    UI->>API: POST /api/v1/auth/bootstrap
    API->>DB: Crea Tenant + SuperAdmin + Secreto TOTP
    API-->>UI: Retorna URI QR 2FA TOTP
    Admin->>UI: 2. Escanea QR con App Authenticator e ingresa código de 6 dígitos
    UI->>API: POST /api/v1/auth/2fa/confirm-enrollment
    API-->>UI: Emite cookies __Host-rg_at (Path=/) y __Secure-rg_rt (Path=/api/v1/auth/refresh) + X-CSRF-Token
```

1. **Paso 1 — Crear Organización Principal (*Tenant*):** Ingrese el nombre de la empresa (ej. `ISP Telecom Principal`) y su identificador corto (`slug`, ej. `sistemas`).
2. **Paso 2 — Crear Cuenta `SUPERADMIN_GLOBAL`:** Defina su nombre de usuario, correo corporativo y contraseña maestra de al menos **15 caracteres** (STIG `V-222536`, almacenada con hash `Argon2id`).
3. **Paso 3 — Vincular Segundo Factor (2FA TOTP):** Escanee el código QR en pantalla con *Google Authenticator*, *Aegis*, *2FAS* o *Bitwarden* e introduzca el código de 6 dígitos. Una vez completado, el endpoint de bootstrap queda sellado permanentemente con `HTTP 403 Forbidden`.

---

## 5. Preparación y Endurecimiento de Routers MikroTik RouterOS v7

Para que RoSGrid gestione un equipo MikroTik (físico CCR, CRS, RB o virtual CHR) con **RouterOS v7.13+**, el equipo debe tener habilitado el servicio `www-ssl` (HTTPS) y un usuario con políticas `api` y `rest-api`.

### 5.1 Script CLI Canónico para el Router MikroTik

Copie y pegue el siguiente bloque en la terminal de su MikroTik (vía WinBox):

```routeros
# 1. Crear Autoridad Certificadora (CA) local en el router
/certificate add name="rosgrid-ca" common-name="RoSGrid Local CA" \
    days-valid=3650 key-size=2048 key-usage=key-cert-sign,crl-sign
/certificate sign "rosgrid-ca"

# 2. Crear y firmar certificado TLS para el servicio HTTPS (www-ssl)
/certificate add name="rosgrid-tofu-cert" common-name="rosgrid.local" \
    key-size=2048 days-valid=3650 \
    key-usage=digital-signature,key-encipherment,tls-server
/certificate sign "rosgrid-tofu-cert" ca="rosgrid-ca"

# 3. Activar HTTPS (puerto 443) y desactivar HTTP plano (puerto 80)
/ip service set www-ssl certificate="rosgrid-tofu-cert" port=443 disabled=no
/ip service set www disabled=yes

# 4. Crear grupo y usuario exclusivo para la Bóveda de RoSGrid
/user group add name="rosgrid-api-group" \
    policy=api,rest-api,read,write,ftp,test,reboot,policy,sensitive \
    comment="Grupo REST API para RoSGrid"
/user add name="rosgrid_agent" password="CambiarPorClaveSegura2026!" \
    group="rosgrid-api-group" comment="Gestionado por Boveda RoSGrid"
```

### 5.2 Cómo Funciona el Pinning SSL TOFU (*Trust On First Use*) y Auto-Syslog

- **Pinning SHA-256 Automático:** No necesita comprar certificados públicos para cada router. Al registrar el router en RoSGrid, el conector captura la huella `SHA-256` del certificado autofirmado en la primera conexión (`TRUSTED_PINNED`). Si posteriormente un atacante intenta interceptar el tráfico con otro certificado, RoSGrid bloquea la conexión con alerta crítica `FINGERPRINT_MISMATCH` y permite al Administrador verificar y ejecutar un **Re-Pin TOFU** con 2FA.
- **Auto-Aprovisionamiento de Syslog (10 Reglas Canónicas):** Al sincronizar Syslog desde el inventario, RoSGrid configura de forma idempotente la acción remota UDP `5514` (`rosgridsyslog`) en `/system/logging` para recibir los 10 tópicos canónicos (`interface,warning,critical`, `route,bgp,warning`, `route,ospf,warning`, `system,error,critical`, `dhcp,critical`, `firewall,warning`, `system,info`, `account`, `firewall,info`, `pppoe,ppp,info,warning,error`).

<div style="page-break-after: always;"></div>

---

## 6. Gobierno Multi-Tenant, Feature Flags (19 Módulos) y Conmutación Rápida

Una sola instancia de RoSGrid puede alojar múltiples empresas (*Tenants*) completamente aisladas en PostgreSQL mediante políticas `FORCE ROW LEVEL SECURITY (RLS)`.

### 6.1 Conmutador Rápido de Empresas en Cabecera (`SUPERADMIN_GLOBAL`)

El usuario con rol `SUPERADMIN_GLOBAL` dispone en la esquina superior izquierda del selector interactivo **`🏢 {empresa} ▾`**, desde el cual puede buscar cualquier organización activa y cambiar de contexto en caliente sin cerrar sesión.

### 6.2 Estudio de Módulos y Capacidades (`TenantModulesStudioView`)

Desde **Empresas (Tenants) -> `⚙️ Módulos`**, el `SUPERADMIN_GLOBAL` gobierna las **27 claves de configuración por tenant (`TENANT_FEATURE_DEFAULTS`)** —compuestas por los **19 módulos licenciables booleanos** divididos en 4 cuadrantes más los **8 parámetros operativos** (`mass_outage_threshold`, `default_locale`, `onboarding_completed`, `hq_latitude`, `hq_longitude`, `cpu_warning_threshold_pct`, `cpu_critical_threshold_pct`, `cpu_sustained_cycles`)— o aplica **Arquetipos en 1 Clic** (mientras que `TENANT_ADMIN` puede ajustar únicamente sus propios umbrales de alerta de CPU, sede GPS, idioma y `onboarding_completed`):

```mermaid
flowchart LR
    Presets["Arquetipos en 1 Clic"] --> P1["🏢 Modo Corporativo<br>(CIS, SD-WAN, Drift, SLA)"]
    Presets --> P2["🌐 Modo ISP & WISP<br>(PPPoE, IPAM, Mapa FTTH)"]
    Presets --> P3["⚡ Modo NOC Mínimo<br>(Inventario + WebFig Base)"]
    Presets --> P4["🚨 Modo Contingencia<br>(Apaga colectores intensivos)"]
```

- **Bloqueo en Cascada (DAG Hard Lock):** Si un módulo padre (como `isp_module_enabled`) se desactiva, sus módulos dependientes (`bgp_looking_glass_enabled`, `sla_tracker_enabled`) se desactivan y bloquean automáticamente para evitar configuraciones inconsistentes.
- **Historial y Rollback en 1 Clic:** En la pestaña **`📜 Historial de Modificaciones`**, el SuperAdmin puede auditar cada cambio previo de módulos con su hash criptográfico WORM y restaurar cualquier estado anterior pulsando **`[ ⤺ Cargar esta versión ]`**.

---

## 7. Matriz de los 11 Roles RBAC, Bóveda AES-256-GCM y Kill-Switch

### 7.1 Tabla Resumen de los 11 Perfiles de Acceso

| Rol del Sistema | Alcance de Equipos | Capacidades Principales y Restricciones |
| :--- | :--- | :--- |
| **`SUPERADMIN_GLOBAL`** | Todos los Tenants | Gobierno global, creación de empresas, licenciamiento de Feature Flags y Bóveda Step-Up. |
| **`TENANT_ADMIN`** | Todo su Tenant | Gestión de usuarios, asignación de routers por técnico, Bóveda Step-Up (30s) y aprobaciones. |
| **`SUPERVISOR`** | Todo su Tenant | Autorización de cambios *Maker-Checker*, ventanas de mantenimiento y *Kill-Switch* de sesiones. |
| **`SUPPORT_L3`** | Asignados / Tenant | Ingeniería Core (BGP, OSPF, Firewall, WebFig Capa 1 y Capa 2), plantillas masivas y aprobaciones. |
| **`SUPPORT_L2`** | Routers Asignados | Configuración WebFig intermedia. Acciones críticas se envían a aprobación *Maker-Checker* (`HTTP 202`). |
| **`SUPPORT_L1`** | Routers Asignados | Diagnóstico en vivo (Ping, Traceroute, Torch), reconexión PPPoE/DHCP y consulta de estado. |
| **`FIELD_TECH`** | Nodos Asignados | Interfaz móvil/tablet de campo, captura GPS, diagnóstico 360° y activación de ONUs (sin acceso a WebFig). |
| **`INVENTORY_MANAGER`** | Todo su Tenant | Alta de routers, importación masiva por CSV en 2 pasos (*Dry-Run* + *Commit*) y rotación de claves API. |
| **`AUDITOR`** | Todo su Tenant | Acceso 100% de solo lectura a la bitácora forense WORM (`audit_logs`) y comparador Git Diff `.rsc`. |
| **`NOC_MONITOR`** | Todo su Tenant | Perfil exclusivo de solo lectura para pantallas gigantes / TVs 24/7 (*Wallboard NOC*). |
| **`SERVICE_ACCOUNT`** | Filtrado por CIDR | Cuenta Machine-to-Machine para agentes IA en el servidor MCP (`POST /api/v1/mcp`). |

### 7.2 Bóveda Criptográfica con *Step-Up Auth* (Autodestrucción en 30s)

1. Solo `SUPERADMIN_GLOBAL` y `TENANT_ADMIN` ven el botón **`🔑 Bóveda`** en el inventario.
2. Al pulsarlo, RoSGrid exige un código **2FA TOTP en vivo** (*Step-Up Authentication*).
3. La contraseña se muestra durante **30 segundos** con una barra de progreso regresiva y luego se purga automáticamente de la memoria RAM del navegador, dejando un registro inmutable en `audit_logs`.

<div style="page-break-after: always;"></div>

---

## 8. Servidor MCP Protegido para Agentes de Inteligencia Artificial

RoSGrid incluye de serie un servidor **Model Context Protocol (MCP)** sobre JSON-RPC 2.0 Streamable HTTP en el endpoint `POST /api/v1/mcp`, permitiendo conectar agentes como **Hermes Agent**, **Claude Desktop** o **Claude Code**.

```mermaid
sequenceDiagram
    actor AI as Agente IA (Hermes / Claude)
    participant MCP as Endpoint /api/v1/mcp
    participant Check as Interceptor Maker-Checker
    participant Admin as Supervisor Humano

    AI->>MCP: 1. Diagnóstico (rosgrid_run_360_diagnostics)
    MCP-->>AI: Retorna telemetría óptica, BGP y Syslog en vivo
    AI->>MCP: 2. Propone cambio (rosgrid_propose_network_change)
    MCP->>Check: Retiene mutación como HTTP 202 (AWAITING_APPROVAL)
    MCP-->>AI: Informa ID de solicitud en espera de aprobación humana
    Admin->>Check: 3. Revisa Diff y aprueba en Bandeja Maker-Checker
    Check-->>Admin: Ejecuta en MikroTik bajo Safe Mode de 60 segundos
```

### 8.1 Emisión de Token MCP en 3 Pasos

1. Ingrese a **Usuarios & RBAC** o al botón **`🤖 Emitir Token MCP`** en la vista de Sesiones Activas.
2. Asigne el nombre del agente, la lista blanca de IPs permitidas (CIDR) y genere el Bearer Token.
3. Descargue la configuración lista para pegar en `claude_desktop_config.json` o `hermes_config.yaml`, junto con la Skill oficial `rosgrid-noc-operator`.

---

## 9. Observabilidad Externa con Prometheus y Grafana (Plataforma + Flota de Routers MikroTik)

RoSGrid mantiene el principio **Zero-Metrics Storage** en PostgreSQL, pero expone **dos endpoints nativos para Prometheus** que permiten almacenar y graficar series históricas de meses o años en **Prometheus + Grafana**:

1. **`GET /metrics` (Métricas Internas de la Plataforma RoSGrid):** Expone latencia HTTP (`http_request_duration_seconds`), tasa de peticiones por código de estado (`http_requests_total`), peticiones en vuelo y uso de CPU/RAM del contenedor FastAPI (protegido obligatoriamente en producción/staging mediante cabecera `Authorization: Bearer <ROSGRID_PROMETHEUS_SCRAPE_TOKEN>`).
2. **`GET /api/v1/metrics/fleet` (Métricas de la Flota de Routers MikroTik — 9 Métricas OpenMetrics):** Extrae en microsegundos desde la caché efímera en KeyDB el estado de cada router MikroTik en estado `PRODUCTION` de tenants `ACTIVE` (protegido por `ROSGRID_PROMETHEUS_SCRAPE_TOKEN` y el flag `prometheus_fleet_exporter_enabled`):
   - `rosgrid_router_status{tenant_id, router_id, identity, model, ros_version}` (`1` = `ONLINE`, `0` = `OFFLINE`).
   - `rosgrid_router_cpu_percent{tenant_id, router_id, identity, model, ros_version}` (`0` a `100%`).
   - `rosgrid_router_cpu_threshold_percent{tenant_id, router_id, identity, model, ros_version, level="warning|critical"}` (Umbral configurado efectivo de alerta de CPU por router o tenant).
   - `rosgrid_router_memory_usage_ratio{tenant_id, router_id, identity, model, ros_version}` (`0.0` a `1.0`).
   - `rosgrid_router_uptime_seconds{tenant_id, router_id, identity, model, ros_version}` (Tiempo de actividad continuo en segundos).
   - `rosgrid_router_temperature_celsius{tenant_id, router_id, identity, model, ros_version}` (Temperatura de CPU o placa en °C desde `/rest/system/health`).
   - `rosgrid_router_voltage_volts{tenant_id, router_id, identity, model, ros_version}` (Voltaje de alimentación DC en voltios desde `/rest/system/health`).
   - `rosgrid_router_active_cves_count{tenant_id, router_id, identity, model, ros_version, severity="critical|high"}` (Cantidad de CVEs pendientes).
   - `rosgrid_router_syslog_critical_events_total{tenant_id, router_id, identity, model, ros_version}` (Total acumulado de eventos críticos Syslog).

### 9.1 Ejemplo de `prometheus.yml`, Reglas Alertmanager y Consultas PromQL en Grafana

Plantillas canónicas listas para usar en:
- Manifiesto Prometheus: [`docs/examples/prometheus/prometheus.yml`](examples/prometheus/prometheus.yml)
- Reglas Alertmanager: [`docs/examples/prometheus/rosgrid-alerts.rules.yml`](examples/prometheus/rosgrid-alerts.rules.yml)
- Plantilla JSON de Tablero Grafana: [`docs/examples/grafana/rosgrid_mikrotik_fleet_dashboard.json`](examples/grafana/rosgrid_mikrotik_fleet_dashboard.json)

```yaml
global:
  scrape_interval: 15s
  evaluation_interval: 15s

rule_files:
  - 'rosgrid-alerts.rules.yml'

scrape_configs:
  - job_name: 'rosgrid-platform-api'
    metrics_path: '/metrics'
    authorization:
      type: Bearer
      credentials: '<TU_PROMETHEUS_SCRAPE_TOKEN>'
    static_configs:
      - targets: ['rosgrid-api:8000']
        labels:
          service: 'rosgrid-api'

  - job_name: 'rosgrid-mikrotik-fleet'
    metrics_path: '/api/v1/metrics/fleet'
    authorization:
      type: Bearer
      credentials: '<ROSGRID_PROMETHEUS_SCRAPE_TOKEN>'
    static_configs:
      - targets: ['rosgrid-api:8000']
        labels:
          collector: 'rosgrid-fleet-exporter'
```

- **Consultas PromQL recomendadas para paneles de Grafana:**
  - **Disponibilidad Global (%):** `avg(rosgrid_router_status) * 100`
  - **Routers Caídos (Offline):** `rosgrid_router_status == 0`
  - **Top 10 Routers por CPU:** `topk(10, rosgrid_router_cpu_percent)`
  - **Routers por Encima de su Umbral Warning:** `rosgrid_router_cpu_percent >= on(tenant_id, router_id) rosgrid_router_cpu_threshold_percent{level="warning"}`
  - **RAM Utilizada (%):** `rosgrid_router_memory_usage_ratio * 100`
  - **Temperatura de Hardware (°C):** `rosgrid_router_temperature_celsius > 0`
  - **Voltaje DC (V):** `rosgrid_router_voltage_volts > 0`
  - **CVEs Críticos Pendientes:** `rosgrid_router_active_cves_count{severity="critical"} > 0`
  - **Eventos Críticos Syslog:** `rosgrid_router_syslog_critical_events_total`
  - **Latencia P95 Plataforma RoSGrid:** `histogram_quantile(0.95, sum(rate(http_request_duration_seconds_bucket[5m])) by (le, handler))`

---

## 10. Mantenimiento de Plataforma, Respaldos, Escalamiento y Troubleshooting

### 10.1 Comandos Operativos Frecuentes del Administrador

Ejecute estos comandos dentro de `/opt/rosgrid` (o en la raíz del repositorio):

```bash
# Ver estado de los contenedores y consumo de recursos
docker compose -f docker-compose.prod.yml ps
docker stats --no-stream

# Consultar logs en vivo del backend o del worker de salud/syslog
docker compose -f docker-compose.prod.yml logs -f rosgrid-api
docker compose -f docker-compose.prod.yml logs -f rosgrid-worker

# Realizar copia de seguridad comprimida de la base de datos PostgreSQL 17
docker compose -f docker-compose.prod.yml exec -T rosgrid-db \
    pg_dump -U rosgrid_user rosgrid | gzip > backup_rosgrid_$(date +%F).sql.gz

# Actualizar RoSGrid a la última versión publicada en Docker Hub
docker compose -f docker-compose.prod.yml pull
docker compose -f docker-compose.prod.yml up -d
```

### 10.2 Activación Opcional del Perfil DragonflyDB (Flotas > 300 Routers)

Por defecto, RoSGrid utiliza **KeyDB Multi-Hilo**, que consume solo ~35 MB de RAM en reposo (`--maxmemory 384mb` sobre `mem_limit: 512m`). Si su flota supera los 300 routers concurrentes y su servidor cuenta con `16 GB+` de RAM, puede activar el perfil `dragonfly` en `docker-compose.prod.yml` manteniendo total compatibilidad con el protocolo RESP.

### 10.3 Guía Rápida de Resolución de Problemas (Troubleshooting)

| Síntoma Observado | Causa Probable | Solución Directa |
| :--- | :--- | :--- |
| Router aparece como **`OFFLINE`** al registrarlo | Servicio `www-ssl` apagado o firewall del MikroTik bloqueando el puerto `443`. | Verifique en el MikroTik `/ip service print` y permita la IP del servidor RoSGrid en `/ip firewall filter` (cadena `input`, puerto `443`). |
| Alerta roja **`FINGERPRINT_MISMATCH`** | Se regeneró el certificado TLS en el MikroTik. | En **Inventario**, pulse el botón **`🛡️ Re-Pin TOFU`** en la fila del router y confirme con su código 2FA. |
| Indicador Syslog muestra **`⚪ Sin Syslog`** | El router aún no tiene las reglas de envío hacia el puerto UDP `5514`. | Pulse el botón **`🔄 Sincronizar Syslog`** en la fila del router dentro de **Inventario** para inyectar las 10 directivas canónicas automáticamente. |
| Al reabrir el navegador pide iniciar sesión nuevamente | Por seguridad, al cerrar todas las pestañas se activa el período de gracia de 35s que revoca la sesión efímera en KeyDB. | Ingrese sus credenciales nuevamente; el sistema limpia automáticamente el estado previo evitando redirecciones en bucle. |

### 10.4 Conector Oficial NIST NVD REST API v2.0 para Matriz de Vulnerabilidades RouterOS v7 (`Spec 71`)

Al pulsar **`🔄 Actualizar Datos`** en **Inventario → Matriz de CVEs (`/inventory/cves`)**, RoSGrid ejecuta una sincronización dual híbrida:
1. **MikroTik Security Advisories (`rss.xml`):** Boletines oficiales publicados por MikroTik para RouterOS v7.
2. **NIST NVD REST API v2.0 (`https://services.nvd.nist.gov/rest/json/cves/2.0?keywordSearch=mikrotik`):** Descarga automática de los registros CVE oficiales del NIST, extrayendo descripciones en español (`lang == "es"`), métricas **CVSS v4.0 / v3.1 / v3.0 / v2.0** (`cvss_version`, `attack_vector`), listado separado de registros pendientes de análisis (`unanalyzed_cves`) y rangos CPE exactos (`versionStartIncluding`, `versionEndExcluding`, `versionEndIncluding`), descartando automáticamente vulnerabilidades históricas exclusivas de RouterOS v2–v6 para garantizar cero falsos positivos sobre flotas RouterOS v7.
3. **API Key Opcional de NIST NVD:** Si su organización desea ampliar el límite de tasa de consulta del NIST (de 5 req/30s a 50 req/30s), puede definir `ROSGRID_CVE_NVD_API_KEY=<su_api_key>` en su archivo `.env`.

### 10.5 Paquete de Diagnóstico 1-Click Sanitizado (`.zip` / `.tar.gz`) y Conector SIEM del ISP (`Spec 72`)

Desde **Flota & Seguridad (`/enterprise/compliance`) → Pestaña `🩺 Diagnóstico & SIEM`** (restringida exclusivamente a los roles `SUPERADMIN_GLOBAL` y `TENANT_ADMIN`), la plataforma ofrece dos capacidades críticas para el soporte de nivel empresarial y la observabilidad unificada del ISP:

#### 1. Paquete de Soporte y Diagnóstico Unificado (`1-Click Support Bundle`)

Cuando se requiere reportar una incidencia a soporte técnico o analizar una anomalía interna, el administrador puede generar y descargar un paquete consolidado en formato `.zip` o `.tar.gz`:

```mermaid
flowchart LR
    UI[Consola Web /diagnostics] -->|GET /bundle?format=zip| API[FastAPI Diagnostics Engine]
    API --> RingUI[RingBuffer UI Errors]
    API --> RingBack[RingBuffer Logs Backend]
    API --> SIEMState[Estado de Conexión SIEM]
    API --> Sanitizer{Filtro Sanitizador Zero-Leak}
    Sanitizer -->|Reemplaza secretos por [REDACTED]| ZipArch[(Support Bundle .zip / .tar.gz)]
    ZipArch --> Browser[Descarga Segura en Navegador]
```

- **Contenido del Paquete:**
  - `metadata.json`: Versión de RoSGrid, entorno (`production`), timestamp UTC, identificador anónimo de organización y hash de verificación.
  - `frontend/ui_errors.json`: Últimos errores de interfaz capturados en el navegador del operador (excepciones Vue, fallas de red, códigos HTTP).
  - `backend/application_logs.log`: Registros recientes del motor FastAPI Uvicorn almacenados en el búfer circular en memoria (`ROSGRID_DIAGNOSTIC_LOG_RING_SIZE`).
  - `backend/siem_forwarder_status.json`: Configuración activa del conector de eventos, último estado de transmisión y métricas de latencia.
- **Garantía Zero-Leak de Secretos:** Antes de la compresión, el motor pasa todo el contenido por un filtro de expresiones regulares que expurga de forma irreversible cualquier contraseña, token `Bearer`, llaves privadas, llaves maestras (`ROSGRID_MASTER_VAULT_KEY`, `ROSGRID_JWT_SECRET_KEY`) y credenciales de routers, sustituyéndolas por la marca inmutable `[REDACTED]`.

#### 2. Conector SIEM Multi-Protocolo Propio del ISP

Permite consolidar la telemetría operativa de RoSGrid y los eventos críticos de los routers en el sistema SIEM / colector central del proveedor:

| Protocolo | Formato de Carga | Puerto / Endpoint Típico | Notas y Casos de Uso |
| :--- | :--- | :--- | :--- |
| **`GELF_UDP`** | JSON GELF v1.1 comprimido | UDP `12201` | Recomendado para Graylog en redes LAN o túneles WireGuard de baja latencia. |
| **`GELF_HTTP`** | JSON GELF vía `POST /gelf` | TCP `12202` | Envío seguro sobre HTTPS con token en cabecera `Authorization`. |
| **`LOKI_HTTP`** | JSON Push Stream (`streams: [{ stream, values }]`) | TCP `3100` (`/loki/api/v1/push`) | Integración nativa con Grafana Loki. Soporta cabecera multi-tenant `X-Scope-OrgID`. |
| **`SYSLOG_UDP`** | Texto RFC 5424 estructurado | UDP `514` | Colectores tradicionales Syslog-ng / Rsyslog. |
| **`SYSLOG_TCP`** | Texto RFC 5424 estructurado con conexión persistente | TCP `514` / `6514` (TLS) | Garantía de entrega con confirmación a nivel de transporte TCP. |

- **Prueba de Latencia en 1 Clic (`🧪 Probar Conexión`):**
  Al pulsar el botón de prueba, RoSGrid transmite un payload sintético de validación hacia el endpoint configurado, calculando con precisión de milisegundos (`latency_ms`) el tiempo de respuesta del colector. Si el SIEM responde satisfactoriamente, se despliega un mensaje verde con el tiempo registrado; en caso contrario, se muestra la causa exacta de la falla (timeout, rechazo de conexión o error de autenticación HTTP) sin romper la estabilidad del backend.
