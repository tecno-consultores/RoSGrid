// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

module.exports = {
  ci: {
    collect: {
      url: [
        'http://ui-prod:8080/',
        'http://ui-prod:8080/login',
        'http://ui-prod:8080/inventory',
        'http://ui-prod:8080/noc-wallboard',
        'http://ui-prod:8080/enterprise/compliance',
        'http://ui-prod:8080/ipam',
        'http://ui-prod:8080/audit-logs',
      ],
      numberOfRuns: 3,
      settings: {
        preset: 'desktop',
        skipAudits: ['is-on-https', 'is-crawlable'],
        chromeFlags: '--no-sandbox --headless --disable-gpu --disable-dev-shm-usage',
      },
    },
    assert: {
      assertions: {
        'categories:performance': ['error', { minScore: 0.9 }],
        'categories:accessibility': ['error', { minScore: 0.95 }],
        'categories:best-practices': ['error', { minScore: 0.9 }],
        'categories:seo': ['error', { minScore: 0.9 }],
        'is-crawlable': 'off',
      },
    },
    upload: {
      target: 'filesystem',
      outputDir: './lhci-reports',
    },
  },
};
