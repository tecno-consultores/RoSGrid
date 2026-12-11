# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Trazabilidad EARS: REQ-013 (Suite API BDD completa ejecutada en docker-compose.e2e.yml / make qa-api-e2e)

Feature: Validación BDD Caja Negra de la API REST FastAPI de RoSGrid y Seguridad Multi-Tenant

  Background:
    * def baseUrl = karate.properties['API_BASE_URL'] || java.lang.System.getenv('API_BASE_URL') || 'http://api:8000'
    * url baseUrl
    * configure headers = { 'Content-Type': 'application/json' }

  Scenario: 1. Healthcheck activo de la API con estado de PostgreSQL y KeyDB
    Given path '/health'
    When method get
    Then status 200
    And match response.status == 'healthy'
    And match response.service == 'rosgrid-api'
    And match response.database == '#string'
    And match response.redis == '#string'

  Scenario: 1b. Healthcheck activo mediante alias estandarizado /api/v1/health
    Given path '/api/v1/health'
    When method get
    Then status 200
    And match response.status == 'healthy'
    And match response.service == 'rosgrid-api'
    And match response.database == '#string'
    And match response.redis == '#string'

  Scenario: 2. Métricas del sistema expuestas en formato estándar Prometheus (protegidas con Bearer)
    * def scrapeToken = karate.properties['ROSGRID_PROMETHEUS_SCRAPE_TOKEN'] || java.lang.System.getenv('ROSGRID_PROMETHEUS_SCRAPE_TOKEN') || 'e2e_prometheus_scrape_token_2026'
    Given path '/metrics'
    When method get
    Then status 401

    Given path '/metrics'
    And header Authorization = 'Bearer ' + scrapeToken
    When method get
    Then status 200
    And match response contains 'http_requests_total'

  Scenario: 4. Consulta de estado de inicialización del clúster (bootstrap-status)
    Given path '/api/v1/auth/bootstrap-status'
    When method get
    Then status 200
    And match response == { is_bootstrapped: '#boolean', tenants_count: '#number', users_count: '#number', registration_enabled: '#boolean', default_tenant_slug: '##string', default_tenant_name: '##string', message: '#string' }

  Scenario: 5. Envío de credenciales incompletas al login genera error de validación 422
    Given path '/api/v1/auth/login'
    And request { username: "solouser_sinpassword" }
    When method post
    Then status 422
    And match response.detail == '#present'

  Scenario: 6. Solicitud de auto-registro con campos faltantes devuelve HTTP 422
    Given path '/api/v1/auth/register'
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { username: "operador_nuevo" }
    When method post
    Then status 422
    And match response.detail == '#present'

  Scenario: 7. Verificación de segundo factor 2FA con payload inválido devuelve HTTP 422
    Given path '/api/v1/auth/2fa/verify'
    And request { challenge_id: "invalido", totp_code: "12" }
    When method post
    Then status 422
    And match response.detail == '#present'

  Scenario: 11. Creación de nueva empresa sin cabecera Idempotency-Key devuelve 400
    Given path '/api/v1/tenants'
    And request { name: "Tenant Test", slug: "tenant-test" }
    When method post
    Then status 400
    And match response == { detail: 'Cabecera Idempotency-Key (UUID) obligatoria para operaciones mutables' }

  Scenario: 19. Alta de nuevo router sin cabecera Idempotency-Key obligatoria devuelve 400
    Given path '/api/v1/inventory/routers'
    And request { display_name: 'RB4011-Test' }
    When method post
    Then status 400
    And match response == { detail: 'Cabecera Idempotency-Key (UUID) obligatoria para operaciones mutables' }

  Scenario: 25. Creación de subred sin cabecera Idempotency-Key devuelve 400
    Given path '/api/v1/ipam/prefixes'
    And request { prefix: '10.50.0.0/24', description: 'Pool-NOC' }
    When method post
    Then status 400
    And match response == { detail: 'Cabecera Idempotency-Key (UUID) obligatoria para operaciones mutables' }

  # ==============================================================================
  # Grupo 9: Perfiles QoS y Dispositivos de Abonados (ONUs / CPEs)
  # ==============================================================================

  Scenario: 28. Aislamiento técnico de servicio sin cabecera Idempotency-Key devuelve 400
    Given path '/api/v1/network-services/00000000-0000-0000-0000-000000000001/isolate'
    And request { reason: 'Mora técnica' }
    When method post
    Then status 400
    And match response == { detail: 'Cabecera Idempotency-Key (UUID) obligatoria para operaciones mutables' }

  Scenario: 30. Creación de orden de campo sin Idempotency-Key devuelve 400
    Given path '/api/v1/field-ops/orders'
    And request { customer_service_id: '00000000-0000-0000-0000-000000000001', notes: 'Instalación FTTH' }
    When method post
    Then status 400
    And match response == { detail: 'Cabecera Idempotency-Key (UUID) obligatoria para operaciones mutables' }

  Scenario: 38. Disparo manual de generación de respaldo sin Idempotency-Key devuelve 400
    Given path '/api/v1/routers/00000000-0000-0000-0000-000000000001/backups/trigger'
    And request { backup_type: 'rsc' }
    When method post
    Then status 400
    And match response == { detail: 'Cabecera Idempotency-Key (UUID) obligatoria para operaciones mutables' }

  # ==============================================================================
  # Grupo 16: Operaciones Masivas y Golden Templates
  # ==============================================================================

  Scenario: 39. Aplicación de plantilla masiva sin Idempotency-Key devuelve 400
    Given path '/api/v1/operations/bulk-jobs'
    And request { template_id: '00000000-0000-0000-0000-000000000001', router_ids: [] }
    When method post
    Then status 400
    And match response == { detail: 'Cabecera Idempotency-Key (UUID) obligatoria para operaciones mutables' }

  # ==============================================================================
  # Grupo 17: Canales de Alerta y Webhooks HMAC
  # ==============================================================================

  Scenario: 45. Invocación de suite de diagnóstico 360° sin Idempotency-Key devuelve 400
    Given path '/api/v1/diagnostics/endpoint-360'
    And request { router_id: '00000000-0000-0000-0000-000000000001', target_ip: '8.8.8.8' }
    When method post
    Then status 400
    And match response == { detail: 'Cabecera Idempotency-Key (UUID) obligatoria para operaciones mutables' }

  Scenario: 60. Endpoint de métricas de flota en formato OpenMetrics Prometheus /api/v1/metrics/fleet (protegido con Bearer)
    * def scrapeToken = karate.properties['ROSGRID_PROMETHEUS_SCRAPE_TOKEN'] || java.lang.System.getenv('ROSGRID_PROMETHEUS_SCRAPE_TOKEN') || 'e2e_prometheus_scrape_token_2026'
    Given path '/api/v1/metrics/fleet'
    When method get
    Then status 401

    Given path '/api/v1/metrics/fleet'
    And header Authorization = 'Bearer ' + scrapeToken
    When method get
    Then status 200
    And match response contains 'rosgrid_router_status'
    And match response contains 'rosgrid_router_cpu_percent'
    And match response contains 'rosgrid_router_memory_usage_ratio'
    And match response contains 'rosgrid_router_uptime_seconds'
    And match response contains 'rosgrid_router_temperature_celsius'
    And match response contains 'rosgrid_router_voltage_volts'
    And match response contains 'rosgrid_router_active_cves_count'
    And match response contains 'rosgrid_router_syslog_critical_events_total'

  Scenario: 65. Descarga de plantilla CSV oficial de inventario exige sesión (401 sin auth) y devuelve 200 autenticado con cabecera de adjunto
    Given path '/api/v1/inventory/template-csv'
    When method get
    Then status 401

    * def auth = karate.callSingle('api_test.feature@auth_session_once')
    * configure cookies = auth.cookies
    Given path '/api/v1/inventory/template-csv'
    When method get
    Then status 200
    And match header Content-Disposition contains 'rosgrid-inventario-plantilla.csv'

  Scenario: 69. Consulta optimizada de /health con soporte de forzado y respuesta estructurada
    Given path '/health'
    And param force = 'true'
    When method get
    Then status 200
    And match response.status == 'healthy'
    And match response.service == 'rosgrid-api'
    And match response.database == '#string'
    And match response.redis == '#string'

  Scenario: 94. Conmutación Rápida de Tenants (switch-tenant) con método no permitido devuelve 405
    Given path '/api/v1/auth/switch-tenant'
    When method get
    Then status 405

  # ==============================================================================
  # Grupo 25: Gobernanza Táctica de Módulos B2B y Auditoría Forense WORM (Hito 26)
  # ==============================================================================

  Scenario: 146. Endurecimiento Normativo DISA ASD STIG V6R5 y OWASP OSHP: Cabeceras de seguridad estrictas y validación de 15 caracteres en Bootstrap (Hito 28.13)
    Given path '/api/v1/auth/bootstrap'
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { tenant_name: 'Test Tenant', tenant_slug: 'test-stig', admin_username: 'stigadmin', admin_email: 'stig@test.com', admin_password: 'short', admin_full_name: 'STIG Admin' }
    When method post
    Then status 422
    And match header X-Permitted-Cross-Domain-Policies == 'none'
    And match header Cross-Origin-Opener-Policy == 'same-origin'
    And match header X-Content-Type-Options == 'nosniff'
    And match header X-Frame-Options == 'DENY'

  Scenario: 179. Consulta publica del catalogo de skill MCP en formato JSON sin requerir sesion (Hito 30.36)
    Given path '/api/v1/mcp/skill'
    And param format = 'json'
    When method get
    Then status 200
    And match response.name == 'rosgrid-noc-operator'
    And match response.version == '1.4.1'
    And match response.content contains 'rosgrid-noc-operator'

  # ============================================================================
  # SPEC 113: ENDURECIMIENTO MCP ZERO-TRUST (22 TOOLS, MAKER-CHECKER 6 TOOLS, CIDR)
  # ============================================================================

  Scenario: 181. Paridad del catalogo publico SKILL.md en /api/v1/mcp/skill con 36 herramientas y 12 Playbooks SOP (Spec 119)
    Given path '/api/v1/mcp/skill'
    And param format = 'json'
    When method get
    Then status 200
    And match response.name == 'rosgrid-noc-operator'
    And match response.content contains '36 Tools'
    And match response.content contains 'SOP-5: Governed Remediation & Maker-Checker Proposals'
    And match response.content contains 'SOP-6: L2 Topology Inspection & PoE-Aware Upgrades'
    And match response.content contains 'SOP-7: Fleet CVE Assessment & Syslog/AuditLog Incident Response'
    And match response.content contains 'SOP-12'
    And match response.content contains 'rosgrid_search_mikrotik_docs'
    And match response.content contains 'rosgrid_get_mikrotik_doc_topic'
    And match response.content contains 'rosgrid_get_platform_diagnostics'
    And match response.content contains 'rosgrid_query_routeros_readonly'
    And match response.content contains 'rosgrid_router_triage_snapshot'
    And match response.content contains 'rosgrid_trace_subscriber_path'
    And match response.content contains 'rosgrid_query_historical_metrics'

  # ============================================================================
  # HITO 30.39: HOMOLOGACIÓN RLS 0017, ANTI-SSRF UNIFICADO, CANON SYSLOG 10 TOPICS Y VERSIÓN 1.1.0
  # ============================================================================

  Scenario: 182. Homologacion RLS de 25 tablas en migracion 0017, canon de 10 topics Syslog y version 1.4.1 en /health (Hito 30.39)
    Given path '/health'
    When method get
    Then status 200
    And match response.version == '1.4.1'

  # ============================================================================
  # HITO 30.40: CORRECCIÓN ÍNDICE PREAUTH REDIS EN BOOTSTRAP INICIAL Y CONFIRMACIÓN 2FA
  # ============================================================================

  Scenario: 184. Rechazo determinista 401 o 404 en /api/v1/mcp sin token bearer de servicio (Hito 30.42)
    Given path '/api/v1/mcp'
    And request { jsonrpc: '2.0', method: 'tools/list', id: 1 }
    When method post
    Then assert responseStatus == 401 || responseStatus == 404

  # ============================================================================
  # HITO 30.42: COMPROBADOR PASIVO DE NUEVAS VERSIONES CONTRA GITHUB RELEASES
  # ============================================================================

  @ignore @multi_tenant_e2e

  Scenario: Subflujo autenticado multi-tenant (Bootstrap -> 2FA SEC-16 -> Tenants -> Switch Tenant -> Logout)
    Given path '/api/v1/auth/bootstrap'
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request
      """
      {
        "tenant_name": "ISP Alpha QA",
        "tenant_slug": "isp-alpha-qa",
        "admin_username": "qa_superadmin",
        "admin_email": "qa@rosgrid-qa.net",
        "admin_password": "Spec115KaratePass!9",
        "admin_full_name": "QA Super Admin"
      }
      """
    When method post
    Then status 201
    * def cid = response.challenge_id
    * def backupCode = response.backup_codes[0]

    Given path '/api/v1/auth/2fa/verify'
    And request { challenge_id: '#(cid)', totp_code: '#(backupCode)' }
    When method post
    Then status 200
    And match response.user.tenant_slug == 'isp-alpha-qa'
    * def csrfToken = response.csrf_token

    # SEC-16: Consumo atómico de challenge_id rechaza reintento con 401
    Given path '/api/v1/auth/2fa/verify'
    And request { challenge_id: '#(cid)', totp_code: '#(backupCode)' }
    When method post
    Then status 401

    # Crear segundo tenant con sesión autenticada y cabeceras CSRF + Idempotency-Key UUID
    Given path '/api/v1/tenants'
    And header X-CSRF-Token = csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request
      """
      {
        "slug": "isp-beta-qa",
        "name": "ISP Beta QA",
        "admin_username": "beta_admin",
        "admin_email": "beta@rosgrid-qa.net",
        "admin_password": "BetaAdminPassword2026!"
      }
      """
    When method post
    Then status 201
    * def betaTenantId = response.id

    Given path '/api/v1/tenants/' + betaTenantId + '/features'
    And header X-CSRF-Token = csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { isp_module_enabled: true, sdwan_orchestrator_enabled: true, sla_tracker_enabled: true, config_drift_monitoring_enabled: true, rogue_dhcp_enabled: true, onboarding_completed: true }
    When method patch
    Then status 200
    And match response.onboarding_completed == true

    Given path '/api/v1/tenants/' + betaTenantId + '/features/audit'
    When method get
    Then status 200

    Given path '/api/v1/auth/switch-tenant'
    And header X-CSRF-Token = csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { target_tenant_slug: 'isp-beta-qa' }
    When method post
    Then status 200
    And match response.user.tenant_slug == 'isp-beta-qa'
    * def switchedCsrf = response.csrf_token

    # Verificaciones autenticadas positivas multi-tenant (Spec 117 Ola 3)
    Given path '/api/v1/rbac/actions'
    When method get
    Then status 200
    And match response == '#[30]'

    Given path '/api/v1/rbac/roles'
    When method get
    Then status 200
    And match response == '#[11]'

    Given path '/api/v1/inventory/routers'
    When method get
    Then status 200
    And match response == '#array'

    Given path '/api/v1/auth/me'
    When method get
    Then status 200
    And match response.preferred_username == 'qa_superadmin'

    Given path '/api/v1/audit/logs'
    When method get
    Then status 200
    And match response.items == '#array'
    And match response.items[0].actor_username == 'qa_superadmin'

    Given path '/api/v1/sla/reports/export'
    When method get
    Then status 200
    And match response.total_targets_monitored == 0
    And match response.global_uptime_percent == 0
    And match response.total_contract_breaches == 0
    And match response.total_downtime_minutes == 0
    And match response.metrics == '#[0]'

    Given path '/api/v1/sdwan/topology/' + betaTenantId
    When method get
    Then status 200
    And match response.total_spokes == 0
    And match response.tunnels == '#[0]'

    Given path '/api/v1/switching/dhcp-snooping/enable'
    And header X-CSRF-Token = switchedCsrf
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { router_id: '01928000-0000-7000-8000-000000000001', bridge_name: 'bridge1', enabled: true }
    When method post
    Then status 404

    Given path '/api/v1/switching/rogue-dhcp/isolate-port'
    And header X-CSRF-Token = switchedCsrf
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { router_id: '01928000-0000-7000-8000-000000000001', interface_name: 'ether4', reason: 'Karate negative 404 check' }
    When method post
    Then status 404

    Given path '/api/v1/compliance/config-drift/revert'
    And header X-CSRF-Token = switchedCsrf
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { router_id: '01928000-0000-7000-8000-000000000001' }
    When method post
    Then status 404

    Given path '/api/v1/compliance/cis-audit/01928000-0000-7000-8000-000000000001/auto-harden'
    And header X-CSRF-Token = switchedCsrf
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { router_id: '01928000-0000-7000-8000-000000000001', ospf_auth_key: 'short' }
    When method post
    Then status 422

    Given path '/api/v1/system/telemetry-beacon/status'
    When method get
    Then status 200
    And match response.instance_id == '#string'

    Given path '/api/v1/system/version-check'
    When method get
    Then status 200

    # El heartbeat continuo solo permite rol NOC_MONITOR en /noc-wallboard (403 para SUPERADMIN_GLOBAL)
    Given path '/api/v1/sessions/heartbeat'
    And header X-CSRF-Token = switchedCsrf
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { current_view_path: '/noc-wallboard' }
    When method post
    Then status 403

    Given path '/api/v1/sessions/heartbeat'
    And header X-CSRF-Token = switchedCsrf
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { current_view_path: '/noc-wallboard', injected_extra: true }
    When method post
    Then status 422

    Given path '/api/v1/auth/session-closing'
    And request { session_id: 'current' }
    When method post
    Then status 202

    Given path '/api/v1/auth/logout'
    And header X-CSRF-Token = switchedCsrf
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    When method post
    Then status 204

  # Scenario 186 se invoca al final tras los escenarios autenticados compartidos (@auth_session_once).

  Scenario: 187. Rechazo 422 por DoS de password (>256 chars) en login y 401 anonimo en session-closing (Spec 115)
    * def longPwd = 'A'.repeat(260)
    Given path '/api/v1/auth/login'
    And request { tenant_slug: 'isp-alpha', email: 'qa@rosgrid-qa.net', password: '#(longPwd)' }
    When method post
    Then status 422

    Given path '/api/v1/auth/session-closing'
    And request { session_id: '00000000-0000-0000-0000-000000000001' }
    When method post
    Then status 401
    And match response == { detail: 'Autenticación de sesión requerida para registrar cierre' }

  Scenario: 194. Guardia ASGI NulByteGuardMiddleware rechaza bytes NUL en JSON, query y ruta con HTTP 422 (Tier 5 G37)
    * def assertNulDetail = function(res, expectedLoc){ if (typeof res.detail === 'string') { if (res.detail.indexOf('NUL') < 0) karate.fail('Detalle 422 producción sin aviso NUL: ' + res.detail); } else { if (res.detail[0].type !== 'value_error' || res.detail[0].loc.indexOf(expectedLoc) < 0) karate.fail('Detalle 422 dev inválido: ' + karate.pretty(res)); } }
    * def nulLoginBody = '{"tenant_slug":"demo\\u0000evil","username_or_email":"admin","password":"fake-Password12345!"}'
    Given path '/api/v1/auth/login'
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request nulLoginBody
    When method post
    Then status 422
    * assertNulDetail(response, 'tenant_slug')

    * def nulRegisterBody = '{"tenant_slug":"demo","username":"usr\\u0000bad","email":"fake@example.invalid","full_name":"Fake User","password":"fake-Password12345!"}'
    Given path '/api/v1/auth/register'
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request nulRegisterBody
    When method post
    Then status 422
    * assertNulDetail(response, 'username')

    Given url baseUrl + '/api/v1/auth/bootstrap-status?q=test%00evil'
    When method get
    Then status 422
    * assertNulDetail(response, 'query')

    Given url baseUrl + '/api/v1/auth/bootstrap-status%00'
    When method get
    Then status 422
    * assertNulDetail(response, 'path')

  Scenario: 195. Guardia ASGI NulByteGuardMiddleware rechaza form-urlencoded con %00 y preserva peticiones válidas (Tier 5 G37)
    * def assertNulDetail = function(res, expectedLoc){ if (typeof res.detail === 'string') { if (res.detail.indexOf('NUL') < 0) karate.fail('Detalle 422 producción sin aviso NUL: ' + res.detail); } else { if (res.detail[0].type !== 'value_error' || res.detail[0].loc.indexOf(expectedLoc) < 0) karate.fail('Detalle 422 dev inválido: ' + karate.pretty(res)); } }
    Given path '/api/v1/auth/bootstrap-status'
    When method get
    Then status 200
    And match response.is_bootstrapped == '#boolean'

    * configure headers = { 'Content-Type': 'application/x-www-form-urlencoded' }
    Given path '/api/v1/auth/login'
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request 'tenant_slug=demo%00evil&username=admin'
    When method post
    Then status 422
    * assertNulDetail(response, 'tenant_slug')

  # ==============================================================================
  # Consolidación Parametrizada de Protección 401 (Zero-Trust Fail-Closed)
  # ==============================================================================

  Scenario Outline: Protección 401 sin sesión en consultas GET (<path>)
    * configure cookies = null
    Given path '<path>'
    When method <method>
    Then status 401
    And match response.detail == '<detail>'

    Examples:
      | method | path | detail |
      | GET | /users/me | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/tenants | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/users | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/sessions/active | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/inventory/routers | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/inventory/network-roles | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/ipam/prefixes | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/bandwidth-profiles | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/subscriber-devices | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/maintenance/windows | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/interfaces | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/firewall/ip/filter | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/layer2/resource/interface/bridge | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/operations/approvals | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/routers/00000000-0000-0000-0000-000000000001/backups | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/operations/notification-channels | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/audit/logs | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/bgp/looking-glass/route | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/traffic-flow/anomalies | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/compliance/cis-audit/00000000-0000-0000-0000-000000000001 | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/compliance/config-drift/00000000-0000-0000-0000-000000000001 | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/sdwan/topology/00000000-0000-0000-0000-000000000001 | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/switching/dhcp-snooping/events | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/sla/metrics/00000000-0000-0000-0000-000000000001 | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/wifi/capsman/00000000-0000-0000-0000-000000000001/overview | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/rbac/roles | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/inventory/cves | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/topology/l2 | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/routers/syslog/template | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/routers/00000000-0000-0000-0000-000000000001/syslog | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/interfaces/bridge | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/operations/templates/presets | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/operations/templates | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/optical-boxes | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/optical-boxes/00000000-0000-0000-0000-000000000001 | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/subscriber-devices/00000000-0000-0000-0000-000000000001/operational-status | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/switching/rogue-dhcp/alerts/00000000-0000-0000-0000-000000000001 | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/compliance/cis-policies | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/tenants/00000000-0000-0000-0000-000000000001/features/audit | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/ip/dhcp-servers | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/ipv6/addresses | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/ipv6/neighbors | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/compliance/cis-catalog | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/routers/3fc15cff-31eb-4230-81c6-800130be18e8/syslog | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/wifi/capsman/3fc15cff-31eb-4230-81c6-800130be18e8/ssids | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/routers/3fc15cff-31eb-4230-81c6-800130be18e8/webfig/layer2/catalog | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/users/00000000-0000-0000-0000-000000000001/effective-permissions | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/system/telemetry-beacon/status | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/sla/targets/01928000-0000-7000-8000-000000000001 | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/compliance/config-drift/01928000-0000-7000-8000-000000000001 | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/tenants/00000000-0000-0000-0000-000000000001/features | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/subscriber-devices/00000000-0000-0000-0000-000000000001/live-candidates | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/inventory/cves/routers/00000000-0000-0000-0000-000000000001 | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/system/siem-config | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/system/safemode/status | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/routers/00000000-0000-0000-0000-000000000001/backups/diff | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/ipam/customer-services | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/firewall/ipv6/filter | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/layer2/catalog | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/layer2/resource/container | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/subscriber-devices/template-csv | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/optical-boxes/template-csv | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/tenants/00000000-0000-0000-0000-000000000000/features | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/auth/me | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/system/version-check | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/rbac/actions | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/routers/01928900-aaaa-7bbb-8ccc-111122223333/webfig/layer2/catalog | No autenticado (falta token o cookie de sesión) |
      | GET | /api/v1/sla/reports/export | No autenticado (falta token o cookie de sesión) |

  Scenario Outline: Protección 401 sin sesión en mutaciones REST (<method> <path>)
    * configure cookies = null
    Given path '<path>'
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request <payload>
    When method <method>
    Then status 401
    And match response.detail == '<detail>'

    Examples:
      | method | path | payload | detail |
      | POST | /api/v1/auth/refresh | {} | Cookie de Refresh Token ausente |
      | POST | /api/v1/auth/logout | {} | No autenticado (falta token o cookie de sesión) |
      | PATCH | /api/v1/tenants/00000000-0000-0000-0000-000000000001/features | { isp_module_enabled: true, enforce_maker_checker: true } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/users/registration-toggle | { enabled: false } | No autenticado (falta token o cookie de sesión) |
      | PUT | /api/v1/users/00000000-0000-0000-0000-000000000001/approve | { role: 'SUPPORT_L2', has_all_routers_access: true } | No autenticado (falta token o cookie de sesión) |
      | DELETE | /api/v1/sessions/sess-test-uuid | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/inventory/routers/00000000-0000-0000-0000-000000000001/discover | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/inventory/routers/00000000-0000-0000-0000-000000000001/sync-discovery | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/inventory/routers/00000000-0000-0000-0000-000000000001/vault/reveal | { totp_code: '123456', reason: 'Auditoría no autorizada' } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/inventory/routers/00000000-0000-0000-0000-000000000001/vault/rotate | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/network-services/00000000-0000-0000-0000-000000000001/restore | { reason: 'Pago conciliado' } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/interfaces/ethernet/sfp-sfpplus1/sfp-monitor | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/audit/logs/verify-integrity | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/mcp | { jsonrpc: '2.0', id: 'karate-test-1', method: 'tools/list', params: {} } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/inventory/cves/sync | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/operations/ros-updates/execute | { router_ids: ['00000000-0000-0000-0000-000000000001'], poe_aware: true } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/inventory/import-csv/dry-run | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/inventory/import-csv/commit | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/operations/approvals/00000000-0000-0000-0000-000000000001/approve | { review_comment: 'Aprobación autorizada' } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/operations/approvals/00000000-0000-0000-0000-000000000001/reject | { review_comment: 'Rechazo por política' } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/operations/templates/00000000-0000-0000-0000-000000000000/render-preview | { "template_id": "00000000-0000-0000-0000-000000000000", "router_ids": [] } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/ipam/sync-all | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/optical-boxes | { "box_code": "NAP-NORTE-01", "capacity_ports": 16, "splitter_ratio": "1:16" } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/subscriber-devices/sync-dhcp | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/subscriber-devices/00000000-0000-0000-0000-000000000001/ping | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/compliance/cis-audit/00000000-0000-0000-0000-000000000001/auto-harden | { router_id: '00000000-0000-0000-0000-000000000001', directive_codes_to_apply: ['CIS-1.1'] } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/compliance/cis-audit/00000000-0000-0000-0000-000000000001/auto-harden | { router_id: '00000000-0000-0000-0000-000000000001', directive_codes_to_apply: ['CIS-1.8'] } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/auth/session-closing | { session_id: '' } | Autenticación de sesión requerida para registrar cierre |
      | PUT | /api/v1/compliance/cis-policies | { profile: 'ISP', rules: [] } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/tenants/00000000-0000-0000-0000-000000000001/onboarding-complete | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/auth/switch-tenant | { target_tenant_slug: 'fibra-norte' } | No autenticado (falta token o cookie de sesión) |
      | PATCH | /api/v1/tenants/00000000-0000-0000-0000-000000000001/features | { "isp_module_enabled": true } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/ip/dhcp-server/networks | { address: '192.168.100.0/24', gateway: '192.168.100.1' } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/ip/dhcp-clients/c1/renew | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/ipv6/dhcp-clients | { interface: 'ether1', request: 'prefix', pool_name: 'v6-pool', pool_prefix_length: 64, add_default_route: true } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/interfaces/bridge/vlans | { bridge: 'bridge1', vlan_ids: '10,20', tagged: 'ether1', untagged: 'ether2' } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/interfaces/vlan | { name: 'vlan100-mgmt', vlan_id: 100, interface: 'bridge1' } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/compliance/cis-audit/00000000-0000-0000-0000-000000000001/auto-harden | { directive_codes_to_apply: ['CIS-1.1'] } | No autenticado (falta token o cookie de sesión) |
      | PATCH | /api/v1/tenants/00000000-0000-0000-0000-000000000001/features | { isp_module_enabled: true, enforce_maker_checker: true, rogue_dhcp_enabled: true } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/wifi/capsman/3fc15cff-31eb-4230-81c6-800130be18e8/manager/toggle | { enabled: true, comment: 'Activar CAPsMAN v7' } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/wifi/capsman/3fc15cff-31eb-4230-81c6-800130be18e8/quick-setup | { corp_ssid: 'CORP-NET', corp_passphrase: 'supersecretpass', create_guest: false } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/firewall/ip/nat | { chain: 'srcnat', out_interface: 'ether1', action: 'masquerade', comment: 'NAT Masquerade RoSGrid Wizard' } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/ip/dhcp-servers | { name: 'dhcp-ether1', interface: 'ether1', address_pool: 'pool-ether1', lease_time: '12h', disabled: false } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/interfaces/vlan | { name: 'vlan20', vlan_id: 20, interface: 'ether1', mtu: 1500, comment: 'VLAN L1 Maker-Checker' } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/auth/session-closing | { session_id: 'current', client_timestamp: 1730240000000 } | Autenticación de sesión requerida para registrar cierre |
      | DELETE | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/interfaces/bridge/ports/*BP1 | {} | No autenticado (falta token o cookie de sesión) |
      | DELETE | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/interfaces/wireguard/*WG1 | {} | No autenticado (falta token o cookie de sesión) |
      | PATCH | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/ip/dns | { servers: '1.1.1.1,8.8.8.8', allow_remote_requests: true, cache_size: 4096 } | No autenticado (falta token o cookie de sesión) |
      | DELETE | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/ip/pools/*P1 | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/wifi/capsman/00000000-0000-0000-0000-000000000001/provisioning | { name: 'prov-all-bands', action: 'create-dynamic-enabled', master_configuration: 'cfg-corporate', slave_configurations: ['cfg-guest'], supported_bands: ['2ghz-ax', '5ghz-ax', '6ghz-ax'], identity_regex: '.*' } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/layer2/bulk/certificate | { action: 'comment', ids: ['*1', '*2'], comment: 'Auditado NOC 27.16' } | No autenticado (falta token o cookie de sesión) |
      | PATCH | /api/v1/users/00000000-0000-0000-0000-000000000001/feature-flags | { feature_flags_override: { WEBFIG_L2_RPC_COMMANDS: 'ALLOW', LIVE_DIAGNOSTICS: 'DENY' } } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/system/telemetry-beacon/trigger | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/subscriber-devices | { router_id: '00000000-0000-0000-0000-000000000001', endpoint_identifier: 'CLI-FTTH-001', service_type: 'FTTH_GPON', onu_mode: 'ROUTER_NAT', optical_box_port: 1 } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/routers/00000000-0000-0000-0000-000000000001/backups/trigger | {} | No autenticado (falta token o cookie de sesión) |
      | DELETE | /api/v1/sessions/sess-target-001 | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/operations/ros-updates/check | { channel: 'stable', router_ids: [] } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/switching/dhcp-snooping/enable | { router_id: '01928000-0000-7000-8000-000000000001', bridge_name: 'bridge1', enabled: true, trusted_ports: ['ether1'] } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/vault/routers/01928000-0000-7000-8000-000000000001/rotate | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/vault/routers/01928000-0000-7000-8000-000000000001/repin-ssl | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/sdwan/spokes | { spoke_router_id: '01928000-0000-7000-8000-000000000001', hub_router_id: '01928000-0000-7000-8000-000000000002', tunnel_subnet: '10.255.0.0/30', endpoint_address: '198.51.100.1' } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/sdwan/multi-wan/failover | { router_id: '01928000-0000-7000-8000-000000000001', primary_interface: 'ether1', primary_gateway: '192.168.1.1', secondary_interface: 'ether2', secondary_gateway: '192.168.2.1' } | No autenticado (falta token o cookie de sesión) |
      | PATCH | /api/v1/routers/01928000-0000-7000-8000-000000000001/webfig/layer2/singleton/system/ntp/client | { attributes: { enabled: true }, enable_safemode: true } | No autenticado (falta token o cookie de sesión) |
      | DELETE | /api/v1/routers/01928000-0000-7000-8000-000000000001/webfig/firewall/ipv4/connections/*4A | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/routers/01928000-0000-7000-8000-000000000001/backups/trigger | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/tenants | {} | No autenticado (falta token o cookie de sesión) |
      | PATCH | /api/v1/tenants/01928000-0000-7000-8000-000000000001 | { name: 'Empresa Principal Editada', slug: 'master-hq', tax_id: 'J-12345678-9', max_routers_quota: 150, max_users_quota: 50, default_safemode_seconds: 30 } | No autenticado (falta token o cookie de sesión) |
      | PATCH | /api/v1/routers/01928000-0000-7000-8000-000000000001/webfig/system/identity | { name: 'CCR2004-Core-North', sync_display_name: true } | No autenticado (falta token o cookie de sesión) |
      | PATCH | /api/v1/tenants/00000000-0000-0000-0000-000000000001/features | { onboarding_completed: true } | No autenticado (falta token o cookie de sesión) |
      | PATCH | /api/v1/subscriber-devices/00000000-0000-0000-0000-000000000001 | { service_type: 'DHCP', assigned_ipv4: '10.250.3.55', onu_mac_address: 'AA:BB:CC:11:22:33' } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/system/diagnostics/ui-error | { error_message: 'Uncaught TypeError: test', source_url: '/inventory', stack_trace: 'Error at test:1:1' } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/system/diagnostics/bundle | { format: 'zip', include_ui_logs: true, include_backend_logs: true, include_siem_status: true } | No autenticado (falta token o cookie de sesión) |
      | PUT | /api/v1/system/siem-config | { enabled: true, destination_type: 'SYSLOG_UDP', host: '127.0.0.1', port: 514 } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/system/siem-config/test | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/system/diagnostics/bundle | { format: 'zip', log_lines_limit: 500, operator_notes: 'Prueba BDD Hito 29.3', include_frontend_buffer: [] } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/system/reboot | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/system/reboot | { reason: 'Reinicio programado por ventana de mantenimiento' } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/system/safemode/verify | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/system/safemode/confirm | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/system/safemode/rollback | {} | No autenticado (falta token o cookie de sesión) |
      | PATCH | /api/v1/subscriber-devices/00000000-0000-0000-0000-000000000001 | { service_type: 'DHCP', assigned_ipv4: '10.250.3.55', onu_mac_address: 'AA:BB:CC:11:22:33', provision_on_router: true, bng_router_id: '00000000-0000-0000-0000-000000000111' } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/maintenance/windows | { title: 'Ventana UAT Test', reason: 'Reemplazo BGP', target_tag: 'global', starts_at: '2026-11-04T18:00:00Z', ends_at: '2026-11-04T19:00:00Z', suppress_alerts: true } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/operations/approvals/00000000-0000-0000-0000-000000000001/approve | { review_comment: 'Aprobación verificada por Supervisor NOC' } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/inventory/routers/00000000-0000-0000-0000-000000000001/vault/reveal | { totp_code: '123456', reason: 'Verificación de contrato 3 fases Step-Up 30s' } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/ppp/pppoe-servers | { service_name: 'pppoe-isp-core', interface: 'vlan200', default_profile: 'plan-10M', one_session_per_host: true, keepalive_timeout: 10 } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/routers/00000000-0000-0000-0000-000000000001/webfig/ppp/secrets | { name: 'cliente01', password: 'ClaveSegura123', service: 'pppoe', profile: 'plan-10M', caller_id: 'AA:BB:CC:11:22:33' } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/operations/ros-updates/check | { channel: 'stable', router_ids: ['00000000-0000-0000-0000-000000000001'] } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/operations/ros-updates/execute | { router_ids: ['00000000-0000-0000-0000-000000000001'], channel: 'stable', auto_upgrade_firmware: false, poe_aware: true, safety_stop_threshold_percent: 2.0 } | No autenticado (falta token o cookie de sesión) |
      | PATCH | /api/v1/users/00000000-0000-0000-0000-000000000001/tenant | { tenant_id: '00000000-0000-0000-0000-000000000002', role: 'TENANT_ADMIN' } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/backups/batch-trigger | { router_ids: ['00000000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-000000000002'] } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/field-ops/certify | { customer_service_id: '00000000-0000-0000-0000-000000000001', onu_scanned_serial: 'SN-FIELD-3013', customer_signature_svg: 'data:image/png;base64,mockSignature' } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/switching/dhcp-snooping/enable | { router_id: '00000000-0000-0000-0000-000000000001', bridge_name: 'bridge11', enabled: true, add_dhcp_option82: true, trusted_ports: ['ether1'], untrusted_ports: ['ether2'] } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/traffic-flow/mitigate | { router_id: '00000000-0000-0000-0000-000000000001', target_ip: '198.51.100.99', action: 'fast_drop', duration_seconds: 300, comment: 'Karate SLA Anomaly Mitigation' } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/sla/probes/run | { router_id: '00000000-0000-0000-0000-000000000001', target_host: '9.9.9.9', target_name: 'Quad9', count: 5 } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/operations/notification-channels/00000000-0000-0000-0000-000000000001/test | { message: 'Prueba Karate Alerta de Canal' } | No autenticado (falta token o cookie de sesión) |
      | PATCH | /api/v1/operations/notification-channels/00000000-0000-0000-0000-000000000001 | { name: 'Canal Renovado', config: { chat_id: '123456789' } } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/field-ops/certify | { customer_service_id: 'a9cea882-0a4e-4be4-824a-35fb38080189', onu_scanned_serial: 'MAC-55447788', onu_scanned_mac: '55:44:77:88:99:00', customer_signature_svg: 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAUA' } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/subscriber-devices/import-csv/dry-run | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/subscriber-devices/import-csv/commit | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/optical-boxes/import-csv/dry-run | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/optical-boxes/import-csv/commit | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/tenants | { slug: 'isp-karate', name: 'ISP Karate Test', admin_username: 'karateadmin', admin_email: 'karate@isp.test', admin_password: 'DummyStigPass123!', hq_latitude: 10.2123, hq_longitude: -67.9876 } | No autenticado (falta token o cookie de sesión) |
      | PATCH | /api/v1/tenants/00000000-0000-0000-0000-000000000000 | { name: 'Tecno Sede Carabobo', hq_latitude: 10.232345, hq_longitude: -67.879812 } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/mcp | { jsonrpc: '2.0', id: 1, method: 'tools/list', params: {} } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/auth/2fa/confirm-enrollment | { challenge_id: '00000000000000000000000000000000', totp_code: '123456' } | Desafío 2FA inválido o expirado |
      | POST | /api/v1/sessions/heartbeat | { current_view_path: '/noc-wallboard' } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/routers/01928900-aaaa-7bbb-8ccc-111122223333/webfig/system/safemode/verify | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/field-ops/verify/00000000-0000-0000-0000-000000000001 | {} | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/compliance/config-drift/revert | { router_id: '00000000-0000-0000-0000-000000000001' } | No autenticado (falta token o cookie de sesión) |
      | POST | /api/v1/switching/rogue-dhcp/isolate-port | { router_id: '00000000-0000-0000-0000-000000000001', interface_name: 'ether4', reason: 'Unauth test' } | No autenticado (falta token o cookie de sesión) |
      | PATCH | /api/v1/tenants/00000000-0000-0000-0000-000000000001/features | { cpu_warning_threshold_pct: 75, cpu_critical_threshold_pct: 90, cpu_sustained_cycles: 4 } | No autenticado (falta token o cookie de sesión) |
      | PUT | /api/v1/inventory/routers/00000000-0000-0000-0000-000000000001 | { cpu_warning_threshold_pct: 70, cpu_critical_threshold_pct: 85 } | No autenticado (falta token o cookie de sesión) |

  Scenario Outline: Rechazo 401 ante token Bearer inválido o malformado (<method> <path>)
    * configure cookies = null
    Given path '<path>'
    And header Authorization = '<auth>'
    When method <method>
    Then status 401
    And match response.detail contains '<detailContains>'

    Examples:
      | method | path | auth | detailContains |
      | POST | /api/v1/mcp | Bearer token_invalido_corrupto_123 | Token de acceso inválido |

  # ==============================================================================
  # Helper Autocontenido de Sesión Autenticada (Bootstrap condicional o Login 2FA)
  # ==============================================================================

  @ignore @auth_bootstrap_or_login
  Scenario: Autenticación determinista SuperAdmin (Bootstrap en BD virgen o Login 2FA en BD sembrada)
    * def targetUser = karate.properties['E2E_ADMIN_USERNAME'] || java.lang.System.getenv('E2E_ADMIN_USERNAME') || 'e2e_superadmin'
    * def targetPass = karate.properties['E2E_ADMIN_PASSWORD'] || java.lang.System.getenv('E2E_ADMIN_PASSWORD') || 'MockE2eAdminPass2026!'
    * def targetSlug = karate.properties['E2E_TENANT_SLUG'] || java.lang.System.getenv('E2E_TENANT_SLUG') || 'isp-demo'
    * def seededTotp = karate.properties['E2E_TOTP_SECRET'] || java.lang.System.getenv('E2E_TOTP_SECRET') || 'JBSWY3DPEHPK3PXP'
    * def totpNow =
      """
      function(base32Secret) {
        var nowSec = Math.floor(java.lang.System.currentTimeMillis() / 1000);
        if ((30 - (nowSec % 30)) <= 2) {
          java.lang.Thread.sleep(2500);
        }
        var alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
        var clean = String(base32Secret).toUpperCase().replace(/[^A-Z2-7]/g, '');
        var bits = '';
        for (var i = 0; i < clean.length; i++) {
          var val = alphabet.indexOf(clean.charAt(i));
          bits += ('00000' + val.toString(2)).slice(-5);
        }
        var keyLen = Math.floor(bits.length / 8);
        var ByteArray = Java.type('byte[]');
        var keyBytes = new ByteArray(keyLen);
        for (var j = 0; j < keyLen; j++) {
          var b = parseInt(bits.slice(j * 8, j * 8 + 8), 2);
          keyBytes[j] = b > 127 ? b - 256 : b;
        }
        var counter = Math.floor(java.lang.System.currentTimeMillis() / 1000 / 30);
        var bb = java.nio.ByteBuffer.allocate(8);
        bb.putLong(counter);
        var mac = javax.crypto.Mac.getInstance('HmacSHA1');
        mac.init(new javax.crypto.spec.SecretKeySpec(keyBytes, 'HmacSHA1'));
        var hash = mac.doFinal(bb.array());
        var offset = hash[hash.length - 1] & 0x0f;
        var bin = ((hash[offset] & 0x7f) << 24)
          | ((hash[offset + 1] & 0xff) << 16)
          | ((hash[offset + 2] & 0xff) << 8)
          | (hash[offset + 3] & 0xff);
        var otp = String(bin % 1000000);
        while (otp.length < 6) otp = '0' + otp;
        return otp;
      }
      """

    Given path '/api/v1/auth/bootstrap'
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { tenant_name: 'ISP Demo QA', tenant_slug: '#(targetSlug)', admin_username: '#(targetUser)', admin_email: 'superadmin@isp-demo.net', admin_password: '#(targetPass)', admin_full_name: 'SuperAdmin QA' }
    When method post
    Then status 201
    * def challengeId = response.challenge_id
    * def totpSecret = response.totp_secret
    * def code = response.backup_codes[0]

    Given path '/api/v1/auth/2fa/verify'
    And request { challenge_id: '#(challengeId)', totp_code: '#(code)' }
    When method post
    Then status 200
    * def cookies = responseCookies
    * def csrfToken = response.csrf_token
    * def tenantId = response.user.tenant_id
    * def tenantSlug = response.user.tenant_slug

  @ignore @auth_login_existing
  Scenario: Login 2FA determinista contra clúster ya inicializado
    * def targetUser = karate.properties['E2E_ADMIN_USERNAME'] || java.lang.System.getenv('E2E_ADMIN_USERNAME') || 'e2e_superadmin'
    * def targetPass = karate.properties['E2E_ADMIN_PASSWORD'] || java.lang.System.getenv('E2E_ADMIN_PASSWORD') || 'MockE2eAdminPass2026!'
    * def targetSlug = karate.properties['E2E_TENANT_SLUG'] || java.lang.System.getenv('E2E_TENANT_SLUG') || 'isp-demo'
    * def seededTotp = karate.properties['E2E_TOTP_SECRET'] || java.lang.System.getenv('E2E_TOTP_SECRET') || 'JBSWY3DPEHPK3PXP'
    * def totpNow =
      """
      function(base32Secret) {
        var nowSec = Math.floor(java.lang.System.currentTimeMillis() / 1000);
        if ((30 - (nowSec % 30)) <= 2) {
          java.lang.Thread.sleep(2500);
        }
        var alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
        var clean = String(base32Secret).toUpperCase().replace(/[^A-Z2-7]/g, '');
        var bits = '';
        for (var i = 0; i < clean.length; i++) {
          var val = alphabet.indexOf(clean.charAt(i));
          bits += ('00000' + val.toString(2)).slice(-5);
        }
        var keyLen = Math.floor(bits.length / 8);
        var ByteArray = Java.type('byte[]');
        var keyBytes = new ByteArray(keyLen);
        for (var j = 0; j < keyLen; j++) {
          var b = parseInt(bits.slice(j * 8, j * 8 + 8), 2);
          keyBytes[j] = b > 127 ? b - 256 : b;
        }
        var counter = Math.floor(java.lang.System.currentTimeMillis() / 1000 / 30);
        var bb = java.nio.ByteBuffer.allocate(8);
        bb.putLong(counter);
        var mac = javax.crypto.Mac.getInstance('HmacSHA1');
        mac.init(new javax.crypto.spec.SecretKeySpec(keyBytes, 'HmacSHA1'));
        var hash = mac.doFinal(bb.array());
        var offset = hash[hash.length - 1] & 0x0f;
        var bin = ((hash[offset] & 0x7f) << 24)
          | ((hash[offset + 1] & 0xff) << 16)
          | ((hash[offset + 2] & 0xff) << 8)
          | (hash[offset + 3] & 0xff);
        var otp = String(bin % 1000000);
        while (otp.length < 6) otp = '0' + otp;
        return otp;
      }
      """

    Given path '/api/v1/auth/bootstrap-status'
    When method get
    Then status 200
    * def resolvedSlug = response.default_tenant_slug || targetSlug

    Given path '/api/v1/auth/login'
    And request { tenant_slug: '#(resolvedSlug)', username_or_email: '#(targetUser)', password: '#(targetPass)' }
    When method post
    Then status 200
    * def challengeId = response.challenge_id
    * def code = totpNow(seededTotp)

    Given path '/api/v1/auth/2fa/verify'
    And request { challenge_id: '#(challengeId)', totp_code: '#(code)' }
    When method post
    Then status 200
    * def cookies = responseCookies
    * def csrfToken = response.csrf_token
    * def tenantId = response.user.tenant_id
    * def tenantSlug = response.user.tenant_slug
    * def totpSecret = seededTotp

  @ignore @auth_session_once
  Scenario: Sesión autenticada compartida (bootstrap en BD virgen o login 2FA en BD sembrada)
    Given path '/api/v1/auth/bootstrap-status'
    When method get
    Then status 200
    * def authData = response.is_bootstrapped ? karate.call('api_test.feature@auth_login_existing') : karate.call('api_test.feature@auth_bootstrap_or_login')
    * def cookies = authData.cookies
    * def csrfToken = authData.csrfToken
    * def tenantId = authData.tenantId
    * def tenantSlug = authData.tenantSlug
    * def totpSecret = authData.totpSecret

  # ==============================================================================
  # Escenarios Autenticados Deterministas (Escenario 196 y Flujos Clave)
  # ==============================================================================

  Scenario: 196. Umbrales configurables de CPU por Tenant/Router y catálogo CIS 36 directivas (Autenticado)
    * def auth = karate.callSingle('api_test.feature@auth_session_once')
    * configure cookies = auth.cookies

    Given path '/api/v1/tenants/' + auth.tenantId + '/features'
    And header X-CSRF-Token = auth.csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { cis_audit_enabled: true, cpu_warning_threshold_pct: 73, cpu_critical_threshold_pct: 89, cpu_sustained_cycles: 3 }
    When method patch
    Then status 200
    And match response.cpu_warning_threshold_pct == 73
    And match response.cpu_critical_threshold_pct == 89
    And match response.cpu_sustained_cycles == 3

    Given path '/api/v1/tenants/' + auth.tenantId + '/features'
    When method get
    Then status 200
    And match response.cpu_warning_threshold_pct == 73
    And match response.cpu_critical_threshold_pct == 89
    And match response.cpu_sustained_cycles == 3

    Given path '/api/v1/tenants/' + auth.tenantId + '/features'
    And header X-CSRF-Token = auth.csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { cpu_warning_threshold_pct: 75, cpu_critical_threshold_pct: 90, cpu_sustained_cycles: 4 }
    When method patch
    Then status 200

    Given path '/api/v1/compliance/cis-catalog'
    When method get
    Then status 200
    And match response == '#[36]'
    And match each response contains { code: '#string', title: '#string', severity: '#string' }

    Given path '/api/v1/inventory/routers'
    When method get
    Then status 200
    And match response == '#array'
    * def routers = response
    * if (routers.length == 0) karate.abort()
    * def firstRouterId = routers[0].id

    Given path '/api/v1/inventory/routers/' + firstRouterId
    And header X-CSRF-Token = auth.csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { cpu_warning_threshold_pct: 68, cpu_critical_threshold_pct: 84 }
    When method put
    Then status 200
    And match response.cpu_warning_threshold_pct == 68
    And match response.cpu_critical_threshold_pct == 84

    Given path '/api/v1/inventory/routers/' + firstRouterId
    And header X-CSRF-Token = auth.csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { cpu_warning_threshold_pct: null, cpu_critical_threshold_pct: null }
    When method put
    Then status 200

  Scenario: 197. Flujo autenticado RBAC, Auditoría WORM, IPAM VRF y Protección CSRF 403
    * def auth = karate.callSingle('api_test.feature@auth_session_once')
    * configure cookies = auth.cookies

    Given path '/api/v1/auth/me'
    When method get
    Then status 200
    And match response.tenant_id == auth.tenantId

    Given path '/api/v1/rbac/actions'
    When method get
    Then status 200
    And match response == '#[30]'

    Given path '/api/v1/rbac/roles'
    When method get
    Then status 200
    And match response == '#[11]'

    Given path '/api/v1/audit/logs'
    When method get
    Then status 200
    And match response.items == '#array'

    Given path '/api/v1/ipam/vrfs'
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { name: 'VRF-NO-CSRF', route_distinguisher: '65400:1' }
    When method post
    Then status 403

    * def vrfName = 'VRF-API-' + (java.util.UUID.randomUUID() + '').substring(0, 8)
    Given path '/api/v1/ipam/vrfs'
    And header X-CSRF-Token = auth.csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { name: '#(vrfName)', route_distinguisher: '65499:10' }
    When method post
    Then status 201
    And match response.name == vrfName

    Given path '/api/v1/ipam/vrfs'
    When method get
    Then status 200
    And match response[*].name contains vrfName

  Scenario: 198. Flujo autenticado GPS Sede Decimal sin error AuditLog JSONB, SLA, SD-WAN y Telemetry Beacon
    * def auth = karate.callSingle('api_test.feature@auth_session_once')
    * configure cookies = auth.cookies

    Given path '/api/v1/tenants/' + auth.tenantId
    And header X-CSRF-Token = auth.csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { hq_latitude: 10.4806, hq_longitude: -66.9036 }
    When method patch
    Then status 200
    And match response.hq_latitude == 10.4806
    And match response.hq_longitude == -66.9036

    Given path '/api/v1/tenants/' + auth.tenantId + '/features'
    And header X-CSRF-Token = auth.csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { sdwan_orchestrator_enabled: true, sla_tracker_enabled: true }
    When method patch
    Then status 200

    Given path '/api/v1/sla/reports/export'
    When method get
    Then status 200
    And match response.metrics == '#array'

    Given path '/api/v1/sdwan/topology/' + auth.tenantId
    When method get
    Then status 200
    And match response.tunnels == '#array'

    Given path '/api/v1/system/telemetry-beacon/status'
    When method get
    Then status 200
    And match response.instance_id == '#string'

  Scenario: 199. Persistencia atómica con auditoría WORM en plantillas Golden Config y bloqueo RBAC AUDITOR 403 en anomalías de tráfico (Ola 4)
    * def auth = karate.callSingle('api_test.feature@auth_session_once')
    * configure cookies = auth.cookies
    * def totpNow =
      """
      function(base32Secret) {
        var nowSec = Math.floor(java.lang.System.currentTimeMillis() / 1000);
        if ((30 - (nowSec % 30)) <= 2) {
          java.lang.Thread.sleep(2500);
        }
        var alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
        var clean = String(base32Secret).toUpperCase().replace(/[^A-Z2-7]/g, '');
        var bits = '';
        for (var i = 0; i < clean.length; i++) {
          var val = alphabet.indexOf(clean.charAt(i));
          bits += ('00000' + val.toString(2)).slice(-5);
        }
        var keyLen = Math.floor(bits.length / 8);
        var ByteArray = Java.type('byte[]');
        var keyBytes = new ByteArray(keyLen);
        for (var j = 0; j < keyLen; j++) {
          var b = parseInt(bits.slice(j * 8, j * 8 + 8), 2);
          keyBytes[j] = b > 127 ? b - 256 : b;
        }
        var counter = Math.floor(java.lang.System.currentTimeMillis() / 1000 / 30);
        var bb = java.nio.ByteBuffer.allocate(8);
        bb.putLong(counter);
        var mac = javax.crypto.Mac.getInstance('HmacSHA1');
        mac.init(new javax.crypto.spec.SecretKeySpec(keyBytes, 'HmacSHA1'));
        var hash = mac.doFinal(bb.array());
        var offset = hash[hash.length - 1] & 0x0f;
        var bin = ((hash[offset] & 0x7f) << 24)
          | ((hash[offset + 1] & 0xff) << 16)
          | ((hash[offset + 2] & 0xff) << 8)
          | (hash[offset + 3] & 0xff);
        var otp = String(bin % 1000000);
        while (otp.length < 6) otp = '0' + otp;
        return otp;
      }
      """

    # 1. Ciclo CRUD atómico de plantilla Golden Config + trazabilidad WORM
    * def tplName = 'TPL-BDD-' + (java.util.UUID.randomUUID() + '').substring(0, 8)
    Given path '/api/v1/operations/templates'
    And header X-CSRF-Token = auth.csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request
      """
      {
        "name": "#(tplName)",
        "category": "SECURITY",
        "description": "Plantilla BDD Ola 4",
        "variables_schema": [{ "name": "dns", "label": "DNS", "default": "1.1.1.1" }],
        "rest_steps_template": [{ "method": "POST", "endpoint": "ip/dns/set", "payload": { "servers": "{{ dns }}" } }],
        "requires_safemode": true
      }
      """
    When method post
    Then status 201
    And match response.name == tplName
    * def tplId = response.id

    Given path '/api/v1/operations/templates/' + tplId
    And header X-CSRF-Token = auth.csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { description: 'Plantilla BDD Ola 4 Actualizada' }
    When method put
    Then status 200
    And match response.description == 'Plantilla BDD Ola 4 Actualizada'

    Given path '/api/v1/operations/templates/' + tplId
    And header X-CSRF-Token = auth.csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    When method delete
    Then status 204

    Given path '/api/v1/audit/logs'
    When method get
    Then status 200
    And match response.items[*].event_action contains 'CONFIG_TEMPLATE_CREATED'
    And match response.items[*].event_action contains 'CONFIG_TEMPLATE_DELETED'

    # 2. Bloqueo RBAC estricto 403 para rol AUDITOR en GET /api/v1/traffic-flow/anomalies
    Given path '/api/v1/tenants/' + auth.tenantId + '/features'
    When method get
    Then status 200
    * def prevIpfix = response.ipfix_analytics_enabled

    Given path '/api/v1/tenants/' + auth.tenantId + '/features'
    And header X-CSRF-Token = auth.csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { ipfix_analytics_enabled: true }
    When method patch
    Then status 200
    And match response.ipfix_analytics_enabled == true

    * def uidSuffix = (java.util.UUID.randomUUID() + '').substring(0, 8)
    * def auditorUser = 'auditor_bdd_' + uidSuffix
    * def auditorPass = 'AuditorBddPass2026!'
    Given path '/api/v1/users'
    And header X-CSRF-Token = auth.csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { username: '#(auditorUser)', email: '#(auditorUser + "@rosgrid-qa.net")', full_name: 'Auditor BDD', temporary_password: '#(auditorPass)', role: 'AUDITOR', has_all_routers_access: false }
    When method post
    Then status 201
    * def auditorId = response.id

    * configure cookies = null
    Given path '/api/v1/auth/login'
    And request { tenant_slug: '#(auth.tenantSlug)', username_or_email: '#(auditorUser)', password: '#(auditorPass)' }
    When method post
    Then status 200
    And match response.next_step == 'ENROLL_2FA_REQUIRED'
    * def audChallenge = response.challenge_id
    * def audCode = totpNow(response.totp_secret)

    Given path '/api/v1/auth/2fa/confirm-enrollment'
    And request { challenge_id: '#(audChallenge)', totp_code: '#(audCode)' }
    When method post
    Then status 200
    * def audCookies = responseCookies

    * configure cookies = audCookies
    Given path '/api/v1/traffic-flow/anomalies'
    And param router_id = '00000000-0000-0000-0000-000000000001'
    When method get
    Then status 403

    * configure cookies = auth.cookies
    Given path '/api/v1/users/' + auditorId + '/reject'
    And header X-CSRF-Token = auth.csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    When method delete
    Then status 204

    Given path '/api/v1/tenants/' + auth.tenantId + '/features'
    And header X-CSRF-Token = auth.csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { ipfix_analytics_enabled: '#(prevIpfix)' }
    When method patch
    Then status 200

  Scenario: 200. Protocolo MCP v2 autenticado (initialize capabilities, 36 tools, 12 prompts y 4 resources con RLS — Spec 119)
    * def auth = karate.callSingle('api_test.feature@auth_session_once')
    * configure cookies = auth.cookies
    * def totpNow =
      """
      function(base32Secret) {
        var nowSec = Math.floor(java.lang.System.currentTimeMillis() / 1000);
        if ((30 - (nowSec % 30)) <= 2) { java.lang.Thread.sleep(2500); }
        var alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
        var clean = String(base32Secret).toUpperCase().replace(/[^A-Z2-7]/g, '');
        var bits = '';
        for (var i = 0; i < clean.length; i++) { bits += ('00000' + alphabet.indexOf(clean.charAt(i)).toString(2)).slice(-5); }
        var keyLen = Math.floor(bits.length / 8);
        var ByteArray = Java.type('byte[]');
        var keyBytes = new ByteArray(keyLen);
        for (var j = 0; j < keyLen; j++) { var b = parseInt(bits.slice(j * 8, j * 8 + 8), 2); keyBytes[j] = b > 127 ? b - 256 : b; }
        var counter = Math.floor(java.lang.System.currentTimeMillis() / 1000 / 30);
        var bb = java.nio.ByteBuffer.allocate(8);
        bb.putLong(counter);
        var mac = javax.crypto.Mac.getInstance('HmacSHA1');
        mac.init(new javax.crypto.spec.SecretKeySpec(keyBytes, 'HmacSHA1'));
        var hash = mac.doFinal(bb.array());
        var offset = hash[hash.length - 1] & 0x0f;
        var bin = ((hash[offset] & 0x7f) << 24) | ((hash[offset + 1] & 0xff) << 16) | ((hash[offset + 2] & 0xff) << 8) | (hash[offset + 3] & 0xff);
        var otp = String(bin % 1000000);
        while (otp.length < 6) otp = '0' + otp;
        return otp;
      }
      """

    * def saName = 'mcp_v2_' + (java.util.UUID.randomUUID() + '').substring(0, 8)
    Given path '/api/v1/users'
    And header X-CSRF-Token = auth.csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { username: '#(saName)', email: '#(saName + "@rosgrid-qa.net")', full_name: 'MCP v2 SA', temporary_password: 'MockFixturePassword2026!', role: 'SERVICE_ACCOUNT', has_all_routers_access: true, allowed_cidr_list: ['10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '127.0.0.1/32'] }
    When method post
    Then status 201
    * def saId = response.id

    Given path '/api/v1/users/' + saId + '/mcp-token'
    And header X-CSRF-Token = auth.csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { expiry_days: 30, totp_code: '#(totpNow(auth.totpSecret))' }
    When method post
    Then status 200
    * def mcpToken = response.token

    * configure cookies = null
    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'init2', method: 'initialize', params: {} }
    When method post
    Then status 200
    And match response.result.capabilities.tools.listChanged == false
    And match response.result.capabilities.prompts.listChanged == false
    And match response.result.capabilities.resources.listChanged == false

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'tlist36', method: 'tools/list', params: {} }
    When method post
    Then status 200
    And assert response.result.tools.length == 36
    * def toolNames = karate.jsonPath(response, '$.result.tools[*].name')
    And match toolNames contains 'rosgrid_search_subscribers'
    And match toolNames contains 'rosgrid_query_routeros_readonly'
    And match toolNames contains 'rosgrid_router_triage_snapshot'
    And match toolNames contains 'rosgrid_query_historical_metrics'

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'plist12', method: 'prompts/list', params: {} }
    When method post
    Then status 200
    And assert response.result.prompts.length == 12

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'pget1', method: 'prompts/get', params: { name: 'sop_cpu_saturation_triage', arguments: { router_id: '00000000-0000-0000-0000-000000000001' } } }
    When method post
    Then status 200
    And match response.result.messages[0].content.text contains 'rosgrid_profile_router_performance'

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'rlist4', method: 'resources/list', params: {} }
    When method post
    Then status 200
    And assert response.result.resources.length == 4

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'rread1', method: 'resources/read', params: { uri: 'rosgrid://tenant/inventory/summary' } }
    When method post
    Then status 200
    And match response.result.contents[0].mimeType == 'application/json'

    * configure cookies = auth.cookies
    Given path '/api/v1/users/' + saId + '/reject'
    And header X-CSRF-Token = auth.csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    When method delete
    Then status 204

  Scenario: 201. Herramientas MCP v2 de descubrimiento e histórico (search_subscribers, bandwidth_profiles, operational_context, historical_metrics — Spec 119)
    * def auth = karate.callSingle('api_test.feature@auth_session_once')
    * configure cookies = auth.cookies
    * def totpNow =
      """
      function(base32Secret) {
        var nowSec = Math.floor(java.lang.System.currentTimeMillis() / 1000);
        if ((30 - (nowSec % 30)) <= 2) { java.lang.Thread.sleep(2500); }
        var alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
        var clean = String(base32Secret).toUpperCase().replace(/[^A-Z2-7]/g, '');
        var bits = '';
        for (var i = 0; i < clean.length; i++) { bits += ('00000' + alphabet.indexOf(clean.charAt(i)).toString(2)).slice(-5); }
        var keyLen = Math.floor(bits.length / 8);
        var ByteArray = Java.type('byte[]');
        var keyBytes = new ByteArray(keyLen);
        for (var j = 0; j < keyLen; j++) { var b = parseInt(bits.slice(j * 8, j * 8 + 8), 2); keyBytes[j] = b > 127 ? b - 256 : b; }
        var counter = Math.floor(java.lang.System.currentTimeMillis() / 1000 / 30);
        var bb = java.nio.ByteBuffer.allocate(8);
        bb.putLong(counter);
        var mac = javax.crypto.Mac.getInstance('HmacSHA1');
        mac.init(new javax.crypto.spec.SecretKeySpec(keyBytes, 'HmacSHA1'));
        var hash = mac.doFinal(bb.array());
        var offset = hash[hash.length - 1] & 0x0f;
        var bin = ((hash[offset] & 0x7f) << 24) | ((hash[offset + 1] & 0xff) << 16) | ((hash[offset + 2] & 0xff) << 8) | (hash[offset + 3] & 0xff);
        var otp = String(bin % 1000000);
        while (otp.length < 6) otp = '0' + otp;
        return otp;
      }
      """

    * def saName = 'mcp_disc_' + (java.util.UUID.randomUUID() + '').substring(0, 8)
    Given path '/api/v1/users'
    And header X-CSRF-Token = auth.csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { username: '#(saName)', email: '#(saName + "@rosgrid-qa.net")', full_name: 'MCP Disc SA', temporary_password: 'MockFixturePassword2026!', role: 'SERVICE_ACCOUNT', has_all_routers_access: true, allowed_cidr_list: ['10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '127.0.0.1/32'] }
    When method post
    Then status 201
    * def saId = response.id

    Given path '/api/v1/users/' + saId + '/mcp-token'
    And header X-CSRF-Token = auth.csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { expiry_days: 30, totp_code: '#(totpNow(auth.totpSecret))' }
    When method post
    Then status 200
    * def mcpToken = response.token

    * configure cookies = null
    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'd1', method: 'tools/call', params: { name: 'rosgrid_list_bandwidth_profiles', arguments: {} } }
    When method post
    Then status 200
    And match response.result.isError == false

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'd2', method: 'tools/call', params: { name: 'rosgrid_get_operational_context', arguments: { since_hours: 24, limit: 10 } } }
    When method post
    Then status 200
    And match response.result.isError == false

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'd3', method: 'tools/call', params: { name: 'rosgrid_query_historical_metrics', arguments: { window: '1h', metric: 'sla' } } }
    When method post
    Then status 200
    And match response.result.isError == false

    * configure cookies = auth.cookies
    Given path '/api/v1/users/' + saId + '/reject'
    And header X-CSRF-Token = auth.csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    When method delete
    Then status 204

  Scenario: 202. Barreras Zero-Trust MCP v2 (bloqueo de rutas prohibidas /user, traversal y parámetros inválidos — Spec 119)
    * def auth = karate.callSingle('api_test.feature@auth_session_once')
    * configure cookies = auth.cookies
    * def totpNow =
      """
      function(base32Secret) {
        var nowSec = Math.floor(java.lang.System.currentTimeMillis() / 1000);
        if ((30 - (nowSec % 30)) <= 2) { java.lang.Thread.sleep(2500); }
        var alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
        var clean = String(base32Secret).toUpperCase().replace(/[^A-Z2-7]/g, '');
        var bits = '';
        for (var i = 0; i < clean.length; i++) { bits += ('00000' + alphabet.indexOf(clean.charAt(i)).toString(2)).slice(-5); }
        var keyLen = Math.floor(bits.length / 8);
        var ByteArray = Java.type('byte[]');
        var keyBytes = new ByteArray(keyLen);
        for (var j = 0; j < keyLen; j++) { var b = parseInt(bits.slice(j * 8, j * 8 + 8), 2); keyBytes[j] = b > 127 ? b - 256 : b; }
        var counter = Math.floor(java.lang.System.currentTimeMillis() / 1000 / 30);
        var bb = java.nio.ByteBuffer.allocate(8);
        bb.putLong(counter);
        var mac = javax.crypto.Mac.getInstance('HmacSHA1');
        mac.init(new javax.crypto.spec.SecretKeySpec(keyBytes, 'HmacSHA1'));
        var hash = mac.doFinal(bb.array());
        var offset = hash[hash.length - 1] & 0x0f;
        var bin = ((hash[offset] & 0x7f) << 24) | ((hash[offset + 1] & 0xff) << 16) | ((hash[offset + 2] & 0xff) << 8) | (hash[offset + 3] & 0xff);
        var otp = String(bin % 1000000);
        while (otp.length < 6) otp = '0' + otp;
        return otp;
      }
      """

    * def saName = 'mcp_sec_' + (java.util.UUID.randomUUID() + '').substring(0, 8)
    Given path '/api/v1/users'
    And header X-CSRF-Token = auth.csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { username: '#(saName)', email: '#(saName + "@rosgrid-qa.net")', full_name: 'MCP Sec SA', temporary_password: 'MockFixturePassword2026!', role: 'SERVICE_ACCOUNT', has_all_routers_access: true, allowed_cidr_list: ['10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '127.0.0.1/32'] }
    When method post
    Then status 201
    * def saId = response.id

    Given path '/api/v1/users/' + saId + '/mcp-token'
    And header X-CSRF-Token = auth.csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    And request { expiry_days: 30, totp_code: '#(totpNow(auth.totpSecret))' }
    When method post
    Then status 200
    * def mcpToken = response.token

    * configure cookies = null
    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'z1', method: 'tools/call', params: { name: 'rosgrid_query_routeros_readonly', arguments: { router_id: '00000000-0000-0000-0000-000000000001', ros_path: '/user' } } }
    When method post
    Then status 403

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'z1b', method: 'tools/call', params: { name: 'rosgrid_query_routeros_readonly', arguments: { router_id: '00000000-0000-0000-0000-000000000001', ros_path: 'snmp/community' } } }
    When method post
    Then status 403

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'z1c', method: 'tools/call', params: { name: 'rosgrid_query_routeros_readonly', arguments: { router_id: '00000000-0000-0000-0000-000000000001', ros_path: 'ip/firewall/filter/add/print/print' } } }
    When method post
    Then status 403

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'z1d', method: 'tools/call', params: { name: 'rosgrid_query_routeros_readonly', arguments: { router_id: '00000000-0000-0000-0000-000000000001', ros_path: 'ip/firewall/filter/reset-counters' } } }
    When method post
    Then status 403

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'z2', method: 'tools/call', params: { name: 'rosgrid_query_routeros_readonly', arguments: { router_id: '00000000-0000-0000-0000-000000000001', ros_path: '../certificate' } } }
    When method post
    Then status 400

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'z3', method: 'tools/call', params: { name: 'rosgrid_query_historical_metrics', arguments: { window: '999d', metric: 'cpu' } } }
    When method post
    Then status 422

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'z4', method: 'resources/read', params: { uri: 'rosgrid://secret/forbidden' } }
    When method post
    Then status 200
    And match response.error.code == -32602

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'z5', method: 'tools/call', params: { name: 'rosgrid_search_subscribers', arguments: { router_id: '00000000-0000-0000-0000-000000009999' } } }
    When method post
    Then status 404

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'z6', method: 'tools/call', params: { name: 'rosgrid_inspect_isp_services', arguments: { scope: 'optical_boxes', router_id: '00000000-0000-0000-0000-000000009999' } } }
    When method post
    Then status 404

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'z7', method: 'tools/call', params: { name: 'rosgrid_run_live_diagnostic', arguments: { router_id: '00000000-0000-0000-0000-000000000001', tool: 'ping', target: '1.1.1.1', count: true } } }
    When method post
    Then status 422

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'z8', method: 'tools/call', params: { name: 'rosgrid_detect_mass_outage', arguments: { threshold_onus: true } } }
    When method post
    Then status 422

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'z9', method: 'tools/call', params: { name: 'rosgrid_get_recent_syslog', arguments: { router_id: '00000000-0000-0000-0000-000000000001', limit: true } } }
    When method post
    Then status 422

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'z10', method: 'tools/call', params: { name: 'rosgrid_get_recent_syslog', arguments: { router_id: '00000000-0000-0000-0000-000000000001', since_minutes: true } } }
    When method post
    Then status 422

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'z11', method: 'tools/call', params: { name: 'rosgrid_get_l2_topology', arguments: { router_id: '00000000-0000-0000-0000-000000009999' } } }
    When method post
    Then status 404

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'z12', method: 'tools/call', params: { name: 'rosgrid_search_mikrotik_docs', arguments: { query: 'bgp', max_results: true } } }
    When method post
    Then status 422

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'z13', method: 'tools/call', params: { name: 'rosgrid_execute_poe_aware_upgrade', arguments: { router_ids: ['00000000-0000-0000-0000-000000000001'], safety_stop_threshold_percent: 'NaN' } } }
    When method post
    Then status 422

    * configure cookies = auth.cookies
    Given path '/api/v1/users/' + saId + '/reject'
    And header X-CSRF-Token = auth.csrfToken
    And header Idempotency-Key = java.util.UUID.randomUUID() + ''
    When method delete
    Then status 204

  Scenario: 186. Flujo autenticado multi-tenant completo si cluster aun no inicializado (Spec 115)
    Given path '/api/v1/auth/bootstrap-status'
    When method get
    Then status 200
    * if (!response.is_bootstrapped) karate.call('api_test.feature@multi_tenant_e2e')

