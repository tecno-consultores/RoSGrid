// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

const VUE_HOISTED_MACROS = new Set([
  'withDefaults',
  'defineProps',
  'defineEmits',
  'defineOptions',
  'defineModel',
]);

/**
 * Plugins de Stryker (PluginKind.Ignore):
 * 1. `dynamicImport`: evita mutar el especificador literal de `import('...')` dinámico
 *    (`vite:import-analysis` falla si se envuelve en ternarias de Stryker).
 * 2. `vueCompilerMacros`: evita instrumentar macros de `<script setup>` elevadas fuera
 *    de `setup()` por `@vue/compiler-sfc`, cuyas referencias a helpers locales
 *    `stryMutAct_*`/`stryCov_*` provocan error de compilación SFC.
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
  {
    kind: 'Ignore',
    name: 'vueCompilerMacros',
    value: {
      shouldIgnore(path) {
        if (!path.isCallExpression()) {
          return undefined;
        }
        const callee = path.get('callee');
        if (callee.isIdentifier() && VUE_HOISTED_MACROS.has(callee.node.name)) {
          return (
            `Vue <script setup> macro ${callee.node.name}() is hoisted outside setup() ` +
            'and cannot reference Stryker local helpers.'
          );
        }
        return undefined;
      },
    },
  },
];
