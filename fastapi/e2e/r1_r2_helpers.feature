# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Helpers reutilizables (@ignore) para la suite BDD Caja Negra r1_r2_opaque_audit.feature

@ignore
Feature: Helpers Reutilizables E2E Caja Negra de RoSGrid (no ejecutable directamente)

  Background:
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

  @ignore @auth_setup
  Scenario: Bootstrap condicional o login E2E pre-sembrado sin colisionar con api_test.feature
    * def baseUrl = karate.get('baseUrl', karate.properties['API_BASE_URL'] || java.lang.System.getenv('API_BASE_URL') || 'http://api:8000')
    * url baseUrl
    * def targetUser = karate.properties['E2E_ADMIN_USERNAME'] || java.lang.System.getenv('E2E_ADMIN_USERNAME') || 'e2e_superadmin'
    * def targetPass = karate.properties['E2E_ADMIN_PASSWORD'] || java.lang.System.getenv('E2E_ADMIN_PASSWORD') || 'MockE2eAdminPass2026!'
    * def targetSlug = karate.properties['E2E_TENANT_SLUG'] || java.lang.System.getenv('E2E_TENANT_SLUG') || 'isp-demo'
    * def seededTotp = karate.properties['E2E_TOTP_SECRET'] || java.lang.System.getenv('E2E_TOTP_SECRET') || 'JBSWY3DPEHPK3PXP'

    Given path '/api/v1/auth/bootstrap-status'
    When method get
    Then status 200
    * def alreadyBootstrapped = response.is_bootstrapped

    * def bootRes = !alreadyBootstrapped ? karate.call('r1_r2_helpers.feature@bootstrap_init_helper', { baseUrl: baseUrl, targetUser: targetUser, targetPass: targetPass, targetSlug: targetSlug }) : null
    * def step1Res = alreadyBootstrapped ? karate.call('r1_r2_helpers.feature@login_step1_helper', { baseUrl: baseUrl, tenantSlug: targetSlug, username: targetUser, password: targetPass }) : null
    * def challengeId = alreadyBootstrapped ? step1Res.step1ChallengeId : bootRes.bootstrappedChallengeId
    * def totpSecret = alreadyBootstrapped ? seededTotp : bootRes.bootstrappedTotpSecret

    * def totpStepOff = karate.get('totpStepOffset', 0)
    * def v1 = karate.call('r1_r2_helpers.feature@verify_2fa_attempt', { baseUrl: baseUrl, challengeId: challengeId, otpCode: totpOffset(totpSecret, totpStepOff) })
    * def fallbackOff = totpStepOff == 1 ? -1 : 1
    * def vFinal = v1.verifyStatus == 401 ? karate.call('r1_r2_helpers.feature@verify_2fa_attempt', { baseUrl: baseUrl, challengeId: challengeId, otpCode: totpOffset(totpSecret, fallbackOff) }) : v1
    * if (vFinal.verifyStatus != 200) karate.fail('2FA verify failed in auth_setup with status ' + vFinal.verifyStatus + ': ' + karate.toJson(vFinal.verifyBody))
    * def saRgAt = (vFinal.verifyCookies.rg_at || vFinal.verifyCookies['__Host-rg_at']).value
    * def saRgRt = (vFinal.verifyCookies.rg_rt || vFinal.verifyCookies['__Secure-rg_rt']).value
    * def saCsrf = vFinal.verifyBody.csrf_token
    * def saCookie = 'rg_at=' + saRgAt + '; rg_rt=' + saRgRt + '; rg_csrf=' + saCsrf
    * def saUserId = vFinal.verifyBody.user.id
    * def saTenantId = vFinal.verifyBody.user.tenant_id
    * def saTenantSlug = vFinal.verifyBody.user.tenant_slug
    * configure cookies = null

  @ignore @verify_2fa_attempt
  Scenario: Attempt 2FA verify and return status, response, and cookies for anti-replay fallback
    * url baseUrl
    Given path '/api/v1/auth/2fa/verify'
    And request { challenge_id: '#(challengeId)', totp_code: '#(otpCode)' }
    When method post
    * def verifyStatus = responseStatus
    * def verifyBody = response
    * def verifyCookies = responseCookies
    * configure cookies = null

  @ignore @bootstrap_init_helper
  Scenario: Ejecutar bootstrap inicial si cluster aun no inicializado
    * url baseUrl
    Given path '/api/v1/auth/bootstrap'
    And header Idempotency-Key = uuid()
    And request
      """
      {
        "tenant_name": "ISP Demo QA",
        "tenant_slug": "#(targetSlug)",
        "admin_username": "#(targetUser)",
        "admin_email": "superadmin@isp-demo.net",
        "admin_password": "#(targetPass)",
        "admin_full_name": "E2E SuperAdmin"
      }
      """
    When method post
    Then status 201
    * def bootstrappedTotpSecret = response.totp_secret
    * def bootstrappedChallengeId = response.challenge_id
    * configure cookies = null

  @ignore @login_step1_helper
  Scenario: Ejecutar login paso 1 para usuario pre-sembrado
    * url baseUrl
    Given path '/api/v1/auth/login'
    And request { tenant_slug: '#(tenantSlug)', username_or_email: '#(username)', password: '#(password)' }
    When method post
    Then status 200
    * def step1ChallengeId = response.challenge_id
    * configure cookies = null

  @ignore @create_tenant
  Scenario: Crear tenant aislado con modulos habilitados bajo demanda
    * url baseUrl
    * def suffix = randHex()
    * def tSlug = 't-' + suffix
    * def tName = 'Tenant ' + suffix
    * def admUser = 'adm_' + suffix
    * def admPass = 'TenantAdmPass!2026_' + suffix

    Given path '/api/v1/tenants'
    And header Cookie = authCtx.saCookie
    And header X-CSRF-Token = authCtx.saCsrf
    And header Idempotency-Key = uuid()
    And request
      """
      {
        "slug": "#(tSlug)",
        "name": "#(tName)",
        "admin_username": "#(admUser)",
        "admin_email": "#(admUser + '@rosgrid-audit.net')",
        "admin_password": "#(admPass)"
      }
      """
    When method post
    Then status 201
    * def tenantId = response.id
    * def tenantSlug = response.slug
    * def tenantName = response.name

    * def featureOverrides = karate.get('features', { onboarding_completed: true })
    Given path '/api/v1/tenants/' + tenantId + '/features'
    And header Cookie = authCtx.saCookie
    And header X-CSRF-Token = authCtx.saCsrf
    And header Idempotency-Key = uuid()
    And request featureOverrides
    When method patch
    Then status 200
    * configure cookies = null

  @ignore @create_and_login_user
  Scenario: Crear usuario con rol canonico, enrolar 2FA RFC 6238 y devolver sesion aislada
    * url baseUrl
    * def suffix = randHex()
    * def uname = karate.get('username', 'op_' + suffix)
    * def upass = karate.get('password', 'OpPass2026!' + suffix)
    * def urole = karate.get('role', 'TENANT_ADMIN')
    * def targetTid = karate.get('tenantId', authCtx.saTenantId)
    * def targetSlug = karate.get('tenantSlug', authCtx.saTenantSlug)
    * def allRouters = karate.get('hasAllRoutersAccess', true)
    * def cidrs = karate.get('allowedCidrList', [])

    Given path '/api/v1/users'
    And header Cookie = authCtx.saCookie
    And header X-CSRF-Token = authCtx.saCsrf
    And header Idempotency-Key = uuid()
    And request
      """
      {
        "username": "#(uname)",
        "email": "#(uname + '@rosgrid-audit.net')",
        "full_name": "#('Operator ' + uname)",
        "temporary_password": "#(upass)",
        "role": "#(urole)",
        "tenant_id": "#(targetTid)",
        "has_all_routers_access": #(allRouters),
        "allowed_cidr_list": #(cidrs)
      }
      """
    When method post
    Then status 201
    * def userId = response.id

    Given path '/api/v1/auth/login'
    And request { tenant_slug: '#(targetSlug)', username_or_email: '#(uname)', password: '#(upass)' }
    When method post
    Then status 200
    * def cid = response.challenge_id
    * def totpSecret = extractSecret(response.totp_provisioning_uri)
    * def otp = totpOffset(totpSecret, 0)

    Given path '/api/v1/auth/2fa/verify'
    And request { challenge_id: '#(cid)', totp_code: '#(otp)' }
    When method post
    Then status 200
    * def rgAt = (responseCookies.rg_at || responseCookies['__Host-rg_at']).value
    * def rgRt = (responseCookies.rg_rt || responseCookies['__Secure-rg_rt']).value
    * def csrfToken = response.csrf_token
    * def cookieHeader = 'rg_at=' + rgAt + '; rg_rt=' + rgRt + '; rg_csrf=' + csrfToken
    * def sessionId = response.session_id
    * def user = response.user
    * def username = uname
    * def password = upass
    * def role = urole
    * def tenantId = targetTid
    * def tenantSlug = targetSlug
    * configure cookies = null

  @ignore @login_user
  Scenario: Autenticar usuario existente con TOTP RFC 6238
    * url baseUrl
    * def otpOff = karate.get('totpOffsetVal', 0)
    Given path '/api/v1/auth/login'
    And request { tenant_slug: '#(tenantSlug)', username_or_email: '#(username)', password: '#(password)' }
    When method post
    Then status 200
    * def cid = response.challenge_id
    * def secret = response.next_step == 'ENROLL_2FA_REQUIRED' ? extractSecret(response.totp_provisioning_uri) : totpSecret
    * def otp = totpOffset(secret, otpOff)

    Given path '/api/v1/auth/2fa/verify'
    And request { challenge_id: '#(cid)', totp_code: '#(otp)' }
    When method post
    Then status 200
    * def rgAt = (responseCookies.rg_at || responseCookies['__Host-rg_at']).value
    * def rgRt = (responseCookies.rg_rt || responseCookies['__Secure-rg_rt']).value
    * def csrfToken = response.csrf_token
    * def cookieHeader = 'rg_at=' + rgAt + '; rg_rt=' + rgRt + '; rg_csrf=' + csrfToken
    * def sessionId = response.session_id
    * def user = response.user
    * def totpSecret = secret
    * configure cookies = null

  @ignore @create_mock_router
  Scenario: Registrar router apuntando a mikrotik-mock-1:8443 con TOFU
    * url baseUrl
    * def suffix = randHex()
    * def nRole = karate.get('networkRole', 'CORE')
    * def dName = karate.get('displayName', 'Mock-Router-' + suffix)
    * def mockHost = karate.get('mockHost', 'mikrotik-mock-1')
    Given path '/api/v1/inventory/routers'
    And header Cookie = cookieHeader
    And header X-CSRF-Token = csrfToken
    And header Idempotency-Key = uuid()
    And request
      """
      {
        "display_name": "#(dName)",
        "api_base_url": "#('https://' + mockHost)",
        "api_port": 8443,
        "api_username": "rosgrid_api_admin",
        "api_password": "MockRouterApiPass2026!",
        "network_role": "#(nRole)",
        "admin_state": "PRODUCTION",
        "physical_location": "DC-E2E",
        "online_since_date": "2026-01-01",
        "serial_number": "#('SN-MOCK-' + suffix)",
        "connect_and_discover_now": true
      }
      """
    When method post
    Then status 201
    * def routerId = response.id
    * def router = response
    * configure cookies = null

  @ignore @create_unreachable_router
  Scenario: Registrar router inalcanzable TEST-NET-2 (198.51.100.10) sin descubrimiento inicial
    * url baseUrl
    * def suffix = randHex()
    * def nRole = karate.get('networkRole', 'BRANCH')
    * def dName = karate.get('displayName', 'Unreach-Router-' + suffix)
    * def apiBaseUrl = karate.get('apiBaseUrl', 'https://198.51.100.10')
    Given path '/api/v1/inventory/routers'
    And header Cookie = cookieHeader
    And header X-CSRF-Token = csrfToken
    And header Idempotency-Key = uuid()
    And request
      """
      {
        "display_name": "#(dName)",
        "api_base_url": "#(apiBaseUrl)",
        "api_port": 8443,
        "api_username": "rosgrid_api_admin",
        "api_password": "MockRouterApiPass2026!",
        "network_role": "#(nRole)",
        "admin_state": "PRODUCTION",
        "physical_location": "Lab-Offline",
        "online_since_date": "2026-01-01",
        "serial_number": "#('SN-UNR-' + suffix)",
        "connect_and_discover_now": false
      }
      """
    When method post
    Then status 201
    * def routerId = response.id
    * def router = response
    * configure cookies = null
