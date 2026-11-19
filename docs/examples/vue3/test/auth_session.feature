# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Helper reutilizable (callonce) para obtener sesion real HTTP/2FA contra rosgrid-api.

@ignore
Feature: Obtencion de Sesion Autenticada E2E via API Real y TOTP RFC 6238

  Scenario: Autenticar usuario E2E con flujo completo Step1 + 2FA TOTP
    * def apiBaseUrl = karate.properties['API_BASE_URL'] || java.lang.System.getenv('API_BASE_URL') || 'http://rosgrid-api:8000'
    * def tenantSlug = karate.get('tenantSlug', 'isp-demo')
    * def adminUser = karate.get('username', karate.properties['E2E_ADMIN_USERNAME'] || java.lang.System.getenv('E2E_ADMIN_USERNAME') || 'e2e_superadmin')
    * def adminPass = karate.get('password', karate.properties['E2E_ADMIN_PASSWORD'] || java.lang.System.getenv('E2E_ADMIN_PASSWORD') || 'MockE2eAdminPass2026!')
    * def totpSecret = karate.get('totpSecret', karate.properties['E2E_TOTP_SECRET'] || java.lang.System.getenv('E2E_TOTP_SECRET') || 'JBSWY3DPEHPK3PXP')

    * def generateTotp = read('totp_rfc6238.js')

    Given url apiBaseUrl + '/api/v1/auth/login'
    And request { tenant_slug: '#(tenantSlug)', email: '#(adminUser)', username_or_email: '#(adminUser)', password: '#(adminPass)' }
    When method post
    Then status 200
    * def challengeId = response.challenge_id
    * def totpCode = generateTotp(totpSecret)

    Given url apiBaseUrl + '/api/v1/auth/2fa/verify'
    And request { challenge_id: '#(challengeId)', totp_code: '#(totpCode)' }
    When method post
    Then status 200
    * def userObj = response.user
    * def userJson = karate.toString(userObj)
    * def csrfToken = response.csrf_token
    * def sessionId = response.session_id
    * def rgAtCookie = responseCookies.rg_at || responseCookies['__Host-rg_at']
    * def rgRtCookie = responseCookies.rg_rt || responseCookies['__Secure-rg_rt']
    * def rgCsrfCookie = responseCookies.rg_csrf
    * def rgAtValue = rgAtCookie ? rgAtCookie.value : ''
    * def rgRtValue = rgRtCookie ? rgRtCookie.value : ''
    * def rgCsrfValue = rgCsrfCookie ? rgCsrfCookie.value : csrfToken
    * assert rgAtValue != ''
    * assert csrfToken != null
