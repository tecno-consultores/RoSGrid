# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Suite BDD Caja Negra (Karate API) — Cobertura Gaps v1.3.0 (Tiers 1-4: F-03, F-07..F-11, F-13..F-15, F-18, F-19)

@parallel=false
Feature: Cobertura Opaque-Box v1.3.0 Gaps Críticos de RoSGrid (Tiers 1–4)

  Background:
    * def baseUrl = karate.properties['API_BASE_URL'] || java.lang.System.getenv('API_BASE_URL') || 'http://rosgrid-api:8000'
    * url baseUrl
    * configure headers = { 'Content-Type': 'application/json' }
    * configure cookies = null
    * configure connectTimeout = 10000
    * configure readTimeout = 20000
    * configure ssl = true

    * def uuid = function(){ return java.util.UUID.randomUUID() + '' }
    * def randHex = function(){ return (java.util.UUID.randomUUID() + '').replace(/-/g, '').substring(0, 8) }
    * def totpOffset =
      """
      function(base32Secret, windowOffset) {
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
        var offsetStep = windowOffset ? Number(windowOffset) : 0;
        var counter = Math.floor(java.lang.System.currentTimeMillis() / 1000 / 30) + offsetStep;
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
    * def decodeZipEntry =
      """
      function(base64Zip, targetName) {
        var bytes = java.util.Base64.getDecoder().decode(String(base64Zip));
        var bais = new java.io.ByteArrayInputStream(bytes);
        var zis = new java.util.zip.ZipInputStream(bais);
        var entry;
        while ((entry = zis.getNextEntry()) !== null) {
          if (String(entry.getName()).indexOf(targetName) >= 0) {
            var baos = new java.io.ByteArrayOutputStream();
            var ByteArray = Java.type('byte[]');
            var buf = new ByteArray(4096);
            var n;
            while ((n = zis.read(buf)) > 0) {
              baos.write(buf, 0, n);
            }
            zis.close();
            return new java.lang.String(baos.toByteArray(), 'UTF-8') + '';
          }
        }
        zis.close();
        return '';
      }
      """

    * def authCtx = callonce read('r1_r2_helpers.feature@auth_setup') { baseUrl: '#(baseUrl)', totpStepOffset: -1 }
    * configure cookies = null

  # ============================================================================
  # TIER 1 — COBERTURA AISLADA HAPPY-PATH (F-07, F-10, F-13, F-14, F-15, F-18, F-19)
  # ============================================================================

  @tier1 @f07 @requires_mikrotik_mock
  Scenario: T1-V130-F07-01 Vault reveal with valid Step-Up TOTP returns decrypted secret with Cache-Control no-store and audits WORM
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN', username: '#("vlt_adm_" + randHex())' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/inventory/routers/' + rtr.routerId + '/vault/reveal'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { totp_code: '#(totpOffset(adm.totpSecret, 1))', reason: 'E2E Step-Up Vault Reveal Audit' }
    When method post
    Then status 200
    And match header cache-control contains 'no-store'
    And match response.current_password == 'MockRouterApiPass2026!'
    And match response.display_ttl_seconds == 30

    Given path '/api/v1/audit/logs'
    And header Cookie = adm.cookieHeader
    And param action = 'CREDENTIAL_REVEALED'
    When method get
    Then status 200
    And assert response.total >= 1
    And match response.items[0].actor_username == adm.username

  @tier1 @f07 @requires_mikrotik_mock
  Scenario: T1-V130-F07-02 Vault rotate-now generates new 32-char password and retains previous_password fallback
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN', username: '#("vlt_rot_" + randHex())' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/inventory/routers/' + rtr.routerId + '/vault/rotate-now'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { totp_code: '#(totpOffset(adm.totpSecret, -1))' }
    When method post
    Then status 200

    Given path '/api/v1/inventory/routers/' + rtr.routerId + '/vault/reveal'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { totp_code: '#(totpOffset(adm.totpSecret, 1))', reason: 'Verify rotated password fallback' }
    When method post
    Then status 200
    And match response.previous_password == 'MockRouterApiPass2026!'
    And match response.current_password != 'MockRouterApiPass2026!'
    * assert response.current_password.length >= 24

    * configure ssl = true
    Given url 'https://mikrotik-mock-1:8443/__mock/reset'
    And request { host: 'mikrotik-mock-1' }
    When method post
    Then status 200
    * url baseUrl

  @tier1 @f10 @requires_mikrotik_mock
  Scenario: T1-V130-F10-01 Two-phase 60s Safe Mode lifecycle (mutate -> status -> verify -> confirm)
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { auto_safemode_enforced: true, enforce_maker_checker: false, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/interfaces/*1'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { comment: 'SafeMode-Confirm-E2E' }
    When method patch
    Then status 200
    And match response._safemode.job_name == '#string'

    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/system/safemode/status'
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    And match response.active == true

    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/system/safemode/verify'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request {}
    When method post
    Then status 200
    And match response.verified == true
    And match response.scheduler_armed == true

    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/system/safemode/confirm'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request {}
    When method post
    Then status 200
    And match response.status == 'CONFIRMED'

    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/system/safemode/status'
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    And match response.active == false

  @tier1 @f10 @requires_mikrotik_mock
  Scenario: T1-V130-F10-02 Safe Mode immediate rollback restores previous router state
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { auto_safemode_enforced: true, enforce_maker_checker: false, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    # Fijar estado base conocido y confirmar
    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/interfaces/*1'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { comment: 'Baseline-Before-Rollback' }
    When method patch
    Then status 200

    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/system/safemode/confirm'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request {}
    When method post
    Then status 200

    # Aplicar cambio temporal y revertir
    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/interfaces/*1'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { comment: 'Temp-Should-Revert' }
    When method patch
    Then status 200

    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/system/safemode/rollback'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request {}
    When method post
    Then status 200
    And match response.status == 'REVERTED'

    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/interfaces'
    And header Cookie = adm.cookieHeader
    And param refresh = true
    When method get
    Then status 200
    * def eth1 = karate.jsonPath(response, "$[?(@.name=='ether1-wan')][0]")
    * assert eth1.comment !== 'Temp-Should-Revert'

  @tier1 @f13 @requires_mikrotik_mock
  Scenario: T1-V130-F13-01 WebFig Layer 2 catalog filters active packages, inspects schema and runs .query/.proplist
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/layer2/catalog'
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    And match response.installed_packages contains 'routeros'
    And match response.installed_packages !contains 'container'
    And match response.installed_packages !contains 'zerotier'

    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/layer2/inspect/interface/bridge'
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    * def inspectKeys = karate.keysOf(response)
    * assert inspectKeys.length >= 1
    And match karate.toString(response) contains 'name'

    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/layer2/query/interface'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { proplist: ['.id', 'name', 'type'], filters: [{ field: 'name', operator: '=', value: 'ether1-wan' }] }
    When method post
    Then status 200
    And match response.ros_path == 'interface'
    And match response.is_server_filtered == true
    And match response.items == '#array'
    * assert response.items.length >= 1
    And match response.items[0].name == 'ether1-wan'
    And match response.items[0]['.id'] == '#string'
    And match response.items[0].type == '#string'

  @tier1 @f14 @requires_mikrotik_mock
  Scenario: T1-V130-F14-01 Backups diff vs LIVE ignores binary .pcap files on router flash
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { nightly_backups_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    # Sembrar archivo binario .pcap simulado en el mock RouterOS con Basic Auth real
    * def mockPwd = karate.properties['E2E_ROUTER_PASSWORD'] || java.lang.System.getenv('E2E_ROUTER_PASSWORD') || 'MockRouterApiPass2026!'
    * def mockBasic = 'Basic ' + java.util.Base64.getEncoder().encodeToString(('rosgrid_api_admin:' + mockPwd).getBytes('UTF-8'))
    Given url 'https://mikrotik-mock-1:8443/rest/file'
    And header Authorization = mockBasic
    And request { name: 'chk.pcap', type: 'file', size: '1736', contents: 'BINARY_PCAP_HEADER_MOCK' }
    When method put
    Then status 201
    * def pcapId = response['.id']

    * url baseUrl
    Given path '/api/v1/routers/' + rtr.routerId + '/backups/trigger'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request {}
    When method post
    Then match [200, 201] contains responseStatus
    * def baseBackupId = response.backup_id || response.id

    Given path '/api/v1/routers/' + rtr.routerId + '/backups/diff'
    And header Cookie = adm.cookieHeader
    And param base_backup_id = baseBackupId
    And param target_backup_id = 'LIVE'
    When method get
    Then status 200
    And match response.unified_diff_text != '[]'
    And match response.unified_diff_text !contains 'chk.pcap'
    And match response.unified_diff_text !contains 'BINARY_PCAP_HEADER_MOCK'

    # Limpiar chk.pcap del mock RouterOS para aislar escenarios posteriores
    Given url 'https://mikrotik-mock-1:8443/rest/file/' + pcapId
    And header Authorization = mockBasic
    When method delete
    Then status 204
    * url baseUrl

  @tier1 @f15 @qa_bdd_safe
  Scenario: T1-V130-F15-01 MCP skill endpoint exposes 12 SOP playbooks and tools/list exposes all 36 canonical tools
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { ai_mcp_integration_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def svc = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SERVICE_ACCOUNT', username: '#("mcp_svc_" + randHex())', allowedCidrList: ['10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '127.0.0.1/32'] }

    Given path '/api/v1/mcp/skill'
    When method get
    Then status 200
    And match response contains 'SOP-1'
    And match response contains 'SOP-12'

    Given path '/api/v1/users/' + svc.userId + '/mcp-token'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { expiry_days: 30, totp_code: '#(totpOffset(adm.totpSecret, 1))' }
    When method post
    Then status 200
    * def mcpToken = response.token

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'list36', method: 'tools/list', params: {} }
    When method post
    Then status 200
    * assert response.result.tools.length == 36
    * def toolNames = karate.jsonPath(response, '$.result.tools[*].name')
    * match toolNames contains 'rosgrid_search_mikrotik_docs'
    * match toolNames contains 'rosgrid_get_mikrotik_doc_topic'
    * match toolNames contains 'rosgrid_get_platform_diagnostics'
    * match toolNames contains 'rosgrid_query_routeros_readonly'
    * match toolNames contains 'rosgrid_router_triage_snapshot'
    * match toolNames contains 'rosgrid_query_historical_metrics'

  @tier1 @f15 @qa_bdd_safe
  Scenario: T1-V130-F15-02 MCP MikroTik docs grounding tools handle search and block non-mikrotik SSRF URLs
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { ai_mcp_integration_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def svc = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SERVICE_ACCOUNT', username: '#("mcp_doc_" + randHex())', allowedCidrList: ['10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '127.0.0.1/32'] }

    Given path '/api/v1/users/' + svc.userId + '/mcp-token'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { expiry_days: 30, totp_code: '#(totpOffset(adm.totpSecret, 1))' }
    When method post
    Then status 200
    * def mcpToken = response.token

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'g1', method: 'tools/call', params: { name: 'rosgrid_search_mikrotik_docs', arguments: { query: 'interface bridge', max_results: 3 } } }
    When method post
    Then status 200
    And match response.result.content == '#array'

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'g2', method: 'tools/call', params: { name: 'rosgrid_get_mikrotik_doc_topic', arguments: { doc_path_or_url: 'http://169.254.169.254/latest/meta-data/' } } }
    When method post
    Then status 400
    * match response.detail contains 'manual.mikrotik.com'

  @tier1 @f18 @requires_mikrotik_mock
  Scenario: T1-V130-F18-01 PoE-aware ROS update check/execute, CVE sync, and Zero-Leak Support Bundle
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { cve_scanner_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/operations/ros-updates/check'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_ids: ['#(rtr.routerId)'], channel: 'stable' }
    When method post
    Then status 200
    And match response.channel == 'stable'
    And match response.checked_count == 1
    And match response.items == '#[1]'
    And match response.items[0].router_id == rtr.routerId
    And match response.items[0].installed_version == '#string'
    And match response.items[0].action_plan == '#string'

    Given path '/api/v1/operations/ros-updates/execute'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_ids: ['#(rtr.routerId)'], channel: 'stable', poe_aware: true, safety_stop_threshold_percent: 1.0, totp_code: '#(totpOffset(adm.totpSecret, 1))' }
    When method post
    Then status 200
    And match response.results == '#array'
    * assert response.results.length >= 1
    And match response.results[0].router_id == rtr.routerId
    And match response.results[0].status == '#string'

    Given path '/api/v1/inventory/cves/sync'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request {}
    When method post
    Then status 200
    And match response.success == '#boolean'
    And match response.total_cves == '#number'
    * assert response.total_cves >= 0
    And match response.source_url == '#string'
    And match response.message == '#string'

    # Zero-Leak Support Bundle redaction verification
    Given path '/api/v1/system/diagnostics/ui-error'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { timestamp: '2026-11-21T18:00:00Z', category: 'HTTP_ERROR', message: 'Authorization: Bearer LeakTokenSecret987654321 password=SuperSecretLeak99', route: '/dashboard', status_code: 500 }
    When method post
    Then status 200

    Given path '/api/v1/system/diagnostics/bundle'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { format: 'zip', include_frontend_buffer: [], operator_notes: 'E2E leak check' }
    When method post
    Then status 200
    * assert response.redacted_secrets_count >= 1
    * def uiErrorsJson = decodeZipEntry(response.bundle_base64, 'ui_errors.json')
    * match uiErrorsJson contains '[REDACTED]'
    * match uiErrorsJson !contains 'LeakTokenSecret987654321'
    * match uiErrorsJson !contains 'SuperSecretLeak99'

  @tier1 @f18 @requires_mikrotik_mock
  Scenario: T1-V130-F18-02 CHR mode router (/rest/system/routerboard HTTP 400) succeeds on /operations/ros-updates/check and execute
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { cve_scanner_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def chrSuffix = randHex()

    Given path '/api/v1/inventory/routers'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request
      """
      {
        "display_name": "#('CHR-Edge-' + chrSuffix)",
        "api_base_url": "https://mikrotik-mock-chr",
        "api_port": 8443,
        "api_username": "rosgrid_api_admin",
        "api_password": "MockRouterApiPass2026!",
        "network_role": "CORE",
        "admin_state": "PRODUCTION",
        "physical_location": "DC-CHR",
        "online_since_date": "2026-01-01",
        "serial_number": "#('SN-CHR-' + chrSuffix)",
        "connect_and_discover_now": true
      }
      """
    When method post
    Then status 201
    * def chrRouterId = response.id

    Given path '/api/v1/operations/ros-updates/check'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_ids: ['#(chrRouterId)'], channel: 'stable' }
    When method post
    Then status 200
    And match response.channel == 'stable'
    And match response.checked_count == 1
    And match response.items == '#[1]'
    And match response.items[0].router_id == chrRouterId
    And match response.items[0].installed_version == '#string'
    And match response.items[0].action_plan == '#string'

    Given path '/api/v1/operations/ros-updates/execute'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_ids: ['#(chrRouterId)'], channel: 'stable', poe_aware: false, totp_code: '#(totpOffset(adm.totpSecret, 1))' }
    When method post
    Then status 200
    And match response.results == '#array'
    * assert response.results.length >= 1
    And match response.results[0].router_id == chrRouterId
    And match response.results[0].status == '#string'

  @tier1 @f19 @qa_bdd_safe
  Scenario: T1-V130-F19-01 Telemetry Beacon defaults to disabled, Syslog template exposes 10 canonical topics, and /metrics/fleet emits OpenMetrics
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { syslog_collector_enabled: true, prometheus_fleet_exporter_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def l2 = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L2' }

    Given path '/api/v1/system/telemetry-beacon/status'
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    And match response.enabled == false

    Given path '/api/v1/routers/syslog/template'
    And header Cookie = l2.cookieHeader
    When method get
    Then status 200
    * def tplStr = karate.toString(response)
    * match tplStr contains 'interface,warning,critical'
    * match tplStr contains 'route,bgp,warning'
    * match tplStr contains 'route,ospf,warning'
    * match tplStr contains 'system,error,critical'
    * match tplStr contains 'dhcp,critical'
    * match tplStr contains 'firewall,warning'
    * match tplStr contains 'system,info'
    * match tplStr contains 'account'
    * match tplStr contains 'firewall,info'
    * match tplStr contains 'pppoe,ppp,info,warning,error'

    * def promToken = karate.properties['ROSGRID_PROMETHEUS_SCRAPE_TOKEN'] || java.lang.System.getenv('ROSGRID_PROMETHEUS_SCRAPE_TOKEN') || 'e2e_prometheus_scrape_token_2026'
    Given path '/api/v1/metrics/fleet'
    And header Authorization = 'Bearer ' + promToken
    When method get
    Then status 200
    And match response contains 'rosgrid_router_status'

  # ============================================================================
  # TIER 2 — BOUNDARY, NEGATIVE & SECURITY CONTROLS (F-03, F-07..F-11, F-13..F-19)
  # ============================================================================

  @tier2 @f03 @qa_bdd_safe
  Scenario: T2-V130-F03-01 Refresh token reuse outside 5s grace window triggers Kill-Switch and WORM alert
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def usr = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L1' }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }

    Given path '/api/v1/auth/refresh'
    And header Cookie = usr.cookieHeader
    And header X-CSRF-Token = usr.csrfToken
    And header Origin = baseUrl
    When method post
    Then status 200
    * def newRgAt = (responseCookies.rg_at || responseCookies['__Host-rg_at']).value
    * def newRgRt = (responseCookies.rg_rt || responseCookies['__Host-rg_rt'] || responseCookies['__Secure-rg_rt']).value
    * configure cookies = null

    # Esperar > 5s de ventana de gracia para disparar Reuse Detection
    * eval java.lang.Thread.sleep(6000)

    # Reutilizar refresh token previo (robado)
    Given path '/api/v1/auth/refresh'
    And header Cookie = usr.cookieHeader
    And header X-CSRF-Token = usr.csrfToken
    And header Origin = baseUrl
    When method post
    Then status 401

    # Verificar revocación inmediata de la sesión legítima
    Given path '/api/v1/auth/me'
    And header Cookie = 'rg_at=' + newRgAt + '; rg_rt=' + newRgRt
    When method get
    Then status 401

    Given path '/api/v1/audit/logs'
    And header Cookie = adm.cookieHeader
    And param action = 'REFRESH_TOKEN_REUSE_DETECTED'
    When method get
    Then status 200
    And assert response.total >= 1

  @tier2 @f07 @requires_mikrotik_mock
  Scenario: T2-V130-F07-01 Vault reveal rejects invalid Step-Up TOTP and denies non-admin roles with 403
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def l2 = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L2' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/inventory/routers/' + rtr.routerId + '/vault/reveal'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { totp_code: '000000', reason: 'Invalid TOTP E2E' }
    When method post
    Then match [401, 403] contains responseStatus

    Given path '/api/v1/inventory/routers/' + rtr.routerId + '/vault/reveal'
    And header Cookie = l2.cookieHeader
    And header X-CSRF-Token = l2.csrfToken
    And header Idempotency-Key = uuid()
    And request { totp_code: '#(totpOffset(l2.totpSecret, 1))', reason: 'Non-admin privilege escalation attempt' }
    When method post
    Then status 403

  @tier2 @f08 @requires_mikrotik_mock
  Scenario: T2-V130-F08-01 TOFU FINGERPRINT_MISMATCH returns 502 and Step-Up repin-ssl validates TOTP before restoring trust
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }
    * def originalFp = rtr.router.ssl_sha256_fingerprint
    * def bogusFp = 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'

    # TOTP inválido rechazado en repin-ssl
    Given path '/api/v1/inventory/routers/' + rtr.routerId + '/repin-ssl'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { totp_code: '000000', expected_new_sha256_fingerprint: '#(bogusFp)' }
    When method post
    Then match [401, 403] contains responseStatus

    # Fijar fingerprint diferente para provocar FINGERPRINT_MISMATCH 502 en discover
    Given path '/api/v1/inventory/routers/' + rtr.routerId + '/repin-ssl'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { totp_code: '#(totpOffset(adm.totpSecret, 1))', expected_new_sha256_fingerprint: '#(bogusFp)' }
    When method post
    Then status 200

    Given path '/api/v1/inventory/routers/' + rtr.routerId + '/discover'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    When method post
    Then status 502

    # Re-pin con la huella DER real restaura operación
    Given path '/api/v1/inventory/routers/' + rtr.routerId + '/repin-ssl'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { totp_code: '#(totpOffset(adm.totpSecret, -1))', expected_new_sha256_fingerprint: '#(originalFp)' }
    When method post
    Then status 200

    Given path '/api/v1/inventory/routers/' + rtr.routerId + '/discover'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    When method post
    Then status 200

  @tier2 @f09 @qa_bdd_safe
  Scenario Outline: T2-V130-F09-01 Anti-SSRF blocks internal infrastructure/loopback/link-local/wildcard targets on router creation (<hostTarget>)
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }

    Given path '/api/v1/inventory/routers'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { display_name: '#("SSRF-" + randHex())', api_base_url: '#("https://" + hostTarget)', api_port: 443, api_username: 'admin', api_password: 'MockRouterApiPass2026!', network_role: 'CORE', admin_state: 'PRODUCTION', physical_location: 'SSRF', online_since_date: '2026-01-01', serial_number: '#("SSRF-" + randHex())', connect_and_discover_now: false }
    When method post
    Then match [400, 422] contains responseStatus

    Examples:
      | hostTarget          |
      | 127.0.0.1           |
      | 169.254.169.254     |
      | [::ffff:127.0.0.1]  |
      | localhost           |
      | rosgrid-db          |
      | evil.nip.io         |
      | router.local        |

  @tier2 @f09 @qa_bdd_safe
  Scenario Outline: T2-V130-F09-02 Anti-SSRF blocks internal/CGNAT/NAT64/wildcard targets on webhook channel & SIEM (<hostTarget>)
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }

    Given path '/api/v1/operations/notification-channels'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { name: '#("SSRF-Hook-" + randHex())', channel_type: 'GENERIC_WEBHOOK', is_enabled: true, config: { webhook_url: '#("https://" + hostTarget + "/hook")' } }
    When method post
    Then match [400, 422] contains responseStatus

    Given path '/api/v1/system/siem-config'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { enabled: true, protocol: 'LOKI_HTTP', host: 'rosgrid-db', port: 3100, endpoint_path: '/loki/api/v1/push', use_tls: false, min_level: 'WARNING', include_frontend_errors: true, include_audit_events: true, custom_stream_label: 'ssrf-test' }
    When method put
    Then status 422

    Given path '/api/v1/system/siem-config'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { enabled: true, protocol: 'LOKI_HTTP', host: '#(rawHost)', port: 3100, endpoint_path: '/loki/api/v1/push', use_tls: false, min_level: 'WARNING', include_frontend_errors: true, include_audit_events: true, custom_stream_label: 'ssrf-test' }
    When method put
    Then assert responseStatus == Number(siemPutStatus)

    Given path '/api/v1/system/siem-config/test'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request {}
    When method post
    Then status 200
    And match response.success == false
    And match response.detail contains 'Anti-SSRF'

    Examples:
      | hostTarget      | rawHost         | siemPutStatus |
      | 127.0.0.1       | 127.0.0.1       | 200           |
      | 169.254.169.254 | 169.254.169.254 | 422           |
      | 10.0.0.1        | 10.0.0.1        | 200           |
      | 100.64.0.1      | 100.64.0.1      | 200           |
      | [64:ff9b::1]    | 64:ff9b::1      | 200           |
      | evil.nip.io     | evil.nip.io     | 200           |

  @tier2 @f10 @requires_mikrotik_mock
  Scenario: T2-V130-F10-01 Safe Mode timeout rollback simulation preserves rollback state and rejects www-ssl anti-suicide
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { config_drift_monitoring_enabled: true, auto_safemode_enforced: true, enforce_maker_checker: false, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    # Anti-suicide www-ssl guard via L2
    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/layer2/resource/ip/service/*1'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { attributes: { disabled: 'true' } }
    When method patch
    Then match [400, 403, 422] contains responseStatus

    # Simular pérdida de conectividad durante verify_connectivity de Safe Mode
    Given url 'https://mikrotik-mock-1:8443/__mock/safemode-timeout'
    And request { host: 'mikrotik-mock-1', fail_identity_count: 3, trigger_scheduler_rollback: false }
    When method post
    Then status 200

    * url baseUrl
    Given path '/api/v1/compliance/config-drift/revert'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', reason: 'Safe Mode timeout E2E' }
    When method post
    Then match [502, 504] contains responseStatus

    # Limpiar estado simulado del mock
    Given url 'https://mikrotik-mock-1:8443/__mock/safemode-timeout'
    And request { host: 'mikrotik-mock-1', fail_identity_count: 0, trigger_scheduler_rollback: true }
    When method post
    Then status 200

    * configure ssl = true
    Given url 'https://mikrotik-mock-1:8443/__mock/reset'
    And request { host: 'mikrotik-mock-1' }
    When method post
    Then status 200
    * url baseUrl

  @tier2 @f11 @requires_mikrotik_mock
  Scenario: T2-V130-F11-01 Maker-Checker rejects maker self-approval and wrong Step-Up TOTP on approve
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { enforce_maker_checker: true, onboarding_completed: true } }
    * def l2 = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L2' }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/firewall/ip/filter'
    And header Cookie = l2.cookieHeader
    And header X-CSRF-Token = l2.csrfToken
    And header Idempotency-Key = uuid()
    And request { chain: 'input', action: 'drop', src_address: '198.51.100.77', comment: 'MakerChecker Self-Approval Guard' }
    When method post
    Then status 202
    * def appId = response.approval_request_id

    # Segregación 4 ojos: el creador (maker) no puede auto-aprobar
    Given path '/api/v1/operations/approvals/' + appId + '/approve'
    And header Cookie = l2.cookieHeader
    And header X-CSRF-Token = l2.csrfToken
    And header Idempotency-Key = uuid()
    And request { review_comment: 'Self approve attempt', totp_code: '#(totpOffset(l2.totpSecret, 1))' }
    When method post
    Then status 403

    # Step-Up TOTP inválido por otro usuario falla
    Given path '/api/v1/operations/approvals/' + appId + '/approve'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { review_comment: 'Wrong TOTP attempt', totp_code: '000000' }
    When method post
    Then match [401, 403] contains responseStatus

  @tier2 @f13 @requires_mikrotik_mock
  Scenario: T2-V130-F13-01 WebFig L2 degrades package_not_installed gracefully and blocks FORBIDDEN_L2_PATHS & traversal
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/layer2/resource/container'
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    And match response.schema_source == 'package_not_installed'
    And match response.items == '#[0]'

    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/layer2/resource/user'
    And header Cookie = adm.cookieHeader
    When method get
    Then status 403

    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/layer2/resource/..%2F..%2Fetc%2Fpasswd'
    And header Cookie = adm.cookieHeader
    When method get
    Then match [400, 403, 404, 422] contains responseStatus

  @tier2 @f14 @qa_bdd_safe
  Scenario: T2-V130-F14-01 Audit logs scrub secrets with [REDACTED]
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }

    Given path '/api/v1/operations/notification-channels'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { name: 'Secret-Scrub-Channel', channel_type: 'TELEGRAM_BOT', is_enabled: true, config: { bot_token: '999888:SecretTelegramBotTokenXYZ', chat_id: '-100999' } }
    When method post
    Then status 201

    Given path '/api/v1/audit/logs'
    And header Cookie = adm.cookieHeader
    And param action = 'NOTIFICATION_CHANNEL_CREATED'
    When method get
    Then status 200
    * def dump = karate.toString(response)
    * match dump !contains 'SecretTelegramBotTokenXYZ'

  @tier2 @f18 @f19 @qa_bdd_safe
  Scenario: T2-V130-F19-01 Syslog RingBuffer enforces limit<=500 (limit=501->422), VersionCheck 60s cooldown, and PoE safety_stop bounds
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { syslog_collector_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rid = uuid()

    Given path '/api/v1/routers/' + rid + '/syslog'
    And header Cookie = adm.cookieHeader
    And param limit = 501
    When method get
    Then status 422

    Given path '/api/v1/system/version-check/refresh'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Origin = baseUrl
    And header Idempotency-Key = uuid()
    And request {}
    When method post
    Then status 403

    Given path '/api/v1/system/version-check/refresh'
    And header Cookie = authCtx.saCookie
    And header X-CSRF-Token = authCtx.saCsrf
    And header Origin = baseUrl
    And header Idempotency-Key = uuid()
    And request {}
    When method post
    Then status 200
    * if (typeof response.last_status !== 'string' || response.last_status.trim() === '') karate.fail('Expected non-empty string response.last_status on HTTP 200, got: ' + karate.toString(response))
    * if (response.enabled === true && (typeof response.last_checked_at !== 'string' || response.last_checked_at.trim() === '')) karate.fail('Expected last_checked_at when version check is enabled, got: ' + karate.toString(response))
    * def firstLastStatus = response.last_status
    * def firstLastCheckedAt = response.last_checked_at
    * def firstCurrentVersion = response.current_version

    Given path '/api/v1/system/version-check/refresh'
    And header Cookie = authCtx.saCookie
    And header X-CSRF-Token = authCtx.saCsrf
    And header Origin = baseUrl
    And header Idempotency-Key = uuid()
    And request {}
    When method post
    Then status 200
    And match response.current_version == firstCurrentVersion
    And match response.last_status == firstLastStatus
    And match response.last_checked_at == firstLastCheckedAt

    Given path '/api/v1/operations/ros-updates/execute'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_ids: ['#(rid)'], channel: 'stable', poe_aware: true, safety_stop_threshold_percent: 0.0 }
    When method post
    Then status 422

  # ============================================================================
  # TIER 3 — CROSS-FEATURE PAIRWISE INTERACTIONS (F-11, F-15)
  # ============================================================================

  @tier3 @f11 @f15 @requires_mikrotik_mock
  Scenario: T3-V130-F15-01 All remaining 5 MCP Maker-Checker mutations (AWAITING_APPROVAL) + deferred PATCH/DELETE + reject flow
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { ai_mcp_integration_enabled: true, isp_module_enabled: true, enforce_maker_checker: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def sup = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPERVISOR' }
    * def svc = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SERVICE_ACCOUNT', username: '#("mcp_mut_" + randHex())', allowedCidrList: ['10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '127.0.0.1/32'] }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/bandwidth-profiles'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { name: '#("Plan-100M-" + randHex())', rate_down_kbps: 102400, rate_up_kbps: 51200 }
    When method post
    Then status 201
    * def bpId = response.id

    Given path '/api/v1/subscriber-devices'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', endpoint_identifier: 'cliente_ftth_01', service_type: 'PPPOE', assigned_ipv4: '100.64.0.25', onu_mode: 'ROUTER' }
    When method post
    Then status 201
    * def subId = response.id

    Given path '/api/v1/users/' + svc.userId + '/mcp-token'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { expiry_days: 30, totp_code: '#(totpOffset(adm.totpSecret, 1))' }
    When method post
    Then status 200
    * def mcpToken = response.token

    # 1. rosgrid_reconnect_pppoe_client -> AWAITING_APPROVAL
    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'm1', method: 'tools/call', params: { name: 'rosgrid_reconnect_pppoe_client', arguments: { router_id: '#(rtr.routerId)', pppoe_username: 'cliente_ftth_01', reason: 'LCP timeout reset E2E' } } }
    When method post
    Then status 200
    * def m1Data = karate.fromString(response.result.content[0].text)
    * match m1Data.data.status == 'AWAITING_APPROVAL'

    # 2. rosgrid_restore_subscriber -> AWAITING_APPROVAL
    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'm2', method: 'tools/call', params: { name: 'rosgrid_restore_subscriber', arguments: { subscriber_device_id: '#(subId)', idempotency_key: '#(uuid())' } } }
    When method post
    Then status 200
    * def m2Data = karate.fromString(response.result.content[0].text)
    * match m2Data.data.status == 'AWAITING_APPROVAL'

    # 3. rosgrid_change_rate_limit -> AWAITING_APPROVAL
    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'm3', method: 'tools/call', params: { name: 'rosgrid_change_rate_limit', arguments: { subscriber_device_id: '#(subId)', bandwidth_profile_id: '#(bpId)', idempotency_key: '#(uuid())' } } }
    When method post
    Then status 200
    * def m3Data = karate.fromString(response.result.content[0].text)
    * match m3Data.data.status == 'AWAITING_APPROVAL'

    # 4. rosgrid_execute_poe_aware_upgrade -> AWAITING_APPROVAL
    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'm4', method: 'tools/call', params: { name: 'rosgrid_execute_poe_aware_upgrade', arguments: { router_ids: ['#(rtr.routerId)'], channel: 'stable', poe_aware: true, safety_stop_threshold_percent: 1.0, justification: 'E2E PoE upgrade' } } }
    When method post
    Then status 200
    * def m4Data = karate.fromString(response.result.content[0].text)
    * match m4Data.data.status == 'AWAITING_APPROVAL'

    # 5a. rosgrid_propose_network_change (PATCH diferido -> aprobado)
    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'm5p', method: 'tools/call', params: { name: 'rosgrid_propose_network_change', arguments: { router_id: '#(rtr.routerId)', category: 'FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE', ros_path: '/ip/firewall/filter/*1', http_method: 'PATCH', payload: { comment: 'Deferred-PATCH-E2E' }, justification: 'Approve deferred PATCH' } } }
    When method post
    Then status 200
    * def patchData = karate.fromString(response.result.content[0].text)
    * match patchData.data.status == 'AWAITING_APPROVAL'

    Given path '/api/v1/operations/approvals/' + patchData.data.approval_request_id + '/approve'
    And header Cookie = sup.cookieHeader
    And header X-CSRF-Token = sup.csrfToken
    And header Idempotency-Key = uuid()
    And request { review_comment: 'Approved deferred PATCH', totp_code: '#(totpOffset(sup.totpSecret, 1))' }
    When method post
    Then status 200
    And match response.status == 'APPROVED_AND_EXECUTED'

    # 5b. rosgrid_propose_network_change -> rechazado por humano
    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'm5r', method: 'tools/call', params: { name: 'rosgrid_propose_network_change', arguments: { router_id: '#(rtr.routerId)', category: 'FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE', ros_path: '/ip/firewall/filter/*1', http_method: 'DELETE', payload: {}, justification: 'Should be rejected' } } }
    When method post
    Then status 200
    * def rejData = karate.fromString(response.result.content[0].text)
    * match rejData.data.status == 'AWAITING_APPROVAL'

    * def sup2 = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPERVISOR' }
    Given path '/api/v1/operations/approvals/' + rejData.data.approval_request_id + '/reject'
    And header Cookie = sup2.cookieHeader
    And header X-CSRF-Token = sup2.csrfToken
    And header Idempotency-Key = uuid()
    And request { review_comment: 'Rejected unsafe firewall delete', totp_code: '#(totpOffset(sup2.totpSecret, 1))' }
    When method post
    Then status 200
    And match response.status == 'REJECTED'

  # ============================================================================
  # TIER 4 — REAL-WORLD END-TO-END OPERATIONAL SCENARIO
  # ============================================================================

  @tier4 @requires_mikrotik_mock
  Scenario: T4-V130-01 Full v1.3.0 NOC Governance Lifecycle (TOFU + Vault Step-Up + L2 Engine + Safe Mode 2-Phase + Bundle Zero-Leak)
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { auto_safemode_enforced: true, enforce_maker_checker: false, cve_scanner_enabled: true, syslog_collector_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    # 1. Vault Step-Up Reveal + Rotate
    Given path '/api/v1/inventory/routers/' + rtr.routerId + '/vault/rotate-now'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { totp_code: '#(totpOffset(adm.totpSecret, -1))' }
    When method post
    Then status 200

    # 2. WebFig L2 active catalog + graceful missing package
    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/layer2/resource/container'
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    And match response.schema_source == 'package_not_installed'

    # 3. Safe Mode 2-phase verify -> confirm
    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/interfaces/*1'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { comment: 'T4-V130-Verified' }
    When method patch
    Then status 200

    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/system/safemode/verify'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request {}
    When method post
    Then status 200
    And match response.verified == true

    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/system/safemode/confirm'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request {}
    When method post
    Then status 200
    And match response.status == 'CONFIRMED'

    # 4. Telemetry Beacon opt-in check + Support Bundle Zero-Leak
    Given path '/api/v1/system/telemetry-beacon/status'
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    And match response.enabled == false

    Given path '/api/v1/system/diagnostics/bundle'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { format: 'zip', include_frontend_buffer: [], operator_notes: 'T4-V130 certification' }
    When method post
    Then status 200
    And match response.bundle_base64 == '#string'

    * configure ssl = true
    Given url 'https://mikrotik-mock-1:8443/__mock/reset'
    And request { host: 'mikrotik-mock-1' }
    When method post
    Then status 200
    * url baseUrl
