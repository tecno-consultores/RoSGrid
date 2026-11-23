/* eslint-disable @typescript-eslint/no-unused-vars, sonarjs/cognitive-complexity */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
// Helper JS para sincronizar cookies HttpOnly/CSRF y localStorage en Chromium CDP sin romper rotacion JWT.

function setupBrowserAuth(drv, targetBase, sess, mode, opts) {
  var authMode = mode || 'auth';
  var options = opts || {};
  var localeVal = options.locale || 'es';
  var themeVal = options.theme || 'dark';

  if (authMode === 'clear') {
    drv.clearCookies();
    drv.script('localStorage.clear(); sessionStorage.clear();');
    if (sess) sess.needsReinject = true;
    return;
  }

  if (authMode === 'unauth') {
    drv.clearCookies();
    drv.script('localStorage.clear(); sessionStorage.clear();');
    if (sess) sess.needsReinject = true;
    return;
  }

  if (!sess || !sess.rgAtValue) {
    throw new Error('authSession no inicializado en browser_auth.js');
  }

  var existingAt = drv.cookie('rg_at');
  var existingCsrf = drv.cookie('rg_csrf');
  var hasLiveSuperadminCookies = !sess.needsReinject && existingAt && existingAt.value;

  if (!hasLiveSuperadminCookies) {
    drv.cookie({
      name: 'rg_at',
      value: String(sess.rgAtValue),
      url: targetBase,
      path: '/',
      httpOnly: true,
      sameSite: 'Strict'
    });

    if (sess.rgRtValue) {
      drv.cookie({
        name: 'rg_rt',
        value: String(sess.rgRtValue),
        url: targetBase + '/api/v1/auth/refresh',
        path: '/api/v1/auth/refresh',
        httpOnly: true,
        sameSite: 'Strict'
      });
    }

    drv.cookie({
      name: 'rg_csrf',
      value: String(sess.rgCsrfValue || sess.csrfToken),
      url: targetBase,
      path: '/',
      httpOnly: false,
      sameSite: 'Strict'
    });
    sess.needsReinject = false;
  }

  var activeCsrf =
    hasLiveSuperadminCookies && existingCsrf && existingCsrf.value
      ? String(existingCsrf.value)
      : String(sess.csrfToken);

  var payload = JSON.stringify({
    userJson: sess.userJson,
    csrfToken: activeCsrf,
    sessionId: sess.sessionId || '',
    locale: localeVal,
    theme: themeVal
  });

  drv.script(
    '(function(d){' +
      "localStorage.setItem('rosgrid_user', d.userJson);" +
      "localStorage.setItem('rosgrid_csrf', d.csrfToken);" +
      "if (d.sessionId) localStorage.setItem('rosgrid_session_id', d.sessionId);" +
      "localStorage.setItem('rosgrid_locale', d.locale);" +
      "localStorage.setItem('rosgrid_theme', d.theme);" +
    '})(' + payload + ');'
  );
}
