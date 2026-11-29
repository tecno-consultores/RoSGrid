# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Suite BDD Caja Negra (Karate API) — Hitos 0-30 (R1) y Ola 4.2 / Spec 118 (R2)

@parallel=false
Feature: Auditoría E2E Caja Negra de la API REST de RoSGrid (Tiers 1–4)

  Background:
    * def baseUrl = karate.properties['API_BASE_URL'] || java.lang.System.getenv('API_BASE_URL') || 'http://api:8000'
    * url baseUrl
    * configure headers = { 'Content-Type': 'application/json' }
    * configure cookies = null
    * configure connectTimeout = 10000
    * configure readTimeout = 20000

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
    * def extractSecret =
      """
      function(uri) {
        var m = /secret=([A-Z2-7]+)/i.exec(String(uri || ''));
        return m ? m[1].toUpperCase() : '';
      }
      """
    * def decodeJwt =
      """
      function(token) {
        var parts = String(token).split('.');
        var payload = parts[1].replace(/-/g, '+').replace(/_/g, '/');
        while (payload.length % 4 !== 0) payload += '=';
        var bytes = java.util.Base64.getDecoder().decode(payload);
        return JSON.parse(new java.lang.String(bytes, 'UTF-8'));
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

    * def authCtx = callonce read('r1_r2_helpers.feature@auth_setup') { baseUrl: '#(baseUrl)' }
    * configure cookies = null

  # ============================================================================
  # TIER 1 — COBERTURA AISLADA POR FEATURE (48 ESCENARIOS API)
  # ============================================================================

  # --- F1: JWT preferred_username & WORM Audit Actor Attribution (5) ---

  @tier1 @f1 @qa_bdd_safe
  Scenario: T1-F1-01 Standard login JWT carries preferred_username claim
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def op = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN', username: '#("op_alpha_" + randHex())' }
    * def claims = decodeJwt(op.rgAt)
    * match claims.preferred_username == op.username
    * match claims.rol == 'TENANT_ADMIN'

  @tier1 @f1 @qa_bdd_safe
  Scenario: T1-F1-02 Notification channel creation records real actor_username in WORM
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def op = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN', username: '#("op_notif_" + randHex())' }
    Given path '/api/v1/operations/notification-channels'
    And header Cookie = op.cookieHeader
    And header X-CSRF-Token = op.csrfToken
    And header Idempotency-Key = uuid()
    And request { name: 'Alert-Channel-T1', channel_type: 'TELEGRAM_BOT', is_enabled: true, config: { bot_token: '123456:ABC', chat_id: '-100123' } }
    When method post
    Then status 201

    Given path '/api/v1/audit/logs'
    And header Cookie = op.cookieHeader
    And param action = 'NOTIFICATION_CHANNEL_CREATED'
    When method get
    Then status 200
    And assert response.total >= 1
    And match response.items[0].actor_username == op.username
    And match response.items[0].actor_username != 'admin'

  @tier1 @f1 @qa_bdd_safe
  Scenario: T1-F1-03 Maintenance window creation records real actor_username in WORM
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def op = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L3', username: '#("op_maint_" + randHex())' }
    Given path '/api/v1/maintenance/windows'
    And header Cookie = op.cookieHeader
    And header X-CSRF-Token = op.csrfToken
    And header Idempotency-Key = uuid()
    And request
      """
      {
        "title": "Ventana Fibra T1",
        "reason": "Empalme troncal programado",
        "target_tag": "core",
        "starts_at": "2030-01-01T01:00:00Z",
        "ends_at": "2030-01-01T03:00:00Z",
        "suppress_alerts": true
      }
      """
    When method post
    Then status 201

    * def aud = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'AUDITOR', username: '#("aud_maint_" + randHex())' }
    Given path '/api/v1/audit/logs'
    And header Cookie = aud.cookieHeader
    And param action = 'MAINTENANCE_WINDOW_CREATED'
    When method get
    Then status 200
    And assert response.total >= 1
    And match response.items[0].actor_username == op.username
    And match response.items[0].actor_username != 'operator'

  @tier1 @f1 @qa_bdd_safe
  Scenario: T1-F1-04 SIEM config update records real actor_username in WORM
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def op = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN', username: '#("op_siem_" + randHex())' }
    Given path '/api/v1/system/siem-config'
    And header Cookie = op.cookieHeader
    And header X-CSRF-Token = op.csrfToken
    And header Idempotency-Key = uuid()
    And request { enabled: false, protocol: 'GELF_UDP', host: '198.51.100.50', port: 12201, endpoint_path: '/gelf', use_tls: false, min_level: 'WARNING', include_frontend_errors: true, include_audit_events: true, custom_stream_label: 'rosgrid-t1' }
    When method put
    Then status 200

    Given path '/api/v1/audit/logs'
    And header Cookie = op.cookieHeader
    And param action = 'SIEM_CONFIG_UPDATED'
    When method get
    Then status 200
    And assert response.total >= 1
    And match response.items[0].actor_username == op.username
    And match response.items[0].actor_username != 'admin'

  @tier1 @f1 @qa_bdd_safe
  Scenario: T1-F1-05 UI error telemetry records real reported_by_username
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN', username: '#("op_uierr_" + randHex())' }
    Given path '/api/v1/system/diagnostics/ui-error'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { timestamp: '2026-11-20T18:00:00Z', category: 'HTTP_ERROR', message: 'Opaque test UI error marker', route: '/dashboard', status_code: 500 }
    When method post
    Then status 200
    And match response.recorded == true

    Given path '/api/v1/system/diagnostics/bundle'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { format: 'zip', log_lines_limit: 50 }
    When method post
    Then status 200
    * def uiErrorsJsonText = decodeZipEntry(response.bundle_base64, 'ui_errors')
    * match uiErrorsJsonText != ''
    * def uiErrorsList = karate.fromString(uiErrorsJsonText)
    * match uiErrorsList[0].reported_by_username == adm.username
    * match uiErrorsList[0].reported_by_username != 'operator'

  # --- F2: STIG 5-Generation Password History (5) ---

  @tier1 @f2 @qa_bdd_safe
  Scenario: T1-F2-01 User changes password to a brand new valid password
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def p1 = 'StigPass_Gen1_' + randHex()
    * def p2 = 'StigPass_Gen2_' + randHex()
    * def u = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L2', password: '#(p1)' }

    Given path '/api/v1/users/change-password'
    And header Cookie = u.cookieHeader
    And header X-CSRF-Token = u.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p1)', new_password: '#(p2)' }
    When method post
    Then status 200
    And match response.status == 'password_changed'

  @tier1 @f2 @qa_bdd_safe
  Scenario: T1-F2-02 Reject reuse of immediate previous password
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def p1 = 'StigPass_Imm1_' + randHex()
    * def p2 = 'StigPass_Imm2_' + randHex()
    * def u = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L2', password: '#(p1)' }

    Given path '/api/v1/users/change-password'
    And header Cookie = u.cookieHeader
    And header X-CSRF-Token = u.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p1)', new_password: '#(p2)' }
    When method post
    Then status 200

    Given path '/api/v1/users/change-password'
    And header Cookie = u.cookieHeader
    And header X-CSRF-Token = u.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p2)', new_password: '#(p1)' }
    When method post
    Then status 400

  @tier1 @f2 @qa_bdd_safe
  Scenario: T1-F2-03 Reject reuse of 3rd prior password within 5-generation window
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def sfx = randHex()
    * def p1 = 'Stig3Gen_1_' + sfx
    * def p2 = 'Stig3Gen_2_' + sfx
    * def p3 = 'Stig3Gen_3_' + sfx
    * def p4 = 'Stig3Gen_4_' + sfx
    * def u = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L2', password: '#(p1)' }

    Given path '/api/v1/users/change-password'
    And header Cookie = u.cookieHeader
    And header X-CSRF-Token = u.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p1)', new_password: '#(p2)' }
    When method post
    Then status 200

    Given path '/api/v1/users/change-password'
    And header Cookie = u.cookieHeader
    And header X-CSRF-Token = u.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p2)', new_password: '#(p3)' }
    When method post
    Then status 200

    Given path '/api/v1/users/change-password'
    And header Cookie = u.cookieHeader
    And header X-CSRF-Token = u.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p3)', new_password: '#(p4)' }
    When method post
    Then status 200

    Given path '/api/v1/users/change-password'
    And header Cookie = u.cookieHeader
    And header X-CSRF-Token = u.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p4)', new_password: '#(p1)' }
    When method post
    Then status 400

  @tier1 @f2 @qa_bdd_safe
  Scenario: T1-F2-04 Reject reuse of 5th prior password within 5-generation window
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def sfx = randHex()
    * def p1 = 'Stig5Gen_1_' + sfx
    * def p2 = 'Stig5Gen_2_' + sfx
    * def p3 = 'Stig5Gen_3_' + sfx
    * def p4 = 'Stig5Gen_4_' + sfx
    * def p5 = 'Stig5Gen_5_' + sfx
    * def u = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L2', password: '#(p1)' }

    Given path '/api/v1/users/change-password'
    And header Cookie = u.cookieHeader
    And header X-CSRF-Token = u.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p1)', new_password: '#(p2)' }
    When method post
    Then status 200

    Given path '/api/v1/users/change-password'
    And header Cookie = u.cookieHeader
    And header X-CSRF-Token = u.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p2)', new_password: '#(p3)' }
    When method post
    Then status 200

    Given path '/api/v1/users/change-password'
    And header Cookie = u.cookieHeader
    And header X-CSRF-Token = u.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p3)', new_password: '#(p4)' }
    When method post
    Then status 200

    Given path '/api/v1/users/change-password'
    And header Cookie = u.cookieHeader
    And header X-CSRF-Token = u.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p4)', new_password: '#(p5)' }
    When method post
    Then status 200

    Given path '/api/v1/users/change-password'
    And header Cookie = u.cookieHeader
    And header X-CSRF-Token = u.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p5)', new_password: '#(p1)' }
    When method post
    Then status 400

  @tier1 @f2 @qa_bdd_safe
  Scenario: T1-F2-05 Accept fresh 6th password and allow oldest evicted password
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def sfx = randHex()
    * def p1 = 'Stig6Gen_1_' + sfx
    * def p2 = 'Stig6Gen_2_' + sfx
    * def p3 = 'Stig6Gen_3_' + sfx
    * def p4 = 'Stig6Gen_4_' + sfx
    * def p5 = 'Stig6Gen_5_' + sfx
    * def p6 = 'Stig6Gen_6_' + sfx
    * def u = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L2', password: '#(p1)' }

    Given path '/api/v1/users/change-password'
    And header Cookie = u.cookieHeader
    And header X-CSRF-Token = u.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p1)', new_password: '#(p2)' }
    When method post
    Then status 200

    Given path '/api/v1/users/change-password'
    And header Cookie = u.cookieHeader
    And header X-CSRF-Token = u.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p2)', new_password: '#(p3)' }
    When method post
    Then status 200

    Given path '/api/v1/users/change-password'
    And header Cookie = u.cookieHeader
    And header X-CSRF-Token = u.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p3)', new_password: '#(p4)' }
    When method post
    Then status 200

    Given path '/api/v1/users/change-password'
    And header Cookie = u.cookieHeader
    And header X-CSRF-Token = u.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p4)', new_password: '#(p5)' }
    When method post
    Then status 200

    Given path '/api/v1/users/change-password'
    And header Cookie = u.cookieHeader
    And header X-CSRF-Token = u.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p5)', new_password: '#(p6)' }
    When method post
    Then status 200

    # Tras 5 rotaciones (p2..p6 en ventana de 5 generaciones), p1 fue evictada y es aceptable nuevamente
    Given path '/api/v1/users/change-password'
    And header Cookie = u.cookieHeader
    And header X-CSRF-Token = u.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p6)', new_password: '#(p1)' }
    When method post
    Then status 200
    And match response.status == 'password_changed'

  # --- F3: Wallboard Heartbeat Strict Schema (5) ---

  @tier1 @f3 @qa_bdd_safe
  Scenario: T1-F3-01 Valid NOC_MONITOR heartbeat at /noc-wallboard succeeds
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def noc = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'NOC_MONITOR' }
    Given path '/api/v1/sessions/heartbeat'
    And header Cookie = noc.cookieHeader
    And header X-CSRF-Token = noc.csrfToken
    And request { current_view_path: '/noc-wallboard' }
    When method post
    Then status 200
    And match response.status == 'alive'
    And match response.session_id == '#string'

  @tier1 @f3 @qa_bdd_safe
  Scenario: T1-F3-02 Heartbeat preserves valid session for subsequent authenticated GET
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def noc = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'NOC_MONITOR' }
    Given path '/api/v1/sessions/heartbeat'
    And header Cookie = noc.cookieHeader
    And header X-CSRF-Token = noc.csrfToken
    And request { current_view_path: '/noc-wallboard' }
    When method post
    Then status 200

    Given path '/api/v1/inventory/routers'
    And header Cookie = noc.cookieHeader
    When method get
    Then status 200
    And match response == '#array'

  @tier1 @f3 @qa_bdd_safe
  Scenario: T1-F3-03 Heartbeat rejects unknown extra JSON field (extra=forbid)
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def noc = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'NOC_MONITOR' }
    Given path '/api/v1/sessions/heartbeat'
    And header Cookie = noc.cookieHeader
    And header X-CSRF-Token = noc.csrfToken
    And request { current_view_path: '/noc-wallboard', spoof: true }
    When method post
    Then status 422

  @tier1 @f3 @qa_bdd_safe
  Scenario: T1-F3-04 Heartbeat rejects non-NOC_MONITOR role
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    Given path '/api/v1/sessions/heartbeat'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And request { current_view_path: '/noc-wallboard' }
    When method post
    Then status 403

  @tier1 @f3 @qa_bdd_safe
  Scenario: T1-F3-05 Heartbeat rejects disallowed view path /dashboard for NOC_MONITOR
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def noc = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'NOC_MONITOR' }
    Given path '/api/v1/sessions/heartbeat'
    And header Cookie = noc.cookieHeader
    And header X-CSRF-Token = noc.csrfToken
    And request { current_view_path: '/dashboard' }
    When method post
    Then status 403

  # --- F4: Uniform require_action Overrides & User.feature_flags_override (5) ---

  @tier1 @f4 @qa_bdd_safe
  Scenario: T1-F4-01 GET /rbac/roles and /rbac/actions succeed for AUDITOR
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def aud = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'AUDITOR' }
    Given path '/api/v1/rbac/roles'
    And header Cookie = aud.cookieHeader
    When method get
    Then status 200
    And match response == '#[11]'

    Given path '/api/v1/rbac/actions'
    And header Cookie = aud.cookieHeader
    When method get
    Then status 200
    And match response == '#[30]'

  @tier1 @f4 @qa_bdd_safe
  Scenario: T1-F4-02 Tenant KeyDB RBAC override grants NOC_MONITOR access when overridden to ALLOW
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def noc = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'NOC_MONITOR' }

    # Por defecto NOC_MONITOR tiene ENTERPRISE_CIS_DRIFT_COMPLIANCE = DENY
    Given path '/api/v1/compliance/cis-catalog'
    And header Cookie = noc.cookieHeader
    When method get
    Then status 403

    # TENANT_ADMIN sobrescribe en KeyDB el permiso a ALLOW
    Given path '/api/v1/rbac/roles/NOC_MONITOR/permissions'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { permissions: { ENTERPRISE_CIS_DRIFT_COMPLIANCE: 'ALLOW' } }
    When method put
    Then status 200

    Given path '/api/v1/compliance/cis-catalog'
    And header Cookie = noc.cookieHeader
    When method get
    Then status 200
    And match response == '#[36]'

  @tier1 @f4 @qa_bdd_safe
  Scenario: T1-F4-03 User.feature_flags_override DENY revokes AUDIT_LOGS_QUERY for AUDITOR
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def aud = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'AUDITOR' }

    Given path '/api/v1/users/' + aud.userId + '/feature-flags'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { feature_flags_override: { AUDIT_LOGS_QUERY: 'DENY' } }
    When method patch
    Then status 200

    Given path '/api/v1/audit/logs'
    And header Cookie = aud.cookieHeader
    When method get
    Then status 403

  @tier1 @f4 @requires_mikrotik_mock
  Scenario: T1-F4-04 User.feature_flags_override ALLOW grants NOC_MONITOR access to WebFig L1 GET
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }
    * def noc = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'NOC_MONITOR', hasAllRoutersAccess: true }

    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/interfaces'
    And header Cookie = noc.cookieHeader
    When method get
    Then status 403

    Given path '/api/v1/users/' + noc.userId + '/feature-flags'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { feature_flags_override: { L1_OPERATIONS: 'ALLOW', LIVE_DIAGNOSTICS: 'ALLOW' } }
    When method patch
    Then status 200

    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/interfaces'
    And header Cookie = noc.cookieHeader
    When method get
    Then status 200
    And match response == '#array'

  @tier1 @f4 @qa_bdd_safe
  Scenario: T1-F4-05 User.feature_flags_override null resets action back to role baseline
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def aud = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'AUDITOR' }

    Given path '/api/v1/users/' + aud.userId + '/feature-flags'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { feature_flags_override: { AUDIT_LOGS_QUERY: 'DENY' } }
    When method patch
    Then status 200

    Given path '/api/v1/audit/logs'
    And header Cookie = aud.cookieHeader
    When method get
    Then status 403

    Given path '/api/v1/users/' + aud.userId + '/feature-flags'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { feature_flags_override: { AUDIT_LOGS_QUERY: null } }
    When method patch
    Then status 200

    Given path '/api/v1/audit/logs'
    And header Cookie = aud.cookieHeader
    When method get
    Then status 200

  # --- F5: Switching Error Propagation (5) ---

  @tier1 @f5 @requires_mikrotik_mock
  Scenario: T1-F5-01 enable_dhcp_snooping succeeds when RouterOS mock responds 200
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { rogue_dhcp_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/switching/dhcp-snooping/enable'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', bridge_name: 'bridge-lan', enabled: true, add_dhcp_option82: true, trusted_ports: ['ether1-wan'], untrusted_ports: [] }
    When method post
    Then status 200
    And match response.dhcp_snooping_enabled == true
    And match response.add_dhcp_option82 == true

  @tier1 @f5 @requires_mikrotik_mock
  Scenario: T1-F5-02 isolate_rogue_port succeeds when RouterOS mock responds 200
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { rogue_dhcp_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/switching/rogue-dhcp/isolate-port'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', interface_name: 'ether1-wan', reason: 'Rogue DHCP test isolation' }
    When method post
    Then status 200
    And match response.isolated == true
    And match response.executed_under_safemode == true

  @tier1 @f5 @qa_bdd_safe
  Scenario: T1-F5-03 enable_dhcp_snooping propagates RouterOS failure as HTTP 502
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { rogue_dhcp_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_unreachable_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/switching/dhcp-snooping/enable'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', bridge_name: 'bridge-lan', enabled: true, add_dhcp_option82: true, trusted_ports: ['ether1'], untrusted_ports: ['ether2'] }
    When method post
    Then status 502
    And match response.detail !contains 'Simulación'

  @tier1 @f5 @qa_bdd_safe
  Scenario: T1-F5-04 isolate_rogue_port propagates RouterOS failure as HTTP 502
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { rogue_dhcp_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_unreachable_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/switching/rogue-dhcp/isolate-port'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', interface_name: 'ether5', reason: 'Rogue DHCP failure check' }
    When method post
    Then status 502
    And assert response.isolated !== true

  @tier1 @f5 @requires_mikrotik_mock
  Scenario: T1-F5-05 get_dhcp_snooping_state and list_rogue_dhcp_alerts return live state
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { rogue_dhcp_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/switching/dhcp-snooping/' + rtr.routerId
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    And match response == '#array'

    Given path '/api/v1/switching/rogue-dhcp/alerts/' + rtr.routerId
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    And match response == '#array'

  # --- F6: Config Drift Auto-Revert & CIS-ISP-6 Key Hardening (5) ---

  @tier1 @f6 @qa_bdd_safe
  Scenario: T1-F6-01 GET /compliance/cis-catalog returns exact 36 directives
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    Given path '/api/v1/compliance/cis-catalog'
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    And match response == '#[36]'
    * def codes = karate.map(response, function(x){ return x.code })
    * match codes contains 'CIS-1.1'
    * match codes contains 'CIS-2.2'
    * match codes contains 'CIS-ISP-6'
    * match codes contains 'CIS-CORP-8'

  @tier1 @f6 @requires_mikrotik_mock
  Scenario: T1-F6-02 POST /compliance/config-drift/revert executes baseline under Safe Mode
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { config_drift_monitoring_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)', networkRole: 'BRANCH' }

    Given path '/api/v1/compliance/config-drift/revert'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', reason: 'T1 baseline drift revert' }
    When method post
    Then status 200
    And match response.status == 'REVERTED_SUCCESSFULLY'
    And match response.executed_safemode == true
    And match response.remediation_summary == '#string'
    And assert response.applied_commands > 0
    And match response.unsupported_commands == '#[0]'

  @tier1 @f6 @requires_mikrotik_mock
  Scenario: T1-F6-03 auto_harden_router with CIS-ISP-6 never uses hardcoded SecretOspfKey123
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { cis_audit_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/compliance/cis-catalog'
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    * def allRules = response

    Given path '/api/v1/compliance/cis-policies'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { profile: 'DATACENTER', rules: '#(allRules)' }
    When method put
    Then status 200

    Given path '/api/v1/compliance/cis-audit/' + rtr.routerId + '/auto-harden'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', directive_codes_to_apply: ['CIS-ISP-6'] }
    When method post
    Then status 200
    And match response.executed_under_safemode == true
    And assert response.applied_directives_count >= 1
    And match response.remediation_script !contains 'SecretOspfKey123'
    And match response.generated_ospf_auth_key == '#string'
    * assert response.generated_ospf_auth_key.length >= 16
    And match response.generated_ospf_auth_key != 'SecretOspfKey123'

  @tier1 @f6 @requires_mikrotik_mock
  Scenario: T1-F6-04 auto_harden_router with CIS-CORP-8 generates random backup password
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { cis_audit_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/compliance/cis-audit/' + rtr.routerId + '/auto-harden'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', directive_codes_to_apply: ['CIS-CORP-8'] }
    When method post
    Then status 200
    And match response.executed_under_safemode == true
    And match response.generated_backup_password == '#string'
    * assert response.generated_backup_password.length >= 16

  @tier1 @f6 @requires_mikrotik_mock
  Scenario: T1-F6-05 GET /compliance/config-drift/{id} detects diff against Golden Template
    * configure ssl = true
    Given url 'https://mikrotik-mock-1:8443/__mock/reset'
    And request { host: 'mikrotik-mock-1' }
    When method post
    Then status 200
    * url baseUrl

    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { config_drift_monitoring_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)', networkRole: 'CORE' }

    Given path '/api/v1/compliance/golden-templates'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { name: 'Golden-Core-Audit', network_role: 'CORE', baseline_rsc_content: '/system identity set name=CCR2004-Core-01\n/ip service set telnet disabled=yes\n/ip service set ftp disabled=yes\n', enforce_strict_firewall: true, enforce_ntp_dns: true }
    When method post
    Then status 201

    Given path '/api/v1/compliance/config-drift/' + rtr.routerId
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    And match response.drift_detected == true
    And assert response.total_drift_lines > 0

  # --- F7: SD-WAN WireGuard Provisioning & Telemetry (5) ---

  @tier1 @f7 @requires_mikrotik_mock
  Scenario: T1-F7-01 provision_spoke_tunnel provisions WireGuard and returns 201
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { sdwan_orchestrator_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def hub = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)', displayName: 'Hub-WG' }
    * def spoke = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)', displayName: 'Spoke-WG', mockHost: 'mikrotik-mock-2' }

    Given path '/api/v1/sdwan/provision-spoke'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { hub_router_id: '#(hub.routerId)', spoke_router_id: '#(spoke.routerId)', spoke_name: 'Branch-01', spoke_public_key: 'MockSpokePubKey1234567890123456789012345678=', routing_protocol: 'OSPF', multi_wan_failover_enabled: true }
    When method post
    Then status 201
    And match response.status == 'ACTIVE'
    And match response.hub_router_id == hub.routerId
    And match response.spoke_router_id == spoke.routerId

  @tier1 @f7 @requires_mikrotik_mock
  Scenario: T1-F7-02 get_sdwan_topology queries live WireGuard telemetry (no hardcoded constants)
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { sdwan_orchestrator_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def hub = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)', displayName: 'Hub-Live' }
    * def spoke = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)', displayName: 'Spoke-Live', mockHost: 'mikrotik-mock-2' }

    Given path '/api/v1/sdwan/provision-spoke'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { hub_router_id: '#(hub.routerId)', spoke_router_id: '#(spoke.routerId)', spoke_name: 'Branch-Live', spoke_public_key: 'MockPeerPubKeyForE2ETestsOnly000000000000=', routing_protocol: 'OSPF' }
    When method post
    Then status 201

    Given path '/api/v1/sdwan/topology/' + tenant.tenantId
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    And match response.total_spokes == 1
    And match response.tunnels[0].rx_bytes != 5242880
    And match response.tunnels[0].tx_bytes != 10485760
    And match response.tunnels[0].latency_ms != 21.2
    And match response.tunnels[0].rx_bytes != 1048576
    And match response.tunnels[0].tx_bytes != 2097152
    And match response.tunnels[0].latency_ms != 18.5
    * assert Number(response.tunnels[0].rx_bytes) >= 0
    * assert Number(response.tunnels[0].tx_bytes) >= 0
    * assert Number(response.tunnels[0].latency_ms) >= 0

  @tier1 @f7 @requires_mikrotik_mock
  Scenario: T1-F7-03 configure_multi_wan_failover deploys Netwatch under Safe Mode
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { sdwan_orchestrator_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/sdwan/multi-wan-failover'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', primary_wan_interface: 'ether1-wan', backup_wan_interface: 'lte1', check_host: '1.1.1.1', failover_threshold_ms: 150.0 }
    When method post
    Then status 200
    And match response.failover_policy_deployed == true
    And match response.deployed_under_safemode == true

  @tier1 @f7 @requires_mikrotik_mock
  Scenario: T1-F7-04 Spoke provisioning updates existing spoke idempotently without duplicate
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { sdwan_orchestrator_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def hub = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)', displayName: 'Hub-Idem' }
    * def spoke = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)', displayName: 'Spoke-Idem', mockHost: 'mikrotik-mock-2' }

    Given path '/api/v1/sdwan/provision-spoke'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { hub_router_id: '#(hub.routerId)', spoke_router_id: '#(spoke.routerId)', spoke_name: 'Branch-Idem-1', spoke_public_key: 'MockSpokeIdemKey12345678901234567890123456=' }
    When method post
    Then status 201

    Given path '/api/v1/sdwan/provision-spoke'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { hub_router_id: '#(hub.routerId)', spoke_router_id: '#(spoke.routerId)', spoke_name: 'Branch-Idem-Updated', spoke_public_key: 'MockSpokeIdemKey12345678901234567890123456=' }
    When method post
    Then status 201

    Given path '/api/v1/sdwan/topology/' + tenant.tenantId
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    And match response.total_spokes == 1
    And match response.tunnels[0].spoke_name == 'Branch-Idem-Updated'

  @tier1 @f7 @qa_bdd_safe
  Scenario: T1-F7-05 get_sdwan_topology returns empty tunnels list for fresh tenant
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { sdwan_orchestrator_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }

    Given path '/api/v1/sdwan/topology/' + tenant.tenantId
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    And match response.total_spokes == 0
    And match response.tunnels == '#[0]'

  # --- F8: Field Ops Live Verification Telemetry (5) ---

  @tier1 @f8 @requires_mikrotik_mock
  Scenario: T1-F8-01 verify_subscriber_live returns live PPPoE telemetry (no hardcoded constants)
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { isp_module_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/subscriber-devices'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', endpoint_identifier: 'cliente_ftth_01', service_type: 'PPPOE', onu_mode: 'ROUTER', onu_mac_address: 'AA:BB:CC:DD:EE:02' }
    When method post
    Then status 201
    * def subId = response.id

    Given path '/api/v1/field-ops/verify/' + subId
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { customer_service_id: '#(subId)' }
    When method post
    Then status 200
    And match response.session_active == true
    And match response.assigned_ipv4 == '100.64.1.10'
    And match response.ping_success == true
    * assert Number(response.ping_avg_ms) != 1.20
    * assert Number(response.traffic_rx_kbps) != 150.40
    * assert Number(response.traffic_tx_kbps) != 45.20
    * assert Number(response.uptime_seconds) != 180
    * assert Number(response.ping_avg_ms) > 0
    * assert Number(response.uptime_seconds) > 0
    * assert Number(response.traffic_rx_kbps) > 0
    * assert Number(response.traffic_tx_kbps) > 0

  @tier1 @f8 @requires_mikrotik_mock
  Scenario: T1-F8-02 verify_subscriber_live detects active DHCP lease subscriber
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { isp_module_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/subscriber-devices'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', endpoint_identifier: '#("dhcp_sub_" + randHex())', service_type: 'DHCP', onu_mode: 'ROUTER', onu_mac_address: 'AA:BB:CC:DD:EE:01' }
    When method post
    Then status 201
    * def subId = response.id

    Given path '/api/v1/field-ops/verify/' + subId
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { customer_service_id: '#(subId)' }
    When method post
    Then status 200
    And match response.connection_type == 'DHCP'
    And match response.session_active == true
    And match response.assigned_ipv4 == '100.64.0.25'

  @tier1 @f8 @requires_mikrotik_mock
  Scenario: T1-F8-03 verify_subscriber_live detects ONU ROUTER mode via MAC match
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { isp_module_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/subscriber-devices'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', endpoint_identifier: 'cliente_ftth_01', service_type: 'PPPOE', onu_mode: 'BRIDGE', onu_mac_address: 'AA:BB:CC:DD:EE:02' }
    When method post
    Then status 201
    * def subId = response.id

    Given path '/api/v1/field-ops/verify/' + subId
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { customer_service_id: '#(subId)' }
    When method post
    Then status 200
    And match response.detected_mode == 'ROUTER'

  @tier1 @f8 @qa_bdd_safe
  Scenario: T1-F8-04 certify_installation persists customer_signature_svg and GPS coordinates
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { isp_module_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_unreachable_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/subscriber-devices'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', endpoint_identifier: '#("cert_sub_" + randHex())', service_type: 'PPPOE', onu_mode: 'ROUTER' }
    When method post
    Then status 201
    * def subId = response.id

    * def svgSig = '<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0 L10 10"/></svg>'
    Given path '/api/v1/field-ops/certify'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { customer_service_id: '#(subId)', onu_scanned_serial: 'HWTC-CERT-01', tech_latitude: 10.481, tech_longitude: -66.901, customer_signature_svg: '#(svgSig)', notes: 'Instalación certificada' }
    When method post
    Then status 200
    And match response.status == 'CERTIFIED'
    And match response.customer_signature_svg == svgSig
    * assert Number(response.tech_latitude) == 10.481
    * assert Number(response.tech_longitude) == -66.901

  @tier1 @f8 @qa_bdd_safe
  Scenario: T1-F8-05 detect_fiber_cuts_engine evaluates PON/box threshold
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { isp_module_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }

    Given path '/api/v1/field-ops/detect-fiber-cuts'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And param threshold_onus = 3
    When method post
    Then status 200
    And match response == '#array'

  # --- F9: SLA Empty-State Honesty (5) ---

  @tier1 @f9 @qa_bdd_safe
  Scenario: T1-F9-01 export_sla_report on empty DB returns 0.0 uptime and 0 targets
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { sla_tracker_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }

    Given path '/api/v1/sla/reports/export'
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    And match response.total_targets_monitored == 0
    And match response.global_uptime_percent == 0.0
    And match response.metrics == '#[0]'

  @tier1 @f9 @requires_mikrotik_mock
  Scenario: T1-F9-02 run_sla_probe records real ICMP ping probe and persists metric
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { sla_tracker_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/sla/probes/run'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', target_host: '9.9.9.9', target_name: 'Quad9-T1', count: 5, sla_threshold_ms: 50.0 }
    When method post
    Then status 201
    And match ['COMPLIANT', 'BREACHED', 'UNREACHABLE'] contains response.compliance_status
    And assert response.avg_latency_ms >= 0

  @tier1 @f9 @requires_mikrotik_mock
  Scenario: T1-F9-03 export_sla_report computes aggregate uptime accurately from persisted probes
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { sla_tracker_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtrOk = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }
    * def rtrFail = call read('r1_r2_helpers.feature@create_unreachable_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/sla/probes/run'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtrOk.routerId)', target_host: '9.9.9.9', count: 5, sla_threshold_ms: 50.0 }
    When method post
    Then status 201
    And match response.uptime_percent == 100.0

    Given path '/api/v1/sla/probes/run'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtrFail.routerId)', target_host: '1.1.1.1', count: 5, sla_threshold_ms: 50.0 }
    When method post
    Then status 201
    And match response.compliance_status == 'UNREACHABLE'
    And match response.uptime_percent == 0.0

    Given path '/api/v1/sla/reports/export'
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    And match response.total_targets_monitored == 2
    And match response.global_uptime_percent == 50.0

  @tier1 @f9 @requires_mikrotik_mock
  Scenario: T1-F9-04 get_sla_discovered_targets includes router gateways and Quad9 preset
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { sla_tracker_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/sla/targets/' + rtr.routerId
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    * def hosts = karate.map(response, function(x){ return x.target_host })
    * match hosts contains '9.9.9.9'

  @tier1 @f9 @requires_mikrotik_mock
  Scenario: T1-F9-05 get_sla_metrics returns recent metrics for router
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { sla_tracker_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/sla/probes/run'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', target_host: '9.9.9.9', count: 5 }
    When method post
    Then status 201

    Given path '/api/v1/sla/metrics/' + rtr.routerId
    And header Cookie = adm.cookieHeader
    And param limit = 10
    When method get
    Then status 200
    And match response == '#[1]'
    And match response[0].target_host == '9.9.9.9'

  # --- F10: Canonical 11 Roles (2 API) ---

  @tier1 @f10 @qa_bdd_safe
  Scenario: T1-F10-01 GET /rbac/roles returns exact 11 canonical roles with zero legacy aliases
    Given path '/api/v1/rbac/roles'
    And header Cookie = authCtx.saCookie
    When method get
    Then status 200
    And match response == '#[11]'
    * def roleNames = karate.map(response, function(r){ return r.role })
    * match roleNames contains only ['SUPERADMIN_GLOBAL', 'TENANT_ADMIN', 'SUPERVISOR', 'SUPPORT_L3', 'SUPPORT_L2', 'SUPPORT_L1', 'FIELD_TECH', 'INVENTORY_MANAGER', 'AUDITOR', 'NOC_MONITOR', 'SERVICE_ACCOUNT']
    * match roleNames !contains 'SECURITY_OFFICER'
    * match roleNames !contains 'BILLING_ADMIN'
    * match roleNames !contains 'GUEST'

  @tier1 @f10 @qa_bdd_safe
  Scenario: T1-F10-02 POST /users creates user for canonical roles AUDITOR, NOC_MONITOR, FIELD_TECH, SERVICE_ACCOUNT
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def sfx = randHex()

    Given path '/api/v1/users'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { username: '#("aud_" + sfx)', email: '#("aud_" + sfx + "@rosgrid-audit.net")', temporary_password: 'MockCanonUser2026!', role: 'AUDITOR' }
    When method post
    Then status 201
    And match response.role == 'AUDITOR'

    Given path '/api/v1/users'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { username: '#("noc_" + sfx)', email: '#("noc_" + sfx + "@rosgrid-audit.net")', temporary_password: 'MockCanonUser2026!', role: 'NOC_MONITOR' }
    When method post
    Then status 201
    And match response.role == 'NOC_MONITOR'

    Given path '/api/v1/users'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { username: '#("tech_" + sfx)', email: '#("tech_" + sfx + "@rosgrid-audit.net")', temporary_password: 'MockCanonUser2026!', role: 'FIELD_TECH' }
    When method post
    Then status 201
    And match response.role == 'FIELD_TECH'

    Given path '/api/v1/users'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { username: '#("svc_" + sfx)', email: '#("svc_" + sfx + "@rosgrid-audit.net")', temporary_password: 'MockCanonUser2026!', role: 'SERVICE_ACCOUNT', allowed_cidr_list: ['127.0.0.1/32'] }
    When method post
    Then status 201
    And match response.role == 'SERVICE_ACCOUNT'

  # --- F12: Spec 118 Modular Backend Router Contract Preservation (1 API) ---

  @tier1 @f12 @requires_mikrotik_mock
  Scenario: T1-F12-05 Modularized Backend routers preserve /api/v1/* endpoint contracts
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { isp_module_enabled: true, cis_audit_enabled: true, capsman_wifi_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/operations/templates/presets'
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    And match response == '#array'

    Given path '/api/v1/subscriber-devices'
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    And match response == '#array'

    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/ip/addresses'
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    And match response == '#array'

    Given path '/api/v1/compliance/cis-catalog'
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    And match response == '#[36]'

    Given path '/api/v1/wifi/capsman/' + rtr.routerId + '/overview'
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    And match response.router_id == rtr.routerId

  # ============================================================================
  # TIER 2 — CASOS DE BORDE, NEGATIVOS Y ESQUINAS (53 ESCENARIOS API)
  # ============================================================================

  # --- F1 Boundary/Negative (5) ---

  @tier2 @f1 @qa_bdd_safe
  Scenario: T2-F1-01 Refresh token preserves preferred_username claim
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def op = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L3', username: '#("op_ref_" + randHex())' }

    Given path '/api/v1/auth/refresh'
    And header Cookie = op.cookieHeader
    And header X-CSRF-Token = op.csrfToken
    And header Origin = baseUrl
    When method post
    Then status 200
    And match response.status == 'refreshed'
    * def newRgAt = (responseCookies.rg_at || responseCookies['__Host-rg_at']).value
    * def refreshedClaims = decodeJwt(newRgAt)
    * match refreshedClaims.preferred_username == op.username
    * configure cookies = null

  @tier2 @f1 @qa_bdd_safe
  Scenario: T2-F1-02 Audit log after reset-2fa records real admin username
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN', username: '#("adm_r2fa_" + randHex())' }
    * def target = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L2', username: '#("tgt_r2fa_" + randHex())' }

    Given path '/api/v1/users/' + target.userId + '/reset-2fa'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { admin_totp_code: '#(totpOffset(adm.totpSecret, 1))' }
    When method post
    Then status 200

    Given path '/api/v1/audit/logs'
    And header Cookie = adm.cookieHeader
    And param action = 'USER_2FA_RESET'
    When method get
    Then status 200
    And assert response.total >= 1
    And match response.items[0].actor_username == adm.username
    And match response.items[0].actor_username != 'superadmin'

  @tier2 @f1 @qa_bdd_safe
  Scenario: T2-F1-03 Rejecting Maker-Checker approval records checker real username
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN', username: '#("chk_adm_" + randHex())' }
    * def checker = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPERVISOR', username: '#("chk_sup_" + randHex())' }
    * def rtr = call read('r1_r2_helpers.feature@create_unreachable_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }
    * def svc = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SERVICE_ACCOUNT', allowedCidrList: ['10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '127.0.0.1/32'] }

    Given path '/api/v1/users/' + svc.userId + '/mcp-token'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { expiry_days: 7, totp_code: '#(totpOffset(adm.totpSecret, 1))' }
    When method post
    Then status 200
    * def mcpToken = response.token

    * configure cookies = null
    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request
      """
      {
        "jsonrpc": "2.0",
        "id": "t2-f1-03",
        "method": "tools/call",
        "params": {
          "name": "rosgrid_propose_network_change",
          "arguments": {
            "router_id": "#(rtr.routerId)",
            "category": "FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE",
            "ros_path": "/ip/firewall/filter",
            "http_method": "PUT",
            "payload": { "chain": "input", "action": "drop", "comment": "T2-F1-03" },
            "justification": "Validación de atribución Maker-Checker"
          }
        }
      }
      """
    When method post
    Then status 200
    * def mcpBody = karate.fromString(response.result.content[0].text)
    * def approvalId = mcpBody.data.approval_request_id

    Given path '/api/v1/operations/approvals/' + approvalId + '/reject'
    And header Cookie = checker.cookieHeader
    And header X-CSRF-Token = checker.csrfToken
    And header Idempotency-Key = uuid()
    And request { review_comment: 'Rechazado en T2-F1-03', totp_code: '#(totpOffset(checker.totpSecret, 1))' }
    When method post
    Then status 200
    And match response.status == 'REJECTED'

    Given path '/api/v1/audit/logs'
    And header Cookie = adm.cookieHeader
    And param action = 'MAKER_CHECKER_REJECTED'
    When method get
    Then status 200
    And assert response.total >= 1
    And match response.items[0].actor_username == checker.username
    And match response.items[0].actor_username != 'checker'

  @tier2 @f1 @qa_bdd_safe
  Scenario: T2-F1-04 DELETE /sessions/{sid} records terminator real username in WORM
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN', username: '#("adm_kill_" + randHex())' }
    * def victim = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L1' }

    Given path '/api/v1/sessions/' + victim.sessionId
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    When method delete
    Then status 200
    And match response.status == 'terminated'

    Given path '/api/v1/audit/logs'
    And header Cookie = adm.cookieHeader
    And param action = 'SESSION_TERMINATED'
    When method get
    Then status 200
    And assert response.total >= 1
    And match response.items[0].actor_username == adm.username
    And match response.items[0].actor_username != 'admin'

  @tier2 @f1 @qa_bdd_safe
  Scenario: T2-F1-05 GET /sla/reports/export sets tenant_name properly (never literal Enterprise)
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { sla_tracker_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }

    Given path '/api/v1/sla/reports/export'
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    And match response.tenant_name != 'Enterprise'
    * assert response.tenant_name == tenant.tenantName || response.tenant_name == tenant.tenantSlug

  # --- F2 Boundary/Negative (6) ---

  @tier2 @f2 @qa_bdd_safe
  Scenario: T2-F2-01 Password length boundary 7 chars rejected
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def p1 = 'StigLen1_' + randHex()
    * def u = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L2', password: '#(p1)' }

    Given path '/api/v1/users/change-password'
    And header Cookie = u.cookieHeader
    And header X-CSRF-Token = u.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p1)', new_password: 'Short7!' }
    When method post
    Then match [400, 422] contains responseStatus

  @tier2 @f2 @qa_bdd_safe
  Scenario: T2-F2-02 Password length boundary 257 chars rejected (>256)
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def p1 = 'StigMax1_' + randHex()
    * def u = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L2', password: '#(p1)' }
    * def over256 = 'A'.repeat(257)

    Given path '/api/v1/users/change-password'
    And header Cookie = u.cookieHeader
    And header X-CSRF-Token = u.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p1)', new_password: '#(over256)' }
    When method post
    Then status 422

  @tier2 @f2 @qa_bdd_safe
  Scenario: T2-F2-03 Wrong current_password rejected without mutating credential
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def p1 = 'StigWrong1_' + randHex()
    * def p2 = 'StigWrong2_' + randHex()
    * def u = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L2', password: '#(p1)' }

    Given path '/api/v1/users/change-password'
    And header Cookie = u.cookieHeader
    And header X-CSRF-Token = u.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: 'MockWrongPassword99!', new_password: '#(p2)' }
    When method post
    Then status 400

    # Verificar que p1 sigue siendo la contraseña activa
    Given path '/api/v1/auth/login'
    And request { tenant_slug: '#(tenant.tenantSlug)', username_or_email: '#(u.username)', password: '#(p1)' }
    When method post
    Then status 200

  @tier2 @f2 @qa_bdd_safe
  Scenario: T2-F2-04 Admin-initiated password change enforces 5-generation history on target user
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def p1 = 'AdmHist1_' + randHex()
    * def p2 = 'AdmHist2_' + randHex()
    * def tgt = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L1', password: '#(p1)' }

    Given path '/api/v1/users/change-password'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { user_id: '#(tgt.userId)', new_password: '#(p2)' }
    When method post
    Then status 200

    Given path '/api/v1/users/change-password'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { user_id: '#(tgt.userId)', new_password: '#(p1)' }
    When method post
    Then status 400

  @tier2 @f2 @qa_bdd_safe
  Scenario: T2-F2-05 Non-admin SUPPORT_L3 cannot change another user password (IDOR)
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def l3 = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L3' }
    * def tgt = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L1' }

    Given path '/api/v1/users/change-password'
    And header Cookie = l3.cookieHeader
    And header X-CSRF-Token = l3.csrfToken
    And header Idempotency-Key = uuid()
    And request { user_id: '#(tgt.userId)', new_password: 'MockIdorAttempt2026!' }
    When method post
    Then status 403

  @tier2 @f2 @qa_bdd_safe
  Scenario: T2-F2-06 Extra field in ChangePasswordRequest rejected (extra=forbid)
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def p1 = 'StigExtra1_' + randHex()
    * def p2 = 'StigExtra2_' + randHex()
    * def u = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L2', password: '#(p1)' }

    Given path '/api/v1/users/change-password'
    And header Cookie = u.cookieHeader
    And header X-CSRF-Token = u.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p1)', new_password: '#(p2)', bypass_history: true }
    When method post
    Then status 422

  # --- F3 Boundary/Negative (5) ---

  @tier2 @f3 @qa_bdd_safe
  Scenario: T2-F3-01 Empty JSON body on heartbeat rejected
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def noc = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'NOC_MONITOR' }

    Given path '/api/v1/sessions/heartbeat'
    And header Cookie = noc.cookieHeader
    And header X-CSRF-Token = noc.csrfToken
    And request {}
    When method post
    Then match [403, 422] contains responseStatus

  @tier2 @f3 @qa_bdd_safe
  Scenario: T2-F3-02 Non-string current_view_path on heartbeat rejected with 422
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def noc = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'NOC_MONITOR' }

    Given path '/api/v1/sessions/heartbeat'
    And header Cookie = noc.cookieHeader
    And header X-CSRF-Token = noc.csrfToken
    And request { current_view_path: 123 }
    When method post
    Then status 422

  @tier2 @f3 @qa_bdd_safe
  Scenario: T2-F3-03 Unauthenticated heartbeat rejected with 401
    Given path '/api/v1/sessions/heartbeat'
    And request { current_view_path: '/noc-wallboard' }
    When method post
    Then status 401

  @tier2 @f3 @qa_bdd_safe
  Scenario: T2-F3-04 Killed NOC_MONITOR session heartbeat rejected with 401
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def noc = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'NOC_MONITOR' }

    Given path '/api/v1/sessions/' + noc.sessionId
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    When method delete
    Then status 200

    Given path '/api/v1/sessions/heartbeat'
    And header Cookie = noc.cookieHeader
    And header X-CSRF-Token = noc.csrfToken
    And request { current_view_path: '/noc-wallboard' }
    When method post
    Then status 401

  @tier2 @f3 @qa_bdd_safe
  Scenario: T2-F3-05 SERVICE_ACCOUNT Bearer token rejected on /sessions/heartbeat
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def svc = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SERVICE_ACCOUNT', allowedCidrList: ['10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '127.0.0.1/32'] }

    Given path '/api/v1/users/' + svc.userId + '/mcp-token'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { expiry_days: 7, totp_code: '#(totpOffset(adm.totpSecret, 1))' }
    When method post
    Then status 200
    * def mcpToken = response.token

    * configure cookies = null
    Given path '/api/v1/sessions/heartbeat'
    And header Authorization = 'Bearer ' + mcpToken
    And request { current_view_path: '/noc-wallboard' }
    When method post
    Then status 403

  # --- F4 Boundary/Negative (5) ---

  @tier2 @f4 @qa_bdd_safe
  Scenario: T2-F4-01 TENANT_ADMIN cannot modify SUPERADMIN_GLOBAL permissions via /rbac
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }

    Given path '/api/v1/rbac/roles/SUPERADMIN_GLOBAL/permissions'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { permissions: { USER_MANAGEMENT: 'DENY' } }
    When method put
    Then status 403

  @tier2 @f4 @qa_bdd_safe
  Scenario: T2-F4-02 Unknown action key in User.feature_flags_override rejected with 400
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def aud = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'AUDITOR' }

    Given path '/api/v1/users/' + aud.userId + '/feature-flags'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { feature_flags_override: { NON_EXISTENT_FLAG: 'ALLOW' } }
    When method patch
    Then status 400

  @tier2 @f4 @qa_bdd_safe
  Scenario: T2-F4-03 Cross-tenant GET /tenants/{other_tid}/features by TENANT_ADMIN rejected
    * def tenantA = call read('r1_r2_helpers.feature@create_tenant')
    * def tenantB = call read('r1_r2_helpers.feature@create_tenant')
    * def admA = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenantA.tenantId)', tenantSlug: '#(tenantA.tenantSlug)', role: 'TENANT_ADMIN' }

    Given path '/api/v1/tenants/' + tenantB.tenantId + '/features'
    And header Cookie = admA.cookieHeader
    When method get
    Then status 403

  @tier2 @f4 @qa_bdd_safe
  Scenario: T2-F4-04 TENANT_ADMIN calling PATCH /tenants/{id}/features post-onboarding rejected
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }

    Given path '/api/v1/tenants/' + tenant.tenantId + '/features'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { isp_module_enabled: false }
    When method patch
    Then status 403

  @tier2 @f4 @qa_bdd_safe
  Scenario: T2-F4-05 Disabled tenant feature flags return 403 FEATURE_MODULE_DISABLED consistently
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { rogue_dhcp_enabled: false, sdwan_orchestrator_enabled: false, sla_tracker_enabled: false, config_drift_monitoring_enabled: false, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def fakeRouterId = uuid()

    Given path '/api/v1/switching/dhcp-snooping/' + fakeRouterId
    And header Cookie = adm.cookieHeader
    When method get
    Then status 403
    And match response.detail.code == 'FEATURE_MODULE_DISABLED'

    Given path '/api/v1/sdwan/topology/' + tenant.tenantId
    And header Cookie = adm.cookieHeader
    When method get
    Then status 403
    And match response.detail.code == 'FEATURE_MODULE_DISABLED'

    Given path '/api/v1/sla/reports/export'
    And header Cookie = adm.cookieHeader
    When method get
    Then status 403
    And match response.detail.code == 'FEATURE_MODULE_DISABLED'

    Given path '/api/v1/compliance/config-drift/' + fakeRouterId
    And header Cookie = adm.cookieHeader
    When method get
    Then status 403
    And match response.detail.code == 'FEATURE_MODULE_DISABLED'

  # --- F5 Boundary/Negative (5) ---

  @tier2 @f5 @qa_bdd_safe
  Scenario: T2-F5-01 enable_dhcp_snooping for non-existent router UUID returns 404
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { rogue_dhcp_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }

    Given path '/api/v1/switching/dhcp-snooping/enable'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(uuid())', bridge_name: 'bridge', enabled: true }
    When method post
    Then status 404

  @tier2 @f5 @qa_bdd_safe
  Scenario: T2-F5-02 AUDITOR and SUPPORT_L1 rejected on switching write endpoints
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { rogue_dhcp_enabled: true, onboarding_completed: true } }
    * def aud = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'AUDITOR' }
    * def l1 = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L1' }
    * def rid = uuid()

    Given path '/api/v1/switching/dhcp-snooping/enable'
    And header Cookie = aud.cookieHeader
    And header X-CSRF-Token = aud.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rid)', bridge_name: 'bridge', enabled: true }
    When method post
    Then status 403

    Given path '/api/v1/switching/rogue-dhcp/isolate-port'
    And header Cookie = l1.cookieHeader
    And header X-CSRF-Token = l1.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rid)', interface_name: 'ether5' }
    When method post
    Then status 403

  @tier2 @f5 @qa_bdd_safe
  Scenario: T2-F5-03 Failed isolate_rogue_port (unreachable router) audits status_code=502 in WORM
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { rogue_dhcp_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_unreachable_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/switching/rogue-dhcp/isolate-port'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', interface_name: 'ether5', reason: 'WORM 502 verification' }
    When method post
    Then status 502

    Given path '/api/v1/audit/logs'
    And header Cookie = adm.cookieHeader
    And param action = 'ISOLATE_SWITCH_PORT'
    When method get
    Then status 200
    And assert response.total >= 1
    And match response.items[0].status_code == 502

  @tier2 @f5 @qa_bdd_safe
  Scenario: T2-F5-04 Extra field in DhcpSnoopingEnableRequest rejected (extra=forbid)
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { rogue_dhcp_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }

    Given path '/api/v1/switching/dhcp-snooping/enable'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(uuid())', bridge_name: 'bridge', enabled: true, force: true }
    When method post
    Then status 422

  @tier2 @f5 @requires_mikrotik_mock
  Scenario: T2-F5-05 enable_dhcp_snooping succeeds with add_dhcp_option82=false
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { rogue_dhcp_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/switching/dhcp-snooping/enable'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', bridge_name: 'bridge-lan', enabled: true, add_dhcp_option82: false, trusted_ports: ['ether1-wan'], untrusted_ports: [] }
    When method post
    Then status 200
    And match response.dhcp_snooping_enabled == true

  # --- F6 Boundary/Negative (5) ---

  @tier2 @f6 @qa_bdd_safe
  Scenario: T2-F6-01 revert_config_drift on unreachable RouterOS returns HTTP 502
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { config_drift_monitoring_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_unreachable_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/compliance/config-drift/revert'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', reason: 'Unreachable revert test' }
    When method post
    Then status 502

  @tier2 @f6 @qa_bdd_safe
  Scenario: T2-F6-02 auto_harden_router rejects invalid backup_encryption_password (<16 chars or spaces)
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { cis_audit_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }

    Given path '/api/v1/compliance/cis-audit/' + uuid() + '/auto-harden'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(uuid())', directive_codes_to_apply: ['CIS-CORP-8'], backup_encryption_password: 'short pass' }
    When method post
    Then status 422

  @tier2 @f6 @qa_bdd_safe
  Scenario: T2-F6-03 check_config_drift when config_drift_monitoring_enabled=false returns 403
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { config_drift_monitoring_enabled: false, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }

    Given path '/api/v1/compliance/config-drift/' + uuid()
    And header Cookie = adm.cookieHeader
    When method get
    Then status 403
    And match response.detail.code == 'FEATURE_MODULE_DISABLED'

  @tier2 @f6 @requires_mikrotik_mock
  Scenario: T2-F6-04 CIS-ISP-6 across 2 consecutive runs never uses SecretOspfKey123 and audits safely
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { cis_audit_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/compliance/cis-catalog'
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    * def catalogRules = response

    Given path '/api/v1/compliance/cis-policies'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { profile: 'DATACENTER', rules: '#(catalogRules)' }
    When method put
    Then status 200

    Given path '/api/v1/compliance/cis-audit/' + rtr.routerId + '/auto-harden'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', directive_codes_to_apply: ['CIS-ISP-6'] }
    When method post
    Then status 200
    And match response.remediation_script !contains 'SecretOspfKey123'
    And match response.generated_ospf_auth_key == '#string'
    * assert response.generated_ospf_auth_key.length >= 16
    And match response.generated_ospf_auth_key != 'SecretOspfKey123'
    * def key1 = response.generated_ospf_auth_key

    Given path '/api/v1/compliance/cis-audit/' + rtr.routerId + '/auto-harden'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', directive_codes_to_apply: ['CIS-ISP-6'] }
    When method post
    Then status 200
    And match response.remediation_script !contains 'SecretOspfKey123'
    And match response.generated_ospf_auth_key == '#string'
    * assert response.generated_ospf_auth_key.length >= 16
    And match response.generated_ospf_auth_key != 'SecretOspfKey123'
    * def key2 = response.generated_ospf_auth_key
    * assert key1 != key2

    Given path '/api/v1/audit/logs'
    And header Cookie = adm.cookieHeader
    And param action = 'AUTO_HARDEN_ROUTER'
    When method get
    Then status 200
    And assert response.total >= 2
    * def auditJson = karate.toString(response.items)
    * match auditJson !contains 'SecretOspfKey123'

  @tier2 @f6 @qa_bdd_safe
  Scenario: T2-F6-05 SUPPORT_L2 cannot invoke revert_config_drift or auto_harden_router
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { config_drift_monitoring_enabled: true, cis_audit_enabled: true, onboarding_completed: true } }
    * def l2 = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L2' }
    * def rid = uuid()

    Given path '/api/v1/compliance/config-drift/revert'
    And header Cookie = l2.cookieHeader
    And header X-CSRF-Token = l2.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rid)' }
    When method post
    Then status 403

    Given path '/api/v1/compliance/cis-audit/' + rid + '/auto-harden'
    And header Cookie = l2.cookieHeader
    And header X-CSRF-Token = l2.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rid)', directive_codes_to_apply: ['CIS-1.1'] }
    When method post
    Then status 403

  # --- F7 Boundary/Negative (5) ---

  @tier2 @f7 @qa_bdd_safe
  Scenario: T2-F7-01 provision_spoke_tunnel with non-existent router UUID returns 404
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { sdwan_orchestrator_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }

    Given path '/api/v1/sdwan/provision-spoke'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { hub_router_id: '#(uuid())', spoke_router_id: '#(uuid())', spoke_name: 'Missing-Spoke', spoke_public_key: 'MockPubKey123456789012345678901234567890123=' }
    When method post
    Then status 404

  @tier2 @f7 @qa_bdd_safe
  Scenario: T2-F7-02 Cross-tenant GET /sdwan/topology/{other_tid} rejected with 403
    * def tenantA = call read('r1_r2_helpers.feature@create_tenant') { features: { sdwan_orchestrator_enabled: true, onboarding_completed: true } }
    * def tenantB = call read('r1_r2_helpers.feature@create_tenant') { features: { sdwan_orchestrator_enabled: true, onboarding_completed: true } }
    * def admA = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenantA.tenantId)', tenantSlug: '#(tenantA.tenantSlug)', role: 'TENANT_ADMIN' }

    Given path '/api/v1/sdwan/topology/' + tenantB.tenantId
    And header Cookie = admA.cookieHeader
    When method get
    Then status 403

  @tier2 @f7 @qa_bdd_safe
  Scenario: T2-F7-03 provision_spoke_tunnel rejects extra fields (extra=forbid)
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { sdwan_orchestrator_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }

    Given path '/api/v1/sdwan/provision-spoke'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { hub_router_id: '#(uuid())', spoke_router_id: '#(uuid())', spoke_name: 'Extra-Spoke', private_key: 'forbidden-extra' }
    When method post
    Then status 422

  @tier2 @f7 @qa_bdd_safe
  Scenario: T2-F7-04 provision_spoke_tunnel propagates unreachable RouterOS error as HTTP 502
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { sdwan_orchestrator_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def hub = call read('r1_r2_helpers.feature@create_unreachable_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)', displayName: 'Unr-Hub' }
    * def spoke = call read('r1_r2_helpers.feature@create_unreachable_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)', displayName: 'Unr-Spoke', apiBaseUrl: 'https://198.51.100.11' }

    Given path '/api/v1/sdwan/provision-spoke'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { hub_router_id: '#(hub.routerId)', spoke_router_id: '#(spoke.routerId)', spoke_name: 'Branch-Unreach', spoke_public_key: 'MockSpokeUnreachKey123456789012345678901234=' }
    When method post
    Then status 502
    And match response.detail == '#string'
    And match response.status == '#notpresent'

    Given path '/api/v1/sdwan/topology/' + tenant.tenantId
    And header Cookie = adm.cookieHeader
    When method get
    Then status 200
    And match response.total_spokes == 0
    And match response.active_spokes == 0
    And match response.tunnels == '#[0]'

  @tier2 @f7 @qa_bdd_safe
  Scenario: T2-F7-05 configure_multi_wan_failover propagates unreachable RouterOS error as HTTP 502
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { sdwan_orchestrator_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_unreachable_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/sdwan/multi-wan-failover'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', primary_wan_interface: 'ether1', backup_wan_interface: 'lte1' }
    When method post
    Then status 502

  # --- F8 Boundary/Negative (5) ---

  @tier2 @f8 @requires_mikrotik_mock
  Scenario: T2-F8-01 verify_subscriber_live for offline PPPoE returns zero and null metrics
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { isp_module_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/subscriber-devices'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', endpoint_identifier: '#("offline_pppoe_" + randHex())', service_type: 'PPPOE', onu_mode: 'ROUTER' }
    When method post
    Then status 201
    * def subId = response.id

    Given path '/api/v1/field-ops/verify/' + subId
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { customer_service_id: '#(subId)' }
    When method post
    Then status 200
    And match response.session_active == false
    And match response.uptime_seconds == 0
    And match response.ping_avg_ms == null
    * assert Number(response.traffic_rx_kbps) == 0
    * assert Number(response.ping_loss_pct) == 100.0

  @tier2 @f8 @qa_bdd_safe
  Scenario: T2-F8-02 verify_subscriber_live for non-existent subscriber returns 404
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { isp_module_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def missingSub = uuid()

    Given path '/api/v1/field-ops/verify/' + missingSub
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { customer_service_id: '#(missingSub)' }
    When method post
    Then status 404

  @tier2 @f8 @qa_bdd_safe
  Scenario: T2-F8-03 verify_subscriber_live when RouterOS unreachable degrades safely without fake 1.20ms
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { isp_module_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_unreachable_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/subscriber-devices'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', endpoint_identifier: '#("unr_sub_" + randHex())', service_type: 'PPPOE', onu_mode: 'ROUTER' }
    When method post
    Then status 201
    * def subId = response.id

    Given path '/api/v1/field-ops/verify/' + subId
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { customer_service_id: '#(subId)' }
    When method post
    Then match [200, 502] contains responseStatus
    * if (responseStatus == 200 && (response.session_active !== false || response.ping_avg_ms !== null || response.uptime_seconds !== 0)) karate.fail('Expected degraded offline telemetry on unreachable router, got: ' + JSON.stringify(response))

  @tier2 @f8 @qa_bdd_safe
  Scenario: T2-F8-04 certify_installation without matching order or customer_service_id returns 404
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { isp_module_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }

    Given path '/api/v1/field-ops/certify'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { order_id: '#(uuid())', onu_scanned_serial: 'HWTC-NONE-01' }
    When method post
    Then status 404

  @tier2 @f8 @qa_bdd_safe
  Scenario: T2-F8-05 NOC_MONITOR and AUDITOR rejected on verify_subscriber_live and certify
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { isp_module_enabled: true, onboarding_completed: true } }
    * def noc = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'NOC_MONITOR' }
    * def aud = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'AUDITOR' }
    * def sid = uuid()

    Given path '/api/v1/field-ops/verify/' + sid
    And header Cookie = noc.cookieHeader
    And header X-CSRF-Token = noc.csrfToken
    And header Idempotency-Key = uuid()
    And request { customer_service_id: '#(sid)' }
    When method post
    Then status 403

    Given path '/api/v1/field-ops/certify'
    And header Cookie = aud.cookieHeader
    And header X-CSRF-Token = aud.csrfToken
    And header Idempotency-Key = uuid()
    And request { customer_service_id: '#(sid)', onu_scanned_serial: 'HWTC-DENY' }
    When method post
    Then status 403

  # --- F9 Boundary/Negative (5) ---

  @tier2 @f9 @qa_bdd_safe
  Scenario: T2-F9-01 run_sla_probe rejects count < 5 or count > 100
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { sla_tracker_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }

    Given path '/api/v1/sla/probes/run'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(uuid())', target_host: '9.9.9.9', count: 4 }
    When method post
    Then status 422

    Given path '/api/v1/sla/probes/run'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(uuid())', target_host: '9.9.9.9', count: 101 }
    When method post
    Then status 422

  @tier2 @f9 @qa_bdd_safe
  Scenario: T2-F9-02 run_sla_probe rejects sla_threshold_ms < 1.0
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { sla_tracker_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }

    Given path '/api/v1/sla/probes/run'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(uuid())', target_host: '9.9.9.9', count: 5, sla_threshold_ms: 0.5 }
    When method post
    Then status 422

  @tier2 @f9 @qa_bdd_safe
  Scenario: T2-F9-03 run_sla_probe marks UNREACHABLE with 0.0 uptime when ping fails
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { sla_tracker_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_unreachable_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/sla/probes/run'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', target_host: '9.9.9.9', count: 5, sla_threshold_ms: 40.0 }
    When method post
    Then status 201
    And match response.compliance_status == 'UNREACHABLE'
    And match response.uptime_percent == 0.0
    And match response.packet_loss_pct == 100.0

  @tier2 @f9 @qa_bdd_safe
  Scenario: T2-F9-04 get_sla_metrics rejects limit < 1 or limit > 100
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { sla_tracker_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rid = uuid()

    Given path '/api/v1/sla/metrics/' + rid
    And header Cookie = adm.cookieHeader
    And param limit = 0
    When method get
    Then status 422

    Given path '/api/v1/sla/metrics/' + rid
    And header Cookie = adm.cookieHeader
    And param limit = 101
    When method get
    Then status 422

  @tier2 @f9 @qa_bdd_safe
  Scenario: T2-F9-05 export_sla_report when sla_tracker_enabled=false returns 403 FEATURE_MODULE_DISABLED
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { sla_tracker_enabled: false, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }

    Given path '/api/v1/sla/reports/export'
    And header Cookie = adm.cookieHeader
    When method get
    Then status 403
    And match response.detail.code == 'FEATURE_MODULE_DISABLED'

  # --- F10 Boundary/Negative (3 API) ---

  @tier2 @f10 @qa_bdd_safe
  Scenario: T2-F10-01 POST /users rejects legacy role SECURITY_OFFICER with 422
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def sfx = randHex()

    Given path '/api/v1/users'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { username: '#("leg_sec_" + sfx)', email: '#("leg_sec_" + sfx + "@rosgrid-audit.net")', temporary_password: 'MockLegacyReject2026!', role: 'SECURITY_OFFICER' }
    When method post
    Then status 422

  @tier2 @f10 @qa_bdd_safe
  Scenario: T2-F10-02 POST /users rejects legacy roles BILLING_ADMIN and GUEST with 422
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def sfx = randHex()

    Given path '/api/v1/users'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { username: '#("leg_bill_" + sfx)', email: '#("leg_bill_" + sfx + "@rosgrid-audit.net")', temporary_password: 'MockLegacyReject2026!', role: 'BILLING_ADMIN' }
    When method post
    Then status 422

    Given path '/api/v1/users'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { username: '#("leg_gst_" + sfx)', email: '#("leg_gst_" + sfx + "@rosgrid-audit.net")', temporary_password: 'MockLegacyReject2026!', role: 'GUEST' }
    When method post
    Then status 422

  @tier2 @f10 @qa_bdd_safe
  Scenario: T2-F10-03 PUT /rbac/roles/SECURITY_OFFICER/permissions returns 400
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }

    Given path '/api/v1/rbac/roles/SECURITY_OFFICER/permissions'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { permissions: { AUDIT_LOGS_QUERY: 'ALLOW' } }
    When method put
    Then status 400

  # --- F11 Boundary/Negative (3 API) ---

  @tier2 @f11 @qa_bdd_safe
  Scenario: T2-F11-01 POST /users/{id}/mcp-token for TENANT_ADMIN target returns 400
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def otherAdm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }

    Given path '/api/v1/users/' + otherAdm.userId + '/mcp-token'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { expiry_days: 30, totp_code: '#(totpOffset(adm.totpSecret, 1))' }
    When method post
    Then status 400
    And match response.detail contains 'SERVICE_ACCOUNT'

  @tier2 @f11 @qa_bdd_safe
  Scenario: T2-F11-02 SERVICE_ACCOUNT Bearer token rejected on all non-MCP API endpoints
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def svc = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SERVICE_ACCOUNT', allowedCidrList: ['10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '127.0.0.1/32'] }

    Given path '/api/v1/users/' + svc.userId + '/mcp-token'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { expiry_days: 7, totp_code: '#(totpOffset(adm.totpSecret, 1))' }
    When method post
    Then status 200
    * def mcpToken = response.token

    * configure cookies = null
    Given path '/api/v1/inventory/routers'
    And header Authorization = 'Bearer ' + mcpToken
    When method get
    Then status 403

    Given path '/api/v1/users'
    And header Authorization = 'Bearer ' + mcpToken
    When method get
    Then status 403

    Given path '/api/v1/audit/logs'
    And header Authorization = 'Bearer ' + mcpToken
    When method get
    Then status 403

  @tier2 @f11 @qa_bdd_safe
  Scenario: T2-F11-03 POST /mcp rejects non-SERVICE_ACCOUNT session and unwhitelisted CIDR
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def svcBadCidr = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SERVICE_ACCOUNT', allowedCidrList: ['198.51.100.0/24'] }

    Given path '/api/v1/mcp'
    And header Cookie = adm.cookieHeader
    And request { jsonrpc: '2.0', id: 'deny-admin', method: 'initialize', params: {} }
    When method post
    Then status 403

    Given path '/api/v1/users/' + svcBadCidr.userId + '/mcp-token'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { expiry_days: 7, totp_code: '#(totpOffset(adm.totpSecret, 1))' }
    When method post
    Then status 200
    * def badCidrToken = response.token

    * configure cookies = null
    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + badCidrToken
    And request { jsonrpc: '2.0', id: 'deny-cidr', method: 'initialize', params: {} }
    When method post
    Then status 403

  # --- F12 Boundary/Negative (1 API) ---

  @tier2 @f12 @qa_bdd_safe
  Scenario: T2-F12-05 UpdateTenantFeaturesRequest rejects invalid default_locale and hq_latitude
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')

    Given path '/api/v1/tenants/' + tenant.tenantId + '/features'
    And header Cookie = authCtx.saCookie
    And header X-CSRF-Token = authCtx.saCsrf
    And header Idempotency-Key = uuid()
    And request { default_locale: 'fr' }
    When method patch
    Then status 422

    Given path '/api/v1/tenants/' + tenant.tenantId + '/features'
    And header Cookie = authCtx.saCookie
    And header X-CSRF-Token = authCtx.saCsrf
    And header Idempotency-Key = uuid()
    And request { hq_latitude: 95.0 }
    When method patch
    Then status 422

  # ============================================================================
  # TIER 3 — COMBINACIONES CRUZADAS PAIRWISE (9 ESCENARIOS API)
  # ============================================================================

  @tier3 @requires_mikrotik_mock
  Scenario: T3-01 JWT preferred_username + SERVICE_ACCOUNT MCP mutation + Maker-Checker approve + WORM audit
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { ai_mcp_integration_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN', username: '#("adm_t301_" + randHex())' }
    * def checker = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPERVISOR', username: '#("chk_t301_" + randHex())' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }
    * def svc = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SERVICE_ACCOUNT', username: '#("svc_t301_" + randHex())', allowedCidrList: ['10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '127.0.0.1/32'] }

    Given path '/api/v1/users/' + svc.userId + '/mcp-token'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { expiry_days: 7, totp_code: '#(totpOffset(adm.totpSecret, 1))' }
    When method post
    Then status 200
    * def mcpToken = response.token

    * configure cookies = null
    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request
      """
      {
        "jsonrpc": "2.0",
        "id": "t3-01",
        "method": "tools/call",
        "params": {
          "name": "rosgrid_propose_network_change",
          "arguments": {
            "router_id": "#(rtr.routerId)",
            "category": "FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE",
            "ros_path": "/ip/firewall/filter",
            "http_method": "PUT",
            "payload": { "chain": "input", "protocol": "icmp", "action": "accept", "comment": "T3-01 MCP Rule" },
            "justification": "T3-01 Pairwise MCP + Maker-Checker"
          }
        }
      }
      """
    When method post
    Then status 200
    * def mcpParsed = karate.fromString(response.result.content[0].text)
    * match mcpParsed.data.status == 'AWAITING_APPROVAL'
    * def approvalId = mcpParsed.data.approval_request_id

    Given path '/api/v1/operations/approvals/' + approvalId + '/approve'
    And header Cookie = checker.cookieHeader
    And header X-CSRF-Token = checker.csrfToken
    And header Idempotency-Key = uuid()
    And request { review_comment: 'Aprobado en T3-01', totp_code: '#(totpOffset(checker.totpSecret, 1))' }
    When method post
    Then status 200
    And match response.status == 'APPROVED_AND_EXECUTED'

    Given path '/api/v1/audit/logs'
    And header Cookie = adm.cookieHeader
    And param action = 'rosgrid_propose_network_change'
    When method get
    Then status 200
    And assert response.total >= 1
    And match response.items[0].actor_username == svc.username

    Given path '/api/v1/audit/logs'
    And header Cookie = adm.cookieHeader
    And param action = 'MAKER_CHECKER_APPROVED_AND_EXECUTED'
    When method get
    Then status 200
    And assert response.total >= 1
    And match response.items[0].actor_username == checker.username

  @tier3 @requires_mikrotik_mock
  Scenario: T3-02 11-role RBAC + User.feature_flags_override READ_ONLY + WebFig L1 GET vs PATCH
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }
    * def noc = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'NOC_MONITOR', hasAllRoutersAccess: true }

    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/interfaces'
    And header Cookie = noc.cookieHeader
    When method get
    Then status 403

    Given path '/api/v1/users/' + noc.userId + '/feature-flags'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { feature_flags_override: { L1_OPERATIONS: 'READ_ONLY', LIVE_DIAGNOSTICS: 'READ_ONLY' } }
    When method patch
    Then status 200

    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/interfaces'
    And header Cookie = noc.cookieHeader
    When method get
    Then status 200
    And match response == '#array'

    Given path '/api/v1/routers/' + rtr.routerId + '/webfig/interfaces/*1'
    And header Cookie = noc.cookieHeader
    And header X-CSRF-Token = noc.csrfToken
    And header Idempotency-Key = uuid()
    And request { comment: 'Write denied in READ_ONLY' }
    When method patch
    Then status 403

  @tier3 @requires_mikrotik_mock
  Scenario: T3-05 Config Drift auto-revert + Safe Mode + WORM audit with SUPPORT_L3 preferred_username
    * configure ssl = true
    Given url 'https://mikrotik-mock-1:8443/__mock/reset'
    And request { host: 'mikrotik-mock-1' }
    When method post
    Then status 200
    * url baseUrl

    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { config_drift_monitoring_enabled: true, onboarding_completed: true } }
    * def l3 = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L3', username: '#("l3_drift_" + randHex())' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(l3.cookieHeader)', csrfToken: '#(l3.csrfToken)', networkRole: 'BRANCH' }

    Given path '/api/v1/compliance/config-drift/revert'
    And header Cookie = l3.cookieHeader
    And header X-CSRF-Token = l3.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', reason: 'T3-05 Safe Mode revert' }
    When method post
    Then status 200
    And match response.status == 'REVERTED_SUCCESSFULLY'
    And match response.executed_safemode == true
    And assert response.applied_commands > 0
    And match response.unsupported_commands == '#[0]'

    * def aud = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'AUDITOR' }
    Given path '/api/v1/audit/logs'
    And header Cookie = aud.cookieHeader
    And param action = 'REVERT_TO_GOLDEN_BASELINE'
    When method get
    Then status 200
    And assert response.total >= 1
    And match response.items[0].actor_username == l3.username

  @tier3 @qa_bdd_safe
  Scenario: T3-06 STIG 5-gen password history + admin reset kills victim session + WORM audit
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN', username: '#("adm_t306_" + randHex())' }
    * def sfx = randHex()
    * def p1 = 'VictimP1_' + sfx
    * def p2 = 'VictimP2_' + sfx
    * def p3 = 'VictimP3_' + sfx
    * def victim = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L1', password: '#(p1)' }

    Given path '/api/v1/users/change-password'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { user_id: '#(victim.userId)', new_password: '#(p2)' }
    When method post
    Then status 200

    # Sesion previa de la victima debe haber sido revocada (401)
    Given path '/api/v1/auth/me'
    And header Cookie = victim.cookieHeader
    When method get
    Then status 401

    # Reutilizar p1 esta bloqueado por historial de 5 generaciones
    Given path '/api/v1/users/change-password'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { user_id: '#(victim.userId)', new_password: '#(p1)' }
    When method post
    Then status 400

    Given path '/api/v1/users/change-password'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { user_id: '#(victim.userId)', new_password: '#(p3)' }
    When method post
    Then status 200

    Given path '/api/v1/audit/logs'
    And header Cookie = adm.cookieHeader
    And param action = 'CHANGE_PASSWORD'
    When method get
    Then status 200
    And assert response.total >= 1
    And match response.items[0].actor_username == adm.username

  @tier3 @qa_bdd_safe
  Scenario: T3-07 Switching 502 failure + WORM 502 audit + rogue_dhcp_enabled=false 403 gating
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { rogue_dhcp_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN', username: '#("adm_t307_" + randHex())' }
    * def rtr = call read('r1_r2_helpers.feature@create_unreachable_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/switching/rogue-dhcp/isolate-port'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', interface_name: 'ether5', reason: 'T3-07 502 check' }
    When method post
    Then status 502

    Given path '/api/v1/audit/logs'
    And header Cookie = adm.cookieHeader
    And param action = 'ISOLATE_SWITCH_PORT'
    When method get
    Then status 200
    And assert response.total >= 1
    And match response.items[0].status_code == 502
    And match response.items[0].actor_username == adm.username

    Given path '/api/v1/tenants/' + tenant.tenantId + '/features'
    And header Cookie = authCtx.saCookie
    And header X-CSRF-Token = authCtx.saCsrf
    And header Idempotency-Key = uuid()
    And request { rogue_dhcp_enabled: false }
    When method patch
    Then status 200

    Given path '/api/v1/switching/rogue-dhcp/isolate-port'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', interface_name: 'ether5' }
    When method post
    Then status 403
    And match response.detail.code == 'FEATURE_MODULE_DISABLED'

  @tier3 @requires_mikrotik_mock
  Scenario: T3-08 SD-WAN WireGuard provisioning + CIS-1.9 audit + WORM audit
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { sdwan_orchestrator_enabled: true, cis_audit_enabled: true, onboarding_completed: true } }
    * def l3 = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L3', username: '#("l3_t308_" + randHex())' }
    * def hub = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(l3.cookieHeader)', csrfToken: '#(l3.csrfToken)', displayName: 'Hub-T308' }
    * def spoke = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(l3.cookieHeader)', csrfToken: '#(l3.csrfToken)', displayName: 'Spoke-T308', mockHost: 'mikrotik-mock-2' }

    Given path '/api/v1/sdwan/provision-spoke'
    And header Cookie = l3.cookieHeader
    And header X-CSRF-Token = l3.csrfToken
    And header Idempotency-Key = uuid()
    And request { hub_router_id: '#(hub.routerId)', spoke_router_id: '#(spoke.routerId)', spoke_name: 'Spoke-T308', spoke_public_key: 'MockSpokeT308Key12345678901234567890123456=' }
    When method post
    Then status 201

    Given path '/api/v1/compliance/cis-audit/' + spoke.routerId
    And header Cookie = l3.cookieHeader
    And header X-CSRF-Token = l3.csrfToken
    And header Idempotency-Key = uuid()
    When method post
    Then status 200
    * def cis19 = karate.filter(response.directives, function(d){ return d.code == 'CIS-1.9' })
    * match cis19 == '#[1]'

    * def aud = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'AUDITOR' }
    Given path '/api/v1/audit/logs'
    And header Cookie = aud.cookieHeader
    And param action = 'PROVISION_SPOKE_WIREGUARD'
    When method get
    Then status 200
    And assert response.total >= 1
    And match response.items[0].actor_username == l3.username

  @tier3 @requires_mikrotik_mock
  Scenario: T3-09 Field Ops verify_subscriber_live + certify + FIELD_TECH feature_flags_override revocation
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { isp_module_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }
    * def tech = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'FIELD_TECH', hasAllRoutersAccess: true }

    Given path '/api/v1/subscriber-devices'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', endpoint_identifier: 'cliente_ftth_01', service_type: 'PPPOE', onu_mode: 'ROUTER', onu_mac_address: 'AA:BB:CC:DD:EE:02' }
    When method post
    Then status 201
    * def subId = response.id

    Given path '/api/v1/field-ops/verify/' + subId
    And header Cookie = tech.cookieHeader
    And header X-CSRF-Token = tech.csrfToken
    And header Idempotency-Key = uuid()
    And request { customer_service_id: '#(subId)' }
    When method post
    Then status 200
    And match response.session_active == true

    Given path '/api/v1/field-ops/certify'
    And header Cookie = tech.cookieHeader
    And header X-CSRF-Token = tech.csrfToken
    And header Idempotency-Key = uuid()
    And request { customer_service_id: '#(subId)', onu_scanned_serial: 'HWTC-T309', tech_latitude: 10.482, tech_longitude: -66.902, customer_signature_svg: '<svg/>' }
    When method post
    Then status 200
    And match response.status == 'CERTIFIED'

    Given path '/api/v1/users/' + tech.userId + '/feature-flags'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { feature_flags_override: { FIELD_OPS_OPTICAL_NAP_MGMT: 'DENY' } }
    When method patch
    Then status 200

    Given path '/api/v1/field-ops/certify'
    And header Cookie = tech.cookieHeader
    And header X-CSRF-Token = tech.csrfToken
    And header Idempotency-Key = uuid()
    And request { customer_service_id: '#(subId)', onu_scanned_serial: 'HWTC-T309-B' }
    When method post
    Then status 403

  @tier3 @qa_bdd_safe
  Scenario: T3-10 SLA empty-state + NOC_MONITOR heartbeat + strict schema + probe write denial
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { sla_tracker_enabled: true, onboarding_completed: true } }
    * def noc = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'NOC_MONITOR' }

    Given path '/api/v1/sessions/heartbeat'
    And header Cookie = noc.cookieHeader
    And header X-CSRF-Token = noc.csrfToken
    And request { current_view_path: '/noc-wallboard' }
    When method post
    Then status 200
    And match response.status == 'alive'

    Given path '/api/v1/sessions/heartbeat'
    And header Cookie = noc.cookieHeader
    And header X-CSRF-Token = noc.csrfToken
    And request { current_view_path: '/noc-wallboard', extra_field: 'denied' }
    When method post
    Then status 422

    Given path '/api/v1/sla/reports/export'
    And header Cookie = noc.cookieHeader
    When method get
    Then status 200
    And match response.global_uptime_percent == 0.0
    And match response.total_targets_monitored == 0

    Given path '/api/v1/sla/probes/run'
    And header Cookie = noc.cookieHeader
    And header X-CSRF-Token = noc.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(uuid())', target_host: '9.9.9.9', count: 5 }
    When method post
    Then status 403

  @tier3 @qa_bdd_safe
  Scenario: T3-13 SUPERADMIN_GLOBAL switch-tenant + Tenant Feature Isolation
    * def sa = call read('r1_r2_helpers.feature@create_and_login_user') { role: 'SUPERADMIN_GLOBAL' }
    * def tA = call read('r1_r2_helpers.feature@create_tenant') { features: { sdwan_orchestrator_enabled: true, onboarding_completed: true } }
    * def tB = call read('r1_r2_helpers.feature@create_tenant') { features: { sdwan_orchestrator_enabled: false, onboarding_completed: true } }

    Given path '/api/v1/auth/switch-tenant'
    And header Cookie = sa.cookieHeader
    And header X-CSRF-Token = sa.csrfToken
    And header Idempotency-Key = uuid()
    And request { target_tenant_slug: '#(tB.tenantSlug)' }
    When method post
    Then status 200
    * def saBCookie = 'rg_at=' + (responseCookies.rg_at || responseCookies['__Host-rg_at']).value + '; rg_csrf=' + response.csrf_token
    * def saBCsrf = response.csrf_token
    * configure cookies = null

    Given path '/api/v1/sdwan/topology/' + tB.tenantId
    And header Cookie = saBCookie
    When method get
    Then status 403
    And match response.detail.code == 'FEATURE_MODULE_DISABLED'

    Given path '/api/v1/auth/switch-tenant'
    And header Cookie = saBCookie
    And header X-CSRF-Token = saBCsrf
    And header Idempotency-Key = uuid()
    And request { target_tenant_slug: '#(tA.tenantSlug)' }
    When method post
    Then status 200
    * def saACookie = 'rg_at=' + (responseCookies.rg_at || responseCookies['__Host-rg_at']).value + '; rg_csrf=' + response.csrf_token
    * configure cookies = null

    Given path '/api/v1/sdwan/topology/' + tA.tenantId
    And header Cookie = saACookie
    When method get
    Then status 200
    And match response.total_spokes == 0

  # ============================================================================
  # TIER 4 — FLUJOS COMPLETOS DE APLICACION EN MUNDO REAL (6 ESCENARIOS API)
  # ============================================================================

  @tier4 @qa_bdd_safe
  Scenario: T4-01 MSP SuperAdmin Multi-Tenant Onboarding and Licensing Lifecycle
    * def sa = call read('r1_r2_helpers.feature@create_and_login_user') { role: 'SUPERADMIN_GLOBAL', username: '#("msp_sa_" + randHex())' }
    * def saClaims = decodeJwt(sa.rgAt)
    * match saClaims.preferred_username == sa.username

    * def sfx = randHex()
    * def tSlug = 'msp-client-' + sfx
    * def admUser = 'msp_adm_' + sfx
    * def admPass = 'MspClientPass2026!' + sfx

    Given path '/api/v1/tenants'
    And header Cookie = sa.cookieHeader
    And header X-CSRF-Token = sa.csrfToken
    And header Idempotency-Key = uuid()
    And request { slug: '#(tSlug)', name: '#("MSP Client " + sfx)', admin_username: '#(admUser)', admin_email: '#(admUser + "@rosgrid-audit.net")', admin_password: '#(admPass)' }
    When method post
    Then status 201
    * def newTid = response.id

    Given path '/api/v1/tenants/' + newTid + '/features'
    And header Cookie = sa.cookieHeader
    And header X-CSRF-Token = sa.csrfToken
    And header Idempotency-Key = uuid()
    And request { sdwan_orchestrator_enabled: true, sla_tracker_enabled: true, config_drift_monitoring_enabled: true, onboarding_completed: true, default_locale: 'en', hq_latitude: 10.501, hq_longitude: -66.912 }
    When method patch
    Then status 200
    And match response.default_locale == 'en'
    And match response.sdwan_orchestrator_enabled == true

    Given path '/api/v1/tenants/' + newTid + '/features/audit'
    And header Cookie = sa.cookieHeader
    When method get
    Then status 200
    And match response[0].event_action == 'TENANT_FEATURE_FLAGS_UPDATED'

    Given path '/api/v1/auth/switch-tenant'
    And header Cookie = sa.cookieHeader
    And header X-CSRF-Token = sa.csrfToken
    And header Idempotency-Key = uuid()
    And request { target_tenant_slug: '#(tSlug)' }
    When method post
    Then status 200
    * def saSwitchedRgAt = (responseCookies.rg_at || responseCookies['__Host-rg_at']).value
    * def saSwitchedCookie = 'rg_at=' + saSwitchedRgAt + '; rg_csrf=' + response.csrf_token
    * def saSwitchedCsrf = response.csrf_token
    * configure cookies = null

    Given path '/api/v1/users'
    And header Cookie = saSwitchedCookie
    And header X-CSRF-Token = saSwitchedCsrf
    And header Idempotency-Key = uuid()
    And request { username: '#("svc_msp_" + sfx)', email: '#("svc_msp_" + sfx + "@rosgrid-audit.net")', temporary_password: 'MspSvcPass2026!', role: 'SERVICE_ACCOUNT', allowed_cidr_list: ['10.0.0.0/8', '172.16.0.0/12', '127.0.0.1/32'] }
    When method post
    Then status 201

    * def tAdm = call read('r1_r2_helpers.feature@login_user') { tenantSlug: '#(tSlug)', username: '#(admUser)', password: '#(admPass)', totpSecret: '' }
    Given path '/api/v1/tenants/' + newTid + '/features'
    And header Cookie = tAdm.cookieHeader
    And header X-CSRF-Token = tAdm.csrfToken
    And header Idempotency-Key = uuid()
    And request { sdwan_orchestrator_enabled: false }
    When method patch
    Then status 403

    Given path '/api/v1/tenants/' + newTid + '/features'
    And header Cookie = saSwitchedCookie
    And header X-CSRF-Token = saSwitchedCsrf
    And header Idempotency-Key = uuid()
    And request { sdwan_orchestrator_enabled: false }
    When method patch
    Then status 200
    And match response.sdwan_orchestrator_enabled == false

  @tier4 @requires_mikrotik_mock
  Scenario: T4-02 Enterprise Security Hardening and Drift Remediation Cycle
    * configure ssl = true
    Given url 'https://mikrotik-mock-1:8443/__mock/reset'
    And request { host: 'mikrotik-mock-1' }
    When method post
    Then status 200
    * url baseUrl

    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { config_drift_monitoring_enabled: true, cis_audit_enabled: true, onboarding_completed: true } }
    * def l3 = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L3', username: '#("sec_l3_" + randHex())' }
    * def aud = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'AUDITOR' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(l3.cookieHeader)', csrfToken: '#(l3.csrfToken)', networkRole: 'BRANCH' }

    Given path '/api/v1/compliance/config-drift/' + rtr.routerId
    And header Cookie = l3.cookieHeader
    When method get
    Then status 200
    And match response.drift_detected == true

    Given path '/api/v1/compliance/config-drift/revert'
    And header Cookie = l3.cookieHeader
    And header X-CSRF-Token = l3.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', reason: 'T4-02 full remediation' }
    When method post
    Then status 200
    And match response.status == 'REVERTED_SUCCESSFULLY'
    And assert response.applied_commands > 0
    And match response.unsupported_commands == '#[0]'

    Given path '/api/v1/compliance/cis-catalog'
    And header Cookie = l3.cookieHeader
    When method get
    Then status 200
    * def rules = response

    Given path '/api/v1/compliance/cis-policies'
    And header Cookie = l3.cookieHeader
    And header X-CSRF-Token = l3.csrfToken
    And header Idempotency-Key = uuid()
    And request { profile: 'DATACENTER', rules: '#(rules)' }
    When method put
    Then status 200

    Given path '/api/v1/compliance/cis-audit/' + rtr.routerId
    And header Cookie = l3.cookieHeader
    And header X-CSRF-Token = l3.csrfToken
    And header Idempotency-Key = uuid()
    When method post
    Then status 200
    * def initialScore = response.security_score

    Given path '/api/v1/compliance/cis-audit/' + rtr.routerId + '/auto-harden'
    And header Cookie = l3.cookieHeader
    And header X-CSRF-Token = l3.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', directive_codes_to_apply: ['CIS-1.1', 'CIS-1.4', 'CIS-ISP-6', 'CIS-CORP-8'] }
    When method post
    Then status 200
    And match response.remediation_script !contains 'SecretOspfKey123'
    And match response.generated_ospf_auth_key == '#string'
    * assert response.generated_ospf_auth_key.length >= 16
    And match response.generated_ospf_auth_key != 'SecretOspfKey123'
    And match response.generated_backup_password == '#string'
    * assert response.new_security_score >= initialScore

    Given path '/api/v1/audit/logs/verify-integrity'
    And header Cookie = aud.cookieHeader
    And header X-CSRF-Token = aud.csrfToken
    And header Idempotency-Key = uuid()
    When method post
    Then status 200
    And match response.integrity_status == 'VERIFIED_INTACT'

    Given path '/api/v1/audit/logs'
    And header Cookie = aud.cookieHeader
    And param action = 'AUTO_HARDEN_ROUTER'
    When method get
    Then status 200
    And match response.items[0].actor_username == l3.username

    * configure ssl = true
    Given url 'https://mikrotik-mock-1:8443/__mock/reset'
    And request { host: 'mikrotik-mock-1' }
    When method post
    Then status 200
    * url baseUrl

  @tier4 @requires_mikrotik_mock
  Scenario: T4-03 AI NOC Operator MCP Autonomous Diagnosis and Maker-Checker Loop
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { ai_mcp_integration_enabled: true, cis_audit_enabled: true, isp_module_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def sup = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPERVISOR', username: '#("sup_t403_" + randHex())' }
    * def aud = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'AUDITOR' }
    * def svc = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SERVICE_ACCOUNT', username: '#("ai_noc_" + randHex())', allowedCidrList: ['10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '127.0.0.1/32'] }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/subscriber-devices'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', endpoint_identifier: '#("mcp_sub_" + randHex())', service_type: 'PPPOE', assigned_ipv4: '100.64.2.50', onu_mode: 'ROUTER' }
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

    * configure cookies = null
    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'init', method: 'initialize', params: {} }
    When method post
    Then status 200
    And match response.result.serverInfo.name == 'rosgrid-mcp-server'

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'list', method: 'tools/list', params: {} }
    When method post
    Then status 200
    * assert response.result.tools.length >= 23

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'cis', method: 'tools/call', params: { name: 'rosgrid_run_cis_audit', arguments: { router_id: '#(rtr.routerId)' } } }
    When method post
    Then status 200
    And match response.result.isError == false

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'diag', method: 'tools/call', params: { name: 'rosgrid_get_platform_diagnostics', arguments: { max_events: 10, min_level: 'WARNING' } } }
    When method post
    Then status 200
    And match response.result.isError == false

    Given path '/api/v1/mcp'
    And header Authorization = 'Bearer ' + mcpToken
    And request { jsonrpc: '2.0', id: 'iso', method: 'tools/call', params: { name: 'rosgrid_isolate_subscriber', arguments: { subscriber_device_id: '#(subId)', reason: 'T4-03 saturation isolation' } } }
    When method post
    Then status 200
    * def isoParsed = karate.fromString(response.result.content[0].text)
    * match isoParsed.data.status == 'AWAITING_APPROVAL'
    * def approvalId = isoParsed.data.approval_request_id

    # SERVICE_ACCOUNT no puede acceder a /operations/approvals (403)
    Given path '/api/v1/operations/approvals'
    And header Authorization = 'Bearer ' + mcpToken
    When method get
    Then status 403

    Given path '/api/v1/operations/approvals/' + approvalId + '/approve'
    And header Cookie = sup.cookieHeader
    And header X-CSRF-Token = sup.csrfToken
    And header Idempotency-Key = uuid()
    And request { review_comment: 'Aprobado por Supervisor T4-03', totp_code: '#(totpOffset(sup.totpSecret, 1))' }
    When method post
    Then status 200
    And match response.status == 'APPROVED_AND_EXECUTED'

    Given path '/api/v1/audit/logs'
    And header Cookie = aud.cookieHeader
    And param action = 'rosgrid_isolate_subscriber'
    When method get
    Then status 200
    And match response.items[0].actor_username == svc.username

    Given path '/api/v1/audit/logs'
    And header Cookie = aud.cookieHeader
    And param action = 'MAKER_CHECKER_APPROVED_AND_EXECUTED'
    When method get
    Then status 200
    And match response.items[0].actor_username == sup.username

  @tier4 @requires_mikrotik_mock
  Scenario: T4-04 ISP Field Technician FTTH Activation, Live Verification and Outage Correlation
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { isp_module_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def l2 = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L2' }
    * def tech = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'FIELD_TECH', username: '#("ft_t404_" + randHex())', hasAllRoutersAccess: true }
    * def aud = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'AUDITOR' }
    * def rtr = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/subscriber-devices'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtr.routerId)', endpoint_identifier: 'cliente_ftth_01', service_type: 'PPPOE', onu_mode: 'ROUTER', onu_mac_address: 'AA:BB:CC:DD:EE:02', pon_port: '0/1/1' }
    When method post
    Then status 201
    * def subId = response.id

    Given path '/api/v1/field-ops/orders'
    And header Cookie = l2.cookieHeader
    And header X-CSRF-Token = l2.csrfToken
    And header Idempotency-Key = uuid()
    And request { customer_service_id: '#(subId)', assigned_tech_id: '#(tech.userId)', notes: 'Instalacion FTTH T4-04' }
    When method post
    Then status 201
    * def orderId = response.id

    Given path '/api/v1/field-ops/verify/' + subId
    And header Cookie = tech.cookieHeader
    And header X-CSRF-Token = tech.csrfToken
    And header Idempotency-Key = uuid()
    And request { customer_service_id: '#(subId)' }
    When method post
    Then status 200
    And match response.session_active == true
    * assert Number(response.ping_avg_ms) != 1.20

    Given path '/api/v1/field-ops/certify'
    And header Cookie = tech.cookieHeader
    And header X-CSRF-Token = tech.csrfToken
    And header Idempotency-Key = uuid()
    And request { order_id: '#(orderId)', onu_scanned_serial: 'HWTC-T404-01', tech_latitude: 10.483, tech_longitude: -66.903, customer_signature_svg: '<svg><line x1="0" y1="0" x2="20" y2="20"/></svg>' }
    When method post
    Then status 200
    And match response.status == 'CERTIFIED'

    Given path '/api/v1/field-ops/detect-fiber-cuts'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And param threshold_onus = 3
    When method post
    Then status 200
    And match response == '#array'

    Given path '/api/v1/audit/logs'
    And header Cookie = aud.cookieHeader
    And param action = 'FIELD_INSTALLATION_CERTIFIED'
    When method get
    Then status 200
    And assert response.total >= 1
    And match response.items[0].actor_username == tech.username

  @tier4 @requires_mikrotik_mock
  Scenario: T4-05 NOC 24/7 Operator Shift, SLA Audit and Rogue DHCP Incident Response
    * def tenant = call read('r1_r2_helpers.feature@create_tenant') { features: { sla_tracker_enabled: true, rogue_dhcp_enabled: true, onboarding_completed: true } }
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN' }
    * def noc = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'NOC_MONITOR' }
    * def l3 = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPPORT_L3', username: '#("l3_t405_" + randHex())' }
    * def sup = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'SUPERVISOR' }
    * def rtrOk = call read('r1_r2_helpers.feature@create_mock_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }
    * def rtrFail = call read('r1_r2_helpers.feature@create_unreachable_router') { cookieHeader: '#(adm.cookieHeader)', csrfToken: '#(adm.csrfToken)' }

    Given path '/api/v1/sla/reports/export'
    And header Cookie = noc.cookieHeader
    When method get
    Then status 200
    And match response.global_uptime_percent == 0.0
    And match response.total_targets_monitored == 0

    Given path '/api/v1/sessions/heartbeat'
    And header Cookie = noc.cookieHeader
    And header X-CSRF-Token = noc.csrfToken
    And request { current_view_path: '/noc-wallboard' }
    When method post
    Then status 200

    Given path '/api/v1/sessions/heartbeat'
    And header Cookie = noc.cookieHeader
    And header X-CSRF-Token = noc.csrfToken
    And request { current_view_path: '/noc-wallboard', spoof: 1 }
    When method post
    Then status 422

    Given path '/api/v1/sla/probes/run'
    And header Cookie = l3.cookieHeader
    And header X-CSRF-Token = l3.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtrOk.routerId)', target_host: '9.9.9.9', count: 5, sla_threshold_ms: 50.0 }
    When method post
    Then status 201

    Given path '/api/v1/sla/reports/export'
    And header Cookie = noc.cookieHeader
    When method get
    Then status 200
    And match response.total_targets_monitored == 1
    And match response.global_uptime_percent == 100.0

    # F5: fallo 502 en router inalcanzable + recuperacion 200 en mikrotik-mock
    Given path '/api/v1/switching/rogue-dhcp/isolate-port'
    And header Cookie = l3.cookieHeader
    And header X-CSRF-Token = l3.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtrFail.routerId)', interface_name: 'ether5', reason: 'Unreachable test' }
    When method post
    Then status 502

    Given path '/api/v1/switching/dhcp-snooping/enable'
    And header Cookie = l3.cookieHeader
    And header X-CSRF-Token = l3.csrfToken
    And header Idempotency-Key = uuid()
    And request { router_id: '#(rtrOk.routerId)', bridge_name: 'bridge-lan', enabled: true, add_dhcp_option82: true, trusted_ports: ['ether1-wan'], untrusted_ports: [] }
    When method post
    Then status 200
    And match response.dhcp_snooping_enabled == true

    Given path '/api/v1/sessions/' + noc.sessionId
    And header Cookie = sup.cookieHeader
    And header X-CSRF-Token = sup.csrfToken
    And header Idempotency-Key = uuid()
    When method delete
    Then status 200
    And match response.status == 'terminated'

  @tier4 @qa_bdd_safe
  Scenario: T4-06 STIG Password Lifecycle, RBAC Override and Account Lockout Defense
    * def tenant = call read('r1_r2_helpers.feature@create_tenant')
    * def adm = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'TENANT_ADMIN', username: '#("adm_t406_" + randHex())' }
    * def sfx = randHex()
    * def p1 = 'StigT4_1_' + sfx
    * def p2 = 'StigT4_2_' + sfx
    * def p3 = 'StigT4_3_' + sfx
    * def p4 = 'StigT4_4_' + sfx
    * def p5 = 'StigT4_5_' + sfx
    * def p6 = 'StigT4_6_' + sfx
    * def usr = call read('r1_r2_helpers.feature@create_and_login_user') { tenantId: '#(tenant.tenantId)', tenantSlug: '#(tenant.tenantSlug)', role: 'AUDITOR', username: '#("usr_t406_" + sfx)', password: '#(p1)' }

    # Rotacion de 5 generaciones
    Given path '/api/v1/users/change-password'
    And header Cookie = usr.cookieHeader
    And header X-CSRF-Token = usr.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p1)', new_password: '#(p2)' }
    When method post
    Then status 200

    Given path '/api/v1/users/change-password'
    And header Cookie = usr.cookieHeader
    And header X-CSRF-Token = usr.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p2)', new_password: '#(p3)' }
    When method post
    Then status 200

    Given path '/api/v1/users/change-password'
    And header Cookie = usr.cookieHeader
    And header X-CSRF-Token = usr.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p3)', new_password: '#(p4)' }
    When method post
    Then status 200

    Given path '/api/v1/users/change-password'
    And header Cookie = usr.cookieHeader
    And header X-CSRF-Token = usr.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p4)', new_password: '#(p5)' }
    When method post
    Then status 200

    # P1 aun en ventana -> 400; P6 fresca -> 200
    Given path '/api/v1/users/change-password'
    And header Cookie = usr.cookieHeader
    And header X-CSRF-Token = usr.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p5)', new_password: '#(p1)' }
    When method post
    Then status 400

    Given path '/api/v1/users/change-password'
    And header Cookie = usr.cookieHeader
    And header X-CSRF-Token = usr.csrfToken
    And header Idempotency-Key = uuid()
    And request { current_password: '#(p5)', new_password: '#(p6)' }
    When method post
    Then status 200

    # Override de usuario a DENY -> 403 inmediato
    Given path '/api/v1/users/' + usr.userId + '/feature-flags'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { feature_flags_override: { AUDIT_LOGS_QUERY: 'DENY' } }
    When method patch
    Then status 200

    Given path '/api/v1/audit/logs'
    And header Cookie = usr.cookieHeader
    When method get
    Then status 403

    # Intentos fallidos de login -> lockout (423 cuando MAX_LOGIN_ATTEMPTS=3, o 401 en E2E con umbral alto)
    Given path '/api/v1/auth/login'
    And request { tenant_slug: '#(tenant.tenantSlug)', username_or_email: '#(usr.username)', password: 'WrongPassword1!' }
    When method post
    Then status 401

    Given path '/api/v1/auth/login'
    And request { tenant_slug: '#(tenant.tenantSlug)', username_or_email: '#(usr.username)', password: 'WrongPassword2!' }
    When method post
    Then status 401

    Given path '/api/v1/auth/login'
    And request { tenant_slug: '#(tenant.tenantSlug)', username_or_email: '#(usr.username)', password: 'WrongPassword3!' }
    When method post
    Then status 401

    Given path '/api/v1/auth/login'
    And request { tenant_slug: '#(tenant.tenantSlug)', username_or_email: '#(usr.username)', password: 'WrongPassword4!' }
    When method post
    Then match [401, 423] contains responseStatus

    # Admin desbloquea usuario via change-password (resetea is_locked=False) y resetea 2FA
    * def p7 = 'StigT4_7_' + sfx
    Given path '/api/v1/users/change-password'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { user_id: '#(usr.userId)', new_password: '#(p7)' }
    When method post
    Then status 200

    Given path '/api/v1/users/' + usr.userId + '/reset-2fa'
    And header Cookie = adm.cookieHeader
    And header X-CSRF-Token = adm.csrfToken
    And header Idempotency-Key = uuid()
    And request { admin_totp_code: '#(totpOffset(adm.totpSecret, 1))' }
    When method post
    Then status 200

    Given path '/api/v1/audit/logs'
    And header Cookie = adm.cookieHeader
    And param action = 'USER_2FA_RESET'
    When method get
    Then status 200
    And assert response.total >= 1
    And match response.items[0].actor_username == adm.username
