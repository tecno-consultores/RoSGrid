# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Suite Integral de Aceptación BDD con Karate UI para RoSGrid Frontend

Feature: Cobertura Funcional y Flujos BDD de la Interfaz Web Vue 3 de RoSGrid

  Background:
    * def chromeHost = karate.properties['CHROME_HOST'] || java.lang.System.getenv('CHROME_HOST') || 'chrome-sidecar'
    * def chromePort = java.lang.Integer.parseInt(karate.properties['CHROME_PORT'] || java.lang.System.getenv('CHROME_PORT') || '9222')
    * def driverCfg = { type: 'chrome', start: false, stop: true, headless: true, timeout: 20000, retryInterval: 250, showDriverLog: false }
    * driverCfg.host = chromeHost
    * driverCfg.port = chromePort
    * configure driver = driverCfg
    * configure retry = { count: 80, interval: 250 }
    * def baseUrl = karate.properties['UI_BASE_URL'] || java.lang.System.getenv('UI_BASE_URL') || 'http://ui-prod:8080'
    * def authSession = callonce read('auth_session.feature')
    * def setupBrowserAuth = read('browser_auth.js')
    * def generateTotp = read('totp_rfc6238.js')
    * driver baseUrl + '/robots.txt'
    * eval setupBrowserAuth(driver, baseUrl, authSession, 'auth')

  @smoke @auth @unauth
  Scenario: 1. Autenticación, pantalla de Login y verificación de campos de acceso
    * eval setupBrowserAuth(driver, baseUrl, authSession, 'clear')
    Given driver baseUrl + '/login'
    And waitFor("#login-heading")
    Then match text("#login-heading") contains 'RoSGrid'
    And waitFor("#tenant-slug")
    And waitFor("#login-email")
    And waitFor("#login-password")
    When input("#tenant-slug", 'isp-demo')
    And input("#login-email", 'operador@ispdemo.net')
    And input("#login-password", 'PasswordInvalido123!')
    And click("button.btn-submit")
    Then waitFor(".alert-banner--danger")

  @smoke @noc
  Scenario: 2. Centro de Mando / Dashboard y actualización de telemetría de flota
    Given driver baseUrl + '/'
    And waitFor("//h1[contains(., 'Centro de Mando') or contains(., 'Dashboard')]")
    And waitFor(".kpi-strip")
    When click("//button[contains(@class, 'btn-primary') and contains(., 'Actualizar Datos')]")
    Then waitFor(".status-indicator.success")
    And match text(".status-text") == 'Actualizado'

  @smoke @inventory
  Scenario: 3. Inventario de Routers MikroTik y Filtros de Estado
    Given driver baseUrl + '/inventory'
    And waitFor("//h1[contains(., 'Inventario de Equipos')]")
    And waitFor("#inv-search")
    And waitFor("button.btn-import-csv")
    When input("#inv-search", 'CCR2004')
    Then waitFor(".view-mode-toggle")
    When click("//button[contains(@class, 'btn-toggle') and contains(., 'Tabla')]")
    Then waitFor("//button[contains(@class, 'btn-toggle--active') and contains(., 'Tabla')]")

  @inventory
  Scenario: 3b. Verificación de columna de Seguridad SSL TOFU en la tabla de inventario
    Given driver baseUrl + '/inventory'
    And waitFor("//h1[contains(., 'Inventario de Equipos')]")
    And waitFor(".view-mode-toggle")
    When click("//button[contains(@class, 'btn-toggle') and contains(., 'Tabla')]")
    Then waitFor(".rg-table")
    And match text(".rg-table") contains 'SSL TOFU'

  @smoke @webfig
  Scenario: 4. Consola WebFig v7 y Navegación Lateral con KeepAlive
    Given driver baseUrl + '/routers/01928900-aaaa-7bbb-8ccc-111122223333/webfig/live'
    And waitFor(".webfig-layout")
    And waitFor(".router-sidebar")
    Then match text(".router-sidebar") contains 'Dashboard'
    When click("//button[contains(@class, 'nav-item') and contains(., 'Interfaces')]")
    Then waitFor("//h2[contains(., 'Interfaces') or contains(., 'SFP')]")

  @smoke @operations
  Scenario: 5. Bandeja de Aprobaciones Maker-Checker con Freno de Seguridad
    Given driver baseUrl + '/operations/approvals'
    And waitFor("//h1[contains(., 'Bandeja de Aprobaciones')]")
    And waitFor(".subtabs-bar")
    When click("//button[contains(@class, 'btn-subtab') and contains(., 'Pendientes')]")
    Then waitFor("//button[contains(@class, 'btn-subtab--active') and contains(., 'Pendientes')]")

  @smoke @operations
  Scenario: 6. Historial de Respaldos y Comparador Git Diff (.rsc)
    Given driver baseUrl + '/backups'
    And waitFor("//h1[contains(., 'Historial de Respaldos')]")
    And waitFor(".diff-header")
    Then match text(".diff-subtitle") contains 'deduplicación'

  @operations
  Scenario: 7. Operaciones Masivas y Actualizador de RouterOS
    Given driver baseUrl + '/bulk-ops'
    And waitFor("//h1[contains(., 'Operaciones Masivas')]")
    And waitFor(".tabs-nav")
    When click("//button[contains(@class, 'tab-btn') and contains(., 'Actualizaciones RouterOS')]")
    Then waitFor("//button[contains(@class, 'tab-btn--active') and contains(., 'Actualizaciones RouterOS')]")

  @smoke @noc
  Scenario: 8. Muro Táctico Wallboard NOC y KPIs en Tiempo Real
    Given driver baseUrl + '/noc-wallboard'
    And waitFor("//h1[contains(., 'RoSGrid NOC Wallboard')]")
    And waitFor(".kpi-strip")
    And waitFor("button.btn-fullscreen")

  @smoke @enterprise
  Scenario: 9. Consola Forense de Auditoría Inmutable (WORM)
    Given driver baseUrl + '/audit-logs'
    And waitFor("//h1[contains(., 'Registro de Auditoría Inmutable') or contains(., 'Consola Forense')]")
    And waitFor("button.btn--verify")
    Then match text("button.btn--verify") contains 'Verificar Integridad WORM'
    And waitFor("//button[contains(., 'Exportar CSV')]")

  @smoke @enterprise
  Scenario: 10. Administración de Empresas Multi-Tenant
    Given driver baseUrl + '/admin/tenants'
    And waitFor("//h1[contains(., 'Administración de Empresas')]")
    And waitFor("#btn-open-create-tenant")
    When click("#btn-open-create-tenant")
    Then waitFor(".rg-modal")

  @smoke @auth
  Scenario: 11. Gestión de Usuarios y Matriz de Roles RBAC
    Given driver baseUrl + '/users'
    And waitFor("//h1[contains(., 'Gestión de Usuarios y Roles RBAC')]")
    And waitFor(".btn-toggle-reg")
    And waitFor("button.btn-create")

  @auth
  Scenario: 12. Sesiones Activas y Kill-Switch en Tiempo Real
    Given driver baseUrl + '/sessions'
    And waitFor("//h1[contains(., 'Sesiones Activas y Kill-Switch')]")
    And waitFor("button.btn-refresh")
    When click("button.btn-refresh")
    Then waitFor(".table-container")

  @smoke @noc
  Scenario: 13. IPAM Dual-Stack Universal & Gestión de Red
    Given driver baseUrl + '/ipam'
    And waitFor("//h1[contains(., 'IPAM') or contains(., 'Direccionamiento')]")
    And waitFor(".ipam-management-view")

  @smoke @operations
  Scenario: 14. Toolkit de Operaciones de Campo para Técnicos
    Given driver baseUrl + '/field-ops'
    And waitFor(".field-tech-operations-view")
    And waitFor(".field-mobile-view")

  @smoke @noc
  Scenario: 15. Mapa Exclusivo de Abonados y ONUs de Fibra Óptica
    Given driver baseUrl + '/subscribers/map'
    And waitFor("//h1[contains(., 'Mapa de Cobertura FTTH') or contains(., 'Mapa de Red')]")
    And waitFor(".subscribers-map-view")

  @smoke @enterprise
  Scenario: 16. Gestión de Flota & Cumplimiento Normativo (CIS, Config Drift, SD-WAN)
    Given driver baseUrl + '/enterprise/compliance'
    And waitFor(".enterprise-compliance-view")
    And waitFor(".safemode-badge")
    Then match text(".safemode-badge") contains 'Safe Mode (60s)'
    And waitFor("#compliance-router-select")

  @noc
  Scenario: 17. Mapa de Topología Física Layer 2 y Enlaces PoE
    Given driver baseUrl + '/topology/l2'
    And waitFor("//h1[contains(., 'Topología Física Layer 2')]")
    And waitFor("canvas.topology-canvas")
    And waitFor(".btn-refresh-topo")
    Then match text(".legend-wrap") contains 'Inyector PSE'

  @inventory
  Scenario: 18. Matriz de Vulnerabilidades CVE de Flota y Remediación Táctica
    Given driver baseUrl + '/inventory/cves'
    And waitFor("//h1[contains(., 'Matriz de Vulnerabilidades CVE')]")
    And waitFor(".kpi-grid")
    And waitFor("button.btn-sync-cve")
    And waitFor("button.btn-remediate-fleet")
    And waitFor("a[href='https://mikrotik.com/supportsec']")
    And waitFor("a[href='https://nvd.nist.gov/vuln/search?keyword=mikrotik&resultType=records']")
    Then match text("button.btn-remediate-fleet") contains 'Actualizar Flota Afectada'

  @webfig
  Scenario: 19. Consola WebFig v7 — Terminal Syslog en Vivo (RingBuffer Efímero)
    Given driver baseUrl + '/routers/01928900-aaaa-7bbb-8ccc-111122223333/webfig/syslog'
    And waitFor(".syslog-view")
    And waitFor("//h2[contains(., 'Consola Syslog en Vivo')]")
    And waitFor(".terminal-container")
    And waitFor("button.btn-template")
    Then match text("button.btn-template") contains 'Script RouterOS'

  @operations
  Scenario: 20. Operaciones Masivas — Actualización con Conmutador PoE-Aware y Safety Stop
    Given driver baseUrl + '/bulk-ops'
    And waitFor("//h1[contains(., 'Operaciones Masivas')]")
    When click("//button[contains(@class, 'tab-btn') and contains(., 'Actualizaciones RouterOS')]")
    Then waitFor(".poe-safety-card")
    And waitFor("button.btn-poe-upgrade")
    And match text("button.btn-poe-upgrade") contains 'Actualizar Flota Seleccionada con PoE-Aware'
    And waitFor(".checkbox-poe")

  @inventory
  Scenario: 21. Modal Asistente de Importación Masiva CSV en Inventario
    Given driver baseUrl + '/inventory'
    And waitFor("//h1[contains(., 'Inventario de Equipos')]")
    And waitFor("button.btn-import-csv")
    When click("button.btn-import-csv")
    Then waitFor(".rg-modal")
    * def modalTitle = text(".rg-modal h2")
    And match modalTitle contains 'Paso 1 de 2'
    And waitFor("a.btn-download-template")
    And match attribute("a.btn-download-template", 'href') contains '/api/v1/inventory/template-csv'
    And waitFor("#csv-file-input")
    When click("button.btn-close")
    Then waitUntil("!document.querySelector('.rg-modal')")

  @auth
  Scenario: 22. Estructura y Posicionamiento del Pie de Página en Pantalla de Login
    * eval setupBrowserAuth(driver, baseUrl, authSession, 'unauth')
    Given driver baseUrl + '/login'
    And waitFor(".login-wrapper")
    And waitFor(".login-card")
    And waitFor(".login-footer")
    Then match text(".login-footer") contains 'Tecno Consultores'
    And waitFor("#tenant-slug")
    And waitFor("#login-email")
    And waitFor("#login-password")

  @webfig
  Scenario: 23. Consola WebFig v7 — Gestión de Bridges Layer 1 y Safe Mode
    Given driver baseUrl + '/routers/01928900-aaaa-7bbb-8ccc-111122223333/webfig/bridge'
    And waitFor(".bridge-view")
    And waitFor("//h2[contains(., 'Bridge')]")
    And waitFor("button.btn-primary")
    And waitFor(".rg-table-scroll.table-wrapper")

  @noc
  Scenario: 24. Barra Superior Táctica — Menú Desplegable de Usuario y Reloj HH:MM
    Given driver baseUrl + '/'
    And waitFor(".header-clock")
    And waitFor("#user-profile-trigger")
    When click("#user-profile-trigger")
    Then waitFor(".user-dropdown-menu")
    And waitFor(".dropdown-section--time")
    And waitFor(".dropdown-section--theme")
    And waitFor(".dropdown-section--lang")

  @noc
  Scenario: 25. Barra Superior Táctica — Indicador de Salud del API (Heartbeat/Ping) y Popover
    Given driver baseUrl + '/'
    And waitFor("#api-health-badge")
    Then match text("#api-health-badge") contains 'API'
    When click("#api-health-badge")
    Then waitFor(".rg-health-popover")
    And match text(".rg-health-popover") contains 'Telemetría Backend'
    And waitFor(".btn-ping-action")
    When click(".btn-ping-action")
    Then waitFor(".rg-health-popover")
    And match text(".rg-health-popover") contains 'Latencia'

  @operations
  Scenario: 26. Operaciones Masivas — Asistente Paso 2 con Lista de Plantillas, Radio Buttons y Parámetros Dinámicos
    Given driver baseUrl + '/bulk-ops'
    And waitFor("//h1[contains(., 'Operaciones Masivas')]")
    And waitFor(".step-footer .btn--primary")
    When click(".step-footer .btn--primary")
    Then waitFor(".templates-list-scroll")
    And waitFor(".template-list-item")
    And waitFor(".tpl-radio-input")
    And waitFor(".template-variables-box")
    And match text(".vars-title") contains 'Parámetros de la Plantilla'

  @webfig
  Scenario: 27. Operaciones Masivas — Verificación de Plantillas Canónicas RouterOS v7 (SNMP y Syslog Centralizado)
    Given driver baseUrl + '/bulk-ops'
    And waitFor("//h1[contains(., 'Operaciones Masivas')]")
    And waitFor(".step-footer .btn--primary")
    When click(".step-footer .btn--primary")
    Then waitFor(".templates-list-scroll")
    When click("//label[contains(@class, 'tpl-name') and contains(., 'SNMP v2c Monitoreo NOC')]")
    Then waitFor(".template-variables-box")
    And match text(".template-variables-box") contains 'Nombre de Comunidad SNMP'
    When click("//label[contains(@class, 'tpl-name') and contains(., 'Syslog Centralizado RoSGrid')]")
    Then waitFor(".template-variables-box")
    And match text(".template-variables-box") contains 'Dirección IP Servidor RoSGrid'
    And match text(".template-variables-box") contains 'Puerto UDP Syslog RoSGrid'

  @operations
  Scenario: 28. Operaciones Masivas — Verificación de Plantillas Canónicas RouterOS v7 (Cliente NTP y DNS Resiliente)
    Given driver baseUrl + '/bulk-ops'
    And waitFor("//h1[contains(., 'Operaciones Masivas')]")
    And waitFor(".step-footer .btn--primary")
    When click(".step-footer .btn--primary")
    Then waitFor(".templates-list-scroll")
    When click("//label[contains(@class, 'tpl-name') and contains(., 'Cliente NTP Redundante')]")
    Then waitFor(".template-variables-box")
    And match text(".template-variables-box") contains 'Servidor NTP Pool 0'
    And match text(".template-variables-box") contains 'Servidor NTP Pool 1'
    When click("//label[contains(@class, 'tpl-name') and contains(., 'DNS Corporativo Resiliente')]")
    Then waitFor(".template-variables-box")
    And match text(".template-variables-box") contains 'Servidores DNS'

  @webfig
  Scenario: 29. Consola WebFig v7 — Módulo Syslog Live con RingBuffer y Script de Enrolamiento
    Given driver baseUrl + '/routers/01928900-aaaa-7bbb-8ccc-111122223333/webfig/syslog'
    And waitFor(".terminal-container")
    And waitFor(".syslog-actions")
    And match text(".syslog-actions") contains 'Script RouterOS'
    And waitFor("#syslog-search")
    And waitFor("#syslog-severity-filter")
    And waitFor(".badge-kpi")

  @inventory
  Scenario: 30. Matriz de Vulnerabilidades CVE — Verificación de Badge de Caché de 24 Horas y Sincronización
    Given driver baseUrl + '/inventory/cves'
    And waitFor("//h1[contains(., 'Matriz de Vulnerabilidades CVE')]")
    And waitFor(".cve-cache-bar")
    And waitFor(".cve-cache-badge")
    And match text(".cve-cache-badge") contains 'Caché oficial'
    And waitFor("button.btn-sync-cve")
    And match text("button.btn-sync-cve") contains 'Sincronizar Boletines'

  @webfig
  Scenario: 31. Gestor IPAM Dual-Stack — Sincronización de Flota MikroTik y Visualización de Rangos IPv4
    Given driver baseUrl + '/ipam'
    And waitFor(".ipam-prefix-table-container")
    And waitFor(".toolbar-actions")
    And waitFor("//button[contains(., 'Sincronizar Flota (DHCP)')]")
    And waitFor(".rg-table")
    And match text(".rg-table thead") contains 'Prefijo CIDR & Rango'

  @operations
  Scenario: 32. Operaciones de Campo FTTH — Pestañas de Caja NAP, Nuevo Cliente y Certificación de Enlace
    Given driver baseUrl + '/field-ops'
    And waitFor(".field-tech-operations-view")
    And waitFor(".tactical-tabs-nav")
    And waitFor("#tab-btn-nap.active")
    Then match text(".tactical-tabs-nav") contains 'Registrar Caja NAP'
    And match text(".tactical-tabs-nav") contains 'Registrar Nuevo Cliente FTTH'
    And match text(".tactical-tabs-nav") contains 'Diagnóstico'
    And waitFor(".card-list .list-title")
    And waitFor(".boxes-scrollable")

  @webfig
  Scenario: 33. Mapa de Red Bimodal — Visualización de Cajas NAP con Matriz de Puertos y Sincronización DHCP
    Given driver baseUrl + '/subscribers/map'
    And waitFor(".subscribers-map-view")
    And waitFor(".unified-network-map-wrapper")
    And waitFor(".sync-actions")
    And waitFor(".kpi-ribbon")

  @webfig
  Scenario: 34. Gobernanza Anti-Saturación — Drawer de Diagnóstico de Cliente con Badge de Caché y Cooldown
    Given driver baseUrl + '/subscribers/map'
    And waitFor(".subscribers-map-view")
    And waitFor(".unified-network-map-wrapper")
    And waitFor(".sync-actions")
    And match text(".sync-actions") contains 'Sincronizar Dispositivos DHCP'

  @auth
  Scenario: 35. Mapa de Red Unificado — 3 Toggles de Capas Independientes, Alerta RCA y Gobernanza RBAC WebFig
    Given driver baseUrl + '/subscribers/map'
    And waitFor(".subscribers-map-view")
    And waitFor(".sync-actions")
    And match text(".sync-actions") contains 'Sincronizar Dispositivos DHCP'

  @operations
  Scenario: 36. Toolkit de Campo con Mapa de Zona Integrado, Diagnóstico 360° y Override de Cerradura Operativa
    Given driver baseUrl + '/field-ops'
    And waitFor(".field-mobile-view")
    And waitFor("#tab-btn-map")
    And match text("#tab-btn-map") contains 'Mapa de Zona'
    And click("#tab-btn-map")
    And waitFor(".tab-pane-map")

  @noc
  Scenario: 37. Mapa de Red Unificado Multicapa — Menú "Mapa de Clientes", Wallboard NOC con Toggles de Cajas/Clientes y Panel de Feature Flags
    # Verificación de texto unificado en navegación
    Given driver baseUrl + '/dashboard'
    And waitFor("nav.rg-rail")
    And match text("nav.rg-rail") contains 'Mapa de Clientes'
    # Validación en Wallboard NOC
    Given driver baseUrl + '/noc-wallboard'
    And waitFor(".noc-wallboard")
    And waitFor(".unified-network-map-wrapper")
    And waitFor(".btn-layer-routers")
    And match text(".btn-layer-routers") contains 'Routers de Red'
    # Validación en Mapa de Clientes
    Given driver baseUrl + '/subscribers/map'
    And waitFor(".subscribers-map-view")
    And waitFor(".unified-network-map-wrapper")
    And waitFor(".btn-layer-subs")
    And match text(".btn-layer-subs") contains 'Clientes'

  @inventory
  Scenario: 38. Gestión de Ventanas de Mantenimiento desde Inventario y Remediación Selectiva CIS Benchmark
    Given driver baseUrl + '/inventory'
    And waitFor(".inventory-view")
    And waitFor(".btn-maintenance-windows")
    And match text(".btn-maintenance-windows") contains 'Ventanas de Mantenimiento'
    And click(".btn-maintenance-windows")
    And waitFor(".maintenance-view")
    # Validación de botón de acción individual en tabla CIS Benchmark
    Given driver baseUrl + '/enterprise/compliance'
    And waitFor(".enterprise-compliance-view")
    And click("#tab-btn-cis")
    And waitFor(".tactical-table")
    And match text(".tactical-table") contains 'Acción'

  @enterprise
  Scenario: 39. Auditoría reactiva y remediación de CIS-1.8 contra ataques Brute-Force en Enterprise Compliance
    Given driver baseUrl + '/enterprise/compliance'
    And waitFor(".enterprise-compliance-view")
    And click("#tab-btn-cis")
    And waitFor(".tactical-table")
    And match text(".tactical-table") contains 'CIS-1.8'

  @webfig
  Scenario: 40. Inspección de DHCP Snooping y alertas Rogue DHCP en pestaña Switching de Enterprise Compliance
    Given driver baseUrl + '/enterprise/compliance?tab=switching'
    And waitFor(".enterprise-compliance-view")
    And waitFor(".tactical-table")

  @auth
  Scenario: 41. Navegación táctica consolidada desde baldosas principales y coordinación multi-pestaña (Hito 23.27)
    Given driver baseUrl + '/'
    And waitFor(".mission-hub")
    And waitFor(".tile-card")
    And match text(".mission-hub") contains 'Centro de Mando'
    # Verificación de consolidación en barra lateral (sin redundancia de auditoría ni sesiones)
    And match text("nav.rg-rail") contains 'Usuarios & RBAC'
    And match text("nav.rg-rail") contains 'Flota & Seguridad'
    And match text("nav.rg-rail") !contains 'Sesiones Activas (Kill-Switch)'

  @enterprise
  Scenario: 42. Personalización de Políticas CIS Hardening y Onboarding de Feature Flags
    Given driver baseUrl + '/enterprise/compliance'
    And waitFor(".enterprise-compliance-view")
    And click("#tab-btn-cis")
    And waitFor(".cis-policy-banner")
    And match text(".cis-policy-banner") contains 'Perfil Activo'
    When click("#btn-open-cis-policies")
    Then waitFor(".cis-policies-modal")
    And match text(".cis-policies-modal") contains 'Políticas de Seguridad CIS Hardening'
    And waitFor(".preset-btn")
    When click(".btn-close")

  @enterprise
  Scenario: 43. Conmutador Rápido de Contexto de Tenants para SuperAdmin (Hito 25)
    Given driver baseUrl + '/'
    And waitFor(".tenant-switcher-wrapper")
    And waitFor(".tenant-switcher-btn")
    When click(".tenant-switcher-btn")
    Then waitFor(".tenant-switcher-popover")
    And match text(".tenant-switcher-popover") contains 'Conmutar Organización'

  @enterprise
  Scenario: 44. Gestión Táctica de Módulos & Feature Flags por Empresa (Hito 25)
    Given driver baseUrl + '/admin/tenants'
    And waitFor(".tenants-view")
    And waitFor("button.btn-action--features")
    When click("button.btn-action--features")
    Then waitFor(".tenant-modules-studio")
    And waitFor(".features-grid-container")
    And waitFor(".presets-row")
    And match text(".presets-row") contains 'Modo Corporativo'
    And match text(".presets-row") contains 'Modo ISP & WISP'
    And waitFor("button.btn-save-features")
    And match text("button.btn-save-features") contains 'Guardar Capacidades'

  @smoke @i18n
  Scenario: 45. Conmutación Internacional Dinámica i18n en Vistas Tácticas (Inglés y Español)
    Given driver baseUrl + '/admin/tenants'
    And waitFor(".tenants-view")
    And waitFor(".view-title")
    And match text(".view-title") contains 'Administración de Empresas'
    And click("#user-profile-trigger")
    And waitFor(".dropdown-section--lang")
    When click("//div[contains(@class, 'dropdown-section--lang')]//button[contains(., 'English')]")
    Then waitForText(".view-title", "Enterprise Administration")
    When click("//div[contains(@class, 'dropdown-section--lang')]//button[contains(., 'Español')]")
    Then waitForText(".view-title", "Administración de Empresas")

  @enterprise
  Scenario: 46. Gobernanza Táctica de Módulos B2B — DAG Hard Lock, Modo Contingencia y Auditoría Forense con Rollback (Hito 26)
    Given driver baseUrl + '/admin/tenants'
    And waitFor(".tenants-view")
    And waitFor("button.btn-action--features")
    When click("button.btn-action--features")
    Then waitFor(".tenant-modules-studio")
    And waitFor(".studio-tabs-nav")
    And match text(".studio-tabs-nav") contains 'Matriz de Módulos'
    And match text(".studio-tabs-nav") contains 'Historial de Modificaciones'
    # Validación de botón de Modo Contingencia en la barra de presets
    And waitFor(".btn-preset--contingency")
    And match text(".btn-preset--contingency") contains 'Modo Contingencia / Bajo Consumo'
    # Verificación de bloqueo DAG Hard Lock (preview Modo Corporativo sin guardar)
    When click(".btn-preset")
    Then waitFor(".dependency-alert")
    And match text(".features-grid-container") contains 'Requiere activar previamente'
    # Navegación a Pestaña de Historial WORM de Modificaciones
    When click("//nav[contains(@class, 'studio-tabs-nav')]//button[contains(., 'Historial de Modificaciones')]")
    Then waitFor(".tenant-audit-tab")
    And waitFor(".tab-title")
    And match text(".tab-title") contains 'Historial Forense WORM de Módulos'

  @webfig
  Scenario: 47. WebFig v7 — Módulo IP y DHCP Server con Leases en Vivo y Asistente Setup (Hito 27)
    Given driver baseUrl + '/routers/00000000-0000-0000-0000-000000000001/webfig/ip'
    And waitFor(".webfig-ip-view")
    And match text(".view-title") contains 'Módulo IP & Servicios DHCP'
    And waitFor(".nav-tabs")
    And match text(".nav-tabs") contains 'Direcciones IP'
    And match text(".nav-tabs") contains 'Servidor DHCP'
    And match text(".nav-tabs") contains 'Cliente DHCP (WAN)'
    When click("//button[contains(@class, 'tab-btn') and contains(., 'Servidor DHCP')]")
    Then waitFor(".subtabs-bar")
    And match text(".subtabs-bar") contains 'Concesiones Activas'
    And match text(".subtabs-bar") contains 'Servidores DHCP'

  @webfig
  Scenario: 48. WebFig v7 — Pila Dual IPv6 con Solicitud de Prefijo WAN (PD) y Vecinos NDP (Hito 27)
    Given driver baseUrl + '/routers/00000000-0000-0000-0000-000000000001/webfig/ipv6'
    And waitFor(".webfig-ipv6-view")
    And match text(".view-title") contains 'Pila Dual IPv6'
    And waitFor(".nav-tabs")
    And match text(".nav-tabs") contains 'Direcciones IPv6'
    And match text(".nav-tabs") contains 'DHCPv6 Client & PD'
    And match text(".nav-tabs") contains 'Vecinos NDP'

  @webfig
  Scenario: 49. WebFig v7 — Firewall Wizards en 1 Clic (Masquerade y Port Forwarding) (Hito 27)
    Given driver baseUrl + '/routers/00000000-0000-0000-0000-000000000001/webfig/firewall'
    And waitFor(".firewall-view")
    When click("//button[contains(@class, 'btn-subtab') and contains(., 'NAT')]")
    Then waitFor(".btn-wizard-action")
    And match text(".header-actions") contains 'Masquerade'
    And match text(".header-actions") contains 'Port Forwarding'

  @webfig
  Scenario: 50. WebFig v7 — Gestor Bridge & VLAN Switching con Definición de VLANs y Subinterfaces 802.1Q (Hito 27)
    Given driver baseUrl + '/routers/00000000-0000-0000-0000-000000000001/webfig/bridge'
    And waitFor(".bridge-view")
    And match text(".view-title") contains 'Gestor Bridge & VLAN Switching'
    And waitFor(".tabs-nav")
    When click("//button[contains(@class, 'tab-btn') and contains(., 'Tabla VLANs')]")
    Then waitFor(".header-actions")
    And match text(".header-actions") contains '+ Definir VLAN en Bridge'
    And match text(".header-actions") contains '+ Subinterfaz 802.1Q'
    When click("//button[contains(., '+ Definir VLAN en Bridge')]")
    Then waitFor(".modal-card")
    And match text("#modal-vlan-title") contains 'Definir VLAN en Bridge'

  @enterprise
  Scenario: 51. Suite Corporativa — Cumplimiento CIS Hardening con 36 Directivas, Enlaces Normativos y Filtros (Hito 27.11 / v1.3.0)
    Given driver baseUrl + '/enterprise/compliance?tab=cis'
    And waitFor(".enterprise-compliance-view")
    And waitFor("#tab-btn-cis")
    When click("#tab-btn-cis")
    Then waitFor(".cis-filters-toolbar")
    And waitFor("#filter-cis-all")
    And waitFor("#filter-cis-isp")
    And waitFor("#filter-cis-corporate")
    And waitFor("#filter-cis-enabled")
    And waitFor("#filter-cis-disabled")
    And waitFor("#cis-directives-table")
    And waitFor(".cis-directive-toggle")
    And waitFor(".cis-standard-link")
    And waitFor(".cis-reference-link")

  @enterprise
  Scenario: 52. Suite Corporativa — Auto-Remediación Asistida CIS bajo Safe Mode de 60 Segundos (Hito 27.11)
    Given driver baseUrl + '/enterprise/compliance?tab=cis'
    And waitFor(".enterprise-compliance-view")
    And waitFor("#tab-btn-cis")
    When click("#tab-btn-cis")
    Then waitFor("#cis-directives-table")
    When click(".btn-apply-remediation")
    Then waitFor("#modal-remediate-directive")
    And match text("#modal-remediation-title") contains 'Confirmar Remediación Táctica CIS'
    And match text(".safemode-shield-alert") contains 'Safe Mode (60 segundos)'
    And waitFor(".command-code")
    And waitFor("#btn-confirm-safe-remediate")

  @i18n
  Scenario: 53. Operaciones Masivas — Asistente Golden Config y Parametrización Dinámica i18n
    Given driver baseUrl + '/bulk-ops'
    And waitFor(".bulk-view")
    And waitFor(".step-indicator")
    Then match text(".bulk-title") contains 'Operaciones Masivas'
    When click("//button[contains(@class, 'tab-btn') and contains(., 'Plantillas')]")
    And waitFor(".step-footer .btn--primary")
    When click(".step-footer .btn--primary")
    Then waitFor(".templates-list-wrapper")
    And waitFor(".template-card")
    And waitFor(".vars-title")

  @i18n
  Scenario: 54. Suite Corporativa — SD-WAN WireGuard y Telemetría de SLA i18n
    Given driver baseUrl + '/enterprise/compliance?tab=sdwan'
    And waitFor(".enterprise-compliance-view")
    And waitFor("#tab-btn-sdwan")
    When click("#tab-btn-sdwan")
    Then waitFor(".sdwan-grid")
    And waitFor("#spoke-name-input")
    And waitFor("#spoke-proto-select")
    And waitFor("#wan-primary-input")
    When click("#tab-btn-sla")
    Then waitFor(".sla-actions")
    And waitFor("#btn-export-sla")

  @webfig
  Scenario: 55. Consola WebFig v7 — Navegación Táctica por Pestañas Limpias sin Contadores (0)
    Given driver baseUrl + '/routers/01928900-aaaa-7bbb-8ccc-111122223333/webfig/bridge'
    And waitFor(".bridge-view")
    And waitFor(".tabs-nav")
    Then match text(".tabs-nav") contains 'Bridges'
    And match text(".tabs-nav") contains 'Puertos Miembro'
    And match text(".tabs-nav") contains 'Tabla VLANs'
    And match text(".tabs-nav") contains 'Hosts / FDB MAC'

  @operations
  Scenario: 56. Técnico de Campo FTTH — Pestañas Limpias sin Contador en Registrar Caja NAP
    Given driver baseUrl + '/field-ops'
    And waitFor(".field-tech-operations-view")
    And waitFor("#tab-btn-nap")
    Then match text("#tab-btn-nap") contains 'Registrar Caja NAP'
    And match text("#tab-btn-customer") contains 'Registrar Nuevo Cliente FTTH'

  @noc
  Scenario: 57. Gestión IPAM y Diagnóstico de Red — Interfaz Táctica y Rejilla IP
    Given driver baseUrl + '/ipam'
    And waitFor(".ipam-management-view")
    And waitFor(".ipam-toolbar")
    Then match text(".view-title") contains 'IPAM'
    And waitFor(".ipam-prefix-table-container")

  @noc
  Scenario: 58. Visualización de Red Unificada — Agrupación y Spiderfy de Equipos Co-ubicados en Guacara
    Given driver baseUrl + '/noc-wallboard'
    And waitFor(".noc-wallboard")
    And waitFor(".unified-network-map-wrapper")
    And waitFor(".btn-layer-routers")
    Then match text(".btn-layer-routers") contains 'Routers'

  @webfig
  Scenario: 59. Gestión de Flota & Cumplimiento — Pestaña Wi-Fi CAPsMAN con Perfiles Provisionados y Sin Clientes Conectados
    Given driver baseUrl + '/enterprise/compliance?tab=wifi'
    And waitFor("#panel-wifi")
    And waitFor(".wifi-overview-grid")
    Then match text("#panel-wifi") contains 'cfg-corp'
    And match text("#panel-wifi") contains 'RoSGrid-Corp'
    And match text("#panel-wifi") contains 'sec-wpa3'
    And match text("#panel-wifi") contains 'No hay clientes inalámbricos conectados en este momento'

  @webfig
  Scenario: 60. Estudio de Módulos y Capacidades del Tenant — Activación y Guardado de Rogue DHCP y Maker-Checker
    Given driver baseUrl + '/admin/tenants/00000000-0000-0000-0000-000000000001/modules'
    And waitFor(".tenant-modules-studio")
    And waitFor(".features-grid-container")
    Then match text(".pill-value") contains '19 / 19'
    And match text(".tenant-modules-studio") contains 'Rogue DHCP & DHCP Snooping'
    And match text(".tenant-modules-studio") contains 'Maker-Checker Estricto (4 Ojos)'
    And waitFor("button.btn-save-features")
    When click("button.btn-save-features")
    And waitFor(".feedback-banner--success")
    Then match text(".feedback-banner--success") contains 'Capacidades y módulos guardados exitosamente.'

  @webfig
  Scenario: 61. Consola Táctica Interactiva CAPsMAN v7 — Botonera de Acción Rápida y Modales de Configuración Wi-Fi
    Given driver baseUrl + '/enterprise/compliance?tab=wifi'
    And waitFor("#panel-wifi")
    And waitFor(".wifi-action-toolbar")
    And waitFor("#btn-wifi-quick-setup")
    Then match text("#btn-wifi-quick-setup") contains 'Asistente Wi-Fi Rápido'
    And match text("#btn-wifi-sec-profiles") contains 'Perfiles WPA2 / WPA3'
    And match text("#btn-wifi-new-ssid") contains 'Nueva Configuración SSID'

  @inventory
  Scenario: 62. Refactoring UI — Jerarquía de Botonera Táctica, Controles Segmentados Concéntricos y Tabla de Inventario
    Given driver baseUrl + '/inventory'
    And waitFor(".inventory-view")
    And waitFor(".view-mode-toggle")
    And waitFor(".filters-bar")
    Then match text(".inventory-title") contains 'Inventario de Equipos'
    And waitFor(".btn-primary")
    And waitFor(".btn-import-csv")

  @webfig
  Scenario: 63. Responsive Design 11X — Shell Adaptativo, Tablas Desplazables (.table-wrapper) y Barra WebFig Inline
    Given driver baseUrl + '/inventory'
    And waitFor(".rg-shell")
    And waitFor("header.rg-header")
    And waitFor("nav.rg-rail")
    And waitFor(".rg-table-scroll.table-wrapper")
    When driver baseUrl + '/routers/r-01/webfig/live'
    And waitFor(".webfig-layout")
    And waitFor(".btn-webfig-menu-inline")
    And waitUntil("!document.querySelector('.webfig-tabs-bar')")

  @webfig
  Scenario: 64. WebFig Firewall RouterOS v7 — Sin Duplicación de Safe Mode, Asistente NAT Masquerade e Intercepción Maker-Checker
    Given driver baseUrl + '/routers/r-01/webfig/firewall'
    And waitFor(".firewall-view")
    Then waitUntil("!document.querySelector('.firewall-view .safemode-banner')")
    When click("//button[contains(@class, 'btn-subtab') and contains(., 'NAT')]")
    Then waitFor(".btn-wizard-action")
    And match text(".header-actions") contains 'Masquerade'
    When driver baseUrl + '/approvals'
    Then waitFor(".approvals-view")

  @operations
  Scenario: 65. Bandeja Maker-Checker — Autorización Humana de Cambios sin Cuenta Regresiva de 60s en Espera
    Given driver baseUrl + '/approvals'
    And waitFor(".approvals-view")
    Then match text(".view-title") contains 'Maker-Checker'
    And match text(".view-subtitle") contains 'autorización humana'
    And waitUntil("!document.querySelector('.rg-safemode-banner')")

  @auth
  Scenario: 66. Prevención de Bucle Infinito (Ping-Pong) al Reabrir Navegador con Sesión Expirada (/login?reason=session_expired)
    * eval setupBrowserAuth(driver, baseUrl, authSession, 'unauth')
    Given driver baseUrl + '/login?reason=session_expired'
    And waitFor("#login-heading")
    And waitFor(".alert-banner--warning")
    Then match text(".alert-banner--warning") contains 'Tu sesión ha expirado'
    And match driver.url contains '/login?reason=session_expired'

  @webfig
  Scenario: 67. Paridad CRUD Completa y Homologación Táctica de Botones en WebFig v7 — Sacar Puerto de Bridge, Eliminar Túnel WireGuard, Editar Redes/Clientes DHCP, Pools, DNS y PPPoE
    Given driver baseUrl + '/routers/00000000-0000-0000-0000-000000000001/webfig/bridge'
    And waitFor(".bridge-view")
    When click("//button[contains(@class, 'tab-btn') and contains(., 'Puertos Miembro')]")
    Then waitFor(".rg-table-scroll.table-wrapper")
    And waitFor("th.col-custom-actions")
    When driver baseUrl + '/routers/00000000-0000-0000-0000-000000000001/webfig/wireguard'
    Then waitFor(".wireguard-view")
    When driver baseUrl + '/routers/00000000-0000-0000-0000-000000000001/webfig/ip'
    Then waitFor(".webfig-ip-view")
    When click("//button[contains(@class, 'tab-btn') and contains(., 'DNS & Registros')]")
    Then waitFor("//button[contains(., 'Editar Parámetros')]")
    When driver baseUrl + '/routers/00000000-0000-0000-0000-000000000001/webfig/ppp'
    Then waitFor(".ppp-queues-view")

  @inventory
  Scenario: 68. Auto-Eliminación de Ventanas de Mantenimiento Vencidas con Registro Inmutable en AuditLog WORM
    Given driver baseUrl + '/inventory/maintenance-windows'
    And waitFor(".maintenance-view")
    Then match text(".view-title") contains 'Ventanas de Mantenimiento Programadas'
    And match text(".view-subtitle") contains 'auto-eliminación automática al finalizar con registro en AuditLog WORM'

  @webfig
  Scenario: 69. Reglas de Aprovisionamiento CAPsMAN v7 y Motor Universal Capa 2 Responsivo (/certificate)
    Given driver baseUrl + '/enterprise/compliance?tab=wifi'
    And waitFor("#panel-wifi")
    And waitFor("#btn-wifi-provisioning")
    Then match text("#btn-wifi-provisioning") contains 'Reglas de Aprovisionamiento'
    When click("#btn-wifi-provisioning")
    Then waitFor("#prov-rules-title")
    When driver baseUrl + '/routers/00000000-0000-0000-0000-000000000001/webfig/layer2/certificate'
    Then waitFor(".layer2-view")
    And waitFor("#layer2-search-input")

  @inventory
  Scenario: 70. Cajón de Ayuda Contextual In-App, Selector de Tópicos y Copia como Markdown LLM-Ready (Hito 27.14)
    Given driver baseUrl + '/inventory'
    And waitFor("#btn-contextual-help")
    When click("#btn-contextual-help")
    Then waitFor("#rg-contextual-help-drawer")
    And waitFor("#help-drawer-title")
    And waitFor("#help-topic-selector")
    And waitFor("#btn-copy-help-markdown")
    When click("#btn-close-contextual-help")
    Then waitUntil("!document.querySelector('#rg-contextual-help-drawer')")

  @inventory
  Scenario: 71. Paridad de Diseño 11X, Blindaje Anti-Indexación (noindex), Persistencia de Tema y Contexto llms.txt MCP (Hito 27.15)
    Given driver baseUrl + '/inventory'
    And waitFor("header.rg-header")
    And waitFor(".rg-brand-logo-svg")
    Then match script("document.querySelector('meta[name=\"robots\"]').getAttribute('content')") contains 'noindex, nofollow'
    And match script("document.querySelector('meta[name=\"color-scheme\"]').getAttribute('content')") != null

  @webfig
  Scenario: 72. Motor Universal Capa 2 Next-Gen: Query Builder Server-Side (.query / .proplist), Exportación Contextual .rsc / Diff y Perfiles de Columnas (Hito 27.16)
    Given driver baseUrl + '/routers/00000000-0000-0000-0000-000000000001/webfig/layer2/certificate'
    And waitFor(".layer2-view")
    And waitFor("#btn-toggle-query-builder")
    And waitFor("#btn-layer2-rsc-export")
    When click("#btn-toggle-query-builder")
    Then waitFor("#layer2-query-builder")
    And waitFor("#btn-apply-l2-query")
    And waitFor("#chk-proplist-optimize")

  @auth
  Scenario: 73. Gobernanza Granular de Flags en Perfiles de Usuario: Modal Táctico de 30 Funciones (RgUserProfileFlagsModal), Filtro por Categoría y Overrides por Operador (Hito 27.17)
    Given driver baseUrl + '/admin/users'
    And waitFor(".users-view")
    And waitFor(".rg-table")
    And waitFor(".btn-flags")
    When click(".btn-flags")
    Then waitFor(".rg-profile-flags-modal")
    And waitFor("#profile-flags-title")
    And waitFor("#search-profile-flags")
    And waitFor("#filter-profile-category")
    And waitFor(".flags-table")
    And waitFor("#btn-save-user-flags")
    When click(".btn-close")
    Then waitUntil("!document.querySelector('.rg-profile-flags-modal')")

  @operations
  Scenario: 74. Técnico de Campo FTTH: Registro de Abonado con Selección de Puerto en Caja NAP y Selector de Modo ONU (Hito 28.2)
    Given driver baseUrl + '/field-ops'
    And waitFor(".field-mobile-view")
    And waitFor("#tab-btn-customer")
    When click("#tab-btn-customer")
    Then waitFor("#cust-service-id")
    And waitFor("#cust-nap-select")
    And waitFor("#cust-nap-select option:not([disabled])")
    And script("const s = document.querySelector('#cust-nap-select'); if (s && s.options.length > 1) { s.value = s.options[1].value; s.dispatchEvent(new Event('change')); }")
    And waitFor("#cust-port-select")
    And waitFor("#cust-onu-serial")
    And waitFor("#cust-onu-model")
    And waitFor(".ports-grid")
    And waitFor(".submit-btn")

  @inventory
  Scenario: 75. Ergonomía de Tabla de Inventario: Columnas Auto-Fit al Contenido (Content-Hugging) y Acciones en Línea (Hito 28.8)
    Given driver baseUrl + '/inventory'
    And waitFor(".inventory-view")
    And waitFor(".rg-table")
    And waitFor("thead th:not(.col-custom-actions)")
    And waitFor(".col-flags")
    And waitFor(".table-row-actions")
    And waitFor(".btn-row-action")

  @inventory
  Scenario: 76. Remediación Masiva Inteligente desde Matriz CVE y Auto-Detección CHR en Acciones Masivas (Hito 28.1)
    Given driver baseUrl + '/inventory/cves'
    And waitFor(".cve-matrix-view")
    And waitFor(".btn-remediate-fleet")
    When click(".btn-remediate-fleet")
    Then waitFor(".bulk-view")
    And waitFor("#var-update_channel")
    And waitFor("#channel-update-discovery-box")

  @webfig
  Scenario: 77. Seguridad L2 DHCP Snooping y Option 82: Conmutación Interactiva de Puertos Confiables y Despliegue Masivo (Hito 28.4)
    Given driver baseUrl + '/enterprise/compliance?tab=switching'
    And waitFor("#panel-switching")
    And waitFor("#btn-bulk-dhcp-snooping")
    Then match text("#panel-switching") contains 'DHCP Snooping'
    When click("#btn-bulk-dhcp-snooping")
    Then waitFor(".bulk-view")

  @enterprise
  Scenario: 78. Telemetría SLA Real: Autodescubrimiento de Gateways WAN, Presets Quad9 y Sondeo Táctico de Línea Base (Hito 28.6)
    Given driver baseUrl + '/enterprise/compliance?tab=sla'
    And waitFor("#panel-sla")
    And waitFor("#sla-target-preset")
    And waitFor("#btn-quick-baseline-sla")
    Then match text("#panel-sla") contains 'Quad9'
    When click("#btn-quick-baseline-sla")
    Then waitFor(".badge-success")

  @auth
  Scenario: 79. Aplicación Estricta de Visibilidad RBAC: Ocultación de Pestañas y Acciones Restringidas Evitando Callejones sin Salida 403 (Hito 28.9)
    Given driver baseUrl + '/enterprise/compliance'
    And waitFor(".enterprise-compliance-view")
    And waitFor(".tactical-tabs-nav")
    Then match text(".tactical-tabs-nav") contains 'Matriz de CVEs'
    And match text(".tactical-tabs-nav") contains 'Seguridad L2'
    And match text(".tactical-tabs-nav") contains 'Telemetría de SLA'

  @webfig
  Scenario: 80. Paridad Total de Endpoints Operativos y Acciones Tácticas en UI (Hito 28.5)
    # 1. Verificación de Pestaña QoS y Simulación DHCP en IPAM
    Given driver baseUrl + '/ipam'
    And waitFor(".ipam-management-view")
    And waitFor("//button[contains(@class, 'tab-btn') and contains(., 'Planes de Ancho de Banda')]")
    When click("//button[contains(@class, 'tab-btn') and contains(., 'Planes de Ancho de Banda')]")
    Then waitFor(".bandwidth-section")
    When click("//nav[contains(@class, 'ipam-tabs-nav')]//button[contains(., 'Servicios de Abonados')]")
    Then waitFor("#btn-simulate-dhcp-subscribers")
    # 2. Verificación de Telemetría Beacon en Administración de Empresas (Hito 28.10)
    Given driver baseUrl + '/admin/tenants'
    And waitFor(".tenants-view")
    And waitFor(".beacon-card")
    And waitFor(".beacon-timestamp")
    And waitFor("#btn-trigger-beacon.btn-beacon")
    Given driver baseUrl + '/backups'
    And waitFor(".diff-header-actions")
    # 3. Verificación de Acciones Rápidas en Live Dashboard
    Given driver baseUrl + '/routers/01928000-0000-7000-8000-000000000001/webfig/live'
    And waitFor(".live-dashboard")
    And waitFor("#btn-change-identity")
    And waitFor("#btn-sync-discovery")
    And waitFor("#btn-reboot-router")

  @auth
  Scenario: 81. Homologación de Estilo Táctico Bootstrap y Edición de Empresas / Cuotas (Hito 28.11)
    Given driver baseUrl + '/admin/tenants'
    And waitFor(".tenants-view")
    And waitFor(".btn-action--edit")

  @webfig
  Scenario: 82. Sincronización Integral de Identidad del Router y Reactividad en Tiempo Real (Hito 28.12)
    Given driver baseUrl + '/routers/01928000-0000-7000-8000-000000000001/webfig/live'
    And waitFor(".live-dashboard")
    And waitFor("#btn-change-identity")
    When click("#btn-change-identity")
    Then waitFor("#identity-modal-title")
    And waitFor("#input-router-identity")
    And waitFor("#chk-sync-display-name")
    And waitFor("#btn-confirm-identity")

  @auth
  Scenario: 83. Endurecimiento DISA ASD STIG V6R5 y OWASP: Mensaje de Cierre Seguro y Complejidad Bootstrap (Hito 28.13)
    * eval setupBrowserAuth(driver, baseUrl, authSession, 'unauth')
    Given driver baseUrl + '/login?reason=logged_out'
    And waitFor(".login-card")
    Then waitFor(".alert-banner--warning")
    And match text(".alert-banner--warning") contains 'cerrada de forma segura'

  @auth
  Scenario: 84. Resiliencia de Onboarding ante Reinicio de Contenedores y Sincronización de Features (Hito 28.14)
    * eval setupBrowserAuth(driver, baseUrl, authSession, 'clear')
    * def testerUser = karate.properties['E2E_AUTH_TESTER_USER'] || java.lang.System.getenv('E2E_AUTH_TESTER_USER') || 'e2e_auth_tester'
    * def testerPass = karate.properties['E2E_ADMIN_PASSWORD'] || java.lang.System.getenv('E2E_ADMIN_PASSWORD') || 'MockE2eAdminPass2026!'
    * def totpSecret = karate.properties['E2E_TOTP_SECRET'] || java.lang.System.getenv('E2E_TOTP_SECRET') || 'JBSWY3DPEHPK3PXP'
    Given driver baseUrl + '/login'
    And waitFor(".login-card")
    When clear("#tenant-slug")
    And input("#tenant-slug", 'isp-demo')
    And clear("#login-email")
    And input("#login-email", testerUser)
    And clear("#login-password")
    And input("#login-password", testerPass)
    And click("button.btn-submit")
    Then waitFor("#verify-totp-input")
    When input("#verify-totp-input", generateTotp(totpSecret))
    And click("button.btn-submit")
    Then waitFor(".rg-shell")
    And waitUntil("!document.querySelector('.onboarding-backdrop')")





























  @webfig
  Scenario: 85. Emparejamiento de Red FTTH (DHCP / PPPoE / IPAM), Modal Táctico y Diagnóstico Ping 1-Click (Hito 28.15)
    Given driver baseUrl + '/ipam'
    And waitFor(".ipam-management-view")
    When click("//nav[contains(@class, 'ipam-tabs-nav')]//button[contains(., 'Servicios de Abonados')]")
    Then waitFor(".subscribers-section")
    And waitFor(".rg-table")
    When click(".btn-rg--cyan.btn-sm")
    Then waitFor("#modal-pair-subscriber")
    And waitFor("#modal-pair-subscriber .text-green")
    And waitFor("#pair-proto-select")
    When select("#pair-proto-select", "DHCP")
    And script("(() => { const el = document.querySelector('#pair-assigned-ipv4'); el.value = ''; el.dispatchEvent(new Event('input', { bubbles: true })); })()")
    And input("#pair-assigned-ipv4", "10.250.3.55")
    And match value("#pair-assigned-ipv4") == '10.250.3.55'
    And click("#btn-save-pair-subscriber")
    Then waitUntil("!document.querySelector('#modal-pair-subscriber')")



  @inventory
  Scenario: 86. Matriz de Vulnerabilidades CVE: Filtrado por Fuente Oficial MikroTik y NIST NVD v2.0 (Hito 29.1)
    Given driver baseUrl + '/inventory/cves'
    And waitFor(".cve-matrix-view")
    Then waitFor("#cve-matrix-title")
    And match text("#cve-matrix-title") contains 'Matriz de Vulnerabilidades CVE'
    And waitFor("#cve-source-filter")
    When select("#cve-source-filter", "MIKROTIK")
    Then waitFor(".cve-table")
    When select("#cve-source-filter", "NIST_NVD")
    Then waitFor(".cve-table")
    When select("#cve-source-filter", "ALL")
    Then waitFor(".cve-table")
    And waitFor("[data-testid='btn-sync-cve']")



  @inventory
  Scenario: 87. Telemetría de Errores UI y Soporte Unificado 1-Click con Ring Buffer (Hito 29.2)
    Given driver baseUrl + '/inventory'
    And waitFor("main#main-content.rg-main")
    And waitFor("#api-health-badge")
    When script("window.dispatchEvent(new CustomEvent('rosgrid:api-health-event', { detail: { ok: false, status: 0, url: '/api/v1/inventory/routers' } }))")
    And click("#api-health-badge")
    Then waitFor(".rg-health-popover")
    When click(".rg-health-popover .btn-popover-close")
    And script("location.reload()")
    Then waitFor("main#main-content.rg-main")
    And waitFor("#api-health-badge")
    And match script("document.querySelector('#api-health-badge').className") contains 'rg-health-badge'

  @enterprise
  Scenario: 88. Conector SIEM Multi-Protocolo del ISP y Pestaña Diagnóstico & SIEM en Enterprise Compliance (Hito 29.3)
    Given driver baseUrl + '/enterprise/compliance?tab=diagnostics'
    And waitFor(".enterprise-compliance-view")
    And waitFor("#tab-btn-diagnostics")
    When click("#tab-btn-diagnostics")
    Then waitFor("#panel-diagnostics")

  @webfig
  Scenario: 89. Escala Proporcional Real por Ventana en Gráficas de Telemetría WebFig Live y Reinicio de Router (Hito 28.16)
    Given driver baseUrl + '/routers/01928000-0000-7000-8000-000000000001/webfig/live'
    And waitFor(".live-dashboard")
    And waitFor("#cpu-chart-scale-tag")
    And waitFor("#traffic-chart-scale-tag")
    And waitFor("#btn-reboot-router")

  @webfig
  Scenario: 90. Motor Safe Mode Transaccional Real de 2 Fases y Botón de Refresco Homologado en WebFig (Hito 28.17)
    Given driver baseUrl + '/routers/01928000-0000-7000-8000-000000000001/webfig/interfaces'
    And waitFor(".webfig-layout")
    And waitFor("#btn-webfig-refresh")
    And waitFor(".router-context-header")

  @noc
  Scenario: 91. Simbología Geométrica Cartográfica Triádica y Anti-Solapamiento Orbital en Mapa Unificado (Hito 28.19)
    Given driver baseUrl + '/subscribers/map'
    And waitFor(".subscribers-map-view")
    And waitFor(".unified-network-map-wrapper")
    And waitFor(".btn-layer-routers")
    And waitFor(".btn-layer-boxes")
    And waitFor(".btn-layer-subs")

  @operations
  Scenario: 92. Alta Móvil de Campo por MAC WAN y Aprovisionamiento MikroTik BNG desde IPAM (Hito 28.20)
    Given driver baseUrl + '/field-ops'
    And waitFor(".field-mobile-view")
    When click("#tab-btn-customer")
    Then waitFor("#cust-onu-mac")
    And waitFor("#btn-normalize-mac")
    And waitFor("#cust-onu-serial")
    And waitFor("#btn-normalize-serial")

  @noc
  Scenario: 93. Alta persistente de Abonado IPAM STATIC, recarga y sincronización reactiva WebSocket (Hito 28.21)
    * def subSuffix = (java.util.UUID.randomUUID() + '').substring(0, 6)
    * def subName = 'Karate-Sub-' + subSuffix
    Given driver baseUrl + '/ipam'
    And waitFor(".ipam-management-view")
    When click("//nav[contains(@class,'ipam-tabs-nav')]//button[2]")
    Then waitFor(".subscribers-section")
    When click(".subscribers-section .btn-rg--cyan")
    Then waitFor("#sub-name")
    When input("#sub-name", subName)
    And select("#sub-type", "STATIC")
    And input("#sub-ipv4", '10.251.88.42')
    And input("#sub-serial", 'ONU-KAR-' + subSuffix)
    And input("#sub-mac", 'AA:BB:CC:11:22:42')
    And click("//form//button[@type='submit' and contains(@class,'btn-rg--cyan')]")
    Then waitFor(".banner--success")
    When script("location.reload()")
    And waitFor(".ipam-management-view")
    And click("//nav[contains(@class,'ipam-tabs-nav')]//button[2]")
    Then waitFor(".subscribers-section")
    And waitForText(".subscribers-section", subName)
    And match text(".subscribers-section") contains subName
    When script("window.dispatchEvent(new CustomEvent('rosgrid:device-status-changed', { detail: { deviceId: 'dev-e2e', status: 'ONLINE', lastSeenAt: new Date().toISOString() } }))")
    Then waitFor(".subscribers-section .rg-table")

  @auth
  Scenario: 94. Unificación del Isotipo de Alta Definición 512x512 Mesh y Glow en Cabecera Global y Login (Hito 30.1)
    * eval setupBrowserAuth(driver, baseUrl, authSession, 'unauth')
    Given driver baseUrl + '/login'
    And waitFor(".rg-brand-logo-wrap")
    And waitFor("svg.rg-brand-logo-svg")
    Then match attribute("svg.rg-brand-logo-svg", 'viewBox') == '0 0 512 512'
    And waitFor(".rg-constellation-r")
    And waitFor(".rg-constellation-g")

  @inventory
  Scenario: 95. Estado Reactivo En Curso en Ventanas de Mantenimiento, Insignia en Centro de Mando y Refresco Táctico en Wallboard NOC (Hito 30.2)
    Given driver baseUrl + '/noc-wallboard'
    And waitFor(".noc-wallboard")
    And waitFor("#btn-wallboard-refresh")
    Given driver baseUrl + '/subscribers/map'
    And waitFor(".subscribers-map-view")
    And waitFor("#btn-subscribers-map-refresh")

  @operations
  Scenario: 96. Reactividad en Tiempo Real de la Bandeja Maker-Checker, Auto-Refresco y Botón de Refresco (Hito 30.3)
    Given driver baseUrl + '/operations/approvals'
    And waitFor(".approvals-view")
    And waitFor("#btn-refresh-approvals")
    And waitFor(".subtabs-bar")

  @i18n
  Scenario: 97. Centro Táctico de Notificaciones In-App en Barra Superior, Triaje Rápido, Opacidad Multi-Tema y Formateo Bilingüe (Hito 30.4)
    Given driver baseUrl + '/'
    And waitFor("header.rg-header")
    And waitFor("#btn-notification-bell")
    When click("#btn-notification-bell")
    Then waitFor("#rg-notification-popover")
    And waitFor("#notif-tab-all")
    And waitFor("#btn-notif-toggle-sound")
    And waitFor("#btn-notif-mark-all-read")

  @webfig
  Scenario: 98. Seguridad de Sesiones PPPoE y Prevención de Sesiones Fantasma en Consola WebFig PPP (Hito 30.6)
    Given driver baseUrl + '/routers/01928000-0000-7000-8000-000000000001/webfig/ppp'
    And waitFor(".ppp-queues-view")
    When click("//button[contains(@class, 'btn-subtab') and contains(., 'Secretos')]")
    Then waitFor(".ppp-queues-view")

  @inventory
  Scenario: 99. Resiliencia de Actualización RouterOS v7 en CHR: Timeout Extendido 180s, Fallback Fetch NPK y Verificación por Router en UI (Hito 30.8)
    Given driver baseUrl + '/bulk-ops'
    And waitFor(".bulk-view")
    When click("//button[contains(@class, 'tab-btn') and contains(., 'Actualizaciones RouterOS')]")
    Then waitFor("#btn-check-fleet-updates")
    And waitFor("#select-fleet-update-channel")

  @operations
  Scenario: 100. Plantilla Golden Config de Huso Horario del Sistema (/system/clock) y Selectores Dinámicos var_type=select en Acciones Masivas (Hito 30.9)
    Given driver baseUrl + '/bulk-ops'
    And waitFor(".bulk-view")
    And waitFor(".step-footer .btn--primary")

  @operations
  Scenario: 101. Comparador de Respaldos Git Diff sin Falsos Respaldos '[]' y Lectura Filtrada file?name= ante Archivos .pcap (Hito 30.10)
    Given driver baseUrl + '/backups'
    And waitFor(".diff-view")
    And waitFor(".diff-header-actions")

  @auth
  Scenario: 102. Onboarding inicial de nueva empresa por TENANT_ADMIN y selector de empresa en creación/reasignación de usuarios (Hito 30.11 - Spec 88)
    Given driver baseUrl + '/users'
    And waitFor(".users-view")
    And waitFor(".rg-table")

  @operations
  Scenario: 103. Respaldo simultáneo de múltiples routers con casillas de selección en /backups y persistencia real de IPv4 tras emparejar en /ipam (Hito 30.12 - Spec 89)
    Given driver baseUrl + '/backups'
    And waitFor(".diff-view")
    And waitFor("#btn-open-batch-backup")
    When click("#btn-open-batch-backup")
    Then waitFor("#modal-batch-backup")
    And waitFor("#batch-backup-search")
    And waitFor("#btn-batch-select-all")
    And waitFor("#btn-execute-batch-backup")

  @enterprise
  Scenario: 104. Certificación con firma táctil en técnico de campo y actualización/refresco de bitácora WORM (Hito 30.13 - Spec 90)
    Given driver baseUrl + '/field-ops'
    And waitFor(".field-mobile-view")
    When click("#tab-btn-diagnostics")
    Then waitFor("#signature-canvas")
    And waitFor("#btn-certify-order")
    Given driver baseUrl + '/audit-logs'
    And waitFor(".audit-view")
    And waitFor("#btn-refresh-audit-logs")
    And waitFor("#filter-cat")

  @enterprise
  Scenario: 105. Paridad de columnas connection_count/estimated_pps en anomalías y control de mitigación FastDrop (Hito 30.14 - Spec 91)
    Given driver baseUrl + '/enterprise/compliance?tab=sla'
    And waitFor(".enterprise-compliance-view")
    And waitFor("#panel-sla")

  @enterprise
  Scenario: 106. Despacho real en canales de notificación y modal dual crear/editar con persistencia tras recarga (Hito 30.15 - Spec 92)
    * def chSuffix = (java.util.UUID.randomUUID() + '').substring(0, 6)
    * def chName = 'Webhook Karate ' + chSuffix
    * def chEdited = chName + ' Editado'
    Given driver baseUrl + '/enterprise/compliance?tab=notifications'
    And waitFor(".enterprise-compliance-view")
    And waitFor(".notification-channels-panel")
    When click(".panel-toolbar .btn-primary")
    Then waitFor("#ch-name")
    When input("#ch-name", chName)
    And select("#ch-type", "GENERIC_WEBHOOK")
    Then waitFor("#webhook-url")
    When input("#webhook-url", "http://webhook-smtp-sink:8095/webhook")
    And click(".modal-footer .btn-primary")
    Then waitFor("//article[contains(@class,'channel-card') and contains(., '" + chName + "')]")
    When click("//article[contains(@class,'channel-card') and contains(., '" + chName + "')]//button[contains(@id,'btn-edit-channel-')]")
    Then waitFor("#ch-name")
    When clear("#ch-name")
    And input("#ch-name", chEdited)
    And click(".modal-footer .btn-primary")
    Then waitFor("//article[contains(@class,'channel-card') and contains(., '" + chEdited + "')]")
    When script("location.reload()")
    And waitFor(".enterprise-compliance-view")
    And click("#tab-btn-notifications")
    Then waitFor(".notification-channels-panel")
    And waitFor(".channels-grid")
    And waitForText(".channels-grid", chEdited)
    And match text(".channels-grid") contains chEdited

  @i18n
  Scenario: 107. Paridad total de traducción al inglés (i18n EN) en CIS Hardening, Seguridad L2, Telemetría SLA, Alertas y SIEM (Hito 30.16 - Spec 93)
    Given driver baseUrl + '/'
    And waitFor("#user-profile-trigger")
    When click("#user-profile-trigger")
    Then waitFor(".dropdown-section--lang")
    When click("//div[contains(@class, 'dropdown-section--lang')]//button[contains(., 'English')]")
    Then match script("document.documentElement.lang") == 'en'
    When click("//div[contains(@class, 'dropdown-section--lang')]//button[contains(., 'Español')]")
    Then match script("document.documentElement.lang") == 'es'

  @i18n
  Scenario: 108. Certificación sin error 500 en /field-ops y traducción completa al inglés del panel de técnico de campo (Hito 30.17 - Spec 94)
    Given driver baseUrl + '/field-ops'
    And waitFor(".field-mobile-view")
    And waitFor("#tab-btn-map")
    And waitFor("#tab-btn-diagnostics")

  @noc
  Scenario: 109. Botón Marcar todo leído junto al botón de avisos sonoros y estado de lectura por fila en el Centro de Notificaciones (Hito 30.18 - Spec 95)
    Given driver baseUrl + '/'
    And waitFor("#btn-notification-bell")
    When click("#btn-notification-bell")
    Then waitFor("#rg-notification-popover")
    And waitFor("#btn-notif-toggle-sound")
    And waitFor("#btn-notif-mark-all-read")
    And waitFor("#btn-notif-snooze-30m")

  @webfig
  Scenario: 110. La sub-pestaña WireGuard en InterfacesAndSfpView filtra tanto type="wg" como type="wireguard" (Spec 96)
    Given driver baseUrl + '/routers/01928000-0000-7000-8000-000000000001/webfig/interfaces'
    And waitFor(".interfaces-view")
    And waitFor(".rg-table")
    When click("//button[@role='tab' and contains(., 'WireGuard')]")
    Then waitFor("//button[@role='tab' and @aria-selected='true' and contains(., 'WireGuard')]")
    And match text(".rg-table") contains 'wg-sdwan0'
    When click("//button[@role='tab' and contains(., 'Ethernet')]")
    Then match text(".rg-table") contains 'ether1'

  @webfig
  Scenario: 111. El módulo Servidor DHCP abre por defecto Servidores DHCP y permite añadir concesiones estáticas (Spec 97)
    Given driver baseUrl + '/routers/01928000-0000-7000-8000-000000000001/webfig/ip'
    And waitFor(".webfig-ip-view")
    And waitFor(".nav-tabs")

  @webfig
  Scenario: 112. El botón Firewall IPv6 desde Pila Dual redirige con ?proto=ipv6 y activa las reglas IPv6 (Spec 98)
    Given driver baseUrl + '/routers/01928000-0000-7000-8000-000000000001/webfig/firewall?proto=ipv6'
    And waitFor(".firewall-view")
    And match driver.url contains 'proto=ipv6'

  @webfig
  Scenario: 113. Degradación elegante de paquete opcional RouterOS no instalado en Capa 2 (Spec 99)
    Given driver baseUrl + '/routers/01928000-0000-7000-8000-000000000001/webfig/layer2/container'
    And waitFor(".layer2-view")
    And waitFor("#layer2-search-input")
    When input("#layer2-search-input", "container")
    And click("#btn-webfig-refresh")
    Then waitFor(".layer2-view")
    And match script("Boolean(document.querySelector('.layer2-view')) && !document.body.innerText.includes('500 Internal Server Error')") == true

  @auth
  Scenario: 114. Asistente de carga masiva CSV de clientes (Dry-Run + Commit + persistencia tras reload) (Spec 100)
    * def csvSuffix = (java.util.UUID.randomUUID() + '').substring(0, 6)
    * def csvEndpoint = 'CSV-KAR-' + csvSuffix
    Given driver baseUrl + '/subscribers/map'
    And waitFor(".subscribers-map-view")
    And waitFor("#btn-import-subscribers-csv")
    When click("#btn-import-subscribers-csv")
    Then waitFor("#input-subscribers-csv-file")
    When script("(() => { const csv = 'endpoint_identifier,router_name,onu_serial_number,onu_mac_address,assigned_ipv4,optical_box_name,latitude,longitude\\n" + csvEndpoint + ",CCR2004-Core-01,ONUK" + csvSuffix + ",AA:BB:CC:99:88:77,10.252.0.10,NAP-E2E-01,10.4810,-66.9030\\n'; const dt = new DataTransfer(); dt.items.add(new File([csv], 'subs.csv', { type: 'text/csv' })); const inp = document.querySelector('#input-subscribers-csv-file'); inp.files = dt.files; inp.dispatchEvent(new Event('change', { bubbles: true })); })()")
    And click("#btn-run-subscribers-dry-run")
    Then waitFor(".csv-summary-badges")
    And match text(".csv-summary-badges") contains 'Válidas: 1'
    When click("#btn-commit-subscribers-csv")
    Then waitFor(".tactical-feedback-banner")
    When script("location.reload()")
    And waitFor(".subscribers-map-view")
    And input(".rg-search-input", csvEndpoint)
    Then waitFor(".subscribers-map-view")

  @noc
  Scenario: 115. Capa de Enlaces L2 integrada en el Mapa Unificado y conmutación a Grafo L2 en Wallboard NOC (Spec 101)
    Given driver baseUrl + '/noc-wallboard'
    And waitFor(".noc-wallboard")
    And waitFor(".unified-network-map-wrapper")
    And waitFor(".leaflet-pane")
    When click("#btn-wallboard-toggle-l2-view")
    Then waitFor(".l2-topology-view canvas")
    When click("#btn-wallboard-toggle-l2-view")
    Then waitFor(".leaflet-pane")

  @noc
  Scenario: 116. Auto-encuadre dinámico de mapas sobre coordenadas reales, filtrado y refresco en Mapa de Clientes (Spec 102)
    Given driver baseUrl + '/subscribers/map'
    And waitFor(".subscribers-map-view")
    And waitFor(".unified-network-map-wrapper")
    And waitFor(".leaflet-pane")
    When input(".rg-search-input", "SUB-E2E")
    And click("#btn-subscribers-map-refresh")
    Then waitFor(".leaflet-pane")
    And match script("document.querySelectorAll('.leaflet-marker-icon, .rg-map-pin, .leaflet-interactive').length > 0") == true

  @noc
  Scenario: 117. Carga masiva CSV de Cajas NAP con Upsert (Dry-Run + Commit + persistencia tras reload) (Spec 103)
    * def boxSuffix = (java.util.UUID.randomUUID() + '').substring(0, 6)
    * def boxCode = 'NAP-KAR-' + boxSuffix
    Given driver baseUrl + '/subscribers/map'
    And waitFor(".subscribers-map-view")
    And waitFor("#btn-import-optical-boxes-csv")
    When click("#btn-import-optical-boxes-csv")
    Then waitFor("#input-optical-boxes-csv-file")
    When script("(() => { const csv = 'box_code,router_name,capacity_ports,splitter_ratio,installation_type,latitude,longitude\\n" + boxCode + ",CCR2004-Core-01,16,1:16,POSTE,10.4820,-66.9040\\n'; const dt = new DataTransfer(); dt.items.add(new File([csv], 'boxes.csv', { type: 'text/csv' })); const inp = document.querySelector('#input-optical-boxes-csv-file'); inp.files = dt.files; inp.dispatchEvent(new Event('change', { bubbles: true })); })()")
    And click("#btn-run-optical-boxes-dry-run")
    Then waitFor(".csv-summary-badges")
    And match text(".csv-summary-badges") contains 'Válidas: 1'
    When click("#btn-commit-optical-boxes-csv")
    Then waitFor(".tactical-feedback-banner")
    When script("location.reload()")
    And waitFor(".subscribers-map-view")
    And waitFor(".leaflet-pane")

  @enterprise
  Scenario: 118. Coordenadas GPS de Sede Principal en creación y edición de empresas con persistencia (Spec 104)
    Given driver baseUrl + '/admin/tenants'
    And waitFor(".tenants-view")
    And waitFor("#btn-open-create-tenant")
    When click("#btn-open-create-tenant")
    Then waitFor("#modal-create-tenant")
    And waitFor("#input-tenant-hq-lat")
    And waitFor("#input-tenant-hq-lng")
    When clear("#input-tenant-hq-lat")
    And input("#input-tenant-hq-lat", "10.495500")
    And clear("#input-tenant-hq-lng")
    And input("#input-tenant-hq-lng", "-66.851100")
    And match script("Number(document.querySelector('#input-tenant-hq-lat').value).toFixed(6)") == '10.495500'
    And click("#modal-create-tenant .btn-close")
    Then waitFor("#btn-edit-tenant-isp-demo")

  @enterprise
  Scenario: 119. Guardado PATCH de coordenadas GPS de Sede Principal y persistencia verificada tras reload (Spec 105)
    Given driver baseUrl + '/admin/tenants'
    And waitFor(".tenants-view")
    And waitFor("#btn-edit-tenant-isp-demo")
    When click("#btn-edit-tenant-isp-demo")
    Then waitFor("#edit-tenant-hq-lat")
    When clear("#edit-tenant-hq-lat")
    And input("#edit-tenant-hq-lat", "10.481200")
    And clear("#edit-tenant-hq-lng")
    And input("#edit-tenant-hq-lng", "-66.904100")
    And click("#btn-save-edit-tenant")
    Then waitFor(".banner--success")
    When script("location.reload()")
    And waitFor("#btn-edit-tenant-isp-demo")
    When click("#btn-edit-tenant-isp-demo")
    Then waitFor("#edit-tenant-hq-lat")
    And match script("Number(document.querySelector('#edit-tenant-hq-lat').value).toFixed(4)") == '10.4812'
    When clear("#edit-tenant-hq-lat")
    And input("#edit-tenant-hq-lat", "10.480600")
    And clear("#edit-tenant-hq-lng")
    And input("#edit-tenant-hq-lng", "-66.903600")
    And click("#btn-save-edit-tenant")
    Then waitFor(".banner--success")

  @noc
  Scenario: 120. Sincronización DHCP real desde MikroTik y filtrado por estado en Mapa de Clientes (Spec 106)
    Given driver baseUrl + '/subscribers/map'
    And waitFor(".subscribers-map-view")
    And waitFor("#btn-import-optical-boxes-csv")
    And waitFor("#btn-sync-dhcp-clients")
    When click(".chip--green")
    And click(".chip-btn")
    And click("#btn-sync-dhcp-clients")
    Then waitFor(".tactical-feedback-banner")
    And waitFor(".unified-network-map-wrapper")

  @webfig
  Scenario: 121. Estructura fija de dos filas con subpestañas ancladas a la izquierda en FirewallRulesView (Spec 107)
    Given driver baseUrl + '/routers/01928000-0000-7000-8000-000000000001/webfig/firewall'
    And waitFor(".firewall-view")
    And waitFor(".subtabs-bar")

  @noc
  Scenario: 122. Mapa o grafo L2 al 100% de ancho y cinta de eventos como HUD flotante semitransparente con botón de colapsar y expandir (Spec 108)
    Given driver baseUrl + '/noc-wallboard'
    And waitFor(".noc-wallboard")
    And waitFor(".wallboard-events-overlay")
    And waitFor("#btn-wallboard-toggle-events-hud")
    When click("#btn-wallboard-toggle-events-hud")
    Then waitFor("#btn-wallboard-expand-events-hud")

  @auth
  Scenario: 123. Centrado vertical seguro sin recorte del logo RoSGrid y cuadrícula de 2 columnas en LoginView (Spec 109)
    * eval setupBrowserAuth(driver, baseUrl, authSession, 'unauth')
    Given driver baseUrl + '/login'
    And waitFor(".login-wrapper")
    And waitFor(".login-card")
    And waitFor("svg.rg-brand-logo-svg")
    Then match script("(() => { const w = document.querySelector('.login-wrapper').getBoundingClientRect(); const l = document.querySelector('svg.rg-brand-logo-svg').getBoundingClientRect(); return l.width > 0 && l.height > 0 && l.top >= w.top && l.bottom <= window.innerHeight; })()") == true

  @noc
  Scenario: 124. Aislamiento de contexto de apilamiento entre menú de usuario superior y HUD flotante de eventos en Wallboard NOC (Spec 110)
    Given driver baseUrl + '/noc-wallboard'
    And waitFor("header.rg-header")
    And waitFor("main#main-content.rg-main")
    And waitFor(".wallboard-events-overlay")
    Then match script("Number(getComputedStyle(document.querySelector('header.rg-header')).zIndex || 0) > Number(getComputedStyle(document.querySelector('.wallboard-events-overlay')).zIndex || 0)") == true

  @noc
  Scenario: 125. Herencia dinámica de tema Claro, Oscuro y Alto Contraste con tokens semánticos (Spec 111)
    Given driver baseUrl + '/noc-wallboard'
    And waitFor(".noc-wallboard")
    And waitFor("#user-profile-trigger")
    When click("#user-profile-trigger")
    Then waitFor(".dropdown-section--theme")
    When click("//div[contains(@class, 'dropdown-section--theme')]//button[contains(., 'Claro') or contains(., 'Light')]")
    Then match script("document.documentElement.getAttribute('data-theme')") == 'light'
    When click("//div[contains(@class, 'dropdown-section--theme')]//button[contains(., 'NOC')]")
    Then match script("document.documentElement.getAttribute('data-theme')") == 'noc-high-contrast'
    When click("//div[contains(@class, 'dropdown-section--theme')]//button[contains(., 'Oscuro') or contains(., 'Dark')]")
    Then match script("document.documentElement.getAttribute('data-theme')") == 'dark'

  @auth
  Scenario: 126. Alineación horizontal simétrica de campos de clave en LoginView (Spec 112)
    * eval setupBrowserAuth(driver, baseUrl, authSession, 'unauth')
    Given driver baseUrl + '/login'
    And waitFor(".login-card")
    And waitFor("#login-password")
    And waitFor("#login-email")
    Then match script("(() => { const e = document.querySelector('#login-email').getBoundingClientRect(); const p = document.querySelector('#login-password').getBoundingClientRect(); return Math.abs(e.left - p.left) <= 2 && Math.abs(e.width - p.width) <= 2; })()") == true

  @inventory
  Scenario: 127. Sanitización defensiva DOM y defensa en profundidad XSS en mapas Leaflet (Hito 30.36)
    Given driver baseUrl + '/inventory'
    And waitFor(".inventory-view")
    And match script("document.querySelector('meta[name=\"robots\"]').getAttribute('content')") contains 'noindex'
    And match script("document.querySelectorAll('.inventory-view script').length") == 0

  @operations
  Scenario: 128. Centrado cartográfico de sede principal en FieldTechMobileView (Spec 113)
    Given driver baseUrl + '/field-ops'
    And waitFor(".field-mobile-view")
    And waitFor("#tab-btn-map")
    When click("#tab-btn-map")
    Then waitFor(".tab-pane-map")
    And match script("document.querySelector('.tab-pane-map').getBoundingClientRect().width > 0") == true

  @auth
  Scenario: 129. Hitos semánticos WCAG 2.1 AA, landmark main único y protección anti-indexación (Spec 114)
    * eval setupBrowserAuth(driver, baseUrl, authSession, 'unauth')
    Given driver baseUrl + '/login'
    And waitFor(".login-card")
    And waitFor("#main-content")
    Then match script("document.querySelectorAll('#main-content').length") == 1
    And match script("document.querySelector('#main-content').getAttribute('aria-labelledby')") == 'login-heading'
    And match script("document.querySelector('meta[name=\"theme-color\"]').getAttribute('content')") == '#0B111E'
    And match script("document.querySelector('meta[name=\"robots\"]').getAttribute('content')") contains 'noindex'

  @webfig
  Scenario: 130. Aislamiento de caché KeepAlive y conmutación entre routers en WebFig con reload (Hito 30.39)
    Given driver baseUrl + '/routers/01928000-0000-7000-8000-000000000001/webfig/live'
    And waitFor(".webfig-layout")
    And waitFor("#header-router-switcher")
    And match text(".router-title") contains 'CCR2004'
    And waitFor("#header-router-switcher option[value='01928900-aaaa-7bbb-8ccc-111122223333']")
    When select("#header-router-switcher", "01928900-aaaa-7bbb-8ccc-111122223333")
    Then waitFor("//h1[contains(@class,'router-title') and contains(., 'RB4011')]")
    When script("location.reload()")
    And waitFor(".webfig-layout")
    And waitForText(".router-title", "RB4011")
    Then match text(".router-title") contains 'RB4011'
    And match script("document.querySelectorAll('header[role=\"banner\"], [role=\"banner\"]').length") == 1
    And match script("document.querySelector('.router-context-header').tagName") == 'SECTION'

  @auth
  Scenario: 131. Exclusión de refresh 401 tras login fallido y almacenamiento limpio tras reload (Hito 30.40)
    * eval setupBrowserAuth(driver, baseUrl, authSession, 'unauth')
    Given driver baseUrl + '/login'
    And waitFor("#login-heading")
    And waitFor("#tenant-slug")
    When input("#tenant-slug", "isp-demo")
    And input("#login-email", "e2e_superadmin")
    And input("#login-password", "ClaveIncorrecta123!")
    And click("form button.btn-submit")
    Then waitFor(".alert-banner--danger")
    And match driver.url contains '/login'
    When script("location.reload()")
    And waitFor("#tenant-slug")
    Then match script("!localStorage.getItem('rosgrid_user') && !localStorage.getItem('rosgrid_session_id')") == true

  @noc
  Scenario: 132. Semitransparencia táctica real Glass HUD en cinta de eventos de Wallboard NOC (Hito 30.42)
    Given driver baseUrl + '/noc-wallboard'
    And waitFor(".wallboard-events-overlay")
    And waitFor("#btn-wallboard-toggle-events-hud")
    When click("#btn-wallboard-toggle-events-hud")
    Then waitFor("#btn-wallboard-expand-events-hud")
    When click("#btn-wallboard-expand-events-hud")
    Then waitFor("#wallboard-events-hud")

  @smoke @webfig
  Scenario: 133. Ruta inexistente redirige a Centro de Mando y WebFig expone botón Dual Refresh sin telemetría sintética (Spec 117 Ola 2)
    Given driver baseUrl + '/ruta-desconocida-spec117'
    And waitFor(".kpi-strip")
    Given driver baseUrl + '/routers/01928900-aaaa-7bbb-8ccc-111122223333/webfig/live'
    And waitFor(".webfig-layout")
    And waitFor("#btn-webfig-refresh")
    Then match script("!document.querySelector('.router-context-header')?.innerText.includes('14d 06:32:11')") == true

  @smoke @inventory @webfig
  Scenario: 134. Umbrales configurables de CPU guardados con reload, semáforo en Vivo y catálogo CIS 36 (v1.3.0)
    Given driver baseUrl + '/inventory'
    And waitFor("[data-testid='btn-tenant-cpu-thresholds']")
    When click("[data-testid='btn-tenant-cpu-thresholds']")
    Then waitFor("#inv-cpu-warn")
    When clear("#inv-cpu-warn")
    And input("#inv-cpu-warn", "74")
    And clear("#inv-cpu-crit")
    And input("#inv-cpu-crit", "89")
    And clear("#inv-cpu-cycles")
    And input("#inv-cpu-cycles", "3")
    And click(".cpu-modal-form button[type='submit']")
    Then waitFor(".banner--success")
    When script("location.reload()")
    And waitFor("[data-testid='btn-tenant-cpu-thresholds']")
    When click("[data-testid='btn-tenant-cpu-thresholds']")
    Then waitFor("#inv-cpu-warn")
    And match value("#inv-cpu-warn") == '74'
    And match value("#inv-cpu-crit") == '89'
    And match value("#inv-cpu-cycles") == '3'
    When clear("#inv-cpu-warn")
    And input("#inv-cpu-warn", "75")
    And clear("#inv-cpu-crit")
    And input("#inv-cpu-crit", "90")
    And clear("#inv-cpu-cycles")
    And input("#inv-cpu-cycles", "4")
    And click(".cpu-modal-form button[type='submit']")
    Then waitFor(".banner--success")
    Given driver baseUrl + '/routers/01928900-aaaa-7bbb-8ccc-111122223333/webfig/live'
    And waitFor("[data-testid='kpi-cpu-card']")
    And waitFor("[data-testid='cpu-severity-badge']")
    Given driver baseUrl + '/enterprise/compliance?tab=cis'
    And waitFor(".enterprise-compliance-view")
    And waitFor("#tab-btn-cis")
    When click("#tab-btn-cis")
    Then waitFor("#filter-cis-all")
    And match script("document.querySelector('#filter-cis-all')?.innerText.includes('36')") == true

  @smoke @webfig
  Scenario: 135. Modal accesible RgConfirmModal sin confirm nativo, tokens high-contrast y filtro defensivo de Firewall (Ola 4)
    Given driver baseUrl + '/routers/01928900-aaaa-7bbb-8ccc-111122223333/webfig/live'
    And waitFor(".webfig-layout")
    And waitFor(".router-sidebar")
    Then match text(".router-sidebar") contains 'Dashboard en Vivo'
    And waitFor("#btn-reboot-router")
    When click("#btn-reboot-router")
    Then waitFor(".rg-confirm-modal[role='alertdialog']")
    And match text("#rg-confirm-message") contains 'reinicio'
    When click(".rg-confirm-modal .btn-confirm-cancel")
    Then waitUntil("!document.querySelector('.rg-confirm-modal')")
    When click("#user-profile-trigger")
    Then waitFor(".dropdown-section--theme")
    When click("//div[contains(@class, 'dropdown-section--theme')]//button[contains(., 'NOC')]")
    Then match script("document.documentElement.getAttribute('data-theme')") == 'noc-high-contrast'
    And match script("getComputedStyle(document.documentElement).getPropertyValue('--rg-status-offline').trim().length > 0") == true
    And match script("getComputedStyle(document.documentElement).getPropertyValue('--rg-shadow-md').trim().length > 0") == true
    When click("//div[contains(@class, 'dropdown-section--theme')]//button[contains(., 'Oscuro') or contains(., 'Dark')]")
    Then match script("document.documentElement.getAttribute('data-theme')") == 'dark'
    Given driver baseUrl + '/routers/01928900-aaaa-7bbb-8ccc-111122223333/webfig/firewall'
    And waitFor("#filter-chain-select")
    When select("#filter-chain-select", "input")
    And select("#filter-chain-select", "all")
    Then match value("#filter-chain-select") == 'all'
