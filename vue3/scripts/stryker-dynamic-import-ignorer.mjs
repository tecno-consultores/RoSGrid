// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

/**
 * Plugin de Stryker (PluginKind.Ignore): evita mutar el especificador literal de
 * `import('...')` dinámico. `@stryker-mutator/instrumenter@8.7.1` omite `ImportDeclaration`
 * y `require(...)`, pero muta `import('@/...')` en expresiones ternarias que rompen
 * `vite:import-analysis` y hacen desaparecer silenciosamente 13 suites (155 tests)
 * en `@stryker-mutator/vitest-runner`.
 */
export const strykerPlugins = [
  {
    kind: 'Ignore',
    name: 'dynamicImport',
    value: {
      shouldIgnore(path) {
        if (
          path.parentPath?.isCallExpression() &&
          path.parentPath.get('callee').isImport() &&
          path.parentPath.node.arguments[0] === path.node
        ) {
          return 'Dynamic import() module specifier must remain static for Vite import analysis.';
        }
        return undefined;
      },
    },
  },
];
