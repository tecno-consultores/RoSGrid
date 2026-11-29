// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { fileURLToPath, URL } from 'node:url';
import { defineConfig } from 'vite';
import vue from '@vitejs/plugin-vue';

export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  test: {
    globals: true,
    environment: 'jsdom',
    pool: 'forks',
    maxWorkers: 2,
    poolOptions: {
      forks: {
        maxForks: 2,
        minForks: 1,
      },
    },
    // FRONTERA ESTRICTA (TOOL BOUNDARY): Vitest solo ejecuta pruebas unitarias rápidas.
    include: ['src/**/*.unit.{ts,tsx}', 'src/**/*.spec.{ts,tsx}'],
    coverage: {
      provider: 'v8',
      reporter: ['text', 'html'],
      thresholds: {
        lines: 95,
        statements: 95,
        // V8 contabiliza lambdas sintéticas de eventos en plantillas Vue 3 SFC (@click/v-model) como funciones/ramas parciales.
        branches: 78,
        functions: 55,
      },
      exclude: [
        'coverage/**',
        'dist/**',
        'playwright-report/**',
        'lhci-reports/**',
        '.stryker-tmp/**',
        'scripts/**',
        'e2e/**',
        'test/**',
        '**/*.d.ts',
        '*.config.ts',
        '*.config.js',
        'lighthouserc.cjs',
        'src/main.ts',
      ],
    },
  },
});
